"""
群聊角色路由分流器 (Group Router)
负责依据 session_id (群号/私聊会话) 解析当前生效角色，提供内存级缓存与毫秒级热刷新
"""

import logging
import time
from typing import Any, Dict, Optional
from database.studio_db import StudioDatabase

logger = logging.getLogger("chatbot.engine.Router")


class GroupRouter:
    def __init__(self, db: StudioDatabase, cache_ttl: float = 10.0):
        self.db = db
        self.cache_ttl = cache_ttl
        self._character_cache: Dict[int, Dict[str, Any]] = {}
        self._binding_cache: Dict[str, int] = {}
        self._default_character_id: Optional[int] = None
        self._last_refresh: float = 0

    async def refresh_cache(self, force: bool = False):
        """刷新内存角色与会话绑定缓存"""
        now = time.time()
        if not force and (now - self._last_refresh < self.cache_ttl):
            return

        characters = await self.db.get_characters()
        self._character_cache = {c["id"]: c for c in characters}

        # 记录全局默认角色
        self._default_character_id = None
        for c in characters:
            if c.get("is_global_default") == 1:
                self._default_character_id = c["id"]
                break

        if not self._default_character_id and characters:
            self._default_character_id = characters[0]["id"]

        # 加载所有启用的群聊专属绑定
        bindings = await self.db.get_bindings()
        self._binding_cache = {
            str(b["session_id"]): b["character_id"]
            for b in bindings
            if b.get("is_enabled", 1)
        }
        self._last_refresh = now

    async def get_character_for_session(self, session_id: str) -> Optional[Dict[str, Any]]:
        """依据会话ID（群号或私聊ID）解析生效角色档案
        优先级：专属群绑定 > 全局激活默认角色
        """
        await self.refresh_cache(force=False)
        sid = str(session_id).strip()

        # 1. 查找专属群绑定
        if sid in self._binding_cache:
            char_id = self._binding_cache[sid]
            if char_id in self._character_cache:
                return self._character_cache[char_id]

        # 2. 回退到全局默认角色
        if self._default_character_id and self._default_character_id in self._character_cache:
            return self._character_cache[self._default_character_id]

        # 3. 若缓存为空则直接查询数据库兜底
        return await self.db.get_global_default_character()

    def invalidate_cache(self):
        """面板变更时主动使缓存失效，实现下一句话毫秒级热生效"""
        self._last_refresh = 0
