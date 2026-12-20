"""The signed-in browser profile: one folder with the Wildberries session, used by every account action."""
import functools
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from functools import partial
from pathlib import Path

from playwright.sync_api import Error, sync_playwright

from .antibot import off_loop, state_dir

HOME_URL = "https://www.wildberries.ru/"
LOGIN_URL = "https://www.wildberries.ru/security/login"
HEADER = "[data-testid='basket-header']"
PROFILE_DIR = state_dir() / "browser-profile"
LOGIN_WINDOW = state_dir() / "login-window.pid"
LOGIN_WINDOW_MAX_AGE_SEC = 30 * 60
ARGS = ["--disable-blink-features=AutomationControlled"]
_lock = threading.Lock()

# None until the site header is on screen: the anti-bot page and the sign-in service have none.
_SIGNED_OUT = r"""() => {
    if (location.hostname !== "www.wildberries.ru" || !document.querySelector('[data-testid="basket-header"]')) return null;
    return [...document.querySelectorAll('.navbar-pc__link, a[href*="/security/login"]')].some(a => /войти/i.test(a.innerText || ""));
}"""


class AccountError(RuntimeError):
    pass


def in_browser(work):
    """Marks an account action: its browser work runs on a fresh thread, off the MCP server's asyncio loop."""
    @functools.wraps(work)
    def run(*args, **kwargs):
        return off_loop(partial(work, *args, **kwargs))
    return run


def signed_out(page) -> bool | None:
    return page.evaluate(_SIGNED_OUT)


def require_signed_in(page) -> None:
    state = signed_out(page)
    if state is None:
        raise AccountError("the Wildberries page did not load (an anti-bot check may be pending): try again")
    if state:
        raise AccountError("not signed in to Wildberries: call login and sign in in the window that opens")


def login_window_open() -> bool:
    try:
        age = time.time() - float(LOGIN_WINDOW.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return age < LOGIN_WINDOW_MAX_AGE_SEC


def start_login() -> dict:
    """Opens the sign-in window from a separate process, so the caller is not kept waiting for the user."""
    if login_window_open():
        return {"opened": True, "message": "The sign-in window is already open: the user signs in there."}
    LOGIN_WINDOW.parent.mkdir(parents=True, exist_ok=True)
    LOGIN_WINDOW.unlink(missing_ok=True)
    try:
        subprocess.Popen(
            [sys.executable, "-m", "wb.login"], cwd=str(Path(__file__).resolve().parent.parent),
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    except OSError as error:
        raise AccountError("could not open the sign-in window: %s" % error) from error
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if login_window_open():
            return {"opened": True, "message": "A Wildberries sign-in window is open: the user signs in there, then check get_account_status."}
        time.sleep(0.5)
    raise AccountError("the sign-in window did not open; start it by hand: venv/bin/python -m wb.login")


@contextmanager
def session(headless: bool = True):
    """The browser on the shared profile, opened on its first page. One at a time: a profile allows a single browser."""
    if login_window_open():
        raise AccountError("the Wildberries sign-in window is open: sign in there or close it first")
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    PROFILE_DIR.chmod(0o700)
    with _lock, sync_playwright() as playwright:
        try:
            context = _launch(playwright, headless)
        except Error as error:
            raise AccountError("could not start the browser with the Wildberries profile: %s" % str(error).splitlines()[0][:200]) from error
        try:
            yield context.pages[0] if context.pages else context.new_page()
        finally:
            context.close()


def _launch(playwright, headless: bool):
    options = {"channel": "chromium", "headless": headless, "locale": "ru-RU", "args": ARGS}
    if not headless:
        options["no_viewport"] = True
    context = playwright.chromium.launch_persistent_context(str(PROFILE_DIR), **options)
    if headless:
        # Headless Chromium calls itself "HeadlessChrome"; the sign-in window on this profile says "Chrome".
        ua = (context.pages[0] if context.pages else context.new_page()).evaluate("navigator.userAgent")
        if "HeadlessChrome" in ua:
            context.close()
            context = playwright.chromium.launch_persistent_context(
                str(PROFILE_DIR), **options, user_agent=ua.replace("HeadlessChrome", "Chrome"))
    return context
