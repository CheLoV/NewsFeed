import os
import time
from typing import List, Optional

from playwright.sync_api import sync_playwright, TimeoutError as PWTimeoutError

# ✅ Your fixed group list (kept exactly, as requested earlier)
GROUPS = [
    "MEA PropTech Collective",
    "PropTech DXB // Members",
    "Contech DXB  // Members",
    "PropTech Business Group",
]


def _safe_profile_dir(dir_name: str = "pw_wa_profile") -> str:
    path = os.path.abspath(dir_name)
    os.makedirs(path, exist_ok=True)
    return path


def wait_for_wa_ready(page, timeout_ms: int = 120_000) -> None:
    """
    Wait until WhatsApp Web UI is ready (user is logged in).
    First run: you must scan QR code.
    """
    page.goto("https://web.whatsapp.com/", wait_until="domcontentloaded")

    # WA shows either QR screen or chat UI.
    # We wait for an element that appears only when logged in:
    # the left panel search textbox.
    page.wait_for_selector(
        "div[contenteditable='true'][role='textbox']",
        timeout=timeout_ms
    )


def find_search_box(page):
    """
    WhatsApp has multiple contenteditable textboxes; we target the left pane search.
    Typically it is the first visible contenteditable textbox after login.
    """
    # Grab all visible textboxes and pick the one in the left pane:
    # heuristic: the search box is near the top and is empty most of the time.
    # We'll just use the first visible textbox and if it fails, fall back.
    boxes = page.locator("div[contenteditable='true'][role='textbox']")
    boxes.first.wait_for(state="visible", timeout=30_000)
    return boxes.first


def open_group_by_search(page, group_name: str, timeout_ms: int = 25_000) -> bool:
    """
    Search for a group by name and click it in results.
    Returns True if opened.
    """
    search = find_search_box(page)
    search.click()
    # Clear search field
    search.press("Control+A")
    search.press("Backspace")

    # Type group name
    search.type(group_name, delay=20)

    # Wait a bit for results to populate
    page.wait_for_timeout(800)

    # WA often renders result entries with span[title="Chat Name"]
    # We'll click exact match if possible, otherwise contains.
    exact = page.locator(f"span[title='{css_escape(group_name)}']").first
    contains = page.locator("span[title]").filter(has_text=group_name).first

    try:
        # Prefer exact title match
        exact.wait_for(state="visible", timeout=timeout_ms)
        exact.click()
        return True
    except PWTimeoutError:
        pass

    try:
        contains.wait_for(state="visible", timeout=timeout_ms)
        contains.click()
        return True
    except PWTimeoutError:
        return False


def get_newest_message_text(page):
    js = r"""
    () => {
      // Prefer "real messages" that have data-pre-plain-text (sender + timestamp)
      const copyables = Array.from(document.querySelectorAll("div.copyable-text[data-pre-plain-text]"));
      // last one is newest real message container
      for (let i = copyables.length - 1; i >= 0; i--) {
        const node = copyables[i];

        // Extract message text (your DOM uses data-testid="selectable-text")
        const tnode = node.querySelector("span[data-testid='selectable-text']");
        if (tnode) {
          const t = (tnode.innerText || "").trim();
          if (t) return t;
        }

        // If it’s media-only, still return something meaningful
        const aria = node.querySelector("[aria-label]");
        if (aria) {
          const a = (aria.getAttribute("aria-label") || "").trim();
          if (a) return `[${a}]`;
        }
      }

      // Fallback: try message-in/out blocks (if copyable-text not found)
      const rows = Array.from(document.querySelectorAll("div.message-in, div.message-out"));
      for (let i = rows.length - 1; i >= 0; i--) {
        const row = rows[i];
        const tnode = row.querySelector("span[data-testid='selectable-text']");
        if (tnode) {
          const t = (tnode.innerText || "").trim();
          if (t) return t;
        }
      }

      return null;
    }
    """
    try:
        return page.evaluate(js)  # <-- NO timeout kwarg
    except Exception:
        return None





def css_escape(s: str) -> str:
    """
    Escape single quotes for CSS attribute selectors used as f"span[title='{...}']"
    """
    return s.replace("\\", "\\\\").replace("'", "\\'")


def main(groups: List[str]):
    profile_dir = _safe_profile_dir("pw_wa_profile")

    with sync_playwright() as p:
        # persistent_context keeps WA login across runs
        context = p.chromium.launch_persistent_context(
            user_data_dir=profile_dir,
            headless=False,
            args=["--start-maximized"],
            viewport=None,  # makes it truly maximized-like
        )

        page = context.new_page()

        try:
            wait_for_wa_ready(page)

            for idx, group in enumerate(groups, start=1):
                print(f"\n[{idx}/{len(groups)}] Opening group: {group}")

                ok = open_group_by_search(page, group)
                if not ok:
                    print(f"  ❌ Could not open group: {group}")
                    continue

                newest = get_newest_message_text(page)
                if newest:
                    print(f"  ✅ Newest message: {newest}")
                else:
                    print("  ⚠️ Opened group, but couldn't extract newest message text (maybe last item is media).")

                # small pause between groups
                time.sleep(1)

        finally:
            # Keep session saved, then close
            context.close()


if __name__ == "__main__":
    main(GROUPS)
