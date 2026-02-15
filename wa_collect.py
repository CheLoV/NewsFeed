import asyncio
import hashlib
import re
import sqlite3
import time
from datetime import datetime, timezone
from typing import Optional, List, Dict, Any, Tuple

from playwright.async_api import async_playwright, Page

WA_URL = "https://web.whatsapp.com/"

# =========================
# FIXED GROUP LIST
# =========================
GROUPS = [
    "MEA PropTech Collective",
    "PropTech DXB // Members",
    "Contech DXB  // Members",
    "Contech DXB Business Group",
    "PropTech Business Group",
]

# =========================
# CONFIG
# =========================
DB_PATH = "wa_messages.sqlite"
WA_PROFILE_DIR = "wa_profile"
POLL_SECONDS = 60

MAX_SCROLL_UP_ROUNDS = 30
SCROLL_UP_WHEEL_PIXELS = 1800
SCROLL_UP_PAUSE_SEC = 0.7

FIRST_RUN_BUFFER_SECONDS = 3600

OVERRIDE_LAST_UPDATE_ISO_BY_GROUP = {
    "MEA PropTech Collective": "2026-01-23T10:00:00Z",
    "PropTech DXB // Members": "2026-01-23T10:00:00Z",
    "Contech DXB  // Members": "2026-01-23T10:00:00Z",
    "Contech DXB Business Group": "2026-01-23T10:00:00Z",
    "PropTech Business Group": "2026-01-23T10:00:00Z",
}

DEBUG = True

# -------------------------
# Utils
# -------------------------
def now_unix() -> int:
    return int(time.time())


def iso_utc_from_unix(ts: int) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat().replace("+00:00", "Z")


def stable_hash(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()[:32]


def parse_override_iso_to_unix(iso_str: str) -> int:
    if iso_str.endswith("Z"):
        return int(datetime.fromisoformat(iso_str[:-1]).replace(tzinfo=timezone.utc).timestamp())
    return int(datetime.fromisoformat(iso_str).timestamp())


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").replace("\u00A0", " ").strip())


# -------------------------
# DB
# -------------------------
DB_SCHEMA = """
CREATE TABLE IF NOT EXISTS wa_messages (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  group_name TEXT,
  msg_key TEXT UNIQUE,
  author TEXT,
  mentioned_phones TEXT,
  msg_ts_unix INTEGER,
  msg_ts_iso TEXT,
  text_ui TEXT,
  link_url TEXT,
  link_text TEXT,
  collected_at_unix INTEGER
);

CREATE TABLE IF NOT EXISTS wa_cursors (
  group_name TEXT PRIMARY KEY,
  last_seen_ts_unix INTEGER,
  last_seen_ts_iso TEXT,
  updated_at_unix INTEGER
);
"""

def db_connect(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.executescript(DB_SCHEMA)
    return conn


def db_get_cursor(conn, group):
    row = conn.execute("SELECT last_seen_ts_unix FROM wa_cursors WHERE group_name=?", (group,)).fetchone()
    return row[0] if row else None


def db_set_cursor(conn, group, ts):
    conn.execute("""
        INSERT INTO wa_cursors VALUES (?,?,?,?)
        ON CONFLICT(group_name) DO UPDATE SET
        last_seen_ts_unix=excluded.last_seen_ts_unix,
        last_seen_ts_iso=excluded.last_seen_ts_iso,
        updated_at_unix=excluded.updated_at_unix
    """, (group, ts, iso_utc_from_unix(ts), now_unix()))
    conn.commit()


def db_insert_message(conn, group, key, author, phones, ts, text, link_url, link_text):
    try:
        conn.execute("""
            INSERT INTO wa_messages VALUES (NULL,?,?,?,?,?,?,?,?,?)
        """, (group, key, author, phones, ts, iso_utc_from_unix(ts) if ts else None,
              text, link_url, link_text, now_unix()))
        conn.commit()
        return True
    except sqlite3.IntegrityError:
        return False


# -------------------------
# WhatsApp readiness
# -------------------------
async def wait_ready(page: Page):
    await page.wait_for_selector("#side", timeout=180_000)


# -------------------------
# 🔑 ONLY WORKING SEARCH + ENTER OPENER
# -------------------------
async def open_chat_by_name(page: Page, chat_name: str):
    # Force focus to sidebar
    await page.click("#side")
    await asyncio.sleep(0.05)

    search = page.locator("#side div[contenteditable='true'][role='textbox']").first
    await search.wait_for(state="visible", timeout=30_000)

    await search.click()
    await asyncio.sleep(0.05)

    # Clear
    await page.keyboard.press("Control+A")
    await page.keyboard.press("Backspace")

    # Type
    await search.type(chat_name, delay=15)
    await asyncio.sleep(0.35)

    # Enter = open top result
    await search.press("Enter")
    await asyncio.sleep(0.6)


# -------------------------
# Message extraction (unchanged)
# -------------------------
PRE_PLAIN_RE = re.compile(r"\[(\d{1,2}:\d{2}),\s*([0-9/.\-]+)\]\s*(.*?):")

async def extract_messages(page: Page, group: str):
    bubbles = page.locator("[data-pre-plain-text]")
    out = []

    for i in range(await bubbles.count()):
        b = bubbles.nth(i)
        pre = await b.get_attribute("data-pre-plain-text") or ""

        m = PRE_PLAIN_RE.search(pre)
        ts = None
        author = None
        if m:
            author = m.group(3).strip() or None

        text = (await b.inner_text()).strip()
        if not text:
            continue

        key = stable_hash(group + pre + text)
        out.append({
            "msg_key": key,
            "author": author,
            "msg_ts_unix": ts,
            "text_ui": text,
            "mentioned_phones": "",
            "link_url": None,
            "link_text": None
        })

    return out


# -------------------------
# Main loop
# -------------------------
async def main():
    conn = db_connect(DB_PATH)

    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            WA_PROFILE_DIR,
            headless=False,
            viewport={"width": 1280, "height": 800},
        )
        page = ctx.pages[0]

        await page.goto(WA_URL)
        print("WhatsApp Web opened.")
        await wait_ready(page)
        print("READY ✅")

        for g, iso in OVERRIDE_LAST_UPDATE_ISO_BY_GROUP.items():
            ts = parse_override_iso_to_unix(iso)
            db_set_cursor(conn, g, ts)

        while True:
            for g in GROUPS:
                try:
                    await open_chat_by_name(page, g)
                    msgs = await extract_messages(page, g)
                    print(f"[{g}] extracted={len(msgs)}")
                except Exception as e:
                    print(f"[{g}] ERROR: {e}")

            await asyncio.sleep(POLL_SECONDS)


if __name__ == "__main__":
    asyncio.run(main())
