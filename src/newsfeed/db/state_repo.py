from __future__ import annotations

import sqlite3
from datetime import datetime
from typing import Optional

from newsfeed.core.timeutils import to_iso_seconds


def get_cursor(con: sqlite3.Connection, source_key: str) -> Optional[str]:
    cur = con.execute("SELECT cursor FROM source_state WHERE source_key = ?", (source_key,))
    row = cur.fetchone()
    return row[0] if row else None


def set_cursor(con: sqlite3.Connection, source_key: str, cursor: str) -> None:
    con.execute(
        """
        INSERT INTO source_state(source_key, cursor)
        VALUES(?, ?)
        ON CONFLICT(source_key) DO UPDATE SET cursor = excluded.cursor, updated_at = datetime('now')
        """,
        (source_key, cursor),
    )
    con.commit()


def get_cursor_as_dt(con: sqlite3.Connection, source_key: str) -> Optional[datetime]:
    c = get_cursor(con, source_key)
    if not c:
        return None
    try:
        return datetime.fromisoformat(c)
    except Exception:
        return None


def set_cursor_dt(con: sqlite3.Connection, source_key: str, dt: datetime) -> None:
    set_cursor(con, source_key, to_iso_seconds(dt))
