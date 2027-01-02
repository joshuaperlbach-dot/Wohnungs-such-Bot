"""Einmalig: Bilder einer HOWOGE-Angebotsseite mit alt-Text (nur öffentliche Bildangaben)."""
import json
import re

import requests
from bs4 import BeautifulSoup

offers = json.load(open("docs/offers.json"))["offers"]
urls = [o["url"] for o in offers.values() if o.get("company") == "howoge" and not o.get("gone")][:3]
for url in urls:
    r = requests.get(url, headers={"User-Agent": "Mozilla/5.0 (privates Projekt)"}, timeout=20)
    print("Seite:", url, r.status_code)
    for img in BeautifulSoup(r.text, "html.parser").find_all(["img", "source"]):
        src = img.get("data-src") or img.get("src") or img.get("srcset") or ""
        if re.search(r"\.(jpe?g|webp|png)", src, re.I):
            print("  ", src.split(",")[0][-90:], "| alt:", (img.get("alt") or "")[:60], "| title:", (img.get("title") or "")[:40])
