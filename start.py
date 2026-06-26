"""One-click start: stop old service, run FastAPI, open browser.

Fast startup — does NOT run environment checks. The environment check lives
in setup.py. Run it first if you need to verify or fix your environment:
    python setup.py              # Check and ask before each fix
    python setup.py --fix        # Check and auto-fix

Usage:
    python start.py              # Start directly (no env check)
"""

import os
import signal
import subprocess
import sys
import time
import webbrowser
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

PROJECT_ROOT = Path(__file__).resolve().parent
PORT = 8000
HOST = "0.0.0.0"
URL = f"http://127.0.0.1:{PORT}"
PID_FILE = PROJECT_ROOT / ".server.pid"


def _header(title: str):
    print("=" * 50)
    print(f"  {title}")
    print("=" * 50)


# Main flow
_header("All for Style / 01-corpus Starting...")
print()
print(f"Backend URL: {URL}")
print("Press Ctrl+C to stop service")
print()

# Environment check moved to setup.py — run `python setup.py` separately if needed.
# start.py skips it for faster startup.

# Stop old service
print(">>> Checking and stopping old service...")

killed_any = False

# Method 1: PID file
if PID_FILE.exists():
    try:
        old_pid = int(PID_FILE.read_text().strip())
        try:
            os.kill(old_pid, signal.SIGTERM)
            print(f"   OK Killed old process PID {old_pid}")
            killed_any = True
        except OSError:
            print(f"   WARN PID {old_pid} no longer exists")
        PID_FILE.unlink()
    except (ValueError, OSError) as e:
        print(f"   WARN Failed to read PID file: {e}")

# Method 2: Find uvicorn by process name
try:
    result = subprocess.run(
        ["tasklist", "/FI", "IMAGENAME eq python.exe", "/FO", "CSV", "/NH"],
        capture_output=True, text=True, timeout=10,
    )
    if result.returncode == 0 and result.stdout.strip():
        for line in result.stdout.strip().split("\n"):
            parts = line.replace('"', "").split(",")
            if len(parts) >= 2:
                try:
                    pid = int(parts[1].strip())
                except ValueError:
                    continue
                try:
                    cmd_result = subprocess.run(
                        ["wmic", "process", "where", f"ProcessId={pid}",
                         "get", "CommandLine"],
                        capture_output=True, text=True, timeout=5,
                    )
                    if ("uvicorn" in cmd_result.stdout.lower() or "main:app" in cmd_result.stdout.lower()) and pid != os.getpid():
                        os.kill(pid, signal.SIGTERM)
                        print(f"   OK Killed uvicorn process PID {pid}")
                        killed_any = True
                except Exception:
                    pass
except Exception:
    pass

# Method 3: Find by port 8000
try:
    netstat_result = subprocess.run(
        ["netstat", "-ano", "-p", "TCP"],
        capture_output=True, text=True, timeout=10,
    )
    if netstat_result.returncode == 0:
        for line in netstat_result.stdout.split("\n"):
            if f":{PORT}" in line and "LISTENING" in line:
                parts = line.strip().split()
                try:
                    pid = int(parts[-1])
                    if pid != os.getpid():
                        os.kill(pid, signal.SIGTERM)
                        print(f"   OK Killed process PID {pid} occupying port {PORT}")
                        killed_any = True
                except (ValueError, OSError):
                    pass
except Exception:
    pass

if killed_any:
    time.sleep(1.0)
    print()

print(f">>> Starting FastAPI service (uvicorn main:app --host {HOST} --port {PORT})...")
print()

# Start uvicorn
proc = subprocess.Popen(
    [
        sys.executable, "-m", "uvicorn",
        "main:app",
        f"--host={HOST}",
        f"--port={PORT}",
    ],
    cwd=str(PROJECT_ROOT),
    stdout=subprocess.PIPE,
    stderr=subprocess.STDOUT,
    text=True,
    encoding="utf-8",
)

PID_FILE.write_text(str(proc.pid))

# Wait for server ready, then open browser
browser_opened = False
try:
    for line in proc.stdout:
        print(line, end="")
        if not browser_opened and "Uvicorn running on" in line:
            time.sleep(0.5)
            print(f"\n>>> Opening browser -> {URL}")
            print()
            webbrowser.open(URL)
            browser_opened = True
except KeyboardInterrupt:
    print("\n>>> Received stop signal, shutting down...")
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
    if PID_FILE.exists():
        PID_FILE.unlink()
    print(">>> Service stopped.")
    sys.exit(0)
