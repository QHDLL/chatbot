"""
思维链心声解析器 (Thinking Monologue Parser)
利用 DeepSeek-R1 等模型的原生 <think> 标签，解析真实心理活动，
并按 20%~30% 概率将核心吐槽转化为 `*(内心独白)*` 随文本附带输出，产生强烈的傲娇反差萌。
"""

from __future__ import annotations

import logging
import random
import re
from typing import Any, Optional, Tuple

logger = logging.getLogger("chatbot.engine.Thinking")


class ThinkingResult(tuple):
    """思维链解析结果，兼容 (clean_reply, monologue) 二元组拆包与属性访问"""
    def __new__(cls, clean_reply: str, monologue: Optional[str] = None, raw_think: Optional[str] = None):
        return super().__new__(cls, (clean_reply, monologue))

    def __init__(self, clean_reply: str, monologue: Optional[str] = None, raw_think: Optional[str] = None):
        self.clean_reply = clean_reply
        self.monologue = monologue
        self.raw_think = raw_think


class ThinkingParser:
    def __init__(self, monologue_probability: float = 0.0):
        self.monologue_probability = monologue_probability

    def parse(self, text: Any) -> ThinkingResult:
        """解析模型回复中的 <think>...</think> 标签与 [mood:...]、[心声:...] 等系统与心理标签
        返回: ThinkingResult(clean_reply, monologue, raw_think)，默认支持 (clean_reply, monologue) 二元组拆包
        """
        raw_think = None
        if not isinstance(text, str):
            if hasattr(text, "completion_text") and text.completion_text:
                clean_reply = str(text.completion_text)
            elif hasattr(text, "choices") and text.choices:
                choice = text.choices[0]
                if hasattr(choice, "message") and hasattr(choice.message, "content"):
                    clean_reply = str(choice.message.content or "")
                elif hasattr(choice, "text"):
                    clean_reply = str(choice.text or "")
                else:
                    clean_reply = str(text)
            else:
                clean_reply = str(text) if text is not None else ""
        else:
            clean_reply = text or ""

        match = re.search(r"<think>(.*?)</think>", clean_reply, flags=re.DOTALL)
        if match:
            raw_think = match.group(1).strip()
            clean_reply = re.sub(r"<think>.*?</think>", "", clean_reply, flags=re.DOTALL).strip()
        else:
            match_code = re.search(r"```thinking\s*(.*?)\s*```", clean_reply, flags=re.DOTALL)
            if match_code:
                raw_think = match_code.group(1).strip()
                clean_reply = re.sub(r"```thinking\s*.*?\s*```", "", clean_reply, flags=re.DOTALL).strip()

        # 尝试提取 [心声: ...]、[内心独白: ...] 等作为 monologue 供控制台调试查看
        monologue_match = re.search(r"[\[\(（【]\s*(?:心声|内心独白|心理活动|思考|内心戏|吐槽|独白)\s*[:：]\s*(.*?)[\]\)）】]", clean_reply, flags=re.DOTALL)
        extracted_monologue = None
        if monologue_match:
            extracted_monologue = monologue_match.group(1).strip()
            if not raw_think:
                raw_think = extracted_monologue

        # 无论是否有 <think> 标签，都坚决清洗掉所有心声、内心独白与系统元指令、情绪标签
        clean_reply = re.sub(r"[\[\(（【]\s*(?:心声|内心独白|心理活动|思考|内心戏|吐槽|独白)\s*[:：].*?[\]\)）】]", "", clean_reply, flags=re.DOTALL | re.IGNORECASE).strip()
        clean_reply = re.sub(r"\[(mood|emoji|state|action):[^\]]+\]", "", clean_reply, flags=re.IGNORECASE).strip()
        clean_reply = re.sub(r"\[mood\s*:[^\]]+\]", "", clean_reply, flags=re.IGNORECASE).strip()
        clean_reply = re.sub(r"\n{3,}", "\n\n", clean_reply).strip()

        # 判定心声内容：若有显式心声标签则优先使用；若有 <think> 思考链则作为内在心理活动
        # 供情绪状态机演化与表情包匹配使用（对外输出时 compose_final_text 默认严格隔离不发送）
        monologue = extracted_monologue or raw_think

        return ThinkingResult(clean_reply, monologue, raw_think)

    def _extract_punchy_monologue(self, think_text: str) -> Optional[str]:
        """从冗长的思考链中提取最有性格味道的简短一两句话"""
        sentences = re.split(r"[。\n！!？?]", think_text)
        candidates = []
        for s in sentences:
            s_clean = s.strip()
            if 6 <= len(s_clean) <= 25:
                if any(bad in s_clean for bad in ["用户", "系统", "指令", "提示词", "回复格式", "应该保持", "扮演"]):
                    continue
                candidates.append(s_clean)

        if candidates:
            chosen = random.choice(candidates)
            return f"*({chosen})*"
        return None

    def compose_final_text(self, clean_reply: str, monologue: Optional[str] = None, enable_monologue: bool = False) -> str:
        """组合最终发送给用户的文本内容（默认绝不附加心声或内心独白，保证输出纯粹对白）"""
        if enable_monologue and monologue:
            return f"{clean_reply} {monologue}".strip()
        return clean_reply


thinking_parser = ThinkingParser()
