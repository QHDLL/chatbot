"""
权限与安全模块
- 主人最高权限校验与特权指令处理
- 快捷指令解析器（全员指令与主人特权指令）
- 白名单与黑名单检查
"""

import logging
from typing import Optional, Tuple, List, Dict, Any
from config import config
from database.repo_permissions import permissions_repo
from database.repo_characters import characters_repo

logger = logging.getLogger("chatbot.permissions")


class PermissionManager:
    """权限管理器"""

    def is_master(self, user_id: int) -> bool:
        """检查用户是否为锁定主人"""
        return config.is_master(user_id)

    async def check_access(self, user_id: int, group_id: Optional[int] = None) -> Tuple[bool, str]:
        """
        统一权限校验（实时读取数据库，面板增删白名单/黑名单无需重启立即生效）：
        1. 主人直接放行
        2. 黑名单用户/群一律拒绝（同时兼容 studio_db.access_control 与旧 blacklist 表）
        3. 群聊/私聊白名单判定（同时兼容 studio_db.access_control 与旧 whitelist 表）
        """
        from web.studio_context import studio_db

        user_str = str(user_id).strip()
        group_str = str(group_id).strip() if group_id else ""

        # 1. 群聊作用域校验（最高优先级：无论发言者是否为主人，未放行的群一律静默，防止在未授权群误发消息）
        if group_str:
            if (
                await studio_db.is_blacklisted(group_str)
                or await studio_db.is_blacklisted(f"group_{group_str}")
            ):
                return False, "group_blacklisted"

            is_group_strict = await studio_db.get_group_whitelist_mode()
            if is_group_strict:
                in_studio_group = (
                    await studio_db.is_group_whitelisted(group_str)
                    or await studio_db.is_group_whitelisted(f"group_{group_str}")
                )
                in_legacy_group = await permissions_repo.is_whitelisted("group", group_id)
                if not (in_studio_group or in_legacy_group):
                    return False, "group_not_in_whitelist"

        # 2. 主人特权放行（私聊始终放行；群聊在满足上述群黑名单与群白名单校验后放行）
        if self.is_master(user_id):
            return True, "master"

        # 3. 用户黑名单校验（新旧表双查）
        if await studio_db.is_blacklisted(user_str):
            return False, "blacklisted"
        if await permissions_repo.is_blacklisted(user_id, group_id or 0):
            return False, "blacklisted"

        # 4. 群聊已通过上方校验，直接放行；私聊校验用户白名单
        if group_id:
            is_group_strict = await studio_db.get_group_whitelist_mode()
            return True, "group_whitelisted" if is_group_strict else "group_open_mode"
        else:
            # 私聊：检查用户是否在 studio_db.access_control 白名单或旧 whitelist 表中
            user_access = await studio_db.get_user_access(user_str)
            in_studio_user = bool(
                user_access
                and user_access.get("list_type") == "whitelist"
                and user_access.get("allow_chat", 1)
            )
            in_legacy_user = await permissions_repo.is_whitelisted("user", user_id)
            if not (in_studio_user or in_legacy_user):
                return False, "user_not_in_whitelist"
            return True, "user_whitelisted"

    async def handle_command(self, raw_cmd: str, user_id: int, group_id: Optional[int] = None) -> Optional[str]:
        """
        统一快捷指令分发器：
        支持 #, ＃, / 或纯关键词（如 帮助、菜单）
        """
        cmd = raw_cmd.strip()
        if not cmd:
            return None

        is_explicit_cmd = False
        # 支持英文 #、中文全角 ＃ 以及 / 前缀
        if cmd.startswith("#") or cmd.startswith("＃") or cmd.startswith("/"):
            is_explicit_cmd = True
            body = cmd[1:].strip()
        elif cmd in ("帮助", "help", "菜单", "指令", "秘籍", "menu", "状态", "status"):
            is_explicit_cmd = True
            body = cmd
        else:
            return None

        if not body:
            return "📖 发送 #帮助 可查看所有快捷指令秘籍。"

        parts = body.split(maxsplit=2)
        action = parts[0].lower()
        args = parts[1:]

        # 豁免群聊唤醒词（如 #ai，不作为拦截指令，让其继续穿透至大模型聊天）
        trigger_keywords = config.get("bot", "group_trigger_keywords", ["#ai"])
        if isinstance(trigger_keywords, str):
            trigger_keywords = [trigger_keywords]
        stripped_triggers = [k.lstrip("#/＃").lower() for k in trigger_keywords if k]
        if action in stripped_triggers or action in ("ai", "chat"):
            return None

        # ── 1. 帮助与菜单 ──
        if action in ("帮助", "help", "菜单", "指令", "秘籍", "menu"):
            return (
                "📖 【机器人快捷指令秘籍】\n"
                "─────────────────\n"
                "【会话与角色】\n"
                "• #切换角色 <名称/ID> —— 切换当前生效角色（别名：#人设、#换角色）\n"
                "• #默认角色 —— 恢复当前会话为全局默认角色（别名：#重置角色）\n"
                "• #角色列表 —— 查看所有可用角色（别名：#所有角色）\n"
                "• #清空记忆 —— 遗忘当前会话上下文对话（别名：#重置记忆、#忘了吧）\n"
                "• #情绪状态 —— 查看当前角色七维情绪状态（别名：#心情）\n\n"
                "【系统与状态】\n"
                "• #状态 —— 查看系统状态与当前生效角色（别名：#系统状态）\n"
                "• #锁定主人 —— 认主并绑定专属主人（别名：#认主）\n\n"
                "【主人特权指令】\n"
                "• #加白名单 <QQ/群号> —— 添加用户或群白名单\n"
                "• #删白名单 <QQ/群号> —— 移除白名单\n"
                "• #拉黑 <QQ> —— 加入全局黑名单\n"
                "• #解黑 <QQ> —— 移出黑名单\n\n"
                "💡 提示：支持中英文 # 或 / 前缀，如 #帮助、＃帮助、/帮助"
            )

        # ── 2. 系统状态 ──
        if action in ("状态", "status", "系统状态"):
            session_id = f"group_{group_id}" if group_id else f"private_{user_id}"
            active_char = await characters_repo.get_character_for_session(session_id)
            char_name = active_char.get("name", "未设定") if active_char else "默认助手"
            char_id = active_char.get("id", 0) if active_char else 0
            from engine.mood_state import mood_state_machine
            from onebot.client import onebot_client
            mood = await mood_state_machine.get_mood(char_id)
            mood_desc = mood_state_machine.summarize_mood(mood)
            master_info = f"{config.master_qq}" if config.master_qq else "未锁定（发送 #锁定主人 可认主）"
            return (
                f"👑 【系统状态报告】\n"
                f"─────────────────\n"
                f"🤖 机器人 QQ: {onebot_client.self_id or '已连接'}\n"
                f"👑 专属主人: {master_info}\n"
                f"🎭 当前角色: 【{char_name}】 (ID: {char_id})\n"
                f"💬 会话标识: {session_id}\n"
                f"💭 角色心境: {mood_desc}\n"
                f"⚡ AI 模型: {config.get('ai', 'model')} ({config.get('ai', 'provider')})"
            )

        # ── 3. 角色列表 ──
        if action in ("角色列表", "chars", "所有角色", "角色", "list"):
            chars = await characters_repo.get_all_characters()
            if not chars:
                return "当前暂无可用角色，请在 Web 面板中添加角色。"
            lines = ["👥 【可用角色列表】\n─────────────────"]
            for c in chars:
                tag = " ⭐[全局默认]" if c.get("is_global_default") else ""
                desc = f" - {c.get('description', '')[:25]}" if c.get("description") else ""
                lines.append(f"• ID {c['id']}: 【{c['name']}】{tag}{desc}")
            lines.append("\n💡 发送 #切换角色 <名称或ID> 即可切换当前会话角色")
            return "\n".join(lines)

        # ── 4. 切换角色 ──
        if action in ("切换角色", "switch", "人设", "换角色", "切角色"):
            if not args:
                return "❌ 请指定角色名称或ID，例如：#切换角色 祀\n发送 #角色列表 可查看所有可用角色。"
            target = args[0].strip()
            session_id = f"group_{group_id}" if group_id else f"private_{user_id}"
            char = await characters_repo.find_character(target)
            if not char:
                return f"❌ 未找到名为或ID为 '{target}' 的角色，可发送 #角色列表 查看。"
            await characters_repo.bind_session_character(session_id, char["id"])
            from engine.character_router import character_router
            character_router.clear_cache()
            return f"🎭 角色切换成功！\n当前会话已生效角色：【{char['name']}】(ID: {char['id']})\n下一句对话立即生效~"

        # ── 5. 默认角色 ──
        if action in ("默认角色", "重置角色", "恢复角色", "default_char"):
            session_id = f"group_{group_id}" if group_id else f"private_{user_id}"
            await characters_repo.unbind_session_character(session_id)
            from engine.character_router import character_router
            character_router.clear_cache()
            default_char = await characters_repo.get_default_character()
            name = default_char.get("name", "默认助手") if default_char else "默认助手"
            return f"🔄 已恢复当前会话为全局默认角色：【{name}】"

        # ── 6. 清空记忆 ──
        if action in ("清空记忆", "重置记忆", "忘了吧", "clear_memory", "forget"):
            session_id = f"group_{group_id}" if group_id else f"private_{user_id}"
            from database.repo_conversations import conversations_repo
            await conversations_repo.clear_history(session_id)
            return "🧹 已清空当前会话的上下文记忆，过去的事都翻篇啦，让我们重新开始吧~"

        # ── 7. 情绪状态 ──
        if action in ("情绪状态", "心情", "mood"):
            session_id = f"group_{group_id}" if group_id else f"private_{user_id}"
            active_char = await characters_repo.get_character_for_session(session_id)
            char_name = active_char.get("name", "未设定") if active_char else "默认助手"
            char_id = active_char.get("id", 0) if active_char else 0
            from engine.mood_state import mood_state_machine
            mood = await mood_state_machine.get_mood(char_id)
            summary = mood_state_machine.summarize_mood(mood)
            return (
                f"📊 【角色情绪能量透视】\n"
                f"─────────────────\n"
                f"🎭 角色: 【{char_name}】\n"
                f"💭 当前心境: {summary}\n\n"
                f"📈 七维情绪数值 (0~100):\n"
                f"• 愉悦 (Happy): {mood.get('happy', 50):.1f}%\n"
                f"• 傲娇 (Tsundere): {mood.get('tsundere', 30):.1f}%\n"
                f"• 委屈 (Wronged): {mood.get('wronged', 10):.1f}%\n"
                f"• 摸鱼 (Lazy): {mood.get('lazy', 40):.1f}%\n"
                f"• 感动 (Touched): {mood.get('touched', 20):.1f}%\n"
                f"• 害羞 (Shy): {mood.get('shy', 15):.1f}%\n"
                f"• 警惕 (Alert): {mood.get('alert', 10):.1f}%"
            )

        # ── 8. 锁定主人 ──
        if action in ("锁定主人", "认主", "认我为主人", "bind_master"):
            if config.verify_master(user_id):
                return f"👑 您已经是我的唯一专属主人啦（QQ: {user_id}），指令和偏爱只属于您~"
            if config.is_master_set:
                return (
                    f"❌ 机器人已有专属主人（QQ: {config.master_qq}），无法重复绑定。\n"
                    f"如需更换主人，请在后台删除 data/master.lock 文件后重启。"
                )
            config.set_master(user_id)
            return (
                f"🎉 认主成功！\n"
                f"已将 QQ: {user_id} 绑定为最高唯一专属主人！\n"
                f"专属态度、爱称与护短特权已全量激活~"
            )

        # ── 9. 白名单与黑名单管理（主人特权，同步写入 studio_db 与旧表，实时生效） ──
        if action in ("加白名单", "添加白名单", "add_white"):
            if not self.is_master(user_id):
                return "⚠️ 该指令为主人专用特权指令。"
            if not args or not args[0].isdigit():
                return "❌ 请输入有效的 QQ 号或群号，例如：#加白名单 123456"
            target_num = int(args[0])
            type_ = "group" if len(str(target_num)) >= 7 and "群" in cmd else "user"
            from web.studio_context import studio_db
            await studio_db.save_access_control({
                "target_id": str(target_num),
                "target_type": type_,
                "list_type": "whitelist",
                "remark": "主人指令添加",
                "allow_chat": 1,
                "allow_commands": 1,
                "allow_proactive": 1,
            })
            await permissions_repo.add_whitelist(type_, target_num, remark="主人指令添加")
            return f"✅ 已将 {type_} {target_num} 添加至白名单（无需重启，立即生效）！"

        if action in ("删白名单", "移除白名单", "del_white"):
            if not self.is_master(user_id):
                return "⚠️ 该指令为主人专用特权指令。"
            if not args or not args[0].isdigit():
                return "❌ 请输入有效的 QQ 号或群号，例如：#删白名单 123456"
            target_num = int(args[0])
            from web.studio_context import studio_db
            await studio_db.delete_access_control(str(target_num))
            await permissions_repo.remove_whitelist(target_num)
            return f"✅ 已将 {target_num} 从白名单中移除！"

        if action in ("拉黑", "block"):
            if not self.is_master(user_id):
                return "⚠️ 该指令为主人专用特权指令。"
            if not args or not args[0].isdigit():
                return "❌ 请输入要拉黑的 QQ 号，例如：#拉黑 123456"
            target_num = int(args[0])
            from web.studio_context import studio_db
            await studio_db.save_access_control({
                "target_id": str(target_num),
                "target_type": "user",
                "list_type": "blacklist",
                "remark": "主人指令拉黑",
                "allow_chat": 0,
                "allow_commands": 0,
                "allow_proactive": 0,
            })
            await permissions_repo.add_blacklist(target_num, group_id=0, remark="主人指令拉黑")
            return f"🚫 已将 QQ {target_num} 加入全局黑名单，对方发送的消息将被彻底忽略！"

        if action in ("解黑", "解除拉黑", "unblock"):
            if not self.is_master(user_id):
                return "⚠️ 该指令为主人专用特权指令。"
            if not args or not args[0].isdigit():
                return "❌ 请输入要解黑的 QQ 号，例如：#解黑 123456"
            target_num = int(args[0])
            from web.studio_context import studio_db
            await studio_db.delete_access_control(str(target_num))
            await permissions_repo.remove_blacklist(target_num)
            return f"✅ 已将 QQ {target_num} 从黑名单中移除！"

        # ── 10. 若是以显式前缀开头但无法识别的指令，给出友好提醒 ──
        if is_explicit_cmd:
            return f"❓ 未知指令: '{action}'。\n发送 #帮助 可查看所有可用快捷指令秘籍。"

        return None

    async def handle_master_command(self, raw_cmd: str, user_id: int, group_id: Optional[int] = None) -> Optional[str]:
        """向后兼容别名"""
        return await self.handle_command(raw_cmd, user_id, group_id)


permissions_mgr = PermissionManager()
