from __future__ import annotations

import time
import sqlite3
from datetime import datetime
from typing import Optional, Tuple, List

import requests
from bs4 import BeautifulSoup

from newsfeed.core.config import load_config
from newsfeed.core.logging import log
from newsfeed.db.connection import db_connect
from newsfeed.db.schema import db_init


# -----------------------------
# Status model (content_items)
# -----------------------------
# none     -> not scheduled / not expandable
# queued   -> ready to expand
# working  -> claimed by worker
# done     -> full_text available
# error    -> failed (can be re-queued later)


def _utc_now_str() -> str:
    return datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")


def _mark_expandable_defaults(con: sqlite3.Connection) -> None:
    """
    Temporary default rule until per-source config is wired into ingesters:
      - RSS items with a URL are expandable
      - If expandable and not expanded yet -> queue them
    This makes "auto expand after insert" work for RSS immediately.
    """
    # Mark RSS items as expandable
    con.execute(
        """
        UPDATE content_items
        SET is_expandable = 1
        WHERE is_expandable = 0
          AND source_type IN ('rss')
          AND url IS NOT NULL AND url != '';
        """
    )

    # Queue items that should be expanded but aren't yet
    con.execute(
        """
        UPDATE content_items
        SET full_text_status = 'queued',
            full_text_error = NULL,
            full_text_updated_at = COALESCE(full_text_updated_at, datetime('now'))
        WHERE is_expandable = 1
          AND (full_text IS NULL OR full_text = '')
          AND (full_text_status IS NULL OR full_text_status = '' OR full_text_status = 'none');
        """
    )

    con.commit()


def _claim_expand_jobs(con: sqlite3.Connection, limit: int = 10) -> List[Tuple[int, str]]:
    """
    Claims up to `limit` queued jobs by setting status='working' first.
    Returns list of (id, url).

    Best-effort lock: if you run multiple expand workers, this reduces double work.
    """
    # Fetch candidates
    cur = con.execute(
        """
        SELECT id, url
        FROM content_items
        WHERE is_expandable = 1
          AND (full_text IS NULL OR full_text = '')
          AND full_text_status = 'queued'
          AND url IS NOT NULL AND url != ''
        ORDER BY id DESC
        LIMIT ?;
        """,
        (limit,),
    )
    rows = cur.fetchall() or []
    if not rows:
        return []

    ids = [int(r[0]) for r in rows]

    # Claim: set to working
    con.executemany(
        """
        UPDATE content_items
        SET full_text_status='working',
            full_text_error=NULL,
            full_text_updated_at=?
        WHERE id=? AND full_text_status='queued';
        """,
        [( _utc_now_str(), i) for i in ids],
    )
    con.commit()

    # Re-select only those we actually claimed (status is now working)
    cur2 = con.execute(
        f"""
        SELECT id, url
        FROM content_items
        WHERE id IN ({",".join(["?"] * len(ids))})
          AND full_text_status='working'
        """,
        ids,
    )
    claimed = cur2.fetchall() or []
    return [(int(r[0]), str(r[1])) for r in claimed]


def _set_done(con: sqlite3.Connection, item_id: int, title: Optional[str], full_text: str) -> None:
    con.execute(
        """
        UPDATE content_items
        SET
            title = COALESCE(?, title),
            full_text = ?,
            full_text_status = 'done',
            full_text_error = NULL,
            full_text_updated_at = ?
        WHERE id = ?;
        """,
        (title, full_text, _utc_now_str(), item_id),
    )
    con.commit()



def _set_error(con: sqlite3.Connection, item_id: int, err: str) -> None:
    con.execute(
        """
        UPDATE content_items
        SET full_text_status = 'error',
            full_text_error = ?,
            full_text_updated_at = ?
        WHERE id = ?;
        """,
        (err[:1000], _utc_now_str(), item_id),
    )
    con.commit()


def _extract_article(url: str) -> tuple[Optional[str], str]:
    """
    Extract (title, body_text)
    Title may be None if not detected reliably.
    """
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123 Safari/537.36"
        )
    }
    r = requests.get(url, timeout=30, headers=headers)
    r.raise_for_status()

    soup = BeautifulSoup(r.text, "html.parser")

    # Remove junk
    for tag in soup(["script", "style", "noscript", "header", "footer", "nav"]):
        tag.decompose()

    # ---------- TITLE ----------
    title = None

    # Best sources in priority order
    if soup.find("h1"):
        title = soup.find("h1").get_text(strip=True)
    elif soup.title:
        title = soup.title.get_text(strip=True)

    # Clean insane titles
    if title:
        title = title.strip()
        if len(title) < 10 or len(title) > 200:
            title = None

    # ---------- BODY ----------
    root = soup.find("article") or soup.find("main") or soup.body
    if not root:
        raise RuntimeError("No article root found")

    text = root.get_text("\n", strip=True)

    lines = [ln.strip() for ln in text.splitlines()]
    lines = [ln for ln in lines if len(ln) >= 40]

    body = "\n".join(lines[:300]).strip()

    if not body or len(body) < 200:
        raise RuntimeError("Extracted body too short")

    return title, body


def run_expand_worker_forever(poll_sec: int = 10, batch: int = 5) -> None:
    cfg = load_config()
    con = db_connect(cfg.db_path)
    db_init(con)

    log("Expand worker started")

    try:
        while True:
            # Step 1: mark + queue defaults (RSS rule for now)
            _mark_expandable_defaults(con)

            # Step 2: claim queued jobs
            jobs = _claim_expand_jobs(con, limit=batch)
            if not jobs:
                time.sleep(poll_sec)
                continue

            # Step 3: process
            for item_id, url in jobs:
                try:
                    title, body = _extract_article(url)

                    # body already validated inside _extract_article (len >= 200), but keep extra safety
                    if not body or len(body) < 200:
                        _set_error(con, item_id, "full text too short / not extracted")
                        continue

                    _set_done(con, item_id, title, body)
                    log(f"[expand] done id={item_id} title={'yes' if title else 'no'} len={len(body)}")

                except Exception as e:
                    _set_error(con, item_id, str(e))
                    log(f"[expand] error id={item_id}: {e}")

            time.sleep(1)

    finally:
        try:
            con.close()
        except Exception:
            pass
