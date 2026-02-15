from __future__ import annotations

import os
import time
import sqlite3
from typing import Optional, Any, Dict, List, Tuple
import json

from newsfeed.core.config import load_config
from newsfeed.core.logging import log
from newsfeed.db.connection import db_connect
from newsfeed.db.schema import db_init

from newsfeed.outputs.telegram_bot import send_html, format_item_html


def _fetch_signal_jobs(con: sqlite3.Connection, limit: int = 20) -> List[Tuple[int, int, str]]:
    """
    Returns list of (ai_decision_id, content_item_id, reason)
    that are relevant and not yet notified.
    """
    cur = con.execute(
        """
        SELECT id, content_item_id, decision_json
        FROM ai_decisions
        WHERE stage = 'signal'
          AND relevant = 1
          AND signal_notified = 0
        ORDER BY id ASC
        LIMIT ?;
        """,
        (limit,),
    )
    rows = cur.fetchall() or []

    out: List[Tuple[int, int, str]] = []
    for decision_id, content_item_id, decision_json in rows:
        reason = ""
        try:
            data = json.loads(decision_json or "{}")
            reason = str(data.get("reason") or "").strip()
        except Exception:
            reason = ""
        out.append((int(decision_id), int(content_item_id), reason))
    return out


def _mark_notified(con: sqlite3.Connection, decision_id: int) -> None:
    con.execute(
        """
        UPDATE ai_decisions
        SET signal_notified = 1,
            signal_notified_at = datetime('now'),
            signal_notify_error = NULL
        WHERE id = ?;
        """,
        (decision_id,),
    )
    con.commit()


def _mark_notify_error(con: sqlite3.Connection, decision_id: int, err: str) -> None:
    con.execute(
        """
        UPDATE ai_decisions
        SET signal_notify_error = ?,
            signal_notified_at = datetime('now')
        WHERE id = ?;
        """,
        (err[:1000], decision_id),
    )
    con.commit()


def _fetch_content_item(con: sqlite3.Connection, content_item_id: int):
    cur = con.execute(
        """
        SELECT id, source_key, published_at, author, text, links, preview, is_expandable, full_text_status
        FROM content_items
        WHERE id = ?;
        """,
        (content_item_id,),
    )
    return cur.fetchone()


def _build_signal_message(
    *,
    item_id: int,
    source_key: str,
    published_at: str,
    author: Optional[str],
    text: Optional[str],
    links: Optional[str],
    preview: Optional[str],
    is_expandable: bool,
    reason: str,
) -> str:
    """
    Sends: header (with id) + reason + normal formatted item (with /full id if expandable).
    The id in header enables reply-based /good /bad /note commands.
    """
    # IMPORTANT: include id in the message text so reply-based feedback can detect it
    header_lines = [f"🧠 <b>AI Signal — Relevant</b> <code>(id={item_id})</code>"]

    if reason:
        header_lines.append(f"📌 <b>Why:</b> {reason}")

    body = format_item_html(
        source_key=source_key,
        published_at=published_at,
        author=author,
        text=text,
        links=links,
        preview=preview,
        item_id=item_id,
        is_expandable=is_expandable,  # will append 🧾 Full: /full <id> if True
    )

    return "\n".join(header_lines) + "\n\n" + body

def run_ai_signal_notifier_forever(poll_sec: int = 3, batch: int = 20) -> None:
    cfg = load_config()
    con = db_connect(cfg.db_path)
    db_init(con)

    token = os.environ.get("TG_BOT_TOKEN", "").strip()
    if not token:
        raise RuntimeError("Missing env var TG_BOT_TOKEN")

    signal_chat_id = os.environ.get("TG_SIGNAL_CHAT_ID", "").strip()
    if not signal_chat_id:
        raise RuntimeError("Missing env var TG_SIGNAL_CHAT_ID")

    log("AI signal notifier started (sends relevant items to TG_SIGNAL_CHAT_ID)")

    try:
        while True:
            jobs = _fetch_signal_jobs(con, limit=batch)
            if not jobs:
                time.sleep(poll_sec)
                continue

            for decision_id, content_item_id, reason in jobs:
                try:
                    row = _fetch_content_item(con, content_item_id)
                    if not row:
                        _mark_notify_error(con, decision_id, "content item not found")
                        continue

                    (
                        item_id,
                        source_key,
                        published_at,
                        author,
                        text,
                        links,
                        preview,
                        is_expandable,
                        _full_text_status,
                    ) = row

                    msg = _build_signal_message(
                        item_id=int(item_id),
                        source_key=str(source_key),
                        published_at=str(published_at),
                        author=author,
                        text=text,
                        links=links,
                        preview=preview,
                        is_expandable=bool(is_expandable),
                        reason=reason,
                    )

                    send_html(token, signal_chat_id, msg, disable_preview=False)
                    _mark_notified(con, decision_id)

                except Exception as e:
                    _mark_notify_error(con, decision_id, str(e))
                    log(f"[ai-notify] error decision_id={decision_id}: {e}")

            time.sleep(0.2)

    finally:
        try:
            con.close()
        except Exception:
            pass
