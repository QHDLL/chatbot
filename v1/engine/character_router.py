"""
会话角色路由引擎
- 根据群号或私聊 QQ 号检索专属绑定的角色
- 若未专门绑定，则路由到全局默认角色
"""

import logging
from typing import Any, Dict, Optional
from database.studio_db import StudioDatabase
from engine.group_router import GroupRouter
from database.repo_characters import characters_repo

logger = logging.getLogger("chatbot.character_router")


class CharacterRouter:
    """角色路由器"""

    def __init__(self):
        self._cache: Dict[str, Dict[str, Any]] = {}
        self._db = StudioDatabase()
        self._group_router = GroupRouter(self._db)

    def get_session_id(self, user_id: int, group_id: Optional[int] = None) -> str:
        if group_id:
            return f"group_{group_id}"
        return f"private_{user_id}"

    async def get_active_character(self, session_id: str) -> Dict[str, Any]:
        """获取当前会话生效角色配置 (优先读取群路由与工作室独立大模型配置)"""
        char = None
        try:
            char = await self._group_router.get_character_for_session(session_id)
        except Exception as e:
            logger.warning(f"group_router get_character_for_session failed, falling back: {e}")

        if not char:
            char = await characters_repo.get_character_for_session(session_id)

        if not char:
            char = {
                "id": 0,
                "name": "智能助手",
                "avatar": "",
                "persona_system": "你是一个友好自然的智能助手。回复简洁得体。",
                "friend_buffer_seconds": 3.0,
                "reply_throttle_seconds": 1.0,
                "enable_multi_message": 1,
                "max_split_messages": 3,
                "split_delay_seconds": 0.8,
                "split_max_chars": 40
            }
        return char

    def clear_cache(self):
        self._cache.clear()
        try:
            self._group_router.invalidate_cache()
        except Exception:
            pass


character_router = CharacterRouter()
