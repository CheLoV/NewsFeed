from __future__ import annotations
from datetime import datetime, timedelta
from typing import Optional
import re


def parse_relative_time(rel: str, now: Optional[datetime] = None) -> Optional[datetime]:
    """
    Examples:
      "5 minutes ago • Visible to anyone..."
      "22h"
      "5d"
    """
    if not rel:
        return None

    now = now or datetime.now()
    s = rel.strip().lower()

    # keep only left part before "•"
    s = s.split("•", 1)[0].strip()

    # "5 minutes ago"
    m = re.match(r"^(\d+)\s*minute[s]?\s*ago$", s)
    if m:
        return now - timedelta(minutes=int(m.group(1)))

    # "2 hours ago"
    m = re.match(r"^(\d+)\s*hour[s]?\s*ago$", s)
    if m:
        return now - timedelta(hours=int(m.group(1)))

    # "3 days ago"
    m = re.match(r"^(\d+)\s*day[s]?\s*ago$", s)
    if m:
        return now - timedelta(days=int(m.group(1)))

    # short forms: 22h / 5d / 2w / 1mo
    m = re.match(r"^(\d+)\s*h$", s)
    if m:
        return now - timedelta(hours=int(m.group(1)))
    m = re.match(r"^(\d+)\s*d$", s)
    if m:
        return now - timedelta(days=int(m.group(1)))
    m = re.match(r"^(\d+)\s*w$", s)
    if m:
        return now - timedelta(weeks=int(m.group(1)))
    m = re.match(r"^(\d+)\s*mo$", s)
    if m:
        return now - timedelta(days=int(m.group(1)) * 30)

    return None
