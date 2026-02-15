from __future__ import annotations

from newsfeed.core.config import load_config
from newsfeed.db.connection import db_connect
from newsfeed.db.schema import db_init


def main() -> None:
    cfg = load_config()
    con = db_connect(cfg.db_path)
    db_init(con)

    cur = con.execute("SELECT COUNT(*) FROM ai_decisions;")
    before = cur.fetchone()[0]

    con.execute("DELETE FROM ai_decisions;")
    con.execute("DELETE FROM sqlite_sequence WHERE name='ai_decisions';")
    con.commit()

    cur = con.execute("SELECT COUNT(*) FROM ai_decisions;")
    after = cur.fetchone()[0]

    print(f"ai_decisions reset: before={before}, after={after}")

    con.close()


if __name__ == "__main__":
    main()
