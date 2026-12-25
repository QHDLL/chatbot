"""
拟人化打字机延迟与标点断句连发 (Typing & Delivery Engine)
1. 按字数精确计算打字延迟 (字数 * 25ms + 随机扰动)，消除机械秒回感
2. 标点断句连发：按句号/感叹号/换行将一段话拆分为 2~3 条短消息连发，营造真人打字节奏
"""

import asyncio
import logging
import random
import re
from typing import List

logger = logging.getLogger("chatbot.engine.Typing")


class TypingDelivery:
    def __init__(self, char_delay_ms: float = 25.0, min_delay_sec: float = 0.4, max_delay_sec: float = 2.5):
        self.char_delay_ms = char_delay_ms
        self.min_delay_sec = min_delay_sec
        self.max_delay_sec = max_delay_sec

    def calculate_typing_delay(self, text: str) -> float:
        """根据文本长度与标点计算拟真的人类打字时间"""
        char_count = len(text.strip())
        base_sec = (char_count * self.char_delay_ms) / 1000.0
        # 加入随机生理扰动
        jitter = random.uniform(0.1, 0.4)
        delay = base_sec + jitter
        return max(self.min_delay_sec, min(self.max_delay_sec, delay))

    def split_sentences_for_burst(self, text: str, max_bursts: int = 3) -> List[str]:
        """将一段文本按标点符号断句分段，转化为真人在 QQ 中连发的多条短消息
        例如："哼，你还知道来找我啊？我都快饿扁了！"
        拆分为：
        1. "哼，你还知道来找我啊？"
        2. "我都快饿扁了！"
        """
        text = text.strip()
        if not text:
            return []

        # 若字数很短 (小于等于 22 字)，直接单条发送即可，无需拆解
        if len(text) <= 22:
            return [text]

        # 按照断句标点拆分（保留标点）
        # 匹配断句符号：。！？!?~…\n
        raw_parts = re.split(r"([。！？!?~\n]+)", text)
        segments = []
        cur = ""
        for i in range(0, len(raw_parts), 2):
            content = raw_parts[i]
            punct = raw_parts[i + 1] if i + 1 < len(raw_parts) else ""
            combined = (content + punct).strip()
            if not combined:
                continue

            # 如果当前段落太短（比如小于 5 字），合并到前一段或后一段
            if cur and len(cur) < 8:
                cur += combined
            else:
                if cur:
                    segments.append(cur)
                cur = combined

        if cur:
            segments.append(cur)

        # 控制最大连发条数不超过 max_bursts，多余的合并到最后一条
        if len(segments) > max_bursts:
            head = segments[:max_bursts - 1]
            tail = "".join(segments[max_bursts - 1:])
            segments = head + [tail]

        return segments if segments else [text]

    async def simulate_typing(self, text: str):
        """异步等待打字机延迟"""
        delay = self.calculate_typing_delay(text)
        await asyncio.sleep(delay)
