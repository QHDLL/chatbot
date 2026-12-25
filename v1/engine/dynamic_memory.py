"""
双擎认知记忆融合引擎 (Dynamic Cognitive Memory Engine)
融合 Ollama bge-m3 密集特征向量 (1024维) 与 艾宾浩斯半衰期衰减模型，
实现高精准唤醒、抗遗忘反弹、永久事实保全与无感降级容灾。
"""

import asyncio
import json
import logging
import math
import time
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from database.studio_db import StudioDatabase
from database.embeddings import (
    compute_hybrid_score,
    cosine_similarity,
    get_embedding,
    keyword_fallback_score,
)

logger = logging.getLogger("chatbot.engine.Memory")


class DynamicMemoryEngine:
    def __init__(self, db: StudioDatabase, ollama_host: str, embedding_model: str):
        self.db = db
        self.ollama_host = ollama_host
        self.embedding_model = embedding_model
        # 记录每个会话的对话轮数，用于触发后台异步反思
        self._turn_counters: Dict[str, int] = {}

    async def retrieve_memories_for_dialogue(
        self,
        character_id: int,
        user_id: str,
        user_text: str,
        top_k: int = 2,
        min_score: float = 0.25
    ) -> List[Dict[str, Any]]:
        """执行双擎记忆打分检索
        公式：综合分 = (余弦相似度 或 关键词重合度) × 2^(-Δt/30) × 重要度 × (1 + 0.1*反弹次数)
        返回 Top K 鲜活记忆切片
        """
        # 1. 查询该角色与该用户相关的情境回忆切片
        episodes = await self.db.get_memory_episodes(character_id, user_id=user_id)
        if not episodes:
            # 尝试获取全角色通用情境记忆
            episodes = await self.db.get_memory_episodes(character_id)
            if not episodes:
                return []

        # 2. 尝试获取查询词的 dense embedding (Ollama bge-m3)
        query_vec = await get_embedding(user_text, self.ollama_host, self.embedding_model)

        scored_items: List[Tuple[float, Dict[str, Any]]] = []

        for ep in episodes:
            # 永久记忆（is_permanent=1）不参与衰减，保持最大鲜活性
            is_permanent = bool(ep.get("is_permanent", 0))

            # 语义相似度计算 (优先使用 Ollama 1024 维密集特征向量)
            sem_sim = 0.0
            ep_vec = ep.get("embedding")
            if isinstance(ep_vec, str):
                try:
                    ep_vec = json.loads(ep_vec)
                except Exception:
                    ep_vec = None

            text_for_compare = ep.get("summary") or ep.get("event") or ""
            if query_vec and isinstance(ep_vec, list) and len(ep_vec) > 0:
                sem_sim = cosine_similarity(query_vec, ep_vec)
            else:
                sem_sim = keyword_fallback_score(user_text, text_for_compare)

            # 计算双擎衰减加权分
            hybrid_score = compute_hybrid_score(
                semantic_sim=sem_sim,
                created_at_iso=ep.get("created_at"),
                half_life_days=30.0,
                importance=ep.get("importance", 1.0),
                rebound_count=ep.get("rebound_count", 0),
                is_permanent=is_permanent
            )

            score_val = hybrid_score.get("final_score", 0.0) if isinstance(hybrid_score, dict) else float(hybrid_score)
            ep["_score"] = round(score_val, 4)
            ep["_similarity"] = round(sem_sim, 4)
            scored_items.append((score_val, ep))

        # 按打分从高到低排序
        scored_items.sort(key=lambda x: x[0], reverse=True)

        selected: List[Dict[str, Any]] = []
        for score, ep in scored_items[:top_k]:
            if score >= min_score or ep.get("is_permanent", 0) == 1:
                selected.append(ep)
                # 执行唤醒反弹 (Rebound): 更新 last_recalled 并累加 rebound_count
                asyncio.create_task(self._rebound_memory(ep["id"]))

        return selected

    async def _rebound_memory(self, memory_id: int):
        """后台异步执行记忆唤醒反弹"""
        try:
            await self.db.rebound_memory(memory_id)
        except Exception as e:
            logger.warning(f"Failed to rebound memory {memory_id}: {e}")

    async def store_new_memory(
        self,
        character_id: int,
        user_id: str,
        event: str,
        subjective_feeling: str = "",
        importance: float = 1.0,
        is_permanent: bool = False
    ) -> Optional[int]:
        """将新经历存入记忆库，并异步补齐 1024 维特征向量"""
        # 1. 计算 embedding 向量
        text_for_vec = f"{event} {subjective_feeling}".strip()
        vec = await get_embedding(text_for_vec, self.ollama_host, self.embedding_model)

        # 2. 存入数据库
        mem_id = await self.db.add_memory_episode(
            character_id=character_id,
            user_id=user_id,
            event=event,
            subjective_feeling=subjective_feeling,
            importance=importance,
            is_permanent=1 if is_permanent else 0,
            embedding=vec
        )
        return mem_id

    async def record_dialogue_turn(
        self,
        character_id: int,
        user_id: str,
        user_text: str,
        ai_reply: str,
        session_id: str
    ):
        """记录对话轮数，并在达到 8 轮时触发异步反思提炼"""
        self._turn_counters[session_id] = self._turn_counters.get(session_id, 0) + 1
        if self._turn_counters[session_id] >= 8:
            self._turn_counters[session_id] = 0
            # 启动后台异步反思提炼任务
            asyncio.create_task(self.async_reflect_and_consolidate(character_id, user_id, user_text, ai_reply))

    async def async_reflect_and_consolidate(
        self,
        character_id: int,
        user_id: str,
        user_text: str,
        ai_reply: str
    ):
        """后台异步反思提炼：当对话充满重要生活细节时提炼出记忆切片"""
        # 如果包含强特征的生活细节（如喜恶、生日、约定、生病、糗事等），自动归纳存储
        keywords = ["喜欢", "讨厌", "生日", "明天", "约好", "生病", "烫到", "难过", "开心", "送你", "记得"]
        has_valuable_info = any(kw in user_text for kw in keywords)
        if not has_valuable_info:
            return

        try:
            event_summary = f"用户提到了：{user_text[:60]}"
            subjective = f"觉得对方说的是生活里的琐事"
            await self.store_new_memory(
                character_id=character_id,
                user_id=user_id,
                event=event_summary,
                subjective_feeling=subjective,
                importance=1.1,
                is_permanent=False
            )
            logger.info(f"Consolidated memory episode for user {user_id}: {event_summary}")
        except Exception as e:
            logger.warning(f"Error during async memory consolidation: {e}")
