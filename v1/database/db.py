"""
数据库连接与初始化模块
- SQLite 异步支持 (aiosqlite)
- 自动建表与升级
- 自动从旧版 studio.db 迁移角色与 353 条台词语料
"""

import logging
import json
import shutil
import aiosqlite
from pathlib import Path

logger = logging.getLogger("chatbot.db")

DB_DIR = Path(__file__).resolve().parent.parent / "data"
DB_PATH = DB_DIR / "studio.db"

INIT_SCHEMA_SQL = """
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
    fallback_lines TEXT DEFAULT '["稍微等我两秒，脑子转得有点慢……"]',
    is_global_default INTEGER DEFAULT 0,
    master_persona_system TEXT DEFAULT '',
    master_self_names TEXT DEFAULT '["我"]',
    master_user_names TEXT DEFAULT '["主人"]',
    master_sliders TEXT DEFAULT '{"tsundere":25,"lively":85,"sharp":10,"life":90}',
    enable_master_persona INTEGER DEFAULT 1,
    group_trigger_mode TEXT DEFAULT 'both',
    group_trigger_keywords TEXT DEFAULT '["#ai"]',
    max_memory_rounds INTEGER DEFAULT 50,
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
    llm_provider_id TEXT DEFAULT '',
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

CREATE TABLE IF NOT EXISTS whitelist (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    type TEXT NOT NULL,          -- 'user' | 'group'
    qq_number INTEGER NOT NULL UNIQUE,
    remark TEXT DEFAULT '',
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS blacklist (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    group_id INTEGER DEFAULT 0,
    remark TEXT DEFAULT '',
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS keywords (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    keyword TEXT NOT NULL,
    match_mode TEXT NOT NULL DEFAULT 'exact',  -- exact | fuzzy | regex
    responses TEXT NOT NULL,                  -- JSON array
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS conversations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_key TEXT NOT NULL,
    role TEXT NOT NULL,           -- 'user' | 'assistant'
    content TEXT NOT NULL,
    qq_number INTEGER,
    nickname TEXT DEFAULT '',
    timestamp REAL NOT NULL
);
"""


class DBContext:
    def __init__(self):
        self.conn = None

    async def __aenter__(self) -> aiosqlite.Connection:
        self.conn = await aiosqlite.connect(DB_PATH)
        self.conn.row_factory = aiosqlite.Row
        await self.conn.execute("PRAGMA foreign_keys = ON")
        return self.conn

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        if self.conn:
            await self.conn.close()


def get_connection() -> DBContext:
    """获取数据库异步上下文管理器"""
    return DBContext()


async def _migrate_conversations_schema(conn: aiosqlite.Connection):
    """兼容旧版/新机首次建表产生的 conversations 字段差异（session_id -> session_key）"""
    cursor = await conn.execute("PRAGMA table_info(conversations)")
    cols = {row["name"] for row in await cursor.fetchall()}
    if not cols or "session_key" in cols:
        return

    logger.warning("检测到 conversations 表缺少 session_key 字段，正在自动平滑迁移表结构...")
    session_expr = "session_id" if "session_id" in cols else "''"
    qq_expr = "sender_id" if "sender_id" in cols else ("qq_number" if "qq_number" in cols else "0")
    nick_expr = "sender_name" if "sender_name" in cols else ("nickname" if "nickname" in cols else "''")

    await conn.executescript(f"""
        CREATE TABLE conversations__migrating (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_key TEXT NOT NULL,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            qq_number INTEGER,
            nickname TEXT DEFAULT '',
            timestamp REAL NOT NULL
        );
        INSERT INTO conversations__migrating (id, session_key, role, content, qq_number, nickname, timestamp)
        SELECT id, {session_expr}, role, content, {qq_expr}, {nick_expr}, timestamp
        FROM conversations;
        DROP TABLE conversations;
        ALTER TABLE conversations__migrating RENAME TO conversations;
    """)
    logger.info("conversations 表结构迁移完成（session_id -> session_key）")


async def init_db():
    """初始化数据库表并执行平滑迁移"""
    DB_DIR.mkdir(parents=True, exist_ok=True)
    async with get_connection() as conn:
        await conn.executescript(INIT_SCHEMA_SQL)
        await _migrate_conversations_schema(conn)
        await conn.commit()
