import asyncio
import base64
import hashlib
import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

import aiohttp

class CoreImage:
    def __init__(self, file: str = ""):
        self.file = str(file or "").strip()

    async def convert_to_base64(self) -> str:
        if not self.file:
            return ""
        if self.file.startswith("base64://"):
            return self.file[9:]
        if self.file.startswith("data:"):
            if "," in self.file:
                return self.file.split(",", 1)[1]
            return self.file
        # If it is a web URL (NapCat QQ multimedia URL)
        if self.file.startswith("http://") or self.file.startswith("https://"):
            try:
                async with aiohttp.ClientSession() as session:
                    async with session.get(self.file, timeout=aiohttp.ClientTimeout(total=12.0)) as resp:
                        if resp.status == 200:
                            img_bytes = await resp.read()
                            return base64.b64encode(img_bytes).decode("utf-8")
                        logger.warning(f"[CoreImage] Failed to download {self.file[:60]}... status={resp.status}")
            except Exception as e:
                logger.warning(f"[CoreImage] Error downloading image from {self.file[:60]}...: {e}")
                return ""
        # If it is a local file path
        try:
            local_p = Path(self.file)
            if local_p.exists() and local_p.is_file():
                with open(local_p, "rb") as f:
                    return base64.b64encode(f.read()).decode("utf-8")
        except Exception:
            pass
        return self.file

logger = logging.getLogger("chatbot.engine.Vision")

KNOWN_VISION_PATTERNS = [
    "vl",
    "vision",
    "minicpm-v",
    "llava",
    "bakllava",
    "cogvlm",
    "moondream",
    "omnilmm",
    "glm-4v",
    "internvl",
]

DEFAULT_VISION_PROMPT = (
    "请用一句话简要描述这张图片或表情包的内容与配文字。"
    "如果图片是表情包，请重点指出其表达的情绪、梗以及图片中的文字。"
    "请直接输出描述，格式如：[表情包：小猫探头，配字“真的吗我不信”，带有调侃怀疑意味]"
)


class VisionEngine:
    """多模态视觉识图与表情包解析引擎 (Vision & Meme Interpreter)
    
    解决纯文本模型 (如 DeepSeek-Flash / DeepSeek-R1) 无法理解 QQ 用户表情包与图片的问题：
    1. 接收 QQ 用户发送的表情包/图片 (CoreImage 组件)
    2. 调度本地 Ollama 视觉模型 (如 qwen2.5-vl, minicpm-v) 或云端 Vision API (SiliconFlow/OpenAI 兼容)
    3. 将图像提炼为精准生动的表情包语义描述，反注入提示词中，让角色完美读懂表情包并傲娇/契合人设地回复！
    """

    def __init__(self, db: Any, default_ollama_host: str = "http://127.0.0.1:11434"):
        self.db = db
        self.default_ollama_host = default_ollama_host.rstrip("/")
        self._cache: Dict[str, str] = {}
        self._cache_order: List[str] = []
        self._max_cache_size = 500
        self._last_installed_vision_models: List[str] = []

    def _get_cache(self, key: str) -> Optional[str]:
        return self._cache.get(key)

    def _set_cache(self, key: str, value: str):
        if key in self._cache:
            self._cache[key] = value
            return
        if len(self._cache_order) >= self._max_cache_size:
            oldest = self._cache_order.pop(0)
            self._cache.pop(oldest, None)
        self._cache[key] = value
        self._cache_order.append(key)

    async def detect_ollama_vision_models(self, ollama_host: Optional[str] = None) -> List[str]:
        """探测本地 Ollama 中安装的视觉多模态模型 (如 qwen2.5-vl, minicpm-v, llava 等)"""
        host = (ollama_host or self.default_ollama_host).rstrip("/")
        hosts_to_try = [host]
        if "localhost" in host:
            hosts_to_try.append(host.replace("localhost", "127.0.0.1"))
        elif "127.0.0.1" in host:
            hosts_to_try.append(host.replace("127.0.0.1", "localhost"))

        vision_models: List[str] = []
        async with aiohttp.ClientSession() as session:
            for h in hosts_to_try:
                try:
                    async with session.get(f"{h}/api/tags", timeout=aiohttp.ClientTimeout(total=3.0)) as resp:
                        if resp.status == 200:
                            data = await resp.json()
                            models = [m.get("name", "") for m in data.get("models", [])]
                            for m in models:
                                m_lower = m.lower()
                                if any(pat in m_lower for pat in KNOWN_VISION_PATTERNS):
                                    vision_models.append(m)
                            break
                except Exception as e:
                    logger.debug(f"Failed to probe Ollama tags at {h}: {e}")
                    continue

        self._last_installed_vision_models = vision_models
        return vision_models

    async def describe_single_image(self, img_comp: CoreImage) -> Optional[str]:
        """对单个 CoreImage 消息组件执行视觉解析"""
        if not img_comp:
            return None

        # 1. 获取全局视觉配置
        settings = await self.db.get_vision_settings()
        if not settings.get("enabled", True):
            return None

        mode = settings.get("mode", "auto")
        if mode == "disabled":
            return None

        # 2. 转换图片为 Base64 字符串
        try:
            b64_data = await img_comp.convert_to_base64()
            if not b64_data:
                return None
            if b64_data.startswith("base64://"):
                b64_data = b64_data[9:]
            elif b64_data.startswith("data:"):
                # 剥离前缀 data:image/...;base64,
                if "," in b64_data:
                    b64_data = b64_data.split(",", 1)[1]
        except Exception as e:
            logger.warning(f"[VisionEngine] Failed to convert image to base64: {e}")
            return None

        # 3. 检查 MD5 命中本地缓存 (表情包经常重复发送，秒速返回且零开销)
        cache_key = hashlib.md5(b64_data.encode("utf-8")).hexdigest()
        cached = self._get_cache(cache_key)
        if cached:
            logger.debug(f"[VisionEngine] Cache hit for meme ({cache_key[:8]}): {cached}")
            return cached

        prompt = settings.get("prompt") or DEFAULT_VISION_PROMPT

        # 4. 根据模式执行多模态调用
        description: Optional[str] = None
        try:
            if mode == "ollama":
                description = await self._call_ollama_vision(b64_data, prompt, settings)
            elif mode == "api":
                description = await self._call_cloud_vision_api(b64_data, prompt, settings)
            elif mode == "auto":
                # auto 模式智能降级策略：
                # 优先检测本地 Ollama 是否有视觉模型；若有则走本地（0延迟0费用）
                # 若无，检测是否配置了云端 API Key；若有则走云端
                vision_models = await self.detect_ollama_vision_models(settings.get("ollama_host"))
                if vision_models:
                    settings_copy = dict(settings)
                    settings_copy["ollama_model"] = vision_models[0]
                    description = await self._call_ollama_vision(b64_data, prompt, settings_copy)
                elif settings.get("api_key") and settings.get("api_base"):
                    description = await self._call_cloud_vision_api(b64_data, prompt, settings)
                else:
                    logger.info(
                        "[VisionEngine] 收到表情包但当前未检测到本地 Ollama 视觉模型 (如 qwen2.5-vl:7b)，"
                        "且未配置云端识图 API。可在角色工坊【调度中枢/表情包】中配置视觉引擎。"
                    )
                    return None
            elif mode == "passthrough":
                # 原生透传模式无需由本地转述
                return None
        except Exception as e:
            logger.error(f"[VisionEngine] Error calling vision model: {e}", exc_info=True)
            return None

        if description:
            clean_desc = description.strip()
            # 格式清洗与安全收尾
            if clean_desc.startswith("```") and clean_desc.endswith("```"):
                clean_desc = clean_desc.strip("`").strip()
            self._set_cache(cache_key, clean_desc)
            return clean_desc

        return None

    async def _call_ollama_vision(
        self, b64_data: str, prompt: str, settings: Dict[str, Any]
    ) -> Optional[str]:
        """通过本地 Ollama /api/chat 执行视觉解析"""
        host = (settings.get("ollama_host") or self.default_ollama_host).rstrip("/")
        model = settings.get("ollama_model")
        if not model:
            installed = await self.detect_ollama_vision_models(host)
            if installed:
                model = installed[0]
            else:
                logger.warning(
                    f"[VisionEngine] Ollama 未安装视觉模型 (推荐运行: ollama run qwen2.5-vl:7b)"
                )
                return None

        hosts_to_try = [host]
        if "localhost" in host:
            hosts_to_try.append(host.replace("localhost", "127.0.0.1"))
        elif "127.0.0.1" in host:
            hosts_to_try.append(host.replace("127.0.0.1", "localhost"))

        payload = {
            "model": model,
            "messages": [
                {
                    "role": "user",
                    "content": prompt,
                    "images": [b64_data],
                }
            ],
            "stream": False,
            "options": {
                "temperature": 0.2,
                "num_predict": 120,
            },
        }

        async with aiohttp.ClientSession() as session:
            for h in hosts_to_try:
                try:
                    async with session.post(
                        f"{h}/api/chat",
                        json=payload,
                        timeout=aiohttp.ClientTimeout(total=20.0),
                    ) as resp:
                        if resp.status == 200:
                            res_json = await resp.json()
                            msg = res_json.get("message", {})
                            return msg.get("content", "")
                        else:
                            err_text = await resp.text()
                            logger.warning(
                                f"[VisionEngine] Ollama returned status {resp.status}: {err_text[:200]}"
                            )
                except Exception as e:
                    logger.debug(f"[VisionEngine] Ollama try {h} failed: {e}")
                    continue

        return None

    async def _call_cloud_vision_api(
        self, b64_data: str, prompt: str, settings: Dict[str, Any]
    ) -> Optional[str]:
        """通过 OpenAI 兼容格式视觉 API (如 SiliconFlow / DashScope / OpenAI) 执行视觉解析"""
        api_base = (settings.get("api_base") or "https://api.siliconflow.cn/v1").rstrip("/")
        api_key = settings.get("api_key", "").strip()
        api_model = settings.get("api_model") or "Qwen/Qwen2.5-VL-72B-Instruct"

        if not api_key:
            logger.warning("[VisionEngine] Cloud Vision API key is empty.")
            return None

        url = f"{api_base}/chat/completions"
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": api_model,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {
                            "type": "image_url",
                            "image_url": {
                                "url": f"data:image/jpeg;base64,{b64_data}"
                            },
                        },
                    ],
                }
            ],
            "max_tokens": 150,
            "temperature": 0.2,
        }

        async with aiohttp.ClientSession() as session:
            try:
                async with session.post(
                    url,
                    headers=headers,
                    json=payload,
                    timeout=aiohttp.ClientTimeout(total=25.0),
                ) as resp:
                    if resp.status == 200:
                        res_json = await resp.json()
                        choices = res_json.get("choices", [])
                        if choices:
                            return choices[0].get("message", {}).get("content", "")
                    else:
                        err_text = await resp.text()
                        logger.warning(
                            f"[VisionEngine] Cloud API returned {resp.status}: {err_text[:200]}"
                        )
            except Exception as e:
                logger.error(f"[VisionEngine] Cloud vision API request failed: {e}")

        return None

    async def describe_images(self, images: List[CoreImage]) -> str:
        """批量解析多张图片，合并为文字描述块"""
        if not images:
            return ""

        # 单轮对话最多解析前 3 张，避免延迟过大
        tasks = [self.describe_single_image(img) for img in images[:3]]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        valid_descriptions: List[str] = []
        for r in results:
            if isinstance(r, str) and r.strip():
                valid_descriptions.append(r.strip())

        if not valid_descriptions:
            return ""

        if len(valid_descriptions) == 1:
            desc = valid_descriptions[0]
            if not desc.startswith("["):
                desc = f"[表情包/图片内容：{desc}]"
            return desc
        else:
            lines = []
            for i, d in enumerate(valid_descriptions):
                lines.append(f"[第{i+1}张图片/表情包：{d}]")
            return "\n".join(lines)
