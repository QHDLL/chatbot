"""
拟人化多气泡消息连发切分引擎
- 将长文本智能切分成 1~3 条贴合真人打字习惯的短气泡
- 依据标点符号（换行、句号、感叹号、问号）平滑断句
"""

import re
from typing import List


class BubbleSplitter:
    """消息气泡切分器"""

    def split_to_bubbles(
        self,
        text: str,
        max_splits: int = 3,
        max_chars: int = 40
    ) -> List[str]:
        """将回答切分成适合 QQ 发送的短气泡列表（保证无损、按序、绝对零重复）"""
        clean_text = text.strip()
        if not clean_text:
            return []

        if max_splits <= 1 or len(clean_text) <= max_chars:
            return [clean_text]

        # 优先检查是否有显式多行换行 (若用户或模型已自然换行，且行数适宜)
        raw_paragraphs = [p.strip() for p in clean_text.splitlines() if p.strip()]
        if 1 < len(raw_paragraphs) <= max_splits:
            return raw_paragraphs

        # 1. 第一级：按强标点（换行、句号、感叹号、问号、波浪号）拆分成原子句，保留标点
        raw_sentences = re.split(r"(?<=[。！？!？~\n])", clean_text)
        raw_sentences = [s.strip() for s in raw_sentences if s.strip()]

        # 2. 第二级：若某个句子仍远大于 max_chars，按弱标点（逗号、顿号、分号）进一步细分
        clauses = []
        for s in raw_sentences:
            if len(s) > max_chars:
                sub_parts = re.split(r"(?<=[，,、;；])", s)
                sub_parts = [p.strip() for p in sub_parts if p.strip()]
                if sub_parts:
                    clauses.extend(sub_parts)
                else:
                    clauses.append(s)
            else:
                clauses.append(s)

        if not clauses:
            return [clean_text]

        # 3. 严格无损贪心打包（绝对不丢失、不重复任何一个片段）
        bubbles: List[str] = []
        current = ""
        idx = 0
        total_clauses = len(clauses)

        while idx < total_clauses:
            clause = clauses[idx]

            # 如果已经到了最后一个允许切分的气泡（还剩最后一个名额），
            # 必须把后面所有剩余的片段全部合并到最后一个气泡中，彻底防止截断或重叠！
            if len(bubbles) == max_splits - 1:
                rest_clauses = clauses[idx:]
                final_bubble = (current + "".join(rest_clauses)).strip()
                bubbles.append(final_bubble)
                current = ""
                break

            # 正常打包累加
            if not current:
                current = clause
                idx += 1
            elif len(current) + len(clause) <= max_chars:
                current += clause
                idx += 1
            else:
                # 超过字数，当前气泡封包
                bubbles.append(current.strip())
                current = ""
                # 注意：idx 不增加，下一轮循环把这个 clause 放入新的气泡！

        if current.strip():
            bubbles.append(current.strip())

        return [b for b in bubbles if b]


bubble_splitter = BubbleSplitter()
