import base64
import json
import logging
from typing import Any, Dict, Optional

logger = logging.getLogger("chatbot.database.CardParser")


def parse_tavern_png(png_bytes: bytes) -> Optional[Dict[str, Any]]:
    """解析 SillyTavern / TavernAI PNG 角色卡中的 tEXt / iTXt 数据块"""
    try:
        # 查找 PNG 头
        if not png_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
            return None

        idx = 8
        length = len(png_bytes)
        while idx < length:
            chunk_len = int.from_bytes(png_bytes[idx : idx + 4], "big")
            chunk_type = png_bytes[idx + 4 : idx + 8]
            chunk_data = png_bytes[idx + 8 : idx + 8 + chunk_len]
            # CRC is 4 bytes
            idx += 12 + chunk_len

            if chunk_type in (b"tEXt", b"iTXt"):
                # 寻找关键字 'chara' 或 'ccv3'
                try:
                    parts = chunk_data.split(b"\x00", 1)
                    keyword = parts[0].decode("latin1", errors="ignore")
                    if keyword.lower() in ("chara", "ccv3"):
                        raw_val = parts[1]
                        # 尝试 base64 解码
                        try:
                            decoded = base64.b64decode(raw_val).decode("utf-8")
                            return json.loads(decoded)
                        except Exception:
                            # 尝试直接 utf-8 解析
                            return json.loads(raw_val.decode("utf-8", errors="ignore"))
                except Exception as e:
                    logger.debug(f"Error parsing PNG text chunk: {e}")
    except Exception as e:
        logger.warning(f"Failed to parse Tavern PNG: {e}")
    return None


def convert_tavern_card_to_studio_character(card_data: Dict[str, Any]) -> Dict[str, Any]:
    """将酒馆角色卡 (V1 / V2 / V3 格式) 转换为角色工坊的标准角色档案字典"""
    # SillyTavern V2 Spec 包裹在 data 中
    data = card_data.get("data", card_data)

    name = data.get("name", "未命名角色")
    description = data.get("description", "")
    personality = data.get("personality", "")
    system_prompt = data.get("system_prompt", "")
    post_history = data.get("post_history_instructions", "")
    mes_example = data.get("mes_example", "")

    # 组合为完整人设 Prompt
    prompt_parts = []
    if description:
        prompt_parts.append(f"【角色简介】\n{description}")
    if personality:
        prompt_parts.append(f"【性格特征】\n{personality}")
    if system_prompt:
        prompt_parts.append(f"【设定要求】\n{system_prompt}")
    if post_history:
        prompt_parts.append(f"【对话规范】\n{post_history}")

    persona_system = "\n\n".join(prompt_parts) if prompt_parts else "未命名人设"

    # 提取示例台词并切分
    lines = []
    if mes_example:
        for line in mes_example.splitlines():
            clean = line.strip()
            if clean and not clean.startswith("<START>") and not clean.startswith("{{user}}"):
                if clean.startswith("{{char}}:"):
                    clean = clean[len("{{char}}:") :].strip()
                if clean:
                    lines.append(clean)

    first_mes = data.get("first_mes", "")
    if first_mes:
        lines.insert(0, first_mes.strip())

    return {
        "name": name,
        "description": description[:100] if description else personality[:100],
        "persona_system": persona_system,
        "self_names": [name],
        "user_names": ["你", "人类"],
        "sliders": {
            "tsundere": 50,
            "lively": 60,
            "sharp": 40,
            "life": 80
        },
        "max_sentence_len": 35,
        "catchphrases": [],
        "forbidden_words": ["作为一个AI", "有什么可以帮您"],
        "sample_lines": lines[:10]
    }
