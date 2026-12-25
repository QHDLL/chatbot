"""
白名单、黑名单与鉴权仓储
"""

import time
import logging
from typing import Any, Dict, List, Optional
from database.db import get_connection

logger = logging.getLogger("chatbot.repo_permissions")


class PermissionsRepository:
    """名单权限仓储"""

    async def is_whitelisted(self, type_: str, qq_number: int) -> bool:
        async with get_connection() as conn:
            cursor = await conn.execute(
                "SELECT id FROM whitelist WHERE type = ? AND qq_number = ? LIMIT 1",
                (type_, qq_number)
            )
            return await cursor.fetchone() is not None

    async def is_blacklisted(self, user_id: int, group_id: int = 0) -> bool:
        async with get_connection() as conn:
            cursor = await conn.execute(
                """
                SELECT id FROM blacklist
                WHERE user_id = ? AND (group_id = 0 OR group_id = ?) LIMIT 1
                """,
                (user_id, group_id)
            )
            return await cursor.fetchone() is not None

    async def add_whitelist(self, type_: str, qq_number: int, remark: str = "") -> int:
        async with get_connection() as conn:
            cursor = await conn.execute(
                "INSERT OR REPLACE INTO whitelist (type, qq_number, remark, created_at) VALUES (?, ?, ?, ?)",
                (type_, qq_number, remark, time.time())
            )
            await conn.commit()
            return cursor.lastrowid

    async def remove_whitelist(self, qq_number: int):
        async with get_connection() as conn:
            await conn.execute("DELETE FROM whitelist WHERE qq_number = ?", (qq_number,))
            await conn.commit()

    async def get_all_whitelist(self) -> List[Dict[str, Any]]:
        async with get_connection() as conn:
            cursor = await conn.execute("SELECT * FROM whitelist ORDER BY id DESC")
            return [dict(r) for r in await cursor.fetchall()]

    async def add_blacklist(self, user_id: int, group_id: int = 0, remark: str = "") -> int:
        async with get_connection() as conn:
            cursor = await conn.execute(
                "INSERT OR REPLACE INTO blacklist (user_id, group_id, remark, created_at) VALUES (?, ?, ?, ?)",
                (user_id, group_id, remark, time.time())
            )
            await conn.commit()
            return cursor.lastrowid

    async def remove_blacklist(self, user_id: int, group_id: int = 0):
        async with get_connection() as conn:
            await conn.execute("DELETE FROM blacklist WHERE user_id = ? AND group_id = ?", (user_id, group_id))
            await conn.commit()

    async def get_all_blacklist(self) -> List[Dict[str, Any]]:
        async with get_connection() as conn:
            cursor = await conn.execute("SELECT * FROM blacklist ORDER BY id DESC")
            return [dict(r) for r in await cursor.fetchall()]

    async def get_stats(self) -> Dict[str, int]:
        """获取仪表盘总计数据"""
        async with get_connection() as conn:
            white_user_cur = await conn.execute("SELECT COUNT(*) FROM whitelist WHERE type = 'user'")
            white_user = (await white_user_cur.fetchone())[0]

            white_group_cur = await conn.execute("SELECT COUNT(*) FROM whitelist WHERE type = 'group'")
            white_group = (await white_group_cur.fetchone())[0]

            black_cur = await conn.execute("SELECT COUNT(*) FROM blacklist")
            black = (await black_cur.fetchone())[0]

            chars_cur = await conn.execute("SELECT COUNT(*) FROM characters")
            chars = (await chars_cur.fetchone())[0]

            lines_cur = await conn.execute("SELECT COUNT(*) FROM character_lines")
            lines = (await lines_cur.fetchone())[0]

            convs_cur = await conn.execute("SELECT COUNT(*) FROM conversations")
            convs = (await convs_cur.fetchone())[0]

            return {
                "whitelist_users": white_user,
                "whitelist_groups": white_group,
                "blacklisted": black,
                "characters": chars,
                "lines": lines,
                "conversations": convs
            }


permissions_repo = PermissionsRepository()
