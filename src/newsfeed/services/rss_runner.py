from __future__ import annotations

import os
from datetime import datetime
import time

from newsfeed.core.config import load_config
from newsfeed.core.logging import log
from newsfeed.db.connection import db_connect
from newsfeed.db.schema import db_init
from newsfeed.db.content_repo import insert_items_return_ids
from newsfeed.db.outbox_repo import enqueue_for_telegram
from newsfeed.sources.rss.collector import RssCollector

def _mark_expandable_for_ids(con, ids: list[int]) -> None:
    """
    For newly inserted items: if they have URL, mark them expandable and queue expansion.
    Does NOT overwrite 'done' or existing full text.
    """
    if not ids:
        return

    placeholders = ",".join(["?"] * len(ids))

    con.execute(
        f"""
        UPDATE content_items
        SET
            is_expandable = 1,
            full_text_status = CASE
                WHEN (full_text IS NULL OR full_text = '')
                 AND (full_text_status IS NULL OR full_text_status = '' OR full_text_status = 'none')
                THEN 'queued'
                ELSE full_text_status
            END,
            full_text_error = NULL,
            full_text_updated_at = COALESCE(full_text_updated_at, datetime('now'))
        WHERE id IN ({placeholders})
          AND url IS NOT NULL AND url != '';
        """,
        ids,
    )
    con.commit()

def run_rss_forever() -> None:
    cfg = load_config()

    con = db_connect(cfg.db_path)
    db_init(con)

    log(f"DB: {cfg.db_path}")

    # Find enabled RSS source
    rss_sources = [s for s in cfg.sources if s.get("type") == "rss" and s.get("enabled", True)]
    if not rss_sources:
        log("No enabled rss source found in configs/sources.yaml")
        return

    # v1 supports first RSS source only (easy to extend later)
    s = rss_sources[0]
    expand_cfg = (s.get("expand") or {})
    expand_enabled = bool(expand_cfg.get("enabled", False))

    feeds = s.get("feeds", []) or []
    if not feeds:
        log("RSS source enabled but no feeds configured (feeds: ...)")
        return

    poll_interval = int(s.get("poll_interval_sec", 3600))
    source_name = s.get("name", "rss_news_v1")

    tg_chat_id = os.environ.get("TG_CHAT_ID", "").strip()
    if not tg_chat_id:
        log("WARN: TG_CHAT_ID is not set, RSS will store content but NOT enqueue telegram outbox.")

    collector = RssCollector(
        source_name=source_name,
        feeds=feeds,
        poll_interval_sec=poll_interval,
    )

    log(f"RSS polling every {poll_interval}s")

    try:
        while True:
            cycle_started = datetime.now()
            log("\n=== RSS cycle start ===")

            items = collector.collect_once()

            inserted_ids = insert_items_return_ids(con, items)

            # ✅ IMPORTANT: mark RSS items expandable BEFORE enqueue (prevents race)
            if expand_enabled and inserted_ids:
                _mark_expandable_for_ids(con, inserted_ids)

            if inserted_ids and tg_chat_id:
                enqueue_for_telegram(con, inserted_ids, tg_chat_id)

            log(f"Saved: found={len(items)}, inserted={len(inserted_ids)}")

            elapsed = (datetime.now() - cycle_started).total_seconds()
            sleep_for = max(5, int(poll_interval - elapsed))
            log(f"\n=== RSS cycle end === (elapsed {int(elapsed)}s) Sleeping {sleep_for}s\n")
            time.sleep(sleep_for)

    finally:
        try:
            con.close()
        except Exception:
            pass
