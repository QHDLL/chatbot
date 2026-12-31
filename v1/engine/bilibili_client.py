"""
哔哩哔哩（B站）异步客户端 (Bilibili Async Client)
- 基于 httpx.AsyncClient，零重型浏览器依赖
- 支持小号扫码登录（自动提取 SESSDATA / bili_jct / DedeUserID）
- 支持标准 WBI 签名缓存、热门/分区/搜索/UP主/视频详情/精选热评抓取
- 支持「回复我的」「@我的」消息轮询与评论发表/楼层回复 (/x/v2/reply/add)
- 内置风控熔断错误分类（AuthError / RiskError）与优雅资源释放 close()
"""

import hashlib
import hmac
import json
import logging
import random
import re
import time
import urllib.parse
import uuid
from typing import Any, Dict, List, Optional, Tuple
import httpx

logger = logging.getLogger("chatbot.engine.BilibiliClient")

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Referer": "https://www.bilibili.com/",
    "Origin": "https://www.bilibili.com",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}

# B 站 WBI 签名固定重排表
MIXIN_KEY_ENC_TAB = [
    46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35,
    27, 43, 5, 49, 33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13,
    37, 48, 7, 16, 24, 55, 40, 61, 26, 17, 0, 1, 60, 51, 30, 4,
    22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11, 36, 20, 34, 44, 52,
]

# 常见分区映射（供前端展示与默认参考）
BILIBILI_PARTITIONS: List[Dict[str, Any]] = [
    {"tid": 0, "name": "全站综合"},
    {"tid": 1, "name": "动画"},
    {"tid": 4, "name": "游戏"},
    {"tid": 36, "name": "知识"},
    {"tid": 188, "name": "科技"},
    {"tid": 160, "name": "生活"},
    {"tid": 211, "name": "美食"},
    {"tid": 217, "name": "动物圈"},
    {"tid": 119, "name": "鬼畜"},
    {"tid": 3, "name": "音乐"},
    {"tid": 5, "name": "娱乐"},
    {"tid": 181, "name": "影视"},
]


class BilibiliError(Exception):
    def __init__(self, message: str, code: int = -1):
        super().__init__(message)
        self.code = code
        self.message = message


class BilibiliAuthError(BilibiliError):
    """登录凭证失效或未登录 (-101 / -111)"""


class BilibiliRiskError(BilibiliError):
    """触发风控限流或验证码 (HTTP 412 / -352 / -412 / 12015)"""


class BilibiliClient:
    """异步 B 站客户端"""

    def __init__(self):
        self._client: Optional[httpx.AsyncClient] = None
        self._wbi_img_key: str = ""
        self._wbi_sub_key: str = ""
        self._wbi_updated_at: float = 0.0
        self._buvid3: str = ""
        self._buvid4: str = ""
        self._b_nut: str = ""
        self._uuid_cookie: str = ""
        self._bili_ticket: str = ""
        self._bili_ticket_expires: int = 0
        self._buvid_updated_at: float = 0.0
        from engine.bilibili_browser import BilibiliBrowserPoster
        self._browser_poster = BilibiliBrowserPoster()

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(12.0, connect=8.0),
                headers=DEFAULT_HEADERS,
                follow_redirects=True,
            )
        return self._client

    async def close(self):
        """关闭底层 HTTP 连接池"""
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()
        self._client = None

    @staticmethod
    def build_cookies(sessdata: str = "", bili_jct: str = "", dede_uid: str = "") -> Dict[str, str]:
        cookies: Dict[str, str] = {}
        if sessdata and sessdata.strip():
            cookies["SESSDATA"] = sessdata.strip()
        if bili_jct and bili_jct.strip():
            cookies["bili_jct"] = bili_jct.strip()
        if dede_uid and dede_uid.strip():
            cookies["DedeUserID"] = dede_uid.strip()
        return cookies

    @staticmethod
    def _strip_html(text: str) -> str:
        return re.sub(r"<[^>]+>", "", str(text or "")).strip()

    @staticmethod
    def _check_api_response(resp: httpx.Response, data: Dict[str, Any]) -> Dict[str, Any]:
        if resp.status_code == 412:
            raise BilibiliRiskError("B站返回 HTTP 412（触发请求风控，请稍后再试）", code=412)
        if resp.status_code >= 400:
            raise BilibiliError(f"HTTP {resp.status_code}: {resp.text[:160]}", code=resp.status_code)

        code = int(data.get("code", 0))
        msg = str(data.get("message") or data.get("msg") or "")
        if code == 0:
            return data
        if code in (-101, -111):
            raise BilibiliAuthError(f"B站登录凭证失效或未登录 (code={code}: {msg})", code=code)
        if code in (-352, -412, -799, 12015, 12025, 12051):
            raise BilibiliRiskError(f"B站风控或频率限制 (code={code}: {msg})", code=code)
        raise BilibiliError(f"B站接口报错 (code={code}: {msg})", code=code)

    async def _get_json(
        self,
        url: str,
        params: Optional[Dict[str, Any]] = None,
        cookies: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        client = self._get_client()
        resp = await client.get(url, params=params, cookies=cookies or None)
        try:
            data = resp.json()
        except Exception as exc:
            if resp.status_code == 412:
                raise BilibiliRiskError("B站返回 HTTP 412 风控拦截", code=412) from exc
            raise BilibiliError(f"B站返回非 JSON 内容 (HTTP {resp.status_code})", code=resp.status_code) from exc
        return self._check_api_response(resp, data)

    async def _post_form_json(
        self,
        url: str,
        form: Dict[str, Any],
        cookies: Optional[Dict[str, str]] = None,
        extra_headers: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        client = self._get_client()
        resp = await client.post(
            url, data=form, cookies=cookies or None, headers=extra_headers or None
        )
        try:
            data = resp.json()
        except Exception as exc:
            if resp.status_code == 412:
                raise BilibiliRiskError("B站返回 HTTP 412 风控拦截", code=412) from exc
            raise BilibiliError(f"B站返回非 JSON 内容 (HTTP {resp.status_code})", code=resp.status_code) from exc
        return self._check_api_response(resp, data)

    # ------------------------------------------------------------------
    # WBI 签名
    # ------------------------------------------------------------------
    @staticmethod
    def _get_mixin_key(orig: str) -> str:
        return "".join(orig[i] for i in MIXIN_KEY_ENC_TAB if i < len(orig))[:32]

    async def _ensure_wbi_keys(self, cookies: Optional[Dict[str, str]] = None) -> Tuple[str, str]:
        now = time.time()
        if self._wbi_img_key and self._wbi_sub_key and (now - self._wbi_updated_at < 3600 * 12):
            return self._wbi_img_key, self._wbi_sub_key

        client = self._get_client()
        resp = await client.get("https://api.bilibili.com/x/web-interface/nav", cookies=cookies or None)
        data = resp.json()
        wbi = (data.get("data") or {}).get("wbi_img") or {}
        img_url = str(wbi.get("img_url") or "")
        sub_url = str(wbi.get("sub_url") or "")
        if img_url and sub_url:
            self._wbi_img_key = img_url.rsplit("/", 1)[-1].split(".")[0]
            self._wbi_sub_key = sub_url.rsplit("/", 1)[-1].split(".")[0]
            self._wbi_updated_at = now
        return self._wbi_img_key, self._wbi_sub_key

    async def _sign_wbi(
        self, params: Dict[str, Any], cookies: Optional[Dict[str, str]] = None
    ) -> Dict[str, Any]:
        img_key, sub_key = await self._ensure_wbi_keys(cookies)
        if not img_key or not sub_key:
            return dict(params)
        mixin_key = self._get_mixin_key(img_key + sub_key)
        signed = dict(params)
        signed["wts"] = round(time.time())
        signed = dict(sorted(signed.items()))
        cleaned = {
            k: "".join(ch for ch in str(v) if ch not in "!'()*")
            for k, v in signed.items()
        }
        query = urllib.parse.urlencode(cleaned)
        cleaned["w_rid"] = hashlib.md5((query + mixin_key).encode("utf-8")).hexdigest()
        return cleaned

    # ------------------------------------------------------------------
    # 账号登录与用户信息
    # ------------------------------------------------------------------
    async def generate_qrcode(self) -> Dict[str, str]:
        """申请 B 站 Web 端扫码登录二维码"""
        res = await self._get_json(
            "https://passport.bilibili.com/x/passport-login/web/qrcode/generate"
        )
        d = res.get("data") or {}
        return {
            "url": str(d.get("url") or ""),
            "qrcode_key": str(d.get("qrcode_key") or ""),
        }

    async def poll_qrcode(self, qrcode_key: str) -> Dict[str, Any]:
        """轮询扫码登录状态；登录成功时自动提取 Cookie 与小号用户信息"""
        client = self._get_client()
        resp = await client.get(
            "https://passport.bilibili.com/x/passport-login/web/qrcode/poll",
            params={"qrcode_key": qrcode_key},
        )
        data = resp.json()
        d = data.get("data") or {}
        code = int(d.get("code", -1))
        msg = str(d.get("message") or "")

        if code == 86101:
            return {"status": "waiting", "code": code, "message": "等待手机 B 站扫码..."}
        if code == 86090:
            return {"status": "scanned", "code": code, "message": "已扫码，请在手机上点击确认登录"}
        if code == 86038:
            return {"status": "expired", "code": code, "message": "二维码已失效，请重新生成"}
        if code != 0:
            return {"status": "error", "code": code, "message": msg or f"扫码失败 (code={code})"}

        # 登录成功：从 Set-Cookie 与回调 URL 参数提取 SESSDATA / bili_jct / DedeUserID
        sessdata = resp.cookies.get("SESSDATA") or ""
        bili_jct = resp.cookies.get("bili_jct") or ""
        dede_uid = resp.cookies.get("DedeUserID") or ""

        cb_url = str(d.get("url") or "")
        if cb_url and (not sessdata or not bili_jct or not dede_uid):
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(cb_url).query)
            sessdata = sessdata or (qs.get("SESSDATA") or [""])[0]
            bili_jct = bili_jct or (qs.get("bili_jct") or [""])[0]
            dede_uid = dede_uid or (qs.get("DedeUserID") or [""])[0]

        cookies = self.build_cookies(sessdata, bili_jct, dede_uid)
        nav_info = await self.check_login_status(cookies)
        return {
            "status": "success",
            "code": 0,
            "message": "登录成功",
            "sessdata": sessdata,
            "bili_jct": bili_jct,
            "bot_uid": str(nav_info.get("uid") or dede_uid),
            "bot_name": str(nav_info.get("uname") or ""),
        }

    async def check_login_status(self, cookies: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
        """校验 Cookie 登录态并返回小号 UID/昵称"""
        client = self._get_client()
        resp = await client.get(
            "https://api.bilibili.com/x/web-interface/nav",
            cookies=cookies or None,
        )
        data = resp.json()
        d = data.get("data") or {}
        is_login = bool(d.get("isLogin"))
        return {
            "is_login": is_login,
            "uid": str(d.get("mid") or ""),
            "uname": str(d.get("uname") or ""),
            "face": str(d.get("face") or ""),
        }

    async def resolve_user_by_uid(
        self, uid: str, cookies: Optional[Dict[str, str]] = None
    ) -> Dict[str, Any]:
        """根据 UID 查询 B 站用户昵称（用于绑定大号时自动获取昵称）"""
        clean_uid = str(uid or "").strip()
        if not clean_uid.isdigit():
            raise BilibiliError("B站 UID 必须是纯数字", code=-400)
        res = await self._get_json(
            "https://api.bilibili.com/x/web-interface/card",
            params={"mid": clean_uid, "photo": "false"},
            cookies=cookies,
        )
        card = (res.get("data") or {}).get("card") or {}
        if not card.get("name"):
            raise BilibiliError("未查询到该 UID 对应的 B 站用户", code=-404)
        return {
            "uid": str(card.get("mid") or clean_uid),
            "name": str(card.get("name") or ""),
            "face": str(card.get("face") or ""),
            "sign": str(card.get("sign") or ""),
        }

    # ------------------------------------------------------------------
    # 视频内容抓取（热门 / 分区 / 搜索 / UP主 / 详情 / 热评）
    # ------------------------------------------------------------------
    @staticmethod
    def _normalize_video_item(item: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        bvid = str(item.get("bvid") or "").strip()
        if not bvid:
            return None
        owner = item.get("owner") or {}
        stat = item.get("stat") or {}
        raw_tag = item.get("tag")
        tags_list: List[str] = []
        if isinstance(raw_tag, str) and raw_tag.strip():
            tags_list = [t.strip() for t in raw_tag.split(",") if t.strip()]
        elif isinstance(raw_tag, list):
            tags_list = [str(t).strip() for t in raw_tag if str(t).strip()]
        return {
            "bvid": bvid,
            "aid": int(item.get("aid") or 0),
            "title": BilibiliClient._strip_html(item.get("title") or ""),
            "author": str(owner.get("name") or item.get("author") or ""),
            "author_uid": str(owner.get("mid") or item.get("mid") or ""),
            "tname": str(item.get("tname") or item.get("typename") or ""),
            "desc": str(item.get("desc") or item.get("description") or "").strip()[:300],
            "pubdate": int(item.get("pubdate") or item.get("created") or 0),
            "tags": tags_list,
            "view": int(stat.get("view") or item.get("play") or 0),
            "like": int(stat.get("like") or 0),
            "url": f"https://www.bilibili.com/video/{bvid}",
        }

    async def fetch_popular(
        self, limit: int = 15, cookies: Optional[Dict[str, str]] = None
    ) -> List[Dict[str, Any]]:
        res = await self._get_json(
            "https://api.bilibili.com/x/web-interface/popular",
            params={"ps": max(5, min(30, limit)), "pn": 1},
            cookies=cookies,
        )
        items = (res.get("data") or {}).get("list") or []
        out: List[Dict[str, Any]] = []
        for it in items[:limit]:
            norm = self._normalize_video_item(it)
            if norm:
                out.append(norm)
        return out

    async def fetch_ranking(
        self, tid: int = 0, limit: int = 15, cookies: Optional[Dict[str, str]] = None
    ) -> List[Dict[str, Any]]:
        try:
            res = await self._get_json(
                "https://api.bilibili.com/x/web-interface/ranking/v2",
                params={"rid": int(tid), "type": "all"},
                cookies=cookies,
            )
            items = (res.get("data") or {}).get("list") or []
        except BilibiliError as exc:
            # 部分子分区（如美食 211、动物圈 217）在 ranking/v2 会返回 -404，自动降级拉取该分区最新投稿或全站排行
            if exc.code == -404 and int(tid) != 0:
                logger.info(f"分区 rid={tid} 不支持 ranking/v2 (-404)，自动降级为该分区最新投稿")
                return await self.fetch_latest_videos(tid=int(tid), limit=limit, cookies=cookies)
            raise
        out: List[Dict[str, Any]] = []
        for it in items[:limit]:
            norm = self._normalize_video_item(it)
            if norm:
                out.append(norm)
        return out

    async def fetch_latest_videos(
        self, tid: int = 160, limit: int = 15, cookies: Optional[Dict[str, str]] = None
    ) -> List[Dict[str, Any]]:
        """拉取分区最新发布视频（优先 /x/web-interface/newlist，失败自动降级 dynamic/region -> popular 按发布时间排序）"""
        rid = int(tid) if int(tid or 0) > 0 else 160
        items: List[Dict[str, Any]] = []

        # 1. 优先使用分区最新投稿接口 /x/web-interface/newlist
        try:
            res = await self._get_json(
                "https://api.bilibili.com/x/web-interface/newlist",
                params={"rid": rid, "ps": max(5, min(30, limit)), "pn": 1},
                cookies=cookies,
            )
            items = (res.get("data") or {}).get("archives") or []
        except BilibiliError as exc:
            if exc.code in (-101, -111, 412, -352, -412):
                raise
            logger.info(f"newlist (rid={rid}) 返回 {exc.code}，尝试降级拉取...")

        # 2. 备用接口：/x/web-interface/dynamic/region
        if not items:
            try:
                res = await self._get_json(
                    "https://api.bilibili.com/x/web-interface/dynamic/region",
                    params={"rid": rid, "ps": max(5, min(30, limit)), "pn": 1},
                    cookies=cookies,
                )
                items = (res.get("data") or {}).get("archives") or []
            except BilibiliError as exc:
                if exc.code in (-101, -111, 412, -352, -412):
                    raise
                logger.info(f"dynamic/region (rid={rid}) 返回 {exc.code}，降级使用热门流按最新发布排序")

        # 3. 最终兜底：拉取综合热门并按 pubdate 倒序取最新视频
        if not items:
            pop = await self.fetch_popular(limit=max(20, limit), cookies=cookies)
            pop.sort(key=lambda x: int(x.get("pubdate") or 0), reverse=True)
            return pop[:limit]

        out: List[Dict[str, Any]] = []
        for it in items[:limit]:
            norm = self._normalize_video_item(it)
            if norm:
                out.append(norm)
        out.sort(key=lambda x: int(x.get("pubdate") or 0), reverse=True)
        return out

    async def search_videos(
        self,
        keyword: str,
        limit: int = 8,
        cookies: Optional[Dict[str, str]] = None,
        order: str = "totalrank",
    ) -> List[Dict[str, Any]]:
        kw = str(keyword or "").strip()
        if not kw:
            return []
        params = await self._sign_wbi(
            {"search_type": "video", "keyword": kw, "order": order or "totalrank", "page": 1},
            cookies=cookies,
        )
        res = await self._get_json(
            "https://api.bilibili.com/x/web-interface/wbi/search/type",
            params=params,
            cookies=cookies,
        )
        items = (res.get("data") or {}).get("result") or []
        out: List[Dict[str, Any]] = []
        for it in items[:limit]:
            norm = self._normalize_video_item(it)
            if norm:
                out.append(norm)
        return out

    async def fetch_video_tags(
        self, bvid: str = "", aid: int = 0, cookies: Optional[Dict[str, str]] = None
    ) -> List[str]:
        """零 Token 轻量拉取视频官方标签列表，用于刷视频前预过滤"""
        params: Dict[str, Any] = {}
        if bvid:
            params["bvid"] = bvid.strip()
        elif aid:
            params["aid"] = int(aid)
        else:
            return []
        try:
            res = await self._get_json(
                "https://api.bilibili.com/x/web-interface/view/detail/tag",
                params=params,
                cookies=cookies,
            )
            items = res.get("data") or []
            return [
                str(t.get("tag_name") or "").strip()
                for t in items
                if isinstance(t, dict) and str(t.get("tag_name") or "").strip()
            ]
        except Exception as exc:
            logger.debug(f"拉取视频标签跳过 ({bvid or aid}): {exc}")
            return []

    async def fetch_up_videos(
        self, uid: str, limit: int = 6, cookies: Optional[Dict[str, str]] = None
    ) -> List[Dict[str, Any]]:
        mid = str(uid or "").strip()
        if not mid.isdigit():
            return []
        params = await self._sign_wbi(
            {"mid": mid, "ps": max(1, min(15, limit)), "pn": 1, "order": "pubdate"},
            cookies=cookies,
        )
        res = await self._get_json(
            "https://api.bilibili.com/x/space/wbi/arc/search",
            params=params,
            cookies=cookies,
        )
        vlist = (((res.get("data") or {}).get("list") or {}).get("vlist")) or []
        out: List[Dict[str, Any]] = []
        for it in vlist[:limit]:
            norm = self._normalize_video_item(it)
            if norm:
                out.append(norm)
        return out

    async def fetch_video_detail(
        self, bvid: str = "", aid: int = 0, cookies: Optional[Dict[str, str]] = None
    ) -> Optional[Dict[str, Any]]:
        params: Dict[str, Any] = {}
        if bvid:
            params["bvid"] = bvid.strip()
        elif aid:
            params["aid"] = int(aid)
        else:
            return None
        res = await self._get_json(
            "https://api.bilibili.com/x/web-interface/view",
            params=params,
            cookies=cookies,
        )
        d = res.get("data") or {}
        norm = self._normalize_video_item(d)
        if not norm:
            return None
        norm["aid"] = int(d.get("aid") or norm["aid"])
        norm["duration"] = int(d.get("duration") or 0)
        norm["dynamic"] = str(d.get("dynamic") or "").strip()[:150]
        return norm

    async def fetch_top_comments(
        self, aid: int, limit: int = 4, cookies: Optional[Dict[str, str]] = None
    ) -> List[Dict[str, str]]:
        """拉取视频热评（失败时静默返回空列表，不影响主流程）"""
        if not aid:
            return []
        try:
            res = await self._get_json(
                "https://api.bilibili.com/x/v2/reply/main",
                params={"type": 1, "oid": int(aid), "mode": 3, "ps": max(1, min(10, limit))},
                cookies=cookies,
            )
            replies = (res.get("data") or {}).get("replies") or []
            out: List[Dict[str, str]] = []
            for r in replies[:limit]:
                member = r.get("member") or {}
                content = (r.get("content") or {}).get("message") or ""
                if content:
                    out.append({
                        "uname": str(member.get("uname") or ""),
                        "message": str(content).strip()[:160],
                    })
            return out
        except Exception as exc:
            logger.debug(f"拉取视频 {aid} 热评跳过: {exc}")
            return []

    # ------------------------------------------------------------------
    # 消息通知轮询（「回复我的」「@我的」）与评论发表/楼层回复
    # ------------------------------------------------------------------
    async def fetch_reply_messages(
        self, cookies: Dict[str, str], limit: int = 10
    ) -> List[Dict[str, Any]]:
        """获取「回复我的」消息列表"""
        if not cookies.get("SESSDATA"):
            raise BilibiliAuthError("未配置小号 SESSDATA，无法拉取「回复我的」消息", code=-101)
        res = await self._get_json(
            "https://api.bilibili.com/x/msgfeed/reply",
            params={"platform": "web", "build": 0, "mobi_app": "web"},
            cookies=cookies,
        )
        items = (res.get("data") or {}).get("items") or []
        out: List[Dict[str, Any]] = []
        for it in items[:limit]:
            user = it.get("user") or {}
            item_info = it.get("item") or {}
            # 仅处理视频评论区（business_id=1 或 type='reply'）
            business_id = int(item_info.get("business_id") or 1)
            if business_id != 1:
                continue
            aid = int(item_info.get("subject_id") or 0)
            if not aid:
                continue
            out.append({
                "msg_id": str(it.get("id") or ""),
                "msg_type": "reply_me",
                "reply_time": int(it.get("reply_time") or 0),
                "sender_uid": str(user.get("mid") or ""),
                "sender_name": str(user.get("nickname") or ""),
                "aid": aid,
                "video_title": str(item_info.get("title") or ""),
                "uri": str(item_info.get("uri") or ""),
                "root_rpid": str(item_info.get("root_id") or item_info.get("target_id") or item_info.get("source_id") or "0"),
                "parent_rpid": str(item_info.get("source_id") or "0"),
                "incoming_content": str(item_info.get("source_content") or "").strip(),
                "target_reply_content": str(item_info.get("target_reply_content") or "").strip(),
            })
        return out

    async def fetch_at_messages(
        self, cookies: Dict[str, str], limit: int = 10
    ) -> List[Dict[str, Any]]:
        """获取「@我的」消息列表"""
        if not cookies.get("SESSDATA"):
            raise BilibiliAuthError("未配置小号 SESSDATA，无法拉取「@我的」消息", code=-101)
        res = await self._get_json(
            "https://api.bilibili.com/x/msgfeed/at",
            params={"platform": "web", "build": 0, "mobi_app": "web"},
            cookies=cookies,
        )
        items = (res.get("data") or {}).get("items") or []
        out: List[Dict[str, Any]] = []
        for it in items[:limit]:
            user = it.get("user") or {}
            item_info = it.get("item") or {}
            business_id = int(item_info.get("business_id") or 1)
            if business_id != 1:
                continue
            aid = int(item_info.get("subject_id") or 0)
            if not aid:
                continue
            source_id = str(item_info.get("source_id") or "0")
            root_id = str(item_info.get("root_id") or "0")
            # 若为一级评论里 @，root_id 可能为 0，回复该评论时 root 与 parent 均为 source_id
            effective_root = root_id if root_id and root_id != "0" else source_id
            out.append({
                "msg_id": str(it.get("id") or ""),
                "msg_type": "at_me",
                "at_time": int(it.get("at_time") or 0),
                "sender_uid": str(user.get("mid") or ""),
                "sender_name": str(user.get("nickname") or ""),
                "aid": aid,
                "video_title": str(item_info.get("title") or ""),
                "uri": str(item_info.get("uri") or ""),
                "root_rpid": effective_root,
                "parent_rpid": source_id,
                "incoming_content": str(item_info.get("source_content") or "").strip(),
            })
        return out

    @staticmethod
    def _gen_b_lsid() -> str:
        hex_part = "".join(random.choice("0123456789ABCDEF") for _ in range(8))
        ts_hex = format(int(time.time() * 1000), "X")
        return f"{hex_part}_{ts_hex}"

    @staticmethod
    def _gen_web_uuid() -> str:
        u = str(uuid.uuid4()).upper()
        ms = str(int(time.time() * 1000) % 100000).zfill(5)
        return f"{u}{ms}infoc"

    async def _ensure_bili_ticket(self, csrf: str = "") -> Tuple[str, int]:
        """调用 B 站官方 GenWebTicket 接口获取实时风控票据 bili_ticket，显著降低发评被软拦截吞评概率"""
        now = int(time.time())
        if self._bili_ticket and self._bili_ticket_expires > now + 300:
            return self._bili_ticket, self._bili_ticket_expires
        try:
            hexsign = hmac.new(
                b"XgwSnGZ1p", f"ts{now}".encode("utf-8"), hashlib.sha256
            ).hexdigest()
            client = self._get_client()
            resp = await client.post(
                "https://api.bilibili.com/bapis/bilibili.api.ticket.v1.Ticket/GenWebTicket",
                params={
                    "key_id": "ec02",
                    "hexsign": hexsign,
                    "context[ts]": str(now),
                    "csrf": csrf or "",
                },
            )
            data = (resp.json().get("data") or {})
            ticket = str(data.get("ticket") or "").strip()
            ttl = int(data.get("ttl") or 259200)
            if ticket:
                self._bili_ticket = ticket
                self._bili_ticket_expires = now + ttl
        except Exception as exc:
            logger.debug(f"获取 bili_ticket 跳过: {exc}")
        return self._bili_ticket, self._bili_ticket_expires

    async def _ensure_web_fingerprints(self, csrf: str = "") -> Dict[str, str]:
        """补齐完整 Web 端浏览器指纹 Cookie（buvid3 / buvid4 / b_nut / _uuid / b_lsid / bili_ticket）"""
        now = time.time()
        if not self._uuid_cookie:
            self._uuid_cookie = self._gen_web_uuid()

        if not self._buvid3 or (now - self._buvid_updated_at >= 3600 * 24):
            client = self._get_client()
            # 1. 访问主站预热获取服务端下发的 b_nut / buvid3
            try:
                home_resp = await client.get("https://www.bilibili.com/")
                if home_resp.cookies.get("b_nut"):
                    self._b_nut = str(home_resp.cookies.get("b_nut"))
                if home_resp.cookies.get("buvid3"):
                    self._buvid3 = str(home_resp.cookies.get("buvid3"))
            except Exception as exc:
                logger.debug(f"预热 B 站主站 Cookie 跳过: {exc}")

            # 2. 调用官方指纹接口获取 buvid3 / buvid4
            try:
                resp = await client.get("https://api.bilibili.com/x/frontend/finger/spi")
                data = (resp.json().get("data") or {})
                b3 = str(data.get("b_3") or "").strip()
                b4 = str(data.get("b_4") or "").strip()
                if b3:
                    self._buvid3 = b3
                if b4:
                    self._buvid4 = b4
                self._buvid_updated_at = now
            except Exception as exc:
                logger.debug(f"获取 buvid3/buvid4 跳过: {exc}")

            if not self._b_nut:
                self._b_nut = str(int(now))

        ticket, ticket_exp = await self._ensure_bili_ticket(csrf=csrf)

        fp: Dict[str, str] = {
            "_uuid": self._uuid_cookie,
            "b_lsid": self._gen_b_lsid(),
            "b_nut": self._b_nut or str(int(now)),
        }
        if self._buvid3:
            fp["buvid3"] = self._buvid3
        if self._buvid4:
            fp["buvid4"] = self._buvid4
        if ticket:
            fp["bili_ticket"] = ticket
            fp["bili_ticket_expires"] = str(ticket_exp)
        return fp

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
        """发表评论或回复楼层 (/x/v2/reply/add)：优先使用 Playwright 真实浏览器提交，不可用时平滑降级 httpx"""
        sess = cookies.get("SESSDATA") or ""
        jct = cookies.get("bili_jct") or ""
        if not sess or not jct:
            raise BilibiliAuthError("缺少 SESSDATA 或 bili_jct，无法发表 B 站评论", code=-101)
        clean_msg = str(message or "").strip()
        if not clean_msg:
            raise BilibiliError("评论内容不能为空", code=-400)

        # 优先路径：Playwright 真实浏览器（Chrome -> Edge -> Chromium）
        if self._browser_poster.is_available():
            try:
                pw_res = await self._browser_poster.post_comment(
                    aid=aid,
                    message=clean_msg,
                    cookies=cookies,
                    root=root,
                    parent=parent,
                    at_name_to_mid=at_name_to_mid,
                    bvid=bvid,
                )
                http_status = int(pw_res.get("http_status") or 0)
                data = pw_res.get("json")
                if http_status == 412:
                    raise BilibiliRiskError("B站返回 HTTP 412 风控拦截", code=412)
                if isinstance(data, dict):
                    code = int(data.get("code", 0))
                    msg = str(data.get("message") or data.get("msg") or "")
                    if code == 0:
                        d = data.get("data") or {}
                        reply_obj = d.get("reply") or {}
                        members = (reply_obj.get("content") or {}).get("members") or []
                        at_mids = [str(m.get("mid")) for m in members if isinstance(m, dict) and m.get("mid")]
                        rpid = str(d.get("rpid") or d.get("rpid_str") or "")
                        logger.info(
                            f"[BilibiliClient][Browser] 评论已提交 aid={aid} bvid={bvid} rpid={rpid} "
                            f"ui_submit={pw_res.get('ui_submit')} at_recognized_mids={at_mids} toast={d.get('success_toast') or ''}"
                        )
                        return {
                            "rpid": rpid,
                            "success_toast": str(d.get("success_toast") or ""),
                            "at_mids": at_mids,
                            "via": "browser",
                        }
                    if code in (-101, -111):
                        raise BilibiliAuthError(f"B站登录凭证失效 (code={code}: {msg})", code=code)
                    if code in (-352, -412, -799, 12015, 12025, 12051):
                        raise BilibiliRiskError(f"B站风控或频率限制 (code={code}: {msg})", code=code)
                    raise BilibiliError(f"B站接口报错 (code={code}: {msg})", code=code)
            except (BilibiliAuthError, BilibiliRiskError, BilibiliError):
                raise
            except Exception as bw_exc:
                # 当已安装 playwright 时，不再静默降级到容易被 B 站吞评的裸 httpx，直接报错并避免浪费冷却时间
                raise BilibiliError(f"真实浏览器发评未完成（已阻止降级裸接口防吞评）: {bw_exc}", code=-503) from bw_exc

        # 降级路径：纯 httpx（含完整 Web 指纹与 bili_ticket）
        fp_cookies = await self._ensure_web_fingerprints(csrf=jct)
        send_cookies = dict(fp_cookies)
        send_cookies.update(cookies)

        video_ref = (
            f"https://www.bilibili.com/video/{bvid.strip()}/"
            if bvid and bvid.strip()
            else f"https://www.bilibili.com/video/av{int(aid)}/"
        )
        extra_headers = {
            "Referer": video_ref,
            "Origin": "https://www.bilibili.com",
            "Sec-Fetch-Site": "same-site",
            "Sec-Fetch-Mode": "cors",
            "Sec-Fetch-Dest": "empty",
        }

        form: Dict[str, Any] = {
            "type": 1,
            "oid": int(aid),
            "message": clean_msg[:500],
            "plat": 1,
            "csrf": jct,
            "gaia_source": "main_web",
            "statistics": '{"appId":100,"platform":5}',
        }
        if int(root or 0) > 0:
            form["root"] = int(root)
        if int(parent or 0) > 0:
            form["parent"] = int(parent)
        if at_name_to_mid:
            form["at_name_to_mid"] = json.dumps(
                at_name_to_mid, ensure_ascii=False, separators=(",", ":")
            )

        res = await self._post_form_json(
            "https://api.bilibili.com/x/v2/reply/add",
            form=form,
            cookies=send_cookies,
            extra_headers=extra_headers,
        )
        d = res.get("data") or {}
        reply_obj = d.get("reply") or {}
        members = (reply_obj.get("content") or {}).get("members") or []
        at_mids = [str(m.get("mid")) for m in members if isinstance(m, dict) and m.get("mid")]
        rpid = str(d.get("rpid") or d.get("rpid_str") or "")
        logger.info(
            f"[BilibiliClient][httpx] 评论已提交 aid={aid} bvid={bvid} rpid={rpid} "
            f"at_recognized_mids={at_mids} toast={d.get('success_toast') or ''}"
        )
        return {
            "rpid": rpid,
            "success_toast": str(d.get("success_toast") or ""),
            "at_mids": at_mids,
            "via": "httpx",
        }
