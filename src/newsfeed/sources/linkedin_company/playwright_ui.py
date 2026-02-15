from playwright.sync_api import TimeoutError as PWTimeoutError


def wait_for_li_ready(page, timeout_ms: int = 180_000) -> None:
    # Must be logged in. We check for the global search box.
    page.goto("https://www.linkedin.com/feed/", wait_until="domcontentloaded")
    page.wait_for_selector("input[placeholder*='Search']", timeout=timeout_ms)


def goto_company_posts(page, company_url: str) -> None:
    """
    Navigates to company URL and tries to land on the Posts section.
    Company URL example: https://www.linkedin.com/company/microsoft/
    """
    url = company_url.rstrip("/") + "/posts/"
    page.goto(url, wait_until="domcontentloaded")
    page.wait_for_timeout(900)

    # Best-effort: wait for feed container / posts to appear
    try:
        page.wait_for_selector("main", timeout=20_000)
    except PWTimeoutError:
        pass


def scroll_feed(page, steps: int = 8) -> None:
    for _ in range(steps):
        page.mouse.wheel(0, 1600)
        page.wait_for_timeout(450)
