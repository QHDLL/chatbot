"""
角色工坊单例上下文与运行时引擎容器
"""

from pathlib import Path
from database.studio_db import StudioDatabase
from engine import (
    StateMachine,
    DynamicMemoryEngine,
    PromptAssembler,
    ThinkingParser,
    TypingDelivery,
    EmojiMatcher,
    GroupRouter,
    VisionEngine,
    ProactiveEngine,
    BilibiliClient,
    BilibiliSurfer,
)

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "studio.db"

studio_db = StudioDatabase(str(DB_PATH))
state_machine = StateMachine(studio_db)
memory_engine = DynamicMemoryEngine(studio_db, "http://localhost:11434", "bge-m3:latest")
prompt_assembler = PromptAssembler(studio_db, state_machine, memory_engine)
thinking_parser = ThinkingParser()
typing_delivery = TypingDelivery()
emoji_matcher = EmojiMatcher(studio_db)
group_router = GroupRouter(studio_db)
vision_engine = VisionEngine(studio_db)
proactive_engine = ProactiveEngine(studio_db, state_machine)
bilibili_client = BilibiliClient()
bilibili_surfer = BilibiliSurfer(studio_db, bilibili_client, state_machine, memory_engine)
