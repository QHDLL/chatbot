"""
直连大模型客户端 (Direct LLM Client)
- 直连 DeepSeek / OpenAI / Kimi / SiliconFlow / 自定义中转 / Ollama
- 支持多服务商热切换（优先按 llm_provider_id 或全局激活服务商实时解析）
- 支持 OpenAI Chat Completions / OpenAI Responses / Anthropic 三种协议
- 纯净多模态图像直传（按模型是否为多模态自动决策）
- 健全的云端异常本地 Ollama 优雅降级机制
"""

import logging
import re
from typing import Any, Dict, List, Optional, Tuple
import httpx
from config import config

logger = logging.getLogger("chatbot.llm_client")


class LLMClient:
    """轻量级直连 LLM 客户端与智能降级中枢"""

    @staticmethod
    def _estimate_tokens(text: str) -> int:
        """当服务端未返回 usage 时的粗略 Token 估算（中文约 1.2 字/token，英文约 4 字符/token）"""
        if not text:
            return 0
        cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
        other = len(text) - cjk
        return max(1, int(cjk * 1.3 + other / 3.5))

    def _build_fallback_usage(
        self,
        system_prompt: str,
        contexts: Optional[List[Dict[str, Any]]],
        prompt: str,
        reply: str,
    ) -> Dict[str, int]:
        ctx_text = "".join(str(m.get("content") or "") for m in (contexts or []))
        pt = self._estimate_tokens(f"{system_prompt}\n{ctx_text}\n{prompt}")
        ct = self._estimate_tokens(reply)
        return {"prompt_tokens": pt, "completion_tokens": ct, "total_tokens": pt + ct}

    async def chat_with_usage(
        self,
        prompt: str,
        system_prompt: str = "",
        contexts: Optional[List[Dict[str, Any]]] = None,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        character: Optional[Dict[str, Any]] = None,
        image_b64: Optional[str] = None,
    ) -> Tuple[str, Dict[str, int]]:
        """发送聊天补全请求并返回 (文本, usage统计)，用于需要精确 Token 计量的任务（如自动刷 B 站）"""
        char = character or {}
        provider = char.get("llm_provider") or config.get("ai", "provider") or "cloud"

        if provider == "local" or provider == "ollama":
            host = (
                char.get("fallback_ollama_host")
                or char.get("llm_api_url")
                or config.get("ai", "ollama_url")
                or "http://localhost:11434"
            )
            model = char.get("llm_model") or "deepseek-r1:8b"
            temp = float(temperature if temperature is not None else char.get("llm_temperature", 0.7))
            is_multi = bool(char.get("llm_is_multimodal", 0))
            return await self._call_ollama_with_usage(
                host=host,
                model=model,
                system_prompt=system_prompt,
                contexts=contexts,
                prompt=prompt,
                temperature=temp,
                image_b64=image_b64 if is_multi else None,
            )

        api_url, api_key, model, protocol = await self._resolve_cloud_endpoint(char)
        temp = float(temperature if temperature is not None else char.get("llm_temperature", 0.7))
        tokens = int(max_tokens if max_tokens is not None else char.get("llm_max_tokens", 2000))
        is_multi = bool(char.get("llm_is_multimodal", 0))

        try:
            text, usage = await self.call_cloud_with_usage(
                api_url=api_url,
                api_key=api_key,
                model=model,
                protocol=protocol,
                system_prompt=system_prompt,
                contexts=contexts,
                prompt=prompt,
                temperature=temp,
                max_tokens=tokens,
                image_b64=image_b64 if is_multi else None,
            )
            if text:
                return text, usage
        except Exception as exc:
            logger.warning(f"[LLMClient] 云端模型调用失败 ({protocol} @ {api_url}): {exc}")

        fallback_enabled = bool(char.get("fallback_enabled", 1))
        if fallback_enabled:
            fallback_host = char.get("fallback_ollama_host") or "http://localhost:11434"
            fallback_model = char.get("fallback_ollama_model") or "deepseek-r1:8b"
            fallback_multi = bool(char.get("fallback_is_multimodal", 0))
            logger.info(f"[LLMClient] 触发优雅降级 -> 本地 Ollama ({fallback_model})...")
            try:
                text, usage = await self._call_ollama_with_usage(
                    host=fallback_host,
                    model=fallback_model,
                    system_prompt=system_prompt,
                    contexts=contexts,
                    prompt=prompt,
                    temperature=temp,
                    image_b64=image_b64 if fallback_multi else None,
                )
                if text:
                    return text, usage
            except Exception as fb_exc:
                logger.error(f"[LLMClient] 本地降级模型亦调用失败: {fb_exc}")

        return "", {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}

    async def call_cloud_with_usage(
        self,
        api_url: str,
        api_key: str,
        model: str,
        protocol: str = "openai_chat",
        system_prompt: str = "",
        contexts: Optional[List[Dict[str, Any]]] = None,
        prompt: str = "",
        temperature: float = 0.7,
        max_tokens: int = 2000,
        image_b64: Optional[str] = None,
    ) -> Tuple[str, Dict[str, int]]:
        proto = (protocol or "openai_chat").strip().lower()
        if proto == "openai_responses":
            return await self._call_openai_responses_with_usage(
                api_url, api_key, model, system_prompt, contexts, prompt, temperature, max_tokens, image_b64
            )
        if proto == "anthropic":
            return await self._call_anthropic_with_usage(
                api_url, api_key, model, system_prompt, contexts, prompt, temperature, max_tokens, image_b64
            )
        return await self._call_openai_compatible_with_usage(
            api_url, api_key, model, system_prompt, contexts, prompt, temperature, max_tokens, image_b64
        )

    async def _resolve_cloud_endpoint(self, char: Dict[str, Any]) -> Tuple[str, str, str, str]:
        """
        动态解析云端模型参数 -> (api_url, api_key, model, protocol)
        优先级：
          1. 角色显式选择 llm_provider_id == 'global' -> 实时读取当前全局激活服务商（热切换）
          2. 角色显式绑定具体 llm_provider_id -> 实时读取该服务商最新 Base URL / Key / 协议
          3. 兼容旧版手填：若角色自己填了 llm_api_key 则用角色配置；否则优先回退到当前全局激活服务商
        """
        from web.studio_context import studio_db

        provider_id = str(char.get("llm_provider_id") or "").strip()
        char_url = str(char.get("llm_api_url") or "").strip()
        char_key = str(char.get("llm_api_key") or "").strip()
        char_model = str(char.get("llm_model") or "").strip()

        # 情况 1: 跟随全局热切换
        if provider_id == "global":
            active = await studio_db.get_active_llm_provider(include_secret=True)
            if active:
                return (
                    active.get("base_url") or "https://api.deepseek.com/v1",
                    active.get("api_key") or "",
                    active.get("default_model") or char_model or "deepseek-chat",
                    active.get("protocol") or "openai_chat",
                )

        # 情况 2: 绑定指定服务商
        if provider_id and provider_id not in ("manual", "custom"):
            target = await studio_db.get_llm_provider(provider_id, include_secret=True)
            if target:
                return (
                    target.get("base_url") or char_url or "https://api.deepseek.com/v1",
                    target.get("api_key") or char_key or "",
                    char_model or target.get("default_model") or "deepseek-chat",
                    target.get("protocol") or "openai_chat",
                )

        # 情况 3: 兼容旧版手填；若角色未单独填写 api_key，则优先读取全局激活服务商实现无缝热切换
        if not char_key:
            active = await studio_db.get_active_llm_provider(include_secret=True)
            if active and active.get("api_key"):
                return (
                    active.get("base_url") or char_url or "https://api.deepseek.com/v1",
                    active.get("api_key") or "",
                    active.get("default_model") or char_model or "deepseek-chat",
                    active.get("protocol") or "openai_chat",
                )

        return (
            char_url or config.get("ai", "api_url") or "https://api.deepseek.com/v1",
            char_key or config.get("ai", "api_key") or "",
            char_model or config.get("ai", "model") or "deepseek-chat",
            config.get("ai", "protocol") or "openai_chat",
        )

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
        - 优先读取角色绑定的服务商或全局激活服务商（支持热切换）
        - 若选择云端大模型且报错，按角色配置自动优雅降级至本地 Ollama
        - 若模型声明为多模态，直接附带图像数据传入
        """
        char = character or {}
        provider = char.get("llm_provider") or config.get("ai", "provider") or "cloud"

        # 1. 纯本地模式 (Ollama)
        if provider == "local" or provider == "ollama":
            host = (
                char.get("fallback_ollama_host")
                or char.get("llm_api_url")
                or config.get("ai", "ollama_url")
                or "http://localhost:11434"
            )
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

        # 2. 云端 API 模式（支持多服务商热切换与多协议）
        api_url, api_key, model, protocol = await self._resolve_cloud_endpoint(char)
        temp = float(temperature if temperature is not None else char.get("llm_temperature", 0.7))
        tokens = int(max_tokens if max_tokens is not None else char.get("llm_max_tokens", 2000))
        is_multi = bool(char.get("llm_is_multimodal", 0))

        try:
            cloud_res = await self.call_cloud(
                api_url=api_url,
                api_key=api_key,
                model=model,
                protocol=protocol,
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
            logger.warning(f"[LLMClient] 云端模型调用失败 ({protocol} @ {api_url}): {exc}")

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

    async def call_cloud(
        self,
        api_url: str,
        api_key: str,
        model: str,
        protocol: str = "openai_chat",
        system_prompt: str = "",
        contexts: Optional[List[Dict[str, Any]]] = None,
        prompt: str = "",
        temperature: float = 0.7,
        max_tokens: int = 2000,
        image_b64: Optional[str] = None,
    ) -> str:
        """按协议分发云端请求"""
        proto = (protocol or "openai_chat").strip().lower()
        if proto == "openai_responses":
            return await self._call_openai_responses(
                api_url=api_url,
                api_key=api_key,
                model=model,
                system_prompt=system_prompt,
                contexts=contexts,
                prompt=prompt,
                temperature=temperature,
                max_tokens=max_tokens,
                image_b64=image_b64,
            )
        if proto == "anthropic":
            return await self._call_anthropic(
                api_url=api_url,
                api_key=api_key,
                model=model,
                system_prompt=system_prompt,
                contexts=contexts,
                prompt=prompt,
                temperature=temperature,
                max_tokens=max_tokens,
                image_b64=image_b64,
            )
        return await self._call_openai_compatible(
            api_url=api_url,
            api_key=api_key,
            model=model,
            system_prompt=system_prompt,
            contexts=contexts,
            prompt=prompt,
            temperature=temperature,
            max_tokens=max_tokens,
            image_b64=image_b64,
        )

    @staticmethod
    def _build_endpoint(api_url: str, suffix: str) -> str:
        url = api_url.rstrip("/")
        if url.endswith(suffix):
            return url
        if url.endswith("/v1") or re.search(r"/v\d+$", url):
            return f"{url}{suffix}"
        return f"{url}/v1{suffix}"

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
        url = self._build_endpoint(api_url, "/chat/completions")

        messages: List[Dict[str, Any]] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        if contexts:
            messages.extend(contexts)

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

        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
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

    async def _call_openai_compatible_with_usage(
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
    ) -> Tuple[str, Dict[str, int]]:
        url = self._build_endpoint(api_url, "/chat/completions")
        messages: List[Dict[str, Any]] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        if contexts:
            messages.extend(contexts)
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

        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        payload: Dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
        }
        if max_tokens and int(max_tokens) > 0:
            payload["max_tokens"] = int(max_tokens)
        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.post(url, headers=headers, json=payload)
            if resp.status_code != 200:
                raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:200]}")
            data = resp.json()
            choices = data.get("choices", [])
            text = str(choices[0].get("message", {}).get("content", "")).strip() if choices else ""
            raw_u = data.get("usage") or {}
            pt = int(raw_u.get("prompt_tokens") or 0)
            ct = int(raw_u.get("completion_tokens") or 0)
            tt = int(raw_u.get("total_tokens") or (pt + ct))
            usage = (
                {"prompt_tokens": pt, "completion_tokens": ct, "total_tokens": tt}
                if tt > 0
                else self._build_fallback_usage(system_prompt, contexts, prompt, text)
            )
            return text, usage

    async def _call_openai_responses(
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
        url = self._build_endpoint(api_url, "/responses")
        input_items: List[Dict[str, Any]] = []
        if contexts:
            for msg in contexts:
                role = msg.get("role") or "user"
                if role not in ("user", "assistant", "system", "developer"):
                    role = "user"
                input_items.append({"role": role, "content": str(msg.get("content") or "")})

        if image_b64:
            content_parts: List[Dict[str, Any]] = []
            if prompt:
                content_parts.append({"type": "input_text", "text": prompt})
            content_parts.append({
                "type": "input_image",
                "image_url": f"data:image/jpeg;base64,{image_b64}",
            })
            input_items.append({"role": "user", "content": content_parts})
        else:
            input_items.append({"role": "user", "content": prompt or "（发送了一张图片）"})

        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        payload: Dict[str, Any] = {
            "model": model,
            "input": input_items,
            "temperature": temperature,
            "max_output_tokens": max_tokens,
        }
        if system_prompt:
            payload["instructions"] = system_prompt

        async with httpx.AsyncClient(timeout=45.0) as client:
            resp = await client.post(url, headers=headers, json=payload)
            if resp.status_code != 200:
                raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:200]}")
            data = resp.json()
            if data.get("output_text"):
                return str(data["output_text"]).strip()
            texts: List[str] = []
            for item in data.get("output", []):
                if isinstance(item, dict):
                    for part in item.get("content", []):
                        if isinstance(part, dict) and part.get("text"):
                            texts.append(str(part["text"]))
            return "".join(texts).strip()

    async def _call_openai_responses_with_usage(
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
    ) -> Tuple[str, Dict[str, int]]:
        url = self._build_endpoint(api_url, "/responses")
        input_items: List[Dict[str, Any]] = []
        if contexts:
            for msg in contexts:
                role = msg.get("role") or "user"
                if role not in ("user", "assistant", "system", "developer"):
                    role = "user"
                input_items.append({"role": role, "content": str(msg.get("content") or "")})
        if image_b64:
            content_parts: List[Dict[str, Any]] = []
            if prompt:
                content_parts.append({"type": "input_text", "text": prompt})
            content_parts.append({
                "type": "input_image",
                "image_url": f"data:image/jpeg;base64,{image_b64}",
            })
            input_items.append({"role": "user", "content": content_parts})
        else:
            input_items.append({"role": "user", "content": prompt or "（发送了一张图片）"})

        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        payload: Dict[str, Any] = {
            "model": model,
            "input": input_items,
            "temperature": temperature,
            "max_output_tokens": max_tokens,
        }
        if system_prompt:
            payload["instructions"] = system_prompt

        async with httpx.AsyncClient(timeout=45.0) as client:
            resp = await client.post(url, headers=headers, json=payload)
            if resp.status_code != 200:
                raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:200]}")
            data = resp.json()
            if data.get("output_text"):
                text = str(data["output_text"]).strip()
            else:
                texts = [
                    str(part["text"])
                    for item in data.get("output", [])
                    if isinstance(item, dict)
                    for part in item.get("content", [])
                    if isinstance(part, dict) and part.get("text")
                ]
                text = "".join(texts).strip()
            raw_u = data.get("usage") or {}
            pt = int(raw_u.get("input_tokens") or raw_u.get("prompt_tokens") or 0)
            ct = int(raw_u.get("output_tokens") or raw_u.get("completion_tokens") or 0)
            tt = int(raw_u.get("total_tokens") or (pt + ct))
            usage = (
                {"prompt_tokens": pt, "completion_tokens": ct, "total_tokens": tt}
                if tt > 0
                else self._build_fallback_usage(system_prompt, contexts, prompt, text)
            )
            return text, usage

    async def _call_anthropic_with_usage(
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
    ) -> Tuple[str, Dict[str, int]]:
        url = self._build_endpoint(api_url, "/messages")
        messages: List[Dict[str, Any]] = []
        if contexts:
            for msg in contexts:
                role = "assistant" if msg.get("role") == "assistant" else "user"
                messages.append({"role": role, "content": str(msg.get("content") or "")})
        if image_b64:
            content_parts: List[Dict[str, Any]] = [
                {
                    "type": "image",
                    "source": {"type": "base64", "media_type": "image/jpeg", "data": image_b64},
                }
            ]
            if prompt:
                content_parts.append({"type": "text", "text": prompt})
            messages.append({"role": "user", "content": content_parts})
        else:
            messages.append({"role": "user", "content": prompt or "（发送了一张图片）"})

        headers = {
            "Content-Type": "application/json",
            "anthropic-version": "2023-06-01",
        }
        if api_key:
            headers["x-api-key"] = api_key
        payload: Dict[str, Any] = {
            "model": model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
        }
        if system_prompt:
            payload["system"] = system_prompt

        async with httpx.AsyncClient(timeout=45.0) as client:
            resp = await client.post(url, headers=headers, json=payload)
            if resp.status_code != 200:
                raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:200]}")
            data = resp.json()
            texts = [
                str(block.get("text", ""))
                for block in data.get("content", [])
                if isinstance(block, dict) and block.get("type") == "text"
            ]
            text = "".join(texts).strip()
            raw_u = data.get("usage") or {}
            pt = int(raw_u.get("input_tokens") or 0)
            ct = int(raw_u.get("output_tokens") or 0)
            tt = pt + ct
            usage = (
                {"prompt_tokens": pt, "completion_tokens": ct, "total_tokens": tt}
                if tt > 0
                else self._build_fallback_usage(system_prompt, contexts, prompt, text)
            )
            return text, usage

    async def _call_ollama_with_usage(
        self,
        host: str,
        model: str,
        system_prompt: str,
        contexts: Optional[List[Dict[str, Any]]],
        prompt: str,
        temperature: float,
        image_b64: Optional[str] = None,
    ) -> Tuple[str, Dict[str, int]]:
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
            text = str(data.get("message", {}).get("content", "")).strip()
            pt = int(data.get("prompt_eval_count") or 0)
            ct = int(data.get("eval_count") or 0)
            tt = pt + ct
            usage = (
                {"prompt_tokens": pt, "completion_tokens": ct, "total_tokens": tt}
                if tt > 0
                else self._build_fallback_usage(system_prompt, contexts, prompt, text)
            )
            return text, usage

    async def _call_anthropic(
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
        url = self._build_endpoint(api_url, "/messages")
        messages: List[Dict[str, Any]] = []
        if contexts:
            for msg in contexts:
                role = "assistant" if msg.get("role") == "assistant" else "user"
                messages.append({"role": role, "content": str(msg.get("content") or "")})

        if image_b64:
            content_parts: List[Dict[str, Any]] = [
                {
                    "type": "image",
                    "source": {"type": "base64", "media_type": "image/jpeg", "data": image_b64},
                }
            ]
            if prompt:
                content_parts.append({"type": "text", "text": prompt})
            messages.append({"role": "user", "content": content_parts})
        else:
            messages.append({"role": "user", "content": prompt or "（发送了一张图片）"})

        headers = {
            "Content-Type": "application/json",
            "anthropic-version": "2023-06-01",
        }
        if api_key:
            headers["x-api-key"] = api_key
        payload: Dict[str, Any] = {
            "model": model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
        }
        if system_prompt:
            payload["system"] = system_prompt

        async with httpx.AsyncClient(timeout=45.0) as client:
            resp = await client.post(url, headers=headers, json=payload)
            if resp.status_code != 200:
                raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:200]}")
            data = resp.json()
            texts = [
                str(block.get("text", ""))
                for block in data.get("content", [])
                if isinstance(block, dict) and block.get("type") == "text"
            ]
            return "".join(texts).strip()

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
