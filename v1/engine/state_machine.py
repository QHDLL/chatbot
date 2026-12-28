"""
七维情绪四道闸阻尼算法与生理状态机 (State Machine)
实现大肥鱼灵魂核心机制：
1. 四道闸：死区闸、步长闸、极值阻尼闸、隔夜留余温
2. Token饱腹感状态机与深夜作息生物节律感知
"""

import json
import logging
import math
import random
import time
from datetime import datetime, time as dtime
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger("chatbot.engine.StateMachine")

# 7 维情绪标准键（兼容数据库真实列名）
MOOD_KEYS = ["happy", "sad", "tsundere", "chill", "touched", "shy", "alert"]
DB_MOOD_KEYS = ["happy", "wronged", "tsundere", "lazy", "touched", "shy", "alert"]
MOOD_KEY_ALIASES = {
    "sad": "wronged",
    "chill": "lazy",
    "wronged": "wronged",
    "lazy": "lazy",
    "happy": "happy",
    "tsundere": "tsundere",
    "touched": "touched",
    "shy": "shy",
    "alert": "alert",
}

# 外部事件（如刷 B 站视频/评论）的分级情绪影响限幅配置
EXTERNAL_MOOD_TIERS = {
    "video": {"step_limit": 3, "deadband": 1, "daily_cap": 8},
    "stranger_comment": {"step_limit": 4, "deadband": 1, "daily_cap": 10},
    "master_comment": {"step_limit": 15, "deadband": 2, "daily_cap": 0},  # 0 表示遵循常规极值阻尼，无额外日上限
}


class StateMachine:
    def __init__(self, db):
        self.db = db
        # 内存中记录角色的当前会话 Token 累计使用量
        self._token_counters: Dict[int, int] = {}
        # 记录角色上次对话日期 (YYYY-MM-DD) 用于隔夜余温判定
        self._last_active_date: Dict[int, str] = {}
        # 记录外部来源（video / stranger_comment）每日各维度累计情绪变动量: {(char_id, tier, date): {mood_key: abs_sum}}
        self._external_daily_budget: Dict[Tuple[int, str, str], Dict[str, int]] = {}

    def get_token_fullness_state(self, character_id: int, character_config: Dict[str, Any]) -> Tuple[str, str]:
        """依据 Token 累加值计算饱腹感生理阶段
        返回: (阶段标识, 状态生动描述)
        """
        token_count = self._token_counters.get(character_id, 0)
        # 读取配置阈值
        tired_threshold = character_config.get("token_tired_threshold", 4000)
        exhausted_threshold = character_config.get("token_exhausted_threshold", 8000)

        if token_count < tired_threshold * 0.5:
            return "energetic", "精力充沛，神采奕奕，充满说话与吐槽的兴致"
        elif token_count < tired_threshold:
            return "normal", "处于正常状态，反应灵敏，状态良好"
        elif token_count < exhausted_threshold:
            return "sluggish", "脑力消耗较多，感到略微晕碳疲惫，开始有些懒洋洋想要摸鱼"
        else:
            return "exhausted", "今天说话太多了，已达到晕碳极度疲倦期，回复趋向极其简短、打哈欠、渴望休息"

    def record_tokens(self, character_id: int, tokens: int):
        """记录该角色消耗的 Token"""
        self._token_counters[character_id] = self._token_counters.get(character_id, 0) + max(0, tokens)

    def reset_tokens(self, character_id: int):
        """重置 Token 计数（例如新的一天）"""
        self._token_counters[character_id] = 0

    def check_circadian_rhythm(self, character_config: Dict[str, Any]) -> Dict[str, Any]:
        """检查当前时刻是否处于角色的就寝作息时段
        默认就寝时间：23:30 ~ 07:30
        """
        now = datetime.now()
        current_time = now.time()

        bedtime_str = character_config.get("bedtime_start", "23:30")
        wake_str = character_config.get("bedtime_end", "07:30")

        try:
            b_hour, b_min = map(int, bedtime_str.split(":"))
            w_hour, w_min = map(int, wake_str.split(":"))
            bedtime = dtime(b_hour, b_min)
            waketime = dtime(w_hour, w_min)
        except Exception:
            bedtime = dtime(23, 30)
            waketime = dtime(7, 30)

        # 跨午夜区间判断
        if bedtime > waketime:
            is_sleeping = (current_time >= bedtime) or (current_time < waketime)
        else:
            is_sleeping = bedtime <= current_time < waketime

        if is_sleeping:
            return {
                "is_sleeping": True,
                "prompt_hint": "现在是深夜就寝时间。你本该在被窝里呼呼大睡，突然被叫醒，带有浓浓的困意、迷糊、起床气，抱怨对方这么晚还不睡。",
                "status_label": "🌙 睡眠时段（起床气与迷糊）"
            }
        else:
            return {
                "is_sleeping": False,
                "prompt_hint": "现在处于正常活动时间。",
                "status_label": "☀️ 清醒活跃时段"
            }

    async def get_or_init_mood(self, character_id: int) -> Dict[str, Any]:
        """获取或初始化角色的七维情绪记录，并检查隔夜余温"""
        mood_record = await self.db.get_mood(character_id)
        if not mood_record:
            mood_record = {
                "character_id": character_id,
                "happy": 50,
                "sad": 10,
                "tsundere": 40,
                "chill": 60,
                "touched": 20,
                "shy": 15,
                "alert": 20,
                "step_limit": 20,
                "deadband": 3,
                "extreme_damping": 0.6,
                "overnight_retention": 1,
            }
            await self.db.update_mood(character_id, mood_record)

        # 隔夜余温闸处理
        if mood_record.get("overnight_retention", 1) == 1:
            today_str = datetime.now().strftime("%Y-%m-%d")
            last_date = self._last_active_date.get(character_id)
            if last_date and last_date != today_str:
                # 跨天衰减：保留 25% 昨天余温，75% 回归基准线 (基准线: happy=50, tsundere=30, chill=50, 其余=10)
                baseline = {
                    "happy": 50, "sad": 10, "tsundere": 30,
                    "chill": 50, "touched": 10, "shy": 10, "alert": 15
                }
                for k in MOOD_KEYS:
                    cur = mood_record.get(k, 30)
                    base = baseline.get(k, 20)
                    # new = base + (cur - base) * 0.25
                    new_val = int(round(base + (cur - base) * 0.25))
                    mood_record[k] = max(0, min(100, new_val))
                await self.db.update_mood(character_id, mood_record)
                self.reset_tokens(character_id)
            self._last_active_date[character_id] = today_str

        return mood_record

    def apply_four_gates(
        self,
        current_val: int,
        delta: int,
        step_limit: int = 20,
        deadband: int = 3,
        damping_coeff: float = 0.6
    ) -> int:
        """核心：四道闸阻尼算法
        1. 死区闸：|delta| < deadband 视为 0
        2. 步长闸：|delta| <= step_limit 截断
        3. 极值阻尼闸：越逼近 0 或 100，阻尼阻力越大
        """
        # Gate 1: 死区闸 (Deadband)
        if abs(delta) < deadband:
            return current_val

        # Gate 2: 步长闸 (Step Limit)
        if delta > step_limit:
            delta = step_limit
        elif delta < -step_limit:
            delta = -step_limit

        # Gate 3: 极值阻尼闸 (Extreme Damping)
        # 目标是若向两极靠近，增幅受到 (1 - (dist_to_center/50)^2 * coeff) 衰减
        if delta > 0:
            # 向上冲，越靠近 100 阻力越大
            distance_to_edge = max(0, 100 - current_val)
            damping_factor = max(0.1, (distance_to_edge / 100.0) ** damping_coeff)
            effective_delta = delta * damping_factor
        else:
            # 向下落，越靠近 0 阻力越大
            distance_to_edge = max(0, current_val)
            damping_factor = max(0.1, (distance_to_edge / 100.0) ** damping_coeff)
            effective_delta = delta * damping_factor

        result = int(round(current_val + effective_delta))
        return max(0, min(100, result))

    def evaluate_text_triggers(self, user_text: str, character_config: Dict[str, Any]) -> Dict[str, int]:
        """基于用户发言内容与配置的触发词规则匹配情绪增减量"""
        deltas: Dict[str, int] = {k: 0 for k in MOOD_KEYS}
        raw_rules = character_config.get("mood_triggers", "[]")
        rules = []
        if isinstance(raw_rules, str):
            try:
                rules = json.loads(raw_rules)
            except Exception:
                rules = []
        elif isinstance(raw_rules, list):
            rules = raw_rules

        text_lower = user_text.lower()
        for rule in rules:
            kw = rule.get("keyword", "").strip().lower()
            if kw and kw in text_lower:
                mood_type = rule.get("mood", "")
                change = rule.get("change", 0)
                if mood_type in deltas:
                    deltas[mood_type] += change

        return deltas

    async def update_mood_after_dialogue(
        self,
        character_id: int,
        user_text: str,
        ai_reply: str,
        character_config: Dict[str, Any]
    ) -> Dict[str, Any]:
        """对话后更新七维情绪并存库"""
        mood_record = await self.get_or_init_mood(character_id)
        step_limit = mood_record.get("step_limit", 20)
        deadband = mood_record.get("deadband", 3)
        damping_coeff = mood_record.get("extreme_damping", 0.6)

        # 1. 触发词增量
        trigger_deltas = self.evaluate_text_triggers(user_text, character_config)

        # 2. 从 AI 回复中抽取情绪标签，如 [mood:tsundere+15] 或 [mood:happy]
        tag_deltas = self._parse_mood_tags_from_reply(ai_reply)

        # 3. 合并增量并通过四道闸
        for k in MOOD_KEYS:
            d = trigger_deltas.get(k, 0) + tag_deltas.get(k, 0)
            if d != 0:
                current_val = mood_record.get(k, 30)
                new_val = self.apply_four_gates(current_val, d, step_limit, deadband, damping_coeff)
                mood_record[k] = new_val

        await self.db.update_mood(character_id, mood_record)
        return mood_record

    def _parse_mood_tags_from_reply(self, reply: str) -> Dict[str, int]:
        """从模型回复中提取情绪标签（如 [mood:happy] 或 [mood:tsundere+10]）"""
        import re
        deltas: Dict[str, int] = {}
        matches = re.findall(r"\[mood:([a-zA-Z]+)(?:([+-]\d+))?\]", reply)
        for mood_name, change_str in matches:
            mood_name = mood_name.lower()
            if mood_name in MOOD_KEYS:
                val = int(change_str) if change_str else 10
                deltas[mood_name] = deltas.get(mood_name, 0) + val
        return deltas

    async def apply_external_mood_delta(
        self,
        character_id: int,
        raw_delta: Dict[str, Any],
        source_tier: str = "video",
    ) -> Dict[str, int]:
        """按外部来源等级施加受限幅与每日上限保护的七维情绪微调
        source_tier:
          - 'video': 刷视频产生的微幅影响（单次 <= ±3，每日每维度累计 <= ±8）
          - 'stranger_comment': 路人评论产生的轻度影响（单次 <= ±4，每日每维度累计 <= ±10）
          - 'master_comment': 主人评论/艾特产生的高权重影响（单次 <= ±15，走常规极值阻尼）
        返回实际生效的各维度变化量字典。
        """
        if not isinstance(raw_delta, dict) or not raw_delta:
            return {}

        tier_cfg = EXTERNAL_MOOD_TIERS.get(source_tier, EXTERNAL_MOOD_TIERS["video"])
        step_limit = int(tier_cfg["step_limit"])
        deadband = int(tier_cfg["deadband"])
        daily_cap = int(tier_cfg["daily_cap"])

        mood_record = await self.get_or_init_mood(character_id)
        damping_coeff = float(mood_record.get("extreme_damping", 0.6))
        today_str = datetime.now().strftime("%Y-%m-%d")
        budget_key = (int(character_id), source_tier, today_str)
        used_today = self._external_daily_budget.setdefault(budget_key, {})

        applied: Dict[str, int] = {}
        changed = False

        for raw_k, raw_v in raw_delta.items():
            db_key = MOOD_KEY_ALIASES.get(str(raw_k).strip().lower())
            if not db_key or db_key not in DB_MOOD_KEYS:
                continue
            try:
                delta_val = int(round(float(raw_v)))
            except Exception:
                continue
            if delta_val == 0:
                continue

            # 每日累计限幅校验（video / stranger_comment）
            if daily_cap > 0:
                already = used_today.get(db_key, 0)
                remain = max(0, daily_cap - already)
                if remain <= 0:
                    continue
                if abs(delta_val) > remain:
                    delta_val = remain if delta_val > 0 else -remain

            cur_val = int(round(float(mood_record.get(db_key, 30.0))))
            new_val = self.apply_four_gates(
                cur_val, delta_val, step_limit=step_limit, deadband=deadband, damping_coeff=damping_coeff
            )
            actual_diff = new_val - cur_val
            if actual_diff != 0:
                mood_record[db_key] = float(new_val)
                applied[db_key] = actual_diff
                if daily_cap > 0:
                    used_today[db_key] = used_today.get(db_key, 0) + abs(actual_diff)
                changed = True

        if changed:
            await self.db.update_mood(character_id, mood_record)
        return applied
