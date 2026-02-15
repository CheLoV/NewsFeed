from __future__ import annotations

from pathlib import Path
from newsfeed.core.config import load_config
from newsfeed.core.logging import log
from newsfeed.db.connection import db_connect
from newsfeed.db.schema import db_init
from newsfeed.db.content_repo import insert_items_return_ids
from newsfeed.db.outbox_repo import enqueue_for_telegram
from newsfeed.sources.linkedin_company.collector import LinkedInCompanyCollector
import os

from newsfeed.sources.whatsapp.collector import WhatsAppCollector


def run_ingest_forever() -> None:
    cfg = load_config()

    con = db_connect(cfg.db_path)
    db_init(con)

    log(f"DB: {cfg.db_path}")

    # Find enabled WhatsApp source
    wa_sources = [s for s in cfg.sources if s.get("type") == "whatsapp" and s.get("enabled", True)]
    if not wa_sources:
        log("No enabled whatsapp source found in configs/sources.yaml")
        return

    # v1 supports first WA source only (easy to extend later)
    s = wa_sources[0]

    profile_dir = (cfg.root_dir / s.get("profile_dir", "pw_wa_profile")).as_posix()
    groups = s.get("groups", []) or []
    initial_since = s.get("initial_since", "2026-01-22 10:00:00")
    poll_interval = int(s.get("poll_interval_sec", 60))
    headless = bool(s.get("headless", False))

    debug_samples = bool(cfg.debug.get("samples", False))
    debug_summary_per_group = bool(cfg.debug.get("summary_per_group", True))
    tg_chat_id = os.environ.get("TG_CHAT_ID", "").strip()
    if not tg_chat_id:
        log("WARN: TG_CHAT_ID is not set, ingestion will store content but NOT enqueue telegram outbox.")


    collector = WhatsAppCollector(
        source_name=s.get("name", "wa_groups_v1"),
        groups=groups,
        profile_dir=profile_dir,
        initial_since=initial_since,
        poll_interval_sec=poll_interval,
        headless=headless,
        db_con=con,
        debug_samples=debug_samples,
        debug_summary_per_group=debug_summary_per_group,
        project_root=cfg.root_dir,
    )

    try:
        def _insert_and_enqueue(con, items):
            inserted_ids = insert_items_return_ids(con, items)
            if inserted_ids and tg_chat_id:
                enqueue_for_telegram(con, inserted_ids, tg_chat_id)
            return len(inserted_ids)

        collector.run_forever(_insert_and_enqueue)

    finally:
        try:
            con.close()
        except Exception:
            pass
