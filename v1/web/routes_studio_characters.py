"""
角色工坊 - 角色档案、酒馆卡导入、台词语料库与表情包资产路由
"""

import time
import json
from pathlib import Path
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Body, File, Form, HTTPException, Query, UploadFile, Request
from database.card_parser import parse_tavern_png, convert_tavern_card_to_studio_character
from web.studio_context import studio_db, group_router

router = APIRouter()

PRESETS_DIR = Path(__file__).resolve().parent.parent / "data" / "uploads" / "presets"
PRESETS_DIR.mkdir(parents=True, exist_ok=True)

EMOJIS_DIR = Path(__file__).resolve().parent.parent / "data" / "uploads" / "emojis"
EMOJIS_DIR.mkdir(parents=True, exist_ok=True)


@router.post("/characters/upload_visual")
@router.post("/characters/upload_emoji_ref")
@router.post("/upload/image")
async def upload_character_visual(request: Request):
    """上传角色专属立绘/外观参考图（支持 FormData 文件上传与 JSON Base64）"""
    content_type = request.headers.get("content-type", "")
    content = b""
    ext = ".png"

    if "multipart/form-data" in content_type:
        form = await request.form()
        upload = form.get("file")
        if upload and hasattr(upload, "read"):
            raw_name = getattr(upload, "filename", "preset.png") or "preset.png"
            ext = Path(raw_name).suffix.lower() or ".png"
            if ext not in (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"):
                ext = ".png"
            content = await upload.read()
    else:
        try:
            payload = await request.json()
        except Exception:
            payload = {}
        b64_raw = payload.get("data") or payload.get("base64") or ""
        filename_hint = payload.get("name") or "preset.png"
        if b64_raw:
            if "," in b64_raw and b64_raw.startswith("data:"):
                b64_raw = b64_raw.split(",", 1)[1]
            try:
                import base64
                content = base64.b64decode(b64_raw)
            except Exception as e:
                raise HTTPException(400, f"Base64 解码失败: {e}")
            if "." in filename_hint:
                candidate = "." + filename_hint.rsplit(".", 1)[-1].lower()
                if candidate in (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"):
                    ext = candidate

    if not content:
        raise HTTPException(400, "请提供上传的文件或 Base64 数据")
    if len(content) > 15 * 1024 * 1024:
        raise HTTPException(400, "图片文件大小不能超过 15MB")

    import uuid
    filename = f"preset_{int(time.time())}_{uuid.uuid4().hex[:8]}{ext}"
    dest = PRESETS_DIR / filename
    dest.write_bytes(content)

    web_url = f"/uploads/presets/{filename}"
    return {
        "status": "success",
        "success": True,
        "url": web_url,
        "filename": filename,
        "size": len(content)
    }


@router.get("/characters")
async def get_characters():
    return await studio_db.get_characters()


@router.get("/characters/detail")
async def get_character_detail(id: int = Query(...)):
    char = await studio_db.get_character_by_id(id)
    if not char:
        raise HTTPException(status_code=404, detail="角色不存在")
    return char


@router.post("/characters/save")
async def save_character(payload: Dict[str, Any] = Body(...)):
    if not payload or not payload.get("name"):
        raise HTTPException(status_code=400, detail="角色姓名不能为空")
    char_id = await studio_db.save_character(payload)
    group_router.invalidate_cache()
    return {"status": "success", "id": char_id, "message": "角色档案已成功保存"}


@router.post("/characters/set_default")
async def set_default_character(payload: Dict[str, Any] = Body(...)):
    char_id = payload.get("id")
    if not char_id:
        raise HTTPException(status_code=400, detail="缺少角色ID")
    await studio_db.set_global_default(int(char_id))
    group_router.invalidate_cache()
    return {"status": "success", "message": "已设置为全局默认角色"}


@router.post("/characters/delete")
async def delete_character(payload: Dict[str, Any] = Body(...)):
    char_id = payload.get("id")
    if not char_id:
        raise HTTPException(status_code=400, detail="缺少角色ID")
    await studio_db.delete_character(int(char_id))
    group_router.invalidate_cache()
    return {"status": "success", "message": "角色已成功删除"}


@router.get("/lines")
async def get_lines(character_id: int = Query(...), category: str = Query("all")):
    return await studio_db.get_lines(character_id, category)


@router.post("/lines/add")
async def add_line(payload: Dict[str, Any] = Body(...)):
    char_id = payload.get("character_id")
    content = payload.get("content")
    category = payload.get("category", "daily")
    if not char_id or not content:
        raise HTTPException(status_code=400, detail="缺少必要参数 character_id 或 content")
    line_id = await studio_db.add_line(int(char_id), category, content)
    return {"status": "success", "id": line_id}


@router.post("/lines/batch_add")
@router.post("/lines/batch_add_items")
async def batch_add_lines(payload: Dict[str, Any] = Body(...)):
    char_id = payload.get("character_id")
    if not char_id:
        raise HTTPException(status_code=400, detail="缺少 character_id")

    items = payload.get("items")
    if items and isinstance(items, list):
        count = await studio_db.batch_add_lines_with_categories(int(char_id), items)
        return {"status": "success", "imported_count": count}

    lines_text = payload.get("lines_text")
    category = payload.get("category", "story")
    if not lines_text:
        raise HTTPException(status_code=400, detail="缺少 lines_text 或 items")
    count = await studio_db.batch_add_lines(int(char_id), category, lines_text)
    return {"status": "success", "imported_count": count}


@router.post("/lines/delete")
async def delete_line(payload: Dict[str, Any] = Body(...)):
    line_id = payload.get("id")
    if not line_id:
        raise HTTPException(status_code=400, detail="缺少台词ID")
    await studio_db.delete_line(int(line_id))
    return {"status": "success"}


@router.get("/emojis")
async def get_emojis(character_id: int = Query(...)):
    return await studio_db.get_emojis(character_id)


@router.post("/emojis/upload")
async def upload_emoji(
    file: UploadFile = File(...),
    character_id: int = Form(...),
    mood_tag: str = Form("neutral"),
    trigger_keywords: str = Form("[]"),
):
    raw_name = file.filename or "emoji.png"
    ext = Path(raw_name).suffix or ".png"
    safe_stem = "".join(c for c in Path(raw_name).stem if c.isalnum() or c in "_-") or "emoji"
    filename = f"{character_id}_{int(time.time()*1000)}_{safe_stem}{ext}"
    dest = EMOJIS_DIR / filename
    content = await file.read()
    dest.write_bytes(content)

    web_url = f"/uploads/emojis/{filename}"

    try:
        keywords = json.loads(trigger_keywords)
    except Exception:
        keywords = [k.strip() for k in trigger_keywords.split(",") if k.strip()]

    emoji_id = await studio_db.add_emoji(
        char_id=int(character_id),
        file_path=web_url,
        mood_tag=(mood_tag or "neutral").strip(),
        trigger_keywords=keywords,
    )
    return {"status": "success", "id": emoji_id, "file_path": web_url}


@router.post("/emojis/delete")
async def delete_emoji(payload: Dict[str, Any] = Body(...)):
    emoji_id = payload.get("id")
    if not emoji_id:
        raise HTTPException(status_code=400, detail="缺少表情包ID")
    await studio_db.delete_emoji(int(emoji_id))
    return {"status": "success"}


@router.get("/emojis/ai_config")
async def get_emoji_ai_config():
    """获取表情包 AI 动态生图全局配置"""
    return {
        "status": "success",
        "config": await studio_db.get_emoji_gen_settings(),
    }


@router.post("/emojis/ai_config")
async def save_emoji_ai_config(payload: Dict[str, Any] = Body(...)):
    """保存表情包 AI 动态生图配置"""
    await studio_db.save_emoji_gen_settings(payload)
    return {"status": "success", "message": "表情包 AI 动态生图配置已成功保存！"}


@router.post("/emojis/generate")
async def generate_emoji_endpoint(payload: Dict[str, Any] = Body(...)):
    """手动触发 AI 实时生成表情包并自动录入库中"""
    character_id = int(payload.get("character_id") or 2)
    mood_tag = payload.get("mood_tag") or "happy"
    dialogue = payload.get("dialogue") or ""
    monologue = payload.get("monologue") or ""
    custom_prompt = payload.get("prompt")

    from engine.emoji_generator import emoji_generator
    char = await studio_db.get_character(character_id)
    char_name = char.get("name", "祀") if char else "祀"
    visual_desc = char.get("visual_description", "") if char else ""

    ref_img = payload.get("reference_image") or ""
    if not ref_img and char:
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

    res = await emoji_generator.generate_emoji(
        character_id=character_id,
        character_name=char_name,
        visual_description=visual_desc,
        mood_tag=mood_tag,
        dialogue_snippet=dialogue,
        monologue=monologue,
        reference_image=ref_img or None,
        custom_prompt=custom_prompt,
    )
    if not res:
        raise HTTPException(
            status_code=500,
            detail="生成表情包失败，请检查是否已在上方填写正确的 API Key，并确认 Base URL 与模型名称有效"
        )
    return {"status": "success", "emoji": res}



@router.post("/card/import")
async def import_card(file: UploadFile = File(...)):
    file_bytes = await file.read()
    filename = (file.filename or "").lower()

    card_dict = None
    if filename.endswith(".png"):
        card_dict = parse_tavern_png(file_bytes)
        if not card_dict:
            raise HTTPException(status_code=400, detail="未能从 PNG 图片中提取到酒馆角色卡元数据")
    elif filename.endswith(".json"):
        try:
            card_dict = json.loads(file_bytes.decode("utf-8"))
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"JSON 解析失败: {e}")
    else:
        raise HTTPException(status_code=400, detail="仅支持上传 .png 或 .json 格式的酒馆角色卡")

    studio_char = convert_tavern_card_to_studio_character(card_dict)
    return {
        "status": "success",
        "character": studio_char,
        "message": f"成功识别酒馆角色卡：{studio_char['name']}",
    }
