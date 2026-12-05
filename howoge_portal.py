#!/usr/bin/env python3
"""HOWOGE-Besichtigungstermin im Portal (easysquare) automatisch bestätigen.

Die HOWOGE lädt per Mail "Einladung Terminbuchung ..." ein: Der Termin muss innerhalb von 24 Stunden
im Portal bestätigt werden, sonst ist er weg. mail_check.py legt solche Einladungen in PENDING ab
(nur für diesen Lauf, nie im Repo). Dieses Skript meldet sich dann im echten Browser an, öffnet
"Termin buchen" und klickt den Bestätigen-Knopf. Absagen-Knöpfe werden nie angefasst.

Portal (Stand 05.12.2026): esq.howoge.de/meinehowoge, SAP-UI5-Oberfläche (lädt von sdk.openui5.org),
Anmeldung mit E-Mail und Passwort, kein Captcha.

Daten: E-Mail aus HOWOGE_EMAIL oder WBM_PERSON_JSON, Passwort aus dem Secret HOWOGE_PASSWORT.
Echt bestätigt wird nur mit WBM_SEND=1. Klappt etwas nicht, kommt eine Push-Meldung: dann selbst
bestätigen. Im Protokoll (öffentlich) stehen nie Zugangsdaten oder Werte.
"""
import json
import os
import re
from datetime import datetime

import browser
import offers
import wbm_bot

PENDING = browser.STATE.with_name(".howoge_termine.json")
PORTAL = "https://esq.howoge.de/meinehowoge/index.html"
BOOKING = PORTAL + "?deepjump=ESQ_IA%2fESQ_IA_APPO%2fESQ_IA_BOOK_AP"
LOGIN_BUTTON = "#easy-login"
EMAIL_FIELD = "input[name=login-user]"
PASSWORD_FIELD = "input[name=login-password]"
LOGIN_OK = "[id$='LoginOkBtn']"

# Knöpfe, die einen angebotenen Termin annehmen. Alles mit "absagen" o.ä. bleibt tabu.
CONFIRM = re.compile(r"^\s*(termin\s+)?(bestätigen|buchen|annehmen|zusagen)\s*$|^\s*termin\s+(bestätigen|buchen|annehmen)",
                     re.I)
NEVER = re.compile(r"absag|ablehn|stornier|löschen|abbrechen|nicht wahrnehmen", re.I)
# Rückfrage nach dem Klick ("Möchten Sie den Termin verbindlich buchen?")
DIALOG_OK = re.compile(r"^\s*(ja|ok|bestätigen|buchen|verbindlich buchen)\s*$", re.I)
SUCCESS = re.compile(r"erfolgreich|gebucht|bestätigt|wir freuen uns auf", re.I)
LOGIN_FAILED = re.compile(r"falsch|ungültig|nicht korrekt|gesperrt|fehlgeschlagen", re.I)
WAIT_MS = 30_000


def buttons(page):
    """Sichtbare Knöpfe mit Beschriftung (UI5 schreibt den Text in <bdi>)."""
    out = []
    for b in page.locator("button:visible").all():
        try:
            text = (b.inner_text() or "").strip()
        except Exception:
            continue
        if text:
            out.append((text, b))
    return out


def login(page, mail, password):
    """Anmelden. Gibt None zurück, wenn es geklappt hat, sonst den Grund."""
    page.goto(BOOKING, wait_until="domcontentloaded", timeout=WAIT_MS)
    page.locator(LOGIN_BUTTON).wait_for(timeout=WAIT_MS)
    page.click(LOGIN_BUTTON)
    page.locator(EMAIL_FIELD).wait_for(timeout=WAIT_MS)
    page.fill(EMAIL_FIELD, mail)
    page.fill(PASSWORD_FIELD, password)
    page.click(LOGIN_OK)
    for _ in range(40):  # bis zu 20 s
        page.wait_for_timeout(500)
        if not page.locator(PASSWORD_FIELD).is_visible():
            return None
    if LOGIN_FAILED.search(page.inner_text("body")):
        return "Anmeldung abgelehnt (Passwort prüfen)"
    return "Anmeldung hängt"


def confirm_buttons(page):
    return [(t, b) for t, b in buttons(page) if CONFIRM.search(t) and not NEVER.search(t)]


def open_booking(page):
    """Nach der Anmeldung die Seite "Termin buchen" öffnen und warten, bis sie steht."""
    if "ESQ_IA_BOOK_AP" not in page.url:
        page.goto(BOOKING, wait_until="domcontentloaded", timeout=WAIT_MS)
    for _ in range(30):  # bis zu 15 s auf die Termine warten
        page.wait_for_timeout(500)
        if confirm_buttons(page):
            break


def confirm(page, count, send):
    """Bis zu count angebotene Termine annehmen. Gibt (status, info) zurück."""
    open_booking(page)
    found = confirm_buttons(page)
    if not found:
        labels = sorted({t[:30] for t, _ in buttons(page)})
        return "fehler", "kein Bestätigen-Knopf gefunden (Knöpfe: " + ", ".join(labels[:8]) + ")"
    if not send:
        return "trockenlauf", f"{len(found)} Termin(e) zum Bestätigen gefunden, nichts geklickt"
    done = 0
    for _ in range(count):
        found = confirm_buttons(page)
        if not found:
            break
        found[0][1].click(timeout=10_000)
        page.wait_for_timeout(1_500)
        ok = [b for t, b in buttons(page) if DIALOG_OK.search(t) and not NEVER.search(t)]
        if ok:
            ok[-1].click(timeout=10_000)  # Rückfrage: der Bestätigen-Knopf steht im Dialog rechts
        for _ in range(20):
            page.wait_for_timeout(500)
            if SUCCESS.search(page.inner_text("body")):
                break
        done += 1
    if SUCCESS.search(page.inner_text("body")):
        return "gesendet", f"{done} Termin(e) bestätigt"
    return "unklar", f"{done}x geklickt, keine Bestätigung erkannt; Mail der HOWOGE abwarten"


def run(pending, mail, password, send):
    page, clicked = None, False
    try:
        page = browser.new_page()
        why = login(page, mail, password)
        if why:
            return "fehler", why
        clicked = send
        return confirm(page, len(pending), send)
    except Exception as e:
        return ("unklar" if clicked else "fehler"), type(e).__name__
    finally:
        if page is not None:
            page.close()


def main():
    if not PENDING.exists():
        return
    pending = json.loads(PENDING.read_text())
    PENDING.unlink()
    where = ", ".join(p.get("where") or "?" for p in pending)
    person, _ = wbm_bot.load_person()
    mail = os.environ.get("HOWOGE_EMAIL", "").strip() or person.get("email")
    password = os.environ.get("HOWOGE_PASSWORT", "")
    send = os.environ.get("WBM_SEND") == "1"
    if not mail or not password:
        print("[HOWOGE-Portal] HOWOGE_PASSWORT fehlt, Termin nicht bestätigt")
        return  # die Einladung wurde schon als Push gemeldet
    status, info = run(pending, mail, password, send)
    browser.close()
    print(f"[HOWOGE-Portal] {status} ({info})")
    if status == "gesendet":
        store = offers.load()
        for p in pending:
            o = store["offers"].get(p.get("key") or "")
            if o:
                o["confirm"] = "termin_bestaetigt"
        offers.save(store, datetime.now(wbm_bot.TZ))
        wbm_bot.notify(f"HOWOGE-Termin bestätigt: {where}\nDer Bot hat den Termin im Portal angenommen. "
                       "Ausweis mitnehmen!")
    elif status != "trockenlauf":
        wbm_bot.notify(f"HOWOGE-Termin NICHT automatisch bestätigt: {where}\n{info}. Bitte innerhalb von "
                       "24 Stunden selbst im Portal bestätigen!", urgent=True)


if __name__ == "__main__":
    main()
