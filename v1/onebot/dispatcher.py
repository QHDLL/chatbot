"""
OneBot 核心事件分发与安全拦截器
- 4 重防御杜绝死循环与幻觉：
  1. 拦截所有非 message 事件（如已读回执、状态包、戳一戳空包）
  2. 拦截机器人自身发送的消息（杜绝 Echo 回环）
  3. 拦截无文本且无图片/表情包的空包
  4. 主人特权指令前置截断
- 私聊消息转入好友防抖聚合队列 (DebounceQueue)
- 群聊消息执行唤醒词/@检测与拟人化连发
"""

import asyncio
import time
import logging
from typing import Any, Dict, Optional
from core.types import OneBotMessageEvent, MessageSegment
from core.permissions import permissions_mgr
from onebot.cq_code import cq_util
from onebot.client import onebot_client
from engine.character_router import character_router
from engine.debounce_queue import debounce_queue
from engine.vision_parser import vision_parser
from engine.prompt_builder import prompt_builder
from engine.mood_state import mood_state_machine
from engine.thinking_parser import thinking_parser
from engine.bubble_splitter import bubble_splitter
from engine.emoji_matcher import emoji_matcher
from engine.memory_manager import memory_manager
from llm.client import llm_client
from database.repo_conversations import conversations_repo

logger = logging.getLogger("chatbot.dispatcher")


class EventDispatcher:
    """事件分发器"""

    def __init__(self):
        # 绑定发送回调至 debounce_queue
        debounce_queue.set_send_function(self._send_private_reply)
        self._last_reply_time: Dict[str, float] = {}

    async def _send_private_reply(self, user_id: int, group_id: Any, message: str, emoji_path: Any):
        await onebot_client.send_private_msg(user_id, message, emoji_path=emoji_path)

    async def handle_raw_event(self, raw: Dict[str, Any]):
        """处理来自 NapCat WebSocket 的原始 JSON 事件"""
        post_type = raw.get("post_type", "")

        # ── 防御 1：严格过滤非消息事件（已读回执、通知、心跳等直接丢弃，绝不触发 LLM） ──
        if post_type != "message":
            return

        message_type = raw.get("message_type")  # "private" 或 "group"
        if message_type not in ("private", "group"):
            return

        user_id = int(raw.get("user_id") or 0)
        self_id = int(raw.get("self_id") or onebot_client.self_id or 0)

        # ── 防御 2：严格过滤机器人自身消息（防止 Echo 回环自言自语） ──
        if user_id > 0 and self_id > 0 and user_id == self_id:
            return

        raw_msg_field = raw.get("message")
        raw_message = str(raw.get("raw_message") or (raw_msg_field if isinstance(raw_msg_field, str) else "") or "")
        if isinstance(raw_msg_field, list):
            segments = [
                MessageSegment(type=str(seg.get("type", "")), data=dict(seg.get("data") or {}))
                for seg in raw_msg_field
                if isinstance(seg, dict) and seg.get("type")
            ]
        else:
            segments = cq_util.parse_raw_message(raw_message)

        event = OneBotMessageEvent(
            time=int(raw.get("time") or time.time()),
            self_id=self_id,
            post_type=post_type,
            message_type=message_type,
            sub_type=raw.get("sub_type", ""),
            message_id=int(raw.get("message_id") or 0),
            user_id=user_id,
            message=segments,
            raw_message=raw_message,
            font=int(raw.get("font") or 0),
            sender=raw.get("sender") or {},
            group_id=int(raw.get("group_id")) if raw.get("group_id") else None,
            target_id=int(raw.get("target_id")) if raw.get("target_id") else None
        )

        # ── 防御 3：严格过滤无实际文本且无图片的内容（但放行群聊中纯 @机器人的消息） ──
        text = event.text_content
        images = event.image_urls
        is_at_self = event.is_group and any(
            s.type == "at" and str(s.data.get("qq", "")).strip() in (str(event.self_id), "all")
            for s in event.message
        )
        if not text and not images and not is_at_self:
            return

        # ── 权限与黑白名单检查（先于快捷指令，防止被拉黑群/非白名单群误触发 #帮助 等指令） ──
        allowed, reason = await permissions_mgr.check_access(event.user_id, event.group_id)
        if not allowed:
            # 仅在尚未绑定主人时，允许私聊发送 #锁定主人 完成认主
            if event.is_private and not permissions_mgr.is_master(event.user_id):
                from config import config as _cfg
                if not _cfg.is_master_set and text.strip().lstrip("#＃/") in ("锁定主人", "认主", "认我为主人", "bind_master"):
                    cmd_reply = await permissions_mgr.handle_command(text, event.user_id, event.group_id)
                    if cmd_reply:
                        await onebot_client.send_private_msg(event.user_id, cmd_reply)
                    return
            logger.debug(f"[拦截] 拒绝访问 [{reason}]: 用户 {event.user_id}, 群 {event.group_id}")
            return

        # ── 防御 4：快捷指令前置截断（支持 #, ＃, /, 帮助 等快捷指令） ──
        cmd_reply = await permissions_mgr.handle_command(text, event.user_id, event.group_id)
        if cmd_reply:
            if event.is_group:
                await onebot_client.send_group_msg(event.group_id, cmd_reply, at_qq=event.user_id)
            else:
                await onebot_client.send_private_msg(event.user_id, cmd_reply)
            return

        # 获取当前会话生效角色
        character = await character_router.get_active_character(event.session_id)

        # 视觉解析图片（若包含图片/表情包）
        vision_desc = ""
        image_b64 = None
        if images:
            from engine.vision_engine import CoreImage
            core_img = CoreImage(images[0])
            is_multi = bool(character.get("llm_is_multimodal", 0))
            if is_multi:
                image_b64 = await core_img.convert_to_base64()
            vision_desc = await vision_parser.describe_image_url(images[0]) or ""

        # ── 分流处理：私聊 vs 群聊 ──
        if event.is_private:
            # 私聊交由防抖聚合队列处理
            debounce_queue.add_message(event, character, vision_desc=vision_desc, image_b64=image_b64)
        else:
            # 群聊处理
            await self._handle_group_message(event, character, vision_desc=vision_desc, image_b64=image_b64)

    async def _handle_group_message(
        self,
        event: OneBotMessageEvent,
        character: Dict[str, Any],
        vision_desc: str = "",
        image_b64: Optional[str] = None,
    ):
        """群聊触发唤醒与回复"""
        group_id = event.group_id
        session_id = event.session_id
        user_id = event.user_id
        text = event.text_content
        if vision_desc:
            text = f"{text}\n[发送了图片: {vision_desc}]" if text else f"[发送了图片: {vision_desc}]"

        # 触发模式检查 (at / keyword / both)
        trigger_mode = character.get("group_trigger_mode", "both")
        is_at = any(
            s.type == "at" and str(s.data.get("qq", "")).strip() in (str(event.self_id), "all")
            for s in event.message
        )

        # 关键词匹配
        kws = character.get("group_trigger_keywords", ["#ai"])
        if isinstance(kws, str):
            import json
            try:
                kws = json.loads(kws)
            except Exception:
                kws = [kws]

        matched_kw = None
        for kw in sorted(kws, key=len, reverse=True):
            if kw and text.startswith(kw):
                matched_kw = kw
                text = text[len(kw):].strip()
                break

        triggered = False
        if trigger_mode == "at":
            triggered = is_at
        elif trigger_mode == "keyword":
            triggered = bool(matched_kw)
        else:  # both
            triggered = is_at or bool(matched_kw)

        if not triggered:
            return

        # 若用户仅 @ 了机器人而未附带文字，补一句自然触发提示交给模型回应
        if not text:
            text = "(对方在群里@了你，没有说其他话)"

        # 冷却时间节律控制
        throttle = float(character.get("reply_throttle_seconds", 1.0))
        now = time.time()
        if now - self._last_reply_time.get(session_id, 0) < throttle:
            return
        self._last_reply_time[session_id] = now

        # 关键词秒回检查 (零 Token)
        quick_reply = await conversations_repo.match_keyword(text)
        if quick_reply:
            await onebot_client.send_group_msg(group_id, quick_reply, at_qq=user_id)
            return

        char_id = character.get("id", 0)
        is_master = permissions_mgr.is_master(user_id)
        mood = await mood_state_machine.update_mood_by_text(char_id, text, is_master=is_master)
        mood_summary = mood_state_machine.summarize_mood(mood)

        system_prompt = await prompt_builder.build_system_prompt(
            character=character,
            user_id=user_id,
            user_name=event.sender_name,
            mood_summary=mood_summary,
            session_id=session_id
        )
        contexts = await memory_manager.get_contexts(session_id, max_rounds=int(character.get("max_memory_rounds", 50)))

        response = await llm_client.chat(
            prompt=text,
            system_prompt=system_prompt,
            contexts=contexts,
            character=character,
            image_b64=image_b64,
        )

        clean_reply, monologue = thinking_parser.parse(response)
        clean_reply = thinking_parser.compose_final_text(clean_reply, monologue)
        if not clean_reply:
            fallbacks = character.get("fallback_lines") or ["在呢在呢~"]
            clean_reply = fallbacks[0] if isinstance(fallbacks, list) else str(fallbacks)

        # ✨ 心声驱动情绪演变：心声不输出到对话，但实时演化角色内在心境
        if monologue:
            mood = await mood_state_machine.update_mood_by_thought(char_id, monologue)

        # 表情包依照心声即时心情优先决策，并遵循防重复发送冷却轮次
        emoji_path = await emoji_matcher.pick_emoji(
            character_id=char_id,
            ai_reply=clean_reply,
            current_mood=mood,
            user_text=text,
            monologue=monologue,
        )

        # 气泡连发
        enable_multi = bool(character.get("enable_multi_message", 1))
        max_splits = int(character.get("max_split_messages", 3))
        split_chars = int(character.get("split_max_chars", 40))
        split_delay = float(character.get("split_delay_seconds", 0.8))

        bubbles = bubble_splitter.split_to_bubbles(clean_reply, max_splits=max_splits, max_chars=split_chars) if enable_multi else [clean_reply]

        for i, b in enumerate(bubbles):
            if i > 0 and split_delay > 0:
                await asyncio.sleep(split_delay)
            attach_emoji = emoji_path if i == len(bubbles) - 1 else None
            # 首条消息 @ 提问者
            at_target = user_id if (i == 0 and character.get("group_quote_reply", 1)) else None
            await onebot_client.send_group_msg(group_id, b, emoji_path=attach_emoji, at_qq=at_target)

        await memory_manager.record_dialogue_turn(
            character_id=char_id,
            session_id=session_id,
            user_id=user_id,
            user_name=event.sender_name,
            user_text=text,
            ai_reply=clean_reply
        )


event_dispatcher = EventDispatcher()
