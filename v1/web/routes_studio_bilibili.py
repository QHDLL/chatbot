"""
角色工坊 — 自动刷哔哩哔哩（B站）Web API 路由
提供：
- 配置与实时运行状态（含今日 Token 消耗进度与停刷状态）
- B 站小号扫码登录（生成二维码 / 轮询绑定 Cookie）
- 绑定 B 站大号 UID 自动解析昵称
- 手动立即刷站 / 立即轮询评论与 @ 消息
- 重置今日 Token 额度（「归还手机 / 补充流量」）
- 刷站见闻日志与互动记录查询/清理
"""

from typing import Any, Dict, Optional
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from engine.bilibili_client import BILIBILI_PARTITIONS, BilibiliError
from web.studio_context import studio_db, bilibili_client, bilibili_surfer

router = APIRouter(prefix="/bilibili", tags=["studio-bilibili"])


class BilibiliConfigPayload(BaseModel):
    enabled: Optional[int] = None
    dry_run: Optional[int] = None
    bot_uid: Optional[str] = None
    bot_name: Optional[str] = None
    cookie_sessdata: Optional[str] = None
    cookie_bili_jct: Optional[str] = None
    clear_cookie: Optional[bool] = None
    master_bili_uid: Optional[str] = None
    master_bili_name: Optional[str] = None
    bili_master_callname: Optional[str] = None
    interval_minutes: Optional[int] = None
    jitter_minutes: Optional[int] = None
    poll_interval_seconds: Optional[int] = None
    sources: Optional[list] = None
    interest_keywords: Optional[list] = None
    preferred_tids: Optional[list] = None
    follow_uids: Optional[list] = None
    max_videos_per_run: Optional[int] = None
    comment_min_score: Optional[int] = None
    at_master_on_comment: Optional[int] = None
    reply_others_enabled: Optional[int] = None
    reply_master_at_enabled: Optional[int] = None
    daily_comment_limit: Optional[int] = None
    daily_reply_limit: Optional[int] = None
    max_thread_turns_per_user: Optional[int] = None
    comment_cooldown_minutes: Optional[int] = None
    daily_token_limit: Optional[int] = None
    quota_persona_mode: Optional[str] = None
    quota_persona_custom: Optional[str] = None
    notify_qq_on_quota_exhausted: Optional[int] = None
    max_video_age_days: Optional[int] = None
    strict_tag_filter: Optional[int] = None
    llm_max_tokens: Optional[int] = None
    respect_sleep: Optional[int] = None
    inject_to_prompt: Optional[int] = None
    qq_sync_share_enabled: Optional[int] = None


class ResolveMasterPayload(BaseModel):
    uid: str
    char_id: Optional[int] = None


@router.get("/partitions")
async def get_partitions():
    return {"partitions": BILIBILI_PARTITIONS}


@router.get("/config/{char_id}")
async def get_bilibili_config(char_id: int):
    cfg = await studio_db.get_bilibili_config(char_id, include_secret=False)
    usage = await studio_db.get_bilibili_daily_usage(char_id)
    today_comments = await studio_db.count_today_bilibili_comments(char_id)
    today_stranger_replies = await studio_db.count_today_stranger_replies(char_id)
    runtime = bilibili_surfer.get_runtime_status(char_id)

    limit = int(cfg.get("daily_token_limit") or 0)
    used = int(usage.get("total_tokens") or 0)
    remain = max(0, limit - used) if limit > 0 else None
    pct = min(100.0, round((used / limit) * 100.0, 1)) if limit > 0 else 0.0

    return {
        "config": cfg,
        "usage": {
            **usage,
            "daily_token_limit": limit,
            "remaining_tokens": remain,
            "usage_percent": pct,
            "today_comments": today_comments,
            "today_stranger_replies": today_stranger_replies,
        },
        "runtime": runtime,
        "partitions": BILIBILI_PARTITIONS,
    }


@router.put("/config/{char_id}")
async def update_bilibili_config(char_id: int, payload: BilibiliConfigPayload):
    data = payload.model_dump(exclude_none=True)
    # 若用户手动填了 Cookie，顺手校验并补全小号 UID/昵称
    if data.get("cookie_sessdata") and not data.get("clear_cookie"):
        try:
            cookies = bilibili_client.build_cookies(
                data.get("cookie_sessdata", ""),
                data.get("cookie_bili_jct", ""),
            )
            info = await bilibili_client.check_login_status(cookies)
            if info.get("is_login"):
                data["bot_uid"] = info.get("uid") or data.get("bot_uid") or ""
                data["bot_name"] = info.get("uname") or data.get("bot_name") or ""
                bilibili_surfer.clear_error_state(char_id)
        except Exception:
            pass

    saved = await studio_db.upsert_bilibili_config(char_id, data)
    if data.get("clear_cookie") or data.get("enabled") == 1:
        bilibili_surfer.clear_error_state(char_id)
    usage = await studio_db.get_bilibili_daily_usage(char_id)
    return {"status": "ok", "config": saved, "usage": usage}


@router.post("/quota/reset/{char_id}")
async def reset_daily_quota(char_id: int):
    """重置当日刷站 Token 消耗与停刷状态（面板「归还手机 / 补充流量」）"""
    usage = await studio_db.reset_bilibili_daily_usage(char_id)
    bilibili_surfer.clear_error_state(char_id)
    return {"status": "ok", "message": "已重置今日刷站额度，角色可以继续刷 B 站啦！", "usage": usage}


@router.post("/qrcode/generate")
async def generate_login_qrcode():
    try:
        res = await bilibili_client.generate_qrcode()
        return {"status": "ok", **res}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"生成 B 站登录二维码失败：{exc}")


@router.get("/qrcode/poll")
async def poll_login_qrcode(
    qrcode_key: str = Query(..., min_length=4),
    char_id: int = Query(...),
):
    try:
        res = await bilibili_client.poll_qrcode(qrcode_key)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"轮询扫码状态失败：{exc}")

    if res.get("status") == "success":
        await studio_db.upsert_bilibili_config(
            char_id,
            {
                "cookie_sessdata": res.get("sessdata", ""),
                "cookie_bili_jct": res.get("bili_jct", ""),
                "bot_uid": res.get("bot_uid", ""),
                "bot_name": res.get("bot_name", ""),
            },
        )
        bilibili_surfer.clear_error_state(char_id)
        return {
            "status": "success",
            "message": f"扫码登录成功！已绑定小号：{res.get('bot_name')} (UID: {res.get('bot_uid')})",
            "bot_uid": res.get("bot_uid", ""),
            "bot_name": res.get("bot_name", ""),
        }
    return {
        "status": res.get("status", "waiting"),
        "code": res.get("code", -1),
        "message": res.get("message", ""),
    }


@router.post("/resolve-master")
async def resolve_master_user(payload: ResolveMasterPayload):
    cookies = None
    if payload.char_id:
        cfg = await studio_db.get_bilibili_config(payload.char_id, include_secret=True)
        cookies = bilibili_client.build_cookies(
            cfg.get("cookie_sessdata", ""),
            cfg.get("cookie_bili_jct", ""),
            cfg.get("bot_uid", ""),
        )
    try:
        user = await bilibili_client.resolve_user_by_uid(payload.uid, cookies=cookies)
        return {"status": "ok", "user": user}
    except BilibiliError as exc:
        raise HTTPException(status_code=400, detail=exc.message)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"查询 B 站大号失败：{exc}")


@router.post("/run-surf/{char_id}")
async def trigger_surf_once(char_id: int):
    res = await bilibili_surfer.run_surf_once(char_id, manual=True)
    return res


@router.post("/run-poll/{char_id}")
async def trigger_poll_once(char_id: int):
    res = await bilibili_surfer.run_poll_once(char_id, manual=True)
    return res


@router.get("/logs/{char_id}")
async def list_bilibili_logs(char_id: int, limit: int = Query(30, ge=1, le=200)):
    logs = await studio_db.get_bilibili_logs(char_id, limit=limit)
    return {"logs": logs}


@router.delete("/logs/{log_id}")
async def remove_bilibili_log(log_id: int):
    ok = await studio_db.delete_bilibili_log(log_id)
    return {"status": "ok", "deleted": ok}


@router.delete("/logs/clear/{char_id}")
async def clear_bilibili_logs(char_id: int):
    count = await studio_db.clear_bilibili_logs(char_id)
    return {"status": "ok", "deleted_count": count}


@router.get("/interactions/{char_id}")
async def list_bilibili_interactions(char_id: int, limit: int = Query(30, ge=1, le=200)):
    items = await studio_db.get_bilibili_interactions(char_id, limit=limit)
    return {"interactions": items}


@router.delete("/interactions/{interaction_id}")
async def remove_bilibili_interaction(interaction_id: int):
    ok = await studio_db.delete_bilibili_interaction(interaction_id)
    return {"status": "ok", "deleted": ok}


@router.delete("/interactions/clear/{char_id}")
async def clear_bilibili_interactions(char_id: int):
    count = await studio_db.clear_bilibili_interactions(char_id)
    return {"status": "ok", "deleted_count": count}
