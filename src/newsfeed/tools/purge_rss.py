from __future__ import annotations

import sqlite3

from newsfeed.core.config import load_config
from newsfeed.core.logging import log
from newsfeed.db.connection import db_connect


def purge_rss(con: sqlite3.Connection) -> None:
    """
    Deletes all DB entities produced by RSS sources:
      - outbox rows linked to RSS content_items
      - RSS content_items rows
      - RSS source_state rows (cursor)
    """
    con.execute("PRAGMA foreign_keys = ON;")

    # Count before
    cnt_items = con.execute(
        "SELECT COUNT(*) FROM content_items WHERE source_type = 'rss'"
    ).fetchone()[0]

    cnt_outbox = con.execute(
        """
        SELECT COUNT(*)
        FROM outbox o
        JOIN content_items c ON c.id = o.content_item_id
        WHERE c.source_type = 'rss'
        """
    ).fetchone()[0]

    cnt_state = con.execute(
        "SELECT COUNT(*) FROM source_state WHERE source_key LIKE 'rss:%'"
    ).fetchone()[0]

    log(f"[PURGE RSS] Will delete: content_items={cnt_items}, outbox={cnt_outbox}, source_state={cnt_state}")

    # Do deletes in a transaction
    con.execute("BEGIN;")
    try:
        # 1) outbox rows linked to RSS items
        con.execute(
            """
            DELETE FROM outbox
            WHERE content_item_id IN (
                SELECT id FROM content_items WHERE source_type = 'rss'
            )
            """
        )

        # 2) rss items
        con.execute("DELETE FROM content_items WHERE source_type = 'rss'")

        # 3) rss cursors
        con.execute("DELETE FROM source_state WHERE source_key LIKE 'rss:%'")

        con.execute("COMMIT;")
    except Exception:
        con.execute("ROLLBACK;")
        raise

    # Count after
    cnt_items_after = con.execute(
        "SELECT COUNT(*) FROM content_items WHERE source_type = 'rss'"
    ).fetchone()[0]
    cnt_outbox_after = con.execute(
        """
        SELECT COUNT(*)
        FROM outbox o
        JOIN content_items c ON c.id = o.content_item_id
        WHERE c.source_type = 'rss'
        """
    ).fetchone()[0]
    cnt_state_after = con.execute(
        "SELECT COUNT(*) FROM source_state WHERE source_key LIKE 'rss:%'"
    ).fetchone()[0]

    log(f"[PURGE RSS] Done. Remaining: content_items={cnt_items_after}, outbox={cnt_outbox_after}, source_state={cnt_state_after}")


def main() -> int:
    cfg = load_config()
    con = db_connect(cfg.db_path)
    try:
        log(f"[PURGE RSS] DB: {cfg.db_path}")
        purge_rss(con)
        return 0
    finally:
        try:
            con.close()
        except Exception:
            pass


if __name__ == "__main__":
    raise SystemExit(main())
