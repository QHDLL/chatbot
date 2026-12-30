"""
角色工坊 - 双擎认知记忆、Ollama模型探针、七维情绪阻尼、避坑铁律与关键词路由
"""

import time
from datetime import datetime
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Body, HTTPException, Query, Request
from database.embeddings import check_ollama_status, compute_hybrid_score
from web.studio_context import (
    studio_db,
    state_machine,
    memory_engine,
    prompt_assembler,
)

router = APIRouter()


@router.get("/ollama/status")
@router.post("/ollama/status")
async def get_ollama_status(request: Request, payload: Optional[Dict[str, Any]] = None):
    host = None
    model = None
    if request.query_params:
        host = request.query_params.get("host")
        model = request.query_params.get("model")
    if not host and payload:
        host = payload.get("host")
        model = payload.get("model")

    saved_cfg = await studio_db.get_ollama_settings()
    target_host = host.strip() if host else saved_cfg.get("ollama_host", "http://localhost:11434")
    target_model = model.strip() if model else saved_cfg.get("embedding_model", "bge-m3:latest")

    status = await check_ollama_status(target_host, target_model)
    return {
        "status": "success",
        "host": target_host,
        "embedding_model": target_model,
        "chat_model": saved_cfg.get("chat_model", "deepseek-r1:8b"),
        "available": status.get("available", False),
        "has_model": status.get("has_model", False),
        "dimension": status.get("dimension", 0),
        "models": status.get("models", []),
        "message": status.get("message", ""),
    }


@router.post("/ollama/save")
async def save_ollama_config(payload: Dict[str, Any] = Body(...)):
    host = payload.get("host", "http://localhost:11434").strip().rstrip("/")
    embedding_model = payload.get("embedding_model", "bge-m3:latest").strip()
    chat_model = payload.get("chat_model", "deepseek-r1:8b").strip()

    await studio_db.save_ollama_settings(host, embedding_model, chat_model)
    memory_engine.ollama_host = host
    memory_engine.embedding_model = embedding_model

    probe = await check_ollama_status(host, embedding_model)
    return {
        "status": "success",
        "message": "Ollama 双擎配置已成功保存并立即生效！",
        "probe": probe,
    }


@router.get("/memories")
async def get_memories(character_id: int = Query(...), user_id: Optional[str] = Query(None)):
    memories = await studio_db.get_memory_episodes(character_id, user_id)
    enriched = []
    for m in memories:
        raw_created = m.get("created_at")
        try:
            if isinstance(raw_created, (int, float)):
                created_ts = float(raw_created)
            elif isinstance(raw_created, str) and raw_created:
                created_ts = datetime.fromisoformat(raw_created.replace("Z", "+00:00")).timestamp()
            else:
                created_ts = time.time()
        except Exception:
            created_ts = time.time()

        delta_days = max(0.0, (time.time() - created_ts) / 86400.0)
        score_dict = compute_hybrid_score(
            semantic_sim=1.0,
            delta_days=delta_days,
            half_life_days=30.0,
            importance=m.get("importance", 1.0),
            rebound_count=m.get("rebound_count", 0),
            is_permanent=bool(m.get("is_permanent", 0)),
        )
        final_score = score_dict.get("final_score", 1.0) if isinstance(score_dict, dict) else score_dict
        d = dict(m)
        d["freshness_percent"] = int(min(1.0, max(0.0, final_score)) * 100)
        d["delta_days"] = round(delta_days, 1)
        d["has_vector"] = bool(m.get("embedding"))
        enriched.append(d)
    return enriched


@router.post("/memories/add")
async def add_memory(payload: Dict[str, Any] = Body(...)):
    char_id = payload.get("character_id")
    user_id = payload.get("user_id", "default_user")
    event = payload.get("summary") or payload.get("event")
    if not char_id or not event:
        raise HTTPException(status_code=400, detail="缺少 character_id 或 event/summary")

    subjective_feeling = payload.get("inner_thought", "") or payload.get("subjective_feeling", "")
    importance = float(payload.get("importance", 1.0))
    is_permanent = bool(payload.get("is_permanent", False))

    mem_id = await memory_engine.store_new_memory(
        character_id=int(char_id),
        user_id=user_id,
        event=event,
        subjective_feeling=subjective_feeling,
        importance=importance,
        is_permanent=is_permanent,
    )
    return {"status": "success", "id": mem_id}


@router.post("/memories/toggle_permanent")
async def toggle_permanent_memory(payload: Dict[str, Any] = Body(...)):
    mem_id = payload.get("id")
    is_perm = 1 if payload.get("is_permanent") else 0
    if not mem_id:
        raise HTTPException(status_code=400, detail="缺少记忆ID")
    await studio_db.toggle_memory_permanent(int(mem_id), is_perm)
    return {"status": "success", "is_permanent": is_perm}


@router.post("/memories/rebound")
async def rebound_memory(payload: Dict[str, Any] = Body(...)):
    mem_id = payload.get("id")
    if not mem_id:
        raise HTTPException(status_code=400, detail="缺少记忆ID")
    await studio_db.rebound_memory(int(mem_id))
    return {"status": "success", "message": "记忆已唤醒，鲜活度已刷新"}


@router.post("/memories/delete")
async def delete_memory(payload: Dict[str, Any] = Body(...)):
    mem_id = payload.get("id")
    if not mem_id:
        raise HTTPException(status_code=400, detail="缺少记忆ID")
    await studio_db.delete_memory_episode(int(mem_id))
    return {"status": "success", "message": "记忆切片已精准抹除"}


@router.get("/mood")
async def get_mood(character_id: int = Query(...)):
    return await state_machine.get_or_init_mood(character_id)


@router.post("/mood/update")
async def update_mood(payload: Dict[str, Any] = Body(...)):
    char_id = payload.get("character_id")
    if not char_id:
        raise HTTPException(status_code=400, detail="缺少 character_id")
    await studio_db.update_mood(int(char_id), payload)
    return {"status": "success", "message": "情绪与四道闸阻尼参数已保存"}


@router.get("/corrections")
async def get_corrections(character_id: Optional[int] = Query(0)):
    return await studio_db.get_persona_corrections(character_id or 0)


@router.post("/corrections/add")
async def add_correction(payload: Dict[str, Any] = Body(...)):
    feedback = payload.get("human_feedback", "").strip()
    if not feedback:
        raise HTTPException(status_code=400, detail="纠偏意见/红线不能为空")
    char_id = int(payload.get("character_id", 0))
    scene_trigger = payload.get("scene_trigger", "").strip()
    bad_reply = payload.get("bad_reply", "").strip()
    good_example = payload.get("good_example", "").strip()
    new_id = await studio_db.add_persona_correction(char_id, feedback, scene_trigger, bad_reply, good_example)
    return {"status": "success", "id": new_id, "message": "已成功录入避坑铁律知识库！"}


@router.post("/corrections/delete")
async def delete_correction(payload: Dict[str, Any] = Body(...)):
    corr_id = payload.get("id")
    if not corr_id:
        raise HTTPException(status_code=400, detail="缺少条目ID")
    await studio_db.delete_persona_correction(int(corr_id))
    return {"status": "success", "message": "已从避坑知识库中删除"}


@router.get("/keywords")
async def get_keywords():
    return await studio_db.get_keywords()


@router.post("/keywords/save")
async def save_keyword(payload: Dict[str, Any] = Body(...)):
    if not payload.get("keyword"):
        raise HTTPException(status_code=400, detail="关键词不能为空")
    try:
        kw_id = await studio_db.save_keyword(payload)
    except Exception as exc:
        if "UNIQUE constraint failed" in str(exc):
            raise HTTPException(status_code=400, detail="该关键词规则已存在，请直接编辑原规则")
        raise
    return {"status": "success", "id": kw_id, "message": "快捷关键词规则已保存"}


@router.post("/keywords/delete")
async def delete_keyword(payload: Dict[str, Any] = Body(...)):
    kw_id = payload.get("id")
    if not kw_id:
        raise HTTPException(status_code=400, detail="缺少关键词ID")
    await studio_db.delete_keyword(int(kw_id))
    return {"status": "success", "message": "已删除关键词规则"}
