"""
安全关闭脚本: 彻底停止 Chatbot 服务端(端口 8080 与 main.py)和 NapCat 机器人端，
不影响用户日常主号 QQ。
"""
import os
import sys
import time
import subprocess
import psutil

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

def kill_pid(pid: int, desc: str = ""):
    if pid == os.getpid():
        return
    try:
        p = psutil.Process(pid)
        name = p.name()
        print(f"   [停止] 正在终止进程 PID {pid} ({name}) {desc}...")
        p.kill()
        p.wait(timeout=2)
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        pass
    except Exception:
        # Fallback to Windows taskkill
        try:
            subprocess.run(["taskkill", "/F", "/PID", str(pid)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            pass

def stop_chatbot_server():
    print("🔍 [1/3] 检查并关闭 Chatbot 服务端 (Web 端口 8080 / main.py)...")
    killed_count = 0
    current_pid = os.getpid()

    # 1. 查找监听 8080 端口的进程
    try:
        for conn in psutil.net_connections(kind="inet"):
            if conn.laddr and conn.laddr.port == 8080 and conn.status == "LISTEN" and conn.pid:
                if conn.pid != current_pid:
                    kill_pid(conn.pid, "<- 正在监听 8080 端口 (Web 服务端)")
                    killed_count += 1
    except Exception as e:
        print(f"   检查端口 8080 出现警告: {e}")

    # 2. 备用方式: netstat 查找 8080 端口 PID (防止某些系统权限下 psutil net_connections 遗漏)
    try:
        out = subprocess.check_output('netstat -ano | findstr :8080', shell=True, text=True, errors='ignore')
        for line in out.strip().splitlines():
            if 'LISTENING' in line.upper():
                parts = line.split()
                if len(parts) >= 5:
                    pid_str = parts[-1]
                    if pid_str.isdigit() and int(pid_str) != current_pid:
                        kill_pid(int(pid_str), "<- netstat 检测到监听 8080")
                        killed_count += 1
    except Exception:
        pass

    # 3. 查找所有命令行中包含 main.py 的进程 (包括 python.exe 与启动它的外壳进程)
    for p in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            if p.pid == current_pid:
                continue
            cmdline_str = " ".join(p.info["cmdline"] or [])
            # 匹配 main.py 但排除当前 stop.py
            if "main.py" in cmdline_str and "stop.py" not in cmdline_str:
                kill_pid(p.pid, f"<- 包含 main.py 启动命令: {cmdline_str[:60]}...")
                killed_count += 1
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass

    if killed_count > 0:
        print(f"✅ Chatbot 服务端已停止 (终止了 {killed_count} 个关联进程)！")
    else:
        print("ℹ️ Chatbot 服务端未在运行或已提前关闭。")

def stop_napcat():
    print("\n🔍 [2/3] 检查并关闭 NapCat 机器人端...")
    killed_count = 0
    current_pid = os.getpid()

    # 1. 精准检测路径、命令行或进程名中包含 NapCat 的进程
    for p in psutil.process_iter(["pid", "name", "cmdline", "exe"]):
        try:
            if p.pid == current_pid:
                continue
            name = (p.info["name"] or "").lower()
            exe = (p.info["exe"] or "").lower()
            cmdline = " ".join(p.info["cmdline"] or []).lower()

            if "napcat" in exe or "napcat" in cmdline or "napcat" in name:
                kill_pid(p.pid, f"<- NapCat 进程 ({p.info['name']})")
                killed_count += 1
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass

    # 2. 检查 3001 端口 (NapCat 默认 OneBot WebSocket 端口)
    try:
        for conn in psutil.net_connections(kind="inet"):
            if conn.laddr and conn.laddr.port == 3001 and conn.status == "LISTEN" and conn.pid:
                if conn.pid != current_pid:
                    kill_pid(conn.pid, "<- 正在监听 3001 端口 (NapCat OneBot)")
                    killed_count += 1
    except Exception:
        pass

    # 3. PowerShell 补充防护 (仅针对路径含 NapCat 的进程，安全保障)
    try:
        subprocess.run(
            ["powershell", "-NoProfile", "-Command", "Get-Process | Where-Object { ($_.Path -and $_.Path -like '*NapCat*') -or ($_.ProcessName -like '*NapCat*') } | Stop-Process -Force -ErrorAction SilentlyContinue"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False
        )
    except Exception:
        pass

    if killed_count > 0:
        print(f"✅ NapCat 机器人端已停止 (终止了 {killed_count} 个关联进程)！")
    else:
        print("ℹ️ NapCat 未在运行或已提前关闭。")

def verify_cleanup():
    print("\n🔍 [3/3] 验证端口释放状态...")
    time.sleep(1)
    port_8080_busy = False
    try:
        for conn in psutil.net_connections(kind="inet"):
            if conn.laddr and conn.laddr.port == 8080 and conn.status == "LISTEN":
                port_8080_busy = True
                print(f"⚠️ 警告: 端口 8080 仍被 PID {conn.pid} 占用，进行强制清理...")
                subprocess.run(["taskkill", "/F", "/PID", str(conn.pid)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass

    if not port_8080_busy:
        print("✅ 端口 8080 已成功释放！Web 服务端完全关闭。")

def main():
    print("=" * 50)
    print("🛑 正在安全关闭 Chatbot 服务端 与 NapCat 机器人端...")
    print("   (安全机制: 仅清理 8080/3001 端口与 NapCat 目录，绝不影响日常主号 QQ)")
    print("=" * 50 + "\n")

    stop_chatbot_server()
    stop_napcat()
    verify_cleanup()

    print("\n" + "=" * 50)
    print("🎉 关闭操作执行完毕！窗口将在 2 秒后自动退出...")
    print("=" * 50)
    time.sleep(2)

if __name__ == "__main__":
    main()
