"""Einmalig: Warum taucht ein Angebot nicht auf? ARG = Link zur Seite der Gesellschaft.
Zeigt die Eckdaten der Seite und ob/wie es auf inberlinwohnen steht (nur öffentliche Angebotsdaten)."""
import os
import re
import sys
from urllib.parse import unquote

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import browser  # noqa: E402
import ibw_bot  # noqa: E402
import wbm_bot  # noqa: E402

url = (os.environ.get("ARG") or "").strip()
obj = unquote(url.rstrip("/").rsplit("/", 1)[-1])
print("Objekt:", obj)
page = browser.get(url)
text = re.sub(r"\s+", " ", page.visible)
print("Seite:", page.status_code, "|", text[:200])
for key in ("Kaltmiete", "Warmmiete", "Gesamtmiete", "Zimmer", "Wohnfläche", "WBS", "Wohnberechtigungsschein", "Bezirk", "frei ab"):
    m = re.search(key + r".{0,60}", text, re.I)
    if m:
        print("  ", m.group(0))
found = None
for p in range(1, 25):
    resp = wbm_bot.HTTP.get(ibw_bot.URL, params={"page": p}, timeout=30)
    for l in ibw_bot.parse_page(resp.text):
        if obj.replace("/", "%2F") in (l.get("url") or "") or obj in unquote(l.get("url") or ""):
            found = l
            break
    if found:
        break
if not found:
    print("Nicht auf inberlinwohnen gefunden (erste 24 Seiten)")
else:
    l = found
    print("inberlinwohnen:", l["id"], l["address"], l["bezirk"], "| Preis", l["price"], "kalt", l["cold"], "| Zimmer", l["rooms"],
          "| WBS", l["wbs"], "| Bezirk passt", l["district"], "| Titel-WBS", ibw_bot.title_says_wbs(l["title"]))
    print("matches:", ibw_bot.matches(l), "| online seit", l["online_since"])
    r = ibw_bot.rated(l)
    print("Sterne:", r.stars, "| can_request:", ibw_bot.can_request(l, r))
