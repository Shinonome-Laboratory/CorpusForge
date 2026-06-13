"""一键终止：停止所有正在运行的 uvicorn 进程（本项目的 FastAPI 服务）。"""

import os
import signal
import subprocess
import sys


# =============================================================================
# 三语辅助
# =============================================================================

def T(zh: str, ja: str, en: str) -> str:
    """短消息：中 / 日 / EN 内联格式。"""
    return f"{zh} / {ja} / {en}"


def M(zh: str, ja: str, en: str) -> str:
    """长消息：三行带语言标签。"""
    return f"[ZH] {zh}\n[JA] {ja}\n[EN] {en}"


# =============================================================================
# 主流程
# =============================================================================

print("═" * 50)
print(M(
    "  终止 All for Style / 01-corpus 服务",
    "  All for Style / 01-corpus サービスを停止",
    "  Stopping All for Style / 01-corpus Service",
))
print("═" * 50)
print()

# ---------------------------------------------------------------------------
# 方案 1：通过 PID 文件精确终止（由 start.py 写入）
# ---------------------------------------------------------------------------
# 强制 UTF-8 输出，确保中日英三语正常显示
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

PARENT_DIR = os.path.dirname(os.path.abspath(__file__))
PID_FILE = os.path.join(PARENT_DIR, ".server.pid")

killed_any = False

if os.path.exists(PID_FILE):
    try:
        with open(PID_FILE, "r") as f:
            pid = int(f.read().strip())
        # 先尝试优雅终止
        try:
            os.kill(pid, signal.SIGTERM)
            print(T(
                f"✅ 已发送终止信号到 PID {pid}",
                f"✅ PID {pid} に終了シグナルを送信しました",
                f"✅ Sent termination signal to PID {pid}",
            ))
        except OSError:
            print(T(
                f"⚠️  PID {pid} 不存在，清理残留 PID 文件",
                f"⚠️  PID {pid} は存在しません。残留 PID ファイルを削除します",
                f"⚠️  PID {pid} not found, cleaning up stale PID file",
            ))
        os.remove(PID_FILE)
        killed_any = True
    except (ValueError, OSError) as e:
        print(T(
            f"⚠️  读取 PID 文件失败: {e}",
            f"⚠️  PID ファイルの読み取り失敗: {e}",
            f"⚠️  Failed to read PID file: {e}",
        ))

# ---------------------------------------------------------------------------
# 方案 2：通过进程名查找并终止 uvicorn
# ---------------------------------------------------------------------------
try:
    # 列出所有 Python 进程，找包含 "uvicorn" 或 "main:app" 的
    result = subprocess.run(
        ["tasklist", "/FI", "IMAGENAME eq python.exe", "/FO", "CSV", "/NH"],
        capture_output=True,
        text=True,
        timeout=10,
    )
    if result.returncode == 0 and result.stdout.strip():
        lines = result.stdout.strip().split("\n")
        for line in lines:
            # tasklist CSV 格式: "python.exe","1234","Console","1","123,456 K"
            parts = line.replace('"', "").split(",")
            if len(parts) >= 2:
                pid_str = parts[1].strip()
                try:
                    pid = int(pid_str)
                except ValueError:
                    continue

                # 用 wmic 获取该 PID 的命令行，判断是否是 uvicorn
                try:
                    cmd_result = subprocess.run(
                        [
                            "wmic", "process", "where",
                            f"ProcessId={pid}",
                            "get", "CommandLine",
                        ],
                        capture_output=True,
                        text=True,
                        timeout=5,
                    )
                    cmdline = cmd_result.stdout.lower()
                    if "uvicorn" in cmdline or "main:app" in cmdline:
                        os.kill(pid, signal.SIGTERM)
                        print(T(
                            f"✅ 已终止 uvicorn 进程 (PID {pid})",
                            f"✅ uvicorn プロセスを終了しました (PID {pid})",
                            f"✅ Killed uvicorn process (PID {pid})",
                        ))
                        killed_any = True
                except Exception:
                    # wmic 对部分进程可能无权限，跳过
                    pass
except Exception:
    pass  # tasklist / wmic 不可用时静默跳过

# ---------------------------------------------------------------------------
# 方案 3：netstat 查找占用 8000 端口的进程
# ---------------------------------------------------------------------------
try:
    netstat_result = subprocess.run(
        [
            "netstat", "-ano", "-p", "TCP",
        ],
        capture_output=True,
        text=True,
        timeout=10,
    )
    if netstat_result.returncode == 0:
        for line in netstat_result.stdout.split("\n"):
            # 找 LISTENING 且端口 8000 的行
            if ":8000" in line and "LISTENING" in line:
                parts = line.strip().split()
                pid_str = parts[-1]
                try:
                    pid = int(pid_str)
                    os.kill(pid, signal.SIGTERM)
                    print(T(
                        f"✅ 已终止占用端口 8000 的进程 (PID {pid})",
                        f"✅ ポート 8000 を使用中のプロセスを終了しました (PID {pid})",
                        f"✅ Killed process occupying port 8000 (PID {pid})",
                    ))
                    killed_any = True
                except (ValueError, OSError):
                    pass
except Exception:
    pass

if not killed_any:
    print(M(
        "ℹ️  未找到正在运行的 uvicorn 服务。",
        "ℹ️  実行中の uvicorn サービスが見つかりません。",
        "ℹ️  No running uvicorn service found.",
    ))

print()
print(M(
    "  完毕。",
    "  完了。",
    "  Done.",
))
