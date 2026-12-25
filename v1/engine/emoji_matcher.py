"""
情绪识别与表情包匹配器 (Emoji Matcher)
1. 依照【心声中的心情】优先决策表情包情绪类型，避免被宏观整体心境覆盖
2. 严格遵循用户自定义的【防重复发送冷却轮次 (cooldown_rounds)】，防止同表情频繁刷屏
3. 当该情绪下所有表情包均处于冷却轮次中，或缺少对应情绪表情包时，自动调用外部生图大模型扩充表情包库
"""

import logging
import random
import re
from typing import Any, Dict, List, Optional
from database.studio_db import StudioDatabase

logger = logging.getLogger("chatbot.engine.Emoji")

# 心情分类与特征词映射表
MOOD_KEYWORDS_MAP: Dict[str, List[str]] = {
    "angry": [
        "生气", "气死", "火大", "恼火", "咬牙", "想揍", "暴躁", "欠揍", "打死", "抓狂",
        "炸毛", "可恶", "烦躁", "烦人", "忍无可忍", "气炸", "真烦", "讨厌鬼", "气呼呼", "发火"
    ],
    "tsundere": [
        "哼", "才不", "才没有", "嘴硬", "吃醋", "泛酸", "酸溜溜", "不爽", "嫌弃", "口是心非",
        "死鸭子嘴硬", "凭什么", "谁要你", "谁稀罕", "自作多情", "才不是为了你", "不理你", "笨蛋", "不给看", "别自作多情"
    ],
    "wronged": [
        "委屈", "难受", "想哭", "呜呜", "失落", "酸得很", "心疼", "失望", "心凉", "伤心",
        "堵得慌", "心里堵", "不是滋味", "心塞", "受气", "冤枉", "被欺负", "好难过", "难过", "emo"
    ],
    "shy": [
        "脸红", "脸烧", "害羞", "不好意思", "心跳", "发烫", "发热", "难为情", "别扭", "慌张",
        "羞耻", "不敢看", "耳根", "小鹿乱撞", "面红耳赤", "慌乱"
    ],
    "happy": [
        "暗喜", "窃喜", "高兴", "开心", "好笑", "满意", "愉快", "忍不住笑", "乐了", "好耶",
        "哈哈", "嘻嘻", "太棒了", "心花怒放", "喜滋滋", "兴奋", "欢呼"
    ],
    "touched": [
        "感动", "心动", "温柔", "暖洋洋", "在乎", "放心", "安心", "舍不得", "想念", "心软",
        "依赖", "暖心", "泪目", "好感动", "真好"
    ],
    "alert": [
        "怀疑", "警惕", "防备", "不对劲", "试探", "小心", "危险", "奇怪", "有问题", "提防",
        "问号", "盯", "这家伙想干嘛", "心虚"
    ],
    "chill": [
        "困", "累", "想睡", "打哈欠", "摸鱼", "躺平", "没力气", "懒得", "敷衍", "发呆",
        "无所谓", "歇着", "喝茶", "惬意", "随他去"
    ],
}


class EmojiMatcher:
    def __init__(self, db: Optional[StudioDatabase] = None):
        self.db = db or StudioDatabase()
        # 记录角色历史发送的表情包 ID 序列 (FIFO 队列): char_id -> [emoji_id, ...]
        self._sent_history: Dict[int, List[int]] = {}

    def _record_pick(self, character_id: int, emoji_id: Optional[int]):
        """记录已发送的表情包 ID，维护冷却轮次历史"""
        if not emoji_id:
            return
        if character_id not in self._sent_history:
            self._sent_history[character_id] = []
        self._sent_history[character_id].append(emoji_id)
        # 最多保存 200 条防膨胀
        if len(self._sent_history[character_id]) > 200:
            self._sent_history[character_id].pop(0)

    def _is_cooling(self, character_id: int, emoji_id: int, cooldown_rounds: int) -> bool:
        """检查某个表情包是否处于冷却轮次内"""
        if cooldown_rounds <= 0:
            return False
        history = self._sent_history.get(character_id, [])
        active_cooling = set(history[-cooldown_rounds:])
        return emoji_id in active_cooling

    def _matches_mood_category(self, emoji_tag: Optional[str], target_category: str) -> bool:
        """判断表情包标签是否符合目标心情类别（支持近义情绪互通）"""
        if not emoji_tag:
            return False
        tag = emoji_tag.lower().strip()
        target = target_category.lower().strip()

        if tag == target:
            return True

        # 情绪近义互通规则
        synonyms = {
            "wronged": ["sad", "wronged"],
            "sad": ["wronged", "sad"],
            "chill": ["lazy", "chill", "relax"],
            "lazy": ["chill", "lazy"],
            "angry": ["tsundere", "angry"],
            "tsundere": ["angry", "tsundere"],
        }
        if target in synonyms and tag in synonyms[target]:
            return True

        return False

    async def pick_emoji(
        self,
        character_id: int,
        ai_reply: str,
        current_mood: Optional[Dict[str, Any]] = None,
        user_text: str = "",
        send_probability: float = 0.35,
        monologue: Optional[str] = None,
    ) -> Optional[str]:
        """为当前回复挑选一张最合适的表情包文件路径 (Optional[str])"""
        try:
            matched = await self.pick_emoji_for_reply(
                character_id=character_id,
                user_text=user_text,
                ai_reply=ai_reply,
                current_mood=current_mood or {},
                send_probability=send_probability,
                monologue=monologue,
            )
            if matched and isinstance(matched, dict):
                return matched.get("file_path") or matched.get("url") or None
            elif isinstance(matched, str):
                return matched
            return None
        except Exception as e:
            logger.warning(f"pick_emoji error (non-fatal): {e}")
            return None

    async def pick_emoji_for_reply(
        self,
        character_id: int,
        user_text: str,
        ai_reply: str,
        current_mood: Dict[str, Any],
        send_probability: float = 0.35,
        monologue: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """为当前回复挑选一张最合适的表情包
        1. 优先依照心声 (monologue) 中的即时心情判定情绪类别，避免被宏观整体心境覆盖
        2. 依据概率判定是否发送表情包
        3. 检查【防重复发送冷却轮次 (cooldown_rounds)】，严格过滤在冷却中的表情包
        4. 若该情绪下无可用表情包或全部处于冷却中，且配置了外部生图 Key，则触发 AI 动态生图并自动入库
        """
        try:
            # 1. 判定目标情绪类别（心声最高优先级）
            target_category = self._detect_target_mood(monologue, user_text, ai_reply, current_mood)
            logger.info(f"🎭 表情包判定目标情绪: [{target_category}] (心声参考: {bool(monologue)})")

            # 2. 掷骰子判定是否发送
            if random.random() > send_probability:
                return None

            # 3. 查询该角色已有表情包资产与冷却配置
            emojis = await self.db.get_emojis(character_id)
            gen_settings = await self.db.get_emoji_gen_settings()
            cooldown_rounds = int(gen_settings.get("cooldown_rounds", gen_settings.get("repeat_threshold", 5)))

            history = self._sent_history.get(character_id, [])
            active_cooling_ids = set(history[-cooldown_rounds:]) if cooldown_rounds > 0 else set()

            # 筛选该情绪分类的所有表情包
            mood_candidates = [
                e for e in emojis
                if self._matches_mood_category(e.get("mood_tag") or e.get("category"), target_category)
            ]

            # 过滤掉处于冷却轮次内的表情包
            available_candidates = [
                e for e in mood_candidates
                if e.get("id") not in active_cooling_ids
            ]

            # 4. 检查是否触发外部大模型生图：
            # 条件：库内缺少该情绪表情包，或者该情绪下的所有表情包都在冷却中
            need_generation = (len(available_candidates) == 0)
            if need_generation and gen_settings.get("enabled") and gen_settings.get("api_key"):
                reason = "缺少该情绪表情包" if len(mood_candidates) == 0 else f"该情绪所有表情包均处于冷却中(间隔{cooldown_rounds}轮)"
                logger.info(f"✨ 触发 AI 表情包实时生图条件 [{reason}]，情绪: {target_category}，准备调用外部生图模型...")
                try:
                    from engine.emoji_generator import emoji_generator
                    char = await self.db.get_character(character_id)
                    char_name = char.get("name", "祀") if char else "祀"
                    ref_img = ""
                    if char:
                        ref_img = (char.get("emoji_reference_image") or "").strip()
                        if not ref_img:
                            v_imgs = char.get("visual_images") or []
                            if isinstance(v_imgs, list) and v_imgs:
                                ref_img = str(v_imgs[0]).strip()
                            elif isinstance(v_imgs, str) and v_imgs.startswith("["):
                                try:
                                    import json
                                    parsed = json.loads(v_imgs)
                                    if parsed:
                                        ref_img = str(parsed[0]).strip()
                                except Exception:
                                    pass
                        if not ref_img:
                            ref_img = (char.get("avatar") or "").strip()

                    generated = await emoji_generator.generate_emoji(
                        character_id=character_id,
                        character_name=char_name,
                        visual_description=visual_desc,
                        mood_tag=target_category,
                        dialogue_snippet=ai_reply,
                        monologue=monologue,
                        reference_image=ref_img or None,
                    )
                    if generated:
                        self._record_pick(character_id, generated.get("id"))
                        return generated
                except Exception as gen_err:
                    logger.error(f"动态生图过程出现异常，优雅降级回退: {gen_err}")

            # 5. 若有非冷却的同情绪候选，直接从中随机选取
            if available_candidates:
                chosen = random.choice(available_candidates)
                self._record_pick(character_id, chosen.get("id"))
                return chosen

            # 6. 若未生图且同情绪表情包均在冷却中，尝试在全库中寻找不在冷却中的其他表情包
            other_available = [e for e in emojis if e.get("id") not in active_cooling_ids]
            if other_available:
                fallback = random.choice(other_available)
                self._record_pick(character_id, fallback.get("id"))
                return fallback

            # 7. 若全库所有表情包都在冷却中（说明表情包总数小于冷却轮次），降级选择冷却历史中最久前发送的一张
            if emojis:
                # 寻找在 history 中最靠前（最久远）的表情包
                def get_last_seen_index(e: Dict[str, Any]) -> int:
                    eid = e.get("id")
                    if eid in history:
                        # 倒叙查找最后出现的位置
                        for idx in range(len(history) - 1, -1, -1):
                            if history[idx] == eid:
                                return idx
                    return -1

                sorted_emojis = sorted(emojis, key=get_last_seen_index)
                fallback = sorted_emojis[0]
                self._record_pick(character_id, fallback.get("id"))
                return fallback

            return None
        except Exception as e:
            logger.warning(f"pick_emoji_for_reply error: {e}")
            return None

    def _detect_target_mood(
        self,
        monologue: Optional[str],
        user_text: str,
        ai_reply: str,
        current_mood: Dict[str, Any]
    ) -> str:
        """推断主导情绪分类：
        第一优先级：心声 (monologue) 中的即时心情感受（哪怕整体开心，若心声生气/吃醋/委屈，严格按心声发表情）
        第二优先级：回复文本 (ai_reply) 与用户输入 (user_text) 中的显式情绪标签与语气关键词
        第三优先级：全局整体七维心境 (current_mood)
        """
        # --- 第一优先级：心声情绪提取 ---
        if monologue and isinstance(monologue, str) and monologue.strip():
            mono_text = monologue.strip()

            # 1. 心声中显式标签 [mood:xxx] 或 【心情:xxx】
            m = re.search(r"[\[【]\s*(?:mood|心情|情绪)\s*[:：]\s*([a-zA-Z]+|[^\s\]】]+)\s*[\]】]", mono_text, flags=re.IGNORECASE)
            if m:
                tag = m.group(1).lower()
                for k in MOOD_KEYWORDS_MAP.keys():
                    if k in tag:
                        return k

            # 2. 心声关键词频度与强度打分
            mono_lower = mono_text.lower()
            scores: Dict[str, int] = {}
            for mood, kws in MOOD_KEYWORDS_MAP.items():
                hit_count = sum(1 for kw in kws if kw in mono_lower)
                if hit_count > 0:
                    scores[mood] = hit_count

            if scores:
                best_mood = max(scores.items(), key=lambda x: x[1])[0]
                logger.info(f"💭 心声主导情绪命中: [{best_mood}] (匹配得分: {scores[best_mood]}，心声: '{mono_text[:30]}...')")
                return best_mood

        # --- 第二优先级：对白文本即时情绪 ---
        # 1. 显式标签
        match = re.search(r"\[mood:([a-zA-Z]+)\]", ai_reply)
        if match:
            return match.group(1).lower()

        # 2. 对白语气特征
        reply_lower = (ai_reply or "").lower()
        reply_scores: Dict[str, int] = {}
        for mood, kws in MOOD_KEYWORDS_MAP.items():
            hit_count = sum(1 for kw in kws if kw in reply_lower)
            if hit_count > 0:
                reply_scores[mood] = hit_count

        if reply_scores:
            return max(reply_scores.items(), key=lambda x: x[1])[0]

        # 3. 用户文本触发特征
        u_lower = (user_text or "").lower()
        if any(w in u_lower for w in ["笨蛋", "肥鱼", "胖", "呆", "打你", "欺负你"]):
            return "tsundere"

        # --- 第三优先级：全局整体七维能量槽 ---
        highest_mood = "chill"
        highest_val = 0.0
        for k in ["happy", "wronged", "sad", "tsundere", "chill", "lazy", "touched", "shy", "alert"]:
            v = float(current_mood.get(k, 0.0))
            if v > highest_val:
                highest_val = v
                highest_mood = k

        # 映射统一
        if highest_mood == "lazy":
            highest_mood = "chill"
        elif highest_mood == "sad":
            highest_mood = "wronged"

        return highest_mood


emoji_matcher = EmojiMatcher()
