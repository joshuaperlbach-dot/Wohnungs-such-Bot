"""Echter Browser (Playwright, Chromium) für alle Seiten außer WBM und HOWOGE.

Die beiden bleiben bei requests (wbm_bot.HTTP): dort schickt der Bot Formulare per POST, und das
läuft stabil. Alle anderen Seiten (inberlinwohnen, degewo, Gesobau, Gewobag, Stadt und Land,
Berlinovo, Seiten-Wächter) erwarten einen modernen Browser und werden hier geladen.

Ein Browser pro Lauf: get() startet Chromium beim ersten Aufruf, close() (auch automatisch am
Ende) speichert Cookies und Logins in STATE und beendet ihn. STATE steht in .gitignore: das Repo
ist öffentlich.

CHROMIUM_PATH (optional) zeigt auf ein eigenes Chromium, sonst das von "playwright install".
"""
import atexit
import os
from pathlib import Path
from urllib.parse import urlencode

STATE = Path(__file__).with_name(".browser_state.json")

# Chrome-Version kommt aus dem laufenden Chromium, damit UA und Engine immer zusammenpassen.
# Wie echtes Chrome nur die Hauptversion, Rest 0.0.0 (z.B. "Chrome/158.0.0.0").
USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/{major}.0.0.0 Safari/537.36")
ARGS = ["--disable-blink-features=AutomationControlled", "--no-sandbox"]
INIT_SCRIPT = "Object.defineProperty(navigator, 'webdriver', { get: () => false });"
IDLE_MS = 5000  # auf Nachladen warten, aber nicht ewig: manche Seiten werden nie ganz ruhig

# Text auf Sperr- oder Warteseiten (klein geschrieben, gesucht im sichtbaren Text)
BLOCKERS = ("just a moment", "captcha", "bitte warten", "checking your browser", "verify you are human",
            "access denied", "zugriff verweigert", "enable javascript")


class BrowserError(Exception):
    """Seite nicht geladen (Zeitüberschreitung, kein Netz, Browser abgestürzt)."""


class Page:
    """Ergebnis von get(), mit denselben Namen wie bei requests: status_code, text (HTML), url."""

    def __init__(self, status_code, text, url, visible):
        self.status_code = status_code
        self.text = text
        self.url = url
        self.visible = visible  # sichtbarer Text, für Blocker-Prüfung und Protokoll


def launch(p, headless=True):
    """Chromium mit den gemeinsamen Einstellungen starten (auch für degewo_form.py)."""
    return p.chromium.launch(headless=headless, args=ARGS,
                             executable_path=os.environ.get("CHROMIUM_PATH") or None)


def new_context(browser, state=STATE):
    major = browser.version.split(".")[0]  # "158.0.8127.88" -> "158"
    context = browser.new_context(
        user_agent=USER_AGENT.format(major=major),
        locale="de-DE",
        timezone_id="Europe/Berlin",
        viewport={"width": 1920, "height": 1080},
        storage_state=str(state) if state.exists() else None,
    )
    context.add_init_script(INIT_SCRIPT)
    return context


_pw = _browser = _context = None


def _ctx():
    global _pw, _browser, _context
    if _context is None:
        from playwright.sync_api import sync_playwright
        _pw = sync_playwright().start()
        _browser = launch(_pw)
        _context = new_context(_browser)
        atexit.register(close)
    return _context


def get(url, params=None, timeout=20):
    """Seite im Browser laden. Wirft BrowserError, wenn das nicht klappt."""
    if params:
        url += ("&" if "?" in url else "?") + urlencode(params)
    try:
        page = _ctx().new_page()
    except Exception as e:
        raise BrowserError(f"Browser startet nicht: {type(e).__name__}") from e
    try:
        resp = page.goto(url, wait_until="domcontentloaded", timeout=timeout * 1000)
        try:
            page.wait_for_load_state("networkidle", timeout=IDLE_MS)
        except Exception:
            pass
        return Page(resp.status if resp else 0, page.content(), page.url, page.inner_text("body"))
    except Exception as e:
        raise BrowserError(type(e).__name__) from e
    finally:
        page.close()


def blockers(visible):
    """Welche Sperr-Hinweise im sichtbaren Text stehen (leer = keine)."""
    low = visible.lower()
    return [m for m in BLOCKERS if m in low]


def close():
    """Cookies sichern, Browser beenden. Mehrfach aufrufbar."""
    global _pw, _browser, _context
    if _context is not None:
        try:
            _context.storage_state(path=str(STATE))
        except Exception:
            pass
    for stop in (_browser and _browser.close, _pw and _pw.stop):
        try:
            if stop:
                stop()
        except Exception:
            pass
    _pw = _browser = _context = None
