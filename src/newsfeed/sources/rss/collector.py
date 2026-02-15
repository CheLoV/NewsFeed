from __future__ import annotations

import json
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from newsfeed.core.hashing import make_content_hash, make_external_id
from newsfeed.core.models import ContentItem
from newsfeed.core.logging import log
from newsfeed.sources.base import Collector

from .parser import strip_html, parse_rfc822_dt, pick_external_id


@dataclass
class RssFeed:
    name: str
    url: str


def _fetch_xml(url: str, timeout_sec: int = 20) -> str:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "NewsFeedBot/1.0 (+rss)",
            "Accept": "application/rss+xml, application/xml;q=0.9, */*;q=0.8",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
        data = resp.read()
    # RSS feeds are usually UTF-8; if not, ElementTree can still handle bytes, but we’ll decode safely
    return data.decode("utf-8", errors="replace")


def _text(node: Optional[ET.Element]) -> str:
    if node is None or node.text is None:
        return ""
    return node.text.strip()


def _find_child(item: ET.Element, tag_local: str) -> Optional[ET.Element]:
    """
    Finds first child by local tag name, ignoring namespaces.
    """
    for ch in list(item):
        if ch.tag.split("}")[-1] == tag_local:
            return ch
    return None


class RssCollector(Collector):
    def __init__(
        self,
        *,
        source_name: str,
        feeds: List[Dict[str, str]],
        initial_since: str = "2000-01-01 00:00:00",
        poll_interval_sec: int = 3600,
    ) -> None:
        self.source_type = "rss"
        self.source_name = source_name
        self.feeds = [RssFeed(name=f["name"], url=f["url"]) for f in feeds]
        self.poll_interval_sec = int(poll_interval_sec)
        self.initial_since = initial_since  # not used for filtering (RSS has no since query)

    def collect_once(self) -> List[ContentItem]:
        items: List[ContentItem] = []

        for feed in self.feeds:
            source_key = f"rss:{feed.name}"
            log(f"[RSS] Fetching: {feed.name} ({feed.url})")

            try:
                xml_str = _fetch_xml(feed.url)
                root = ET.fromstring(xml_str)
            except Exception as e:
                log(f"[RSS] Failed to fetch/parse feed {feed.name}: {e}")
                continue

            # RSS: <channel><item>...
            channel = None
            if root.tag.split("}")[-1] == "rss":
                channel = root.find("channel")
            else:
                # some feeds may use Atom etc; keeping minimal for now
                channel = root.find("channel")

            if channel is None:
                log(f"[RSS] No channel found for {feed.name}")
                continue

            for it in channel.findall("item"):
                title = _text(_find_child(it, "title"))
                link = _text(_find_child(it, "link"))
                guid = _text(_find_child(it, "guid"))
                pub = _text(_find_child(it, "pubDate"))
                creator = _text(_find_child(it, "creator"))  # dc:creator local name is "creator"
                desc = _text(_find_child(it, "description"))

                published_at = parse_rfc822_dt(pub)
                text_clean = strip_html(desc)

                # Compose final text (title + short body)
                # Keep it simple & consistent.
                full_text = title.strip()
                if text_clean:
                    full_text = f"{full_text}\n\n{text_clean}".strip()

                # Stable id
                ext_raw = pick_external_id(guid, link, title, published_at)
                ext_id = make_external_id(self.source_type, source_key, ext_raw)

                # Hash for best-effort cross-dedupe
                content_hash = make_content_hash(full_text, link)

                raw_json = json.dumps(
                    {
                        "feed": {"name": feed.name, "url": feed.url},
                        "title": title,
                        "link": link,
                        "guid": guid,
                        "pubDate": pub,
                        "creator": creator,
                        "description": desc,
                    },
                    ensure_ascii=False,
                )

                items.append(
                    ContentItem(
                        source_type=self.source_type,
                        source_name=self.source_name,
                        source_key=source_key,
                        external_id=ext_id,
                        published_at=published_at,
                        author=creator or feed.name,
                        text=full_text,
                        url=link or guid or feed.url,
                        mentions=None,
                        links=link or "",
                        preview=None,
                        content_hash=content_hash,
                        raw_json=raw_json,
                    )
                )

        return items

    def collect(self) -> List[ContentItem]:
        # not used by your architecture; you run with a runner loop
        return []
