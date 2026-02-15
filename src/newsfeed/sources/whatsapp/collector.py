from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Dict, List, Optional, Set, Tuple

from playwright.sync_api import sync_playwright

from newsfeed.core.hashing import make_content_hash, make_external_id
from newsfeed.core.models import ContentItem
from newsfeed.core.timeutils import parse_dt, to_iso_seconds
from newsfeed.core.logging import log

from newsfeed.db.state_repo import get_cursor_as_dt, set_cursor_dt
from newsfeed.sources.base import Collector

from .parser import parse_wa_pre_plain_text, extract_mentions
from .playwright_ui import (
    wait_for_wa_ready,
    open_group_by_search_enter,
    scroll_chat_up,
    get_loaded_messages_with_links,
)


class WhatsAppCollector(Collector):
    """
    One collector instance owns the persistent browser session and loops forever.
    """

    def __init__(
        self,
        *,
        source_name: str,
        groups: List[str],
        profile_dir: str,
        initial_since: str,
        poll_interval_sec: int,
        headless: bool,
        db_con,
        debug_samples: bool = False,
        debug_summary_per_group: bool = True,
        project_root=None,
    ) -> None:
        self.source_type = "whatsapp"
        self.source_name = source_name
        self.groups = groups
        self.profile_dir = profile_dir
        self.initial_since_dt = parse_dt(initial_since)
        self.poll_interval_sec = int(poll_interval_sec)
        self.headless = headless
        self.con = db_con
        self.debug_samples = debug_samples
        self.debug_summary_per_group = debug_summary_per_group

        self._pw = None
        self._context = None
        self._page = None

    def _ensure_browser(self) -> None:
        if self._page is not None:
            return

        self._pw = sync_playwright().start()
        chromium = self._pw.chromium

        self._context = chromium.launch_persistent_context(
            user_data_dir=self.profile_dir,
            headless=self.headless,
            args=["--start-maximized"],
            viewport=None,
        )
        self._page = self._context.new_page()
        self._page.set_default_timeout(10_000)
        self._page.set_default_navigation_timeout(30_000)

        log("Opening WhatsApp Web...")
        wait_for_wa_ready(self._page)
        log("WhatsApp UI ready.")

    def close(self) -> None:
        try:
            if self._context:
                self._context.close()
        except Exception:
            pass
        try:
            if self._pw:
                self._pw.stop()
        except Exception:
            pass

    def _debug_samples(self, loaded: List[Dict[str, Any]]) -> None:
        if not self.debug_samples:
            return
        log(f"[DEBUG] Loaded nodes: {len(loaded)}")
        if not loaded:
            return
        samples = loaded if len(loaded) <= 4 else loaded[:2] + loaded[-2:]
        for i, it in enumerate(samples, start=1):
            log(f"[DEBUG] Sample {i} pre: {(it.get('pre') or '').strip()!r}")
            log(f"[DEBUG] Sample {i} text_main: {(it.get('text_main') or '').strip()[:160]!r}")
            pt = (it.get("preview_text") or "").strip()
            if pt:
                log(f"[DEBUG] Sample {i} preview_text: {pt[:200]!r}")
            links = it.get("links") or []
            if links:
                log(f"[DEBUG] Sample {i} links: {links[:3]!r}")

    def _collect_messages_after_since(
        self,
        group_name: str,
        since_dt: datetime,
    ) -> Tuple[List[ContentItem], Optional[datetime]]:
        page = self._page
        assert page is not None

        seen: Set[Tuple[str, str]] = set()
        collected: List[Tuple[datetime, str, str, List[str], str, List[str], str]] = []

        stable_rounds = 0
        last_count = -1

        for _ in range(60):  # safety cap
            loaded = get_loaded_messages_with_links(page)
            self._debug_samples(loaded)

            if len(loaded) == last_count:
                stable_rounds += 1
            else:
                stable_rounds = 0
                last_count = len(loaded)

            oldest_dt_this_round: Optional[datetime] = None

            for item in loaded:
                pre = (item.get("pre") or "").strip()
                text_main = (item.get("text_main") or "").strip()
                links = item.get("links") or []
                preview_text = (item.get("preview_text") or "").strip()
                link_texts_raw = item.get("link_texts_raw") or []

                if not pre:
                    continue

                meta = parse_wa_pre_plain_text(pre)
                if meta is None:
                    continue

                dt, author = meta

                if oldest_dt_this_round is None or dt < oldest_dt_this_round:
                    oldest_dt_this_round = dt

                key = (pre, text_main)
                if key in seen:
                    continue
                seen.add(key)

                raw_payload = {
                    "pre": pre,
                    "text_main": text_main,
                    "links": links,
                    "preview_text": preview_text,
                    "link_texts_raw": link_texts_raw,
                }

                collected.append((dt, author, text_main, links, preview_text, link_texts_raw, json.dumps(raw_payload, ensure_ascii=False)))

            if oldest_dt_this_round is not None and oldest_dt_this_round <= since_dt:
                break

            if stable_rounds >= 4:
                break

            scroll_chat_up(page, steps=12)

        collected.sort(key=lambda x: x[0])  # chronological

        items: List[ContentItem] = []
        newest_dt: Optional[datetime] = None

        source_key = f"wa:{group_name}"

        for dt, author, text_main, links, preview_text, link_texts_raw, raw_json in collected:
            if dt > since_dt:
                newest_dt = dt if newest_dt is None else max(newest_dt, dt)

                mentions = extract_mentions(text_main)
                hrefs_joined = ",".join([h for h in links if h]) if links else ""

                if preview_text:
                    preview = preview_text
                else:
                    preview = " | ".join([t for t in link_texts_raw if t]) if link_texts_raw else ""

                # external_id: stable per WA bubble (best-effort)
                # uses pre + main text, same as your in-memory dedupe key
                ext_id = make_external_id(self.source_type, source_key, f"{dt.isoformat()}|{author}|{text_main}")

                chash = make_content_hash(text_main, hrefs_joined)

                items.append(
                    ContentItem(
                        source_type=self.source_type,
                        source_name=self.source_name,
                        source_key=source_key,
                        external_id=ext_id,
                        published_at=dt,
                        author=author,
                        text=text_main,
                        url=(links[0] if links else None),
                        mentions=mentions,
                        links=hrefs_joined,
                        preview=preview,
                        content_hash=chash,
                        raw_json=raw_json,
                    )
                )

        return items, newest_dt

    def collect(self) -> List[ContentItem]:
        # Not used directly in this v1 runner (we run group-by-group)
        return []

    def run_forever(self, content_insert_fn) -> None:
        """
        Keeps your old behavior: single persistent session + infinite polling loop.
        Writes aggregated items into content_items and cursor into source_state.
        """
        import time

        self._ensure_browser()

        log(f"Polling every {self.poll_interval_sec}s")
        log(f"Initial since (only if no state): {to_iso_seconds(self.initial_since_dt)}")

        try:
            while True:
                cycle_started = datetime.now()
                log("\n=== Cycle start ===")

                for i, group in enumerate(self.groups, start=1):
                    log(f"\n[{i}/{len(self.groups)}] {group}")

                    open_group_by_search_enter(self._page, group)
                    self._page.wait_for_timeout(800)

                    source_key = f"wa:{group}"
                    last_dt = get_cursor_as_dt(self.con, source_key)
                    since_dt = last_dt if last_dt else self.initial_since_dt

                    log(f"Since: {to_iso_seconds(since_dt)}")

                    items, newest_dt = self._collect_messages_after_since(group, since_dt)
                    inserted = content_insert_fn(self.con, items)

                    # Cursor update strategy: same as your current script
                    # - if saw newer msgs -> cursor = newest_dt
                    # - else -> cursor = now (prevents rescanning forever)
                    if newest_dt is not None:
                        set_cursor_dt(self.con, source_key, newest_dt)
                        cursor_str = to_iso_seconds(newest_dt)
                    else:
                        now_dt = datetime.now()
                        set_cursor_dt(self.con, source_key, now_dt)
                        cursor_str = to_iso_seconds(now_dt)

                    if self.debug_summary_per_group:
                        log(f"Saved: found={len(items)}, inserted={inserted}, cursor set={cursor_str}")

                    time.sleep(0.6)

                elapsed = (datetime.now() - cycle_started).total_seconds()
                sleep_for = max(1, int(self.poll_interval_sec - elapsed))
                log(f"\n=== Cycle end === (elapsed {int(elapsed)}s) Sleeping {sleep_for}s\n")
                time.sleep(sleep_for)

        finally:
            self.close()
