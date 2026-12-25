"""
OneBot v11 CQ 码解析与构建工具
- 解析文本中的 CQ 码为 MessageSegment 列表
- 构建图片 CQ 码 [CQ:image,file=...] 与 @ CQ 码 [CQ:at,qq=...]
"""

import re
from pathlib import Path
from typing import Any, Dict, List
from core.types import MessageSegment


class CQCodeUtil:
    """CQ 码工具类"""

    @staticmethod
    def parse_raw_message(raw_msg: str) -> List[MessageSegment]:
        """将包含 CQ 码的字符串解析为 MessageSegment 结构体列表"""
        segments: List[MessageSegment] = []
        if not raw_msg:
            return segments

        pattern = re.compile(r"\[CQ:([a-zA-Z0-9_-]+)((?:,[a-zA-Z0-9_-]+=[^,\]]*)*)\]")
        last_idx = 0

        for match in pattern.finditer(raw_msg):
            start, end = match.span()
            if start > last_idx:
                text_part = raw_msg[last_idx:start]
                if text_part:
                    segments.append(MessageSegment(type="text", data={"text": text_part}))

            cq_type = match.group(1)
            raw_params = match.group(2)
            data: Dict[str, Any] = {}
            if raw_params:
                for param in raw_params.strip(",").split(","):
                    if "=" in param:
                        k, v = param.split("=", 1)
                        # 反转义
                        v = v.replace("&#44;", ",").replace("&#91;", "[").replace("&#93;", "]").replace("&amp;", "&")
                        data[k.strip()] = v.strip()

            segments.append(MessageSegment(type=cq_type, data=data))
            last_idx = end

        if last_idx < len(raw_msg):
            text_part = raw_msg[last_idx:]
            if text_part:
                segments.append(MessageSegment(type="text", data={"text": text_part}))

        return segments

    @staticmethod
    def image(file_or_url: str) -> str:
        """构建图片 CQ 码"""
        if file_or_url.startswith("/uploads/") or file_or_url.startswith("uploads/"):
            clean = file_or_url.lstrip("/")
            local_p = Path(__file__).resolve().parent.parent / "data" / clean
            if local_p.exists():
                return f"[CQ:image,file=file:///{local_p.resolve()}]"
        if file_or_url.startswith("/data/") or file_or_url.startswith("data/"):
            clean = file_or_url.lstrip("/")
            local_p = Path(__file__).resolve().parent.parent / clean
            if local_p.exists():
                return f"[CQ:image,file=file:///{local_p.resolve()}]"
        p = Path(file_or_url)
        if p.exists():
            return f"[CQ:image,file=file:///{p.resolve()}]"
        return f"[CQ:image,file={file_or_url}]"

    @staticmethod
    def at(qq: int) -> str:
        """构建 @ 成员 CQ 码"""
        return f"[CQ:at,qq={qq}]"

    @staticmethod
    def reply(message_id: int) -> str:
        """构建回复引用 CQ 码"""
        return f"[CQ:reply,id={message_id}]"


cq_util = CQCodeUtil()
