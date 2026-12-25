"""
NapCat Shell 无侵入式全自动安装器（新版内存 Hook 模式）
- 使用 NapCat.Shell.zip 自带的新版 NapCatWinBootMain.exe (35KB) + NapCatWinBootHook.dll (21KB)
- 通过 NAPCAT_PATCH_PACKAGE / NAPCAT_LOAD_PATH / NAPCAT_MAIN_PATH 在内存中重定向入口
- 绝不修改磁盘上的 QQ package.json，彻底避免新版 QQ (9.9.37+) 的签名完整性校验弹窗
- 优先直接挂接本机已安装的 QQ (免下载、免复制 1.2GB、零改动原 QQ)；未安装 QQ 时支持自动解包安装
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.request
import webbrowser
import winreg
import zipfile
from pathlib import Path
from typing import Optional

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

SETUP_DIR = Path(__file__).resolve().parent
ROOT_DIR = SETUP_DIR.parent
TARGET_DIR = ROOT_DIR / "NapCat"
QQ_RUNTIME_DIR = TARGET_DIR / "qq_runtime"
TMP_DIR = SETUP_DIR / "_tmp"

SEVEN_ZIP = SETUP_DIR / "7z.exe"
NAPCAT_ZIP = SETUP_DIR / "NapCat.Shell.zip"

# 当前内置 NapCat.Shell.zip 经验证稳定兼容的最高 QQ 版本号 (9.9.33)
MAX_COMPATIBLE_QQ_VERSION = (9, 9, 33)
BUNDLED_QQ_PART_PATTERN = "qq_9.9.33.part*"
BUNDLED_QQ_SHA256 = "b25c0d3ce9df764074a9118d0ded927e1b2d7ebf60e306112e8df18a040ec492"


def reassemble_bundled_qq(dest_exe: Path) -> Optional[Path]:
    """合并仓库内置的 qq_9.9.33.part* 分卷并校验 SHA-256"""
    parts = sorted(SETUP_DIR.glob(BUNDLED_QQ_PART_PATTERN))
    if not parts:
        return None

    print(f"  检测到仓库内置离线 QQ 9.9.33 分卷 ({len(parts)} 个)，正在合并...")
    hasher = hashlib.sha256()
    with open(dest_exe, "wb") as out_f:
        for p in parts:
            with open(p, "rb") as in_f:
                while True:
                    buf = in_f.read(4 * 1024 * 1024)
                    if not buf:
                        break
                    out_f.write(buf)
                    hasher.update(buf)

    digest = hasher.hexdigest()
    if digest != BUNDLED_QQ_SHA256:
        raise RuntimeError(
            f"内置分卷合并校验失败 (SHA-256 不匹配: {digest[:16]}...)，请执行 git pull 重新拉取仓库文件。"
        )
    print("  分卷合并与 SHA-256 完整性校验通过！")
    return dest_exe


def parse_qq_version(ver_str: str) -> Optional[tuple]:
    """将 '9.9.37-54395' 解析为 (9, 9, 37)"""
    m = re.match(r"(\d+)\.(\d+)\.(\d+)", str(ver_str or ""))
    if not m:
        return None
    return tuple(int(x) for x in m.groups())


def get_qq_version_str(qq_dir: Path) -> str:
    pkg = find_active_qq_package_json(qq_dir)
    if not pkg:
        return ""
    try:
        data = json.loads(pkg.read_text(encoding="utf-8", errors="ignore"))
        return str(data.get("version") or "")
    except Exception:
        return ""


def is_qq_version_compatible(ver_str: str) -> bool:
    parsed = parse_qq_version(ver_str)
    if not parsed:
        return False
    return parsed <= MAX_COMPATIBLE_QQ_VERSION


def find_installed_qq() -> Optional[Path]:
    """从 Windows 注册表和常见路径检测本机已安装的桌面版 QQ (NTQQ)"""
    candidates: list[Path] = []

    reg_paths = [
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Tencent\QQNT"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Tencent\QQNT"),
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Tencent\QQNT"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\QQ"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\QQ"),
    ]
    for hive, sub in reg_paths:
        try:
            with winreg.OpenKey(hive, sub) as key:
                for val_name in ("Install", "InstallLocation", "DisplayIcon", "UninstallString"):
                    try:
                        raw, _ = winreg.QueryValueEx(key, val_name)
                        s = str(raw).strip().strip('"')
                        if "," in s:
                            s = s.split(",", 1)[0].strip().strip('"')
                        p = Path(s)
                        if p.is_file():
                            p = p.parent
                        if p not in candidates:
                            candidates.append(p)
                    except OSError:
                        pass
        except OSError:
            pass

    for drive in ("C:", "D:", "E:", "F:"):
        for rel in (
            r"Program Files\Tencent\QQNT",
            r"Program Files (x86)\Tencent\QQNT",
            r"Tencent\QQNT",
            r"QQ",
            r"softwares\QQNT",
            r"softwares\QQ",
        ):
            p = Path(f"{drive}\\{rel}")
            if p not in candidates:
                candidates.append(p)

    for p in candidates:
        if (p / "QQ.exe").is_file() and (p / "versions").is_dir():
            if list(p.glob("versions/*/resources/app/package.json")):
                return p
    return None


def find_active_qq_package_json(qq_dir: Path) -> Optional[Path]:
    """读取指定 QQ 目录中当前激活版本的原始 package.json（只读，不修改）"""
    versions_dir = qq_dir / "versions"
    if not versions_dir.is_dir():
        return None

    cur_ver = ""
    cfg_file = versions_dir / "config.json"
    if cfg_file.is_file():
        try:
            cfg = json.loads(cfg_file.read_text(encoding="utf-8", errors="ignore"))
            cur_ver = str(cfg.get("curVersion") or "").strip()
        except Exception:
            pass

    if cur_ver:
        p = versions_dir / cur_ver / "resources" / "app" / "package.json"
        if p.is_file():
            return p

    candidates = [
        p for p in versions_dir.glob("*/resources/app/package.json")
        if p.is_file()
    ]
    if candidates:
        return max(candidates, key=lambda x: x.parent.parent.parent.stat().st_mtime)
    return None


def sync_qqnt_json(qq_dir: Path, target_dir: Path):
    """根据目标 QQ 的真实 package.json 生成内存重定向用的 qqnt.json，避免版本号错配"""
    qqnt_json = target_dir / "qqnt.json"
    orig_pkg = find_active_qq_package_json(qq_dir)
    if not orig_pkg:
        return

    try:
        orig_data = json.loads(orig_pkg.read_text(encoding="utf-8", errors="ignore"))
        orig_data["main"] = "./loadNapCat.js"
        qqnt_json.write_text(json.dumps(orig_data, ensure_ascii=False, indent=2), encoding="utf-8")
        ver = orig_data.get("version") or "unknown"
        print(f"  已根据本机 QQ ({ver}) 动态同步内存重定向配置 qqnt.json")
    except Exception as exc:
        print(f"  [提示] 同步 qqnt.json 失败，保留内置默认配置: {exc}")


def write_launcher_bat(target_dir: Path, qq_exe: Path):
    """生成新版无侵入式 napcat.bat（供 一键启动.bat 与 启动NapCat.bat 自动识别调用）"""
    bat_content = (
        "@echo off\r\n"
        "setlocal DisableDelayedExpansion\r\n"
        'cd /d "%~dp0" || exit /b 1\r\n'
        "chcp 65001 >nul\r\n"
        'set "NAPCAT_PATCH_PACKAGE=%cd%\\qqnt.json"\r\n'
        'set "NAPCAT_LOAD_PATH=%cd%\\loadNapCat.js"\r\n'
        'set "NAPCAT_INJECT_PATH=%cd%\\NapCatWinBootHook.dll"\r\n'
        'set "NAPCAT_LAUNCHER_PATH=%cd%\\NapCatWinBootMain.exe"\r\n'
        'set "NAPCAT_MAIN_PATH=%cd%\\napcat.mjs"\r\n'
        f'set "QQPath={qq_exe}"\r\n'
        'if not exist "%QQPath%" (\r\n'
        '    echo [错误] 未找到 QQ.exe: %QQPath%\r\n'
        "    echo 请重新运行根目录【安装NapCat.bat】进行修复。\r\n"
        "    pause\r\n"
        "    exit /b 1\r\n"
        ")\r\n"
        '"%NAPCAT_LAUNCHER_PATH%" "%QQPath%" "%NAPCAT_INJECT_PATH%" %*\r\n'
        "pause\r\n"
    )
    (target_dir / "napcat.bat").write_bytes(bat_content.encode("utf-8"))


def find_local_qq_installer() -> Optional[Path]:
    """在 napcat_setup 目录或系统下载目录查找已有的 QQ 安装包"""
    direct = SETUP_DIR / "QQ.exe"
    if direct.is_file():
        return direct
    for p in sorted(SETUP_DIR.glob("QQ*.exe"), key=lambda x: x.stat().st_mtime, reverse=True):
        if p.stat().st_size > 50 * 1024 * 1024:
            return p
    downloads_dir = Path(os.path.expanduser("~")) / "Downloads"
    if downloads_dir.is_dir():
        dl_candidates = [
            p for p in downloads_dir.glob("QQ*.exe")
            if p.is_file() and p.stat().st_size > 50 * 1024 * 1024
        ]
        if dl_candidates:
            return max(dl_candidates, key=lambda x: x.stat().st_mtime)
    return None


def prompt_manual_qq_installer() -> Path:
    print("\n[提示] 需要提供兼容版本的 Windows 64 位 QQ 安装包（推荐 9.9.33-52230 及以下版本）。")
    print("       注：新版 QQ 9.9.37+ 已封堵当前内置 NapCat 的注入校验，请勿使用 9.9.37+ 安装包。")

    downloads_dir = Path(os.path.expanduser("~")) / "Downloads"
    while True:
        print("\n你可以：")
        print("  - 直接把兼容版 QQ 安装包（如 QQ.exe / QQ_9.9.33_x64.exe）拖入本窗口并按回车；")
        print(f"  - 或将其放入 {SETUP_DIR}\\QQ.exe 后直接按回车。")
        user_in = input("请输入安装包路径（或直接回车自动查找）: ").strip().strip('"').strip("'")
        if user_in:
            candidate = Path(user_in)
            if candidate.is_file():
                return candidate
            print(f"[错误] 文件不存在: {candidate}")
            continue
        found = find_local_qq_installer()
        if found:
            return found
        if downloads_dir.is_dir():
            dl_candidates = [
                p for p in downloads_dir.glob("QQ*.exe")
                if p.is_file() and p.stat().st_size > 50 * 1024 * 1024
            ]
            if dl_candidates:
                latest = max(dl_candidates, key=lambda x: x.stat().st_mtime)
                print(f"  已自动找到下载目录中的安装包: {latest}")
                return latest
        print("[提示] 未找到 QQ*.exe，请将兼容版 QQ 安装包直接拖入本窗口后按回车。")


def run_7z(args: list[str]):
    res = subprocess.run([str(SEVEN_ZIP), *args], capture_output=True, text=True, errors="ignore")
    if res.returncode != 0:
        raise RuntimeError(f"7z 执行失败 (code={res.returncode}):\n{res.stdout}\n{res.stderr}")


def extract_qq_installer(qq_installer: Path, dst_dir: Path) -> Path:
    """将 QQ 安装包无损解包到独立目录（保持原版 package.json 签名完整）"""
    parts_dir = TMP_DIR / "parts"
    parts_dir.mkdir(parents=True, exist_ok=True)
    run_7z(["x", str(qq_installer), "-t#", f"-o{parts_dir}", "-y"])

    sevenz_files = sorted(parts_dir.glob("*.7z"), key=lambda p: p.stat().st_size, reverse=True)
    if not sevenz_files:
        raise RuntimeError("未能从 QQ.exe 中提取出内嵌的 .7z 数据包")

    if dst_dir.exists():
        shutil.rmtree(dst_dir, ignore_errors=True)
    dst_dir.mkdir(parents=True, exist_ok=True)
    run_7z(["x", str(sevenz_files[0]), f"-o{dst_dir}", "-y"])

    # 兼容嵌套 Files/ 目录
    if not (dst_dir / "QQ.exe").is_file() and (dst_dir / "Files" / "QQ.exe").is_file():
        files_root = dst_dir / "Files"
        for item in list(files_root.iterdir()):
            shutil.move(str(item), str(dst_dir / item.name))
        shutil.rmtree(files_root, ignore_errors=True)

    qq_exe = dst_dir / "QQ.exe"
    if not qq_exe.is_file():
        raise RuntimeError(f"解包完成但未找到 {qq_exe}")
    return qq_exe


def main():
    print("=" * 60)
    print("   NapCat Shell 自动安装器 (新版无侵入内存 Hook 模式)")
    print("=" * 60)

    if not NAPCAT_ZIP.exists():
        print(f"[错误] 缺少必需文件: {NAPCAT_ZIP}")
        sys.exit(1)

    if (TARGET_DIR / "napcat.bat").exists():
        ans = input(f"\n检测到 {TARGET_DIR} 已存在 NapCat，是否清理并重新安装？(y/N): ").strip().lower()
        if ans != "y":
            print("已取消安装。")
            return
        # 仅保留用户的 config/，清理旧版残留（如旧 bootmain 或旧 versions）
        for item in list(TARGET_DIR.iterdir()):
            if item.name.lower() == "config":
                continue
            if item.is_dir():
                shutil.rmtree(item, ignore_errors=True)
            else:
                try:
                    item.unlink()
                except OSError:
                    pass

    if TMP_DIR.exists():
        shutil.rmtree(TMP_DIR, ignore_errors=True)
    TMP_DIR.mkdir(parents=True, exist_ok=True)

    try:
        # 1. 解压新版 NapCat.Shell.zip（自带 35KB NapCatWinBootMain.exe + 21KB NapCatWinBootHook.dll）
        print(f"\n[1/3] 正在释放新版 NapCat Shell 到 {TARGET_DIR} ...")
        TARGET_DIR.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(NAPCAT_ZIP, "r") as zf:
            zf.extractall(TARGET_DIR)
        (TARGET_DIR / "config").mkdir(parents=True, exist_ok=True)

        # 2. 定位兼容版 QQ.exe：
        #    优先 1: 仓库内置的 qq_9.9.33.part* 离线分卷（零下载、100% 兼容、与本机 QQ 彻底隔离）
        #    优先 2: napcat_setup/QQ.exe 本地放置的兼容版安装包
        #    优先 3: 本机已安装且版本 <= 9.9.33 的 QQ
        #    优先 4: 引导拖入兼容版安装包
        bundled_parts = sorted(SETUP_DIR.glob(BUNDLED_QQ_PART_PATTERN))
        local_setup_qq = SETUP_DIR / "QQ.exe"
        if not local_setup_qq.is_file():
            setup_candidates = [
                p for p in SETUP_DIR.glob("QQ*.exe")
                if p.is_file() and p.stat().st_size > 50 * 1024 * 1024
            ]
            local_setup_qq = max(setup_candidates, key=lambda x: x.stat().st_mtime) if setup_candidates else None

        installed_qq = find_installed_qq()
        installed_ver = get_qq_version_str(installed_qq) if installed_qq else ""

        if bundled_parts:
            print("\n[2/3] 正在使用仓库内置 QQ 9.9.33-52230 离线包组装独立运行时（零下载、不影响本机日常 QQ）...")
            if not SEVEN_ZIP.exists():
                raise RuntimeError(f"缺少解包工具: {SEVEN_ZIP}")
            merged_qq = reassemble_bundled_qq(TMP_DIR / "QQ.exe")
            qq_exe = extract_qq_installer(merged_qq, QQ_RUNTIME_DIR)
            qq_dir = QQ_RUNTIME_DIR
        elif local_setup_qq and local_setup_qq.is_file():
            print(f"\n[2/3] 检测到本地兼容版安装包: {local_setup_qq}")
            print("  正在无损解包为独立 QQ 运行时（不与本机日常 QQ 冲突）...")
            if not SEVEN_ZIP.exists():
                raise RuntimeError(f"缺少解包工具: {SEVEN_ZIP}")
            qq_exe = extract_qq_installer(local_setup_qq, QQ_RUNTIME_DIR)
            qq_dir = QQ_RUNTIME_DIR
        elif installed_qq and is_qq_version_compatible(installed_ver):
            qq_dir = installed_qq
            qq_exe = installed_qq / "QQ.exe"
            print(f"\n[2/3] 检测到本机已安装兼容版 QQ ({installed_ver})，采用无侵入内存 Hook 挂接:")
            print(f"  QQ 路径: {qq_exe}")
        else:
            if installed_qq:
                print(f"\n[2/3] 检测到本机 QQ ({installed_qq}) 版本为 {installed_ver}，高于当前 NapCat 兼容上限 (9.9.33)。")
                print("  为避免触发 QQ 9.9.37+ 签名校验弹窗，将跳过本机 QQ，改用独立兼容版运行时。")
            else:
                print("\n[2/3] 未检测到本机已安装兼容版 QQ，需要解包独立 QQ 运行时。")
            if not SEVEN_ZIP.exists():
                raise RuntimeError(f"缺少解包工具: {SEVEN_ZIP}")
            qq_installer = prompt_manual_qq_installer()
            qq_exe = extract_qq_installer(qq_installer, QQ_RUNTIME_DIR)
            qq_dir = QQ_RUNTIME_DIR

        # 3. 动态同步 qqnt.json 并生成新版无侵入 napcat.bat
        print("\n[3/3] 正在生成无侵入启动器 napcat.bat ...")
        sync_qqnt_json(qq_dir, TARGET_DIR)
        write_launcher_bat(TARGET_DIR, qq_exe)

        shutil.rmtree(TMP_DIR, ignore_errors=True)

        print("\n" + "=" * 60)
        print("  ✅ NapCat Shell 安装完成（无侵入内存 Hook 模式）！")
        print(f"  安装目录: {TARGET_DIR}")
        print(f"  挂接 QQ : {qq_exe}")
        print("  接下来直接双击根目录【一键启动.bat】即可自动拉起 NapCat。")
        print("=" * 60)
    except Exception as exc:
        print(f"\n[错误] 安装失败: {exc}")
        shutil.rmtree(TMP_DIR, ignore_errors=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
