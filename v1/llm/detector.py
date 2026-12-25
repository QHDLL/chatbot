"""
Ollama 本地大模型服务检测器
- 自动探测本地是否在运行 Ollama 服务
- 获取本地已安装的模型列表与显存状态
"""

import logging
from typing import Any, Dict, List
import httpx
from config import config

logger = logging.getLogger("chatbot.llm_detector")


class OllamaDetector:
    """Ollama 探针"""

    @property
    def base_url(self) -> str:
        return config.get("ai", "ollama_url") or "http://localhost:11434"

    async def check_status(self) -> Dict[str, Any]:
        """探测 Ollama 服务连通性与版本"""
        url = f"{self.base_url.rstrip('/')}/api/version"
        try:
            async with httpx.AsyncClient(timeout=2.0) as client:
                resp = await client.get(url)
                if resp.status_code == 200:
                    data = resp.json()
                    return {"online": True, "version": data.get("version", "unknown"), "url": self.base_url}
        except Exception as e:
            logger.debug(f"Ollama detection ping failed: {e}")
        return {"online": False, "version": None, "url": self.base_url}

    async def list_models(self) -> List[Dict[str, Any]]:
        """获取本地已下载的 Ollama 模型列表"""
        url = f"{self.base_url.rstrip('/')}/api/tags"
        try:
            async with httpx.AsyncClient(timeout=3.0) as client:
                resp = await client.get(url)
                if resp.status_code == 200:
                    models = resp.json().get("models", [])
                    return [
                        {
                            "name": m.get("name"),
                            "size": round(m.get("size", 0) / (1024 * 1024 * 1024), 2),  # GB
                            "modified_at": m.get("modified_at")
                        }
                        for m in models
                    ]
        except Exception as e:
            logger.debug(f"Failed to fetch Ollama models: {e}")
        return []


ollama_detector = OllamaDetector()
