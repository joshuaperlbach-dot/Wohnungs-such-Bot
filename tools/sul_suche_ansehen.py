"""Einmalig: Wie lädt stadtundland.de/wohnungssuche seine Angebote? Zeigt JSON-Abrufe (Adresse, Größe,
Schlüssel) und den Anfang der Antwort. Nur öffentliche Angebotsdaten."""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import browser  # noqa: E402

seen = []


def on_response(r):
    ct = r.headers.get("content-type", "")
    if r.request.resource_type in ("xhr", "fetch") or "json" in ct:
        try:
            body = r.text()
        except Exception:
            body = ""
        seen.append((r.request.method, r.status, r.url, ct, body))
        if r.request.method == "POST":
            print("POST-Daten:", r.url, (r.request.post_data or "")[:500], "| Kopf:",
                  {k: v for k, v in r.request.headers.items() if k.lower() in ("content-type", "x-api-key", "authorization", "origin")})


page = browser.new_page()
page.on("response", on_response)
page.goto("https://www.stadtundland.de/wohnungssuche", wait_until="networkidle", timeout=60000)
page.wait_for_timeout(5000)
links = page.evaluate("() => [...new Set([...document.querySelectorAll('a[href*=\"wohnungssuche/\"]')].map(a => a.href))].slice(0, 15)")
print("Links auf Angebote:", len(links))
for l in links:
    print("  ", l)
print("Text:", re.sub(r"\s+", " ", page.inner_text("body"))[:600])
for m, s, u, ct, body in seen:
    print("==", m, s, u[:200], ct[:40], len(body))
    if body[:1] in "[{":
        try:
            d = json.loads(body)
            print("   Schlüssel:", list(d)[:20] if isinstance(d, dict) else f"Liste mit {len(d)}")
        except Exception:
            pass
        print("   ", body[:300].replace("\n", " "))
        try:
            d = json.loads(body)
            if isinstance(d, dict) and "data" in d:
                print("   Anzahl:", d.get("count"), "| Bezirke/PLZ:", sorted({(x["address"]["postal_code"], x["address"].get("precinct")) for x in d["data"]}))
        except Exception:
            pass
