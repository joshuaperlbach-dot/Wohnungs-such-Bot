"""Einmalig: Welche Bilder hat eine Berlinovo-Angebotsseite (ohne und mit Browser)? Nur öffentliche Bildadressen."""
import json
import re

import requests
from playwright.sync_api import sync_playwright

offers = json.load(open("docs/offers.json"))["offers"]
url = next(o["url"] for o in offers.values() if o.get("company") == "berlinovo")
print("Seite:", url)
raw = requests.get(url, headers={"User-Agent": "Mozilla/5.0 (privates Projekt)"}, timeout=20).text
imgs = sorted(set(re.findall(r'(?:src|href|data-src|srcset)="([^"]+\.(?:jpe?g|webp|png)[^"]*)"', raw)))
print("ohne Browser:", len(imgs))
for u in imgs:
    if "slider" not in u and "titel" not in u:
        print("  ", u[:150])
with sync_playwright() as p:
    b = p.chromium.launch()
    page = b.new_page(locale="de-DE")
    page.goto(url, wait_until="networkidle", timeout=60000)
    page.wait_for_timeout(3000)
    found = page.evaluate("""() => [...document.querySelectorAll('img, source, a')].map(e => [e.tagName,
        (e.currentSrc || e.src || e.href || e.srcset || ''), (e.alt || ''), (e.closest('[class]') || {}).className || ''])
        .filter(x => /\\.(jpe?g|webp|png)/i.test(x[1]))""")
    print("mit Browser:", len(found))
    for tag, src, alt, cls in found:
        if "slider" not in src and "titel" not in src:
            print("  ", tag, src[:140], "| alt:", alt[:30], "| in:", str(cls)[:40])
    b.close()
