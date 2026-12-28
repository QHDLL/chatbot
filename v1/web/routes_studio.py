"""
角色工坊 Character Studio 核心聚合路由
"""

from datetime import datetime
from fastapi import APIRouter
from database.embeddings import check_ollama_status
from web.studio_context import studio_db
from web.routes_studio_characters import router as chars_router
from web.routes_studio_cognition import router as cog_router
from web.routes_studio_dispatch import router as dispatch_router
from web.routes_studio_providers import router as providers_router
from web.routes_studio_bilibili import router as bilibili_router

router = APIRouter(prefix="/api/studio", tags=["studio"])

# 挂载子模块路由
router.include_router(chars_router)
router.include_router(cog_router)
router.include_router(dispatch_router)
router.include_router(providers_router)
router.include_router(bilibili_router)


@router.get("/ping")
async def studio_ping():
    cfg = await studio_db.get_ollama_settings()
    host = cfg.get("ollama_host", "http://localhost:11434")
    model = cfg.get("embedding_model", "bge-m3:latest")
    ollama_status = await check_ollama_status(host, model)
    characters = await studio_db.get_characters()
    return {
        "status": "ok",
        "system": "v1_character_studio",
        "version": "2.0.0",
        "server_time": datetime.now().isoformat(),
        "character_count": len(characters),
        "ollama_host": host,
        "embedding_model": model,
        "ollama": ollama_status,
    }
