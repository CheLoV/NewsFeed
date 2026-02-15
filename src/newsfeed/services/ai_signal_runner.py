from __future__ import annotations

import json
import os
import time
import sqlite3
from typing import Optional, List, Dict, Any

from newsfeed.core.config import load_config
from newsfeed.core.logging import log
from newsfeed.db.connection import db_connect
from newsfeed.db.schema import db_init
from newsfeed.db.sources_repo import get_source_meta
from newsfeed.llm.openai_client import call_signal_json, OpenAIError


PROMPT_VERSION = "signal_v1"


def _table_has_column(con: sqlite3.Connection, table: str, col: str) -> bool:
    try:
        cur = con.execute(f"PRAGMA table_info({table});")
        cols = {row[1] for row in cur.fetchall()}
        return col in cols
    except Exception:
        return False


def _links_to_list(links: str) -> List[str]:
    if not links:
        return []
    parts = [p.strip() for p in links.split(",") if p.strip()]
    if len(parts) <= 1 and "\n" in links:
        parts = [p.strip() for p in links.splitlines() if p.strip()]
    return parts[:10]


def _fetch_candidate_items(con: sqlite3.Connection, limit: int = 25) -> List[Dict[str, Any]]:
    """
    Fetch latest content items that do NOT yet have a signal decision.
    """
    has_title = _table_has_column(con, "content_items", "title")

    if has_title:
        sql = """
        SELECT
            ci.id,
            ci.source_type,
            ci.source_name,
            ci.source_key,
            ci.published_at,
            ci.author,
            COALESCE(ci.title, '') AS title,
            COALESCE(ci.text, '')  AS text,
            COALESCE(ci.preview, '') AS preview,
            COALESCE(ci.links, '') AS links,
            COALESCE(ci.is_expandable, 0) AS is_expandable,
            COALESCE(ci.full_text_status, 'none') AS full_text_status
        FROM content_items ci
        LEFT JOIN (
            SELECT content_item_id, MAX(id) AS last_id
            FROM ai_decisions
            WHERE stage = 'signal'
            GROUP BY content_item_id
        ) d ON d.content_item_id = ci.id
        WHERE d.last_id IS NULL
        ORDER BY ci.id DESC
        LIMIT ?;
        """
    else:
        sql = """
        SELECT
            ci.id,
            ci.source_type,
            ci.source_name,
            ci.source_key,
            ci.published_at,
            ci.author,
            '' AS title,
            COALESCE(ci.text, '')  AS text,
            COALESCE(ci.preview, '') AS preview,
            COALESCE(ci.links, '') AS links,
            COALESCE(ci.is_expandable, 0) AS is_expandable,
            COALESCE(ci.full_text_status, 'none') AS full_text_status
        FROM content_items ci
        LEFT JOIN (
            SELECT content_item_id, MAX(id) AS last_id
            FROM ai_decisions
            WHERE stage = 'signal'
            GROUP BY content_item_id
        ) d ON d.content_item_id = ci.id
        WHERE d.last_id IS NULL
        ORDER BY ci.id DESC
        LIMIT ?;
        """

    cur = con.execute(sql, (limit,))
    rows = cur.fetchall() or []

    items: List[Dict[str, Any]] = []
    for r in rows:
        items.append(
            {
                "id": int(r[0]),
                "source_type": str(r[1] or ""),
                "source_name": str(r[2] or ""),
                "source_key": str(r[3] or ""),
                "published_at": str(r[4] or ""),
                "author": (str(r[5]) if r[5] is not None else None),
                "title": str(r[6] or ""),
                "text": str(r[7] or ""),
                "preview": str(r[8] or ""),
                "links": str(r[9] or ""),
                "is_expandable": int(r[10] or 0),
                "full_text_status": str(r[11] or "none"),
            }
        )

    return items


def _build_analysis_packet(con: sqlite3.Connection, item: Dict[str, Any]) -> Dict[str, Any]:
    meta = get_source_meta(
        con,
        source_key=item["source_key"],
        fallback_source_type=item["source_type"],
        fallback_source_name=item["source_name"],
    )

    packet = {
        "source": {
            "type": meta.source_type or item["source_type"],
            "key": meta.source_key,
            "name": meta.source_name or item["source_name"],
            "intent": meta.intent,
            "priority": meta.priority,
            "prompt_profile": meta.prompt_profile,
        },
        "content": {
            "published_at": item["published_at"],
            "author": item["author"],
            "title": item["title"] or None,
            "text": item["text"] or None,
            "preview": item["preview"] or None,
            "links": _links_to_list(item["links"]),
        },
        "flags": {
            "is_expandable": bool(item["is_expandable"]),
            "full_text_status": item["full_text_status"] or "none",
        },
    }
    return packet


def _make_signal_prompt(packet: Dict[str, Any]) -> str:
    return ("You are a signal filter for a construction robotics company (Buildroid) "
"operating primarily in UAE and Saudi Arabia, but tracking global construction trends.\n\n"

"Task: decide whether this feed item is valuable enough to notify the user now.\n\n"

"Return a binary decision AND a short explanation.\n\n"

"Decision rule:\n"
"- relevant=true if the item contains important, high-signal, or actionable information "
"related to construction execution, construction robotics, automation, AI in construction, "
"construction materials, or major construction industry trends.\n"
"- relevant=false if it is routine, promotional, office/property management related, "
"or not connected to how buildings are actually designed or built.\n\n"

"WHAT IS CONSIDERED RELEVANT (TRUE):\n"
"1) Construction industry trends (labor shortages, productivity, costs, execution risks).\n"
"2) Construction robotics, automation, AI, or advanced machinery.\n"
"3) Construction technologies, materials, or methods.\n"
"4) Case studies, pilots, deployments, or failures in construction or robotics.\n"
"5) Construction-related events, conferences, demo days, or meetups (any location).\n"
"6) Major company news: acquisitions, partnerships, funding, or strategic shifts "
"in construction, construction tech, robotics, or AI.\n"
"7) Important updates from executives, founders, investors, or opinion leaders "
"in construction, robotics, or AI.\n"
"8) ANY construction-related news from MENA (UAE, KSA, GCC).\n"
"9) Construction legal or regulatory trends ONLY if they affect labor, costs, execution, "
"risk, or adoption of automation.\n\n"

"WHAT IS NOT RELEVANT (FALSE):\n"
"- Office management, facility management, or corporate wellness topics.\n"
"- Property management unrelated to construction execution.\n"
"- HR, employee wellbeing, or workplace lifestyle topics.\n"
"- Generic AI news with no construction connection.\n"
"- Marketing content with no real industry signal.\n\n"

"Priority rules (important):\n"
"1) MENA-related construction items are relevant more often, even if moderate.\n"
"2) Global items must represent clear industry trends, major events, or significant moves.\n\n"

"How to read the item JSON:\n"
"- source.intent: why this source exists in the feed; use it as context.\n"
"- source.priority: lower number means higher importance (context only, not a rule).\n"
"- content.title: article or post title (may be missing).\n"
"- content.text: main snippet or body (may be short or link-wrapped).\n"
"- content.preview: secondary snippet; may contain key information.\n"
"- content.links: list of URLs.\n"
"- flags.is_expandable / flags.full_text_status: do NOT assume missing full text means low value.\n\n"

"IMPORTANT GUIDELINES:\n"
"- If unsure, lean toward relevant rather than discarding a possible signal.\n"
"- Focus on the underlying industry signal, not tone or promotion.\n\n"

"Return ONLY valid JSON in this exact schema:\n"
'{"relevant": true|false, "reason": "1-2 short sentences explaining the decisive signal"}\n\n'

"Reason rules:\n"
"- Keep it short (max ~220 chars).\n"
"- Explain WHY the item matters or does not matter.\n"
"- Mention the decisive signal (event, trend, acquisition, labor issue, robotics, etc.).\n\n"

"Item JSON:\n"
f"{json.dumps(packet, ensure_ascii=False)}"

    )


def _insert_ai_decision(
    con: sqlite3.Connection,
    *,
    content_item_id: int,
    prompt_profile: str,
    model_name: str,
    decision_json: str,
    relevant: int,
) -> None:
    con.execute(
        """
        INSERT INTO ai_decisions
            (content_item_id, stage, model_name, prompt_version, prompt_profile, decision_json, relevant)
        VALUES
            (?, 'signal', ?, ?, ?, ?, ?);
        """,
        (content_item_id, model_name, PROMPT_VERSION, prompt_profile, decision_json, relevant),
    )
    con.commit()


def run_ai_signal_worker_forever(poll_sec: int = 10, batch: int = 20) -> None:
    cfg = load_config()
    con = db_connect(cfg.db_path)
    db_init(con)

    api_key = os.environ.get("OPENAI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("Missing env var OPENAI_API_KEY")

    model_name = os.environ.get("OPENAI_MODEL", "gpt-4o-mini").strip()

    log("AI signal worker started (A7: OpenAI binary classification + writes)")

    try:
        while True:
            items = _fetch_candidate_items(con, limit=batch)
            if not items:
                time.sleep(poll_sec)
                continue

            log(f"[ai-signal] candidates={len(items)} (latest id={items[0]['id']})")

            for item in items:
                item_id = item["id"]
                packet = _build_analysis_packet(con, item)
                prompt_profile = packet["source"]["prompt_profile"] or "generic_v1"

                prompt = _make_signal_prompt(packet)

                try:
                    out = call_signal_json(api_key=api_key, prompt=prompt, model=model_name)
                    relevant = 1 if bool(out.get("relevant")) else 0

                    decision_raw = json.dumps(out, ensure_ascii=False)
                    _insert_ai_decision(
                        con,
                        content_item_id=item_id,
                        prompt_profile=prompt_profile,
                        model_name=model_name,
                        decision_json=decision_raw,
                        relevant=relevant,
                    )

                    log(f"[ai-signal] id={item_id} relevant={relevant} profile={prompt_profile}")

                except OpenAIError as e:
                    # Write a negative decision with error context? (NO for A7 — keep simple)
                    log(f"[ai-signal] id={item_id} OpenAIError: {e}")
                    # Don't insert anything -> it will retry later
                    time.sleep(2)

                except Exception as e:
                    log(f"[ai-signal] id={item_id} error: {e}")
                    time.sleep(2)

            time.sleep(0.5)

    finally:
        try:
            con.close()
        except Exception:
            pass
