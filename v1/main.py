"""
QQ AI 角色伴侣系统 — 主入口
- 原生轻量架构：FastAPI Web 管理控制台 + OneBot v11 WebSocket
- 模块化设计：彻底杜绝单文件超长代码
- 自动检测并拉起 NapCat (QQ 端)
"""

import os
import sys
import asyncio
import logging
import subprocess
from pathlib import Path
from typing import Optional
from contextlib import asynccontextmanager
import uvicorn
from fastapi import FastAPI

# 强制标准输出采用 UTF-8 编码，防止 Windows GBK 报错
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

from config import config
from database import init_db
from onebot import onebot_client, event_dispatcher
from web import create_app

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s │ %(levelname)-7s │ %(name)s │ %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("chatbot.main")

def _find_napcat_bat() -> Optional[Path]:
    """按优先级自动探测本机 NapCat 启动脚本，不依赖固定绝对路径"""
    # 1. config.json 中手动配置的路径
    cfg_path = (config.get("bot", "napcat_bat") or "").strip().strip('"')
    if cfg_path:
        p = Path(cfg_path)
        if p.is_file():
            return p
        if p.is_dir() and (p / "napcat.bat").is_file():
            return p / "napcat.bat"

    # 2. 环境变量 NAPCAT_BAT / NAPCAT_DIR
    env_bat = (os.environ.get("NAPCAT_BAT") or "").strip().strip('"')
    if env_bat and Path(env_bat).is_file():
        return Path(env_bat)
    env_dir = (os.environ.get("NAPCAT_DIR") or "").strip().strip('"')
    if env_dir and (Path(env_dir) / "napcat.bat").is_file():
        return Path(env_dir) / "napcat.bat"

    # 3. 项目根目录 .env.local
    root_dir = Path(__file__).resolve().parent.parent
    env_local = root_dir / ".env.local"
    if env_local.is_file():
        for raw_line in env_local.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            if k.strip() == "NAPCAT_BAT":
                candidate = Path(v.strip().strip('"'))
                if candidate.is_file():
                    return candidate

    # 4. 自动搜索常见目录（项目同级目录及常见盘符）
    search_roots = [
        root_dir / "NapCat",
        root_dir.parent / "NapCat",
        Path("C:/NapCat"),
        Path("D:/NapCat"),
        Path("E:/NapCat"),
        Path("C:/softwares/NapCat"),
        Path("D:/softwares/NapCat"),
        Path("E:/softwares/NapCat"),
    ]
    for base in search_roots:
        if not base.exists():
            continue
        direct = base / "napcat.bat"
        if direct.is_file():
            return direct
        for sub in sorted(base.glob("NapCat*"), reverse=True):
            if sub.is_dir() and (sub / "napcat.bat").is_file():
                return sub / "napcat.bat"
    return None


def launch_napcat_if_needed():
    """检测并在需要时自动拉起 NapCat (QQ 机器人端) 独立窗口"""
    try:
        res = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq NapCatWinBootMain.exe"],
            capture_output=True, text=True, errors="ignore"
        )
        if "NapCatWinBootMain.exe" in res.stdout:
            logger.info("NapCat (QQ 机器人端) 已经在运行中")
            return
    except Exception as exc:
        logger.warning(f"检查 NapCat 状态出错: {exc}")

    napcat_bat = _find_napcat_bat()
    if napcat_bat and napcat_bat.exists():
        logger.info(f"正在自动启动 NapCat (QQ 机器人端): {napcat_bat}")
        try:
            subprocess.Popen(
                ["cmd.exe", "/c", str(napcat_bat)],
                cwd=str(napcat_bat.parent),
                creationflags=subprocess.CREATE_NEW_CONSOLE
            )
            logger.info("已拉起 NapCat 独立窗口 (未登录时请在该窗口扫码)")
        except Exception as exc:
            logger.error(f"拉起 NapCat 失败: {exc}，请手动双击 {napcat_bat}")
    else:
        logger.info("未自动检测到 NapCat，可手动启动 NapCat 或在 .env.local 中设置 NAPCAT_BAT")


def first_run_setup():
    """首次运行绑定最高主人 QQ"""
    print("\n" + "=" * 54)
    print("   QQ AI 角色伴侣 — 首次运行：绑定主人")
    print("=" * 54 + "\n")
    print("  主人拥有最高权限，AI 将绝对忠诚于主人。")
    print("  绑定后写入 data/master.lock，不可通过面板修改。")
    print("  如需更换主人，请删除 data/master.lock 后重启。\n")

    while True:
        qq_str = input("  请输入主人 QQ 号: ").strip()
        if qq_str.isdigit() and len(qq_str) >= 5:
            qq = int(qq_str)
            confirm = input(f"  确认绑定 QQ {qq} 为主人？(y/n): ").strip().lower()
            if confirm == "y":
                config.set_master(qq)
                print(f"\n  ✅ 已锁定主人 QQ: {qq}")
                print("  ⚠️ 如需更换，请删除 data/master.lock 后重启\n")
                return
        else:
            print("  ❌ 请输入至少 5 位数字的 QQ 号")


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("正在初始化数据库与迁移...")
    from web.studio_context import studio_db, bilibili_surfer
    await studio_db.init_db()
    await init_db()

    logger.info("正在建立 NapCat (OneBot v11) 事件监听通道...")
    onebot_client.set_event_handler(event_dispatcher.handle_raw_event)
    onebot_task = asyncio.create_task(onebot_client.connect_loop())

    bilibili_surfer.start()
    try:
        yield
    finally:
        logger.info("服务安全退出中...")
        await bilibili_surfer.stop()
        if not onebot_task.done():
            onebot_task.cancel()
            try:
                await onebot_task
            except asyncio.CancelledError:
                pass


def main():
    config.load()
    launch_napcat_if_needed()

    if not config.is_master_set:
        first_run_setup()

    app = create_app()
    app.router.lifespan_context = lifespan

    host = config.get("web", "host") or "0.0.0.0"
    port = int(config.get("web", "port") or 8080)

    logger.info(f"🚀 控制面板启动: http://localhost:{port}")
    uvicorn.run(app, host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()
