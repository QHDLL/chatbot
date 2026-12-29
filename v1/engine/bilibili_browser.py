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
        at_name: str = "",
    ) -> Optional[Dict[str, Any]]:
        """直接操作 B 站真实 <bili-comments> Shadow DOM 评论框输入并点击“发布”，拦截真实 /x/v2/reply/add 响应"""
        try:
            # 向下滚动触发 <bili-comments> 懒加载
            await page.evaluate("window.scrollTo(0, 900)")
            try:
                await page.locator("bili-comment-rich-textarea .brt-editor").first.wait_for(
                    state="visible", timeout=10000
                )
            except Exception:
                await page.wait_for_timeout(3000)

            # 若为楼层回复，在 <bili-comment-renderer> 中查找 __data.rpid_str 匹配的评论并点击其 #reply button
            if int(root or 0) > 0:
                await page.wait_for_timeout(1200)
                clicked = await page.evaluate(
                    """(targetRpid) => {
                        const renderers = [];
                        function walk(node) {
                            if (!node) return;
                            if (node.tagName === 'BILI-COMMENT-RENDERER') {
                                renderers.push(node);
                            }
                            if (node.shadowRoot) walk(node.shadowRoot);
                            if (node.children) {
                                for (const ch of node.children) walk(ch);
                            }
                        }
                        walk(document.body);

                        // 1. 优先精确匹配 __data.rpid_str
                        let target = renderers.find((r) => {
                            const rid = r.__data?.rpid_str || r.__data?.rpid || '';
                            return String(rid) === String(targetRpid);
                        });
                        // 2. 兜底：#reply{root} 锚点加载的第一条评论即目标评论
                        if (!target && renderers.length > 0) {
                            target = renderers[0];
                        }
                        if (!target) return false;

                        const ab = target.shadowRoot?.querySelector('bili-comment-action-buttons-renderer');
                        const replyBtn = ab?.shadowRoot?.querySelector('#reply button');
                        if (replyBtn) {
                            replyBtn.click();
                            return true;
                        }
                        return false;
                    }""",
                    str(root),
                )
                if not clicked:
                    logger.warning(f"[BilibiliBrowser] 未在页面找到目标评论 root={root} 的回复按钮")
                    return None
                await page.wait_for_timeout(900)

            # 定位当前激活的评论输入框（主评论框为第 1 个，展开楼层回复框后楼层框为最后一个）
            editors = page.locator("bili-comment-rich-textarea .brt-editor")
            ed_count = await editors.count()
            if ed_count == 0:
                logger.warning("[BilibiliBrowser] 未找到 .brt-editor 评论输入框")
                return None

            target_editor = editors.last if int(root or 0) > 0 else editors.first
            await target_editor.scroll_into_view_if_needed(timeout=4000)
            await target_editor.click(timeout=5000)
            await page.wait_for_timeout(300)

            # 如果需要 @ 主人且是一级评论，先输入 @昵称 触发官方 @ 补全弹窗
            clean_body = message
            if at_name and int(root or 0) == 0:
                prefix = f"@{at_name}"
                rest = message[len(prefix):].lstrip() if message.startswith(prefix) else message
                await page.keyboard.type(f"@{at_name}", delay=50)
                await page.wait_for_timeout(1200)
                # 尝试点击官方 @ 补全弹窗中的第一项
                mention_item = page.locator("bili-comment-at-popover .at-item, .at-popover-item, bili-mention-popover li").first
                if await mention_item.count() > 0:
                    try:
                        await mention_item.click(timeout=1500)
                        await page.wait_for_timeout(250)
                        clean_body = rest
                    except Exception:
                        await page.keyboard.type(" ", delay=30)
                        clean_body = rest
                else:
                    await page.keyboard.type(" ", delay=30)
                    clean_body = rest

            await page.keyboard.type(clean_body, delay=25)
            await page.wait_for_timeout(500)

            # 定位对应的“发布”按钮并拦截真实 /x/v2/reply/add 响应
            pub_btns = page.locator("bili-comment-box #pub button")
            if await pub_btns.count() == 0:
                pub_btns = page.locator("button:has-text('发布')")
            if await pub_btns.count() == 0:
                logger.warning("[BilibiliBrowser] 未找到发布按钮")
                return None

            target_pub = pub_btns.last if int(root or 0) > 0 else pub_btns.first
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
        video_url = f"{base_url}#reply{int(root)}" if int(root or 0) > 0 else base_url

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
                    # 仅屏蔽视频流媒体以提速，保留全部 JS 与页面资源确保风控环境完整
                    await page.route(
                        "**/*.{mp4,m4s,flv,mp3,aac}",
                        lambda route: route.abort(),
                    )

                    await page.goto(video_url, wait_until="domcontentloaded", timeout=25000)

                    # 1. 优先尝试真实 UI 模拟输入 + 点击发布
                    ui_res = await self._try_ui_reply(
                        page, message=form_fields["message"], root=root, at_name=at_name
                    )
                    if ui_res and isinstance(ui_res.get("json"), dict):
                        await page.wait_for_timeout(800)
                        return ui_res

                    # 2. 兜底：在真实 Chrome 持久化页面上下文中调用原生 fetch
                    result = await page.evaluate(
                        """async (fields) => {
                            const body = new URLSearchParams(fields);
                            const resp = await fetch('https://api.bilibili.com/x/v2/reply/add', {
                                method: 'POST',
                                credentials: 'include',
                                headers: {
                                    'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8',
                                },
                                body: body.toString(),
                            });
                            const text = await resp.text();
                            try {
                                return { http_status: resp.status, json: JSON.parse(text), ui_submit: false };
                            } catch (e) {
                                return { http_status: resp.status, raw: text.slice(0, 200), ui_submit: false };
                            }
                        }""",
                        form_fields,
                    )
                    await page.wait_for_timeout(800)
                    return result
            finally:
                if context is not None:
                    try:
                        await context.close()
                    except Exception:
                        pass
