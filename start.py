"""One-click start: stop old service, run FastAPI, open browser.

Usage:
    python start.py              # Run env check before starting (report only)
    python start.py --fix        # Auto-fix environment issues before starting
    python start.py --no-check   # Skip environment check, start directly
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

AUTO_FIX = "--fix" in sys.argv
SKIP_CHECK = "--no-check" in sys.argv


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

# Environment check
check_script = PROJECT_ROOT / "setup.py"
if check_script.exists() and not SKIP_CHECK:
    args = [sys.executable, str(check_script)]
    if AUTO_FIX:
        args.append("--fix")
    else:
        args.append("--check-only")

    print(">>> Running environment check...")
    result = subprocess.run(args, capture_output=False)

    if result.returncode != 0:
        print()
        if not AUTO_FIX:
            print("WARN Environment check has failed items.")
            print("   python setup.py --fix        Auto-fix")
            print("   python start.py --fix        Fix and start")
            print("   python start.py --no-check   Skip check and start")
            print()
            try:
                ans = input("   Continue to start anyway? [y/N]: ").strip().lower()
                if ans not in ("y", "yes"):
                    print(">>> Cancelled.")
                    sys.exit(1)
            except (EOFError, KeyboardInterrupt):
                print()
                sys.exit(1)
        else:
            print("WARN Some issues cannot be auto-fixed, please handle manually and retry.")
            sys.exit(result.returncode)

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
