"""Stop all running uvicorn processes for this project."""

import os
import signal
import subprocess
import sys

# Force UTF-8 output
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

PARENT_DIR = os.path.dirname(os.path.abspath(__file__))
PID_FILE = os.path.join(PARENT_DIR, ".server.pid")

print("=" * 50)
print("  Stopping All for Style / 01-corpus Service")
print("=" * 50)
print()

killed_any = False

# Method 1: PID file
if os.path.exists(PID_FILE):
    try:
        with open(PID_FILE, "r") as f:
            pid = int(f.read().strip())
        try:
            os.kill(pid, signal.SIGTERM)
            print(f"OK Sent termination signal to PID {pid}")
        except OSError:
            print(f"WARN PID {pid} not found, cleaning up stale PID file")
        os.remove(PID_FILE)
        killed_any = True
    except (ValueError, OSError) as e:
        print(f"WARN Failed to read PID file: {e}")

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
                    if "uvicorn" in cmd_result.stdout.lower() or "main:app" in cmd_result.stdout.lower():
                        os.kill(pid, signal.SIGTERM)
                        print(f"OK Killed uvicorn process (PID {pid})")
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
            if ":8000" in line and "LISTENING" in line:
                parts = line.strip().split()
                try:
                    pid = int(parts[-1])
                    os.kill(pid, signal.SIGTERM)
                    print(f"OK Killed process occupying port 8000 (PID {pid})")
                    killed_any = True
                except (ValueError, OSError):
                    pass
except Exception:
    pass

if not killed_any:
    print("INFO No running uvicorn service found.")

print()
print("Done.")
