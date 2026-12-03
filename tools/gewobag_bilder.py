"""Einmalig: Wo stehen Fotos, Lageplan und Werbetafel auf einer Gewobag-Angebotsseite? (nur öffentliche Bildangaben)"""
import json

import requests
from bs4 import BeautifulSoup

offers = json.load(open("docs/offers.json"))["offers"]
urls = [o["url"] for o in offers.values() if o.get("company") == "gewobag" and not o.get("requested")][:3]
for url in urls:
    r = requests.get(url, headers={"User-Agent": "Mozilla/5.0 (privates Projekt)"}, timeout=20)
    print("Seite:", url, r.status_code)
    soup = BeautifulSoup(r.text, "html.parser")
    for img in soup.find_all("img"):
        src = img.get("data-src") or img.get("src") or ""
        if "gewo-immo-media" not in src and "uploads" not in src:
            continue
        chain = []
        for p in img.parents:
            if p.name in ("body", "html", None):
                break
            c = " ".join(p.get("class") or [])
            if c or p.get("id"):
                chain.append(f"{p.name}.{c[:30]}#{p.get('id') or ''}")
            if len(chain) >= 4:
                break
        head = img.find_previous(["h2", "h3", "h4"])
        print(f"  {src.rsplit('/', 1)[-1][:50]} | alt={img.get('alt', '')[:40]!r} | vor: {head.get_text(strip=True)[:30] if head else ''} | {' < '.join(chain)}")
