"""
本地零 Token 阶梯骰子主动搭讪引擎 (Proactive Speak-Up Engine)
零 Token 决策：依据本地时钟与群聊沉寂时间执行阶梯概率判定；
深夜作息自动静音，防打扰保护；
触发时从当前角色的语料库或心境中生成第一声问候。
"""

import logging
import random
import time
from datetime import datetime
from typing import Any, Dict, Optional
from database.studio_db import StudioDatabase
from engine.state_machine import StateMachine

logger = logging.getLogger("chatbot.engine.Proactive")


class ProactiveEngine:
    def __init__(self, db: StudioDatabase, state_machine: StateMachine):
        self.db = db
        self.state_machine = state_machine
        # 记录各会话最后一次发言时间戳 (session_id -> timestamp)
        self._last_message_time: Dict[str, float] = {}
        # 记录主动搭讪最后触发时间戳，防止过于频繁
        self._last_proactive_time: Dict[str, float] = {}

    def record_activity(self, session_id: str):
        """记录群聊会话有新消息"""
        self._last_message_time[str(session_id)] = time.time()

    async def should_speak_up(self, session_id: str, character: Dict[str, Any], group_id: Optional[str] = None) -> bool:
        """执行本地零 Token 阶梯掷骰子判定
        返回是否应该在该群聊主动开口
        """
        # 0. 检查黑名单与白名单权限
        if group_id:
            if await self.db.is_blacklisted(group_id):
                return False
            if await self.db.get_group_whitelist_mode() and not await self.db.is_group_whitelisted(group_id):
                return False
        else:
            if await self.db.is_blacklisted(session_id):
                return False
            is_master = await self.db.is_master(session_id)
            if not is_master:
                allowed, _ = await self.db.check_permission(session_id, None, action="proactive")
                if not allowed:
                    return False

        # 1. 检查角色开关
        if character.get("enable_proactive", 1) == 0:
            return False

        # 2. 检查深夜作息防打扰
        circadian = self.state_machine.check_circadian_rhythm(character)
        if circadian.get("is_sleeping"):
            return False

        sid = str(session_id)
        now = time.time()
        last_msg = self._last_message_time.get(sid, now)
        silent_seconds = now - last_msg

        # 距上次主动开口至少间隔 2 小时 (7200秒)
        last_proactive = self._last_proactive_time.get(sid, 0)
        if now - last_proactive < 7200:
            return False

        # 3. 阶梯概率判定 (Ladder Dice)
        roll = random.random()
        if silent_seconds >= 7200:
            trigger = roll < 0.35
        elif silent_seconds >= 3600:
            trigger = roll < 0.20
        elif silent_seconds >= 1800:
            trigger = roll < 0.08
        else:
            trigger = False

        if trigger:
            self._last_proactive_time[sid] = now
            logger.info(f"Proactive dice triggered for session {sid} (silent: {int(silent_seconds/60)}m)")

        return trigger

    async def get_proactive_speech(self, character: Dict[str, Any]) -> str:
        """从台词库、近期 B 站见闻或预设中随机挑选主动搭讪台词"""
        char_id = character["id"]

        # 优先按概率自然提起近期刚在 B 站刷到的高分视频趣事
        try:
            highlights = await self.db.get_recent_bilibili_highlights(char_id, hours=24, limit=2)
            if highlights and random.random() < 0.45:
                top = highlights[0]
                title = str(top.get("title") or "").strip()
                react = str(top.get("reaction") or "").strip()
                if title and react:
                    return f"刚才在B站刷到《{title[:22]}》，{react[:45]}"
        except Exception:
            pass

        lines = await self.db.get_lines(char_id)
        proactive_lines = [
            l.get("content", l.get("line_text", ""))
            for l in lines
            if l.get("category") in ["daily", "日常", "心声", "傲娇", "inner_voice", "tsundere"]
        ]
        if proactive_lines:
            return random.choice(proactive_lines)

        fallback_candidates = [
            "戳戳……你们怎么都不说话啦？",
            "突然冒泡！有人在摸鱼吗？",
            "本鱼游过来巡视一下~ 咕噜噜。",
            "大家都在忙什么呢，本座稍微有点无聊了。"
        ]
        return random.choice(fallback_candidates)
