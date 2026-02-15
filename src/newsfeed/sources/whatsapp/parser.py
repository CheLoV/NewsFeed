import re
from datetime import datetime
from typing import Optional, Tuple


def parse_wa_pre_plain_text(pre: str) -> Optional[Tuple[datetime, str]]:
    """
    pre examples:
      "[15:14, 24.01.2026] +971 54 324 2676:"
      "[18:29, 20.01.2026] Karim Helal:"
    Returns (dt, author).
    """
    if not pre:
        return None

    pre = pre.replace("\u200e", "").replace("\u200f", "").strip()

    m = re.search(r"\[(.*?)\]", pre)
    if not m:
        return None

    inside = m.group(1).strip()
    parts = [p.strip() for p in inside.split(",")]
    if len(parts) < 2:
        return None

    time_part = parts[0].strip()
    date_part = re.sub(r"\s+", "", parts[1].strip()).replace("\u200e", "").replace("\u200f", "")

    author = ""
    try:
        after = pre.split("]", 1)[1].strip()
        if after.endswith(":"):
            after = after[:-1]
        author = after.strip()
    except Exception:
        author = ""

    candidates = [
        ("%H:%M", "%d.%m.%Y"),
        ("%H:%M", "%d.%m.%y"),
        ("%H:%M", "%d/%m/%Y"),
        ("%H:%M", "%d/%m/%y"),
        ("%I:%M %p", "%d.%m.%Y"),
        ("%I:%M %p", "%d/%m/%Y"),
        ("%I:%M%p", "%d.%m.%Y"),
        ("%I:%M%p", "%d/%m/%Y"),
    ]

    for tf, df in candidates:
        try:
            t = datetime.strptime(time_part, tf).time()
            d = datetime.strptime(date_part, df).date()
            return (datetime.combine(d, t), author)
        except ValueError:
            continue

    return None


def extract_mentions(text: str) -> str:
    if not text:
        return ""
    found = re.findall(r"@[\w.\-]+", text)
    seen = set()
    ordered = []
    for m in found:
        if m not in seen:
            seen.add(m)
            ordered.append(m)
    return ",".join(ordered)
