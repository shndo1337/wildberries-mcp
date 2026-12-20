"""Wildberries' anti-bot check: pass it once in a real browser, keep the token for plain HTTP."""
import json
import logging
import os
import re
import secrets
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

logger = logging.getLogger(__name__)

HOME_URL = "https://www.wildberries.ru/"
TOKEN_COOKIES = ("x_wbaas_token", "x_guardium_token")
PASS_TIMEOUT_SEC = 45
# The cookie is issued for 14 days; renew earlier so a call never starts on an expired one.
MAX_AGE_SEC = 12 * 24 * 3600
_lock = threading.Lock()


class AntibotError(RuntimeError):
    pass


def off_loop(work):
    """Runs browser work on a fresh thread: Playwright's sync API refuses to run on a thread with an asyncio loop,
    and the MCP server keeps one on its own thread."""
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(work).result()


def ensure(force: bool = False) -> dict:
    """{"token", "deviceid", "obtained_at"} for the search request; runs the browser only when needed."""
    with _lock:
        state = None if force else _load()
        if state and time.time() - state["obtained_at"] < MAX_AGE_SEC:
            return state
        state = off_loop(_pass)
        _save(state)
        return state


def _state_path() -> Path:
    if sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    elif sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", str(Path.home() / "AppData" / "Roaming")))
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local" / "share")))
    return base / "wildberries-mcp" / "antibot.json"


def state_dir() -> Path:
    return _state_path().parent


def _load() -> dict | None:
    try:
        state = json.loads(_state_path().read_text(encoding="utf-8"))
        return {
            "token": str(state["token"]),
            "deviceid": str(state.get("deviceid") or _new_deviceid()),
            "obtained_at": float(state["obtained_at"]),
        }
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _save(state: dict) -> None:
    path = _state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state), encoding="utf-8")
    path.chmod(0o600)


def _new_deviceid() -> str:
    return "site_" + secrets.token_hex(16)


def _user_agent(browser_version: str) -> str:
    # Headless Chromium names itself "HeadlessChrome"; the check is passed as the regular "Chrome".
    major = re.match(r"\d+", browser_version)
    platform = {
        "darwin": "Macintosh; Intel Mac OS X 10_15_7",
        "win32": "Windows NT 10.0; Win64; x64",
    }.get(sys.platform, "X11; Linux x86_64")
    return f"Mozilla/5.0 ({platform}) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{major.group() if major else 120}.0.0.0 Safari/537.36"


def _launch(playwright):
    options = {"headless": True, "args": ["--disable-blink-features=AutomationControlled"]}
    # channel="chromium" is the full browser in its new headless mode; the default headless shell is taken for a bot.
    try:
        return playwright.chromium.launch(channel="chromium", **options)
    except Exception:
        try:
            return playwright.chromium.launch(channel="chrome", **options)
        except Exception as error:
            raise AntibotError(
                "no Chromium for the anti-bot check: venv/bin/python -m playwright install chromium"
            ) from error


def _pass() -> dict:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise AntibotError("playwright is not installed: venv/bin/python -m pip install -r requirements.txt") from error

    started = time.monotonic()
    with sync_playwright() as playwright:
        browser = _launch(playwright)
        try:
            context = browser.new_context(locale="ru-RU", user_agent=_user_agent(browser.version))
            page = context.new_page()
            # The page is served again after the token is set: 200 means the site took it, 498 that it did not.
            documents = []
            page.on("response", lambda response: documents.append(response.status) if response.request.resource_type == "document" else None)
            page.goto(HOME_URL, wait_until="commit", timeout=30_000)
            deadline = time.monotonic() + PASS_TIMEOUT_SEC
            token = ""
            while not (token and documents and documents[-1] == 200):
                cookies = {c["name"]: c["value"] for c in context.cookies([HOME_URL])}
                token = cookies.get(TOKEN_COOKIES[0]) or cookies.get(TOKEN_COOKIES[1]) or ""
                if time.monotonic() > deadline:
                    raise AntibotError("Wildberries did not accept the anti-bot token (it may be showing a captcha)")
                page.wait_for_timeout(500)
        finally:
            browser.close()
    logger.info("anti-bot token obtained in %.1fs", time.monotonic() - started)
    return {"token": token, "deviceid": _new_deviceid(), "obtained_at": time.time()}
