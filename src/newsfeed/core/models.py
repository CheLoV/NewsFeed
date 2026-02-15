from dataclasses import dataclass
from datetime import datetime
from typing import Optional, Dict, Any


@dataclass
class ContentItem:
    source_type: str
    source_name: str
    source_key: str            # e.g. "wa:MEA PropTech Collective"
    external_id: str           # stable within the source
    published_at: datetime

    author: Optional[str] = None
    text: Optional[str] = None
    url: Optional[str] = None

    mentions: Optional[str] = None
    links: Optional[str] = None
    preview: Optional[str] = None

    content_hash: Optional[str] = None
    raw_json: Optional[str] = None
    extra: Optional[Dict[str, Any]] = None
