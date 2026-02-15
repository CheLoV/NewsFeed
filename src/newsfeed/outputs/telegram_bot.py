from __future__ import annotations

import html
import time
from typing import Optional, List

import requests

TELEGRAM_API = "https://api.telegram.org"


def _escape(s: Optional[str]) -> str:
    return html.escape(s or "", quote=False)


def _compact_time(iso_like: str) -> str:
    # expects "YYYY-MM-DD HH:MM:SS" or ISO-ish; keep it readable
    return (iso_like or "").replace("T", " ")[:19]


def format_item_html(
    *,
    source_key: str,
    published_at: str,
    author: Optional[str],
    text: Optional[str],
    links: Optional[str],
    preview: Optional[str],
    # --- NEW (optional): enable "/full <id>" behavior ---
    item_id: Optional[int] = None,
    is_expandable: bool = False,
) -> str:
    """
    Safe Telegram HTML formatting. Avoid unsupported tags.

    If is_expandable=True and item_id is provided, we append:
        🧾 Full: /full <id>
    so you can request the full article later in the group.
    """
    parts: List[str] = []

    parts.append(f"🛰 <b>{_escape(source_key)}</b>")
    parts.append(f"🕒 <code>{_escape(_compact_time(published_at))}</code>")

    if author:
        parts.append(f"👤 <b>{_escape(author)}</b>")

    # Title/snippet
    if text:
        parts.append(f"\n{_escape(text)}")

    # preview (often the “news card” snippet)
    if preview:
        parts.append(f"\n<i>{_escape(preview)}</i>")

    # links (comma-separated)
    first_url: Optional[str] = None
    if links:
        link_list = [l.strip() for l in links.split(",") if l.strip()]
        if link_list:
            first_url = link_list[0]
            shown = link_list[:5]
            parts.append(
                "\n🔗 " + " | ".join(
                    f"<a href=\"{html.escape(u, quote=True)}\">link</a>" for u in shown
                )
            )

    # If expandable: add a "command" that your tg listener will handle
    if is_expandable and item_id is not None:
        parts.append(f"\n🧾 Full: <code>/full {item_id}</code>")

    return "\n".join(parts).strip()


def _split_telegram_html(msg: str, limit: int = 3800) -> List[str]:
    """
    Telegram hard limit is 4096 chars. We keep a buffer.
    Split on paragraph boundaries when possible.
    """
    if len(msg) <= limit:
        return [msg]

    chunks: List[str] = []
    cur = msg
    while len(cur) > limit:
        cut = cur.rfind("\n\n", 0, limit)
        if cut < 500:
            cut = limit
        chunks.append(cur[:cut].strip())
        cur = cur[cut:].strip()
    if cur:
        chunks.append(cur)
    return chunks


def send_html(token: str, chat_id: str, html_text: str, disable_preview: bool = False) -> None:
    url = f"{TELEGRAM_API}/bot{token}/sendMessage"

    # Base throttle between successful requests (helps avoid 429s)
    base_sleep_sec = 0.6

    # Safety caps
    max_retries_per_chunk = 6
    max_retry_after_sec = 120  # do not sleep forever on insane values

    for chunk in _split_telegram_html(html_text):
        attempts = 0
        while True:
            r = requests.post(
                url,
                timeout=30,
                json={
                    "chat_id": chat_id,
                    "text": chunk,
                    "parse_mode": "HTML",
                    "disable_web_page_preview": disable_preview,
                },
            )

            if r.ok:
                # Successful send
                time.sleep(base_sleep_sec)
                break

            # --- Handle Telegram rate limit (429) ---
            if r.status_code == 429:
                attempts += 1
                if attempts > max_retries_per_chunk:
                    raise RuntimeError(f"Telegram send failed after retries: {r.status_code} {r.text[:500]}")

                try:
                    data = r.json()
                    retry_after = int(data.get("parameters", {}).get("retry_after", 1))
                except Exception:
                    retry_after = 3

                # Add small buffer so we don’t hit the limit again immediately
                sleep_for = min(max_retry_after_sec, retry_after + 1)
                time.sleep(sleep_for)
                continue

            if r.status_code in (500, 502, 503, 504):
                attempts += 1
                if attempts > max_retries_per_chunk:
                    raise RuntimeError(...)
                time.sleep(2 + attempts * 2)
                continue

            # --- Other errors: fail fast ---
            raise RuntimeError(f"Telegram send failed: {r.status_code} {r.text[:500]}")

