"""
哔哩哔哩（B站）自动冲浪与社交互动引擎 (Bilibili Surfer Engine)
实现四大拟人化闭环：
- 闭环 A：定时自主刷站 → 仅对感兴趣高分视频发表评论并 @绑定的B站大号
- 闭环 B：轮询「回复我的」→ 防死循环/限额校验 → 回复他人或主人的评论
- 闭环 C：轮询「@我的」→ 识别绑定大号（主人）→ 浏览目标视频并以主人羁绊回复主人
- 闭环 D：每日刷视频 Token 限额熔断 → 立即停刷 + 拟人化“收手机/没流量”情景感知 + QQ 主动骚扰主人
"""

import asyncio
import json
import logging
import random
import re
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from config import config
from database.studio_db import StudioDatabase
from engine.bilibili_client import (
    BilibiliAuthError,
    BilibiliClient,
    BilibiliError,
    BilibiliRiskError,
)
from engine.dynamic_memory import DynamicMemoryEngine
from engine.state_machine import StateMachine
from llm.client import llm_client

logger = logging.getLogger("chatbot.engine.BilibiliSurfer")

QUOTA_PERSONA_PRESETS: Dict[str, str] = {
    "phone_taken": "你今天刷B站太久了，手机刚刚被主人没收（或者锁进抽屉）了，今天不准再刷B站视频了",
    "no_data": "你今天刷B站把手机流量包全都用光了，现在刷不动视频了，只能发发文字消息摸鱼",
    "eye_rest": "你今天看B站屏幕太久眼睛发酸，被勒令放下手机休息，今天不能再刷B站视频了",
}

# B 站评论区阿瓦隆高危“艾特辱骂/贬损”敏感词（仅在 B 站公开发评时规避，绝不影响 QQ 私聊）
BILI_AVALON_BLOCKED_WORDS = ("呆货", "蠢货", "笨货", "傻货", "二货", "废物", "沙雕")


def get_quota_persona_hint(cfg: Dict[str, Any]) -> str:
    """将 Token 耗尽转译为符合角色世界观的拟人化情景，绝不暴露 Token/API 等出戏词汇"""
    mode = str(cfg.get("quota_persona_mode") or "phone_taken").strip()
    if mode == "custom":
        custom = str(cfg.get("quota_persona_custom") or "").strip()
        if custom:
            return custom
    return QUOTA_PERSONA_PRESETS.get(mode, QUOTA_PERSONA_PRESETS["phone_taken"])


class BilibiliSurfer:
    """B 站后台双循环调度与拟人化社交引擎"""

    def __init__(
        self,
        db: StudioDatabase,
        client: BilibiliClient,
        state_machine: StateMachine,
        memory_engine: DynamicMemoryEngine,
    ):
        self.db = db
        self.client = client
        self.state_machine = state_machine
        self.memory_engine = memory_engine

        self._stop_event = asyncio.Event()
        self._surf_task: Optional[asyncio.Task] = None
        self._poll_task: Optional[asyncio.Task] = None

        # 每角色并发锁，避免定时与手动触发重入
        self._char_locks: Dict[int, asyncio.Lock] = {}
        # 下次执行时间戳
        self._next_surf_at: Dict[int, float] = {}
        self._next_poll_at: Dict[int, float] = {}
        # 风控冷却与登录告警状态
        self._risk_backoff_until: Dict[int, float] = {}
        self._last_error: Dict[int, str] = {}
        self._auth_invalid: Dict[int, bool] = {}

    def _get_lock(self, char_id: int) -> asyncio.Lock:
        cid = int(char_id)
        if cid not in self._char_locks:
            self._char_locks[cid] = asyncio.Lock()
        return self._char_locks[cid]

    # ------------------------------------------------------------------
    # 生命周期启停（严格遵守优雅退出规范）
    # ------------------------------------------------------------------
    def start(self):
        if self._surf_task and not self._surf_task.done():
            return
        self._stop_event.clear()
        self._surf_task = asyncio.create_task(self._surf_loop(), name="bilibili_surf_loop")
        self._poll_task = asyncio.create_task(self._poll_loop(), name="bilibili_poll_loop")
        logger.info("📺 B站自动冲浪引擎已启动（后台双循环：定时刷站 + 消息轮询）")

    async def stop(self):
        """取消后台任务并释放 HTTP 连接池"""
        self._stop_event.set()
        tasks = [t for t in (self._surf_task, self._poll_task) if t and not t.done()]
        for t in tasks:
            t.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._surf_task = None
        self._poll_task = None
        await self.client.close()
        logger.info("📺 B站自动冲浪引擎已安全停止")

    def get_runtime_status(self, char_id: int) -> Dict[str, Any]:
        cid = int(char_id)
        now = time.time()
        backoff_until = self._risk_backoff_until.get(cid, 0.0)
        in_backoff = backoff_until > now
        return {
            "running": bool(self._surf_task and not self._surf_task.done()),
            "auth_invalid": bool(self._auth_invalid.get(cid, False)),
            "in_risk_backoff": in_backoff,
            "risk_backoff_remain_seconds": max(0, int(backoff_until - now)) if in_backoff else 0,
            "last_error": self._last_error.get(cid, ""),
            "next_surf_in_seconds": max(0, int(self._next_surf_at.get(cid, 0) - now)) if cid in self._next_surf_at else None,
        }

    def clear_error_state(self, char_id: int):
        cid = int(char_id)
        self._auth_invalid[cid] = False
        self._risk_backoff_until.pop(cid, None)
        self._last_error.pop(cid, None)

    async def _sleep_or_stop(self, seconds: float):
        try:
            await asyncio.wait_for(self._stop_event.wait(), timeout=seconds)
        except asyncio.TimeoutError:
            pass

    async def _surf_loop(self):
        while not self._stop_event.is_set():
            try:
                configs = await self.db.list_enabled_bilibili_configs(include_secret=True)
                now = time.time()
                for cfg in configs:
                    if self._stop_event.is_set():
                        break
                    cid = int(cfg["character_id"])
                    if self._risk_backoff_until.get(cid, 0.0) > now:
                        continue
                    next_t = self._next_surf_at.get(cid)
                    if next_t is None:
                        # 首次启动错峰 45~120 秒执行，避免刚启动就集中请求
                        self._next_surf_at[cid] = now + random.randint(45, 120)
                        continue
                    if now >= next_t:
                        interval = int(cfg.get("interval_minutes") or 60) * 60
                        jitter = int(cfg.get("jitter_minutes") or 15) * 60
                        delta = random.randint(-jitter, jitter) if jitter > 0 else 0
                        self._next_surf_at[cid] = now + max(900, interval + delta)
                        try:
                            await self.run_surf_once(cid, manual=False)
                        except Exception as exc:
                            logger.warning(f"[BilibiliSurfer] 角色 {cid} 定时刷站异常: {exc}")
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.warning(f"[BilibiliSurfer] 刷站调度循环异常: {exc}")
            await self._sleep_or_stop(30.0)

    async def _poll_loop(self):
        while not self._stop_event.is_set():
            try:
                configs = await self.db.list_enabled_bilibili_configs(include_secret=True)
                now = time.time()
                for cfg in configs:
                    if self._stop_event.is_set():
                        break
                    cid = int(cfg["character_id"])
                    if not cfg.get("has_cookie"):
                        continue
                    if self._auth_invalid.get(cid) or self._risk_backoff_until.get(cid, 0.0) > now:
                        continue
                    next_t = self._next_poll_at.get(cid)
                    if next_t is None:
                        self._next_poll_at[cid] = now + random.randint(25, 60)
                        continue
                    if now >= next_t:
                        poll_sec = max(60, int(cfg.get("poll_interval_seconds") or 180))
                        self._next_poll_at[cid] = now + poll_sec + random.randint(0, 20)
                        try:
                            await self.run_poll_once(cid, manual=False)
                        except Exception as exc:
                            logger.warning(f"[BilibiliSurfer] 角色 {cid} 消息轮询异常: {exc}")
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.warning(f"[BilibiliSurfer] 消息轮询循环异常: {exc}")
            await self._sleep_or_stop(20.0)

    # ------------------------------------------------------------------
    # 工具方法：JSON 解析、人设构建、Token 额度判定
    # ------------------------------------------------------------------
    @staticmethod
    def _extract_json_obj(raw_text: str) -> Dict[str, Any]:
        # 剥离完整或未闭合的 <think> 思考块
        cleaned = re.sub(r"<think>.*?</think>", "", str(raw_text or ""), flags=re.DOTALL).strip()
        cleaned = re.sub(r"<think>.*$", "", cleaned, flags=re.DOTALL).strip()
        # 优先剥离 markdown 代码块
        m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, flags=re.DOTALL)
        candidate = m.group(1) if m else cleaned
        start = candidate.find("{")
        end = candidate.rfind("}")
        if start != -1 and end != -1 and end > start:
            try:
                obj = json.loads(candidate[start : end + 1])
                if isinstance(obj, dict):
                    return obj
            except Exception:
                pass
        # 容错：若 JSON 意外被截断，尝试按字段正则抢救已完整输出的键值，绝不把残缺 JSON 当正文入库
        salvaged: Dict[str, Any] = {}
        sm = re.search(r'"interest_score"\s*:\s*(\d+)', candidate)
        if sm:
            salvaged["interest_score"] = int(sm.group(1))
        for key in ("persona_summary", "reaction", "comment_text", "reply_text", "memory_summary"):
            km = re.search(rf'"{key}"\s*:\s*"((?:[^"\\]|\\.)*)"', candidate)
            if km:
                try:
                    salvaged[key] = json.loads(f'"{km.group(1)}"')
                except Exception:
                    salvaged[key] = km.group(1)
        return salvaged

    @staticmethod
    def _parse_safe_callnames(raw_callname: str) -> List[str]:
        """支持用逗号/顿号/斜杠分隔配置多个 B 站安全称呼"""
        parts = re.split(r"[,，、/\n]+", str(raw_callname or ""))
        return [p.strip() for p in parts if p.strip()]

    @staticmethod
    def _sanitize_bili_public_text(text: str, safe_callnames: Optional[List[str]] = None) -> str:
        """发往 B 站公开评论区的最后一道阿瓦隆防吞评净化（不影响 QQ 聊天）"""
        out = str(text or "")
        pool = [c for c in (safe_callnames or []) if c and not any(bw in c for bw in BILI_AVALON_BLOCKED_WORDS)]
        if not pool:
            pool = ["大忙人", "某人", "笨蛋管理员"]
        for bad in BILI_AVALON_BLOCKED_WORDS:
            if bad in out:
                out = out.replace(bad, random.choice(pool))
        return out

    async def _build_persona_prompt(
        self,
        char: Dict[str, Any],
        is_master: bool = False,
        include_master_bond: bool = False,
        for_bili_public: bool = False,
        bili_callname: str = "",
    ) -> str:
        """构建高保真角色人格提示词（完整复用 persona_system、核心标签、性格滑块、口头禅、当前情绪与 5 条 Few-Shot 台词）"""
        cid = int(char["id"])
        name = char.get("name") or "角色"
        desc = (char.get("description") or "").strip()
        bio = (char.get("persona_system") or "你是一个性格鲜明的拟人化角色。").strip()
        raw_catch = char.get("catchphrases") or []
        catchphrases = "、".join(raw_catch) if isinstance(raw_catch, list) else str(raw_catch)
        forbidden = char.get("forbidden_words") or ["作为一个AI", "有什么可以帮您"]
        forbidden_str = "、".join(forbidden) if isinstance(forbidden, list) else str(forbidden)

        mood_hint = ""
        try:
            mood = await self.state_machine.get_or_init_mood(cid)
            mood_hint = (
                f"开心:{int(mood.get('happy', 50))} | 委屈:{int(mood.get('wronged', 10))} | "
                f"傲娇:{int(mood.get('tsundere', 30))} | 摸鱼:{int(mood.get('lazy', 40))} | "
                f"感动:{int(mood.get('touched', 20))} | 害羞:{int(mood.get('shy', 15))} | 警惕:{int(mood.get('alert', 10))}"
            )
        except Exception:
            pass

        # 随机抽样 5 条台词语料作为强力语气锚点（与聊天主引擎对齐）
        sample_lines_block = ""
        try:
            lines = await self.db.get_lines(cid)
            if lines:
                picks = random.sample(lines, min(5, len(lines)))
                formatted = [
                    f"- 「{str(l.get('content', l.get('line_text', ''))).strip()}」"
                    for l in picks
                    if str(l.get("content", l.get("line_text", ""))).strip()
                ]
                if formatted:
                    sample_lines_block = (
                        "\n【你的原声台词样本（写见闻总结、观后感、评论时，必须严格模仿这种语气、断句与用词质感）】\n"
                        + "\n".join(formatted)
                    )
        except Exception:
            pass

        use_master = (is_master or include_master_bond) and bool(char.get("enable_master_persona", 1))
        master_bio = (char.get("master_persona_system") or "").strip()

        if use_master:
            m_self = char.get("master_self_names") or char.get("self_names") or ["我"]
            m_user = char.get("master_user_names") or ["你"]
            m_sliders = char.get("master_sliders") or char.get("sliders") or {}
            self_name = m_self[0] if isinstance(m_self, list) and m_self else str(m_self)
            raw_names = m_user if isinstance(m_user, list) else [str(m_user)]

            if for_bili_public:
                custom_calls = self._parse_safe_callnames(bili_callname)
                if custom_calls:
                    safe_names = custom_calls
                else:
                    safe_names = [
                        n for n in raw_names
                        if n and not any(bw in str(n) for bw in BILI_AVALON_BLOCKED_WORDS)
                    ]
                    if not safe_names:
                        safe_names = ["大忙人", "某人", "笨蛋管理员"]
                primary_user_name = random.choice(safe_names)
                user_names_str = "、".join(safe_names)
                callname_rule = (
                    f"- 【B站评论区安全称呼】：在 B 站公开评论区里请从以下称呼中自然轮换使用：{user_names_str}（本次建议优先用「{primary_user_name}」或偶尔省略称呼），"
                    f"不要每条都死板放在开头重复同一句式；**严禁在 B 站评论区出现「呆货、蠢货、笨货、傻货、沙雕、滚、装死」等易触发阿瓦隆吞评的字眼**。\n"
                )
            else:
                primary_user_name = raw_names[0] if raw_names else "你"
                user_names_str = "、".join(raw_names)
                callname_rule = (
                    f"- 【称呼偏好】：你对对方的专属称呼是「{primary_user_name}」（可用：{user_names_str}）。\n"
                )

            tsun = m_sliders.get("tsundere", 25)
            lively = m_sliders.get("lively", 85)
            sharp = m_sliders.get("sharp", 10)
            life = m_sliders.get("life", 90)
            slider_line = f"傲娇度 {tsun}% · 活泼度 {lively}% · 毒舌度 {sharp}% · 生活依恋感 {life}%"
            bond_block = (
                (f"【面对绑定大号（核心羁绊对象）的专属设定】\n{master_bio}\n" if master_bio else "")
                + f"- 第一人称自称：{self_name}\n"
                + callname_rule
                + f"- 性格倾斜：{slider_line}"
            )
        else:
            self_names = char.get("self_names") or ["我"]
            sliders = char.get("sliders") or {}
            self_name = self_names[0] if isinstance(self_names, list) and self_names else "我"
            tsun = sliders.get("tsundere", 50)
            lively = sliders.get("lively", 60)
            sharp = sliders.get("sharp", 40)
            life = sliders.get("life", 80)
            slider_line = f"傲娇度 {tsun}% · 活泼度 {lively}% · 毒舌度 {sharp}% · 生活烟火气 {life}%"
            bond_block = (
                f"- 第一人称自称：{self_name}\n"
                f"- 性格倾向：{slider_line}"
            )

        return (
            f"你是「{name}」" + (f"（核心特质：{desc}）" if desc else "") + "。\n"
            f"以下人设与语言规范拥有最高优先级，**无论写见闻总结、观后感还是发评论，都必须 100% 严格遵守，绝不允许出戏或退化成路人/AI 总结腔**：\n\n"
            f"{bio}\n\n"
            f"{bond_block}\n"
            + (f"- 习惯口头禅：{catchphrases}\n" if catchphrases else "")
            + (f"- 当前七维情绪：[{mood_hint}]\n" if mood_hint else "")
            + sample_lines_block
            + f"\n\n【防 OOC 绝对铁律】\n"
            f"1. **见闻总结（persona_summary）、观后感（reaction）、评论（comment_text）三者全部必须用角色本人的第一人称口吻说出**，绝不可在“见闻总结”里切回第三人称客观播报腔（严禁“该视频讲了”“标题是在问”“总结来说”等旁白腔）。\n"
            f"2. 严格遵守人设中的所有禁用词、句式偏好、年龄感与动作括号禁令；同时严禁 AI 助理腔（{forbidden_str}）。\n"
            f"3. 严禁为了迎合 B 站而强行使用与你人设不符的网络烂梗或老气横秋的说教语气。"
        )

    async def _is_quota_exceeded(self, char_id: int, cfg: Dict[str, Any]) -> Tuple[bool, Dict[str, Any]]:
        limit = int(cfg.get("daily_token_limit") or 0)
        usage = await self.db.get_bilibili_daily_usage(char_id)
        if limit <= 0:
            return False, usage
        exceeded = bool(usage.get("quota_exhausted")) or int(usage.get("total_tokens") or 0) >= limit
        return exceeded, usage

    def _handle_bili_exception(self, char_id: int, exc: Exception):
        cid = int(char_id)
        if isinstance(exc, BilibiliAuthError):
            self._auth_invalid[cid] = True
            self._last_error[cid] = f"登录凭证失效：{exc.message}"
        elif isinstance(exc, BilibiliRiskError):
            # 触发风控冷却 2 小时
            self._risk_backoff_until[cid] = time.time() + 7200
            self._last_error[cid] = f"触发 B 站风控，已熔断冷却 2 小时：{exc.message}"
        else:
            self._last_error[cid] = str(exc)

    async def _can_post_active_comment(self, char_id: int, cfg: Dict[str, Any]) -> Tuple[bool, str]:
        daily_limit = int(cfg.get("daily_comment_limit") or 5)
        if daily_limit <= 0:
            return False, "每日主动评论上限为 0"
        today_count = await self.db.count_today_bilibili_comments(char_id)
        if today_count >= daily_limit:
            return False, f"今日主动评论已达上限 ({today_count}/{daily_limit})"

        cooldown_min = int(cfg.get("comment_cooldown_minutes") or 45)
        last_ts = await self.db.get_last_bilibili_comment_time(char_id)
        if last_ts:
            try:
                last_dt = datetime.fromisoformat(last_ts.replace("Z", "+00:00"))
                if last_dt.tzinfo is None:
                    last_dt = last_dt.replace(tzinfo=timezone.utc)
                elapsed = (datetime.now(timezone.utc) - last_dt).total_seconds()
                if elapsed < cooldown_min * 60:
                    return False, f"评论冷却中（还剩 {int((cooldown_min * 60 - elapsed) / 60) + 1} 分钟）"
            except Exception:
                pass
        return True, ""

    # ------------------------------------------------------------------
    # 闭环 D：每日 Token 耗尽 → 停刷 + 拟人化认知与 QQ 主动骚扰主人
    # ------------------------------------------------------------------
    async def _handle_quota_exhausted(self, char: Dict[str, Any], cfg: Dict[str, Any]):
        cid = int(char["id"])
        usage = await self.db.mark_bilibili_quota_exhausted(cid)
        logger.info(
            f"[BilibiliSurfer] 角色「{char.get('name')}」今日刷站额度耗尽 "
            f"({usage.get('total_tokens')}/{cfg.get('daily_token_limit')})，停止今日自主刷视频"
        )

        # 轻微情绪反应（委屈/傲娇，走 video 档限幅）
        await self.state_machine.apply_external_mood_delta(
            cid, {"wronged": 3, "tsundere": 2}, source_tier="video"
        )

        # 检查是否需要发送每日一次的 QQ 主动骚扰消息
        if not bool(cfg.get("notify_qq_on_quota_exhausted", 1)):
            return
        if int(usage.get("exhausted_notified") or 0) == 1:
            return

        # 深夜作息防打扰
        if bool(cfg.get("respect_sleep", 1)):
            circ = self.state_machine.check_circadian_rhythm(char)
            if circ.get("is_sleeping"):
                return

        master_qq = config.master_qq
        if not master_qq:
            return

        persona_reason = get_quota_persona_hint(cfg)
        bili_callname = (cfg.get("bili_master_callname") or "").strip()
        sys_prompt = await self._build_persona_prompt(
            char, is_master=True, for_bili_public=True, bili_callname=bili_callname
        )
        user_prompt = (
            f"【当前发生的小插曲】\n{persona_reason}。\n"
            "你现在心里有点痒痒的/委屈/不甘心，决定主动给主人发一条 QQ 私聊消息骚扰一下、撒娇抱怨或讨要手机/求通融。\n"
            "【绝对禁令】严禁提及“Token”“额度”“API”“余额”“模型”“限额”等任何技术或出戏词汇！必须完全按上述生活化情景自然表达。\n"
            "只输出 1~2 句简短自然的 QQ 聊天消息（不超过 45 字），不要加引号或任何解释。"
        )
        try:
            msg_text = await llm_client.chat(
                prompt=user_prompt,
                system_prompt=sys_prompt,
                temperature=0.85,
                max_tokens=int(cfg.get("llm_max_tokens", 2000)),
                character=char,
            )
            msg_text = re.sub(r"<think>.*?</think>", "", str(msg_text or ""), flags=re.DOTALL).strip().strip('"“”')
            if msg_text:
                from onebot.client import onebot_client

                if onebot_client.connected:
                    await onebot_client.send_private_msg(int(master_qq), msg_text)
                    await self.db.mark_bilibili_quota_exhausted(cid, notified=True)
                    logger.info(f"[BilibiliSurfer] 已向主人 QQ({master_qq}) 发送拟人化停刷骚扰: {msg_text}")
                else:
                    logger.info(f"[BilibiliSurfer] NapCat 未连接，暂不发送 QQ 骚扰消息（内容: {msg_text}）")
        except Exception as exc:
            logger.warning(f"[BilibiliSurfer] 生成/发送停刷 QQ 骚扰消息失败: {exc}")

    # ------------------------------------------------------------------
    # 闭环 A：自主刷站 → 仅对感兴趣内容评论并 @绑定的B站大号
    # ------------------------------------------------------------------
    async def run_surf_once(self, char_id: int, manual: bool = False) -> Dict[str, Any]:
        cid = int(char_id)
        lock = self._get_lock(cid)
        if lock.locked():
            return {"ok": False, "message": "该角色正在执行刷站或查消息任务，请稍候"}

        async with lock:
            char = await self.db.get_character_by_id(cid)
            if not char:
                return {"ok": False, "message": "角色不存在"}

            cfg = await self.db.get_bilibili_config(cid, include_secret=True)
            if not manual and bool(cfg.get("respect_sleep", 1)):
                circ = self.state_machine.check_circadian_rhythm(char)
                if circ.get("is_sleeping"):
                    return {"ok": True, "skipped": True, "message": "角色处于深夜睡眠时段，跳过刷站"}

            exceeded, usage = await self._is_quota_exceeded(cid, cfg)
            if exceeded:
                await self._handle_quota_exhausted(char, cfg)
                return {
                    "ok": False,
                    "quota_exhausted": True,
                    "message": "今日刷视频 Token 限额已用尽，今日已停刷（可在面板调高限额或点击归还手机）",
                    "usage": usage,
                }

            cookies = self.client.build_cookies(
                cfg.get("cookie_sessdata", ""),
                cfg.get("cookie_bili_jct", ""),
                cfg.get("bot_uid", ""),
            )

            # 1. 拉取候选视频池（各来源独立容错，单个接口 -404 不会拖垮整体）
            candidates: List[Dict[str, Any]] = []
            source_errors: List[str] = []
            sources = cfg.get("sources") or ["popular"]

            async def _safe_fetch(label: str, coro):
                try:
                    res_list = await coro
                    candidates.extend(res_list)
                except (BilibiliAuthError, BilibiliRiskError):
                    raise
                except Exception as exc:
                    logger.warning(f"[BilibiliSurfer] 来源[{label}]抓取失败（已自动跳过）: {exc}")
                    source_errors.append(f"{label}: {exc}")

            try:
                if "latest" in sources:
                    tids = [int(t) for t in (cfg.get("preferred_tids") or []) if int(t) > 0]
                    chosen_tid = random.choice(tids) if tids else random.choice([1, 4, 36, 160, 188, 211, 217])
                    await _safe_fetch(
                        f"最新视频(rid={chosen_tid})",
                        self.client.fetch_latest_videos(tid=chosen_tid, limit=15, cookies=cookies),
                    )
                    if cfg.get("interest_keywords"):
                        kw = random.choice(cfg["interest_keywords"])
                        await _safe_fetch(
                            f"最新搜索({kw})",
                            self.client.search_videos(keyword=kw, limit=10, cookies=cookies, order="pubdate"),
                        )
                if "popular" in sources:
                    await _safe_fetch("综合热门", self.client.fetch_popular(limit=12, cookies=cookies))
                if "ranking" in sources:
                    tids = cfg.get("preferred_tids") or [0]
                    chosen_tid = int(random.choice(tids))
                    await _safe_fetch(
                        f"分区排行(rid={chosen_tid})",
                        self.client.fetch_ranking(tid=chosen_tid, limit=10, cookies=cookies),
                    )
                if "search" in sources and cfg.get("interest_keywords"):
                    kw = random.choice(cfg["interest_keywords"])
                    await _safe_fetch(
                        f"关键词搜索({kw})",
                        self.client.search_videos(keyword=kw, limit=8, cookies=cookies),
                    )
                if "up" in sources and cfg.get("follow_uids"):
                    up_uid = random.choice(cfg["follow_uids"])
                    await _safe_fetch(
                        f"关注UP({up_uid})",
                        self.client.fetch_up_videos(uid=up_uid, limit=6, cookies=cookies),
                    )
            except Exception as exc:
                self._handle_bili_exception(cid, exc)
                return {"ok": False, "message": f"抓取 B 站视频失败：{exc}"}

            if not candidates and source_errors:
                err_msg = "；".join(source_errors[:2])
                self._last_error[cid] = err_msg
                return {"ok": False, "message": f"抓取 B 站视频失败：{err_msg}"}

            # 2. 按 bvid 去重 + 发布天数限制预过滤 + 7 天内已刷去重
            unique_map: Dict[str, Dict[str, Any]] = {}
            for v in candidates:
                bv = v.get("bvid")
                if bv and bv not in unique_map:
                    unique_map[bv] = v

            max_age_days = int(cfg.get("max_video_age_days") or 0)
            now_ts = time.time()
            skipped_by_age = 0
            skipped_by_tag = 0

            fresh: List[Dict[str, Any]] = []
            for bv, v in unique_map.items():
                pubdate = int(v.get("pubdate") or 0)
                if max_age_days > 0 and pubdate > 0 and (now_ts - pubdate) > max_age_days * 86400:
                    skipped_by_age += 1
                    continue
                if not await self.db.has_seen_bilibili_bvid(cid, bv, within_days=7):
                    fresh.append(v)

            if not fresh:
                return {
                    "ok": True,
                    "browsed": 0,
                    "skipped_by_age": skipped_by_age,
                    "skipped_by_tag": 0,
                    "message": f"暂无符合发布时间要求的新视频（已过滤 {skipped_by_age} 个超期旧视频）",
                }

            # 最新源优先按发布时间倒序微扰，其余源随机打乱
            if "latest" in sources and len(sources) == 1:
                fresh.sort(key=lambda x: int(x.get("pubdate") or 0), reverse=True)
            else:
                random.shuffle(fresh)

            max_videos = max(1, min(10, int(cfg.get("max_videos_per_run") or 3)))
            interest_list = [str(k).strip().lower() for k in (cfg.get("interest_keywords") or []) if str(k).strip()]
            strict_tag_filter = bool(cfg.get("strict_tag_filter", 1)) and len(interest_list) > 0

            def _matches_interest(tags: List[str], title_s: str, tname_s: str) -> List[str]:
                haystack_items = [t.lower() for t in tags] + [tname_s.lower(), title_s.lower()]
                matched: List[str] = []
                for kw in interest_list:
                    if any(kw in h for h in haystack_items if h):
                        matched.append(kw)
                return matched

            browsed_results: List[Dict[str, Any]] = []
            # 主动刷站并 @ 绑定大号时，同时携带核心羁绊设定并启用 B 站公开区安全称呼过滤
            master_name = (cfg.get("master_bili_name") or "").strip()
            bili_callname = (cfg.get("bili_master_callname") or "").strip()
            sys_prompt = await self._build_persona_prompt(
                char,
                is_master=False,
                include_master_bond=bool(master_name),
                for_bili_public=True,
                bili_callname=bili_callname,
            )
            interest_kws = ", ".join(cfg.get("interest_keywords") or []) or "随缘看有趣的"
            min_score = int(cfg.get("comment_min_score") or 8)
            dry_run = bool(cfg.get("dry_run", 1))
            at_master = bool(cfg.get("at_master_on_comment", 1))

            # 最多预检 max_videos * 5 个候选，凑够 max_videos 个命中标签且未超期的视频后停止
            max_inspect = min(len(fresh), max_videos * 5)
            for idx, item in enumerate(fresh[:max_inspect]):
                if len(browsed_results) >= max_videos:
                    break

                # 逐条校验 Token 余量
                exceeded, _ = await self._is_quota_exceeded(cid, cfg)
                if exceeded:
                    await self._handle_quota_exhausted(char, cfg)
                    break

                # 零 Token 标签预过滤：刷视频前先查标签，未命中感兴趣标签直接跳过不消耗任何 Token
                video_tags: List[str] = list(item.get("tags") or [])
                if strict_tag_filter:
                    matched_kws = _matches_interest(video_tags, item.get("title") or "", item.get("tname") or "")
                    if not matched_kws:
                        if idx > 0:
                            await asyncio.sleep(random.uniform(0.3, 0.7))
                        video_tags = await self.client.fetch_video_tags(
                            bvid=item["bvid"], aid=int(item.get("aid") or 0), cookies=cookies
                        )
                        matched_kws = _matches_interest(video_tags, item.get("title") or "", item.get("tname") or "")
                    if not matched_kws:
                        skipped_by_tag += 1
                        continue
                else:
                    matched_kws = []

                if len(browsed_results) > 0:
                    await asyncio.sleep(random.uniform(1.2, 2.2))

                try:
                    detail = await self.client.fetch_video_detail(bvid=item["bvid"], cookies=cookies) or item
                    # 详情里再兜底校验一次发布日期（防止列表接口未带 pubdate）
                    detail_pub = int(detail.get("pubdate") or item.get("pubdate") or 0)
                    if max_age_days > 0 and detail_pub > 0 and (now_ts - detail_pub) > max_age_days * 86400:
                        skipped_by_age += 1
                        continue
                    aid = int(detail.get("aid") or item.get("aid") or 0)
                    top_comments = await self.client.fetch_top_comments(aid, limit=3, cookies=cookies) if aid else []
                except Exception as exc:
                    self._handle_bili_exception(cid, exc)
                    break

                comments_snippet = "\n".join(
                    f"- {c['uname']}: {c['message']}" for c in top_comments
                ) or "（暂无热评）"
                tags_line = "、".join(video_tags[:8]) if video_tags else "无"

                eval_prompt = (
                    f"你正在刷 B 站，刷到了一个视频：\n"
                    f"- 标题：{detail.get('title')}\n"
                    f"- UP主：{detail.get('author')} | 分区：{detail.get('tname')}\n"
                    f"- 视频标签：{tags_line}\n"
                    f"- 简介：{detail.get('desc') or '无'}\n"
                    f"- 热门评论参考：\n{comments_snippet}\n\n"
                    f"你的个人兴趣偏好：{interest_kws}\n"
                    f"请 100% 沉浸在你的角色人格中（严格遵守系统提示里的全部语言规范、年龄感、句式偏好与禁用词），仅输出合法 JSON（不要输出多余解释）：\n"
                    f"{{\n"
                    f'  "interest_score": 1到10的整数（只有真的非常感兴趣、想喊绑定大号一起看的才打 {min_score} 分及以上）,\n'
                    f'  "persona_summary": "必须用你本人的第一人称说话口吻，一句话复述这视频讲了啥以及你在意的地方（20~55字，严禁客观第三人称摘要腔）",\n'
                    f'  "reaction": "你看完后脱口而出的第一人称纯台词观后感（20~55字，严禁动作括号、严禁旁白、严禁老气说教）",\n'
                    f'  "comment_text": "如果你打分>={min_score}，写一条你准备在B站评论区喊绑定大号一起看的纯台词短评（15~55字，句式多样自然，不要句句都以相同称呼开头，避开滚/装死/沙雕/夜袭等易被B站阿瓦隆吞评的字眼，不要自己加@，系统会自动加@）；若打分<{min_score}留空",\n'
                    f'  "mood_delta": {{"happy": 0, "wronged": 0, "tsundere": 0, "lazy": 0, "touched": 0, "shy": 0, "alert": 0}}（只填-3到+3的微小整数波动）\n'
                    f"}}"
                )

                raw_reply, token_u = await llm_client.chat_with_usage(
                    prompt=eval_prompt,
                    system_prompt=sys_prompt,
                    temperature=0.8,
                    max_tokens=int(cfg.get("llm_max_tokens", 2000)),
                    character=char,
                )
                usage = await self.db.add_bilibili_token_usage(
                    cid,
                    prompt_tokens=token_u.get("prompt_tokens", 0),
                    completion_tokens=token_u.get("completion_tokens", 0),
                    total_tokens=token_u.get("total_tokens", 0),
                    videos_inc=1,
                )

                parsed = self._extract_json_obj(raw_reply)
                if not parsed:
                    logger.warning(f"[BilibiliSurfer] 视频 {detail.get('bvid')} 模型未返回合法 JSON，已跳过入库避免写入残缺文本: {raw_reply[:120]}")
                    continue
                score = max(1, min(10, int(parsed.get("interest_score") or 5)))
                persona_summary = str(parsed.get("persona_summary") or "").strip()
                reaction = str(parsed.get("reaction") or persona_summary).strip()
                if not reaction:
                    logger.warning(f"[BilibiliSurfer] 视频 {detail.get('bvid')} 解析出空观后感，已跳过入库")
                    continue
                comment_text = str(parsed.get("comment_text") or "").strip()
                raw_mood = parsed.get("mood_delta") if isinstance(parsed.get("mood_delta"), dict) else {}

                # 视频对情绪产生微幅受控影响
                applied_mood = await self.state_machine.apply_external_mood_delta(
                    cid, raw_mood, source_tier="video"
                )

                comment_status = "skipped"
                comment_rpid = ""

                if score >= min_score and aid > 0:
                    master_uid_str = str(cfg.get("master_bili_uid") or "").strip()
                    if not (master_name and master_uid_str.isdigit()):
                        comment_status = "skipped"
                        logger.info(f"[BilibiliSurfer] 角色 {cid} 未绑定主人 B 站大号（UID/昵称），按规则不发无 @ 评论")
                    else:
                        can_comment, reason = await self._can_post_active_comment(cid, cfg)
                        if can_comment:
                            final_comment = (comment_text or reaction).strip()
                            # 发往 B 站公开评论区前净化阿瓦隆高危辱骂词（不影响 QQ）
                            final_comment = self._sanitize_bili_public_text(
                                final_comment, safe_callnames=self._parse_safe_callnames(bili_callname)
                            )
                            # 所有评论的视频一律强制以标准 "@昵称 "（带半角空格）开头并传入 at_name_to_mid
                            final_comment = re.sub(
                                rf"@{re.escape(master_name)}[\s，,、:：]*", "", final_comment
                            ).strip()
                            final_comment = f"@{master_name} {final_comment}"
                            comment_text = final_comment[:200]

                            if dry_run:
                                comment_status = "dry_run"
                            elif not cfg.get("has_cookie"):
                                comment_status = "failed"
                                self._last_error[cid] = "未登录 B 站小号，无法真实发表评论"
                            else:
                                try:
                                    await asyncio.sleep(random.uniform(2.5, 4.5))
                                    at_map = {master_name: int(master_uid_str)}
                                    post_res = await self.client.post_comment(
                                        aid,
                                        comment_text,
                                        cookies,
                                        at_name_to_mid=at_map,
                                        bvid=str(detail.get("bvid") or item.get("bvid") or ""),
                                    )
                                    comment_rpid = post_res.get("rpid", "")
                                    comment_status = "posted"
                                    self._auth_invalid[cid] = False
                                    # 可选同步发 QQ 告知主人（独立容错，不影响已发表成功的 B 站评论状态）
                                    if bool(cfg.get("qq_sync_share_enabled", 0)) and config.master_qq:
                                        try:
                                            from onebot.client import onebot_client

                                            if onebot_client.connected:
                                                qq_note = f"{reaction}\n《{detail.get('title')}》\n{detail.get('url')}"
                                                await onebot_client.send_private_msg(int(config.master_qq), qq_note)
                                        except Exception as qq_exc:
                                            logger.warning(f"[BilibiliSurfer] QQ 同步通知主人失败（B站评论已发）: {qq_exc}")
                                except Exception as exc:
                                    comment_status = "failed"
                                    self._handle_bili_exception(cid, exc)
                        else:
                            comment_status = "cooldown" if "冷却" in reason else "limit_reached"
                            logger.info(f"[BilibiliSurfer] 角色 {cid} 跳过发表评论：{reason}")

                await self.db.add_bilibili_log(
                    cid,
                    {
                        "source_type": "surf",
                        "bvid": detail.get("bvid") or item["bvid"],
                        "aid": aid,
                        "title": detail.get("title") or item.get("title") or "",
                        "author": detail.get("author") or item.get("author") or "",
                        "tname": detail.get("tname") or item.get("tname") or "",
                        "url": detail.get("url") or item.get("url") or "",
                        "summary": (persona_summary or reaction or detail.get("desc") or "")[:180],
                        "interest_score": score,
                        "reaction": reaction,
                        "comment_text": comment_text if comment_status in ("posted", "dry_run") else "",
                        "comment_rpid": comment_rpid,
                        "comment_status": comment_status,
                        "mood_delta": applied_mood,
                    },
                )
                # 高分感兴趣视频沉淀为轻度双擎记忆切片（半衰期自然衰减，既不会淹没核心记忆，又能被跨天检索与在记忆面板查看）
                if score >= min_score and config.master_qq:
                    try:
                        mem_ev = f"在B站刷到了视频《{detail.get('title') or item.get('title')}》：{persona_summary or reaction}"
                        await self.memory_engine.store_new_memory(
                            character_id=cid,
                            user_id=str(config.master_qq),
                            event=mem_ev[:180],
                            subjective_feeling=reaction[:120],
                            importance=0.85,
                            is_permanent=False,
                        )
                    except Exception as mem_exc:
                        logger.debug(f"[BilibiliSurfer] 高分视频沉淀记忆跳过: {mem_exc}")
                browsed_results.append({
                    "bvid": detail.get("bvid"),
                    "title": detail.get("title"),
                    "score": score,
                    "comment_status": comment_status,
                    "reaction": reaction,
                })

                # 每次调用后立即检查是否刚刚触发当日 Token 限额
                limit = int(cfg.get("daily_token_limit") or 0)
                if limit > 0 and int(usage.get("total_tokens") or 0) >= limit:
                    await self._handle_quota_exhausted(char, cfg)
                    break

            final_usage = await self.db.get_bilibili_daily_usage(cid)
            skip_hints: List[str] = []
            if skipped_by_age > 0:
                skip_hints.append(f"跳过 {skipped_by_age} 个超期旧视频")
            if skipped_by_tag > 0:
                skip_hints.append(f"标签不符零 Token 跳过 {skipped_by_tag} 个")
            extra_msg = f"（{'，'.join(skip_hints)}）" if skip_hints else ""
            return {
                "ok": True,
                "browsed": len(browsed_results),
                "skipped_by_age": skipped_by_age,
                "skipped_by_tag": skipped_by_tag,
                "results": browsed_results,
                "usage": final_usage,
                "message": f"本次精读了 {len(browsed_results)} 个视频{extra_msg}",
            }

    # ------------------------------------------------------------------
    # 闭环 B & C：轮询「回复我的」与「@我的」（浏览主人@的视频并回复主人）
    # ------------------------------------------------------------------
    async def run_poll_once(self, char_id: int, manual: bool = False) -> Dict[str, Any]:
        cid = int(char_id)
        lock = self._get_lock(cid)
        if lock.locked():
            return {"ok": False, "message": "该角色正在执行任务，请稍候"}

        async with lock:
            char = await self.db.get_character_by_id(cid)
            if not char:
                return {"ok": False, "message": "角色不存在"}

            cfg = await self.db.get_bilibili_config(cid, include_secret=True)
            if not cfg.get("has_cookie"):
                return {"ok": False, "message": "未登录 B 站小号，无法轮询评论与 @ 消息"}

            if not manual and bool(cfg.get("respect_sleep", 1)):
                circ = self.state_machine.check_circadian_rhythm(char)
                if circ.get("is_sleeping"):
                    return {"ok": True, "skipped": True, "message": "角色处于睡眠时段，跳过消息轮询"}

            cookies = self.client.build_cookies(
                cfg.get("cookie_sessdata", ""),
                cfg.get("cookie_bili_jct", ""),
                cfg.get("bot_uid", ""),
            )
            bot_uid = str(cfg.get("bot_uid") or "").strip()
            master_uid = str(cfg.get("master_bili_uid") or "").strip()
            dry_run = bool(cfg.get("dry_run", 1))
            now_ts = time.time()

            handled_at = 0
            handled_reply = 0

            # 1. 闭环 C：处理主人 @ 我的视频
            if bool(cfg.get("reply_master_at_enabled", 1)) and master_uid:
                try:
                    at_items = await self.client.fetch_at_messages(cookies, limit=8)
                except Exception as exc:
                    self._handle_bili_exception(cid, exc)
                    return {"ok": False, "message": f"拉取「@我的」失败：{exc}"}

                for item in at_items:
                    msg_id = f"at_{item.get('msg_id')}"
                    if not item.get("msg_id") or await self.db.has_bilibili_interaction_msg(cid, msg_id):
                        continue
                    sender_uid = str(item.get("sender_uid") or "").strip()
                    # 只响应绑定的主人大号 @
                    if sender_uid != master_uid:
                        continue
                    # 忽略超过 48 小时的陈旧消息
                    at_time = int(item.get("at_time") or 0)
                    if at_time > 0 and (now_ts - at_time) > 48 * 3600:
                        continue

                    ok = await self._process_master_at(char, cfg, item, msg_id, cookies, dry_run)
                    if ok:
                        handled_at += 1

            # 2. 闭环 B：处理「回复我的」（包含主人回复与路人回复）
            try:
                reply_items = await self.client.fetch_reply_messages(cookies, limit=10)
            except Exception as exc:
                self._handle_bili_exception(cid, exc)
                return {"ok": False, "message": f"拉取「回复我的」失败：{exc}"}

            for item in reply_items:
                msg_id = f"reply_{item.get('msg_id')}"
                if not item.get("msg_id") or await self.db.has_bilibili_interaction_msg(cid, msg_id):
                    continue
                sender_uid = str(item.get("sender_uid") or "").strip()
                if bot_uid and sender_uid == bot_uid:
                    continue
                reply_time = int(item.get("reply_time") or 0)
                if reply_time > 0 and (now_ts - reply_time) > 48 * 3600:
                    continue

                is_master = bool(master_uid and sender_uid == master_uid)
                if not is_master:
                    if not bool(cfg.get("reply_others_enabled", 1)):
                        continue
                    # 今日 Token 已耗尽时停止消耗额度回复路人
                    exceeded, _ = await self._is_quota_exceeded(cid, cfg)
                    if exceeded:
                        continue
                    today_stranger = await self.db.count_today_stranger_replies(cid)
                    if today_stranger >= int(cfg.get("daily_reply_limit") or 15):
                        continue
                    turns = await self.db.count_thread_user_replies(cid, int(item.get("aid") or 0), sender_uid)
                    if turns >= int(cfg.get("max_thread_turns_per_user") or 2):
                        continue

                ok = await self._process_comment_reply(char, cfg, item, msg_id, is_master, cookies, dry_run)
                if ok:
                    handled_reply += 1

            return {
                "ok": True,
                "handled_at": handled_at,
                "handled_reply": handled_reply,
                "message": f"处理了 {handled_at} 条主人 @ 视频，{handled_reply} 条评论回复",
            }

    async def _process_master_at(
        self,
        char: Dict[str, Any],
        cfg: Dict[str, Any],
        item: Dict[str, Any],
        msg_id: str,
        cookies: Dict[str, str],
        dry_run: bool,
    ) -> bool:
        cid = int(char["id"])
        aid = int(item.get("aid") or 0)
        detail = None
        try:
            detail = await self.client.fetch_video_detail(aid=aid, cookies=cookies)
            top_comments = await self.client.fetch_top_comments(aid, limit=5, cookies=cookies)
        except Exception as exc:
            logger.warning(f"[BilibiliSurfer] 浏览主人@的视频 aid={aid} 详情失败: {exc}")
            top_comments = []

        title = (detail or {}).get("title") or item.get("video_title") or f"av{aid}"
        bvid = (detail or {}).get("bvid") or ""
        author = (detail or {}).get("author") or ""
        desc = (detail or {}).get("desc") or ""
        url = (detail or {}).get("url") or item.get("uri") or f"https://www.bilibili.com/video/av{aid}"
        comments_snippet = "\n".join(
            f"- {c['uname']}: {c['message']}" for c in top_comments
        ) or "（暂无热评）"

        bili_callname = (cfg.get("bili_master_callname") or "").strip()
        sys_prompt = await self._build_persona_prompt(
            char, is_master=True, for_bili_public=True, bili_callname=bili_callname
        )
        prompt = (
            f"你最亲近的核心羁绊对象（绑定大号）在 B 站一个视频的评论区里 @ 你过来看！\n"
            f"- 视频标题：{title}\n"
            f"- UP主：{author}\n"
            f"- 视频简介：{desc or '无'}\n"
            f"- 评论区热评：\n{comments_snippet}\n"
            f"- 对方 @ 你时说的话：{item.get('incoming_content') or '（@你来看这个视频）'}\n\n"
            f"请认真看完后，100% 严格按照你人设中对核心羁绊对象的专属称谓规范与性格口吻（绝不可违反人设中的称谓禁令，也不要出现容易被 B 站敏感词秒删的暴力/绑架字眼）回复对方的评论，并严格输出 JSON：\n"
            f"{{\n"
            f'  "reply_text": "直接发在B站评论区回复对方的纯台词短评（20~65字，自然亲近、有针对性地聊视频内容，严禁动作括号与违规称谓）",\n'
            f'  "persona_summary": "用你本人的第一人称口吻，一句话记下对方@你看这个视频的见闻要点（20~55字，不要AI摘要腔）",\n'
            f'  "reaction": "你心里的简短第一人称观后感（20~45字，带性格色彩）",\n'
            f'  "mood_delta": {{"happy": 0, "wronged": 0, "tsundere": 0, "lazy": 0, "touched": 0, "shy": 0, "alert": 0}}（核心羁绊对象的互动影响较大，可填 -12 到 +12）,\n'
            f'  "favorability_delta": -1.0到2.0之间的小数,\n'
            f'  "memory_summary": "用符合你性格的一句话记下这次对方@你看视频的回忆"\n'
            f"}}"
        )

        raw_reply, token_u = await llm_client.chat_with_usage(
            prompt=prompt,
            system_prompt=sys_prompt,
            temperature=0.8,
            max_tokens=int(cfg.get("llm_max_tokens", 2000)),
            character=char,
        )
        await self.db.add_bilibili_token_usage(
            cid,
            prompt_tokens=token_u.get("prompt_tokens", 0),
            completion_tokens=token_u.get("completion_tokens", 0),
            total_tokens=token_u.get("total_tokens", 0),
            videos_inc=1,
        )

        parsed = self._extract_json_obj(raw_reply)
        reply_text = str(parsed.get("reply_text") or "").strip()
        if not reply_text:
            reply_text = re.sub(r"<think>.*?</think>", "", raw_reply, flags=re.DOTALL).strip()[:80]
        reply_text = self._sanitize_bili_public_text(
            reply_text, safe_callnames=self._parse_safe_callnames(bili_callname)
        )
        persona_summary = str(parsed.get("persona_summary") or "").strip()
        reaction = str(parsed.get("reaction") or reply_text).strip()
        raw_mood = parsed.get("mood_delta") if isinstance(parsed.get("mood_delta"), dict) else {}

        # 主人高权重情绪影响
        applied_mood = await self.state_machine.apply_external_mood_delta(
            cid, raw_mood, source_tier="master_comment"
        )
        memory_written = await self._apply_master_bond_impact(
            cid,
            fav_delta=parsed.get("favorability_delta", 0.5),
            memory_summary=str(parsed.get("memory_summary") or f"主人在B站@我看了视频《{title}》"),
            inner_thought=reaction,
        )

        status = "dry_run" if dry_run else "failed"
        reply_rpid = ""
        if not dry_run:
            try:
                await asyncio.sleep(random.uniform(2.0, 4.0))
                res = await self.client.post_comment(
                    aid=aid,
                    message=reply_text,
                    cookies=cookies,
                    root=int(item.get("root_rpid") or 0),
                    parent=int(item.get("parent_rpid") or 0),
                    bvid=bvid,
                )
                reply_rpid = res.get("rpid", "")
                status = "replied"
            except Exception as exc:
                self._handle_bili_exception(cid, exc)

        await self.db.add_bilibili_interaction(
            cid,
            {
                "msg_type": "at_me",
                "msg_id": msg_id,
                "bvid": bvid,
                "aid": aid,
                "video_title": title,
                "root_rpid": item.get("root_rpid") or "",
                "parent_rpid": item.get("parent_rpid") or "",
                "sender_uid": item.get("sender_uid") or "",
                "sender_name": item.get("sender_name") or cfg.get("master_bili_name") or "主人",
                "is_master": 1,
                "incoming_content": item.get("incoming_content") or "",
                "reply_content": reply_text,
                "reply_rpid": reply_rpid,
                "status": status,
                "mood_delta": applied_mood,
                "memory_written": 1 if memory_written else 0,
            },
        )
        await self.db.add_bilibili_log(
            cid,
            {
                "source_type": "master_at",
                "bvid": bvid,
                "aid": aid,
                "title": title,
                "author": author,
                "tname": (detail or {}).get("tname") or "",
                "url": url,
                "summary": (persona_summary or reaction or desc)[:180],
                "interest_score": 10,
                "reaction": reaction,
                "comment_text": reply_text,
                "comment_rpid": reply_rpid,
                "comment_status": "posted" if status == "replied" else status,
                "mood_delta": applied_mood,
            },
        )
        return True

    async def _process_comment_reply(
        self,
        char: Dict[str, Any],
        cfg: Dict[str, Any],
        item: Dict[str, Any],
        msg_id: str,
        is_master: bool,
        cookies: Dict[str, str],
        dry_run: bool,
    ) -> bool:
        cid = int(char["id"])
        aid = int(item.get("aid") or 0)
        title = item.get("video_title") or f"av{aid}"
        bili_callname = (cfg.get("bili_master_callname") or "").strip()
        sys_prompt = await self._build_persona_prompt(
            char, is_master=is_master, for_bili_public=True, bili_callname=bili_callname
        )

        who_desc = "你最亲近的核心羁绊对象（绑定大号）" if is_master else f"一位 B 站网友「{item.get('sender_name') or '路人'}」"
        mood_range = "-12 到 +12（对方的话对你情绪影响很大）" if is_master else "-4 到 +4（路人评论对你情绪只有轻微波动）"
        prompt = (
            f"在 B 站视频《{title}》的评论区里，{who_desc}回复了你的评论：\n"
            f"- 你原本的评论：{item.get('target_reply_content') or '（之前的评论）'}\n"
            f"- 对方回复你：{item.get('incoming_content') or ''}\n\n"
            f"请 100% 遵守你的人设称谓与语言规范（避免容易触发 B 站敏感词秒删的暴力/极端字眼）判断是否值得回复，并严格输出 JSON：\n"
            f"{{\n"
            f'  "should_reply": true 或 false（遇到明显广告/无意义引战可填 false；核心羁绊对象的回复必须填 true）,\n'
            f'  "reply_text": "回复对方的自然纯台词短评（15~60字，严禁违规称谓与动作括号）",\n'
            f'  "mood_delta": {{"happy": 0, "wronged": 0, "tsundere": 0, "lazy": 0, "touched": 0, "shy": 0, "alert": 0}}（填 {mood_range}）,\n'
            f'  "favorability_delta": 0.0（仅核心羁绊对象回复时可填 -1.0 到 2.0）,\n'
            f'  "memory_summary": "仅核心羁绊对象回复且有意义时用一句话总结，否则留空"\n'
            f"}}"
        )

        raw_reply, token_u = await llm_client.chat_with_usage(
            prompt=prompt,
            system_prompt=sys_prompt,
            temperature=0.8,
            max_tokens=int(cfg.get("llm_max_tokens", 2000)),
            character=char,
        )
        await self.db.add_bilibili_token_usage(
            cid,
            prompt_tokens=token_u.get("prompt_tokens", 0),
            completion_tokens=token_u.get("completion_tokens", 0),
            total_tokens=token_u.get("total_tokens", 0),
        )

        parsed = self._extract_json_obj(raw_reply)
        should_reply = True if is_master else bool(parsed.get("should_reply", True))
        reply_text = str(parsed.get("reply_text") or "").strip()
        if reply_text:
            reply_text = self._sanitize_bili_public_text(
                reply_text, safe_callnames=self._parse_safe_callnames(bili_callname)
            )
        raw_mood = parsed.get("mood_delta") if isinstance(parsed.get("mood_delta"), dict) else {}

        tier = "master_comment" if is_master else "stranger_comment"
        applied_mood = await self.state_machine.apply_external_mood_delta(
            cid, raw_mood, source_tier=tier
        )

        memory_written = False
        if is_master:
            summary = str(parsed.get("memory_summary") or "").strip()
            memory_written = await self._apply_master_bond_impact(
                cid,
                fav_delta=parsed.get("favorability_delta", 0.3),
                memory_summary=summary or f"主人在B站视频《{title}》评论区回复了我：{item.get('incoming_content', '')[:40]}",
                inner_thought=reply_text,
            )

        status = "ignored"
        reply_rpid = ""
        bvid = ""
        if should_reply and reply_text:
            if dry_run:
                status = "dry_run"
            else:
                try:
                    # 补查 bvid，确保浏览器打开标准 BV 锚点页 /video/BV.../#reply{parent}
                    try:
                        vdetail = await self.client.fetch_video_detail(aid=aid, cookies=cookies)
                        bvid = str((vdetail or {}).get("bvid") or "")
                    except Exception:
                        bvid = ""
                    await asyncio.sleep(random.uniform(2.0, 4.0))
                    res = await self.client.post_comment(
                        aid=aid,
                        message=reply_text,
                        cookies=cookies,
                        root=int(item.get("root_rpid") or 0),
                        parent=int(item.get("parent_rpid") or 0),
                        bvid=bvid,
                    )
                    reply_rpid = res.get("rpid", "")
                    status = "replied"
                except Exception as exc:
                    status = "failed"
                    self._handle_bili_exception(cid, exc)

        await self.db.add_bilibili_interaction(
            cid,
            {
                "msg_type": "reply_me",
                "msg_id": msg_id,
                "bvid": bvid,
                "aid": aid,
                "video_title": title,
                "root_rpid": item.get("root_rpid") or "",
                "parent_rpid": item.get("parent_rpid") or "",
                "sender_uid": item.get("sender_uid") or "",
                "sender_name": item.get("sender_name") or "",
                "is_master": 1 if is_master else 0,
                "incoming_content": item.get("incoming_content") or "",
                "reply_content": reply_text if should_reply else "",
                "reply_rpid": reply_rpid,
                "status": status,
                "mood_delta": applied_mood,
                "memory_written": 1 if memory_written else 0,
            },
        )
        return True

    async def _apply_master_bond_impact(
        self,
        char_id: int,
        fav_delta: Any,
        memory_summary: str,
        inner_thought: str,
    ) -> bool:
        """主人高权重影响：更新主人好感度并沉淀入双擎记忆库"""
        master_qq = config.master_qq
        if not master_qq:
            return False
        uid_str = str(master_qq)
        try:
            profile = await self.db.get_user_profile(char_id, uid_str)
            try:
                fd = max(-1.0, min(2.0, float(fav_delta or 0.0)))
            except Exception:
                fd = 0.0
            if fd != 0.0:
                new_fav = max(0.0, min(100.0, float(profile.get("favorability", 50.0)) + fd))
                await self.db.update_user_profile(
                    char_id=char_id,
                    user_id=uid_str,
                    favorability=round(new_fav, 1),
                    tags=profile.get("tags") or [],
                    permanent_facts=profile.get("permanent_facts") or [],
                )

            if memory_summary:
                await self.memory_engine.store_new_memory(
                    character_id=char_id,
                    user_id=uid_str,
                    event=memory_summary[:180],
                    subjective_feeling=inner_thought[:120],
                    importance=1.4,
                    is_permanent=False,
                )
                return True
        except Exception as exc:
            logger.debug(f"[BilibiliSurfer] 沉淀主人记忆跳过: {exc}")
        return False
