from __future__ import annotations
import os

from newsfeed.core.config import load_config
from newsfeed.core.logging import log
from newsfeed.db.connection import db_connect
from newsfeed.db.schema import db_init
from newsfeed.db.content_repo import insert_items_return_ids
from newsfeed.db.outbox_repo import enqueue_for_telegram
from newsfeed.sources.linkedin_company.collector import LinkedInCompanyCollector


def run_linkedin_forever() -> None:
    cfg = load_config()
    con = db_connect(cfg.db_path)
    db_init(con)
    log(f"DB: {cfg.db_path}")

    tg_chat_id = os.environ.get("TG_CHAT_ID", "").strip()

    li_sources = [s for s in cfg.sources if s.get("type") == "linkedin_company" and s.get("enabled", True)]
    if not li_sources:
        log("No enabled linkedin_company source found in configs/sources.yaml")
        return

    s = li_sources[0]
    profile_dir = (cfg.root_dir / s.get("profile_dir", "pw_li_profile")).as_posix()

    def _insert_and_enqueue(con, items):
        ids = insert_items_return_ids(con, items)
        if ids and tg_chat_id:
            enqueue_for_telegram(con, ids, tg_chat_id)
        return len(ids)

    collector = LinkedInCompanyCollector(
        source_name=s.get("name", "linkedin_companies_v1"),
        companies=s.get("companies", []) or [],
        profile_dir=profile_dir,
        initial_since=s.get("initial_since", "2026-01-22 10:00:00"),
        poll_interval_sec=int(s.get("poll_interval_sec", 300)),
        headless=bool(s.get("headless", False)),
        db_con=con,
    )

    try:
        collector.run_forever(_insert_and_enqueue)
    finally:
        try:
            con.close()
        except Exception:
            pass
