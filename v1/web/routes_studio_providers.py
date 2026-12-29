"""
角色工坊 - 多服务商 API Key 管理、模型目录拉取与热切换路由
前缀挂载于 /api/studio 下 -> /api/studio/providers/*
"""

import re
import time
import logging
from typing import Any, Dict, List
import httpx
from fastapi import APIRouter, Body, HTTPException
from config import config
from llm.client import llm_client
from web.studio_context import studio_db

logger = logging.getLogger("chatbot.studio.providers")
router = APIRouter()

PROVIDER_ID_RE = re.compile(r"^[a-z][a-z0-9_-]{1,47}$")


def _sync_active_to_config(active_provider: Dict[str, Any]):
    """将当前激活的服务商同步到 config.json 内存与落盘，保障旧模块兜底一致性"""
    if not active_provider:
        return
    try:
        config.update_section(
            "ai",
            {
                "provider": "openai",
                "api_url": active_provider.get("base_url") or "https://api.deepseek.com/v1",
                "api_key": active_provider.get("api_key") or "",
                "model": active_provider.get("default_model") or "deepseek-chat",
                "protocol": active_provider.get("protocol") or "openai_chat",
            },
        )
    except Exception as exc:
        logger.warning(f"同步激活服务商到 config.json 失败: {exc}")


@router.get("/providers")
async def list_providers():
    providers = await studio_db.get_llm_providers(include_secret=False)
    active = next((p for p in providers if p.get("is_active")), None)
    return {
        "status": "ok",
        "providers": providers,
        "active_provider_id": active["id"] if active else "",
        "active_model": active["default_model"] if active else "",
    }


@router.post("/providers/save")
async def save_provider(payload: Dict[str, Any] = Body(...)):
    pid = str(payload.get("id") or "").strip().lower()
    if not pid or not PROVIDER_ID_RE.match(pid):
        raise HTTPException(
            status_code=400,
            detail="Provider ID 必须以小写字母开头，仅含小写字母、数字、下划线或连字符（2~48位）",
        )
    name = str(payload.get("name") or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="显示名称不能为空")
    base_url = str(payload.get("base_url") or "").strip()
    if not base_url:
        raise HTTPException(status_code=400, detail="API 地址 (Base URL) 不能为空")

    saved = await studio_db.save_llm_provider(payload)

    # 若当前保存的正是激活服务商，立即热同步到全局配置；同时清路由缓存让多模态等变更即刻生效
    if saved.get("is_active"):
        full_active = await studio_db.get_llm_provider(pid, include_secret=True)
        if full_active:
            _sync_active_to_config(full_active)
    try:
        from web.studio_context import group_router
        from engine.character_router import character_router
        group_router.invalidate_cache()
        character_router.clear_cache()
    except Exception:
        pass

    return {
        "status": "ok",
        "message": f"服务商【{saved.get('name', pid)}】配置已保存",
        "provider": saved,
    }


@router.post("/providers/delete")
async def delete_provider(payload: Dict[str, Any] = Body(...)):
    pid = str(payload.get("id") or "").strip()
    if not pid:
        raise HTTPException(status_code=400, detail="缺少服务商 id")
    try:
        ok = await studio_db.delete_llm_provider(pid)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not ok:
        raise HTTPException(status_code=404, detail="未找到对应服务商")

    active = await studio_db.get_active_llm_provider(include_secret=True)
    if active:
        _sync_active_to_config(active)
    return {"status": "ok", "message": "已删除模型服务商"}


@router.post("/providers/activate")
async def activate_provider(payload: Dict[str, Any] = Body(...)):
    pid = str(payload.get("id") or "").strip()
    default_model = payload.get("default_model")
    if not pid:
        raise HTTPException(status_code=400, detail="缺少服务商 id")

    active = await studio_db.activate_llm_provider(pid, default_model=default_model)
    if not active:
        raise HTTPException(status_code=404, detail="未找到对应服务商")

    _sync_active_to_config(active)
    safe_view = await studio_db.get_llm_provider(pid, include_secret=False)
    return {
        "status": "ok",
        "message": f"已热切换至【{active['name']}】({active.get('default_model') or '默认模型'})，下一条消息立即生效！",
        "provider": safe_view,
    }


@router.post("/providers/bind_character")
async def bind_character_provider(payload: Dict[str, Any] = Body(...)):
    """在角色设置页内一键为当前角色热切换服务商与模型"""
    char_id = payload.get("character_id")
    pid = str(payload.get("provider_id") or "").strip()
    model = str(payload.get("model") or "").strip()
    if not char_id or not pid:
        raise HTTPException(status_code=400, detail="缺少 character_id 或 provider_id")

    updated_char = await studio_db.bind_character_provider(int(char_id), pid, model=model or None)
    if not updated_char:
        raise HTTPException(status_code=404, detail="未找到对应角色或服务商")

    # 同步刷新路由缓存，保证下一条 QQ 消息立即生效
    try:
        from web.studio_context import group_router
        from engine.character_router import character_router
        group_router.invalidate_cache()
        character_router.clear_cache()
    except Exception:
        pass

    provider_info = await studio_db.get_llm_provider(pid, include_secret=False)
    return {
        "status": "ok",
        "message": f"已为【{updated_char['name']}】热切换至【{provider_info['name']}】({updated_char['llm_model']})，立即生效！",
        "character": updated_char,
        "provider": provider_info,
    }


@router.post("/providers/reset_models")
async def reset_provider_models(payload: Dict[str, Any] = Body(...)):
    pid = str(payload.get("id") or "").strip()
    updated = await studio_db.reset_builtin_provider_models(pid)
    if not updated:
        raise HTTPException(status_code=400, detail="仅内置提供商支持恢复默认模型目录")
    return {"status": "ok", "message": "已恢复默认模型目录", "provider": updated}


@router.post("/providers/fetch_models")
async def fetch_provider_models(payload: Dict[str, Any] = Body(...)):
    """后端代理拉取服务商 /models 列表，解决浏览器跨域问题"""
    pid = str(payload.get("id") or "").strip()
    base_url = str(payload.get("base_url") or "").strip().rstrip("/")
    api_key = str(payload.get("api_key") or "").strip()
    protocol = str(payload.get("protocol") or "openai_chat").strip()

    if pid:
        stored = await studio_db.get_llm_provider(pid, include_secret=True)
        if stored:
            if not base_url:
                base_url = stored.get("base_url") or ""
            if not api_key:
                api_key = stored.get("api_key") or ""
            if not payload.get("protocol"):
                protocol = stored.get("protocol") or "openai_chat"

    if not base_url:
        raise HTTPException(status_code=400, detail="请先填写 API 地址 (Base URL)")

    # 规范化 models 接口地址
    clean_url = base_url.rstrip("/")
    for suffix in ("/chat/completions", "/responses", "/messages"):
        if clean_url.endswith(suffix):
            clean_url = clean_url[: -len(suffix)]
            break
    if clean_url.endswith("/v1") or re.search(r"/v\d+$", clean_url):
        models_url = f"{clean_url}/models"
    else:
        models_url = f"{clean_url}/v1/models"

    headers: Dict[str, str] = {"Accept": "application/json"}
    if protocol == "anthropic":
        if api_key:
            headers["x-api-key"] = api_key
        headers["anthropic-version"] = "2023-06-01"
    else:
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.get(models_url, headers=headers)
            if resp.status_code != 200:
                raise HTTPException(
                    status_code=502,
                    detail=f"获取模型列表失败 (HTTP {resp.status_code}): {resp.text[:200]}",
                )
            body = resp.json()
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"连接 {models_url} 失败: {exc}")

    raw_list = body.get("data") if isinstance(body, dict) else body
    if not isinstance(raw_list, list):
        raw_list = body.get("models", []) if isinstance(body, dict) else []

    models: List[Dict[str, str]] = []
    seen = set()
    for item in raw_list:
        if isinstance(item, str):
            mid, mname = item.strip(), item.strip()
        elif isinstance(item, dict):
            mid = str(item.get("id") or item.get("name") or "").strip()
            mname = str(item.get("display_name") or item.get("name") or mid).strip()
        else:
            continue
        if mid and mid not in seen:
            seen.add(mid)
            models.append({"id": mid, "name": mname or mid})

    return {
        "status": "ok",
        "count": len(models),
        "models": models,
        "endpoint": models_url,
    }


@router.post("/providers/test")
async def test_provider_connection(payload: Dict[str, Any] = Body(...)):
    pid = str(payload.get("id") or "").strip()
    base_url = str(payload.get("base_url") or "").strip()
    api_key = str(payload.get("api_key") or "").strip()
    protocol = str(payload.get("protocol") or "openai_chat").strip()
    model = str(payload.get("model") or "").strip()

    if pid:
        stored = await studio_db.get_llm_provider(pid, include_secret=True)
        if stored:
            base_url = base_url or stored.get("base_url") or ""
            api_key = api_key or stored.get("api_key") or ""
            protocol = payload.get("protocol") or stored.get("protocol") or "openai_chat"
            model = model or stored.get("default_model") or ""

    if not base_url or not model:
        raise HTTPException(status_code=400, detail="请先配置 API 地址和至少一个模型名称")

    t0 = time.time()
    try:
        reply = await llm_client.call_cloud(
            api_url=base_url,
            api_key=api_key,
            model=model,
            protocol=protocol,
            system_prompt="你是一个连通性测试助手。",
            contexts=[],
            prompt="请简短回复“连通成功”四个字。",
            temperature=0.1,
            max_tokens=32,
        )
        latency_ms = int((time.time() - t0) * 1000)
        return {
            "status": "ok",
            "latency_ms": latency_ms,
            "model": model,
            "protocol": protocol,
            "reply": reply or "连通成功",
        }
    except Exception as exc:
        latency_ms = int((time.time() - t0) * 1000)
        return {
            "status": "error",
            "latency_ms": latency_ms,
            "model": model,
            "protocol": protocol,
            "detail": str(exc),
        }
