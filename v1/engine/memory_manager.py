"""
动态会话记忆管理器
- 短期多轮对话上下文管理
- 长期记忆片段提取与沉淀
"""

import logging
from typing import Any, Dict, List, Optional
from database.repo_conversations import conversations_repo

logger = logging.getLogger("chatbot.memory_manager")


class MemoryManager:
    """记忆管理器"""

    async def get_contexts(self, session_id: str, max_rounds: int = 50) -> List[Dict[str, str]]:
        """获取最近多轮对话上下文"""
        return await conversations_repo.get_recent_history(session_id, max_rounds=max_rounds)

    async def record_dialogue_turn(
        self,
        character_id: int,
        session_id: str,
        user_id: int,
        user_name: str,
        user_text: str,
        ai_reply: str
    ):
        """记录一轮完整的对话"""
        if not user_text.strip() or not ai_reply.strip():
            return

        # 1. 存入短期历史表
        await conversations_repo.record_message(session_id, "user", user_text, sender_id=user_id, sender_name=user_name)
        await conversations_repo.record_message(session_id, "assistant", ai_reply, sender_id=0, sender_name="AI")

        # 2. 如果包含重要事实（如'我是...'、'我叫...'、'我喜欢...'），自动沉淀一条长期记忆
        triggers = ["我是", "我叫", "我的名字是", "我喜欢", "我讨厌", "我生日是"]
        if any(t in user_text for t in triggers):
            summary = f"用户提到：{user_text[:50]}"
            await conversations_repo.add_memory_episode(
                character_id=character_id,
                user_id=str(user_id),
                summary=summary,
                importance=1.5
            )


memory_manager = MemoryManager()
