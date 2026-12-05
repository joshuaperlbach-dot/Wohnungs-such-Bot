#!/usr/bin/env python3
"""Einmaliges Werkzeug: Gewobag-Angebotsseite laden, Bewerbungsformular öffnen und nur beobachten.

Protokolliert: HTTP-Status der Seite und des Formular-Rahmens, ob das Formular erscheint, welche
Skripte nachgeladen werden (vor und nach dem Öffnen), Captcha-Spuren, Sperr-Hinweise.

Fasst NICHTS im Formular an: kein Feld wird ausgefüllt, nichts abgeschickt. Geklickt wird nur:
1. im Cookie-Banner (Borlabs) "Speichern wie ausgewählt" = nur notwendige Cookies, falls es da ist
   (es liegt über der Seite und fängt sonst jeden Klick ab),
2. "Anfrage senden" (Klasse rental-contact) auf der Hauptseite. Der liegt außerhalb jedes <form>
   und klappt nur das Formular auf (Wohnungshelden-Rahmen); das Skript prüft das vor dem Klick.
Werte und persönliche Daten werden nie ausgegeben: das Protokoll des Repos ist öffentlich.

Eigene URL statt Suche: GEWOBAG_URL=https://... python tools/gewobag_formular_ansehen.py
"""
import os
import re
import sys
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import browser  # noqa: E402
from degewo_ansehen import offer_url  # noqa: E402

OPENER = "button.rental-contact"
COOKIE_BOX = "#BorlabsCookieBox"
COOKIE_ESSENTIAL = "Speichern wie ausgewählt"  # Voreinstellung: nur notwendige Cookies
FORM_FRAME = re.compile(r"wohnungshelden\.de/public/listings/.+/applica")
CAPTCHA = re.compile(r"captcha|frcapi|friendly|turnstile|hcaptcha|recaptcha", re.I)

# Formular-Rahmen nur ansehen: Anzahl Felder, Beschriftung der Knöpfe, Captcha-Elemente. Keine Werte.
FRAME_INFO = """() => ({
  forms: document.querySelectorAll('form').length,
  fields: [...document.querySelectorAll('input, select, textarea')].filter(e => e.type !== 'hidden').length,
  visible_fields: [...document.querySelectorAll('input, select, textarea')]
      .filter(e => e.type !== 'hidden' && (e.offsetWidth || e.offsetHeight)).length,
  buttons: [...document.querySelectorAll('button, [type=submit]')].map(b => (b.innerText || b.value || '').trim())
      .filter(Boolean).slice(0, 10),
  captcha: [...document.querySelectorAll('[class*=captcha i], [id*=captcha i], .frc-captcha, .g-recaptcha, .h-captcha, .cf-turnstile')]
      .map(e => (e.className || e.id).toString().slice(0, 60)).slice(0, 5),
})"""


def host(url):
    return urlsplit(url).netloc


def main():
    url = os.environ.get("GEWOBAG_URL") or offer_url("gewobag")
    if not url:
        sys.exit("Keine Gewobag-Angebotsseite gefunden.")

    scripts, failed, docs = [], [], {}
    phase = ["laden"]
    page = browser.new_page()
    page.on("request", lambda r: r.resource_type == "script" and scripts.append((phase[0], r.url, host(r.frame.url))))
    page.on("requestfailed", lambda r: failed.append((r.resource_type, r.url, r.failure)))
    page.on("response", lambda r: r.request.resource_type == "document" and docs.setdefault(r.url, r.status))

    print(f"URL:       {url}")
    resp = page.goto(url, wait_until="domcontentloaded", timeout=30_000)
    try:
        page.wait_for_load_state("networkidle", timeout=8_000)
    except Exception:
        pass
    visible = page.inner_text("body")
    print(f"Status:    {resp.status if resp else '?'}  ->  {page.url}")
    print(f"Sperr-Hinweise: {', '.join(browser.blockers(visible)) or 'keine'}")

    def form_state(label):
        frame = next((f for f in page.frames if FORM_FRAME.search(f.url)), None)
        box = page.locator("iframe[src*='wohnungshelden']").first
        shown = box.count() > 0 and box.is_visible()
        print(f"\n[{label}] Formular-Rahmen: {'vorhanden' if frame else 'fehlt'}, "
              f"{'sichtbar' if shown else 'nicht sichtbar'}")
        if frame:
            print(f"   Rahmen-Status: {docs.get(frame.url, '?')}  ({host(frame.url)})")
            try:
                info = frame.evaluate(FRAME_INFO)
                print(f"   Formulare: {info['forms']}, Felder: {info['fields']} (sichtbar {info['visible_fields']})")
                print(f"   Knöpfe im Formular: {info['buttons']}")
                print(f"   Captcha-Elemente: {info['captcha'] or 'keine'}")
            except Exception as e:
                print(f"   Rahmen nicht lesbar: {type(e).__name__}")
        return shown

    form_state("vor dem Öffnen")

    essential = page.locator(COOKIE_BOX).get_by_role("button", name=COOKIE_ESSENTIAL, exact=True)
    if essential.count() and essential.first.is_visible():
        essential.first.click(timeout=5_000)
        page.wait_for_timeout(1_000)
        print(f"\nCookie-Banner: '{COOKIE_ESSENTIAL}' geklickt (nur notwendige Cookies)")
    else:
        print("\nCookie-Banner: keins sichtbar (Einwilligung schon gespeichert?)")

    opener = page.locator(OPENER).first
    if opener.count() == 0:
        print(f"\nKein Öffnen-Knopf ({OPENER}) gefunden, Seite hat sich geändert. Nichts geklickt.")
    elif opener.evaluate("b => !!b.closest('form')"):
        print(f"\nÖffnen-Knopf liegt in einem <form>: könnte absenden. Sicherheitshalber nicht geklickt.")
    else:
        print(f"\nKlicke '{opener.inner_text().strip()}' ({OPENER}, außerhalb jedes Formulars)")
        phase[0] = "nach Klick"
        opener.click(timeout=5_000)
        page.wait_for_timeout(6_000)
        form_state("nach dem Öffnen")

    print("\nNachgeladene Skripte (nach Host):")
    for (ph, h), n in sorted(Counter((ph, host(u)) for ph, u, _ in scripts).items()):
        print(f"   [{ph}] {h}: {n}")
    if not any(ph == "nach Klick" for ph, _, _ in scripts):
        print("   [nach Klick] keine: das Formular ist schon beim Laden fertig, der Klick blendet es nur ein")
    caps = sorted({f"{u.split('?')[0]}  (geladen von {fr})" for _, u, fr in scripts if CAPTCHA.search(u)})
    print("Captcha-Skripte:", *(caps or ["keine"]), sep="\n   ")
    if failed:
        print("\nNicht geladen (in der Test-Umgebung oft nur gesperrte Fremd-Hosts):")
        for (kind, h, why), n in sorted(Counter((k, host(u), w) for k, u, w in failed).items()):
            print(f"   {kind:<10} {h}: {why} ×{n}")

    page.close()
    browser.close()


if __name__ == "__main__":
    main()
