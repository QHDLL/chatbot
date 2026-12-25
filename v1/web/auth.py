"""
Web 管理后台认证中间件
"""

import time
import jwt
from fastapi import HTTPException, Header, Depends
from config import config

JWT_SECRET = "chatbot_web_secret_key"
JWT_ALGORITHM = "HS256"


def create_token() -> str:
    payload = {"sub": "admin", "exp": time.time() + 86400 * 7}  # 7 天有效
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)


def verify_token(authorization: str = Header(None)) -> bool:
    # 简易模式：如果没开密码保护，直接放行
    web_pwd = config.get("web", "password")
    if not web_pwd:
        return True

    if not authorization:
        raise HTTPException(status_code=401, detail="未提供认证 Token")

    token = authorization.replace("Bearer ", "").strip()
    try:
        jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
        return True
    except Exception:
        raise HTTPException(status_code=401, detail="Token 已过期或无效")
