"""
FastAPI Web 服务入口与路由挂载
"""

from pathlib import Path
from fastapi import FastAPI, HTTPException, Body
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from fastapi.middleware.cors import CORSMiddleware
from config import config
from web.auth import create_token
from web.routes_studio import router as studio_router
from fastapi.responses import Response

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
DATA_DIR = Path(__file__).resolve().parent.parent / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)
UPLOADS_DIR = DATA_DIR / "uploads"
UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
(UPLOADS_DIR / "emojis").mkdir(parents=True, exist_ok=True)



def create_app() -> FastAPI:
    app = FastAPI(title="角色工坊 · Character Studio", version="2.0.0")

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # 登录接口 (兼容 /api/login 与 /api/auth/login)
    @app.post("/api/login")
    @app.post("/api/auth/login")
    async def login(payload: dict = Body(...)):
        pwd = payload.get("password", "")
        expected = config.get("web", "password")
        if not expected or pwd == expected:
            token = create_token()
            return {"success": True, "status": "ok", "token": token}
        raise HTTPException(status_code=401, detail="管理密码错误")

    # 挂载角色工坊 Character Studio 核心路由
    app.include_router(studio_router)

    no_cache_headers = {"Cache-Control": "no-cache, no-store, must-revalidate", "Pragma": "no-cache"}

    # 根路由与静态前端主页
    @app.get("/")
    async def index():
        return FileResponse(str(STATIC_DIR / "index.html"), headers=no_cache_headers)

    @app.get("/style.css")
    async def root_style_css():
        return FileResponse(str(STATIC_DIR / "style.css"), media_type="text/css", headers=no_cache_headers)

    @app.get("/app.js")
    async def root_app_js():
        return FileResponse(str(STATIC_DIR / "app.js"), media_type="application/javascript", headers=no_cache_headers)

    @app.get("/api/plugin/page/bridge-sdk.js")
    async def bridge_sdk_mock():
        return Response(content="// Standalone Native Mode\nwindow.AstrBotPluginPage = null;\n", media_type="application/javascript")

    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
    app.mount("/uploads", StaticFiles(directory=str(UPLOADS_DIR)), name="uploads")
    app.mount("/data", StaticFiles(directory=str(DATA_DIR)), name="data")

    return app
