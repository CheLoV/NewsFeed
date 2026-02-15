from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class SourceMeta:
    source_key: str
    source_type: str
    source_name: str
    prompt_profile: str
    intent: str
    priority: int


def get_source_meta(
    con: sqlite3.Connection,
    *,
    source_key: str,
    fallback_source_type: Optional[str] = None,
    fallback_source_name: str = "",
) -> SourceMeta:
    """
    Read-only lookup for AI routing context.

    - If source_key exists in DB -> return it.
    - Otherwise return defaults derived from fallback_source_type (if provided),
      or generic defaults.

    This function must NEVER throw for missing sources; it always returns something.
    """
    cur = con.execute(
        """
        SELECT source_key, source_type, source_name, prompt_profile, intent, priority
        FROM sources
        WHERE source_key = ?;
        """,
        (source_key,),
    )
    row = cur.fetchone()

    if row:
        return SourceMeta(
            source_key=str(row[0]),
            source_type=str(row[1] or fallback_source_type or ""),
            source_name=str(row[2] or fallback_source_name or ""),
            prompt_profile=str(row[3] or "generic_v1"),
            intent=str(row[4] or ""),
            priority=int(row[5] if row[5] is not None else 5),
        )

    # ----- Defaults if not in DB -----
    st = (fallback_source_type or "").strip().lower()

    # Keep defaults very conservative for now
    if st == "rss":
        profile = "news_v1"
        intent = "General construction/robotics news stream."
        priority = 5
    elif st in ("linkedin", "linkedin_company"):
        profile = "thought_leader_v1"
        intent = "LinkedIn stream for industry updates and thought leadership."
        priority = 6
    elif st == "whatsapp":
        profile = "mena_watch_v1"
        intent = "WhatsApp group stream for community signals."
        priority = 4
    else:
        profile = "generic_v1"
        intent = "Generic source (no specific intent configured)."
        priority = 7

    return SourceMeta(
        source_key=source_key,
        source_type=fallback_source_type or "",
        source_name=fallback_source_name or "",
        prompt_profile=profile,
        intent=intent,
        priority=priority,
    )
