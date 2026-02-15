from __future__ import annotations

import os
import re
import time
import sqlite3
from typing import Optional, Tuple

import requests

from newsfeed.core.config import load_config
from newsfeed.core.logging import log
from newsfeed.db.connection import db_connect
from newsfeed.db.schema import db_init


TELEGRAM_API = "https://api.telegram.org"


# ---------------------------
# DB helpers
# ---------------------------
def _get_item(con: sqlite3.Connection, item_id: int):
    cur = con.execute(
        """
        SELECT
            id,
            source_key,
            published_at,
            author,
            text,
            links,
            preview,
            url,
            is_expandable,
            full_text_status,
            full_text,
            full_text_error
        FROM content_items
        WHERE id = ?;
        """,
        (item_id,),
    )
    return cur.fetchone()


def _save_feedback(
    con: sqlite3.Connection,
    *,
    content_item_id: int,
    feedback: str,  # 'good'|'bad'
    note: Optional[str],
    chat_id: str,
    tg_user_id: Optional[str],
    tg_username: Optional[str],
    tg_message_id: Optional[str],
    stage: str = "signal",
) -> None:
    con.execute(
        """
        INSERT INTO ai_feedback (content_item_id, stage, feedback, note, chat_id, tg_user_id, tg_username, tg_message_id)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?);
        """,
        (
            content_item_id,
            stage,
            feedback,
            note,
            str(chat_id),
            str(tg_user_id) if tg_user_id is not None else None,
            str(tg_username) if tg_username else None,
            str(tg_message_id) if tg_message_id is not None else None,
        ),
    )
    con.commit()


def _append_note(
    con: sqlite3.Connection,
    *,
    content_item_id: int,
    note_text: str,
    chat_id: str,
    tg_user_id: Optional[str],
    tg_username: Optional[str],
    tg_message_id: Optional[str],
) -> None:
    """
    Store ONE row per content_item_id, append notes separated by '; '.
    Requires UNIQUE index on ai_notes(content_item_id).
    """
    note_text = (note_text or "").strip()
    if not note_text:
        return

    # Try insert; if exists -> update with append
    con.execute(
        """
        INSERT INTO ai_notes (content_item_id, note_text, chat_id, tg_user_id, tg_username, tg_message_id)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(content_item_id)
        DO UPDATE SET
            note_text = CASE
                WHEN ai_notes.note_text IS NULL OR ai_notes.note_text = '' THEN excluded.note_text
                ELSE ai_notes.note_text || '; ' || excluded.note_text
            END,
            chat_id = excluded.chat_id,
            tg_user_id = excluded.tg_user_id,
            tg_username = excluded.tg_username,
            tg_message_id = excluded.tg_message_id;
        """,
        (
            content_item_id,
            note_text,
            str(chat_id),
            str(tg_user_id) if tg_user_id is not None else None,
            str(tg_username) if tg_username else None,
            str(tg_message_id) if tg_message_id is not None else None,
        ),
    )
    con.commit()


# ---------------------------
# Telegram helpers
# ---------------------------
def _tg_api_post(token: str, method: str, payload: dict):
    url = f"{TELEGRAM_API}/bot{token}/{method}"
    r = requests.post(url, json=payload, timeout=30)
    if not r.ok:
        raise RuntimeError(f"Telegram API {method} failed: {r.status_code} {r.text[:500]}")
    return r.json()


def _send_text(token: str, chat_id: int | str, text: str, reply_to: Optional[int] = None) -> None:
    payload = {"chat_id": chat_id, "text": text}
    if reply_to is not None:
        payload["reply_to_message_id"] = reply_to
    _tg_api_post(token, "sendMessage", payload)


def _split_text(msg: str, limit: int = 3800) -> list[str]:
    if len(msg) <= limit:
        return [msg]
    chunks = []
    cur = msg
    while len(cur) > limit:
        cut = cur.rfind("\n\n", 0, limit)
        if cut < 300:
            cut = limit
        chunks.append(cur[:cut].strip())
        cur = cur[cut:].strip()
    if cur:
        chunks.append(cur)
    return chunks


# ---------------------------
# Parse helpers
# ---------------------------
FULL_CMD_RE = re.compile(r"^/full(?:@[\w_]+)?\s+(\d+)\s*$", re.IGNORECASE)

# Reply-based commands:
GOOD_CMD_RE = re.compile(r"^/good(?:@[\w_]+)?(?:\s+(.*))?$", re.IGNORECASE)
BAD_CMD_RE = re.compile(r"^/bad(?:@[\w_]+)?(?:\s+(.*))?$", re.IGNORECASE)
NOTE_CMD_RE = re.compile(r"^/note(?:@[\w_]+)?(?:\s+(.*))?$", re.IGNORECASE)

# Extract ID from bot message text:
# We support:
#   "/full 589"
#   "🧾 Full: /full 589"
#   "Full article (id=589)"
ID_FROM_TEXT_RE_LIST = [
    re.compile(r"/full\s+(\d+)", re.IGNORECASE),
    re.compile(r"\bid\s*=\s*(\d+)\b", re.IGNORECASE),
    re.compile(r"\(id\s*=\s*(\d+)\)", re.IGNORECASE),
]


def _strip_optional_quotes(s: Optional[str]) -> str:
    s = (s or "").strip()
    if not s:
        return ""
    if (len(s) >= 2) and ((s[0] == s[-1] == '"') or (s[0] == s[-1] == "'")):
        return s[1:-1].strip()
    return s


def _extract_item_id_from_replied_message(reply_msg: dict) -> Optional[int]:
    # Telegram can store text in 'text' or 'caption'
    txt = (reply_msg.get("text") or reply_msg.get("caption") or "").strip()
    if not txt:
        return None
    for rx in ID_FROM_TEXT_RE_LIST:
        m = rx.search(txt)
        if m:
            try:
                return int(m.group(1))
            except Exception:
                return None
    return None


def _build_full_header(*, item_id: int, url: str, published_at: str, part: Optional[int] = None) -> str:
    lines = [
        f"📄 Full article (id={item_id})",
        f"🔗 {url}",
        f"Date: {published_at}",
    ]
    if part is not None:
        lines.append(f"Part {part}.")
    return "\n".join(lines)


# ---------------------------
# Main loop
# ---------------------------
def run_tg_listener_forever(poll_sec: int = 2) -> None:
    cfg = load_config()
    con = db_connect(cfg.db_path)
    db_init(con)

    token = os.environ.get("TG_BOT_TOKEN", "").strip()
    if not token:
        raise RuntimeError("Missing env var TG_BOT_TOKEN")

    signal_chat_id = os.environ.get("TG_SIGNAL_CHAT_ID", "").strip()
    if not signal_chat_id:
        log("WARN: TG_SIGNAL_CHAT_ID not set; feedback/notes will be accepted in any chat (not recommended).")

    log(f"DB: {cfg.db_path}")
    log("Telegram listener started (commands: /full <id>, reply: /good [/bad] [/note])")

    offset: Optional[int] = None

    try:
        while True:
            try:
                resp = _tg_api_post(
                    token,
                    "getUpdates",
                    {
                        "timeout": 20,
                        "offset": offset,
                        "allowed_updates": ["message"],
                    },
                )
                updates = resp.get("result") or []
            except Exception as e:
                log(f"[TG] getUpdates error: {e}")
                time.sleep(3)
                continue

            if not updates:
                time.sleep(poll_sec)
                continue

            for upd in updates:
                offset = int(upd.get("update_id", 0)) + 1

                msg = (upd.get("message") or {})
                text = (msg.get("text") or "").strip()
                if not text:
                    continue

                chat_id = str(msg.get("chat", {}).get("id"))
                message_id = msg.get("message_id")

                from_user = msg.get("from") or {}
                tg_user_id = from_user.get("id")
                tg_username = from_user.get("username")

                # ---------------------------
                # /full <id> (works anywhere)
                # ---------------------------
                m_full = FULL_CMD_RE.match(text)
                if m_full:
                    item_id = int(m_full.group(1))
                    row = _get_item(con, item_id)
                    if not row:
                        _send_text(token, chat_id, f"❌ Not found: id={item_id}", reply_to=message_id)
                        continue

                    (
                        _id,
                        _source_key,
                        published_at,
                        _author,
                        _text_snippet,
                        _links,
                        _preview,
                        url,
                        _is_expandable,
                        full_text_status,
                        full_text,
                        full_text_error,
                    ) = row

                    if (full_text_status == "done") and full_text and str(full_text).strip():
                        chunks = _split_text(str(full_text))
                        total = len(chunks)
                        for i, chunk in enumerate(chunks, start=1):
                            header = _build_full_header(
                                item_id=item_id,
                                url=str(url or ""),
                                published_at=str(published_at or ""),
                                part=(i if total > 1 else None),
                            )
                            _send_text(token, chat_id, header + "\n\n" + chunk, reply_to=message_id)
                            time.sleep(0.25)
                        continue

                    st = full_text_status or "none"
                    if st in ("queued", "working"):
                        _send_text(token, chat_id, f"⏳ Not ready yet. Status: {st}", reply_to=message_id)
                    elif st == "error":
                        _send_text(token, chat_id, f"❌ Expansion failed: {full_text_error or ''}"[:900], reply_to=message_id)
                    else:
                        _send_text(token, chat_id, f"ℹ️ Full text not available. ", reply_to=message_id)
                    continue

                # ---------------------------
                # Reply-based feedback/notes (ONLY in signal chat)
                # ---------------------------
                is_signal_chat = (not signal_chat_id) or (chat_id == str(signal_chat_id))

                # Check if this is one of the reply-based commands
                m_good = GOOD_CMD_RE.match(text)
                m_bad = BAD_CMD_RE.match(text)
                m_note = NOTE_CMD_RE.match(text)

                if (m_good or m_bad or m_note):
                    if not is_signal_chat:
                        _send_text(token, chat_id, "⚠️ Use feedback/notes only in the AI Signals chat.", reply_to=message_id)
                        continue

                    reply_msg = msg.get("reply_to_message")
                    if not reply_msg:
                        _send_text(token, chat_id, "⚠️ Reply to a bot post (signal) with /good /bad /note.", reply_to=message_id)
                        continue

                    target_id = _extract_item_id_from_replied_message(reply_msg)
                    if not target_id:
                        _send_text(token, chat_id, "⚠️ Could not detect item id in the replied message.", reply_to=message_id)
                        continue

                    # Verify item exists
                    if not _get_item(con, target_id):
                        _send_text(token, chat_id, f"❌ Not found: id={target_id}", reply_to=message_id)
                        continue

                    # Extract optional note text
                    note_text = ""
                    if m_good:
                        note_text = _strip_optional_quotes(m_good.group(1))
                        _save_feedback(
                            con,
                            content_item_id=target_id,
                            feedback="good",
                            note=(note_text or None),
                            chat_id=chat_id,
                            tg_user_id=str(tg_user_id) if tg_user_id is not None else None,
                            tg_username=str(tg_username) if tg_username else None,
                            tg_message_id=str(message_id) if message_id is not None else None,
                            stage="signal",
                        )
                        _send_text(token, chat_id, f"✅ Saved: GOOD (id={target_id})", reply_to=message_id)
                        continue

                    if m_bad:
                        note_text = _strip_optional_quotes(m_bad.group(1))
                        _save_feedback(
                            con,
                            content_item_id=target_id,
                            feedback="bad",
                            note=(note_text or None),
                            chat_id=chat_id,
                            tg_user_id=str(tg_user_id) if tg_user_id is not None else None,
                            tg_username=str(tg_username) if tg_username else None,
                            tg_message_id=str(message_id) if message_id is not None else None,
                            stage="signal",
                        )
                        _send_text(token, chat_id, f"✅ Saved: BAD (id={target_id})", reply_to=message_id)
                        continue

                    if m_note:
                        note_text = _strip_optional_quotes(m_note.group(1))
                        if not note_text:
                            _send_text(token, chat_id, "⚠️ Usage: reply with /note \"text\"", reply_to=message_id)
                            continue

                        _append_note(
                            con,
                            content_item_id=target_id,
                            note_text=note_text,
                            chat_id=chat_id,
                            tg_user_id=str(tg_user_id) if tg_user_id is not None else None,
                            tg_username=str(tg_username) if tg_username else None,
                            tg_message_id=str(message_id) if message_id is not None else None,
                        )
                        _send_text(token, chat_id, f"📝 Note added (id={target_id})", reply_to=message_id)
                        continue

                # otherwise ignore message
                continue

            time.sleep(0.2)

    finally:
        try:
            con.close()
        except Exception:
            pass
