"""
角色与剧情台词仓储模块
- 角色 CRUD 与属性管理
- 剧情台词语料库管理与 TXT 文档批量导入功能（每行一句剧情）
- 会话角色绑定与全局默认角色回退
"""

import json
import logging
from typing import Any, Dict, List, Optional
from database.db import get_connection

logger = logging.getLogger("chatbot.repo_characters")


class CharactersRepository:
    """角色与语料仓储"""

    async def get_all_characters(self) -> List[Dict[str, Any]]:
        async with get_connection() as conn:
            cursor = await conn.execute("SELECT * FROM characters ORDER BY id ASC")
            rows = await cursor.fetchall()
            return [dict(r) for r in rows]

    async def get_character_by_id(self, char_id: int) -> Optional[Dict[str, Any]]:
        async with get_connection() as conn:
            cursor = await conn.execute("SELECT * FROM characters WHERE id = ?", (char_id,))
            row = await cursor.fetchone()
            return dict(row) if row else None

    async def find_character(self, query: str) -> Optional[Dict[str, Any]]:
        """按 ID 或 名称查找角色"""
        async with get_connection() as conn:
            if query.isdigit():
                cursor = await conn.execute("SELECT * FROM characters WHERE id = ?", (int(query),))
            else:
                cursor = await conn.execute("SELECT * FROM characters WHERE name = ?", (query,))
            row = await cursor.fetchone()
            return dict(row) if row else None

    async def get_default_character(self) -> Optional[Dict[str, Any]]:
        """获取全局默认角色，若未指定则返回第一个角色"""
        async with get_connection() as conn:
            cursor = await conn.execute("SELECT * FROM characters WHERE is_global_default = 1 LIMIT 1")
            row = await cursor.fetchone()
            if not row:
                cursor = await conn.execute("SELECT * FROM characters ORDER BY id ASC LIMIT 1")
                row = await cursor.fetchone()
            return dict(row) if row else None

    async def get_character_for_session(self, session_id: str) -> Optional[Dict[str, Any]]:
        """根据会话 ID 获取绑定的角色（仅匹配已启用绑定），未绑定则回退到默认角色"""
        async with get_connection() as conn:
            cursor = await conn.execute(
                """
                SELECT c.* FROM characters c
                JOIN session_bindings b ON c.id = b.character_id
                WHERE b.session_id = ? AND COALESCE(b.is_enabled, 1) = 1 LIMIT 1
                """,
                (session_id,)
            )
            row = await cursor.fetchone()
            if row:
                return dict(row)
        return await self.get_default_character()

    async def bind_session_character(self, session_id: str, character_id: int):
        session_type = "private" if session_id.startswith("private_") else "group"
        async with get_connection() as conn:
            await conn.execute(
                """
                INSERT INTO session_bindings (session_id, session_type, character_id, is_enabled)
                VALUES (?, ?, ?, 1)
                ON CONFLICT(session_id) DO UPDATE SET
                    session_type = excluded.session_type,
                    character_id = excluded.character_id,
                    is_enabled = 1
                """,
                (session_id, session_type, character_id)
            )
            await conn.commit()

    async def unbind_session_character(self, session_id: str):
        async with get_connection() as conn:
            await conn.execute("DELETE FROM session_bindings WHERE session_id = ?", (session_id,))
            await conn.commit()

    async def save_character(self, data: Dict[str, Any]) -> int:
        """创建或更新角色"""
        char_id = data.get("id")
        fields = [
            "name", "avatar", "description", "self_names", "user_names",
            "persona_system", "sliders", "max_sentence_len", "catchphrases",
            "forbidden_words", "token_threshold_energetic", "token_threshold_exhausted",
            "sleep_start", "sleep_end", "fallback_lines", "is_global_default",
            "master_persona_system", "master_self_names", "master_user_names",
            "master_sliders", "enable_master_persona", "group_trigger_mode",
            "group_trigger_keywords", "max_memory_rounds", "reply_throttle_seconds",
            "group_quote_reply", "friend_buffer_seconds", "enable_multi_message",
            "split_max_chars", "max_split_messages", "split_delay_seconds",
            "visual_description", "visual_images"
        ]

        # 确保 JSON 字段被正确序列化
        for json_key in ("self_names", "user_names", "sliders", "catchphrases",
                         "forbidden_words", "fallback_lines", "master_self_names",
                         "master_user_names", "master_sliders", "group_trigger_keywords", "visual_images"):
            if json_key in data and isinstance(data[json_key], (list, dict)):
                data[json_key] = json.dumps(data[json_key], ensure_ascii=False)

        async with get_connection() as conn:
            if char_id:
                set_clauses = [f"{f} = :{f}" for f in fields if f in data]
                sql = f"UPDATE characters SET {', '.join(set_clauses)}, updated_at = CURRENT_TIMESTAMP WHERE id = :id"
                await conn.execute(sql, data)
            else:
                present_fields = [f for f in fields if f in data]
                cols = ", ".join(present_fields)
                placeholders = ", ".join(f":{f}" for f in present_fields)
                cursor = await conn.execute(f"INSERT INTO characters ({cols}) VALUES ({placeholders})", data)
                char_id = cursor.lastrowid

            if data.get("is_global_default"):
                await conn.execute("UPDATE characters SET is_global_default = 0 WHERE id != ?", (char_id,))

            await conn.commit()
            return char_id

    async def delete_character(self, char_id: int):
        async with get_connection() as conn:
            await conn.execute("DELETE FROM characters WHERE id = ?", (char_id,))
            await conn.commit()

    # ── 台词语料与 TXT 批量导入 ──────────────────────────────

    async def get_lines(self, character_id: int, category: Optional[str] = None) -> List[Dict[str, Any]]:
        async with get_connection() as conn:
            if category:
                cursor = await conn.execute(
                    "SELECT * FROM character_lines WHERE character_id = ? AND category = ? ORDER BY id DESC",
                    (character_id, category)
                )
            else:
                cursor = await conn.execute(
                    "SELECT * FROM character_lines WHERE character_id = ? ORDER BY id DESC",
                    (character_id,)
                )
            rows = await cursor.fetchall()
            return [dict(r) for r in rows]

    async def add_line(self, character_id: int, content: str, category: str = "daily", weight: float = 1.0) -> int:
        async with get_connection() as conn:
            cursor = await conn.execute(
                "INSERT INTO character_lines (character_id, category, content, weight) VALUES (?, ?, ?, ?)",
                (character_id, category, content.strip(), weight)
            )
            await conn.commit()
            return cursor.lastrowid

    async def batch_import_txt_lines(self, character_id: int, txt_content: str, category: str = "plot") -> int:
        """
        批量导入 TXT 剧情台词：
        txt 文档的每一行作为一句独立的剧情/台词文本导入数据库。
        自动过滤空行，返回实际导入行数。
        """
        lines = [line.strip() for line in txt_content.splitlines() if line.strip()]
        if not lines:
            return 0

        async with get_connection() as conn:
            for line in lines:
                await conn.execute(
                    "INSERT INTO character_lines (character_id, category, content, weight) VALUES (?, ?, ?, ?)",
                    (character_id, category, line, 1.0)
                )
            await conn.commit()
        return len(lines)

    async def delete_line(self, line_id: int):
        async with get_connection() as conn:
            await conn.execute("DELETE FROM character_lines WHERE id = ?", (line_id,))
            await conn.commit()


characters_repo = CharactersRepository()
