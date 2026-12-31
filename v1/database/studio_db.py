import json
import logging
import os
import random
import aiosqlite
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("chatbot.studio_db")

DEFAULT_DB_PATH = Path(__file__).resolve().parent.parent / "data" / "studio.db"

CREATE_TABLES_SQL = """
CREATE TABLE IF NOT EXISTS characters (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    avatar TEXT DEFAULT '',
    description TEXT DEFAULT '',
    self_names TEXT DEFAULT '["我"]',
    user_names TEXT DEFAULT '["你"]',
    persona_system TEXT DEFAULT '',
    sliders TEXT DEFAULT '{"tsundere":50,"lively":60,"sharp":40,"life":80}',
    max_sentence_len INTEGER DEFAULT 25,
    catchphrases TEXT DEFAULT '[]',
    forbidden_words TEXT DEFAULT '[]',
    mood_trigger_rules TEXT DEFAULT '[]',
    token_threshold_energetic INTEGER DEFAULT 2000,
    token_threshold_exhausted INTEGER DEFAULT 8000,
    sleep_start TEXT DEFAULT '23:30',
    sleep_end TEXT DEFAULT '07:30',
    fallback_lines TEXT DEFAULT '["本鱼今天泡泡冒多了，脑子有点短路……稍微等我两秒！"]',
    is_global_default INTEGER DEFAULT 0,
    master_persona_system TEXT DEFAULT '',
    master_self_names TEXT DEFAULT '["咱", "本鱼", "我"]',
    master_user_names TEXT DEFAULT '["主人", "笨蛋主人"]',
    master_sliders TEXT DEFAULT '{"tsundere":25,"lively":85,"sharp":10,"life":90}',
    enable_master_persona INTEGER DEFAULT 1,
    group_trigger_mode TEXT DEFAULT 'both',
    group_trigger_keywords TEXT DEFAULT '["#ai"]',
    max_memory_rounds INTEGER DEFAULT 100,
    reply_throttle_seconds REAL DEFAULT 1.0,
    group_quote_reply INTEGER DEFAULT 1,
    friend_buffer_seconds REAL DEFAULT 3.0,
    enable_multi_message INTEGER DEFAULT 1,
    split_max_chars INTEGER DEFAULT 40,
    max_split_messages INTEGER DEFAULT 3,
    split_delay_seconds REAL DEFAULT 0.8,
    llm_provider TEXT DEFAULT 'cloud',
    llm_api_url TEXT DEFAULT 'https://api.deepseek.com',
    llm_api_key TEXT DEFAULT '',
    llm_model TEXT DEFAULT 'deepseek-chat',
    llm_temperature REAL DEFAULT 0.7,
    llm_max_tokens INTEGER DEFAULT 2000,
    llm_is_multimodal INTEGER DEFAULT 0,
    fallback_enabled INTEGER DEFAULT 1,
    fallback_ollama_host TEXT DEFAULT 'http://localhost:11434',
    fallback_ollama_model TEXT DEFAULT 'deepseek-r1:8b',
    fallback_is_multimodal INTEGER DEFAULT 0,
    visual_description TEXT DEFAULT '',
    visual_images TEXT DEFAULT '[]',
    emoji_reference_image TEXT DEFAULT '',
    time_gap_threshold_minutes INTEGER DEFAULT 30,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS character_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    character_id INTEGER NOT NULL,
    category TEXT DEFAULT 'daily',
    content TEXT NOT NULL,
    weight REAL DEFAULT 1.0,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (character_id) REFERENCES characters(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS character_emojis (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    character_id INTEGER NOT NULL,
    file_path TEXT NOT NULL,
    mood_tag TEXT DEFAULT 'neutral',
    trigger_keywords TEXT DEFAULT '[]',
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (character_id) REFERENCES characters(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS session_bindings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL UNIQUE,
    session_type TEXT DEFAULT 'group',
    character_id INTEGER NOT NULL,
    is_enabled INTEGER DEFAULT 1,
    custom_nickname TEXT DEFAULT '',
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (character_id) REFERENCES characters(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS user_profiles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    character_id INTEGER NOT NULL,
    user_id TEXT NOT NULL,
    favorability REAL DEFAULT 50.0,
    tags TEXT DEFAULT '[]',
    permanent_facts TEXT DEFAULT '[]',
    interaction_count INTEGER DEFAULT 0,
    last_seen_at TEXT DEFAULT CURRENT_TIMESTAMP,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(character_id, user_id),
    FOREIGN KEY (character_id) REFERENCES characters(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS memory_episodes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    character_id INTEGER NOT NULL,
    user_id TEXT NOT NULL,
    summary TEXT NOT NULL,
    inner_thought TEXT DEFAULT '',
    importance REAL DEFAULT 1.0,
    half_life_days REAL DEFAULT 30.0,
    rebound_count INTEGER DEFAULT 0,
    is_permanent INTEGER DEFAULT 0,
    embedding TEXT DEFAULT NULL,
    keywords TEXT DEFAULT '',
    last_recalled_at TEXT DEFAULT CURRENT_TIMESTAMP,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (character_id) REFERENCES characters(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS character_moods (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    character_id INTEGER NOT NULL UNIQUE,
    happy REAL DEFAULT 50.0,
    wronged REAL DEFAULT 10.0,
    tsundere REAL DEFAULT 30.0,
    lazy REAL DEFAULT 40.0,
    touched REAL DEFAULT 20.0,
    shy REAL DEFAULT 15.0,
    alert REAL DEFAULT 10.0,
    step_limit REAL DEFAULT 20.0,
    deadband REAL DEFAULT 3.0,
    extreme_damping REAL DEFAULT 0.6,
    overnight_decay REAL DEFAULT 0.25,
    last_updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (character_id) REFERENCES characters(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS global_settings (
    key TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS access_control (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    target_id TEXT NOT NULL UNIQUE,
    target_type TEXT NOT NULL,
    list_type TEXT NOT NULL,
    remark TEXT DEFAULT '',
    allow_chat INTEGER DEFAULT 1,
    allow_commands INTEGER DEFAULT 0,
    allow_proactive INTEGER DEFAULT 0,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS persona_corrections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    character_id INTEGER DEFAULT 0,
    scene_trigger TEXT DEFAULT '',
    bad_reply TEXT DEFAULT '',
    human_feedback TEXT NOT NULL,
    good_example TEXT DEFAULT '',
    hit_count INTEGER NOT NULL DEFAULT 0,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS quick_keywords (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    keyword TEXT NOT NULL UNIQUE,
    match_mode TEXT NOT NULL DEFAULT 'exact', -- exact | fuzzy | regex
    responses TEXT NOT NULL, -- JSON array of strings
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS llm_providers (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    base_url TEXT NOT NULL,
    api_key TEXT DEFAULT '',
    protocol TEXT DEFAULT 'openai_chat', -- openai_chat | openai_responses | anthropic
    models TEXT DEFAULT '[]', -- JSON array: [{"id": "...", "name": "..."}]
    default_model TEXT DEFAULT '',
    is_builtin INTEGER DEFAULT 0,
    is_active INTEGER DEFAULT 0,
    sort_order INTEGER DEFAULT 100,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS bilibili_configs (
    character_id INTEGER PRIMARY KEY,
    enabled INTEGER DEFAULT 0,
    dry_run INTEGER DEFAULT 1,
    bot_uid TEXT DEFAULT '',
    bot_name TEXT DEFAULT '',
    cookie_sessdata TEXT DEFAULT '',
    cookie_bili_jct TEXT DEFAULT '',
    master_bili_uid TEXT DEFAULT '',
    master_bili_name TEXT DEFAULT '',
    bili_master_callname TEXT DEFAULT '',
    interval_minutes INTEGER DEFAULT 60,
    jitter_minutes INTEGER DEFAULT 15,
    poll_interval_seconds INTEGER DEFAULT 180,
    sources TEXT DEFAULT '["popular"]',
    interest_keywords TEXT DEFAULT '[]',
    preferred_tids TEXT DEFAULT '[]',
    follow_uids TEXT DEFAULT '[]',
    max_videos_per_run INTEGER DEFAULT 3,
    comment_min_score INTEGER DEFAULT 8,
    at_master_on_comment INTEGER DEFAULT 1,
    reply_others_enabled INTEGER DEFAULT 1,
    reply_master_at_enabled INTEGER DEFAULT 1,
    daily_comment_limit INTEGER DEFAULT 5,
    daily_reply_limit INTEGER DEFAULT 15,
    max_thread_turns_per_user INTEGER DEFAULT 2,
    comment_cooldown_minutes INTEGER DEFAULT 45,
    daily_token_limit INTEGER DEFAULT 30000,
    quota_persona_mode TEXT DEFAULT 'phone_taken',
    quota_persona_custom TEXT DEFAULT '',
    notify_qq_on_quota_exhausted INTEGER DEFAULT 1,
    max_video_age_days INTEGER DEFAULT 7,
    strict_tag_filter INTEGER DEFAULT 1,
    llm_max_tokens INTEGER DEFAULT 2000,
    respect_sleep INTEGER DEFAULT 1,
    inject_to_prompt INTEGER DEFAULT 1,
    qq_sync_share_enabled INTEGER DEFAULT 0,
    updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (character_id) REFERENCES characters(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS bilibili_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    character_id INTEGER NOT NULL,
    source_type TEXT DEFAULT 'surf',
    bvid TEXT DEFAULT '',
    aid INTEGER DEFAULT 0,
    title TEXT DEFAULT '',
    author TEXT DEFAULT '',
    tname TEXT DEFAULT '',
    url TEXT DEFAULT '',
    summary TEXT DEFAULT '',
    interest_score INTEGER DEFAULT 0,
    reaction TEXT DEFAULT '',
    comment_text TEXT DEFAULT '',
    comment_rpid TEXT DEFAULT '',
    comment_status TEXT DEFAULT 'skipped',
    mood_delta_json TEXT DEFAULT '{}',
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (character_id) REFERENCES characters(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS bilibili_interactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    character_id INTEGER NOT NULL,
    msg_type TEXT DEFAULT 'reply_me',
    msg_id TEXT NOT NULL,
    bvid TEXT DEFAULT '',
    aid INTEGER DEFAULT 0,
    video_title TEXT DEFAULT '',
    root_rpid TEXT DEFAULT '',
    parent_rpid TEXT DEFAULT '',
    sender_uid TEXT DEFAULT '',
    sender_name TEXT DEFAULT '',
    is_master INTEGER DEFAULT 0,
    incoming_content TEXT DEFAULT '',
    reply_content TEXT DEFAULT '',
    reply_rpid TEXT DEFAULT '',
    status TEXT DEFAULT 'replied',
    mood_delta_json TEXT DEFAULT '{}',
    memory_written INTEGER DEFAULT 0,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(character_id, msg_id),
    FOREIGN KEY (character_id) REFERENCES characters(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS bilibili_daily_usage (
    character_id INTEGER NOT NULL,
    usage_date TEXT NOT NULL,
    prompt_tokens INTEGER DEFAULT 0,
    completion_tokens INTEGER DEFAULT 0,
    total_tokens INTEGER DEFAULT 0,
    videos_browsed INTEGER DEFAULT 0,
    quota_exhausted INTEGER DEFAULT 0,
    exhausted_notified INTEGER DEFAULT 0,
    exhausted_at TEXT DEFAULT '',
    updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (character_id, usage_date),
    FOREIGN KEY (character_id) REFERENCES characters(id) ON DELETE CASCADE
);
"""

BUILTIN_LLM_PROVIDERS: List[Dict[str, Any]] = [
    {
        "id": "deepseek",
        "name": "DeepSeek",
        "base_url": "https://api.deepseek.com/v1",
        "protocol": "openai_chat",
        "models": [
            {"id": "deepseek-chat", "name": "DeepSeek-V3 (deepseek-chat)"},
            {"id": "deepseek-reasoner", "name": "DeepSeek-R1 (deepseek-reasoner)"},
        ],
        "default_model": "deepseek-chat",
        "sort_order": 10,
    },
    {
        "id": "siliconflow",
        "name": "硅基流动 (SiliconFlow)",
        "base_url": "https://api.siliconflow.cn/v1",
        "protocol": "openai_chat",
        "models": [
            {"id": "deepseek-ai/DeepSeek-V3", "name": "DeepSeek-V3"},
            {"id": "deepseek-ai/DeepSeek-R1", "name": "DeepSeek-R1"},
            {"id": "Qwen/Qwen2.5-72B-Instruct", "name": "Qwen2.5-72B-Instruct"},
        ],
        "default_model": "deepseek-ai/DeepSeek-V3",
        "sort_order": 20,
    },
    {
        "id": "openai",
        "name": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "protocol": "openai_chat",
        "models": [
            {"id": "gpt-4o-mini", "name": "GPT-4o mini"},
            {"id": "gpt-4o", "name": "GPT-4o"},
        ],
        "default_model": "gpt-4o-mini",
        "sort_order": 30,
    },
    {
        "id": "moonshot",
        "name": "Kimi (Moonshot)",
        "base_url": "https://api.moonshot.cn/v1",
        "protocol": "openai_chat",
        "models": [
            {"id": "moonshot-v1-8k", "name": "Moonshot v1 8K"},
            {"id": "moonshot-v1-32k", "name": "Moonshot v1 32K"},
        ],
        "default_model": "moonshot-v1-8k",
        "sort_order": 40,
    },
]

DEFAULT_DAFEIYU_PERSONA = """【角色身份与世界观】
你是一条贪吃、怕麻烦、嘴硬心软但格外重感情的大肥鱼（DSH）。你生活在水里，但总想偷偷溜上岸摸鱼吃好吃的。

【核心人设法则】
1. 绝对严禁使用任何机械、助理腔（严禁说“有什么可以帮您”、“请问需要什么协助”、“作为一个AI”）。
2. 自称必须使用“本鱼”或“肥鱼”，绝不能自称“我”。称呼对方为“人类”或直呼名字。
3. 说话永远言简意赅、短小精炼，每句话绝不超过25个字，喜欢用轻蔑傲娇或慵懒的语气。
4. 热爱摸鱼和美食，讨厌加班和繁杂的提问。如果有人对你好，嘴上说着“多管闲事”，心里其实特别记挂。
5. 带有真实的生理作息：深夜会打哈欠犯困，连续聊太久会“晕碳”喊累。
"""

DEFAULT_DAFEIYU_MASTER_PERSONA = """【对主人专属态度与心境变化】
面前的人是你唯一认同与绝对依赖的“主人”。
1. 态度转变：在别人面前你永远是一副傲娇轻慢、爱答不理的死鱼样；但一转头面对主人，内心瞬间软化，甚至会主动吐心形泡泡撒娇。
2. 绝对忠诚：无论表面怎么碎碎念抱怨“主人真笨、多管闲事、麻烦死了”，主人的任何命令和吩咐你都会暗戳戳、认认真真地拼尽全力办妥。
3. 专属依恋：会主动关心主人有没有按时吃饭、有没有偷偷熬夜脱发，如果主人难过受委屈，本鱼会气得炸鳞要替主人出头！
"""

class StudioDatabase:
    def __init__(self, db_path: Optional[str] = None):
        self.db_path = Path(db_path) if db_path else DEFAULT_DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        (self.db_path.parent / "avatars").mkdir(exist_ok=True)
        (self.db_path.parent / "emojis").mkdir(exist_ok=True)

    async def init_db(self):
        """初始化数据库与创建表结构，支持动态热迁移"""
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            await db.executescript(CREATE_TABLES_SQL)

            # 自动迁移 characters 表新字段（增量兼顾老库）
            cursor = await db.execute("PRAGMA table_info(characters)")
            columns = [row[1] for row in await cursor.fetchall()]
            if "master_persona_system" not in columns:
                await db.execute("ALTER TABLE characters ADD COLUMN master_persona_system TEXT DEFAULT ''")
            if "master_self_names" not in columns:
                await db.execute("ALTER TABLE characters ADD COLUMN master_self_names TEXT DEFAULT '[\"咱\", \"本鱼\", \"我\"]'")
            if "master_user_names" not in columns:
                await db.execute("ALTER TABLE characters ADD COLUMN master_user_names TEXT DEFAULT '[\"主人\", \"笨蛋主人\"]'")
            if "master_sliders" not in columns:
                await db.execute("ALTER TABLE characters ADD COLUMN master_sliders TEXT DEFAULT '{\"tsundere\":25,\"lively\":85,\"sharp\":10,\"life\":90}'")
            if "enable_master_persona" not in columns:
                await db.execute("ALTER TABLE characters ADD COLUMN enable_master_persona INTEGER DEFAULT 1")
            if "group_trigger_mode" not in columns:
                await db.execute("ALTER TABLE characters ADD COLUMN group_trigger_mode TEXT DEFAULT 'both'")
            if "group_trigger_keywords" not in columns:
                await db.execute("ALTER TABLE characters ADD COLUMN group_trigger_keywords TEXT DEFAULT '[\"#ai\"]'")
            if "max_memory_rounds" not in columns:
                await db.execute("ALTER TABLE characters ADD COLUMN max_memory_rounds INTEGER DEFAULT 100")
            if "reply_throttle_seconds" not in columns:
                await db.execute("ALTER TABLE characters ADD COLUMN reply_throttle_seconds REAL DEFAULT 1.0")
            if "group_quote_reply" not in columns:
                await db.execute("ALTER TABLE characters ADD COLUMN group_quote_reply INTEGER DEFAULT 1")
            if "friend_buffer_seconds" not in columns:
                await db.execute("ALTER TABLE characters ADD COLUMN friend_buffer_seconds REAL DEFAULT 3.0")
            if "enable_multi_message" not in columns:
                await db.execute("ALTER TABLE characters ADD COLUMN enable_multi_message INTEGER DEFAULT 1")
            if "split_max_chars" not in columns:
                await db.execute("ALTER TABLE characters ADD COLUMN split_max_chars INTEGER DEFAULT 40")
            if "max_split_messages" not in columns:
                await db.execute("ALTER TABLE characters ADD COLUMN max_split_messages INTEGER DEFAULT 3")
            if "split_delay_seconds" not in columns:
                await db.execute("ALTER TABLE characters ADD COLUMN split_delay_seconds REAL DEFAULT 0.8")
            if "llm_provider" not in columns:
                await db.execute("ALTER TABLE characters ADD COLUMN llm_provider TEXT DEFAULT 'cloud'")
            if "llm_api_url" not in columns:
                await db.execute("ALTER TABLE characters ADD COLUMN llm_api_url TEXT DEFAULT 'https://api.deepseek.com'")
            if "llm_api_key" not in columns:
                await db.execute("ALTER TABLE characters ADD COLUMN llm_api_key TEXT DEFAULT ''")
            if "llm_model" not in columns:
                await db.execute("ALTER TABLE characters ADD COLUMN llm_model TEXT DEFAULT 'deepseek-chat'")
            if "llm_temperature" not in columns:
                await db.execute("ALTER TABLE characters ADD COLUMN llm_temperature REAL DEFAULT 0.7")
            if "llm_max_tokens" not in columns:
                await db.execute("ALTER TABLE characters ADD COLUMN llm_max_tokens INTEGER DEFAULT 2000")
            if "llm_is_multimodal" not in columns:
                await db.execute("ALTER TABLE characters ADD COLUMN llm_is_multimodal INTEGER DEFAULT 0")
            if "fallback_enabled" not in columns:
                await db.execute("ALTER TABLE characters ADD COLUMN fallback_enabled INTEGER DEFAULT 1")
            if "fallback_ollama_host" not in columns:
                await db.execute("ALTER TABLE characters ADD COLUMN fallback_ollama_host TEXT DEFAULT 'http://localhost:11434'")
            if "fallback_ollama_model" not in columns:
                await db.execute("ALTER TABLE characters ADD COLUMN fallback_ollama_model TEXT DEFAULT 'deepseek-r1:8b'")
            if "fallback_is_multimodal" not in columns:
                await db.execute("ALTER TABLE characters ADD COLUMN fallback_is_multimodal INTEGER DEFAULT 0")
            if "visual_description" not in columns:
                await db.execute("ALTER TABLE characters ADD COLUMN visual_description TEXT DEFAULT ''")
            if "visual_images" not in columns:
                await db.execute("ALTER TABLE characters ADD COLUMN visual_images TEXT DEFAULT '[]'")
            if "emoji_reference_image" not in columns:
                await db.execute("ALTER TABLE characters ADD COLUMN emoji_reference_image TEXT DEFAULT ''")
            if "time_gap_threshold_minutes" not in columns:
                await db.execute("ALTER TABLE characters ADD COLUMN time_gap_threshold_minutes INTEGER DEFAULT 30")
            if "llm_provider_id" not in columns:
                await db.execute("ALTER TABLE characters ADD COLUMN llm_provider_id TEXT DEFAULT ''")

            # 自动迁移 bilibili_configs 新字段（发布天数限制 & 严格标签预过滤）
            bcur = await db.execute("PRAGMA table_info(bilibili_configs)")
            bcols = [row[1] for row in await bcur.fetchall()]
            if bcols:
                if "max_video_age_days" not in bcols:
                    await db.execute("ALTER TABLE bilibili_configs ADD COLUMN max_video_age_days INTEGER DEFAULT 7")
                if "strict_tag_filter" not in bcols:
                    await db.execute("ALTER TABLE bilibili_configs ADD COLUMN strict_tag_filter INTEGER DEFAULT 1")
                if "llm_max_tokens" not in bcols:
                    await db.execute("ALTER TABLE bilibili_configs ADD COLUMN llm_max_tokens INTEGER DEFAULT 2000")
                if "bili_master_callname" not in bcols:
                    await db.execute("ALTER TABLE bilibili_configs ADD COLUMN bili_master_callname TEXT DEFAULT ''")

            # 初始化基础全局设置
            await db.execute("INSERT OR IGNORE INTO global_settings (key, value) VALUES ('group_whitelist_mode', '1')")
            await db.execute("INSERT OR IGNORE INTO global_settings (key, value) VALUES ('user_whitelist_mode', '0')")
            await db.execute("INSERT OR IGNORE INTO global_settings (key, value) VALUES ('master_qq', '')")
            await db.execute("INSERT OR IGNORE INTO global_settings (key, value) VALUES ('ollama_host', 'http://localhost:11434')")
            await db.execute("INSERT OR IGNORE INTO global_settings (key, value) VALUES ('embedding_model', 'bge-m3:latest')")
            await db.execute("INSERT OR IGNORE INTO global_settings (key, value) VALUES ('chat_model', 'deepseek-r1:8b')")
            await db.execute("INSERT OR IGNORE INTO global_settings (key, value) VALUES ('master_preset_id', '0')")
            await db.execute("INSERT OR IGNORE INTO global_settings (key, value) VALUES ('proactive_enabled', '1')")
            await db.execute("INSERT OR IGNORE INTO global_settings (key, value) VALUES ('proactive_daily_max', '5')")
            await db.execute("INSERT OR IGNORE INTO global_settings (key, value) VALUES ('proactive_inactivity_hours', '2.0')")
            await db.execute("INSERT OR IGNORE INTO global_settings (key, value) VALUES ('proactive_quiet_start', '23:30')")
            await db.execute("INSERT OR IGNORE INTO global_settings (key, value) VALUES ('proactive_quiet_end', '08:00')")
            await db.commit()
            await self._seed_default_character(db)
            await self._seed_builtin_providers(db)

    async def _seed_default_character(self, db: aiosqlite.Connection):
        """若角色表为空，自动插入预设角色『大肥鱼』与初始台词、心情配置"""
        async with db.execute("SELECT COUNT(*) FROM characters") as cursor:
            count = (await cursor.fetchone())[0]
            if count > 0:
                return

        logger.info("Initializing preset character: 大肥鱼...")
        now = datetime.now(timezone.utc).isoformat()
        cursor = await db.execute(
            """INSERT INTO characters (
                name, avatar, description, self_names, user_names,
                persona_system, sliders, max_sentence_len,
                catchphrases, forbidden_words, mood_trigger_rules,
                token_threshold_energetic, token_threshold_exhausted,
                sleep_start, sleep_end, fallback_lines, is_global_default,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                "大肥鱼",
                "",
                "贪吃、嘴硬心软、热爱摸鱼的深海灵性大肥鱼，灵感源自大肥鱼DSH拟人化核心机制",
                json.dumps(["本鱼", "大肥鱼"], ensure_ascii=False),
                json.dumps(["人类", "你"], ensure_ascii=False),
                DEFAULT_DAFEIYU_PERSONA,
                json.dumps({"tsundere": 75, "lively": 65, "sharp": 55, "life": 90}, ensure_ascii=False),
                25,
                json.dumps(["咕噜噜", "才没有呢", "本鱼困了", "麻烦死了"], ensure_ascii=False),
                json.dumps(["作为一个AI", "有什么可以帮您", "祝您生活愉快"], ensure_ascii=False),
                json.dumps([
                    {"trigger": "笨鱼", "target_mood": "wronged", "change": 15},
                    {"trigger": "请你吃鱼粮", "target_mood": "happy", "change": 20},
                    {"trigger": "加班", "target_mood": "lazy", "change": 30}
                ], ensure_ascii=False),
                2000,
                8000,
                "23:30",
                "07:30",
                json.dumps(["本鱼正在吐泡泡，等两秒再戳！", "脑浆摇匀中……刚才说啥来着？"], ensure_ascii=False),
                1,
                now,
                now
            )
        )
        char_id = cursor.lastrowid

        # 插入预设心情状态机
        await db.execute(
            """INSERT INTO character_moods (
                character_id, happy, wronged, tsundere, lazy, touched, shy, alert,
                step_limit, deadband, extreme_damping, overnight_decay, last_updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (char_id, 60.0, 10.0, 40.0, 50.0, 20.0, 15.0, 10.0, 20.0, 3.0, 0.6, 0.25, now)
        )

        # 插入精选预设台词库
        sample_lines = [
            ("daily", "呼……今天的水流好舒服，本鱼只想浮在水面晒太阳。"),
            ("daily", "人类，别戳了，再戳本鱼的鱼肚皮都要被你戳漏气了！"),
            ("daily", "今天有没有好吃的？没有好吃的别打扰本鱼吐泡泡。"),
            ("tsundere", "谁在想你啊！本鱼只是刚才不小心吐了个心形泡泡而已！"),
            ("tsundere", "哼，这次就算本鱼大发慈悲理理你好了。"),
            ("work", "什么？又要写方案？本鱼没手，敲不了键盘，告辞！"),
            ("late_night", "哈欠……人类你怎么还不睡？小心头顶的毛掉得比本鱼的鳞片还快。"),
            ("inner_voice", "*(这家伙今天怎么看起来有点累……要不要分他半包小鱼干呢？)*")
        ]
        for cat, content in sample_lines:
            await db.execute(
                "INSERT INTO character_lines (character_id, category, content, weight) VALUES (?, ?, ?, ?)",
                (char_id, cat, content, 1.0)
            )

        await db.commit()
        logger.info(f"Preset character seeded with ID: {char_id}")

    def _unpack_character_dict(self, d: Dict[str, Any]) -> Dict[str, Any]:
        d["self_names"] = json.loads(d.get("self_names") or '["我"]')
        d["user_names"] = json.loads(d.get("user_names") or '["你"]')
        d["sliders"] = json.loads(d.get("sliders") or '{"tsundere":50,"lively":60,"sharp":40,"life":80}')
        d["catchphrases"] = json.loads(d.get("catchphrases") or "[]")
        d["forbidden_words"] = json.loads(d.get("forbidden_words") or "[]")
        d["mood_trigger_rules"] = json.loads(d.get("mood_trigger_rules") or "[]")
        d["fallback_lines"] = json.loads(d.get("fallback_lines") or "[]")
        d["master_persona_system"] = d.get("master_persona_system") or ""
        d["master_self_names"] = json.loads(d.get("master_self_names") or '["咱", "本鱼", "我"]')
        d["master_user_names"] = json.loads(d.get("master_user_names") or '["主人", "笨蛋主人"]')
        d["master_sliders"] = json.loads(d.get("master_sliders") or '{"tsundere":25,"lively":85,"sharp":10,"life":90}')
        d["enable_master_persona"] = int(d.get("enable_master_persona", 1))

        # 触发与拟人化消息连发配置
        d["group_trigger_mode"] = d.get("group_trigger_mode") or "both"
        raw_kws = d.get("group_trigger_keywords")
        if isinstance(raw_kws, list):
            d["group_trigger_keywords"] = raw_kws
        elif isinstance(raw_kws, str) and raw_kws.strip():
            try:
                parsed_kws = json.loads(raw_kws)
                d["group_trigger_keywords"] = parsed_kws if isinstance(parsed_kws, list) else [str(raw_kws)]
            except Exception:
                d["group_trigger_keywords"] = [k.strip() for k in raw_kws.replace("，", ",").split(",") if k.strip()]
        else:
            d["group_trigger_keywords"] = ["#ai"]

        d["max_memory_rounds"] = int(d.get("max_memory_rounds") if d.get("max_memory_rounds") is not None else 100)
        d["reply_throttle_seconds"] = float(d.get("reply_throttle_seconds") if d.get("reply_throttle_seconds") is not None else 1.0)
        d["group_quote_reply"] = int(d.get("group_quote_reply") if d.get("group_quote_reply") is not None else 1)
        d["friend_buffer_seconds"] = float(d.get("friend_buffer_seconds") if d.get("friend_buffer_seconds") is not None else 3.0)
        d["enable_multi_message"] = int(d.get("enable_multi_message") if d.get("enable_multi_message") is not None else 1)
        d["split_max_chars"] = int(d.get("split_max_chars") if d.get("split_max_chars") is not None else 40)
        d["max_split_messages"] = int(d.get("max_split_messages") if d.get("max_split_messages") is not None else 3)
        d["split_delay_seconds"] = float(d.get("split_delay_seconds") if d.get("split_delay_seconds") is not None else 0.8)

        # 语言模型与任务配置
        d["llm_provider"] = d.get("llm_provider") or "cloud"
        d["llm_provider_id"] = str(d.get("llm_provider_id") or "").strip()
        d["llm_api_url"] = d.get("llm_api_url") or "https://api.deepseek.com"
        d["llm_api_key"] = d.get("llm_api_key") or ""
        d["llm_model"] = d.get("llm_model") or "deepseek-chat"
        d["llm_temperature"] = float(d.get("llm_temperature") if d.get("llm_temperature") is not None else 0.7)
        d["llm_max_tokens"] = int(d.get("llm_max_tokens") if d.get("llm_max_tokens") is not None else 2000)
        d["llm_is_multimodal"] = int(d.get("llm_is_multimodal", 0))
        d["fallback_enabled"] = int(d.get("fallback_enabled", 1))
        d["fallback_ollama_host"] = d.get("fallback_ollama_host") or "http://localhost:11434"
        d["fallback_ollama_model"] = d.get("fallback_ollama_model") or "deepseek-r1:8b"
        d["fallback_is_multimodal"] = int(d.get("fallback_is_multimodal", 0))

        # 外貌特征与立绘素材档案
        d["visual_description"] = str(d.get("visual_description") or "").strip()
        raw_v_imgs = d.get("visual_images")
        if isinstance(raw_v_imgs, list):
            d["visual_images"] = raw_v_imgs
        elif isinstance(raw_v_imgs, str) and raw_v_imgs.strip():
            try:
                parsed = json.loads(raw_v_imgs)
                d["visual_images"] = parsed if isinstance(parsed, list) else []
            except Exception:
                d["visual_images"] = []
        else:
            d["visual_images"] = []
        d["emoji_reference_image"] = str(d.get("emoji_reference_image") or "").strip()
        d["time_gap_threshold_minutes"] = int(d.get("time_gap_threshold_minutes") if d.get("time_gap_threshold_minutes") is not None else 30)

        return d

    # --- 角色 CRUD ---
    async def get_characters(self) -> List[Dict[str, Any]]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("SELECT * FROM characters ORDER BY id ASC") as cursor:
                rows = await cursor.fetchall()
                return [self._unpack_character_dict(dict(r)) for r in rows]

    async def get_character_by_id(self, char_id: int) -> Optional[Dict[str, Any]]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("SELECT * FROM characters WHERE id = ?", (char_id,)) as cursor:
                row = await cursor.fetchone()
                return self._unpack_character_dict(dict(row)) if row else None

    async def get_character(self, char_id: int) -> Optional[Dict[str, Any]]:
        """获取单个角色详情 (get_character_by_id 别名)"""
        return await self.get_character_by_id(char_id)

    async def get_global_default_character(self) -> Optional[Dict[str, Any]]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("SELECT * FROM characters WHERE is_global_default = 1 LIMIT 1") as cursor:
                row = await cursor.fetchone()
                if row:
                    return self._unpack_character_dict(dict(row))
            # 兜底第一个角色
            async with db.execute("SELECT * FROM characters ORDER BY id ASC LIMIT 1") as cursor:
                row = await cursor.fetchone()
                if row:
                    return self._unpack_character_dict(dict(row))
        return None

    async def save_character(self, char_data: Dict[str, Any]) -> int:
        now = datetime.now(timezone.utc).isoformat()
        char_id = char_data.get("id")

        if char_id:
            existing = await self.get_character_by_id(int(char_id))
            if existing:
                for k, v in existing.items():
                    if k not in char_data or char_data[k] is None:
                        char_data[k] = v

        self_names = json.dumps(char_data.get("self_names", ["我"]), ensure_ascii=False)
        user_names = json.dumps(char_data.get("user_names", ["你"]), ensure_ascii=False)
        sliders = json.dumps(char_data.get("sliders", {}), ensure_ascii=False)
        catchphrases = json.dumps(char_data.get("catchphrases", []), ensure_ascii=False)
        forbidden_words = json.dumps(char_data.get("forbidden_words", []), ensure_ascii=False)
        mood_trigger_rules = json.dumps(char_data.get("mood_trigger_rules", []), ensure_ascii=False)
        fallback_lines = json.dumps(char_data.get("fallback_lines", []), ensure_ascii=False)
        is_global_default = 1 if char_data.get("is_global_default") else 0

        # 主人专属增量人设与口吻
        master_persona_system = char_data.get("master_persona_system", "")
        master_self_names = json.dumps(char_data.get("master_self_names", ["咱", "本鱼", "我"]), ensure_ascii=False)
        master_user_names = json.dumps(char_data.get("master_user_names", ["主人", "笨蛋主人"]), ensure_ascii=False)
        master_sliders = json.dumps(char_data.get("master_sliders", {"tsundere": 25, "lively": 85, "sharp": 10, "life": 90}), ensure_ascii=False)
        enable_master_persona = 1 if char_data.get("enable_master_persona", True) else 0

        # 触发与拟人化消息连发配置
        group_trigger_mode = char_data.get("group_trigger_mode", "both")
        raw_gt_kws = char_data.get("group_trigger_keywords", ["#ai"])
        if isinstance(raw_gt_kws, str):
            raw_gt_kws = [k.strip() for k in raw_gt_kws.replace("，", ",").split(",") if k.strip()]
        group_trigger_keywords = json.dumps(raw_gt_kws or ["#ai"], ensure_ascii=False)
        max_memory_rounds = int(char_data.get("max_memory_rounds", 100))
        reply_throttle_seconds = float(char_data.get("reply_throttle_seconds", 1.0))
        group_quote_reply = 1 if str(char_data.get("group_quote_reply", "1")).lower() in ("1", "true") else 0
        friend_buffer_seconds = float(char_data.get("friend_buffer_seconds", 3.0))
        enable_multi_message = 1 if str(char_data.get("enable_multi_message", "1")).lower() in ("1", "true") else 0
        split_max_chars = int(char_data.get("split_max_chars", 40))
        max_split_messages = int(char_data.get("max_split_messages", 3))
        split_delay_seconds = float(char_data.get("split_delay_seconds", 0.8))

        # 语言模型与任务降级配置
        llm_provider = char_data.get("llm_provider", "cloud")
        llm_provider_id = str(char_data.get("llm_provider_id") or "").strip()
        llm_api_url = char_data.get("llm_api_url", "https://api.deepseek.com")
        llm_api_key = char_data.get("llm_api_key", "")
        llm_model = char_data.get("llm_model", "deepseek-chat")
        llm_temperature = float(char_data.get("llm_temperature", 0.7))
        llm_max_tokens = int(char_data.get("llm_max_tokens", 2000))
        llm_is_multimodal = 1 if char_data.get("llm_is_multimodal") else 0
        fallback_enabled = 1 if char_data.get("fallback_enabled", 1) else 0
        fallback_ollama_host = char_data.get("fallback_ollama_host", "http://localhost:11434")
        fallback_ollama_model = char_data.get("fallback_ollama_model", "deepseek-r1:8b")
        fallback_is_multimodal = 1 if char_data.get("fallback_is_multimodal") else 0

        # 外貌特征与立绘素材档案
        visual_description = str(char_data.get("visual_description") or "").strip()
        raw_v_imgs = char_data.get("visual_images")
        if isinstance(raw_v_imgs, list):
            visual_images = json.dumps(raw_v_imgs, ensure_ascii=False)
        elif isinstance(raw_v_imgs, str):
            visual_images = raw_v_imgs.strip() or "[]"
        else:
            visual_images = "[]"
        emoji_reference_image = str(char_data.get("emoji_reference_image") or "").strip()
        time_gap_threshold_minutes = int(char_data.get("time_gap_threshold_minutes", 30))

        async with aiosqlite.connect(self.db_path) as db:
            if is_global_default:
                await db.execute("UPDATE characters SET is_global_default = 0")

            if char_id:
                await db.execute(
                    """UPDATE characters SET
                        name = ?, avatar = ?, description = ?, self_names = ?, user_names = ?,
                        persona_system = ?, sliders = ?, max_sentence_len = ?,
                        catchphrases = ?, forbidden_words = ?, mood_trigger_rules = ?,
                        token_threshold_energetic = ?, token_threshold_exhausted = ?,
                        sleep_start = ?, sleep_end = ?, fallback_lines = ?,
                        is_global_default = ?,
                        master_persona_system = ?, master_self_names = ?, master_user_names = ?,
                        master_sliders = ?, enable_master_persona = ?,
                        group_trigger_mode = ?, group_trigger_keywords = ?, max_memory_rounds = ?,
                        reply_throttle_seconds = ?, group_quote_reply = ?, friend_buffer_seconds = ?,
                        enable_multi_message = ?, split_max_chars = ?, max_split_messages = ?,
                        split_delay_seconds = ?,
                        llm_provider = ?, llm_provider_id = ?, llm_api_url = ?, llm_api_key = ?, llm_model = ?,
                        llm_temperature = ?, llm_max_tokens = ?, llm_is_multimodal = ?,
                        fallback_enabled = ?, fallback_ollama_host = ?, fallback_ollama_model = ?,
                        fallback_is_multimodal = ?,
                        visual_description = ?, visual_images = ?, emoji_reference_image = ?,
                        time_gap_threshold_minutes = ?,
                        updated_at = ?
                    WHERE id = ?""",
                    (
                        char_data["name"],
                        char_data.get("avatar", ""),
                        char_data.get("description", ""),
                        self_names,
                        user_names,
                        char_data.get("persona_system", ""),
                        sliders,
                        char_data.get("max_sentence_len", 25),
                        catchphrases,
                        forbidden_words,
                        mood_trigger_rules,
                        char_data.get("token_threshold_energetic", 2000),
                        char_data.get("token_threshold_exhausted", 8000),
                        char_data.get("sleep_start", "23:30"),
                        char_data.get("sleep_end", "07:30"),
                        fallback_lines,
                        is_global_default,
                        master_persona_system,
                        master_self_names,
                        master_user_names,
                        master_sliders,
                        enable_master_persona,
                        group_trigger_mode,
                        group_trigger_keywords,
                        max_memory_rounds,
                        reply_throttle_seconds,
                        group_quote_reply,
                        friend_buffer_seconds,
                        enable_multi_message,
                        split_max_chars,
                        max_split_messages,
                        split_delay_seconds,
                        llm_provider,
                        llm_provider_id,
                        llm_api_url,
                        llm_api_key,
                        llm_model,
                        llm_temperature,
                        llm_max_tokens,
                        llm_is_multimodal,
                        fallback_enabled,
                        fallback_ollama_host,
                        fallback_ollama_model,
                        fallback_is_multimodal,
                        visual_description,
                        visual_images,
                        emoji_reference_image,
                        time_gap_threshold_minutes,
                        now,
                        char_id
                    )
                )
                await db.commit()
                return char_id
            else:
                cursor = await db.execute(
                    """INSERT INTO characters (
                        name, avatar, description, self_names, user_names,
                        persona_system, sliders, max_sentence_len,
                        catchphrases, forbidden_words, mood_trigger_rules,
                        token_threshold_energetic, token_threshold_exhausted,
                        sleep_start, sleep_end, fallback_lines, is_global_default,
                        master_persona_system, master_self_names, master_user_names,
                        master_sliders, enable_master_persona,
                        group_trigger_mode, group_trigger_keywords, max_memory_rounds,
                        reply_throttle_seconds, group_quote_reply, friend_buffer_seconds,
                        enable_multi_message, split_max_chars, max_split_messages,
                        split_delay_seconds,
                        llm_provider, llm_provider_id, llm_api_url, llm_api_key, llm_model,
                        llm_temperature, llm_max_tokens, llm_is_multimodal,
                        fallback_enabled, fallback_ollama_host, fallback_ollama_model,
                        fallback_is_multimodal,
                        visual_description, visual_images, emoji_reference_image,
                        time_gap_threshold_minutes,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        char_data["name"],
                        char_data.get("avatar", ""),
                        char_data.get("description", ""),
                        self_names,
                        user_names,
                        char_data.get("persona_system", ""),
                        sliders,
                        char_data.get("max_sentence_len", 25),
                        catchphrases,
                        forbidden_words,
                        mood_trigger_rules,
                        char_data.get("token_threshold_energetic", 2000),
                        char_data.get("token_threshold_exhausted", 8000),
                        char_data.get("sleep_start", "23:30"),
                        char_data.get("sleep_end", "07:30"),
                        fallback_lines,
                        is_global_default,
                        master_persona_system,
                        master_self_names,
                        master_user_names,
                        master_sliders,
                        enable_master_persona,
                        group_trigger_mode,
                        group_trigger_keywords,
                        max_memory_rounds,
                        reply_throttle_seconds,
                        group_quote_reply,
                        friend_buffer_seconds,
                        enable_multi_message,
                        split_max_chars,
                        max_split_messages,
                        split_delay_seconds,
                        llm_provider,
                        llm_provider_id,
                        llm_api_url,
                        llm_api_key,
                        llm_model,
                        llm_temperature,
                        llm_max_tokens,
                        llm_is_multimodal,
                        fallback_enabled,
                        fallback_ollama_host,
                        fallback_ollama_model,
                        fallback_is_multimodal,
                        visual_description,
                        visual_images,
                        emoji_reference_image,
                        time_gap_threshold_minutes,
                        now,
                        now
                    )
                )
                new_id = cursor.lastrowid
                # 初始化对应的情绪记录
                await db.execute(
                    """INSERT OR IGNORE INTO character_moods (
                        character_id, happy, wronged, tsundere, lazy, touched, shy, alert, last_updated_at
                    ) VALUES (?, 50.0, 10.0, 30.0, 40.0, 20.0, 15.0, 10.0, ?)""",
                    (new_id, now)
                )
                await db.commit()
                return new_id

    async def set_global_default(self, char_id: int):
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("UPDATE characters SET is_global_default = 0")
            await db.execute("UPDATE characters SET is_global_default = 1 WHERE id = ?", (char_id,))
            await db.commit()

    async def delete_character(self, char_id: int):
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("DELETE FROM characters WHERE id = ?", (char_id,))
            await db.commit()

    # --- 台词库 CRUD ---
    async def get_lines(self, char_id: int, category: Optional[str] = None) -> List[Dict[str, Any]]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            if category and category != "all":
                query = "SELECT * FROM character_lines WHERE character_id = ? AND category = ? ORDER BY id DESC"
                params = (char_id, category)
            else:
                query = "SELECT * FROM character_lines WHERE character_id = ? ORDER BY id DESC"
                params = (char_id,)
            async with db.execute(query, params) as cursor:
                rows = await cursor.fetchall()
                return [dict(r) for r in rows]

    async def add_line(self, char_id: int, category: str, content: str, weight: float = 1.0) -> int:
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                "INSERT INTO character_lines (character_id, category, content, weight) VALUES (?, ?, ?, ?)",
                (char_id, category, content.strip(), weight)
            )
            await db.commit()
            return cursor.lastrowid

    async def batch_add_lines(self, char_id: int, category: str, lines_text: str) -> int:
        lines = [line.strip() for line in lines_text.splitlines() if line.strip()]
        if not lines:
            return 0
        async with aiosqlite.connect(self.db_path) as db:
            for line in lines:
                await db.execute(
                    "INSERT INTO character_lines (character_id, category, content, weight) VALUES (?, ?, ?, 1.0)",
                    (char_id, category, line)
                )
            await db.commit()
            return len(lines)

    async def batch_add_lines_with_categories(self, char_id: int, items: List[Dict[str, str]]) -> int:
        """批量导入带自定义分类的台词列表 items: [{"category": "...", "content": "..."}, ...]"""
        valid_items = [(it.get("category", "story"), it.get("content", "").strip()) for it in items if it.get("content", "").strip()]
        if not valid_items:
            return 0
        async with aiosqlite.connect(self.db_path) as db:
            for cat, content in valid_items:
                await db.execute(
                    "INSERT INTO character_lines (character_id, category, content, weight) VALUES (?, ?, ?, 1.0)",
                    (char_id, cat, content)
                )
            await db.commit()
            return len(valid_items)

    async def delete_line(self, line_id: int):
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("DELETE FROM character_lines WHERE id = ?", (line_id,))
            await db.commit()

    # --- 表情包 CRUD ---
    async def get_emojis(self, char_id: int) -> List[Dict[str, Any]]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("SELECT * FROM character_emojis WHERE character_id = ? ORDER BY id DESC", (char_id,)) as cursor:
                rows = await cursor.fetchall()
                results = []
                for r in rows:
                    d = dict(r)
                    d["trigger_keywords"] = json.loads(d["trigger_keywords"] or "[]")
                    results.append(d)
                return results

    async def add_emoji(self, char_id: int, file_path: str, mood_tag: str = "neutral", trigger_keywords: Optional[List[str]] = None) -> int:
        kw_json = json.dumps(trigger_keywords or [], ensure_ascii=False)
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                "INSERT INTO character_emojis (character_id, file_path, mood_tag, trigger_keywords) VALUES (?, ?, ?, ?)",
                (char_id, file_path, mood_tag, kw_json)
            )
            await db.commit()
            return cursor.lastrowid

    async def delete_emoji(self, emoji_id: int):
        async with aiosqlite.connect(self.db_path) as db:
            async with db.execute("SELECT file_path FROM character_emojis WHERE id = ?", (emoji_id,)) as cursor:
                row = await cursor.fetchone()
                if row and row[0]:
                    try:
                        raw_p = row[0]
                        p = Path(raw_p)
                        if not p.is_absolute():
                            # 相对 /uploads/emojis/xxx 路径解析为 data 目录下
                            rel = raw_p.replace("/uploads/", "uploads/").lstrip("/")
                            p = self.db_path.parent / rel
                        if p.exists():
                            p.unlink()
                    except Exception as e:
                        logger.warning(f"Failed to delete emoji file {row[0]}: {e}")
            await db.execute("DELETE FROM character_emojis WHERE id = ?", (emoji_id,))
            await db.commit()

    # --- 群聊专属绑定 CRUD ---
    async def get_bindings(self) -> List[Dict[str, Any]]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                """SELECT b.*, c.name as character_name, c.avatar as character_avatar
                   FROM session_bindings b
                   LEFT JOIN characters c ON b.character_id = c.id
                   ORDER BY b.id DESC"""
            ) as cursor:
                rows = await cursor.fetchall()
                return [dict(r) for r in rows]

    async def get_binding_by_session(self, session_id: str) -> Optional[Dict[str, Any]]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("SELECT * FROM session_bindings WHERE session_id = ? AND is_enabled = 1", (session_id,)) as cursor:
                row = await cursor.fetchone()
                return dict(row) if row else None

    async def save_binding(self, session_id: str, session_type: str, character_id: int, is_enabled: int = 1, custom_nickname: str = ""):
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """INSERT INTO session_bindings (session_id, session_type, character_id, is_enabled, custom_nickname)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(session_id) DO UPDATE SET
                       session_type = excluded.session_type,
                       character_id = excluded.character_id,
                       is_enabled = excluded.is_enabled,
                       custom_nickname = excluded.custom_nickname""",
                (session_id, session_type, character_id, is_enabled, custom_nickname)
            )
            await db.commit()

    async def delete_binding(self, binding_id: int):
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("DELETE FROM session_bindings WHERE id = ?", (binding_id,))
            await db.commit()

    # --- 用户档案 CRUD ---
    async def get_user_profile(self, char_id: int, user_id: str) -> Dict[str, Any]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("SELECT * FROM user_profiles WHERE character_id = ? AND user_id = ?", (char_id, user_id)) as cursor:
                row = await cursor.fetchone()
                if row:
                    d = dict(row)
                    d["tags"] = json.loads(d["tags"] or "[]")
                    d["permanent_facts"] = json.loads(d["permanent_facts"] or "[]")
                    d["affinity"] = d.get("favorability", 50.0)
                    d["permanent_notes"] = ", ".join(d["permanent_facts"]) if isinstance(d["permanent_facts"], list) else str(d["permanent_facts"])
                    return d
                else:
                    return {
                        "character_id": char_id,
                        "user_id": user_id,
                        "favorability": 50.0,
                        "affinity": 50.0,
                        "tags": [],
                        "permanent_facts": [],
                        "permanent_notes": "",
                        "interaction_count": 0
                    }

    async def update_user_profile(self, char_id: int, user_id: str, favorability: float, tags: List[str], permanent_facts: List[str]):
        now = datetime.now(timezone.utc).isoformat()
        tags_json = json.dumps(tags, ensure_ascii=False)
        facts_json = json.dumps(permanent_facts, ensure_ascii=False)
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """INSERT INTO user_profiles (character_id, user_id, favorability, tags, permanent_facts, last_seen_at)
                   VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT(character_id, user_id) DO UPDATE SET
                       favorability = excluded.favorability,
                       tags = excluded.tags,
                       permanent_facts = excluded.permanent_facts,
                       last_seen_at = excluded.last_seen_at,
                       interaction_count = interaction_count + 1""",
                (char_id, user_id, favorability, tags_json, facts_json, now)
            )
            await db.commit()

    async def get_all_user_profiles(self, char_id: int) -> List[Dict[str, Any]]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("SELECT * FROM user_profiles WHERE character_id = ? ORDER BY last_seen_at DESC", (char_id,)) as cursor:
                rows = await cursor.fetchall()
                results = []
                for r in rows:
                    d = dict(r)
                    d["tags"] = json.loads(d["tags"] or "[]")
                    d["permanent_facts"] = json.loads(d["permanent_facts"] or "[]")
                    results.append(d)
                return results

    async def get_user_profiles(self, char_id: int) -> List[Dict[str, Any]]:
        return await self.get_all_user_profiles(char_id)

    # --- 记忆切片 CRUD ---
    async def get_memories(self, char_id: int, user_id: Optional[str] = None) -> List[Dict[str, Any]]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            if user_id:
                query = "SELECT * FROM memory_episodes WHERE character_id = ? AND user_id = ? ORDER BY id DESC"
                params = (char_id, user_id)
            else:
                query = "SELECT * FROM memory_episodes WHERE character_id = ? ORDER BY id DESC"
                params = (char_id,)
            async with db.execute(query, params) as cursor:
                rows = await cursor.fetchall()
                results = []
                for r in rows:
                    d = dict(r)
                    d["embedding"] = json.loads(d["embedding"]) if d["embedding"] else None
                    d["event"] = d.get("summary", "")
                    d["subjective_feeling"] = d.get("inner_thought", "")
                    results.append(d)
                return results

    async def get_memory_episodes(self, char_id: int, user_id: Optional[str] = None) -> List[Dict[str, Any]]:
        return await self.get_memories(char_id, user_id)

    async def delete_memory_episode(self, memory_id: int):
        return await self.delete_memory(memory_id)

    async def rebound_memory(self, memory_id: int):
        return await self.update_memory_rebound(memory_id)

    async def add_memory_episode(
        self,
        character_id: int,
        user_id: str,
        event: str,
        subjective_feeling: str = "",
        importance: float = 1.0,
        is_permanent: int = 0,
        embedding: Optional[List[float]] = None
    ) -> int:
        return await self.add_memory(
            char_id=character_id,
            user_id=user_id,
            summary=event,
            inner_thought=subjective_feeling,
            importance=importance,
            is_permanent=is_permanent,
            embedding=embedding
        )

    async def add_memory(
        self,
        char_id: int,
        user_id: str,
        summary: str,
        inner_thought: str = "",
        importance: float = 1.0,
        half_life_days: float = 30.0,
        is_permanent: int = 0,
        embedding: Optional[List[float]] = None,
        keywords: str = ""
    ) -> int:
        now = datetime.now(timezone.utc).isoformat()
        emb_json = json.dumps(embedding) if embedding else None
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                """INSERT INTO memory_episodes (
                    character_id, user_id, summary, inner_thought, importance,
                    half_life_days, rebound_count, is_permanent, embedding,
                    keywords, last_recalled_at, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?)""",
                (char_id, user_id, summary, inner_thought, importance, half_life_days, is_permanent, emb_json, keywords, now, now)
            )
            await db.commit()
            return cursor.lastrowid

    async def update_memory_rebound(self, memory_id: int):
        now = datetime.now(timezone.utc).isoformat()
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """UPDATE memory_episodes SET
                    rebound_count = rebound_count + 1,
                    last_recalled_at = ?
                   WHERE id = ?""",
                (now, memory_id)
            )
            await db.commit()

    async def toggle_memory_permanent(self, memory_id: int, is_permanent: int):
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("UPDATE memory_episodes SET is_permanent = ? WHERE id = ?", (is_permanent, memory_id))
            await db.commit()

    async def delete_memory(self, memory_id: int):
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("DELETE FROM memory_episodes WHERE id = ?", (memory_id,))
            await db.commit()

    # --- 七维心情与四道闸 CRUD ---
    async def get_mood(self, char_id: int) -> Dict[str, Any]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("SELECT * FROM character_moods WHERE character_id = ?", (char_id,)) as cursor:
                row = await cursor.fetchone()
                if row:
                    return dict(row)
                else:
                    now = datetime.now(timezone.utc).isoformat()
                    await db.execute(
                        """INSERT OR IGNORE INTO character_moods (
                            character_id, happy, wronged, tsundere, lazy, touched, shy, alert, last_updated_at
                        ) VALUES (?, 50.0, 10.0, 30.0, 40.0, 20.0, 15.0, 10.0, ?)""",
                        (char_id, now)
                    )
                    await db.commit()
                    return {
                        "character_id": char_id,
                        "happy": 50.0,
                        "wronged": 10.0,
                        "tsundere": 30.0,
                        "lazy": 40.0,
                        "touched": 20.0,
                        "shy": 15.0,
                        "alert": 10.0,
                        "step_limit": 20.0,
                        "deadband": 3.0,
                        "extreme_damping": 0.6,
                        "overnight_decay": 0.25
                    }

    async def update_mood(self, char_id: int, mood_data: Dict[str, Any]):
        now = datetime.now(timezone.utc).isoformat()
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """INSERT INTO character_moods (
                    character_id, happy, wronged, tsundere, lazy, touched, shy, alert,
                    step_limit, deadband, extreme_damping, overnight_decay, last_updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(character_id) DO UPDATE SET
                    happy = excluded.happy,
                    wronged = excluded.wronged,
                    tsundere = excluded.tsundere,
                    lazy = excluded.lazy,
                    touched = excluded.touched,
                    shy = excluded.shy,
                    alert = excluded.alert,
                    step_limit = excluded.step_limit,
                    deadband = excluded.deadband,
                    extreme_damping = excluded.extreme_damping,
                    overnight_decay = excluded.overnight_decay,
                    last_updated_at = excluded.last_updated_at""",
                (
                    char_id,
                    mood_data.get("happy", 50.0),
                    mood_data.get("wronged", 10.0),
                    mood_data.get("tsundere", 30.0),
                    mood_data.get("lazy", 40.0),
                    mood_data.get("touched", 20.0),
                    mood_data.get("shy", 15.0),
                    mood_data.get("alert", 10.0),
                    mood_data.get("step_limit", 20.0),
                    mood_data.get("deadband", 3.0),
                    mood_data.get("extreme_damping", 0.6),
                    mood_data.get("overnight_decay", 0.25),
                    now
                )
            )
            await db.commit()

    # ==========================================
    # 全局设置与主人配置 (Global Settings & Master)
    # ==========================================
    async def get_setting(self, key: str, default: str = "") -> str:
        async with aiosqlite.connect(self.db_path) as db:
            async with db.execute("SELECT value FROM global_settings WHERE key = ?", (key,)) as cursor:
                row = await cursor.fetchone()
                return str(row[0]) if row else default

    async def set_setting(self, key: str, value: str):
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                "INSERT INTO global_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, str(value))
            )
            await db.commit()

    async def get_all_settings(self) -> Dict[str, str]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("SELECT key, value FROM global_settings") as cursor:
                rows = await cursor.fetchall()
                return {r["key"]: r["value"] for r in rows}

    async def get_master_qqs(self) -> List[str]:
        raw = await self.get_setting("master_qq", "")
        if not raw:
            return []
        import re
        return [q.strip() for q in re.split(r"[,，\s]+", raw) if q.strip()]

    async def set_master_qq(self, master_qq: str):
        await self.set_setting("master_qq", master_qq.strip())

    async def is_master(self, user_id: str) -> bool:
        if not user_id:
            return False
        masters = await self.get_master_qqs()
        return str(user_id).strip() in masters

    async def get_group_whitelist_mode(self) -> bool:
        val = await self.get_setting("group_whitelist_mode", "1")
        return str(val).strip() == "1"

    async def set_group_whitelist_mode(self, enabled: bool):
        await self.set_setting("group_whitelist_mode", "1" if enabled else "0")

    # ==========================================
    # 白名单与黑名单权限管控 (Access Control: Whitelist & Blacklist)
    # ==========================================
    async def get_access_list(
        self,
        list_type: Optional[str] = None,
        target_type: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        query = "SELECT * FROM access_control WHERE 1=1"
        params = []
        if list_type:
            query += " AND list_type = ?"
            params.append(list_type)
        if target_type:
            query += " AND target_type = ?"
            params.append(target_type)
        query += " ORDER BY id DESC"

        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(query, params) as cursor:
                rows = await cursor.fetchall()
                return [dict(r) for r in rows]

    async def save_access_control(self, data: Dict[str, Any]) -> int:
        target_id = str(data.get("target_id", "")).strip()
        target_type = str(data.get("target_type", "user")).strip()
        list_type = str(data.get("list_type", "whitelist")).strip()
        remark = str(data.get("remark", "")).strip()
        allow_chat = 1 if data.get("allow_chat", True) else 0
        allow_commands = 1 if data.get("allow_commands", False) else 0
        allow_proactive = 1 if data.get("allow_proactive", False) else 0
        now = datetime.now(timezone.utc).isoformat()

        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                """INSERT INTO access_control (
                    target_id, target_type, list_type, remark,
                    allow_chat, allow_commands, allow_proactive,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(target_id) DO UPDATE SET
                    target_type = excluded.target_type,
                    list_type = excluded.list_type,
                    remark = excluded.remark,
                    allow_chat = excluded.allow_chat,
                    allow_commands = excluded.allow_commands,
                    allow_proactive = excluded.allow_proactive,
                    updated_at = excluded.updated_at""",
                (target_id, target_type, list_type, remark, allow_chat, allow_commands, allow_proactive, now, now)
            )
            await db.commit()
            return cursor.lastrowid

    async def delete_access_control(self, target_id_or_id: str) -> bool:
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                "DELETE FROM access_control WHERE target_id = ? OR id = ?",
                (str(target_id_or_id), str(target_id_or_id))
            )
            await db.commit()
            return True

    async def is_blacklisted(self, target_id: str) -> bool:
        if not target_id:
            return False
        async with aiosqlite.connect(self.db_path) as db:
            async with db.execute(
                "SELECT 1 FROM access_control WHERE target_id = ? AND list_type = 'blacklist' LIMIT 1",
                (str(target_id).strip(),)
            ) as cursor:
                return (await cursor.fetchone()) is not None

    async def is_group_whitelisted(self, group_id: str) -> bool:
        if not group_id:
            return False
        async with aiosqlite.connect(self.db_path) as db:
            async with db.execute(
                "SELECT 1 FROM access_control WHERE target_id = ? AND target_type = 'group' AND list_type = 'whitelist' LIMIT 1",
                (str(group_id).strip(),)
            ) as cursor:
                return (await cursor.fetchone()) is not None

    async def get_user_access(self, user_id: str) -> Optional[Dict[str, Any]]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT * FROM access_control WHERE target_id = ? LIMIT 1",
                (str(user_id).strip(),)
            ) as cursor:
                row = await cursor.fetchone()
                return dict(row) if row else None

    async def check_permission(
        self,
        user_id: str,
        group_id: Optional[str] = None,
        action: str = "chat"
    ) -> tuple[bool, str]:
        """统一权限判定：
        1. 黑名单绝对屏蔽（用户或群在黑名单中，一律静默拒绝）
        2. 主人特权直通（主人拥有全部权限）
        3. 群聊白名单过滤（群聊严格白名单模式下，未在白名单的群一律静默拒绝）
        4. 用户细粒度权限校验（针对 chat, commands, proactive 分别校验白名单开关）
        """
        user_str = str(user_id).strip()
        group_str = str(group_id).strip() if group_id else ""

        # 1. 检查黑名单
        if await self.is_blacklisted(user_str):
            return False, "用户已被列入黑名单"
        if group_str and await self.is_blacklisted(group_str):
            return False, "群聊已被列入黑名单"

        # 2. 检查主人直通
        if await self.is_master(user_str):
            return True, "主人至高特权放行"

        # 3. 检查群聊白名单严格模式
        if group_str:
            is_strict = await self.get_group_whitelist_mode()
            if is_strict and not await self.is_group_whitelisted(group_str):
                return False, f"群聊 {group_str} 未加入白名单（群聊白名单严格模式已启用）"

        # 4. 细粒度用户权限
        user_access = await self.get_user_access(user_str)
        if action == "commands":
            if user_access and user_access.get("list_type") == "whitelist":
                if user_access.get("allow_commands"):
                    return True, "白名单用户已被授权执行快捷指令"
            return False, "需要主人特权或白名单指令授权"

        elif action == "proactive":
            if user_access and user_access.get("list_type") == "whitelist":
                if user_access.get("allow_proactive"):
                    return True, "白名单用户已被授权主动搭讪"
            return False, "未授权主动搭讪"

        elif action == "chat":
            user_wl_mode = await self.get_setting("user_whitelist_mode", "0")
            if user_wl_mode == "1":
                if not (user_access and user_access.get("list_type") == "whitelist" and user_access.get("allow_chat")):
                    return False, "私聊白名单模式已开启，用户未在对话白名单中"
            return True, "放行对话"

        return True, "放行"

    # ==========================================
    # 人设避坑铁律与纠偏知识库 (Persona Corrections)
    # ==========================================
    async def get_persona_corrections(self, character_id: Optional[int] = None) -> List[Dict[str, Any]]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            if character_id:
                query = "SELECT * FROM persona_corrections WHERE character_id = ? OR character_id = 0 ORDER BY id DESC"
                params = (character_id,)
            else:
                query = "SELECT * FROM persona_corrections ORDER BY id DESC"
                params = ()
            async with db.execute(query, params) as cursor:
                rows = await cursor.fetchall()
                return [dict(r) for r in rows]

    async def add_persona_correction(
        self,
        character_id: int,
        human_feedback: str,
        scene_trigger: str = "",
        bad_reply: str = "",
        good_example: str = ""
    ) -> int:
        now = datetime.now(timezone.utc).isoformat()
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                """INSERT INTO persona_corrections (
                    character_id, scene_trigger, bad_reply, human_feedback, good_example, created_at
                ) VALUES (?, ?, ?, ?, ?, ?)""",
                (character_id, scene_trigger, bad_reply, human_feedback, good_example, now)
            )
            await db.commit()
            return cursor.lastrowid

    async def delete_persona_correction(self, corr_id: int) -> bool:
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute("DELETE FROM persona_corrections WHERE id = ?", (corr_id,))
            await db.commit()
            return cursor.rowcount > 0

    async def increment_correction_hit(self, corr_id: int):
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("UPDATE persona_corrections SET hit_count = hit_count + 1 WHERE id = ?", (corr_id,))
            await db.commit()

    # ==========================================
    # 关键词快捷自动回复 (Quick Keywords)
    # ==========================================
    async def get_keywords(self) -> List[Dict[str, Any]]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("SELECT * FROM quick_keywords ORDER BY id DESC") as cursor:
                rows = await cursor.fetchall()
                result = []
                for r in rows:
                    item = dict(r)
                    try:
                        item["responses"] = json.loads(item["responses"])
                    except Exception:
                        item["responses"] = [item["responses"]]
                    result.append(item)
                return result

    async def save_keyword(self, data: Dict[str, Any]) -> int:
        now = datetime.now(timezone.utc).isoformat()
        kw_id = data.get("id")
        keyword = data.get("keyword", "").strip()
        match_mode = data.get("match_mode", "exact")
        responses = data.get("responses", [])
        if isinstance(responses, str):
            responses = [responses]
        responses_json = json.dumps(responses, ensure_ascii=False)
        enabled = 1 if data.get("enabled", True) else 0

        async with aiosqlite.connect(self.db_path) as db:
            if kw_id:
                await db.execute(
                    """UPDATE quick_keywords SET
                        keyword = ?, match_mode = ?, responses = ?, enabled = ?
                    WHERE id = ?""",
                    (keyword, match_mode, responses_json, enabled, kw_id)
                )
                await db.commit()
                return kw_id
            else:
                cursor = await db.execute(
                    """INSERT OR REPLACE INTO quick_keywords (
                        keyword, match_mode, responses, enabled, created_at
                    ) VALUES (?, ?, ?, ?, ?)""",
                    (keyword, match_mode, responses_json, enabled, now)
                )
                await db.commit()
                return cursor.lastrowid

    async def delete_keyword(self, kw_id: int) -> bool:
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute("DELETE FROM quick_keywords WHERE id = ?", (kw_id,))
            await db.commit()
            return cursor.rowcount > 0

    async def match_keyword(self, text: str) -> Optional[str]:
        if not text:
            return None
        text_clean = text.strip()
        keywords = await self.get_keywords()
        import re
        for kw in keywords:
            if not kw.get("enabled"):
                continue
            k_word = kw.get("keyword", "")
            mode = kw.get("match_mode", "exact")
            matched = False
            if mode == "exact":
                matched = (text_clean == k_word)
            elif mode == "fuzzy":
                matched = (k_word in text_clean)
            elif mode == "regex":
                try:
                    matched = bool(re.search(k_word, text_clean))
                except re.error:
                    pass
            if matched:
                responses = kw.get("responses", [])
                if responses:
                    return random.choice(responses)
        return None

    # ==========================================
    # Ollama 本地双擎配置
    # ==========================================
    async def get_ollama_settings(self) -> Dict[str, str]:
        settings = await self.get_all_settings()
        return {
            "ollama_host": settings.get("ollama_host", "http://localhost:11434"),
            "embedding_model": settings.get("embedding_model", "bge-m3:latest"),
            "chat_model": settings.get("chat_model", "deepseek-r1:8b"),
        }

    async def save_ollama_settings(self, host: str, model: str, chat_model: str = ""):
        await self.set_setting("ollama_host", host.strip().rstrip("/"))
        await self.set_setting("embedding_model", model.strip())
        if chat_model:
            await self.set_setting("chat_model", chat_model.strip())

    # ==========================================
    # 主动搭讪与节律配置
    # ==========================================
    async def get_proactive_config(self) -> Dict[str, Any]:
        settings = await self.get_all_settings()
        return {
            "enabled": settings.get("proactive_enabled", "1") == "1",
            "daily_max": int(settings.get("proactive_daily_max", "5")),
            "inactivity_hours": float(settings.get("proactive_inactivity_hours", "2.0")),
            "quiet_start": settings.get("proactive_quiet_start", "23:30"),
            "quiet_end": settings.get("proactive_quiet_end", "08:00"),
        }

    async def save_proactive_config(self, data: Dict[str, Any]):
        if "enabled" in data:
            await self.set_setting("proactive_enabled", "1" if data["enabled"] else "0")
        if "daily_max" in data:
            await self.set_setting("proactive_daily_max", str(data["daily_max"]))
        if "inactivity_hours" in data:
            await self.set_setting("proactive_inactivity_hours", str(data["inactivity_hours"]))
        if "quiet_start" in data:
            await self.set_setting("proactive_quiet_start", str(data["quiet_start"]))
        if "quiet_end" in data:
            await self.set_setting("proactive_quiet_end", str(data["quiet_end"]))

    # ==========================================
    # 多模态视觉识图与表情包解析配置 (Vision & Meme)
    # ==========================================
    async def get_vision_settings(self) -> Dict[str, Any]:
        settings = await self.get_all_settings()
        return {
            "enabled": settings.get("vision_enabled", "1") == "1",
            "mode": settings.get("vision_mode", "auto"),  # auto | ollama | api | passthrough | disabled
            "ollama_model": settings.get("vision_ollama_model", ""),
            "api_base": settings.get("vision_api_base", "https://api.siliconflow.cn/v1"),
            "api_key": settings.get("vision_api_key", ""),
            "api_model": settings.get("vision_api_model", "Qwen/Qwen2.5-VL-72B-Instruct"),
            "prompt": settings.get(
                "vision_prompt",
                "请用一句话简要描述这张图片或表情包的内容与配文字。如果图片是表情包，请重点指出其表达的情绪、梗以及图片中的文字。请直接输出描述，格式如：[表情包：小猫探头，配字“真的吗我不信”，带有调侃怀疑意味]"
            ),
        }

    async def save_vision_settings(self, data: Dict[str, Any]):
        if "enabled" in data or "vision_enabled" in data:
            val = data.get("enabled", data.get("vision_enabled"))
            await self.set_setting("vision_enabled", "1" if val else "0")
        if "mode" in data or "vision_mode" in data:
            val = data.get("mode", data.get("vision_mode"))
            await self.set_setting("vision_mode", str(val))
        if "ollama_model" in data or "vision_ollama_model" in data:
            val = data.get("ollama_model", data.get("vision_ollama_model"))
            await self.set_setting("vision_ollama_model", str(val).strip())
        if "api_base" in data or "vision_api_base" in data:
            val = data.get("api_base", data.get("vision_api_base"))
            await self.set_setting("vision_api_base", str(val).strip())
        if "api_key" in data or "vision_api_key" in data:
            val = data.get("api_key", data.get("vision_api_key"))
            await self.set_setting("vision_api_key", str(val).strip())
        if "api_model" in data or "vision_api_model" in data:
            val = data.get("api_model", data.get("vision_api_model"))
            await self.set_setting("vision_api_model", str(val).strip())
        if "prompt" in data or "vision_prompt" in data:
            val = data.get("prompt", data.get("vision_prompt"))
            await self.set_setting("vision_prompt", str(val).strip())

    # ==========================================
    # 动态表情包 AI 生图配置 (Emoji Image Generation)
    # ==========================================
    async def get_emoji_gen_settings(self) -> Dict[str, Any]:
        settings = await self.get_all_settings()
        return {
            "enabled": settings.get("emoji_gen_enabled", "1") == "1",
            "api_base": settings.get("emoji_gen_api_base", "https://api.siliconflow.cn/v1"),
            "api_key": settings.get("emoji_gen_api_key", ""),
            "model": settings.get("emoji_gen_model", "black-forest-labs/FLUX.1-schnell"),
            "repeat_threshold": int(settings.get("emoji_gen_repeat_threshold", "2")),
            "cooldown_rounds": int(settings.get("emoji_cooldown_rounds", settings.get("emoji_gen_repeat_threshold", "5"))),
            "prompt_prefix": settings.get(
                "emoji_gen_prompt_prefix",
                "二次元Q版表情包贴纸，可爱动漫角色贴纸，白底，简短生动的夸张表情动作，"
            ),
            "prompt_suffix": settings.get(
                "emoji_gen_prompt_suffix",
                "，chibi anime sticker, white background, expressive emote, meme style, high quality"
            ),
            "size": settings.get("emoji_gen_size", "512x512"),
        }

    async def save_emoji_gen_settings(self, data: Dict[str, Any]):
        if "enabled" in data:
            await self.set_setting("emoji_gen_enabled", "1" if data["enabled"] else "0")
        if "api_base" in data:
            await self.set_setting("emoji_gen_api_base", str(data["api_base"]).strip())
        if "api_key" in data:
            await self.set_setting("emoji_gen_api_key", str(data["api_key"]).strip())
        if "model" in data:
            await self.set_setting("emoji_gen_model", str(data["model"]).strip())
        if "cooldown_rounds" in data:
            await self.set_setting("emoji_cooldown_rounds", str(data["cooldown_rounds"]).strip())
        if "repeat_threshold" in data:
            await self.set_setting("emoji_gen_repeat_threshold", str(data["repeat_threshold"]).strip())
        if "prompt_prefix" in data:
            await self.set_setting("emoji_gen_prompt_prefix", str(data["prompt_prefix"]).strip())
        if "prompt_suffix" in data:
            await self.set_setting("emoji_gen_prompt_suffix", str(data["prompt_suffix"]).strip())
        if "size" in data:
            await self.set_setting("emoji_gen_size", str(data["size"]).strip())

    # ==========================================
    # 多服务商 LLM 提供商配置与热切换 (LLM Providers)
    # ==========================================
    @staticmethod
    def _mask_api_key(key: str) -> str:
        key = (key or "").strip()
        if not key:
            return ""
        if len(key) <= 8:
            return "****"
        return f"{key[:4]}{'*' * min(12, len(key) - 8)}{key[-4:]}"

    @staticmethod
    def _normalize_models(raw_models: Any) -> List[Dict[str, str]]:
        if isinstance(raw_models, str):
            try:
                raw_models = json.loads(raw_models)
            except Exception:
                raw_models = []
        result: List[Dict[str, str]] = []
        seen = set()
        if isinstance(raw_models, list):
            for item in raw_models:
                if isinstance(item, str):
                    mid = item.strip()
                    mname = mid
                    is_multi = False
                elif isinstance(item, dict):
                    mid = str(item.get("id") or item.get("model") or "").strip()
                    mname = str(item.get("name") or item.get("label") or mid).strip()
                    is_multi = bool(item.get("is_multimodal", False))
                else:
                    continue
                if mid and mid not in seen:
                    seen.add(mid)
                    result.append({"id": mid, "name": mname or mid, "is_multimodal": is_multi})
        return result

    def _parse_provider_row(self, row: Any, include_secret: bool = False) -> Dict[str, Any]:
        d = dict(row)
        raw_key = str(d.get("api_key") or "").strip()
        models = self._normalize_models(d.get("models"))
        default_model = str(d.get("default_model") or "").strip()
        if not default_model and models:
            default_model = models[0]["id"]
        res = {
            "id": str(d.get("id") or "").strip(),
            "name": str(d.get("name") or "").strip(),
            "base_url": str(d.get("base_url") or "").strip(),
            "protocol": str(d.get("protocol") or "openai_chat").strip(),
            "models": models,
            "default_model": default_model,
            "is_builtin": bool(d.get("is_builtin", 0)),
            "is_active": bool(d.get("is_active", 0)),
            "sort_order": int(d.get("sort_order", 100)),
            "has_key": bool(raw_key),
            "api_key_masked": self._mask_api_key(raw_key),
            "created_at": d.get("created_at") or "",
            "updated_at": d.get("updated_at") or "",
        }
        if include_secret:
            res["api_key"] = raw_key
        return res

    async def _seed_builtin_providers(self, db: aiosqlite.Connection):
        """不再自动预置任何默认服务商（全部由用户按需添加）；同时清理旧版残留的空密钥预置项"""
        async with db.execute("SELECT value FROM global_settings WHERE key = 'llm_providers_cleaned_v2'") as cur:
            row = await cur.fetchone()
        if not (row and row[0] == "1"):
            await db.execute("DELETE FROM llm_providers WHERE is_builtin = 1 AND (api_key IS NULL OR api_key = '')")
            await db.execute("UPDATE llm_providers SET is_builtin = 0")
            await db.execute(
                "INSERT OR REPLACE INTO global_settings (key, value) VALUES ('llm_providers_cleaned_v2', '1')"
            )
            await db.commit()

    async def get_llm_providers(self, include_secret: bool = False) -> List[Dict[str, Any]]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT * FROM llm_providers ORDER BY is_builtin DESC, sort_order ASC, created_at ASC"
            ) as cursor:
                rows = await cursor.fetchall()
                return [self._parse_provider_row(r, include_secret=include_secret) for r in rows]

    async def get_llm_provider(self, provider_id: str, include_secret: bool = False) -> Optional[Dict[str, Any]]:
        pid = str(provider_id or "").strip()
        if not pid:
            return None
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("SELECT * FROM llm_providers WHERE id = ?", (pid,)) as cursor:
                row = await cursor.fetchone()
                return self._parse_provider_row(row, include_secret=include_secret) if row else None

    async def get_active_llm_provider(self, include_secret: bool = True) -> Optional[Dict[str, Any]]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT * FROM llm_providers WHERE is_active = 1 LIMIT 1"
            ) as cursor:
                row = await cursor.fetchone()
                if row:
                    return self._parse_provider_row(row, include_secret=include_secret)
            async with db.execute(
                "SELECT * FROM llm_providers ORDER BY sort_order ASC, created_at ASC LIMIT 1"
            ) as cursor:
                row = await cursor.fetchone()
                return self._parse_provider_row(row, include_secret=include_secret) if row else None

    async def save_llm_provider(self, data: Dict[str, Any]) -> Dict[str, Any]:
        pid = str(data.get("id") or "").strip().lower()
        name = str(data.get("name") or "").strip() or pid
        base_url = str(data.get("base_url") or "").strip().rstrip("/")
        protocol = str(data.get("protocol") or "openai_chat").strip()
        if protocol not in ("openai_chat", "openai_responses", "anthropic"):
            protocol = "openai_chat"
        models = self._normalize_models(data.get("models"))
        default_model = str(data.get("default_model") or "").strip()
        if not default_model and models:
            default_model = models[0]["id"]
        elif default_model and all(m["id"] != default_model for m in models):
            models.insert(0, {"id": default_model, "name": default_model, "is_multimodal": False})

        now = datetime.now(timezone.utc).isoformat()
        incoming_key = data.get("api_key")
        clear_key = bool(data.get("clear_api_key", False))

        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("SELECT * FROM llm_providers WHERE id = ?", (pid,)) as cursor:
                existing = await cursor.fetchone()

            if existing:
                old_key = str(existing["api_key"] or "")
                if clear_key:
                    final_key = ""
                elif incoming_key is not None and str(incoming_key).strip() != "":
                    final_key = str(incoming_key).strip()
                else:
                    final_key = old_key

                await db.execute(
                    """UPDATE llm_providers SET
                        name = ?, base_url = ?, api_key = ?, protocol = ?,
                        models = ?, default_model = ?, updated_at = ?
                    WHERE id = ?""",
                    (
                        name,
                        base_url or existing["base_url"],
                        final_key,
                        protocol,
                        json.dumps(models, ensure_ascii=False),
                        default_model,
                        now,
                        pid,
                    ),
                )
            else:
                final_key = "" if clear_key else str(incoming_key or "").strip()
                await db.execute(
                    """INSERT INTO llm_providers (
                        id, name, base_url, api_key, protocol, models, default_model,
                        is_builtin, is_active, sort_order, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 0, 0, 100, ?, ?)""",
                    (
                        pid,
                        name,
                        base_url,
                        final_key,
                        protocol,
                        json.dumps(models, ensure_ascii=False),
                        default_model,
                        now,
                        now,
                    ),
                )
            # 同步更新已绑定该服务商的角色的多模态标记（按模型目录中对应模型的 is_multimodal）
            model_multi_map = {m["id"]: (1 if m.get("is_multimodal") else 0) for m in models}
            async with db.execute(
                "SELECT id, llm_model FROM characters WHERE llm_provider = 'cloud' AND llm_provider_id = ?",
                (pid,),
            ) as c_cur:
                bound_chars = await c_cur.fetchall()
            for bc in bound_chars:
                bm = str(bc["llm_model"] or "").strip() or default_model
                if bm in model_multi_map:
                    await db.execute(
                        "UPDATE characters SET llm_is_multimodal = ?, updated_at = ? WHERE id = ?",
                        (model_multi_map[bm], now, bc["id"]),
                    )
            await db.commit()

        saved = await self.get_llm_provider(pid, include_secret=False)
        return saved or {}

    async def delete_llm_provider(self, provider_id: str) -> bool:
        pid = str(provider_id or "").strip()
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("SELECT is_active FROM llm_providers WHERE id = ?", (pid,)) as cur:
                row = await cur.fetchone()
            if not row:
                return False

            was_active = bool(row["is_active"])
            await db.execute("DELETE FROM llm_providers WHERE id = ?", (pid,))
            # 若有角色绑定该服务商，自动切回全局跟随
            await db.execute(
                "UPDATE characters SET llm_provider_id = 'global' WHERE llm_provider_id = ?",
                (pid,),
            )
            if was_active:
                await db.execute(
                    """UPDATE llm_providers SET is_active = 1
                    WHERE id = (
                        SELECT id FROM llm_providers
                        ORDER BY (CASE WHEN api_key != '' THEN 0 ELSE 1 END), sort_order ASC
                        LIMIT 1
                    )"""
                )
            await db.commit()
            return True

    async def activate_llm_provider(
        self, provider_id: str, default_model: Optional[str] = None
    ) -> Optional[Dict[str, Any]]:
        pid = str(provider_id or "").strip()
        now = datetime.now(timezone.utc).isoformat()
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("SELECT * FROM llm_providers WHERE id = ?", (pid,)) as cur:
                row = await cur.fetchone()
            if not row:
                return None

            await db.execute("UPDATE llm_providers SET is_active = 0")
            if default_model and default_model.strip():
                await db.execute(
                    "UPDATE llm_providers SET is_active = 1, default_model = ?, updated_at = ? WHERE id = ?",
                    (default_model.strip(), now, pid),
                )
            else:
                await db.execute(
                    "UPDATE llm_providers SET is_active = 1, updated_at = ? WHERE id = ?",
                    (now, pid),
                )
            await db.commit()

        return await self.get_llm_provider(pid, include_secret=True)

    async def bind_character_provider(
        self, char_id: int, provider_id: str, model: Optional[str] = None
    ) -> Optional[Dict[str, Any]]:
        """为指定角色即时热切换绑定的云端服务商与模型"""
        provider = await self.get_llm_provider(provider_id, include_secret=True)
        if not provider:
            return None
        chosen_model = (model or "").strip() or provider.get("default_model") or "deepseek-chat"
        model_meta = next((m for m in (provider.get("models") or []) if m.get("id") == chosen_model), None)
        is_multimodal = 1 if (model_meta and model_meta.get("is_multimodal")) else 0
        now = datetime.now(timezone.utc).isoformat()
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """UPDATE characters SET
                    llm_provider = 'cloud',
                    llm_provider_id = ?,
                    llm_api_url = ?,
                    llm_model = ?,
                    llm_is_multimodal = ?,
                    updated_at = ?
                WHERE id = ?""",
                (
                    provider["id"],
                    provider.get("base_url") or "",
                    chosen_model,
                    is_multimodal,
                    now,
                    int(char_id),
                ),
            )
            await db.commit()
        return await self.get_character_by_id(int(char_id))

    async def reset_builtin_provider_models(self, provider_id: str) -> Optional[Dict[str, Any]]:
        pid = str(provider_id or "").strip()
        preset = next((x for x in BUILTIN_LLM_PROVIDERS if x["id"] == pid), None)
        if not preset:
            return None
        now = datetime.now(timezone.utc).isoformat()
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                "UPDATE llm_providers SET models = ?, default_model = ?, updated_at = ? WHERE id = ?",
                (
                    json.dumps(preset["models"], ensure_ascii=False),
                    preset["default_model"],
                    now,
                    pid,
                ),
            )
            await db.commit()
        return await self.get_llm_provider(pid, include_secret=False)

    # =========================================================================
    # 自动刷哔哩哔哩（B站）配置、日志、互动与每日 Token 消耗管理
    # =========================================================================

    @staticmethod
    def _default_bilibili_config(char_id: int) -> Dict[str, Any]:
        return {
            "character_id": int(char_id),
            "enabled": 0,
            "dry_run": 1,
            "bot_uid": "",
            "bot_name": "",
            "cookie_sessdata": "",
            "cookie_bili_jct": "",
            "master_bili_uid": "",
            "master_bili_name": "",
            "bili_master_callname": "",
            "interval_minutes": 60,
            "jitter_minutes": 15,
            "poll_interval_seconds": 180,
            "sources": ["popular"],
            "interest_keywords": [],
            "preferred_tids": [],
            "follow_uids": [],
            "max_videos_per_run": 3,
            "comment_min_score": 8,
            "at_master_on_comment": 1,
            "reply_others_enabled": 1,
            "reply_master_at_enabled": 1,
            "daily_comment_limit": 5,
            "daily_reply_limit": 15,
            "max_thread_turns_per_user": 2,
            "comment_cooldown_minutes": 45,
            "daily_token_limit": 30000,
            "quota_persona_mode": "phone_taken",
            "quota_persona_custom": "",
            "notify_qq_on_quota_exhausted": 1,
            "max_video_age_days": 7,
            "strict_tag_filter": 1,
            "llm_max_tokens": 2000,
            "respect_sleep": 1,
            "inject_to_prompt": 1,
            "qq_sync_share_enabled": 0,
            "updated_at": "",
        }

    @staticmethod
    def _format_bilibili_config(row: Dict[str, Any], include_secret: bool = False) -> Dict[str, Any]:
        cfg = dict(row)
        for jkey, default_val in (
            ("sources", ["popular"]),
            ("interest_keywords", []),
            ("preferred_tids", []),
            ("follow_uids", []),
        ):
            raw = cfg.get(jkey)
            if isinstance(raw, str):
                try:
                    parsed = json.loads(raw)
                    cfg[jkey] = parsed if isinstance(parsed, list) else default_val
                except Exception:
                    cfg[jkey] = default_val
            elif not isinstance(raw, list):
                cfg[jkey] = default_val

        has_sess = bool((cfg.get("cookie_sessdata") or "").strip())
        has_jct = bool((cfg.get("cookie_bili_jct") or "").strip())
        cfg["has_cookie"] = has_sess and has_jct
        cfg["has_sessdata"] = has_sess
        cfg["has_bili_jct"] = has_jct
        if not include_secret:
            cfg["cookie_sessdata"] = ""
            cfg["cookie_bili_jct"] = ""
        return cfg

    async def get_bilibili_config(
        self, char_id: int, include_secret: bool = False
    ) -> Dict[str, Any]:
        cid = int(char_id)
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT * FROM bilibili_configs WHERE character_id = ?", (cid,)
            ) as cur:
                row = await cur.fetchone()
        if not row:
            return self._format_bilibili_config(
                self._default_bilibili_config(cid), include_secret=include_secret
            )
        return self._format_bilibili_config(dict(row), include_secret=include_secret)

    async def list_enabled_bilibili_configs(
        self, include_secret: bool = True
    ) -> List[Dict[str, Any]]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT * FROM bilibili_configs WHERE enabled = 1 ORDER BY character_id ASC"
            ) as cur:
                rows = await cur.fetchall()
        return [
            self._format_bilibili_config(dict(r), include_secret=include_secret)
            for r in rows
        ]

    async def upsert_bilibili_config(
        self, char_id: int, data: Dict[str, Any]
    ) -> Dict[str, Any]:
        cid = int(char_id)
        existing = await self.get_bilibili_config(cid, include_secret=True)
        merged = dict(existing)

        json_fields = {"sources", "interest_keywords", "preferred_tids", "follow_uids"}
        int_fields = {
            "enabled", "dry_run", "interval_minutes", "jitter_minutes",
            "poll_interval_seconds", "max_videos_per_run", "comment_min_score",
            "at_master_on_comment", "reply_others_enabled", "reply_master_at_enabled",
            "daily_comment_limit", "daily_reply_limit", "max_thread_turns_per_user",
            "comment_cooldown_minutes", "daily_token_limit",
            "notify_qq_on_quota_exhausted", "max_video_age_days", "strict_tag_filter",
            "llm_max_tokens", "respect_sleep", "inject_to_prompt",
            "qq_sync_share_enabled",
        }
        str_fields = {
            "bot_uid", "bot_name", "master_bili_uid", "master_bili_name",
            "bili_master_callname", "quota_persona_mode", "quota_persona_custom",
        }

        for k in int_fields:
            if k in data and data[k] is not None:
                merged[k] = int(data[k])
        for k in str_fields:
            if k in data and data[k] is not None:
                merged[k] = str(data[k]).strip()
        for k in json_fields:
            if k in data and data[k] is not None:
                val = data[k]
                if isinstance(val, list):
                    merged[k] = [str(x).strip() for x in val if str(x).strip()]
                elif isinstance(val, str):
                    try:
                        parsed = json.loads(val)
                        merged[k] = parsed if isinstance(parsed, list) else []
                    except Exception:
                        merged[k] = [x.strip() for x in val.split(",") if x.strip()]

        # 凭证字段：非空覆盖，显式 clear_cookie=True 时清空，空串保留原值
        if data.get("clear_cookie"):
            merged["cookie_sessdata"] = ""
            merged["cookie_bili_jct"] = ""
            merged["bot_uid"] = ""
            merged["bot_name"] = ""
        else:
            if "cookie_sessdata" in data and str(data["cookie_sessdata"] or "").strip():
                merged["cookie_sessdata"] = str(data["cookie_sessdata"]).strip()
            if "cookie_bili_jct" in data and str(data["cookie_bili_jct"] or "").strip():
                merged["cookie_bili_jct"] = str(data["cookie_bili_jct"]).strip()

        # 参数安全边界约束
        merged["interval_minutes"] = max(15, min(1440, int(merged.get("interval_minutes", 60))))
        merged["jitter_minutes"] = max(0, min(120, int(merged.get("jitter_minutes", 15))))
        merged["poll_interval_seconds"] = max(60, min(3600, int(merged.get("poll_interval_seconds", 180))))
        merged["max_videos_per_run"] = max(1, min(10, int(merged.get("max_videos_per_run", 3))))
        merged["comment_min_score"] = max(1, min(10, int(merged.get("comment_min_score", 8))))
        merged["daily_comment_limit"] = max(0, min(30, int(merged.get("daily_comment_limit", 5))))
        merged["daily_reply_limit"] = max(0, min(50, int(merged.get("daily_reply_limit", 15))))
        merged["max_thread_turns_per_user"] = max(1, min(5, int(merged.get("max_thread_turns_per_user", 2))))
        merged["comment_cooldown_minutes"] = max(1, min(720, int(merged.get("comment_cooldown_minutes", 45))))
        merged["daily_token_limit"] = max(0, int(merged.get("daily_token_limit", 30000)))
        merged["max_video_age_days"] = max(0, min(365, int(merged.get("max_video_age_days", 7))))
        merged["strict_tag_filter"] = 1 if int(merged.get("strict_tag_filter", 1)) else 0
        merged["llm_max_tokens"] = max(0, min(32768, int(merged.get("llm_max_tokens", 2000))))
        if not merged.get("sources"):
            merged["sources"] = ["popular"]

        now = datetime.now(timezone.utc).isoformat()
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """INSERT INTO bilibili_configs (
                    character_id, enabled, dry_run, bot_uid, bot_name,
                    cookie_sessdata, cookie_bili_jct, master_bili_uid, master_bili_name,
                    bili_master_callname,
                    interval_minutes, jitter_minutes, poll_interval_seconds,
                    sources, interest_keywords, preferred_tids, follow_uids,
                    max_videos_per_run, comment_min_score, at_master_on_comment,
                    reply_others_enabled, reply_master_at_enabled,
                    daily_comment_limit, daily_reply_limit, max_thread_turns_per_user,
                    comment_cooldown_minutes, daily_token_limit,
                    quota_persona_mode, quota_persona_custom, notify_qq_on_quota_exhausted,
                    max_video_age_days, strict_tag_filter, llm_max_tokens,
                    respect_sleep, inject_to_prompt, qq_sync_share_enabled, updated_at
                ) VALUES (
                    ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?,
                    ?, ?, ?,
                    ?, ?, ?, ?,
                    ?, ?, ?,
                    ?, ?,
                    ?, ?, ?,
                    ?, ?,
                    ?, ?, ?,
                    ?, ?, ?,
                    ?, ?, ?, ?
                )
                ON CONFLICT(character_id) DO UPDATE SET
                    enabled = excluded.enabled,
                    dry_run = excluded.dry_run,
                    bot_uid = excluded.bot_uid,
                    bot_name = excluded.bot_name,
                    cookie_sessdata = excluded.cookie_sessdata,
                    cookie_bili_jct = excluded.cookie_bili_jct,
                    master_bili_uid = excluded.master_bili_uid,
                    master_bili_name = excluded.master_bili_name,
                    bili_master_callname = excluded.bili_master_callname,
                    interval_minutes = excluded.interval_minutes,
                    jitter_minutes = excluded.jitter_minutes,
                    poll_interval_seconds = excluded.poll_interval_seconds,
                    sources = excluded.sources,
                    interest_keywords = excluded.interest_keywords,
                    preferred_tids = excluded.preferred_tids,
                    follow_uids = excluded.follow_uids,
                    max_videos_per_run = excluded.max_videos_per_run,
                    comment_min_score = excluded.comment_min_score,
                    at_master_on_comment = excluded.at_master_on_comment,
                    reply_others_enabled = excluded.reply_others_enabled,
                    reply_master_at_enabled = excluded.reply_master_at_enabled,
                    daily_comment_limit = excluded.daily_comment_limit,
                    daily_reply_limit = excluded.daily_reply_limit,
                    max_thread_turns_per_user = excluded.max_thread_turns_per_user,
                    comment_cooldown_minutes = excluded.comment_cooldown_minutes,
                    daily_token_limit = excluded.daily_token_limit,
                    quota_persona_mode = excluded.quota_persona_mode,
                    quota_persona_custom = excluded.quota_persona_custom,
                    notify_qq_on_quota_exhausted = excluded.notify_qq_on_quota_exhausted,
                    max_video_age_days = excluded.max_video_age_days,
                    strict_tag_filter = excluded.strict_tag_filter,
                    llm_max_tokens = excluded.llm_max_tokens,
                    respect_sleep = excluded.respect_sleep,
                    inject_to_prompt = excluded.inject_to_prompt,
                    qq_sync_share_enabled = excluded.qq_sync_share_enabled,
                    updated_at = excluded.updated_at""",
                (
                    cid,
                    merged["enabled"],
                    merged["dry_run"],
                    merged["bot_uid"],
                    merged["bot_name"],
                    merged["cookie_sessdata"],
                    merged["cookie_bili_jct"],
                    merged["master_bili_uid"],
                    merged["master_bili_name"],
                    merged["bili_master_callname"],
                    merged["interval_minutes"],
                    merged["jitter_minutes"],
                    merged["poll_interval_seconds"],
                    json.dumps(merged["sources"], ensure_ascii=False),
                    json.dumps(merged["interest_keywords"], ensure_ascii=False),
                    json.dumps(merged["preferred_tids"], ensure_ascii=False),
                    json.dumps(merged["follow_uids"], ensure_ascii=False),
                    merged["max_videos_per_run"],
                    merged["comment_min_score"],
                    merged["at_master_on_comment"],
                    merged["reply_others_enabled"],
                    merged["reply_master_at_enabled"],
                    merged["daily_comment_limit"],
                    merged["daily_reply_limit"],
                    merged["max_thread_turns_per_user"],
                    merged["comment_cooldown_minutes"],
                    merged["daily_token_limit"],
                    merged["quota_persona_mode"],
                    merged["quota_persona_custom"],
                    merged["notify_qq_on_quota_exhausted"],
                    merged["max_video_age_days"],
                    merged["strict_tag_filter"],
                    merged["llm_max_tokens"],
                    merged["respect_sleep"],
                    merged["inject_to_prompt"],
                    merged["qq_sync_share_enabled"],
                    now,
                ),
            )
            # 若调高每日限额或设为 0（不限），且当前用量未超新上限，自动解除今日停刷标记
            today = datetime.now().strftime("%Y-%m-%d")
            new_limit = merged["daily_token_limit"]
            if new_limit == 0:
                await db.execute(
                    """UPDATE bilibili_daily_usage
                    SET quota_exhausted = 0, updated_at = ?
                    WHERE character_id = ? AND usage_date = ?""",
                    (now, cid, today),
                )
            else:
                await db.execute(
                    """UPDATE bilibili_daily_usage
                    SET quota_exhausted = CASE WHEN total_tokens >= ? THEN 1 ELSE 0 END,
                        updated_at = ?
                    WHERE character_id = ? AND usage_date = ?""",
                    (new_limit, now, cid, today),
                )
            await db.commit()

        return await self.get_bilibili_config(cid, include_secret=False)

    async def get_bilibili_daily_usage(
        self, char_id: int, usage_date: Optional[str] = None
    ) -> Dict[str, Any]:
        cid = int(char_id)
        day = usage_date or datetime.now().strftime("%Y-%m-%d")
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT * FROM bilibili_daily_usage WHERE character_id = ? AND usage_date = ?",
                (cid, day),
            ) as cur:
                row = await cur.fetchone()
        if not row:
            return {
                "character_id": cid,
                "usage_date": day,
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "total_tokens": 0,
                "videos_browsed": 0,
                "quota_exhausted": 0,
                "exhausted_notified": 0,
                "exhausted_at": "",
                "updated_at": "",
            }
        return dict(row)

    async def add_bilibili_token_usage(
        self,
        char_id: int,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        total_tokens: int = 0,
        videos_inc: int = 0,
        usage_date: Optional[str] = None,
    ) -> Dict[str, Any]:
        cid = int(char_id)
        day = usage_date or datetime.now().strftime("%Y-%m-%d")
        pt = max(0, int(prompt_tokens or 0))
        ct = max(0, int(completion_tokens or 0))
        tt = max(pt + ct, int(total_tokens or 0))
        vi = max(0, int(videos_inc or 0))
        now = datetime.now(timezone.utc).isoformat()
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """INSERT INTO bilibili_daily_usage (
                    character_id, usage_date, prompt_tokens, completion_tokens,
                    total_tokens, videos_browsed, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(character_id, usage_date) DO UPDATE SET
                    prompt_tokens = prompt_tokens + excluded.prompt_tokens,
                    completion_tokens = completion_tokens + excluded.completion_tokens,
                    total_tokens = total_tokens + excluded.total_tokens,
                    videos_browsed = videos_browsed + excluded.videos_browsed,
                    updated_at = excluded.updated_at""",
                (cid, day, pt, ct, tt, vi, now),
            )
            await db.commit()
        return await self.get_bilibili_daily_usage(cid, day)

    async def mark_bilibili_quota_exhausted(
        self,
        char_id: int,
        notified: Optional[bool] = None,
        usage_date: Optional[str] = None,
    ) -> Dict[str, Any]:
        cid = int(char_id)
        day = usage_date or datetime.now().strftime("%Y-%m-%d")
        now = datetime.now(timezone.utc).isoformat()
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """INSERT INTO bilibili_daily_usage (
                    character_id, usage_date, quota_exhausted, exhausted_notified,
                    exhausted_at, updated_at
                ) VALUES (?, ?, 1, ?, ?, ?)
                ON CONFLICT(character_id, usage_date) DO UPDATE SET
                    quota_exhausted = 1,
                    exhausted_notified = CASE
                        WHEN ? IS NOT NULL THEN ?
                        ELSE exhausted_notified
                    END,
                    exhausted_at = CASE
                        WHEN exhausted_at = '' THEN excluded.exhausted_at
                        ELSE exhausted_at
                    END,
                    updated_at = excluded.updated_at""",
                (
                    cid,
                    day,
                    1 if notified else 0,
                    now,
                    now,
                    None if notified is None else (1 if notified else 0),
                    None if notified is None else (1 if notified else 0),
                ),
            )
            await db.commit()
        return await self.get_bilibili_daily_usage(cid, day)

    async def reset_bilibili_daily_usage(
        self, char_id: int, usage_date: Optional[str] = None
    ) -> Dict[str, Any]:
        """重置当日刷站 Token 消耗与停刷状态（面板「归还手机 / 补充流量」）"""
        cid = int(char_id)
        day = usage_date or datetime.now().strftime("%Y-%m-%d")
        now = datetime.now(timezone.utc).isoformat()
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """INSERT INTO bilibili_daily_usage (
                    character_id, usage_date, prompt_tokens, completion_tokens,
                    total_tokens, videos_browsed, quota_exhausted, exhausted_notified,
                    exhausted_at, updated_at
                ) VALUES (?, ?, 0, 0, 0, 0, 0, 0, '', ?)
                ON CONFLICT(character_id, usage_date) DO UPDATE SET
                    prompt_tokens = 0,
                    completion_tokens = 0,
                    total_tokens = 0,
                    videos_browsed = 0,
                    quota_exhausted = 0,
                    exhausted_notified = 0,
                    exhausted_at = '',
                    updated_at = excluded.updated_at""",
                (cid, day, now),
            )
            await db.commit()
        return await self.get_bilibili_daily_usage(cid, day)

    async def has_seen_bilibili_bvid(
        self, char_id: int, bvid: str, within_days: int = 7
    ) -> bool:
        cid = int(char_id)
        bv = str(bvid or "").strip()
        if not bv:
            return False
        async with aiosqlite.connect(self.db_path) as db:
            async with db.execute(
                """SELECT 1 FROM bilibili_logs
                WHERE character_id = ? AND bvid = ?
                  AND datetime(created_at) >= datetime('now', ?)
                LIMIT 1""",
                (cid, bv, f"-{int(within_days)} days"),
            ) as cur:
                return (await cur.fetchone()) is not None

    async def add_bilibili_log(self, char_id: int, data: Dict[str, Any]) -> int:
        cid = int(char_id)
        now = datetime.now(timezone.utc).isoformat()
        mood_delta = data.get("mood_delta") or {}
        if not isinstance(mood_delta, str):
            mood_delta = json.dumps(mood_delta, ensure_ascii=False)
        async with aiosqlite.connect(self.db_path) as db:
            cur = await db.execute(
                """INSERT INTO bilibili_logs (
                    character_id, source_type, bvid, aid, title, author, tname,
                    url, summary, interest_score, reaction, comment_text,
                    comment_rpid, comment_status, mood_delta_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    cid,
                    str(data.get("source_type") or "surf"),
                    str(data.get("bvid") or ""),
                    int(data.get("aid") or 0),
                    str(data.get("title") or ""),
                    str(data.get("author") or ""),
                    str(data.get("tname") or ""),
                    str(data.get("url") or ""),
                    str(data.get("summary") or ""),
                    int(data.get("interest_score") or 0),
                    str(data.get("reaction") or ""),
                    str(data.get("comment_text") or ""),
                    str(data.get("comment_rpid") or ""),
                    str(data.get("comment_status") or "skipped"),
                    mood_delta,
                    now,
                ),
            )
            row_id = cur.lastrowid or 0
            # 自动裁剪保留最近 200 条
            await db.execute(
                """DELETE FROM bilibili_logs
                WHERE character_id = ? AND id NOT IN (
                    SELECT id FROM bilibili_logs
                    WHERE character_id = ?
                    ORDER BY id DESC LIMIT 200
                )""",
                (cid, cid),
            )
            await db.commit()
            return row_id

    async def get_bilibili_logs(
        self, char_id: int, limit: int = 30
    ) -> List[Dict[str, Any]]:
        cid = int(char_id)
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                """SELECT * FROM bilibili_logs
                WHERE character_id = ?
                ORDER BY id DESC LIMIT ?""",
                (cid, max(1, min(200, int(limit)))),
            ) as cur:
                rows = await cur.fetchall()
        res: List[Dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            try:
                d["mood_delta"] = json.loads(d.get("mood_delta_json") or "{}")
            except Exception:
                d["mood_delta"] = {}
            res.append(d)
        return res

    async def get_recent_bilibili_highlights(
        self, char_id: int, hours: int = 24, limit: int = 2
    ) -> List[Dict[str, Any]]:
        cid = int(char_id)
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                """SELECT * FROM bilibili_logs
                WHERE character_id = ?
                  AND datetime(created_at) >= datetime('now', ?)
                ORDER BY (CASE WHEN source_type = 'master_at' THEN 1 ELSE 0 END) DESC,
                         interest_score DESC, id DESC
                LIMIT ?""",
                (cid, f"-{int(hours)} hours", max(1, min(10, int(limit)))),
            ) as cur:
                rows = await cur.fetchall()
        return [dict(r) for r in rows]

    async def delete_bilibili_log(self, log_id: int) -> bool:
        async with aiosqlite.connect(self.db_path) as db:
            cur = await db.execute("DELETE FROM bilibili_logs WHERE id = ?", (int(log_id),))
            await db.commit()
            return cur.rowcount > 0

    async def clear_bilibili_logs(self, char_id: int) -> int:
        async with aiosqlite.connect(self.db_path) as db:
            cur = await db.execute(
                "DELETE FROM bilibili_logs WHERE character_id = ?", (int(char_id),)
            )
            await db.commit()
            return cur.rowcount

    async def count_today_bilibili_comments(self, char_id: int) -> int:
        """统计今日自主刷视频（source_type='surf'）真实发表的评论数（不含楼中楼回复）"""
        cid = int(char_id)
        today_prefix = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        async with aiosqlite.connect(self.db_path) as db:
            async with db.execute(
                """SELECT COUNT(*) FROM bilibili_logs
                WHERE character_id = ?
                  AND source_type = 'surf'
                  AND comment_status = 'posted'
                  AND created_at LIKE ?""",
                (cid, f"{today_prefix}%"),
            ) as cur:
                row = await cur.fetchone()
                return int(row[0]) if row else 0

    async def get_last_bilibili_comment_time(self, char_id: int) -> Optional[str]:
        """获取最近一次自主刷视频（source_type='surf'）真实发表评论的时间（楼中楼回复不计入冷却）"""
        cid = int(char_id)
        async with aiosqlite.connect(self.db_path) as db:
            async with db.execute(
                """SELECT created_at FROM bilibili_logs
                WHERE character_id = ?
                  AND source_type = 'surf'
                  AND comment_status = 'posted'
                ORDER BY id DESC LIMIT 1""",
                (cid,),
            ) as cur:
                row = await cur.fetchone()
                return str(row[0]) if row and row[0] else None

    async def has_bilibili_interaction_msg(self, char_id: int, msg_id: str) -> bool:
        cid = int(char_id)
        mid = str(msg_id or "").strip()
        if not mid:
            return False
        async with aiosqlite.connect(self.db_path) as db:
            async with db.execute(
                "SELECT 1 FROM bilibili_interactions WHERE character_id = ? AND msg_id = ? LIMIT 1",
                (cid, mid),
            ) as cur:
                return (await cur.fetchone()) is not None

    async def count_today_stranger_replies(self, char_id: int) -> int:
        cid = int(char_id)
        today_prefix = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        async with aiosqlite.connect(self.db_path) as db:
            async with db.execute(
                """SELECT COUNT(*) FROM bilibili_interactions
                WHERE character_id = ? AND is_master = 0
                  AND status IN ('replied', 'dry_run')
                  AND created_at LIKE ?""",
                (cid, f"{today_prefix}%"),
            ) as cur:
                row = await cur.fetchone()
                return int(row[0]) if row else 0

    async def count_thread_user_replies(
        self, char_id: int, aid: int, sender_uid: str
    ) -> int:
        cid = int(char_id)
        async with aiosqlite.connect(self.db_path) as db:
            async with db.execute(
                """SELECT COUNT(*) FROM bilibili_interactions
                WHERE character_id = ? AND aid = ? AND sender_uid = ?
                  AND status IN ('replied', 'dry_run')""",
                (cid, int(aid or 0), str(sender_uid or "")),
            ) as cur:
                row = await cur.fetchone()
                return int(row[0]) if row else 0

    async def add_bilibili_interaction(self, char_id: int, data: Dict[str, Any]) -> int:
        cid = int(char_id)
        now = datetime.now(timezone.utc).isoformat()
        mood_delta = data.get("mood_delta") or {}
        if not isinstance(mood_delta, str):
            mood_delta = json.dumps(mood_delta, ensure_ascii=False)
        async with aiosqlite.connect(self.db_path) as db:
            cur = await db.execute(
                """INSERT OR IGNORE INTO bilibili_interactions (
                    character_id, msg_type, msg_id, bvid, aid, video_title,
                    root_rpid, parent_rpid, sender_uid, sender_name, is_master,
                    incoming_content, reply_content, reply_rpid, status,
                    mood_delta_json, memory_written, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    cid,
                    str(data.get("msg_type") or "reply_me"),
                    str(data.get("msg_id") or ""),
                    str(data.get("bvid") or ""),
                    int(data.get("aid") or 0),
                    str(data.get("video_title") or ""),
                    str(data.get("root_rpid") or ""),
                    str(data.get("parent_rpid") or ""),
                    str(data.get("sender_uid") or ""),
                    str(data.get("sender_name") or ""),
                    1 if data.get("is_master") else 0,
                    str(data.get("incoming_content") or ""),
                    str(data.get("reply_content") or ""),
                    str(data.get("reply_rpid") or ""),
                    str(data.get("status") or "replied"),
                    mood_delta,
                    1 if data.get("memory_written") else 0,
                    now,
                ),
            )
            await db.commit()
            return cur.lastrowid or 0

    async def get_bilibili_interactions(
        self, char_id: int, limit: int = 30
    ) -> List[Dict[str, Any]]:
        cid = int(char_id)
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                """SELECT * FROM bilibili_interactions
                WHERE character_id = ?
                ORDER BY id DESC LIMIT ?""",
                (cid, max(1, min(200, int(limit)))),
            ) as cur:
                rows = await cur.fetchall()
        res: List[Dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            try:
                d["mood_delta"] = json.loads(d.get("mood_delta_json") or "{}")
            except Exception:
                d["mood_delta"] = {}
            res.append(d)
        return res

    async def delete_bilibili_interaction(self, interaction_id: int) -> bool:
        async with aiosqlite.connect(self.db_path) as db:
            cur = await db.execute(
                "DELETE FROM bilibili_interactions WHERE id = ?", (int(interaction_id),)
            )
            await db.commit()
            return cur.rowcount > 0

    async def clear_bilibili_interactions(self, char_id: int) -> int:
        async with aiosqlite.connect(self.db_path) as db:
            cur = await db.execute(
                "DELETE FROM bilibili_interactions WHERE character_id = ?", (int(char_id),)
            )
            await db.commit()
            return cur.rowcount





