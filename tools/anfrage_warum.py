"""Einmalig: Warum hat ibw_bot ein Angebot nicht angefragt? Zeigt nur Ja/Nein je Bedingung, keine persönlichen Daten.
ARG: inberlinwohnen-IDs, mit Komma getrennt."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ibw_bot  # noqa: E402
import wbm_bot  # noqa: E402

ids = {i.strip() for i in (os.environ.get("ARG") or "").split(",") if i.strip()}
found = {}
for page in range(1, 6):
    resp = wbm_bot.HTTP.get(ibw_bot.URL, params={"page": page}, timeout=30)
    for l in ibw_bot.parse_page(resp.text):
        if str(l["id"]) in ids:
            found[str(l["id"])] = l
cap = wbm_bot.send_cap()
for i in sorted(ids):
    l = found.get(i)
    if not l:
        print(i, "nicht mehr auf den ersten 5 Seiten")
        continue
    r = ibw_bot.rated(l)
    print(i, l["company"], "| Bezirk passt:", l["district"], "| WBS:", l["wbs"], "| Zimmer:", l["rooms"],
          "| Sterne:", r.stars, "| Sender da:", l["company"] in ibw_bot.SENDERS,
          "| can_request:", ibw_bot.can_request(l, r), "| über Mietgrenze:", cap is not None and l["price"] > cap,
          "| Mietgrenze gesetzt:", cap is not None)
