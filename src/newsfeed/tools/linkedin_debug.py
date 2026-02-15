import json
from pathlib import Path
from playwright.sync_api import sync_playwright, TimeoutError as PWTimeoutError

PROFILE_DIR = Path("pw_li_profile").resolve()
COMPANY_URL = "https://www.linkedin.com/company/builtworlds/posts/"


def js_extract():
    return r"""
    () => {
      const norm = (s) => (s || "").replace(/\u00A0/g, " ").replace(/\s+/g, " ").trim();
      const cards = Array.from(document.querySelectorAll("div.occludable-update, div.feed-shared-update-v2"));
      const out = [];

      for (const card of cards) {
        const urn = (card.getAttribute("data-urn") || "").trim();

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

        let post_url = "";
        const linkCandidates = [
          "a[href*='/feed/update/urn:li:activity']",
          "a[href*='/posts/']",
        ];
        for (const sel of linkCandidates) {
          const a = card.querySelector(sel);
          if (a) { post_url = (a.getAttribute("href") || "").trim(); if (post_url) break; }
        }
        if (post_url && post_url.startsWith("/")) post_url = "https://www.linkedin.com" + post_url;

        const links = Array.from(card.querySelectorAll("a[href]"))
          .map(a => (a.getAttribute("href") || "").trim())
          .filter(h => h && !h.startsWith("javascript:"))
          .map(h => h.startsWith("/") ? ("https://www.linkedin.com" + h) : h);

        out.push({ urn, rel, post_url, text, links_count: links.length, links: links.slice(0, 10) });
      }

      return {
        url: location.href,
        cards: out,
        counts: {
          cards_total: cards.length,
          with_urn: out.filter(x => x.urn).length,
          with_text: out.filter(x => x.text).length,
          with_rel: out.filter(x => x.rel).length,
          with_post_url: out.filter(x => x.post_url).length,
          time_tags: document.querySelectorAll("time").length,
          time_with_datetime: document.querySelectorAll("time[datetime]").length,
        }
      };
    }
    """


def main():
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            user_data_dir=str(PROFILE_DIR),
            headless=False,
            args=["--start-maximized"],
            viewport=None,
        )
        page = ctx.new_page()
        page.set_default_timeout(15_000)
        page.set_default_navigation_timeout(60_000)

        print("[DBG] opening LinkedIn company posts:", COMPANY_URL, flush=True)
        page.goto(COMPANY_URL, wait_until="domcontentloaded")

        print("[DBG] If you are not logged in: login now in the opened browser.", flush=True)
        print("[DBG] After login is complete, come back here and press Enter.", flush=True)

        # Wait for a “logged-in” signal OR let user confirm manually.
        # Logged-in signals: global search input exists or top nav exists.
        try:
            page.wait_for_selector("input[placeholder*='Search']", timeout=120_000)
            print("[DBG] Logged-in UI detected.", flush=True)
        except PWTimeoutError:
            print("[DBG] Timed out waiting for auto login detection — you can still press Enter after login.", flush=True)

        input()  # <-- YOU control when script continues

        # ensure we're on the company posts page after login
        page.goto(COMPANY_URL, wait_until="domcontentloaded")
        page.wait_for_timeout(1500)

        for _ in range(4):
            page.mouse.wheel(0, 1600)
            page.wait_for_timeout(600)

        data = page.evaluate(js_extract())
        print("[DBG] counts:", data.get("counts"), flush=True)

        cards = data.get("cards") or []
        print("[DBG] extracted cards:", len(cards), flush=True)

        for i, c in enumerate(cards[:3], start=1):
            c2 = dict(c)
            if c2.get("text") and len(c2["text"]) > 400:
                c2["text"] = c2["text"][:400] + "…"
            print(f"\n[DBG CARD #{i}] {json.dumps(c2, ensure_ascii=False, indent=2)}", flush=True)

        page.screenshot(path="li_debug.png", full_page=True)
        print("[DBG] saved screenshot li_debug.png", flush=True)

        print("[DBG] Done. Press Enter to close the browser.", flush=True)
        input()

        ctx.close()


if __name__ == "__main__":
    main()
