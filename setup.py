"""Environment check and fix for All-for-Style / 01-corpus.

Usage:
    python setup.py              # Check and ask before each fix
    python setup.py --fix        # Check and auto-fix (no prompts)
    python setup.py --check-only # Check only, no fixes
"""

import importlib
import os
import shutil
import socket
import subprocess
import sys
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

PROJECT_ROOT = Path(__file__).resolve().parent

# CLI flags
AUTO_FIX = "--fix" in sys.argv or "-y" in sys.argv
CHECK_ONLY = "--check-only" in sys.argv
INTERACTIVE = not AUTO_FIX and not CHECK_ONLY


def _header(title: str):
    print()
    print("=" * 60)
    print(f"  {title}")
    print("=" * 60)


def ask_yn(prompt: str) -> bool:
    """Ask y/n, Enter defaults to y. Returns False in non-interactive mode."""
    if AUTO_FIX:
        return True
    if CHECK_ONLY:
        return False
    try:
        ans = input(f"   {prompt} [Y/n]: ").strip().lower()
        return ans in ("", "y", "yes")
    except (EOFError, KeyboardInterrupt):
        print()
        return False


def run(cmd: list[str], desc: str) -> bool:
    """Run a command, print progress, return success."""
    print(f"   RUN {desc}...")
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        if result.returncode == 0:
            print(f"   OK  {desc} - Done")
            return True
        else:
            stderr = result.stderr.strip()[:200]
            print(f"   ERR {desc} - Failed: {stderr}")
            return False
    except subprocess.TimeoutExpired:
        print(f"   ERR {desc} - Timeout")
        return False
    except Exception as exc:
        print(f"   ERR {desc} - Error: {exc}")
        return False


def check_port(port: int) -> tuple[bool, str, int | None]:
    """Check if a port is free. Returns (free?, description, pid_or_None)."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(1)
    try:
        result = sock.connect_ex(("127.0.0.1", port))
        if result != 0:
            return True, f"Port {port} free", None
        pid = None
        try:
            netstat = subprocess.run(
                ["netstat", "-ano", "-p", "TCP"],
                capture_output=True, text=True, timeout=5,
            )
            for line in netstat.stdout.split("\n"):
                if f":{port}" in line and "LISTENING" in line:
                    parts = line.strip().split()
                    pid_str = parts[-1]
                    if pid_str.isdigit():
                        pid = int(pid_str)
        except Exception:
            pass
        return False, f"Port {port} in use" + (f" (PID {pid})" if pid else ""), pid
    finally:
        sock.close()


# Registry
CHECKS: list[dict] = []


def register(status: str, name: str, detail: str = "", fix: str | None = None):
    CHECKS.append({"status": status, "name": name, "detail": detail, "fix": fix})


def failures():
    return [c for c in CHECKS if c["status"] == "FAIL"]


def warnings():
    return [c for c in CHECKS if c["status"] == "WARN"]


# ===========================================================================
# Phase 1: Collect checks
# ===========================================================================

# 1. Python version
py_ok = sys.version_info >= (3, 10)
register("OK" if py_ok else "FAIL", "Python >= 3.10", f"Current {sys.version.split()[0]}", None)

# 2. pip
try:
    subprocess.run([sys.executable, "-m", "pip", "--version"], capture_output=True, timeout=10, check=True)
    register("OK", "pip package manager", "pip available")
except Exception:
    register("FAIL", "pip package manager", "pip unavailable, cannot install dependencies", None)

# 3. Required Python packages
REQUIRED_PACKAGES = {
    "fastapi": ("FastAPI", "fastapi"),
    "uvicorn": ("ASGI server", "uvicorn"),
    "httpx": ("HTTP client", "httpx"),
}
for pkg, (desc, pip_name) in REQUIRED_PACKAGES.items():
    try:
        importlib.import_module(pkg)
        register("OK", f"{desc} Framework", f"Installed {pkg}")
    except ImportError:
        register("FAIL", f"{desc} Framework", f"Missing {pkg}", f"pip:{pip_name}")

# 4. Optional Python packages
OPTIONAL_PACKAGES = {
    "whisperx": ("WhisperX ASR", "whisperx"),
    "faster_whisper": ("Faster-Whisper ASR", "faster-whisper"),
    "sentence_transformers": ("Semantic Embedding", "sentence-transformers"),
}
for pkg, (desc, pip_name) in OPTIONAL_PACKAGES.items():
    try:
        importlib.import_module(pkg)
        register("OK", f"{desc}", f"Installed {pkg}")
    except ImportError:
        register("WARN", f"{desc}", "Not installed (feature unavailable)", f"pip:{pip_name}")

# 5. External tools
for tool in ("ffmpeg", "ffprobe"):
    if shutil.which(tool):
        register("OK", f"{tool} (Audio/Video)", f"Path: {shutil.which(tool)}")
    else:
        register("FAIL", f"{tool} (Audio/Video)", f"{tool} not found", "winget:FFmpeg")

# 6. Local module
try:
    import database  # noqa: F401
    register("OK", "database module", "database.py importable")
except ImportError:
    register("FAIL", "database module", "database.py import failed", None)

# 7. Frontend file
html_path = PROJECT_ROOT / "corpus.html"
if html_path.is_file():
    register("OK", "Frontend corpus.html", str(html_path))
else:
    register("FAIL", "Frontend corpus.html", "File not found", None)

# 8. Data directories
DIR_MAP = {
    "../00-data/uploadvideo": "Video storage",
    "tmp": "Temp files",
}
for dir_name, dir_desc in DIR_MAP.items():
    dir_path = PROJECT_ROOT / dir_name
    if dir_path.exists():
        register("OK", dir_desc, str(dir_path))
    else:
        register("WARN", dir_desc, "Directory not found", f"mkdir:{dir_path}")

# 9. Port 8000
port_ok, port_msg, port_pid = check_port(8000)
register("OK" if port_ok else "WARN", "Port 8000", port_msg, f"portkill:{port_pid}" if port_pid else None)

# 10. Ollama service
try:
    import httpx
    try:
        resp = httpx.get("http://localhost:11434/api/tags", timeout=3.0)
        if resp.status_code == 200:
            models = resp.json().get("models", [])
            model_names = [m["name"] for m in models]
            register("OK", "Ollama Service", f"Running - Models: {', '.join(model_names[:5])}")
        else:
            register("WARN", "Ollama Service", "Abnormal response (LLM merge may fail)")
    except Exception:
        register("WARN", "Ollama Service", "Not detected (LLM merge unavailable)")
except ImportError:
    register("WARN", "Ollama Service", "httpx not installed, cannot detect")


# ===========================================================================
# Phase 2: Print report
# ===========================================================================

def print_report():
    _header("Environment Check Report - All for Style / 01-corpus")

    for c in CHECKS:
        icon = {"OK": "  OK", "WARN": "  WARN", "FAIL": "  FAIL"}[c["status"]]
        print(f"{icon}  {c['name']}")
        if c["detail"]:
            print(f"       {c['detail']}")

    print("=" * 60)

    fail_count = len(failures())
    warn_count = len(warnings())

    if fail_count:
        print(f"\nFAIL {fail_count} item(s) failed, fix required")
    if warn_count:
        print(f"WARN {warn_count} warning(s)")
    if not fail_count and not warn_count:
        print("\nOK All checks passed, environment ready")


# ===========================================================================
# Phase 3: Auto-fix
# ===========================================================================

def do_fix():
    fail_list = failures()
    warn_list = warnings()
    fixable = [c for c in fail_list + warn_list if c["fix"]]

    if not fixable:
        return

    pip_pkgs = [c for c in fixable if c["fix"].startswith("pip:")]
    mkdirs = [c for c in fixable if c["fix"].startswith("mkdir:")]
    port_kills = [c for c in fixable if c["fix"].startswith("portkill:")]
    winget_items = [c for c in fixable if c["fix"].startswith("winget:")]

    _header("Auto-Fix")

    fixed_count = 0

    # 3a. pip install
    if pip_pkgs:
        pkgs = [c["fix"].split(":", 1)[1] for c in pip_pkgs]
        names = [c["name"] for c in pip_pkgs]
        print(f"\n  Python packages: {', '.join(names)}")
        if ask_yn(f"Run pip install {' '.join(pkgs)}?"):
            cmd = [sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check"] + pkgs
            ok = run(cmd, f"pip install {' '.join(pkgs)}")
            if ok:
                for c in pip_pkgs:
                    c["status"] = "OK"
                    c["detail"] = f"Installed {c['fix'].split(':', 1)[1]}"
                    fixed_count += 1

    # 3b. Create directories
    for c in mkdirs:
        dir_path = Path(c["fix"].split(":", 1)[1])
        if ask_yn(f"Create directory {dir_path}?"):
            try:
                dir_path.mkdir(parents=True, exist_ok=True)
                c["status"] = "OK"
                c["detail"] = f"Created: {dir_path}"
                print(f"   OK Created {dir_path}")
                fixed_count += 1
            except OSError as exc:
                print(f"   ERR Create failed: {exc}")

    # 3c. Free port 8000
    for c in port_kills:
        pid_str = c["fix"].split(":", 1)[1]
        pid = int(pid_str) if pid_str.isdigit() else None
        if pid and ask_yn(f"Kill process PID {pid} occupying port 8000?"):
            try:
                import signal
                os.kill(pid, signal.SIGTERM)
                print(f"   OK Killed PID {pid}")
                c["status"] = "OK"
                c["detail"] = "Port 8000 released"
                fixed_count += 1
            except OSError as exc:
                print(f"   ERR Kill failed: {exc}")

    # 3d. winget install FFmpeg
    if winget_items:
        names = [c["name"] for c in winget_items]
        if shutil.which("winget") is not None:
            print(f"\n  System tools: {', '.join(names)}")
            if ask_yn("Install FFmpeg via winget?"):
                run(["winget", "install", "FFmpeg", "--accept-source-agreements"], "winget install FFmpeg")
                for c in winget_items:
                    tool = "ffmpeg" if "ffmpeg" in c["name"].lower() else "ffprobe"
                    if shutil.which(tool):
                        c["status"] = "OK"
                        c["detail"] = f"Path: {shutil.which(tool)}"
                        fixed_count += 1
        else:
            print(f"\n  {', '.join(names)} - Please install manually:")
            print("     https://ffmpeg.org/download.html")

    if fixed_count:
        print(f"\n  OK {fixed_count} item(s) fixed")

    # Re-verify pip packages
    if pip_pkgs:
        print("\n  Re-verifying Python packages...")
        for c in pip_pkgs:
            pkg_name = c["fix"].split(":", 1)[1].replace("-", "_")
            try:
                importlib.import_module(pkg_name)
                c["status"] = "OK"
                c["detail"] = f"Installed {c['fix'].split(':', 1)[1]}"
            except ImportError:
                c["status"] = "FAIL"
                c["detail"] = f"Still cannot import {c['fix'].split(':', 1)[1]} after install"

    _header("Final Status")
    for c in CHECKS:
        icon = {"OK": "  OK", "WARN": "  WARN", "FAIL": "  FAIL"}[c["status"]]
        print(f"{icon}  {c['name']}")
        if c["detail"]:
            print(f"       {c['detail']}")
    print("=" * 60)

    remaining_fail = len(failures())
    if remaining_fail:
        print(f"\nFAIL {remaining_fail} item(s) still failed. Handle manually and retry.")
        print("   python setup.py --fix   to retry auto-fix")
        sys.exit(1)
    else:
        print("\nOK Environment ready, run python start.py to start service")
        sys.exit(0)


# ===========================================================================
# Main
# ===========================================================================

if __name__ == "__main__":
    print_report()

    fail_list = failures()
    warn_list = warnings()

    if not fail_list and not warn_list:
        sys.exit(0)

    if CHECK_ONLY:
        sys.exit(1 if fail_list else 0)

    fixable = [c for c in fail_list + warn_list if c["fix"]]
    if fixable:
        if AUTO_FIX:
            do_fix()
        else:
            print()
            if ask_yn("Auto-fix the above issues?"):
                do_fix()
            else:
                print("You can run python setup.py --fix later for auto-fix")
                sys.exit(1 if fail_list else 0)
    else:
        if fail_list:
            print("No auto-fixable items, please handle FAIL items above manually")
            sys.exit(1)
        sys.exit(0)
