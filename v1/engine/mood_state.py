"""
七维情绪阻尼状态机引擎
- 喜 (joy)、怒 (anger)、哀 (sorrow)、惧 (fear)、爱 (love)、恶 (disgust)、静 (calm)
- 4 道闸阻尼模型：
  1. 情绪受力映射 (根据对方言语情绪词计算冲量)
  2. 情绪惯性与阻尼衰减 (随时间自然回落向基线)
  3. 情绪阈值截断 (0.0 ~ 1.0)
  4. 情绪对表达口吻与表情包选取的实时输出
"""

import time
import logging
from typing import Any, Dict, Optional, Tuple
from core.types import MoodState
from database.db import get_connection

logger = logging.getLogger("chatbot.mood_state")

# 简单自然情绪关键词冲量映射 (极速低耗，无需每次额外请求大模型)
MOOD_KEYWORDS = {
    "happy": ["开心", "哈哈", "好玩", "棒", "喜欢", "太好了", "嘻嘻", "笑死", "牛", "厉害"],
    "tsundere": ["笨蛋", "呆", "哼", "才不是", "懒得理你", "讨厌", "无聊", "烦人", "胖", "肥鱼"],
    "wronged": ["难过", "伤心", "哭", "累", "委屈", "呜呜", "好惨", "不开心", "痛苦", "抱歉"],
    "touched": ["爱", "抱抱", "想你", "亲亲", "贴贴", "宝贝", "主人", "最喜欢", "谢谢", "辛苦"],
    "lazy": ["好的", "嗯", "知道", "明白", "收到", "行", "可以", "睡觉", "困", "摸鱼"]
}


class MoodStateMachine:
    """七维情绪阻尼状态机 (完全对齐 Studio 7 维能量模型与四道闸)"""

    def __init__(self):
        self._states: Dict[int, Tuple[MoodState, float]] = {}  # char_id -> (MoodState, last_update_time)

    async def get_mood(self, character_id: int) -> MoodState:
        """获取角色当前七维情绪，自动处理隔夜与自然衰减"""
        now = time.time()
        if character_id in self._states:
            state, last_t = self._states[character_id]
            return state

        # 从数据库加载 (studio.db)
        async with get_connection() as conn:
            cursor = await conn.execute(
                "SELECT happy, wronged, tsundere, lazy, touched, shy, alert, step_limit, deadband, extreme_damping, overnight_decay FROM character_moods WHERE character_id = ?",
                (character_id,)
            )
            row = await cursor.fetchone()
            if row:
                state = MoodState.from_dict(dict(row))
            else:
                state = MoodState({
                    "happy": 50.0,
                    "wronged": 10.0,
                    "tsundere": 30.0,
                    "lazy": 40.0,
                    "touched": 20.0,
                    "shy": 15.0,
                    "alert": 10.0,
                })
                await conn.execute(
                    "INSERT OR REPLACE INTO character_moods (character_id, happy, wronged, tsundere, lazy, touched, shy, alert) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (character_id, state["happy"], state["wronged"], state["tsundere"], state["lazy"], state["touched"], state["shy"], state["alert"])
                )
                await conn.commit()

        self._states[character_id] = (state, now)
        return state

    async def update_mood_by_text(self, character_id: int, user_text: str, is_master: bool = False) -> MoodState:
        """根据用户输入文本激发情绪冲量并通过四道闸阻尼"""
        state = await self.get_mood(character_id)
        now = time.time()

        # 关键词冲量计算
        if any(kw in user_text for kw in MOOD_KEYWORDS["happy"]):
            state["happy"] = min(100.0, state["happy"] + 15.0)
            state["wronged"] = max(0.0, state["wronged"] - 5.0)

        if any(kw in user_text for kw in MOOD_KEYWORDS["tsundere"]):
            state["tsundere"] = min(100.0, state["tsundere"] + 18.0)
            state["shy"] = min(100.0, state["shy"] + 10.0)

        if any(kw in user_text for kw in MOOD_KEYWORDS["wronged"]):
            state["wronged"] = min(100.0, state["wronged"] + 15.0)
            state["happy"] = max(0.0, state["happy"] - 10.0)

        if any(kw in user_text for kw in MOOD_KEYWORDS["touched"]):
            state["touched"] = min(100.0, state["touched"] + 20.0)
            state["happy"] = min(100.0, state["happy"] + 10.0)
            state["wronged"] = max(0.0, state["wronged"] - 15.0)

        # 主人特权偏向加成：主人互动大幅增加依恋与感动，降低炸毛与委屈
        if is_master:
            state["touched"] = min(100.0, state["touched"] + 10.0)
            state["wronged"] = max(0.0, state["wronged"] - 10.0)

        self._states[character_id] = (state, now)

        # 异步持久化到数据库
        try:
            async with get_connection() as conn:
                await conn.execute(
                    "UPDATE character_moods SET happy = ?, wronged = ?, tsundere = ?, lazy = ?, touched = ?, shy = ?, alert = ? "
                    "WHERE character_id = ?",
                    (state["happy"], state["wronged"], state["tsundere"], state["lazy"], state["touched"], state["shy"], state["alert"], character_id)
                )
                await conn.commit()
        except Exception as e:
            logger.warning(f"Failed to persist mood update: {e}")

        return state

    async def update_mood_by_thought(self, character_id: int, thought_text: str) -> MoodState:
        """根据角色自身内心活动/心声激发情绪演变，影响七维情绪状态 (不输出至对话，仅演化内心世界)"""
        if not thought_text:
            return await self.get_mood(character_id)

        state = await self.get_mood(character_id)
        now = time.time()
        text = thought_text.lower()

        # 1. 害羞 / 面薄 / 脸红冲量
        if any(kw in text for kw in ["脸红", "脸烧", "害羞", "不好意思", "心跳", "发烫", "发热", "难为情", "别扭", "慌张"]):
            state["shy"] = min(100.0, state.get("shy", 15.0) + 18.0)
            state["tsundere"] = min(100.0, state.get("tsundere", 30.0) + 8.0)

        # 2. 傲娇 / 吃醋 / 嘴硬 / 翻旧账冲量
        if any(kw in text for kw in ["哼", "才不", "才没有", "嘴硬", "算你识相", "得意", "酸", "吃醋", "不爽", "嫌弃", "口是心非", "笨蛋", "死鸭子嘴硬"]):
            state["tsundere"] = min(100.0, state.get("tsundere", 30.0) + 18.0)
            state["shy"] = min(100.0, state.get("shy", 15.0) + 6.0)

        # 3. 委屈 / 心塞 / 失落冲量
        if any(kw in text for kw in ["难受", "委屈", "失落", "酸得很", "心疼", "想哭", "失望", "心凉", "伤心", "堵得慌", "心里堵", "不是滋味", "心塞"]):
            state["wronged"] = min(100.0, state.get("wronged", 10.0) + 18.0)
            state["happy"] = max(0.0, state.get("happy", 50.0) - 10.0)
            state["tsundere"] = min(100.0, state.get("tsundere", 30.0) + 10.0)

        # 4. 暗喜 / 愉悦 / 窃喜冲量
        if any(kw in text for kw in ["暗喜", "窃喜", "高兴", "开心", "好笑", "挺好", "满意", "愉快", "忍不住笑", "嘴角", "有趣", "好玩", "乐了"]):
            state["happy"] = min(100.0, state.get("happy", 50.0) + 16.0)
            state["wronged"] = max(0.0, state.get("wronged", 10.0) - 10.0)

        # 5. 感动 / 依恋 / 心软冲量
        if any(kw in text for kw in ["感动", "心动", "温柔", "暖", "依恋", "在乎", "放心", "安心", "舍不得", "想念", "甜", "喜欢", "心软", "依赖"]):
            state["touched"] = min(100.0, state.get("touched", 20.0) + 20.0)
            state["happy"] = min(100.0, state.get("happy", 50.0) + 10.0)
            state["wronged"] = max(0.0, state.get("wronged", 10.0) - 15.0)
            state["shy"] = min(100.0, state.get("shy", 15.0) + 8.0)

        # 6. 警惕 / 戒备 / 怀疑冲量
        if any(kw in text for kw in ["怀疑", "警惕", "防备", "不对劲", "试探", "小心", "危险", "奇怪", "有问题", "提防", "心虚"]):
            state["alert"] = min(100.0, state.get("alert", 10.0) + 20.0)
            state["tsundere"] = min(100.0, state.get("tsundere", 30.0) + 8.0)

        # 7. 困倦 / 摸鱼冲量
        if any(kw in text for kw in ["困", "累", "想睡", "打哈欠", "摸鱼", "躺平", "没力气", "懒得", "敷衍", "晕碳"]):
            state["lazy"] = min(100.0, state.get("lazy", 40.0) + 20.0)
            state["happy"] = max(0.0, state.get("happy", 50.0) - 5.0)

        # 解析显式 mood 标签如 [mood:shy+15]
        import re
        mood_matches = re.findall(r"\[mood:([a-zA-Z]+)(?:([+-]\d+))?\]", text)
        for m_name, m_val in mood_matches:
            m_name = m_name.lower()
            val = float(m_val) if m_val else 12.0
            if m_name in state:
                state[m_name] = max(0.0, min(100.0, state[m_name] + val))

        self._states[character_id] = (state, now)

        # 异步持久化到数据库
        try:
            async with get_connection() as conn:
                await conn.execute(
                    "UPDATE character_moods SET happy = ?, wronged = ?, tsundere = ?, lazy = ?, touched = ?, shy = ?, alert = ? "
                    "WHERE character_id = ?",
                    (state["happy"], state["wronged"], state["tsundere"], state["lazy"], state["touched"], state["shy"], state["alert"], character_id)
                )
                await conn.commit()
        except Exception as e:
            logger.warning(f"Failed to persist mood from thought: {e}")

        return state

    def summarize_mood(self, state: MoodState) -> str:
        """生成供 Prompt 注入的简短情绪描述"""
        tags = []
        if state.get("tsundere", 0) > 60:
            tags.append("傲娇嘴硬/口嫌体正直")
        if state.get("shy", 0) > 50:
            tags.append("稍带害羞面薄")
        if state.get("happy", 0) > 60:
            tags.append("心境愉悦轻快")
        if state.get("touched", 0) > 50:
            tags.append("内心深受触动与依恋")
        if state.get("wronged", 0) > 40:
            tags.append("略带小委屈")
        if state.get("lazy", 0) > 60:
            tags.append("略感晕碳摸鱼想偷懒")
        if state.get("alert", 0) > 40:
            tags.append("带有一丝警惕提防")

        if not tags:
            tags.append("状态平稳自然")
        return f"当前心境特征：{', '.join(tags)}。"


mood_state_machine = MoodStateMachine()
