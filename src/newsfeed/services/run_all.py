from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

from newsfeed.core.logging import log


def _spawn(cmd: list[str], *, cwd: Path) -> subprocess.Popen:
    env = os.environ.copy()
    # ensure src import works if launched without correct environment
    env.setdefault("PYTHONPATH", str(cwd / "src"))
    return subprocess.Popen(cmd, cwd=str(cwd), env=env)


def run_all() -> None:
    root = Path.cwd().resolve()

    py = root / ".venv" / "Scripts" / "python.exe"
    if not py.exists():
        py = Path(sys.executable)

    procs: list[tuple[str, subprocess.Popen]] = []

    def start(name: str, args: list[str]) -> None:
        log(f"Starting {name}: {' '.join(args)}")
        p = _spawn([str(py)] + args, cwd=root)
        procs.append((name, p))

    # --- Core pipeline first ---
    # 1) Expand worker (queues + expands RSS etc.)
    start("expand", ["-m", "newsfeed.cli", "expand"])
    time.sleep(0.8)

    # 2) AI signal classification (writes ai_decisions)
    start("ai_signal", ["-m", "newsfeed.cli", "ai_signal"])
    time.sleep(0.8)

    # 3) AI notifier (forwards relevant decisions to TG_SIGNAL_CHAT_ID)
    start("ai_notify", ["-m", "newsfeed.cli", "ai_notify"])
    time.sleep(0.8)

    # 4) Telegram full-text listener
    start("tglisten", ["-m", "newsfeed.cli", "tglisten"])
    time.sleep(0.8)

    # 5) Outbox for the "regular/raw" feed channel (if you still use it)
    start("outbox", ["-m", "newsfeed.cli", "outbox"])
    time.sleep(0.8)

    # --- Collectors last ---
    start("whatsapp", ["-m", "newsfeed.cli", "ingest"])
    start("linkedin", ["-m", "newsfeed.cli", "linkedin"])
    start("rss", ["-m", "newsfeed.cli", "rss"])

    log("All processes started. Press Ctrl+C to stop.")

    try:
        while True:
            for name, p in procs:
                code = p.poll()
                if code is not None:
                    log(f"Process {name} exited with code {code}")
            time.sleep(2)
    except KeyboardInterrupt:
        log("Stopping all...")
        for _, p in procs:
            try:
                p.terminate()
            except Exception:
                pass


if __name__ == "__main__":
    run_all()
