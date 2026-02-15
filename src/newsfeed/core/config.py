from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml


@dataclass
class AppConfig:
    root_dir: Path
    db_path: Path
    sources: List[Dict[str, Any]]
    debug: Dict[str, Any]


def find_project_root() -> Path:
    # Assume: running from project root, or any subdir.
    # We'll walk up until we see "configs/sources.yaml"
    cur = Path.cwd().resolve()
    for _ in range(8):
        if (cur / "configs" / "sources.yaml").exists():
            return cur
        cur = cur.parent
    # fallback: cwd
    return Path.cwd().resolve()


def load_config() -> AppConfig:
    root = find_project_root()
    cfg_path = root / "configs" / "sources.yaml"
    data = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))

    app = data.get("app", {})
    db_path = root / app.get("db_path", "data/app.db")

    sources = data.get("sources", []) or []
    debug = data.get("debug", {}) or {}

    return AppConfig(
        root_dir=root,
        db_path=db_path,
        sources=sources,
        debug=debug,
    )
