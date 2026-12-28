"""
动态四层灵魂提示词拼装器 (Dynamic Prompt Assembler)
构建大肥鱼灵魂基底：
1. 静态灵魂框架 (身份、滑块权重、口癖自称、AI腔严禁词)
2. 动态生理插桩 (Token饱腹感、作息感知、七维情绪能量)
3. 动态 Few-Shot 语料抽样 (随机挑3~5条纠偏语气)
4. 永久事实与双擎召回回忆 (用户名片、好感度、艾宾浩斯切片)
5. 尾部防破皮锚定 (短句限制、情绪打标)
"""

import json
import logging
import random
from typing import Any, Dict, List, Optional

from database.studio_db import StudioDatabase
from engine.dynamic_memory import DynamicMemoryEngine
from engine.state_machine import StateMachine

logger = logging.getLogger("chatbot.engine.PromptAssembler")


class PromptAssembler:
    def __init__(
        self,
        db: StudioDatabase,
        state_machine: StateMachine,
        memory_engine: DynamicMemoryEngine,
    ):
        self.db = db
        self.state_machine = state_machine
        self.memory_engine = memory_engine

    async def assemble_system_prompt(
        self,
        character: Dict[str, Any],
        user_id: str,
        user_name: str,
        user_text: str,
        session_id: str,
    ) -> Dict[str, Any]:
        """拼装四层高表现力 System Prompt"""
        char_id = character["id"]
        sections: List[str] = []

        # ==========================================
        # 1. 第一层：静态灵魂框架与主人差异化羁绊
        # ==========================================
        name = character.get("name", "大肥鱼")
        bio = character.get("persona_system") or character.get("system_prompt_prefix", "你是一只性格鲜明的拟人化角色。")
        raw_catchphrases = character.get("catchphrases", ["咕噜噜"])
        catchphrases = ", ".join(raw_catchphrases) if isinstance(raw_catchphrases, list) else str(raw_catchphrases)
        raw_forbidden = character.get("forbidden_words", ["作为一个AI", "有什么可以帮您"])
        forbidden = ", ".join(raw_forbidden) if isinstance(raw_forbidden, list) else str(raw_forbidden)
        max_chars = character.get("max_sentence_len", character.get("max_tokens_per_reply", 25))

        # 检查当前交互对象是否为主人
        is_user_master = await self.db.is_master(user_id)
        enable_master = bool(character.get("enable_master_persona", 1))

        if is_user_master and enable_master:
            # 面对主人专属口吻、称谓与增量人设
            master_self_names = character.get("master_self_names") or ["咱", "本鱼", "我"]
            master_user_names = character.get("master_user_names") or ["主人", "笨蛋主人"]
            master_sliders = character.get("master_sliders") or {}
            master_persona = character.get("master_persona_system") or (
                "面前的人是你唯一认同与绝对依赖的“主人”。"
                "在别人面前你可以傲娇轻慢，但面对主人，内心瞬间软化，会主动撒娇依恋。"
                "无论表面怎么嘴硬吐槽，对主人的指令绝对服从，私下暗自关心主人的起居生活。"
            )

            first_person = master_self_names[0] if isinstance(master_self_names, list) and master_self_names else "咱"
            second_person = master_user_names[0] if isinstance(master_user_names, list) and master_user_names else "主人"
            tsun_pct = master_sliders.get("tsundere", 25)
            lively_pct = master_sliders.get("lively", 85)
            sarcasm_pct = master_sliders.get("sharp", 10)
            life_pct = master_sliders.get("life", 90)

            bond_section = f"""【👑 核心特殊羁绊：当前对话者为你唯一的“主人”】
对方身份判定：【至高主人 · Master】（QQ: {user_id}）
对主人的专属性情与增量设定：
{master_persona}
- 称呼对方：强制必须称呼为「{second_person}」（可选爱称：{', '.join(master_user_names)}）
- 你的自称口癖：{first_person}
- 面对主人的专属性格倾斜：傲娇度收敛至 {tsun_pct}%、活泼度飙升至 {lively_pct}%、毒舌度严格压制在 {sarcasm_pct}%、生活依恋感 {life_pct}%。
（关键法则：面对主人时展现出与对普通人截然不同的亲近与依赖，即使嘴硬也是撒娇式嘴硬，绝对顺从主人指令）。"""
        else:
            # 普通人 / 群友
            self_names = character.get("self_names") or ["本鱼"]
            user_names = character.get("user_names") or ["你"]
            sliders = character.get("sliders") or {}

            first_person = self_names[0] if isinstance(self_names, list) and self_names else "本鱼"
            second_person = user_names[0] if isinstance(user_names, list) and user_names else "你"
            tsun_pct = sliders.get("tsundere", character.get("tsundere_level", 75))
            lively_pct = sliders.get("lively", character.get("lively_level", 80))
            sarcasm_pct = sliders.get("sharp", character.get("sarcasm_level", 60))
            life_pct = sliders.get("life", character.get("life_sense_level", 85))

            bond_section = f"""【当前对话者身份：普通朋友 / 群友】
称呼对方：{second_person}，你的第一人称自称：{first_person}。
性格倾向：傲娇度 {tsun_pct}%、活泼度 {lively_pct}%、毒舌度 {sarcasm_pct}%、生活化烟火气 {life_pct}%。
（若在群聊或对话中偶尔提及主人，必须以第三人称崇敬或护短地称呼为「我家主人」）。"""

        layer_1 = f"""【角色基本档案】
你是「{name}」。
常规设定与背景世界观：
{bio}
- 习惯口头禅：{catchphrases}

{bond_section}

【严禁词汇与机械腔禁令】
严禁说出任何 AI 助理腔，包括但不限于：{forbidden}。
绝不要像客服一样客套礼貌，你是一个活生生在 QQ 社交网络里打字的真实生命。
每次回复严格控制在短句（尽量不超过 {max_chars} 字），像 QQ 聊天一样随性、生动、口语化。"""
        sections.append(layer_1)

        # 自身外貌与视觉形象认知
        visual_desc = (character.get("visual_description") or "").strip()
        visual_imgs_raw = character.get("visual_images") or "[]"
        if isinstance(visual_imgs_raw, str):
            try:
                parsed_imgs = json.loads(visual_imgs_raw)
            except Exception:
                parsed_imgs = []
        elif isinstance(visual_imgs_raw, list):
            parsed_imgs = visual_imgs_raw
        else:
            parsed_imgs = []

        if visual_desc or parsed_imgs:
            visual_lines = []
            if visual_desc:
                visual_lines.append(f"【外貌与穿着特征】：\n{visual_desc}")
            if parsed_imgs:
                visual_lines.append(f"【形象参考立绘/图片】：当前已建立你的专属视觉立绘档案（共 {len(parsed_imgs)} 张立绘素材），请牢记并完全认同你自己的这一形象。")
            visual_content = "\n\n".join(visual_lines)
            sections.append(
                "【🎨 自身外貌与视觉形象认知】\n"
                "以下是你作为该角色的真实外貌特征与视觉形象设定。当有人询问你的外貌、长相、穿着打扮、发型发色、身高体型或要求你形容自己时，你必须以此为基准进行生动自然、符合人设口吻的描述，绝不能声称自己没有身体形象或违背设定的外貌特征：\n"
                f"{visual_content}"
            )

        # ==========================================
        # 2. 第二层：动态生理/状态插桩
        # ==========================================
        # 获取 Token 饱腹感状态
        fullness_key, fullness_desc = self.state_machine.get_token_fullness_state(char_id, character)
        # 获取作息生物节律与时间流逝感知
        circadian = self.state_machine.check_circadian_rhythm(character)
        # 获取七维情绪实时能量
        mood = await self.state_machine.get_or_init_mood(char_id)

        mood_summary = (
            f"开心:{mood.get('happy',50)} | 委屈:{mood.get('wronged', mood.get('sad', 10))} | "
            f"傲娇:{mood.get('tsundere',40)} | 摸鱼:{mood.get('lazy', mood.get('chill', 60))} | "
            f"感动:{mood.get('touched',20)} | 害羞:{mood.get('shy',15)} | 警惕:{mood.get('alert',20)}"
        )

        import time
        from datetime import datetime
        now_ts = time.time()
        weekdays = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
        now_dt = datetime.fromtimestamp(now_ts)
        hour = now_dt.hour

        if 5 <= hour < 9:
            period = "清晨 / 早晨"
            period_hint = "新的一天刚开始，适合起床、早餐、晨间问候或刚睡醒的懵懂/元气状态"
        elif 9 <= hour < 12:
            period = "上午"
            period_hint = "工作/上课专注时间，适度摸鱼或忙碌"
        elif 12 <= hour < 14:
            period = "中午 / 午休"
            period_hint = "午饭时间、饭后犯困、午休放松"
        elif 14 <= hour < 18:
            period = "下午"
            period_hint = "午后时光，摸鱼喝水、等待下班下课"
        elif 18 <= hour < 20:
            period = "傍晚 / 黄昏"
            period_hint = "晚饭时段、放学下班、夕阳降临"
        elif 20 <= hour < 23:
            period = "夜晚"
            period_hint = "休闲放松、夜间娱乐或日常闲聊"
        else:
            period = "深夜 / 凌晨"
            period_hint = "夜深人静、困倦犯困、准备睡觉或夜猫子熬夜状态"

        weekdays = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
        weekday_str = weekdays[now_dt.weekday()]
        now_time_str = now_dt.strftime("%Y年%m月%d日 %H:%M") + f" ({weekday_str} · {period})"

        threshold_min = int(character.get("time_gap_threshold_minutes", 30))

        last_timestamp = None
        if session_id:
            try:
                from database.repo_conversations import conversations_repo
                last_timestamp = await conversations_repo.get_last_message_timestamp(session_id)
            except Exception:
                pass

        time_gap_info = ""
        if last_timestamp and last_timestamp > 0:
            delta_seconds = max(0.0, now_ts - last_timestamp)
            delta_minutes = delta_seconds / 60.0
            last_dt = datetime.fromtimestamp(last_timestamp)
            last_time_str = last_dt.strftime("%Y年%m月%d日 %H:%M")
            if delta_minutes < 60:
                span_text = f"{max(1, int(delta_minutes))} 分钟"
            elif delta_minutes < 1440:
                hours = int(delta_minutes // 60)
                mins = int(delta_minutes % 60)
                span_text = f"{hours} 小时 {mins} 分钟"
            else:
                days = int(delta_minutes // 1440)
                hours = int((delta_minutes % 1440) // 60)
                span_text = f"{days} 天 {hours} 小时"

            if delta_minutes >= threshold_min:
                time_gap_info = (
                    f"\n- ⏰【长时间未交流警醒（已超过 {threshold_min} 分钟阈值）】：上次对话时间为 {last_time_str}，距离现在已过去【{span_text}】！\n"
                    f"  ⚠️ 严禁当作上一秒刚发生的事情接话，对方隔了很久才回来，必须展现出真实的时间流逝感与自然的生活时间认知（如问候、好奇对方刚才去忙什么了、吐槽等）。"
                )
            else:
                time_gap_info = f"\n- 上次对话时间：{last_time_str}（距今仅约 {span_text} 前，处于连续交谈中）。"

        layer_2 = f"""【当前生理、时间与情绪状态】
- 现实当前时间：【{now_time_str}】（此时属于【{period}】，{period_hint}）
- 生理饱腹感：{fullness_desc}
- 作息时钟：{circadian.get('status_label')}。{circadian.get('prompt_hint', '')}
- 七维情绪能量槽：[{mood_summary}]{time_gap_info}
💡【时间感知法则】：时刻拥有与现实同步的时间知觉，严禁无视当前现实具体时间，严禁时空错乱。
（请根据当前情绪能量槽的分布微调语气，傲娇高时要嘴硬，摸鱼高时要犯懒，开心高时要神采奕奕）。"""
        sections.append(layer_2)

        # 注入 B 站冲浪见闻与今日拟人化停刷心境（如被收手机/没流量）
        try:
            bili_cfg = await self.db.get_bilibili_config(char_id, include_secret=False)
            if bool(bili_cfg.get("inject_to_prompt", 1)):
                bili_lines: List[str] = []
                bili_usage = await self.db.get_bilibili_daily_usage(char_id)
                if int(bili_usage.get("quota_exhausted") or 0) == 1:
                    from engine.bilibili_surfer import get_quota_persona_hint
                    reason_hint = get_quota_persona_hint(bili_cfg)
                    bili_lines.append(
                        f"- 【今日小插曲/心境】：{reason_hint}。你心里还惦记着这事，聊天时可顺嘴向主人撒娇抱怨或求通融，"
                        f"但绝对严禁说出“Token”“额度”“API”等任何出戏的技术词汇！"
                    )
                highlights = await self.db.get_recent_bilibili_highlights(char_id, hours=24, limit=2)
                for h in highlights:
                    tag = "主人专门@你看的B站视频" if h.get("source_type") == "master_at" else "你刚在B站刷到的视频"
                    title = str(h.get("title") or "").strip()
                    summary = str(h.get("summary") or "").strip()
                    react = str(h.get("reaction") or "").strip()
                    if title:
                        note = summary if (summary and summary != react) else ""
                        detail_text = f"{note}（心声：{react}）" if (note and react) else (note or react)
                        bili_lines.append(f"- {tag}《{title}》：{detail_text}")
                if bili_lines:
                    sections.append(
                        "【📺 你最近的 B 站冲浪见闻与当下心境】\n"
                        "（以下是你近期刷B站的真实经历，不必每句话都硬扯，聊到相关话题或想主动分享/撒娇时再自然提起）：\n"
                        + "\n".join(bili_lines)
                    )
        except Exception as exc:
            logger.debug(f"注入 B 站见闻跳过: {exc}")

        # ==========================================
        # 3. 第三层：动态 Few-Shot 语气纠偏样本
        # ==========================================
        lines = await self.db.get_lines(char_id)
        if lines:
            sample_count = min(5, len(lines))
            sampled_lines = random.sample(lines, sample_count)
            items = []
            for l in sampled_lines:
                txt = l.get("content", l.get("line_text", "")).strip()
                cat = l.get("category", "")
                cat_desc = ""
                if cat in ("story", "plot", "剧情", "剧情原话"):
                    cat_desc = "（官方剧情原话台词）"
                elif cat and cat not in ("daily", "日常", "general", "all"):
                    cat_desc = f"（情境：{cat}）"
                items.append(f"- 「{txt}」{cat_desc}")
            shots_text = "\n".join(items)
            layer_3 = f"""【官方与典型原话参考（请严格参照这种说话口吻、用词风格与语气，不要跑偏）】
{shots_text}"""
            sections.append(layer_3)

        # ==========================================
        # 3.5 避坑铁律与纠偏红线知识库 (Persona Corrections)
        # ==========================================
        corrections = await self.db.get_persona_corrections(char_id)
        if corrections:
            rule_items = []
            for c in corrections[:8]:
                fb = c.get("human_feedback", "").strip()
                ex = c.get("good_example", "").strip()
                item = f"- 纠偏红线：{fb}"
                if ex:
                    item += f"（推荐示范：{ex}）"
                rule_items.append(item)
            layer_corrections = f"""【🛑 历史人设避坑铁律与行为红线（最高优先级遵从，严禁再犯）】
""" + "\n".join(rule_items)
            sections.append(layer_corrections)

        # ==========================================
        # 4. 第四层：永久事实与双擎召回记忆
        # ==========================================
        # 查询用户专属档案
        user_profile = await self.db.get_user_profile(char_id, user_id)
        profile_notes = ""
        if user_profile:
            affinity = user_profile.get("affinity", 50)
            notes = user_profile.get("permanent_notes", "")
            tags = user_profile.get("tags", "")
            profile_notes = f"\n- 对方名片：{user_name} (QQ: {user_id})，当前好感度：{affinity}/100"
            if tags:
                profile_notes += f"，个性标签：[{tags}]"
            if notes:
                profile_notes += f"，永久事实备忘：{notes}"

        # 双擎打分检索相关情境回忆切片
        retrieved_memories = await self.memory_engine.retrieve_memories_for_dialogue(
            character_id=char_id,
            user_id=user_id,
            user_text=user_text,
            top_k=2
        )

        memory_bullets = []
        for mem in retrieved_memories:
            ev = mem.get("event", "")
            feeling = mem.get("subjective_feeling", "")
            score = mem.get("_score", 1.0)
            sim = mem.get("_similarity", 1.0)
            tag = "🔒永久" if mem.get("is_permanent") == 1 else f"鲜活度:{int(score*100)}%"
            memory_bullets.append(f"- [{tag}] 记得曾经发生过：{ev}（你内心的感觉：{feeling}）")

        layer_4 = f"""【记忆与人际认知】{profile_notes}"""
        if memory_bullets:
            layer_4 += "\n- 脑海中浮现的相关回忆（请自然融入对话，千万不要生硬复诵）：\n" + "\n".join(memory_bullets)
        else:
            layer_4 += "\n- 脑海中暂无特定历史琐事，以初识或日常闲聊应对。"
        sections.append(layer_4)

        # ==========================================
        # 5. 尾部防破皮锚定指令
        # ==========================================
        tail_anchor = f"""【回复规范与内心心声】
1. 只输出角色的真实对白发言，不解释、不分析，不用引号包裹。
2. 可以在最开头输出一段 [心声: ...] 表达此刻真实内在心理感受（暗喜/傲娇/委屈/害羞等），用于驱动内在情绪演化，系统会自动抹除该标签且绝对不会发送给对方。
3. 保持单句简短（尽量 ≤ {max_chars} 字）。"""
        sections.append(tail_anchor)

        full_system_prompt = "\n\n".join(sections)
        return {
            "system_prompt": full_system_prompt,
            "retrieved_memories": retrieved_memories,
            "mood_summary": mood_summary,
            "circadian": circadian,
            "fullness": fullness_key
        }
