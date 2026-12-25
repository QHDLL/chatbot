"""
私聊好友消息防抖聚合与回复协程引擎
- 在用户连续打字发多条短消息时（如"在吗"、"问个事"、"今天..."），等待 friend_buffer_seconds 聚合后再回复
- 杜绝空消息触发大模型
- 拟人化连发多气泡与表情包组合发送
"""

import asyncio
import time
import logging
from typing import Any, Callable, Coroutine, Dict, List, Optional
from core.types import OneBotMessageEvent
from engine.character_router import character_router
from engine.prompt_builder import prompt_builder
from engine.mood_state import mood_state_machine
from engine.thinking_parser import thinking_parser
from engine.bubble_splitter import bubble_splitter
from engine.emoji_matcher import emoji_matcher
from engine.memory_manager import memory_manager
from llm.client import llm_client
from config import config
from database.repo_conversations import conversations_repo

logger = logging.getLogger("chatbot.debounce_queue")


class DebounceQueueManager:
    """好友私聊防抖队列管理器"""

    def __init__(self):
        self._buffers: Dict[int, List[Dict[str, Any]]] = {}  # user_id -> list of raw message entries
        self._last_recv: Dict[int, float] = {}
        self._tasks: Dict[int, asyncio.Task] = {}
        self._send_fn: Optional[Callable[[int, Optional[int], str, Optional[str]], Coroutine]] = None

    def set_send_function(self, fn: Callable[[int, Optional[int], str, Optional[str]], Coroutine]):
        """注入 OneBot 发送回调函数"""
        self._send_fn = fn

    def add_message(
        self,
        event: OneBotMessageEvent,
        character: Dict[str, Any],
        vision_desc: str = "",
        image_b64: Optional[str] = None,
    ):
        """接收新私聊消息入队并刷新防抖定时器"""
        user_id = event.user_id
        text = event.text_content
        if vision_desc:
            text = f"{text}\n[发送了图片: {vision_desc}]" if text else f"[发送了图片: {vision_desc}]"

        # 若内容为空且无图片，直接忽略
        if not text.strip() and not image_b64:
            return

        now = time.time()
        if user_id not in self._buffers:
            self._buffers[user_id] = []

        self._buffers[user_id].append({
            "text": text,
            "sender_name": event.sender_name,
            "time": now,
            "event": event,
            "image_b64": image_b64,
        })
        self._last_recv[user_id] = now

        buffer_sec = float(character.get("friend_buffer_seconds", 3.0))

        # 启动或续期协程
        if user_id not in self._tasks or self._tasks[user_id].done():
            self._tasks[user_id] = asyncio.create_task(
                self._worker(user_id, buffer_sec, character)
            )

    async def _worker(self, user_id: int, delay: float, character: Dict[str, Any]):
        """工作协程：等待用户彻底停顿后再行回复"""
        try:
            while True:
                now = time.time()
                last_t = self._last_recv.get(user_id, now)
                remaining = delay - (now - last_t)
                if remaining > 0.05:
                    await asyncio.sleep(remaining)
                else:
                    break

            entries = self._buffers.pop(user_id, [])
            self._tasks.pop(user_id, None)
            self._last_recv.pop(user_id, None)

            if not entries:
                return

            # 聚合多条文本
            snippets = [e["text"].strip() for e in entries if e["text"].strip()]
            combined_text = "\n".join(snippets).strip()

            # 绝对安全防御：如果聚合后为空，直接终止，绝不打扰大模型
            if not combined_text:
                logger.info(f"[DebounceQueue] Empty combined text for {user_id}, aborting.")
                return

            base_event: OneBotMessageEvent = entries[-1]["event"]
            sender_name = entries[-1]["sender_name"]
            session_id = base_event.session_id
            char_id = character.get("id", 0)

            # 1. 关键词秒回检查 (零 Token)
            quick_reply = await conversations_repo.match_keyword(combined_text)
            if quick_reply:
                if self._send_fn:
                    await self._send_fn(user_id, None, quick_reply, None)
                return

            # 2. 状态机情绪激发
            is_master = config.is_master(user_id)
            mood = await mood_state_machine.update_mood_by_text(char_id, combined_text, is_master=is_master)
            mood_summary = mood_state_machine.summarize_mood(mood)

            # 3. 组装 System Prompt 与多轮上下文
            system_prompt = await prompt_builder.build_system_prompt(
                character=character,
                user_id=user_id,
                user_name=sender_name,
                mood_summary=mood_summary,
                session_id=session_id
            )
            max_rounds = int(character.get("max_memory_rounds", 50))
            contexts = await memory_manager.get_contexts(session_id, max_rounds=max_rounds)

            # 4. 请求大模型
            latest_image_b64 = next((e.get("image_b64") for e in reversed(entries) if e.get("image_b64")), None)
            response = await llm_client.chat(
                prompt=combined_text,
                system_prompt=system_prompt,
                contexts=contexts,
                character=character,
                image_b64=latest_image_b64,
            )

            # 5. 思维链解析与清洗
            clean_reply, monologue = thinking_parser.parse(response)
            clean_reply = thinking_parser.compose_final_text(clean_reply, monologue)
            if not clean_reply:
                fallbacks = character.get("fallback_lines") or ["收到你的消息啦~"]
                clean_reply = fallbacks[0] if isinstance(fallbacks, list) else str(fallbacks)

            # ✨ 心声驱动情绪演变：心声不输出到对话，但实时演化角色内在心境
            if monologue:
                mood = await mood_state_machine.update_mood_by_thought(char_id, monologue)

            # 6. 表情包匹配（依据心声即时心情优先决策，遵循防重复发送冷却轮次）
            emoji_path = await emoji_matcher.pick_emoji(
                character_id=char_id,
                ai_reply=clean_reply,
                current_mood=mood,
                user_text=combined_text,
                monologue=monologue,
            )

            # 7. 拟人化气泡切分与连发
            enable_multi = bool(character.get("enable_multi_message", 1))
            max_splits = int(character.get("max_split_messages", 3))
            split_chars = int(character.get("split_max_chars", 40))
            split_delay = float(character.get("split_delay_seconds", 0.8))

            bubbles = bubble_splitter.split_to_bubbles(clean_reply, max_splits=max_splits, max_chars=split_chars) if enable_multi else [clean_reply]

            if not bubbles:
                bubbles = [clean_reply]

            if self._send_fn:
                for i, bubble in enumerate(bubbles):
                    if i > 0 and split_delay > 0:
                        await asyncio.sleep(split_delay)
                    # 最后一个气泡附带表情包
                    attach_emoji = emoji_path if i == len(bubbles) - 1 else None
                    await self._send_fn(user_id, None, bubble, attach_emoji)

            # 8. 记录记忆轮次
            await memory_manager.record_dialogue_turn(
                character_id=char_id,
                session_id=session_id,
                user_id=user_id,
                user_name=sender_name,
                user_text=combined_text,
                ai_reply=clean_reply
            )

        except asyncio.CancelledError:
            return
        except Exception as e:
            logger.error(f"Debounce worker error for user {user_id}: {e}", exc_info=True)


debounce_queue = DebounceQueueManager()
