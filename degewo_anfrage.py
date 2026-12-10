"""Anfrage bei der degewo über das Formular auf der Angebotsseite, im echten Browser.

Aufbau (Stand 05.12.2026): Das Formular steckt im zugeklappten Bereich "Vermietung" (<details>)
auf der Angebotsseite: Vorname, Nachname, E-Mail, Telefon, Anmerkungen. Dazu ein verstecktes
Lockfeld (bleibt leer) und Friendly Captcha v2. Das ist kein Rätsel: Sobald man ins Formular
klickt, rechnet der Browser selbst 15 bis 20 Sekunden lang eine Aufgabe aus. Der Bot wartet nur
darauf; er löst nichts selbst und nutzt keinen fremden Dienst.

Danach schickt die degewo per Mail einen Link zu einem zweiten Formular; das füllt degewo_form.py
aus (mail_check.py legt den Link ab). Im Protokoll (öffentlich) stehen nie Werte.
"""
import os
import re

import browser
from degewo_form import SUCCESS
from wohnungshelden import MESSAGE, REJECTED

FIELD = "form input[name$='[{}]'], form textarea[name$='[{}]']"
SOLVED = """() => { const s = document.querySelector('input[name=frc-captcha-response], input[name=frc-captcha-solution]');
  return s ? s.value : null; }"""
CAPTCHA_WAIT_S = 90  # 10.12.2026: 60 s reichten auf GitHub nicht immer
NO_FORM = "kein Anfrageformular (evtl. schon vergeben)"
CAPTCHA_SLOW = f"Captcha nach {CAPTCHA_WAIT_S} s nicht fertig, wird beim nächsten Lauf nochmal versucht"
FORM_RETRIES = 3
FORM_WAIT_MS = 8_000


def send_request(listing, person, send):
    """Wie howoge.send_request: gibt (status, info) zurück. Ohne send nur ausfüllen (Trockenlauf)."""
    values = {"firstname": person.get("vorname"), "lastname": person.get("name"),
              "email": person.get("email"), "telephone": person.get("telefon")}
    missing = [k for k, v in values.items() if not v]
    if missing:
        return "fehler", "Angabe fehlt in den Secrets: " + ", ".join(missing)
    values["notes"] = os.environ.get("ANFRAGE_TEXT") or MESSAGE
    page, clicked = None, False
    try:
        page = browser.new_page()
        resp = page.goto(listing["url"].split("#")[0], wait_until="domcontentloaded", timeout=30_000)
        if resp and resp.status >= 400:
            return "fehler", f"HTTP {resp.status}"
        page.wait_for_timeout(3_000)
        first = page.locator(FIELD.format("firstname", "firstname")).first
        # degewo schaltet das Formular manchmal erst kurz nach dem Erscheinen auf inberlinwohnen frei
        # (10.12.2026 Am Straßenbahnhof 30): ein paar Mal neu laden
        for _ in range(FORM_RETRIES):
            if first.count():
                break
            page.wait_for_timeout(FORM_WAIT_MS)
            page.reload(wait_until="domcontentloaded", timeout=30_000)
            page.wait_for_timeout(2_000)
        if first.count() == 0:
            return "fehler", NO_FORM
        if not first.is_visible():  # Bereich "Vermietung" aufklappen
            summary = first.locator("xpath=ancestor::details[1]/summary")
            if summary.count():
                summary.first.scroll_into_view_if_needed()
                summary.first.click()
                page.wait_for_timeout(1_000)
        if not first.is_visible():
            return "fehler", "Formular lässt sich nicht aufklappen"
        form = first.locator("xpath=ancestor::form[1]")
        if form.locator(".frc-captcha").count() == 0 and re.search(r"captcha", form.inner_html(), re.I):
            return "fehler", "anderes Captcha als erwartet, bitte selbst anfragen"
        for name, value in values.items():
            box = page.locator(FIELD.format(name, name)).first
            if box.count() == 0:
                return "fehler", f"Feld {name} fehlt, Formular geändert"
            box.fill(value)  # der Klick ins Formular startet auch das Captcha
        for _ in range(CAPTCHA_WAIT_S * 2):
            solution = page.evaluate(SOLVED) or ""
            if len(solution) > 40:
                break
            if re.search(r"error|fail", solution, re.I):
                return "fehler", "Captcha meldet Fehler, bitte selbst anfragen"
            page.wait_for_timeout(500)
        else:
            return "fehler", CAPTCHA_SLOW
        if not send:
            return "trockenlauf", "ausgefüllt, Captcha fertig, nichts gesendet"
        button = form.locator("button[type=submit], input[type=submit]").first
        if button.count() == 0:
            return "fehler", "kein Absende-Knopf gefunden"
        clicked = True  # ab hier kann die Anfrage angekommen sein
        button.click(timeout=10_000)
        for _ in range(30):  # bis zu 15 s auf eine Antwort warten
            page.wait_for_timeout(500)
            text = page.inner_text("body")
            if SUCCESS.search(text):
                return "gesendet", "Bestätigung auf der Seite"
            if REJECTED.search(text) and page.locator(FIELD.format("firstname", "firstname")).count():
                return "fehler", "Formular nicht angenommen (evtl. Captcha)"
        return "unklar", "abgeschickt, keine Bestätigung erkannt; wartet auf die Mail"
    except Exception as e:
        return ("unklar" if clicked else "fehler"), type(e).__name__
    finally:
        if page is not None:
            page.close()
