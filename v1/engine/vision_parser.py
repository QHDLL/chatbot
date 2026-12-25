"""
视觉与表情包解析引擎
- 桥接角色工坊 VisionEngine，提供单图/表情包解析能力
- 优先调度本地已安装的 Ollama 视觉模型或云端 Vision API
"""

import logging
from typing import Optional
from engine.vision_engine import CoreImage

logger = logging.getLogger("chatbot.vision_parser")


class VisionParser:
    """视觉解析器（代理调用角色工坊 VisionEngine）"""

    async def describe_image_url(self, image_url: str) -> Optional[str]:
        """下载图片并生成简明理解描述"""
        if not image_url:
            return None

        try:
            from web.studio_context import vision_engine
            img = CoreImage(file=image_url)
            desc = await vision_engine.describe_single_image(img)
            if desc:
                return desc
        except Exception as e:
            logger.warning(f"[VisionParser] 视觉引擎解析异常: {e}")

        # 若未配置或无法解析，返回简明占位提示，避免大模型死板复诵
        return "表情包/图片"


vision_parser = VisionParser()

