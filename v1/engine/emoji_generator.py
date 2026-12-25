"""
AI 动态表情包生成引擎 (AI Emoji Generator)
- 依照角色【表情包基准立绘】与【详细外貌特征描述】生成，确保角色发型发色、瞳色、服装等视觉特征高度一致
- 结合角色即时心声 (monologue)、情境台词与七维心境动态拼装提示词
- 支持多模态参考图 / 图生图参数传递，并在端点不支持时优雅自动降级重试
- 自动保存入库并打标，实现角色专属表情包库的自进化扩充
"""

import os
import re
import time
import json
import base64
import logging
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import httpx

from database.studio_db import StudioDatabase

logger = logging.getLogger("chatbot.engine.EmojiGenerator")

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
EMOJIS_DIR = DATA_DIR / "uploads" / "emojis"
EMOJIS_DIR.mkdir(parents=True, exist_ok=True)

MOOD_EMOTE_MAP: Dict[str, str] = {
    "tsundere": "傲娇嘴硬，双手叉腰，扭头轻哼，脸颊泛红微嗔，气鼓鼓却又可爱的表情",
    "shy": "害羞脸红，双手捂脸，眼神羞涩躲闪，头上冒热气，软萌无措的小表情",
    "wronged": "眼含泪花，泪眼汪汪，委屈撇嘴，咬小手帕，心碎可怜的小表情",
    "sad": "失落沮丧，垂头丧气，眼角含泪，背景画圈圈，生无可恋的小表情",
    "happy": "超级开心，眉开眼笑，喜笑颜开，举双手欢呼，元气满满，身边飘小花花",
    "touched": "感动心软，双手合十放在胸前，眼神温柔崇拜，眼眸闪闪发亮，冒小红心",
    "alert": "警惕怀疑，豆豆眼斜视，眼神犀利提防，侦探探头打量，满头问号",
    "chill": "慵懒摸鱼，趴在桌子上软成一滩猫猫糕，打着哈欠冒鼻涕泡，半睁眼发呆",
    "lazy": "困倦迷糊，抱着枕头打瞌睡，眼神涣散，软绵绵懒洋洋",
    "angry": "炸毛微恼，双手握拳，气呼呼鼓起腮帮子，小火苗背景，生动可爱地发脾气",
    "neutral": "可爱歪头，眨眼睛，呆萌乖巧的表情",
}


class EmojiGenerator:
    def __init__(self, db: Optional[StudioDatabase] = None):
        self.db = db or StudioDatabase()

    async def _resolve_image_b64(self, img_ref: Optional[str]) -> Optional[str]:
        """将图片路径或 URL 读取并解析为 Base64 编码 (用于图生图 / 参考图)"""
        if not img_ref or not isinstance(img_ref, str):
            return None
        img_ref = img_ref.strip()
        if not img_ref:
            return None

        try:
            # 1. 网络 URL
            if img_ref.startswith("http://") or img_ref.startswith("https://"):
                async with httpx.AsyncClient(timeout=15.0) as client:
                    resp = await client.get(img_ref)
                    if resp.status_code == 200:
                        return base64.b64encode(resp.content).decode("utf-8")
                return None

            # 2. 本地相对路径 (如 /uploads/presets/xxx.png)
            clean_rel = img_ref.replace("/uploads/", "uploads/").lstrip("/\\")
            local_path = DATA_DIR / clean_rel
            if not local_path.exists():
                # 尝试绝对路径
                local_path = Path(img_ref)

            if local_path.exists() and local_path.is_file():
                raw_bytes = local_path.read_bytes()
                return base64.b64encode(raw_bytes).decode("utf-8")
        except Exception as e:
            logger.warning(f"读取基准立绘图片失败 ({img_ref}): {e}")

        return None

    async def generate_emoji(
        self,
        character_id: int,
        character_name: str,
        visual_description: str = "",
        mood_tag: str = "neutral",
        dialogue_snippet: str = "",
        monologue: Optional[str] = None,
        reference_image: Optional[str] = None,
        custom_prompt: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """调用外部生图模型生成一张贴纸表情包并自动入库
        参数:
            reference_image: 表情包生成基准立绘图片路径或 URL (确保角色外貌一致)
            visual_description: 角色的外貌细节描述 (发型、发色、瞳色、服装等)
        """
        settings = await self.db.get_emoji_gen_settings()
        if not settings.get("enabled"):
            logger.info("动态生图配置已关闭，跳过生图")
            return None

        api_key = settings.get("api_key", "").strip()
        if not api_key:
            logger.info("未填写外部生图模型的 API Key，跳过自动生图")
            return None

        api_base = settings.get("api_base", "https://api.siliconflow.cn/v1").rstrip("/")
        model = settings.get("model", "black-forest-labs/FLUX.1-schnell").strip()
        size = settings.get("size", "512x512")
        prompt_prefix = settings.get("prompt_prefix", "二次元Q版表情包贴纸，可爱动漫角色贴纸，白底，简短生动的夸张表情动作，")
        prompt_suffix = settings.get("prompt_suffix", "，chibi anime sticker, white background, expressive emote, meme style, high quality")

        # 1. 组装强基准约束生图提示词
        if custom_prompt:
            final_prompt = custom_prompt
        else:
            final_prompt = self._build_prompt(
                prefix=prompt_prefix,
                suffix=prompt_suffix,
                character_name=character_name,
                visual_description=visual_description,
                mood_tag=mood_tag,
                dialogue_snippet=dialogue_snippet,
                monologue=monologue,
                reference_image=reference_image,
            )

        logger.info(f"🎨 正在为角色【{character_name}】调用生图模型【{model}】生成【{mood_tag}】表情包...")
        logger.info(f"生图提示词: {final_prompt}")
        if reference_image:
            logger.info(f"🎯 使用基准立绘参考图: {reference_image}")

        # 2. 读取基准立绘 Base64 (如果存在)
        ref_b64 = await self._resolve_image_b64(reference_image)

        # 3. 确定 API 终端与请求体
        if api_base.endswith("/images/generations"):
            endpoint = api_base
        else:
            endpoint = f"{api_base}/images/generations"

        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }

        # 基础文本生图 payload
        payload: Dict[str, Any] = {
            "model": model,
            "prompt": final_prompt,
            "size": size,
            "n": 1,
        }

        image_bytes: Optional[bytes] = None

        try:
            async with httpx.AsyncClient(timeout=75.0) as client:
                # 若存在基准立绘 Base64，尝试注入图生图 / 参考图参数
                resp = None
                if ref_b64:
                    payload_with_ref = dict(payload)
                    payload_with_ref["image"] = f"data:image/png;base64,{ref_b64}"
                    try:
                        resp = await client.post(endpoint, headers=headers, json=payload_with_ref)
                        if resp.status_code != 200:
                            # 某些标准文生图端点不接受 image 字段，记录并降级回退
                            logger.info(f"图生图参数尝试返回 [{resp.status_code}]，自动回退为基于外貌特征提示词的文生图生成")
                            resp = None
                    except Exception as e:
                        logger.info(f"尝试图生图模式网络异常 ({e})，降级回退文生图模式")
                        resp = None

                # 标准文生图回退（若上面未执行或失败）
                if resp is None:
                    resp = await client.post(endpoint, headers=headers, json=payload)

                if resp.status_code != 200:
                    logger.error(f"生图 API 请求失败 [{resp.status_code}]: {resp.text}")
                    return None

                data = resp.json()
                image_bytes = await self._extract_image_bytes(client, data)

            if not image_bytes:
                logger.error("未能从生图 API 响应中提取到有效图片数据")
                return None

            # 4. 保存到本地表情包文件夹
            timestamp = int(time.time() * 1000)
            safe_name = re.sub(r"[^\w\-]", "", character_name) or "char"
            filename = f"{character_id}_{timestamp}_{safe_name}_{mood_tag}.png"
            dest_path = EMOJIS_DIR / filename
            dest_path.write_bytes(image_bytes)

            web_url = f"/uploads/emojis/{filename}"

            # 5. 自动注册整合进该角色的表情包库中
            keywords = [mood_tag]
            clean_snippet = re.sub(r"[^\w\u4e00-\u9fa5]", "", dialogue_snippet)
            if clean_snippet:
                keywords.append(clean_snippet[:8])
            keywords.append("AI自动生图")

            emoji_id = await self.db.add_emoji(
                char_id=character_id,
                file_path=web_url,
                mood_tag=mood_tag,
                trigger_keywords=keywords,
            )

            logger.info(f"🎉 AI 动态表情包生成入库成功! ID={emoji_id}, 路径={web_url}, 情绪={mood_tag}")
            return {
                "id": emoji_id,
                "file_path": web_url,
                "mood_tag": mood_tag,
                "prompt": final_prompt,
            }

        except Exception as e:
            logger.error(f"调用生图模型异常: {e}", exc_info=True)
            return None

    def _build_prompt(
        self,
        prefix: str,
        suffix: str,
        character_name: str,
        visual_description: str,
        mood_tag: str,
        dialogue_snippet: str,
        monologue: Optional[str] = None,
        reference_image: Optional[str] = None,
    ) -> str:
        """组装严格以角色立绘外貌为基准的贴纸生图提示词"""
        mood_desc = MOOD_EMOTE_MAP.get(mood_tag, "生动可爱的表情反应")

        # 1. 角色核心外貌基准构建
        visual_parts = []
        if visual_description and visual_description.strip():
            # 完整保留角色外貌（截取前 200 字，包含发型发色、瞳色、服装、配饰等核心要素）
            clean_desc = visual_description.strip()[:200]
            visual_parts.append(f"【严格外貌设定基准】：{clean_desc}，必须百分之百还原该角色的发型、发色、瞳色容貌与服装配饰特征")
        else:
            visual_parts.append(f"保持角色【{character_name}】的二次元动漫形象一致性")

        if reference_image:
            visual_parts.append("【以角色专属基准立绘为绝对样板】：重绘为二次元Q版贴纸，发饰、衣服款式与面容细节严格匹配基准立绘")

        visual_benchmark_str = "，".join(visual_parts)

        # 2. 心声与神情刻画
        thought_part = ""
        if monologue and monologue.strip():
            clean_thought = monologue.replace('"', "").replace("'", "").strip()[:40]
            if clean_thought:
                thought_part = f"【角色内心即时感受，体现在眼神与微妙神态中】：“{clean_thought}”，"

        dialogue_part = ""
        if dialogue_snippet and dialogue_snippet.strip():
            clean_quote = dialogue_snippet.replace('"', "").replace("'", "").strip()[:20]
            if clean_quote:
                dialogue_part = f"【画面对白口型与肢体语言配合】：“{clean_quote}”，"

        prompt = (
            f"{prefix}"
            f"角色【{character_name}】（{visual_benchmark_str}），"
            f"即时情绪表情：{mood_desc}，"
            f"{thought_part}"
            f"{dialogue_part}"
            f"纯白背景二次元Q版萌系表情包贴纸，白色粗描边，大头身比夸张生动"
            f"{suffix}"
        )
        return prompt

    async def _extract_image_bytes(self, client: httpx.AsyncClient, data: Dict[str, Any]) -> Optional[bytes]:
        """解析多种生图 API 返回格式中的图片数据 (Base64 或 URL)"""
        # 1. 标准 OpenAI 格式: {"data": [{"b64_json": "..."}]} 或 [{"url": "..."}]
        data_list = data.get("data") or data.get("images") or []
        if isinstance(data_list, list) and data_list:
            item = data_list[0]
            if isinstance(item, dict):
                b64 = item.get("b64_json") or item.get("base64")
                if b64:
                    return base64.b64decode(b64)
                img_url = item.get("url") or item.get("image")
                if img_url:
                    r = await client.get(img_url)
                    if r.status_code == 200:
                        return r.content
            elif isinstance(item, str):
                if item.startswith("http://") or item.startswith("https://"):
                    r = await client.get(item)
                    if r.status_code == 200:
                        return r.content
                else:
                    return base64.b64decode(item)

        # 2. 兼容 {"image": "base64/url"} 或 {"output": "..."}
        single = data.get("image") or data.get("output")
        if isinstance(single, str):
            if single.startswith("http://") or single.startswith("https://"):
                r = await client.get(single)
                if r.status_code == 200:
                    return r.content
            else:
                return base64.b64decode(single)

        return None


emoji_generator = EmojiGenerator()
