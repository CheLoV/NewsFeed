import os
import time
import re
import sqlite3
from datetime import datetime
from typing import List, Optional, Dict, Any, Tuple, Set

from playwright.sync_api import sync_playwright, TimeoutError as PWTimeoutError


# ✅ Fixed group list (as requested)
GROUPS = [
    "MEA PropTech Collective",
    "PropTech DXB // Members",
    "Contech DXB  // Members",
    "Contech DXB Business Group",
    "PropTech Business Group",
]

# ✅ Polling interval (seconds)
POLL_INTERVAL_SECONDS = 60  # <-- change as you like

# ✅ First-run "since" (debug / bootstrap). Used only if DB has no last_check for a group yet.
INITIAL_SINCE_STR = "2026-01-22 10:00:00"  # <-- change as you like
INITIAL_SINCE_DT = datetime.strptime(INITIAL_SINCE_STR, "%Y-%m-%d %H:%M:%S")

# ✅ Where to store DB (next to this script)
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(SCRIPT_DIR, "wa_messages.db")

# ✅ Playwright profile dir (keeps your WA login)
PROFILE_DIR_NAME = "pw_wa_profile"

# Debug toggles
DEBUG_SAMPLES = False
DEBUG_SUMMARY_PER_GROUP = True


def ts() -> str:
    return datetime.now().strftime("%H:%M:%S")


def log(msg: str) -> None:
    print(f"[{ts()}] {msg}", flush=True)


# ---------------------------
# SQLite
# ---------------------------
def db_connect(db_path: str) -> sqlite3.Connection:
    con = sqlite3.connect(db_path)
    con.execute("PRAGMA journal_mode=WAL;")
    con.execute("PRAGMA synchronous=NORMAL;")
    return con


def db_init(con: sqlite3.Connection) -> None:
    con.execute(
        """
        CREATE TABLE IF NOT EXISTS wa_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            group_name TEXT NOT NULL,
            author TEXT,
            post_time TEXT NOT NULL,         -- ISO string
            post_text TEXT,
            mentioned_users TEXT,            -- comma-separated
            links TEXT,                      -- comma-separated hrefs
            link_texts TEXT,                 -- " | "-separated anchor texts
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        );
        """
    )
    # Prevent duplicates (best-effort uniqueness)
    con.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS ux_wa_messages
        ON wa_messages(group_name, author, post_time, post_text);
        """
    )

    con.execute(
        """
        CREATE TABLE IF NOT EXISTS group_state (
            group_name TEXT PRIMARY KEY,
            last_check TEXT NOT NULL          -- ISO string
        );
        """
    )
    con.commit()


def db_get_last_check(con: sqlite3.Connection, group_name: str) -> Optional[datetime]:
    cur = con.execute("SELECT last_check FROM group_state WHERE group_name = ?", (group_name,))
    row = cur.fetchone()
    if not row:
        return None
    try:
        return datetime.fromisoformat(row[0])
    except Exception:
        return None


def db_set_last_check(con: sqlite3.Connection, group_name: str, last_check_dt: datetime) -> None:
    iso = last_check_dt.isoformat(sep=" ", timespec="seconds")
    con.execute(
        """
        INSERT INTO group_state(group_name, last_check)
        VALUES(?, ?)
        ON CONFLICT(group_name) DO UPDATE SET last_check = excluded.last_check
        """,
        (group_name, iso),
    )
    con.commit()


def db_insert_messages(con: sqlite3.Connection, rows: List[Dict[str, Any]]) -> int:
    """
    Insert messages, ignoring duplicates by unique index.
    Returns inserted count.
    """
    if not rows:
        return 0

    inserted = 0
    cur = con.cursor()
    for r in rows:
        try:
            cur.execute(
                """
                INSERT OR IGNORE INTO wa_messages(
                    group_name, author, post_time, post_text,
                    mentioned_users, links, link_texts
                )
                VALUES(?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    r["group_name"],
                    r.get("author"),
                    r["post_time"].isoformat(sep=" ", timespec="seconds"),
                    r.get("post_text"),
                    r.get("mentioned_users"),
                    r.get("links"),
                    r.get("link_texts"),
                ),
            )
            if cur.rowcount == 1:
                inserted += 1
        except Exception:
            # Don't crash on one bad row
            continue

    con.commit()
    return inserted


# ---------------------------
# Playwright / WhatsApp
# ---------------------------
def safe_profile_dir(dir_name: str = PROFILE_DIR_NAME) -> str:
    path = os.path.abspath(dir_name)
    os.makedirs(path, exist_ok=True)
    return path


def wait_for_wa_ready(page, timeout_ms: int = 180_000) -> None:
    log("Opening WhatsApp Web...")
    page.goto("https://web.whatsapp.com/", wait_until="domcontentloaded")

    log("Waiting for WhatsApp UI (if not logged in, scan QR)...")
    page.wait_for_selector("div[contenteditable='true'][role='textbox']", timeout=timeout_ms)
    log("WhatsApp UI ready.")


def find_search_box(page):
    # WhatsApp has multiple textboxes; the first visible one works in your setup.
    box = page.locator("div[contenteditable='true'][role='textbox']").first
    box.wait_for(state="visible", timeout=30_000)
    return box


def open_group_by_search_enter(page, group_name: str) -> bool:
    """
    Search by name and press Enter to open top result.
    """
    log(f"Searching: {group_name!r}")
    search = find_search_box(page)

    search.click()
    search.press("Control+A")
    search.press("Backspace")

    search.type(group_name, delay=15)
    page.wait_for_timeout(350)

    log("Opening via Enter...")
    search.press("Enter")

    page.wait_for_timeout(900)

    # Best-effort wait for messages to be present (non-fatal)
    try:
        page.wait_for_selector("div.copyable-text[data-pre-plain-text]", timeout=8000)
    except PWTimeoutError:
        pass

    return True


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

    # Extract inside [..]
    m = re.search(r"\[(.*?)\]", pre)
    if not m:
        return None

    inside = m.group(1).strip()
    parts = [p.strip() for p in inside.split(",")]
    if len(parts) < 2:
        return None

    time_part = parts[0].strip()
    date_part = re.sub(r"\s+", "", parts[1].strip()).replace("\u200e", "").replace("\u200f", "")

    # Author is after "] " and before ":" (best effort)
    author = ""
    try:
        after = pre.split("]", 1)[1].strip()
        # Usually ends with ":"; remove it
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
    """
    Mentions as plain text: @something
    Returns comma-separated unique mentions in appearance order.
    """
    if not text:
        return ""

    # capture @word including dots/underscores/hyphens
    found = re.findall(r"@[\w.\-]+", text)
    seen = set()
    ordered = []
    for m in found:
        if m not in seen:
            seen.add(m)
            ordered.append(m)
    return ",".join(ordered)


def scroll_chat_up(page, steps: int = 12) -> None:
    """
    Scrolls up to load older messages.
    """
    try:
        page.locator("div.copyable-text[data-pre-plain-text]").first.hover(timeout=2000)
    except Exception:
        pass

    for _ in range(steps):
        page.mouse.wheel(0, -1200)
        page.wait_for_timeout(120)


def get_loaded_messages_with_links(page) -> List[Dict[str, Any]]:
    """
    Returns all message bubbles currently loaded.
    Extracts:
      - pre (data-pre-plain-text)
      - text_main (typed message text)
      - preview_text (WhatsApp link preview card text, e.g. LinkedIn snippet/title)
      - links (list of hrefs)
      - link_texts_raw (list of anchor texts)
    """
    js = r"""
    () => {
      const norm = (s) => (s || "").replace(/\u00A0/g, " ").replace(/\s+/g, " ").trim();

      const nodes = Array.from(document.querySelectorAll("div.copyable-text[data-pre-plain-text]"));
      return nodes.map(node => {
        const pre = node.getAttribute("data-pre-plain-text") || "";

        // 1) main message text (what user typed)
        let text_main = "";
        const tnode = node.querySelector("span[data-testid='selectable-text']");
        if (tnode) text_main = norm(tnode.innerText);

        if (!text_main) {
          const anySpan = node.querySelector("span.selectable-text, span[dir='ltr'], span[dir='auto']");
          if (anySpan) text_main = norm(anySpan.innerText);
        }

        // 2) raw bubble text (includes link preview title/description)
        const rawText = norm(node.innerText);

        // 3) collect links + anchor texts
        const anchors = Array.from(node.querySelectorAll("a[href]"));
        const links = anchors
          .map(a => (a.getAttribute("href") || "").trim())
          .filter(h => h && !h.startsWith("javascript:"));

        const link_texts_raw = anchors
          .map(a => norm(a.innerText))
          .filter(t => t);

        // 4) Heuristic: compute preview_text = raw - main - obvious urls - anchor texts
        let preview = rawText;

        if (text_main) {
          // remove main message (first occurrence)
          preview = preview.replace(text_main, "");
        }

        // remove anchor display texts
        for (const t of link_texts_raw) {
          if (t) preview = preview.replace(t, "");
        }

        // remove URL-looking lines (keep it simple: strip things that contain http or whatsapp shortening)
        // We'll do it by token replacement to avoid layout dependence.
        preview = preview
          .split(/\n+/)
          .map(s => norm(s))
          .filter(s => s && !/https?:\/\//i.test(s))
          .join(" ");

        // final normalize
        preview = norm(preview);

        return {
          pre,
          text_main,
          rawText,
          preview_text: preview,     // may be empty
          links,
          link_texts_raw
        };
      });
    }
    """
    try:
        return page.evaluate(js) or []
    except Exception:
        return []



def debug_samples(loaded: List[Dict[str, Any]]) -> None:
    if not DEBUG_SAMPLES:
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


def collect_messages_after_since(page, group_name: str, since_dt: datetime) -> Tuple[List[Dict[str, Any]], Optional[datetime]]:
    """
    Loads enough history by scrolling up until oldest <= since_dt or no more loads.
    Returns:
      (messages_newer_than_since, newest_dt_seen_in_those_messages)
    """
    seen: Set[Tuple[str, str]] = set()

    # store everything we need later:
    # (dt, author, text_main, links, preview_text, link_texts_raw)
    collected: List[Tuple[datetime, str, str, List[str], str, List[str]]] = []

    stable_rounds = 0
    last_count = -1

    for _ in range(60):  # safety cap
        loaded = get_loaded_messages_with_links(page)
        debug_samples(loaded)

        if len(loaded) == last_count:
            stable_rounds += 1
        else:
            stable_rounds = 0
            last_count = len(loaded)

        oldest_dt_this_round: Optional[datetime] = None

        for item in loaded:
            pre = (item.get("pre") or "").strip()

            # IMPORTANT: JS now returns text_main, not text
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

            # Use a stable dedupe key (pre + main text). If main text is empty, still dedupe by pre.
            key = (pre, text_main)
            if key in seen:
                continue
            seen.add(key)

            collected.append((dt, author, text_main, links, preview_text, link_texts_raw))

        if oldest_dt_this_round is not None and oldest_dt_this_round <= since_dt:
            break

        if stable_rounds >= 4:
            break

        scroll_chat_up(page, steps=12)

    collected.sort(key=lambda x: x[0])  # chronological

    result: List[Dict[str, Any]] = []
    newest_dt: Optional[datetime] = None

    for dt, author, text_main, links, preview_text, link_texts_raw in collected:
        if dt > since_dt:
            newest_dt = dt if newest_dt is None else max(newest_dt, dt)

            mentions = extract_mentions(text_main)
            hrefs_joined = ",".join([h for h in links if h]) if links else ""

            # ✅ This is the feature you want:
            # Prefer preview card text (often includes LinkedIn snippet/title/etc)
            # Fallback to anchor texts if preview is empty
            if preview_text:
                link_texts_joined = preview_text
            else:
                link_texts_joined = " | ".join([t for t in link_texts_raw if t]) if link_texts_raw else ""

            result.append(
                {
                    "group_name": group_name,
                    "author": author,
                    "post_time": dt,
                    "post_text": text_main,
                    "mentioned_users": mentions,
                    "links": hrefs_joined,
                    "link_texts": link_texts_joined,
                }
            )

    return result, newest_dt



# ---------------------------
# Main loop
# ---------------------------
def run_forever(groups: List[str]) -> None:
    profile_dir = safe_profile_dir(PROFILE_DIR_NAME)

    con = db_connect(DB_PATH)
    db_init(con)

    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            user_data_dir=profile_dir,
            headless=False,
            args=["--start-maximized"],
            viewport=None,
        )

        page = context.new_page()
        page.set_default_timeout(10_000)
        page.set_default_navigation_timeout(30_000)

        try:
            wait_for_wa_ready(page)

            log(f"DB: {DB_PATH}")
            log(f"Polling every {POLL_INTERVAL_SECONDS}s")
            log(f"Initial since (only if no DB state): {INITIAL_SINCE_STR}")

            while True:
                cycle_started = datetime.now()
                log("\n=== Cycle start ===")

                for i, group in enumerate(groups, start=1):
                    log(f"\n[{i}/{len(groups)}] {group}")

                    open_group_by_search_enter(page, group)
                    page.wait_for_timeout(800)

                    last_check = db_get_last_check(con, group)
                    since_dt = last_check if last_check else INITIAL_SINCE_DT

                    log(f"Since: {since_dt.isoformat(sep=' ', timespec='seconds')}")

                    msgs, newest_dt = collect_messages_after_since(page, group, since_dt)

                    inserted = db_insert_messages(con, msgs)

                    # Update last_check:
                    # - if we saw any newer messages, advance to newest message time
                    # - else keep at least cycle time (optional). We'll keep the max of since and now-1s? safer to keep since.
                    if newest_dt is not None:
                        db_set_last_check(con, group, newest_dt)
                    else:
                        # If no messages found, we still mark last_check as "now" so next cycle doesn’t re-scan forever
                        # (You can change this behavior if you want.)
                        db_set_last_check(con, group, datetime.now())

                    if DEBUG_SUMMARY_PER_GROUP:
                        log(f"Saved: found={len(msgs)}, inserted={inserted}, last_check set={(newest_dt or datetime.now()).isoformat(sep=' ', timespec='seconds')}")

                    time.sleep(0.6)

                # Sleep until next cycle
                elapsed = (datetime.now() - cycle_started).total_seconds()
                sleep_for = max(1, int(POLL_INTERVAL_SECONDS - elapsed))
                log(f"\n=== Cycle end === (elapsed {int(elapsed)}s) Sleeping {sleep_for}s\n")
                time.sleep(sleep_for)

        finally:
            try:
                context.close()
            except Exception:
                pass
            try:
                con.close()
            except Exception:
                pass


if __name__ == "__main__":
    run_forever(GROUPS)
