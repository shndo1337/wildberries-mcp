"""Opens a visible browser window for signing in to Wildberries: venv/bin/python -m wb.login"""
import time

from playwright.sync_api import sync_playwright

from . import browser

WAIT_MINUTES = 10


def open_window(wait_minutes: int = WAIT_MINUTES) -> dict:
    """Keeps the window until the user is signed in (the session stays in the profile) or the wait runs out."""
    browser.PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    browser.PROFILE_DIR.chmod(0o700)
    browser.LOGIN_WINDOW.parent.mkdir(parents=True, exist_ok=True)
    browser.LOGIN_WINDOW.write_text(str(time.time()), encoding="utf-8")
    try:
        with sync_playwright() as playwright:
            context = playwright.chromium.launch_persistent_context(
                str(browser.PROFILE_DIR), channel="chromium", headless=False, no_viewport=True,
                locale="ru-RU", args=browser.ARGS)
            try:
                page = context.pages[0] if context.pages else context.new_page()
                page.goto(browser.LOGIN_URL, wait_until="domcontentloaded", timeout=60_000)
                deadline = time.monotonic() + wait_minutes * 60
                while time.monotonic() < deadline and not page.is_closed():
                    if browser.signed_out(page) is False:
                        page.wait_for_timeout(3000)  # the site stores the session right after the redirect back
                        return {"signed_in": True}
                    page.wait_for_timeout(2000)
                return {"signed_in": False}
            finally:
                context.close()
    finally:
        browser.LOGIN_WINDOW.unlink(missing_ok=True)


if __name__ == "__main__":
    print("Signed in, the session is saved." if open_window()["signed_in"] else "Not signed in: the window was closed or the wait ran out.")
