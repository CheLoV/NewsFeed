from __future__ import annotations

import sqlite3
from typing import List, Optional, Tuple


def enqueue_for_telegram(con: sqlite3.Connection, content_item_ids: List[int], chat_id: str) -> int:
    if not content_item_ids:
        return 0
    cur = con.cursor()
    n = 0
    for cid in content_item_ids:
        cur.execute(
            """
            INSERT INTO outbox(content_item_id, channel, destination, status)
            VALUES(?, 'telegram', ?, 'pending')
            """,
            (cid, chat_id),
        )
        if cur.rowcount == 1:
            n += 1
    con.commit()
    return n


def claim_pending(con: sqlite3.Connection, limit: int = 20) -> List[Tuple[int, int, str]]:
    """
    Returns list of (outbox_id, content_item_id, destination_chat_id)
    Marks them as 'sending' to avoid double-send (best-effort).
    """
    cur = con.execute(
        """
        SELECT id, content_item_id, destination
        FROM outbox
        WHERE status = 'pending'
        ORDER BY id ASC
        LIMIT ?
        """,
        (limit,),
    )
    rows = cur.fetchall() or []
    ids = [r[0] for r in rows]
    if ids:
        con.executemany("UPDATE outbox SET status='sending' WHERE id=?", [(i,) for i in ids])
        con.commit()
    return [(r[0], r[1], r[2]) for r in rows]


def mark_sent(con: sqlite3.Connection, outbox_id: int) -> None:
    con.execute(
        "UPDATE outbox SET status='sent', sent_at=datetime('now') WHERE id=?",
        (outbox_id,),
    )
    con.commit()


def mark_failed(con: sqlite3.Connection, outbox_id: int, error: str) -> None:
    con.execute(
        """
        UPDATE outbox
        SET status='failed', attempts=attempts+1, last_error=?
        WHERE id=?
        """,
        (error[:1000], outbox_id),
    )
    con.commit()


def retry_failed(con: sqlite3.Connection, max_attempts: int = 10) -> int:
    """
    Move failed back to pending if attempts < max_attempts
    """
    cur = con.execute(
        """
        UPDATE outbox
        SET status='pending'
        WHERE status='failed' AND attempts < ?
        """,
        (max_attempts,),
    )
    con.commit()
    return cur.rowcount
