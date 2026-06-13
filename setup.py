"""一键检查 + 一键安装配置运行环境。

用法:
    python setup.py              # 检查并逐一询问修复
    python setup.py --fix        # 检查并自动修复（不询问）
    python setup.py --check-only # 仅检查，不修复
"""

import importlib
import os
import shutil
import socket
import subprocess
import sys
from pathlib import Path

# 强制 UTF-8 输出，确保中日英三语正常显示
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

PROJECT_ROOT = Path(__file__).resolve().parent

# ===========================================================================
# 命令行参数
# ===========================================================================
AUTO_FIX = "--fix" in sys.argv or "-y" in sys.argv
CHECK_ONLY = "--check-only" in sys.argv
INTERACTIVE = not AUTO_FIX and not CHECK_ONLY

# ===========================================================================
# 三语辅助
# ===========================================================================


def T(zh: str, ja: str, en: str) -> str:
    """短消息：中 / 日 / EN 内联格式。"""
    return f"{zh} / {ja} / {en}"


def M(zh: str, ja: str, en: str) -> str:
    """长消息：三行带语言标签。"""
    return f"[ZH] {zh}\n[JA] {ja}\n[EN] {en}"


# ===========================================================================
# 工具函数
# ===========================================================================


def ask_yn(prompt_zh: str, prompt_ja: str, prompt_en: str) -> bool:
    """询问用户 y/n，Enter 默认 y。非交互模式下返回 False。"""
    if AUTO_FIX:
        return True
    if CHECK_ONLY:
        return False
    try:
        prompt = f"   {prompt_zh} / {prompt_ja} / {prompt_en} [Y/n]: "
        ans = input(prompt).strip().lower()
        return ans in ("", "y", "yes")
    except (EOFError, KeyboardInterrupt):
        print()
        return False


def run(cmd: list[str], desc: str) -> bool:
    """运行命令，打印进度，返回是否成功。"""
    print(f"   ⏳ {desc}…")
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        if result.returncode == 0:
            print(f"   ✅ {desc} — {T('完成', '完了', 'Done')}")
            return True
        else:
            stderr = result.stderr.strip()[:200]
            print(f"   ❌ {desc} — {T('失败', '失敗', 'Failed')}: {stderr}")
            return False
    except subprocess.TimeoutExpired:
        print(f"   ❌ {desc} — {T('超时', 'タイムアウト', 'Timeout')}")
        return False
    except Exception as exc:
        print(f"   ❌ {desc} — {T('异常', 'エラー', 'Error')}: {exc}")
        return False


def check_port(port: int) -> tuple[bool, str, int | None]:
    """检查端口占用。返回 (空闲?, 描述, 占用进程PID)。"""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(1)
    try:
        result = sock.connect_ex(("127.0.0.1", port))
        if result != 0:
            return True, T(
                f"端口 {port} 空闲",
                f"ポート {port} は空き",
                f"Port {port} free",
            ), None
        # 端口被占用，尝试找出 PID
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
        return False, T(
            f"端口 {port} 已被占用",
            f"ポート {port} は使用中",
            f"Port {port} in use",
        ) + (f" (PID {pid})" if pid else ""), pid
    finally:
        sock.close()


# ===========================================================================
# 注册表 — 每项: (status, name, detail, fix_action)
# fix_action: None (不可自动修复) | "pip:xxx" | "mkdir:path" | "portkill:pid" | "winget:xxx"
# ===========================================================================
# 存储为 list[dict] 以便按阶段处理
CHECKS: list[dict] = []


def register(status: str, name: str, detail: str = "", fix: str | None = None):
    CHECKS.append({"status": status, "name": name, "detail": detail, "fix": fix})


def failures():
    return [c for c in CHECKS if c["status"] == "FAIL"]


def warnings():
    return [c for c in CHECKS if c["status"] == "WARN"]


# ===========================================================================
# 阶段 1：收集所有检查结果
# ===========================================================================

# --- 1. Python 版本 ---
py_ok = sys.version_info >= (3, 10)
register("OK" if py_ok else "FAIL",
         "Python ≥ 3.10",
         f"{T('当前', '現在', 'Current')} {sys.version.split()[0]}",
         None)  # 无法自动升级 Python

# --- 2. pip 自身 ---
try:
    subprocess.run([sys.executable, "-m", "pip", "--version"],
                   capture_output=True, timeout=10, check=True)
    register("OK",
             T("pip 包管理器", "pip パッケージマネージャー", "pip package manager"),
             T("pip 可用", "pip 利用可能", "pip available"))
except Exception:
    register("FAIL",
             T("pip 包管理器", "pip パッケージマネージャー", "pip package manager"),
             T("pip 不可用，无法安装依赖", "pip 利用不可、依存関係をインストールできません",
                "pip unavailable, cannot install dependencies"),
             None)

# --- 3. 必需 Python 包 ---
REQUIRED_PACKAGES = {
    "fastapi": ("FastAPI", "fastapi"),
    "uvicorn": ("ASGI", "uvicorn"),
    "httpx": ("HTTP", "httpx"),
}
for pkg, (desc, pip_name) in REQUIRED_PACKAGES.items():
    try:
        importlib.import_module(pkg)
        register("OK", f"{desc} {T('框架', 'フレームワーク', 'Framework')}",
                 T(f"已安装 {pkg}", f"インストール済み {pkg}", f"Installed {pkg}"))
    except ImportError:
        register("FAIL", f"{desc} {T('框架', 'フレームワーク', 'Framework')}",
                 T(f"缺少 {pkg}", f"{pkg} が見つかりません", f"Missing {pkg}"),
                 f"pip:{pip_name}")

# --- 4. 可选 Python 包 ---
OPTIONAL_PACKAGES = {
    "faster_whisper": ("Whisper", "faster-whisper"),
    "sentence_transformers": ("Semantic", "sentence-transformers"),
}
for pkg, (desc, pip_name) in OPTIONAL_PACKAGES.items():
    try:
        importlib.import_module(pkg)
        register("OK", f"{desc} {T('语音识别', '音声認識', 'Speech Recognition')}",
                 T(f"已安装 {pkg}", f"インストール済み {pkg}", f"Installed {pkg}"))
    except ImportError:
        register("WARN", f"{desc} {T('语音识别', '音声認識', 'Speech Recognition')}",
                 T("未安装（ASR 功能不可用）", "未インストール（ASR機能利用不可）",
                    "Not installed (ASR unavailable)"),
                 f"pip:{pip_name}")

# --- 5. 外部工具 ---
EXTERNAL_TOOLS = {
    "ffmpeg": "FFmpeg",
    "ffprobe": "FFprobe",
}
for tool, desc in EXTERNAL_TOOLS.items():
    if shutil.which(tool):
        register("OK", f"{desc} ({T('音视频处理', '音声・動画処理', 'Audio/Video')})",
                 T(f"路径: {shutil.which(tool)}", f"パス: {shutil.which(tool)}",
                    f"Path: {shutil.which(tool)}"))
    else:
        register("FAIL", f"{desc} ({T('音视频处理', '音声・動画処理', 'Audio/Video')})",
                 T(f"未找到 {tool}", f"{tool} が見つかりません", f"{tool} not found"),
                 f"winget:FFmpeg")

# --- 6. 本地模块 ---
try:
    import database  # noqa: F401
    register("OK",
             T("database 模块", "database モジュール", "database module"),
             T("database.py 可导入", "database.py インポート可能", "database.py importable"))
except ImportError:
    register("FAIL",
             T("database 模块", "database モジュール", "database module"),
             T("database.py 导入失败", "database.py インポート失敗",
                "database.py import failed"),
             None)

# --- 7. 前端文件 ---
html_path = PROJECT_ROOT / "corpus.html"
if html_path.is_file():
    register("OK",
             T("前端页面 corpus.html", "フロントエンド corpus.html", "Frontend corpus.html"),
             str(html_path))
else:
    register("FAIL",
             T("前端页面 corpus.html", "フロントエンド corpus.html", "Frontend corpus.html"),
             T("文件不存在", "ファイルが存在しません", "File not found"),
             None)

# --- 8. 数据目录 ---
DIR_MAP = {
    "videos": T("视频存储目录", "動画ストレージ", "Video storage"),
    "tmp": T("临时文件目录", "一時ファイル", "Temp files"),
}
for dir_name, dir_desc in DIR_MAP.items():
    dir_path = PROJECT_ROOT / dir_name
    if dir_path.exists():
        register("OK", dir_desc, str(dir_path))
    else:
        register("WARN", dir_desc,
                 T("目录不存在", "ディレクトリが存在しません", "Directory not found"),
                 f"mkdir:{dir_path}")

# --- 9. 端口 8000 ---
port_ok, port_msg, port_pid = check_port(8000)
register("OK" if port_ok else "WARN",
         T("端口 8000", "ポート 8000", "Port 8000"),
         port_msg,
         f"portkill:{port_pid}" if port_pid else None)

# --- 10. Ollama 服务 ---
try:
    import httpx
    try:
        resp = httpx.get("http://localhost:11434/api/tags", timeout=3.0)
        if resp.status_code == 200:
            models = resp.json().get("models", [])
            model_names = [m["name"] for m in models]
            register("OK",
                     T("Ollama 服务", "Ollama サービス", "Ollama Service"),
                     T(f"运行中 · 模型: {', '.join(model_names[:5])}",
                       f"実行中 · モデル: {', '.join(model_names[:5])}",
                       f"Running · Models: {', '.join(model_names[:5])}"))
        else:
            register("WARN",
                     T("Ollama 服务", "Ollama サービス", "Ollama Service"),
                     T("响应异常（LLM 聚合可能失败）",
                       "応答異常（LLM集約が失敗する可能性があります）",
                       "Abnormal response (LLM aggregation may fail)"))
    except Exception:
        register("WARN",
                 T("Ollama 服务", "Ollama サービス", "Ollama Service"),
                 T("未检测到（LLM 聚合不可用）",
                   "検出されません（LLM集約利用不可）",
                   "Not detected (LLM aggregation unavailable)"))
except ImportError:
    register("WARN",
             T("Ollama 服务", "Ollama サービス", "Ollama Service"),
             T("httpx 未安装，无法检测", "httpx 未インストール、検出不可",
                "httpx not installed, cannot detect"))


# ===========================================================================
# 阶段 2：输出报告
# ===========================================================================


def _header(title_zh: str, title_ja: str, title_en: str):
    print()
    print("═" * 60)
    print(f"  [ZH] {title_zh}")
    print(f"  [JA] {title_ja}")
    print(f"  [EN] {title_en}")
    print("═" * 60)


def print_report():
    _header(
        "环境检查报告 — All for Style / 01-corpus",
        "環境チェックレポート — All for Style / 01-corpus",
        "Environment Check Report — All for Style / 01-corpus",
    )

    for c in CHECKS:
        icon = {"OK": "  ✅", "WARN": "  ⚠️", "FAIL": "  ❌"}[c["status"]]
        print(f"{icon}  {c['name']}")
        if c["detail"]:
            print(f"       {c['detail']}")

    print("═" * 60)

    fail_count = len(failures())
    warn_count = len(warnings())

    if fail_count:
        print(f"\n❌ {fail_count} {T('项检查未通过，需要修复', '項目が不合格、修正が必要です', 'item(s) failed, fix required')}")
    if warn_count:
        print(f"⚠️  {warn_count} {T('项警告', '項目の警告', 'warning(s)')}")
    if not fail_count and not warn_count:
        print(f"\n✅ {T('所有检查通过，环境就绪', 'すべてのチェック合格、環境準備完了', 'All checks passed, environment ready')}")


# ===========================================================================
# 阶段 3：自动修复
# ===========================================================================


def do_fix():
    fail_list = failures()
    warn_list = warnings()
    fixable = [c for c in fail_list + warn_list if c["fix"]]

    if not fixable:
        return

    # 统计
    pip_pkgs = [c for c in fixable if c["fix"].startswith("pip:")]
    mkdirs = [c for c in fixable if c["fix"].startswith("mkdir:")]
    port_kills = [c for c in fixable if c["fix"].startswith("portkill:")]
    winget_items = [c for c in fixable if c["fix"].startswith("winget:")]

    _header(
        "自动修复",
        "自動修復",
        "Auto-Fix",
    )

    fixed_count = 0

    # --- 3a. pip 安装 ---
    if pip_pkgs:
        pkgs = [c["fix"].split(":", 1)[1] for c in pip_pkgs]
        names = [c["name"] for c in pip_pkgs]
        print(f"\n  📦 {T('Python 包', 'Python パッケージ', 'Python packages')}: {', '.join(names)}")
        if ask_yn(f"执行 pip install {' '.join(pkgs)} ?",
                  f"pip install {' '.join(pkgs)} を実行しますか？",
                  f"Run pip install {' '.join(pkgs)}?"):
            cmd = [
                sys.executable, "-m", "pip", "install",
                "--quiet", "--disable-pip-version-check",
            ] + pkgs
            ok = run(cmd, f"pip install {' '.join(pkgs)}")
            if ok:
                for c in pip_pkgs:
                    c["status"] = "OK"
                    c["detail"] = T(
                        f"已安装 {c['fix'].split(':',1)[1]}",
                        f"インストール済み {c['fix'].split(':',1)[1]}",
                        f"Installed {c['fix'].split(':',1)[1]}",
                    )
                    fixed_count += 1

    # --- 3b. 创建目录 ---
    for c in mkdirs:
        dir_path = Path(c["fix"].split(":", 1)[1])
        if ask_yn(f"创建目录 {dir_path} ?",
                  f"ディレクトリ {dir_path} を作成しますか？",
                  f"Create directory {dir_path}?"):
            try:
                dir_path.mkdir(parents=True, exist_ok=True)
                c["status"] = "OK"
                c["detail"] = T(f"已创建: {dir_path}", f"作成済み: {dir_path}", f"Created: {dir_path}")
                print(f"   ✅ {T('已创建', '作成済み', 'Created')} {dir_path}")
                fixed_count += 1
            except OSError as exc:
                print(f"   ❌ {T('创建失败', '作成失敗', 'Create failed')}: {exc}")

    # --- 3c. 释放端口 ---
    for c in port_kills:
        pid_str = c["fix"].split(":", 1)[1]
        pid = int(pid_str) if pid_str.isdigit() else None
        if pid and ask_yn(f"终止占用端口 8000 的进程 PID {pid} ?",
                          f"ポート 8000 を使用中のプロセス PID {pid} を終了しますか？",
                          f"Kill process PID {pid} occupying port 8000?"):
            try:
                import signal
                os.kill(pid, signal.SIGTERM)
                print(f"   ✅ {T('已终止 PID', 'PID 終了済み', 'Killed PID')} {pid}")
                c["status"] = "OK"
                c["detail"] = T("已释放端口 8000", "ポート 8000 解放済み", "Port 8000 released")
                fixed_count += 1
            except OSError as exc:
                print(f"   ❌ {T('终止失败', '終了失敗', 'Kill failed')}: {exc}")

    # --- 3d. winget 安装 FFmpeg ---
    if winget_items:
        names = [c["name"] for c in winget_items]
        ff_ok = shutil.which("winget") is not None
        if ff_ok:
            print(f"\n  🔧 {T('系统工具', 'システムツール', 'System tools')}: {', '.join(names)}")
            if ask_yn("使用 winget 安装 FFmpeg ?",
                      "winget で FFmpeg をインストールしますか？",
                      "Install FFmpeg via winget?"):
                run(["winget", "install", "FFmpeg", "--accept-source-agreements"],
                    "winget install FFmpeg")
                # 重新检测
                for c in winget_items:
                    tool = "ffmpeg" if "ffmpeg" in c["name"].lower() else "ffprobe"
                    if shutil.which(tool):
                        c["status"] = "OK"
                        c["detail"] = T(
                            f"路径: {shutil.which(tool)}",
                            f"パス: {shutil.which(tool)}",
                            f"Path: {shutil.which(tool)}",
                        )
                        fixed_count += 1
        else:
            print(f"\n  🔧 {', '.join(names)} — {T('请手动安装', '手動でインストールしてください', 'Please install manually')}:")
            print("     https://ffmpeg.org/download.html")
            print(f"     {T('或使用 winget: winget install FFmpeg', 'または winget: winget install FFmpeg', 'Or use: winget install FFmpeg')}")

    if fixed_count:
        print(f"\n  ✅ {T(f'已修复 {fixed_count} 项', f'{fixed_count} 項目を修正しました', f'{fixed_count} item(s) fixed')}")

    # 重新检查 pip 安装的包是否真正可用
    if pip_pkgs:
        print(f"\n  🔄 {T('重新验证 Python 包…', 'Python パッケージを再検証…', 'Re-verifying Python packages…')}")
        for c in pip_pkgs:
            pkg_name = c["fix"].split(":", 1)[1].replace("-", "_")
            try:
                importlib.import_module(pkg_name)
                c["status"] = "OK"
                c["detail"] = T(
                    f"已安装 {c['fix'].split(':',1)[1]}",
                    f"インストール済み {c['fix'].split(':',1)[1]}",
                    f"Installed {c['fix'].split(':',1)[1]}",
                )
            except ImportError:
                c["status"] = "FAIL"
                c["detail"] = T(
                    f"安装后仍无法导入 {c['fix'].split(':',1)[1]}",
                    f"インストール後も {c['fix'].split(':',1)[1]} をインポートできません",
                    f"Still cannot import {c['fix'].split(':',1)[1]} after install",
                )

    _header(
        "最终状态",
        "最終状態",
        "Final Status",
    )
    for c in CHECKS:
        icon = {"OK": "  ✅", "WARN": "  ⚠️", "FAIL": "  ❌"}[c["status"]]
        print(f"{icon}  {c['name']}")
        if c["detail"]:
            print(f"       {c['detail']}")
    print("═" * 60)

    remaining_fail = len(failures())
    if remaining_fail:
        print(f"\n❌ {remaining_fail} {T('项仍未通过。请手动处理上述 ❌ 项后重试。', '項目がまだ不合格です。上記の❌項目を手動で対応して再試行してください。', 'item(s) still failed. Please handle ❌ items above manually and retry.')}")
        print(f"   python setup.py --fix   {T('可再次尝试自动修复', 'で再び自動修正を試行', 'to retry auto-fix')}")
        sys.exit(1)
    else:
        print(f"\n✅ {T('环境就绪，可以运行 python start.py 启动服务', '環境準備完了、python start.py でサービスを起動できます', 'Environment ready, run python start.py to start service')}")
        sys.exit(0)


# ===========================================================================
# 主入口
# ===========================================================================

if __name__ == "__main__":
    print_report()

    fail_list = failures()
    warn_list = warnings()

    if not fail_list and not warn_list:
        sys.exit(0)

    if CHECK_ONLY:
        if fail_list:
            sys.exit(1)
        sys.exit(0)

    # 任何可修复的项 → 进入修复流程
    fixable = [c for c in fail_list + warn_list if c["fix"]]
    if fixable:
        if AUTO_FIX:
            do_fix()
        else:
            print()
            if ask_yn("是否自动修复以上问题？",
                      "上記の問題を自動修正しますか？",
                      "Auto-fix the above issues?"):
                do_fix()
            else:
                print(f"\n{T('可以稍后运行 python setup.py --fix 进行自动修复', '後で python setup.py --fix で自動修正を実行できます', 'You can run python setup.py --fix later for auto-fix')}")
                if fail_list:
                    sys.exit(1)
                sys.exit(0)
    else:
        if fail_list:
            print(f"\n{T('无可自动修复的项，请手动处理上述 ❌ 项', '自動修正可能な項目がありません。上記の❌項目を手動で対応してください', 'No auto-fixable items, please handle ❌ items above manually')}")
            sys.exit(1)
        sys.exit(0)
