from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple, Set

from playwright.sync_api import sync_playwright

from newsfeed.core.hashing import make_content_hash, make_external_id
from newsfeed.core.models import ContentItem
from newsfeed.core.timeutils import parse_dt, to_iso_seconds
from newsfeed.core.logging import log
from newsfeed.db.state_repo import get_cursor_as_dt, set_cursor_dt
from newsfeed.sources.base import Collector

from .parser import parse_relative_time
from .playwright_ui import wait_for_li_ready, goto_company_posts, scroll_feed


# ---------------------------
# Debug probe (optional)
# ---------------------------
def _probe_li_dom_js() -> str:
    return r"""
    () => {
      const pick = (sel) => Array.from(document.querySelectorAll(sel)).slice(0, 5);
      return {
        url: location.href,
        counts: {
          time: document.querySelectorAll("time").length,
          time_with_datetime: document.querySelectorAll("time[datetime]").length,
          data_urn: document.querySelectorAll("div[data-urn]").length,
          feed_shared_update_v2: document.querySelectorAll("div.feed-shared-update-v2").length,
          occludable_update: document.querySelectorAll("div.occludable-update").length,
          articles: document.querySelectorAll("article").length,
        },
        samples: {
          urnSamples: pick("div[data-urn]").map(n => ({
            urn: n.getAttribute("data-urn") || "",
            outer: (n.outerHTML || "").slice(0, 200)
          })),
          updateV2_outer: pick("div.feed-shared-update-v2").map(n => (n.outerHTML || "").slice(0, 200)),
          occludable_outer: pick("div.occludable-update").map(n => (n.outerHTML || "").slice(0, 200)),
        }
      };
    }
    """


# ---------------------------
# Extractor
# ---------------------------
def _extract_posts_js() -> str:
    """
    Extracts posts from LinkedIn company posts page.

    Key rule for dedupe reliability:
      - We only treat items that have a stable activity id:
          urn:li:activity:<digits>

    If a card has no activity urn (usually ads / promos / noise), we skip it later.
    """
    return r"""
    () => {
      const norm = (s) => (s || "").replace(/\u00A0/g, " ").replace(/\s+/g, " ").trim();

      const cards = Array.from(document.querySelectorAll("div.occludable-update, div.feed-shared-update-v2"));
      const out = [];

      for (const card of cards) {
        let urn = (card.getAttribute("data-urn") || "").trim();

        // Permalink: first link containing /feed/update/urn:li:activity:
        let post_url = "";
        const permalink = Array.from(card.querySelectorAll("a[href]"))
          .map(x => x.getAttribute("href") || "")
          .find(h => h.includes("/feed/update/urn:li:activity:"));

        if (permalink) post_url = permalink.trim();
        if (post_url && post_url.startsWith("/")) post_url = "https://www.linkedin.com" + post_url;

        // Derive urn from permalink if needed
        if (!urn && post_url) {
          const m = post_url.match(/urn:li:activity:\d+/);
          if (m) urn = m[0];
        }

        // Relative time string (e.g. "5 minutes ago • Visible to anyone...")
        let rel = "";
        const relCandidates = [
          "span.update-components-actor__sub-description span.visually-hidden",
          "span.update-components-actor__sub-description",
          "span.feed-shared-actor__sub-description span.visually-hidden",
          "span.feed-shared-actor__sub-description",
        ];
        for (const sel of relCandidates) {
          const n = card.querySelector(sel);
          if (n) { rel = norm(n.innerText); if (rel) break; }
        }

        // Main text/commentary
        let text = "";
        const textCandidates = [
          "div.feed-shared-update-v2__commentary",
          "span.break-words",
          "span[dir='ltr']",
        ];
        for (const sel of textCandidates) {
          const n = card.querySelector(sel);
          if (n) { text = norm(n.innerText); if (text) break; }
        }

        // Links
        const links = Array.from(card.querySelectorAll("a[href]"))
          .map(a => (a.getAttribute("href") || "").trim())
          .filter(h => h && !h.startsWith("javascript:"))
          .map(h => h.startsWith("/") ? ("https://www.linkedin.com" + h) : h);

        out.push({ urn, rel, post_url, text, links });
      }

      return out;
    }
    """


class LinkedInCompanyCollector(Collector):
    def __init__(
        self,
        *,
        source_name: str,
        companies: List[Dict[str, str]],
        profile_dir: str,
        initial_since: str,
        poll_interval_sec: int,
        headless: bool,
        db_con,
        debug_probe: bool = True,
        debug_screenshot: bool = True,
    ) -> None:
        self.source_type = "linkedin_company"
        self.source_name = source_name
        self.companies = companies
        self.profile_dir = profile_dir
        self.initial_since_dt = parse_dt(initial_since)
        self.poll_interval_sec = int(poll_interval_sec)
        self.headless = headless
        self.con = db_con

        self.debug_probe = debug_probe
        self.debug_screenshot = debug_screenshot

        self._pw = None
        self._context = None
        self._page = None

    def _ensure_browser(self) -> None:
        if self._page is not None:
            return

        self._pw = sync_playwright().start()
        self._context = self._pw.chromium.launch_persistent_context(
            user_data_dir=self.profile_dir,
            headless=self.headless,
            args=["--start-maximized"],
            viewport=None,
        )

        self._page = self._context.new_page()
        self._page.set_default_timeout(12_000)
        self._page.set_default_navigation_timeout(45_000)

        log("Opening LinkedIn...")
        wait_for_li_ready(self._page)
        log("LinkedIn UI ready.")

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

    def _collect_company_since(
        self,
        company_name: str,
        company_url: str,
        since_dt: datetime,
    ) -> Tuple[List[ContentItem], Optional[datetime]]:
        """
        IMPORTANT: LinkedIn company posts page often has no absolute timestamps (<time>).
        So we DO NOT stop by time. We stop by "no new URNs loaded" stability.

        Stopping rules:
          - If we get 0 new URNs for N rounds => stop
          - If unique URNs collected reaches MAX_UNIQUE => stop
          - Always has a hard cap on rounds
        """
        page = self._page
        assert page is not None

        goto_company_posts(page, company_url)

        if self.debug_probe:
            try:
                probe = page.evaluate(_probe_li_dom_js())
                log(f"[LI PROBE] url={probe.get('url')}")
                log(f"[LI PROBE] counts={probe.get('counts')}")
            except Exception as e:
                log(f"[LI PROBE] failed: {e}")

        if self.debug_screenshot:
            try:
                page.screenshot(path="li_debug.png", full_page=True)
                log("[LI PROBE] saved screenshot li_debug.png (project root)")
            except Exception as e:
                log(f"[LI PROBE] screenshot failed: {e}")

        now_dt = datetime.now()

        # ✅ stopping knobs (safe defaults)
        MAX_ROUNDS = 12              # max extract+scroll rounds
        SCROLL_STEPS_PER_ROUND = 3   # uses scroll_feed(..., steps=3)
        STABLE_ROUNDS_TO_STOP = 3    # stop after 3 rounds with 0 new urns
        MAX_UNIQUE = 40              # don’t scroll forever; company pages rarely need >40 per hour

        # Collect by URN to avoid duplicates
        collected_by_urn: Dict[str, Dict[str, Any]] = {}
        stable_rounds = 0
        stop_reason = "max_rounds"

        for round_i in range(1, MAX_ROUNDS + 1):
            posts = page.evaluate(_extract_posts_js()) or []

            new_this_round = 0
            for p in posts:
                urn = (p.get("urn") or "").strip()
                text = (p.get("text") or "").strip()
                rel = (p.get("rel") or "").strip()

                # Only treat real posts with URN + text
                if not urn or not text:
                    continue

                if urn in collected_by_urn:
                    continue

                dt = parse_relative_time(rel, now=now_dt) or now_dt
                p["_dt"] = dt.isoformat()
                collected_by_urn[urn] = p
                new_this_round += 1

            if new_this_round == 0:
                stable_rounds += 1
            else:
                stable_rounds = 0

            # Stop if stable
            if stable_rounds >= STABLE_ROUNDS_TO_STOP:
                stop_reason = f"stable_no_new_urns_{STABLE_ROUNDS_TO_STOP}"
                break

            # Stop if enough unique collected
            if len(collected_by_urn) >= MAX_UNIQUE:
                stop_reason = f"max_unique_{MAX_UNIQUE}"
                break

            # Scroll to load more
            scroll_feed(page, steps=SCROLL_STEPS_PER_ROUND)

        # Build ContentItems
        source_key = f"li:{company_name}"

        items: List[ContentItem] = []
        newest_dt: Optional[datetime] = None

        for urn, p in collected_by_urn.items():
            post_url = (p.get("post_url") or "").strip()
            text = (p.get("text") or "").strip()
            rel = (p.get("rel") or "").strip()
            links_list = p.get("links") or []

            dt_str = (p.get("_dt") or "").strip()
            try:
                dt = datetime.fromisoformat(dt_str) if dt_str else datetime.now()
            except Exception:
                dt = datetime.now()

            ext_id = make_external_id(self.source_type, source_key, urn)

            links_joined = ",".join([x for x in links_list if x]) if links_list else ""
            chash = make_content_hash(text, links_joined)

            raw_json = json.dumps(
                {
                    "urn": urn,
                    "rel": rel,
                    "post_url": post_url,
                    "text": text,
                    "links": links_list,
                    "stop_reason": stop_reason,
                },
                ensure_ascii=False,
            )

            items.append(
                ContentItem(
                    source_type=self.source_type,
                    source_name=self.source_name,
                    source_key=source_key,
                    external_id=ext_id,
                    published_at=dt,
                    author=company_name,
                    text=text,
                    url=(post_url if post_url else company_url),
                    links=links_joined,
                    preview=None,
                    content_hash=chash,
                    raw_json=raw_json,
                )
            )
            newest_dt = dt if newest_dt is None else max(newest_dt, dt)

        # Better log inside collector (so you see why it stopped)
        log(
            f"[LI SCROLL] rounds={min(MAX_ROUNDS, round_i)} "
            f"unique={len(collected_by_urn)} stop={stop_reason}"
        )

        return items, newest_dt

    def collect(self) -> List[ContentItem]:
        return []

    def run_forever(self, content_insert_fn) -> None:
        import time

        self._ensure_browser()
        log(f"LinkedIn polling every {self.poll_interval_sec}s")
        log(f"Initial since (only if no state): {to_iso_seconds(self.initial_since_dt)}")

        try:
            while True:
                cycle_started = datetime.now()
                log("\n=== LinkedIn cycle start ===")

                for i, c in enumerate(self.companies, start=1):
                    name = c.get("name") or "Company"
                    url = c.get("url") or ""
                    log(f"\n[{i}/{len(self.companies)}] {name}")

                    source_key = f"li:{name}"
                    last_dt = get_cursor_as_dt(self.con, source_key)
                    since_dt = last_dt if last_dt else self.initial_since_dt
                    log(f"Since: {to_iso_seconds(since_dt)}")

                    items, newest_dt = self._collect_company_since(name, url, since_dt)
                    inserted = content_insert_fn(self.con, items)

                    if newest_dt is not None:
                        set_cursor_dt(self.con, source_key, newest_dt)
                        cursor_str = to_iso_seconds(newest_dt)
                    else:
                        cursor_str = to_iso_seconds(since_dt)

                    log(f"Saved: found={len(items)}, inserted={inserted}, cursor set={cursor_str}")
                    time.sleep(0.6)

                elapsed = (datetime.now() - cycle_started).total_seconds()
                sleep_for = max(5, int(self.poll_interval_sec - elapsed))
                log(f"\n=== LinkedIn cycle end === (elapsed {int(elapsed)}s) Sleeping {sleep_for}s\n")
                time.sleep(sleep_for)

        finally:
            self.close()
