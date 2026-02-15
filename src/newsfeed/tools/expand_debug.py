from __future__ import annotations

import argparse
import os
import re
from pathlib import Path
from typing import Optional, Tuple

import requests
from bs4 import BeautifulSoup

from newsfeed.core.config import load_config
from newsfeed.core.logging import log

# Playwright is optional for this tool (only used in --mode pw)
try:
    from playwright.sync_api import sync_playwright
except Exception:
    sync_playwright = None


# -------------------------
# Extraction (shared)
# -------------------------
def extract_main_text(html: str) -> str:
    soup = BeautifulSoup(html, "lxml")

    # remove junk
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()

    root = soup.find("article") or soup.find("main") or soup.body or soup
    text = root.get_text("\n", strip=True)

    # normalize
    lines = [ln.strip() for ln in text.splitlines()]
    lines = [ln for ln in lines if ln]
    return "\n".join(lines)


def extract_title(html: str) -> str:
    soup = BeautifulSoup(html, "lxml")
    # best-effort title
    og = soup.find("meta", attrs={"property": "og:title"})
    if og and og.get("content"):
        return og["content"].strip()
    if soup.title and soup.title.string:
        return soup.title.string.strip()
    h1 = soup.find("h1")
    if h1:
        return h1.get_text(" ", strip=True)
    return ""


# -------------------------
# HTTP mode
# -------------------------
def fetch_http(url: str) -> Tuple[str, str]:
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0 Safari/537.36"
        )
    }
    r = requests.get(url, headers=headers, timeout=25, allow_redirects=True)
    r.raise_for_status()
    return r.text, r.url


# -------------------------
# Playwright mode
# -------------------------
def fetch_playwright(
    url: str,
    *,
    profile_dir: str,
    headless: bool,
    click_leave_linkedin: bool,
    wait_ms: int,
) -> Tuple[str, str, Optional[Path]]:
    if sync_playwright is None:
        raise RuntimeError("Playwright not available. Install it and run 'playwright install'.")

    screenshot_path: Optional[Path] = None

    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            user_data_dir=profile_dir,
            headless=headless,
            args=["--start-maximized"],
            viewport=None,
        )
        page = ctx.new_page()
        page.set_default_timeout(20_000)
        page.set_default_navigation_timeout(60_000)

        log(f"[PW] goto: {url}")
        page.goto(url, wait_until="domcontentloaded")

        # Optional: handle "Leaving LinkedIn" interstitial
        if click_leave_linkedin:
            try:
                # common patterns:
                # - button: "Continue"
                # - link: "Continue"
                # - button with data-test
                for _ in range(3):
                    page.wait_for_timeout(800)
                    # try the most typical wording
                    btn = page.get_by_role("button", name=re.compile(r"continue", re.I))
                    if btn.count() > 0 and btn.first.is_visible():
                        log("[PW] clicking Continue (leaving LinkedIn)")
                        btn.first.click()
                        break
                    link = page.get_by_role("link", name=re.compile(r"continue", re.I))
                    if link.count() > 0 and link.first.is_visible():
                        log("[PW] clicking Continue link (leaving LinkedIn)")
                        link.first.click()
                        break
            except Exception:
                pass

        if wait_ms > 0:
            page.wait_for_timeout(wait_ms)

        final_url = page.url
        html = page.content()

        # screenshot
        screenshot_path = Path("expand_debug.png").resolve()
        try:
            page.screenshot(path=str(screenshot_path), full_page=True)
            log(f"[PW] saved screenshot: {screenshot_path}")
        except Exception as e:
            log(f"[PW] screenshot failed: {e}")

        ctx.close()

    return html, final_url, screenshot_path


# -------------------------
# CLI
# -------------------------
def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("url", help="URL to expand")
    ap.add_argument("--mode", choices=["http", "pw"], default="http", help="Fetch mode")
    ap.add_argument("--outdir", default="debug_out", help="Directory to save outputs")
    ap.add_argument("--headless", action="store_true", help="Headless for Playwright mode")
    ap.add_argument("--wait-ms", type=int, default=1500, help="Extra wait after load (pw mode)")
    ap.add_argument("--li-continue", action="store_true", help="Try click Continue on LinkedIn interstitial (pw mode)")
    args = ap.parse_args()

    cfg = load_config()
    outdir = (cfg.root_dir / args.outdir).resolve()
    outdir.mkdir(parents=True, exist_ok=True)

    url = args.url.strip()

    log(f"[DBG] mode={args.mode} url={url}")
    log(f"[DBG] outdir={outdir}")

    html_doc = ""
    final_url = url

    if args.mode == "http":
        html_doc, final_url = fetch_http(url)
    else:
        profile_dir = str((cfg.root_dir / "pw_li_profile").resolve())
        html_doc, final_url, shot = fetch_playwright(
            url,
            profile_dir=profile_dir,
            headless=args.headless,
            click_leave_linkedin=args.li_continue,
            wait_ms=args.wait_ms,
        )

    title = extract_title(html_doc)
    text = extract_main_text(html_doc)

    # Save artifacts
    html_path = outdir / "page.html"
    txt_path = outdir / "extracted.txt"
    meta_path = outdir / "meta.txt"

    html_path.write_text(html_doc, encoding="utf-8", errors="ignore")
    txt_path.write_text(text, encoding="utf-8", errors="ignore")
    meta_path.write_text(
        f"final_url: {final_url}\n"
        f"title: {title}\n"
        f"text_len: {len(text)}\n",
        encoding="utf-8",
    )

    # Print a quick summary
    log(f"[DBG] final_url={final_url}")
    log(f"[DBG] title={title!r}")
    log(f"[DBG] text_len={len(text)}")
    log("[DBG] preview:")
    preview = text[:1200].strip()
    print("\n" + preview + ("\n...[truncated]" if len(text) > 1200 else "") + "\n")

    log(f"[DBG] saved: {html_path}")
    log(f"[DBG] saved: {txt_path}")
    log(f"[DBG] saved: {meta_path}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
