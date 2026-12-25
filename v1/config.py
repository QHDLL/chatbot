"""
配置管理模块
- 管理 data/config.json 配置文件
- 管理 data/master.lock 主人锁定文件
"""

import json
import hashlib
from pathlib import Path
from typing import Optional

DATA_DIR = Path(__file__).parent / "data"
CONFIG_FILE = DATA_DIR / "config.json"
MASTER_LOCK_FILE = DATA_DIR / "master.lock"

DEFAULT_CONFIG = {
    "ai": {
        "provider": "openai",
        "api_url": "https://api.deepseek.com/v1/chat/completions",
        "api_key": "",
        "model": "deepseek-chat",
        "temperature": 0.7,
        "max_tokens": 1000,
        "multimodal": False,
        "ollama_url": "http://localhost:11434",
        "system_prompt": "你是一个友好的AI助手，名叫小Q。你聪明、幽默、乐于助人。回复尽量简洁自然，像朋友聊天一样。",
        "master_extra_prompt": "你的唯一主人是 QQ 号为 {master_qq} 的用户。对待主人要更加温柔依恋、绝对忠诚、听从主人的指令，称呼对方为'主人'。在群聊中若有人与主人发生争论，请坚定维护主人。",
        "master_title_direct": "主人",
        "master_title_third": "主人",
        "other_title_direct": "",
        "visual_description": "",
        "enable_micro_cot": True,
        "enable_correction_kb": True
    },
    "bot": {
        "ws_url": "ws://localhost:3001",
        "napcat_bat": "",
        "group_trigger_mode": "both",
        "group_trigger_keyword": "#ai",
        "group_trigger_keywords": ["#ai", "小Q", "机器人"],
        "max_memory_rounds": 20,
        "reply_throttle_seconds": 1,
        "friend_buffer_seconds": 3.0,
        "enable_multi_message": True,
        "max_split_messages": 3,
        "split_max_chars": 40,
        "split_delay_seconds": 0.8,
        "group_quote_reply": True
    },
    "web": {
        "host": "0.0.0.0",
        "port": 8080,
        "password": "admin123"
    },
    "proactive": {
        "enabled": True,
        "max_daily_count": 5,
        "min_interval_hours": 1.5,
        "quiet_start": "23:30",
        "quiet_end": "08:00",
        "enable_inactivity_poke": True,
        "inactivity_hours": 2.0,
        "slots": {
            "morning": { "name": "晨光问候", "enabled": True, "start": "08:00", "end": "09:30" },
            "lunch": { "name": "午间闲聊", "enabled": True, "start": "11:45", "end": "13:00" },
            "afternoon": { "name": "下午摸鱼", "enabled": True, "start": "14:30", "end": "16:30" },
            "dinner": { "name": "傍晚晚餐", "enabled": True, "start": "18:00", "end": "19:30" },
            "night": { "name": "晚间心事", "enabled": True, "start": "21:00", "end": "23:00" }
        }
    }
}


class ConfigManager:
    """全局配置管理器（单例）"""

    def __init__(self):
        self._config: dict = {}
        self._master_qq: Optional[int] = None
        self.load()

    # ── 加载 / 保存 ──────────────────────────────────────

    def load(self):
        DATA_DIR.mkdir(parents=True, exist_ok=True)

        if CONFIG_FILE.exists():
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                self._config = json.load(f)
            self._merge_defaults(self._config, DEFAULT_CONFIG)
        else:
            self._config = json.loads(json.dumps(DEFAULT_CONFIG))
            self.save()

        if MASTER_LOCK_FILE.exists():
            with open(MASTER_LOCK_FILE, "r", encoding="utf-8") as f:
                lock = json.load(f)
            stored_qq = lock.get("master_qq")
            stored_hash = lock.get("hash", "")
            expected = hashlib.sha256(f"MASTER_{stored_qq}_LOCK".encode()).hexdigest()
            if stored_hash == expected:
                self._master_qq = stored_qq
            else:
                print("⚠️  master.lock 文件校验失败，主人身份未加载。请删除该文件后重新绑定。")

    @staticmethod
    def _merge_defaults(cfg: dict, defaults: dict):
        for k, v in defaults.items():
            if k not in cfg:
                cfg[k] = v
            elif isinstance(v, dict) and isinstance(cfg[k], dict):
                ConfigManager._merge_defaults(cfg[k], v)

    def save(self):
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(self._config, f, ensure_ascii=False, indent=2)

    # ── 读写配置项 ───────────────────────────────────────

    def get(self, section: str, key: str = None, default=None):
        if key is None:
            return self._config.get(section, default if default is not None else {})
        val = self._config.get(section, {}).get(key)
        return val if val is not None else default

    def set(self, section: str, key: str, value):
        if section not in self._config:
            self._config[section] = {}
        self._config[section][key] = value
        self.save()

    def update_section(self, section: str, data: dict):
        if section not in self._config:
            self._config[section] = {}
        self._config[section].update(data)
        self.save()

    def get_full_config(self) -> dict:
        """返回完整配置（API Key 脱敏）"""
        cfg = json.loads(json.dumps(self._config))
        key = cfg.get("ai", {}).get("api_key", "")
        if len(key) > 8:
            cfg["ai"]["api_key_masked"] = key[:4] + "*" * (len(key) - 8) + key[-4:]
        elif key:
            cfg["ai"]["api_key_masked"] = "****"
        else:
            cfg["ai"]["api_key_masked"] = ""
        return cfg

    # ── 主人锁定 ─────────────────────────────────────────

    @property
    def master_qq(self) -> Optional[int]:
        return self._master_qq

    @property
    def is_master_set(self) -> bool:
        return self._master_qq is not None

    def verify_master(self, qq: int) -> bool:
        return self._master_qq is not None and self._master_qq == qq

    def set_master(self, qq: int):
        self._master_qq = qq
        lock_data = {
            "master_qq": qq,
            "hash": hashlib.sha256(f"MASTER_{qq}_LOCK".encode()).hexdigest(),
            "notice": "此文件为主人身份锁定文件。删除后重启程序即可重新绑定。请勿手动修改内容。"
        }
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        with open(MASTER_LOCK_FILE, "w", encoding="utf-8") as f:
            json.dump(lock_data, f, ensure_ascii=False, indent=2)

    def get_all(self) -> dict:
        return self._config

    def is_master(self, qq: int) -> bool:
        return self._master_qq is not None and self._master_qq == int(qq)


# 全局单例
config = ConfigManager()
