"""
会话历史、长期记忆与关键词回复仓储
"""

import json
import time
import logging
from typing import Any, Dict, List, Optional
from database.db import get_connection

logger = logging.getLogger("chatbot.repo_conversations")


class ConversationsRepository:
    """对话历史与记忆仓储"""

    async def record_message(self, session_id: str, role: str, content: str, sender_id: Optional[int] = None, sender_name: str = ""):
        """记录单条对话历史"""
        if not content.strip():
            return
        async with get_connection() as conn:
            await conn.execute(
                """
                INSERT INTO conversations (session_key, role, content, qq_number, nickname, timestamp)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (session_id, role, content, sender_id or 0, sender_name, time.time())
            )
            await conn.commit()

    async def get_recent_history(self, session_id: str, max_rounds: int = 50) -> List[Dict[str, str]]:
        """获取最近多轮对话上下文历史（转换为 LLM 格式）"""
        limit = max_rounds * 2
        async with get_connection() as conn:
            cursor = await conn.execute(
                """
                SELECT role, content FROM (
                    SELECT role, content, id FROM conversations
                    WHERE session_key = ?
                    ORDER BY id DESC LIMIT ?
                ) ORDER BY id ASC
                """,
                (session_id, limit)
            )
            rows = await cursor.fetchall()
            return [{"role": r["role"], "content": r["content"]} for r in rows]

    async def get_last_message_timestamp(self, session_id: str) -> Optional[float]:
        """获取指定会话上一条消息的接收时间戳"""
        async with get_connection() as conn:
            cursor = await conn.execute(
                "SELECT timestamp FROM conversations WHERE session_key = ? ORDER BY id DESC LIMIT 1",
                (session_id,)
            )
            row = await cursor.fetchone()
            if row and row["timestamp"]:
                try:
                    return float(row["timestamp"])
                except Exception:
                    return None
            return None

    async def clear_history(self, session_id: str):
        """清空指定会话的上下文记忆"""
        async with get_connection() as conn:
            await conn.execute("DELETE FROM conversations WHERE session_key = ?", (session_id,))
            await conn.commit()

    async def get_all_sessions(self) -> List[Dict[str, Any]]:
        """获取所有独立会话概览"""
        async with get_connection() as conn:
            cursor = await conn.execute(
                """
                SELECT session_key,
                       COUNT(*) AS message_count,
                       MAX(timestamp) AS last_active,
                       MIN(timestamp) AS first_active
                FROM conversations
                GROUP BY session_key
                ORDER BY last_active DESC
                """
            )
            return [dict(r) for r in await cursor.fetchall()]

    async def get_conversation_history(self, session_key: str, limit: int = 200) -> List[Dict[str, Any]]:
        """获取指定会话完整消息流水"""
        async with get_connection() as conn:
            cursor = await conn.execute(
                """
                SELECT * FROM (
                    SELECT * FROM conversations WHERE session_key = ? ORDER BY timestamp DESC LIMIT ?
                ) ORDER BY timestamp ASC
                """,
                (session_key, limit)
            )
            return [dict(r) for r in await cursor.fetchall()]

    # ── 长期记忆片段 ──────────────────────────────────────────

    async def add_memory_episode(self, character_id: int, user_id: str, summary: str, inner_thought: str = "", importance: float = 1.0, keywords: str = "") -> int:
        async with get_connection() as conn:
            cursor = await conn.execute(
                """
                INSERT INTO memory_episodes (character_id, user_id, summary, inner_thought, importance, keywords)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (character_id, user_id, summary, inner_thought, importance, keywords)
            )
            await conn.commit()
            return cursor.lastrowid

    async def get_user_memories(self, character_id: int, user_id: str, limit: int = 5) -> List[Dict[str, Any]]:
        async with get_connection() as conn:
            cursor = await conn.execute(
                """
                SELECT * FROM memory_episodes
                WHERE character_id = ? AND user_id = ?
                ORDER BY importance DESC, id DESC LIMIT ?
                """,
                (character_id, user_id, limit)
            )
            rows = await cursor.fetchall()
            return [dict(r) for r in rows]

    # ── 零 Token 关键词秒回 ──────────────────────────────────

    async def match_keyword(self, text: str) -> Optional[str]:
        """匹配关键词规则，命中则返回快速回复，不消耗 Token（优先读取面板写入的 quick_keywords 表，并兼容旧 keywords 表）"""
        if not text:
            return None
        text_clean = text.strip()
        if not text_clean:
            return None

        import re, random

        async with get_connection() as conn:
            rules = []
            for table in ("quick_keywords", "keywords"):
                try:
                    cursor = await conn.execute(
                        f"SELECT keyword, match_mode, responses FROM {table} WHERE enabled = 1 ORDER BY id DESC"
                    )
                    rules.extend(await cursor.fetchall())
                except Exception:
                    continue

            for r in rules:
                kw = (r["keyword"] or "").strip()
                if not kw:
                    continue
                mode = (r["match_mode"] or "exact").strip().lower()
                matched = False
                if mode == "exact" and text_clean == kw:
                    matched = True
                elif mode == "fuzzy" and kw.lower() in text_clean.lower():
                    matched = True
                elif mode == "regex":
                    try:
                        if re.search(kw, text_clean):
                            matched = True
                    except re.error:
                        pass
                if matched:
                    resps_raw = r["responses"]
                    try:
                        resps = json.loads(resps_raw) if isinstance(resps_raw, str) else resps_raw
                    except Exception:
                        resps = [resps_raw] if resps_raw else []
                    if resps:
                        return random.choice(resps)
        return None


conversations_repo = ConversationsRepository()
