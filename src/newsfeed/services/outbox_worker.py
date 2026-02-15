from __future__ import annotations

import os
import time
import sqlite3

from newsfeed.core.config import load_config
from newsfeed.core.logging import log
from newsfeed.db.connection import db_connect
from newsfeed.db.schema import db_init
from newsfeed.db.outbox_repo import claim_pending, mark_sent, mark_failed, retry_failed

from newsfeed.outputs.telegram_bot import send_html, format_item_html


def _fetch_content_item(con: sqlite3.Connection, content_item_id: int):
    cur = con.execute(
        """
        SELECT id, source_key, published_at, author, text, links, preview, is_expandable, full_text_status
        FROM content_items
        WHERE id = ?
        """,
        (content_item_id,),
    )
    return cur.fetchone()



def run_outbox_worker_forever(poll_sec: int = 3) -> None:
    cfg = load_config()
    con = db_connect(cfg.db_path)
    db_init(con)

    token = os.environ.get("TG_BOT_TOKEN", "").strip()
    if not token:
        raise RuntimeError("Missing env var TG_BOT_TOKEN")

    # destination chat comes from outbox rows, but we’ll also require default for enqueue step
    log("Outbox worker started (telegram)")

    try:
        while True:
            retry_failed(con, max_attempts=10)

            jobs = claim_pending(con, limit=25)
            if not jobs:
                time.sleep(poll_sec)
                continue

            for outbox_id, content_item_id, chat_id in jobs:
                try:
                    row = _fetch_content_item(con, content_item_id)
                    if not row:
                        mark_failed(con, outbox_id, "content item not found")
                        continue

                    item_id, source_key, published_at, author, text, links, preview, is_expandable, full_text_status = row

                    msg = format_item_html(
                        source_key=source_key,
                        published_at=published_at,
                        author=author,
                        text=text,
                        links=links,
                        preview=preview,
                        item_id=item_id,
                        is_expandable=bool(is_expandable),
                    )

                    send_html(token, chat_id, msg, disable_preview=False)
                    mark_sent(con, outbox_id)
                except Exception as e:
                    mark_failed(con, outbox_id, str(e))

    finally:
        try:
            con.close()
        except Exception:
            pass
