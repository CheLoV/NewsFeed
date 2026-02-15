from playwright.sync_api import TimeoutError as PWTimeoutError


def wait_for_wa_ready(page, timeout_ms: int = 180_000) -> None:
    page.goto("https://web.whatsapp.com/", wait_until="domcontentloaded")
    page.wait_for_selector("div[contenteditable='true'][role='textbox']", timeout=timeout_ms)


def find_search_box(page):
    box = page.locator("div[contenteditable='true'][role='textbox']").first
    box.wait_for(state="visible", timeout=30_000)
    return box


def open_group_by_search_enter(page, group_name: str) -> None:
    search = find_search_box(page)

    search.click()
    search.press("Control+A")
    search.press("Backspace")

    search.type(group_name, delay=15)
    page.wait_for_timeout(350)

    search.press("Enter")
    page.wait_for_timeout(900)

    try:
        page.wait_for_selector("div.copyable-text[data-pre-plain-text]", timeout=8000)
    except PWTimeoutError:
        pass


def scroll_chat_up(page, steps: int = 12) -> None:
    try:
        page.locator("div.copyable-text[data-pre-plain-text]").first.hover(timeout=2000)
    except Exception:
        pass

    for _ in range(steps):
        page.mouse.wheel(0, -1200)
        page.wait_for_timeout(120)


def get_loaded_messages_with_links(page):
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

        // 2) raw bubble text (includes link preview)
        const rawText = norm(node.innerText);

        // 3) collect links + anchor texts
        const anchors = Array.from(node.querySelectorAll("a[href]"));
        const links = anchors
          .map(a => (a.getAttribute("href") || "").trim())
          .filter(h => h && !h.startsWith("javascript:"));

        const link_texts_raw = anchors
          .map(a => norm(a.innerText))
          .filter(t => t);

        // 4) Heuristic preview text: raw - main - anchor texts - url lines
        let preview = rawText;

        if (text_main) preview = preview.replace(text_main, "");

        for (const t of link_texts_raw) {
          if (t) preview = preview.replace(t, "");
        }

        preview = preview
          .split(/\n+/)
          .map(s => norm(s))
          .filter(s => s && !/https?:\/\//i.test(s))
          .join(" ");

        preview = norm(preview);

        return { pre, text_main, rawText, preview_text: preview, links, link_texts_raw };
      });
    }
    """
    try:
        return page.evaluate(js) or []
    except Exception:
        return []
