"""
角色工坊 - 主动搭讪、群聊专属分配、试机房沙盒、名单权限、快捷指令与视觉配置路由
"""

import random
import aiohttp
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Body, HTTPException, Query
from web.studio_context import (
    studio_db,
    group_router,
    state_machine,
    prompt_assembler,
    thinking_parser,
    typing_delivery,
    vision_engine,
    proactive_engine,
)
from engine.vision_engine import CoreImage

router = APIRouter()


@router.get("/proactive/config")
async def get_proactive_config():
    return await studio_db.get_proactive_config()


@router.post("/proactive/save")
async def save_proactive_config(payload: Dict[str, Any] = Body(...)):
    await studio_db.save_proactive_config(payload)
    return {"status": "success", "message": "主动搭讪节律配置已保存"}


@router.post("/proactive/test")
async def test_proactive():
    default_char = await studio_db.get_global_default_character()
    char_id = default_char["id"] if default_char else 1
    lines = await studio_db.get_lines(char_id)
    fallback = [
        "咕噜噜……本鱼刚刚在水草里打了个滚，突然想看看你在干嘛~",
        "人类，今天摸鱼指标达标了吗？没达标本鱼可要扣你小鱼干了！",
        "今天天气真适合发呆，你还在忙吗？快来陪本鱼唠五毛钱的！",
    ]
    if lines:
        line_text = random.choice(lines).get("content", random.choice(fallback))
    else:
        line_text = random.choice(fallback)
    return {"status": "success", "sample_message": line_text}


@router.get("/bindings")
async def get_bindings():
    return await studio_db.get_bindings()


@router.post("/bindings/save")
async def save_binding(payload: Dict[str, Any] = Body(...)):
    raw_session_id = str(payload.get("session_id") or "").strip()
    session_type = str(payload.get("session_type") or "").strip().lower()
    character_id = payload.get("character_id")
    is_enabled = 1 if payload.get("is_enabled", True) else 0
    custom_nickname = str(payload.get("custom_nickname") or "").strip()
    if not raw_session_id or not character_id:
        raise HTTPException(status_code=400, detail="缺少 session_id 或 character_id")

    # 规范化 session_id 与 session_type：若用户只填了纯群号/QQ号，自动补全前缀以对齐 OneBot session_id
    if raw_session_id.startswith("private_"):
        session_type = "private"
        session_id = raw_session_id
    elif raw_session_id.startswith("group_"):
        session_type = "group"
        session_id = raw_session_id
    else:
        session_type = "private" if session_type == "private" else "group"
        session_id = f"{session_type}_{raw_session_id}" if raw_session_id.isdigit() else raw_session_id

    await studio_db.save_binding(
        session_id=session_id,
        session_type=session_type,
        character_id=int(character_id),
        is_enabled=is_enabled,
        custom_nickname=custom_nickname,
    )
    group_router.invalidate_cache()
    from engine.character_router import character_router
    character_router.clear_cache()
    return {"status": "success", "message": f"群聊专属角色绑定已保存并生效 ({session_id})"}


@router.post("/bindings/delete")
async def delete_binding(payload: Dict[str, Any] = Body(...)):
    session_id = payload.get("session_id")
    binding_id = payload.get("id")
    target = session_id or binding_id
    if not target:
        raise HTTPException(status_code=400, detail="缺少 session_id 或 id")
    await studio_db.delete_binding(str(target))
    group_router.invalidate_cache()
    from engine.character_router import character_router
    character_router.clear_cache()
    return {"status": "success", "message": "已解除专属绑定"}


@router.get("/profiles")
async def get_user_profiles(character_id: int = Query(...)):
    return await studio_db.get_user_profiles(character_id)


@router.post("/profiles/update")
async def update_user_profile(payload: Dict[str, Any] = Body(...)):
    char_id = payload.get("character_id")
    user_id = str(payload.get("user_id") or "").strip()
    if not char_id or not user_id:
        raise HTTPException(status_code=400, detail="缺少 character_id 或 user_id")
    favorability = float(payload.get("affinity", payload.get("favorability", 50.0)))
    raw_tags = payload.get("tags", [])
    if isinstance(raw_tags, str):
        tags = [t.strip() for t in raw_tags.replace("，", ",").split(",") if t.strip()]
    elif isinstance(raw_tags, list):
        tags = [str(t).strip() for t in raw_tags if str(t).strip()]
    else:
        tags = []
    raw_facts = payload.get("permanent_notes", payload.get("permanent_facts", []))
    if isinstance(raw_facts, str):
        permanent_facts = [f.strip() for f in raw_facts.replace("\n", ",").split(",") if f.strip()]
    elif isinstance(raw_facts, list):
        permanent_facts = [str(f).strip() for f in raw_facts if str(f).strip()]
    else:
        permanent_facts = []
    await studio_db.update_user_profile(int(char_id), user_id, favorability, tags, permanent_facts)
    return {"status": "success", "message": "用户档案与便签已更新"}


@router.post("/playground/chat")
async def playground_chat(payload: Dict[str, Any] = Body(...)):
    char_id = payload.get("character_id")
    user_message = payload.get("message", "")
    user_id = payload.get("user_id", "tester")
    if not char_id or not user_message:
        raise HTTPException(status_code=400, detail="缺少 character_id 或 message")

    character = await studio_db.get_character_by_id(int(char_id))
    if not character:
        raise HTTPException(status_code=404, detail="角色不存在")

    assembled = await prompt_assembler.assemble_system_prompt(
        character=character,
        user_id=user_id,
        user_name="沙盒测试员",
        user_text=user_message,
        session_id=f"playground_{char_id}",
    )

    matched_memories = assembled.get("retrieved_memories", [])
    circadian = assembled.get("circadian", {})

    from llm.client import llm_client
    from config import config
    from onebot import onebot_client

    raw_reply = await llm_client.chat(
        prompt=user_message,
        system_prompt=assembled["system_prompt"],
        character=character,
    )

    # 拟人化人设兜底
    if not raw_reply:
        name = character.get("name", "当前角色")
        self_names = character.get("self_names", ["我"])
        if isinstance(self_names, str):
            self_names = [s.strip() for s in self_names.split(",") if s.strip()]
        self_name = self_names[0] if self_names else "我"
        user_names = character.get("user_names", ["你"])
        if isinstance(user_names, str):
            user_names = [u.strip() for u in user_names.split(",") if u.strip()]
        user_title = user_names[0] if user_names else "你"
        catchphrases = character.get("catchphrases", [])
        catchphrase = f" {catchphrases[0]}" if catchphrases else ""
        sliders = character.get("sliders", {})
        tsundere = sliders.get("tsundere", 50)
        sharp = sliders.get("sharp", 50)
        lively = sliders.get("lively", 50)

        if circadian.get("is_sleeping"):
            raw_reply = f"<think>好困呀，这么晚了还在找我聊天</think>哈欠……{user_title}说的「{user_message[:8]}」什么的，明天睡醒再说啦{catchphrase}，困死了！"
        elif tsundere > 65:
            raw_reply = f"<think>哼，可不能表现得太主动</think>{self_name}才没有特意在等你呢{catchphrase}！「{user_message[:10]}」这种事，就勉为其难听一下好了。"
        elif sharp > 65:
            raw_reply = f"<think>这家伙又在说这种让人忍不住吐槽的话了</think>哈？{user_title}是在开玩笑吗？「{user_message[:12]}」这种事还需要专程跑来问{self_name}呀{catchphrase}？"
        elif lively > 70:
            raw_reply = f"<think>太棒了，又来找我玩了！</think>收到啦收到啦！刚刚说的「{user_message[:12]}」超有意思呢{catchphrase}，快继续说说！"
        else:
            raw_reply = f"<think>正在以{name}的身份回应</think>{self_name}在这里呢{catchphrase}！关于「{user_message[:12]}」，{self_name}会一直陪着你的。"

    clean_reply, monologue = thinking_parser.parse(raw_reply)
    final_reply = thinking_parser.compose_final_text(clean_reply, monologue)

    # 用心声实时影响角色七维情绪
    if monologue:
        from engine.mood_state import mood_state_machine
        await mood_state_machine.update_mood_by_thought(int(char_id), monologue)

    updated_mood = await state_machine.update_mood_after_dialogue(
        character_id=int(char_id),
        user_text=user_message,
        ai_reply=clean_reply,
        character_config=character,
    )

    delay_sec = typing_delivery.calculate_typing_delay(final_reply)

    return {
        "status": "success",
        "reply": final_reply,
        "inner_thought": monologue or "*(无内部心理活动)*",
        "matched_memories": matched_memories,
        "current_mood": updated_mood,
        "circadian": circadian,
        "simulated_delay_ms": int(delay_sec * 1000),
        "system_prompt_preview": assembled["system_prompt"][:500] + "...",
    }


@router.get("/settings")
async def get_settings():
    settings = await studio_db.get_all_settings()
    masters = await studio_db.get_master_qqs()
    return {
        "master_qq": settings.get("master_qq", ""),
        "master_list": masters,
        "group_whitelist_mode": settings.get("group_whitelist_mode", "1") == "1",
        "user_whitelist_mode": settings.get("user_whitelist_mode", "0") == "1",
    }


@router.post("/settings/save")
async def save_settings(payload: Dict[str, Any] = Body(...)):
    if "master_qq" in payload:
        await studio_db.set_master_qq(str(payload["master_qq"]))
    if "group_whitelist_mode" in payload:
        await studio_db.set_group_whitelist_mode(bool(payload["group_whitelist_mode"]))
    if "user_whitelist_mode" in payload:
        await studio_db.set_setting("user_whitelist_mode", "1" if payload["user_whitelist_mode"] else "0")
    return {"status": "success", "message": "全局设置已成功保存"}


@router.get("/access/list")
async def get_access_list(list_type: Optional[str] = Query(None), target_type: Optional[str] = Query(None)):
    return await studio_db.get_access_list(list_type, target_type)


@router.post("/access/save")
async def save_access_control(payload: Dict[str, Any] = Body(...)):
    if not payload or not payload.get("target_id"):
        raise HTTPException(status_code=400, detail="目标ID (QQ号或群号) 不能为空")
    new_id = await studio_db.save_access_control(payload)
    return {"status": "success", "id": new_id, "message": "名单规则已保存并立即生效"}


@router.post("/access/delete")
async def delete_access_control(payload: Dict[str, Any] = Body(...)):
    target = payload.get("target_id") or payload.get("id")
    if not target:
        raise HTTPException(status_code=400, detail="缺少目标ID参数")
    await studio_db.delete_access_control(str(target))
    return {"status": "success", "message": "已成功移除"}


@router.get("/commands/list")
async def get_commands_list():
    return [
        {
            "cmd": "#帮助",
            "alias": ["#help", "#菜单", "#指令"],
            "perm": "all",
            "category": "character",
            "desc": "查看所有可用快捷指令秘籍大全",
            "example": "#帮助",
        },
        {
            "cmd": "#切换角色 <ID或名称>",
            "alias": ["#人设", "#换角色"],
            "perm": "all",
            "category": "character",
            "desc": "将当前群聊或私聊会话的生效角色切换为指定角色，下一句话立即生效",
            "example": "#切换角色 祀",
        },
        {
            "cmd": "#默认角色",
            "alias": ["#重置角色", "#恢复角色"],
            "perm": "all",
            "category": "character",
            "desc": "恢复当前会话绑定为全局默认角色",
            "example": "#默认角色",
        },
        {
            "cmd": "#角色列表",
            "alias": ["#chars", "#所有角色"],
            "perm": "all",
            "category": "character",
            "desc": "查看系统中所有可用的角色及其 ID 与默认标记",
            "example": "#角色列表",
        },
        {
            "cmd": "#情绪状态",
            "alias": ["#心情"],
            "perm": "all",
            "category": "monitor",
            "desc": "透视角色当前的七维情绪能量数值与心境特征",
            "example": "#情绪状态",
        },
        {
            "cmd": "#状态",
            "alias": ["#status", "#系统状态"],
            "perm": "all",
            "category": "monitor",
            "desc": "查看机器人连接状态、主人锁定情况、生效角色及模型信息",
            "example": "#状态",
        },
        {
            "cmd": "#清空记忆",
            "alias": ["#重置记忆", "#忘了吧"],
            "perm": "all",
            "category": "memory",
            "desc": "遗忘最近上下文对话轮次（不会清除永久事实与好感度）",
            "example": "#清空记忆",
        },
        {
            "cmd": "#锁定主人",
            "alias": ["#认主", "#认我为主人"],
            "perm": "master",
            "category": "security",
            "desc": "将发送者 QQ 永久绑定为机器人的专属主人，激活专属羁绊与爱称",
            "example": "#锁定主人",
        },
        {
            "cmd": "#加白名单 <QQ/群号>",
            "alias": ["#添加白名单"],
            "perm": "master",
            "category": "security",
            "desc": "将指定用户 QQ 或群聊加入白名单放行",
            "example": "#加白名单 812955343",
        },
        {
            "cmd": "#删白名单 <QQ/群号>",
            "alias": ["#移除白名单"],
            "perm": "master",
            "category": "security",
            "desc": "将指定用户 QQ 或群聊从白名单中移除",
            "example": "#删白名单 123456789",
        },
        {
            "cmd": "#拉黑 <QQ>",
            "alias": ["#block"],
            "perm": "master",
            "category": "security",
            "desc": "将指定 QQ 移入全局黑名单，彻底忽略该用户所有消息",
            "example": "#拉黑 123456789",
        },
        {
            "cmd": "#解黑 <QQ>",
            "alias": ["#unblock"],
            "perm": "master",
            "category": "security",
            "desc": "将指定 QQ 从黑名单中移除恢复正常",
            "example": "#解黑 123456789",
        },
    ]


@router.get("/vision/settings")
@router.post("/vision/settings")
async def vision_settings_handler(payload: Optional[Dict[str, Any]] = None):
    if payload is not None:
        await studio_db.save_vision_settings(payload)
        return {"status": "success", "message": "视觉识图与表情包解析配置已成功保存！"}
    settings = await studio_db.get_vision_settings()
    host = settings.get("ollama_host", "http://localhost:11434")
    vision_models = await vision_engine.detect_ollama_vision_models(host)
    return {
        "status": "success",
        "settings": settings,
        "installed_vision_models": vision_models,
        "ollama_host": host,
    }


@router.get("/vision/detect")
async def vision_detect():
    settings = await studio_db.get_vision_settings()
    host = settings.get("ollama_host", "http://localhost:11434")
    vision_models = await vision_engine.detect_ollama_vision_models(host)
    return {
        "status": "success",
        "vision_models": vision_models,
        "has_vision_model": len(vision_models) > 0,
        "ollama_host": host,
    }


@router.post("/vision/test")
async def vision_test(payload: Dict[str, Any] = Body(...)):
    b64 = (payload.get("base64") or "").strip()
    if not b64:
        raise HTTPException(status_code=400, detail="缺少用于测试的表情包/图片 Base64 数据")
    test_img = CoreImage(file=f"base64://{b64}")
    desc = await vision_engine.describe_single_image(test_img)
    if desc:
        return {"status": "success", "description": desc}
    raise HTTPException(
        status_code=500,
        detail="识图解析未返回结果。请确认已安装本地 Ollama 视觉模型 (如 qwen2.5-vl:7b) 或正确配置云端 Vision API。",
    )


@router.post("/service/restart")
async def service_restart():
    """真正重启后端服务进程（先清缓存并立即返回响应，随后退出并拉起新进程）"""
    import os
    import sys
    import subprocess
    import threading
    from pathlib import Path
    from config import config as app_config

    group_router.invalidate_cache()
    try:
        from engine.character_router import character_router
        character_router.clear_cache()
    except Exception:
        pass

    old_pid = os.getpid()
    v1_dir = Path(__file__).resolve().parent.parent
    main_py = v1_dir / "main.py"
    port = int(app_config.get("web", "port") or 8080)
    use_wrapper = os.environ.get("CHATBOT_WRAPPER") == "1"

    def _trigger_restart():
        import time
        time.sleep(0.45)
        if use_wrapper:
            # 由 一键启动.bat 的循环监测退出码 75 并在原窗口原地重启
            os._exit(75)

        # 独立运行（非新版 一键启动.bat）时，拉起脱离守护脚本：等旧进程退出并释放端口后启动新进程
        helper_code = (
            "import os, socket, subprocess, sys, time\n"
            "old_pid = int(sys.argv[1])\n"
            "port = int(sys.argv[2])\n"
            "py_exe = sys.argv[3]\n"
            "main_py = sys.argv[4]\n"
            "cwd = sys.argv[5]\n"
            "deadline = time.time() + 10.0\n"
            "while time.time() < deadline:\n"
            "    try:\n"
            "        import psutil\n"
            "        if not psutil.pid_exists(old_pid):\n"
            "            break\n"
            "    except Exception:\n"
            "        break\n"
            "    time.sleep(0.2)\n"
            "for _ in range(30):\n"
            "    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)\n"
            "    try:\n"
            "        s.bind(('127.0.0.1', port))\n"
            "        s.close()\n"
            "        break\n"
            "    except OSError:\n"
            "        s.close()\n"
            "        time.sleep(0.2)\n"
            "flags = getattr(subprocess, 'CREATE_NEW_CONSOLE', 0)\n"
            "subprocess.Popen([py_exe, main_py], cwd=cwd, creationflags=flags)\n"
        )
        detach_flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        subprocess.Popen(
            [sys.executable, "-c", helper_code, str(old_pid), str(port), sys.executable, str(main_py), str(v1_dir)],
            cwd=str(v1_dir),
            creationflags=detach_flags,
            close_fds=True,
        )
        os._exit(0)

    threading.Thread(target=_trigger_restart, daemon=True).start()
    return {
        "status": "success",
        "restarting": True,
        "old_pid": old_pid,
        "message": "正在重启后端服务，页面将在数秒后自动重连...",
    }


@router.get("/napcat/status")
async def get_napcat_status():
    import os
    from onebot import onebot_client
    from config import config
    return {
        "status": "success",
        "pid": os.getpid(),
        "connected": bool(onebot_client.connected),
        "self_id": onebot_client.self_id,
        "ws_url": config.get("bot", "ws_url") or "ws://localhost:3001",
    }


@router.post("/model/test")
async def test_model_connection(payload: Dict[str, Any] = Body(...)):
    import time
    from llm.client import llm_client
    from config import config

    provider = payload.get("provider", "cloud")
    model = payload.get("model") or ("deepseek-chat" if provider == "cloud" else "deepseek-r1:8b")
    start_t = time.time()

    try:
        if provider == "local":
            host = payload.get("api_url") or "http://localhost:11434"
            reply = await llm_client._call_ollama(
                host=host,
                model=model,
                system_prompt="你是一个极简助手，测试回复一句话即可。",
                contexts=None,
                prompt="你好！请用一句话证明你已成功连通并回答：1+1等于几？",
                temperature=0.7,
                image_b64=None,
            )
        else:
            fake_char = {
                "llm_provider_id": payload.get("provider_id") or "",
                "llm_api_url": payload.get("api_url") or "",
                "llm_api_key": payload.get("api_key") or "",
                "llm_model": model,
            }
            api_url, api_key, resolved_model, protocol = await llm_client._resolve_cloud_endpoint(fake_char)
            model = resolved_model or model
            reply = await llm_client.call_cloud(
                api_url=api_url,
                api_key=api_key,
                model=model,
                protocol=protocol,
                system_prompt="你是一个极简助手，测试回复一句话即可。",
                contexts=None,
                prompt="你好！请用一句话证明你已成功连通并回答：1+1等于几？",
                temperature=0.7,
                max_tokens=150,
                image_b64=None,
            )
        latency = int((time.time() - start_t) * 1000)
        return {
            "status": "success",
            "provider": provider,
            "model": model,
            "reply": reply.strip(),
            "latency_ms": latency,
        }
    except Exception as e:
        latency = int((time.time() - start_t) * 1000)
        return {
            "status": "error",
            "message": str(e),
            "provider": provider,
            "model": model,
            "latency_ms": latency,
        }

