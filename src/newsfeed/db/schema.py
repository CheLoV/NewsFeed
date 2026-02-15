from __future__ import annotations

import sqlite3
from typing import Set


# ============================================================
# Helpers: safe migrations (do NOT delete data)
# ============================================================

def _table_columns(con: sqlite3.Connection, table: str) -> Set[str]:
    try:
        cur = con.execute(f"PRAGMA table_info({table});")
        return {row[1] for row in cur.fetchall()}  # row[1] = column name
    except Exception:
        return set()


def _add_column_if_missing(con: sqlite3.Connection, table: str, col: str, ddl: str) -> None:
    """
    Safe migration helper: add a column if it does not exist.
    ddl example: "TEXT NOT NULL DEFAULT 'none'"
    """
    cols = _table_columns(con, table)
    if col not in cols:
        con.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl};")


# ============================================================
# Main schema
# ============================================================

def db_init(con: sqlite3.Connection) -> None:
    # Aggregated storage for ALL sources
    con.execute(
        """
        CREATE TABLE IF NOT EXISTS content_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,

            source_type TEXT NOT NULL,     -- "whatsapp", "telegram", "rss", ...
            source_name TEXT NOT NULL,     -- config "name" (e.g. wa_groups_v1)
            source_key  TEXT NOT NULL,     -- granular source (e.g. wa:MEA PropTech Collective)
            external_id TEXT NOT NULL,     -- stable item id within source_key

            published_at TEXT NOT NULL,    -- ISO string
            author TEXT,
            text TEXT,
            url TEXT,

            mentions TEXT,
            links TEXT,
            preview TEXT,

            content_hash TEXT,             -- cross-source dedupe fingerprint (best-effort)
            raw_json TEXT,

            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        );
        """
    )

    # ------------------------------------------------------------
    # AI feedback loop (human-in-the-loop)
    # ------------------------------------------------------------
    con.execute(
        """
        CREATE TABLE IF NOT EXISTS ai_feedback (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            content_item_id INTEGER NOT NULL,
            stage TEXT NOT NULL DEFAULT 'signal',          -- 'signal' for now
            feedback TEXT NOT NULL,                        -- 'good' or 'bad'
            note TEXT,                                     -- optional user note
            chat_id TEXT,                                  -- where feedback came from
            tg_user_id TEXT,
            tg_username TEXT,
            tg_message_id TEXT,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY(content_item_id) REFERENCES content_items(id)
        );
        """
    )
    con.execute("CREATE INDEX IF NOT EXISTS ix_ai_feedback_item ON ai_feedback(content_item_id, stage);")

    # ------------------------------------------------------------
    # Notes / ideas capture
    # ------------------------------------------------------------
    con.execute(
        """
        CREATE TABLE IF NOT EXISTS ai_notes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            content_item_id INTEGER NOT NULL,
            note_text TEXT NOT NULL,
            chat_id TEXT,
            tg_user_id TEXT,
            tg_username TEXT,
            tg_message_id TEXT,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY(content_item_id) REFERENCES content_items(id)
        );
        """
    )
    con.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_ai_notes_item ON ai_notes(content_item_id);")

    # Source metadata (why each source exists + prompt routing)
    con.execute(
        """
        CREATE TABLE IF NOT EXISTS sources (
            source_key TEXT PRIMARY KEY,                  -- e.g. "rss:ConstructionDive" or "li:Company:ABC"
            source_type TEXT,                             -- optional: "rss", "linkedin", "whatsapp"
            source_name TEXT,                             -- optional: config group name
            prompt_profile TEXT NOT NULL DEFAULT 'generic_v1',
            intent TEXT,                                  -- why we track this source
            priority INTEGER NOT NULL DEFAULT 5,           -- 1=highest, 10=lowest
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            updated_at TEXT NOT NULL DEFAULT (datetime('now'))
        );
        """
    )

    # AI decisions / annotations (append-only audit log)
    con.execute(
        """
        CREATE TABLE IF NOT EXISTS ai_decisions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,

            content_item_id INTEGER NOT NULL,

            stage TEXT NOT NULL,               -- "signal" | "reasoning"
            model_name TEXT NOT NULL,
            prompt_version TEXT NOT NULL,
            prompt_profile TEXT NOT NULL DEFAULT 'generic_v1',

            decision_json TEXT NOT NULL,       -- raw model output (strict JSON)

            relevant INTEGER,                  -- 0/1 for stage="signal"
            confidence REAL,

            primary_category TEXT,
            impact_level TEXT,
            value_type TEXT,

            created_at TEXT NOT NULL DEFAULT (datetime('now')),

            FOREIGN KEY(content_item_id) REFERENCES content_items(id)
        );
        """
    )

    con.execute(
        "CREATE INDEX IF NOT EXISTS ix_ai_decisions_item_stage ON ai_decisions(content_item_id, stage, created_at);"
    )
    con.execute(
        "CREATE INDEX IF NOT EXISTS ix_ai_decisions_stage_created ON ai_decisions(stage, created_at);"
    )


    # Unique within a specific source stream
    con.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS ux_content_source
        ON content_items(source_type, source_key, external_id);
        """
    )

    # ✅ Prevent duplicates by content_hash inside same stream (your request)
    con.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS ux_content_hash_stream
        ON content_items(source_type, source_key, content_hash)
        WHERE content_hash IS NOT NULL AND content_hash != '';
        """
    )

    # For dedupe/search efficiency
    con.execute("CREATE INDEX IF NOT EXISTS ix_content_published_at ON content_items(published_at);")
    con.execute("CREATE INDEX IF NOT EXISTS ix_content_hash ON content_items(content_hash);")

    # State per source stream (cursor can be datetime or message-id-like)
    con.execute(
        """
        CREATE TABLE IF NOT EXISTS source_state (
            source_key TEXT PRIMARY KEY,
            cursor TEXT NOT NULL,
            updated_at TEXT NOT NULL DEFAULT (datetime('now'))
        );
        """
    )

    # Outbox queue for dispatching content to external channels (Telegram now, more later)
    con.execute(
        """
        CREATE TABLE IF NOT EXISTS outbox (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            content_item_id INTEGER NOT NULL,
            channel TEXT NOT NULL,                 -- e.g. "telegram"
            destination TEXT NOT NULL,             -- e.g. chat_id
            status TEXT NOT NULL DEFAULT 'pending',-- pending/sent/failed
            attempts INTEGER NOT NULL DEFAULT 0,
            last_error TEXT,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            sent_at TEXT,
            FOREIGN KEY(content_item_id) REFERENCES content_items(id)
        );
        """
    )
    con.execute("CREATE INDEX IF NOT EXISTS ix_outbox_status_created ON outbox(status, created_at);")

    # ============================================================
    # ✅ SAFE MIGRATIONS for "expand/full-text" pipeline
    # ============================================================

    # --- Outbox full-text workflow status (keep as you already have) ---
    _add_column_if_missing(con, "outbox", "full_text_status", "TEXT NOT NULL DEFAULT 'none'")
    _add_column_if_missing(con, "outbox", "full_text_attempts", "INTEGER NOT NULL DEFAULT 0")
    _add_column_if_missing(con, "outbox", "full_text_error", "TEXT")
    _add_column_if_missing(con, "outbox", "full_text_updated_at", "TEXT")

    # --- Content-level expansion storage (what tg_listener currently expects) ---
    _add_column_if_missing(con, "content_items", "is_expandable", "INTEGER NOT NULL DEFAULT 0")

    _add_column_if_missing(con, "content_items", "full_text", "TEXT")
    _add_column_if_missing(con, "content_items", "full_text_source_url", "TEXT")

    # ✅ This is the missing column causing your crash:
    _add_column_if_missing(con, "content_items", "full_text_status", "TEXT NOT NULL DEFAULT 'none'")
    _add_column_if_missing(con, "content_items", "full_text_error", "TEXT")
    _add_column_if_missing(con, "content_items", "full_text_updated_at", "TEXT")
    _add_column_if_missing(con, "content_items", "title", "TEXT")

    _add_column_if_missing(con, "ai_decisions", "signal_notified", "INTEGER NOT NULL DEFAULT 0")
    _add_column_if_missing(con, "ai_decisions", "signal_notified_at", "TEXT")
    _add_column_if_missing(con, "ai_decisions", "signal_notify_error", "TEXT")

    con.commit()


# Backwards-compat alias (optional)
init_db = db_init
