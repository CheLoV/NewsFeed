from __future__ import annotations

import sqlite3
from newsfeed.core.config import load_config
from newsfeed.db.connection import db_connect
from newsfeed.db.schema import db_init


def reset_signal_notifications() -> None:
    cfg = load_config()
    con = db_connect(cfg.db_path)
    db_init(con)

    cur = con.execute(
        """
        UPDATE ai_decisions
        SET
            signal_notified = 0,
            signal_notified_at = NULL,
            signal_notify_error = NULL
        WHERE stage = 'signal';
        """
    )
    con.commit()

    print(f"✅ Reset signal notifications for {cur.rowcount} rows")

    con.close()


if __name__ == "__main__":
    reset_signal_notifications()
