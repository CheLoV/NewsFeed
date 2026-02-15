from __future__ import annotations

import sqlite3
from typing import List, Tuple
from newsfeed.core.models import ContentItem
from newsfeed.core.timeutils import to_iso_seconds


def insert_items_return_ids(con: sqlite3.Connection, items: List[ContentItem]) -> List[int]:
    """
    Inserts items (ignore duplicates) and returns DB ids for rows that were actually inserted.
    """
    if not items:
        return []

    inserted_ids: List[int] = []
    cur = con.cursor()

    for it in items:
        try:
            cur.execute(
                """
                INSERT OR IGNORE INTO content_items(
                    source_type, source_name, source_key, external_id,
                    published_at, author, text, url,
                    mentions, links, preview,
                    content_hash, raw_json
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    it.source_type,
                    it.source_name,
                    it.source_key,
                    it.external_id,
                    to_iso_seconds(it.published_at),
                    it.author,
                    it.text,
                    it.url,
                    it.mentions,
                    it.links,
                    it.preview,
                    it.content_hash,
                    it.raw_json,
                ),
            )
            if cur.rowcount == 1:
                inserted_ids.append(cur.lastrowid)
        except Exception:
            continue

    con.commit()
    return inserted_ids
