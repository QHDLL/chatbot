"""
白名单、黑名单与鉴权仓储（统一读写面板 access_control 表）
"""

import logging
from datetime import datetime, timezone
from typing import Any, Dict, List
from database.db import get_connection

logger = logging.getLogger("chatbot.repo_permissions")


class PermissionsRepository:
    """名单权限仓储（统一以 access_control 表为唯一数据源）"""

    async def is_whitelisted(self, type_: str, qq_number: int) -> bool:
        async with get_connection() as conn:
            cursor = await conn.execute(
                "SELECT id FROM access_control WHERE target_type = ? AND target_id = ? AND list_type = 'whitelist' LIMIT 1",
                (type_, str(qq_number))
            )
            return await cursor.fetchone() is not None

    async def is_blacklisted(self, user_id: int, group_id: int = 0) -> bool:
        async with get_connection() as conn:
            targets = [str(user_id)]
            if group_id:
                targets.append(str(group_id))
            placeholders = ",".join("?" for _ in targets)
            cursor = await conn.execute(
                f"SELECT id FROM access_control WHERE target_id IN ({placeholders}) AND list_type = 'blacklist' LIMIT 1",
                targets
            )
            return await cursor.fetchone() is not None

    async def add_whitelist(self, type_: str, qq_number: int, remark: str = "") -> int:
        now = datetime.now(timezone.utc).isoformat()
        async with get_connection() as conn:
            cursor = await conn.execute(
                """
                INSERT INTO access_control (target_id, target_type, list_type, remark, allow_chat, allow_commands, allow_proactive, created_at, updated_at)
                VALUES (?, ?, 'whitelist', ?, 1, 1, 1, ?, ?)
                ON CONFLICT(target_id) DO UPDATE SET
                    target_type = excluded.target_type,
                    list_type = 'whitelist',
                    remark = excluded.remark,
                    allow_chat = 1,
                    updated_at = excluded.updated_at
                """,
                (str(qq_number), type_, remark, now, now)
            )
            await conn.commit()
            return cursor.lastrowid

    async def remove_whitelist(self, qq_number: int):
        async with get_connection() as conn:
            await conn.execute(
                "DELETE FROM access_control WHERE target_id = ? AND list_type = 'whitelist'",
                (str(qq_number),)
            )
            await conn.commit()

    async def get_all_whitelist(self) -> List[Dict[str, Any]]:
        async with get_connection() as conn:
            cursor = await conn.execute(
                "SELECT * FROM access_control WHERE list_type = 'whitelist' ORDER BY id DESC"
            )
            return [dict(r) for r in await cursor.fetchall()]

    async def add_blacklist(self, user_id: int, group_id: int = 0, remark: str = "") -> int:
        now = datetime.now(timezone.utc).isoformat()
        target_id = str(group_id) if group_id and not user_id else str(user_id)
        target_type = "group" if group_id and not user_id else "user"
        async with get_connection() as conn:
            cursor = await conn.execute(
                """
                INSERT INTO access_control (target_id, target_type, list_type, remark, allow_chat, allow_commands, allow_proactive, created_at, updated_at)
                VALUES (?, ?, 'blacklist', ?, 0, 0, 0, ?, ?)
                ON CONFLICT(target_id) DO UPDATE SET
                    target_type = excluded.target_type,
                    list_type = 'blacklist',
                    remark = excluded.remark,
                    allow_chat = 0,
                    allow_commands = 0,
                    allow_proactive = 0,
                    updated_at = excluded.updated_at
                """,
                (target_id, target_type, remark, now, now)
            )
            await conn.commit()
            return cursor.lastrowid

    async def remove_blacklist(self, user_id: int, group_id: int = 0):
        target_id = str(group_id) if group_id and not user_id else str(user_id)
        async with get_connection() as conn:
            await conn.execute(
                "DELETE FROM access_control WHERE target_id = ? AND list_type = 'blacklist'",
                (target_id,)
            )
            await conn.commit()

    async def get_all_blacklist(self) -> List[Dict[str, Any]]:
        async with get_connection() as conn:
            cursor = await conn.execute(
                "SELECT * FROM access_control WHERE list_type = 'blacklist' ORDER BY id DESC"
            )
            return [dict(r) for r in await cursor.fetchall()]

    async def get_stats(self) -> Dict[str, int]:
        """获取仪表盘总计数据（统一统计 access_control）"""
        async with get_connection() as conn:
            white_user_cur = await conn.execute(
                "SELECT COUNT(*) FROM access_control WHERE list_type = 'whitelist' AND target_type = 'user'"
            )
            white_user = (await white_user_cur.fetchone())[0]

            white_group_cur = await conn.execute(
                "SELECT COUNT(*) FROM access_control WHERE list_type = 'whitelist' AND target_type = 'group'"
            )
            white_group = (await white_group_cur.fetchone())[0]

            black_cur = await conn.execute(
                "SELECT COUNT(*) FROM access_control WHERE list_type = 'blacklist'"
            )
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
