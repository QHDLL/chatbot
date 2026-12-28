"""下载 v1/requirements.txt 的 Windows 离线 wheel 依赖包到 v1/wheels/。

用法:
    python v1/download_wheels.py              # 默认下载 Python 3.10 ~ 3.13 (win_amd64)
    python v1/download_wheels.py 3.11 3.12    # 仅下载指定版本
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
REQ_FILE = BASE_DIR / "requirements.txt"
WHEELS_DIR = BASE_DIR / "wheels"

DEFAULT_PY_VERSIONS = ("3.10", "3.11", "3.12", "3.13")
MIRRORS = (
    ("清华源", "https://pypi.tuna.tsinghua.edu.cn/simple", "pypi.tuna.tsinghua.edu.cn"),
    ("阿里云源", "https://mirrors.aliyun.com/pypi/simple/", "mirrors.aliyun.com"),
    ("腾讯云源", "https://mirrors.cloud.tencent.com/pypi/simple", "mirrors.cloud.tencent.com"),
    ("PyPI官方源", "https://pypi.org/simple", "pypi.org"),
)


def download_for_version(py_ver: str) -> bool:
    for name, url, host in MIRRORS:
        print(f"\n[信息] 正在下载 Python {py_ver} (win_amd64) 离线包 - {name}...")
        cmd = [
            sys.executable,
            "-m",
            "pip",
            "download",
            "-r",
            str(REQ_FILE),
            "-d",
            str(WHEELS_DIR),
            "--platform",
            "win_amd64",
            "--python-version",
            py_ver,
            "--implementation",
            "cp",
            "--only-binary=:all:",
            "-i",
            url,
            "--trusted-host",
            host,
            "--timeout",
            "60",
            "--retries",
            "3",
        ]
        result = subprocess.run(cmd)
        if result.returncode == 0:
            print(f"[成功] Python {py_ver} 离线包下载完成（来源：{name}）")
            return True
        print(f"[警告] {name} 下载失败，尝试切换下一个镜像源...")
    return False


def main() -> int:
    versions = tuple(sys.argv[1:]) if len(sys.argv) > 1 else DEFAULT_PY_VERSIONS
    WHEELS_DIR.mkdir(parents=True, exist_ok=True)

    failed: list[str] = []
    for ver in versions:
        if not download_for_version(ver):
            failed.append(ver)

    files = sorted(WHEELS_DIR.glob("*.whl"))
    total_mb = sum(f.stat().st_size for f in files) / (1024 * 1024)
    print(f"\n[汇总] 离线包目录: {WHEELS_DIR}")
    print(f"[汇总] 共 {len(files)} 个 wheel 文件，总大小 {total_mb:.2f} MB")

    if failed:
        print(f"[错误] 以下 Python 版本下载失败: {', '.join(failed)}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
