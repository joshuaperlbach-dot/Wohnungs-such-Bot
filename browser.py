"""Echter Browser (Playwright, Chromium) für alle Seiten außer WBM und HOWOGE.

Die beiden bleiben bei requests (wbm_bot.HTTP): dort schickt der Bot Formulare per POST, und das
läuft stabil. Alle anderen Seiten (inberlinwohnen, degewo, Gesobau, Gewobag, Stadt und Land,
Berlinovo, Seiten-Wächter) erwarten einen modernen Browser und werden hier geladen.

Ein Browser pro Lauf: get() startet Chromium beim ersten Aufruf und speichert nach jeder Seite
Cookies und Logins in STATE; close() (auch automatisch am Ende) beendet ihn. STATE steht in .gitignore: das Repo
ist öffentlich.

Damit die Cookies den GitHub-Lauf überleben, liegen sie verschlüsselt in SEALED (im Repo, eigene
Datei, eigenes Secret BROWSER_STATE_KEY, nicht das der Mailtexte):
  python browser.py restore   vor dem ersten Browser-Schritt: SEALED -> STATE
  python browser.py store     am Ende des Laufs: STATE -> SEALED, dann STATE löschen

CHROMIUM_PATH (optional) zeigt auf ein eigenes Chromium, sonst das von "playwright install".
"""
import atexit
import json
import os
import sys
from pathlib import Path
from urllib.parse import urlencode

STATE = Path(__file__).with_name(".browser_state.json")
SEALED = Path(__file__).with_name("browser_state.enc")
KEY_ENV = "BROWSER_STATE_KEY"
SALT = b"wohnungsbot-browser-state-v1"  # anderer Schlüssel als bei den Mailtexten, auch bei gleichem Passwort

# Chrome-Version kommt aus dem laufenden Chromium, damit UA und Engine immer zusammenpassen.
# Wie echtes Chrome nur die Hauptversion, Rest 0.0.0 (z.B. "Chrome/158.0.0.0").
USER_AGENT = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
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


def new_page():
    """Neue Seite im gemeinsamen Context (gleiche Einstellungen, Cookies), für eigene Schritte."""
    return _ctx().new_page()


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
        result = Page(resp.status if resp else 0, page.content(), page.url, page.inner_text("body"))
    except Exception as e:
        raise BrowserError(type(e).__name__) from e
    finally:
        page.close()
    _save_state()
    return result


def _save_state():
    """Nach jeder Seite sichern: beim Programmende (atexit) ist Playwright schon beendet."""
    try:
        _context.storage_state(path=str(STATE))
    except Exception:
        pass


def blockers(visible):
    """Welche Sperr-Hinweise im sichtbaren Text stehen (leer = keine)."""
    low = visible.lower()
    return [m for m in BLOCKERS if m in low]


def close():
    """Cookies sichern, Browser beenden. Mehrfach aufrufbar."""
    global _pw, _browser, _context
    if _context is not None:
        _save_state()
    for stop in (_browser and _browser.close, _pw and _pw.stop):
        try:
            if stop:
                stop()
        except Exception:
            pass
    _pw = _browser = _context = None


def restore(state=STATE, sealed=SEALED):
    """Verschlüsselte Cookies auspacken. Klappt das nicht (kein Secret, Datei fehlt, falscher
    Schlüssel, kaputt), startet der Browser einfach ohne gespeicherten Zustand."""
    state.unlink(missing_ok=True)
    key = os.environ.get(KEY_ENV, "").strip()
    if not key or not sealed.exists():
        print(f"[Browser] ohne gespeicherte Cookies ({'kein ' + KEY_ENV if not key else 'noch keine Datei'})")
        return False
    import secret_box
    try:
        data = secret_box.unseal(key, sealed.read_text().strip(), SALT)
    except Exception as e:
        print(f"[Browser] Cookies nicht lesbar ({type(e).__name__}), starte ohne")
        return False
    state.write_text(json.dumps(data))
    print(f"[Browser] {len(data.get('cookies', []))} Cookies wiederhergestellt")
    return True


def store(state=STATE, sealed=SEALED):
    """Cookies verschlüsseln und die Klartext-Datei löschen, auch wenn das Verschlüsseln scheitert."""
    try:
        key = os.environ.get(KEY_ENV, "").strip()
        if not key or not state.exists():
            return False
        import secret_box
        data = json.loads(state.read_text())
        try:  # unverändert: Datei nicht anfassen, sonst gäbe es jedes Mal einen Commit (neue Nonce)
            if sealed.exists() and secret_box.unseal(key, sealed.read_text().strip(), SALT) == data:
                return False
        except Exception:
            pass
        sealed.write_text(secret_box.seal(key, data, SALT) + "\n")
        print(f"[Browser] {len(data.get('cookies', []))} Cookies verschlüsselt gespeichert")
        return True
    finally:
        state.unlink(missing_ok=True)


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "restore":
        restore()
    elif cmd == "store":
        store()
    else:
        sys.exit("python browser.py restore|store")
