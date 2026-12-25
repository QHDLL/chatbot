"""
直连大模型客户端 (Direct LLM Client)
- 直连 DeepSeek / OpenAI / Kimi / SiliconFlow / Ollama
- 支持角色独立模型配置与自动读取全局兜底
- 纯净多模态图像直传（按模型是否为多模态自动决策）
- 健全的云端异常本地 Ollama 优雅降级机制
"""

import json
import logging
from typing import Any, Dict, List, Optional
import httpx
from config import config

logger = logging.getLogger("chatbot.llm_client")


class LLMClient:
    """轻量级直连 LLM 客户端与智能降级中枢"""

    async def chat(
        self,
        prompt: str,
        system_prompt: str = "",
        contexts: Optional[List[Dict[str, Any]]] = None,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        character: Optional[Dict[str, Any]] = None,
        image_b64: Optional[str] = None,
    ) -> str:
        """
        发送聊天补全请求：
        - 优先读取角色绑定的独立模型配置；无则读取全局配置
        - 若选择云端大模型且报错，按角色配置自动优雅降级至本地 Ollama
        - 若模型声明为多模态，直接附带图像数据传入
        """
        char = character or {}
        provider = char.get("llm_provider") or config.get("ai", "provider") or "cloud"

        # 1. 纯本地模式 (Ollama)
        if provider == "local" or provider == "ollama":
            host = char.get("fallback_ollama_host") or char.get("llm_api_url") or config.get("ai", "ollama_url") or "http://localhost:11434"
            model = char.get("llm_model") or "deepseek-r1:8b"
            temp = float(temperature if temperature is not None else char.get("llm_temperature", 0.7))
            is_multi = bool(char.get("llm_is_multimodal", 0))
            return await self._call_ollama(
                host=host,
                model=model,
                system_prompt=system_prompt,
                contexts=contexts,
                prompt=prompt,
                temperature=temp,
                image_b64=image_b64 if is_multi else None,
            )

        # 2. 云端 API 模式 (OpenAI 兼容 / DeepSeek 等)
        api_url = char.get("llm_api_url") or config.get("ai", "api_url") or "https://api.deepseek.com"
        api_key = char.get("llm_api_key") or config.get("ai", "api_key") or ""
        model = char.get("llm_model") or config.get("ai", "model") or "deepseek-chat"
        temp = float(temperature if temperature is not None else char.get("llm_temperature", 0.7))
        tokens = int(max_tokens if max_tokens is not None else char.get("llm_max_tokens", 2000))
        is_multi = bool(char.get("llm_is_multimodal", 0))

        try:
            cloud_res = await self._call_openai_compatible(
                api_url=api_url,
                api_key=api_key,
                model=model,
                system_prompt=system_prompt,
                contexts=contexts,
                prompt=prompt,
                temperature=temp,
                max_tokens=tokens,
                image_b64=image_b64 if is_multi else None,
            )
            if cloud_res:
                return cloud_res
        except Exception as exc:
            logger.warning(f"[LLMClient] 云端模型调用失败: {exc}")

        # 3. 优雅降级策略：自动切换本地 Ollama
        fallback_enabled = bool(char.get("fallback_enabled", 1))
        if fallback_enabled:
            fallback_host = char.get("fallback_ollama_host") or "http://localhost:11434"
            fallback_model = char.get("fallback_ollama_model") or "deepseek-r1:8b"
            fallback_multi = bool(char.get("fallback_is_multimodal", 0))
            logger.info(f"[LLMClient] 触发优雅降级 -> 本地 Ollama ({fallback_model})...")
            try:
                local_res = await self._call_ollama(
                    host=fallback_host,
                    model=fallback_model,
                    system_prompt=system_prompt,
                    contexts=contexts,
                    prompt=prompt,
                    temperature=temp,
                    image_b64=image_b64 if fallback_multi else None,
                )
                if local_res:
                    return local_res
            except Exception as fb_exc:
                logger.error(f"[LLMClient] 本地降级模型亦调用失败: {fb_exc}")

        return "（对方似乎在思考中走神了，请稍后再试～）"

    async def _call_openai_compatible(
        self,
        api_url: str,
        api_key: str,
        model: str,
        system_prompt: str,
        contexts: Optional[List[Dict[str, Any]]],
        prompt: str,
        temperature: float,
        max_tokens: int,
        image_b64: Optional[str] = None,
    ) -> str:
        # 兼容补充 /v1/chat/completions 路由路径
        url = api_url.rstrip("/")
        if not url.endswith("/chat/completions"):
            if not url.endswith("/v1"):
                url = f"{url}/v1/chat/completions"
            else:
                url = f"{url}/chat/completions"

        messages: List[Dict[str, Any]] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        if contexts:
            messages.extend(contexts)

        # 组装用户消息（支持原生多模态直接传入）
        if image_b64:
            user_content: List[Dict[str, Any]] = []
            if prompt:
                user_content.append({"type": "text", "text": prompt})
            user_content.append({
                "type": "image_url",
                "image_url": {"url": f"data:image/jpeg;base64,{image_b64}"}
            })
            messages.append({"role": "user", "content": user_content})
        else:
            messages.append({"role": "user", "content": prompt or "（发送了一张图片）"})

        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}" if api_key else "",
        }
        payload = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }

        async with httpx.AsyncClient(timeout=45.0) as client:
            resp = await client.post(url, headers=headers, json=payload)
            if resp.status_code != 200:
                raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:200]}")
            data = resp.json()
            choices = data.get("choices", [])
            if choices:
                return str(choices[0].get("message", {}).get("content", "")).strip()
            return ""

    async def _call_ollama(
        self,
        host: str,
        model: str,
        system_prompt: str,
        contexts: Optional[List[Dict[str, Any]]],
        prompt: str,
        temperature: float,
        image_b64: Optional[str] = None,
    ) -> str:
        url = f"{host.rstrip('/')}/api/chat"
        messages: List[Dict[str, Any]] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        if contexts:
            messages.extend(contexts)

        user_msg: Dict[str, Any] = {"role": "user", "content": prompt or "（发送了一张图片）"}
        if image_b64:
            user_msg["images"] = [image_b64]
        messages.append(user_msg)

        payload = {
            "model": model,
            "messages": messages,
            "stream": False,
            "options": {"temperature": temperature},
        }

        async with httpx.AsyncClient(timeout=90.0) as client:
            resp = await client.post(url, json=payload)
            if resp.status_code != 200:
                raise RuntimeError(f"Ollama HTTP {resp.status_code}: {resp.text[:200]}")
            data = resp.json()
            return str(data.get("message", {}).get("content", "")).strip()


llm_client = LLMClient()
