from __future__ import annotations

import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html import unescape
from typing import Optional


_TAG_RE = re.compile(r"<[^>]+>")


def strip_html(html: str) -> str:
    if not html:
        return ""
    text = unescape(html)
    text = _TAG_RE.sub(" ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def parse_rfc822_dt(s: str) -> datetime:
    """
    RSS pubDate is usually RFC822 like:
      "Fri, 23 Jan 2026 16:40:26 -0500"
    """
    if not s:
        return datetime.now(timezone.utc).replace(tzinfo=None)

    try:
        dt = parsedate_to_datetime(s)
        # convert to naive local-agnostic UTC-ish naive
        if dt.tzinfo:
            dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
        return dt
    except Exception:
        return datetime.now(timezone.utc).replace(tzinfo=None)


def pick_external_id(guid: str, link: str, title: str, published_at: datetime) -> str:
    """
    Canonical stable id:
      guid > link > fallback
    """
    guid = (guid or "").strip()
    link = (link or "").strip()
    if guid:
        return guid
    if link:
        return link
    # last resort (should almost never happen)
    return f"{published_at.isoformat()}|{title.strip()}"
