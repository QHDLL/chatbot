import logging
import math
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import aiohttp
import numpy as np

logger = logging.getLogger("chatbot.database.Embeddings")

DEFAULT_OLLAMA_HOST = "http://127.0.0.1:11434"
DEFAULT_EMBEDDING_MODEL = "bge-m3:latest"


async def check_ollama_status(
    ollama_host: str = DEFAULT_OLLAMA_HOST,
    model_name: str = DEFAULT_EMBEDDING_MODEL,
    timeout_sec: float = 4.0
) -> Dict[str, Any]:
    """检查本地 Ollama 服务的运行状态及指定 embedding 模型的可用性"""
    clean_host = ollama_host.rstrip("/")
    hosts_to_try = [clean_host]
    if "localhost" in clean_host:
        hosts_to_try.append(clean_host.replace("localhost", "127.0.0.1"))
    elif "127.0.0.1" in clean_host:
        hosts_to_try.append(clean_host.replace("127.0.0.1", "localhost"))

    data = None
    connected_host = clean_host
    last_err = ""

    async with aiohttp.ClientSession() as session:
        # 1. 优先请求 /api/tags 探测服务存活与已安装模型列表 (纯元数据，毫秒级响应)
        for h in hosts_to_try:
            try:
                async with session.get(f"{h}/api/tags", timeout=aiohttp.ClientTimeout(total=timeout_sec)) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        connected_host = h
                        break
                    else:
                        last_err = f"Ollama 服务返回状态码 {resp.status}"
            except Exception as e:
                last_err = str(e)
                continue

        if data is None:
            return {
                "available": False,
                "has_model": False,
                "dimension": 0,
                "models": [],
                "message": f"无法连接到 Ollama 服务 ({clean_host}): {last_err or '连接超时'}"
            }

        models_info = data.get("models", [])
        models = [m.get("name", "") for m in models_info]
        matched_model = None
        dim = 0

        for m in models_info:
            m_name = m.get("name", "")
            if model_name.lower() in m_name.lower() or m_name.lower().startswith(model_name.split(":")[0].lower()):
                matched_model = m_name
                details = m.get("details", {}) or {}
                dim = details.get("embedding_length", 0)
                break

        if not matched_model:
            return {
                "available": True,
                "has_model": False,
                "dimension": 0,
                "models": models,
                "message": f"Ollama 正在运行，但未检测到 {model_name} 模型。已安装模型: {', '.join(models) or '无'}"
            }

        # 2. 如果模型存在，details 已提供 embedding 维度；同时尝试唤醒预热测试
        dim = dim or 1024
        try:
            async with session.post(
                f"{connected_host}/api/embeddings",
                json={"model": model_name, "prompt": "test"},
                timeout=aiohttp.ClientTimeout(total=8.0)
            ) as emb_resp:
                if emb_resp.status == 200:
                    emb_data = await emb_resp.json()
                    vec = emb_data.get("embedding", [])
                    if vec:
                        dim = len(vec)
                    return {
                        "available": True,
                        "has_model": True,
                        "dimension": dim,
                        "models": models,
                        "message": f"Ollama 运行正常，模型 {model_name} 正常响应（特征维度: {dim}维）"
                    }
        except Exception:
            # 冷启动加载可能需要数秒，已通过 /api/tags 确认模型真实存在，不判定为离线
            pass

        return {
            "available": True,
            "has_model": True,
            "dimension": dim,
            "models": models,
            "message": f"Ollama 运行正常，模型 {model_name} 已就绪（特征维度: {dim}维）"
        }


async def get_embedding(
    text: str,
    ollama_host: str = DEFAULT_OLLAMA_HOST,
    model_name: str = DEFAULT_EMBEDDING_MODEL,
    timeout_sec: float = 15.0
) -> Optional[List[float]]:
    """异步向本地 Ollama 请求提取文本的高维特征向量（如 1024 维）"""
    if not text or not text.strip():
        return None

    clean_host = ollama_host.rstrip("/")
    hosts_to_try = [clean_host]
    if "localhost" in clean_host:
        hosts_to_try.append(clean_host.replace("localhost", "127.0.0.1"))
    elif "127.0.0.1" in clean_host:
        hosts_to_try.append(clean_host.replace("127.0.0.1", "localhost"))

    for h in hosts_to_try:
        try:
            async with aiohttp.ClientSession() as session:
                async with session.post(
                    f"{h}/api/embeddings",
                    json={"model": model_name, "prompt": text.strip()},
                    timeout=aiohttp.ClientTimeout(total=timeout_sec)
                ) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        embedding = data.get("embedding")
                        if isinstance(embedding, list) and len(embedding) > 0:
                            return embedding
                    logger.warning(f"Ollama embedding API ({h}) returned status {resp.status} for text: {text[:20]}...")
        except Exception as e:
            logger.warning(f"Failed to fetch embedding from Ollama ({h}): {e}")
    return None


def cosine_similarity(vec_a: List[float], vec_b: List[float]) -> float:
    """计算两个高维向量的余弦相似度（取值范围 -1.0 ~ 1.0）"""
    try:
        a = np.array(vec_a, dtype=np.float32)
        b = np.array(vec_b, dtype=np.float32)
        norm_a = np.linalg.norm(a)
        norm_b = np.linalg.norm(b)
        if norm_a == 0 or norm_b == 0:
            return 0.0
        sim = float(np.dot(a, b) / (norm_a * norm_b))
        return max(0.0, min(1.0, (sim + 1.0) / 2.0)) if sim < 0 else min(1.0, sim)
    except Exception as e:
        logger.error(f"Error computing cosine similarity: {e}")
        return 0.0


def compute_half_life_factor(
    created_at: Any,
    half_life_days: float = 30.0,
    is_permanent: bool = False
) -> Tuple[float, float]:
    """计算艾宾浩斯物理半衰期衰减系数：
    返回: (衰减系数 0.0~1.0, 经过的天数 delta_days)
    若 is_permanent 为 True，则衰减系数恒为 1.0（永不褪色）。
    """
    if is_permanent:
        return 1.0, 0.0

    delta_days = 0.0
    try:
        if isinstance(created_at, (int, float)):
            delta_sec = max(0.0, time.time() - float(created_at))
            delta_days = delta_sec / 86400.0
        elif isinstance(created_at, str):
            clean_time = created_at.replace("Z", "+00:00")
            created_time = datetime.fromisoformat(clean_time)
            if created_time.tzinfo is None:
                created_time = created_time.replace(tzinfo=timezone.utc)
            now = datetime.now(timezone.utc)
            delta = now - created_time
            delta_days = max(0.0, delta.total_seconds() / 86400.0)
    except Exception:
        delta_days = 0.0

    if half_life_days <= 0:
        half_life_days = 30.0

    # 经典物理半衰期公式：2^(-delta_t / T_half)
    factor = math.pow(2.0, - (delta_days / half_life_days))
    # 保留最低底色 0.05（避免完全清零为无意义数字）
    return max(0.05, min(1.0, factor)), delta_days


def compute_hybrid_score(
    semantic_sim: float = 1.0,
    created_at_iso: Any = None,
    importance: float = 1.0,
    half_life_days: float = 30.0,
    rebound_count: int = 0,
    is_permanent: bool = False,
    similarity: Optional[float] = None,
    delta_days: Optional[float] = None
) -> Dict[str, Any]:
    """双擎认知记忆融合打分算法：
    FinalScore = CosineSim(Q, M) * 2^(-dt / T_half) * Importance * (1 + 0.3 * min(Rebound, 3))
    """
    sim = similarity if similarity is not None else semantic_sim
    if delta_days is not None:
        if is_permanent:
            time_factor = 1.0
        else:
            time_factor = max(0.05, min(1.0, math.pow(2.0, - (delta_days / max(1.0, half_life_days)))))
        d_days = delta_days
    else:
        time_factor, d_days = compute_half_life_factor(created_at_iso or time.time(), half_life_days, is_permanent)

    rebound_boost = 1.0 + 0.3 * min(max(0, rebound_count), 3)
    final_score = sim * time_factor * importance * rebound_boost

    return {
        "final_score": round(final_score, 4),
        "semantic_sim": round(sim, 4),
        "time_factor": round(time_factor, 4),
        "delta_days": round(d_days, 1),
        "importance": round(importance, 2),
        "rebound_boost": round(rebound_boost, 2),
        "is_permanent": is_permanent
    }


def compute_keyword_similarity(query_text: str, memory_text: str) -> float:
    """当 Ollama 离线时的弹性降级算法：基于双向字符与子词重叠度的弹性相似度计算"""
    if not query_text or not memory_text:
        return 0.0

    q_clean = "".join(ch for ch in query_text.lower() if ch.isalnum() or '\u4e00' <= ch <= '\u9fff')
    m_clean = "".join(ch for ch in memory_text.lower() if ch.isalnum() or '\u4e00' <= ch <= '\u9fff')

    if not q_clean or not m_clean:
        return 0.0

    if q_clean in m_clean or m_clean in q_clean:
        return 0.85

    # 2-gram 字符片段集合 Jaccard
    def get_ngrams(s: str, n: int = 2) -> set:
        if len(s) < n:
            return {s}
        return {s[i:i+n] for i in range(len(s) - n + 1)}

    grams_q = get_ngrams(q_clean)
    grams_m = get_ngrams(m_clean)
    intersection = len(grams_q & grams_m)
    union = len(grams_q | grams_m)
    if union == 0:
        return 0.0
    return float(intersection / union)


# 别名导出，适配不同调用约定
keyword_fallback_score = compute_keyword_similarity
