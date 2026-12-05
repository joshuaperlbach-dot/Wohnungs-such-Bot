#!/usr/bin/env python3
"""Einmaliges Werkzeug: holt über inberlinwohnen eine echte degewo-Angebotsseite und lädt sie im
echten Browser (browser.py). Gibt nur HTTP-Status, End-URL, die ersten 300 Zeichen Text und
gefundene Sperr-Hinweise aus. Schickt NICHTS ab.

Eigene URL statt Suche: DEGEWO_URL=https://... python tools/degewo_ansehen.py
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import browser  # noqa: E402
import ibw_bot  # noqa: E402


def offer_url(company, max_pages=5):
    """Erste Angebots-URL der Gesellschaft auf inberlinwohnen (company wie in ibw_bot, z.B. "degewo")."""
    for page in range(1, max_pages + 1):
        resp = browser.get(ibw_bot.URL, params={"page": page}, timeout=30)
        print(f"[inberlinwohnen] Seite {page}: HTTP {resp.status_code}, Sperr-Hinweise: "
              f"{browser.blockers(resp.visible) or 'keine'}")
        listings = ibw_bot.parse_page(resp.text)
        if not listings:
            return None
        for l in listings:
            if l["company"] == company and ibw_bot.safe_url(l["url"]):
                return l["url"]
    return None


def main():
    url = os.environ.get("DEGEWO_URL") or offer_url("degewo")
    if not url:
        sys.exit("Keine degewo-Angebotsseite gefunden.")
    resp = browser.get(url, timeout=30)
    blocked = browser.blockers(resp.visible)
    print(f"\nURL:      {url}\nEnd-URL:  {resp.url}\nStatus:   {resp.status_code}\n"
          f"Text:     {len(resp.visible)} Zeichen\n\n--- erste 300 Zeichen ---\n{resp.visible[:300]}\n"
          f"-------------------------\n")
    print("Sperr-Hinweise:", ", ".join(blocked) if blocked else "keine")
    browser.close()
    return 0 if resp.status_code == 200 and not blocked else 2


if __name__ == "__main__":
    sys.exit(main())
