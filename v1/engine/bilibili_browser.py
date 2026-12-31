"""
哔哩哔哩（B站）真实浏览器评论提交器 (Playwright Persistent Real-Browser Poster)
- 读写分离：仅负责高风控写操作（发表评论 / 楼层回复），读操作继续走轻量 httpx
- 跨机自动探测本机浏览器：优先 Chrome -> Windows 自带 Edge -> Playwright 内置 Chromium
- 使用独立持久化浏览器目录 (v1/data/bilibili_browser_profile，已由 .gitignore 排除)，
  保持稳定的真实设备指纹 (buvid3 / b_nut / bili_ticket / localStorage) 且绝不携带 HeadlessChrome UA
- 优先通过真实 <bili-comments> 页面评论框输入并点击“发布”按钮，兜底使用页面上下文原生 fetch
- 严格资源清理：每次发评结束后 try...finally 彻底关闭浏览器上下文，绝不残留孤儿进程
"""

import asyncio
import json
import logging
from pathlib import Path
from typing import Any, Dict, Optional

logger = logging.getLogger("chatbot.engine.BilibiliBrowser")

REAL_CHROME_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/132.0.0.0 Safari/537.36"
)

PROFILE_DIR = Path(__file__).resolve().parent.parent / "data" / "bilibili_browser_profile"


class BilibiliBrowserPoster:
    """基于 Playwright + 本机真实 Chrome/Edge 持久化环境的 B 站评论提交器"""

    def __init__(self):
        self._lock = asyncio.Lock()
        self._preferred_channel: Optional[str] = None
        self._playwright_checked: bool = False
        self._playwright_available: bool = False

    def is_available(self) -> bool:
        if not self._playwright_checked:
            try:
                import playwright.async_api  # noqa: F401
                self._playwright_available = True
            except ImportError:
                self._playwright_available = False
            self._playwright_checked = True
        return self._playwright_available

    async def _launch_persistent_context(self, pw):
        """按跨机兼容性顺序自动探测并启动持久化浏览器上下文（Chrome -> Edge -> Chromium）"""
        PROFILE_DIR.mkdir(parents=True, exist_ok=True)
        candidates = []
        if self._preferred_channel is not None:
            candidates.append(self._preferred_channel)
        for ch in ("chrome", "msedge", ""):
            if ch not in candidates:
                candidates.append(ch)

        last_exc: Optional[Exception] = None
        launch_args = [
            "--disable-blink-features=AutomationControlled",
            "--no-first-run",
            "--no-default-browser-check",
        ]
        for ch in candidates:
            try:
                kwargs: Dict[str, Any] = {
                    "user_data_dir": str(PROFILE_DIR),
                    "headless": True,
                    "args": launch_args,
                    "user_agent": REAL_CHROME_UA,
                    "viewport": {"width": 1366, "height": 900},
                    "locale": "zh-CN",
                    "timezone_id": "Asia/Shanghai",
                }
                if ch:
                    kwargs["channel"] = ch
                ctx = await pw.chromium.launch_persistent_context(**kwargs)
                self._preferred_channel = ch
                return ctx
            except Exception as exc:
                last_exc = exc
                logger.debug(f"[BilibiliBrowser] 启动浏览器 channel={ch or 'chromium'} 失败: {exc}")

        raise RuntimeError(f"未找到可用浏览器 (Chrome/Edge/Chromium): {last_exc}")

    async def _try_ui_reply(
        self,
        page,
        message: str,
        root: int = 0,
        parent: int = 0,
        at_name: str = "",
        at_name_to_mid: Optional[Dict[str, int]] = None,
    ) -> Optional[Dict[str, Any]]:
        """直接操作 B 站真实 <bili-comments> Shadow DOM 评论框输入并点击“发布”，拦截真实 /x/v2/reply/add 响应"""
        route_installed = False
        try:
            # 1. 精准滚动到 #commentapp 评论区容器，确保 <bili-comments> 触发 IntersectionObserver 懒加载
            await page.wait_for_timeout(1500)
            await page.evaluate(
                """() => {
                    const el = document.querySelector('#commentapp, bili-comments, .comment-container');
                    if (el) {
                        el.scrollIntoView({ behavior: 'instant', block: 'center' });
                    } else {
                        window.scrollTo(0, 1400);
                    }
                }"""
            )
            try:
                await page.locator("bili-comment-rich-textarea .brt-editor").first.wait_for(
                    state="visible", timeout=12000
                )
            except Exception:
                await page.evaluate("window.scrollBy(0, 700)")
                await page.locator("bili-comment-rich-textarea .brt-editor").first.wait_for(
                    state="visible", timeout=8000
                )

            # 2. 若为回复某条评论/楼中楼：
            #    - 若 parent > 0 且 parent != root，优先定位楼中楼 <BILI-COMMENT-REPLY-RENDERER> 中的 parent 评论！
            #    - 若回复一级评论（parent == root 或 parent == 0），定位 <BILI-COMMENT-RENDERER> 中的 root 评论！
            target_rpid = int(parent or 0) if int(parent or 0) > 0 else int(root or 0)
            is_sub_reply = int(parent or 0) > 0 and int(root or 0) > 0 and int(parent) != int(root)

            if target_rpid > 0:
                await page.wait_for_timeout(1500)
                clicked = await page.evaluate(
                    """({ targetRpid, rootRpid, isSubReply }) => {
                        const subRenderers = [];
                        const rootRenderers = [];
                        function walk(node) {
                            if (!node) return;
                            if (node.tagName === 'BILI-COMMENT-REPLY-RENDERER') {
                                subRenderers.push(node);
                            } else if (node.tagName === 'BILI-COMMENT-RENDERER') {
                                rootRenderers.push(node);
                            }
                            if (node.shadowRoot) walk(node.shadowRoot);
                            if (node.children) {
                                for (const ch of node.children) walk(ch);
                            }
                        }
                        walk(document.body);

                        const matchById = (list, idStr) => list.find((r) => {
                            const rid = r.__data?.rpid_str || r.__data?.rpid || '';
                            return String(rid) === String(idStr);
                        });

                        let target = null;
                        if (isSubReply) {
                            // 优先在楼中楼里精确匹配对方的二级评论 parent_rpid
                            target = matchById(subRenderers, targetRpid);
                        }
                        if (!target) {
                            // 其次在一级评论里精确匹配
                            target = matchById(rootRenderers, targetRpid) || matchById(rootRenderers, rootRpid);
                        }
                        if (!target && !isSubReply && rootRenderers.length > 0) {
                            target = rootRenderers[0];
                        }
                        if (!target) return { ok: false, reason: 'not_found', subCount: subRenderers.length, rootCount: rootRenderers.length };

                        const ab = target.shadowRoot?.querySelector('bili-comment-action-buttons-renderer');
                        const replyBtn = ab?.shadowRoot?.querySelector('#reply button');
                        if (replyBtn) {
                            replyBtn.scrollIntoView({ behavior: 'instant', block: 'center' });
                            replyBtn.click();
                            return { ok: true, tag: target.tagName, rpid: String(target.__data?.rpid_str || '') };
                        }
                        return { ok: false, reason: 'no_reply_btn' };
                    }""",
                    {
                        "targetRpid": str(target_rpid),
                        "rootRpid": str(root or 0),
                        "isSubReply": is_sub_reply,
                    },
                )
                if not clicked or not clicked.get("ok"):
                    logger.warning(f"[BilibiliBrowser] 未在页面找到目标回复按钮 (root={root}, parent={parent}): {clicked}")
                    return None
                logger.info(f"[BilibiliBrowser] 已定位并点击回复按钮: {clicked}")
                await page.wait_for_timeout(900)

            # 3. 定位当前可见的评论输入框（一级评论用第一个可见框；展开楼层回复后用最后一个可见框）
            editors = page.locator("bili-comment-rich-textarea .brt-editor")
            ed_count = await editors.count()
            if ed_count == 0:
                logger.warning("[BilibiliBrowser] 未找到 .brt-editor 评论输入框")
                return None

            visible_editors = []
            for i in range(ed_count):
                cand = editors.nth(i)
                try:
                    if await cand.is_visible():
                        visible_editors.append(cand)
                except Exception:
                    pass
            if not visible_editors:
                logger.warning("[BilibiliBrowser] 评论输入框均不可见")
                return None

            target_editor = visible_editors[-1] if int(root or 0) > 0 else visible_editors[0]
            await target_editor.scroll_into_view_if_needed(timeout=4000)
            await target_editor.click(timeout=5000)
            await page.wait_for_timeout(300)

            # 4. 逐字输入完整评论内容（若需 @ 主人，同时挂路由拦截确保原生 UI 请求里一定携带 at_name_to_mid）
            if at_name_to_mid and int(root or 0) == 0:
                at_json = json.dumps(at_name_to_mid, ensure_ascii=False, separators=(",", ":"))

                async def _ensure_at_param(route):
                    req = route.request
                    if req.method == "POST":
                        post_data = req.post_data or ""
                        if "at_name_to_mid" not in post_data:
                            sep = "&" if post_data else ""
                            import urllib.parse
                            post_data = f"{post_data}{sep}at_name_to_mid={urllib.parse.quote(at_json)}"
                        await route.continue_(post_data=post_data)
                    else:
                        await route.continue_()

                await page.route("**/x/v2/reply/add**", _ensure_at_param)
                route_installed = True

            await page.keyboard.type(message, delay=24)
            await page.wait_for_timeout(500)

            # 5. 找到真正可见的“发布”按钮并点击，捕获真实 /x/v2/reply/add 响应
            pub_btns = page.locator("bili-comment-box #pub button")
            pub_count = await pub_btns.count()
            visible_pubs = []
            for i in range(pub_count):
                b = pub_btns.nth(i)
                try:
                    if await b.is_visible():
                        visible_pubs.append(b)
                except Exception:
                    pass
            if not visible_pubs:
                logger.warning("[BilibiliBrowser] 未找到可见的发布按钮")
                return None

            target_pub = visible_pubs[-1] if int(root or 0) > 0 else visible_pubs[0]
            async with page.expect_response(
                lambda r: "/x/v2/reply/add" in r.url and r.request.method == "POST",
                timeout=15000,
            ) as resp_info:
                await target_pub.click(timeout=5000)

            resp = await resp_info.value
            text = await resp.text()
            try:
                return {"http_status": resp.status, "json": json.loads(text), "ui_submit": True}
            except Exception:
                return {"http_status": resp.status, "raw": text[:200], "ui_submit": True}
        except Exception as exc:
            logger.warning(f"[BilibiliBrowser] 页面 UI 点击发布未命中，转用页面原生 fetch: {exc}")
            return None
        finally:
            if route_installed:
                try:
                    await page.unroute("**/x/v2/reply/add**")
                except Exception:
                    pass

    async def post_comment(
        self,
        aid: int,
        message: str,
        cookies: Dict[str, str],
        root: int = 0,
        parent: int = 0,
        at_name_to_mid: Optional[Dict[str, int]] = None,
        bvid: str = "",
    ) -> Dict[str, Any]:
        """在真实持久化 Chrome/Edge 视频页上下文中提交评论或回复楼层"""
        if not self.is_available():
            raise ImportError("未安装 playwright，无法使用真实浏览器提交评论")

        from playwright.async_api import async_playwright

        sess = cookies.get("SESSDATA") or ""
        jct = cookies.get("bili_jct") or ""
        if not sess or not jct:
            raise ValueError("缺少 SESSDATA 或 bili_jct")

        base_url = (
            f"https://www.bilibili.com/video/{bvid.strip()}/"
            if bvid and bvid.strip()
            else f"https://www.bilibili.com/video/av{int(aid)}/"
        )
        anchor_rpid = int(parent or 0) if int(parent or 0) > 0 else int(root or 0)
        video_url = f"{base_url}#reply{anchor_rpid}" if anchor_rpid > 0 else base_url

        pw_cookies = []
        for k, v in cookies.items():
            if k and v:
                pw_cookies.append({
                    "name": str(k),
                    "value": str(v),
                    "domain": ".bilibili.com",
                    "path": "/",
                })

        form_fields: Dict[str, str] = {
            "type": "1",
            "oid": str(int(aid)),
            "message": str(message or "").strip()[:500],
            "plat": "1",
            "csrf": jct,
            "gaia_source": "main_web",
            "statistics": '{"appId":100,"platform":5}',
        }
        if int(root or 0) > 0:
            form_fields["root"] = str(int(root))
        if int(parent or 0) > 0:
            form_fields["parent"] = str(int(parent))
        if at_name_to_mid:
            form_fields["at_name_to_mid"] = json.dumps(
                at_name_to_mid, ensure_ascii=False, separators=(",", ":")
            )

        at_name = next(iter(at_name_to_mid.keys()), "") if at_name_to_mid else ""

        async with self._lock:
            context = None
            try:
                async with async_playwright() as pw:
                    context = await self._launch_persistent_context(pw)
                    await context.add_init_script(
                        "Object.defineProperty(navigator, 'webdriver', { get: () => undefined });"
                    )
                    await context.add_cookies(pw_cookies)

                    page = context.pages[0] if context.pages else await context.new_page()
                    # 仅屏蔽视频流媒体与广告埋点以提速并减少超时，保留全部主站 JS 与风控环境
                    await page.route(
                        "**/*.{mp4,m4s,flv,mp3,aac}",
                        lambda route: route.abort(),
                    )
                    await page.route(
                        "**://cm.bilibili.com/**",
                        lambda route: route.abort(),
                    )

                    # 首次按 domcontentloaded 最多等 40 秒；若遇网络抖动超时，自动重试一次（wait_until=commit）
                    try:
                        await page.goto(video_url, wait_until="domcontentloaded", timeout=40000)
                    except Exception as goto_exc:
                        logger.info(f"[BilibiliBrowser] 首次打开视频页超时，正在重试: {goto_exc}")
                        await page.goto(video_url, wait_until="commit", timeout=40000)
                        await page.wait_for_timeout(3000)

                    # 仅通过真实 UI 模拟输入 + 点击“发布”提交（不再静默降级到易被 B 站吞评的裸 fetch）
                    ui_res = await self._try_ui_reply(
                        page,
                        message=form_fields["message"],
                        root=root,
                        parent=parent,
                        at_name=at_name,
                        at_name_to_mid=at_name_to_mid,
                    )
                    if ui_res and isinstance(ui_res.get("json"), dict):
                        await page.wait_for_timeout(800)
                        return ui_res

                    # 若首次未点到评论框，刷新一次页面再重试一次真实 UI 提交
                    logger.info(f"[BilibiliBrowser] 首次真实 UI 提交未命中，刷新页面重试一次: {video_url}")
                    await page.reload(wait_until="domcontentloaded", timeout=40000)
                    ui_res2 = await self._try_ui_reply(
                        page,
                        message=form_fields["message"],
                        root=root,
                        parent=parent,
                        at_name=at_name,
                        at_name_to_mid=at_name_to_mid,
                    )
                    if ui_res2 and isinstance(ui_res2.get("json"), dict):
                        await page.wait_for_timeout(800)
                        return ui_res2

                    raise RuntimeError("真实浏览器未能定位或点击页面评论框/发布按钮（已放弃发送，避免裸接口被吞评）")
            finally:
                if context is not None:
                    try:
                        await context.close()
                    except Exception:
                        pass
