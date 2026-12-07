"""Einmalig: Hat eine Gewobag-Angebotsseite den Knopf "Anfrage senden"? (öffentliche Seite, keine persönlichen Daten)"""
import os

from playwright.sync_api import sync_playwright

url = os.environ.get("ARG") or "https://www.gewobag.de/fuer-mietinteressentinnen/mietangebote/1000-00262-0501-0131"
with sync_playwright() as p:
    b = p.chromium.launch()
    page = b.new_page(locale="de-DE")
    resp = page.goto(url, wait_until="domcontentloaded", timeout=30000)
    print("Status", resp.status if resp else None, "Titel", page.title(), "Adresse", page.url)
    for t in (3, 10):
        page.wait_for_timeout(3000 if t == 3 else 7000)
        print(f"nach {t}s: button.rental-contact =", page.locator("button.rental-contact").count())
    print("Knöpfe/Links mit 'Anfrage':")
    for el in page.locator("button, a").all()[:400]:
        try:
            txt = (el.inner_text() or "").strip()
        except Exception:
            continue
        if "nfrage" in txt or "ontakt" in txt:
            print("  ", el.evaluate("e => e.tagName + '.' + e.className"), "|", txt[:60], "| sichtbar:", el.is_visible())
    print("Hinweise:", [s for s in ("vermietet", "nicht mehr verfügbar", "reserviert", "Angebot ist leider") if s in page.inner_text("body")])
    b.close()
