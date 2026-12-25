"""
NapCat Shell 全自动离线组装安装器（仅从腾讯官方拉取 QQ 本体）
- 使用仓库内置的 NapCat.Shell.zip + bootmain + 7z.exe
- 自动从腾讯官网接口下载最新 64 位 NTQQ 安装包并解包组装到 <项目根目录>/NapCat/
- 仅使用 Python 标准库，无需预装任何第三方包
"""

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
TMP_DIR = SETUP_DIR / "_tmp"

SEVEN_ZIP = SETUP_DIR / "7z.exe"
NAPCAT_ZIP = SETUP_DIR / "NapCat.Shell.zip"
BOOTMAIN_DIR = SETUP_DIR / "bootmain"

TENCENT_CONFIG_URLS = [
    "https://cdn-go.cn/qq-web/im.qq.com_new/latest/rainbow/windowsConfig.js",
    "https://cdn-go.cn/qq-web/im.qq.com_new/latest/rainbow/windowsDownloadUrl.js",
]


def fetch_qq_download_url() -> tuple[str, str]:
    """从腾讯官方配置接口获取 64 位 NTQQ 最新下载链接"""
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
    for url in TENCENT_CONFIG_URLS:
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=15) as resp:
                text = resp.read().decode("utf-8", errors="ignore")
            m_url = re.search(r'"ntDownloadX64Url"\s*:\s*"([^"]+)"', text)
            m_ver = re.search(r'"(?:ntVersion|version)"\s*:\s*"([^"]+)"', text)
            if m_url:
                return m_url.group(1), (m_ver.group(1) if m_ver else "latest")
        except Exception as exc:
            print(f"[警告] 查询腾讯接口失败 ({url}): {exc}")
    raise RuntimeError(
        "无法从腾讯官方接口获取 QQ 下载链接。\n"
        "你可以手动从 https://im.qq.com/pcqq/ 下载 64 位 Windows QQ 安装包，\n"
        f"将其重命名为 QQ.exe 放入 {SETUP_DIR} 后重新运行本脚本。"
    )


def download_file(url: str, dest: Path):
    """带进度条下载大文件"""
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        total = int(resp.headers.get("Content-Length") or 0)
        downloaded = 0
        chunk_size = 1024 * 256
        with open(dest, "wb") as f:
            while True:
                chunk = resp.read(chunk_size)
                if not chunk:
                    break
                f.write(chunk)
                downloaded += len(chunk)
                if total > 0:
                    pct = downloaded * 100.0 / total
                    mb_now = downloaded / (1024 * 1024)
                    mb_all = total / (1024 * 1024)
                    print(f"\r  下载进度: {pct:5.1f}% ({mb_now:.1f} / {mb_all:.1f} MB)", end="", flush=True)
        print()


def run_7z(args: list[str]):
    res = subprocess.run([str(SEVEN_ZIP), *args], capture_output=True, text=True, errors="ignore")
    if res.returncode != 0:
        raise RuntimeError(f"7z 执行失败 (code={res.returncode}):\n{res.stdout}\n{res.stderr}")


def find_app_dir(base_dir: Path) -> Path:
    """定位解压后的 QQ versions/<ver>/resources/app 目录"""
    candidates = list(base_dir.glob("versions/*/resources/app"))
    if candidates:
        return sorted(candidates)[-1]
    # 某些封装会在 Files/ 子目录下
    nested = list(base_dir.glob("Files/versions/*/resources/app"))
    if nested:
        files_root = base_dir / "Files"
        for item in list(files_root.iterdir()):
            dst = base_dir / item.name
            if dst.exists():
                if dst.is_dir():
                    shutil.rmtree(dst)
                else:
                    dst.unlink()
            shutil.move(str(item), str(dst))
        shutil.rmtree(files_root, ignore_errors=True)
        candidates = list(base_dir.glob("versions/*/resources/app"))
        if candidates:
            return sorted(candidates)[-1]
    raise RuntimeError(f"解压后的目录 {base_dir} 中未找到 versions/*/resources/app")


def find_installed_qq() -> Optional[Path]:
    """优先从 Windows 注册表和常见路径检测本机已安装的桌面版 QQ (NTQQ)"""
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


def copy_installed_qq(src_dir: Path, dst_dir: Path):
    """从本机已安装的 QQ 复制一份独立副本到 NapCat 目录（不修改原 QQ，不影响主号）"""
    dst_dir.mkdir(parents=True, exist_ok=True)
    skip_root_names = {"uninstall.exe", "uninstall.xml", "beacon_report.log", "debug.log"}

    # 1. 复制根目录程序文件（跳过卸载程序和日志）
    for item in src_dir.iterdir():
        if item.name.lower() in skip_root_names or item.name.lower() in ("versions", "extension"):
            continue
        dst = dst_dir / item.name
        if item.is_file():
            shutil.copy2(item, dst)

    # 2. 确定当前激活版本目录，只复制最新有效版本以节省空间与时间
    src_versions = src_dir / "versions"
    dst_versions = dst_dir / "versions"
    dst_versions.mkdir(parents=True, exist_ok=True)

    cur_ver = ""
    cfg_file = src_versions / "config.json"
    if cfg_file.is_file():
        try:
            cfg = json.loads(cfg_file.read_text(encoding="utf-8", errors="ignore"))
            cur_ver = str(cfg.get("curVersion") or "").strip()
        except Exception:
            pass

    ver_dirs = [
        d for d in src_versions.iterdir()
        if d.is_dir() and (d / "resources" / "app" / "package.json").is_file()
    ]
    if not ver_dirs:
        raise RuntimeError(f"在 {src_versions} 中未找到有效的 QQ 版本目录")

    chosen_ver = next((d for d in ver_dirs if d.name == cur_ver), None)
    if not chosen_ver:
        chosen_ver = max(ver_dirs, key=lambda d: d.stat().st_mtime)

    print(f"  选中本机 QQ 版本: {chosen_ver.name}")
    # 按 NapCat Shell 标准格式重写干净的 versions/config.json
    # 避免原 QQ 的 readyVersion / prevVersion / 旧 buildId 触发“文件已损坏，请重新安装QQ”
    build_id = chosen_ver.name.rsplit("-", 1)[-1] if "-" in chosen_ver.name else ""
    clean_cfg = {
        "baseVersion": chosen_ver.name,
        "curVersion": chosen_ver.name,
        "prevVersion": "",
        "onErrorVersions": [],
        "buildId": build_id,
        "unzipRetryCount": 0,
    }
    (dst_versions / "config.json").write_text(
        json.dumps(clean_cfg, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    dst_ver_dir = dst_versions / chosen_ver.name
    if dst_ver_dir.exists():
        shutil.rmtree(dst_ver_dir, ignore_errors=True)
    shutil.copytree(chosen_ver, dst_ver_dir)


def find_local_qq_installer() -> Optional[Path]:
    """在 napcat_setup 目录或系统下载目录查找已有的 QQ 安装包"""
    # 1. napcat_setup/QQ.exe 或 QQ*.exe
    direct = SETUP_DIR / "QQ.exe"
    if direct.is_file():
        return direct
    for p in sorted(SETUP_DIR.glob("QQ*.exe"), key=lambda x: x.stat().st_mtime, reverse=True):
        if p.stat().st_size > 50 * 1024 * 1024:
            return p
    # 2. 系统下载目录中已有的 QQ 安装包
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
    """当腾讯 CDN 403 拦截直链下载时，引导用户通过官网下载并自动定位或拖入"""
    print("\n[提示] 腾讯下载节点已开启防盗链校验（HTTP 403），脚本无法直接拉取安装包。")
    print("请通过浏览器从腾讯 QQ 官网下载 Windows 64 位最新版 QQ 安装包：")
    print("  https://im.qq.com/pcqq/")
    ans = input("\n是否现在用浏览器打开 QQ 官网下载页？(Y/n): ").strip().lower()
    if ans != "n":
        try:
            webbrowser.open("https://im.qq.com/pcqq/")
        except Exception:
            pass

    downloads_dir = Path(os.path.expanduser("~")) / "Downloads"
    while True:
        print("\n下载完成后，你可以：")
        print("  - 直接把下载好的 QQ_xxx_x64.exe 拖入本窗口并按回车；")
        print("  - 或直接按回车，自动扫描系统“下载”文件夹中最新的 QQ 安装包。")
        user_in = input("请输入安装包路径（或直接回车自动查找）: ").strip().strip('"').strip("'")
        if user_in:
            candidate = Path(user_in)
            if candidate.is_file():
                return candidate
            print(f"[错误] 文件不存在: {candidate}")
            continue

        # 自动扫描 napcat_setup 与 Downloads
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
        print("[提示] 暂未在下载目录找到 QQ*.exe，请确认浏览器已下载完成，或直接将文件拖入窗口。")


def main():
    print("=" * 58)
    print("   NapCat Shell 自动安装器 (腾讯官方 QQ + 内置 NapCat)")
    print("=" * 58)

    for required in (SEVEN_ZIP, NAPCAT_ZIP, BOOTMAIN_DIR):
        if not required.exists():
            print(f"[错误] 缺少必需文件: {required}")
            sys.exit(1)

    if (TARGET_DIR / "napcat.bat").exists():
        ans = input(f"\n检测到 {TARGET_DIR} 已存在 NapCat，是否重新覆盖安装？(y/N): ").strip().lower()
        if ans != "y":
            print("已取消安装。")
            return

    if TMP_DIR.exists():
        shutil.rmtree(TMP_DIR, ignore_errors=True)
    TMP_DIR.mkdir(parents=True, exist_ok=True)

    try:
        # 1. 优先复用本机已安装的 QQ（最快、免下载，且不影响原 QQ）
        installed_qq = find_installed_qq()
        if installed_qq:
            print(f"\n[1/4] 检测到本机已安装 QQ: {installed_qq}")
            print(f"[2/4] 正在复制独立副本到 {TARGET_DIR}（不会修改原 QQ）...")
            copy_installed_qq(installed_qq, TARGET_DIR)
        else:
            # 2. 未安装 QQ 时，查找本地安装包或引导下载
            local_qq = find_local_qq_installer()
            qq_installer = TMP_DIR / "QQ.exe"
            if local_qq:
                print(f"\n[1/4] 检测到本地已有 QQ 安装包，直接复用: {local_qq}")
                qq_installer = local_qq
            else:
                print("\n[1/4] 未检测到本机已安装 QQ，正在尝试从腾讯官方接口拉取...")
                try:
                    url, ver = fetch_qq_download_url()
                    print(f"  版本: {ver}")
                    print(f"  地址: {url}")
                    download_file(url, qq_installer)
                except Exception as dl_exc:
                    print(f"  自动下载受限 ({dl_exc})")
                    qq_installer = prompt_manual_qq_installer()

            print("\n[2/4] 正在解包腾讯 QQ 安装包到独立目录（可能需要 10~30 秒）...")
            parts_dir = TMP_DIR / "parts"
            parts_dir.mkdir(parents=True, exist_ok=True)
            run_7z(["x", str(qq_installer), "-t#", f"-o{parts_dir}", "-y"])

            sevenz_files = sorted(parts_dir.glob("*.7z"), key=lambda p: p.stat().st_size, reverse=True)
            if not sevenz_files:
                raise RuntimeError("未能从 QQ.exe 中提取出内嵌的 .7z 数据包")
            qq_payload = sevenz_files[0]
            print(f"  提取核心数据块: {qq_payload.name} ({qq_payload.stat().st_size / (1024*1024):.1f} MB)")

            TARGET_DIR.mkdir(parents=True, exist_ok=True)
            run_7z(["x", str(qq_payload), f"-o{TARGET_DIR}", "-y"])

        # 3. 解压 NapCat.Shell.zip 并注入入口
        print("\n[3/4] 正在注入内置 NapCat.Shell.zip 与引导程序...")
        app_dir = find_app_dir(TARGET_DIR)
        napcat_dir = app_dir / "napcat"
        if napcat_dir.exists():
            shutil.rmtree(napcat_dir, ignore_errors=True)
        napcat_dir.mkdir(parents=True, exist_ok=True)

        with zipfile.ZipFile(NAPCAT_ZIP, "r") as zf:
            zf.extractall(napcat_dir)

        pkg_json = app_dir / "package.json"
        if not pkg_json.is_file():
            raise RuntimeError(f"未找到 {pkg_json}")
        bak_json = app_dir / "package.json.bak"
        if not bak_json.exists():
            shutil.copy2(pkg_json, bak_json)

        pkg_data = json.loads(pkg_json.read_text(encoding="utf-8"))
        pkg_data["main"] = "./napcat/napcat.mjs"
        pkg_json.write_text(json.dumps(pkg_data, ensure_ascii=False, indent=2), encoding="utf-8")

        # 复制 bootmain 启动器到 NapCat 根目录
        for item in BOOTMAIN_DIR.iterdir():
            dst = TARGET_DIR / item.name
            if item.is_dir():
                if dst.exists():
                    shutil.rmtree(dst)
                shutil.copytree(item, dst)
            else:
                shutil.copy2(item, dst)

        (TARGET_DIR / "config").mkdir(parents=True, exist_ok=True)

        # 4. 清理临时文件
        print("\n[4/4] 正在清理临时文件...")
        shutil.rmtree(TMP_DIR, ignore_errors=True)

        print("\n" + "=" * 58)
        print("  ✅ NapCat Shell 安装完成！")
        print(f"  安装目录: {TARGET_DIR}")
        print("  接下来请直接双击根目录【一键启动.bat】启动系统，")
        print("  并在弹出的 NapCat 窗口扫码登录 QQ 小号、开启 OneBot v11 WS (3001)。")
        print("=" * 58)
    except Exception as exc:
        print(f"\n[错误] 安装失败: {exc}")
        shutil.rmtree(TMP_DIR, ignore_errors=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
