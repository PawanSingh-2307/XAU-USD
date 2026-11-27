"""Run pytest in a disposable project copy with an inert MT5 module."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


def main():
    project = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory(prefix="xau-tests-") as scratch:
        root = Path(scratch)
        for directory in ("src", "tests", "tools", "config", "dashboard"):
            shutil.copytree(project / directory, root / directory, ignore=shutil.ignore_patterns(
                "__pycache__", "node_modules", "dist", "*.bak*", ".env*", "*.db*", "*.log"))
        (root / "data").mkdir()
        # Do not copy operator datasets, reports, history or state.
        for filename in ("run_all.py", "README.md", "requirements.txt", "requirements-windows.lock", ".env.example"):
            shutil.copy(project / filename, root / filename)
        dist = root / "dashboard/frontend/dist"
        (dist / ".vite").mkdir(parents=True)
        for name in ("app.js", "app.css"):
            (dist / name).write_text("/* inert test fixture */")
        (dist / "index.html").write_text('<link href="app.css"><script src="app.js"></script>')
        (dist / ".vite/manifest.json").write_text('{"index.html":{"file":"app.js","css":["app.css"],"isEntry":true}}')
        env = dict({k:v for k,v in os.environ.items() if k.upper() in {"PATH","SYSTEMROOT","WINDIR","TEMP","TMP","LANG","LC_ALL","COMSPEC","PATHEXT","LD_LIBRARY_PATH"}}, HOME=str(root), USERPROFILE=str(root), ProgramData=str(root / "state"), PYTHONPATH=os.pathsep.join(map(str, (root / "tests/offline", root))),
                   RISK_PERCENT="1.0", MIN_RISK_REWARD="2.0", TRADING_MODE="DEMO", DEMO_TRADING_ENABLED="true", DEMO_MT5_LOGIN="12345", DEMO_MT5_PASSWORD="offline",
                   DEMO_MT5_SERVER="TEST", DEMO_MT5_PATH="nonexistent", LIVE_TRADING_ENABLED="false",
                   TELEGRAM_BOT_TOKEN="", TELEGRAM_CHAT_ID="", DASHBOARD_SECRET_KEY="offline-test")
        return subprocess.call([sys.executable, "-m", "pytest", *sys.argv[1:]], cwd=root, env=env)


if __name__ == "__main__":
    sys.exit(main())
