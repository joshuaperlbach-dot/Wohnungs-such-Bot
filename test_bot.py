import json
import os

os.environ.setdefault("SUL_SOURCE", "0")  # Tests ohne echte Stadt-und-Land-Abfrage
import re
import tempfile
from pathlib import Path
from unittest import mock

import offers
import rating
import wbm_bot
import browser



def _browser_get(url, **kw):
    """Tests starten keinen echten Browser: browser.get geht über das in jedem Test gemockte HTTP.get."""
    r = wbm_bot.HTTP.get(url, **kw)
    return browser.Page(r.status_code, r.text, url, r.text)


browser.get = _browser_get


def _no_browser():
    raise RuntimeError("Tests öffnen keinen echten Browser")


browser.new_page = _no_browser  # Formular-Absender (Gewobag, degewo ...) laufen in Tests nie echt

offers.FILE = Path(tempfile.mkdtemp()) / "offers.json"  # Tests schreiben nie in die echte Liste
offers.PHOTO_DIR = offers.FILE.parent / "img"  # ... und löschen nie die echten gesicherten Fotos

from wbm_bot import parse_listings, matches, matches_strict, build_payload, send_request

P = "tx_powermail_pi1[field]"


def card(slug, title, price, size, rooms, feats="", d="Mitte"):
    return f"""<div class="card"><span class="ort">{d}</span><a href="https://www.wbm.de/wohnungen-berlin/angebote/details/{slug}/" title="Details">{title}</a>
    <ul><li>{price} € Warmmiete</li><li>{size} m² Größe</li><li>{rooms} Zimmer</li>{feats}</ul></div>"""


LIST_HTML = "<div class='list'>" + "".join([
    card("a", "Kompakte 1-Zimmer-Wohnung in Spandau, nahe Mitte", "855,38", "48,19", 1, d="Spandau"),
    card("b", "Zentrale 1-Zimmer in Mitte", "1.254,62", "46,16", 1),
    card("c", "WBS 160 - Lichtdurchflutete 3 Zimmer mit Balkon", "1.112,13", "71,75", 3, "<li>WBS</li>"),
    card("d", "2-Zimmer WBS 100", "480,00", "52", 2, "<li>WBS</li>"),
    card("e", "Schöne 2 Zimmer", "940,00", "60", 2),
    card("f", "Helle 1 Zimmer", "700,00", "40", 1, d="Neukölln"),
    card("h", "1 Zimmer unbekannter Ort", "600,00", "35", 1, d="Irgendwo"),
]) + "</div>"

# Nachbau des Powermail-Formulars (Feldnamen aus der echten Seite ausgelesen)
FORM_HTML = f"""<form method="post" action="/wohnungen-berlin/angebote/details/" enctype="multipart/form-data">
<input type="hidden" name="tx_powermail_pi1[__trustedProperties]" value="TOKEN123">
<input type="hidden" name="tx_powermail_pi1[field][objekt]" value="OBJ-42">
<input type="hidden" name="tx_powermail_pi1[mail][form]" value="7">
<input type="radio" name="{P}[wbsvorhanden]" value="1"><input type="radio" name="{P}[wbsvorhanden]" value="0">
<select name="{P}[wbszimmeranzahl]"><option value="">-</option><option value="1">1</option></select>
<input type="checkbox" name="{P}[wbsmitbesonderemwohnbedarf][]" value="x">
<select name="{P}[anrede]"><option>Frau</option><option>Herr</option><option>Offen</option></select>
<input type="text" name="{P}[name]"><input type="text" name="{P}[vorname]">
<input type="text" name="{P}[strasse]"><input type="text" name="{P}[plz]"><input type="text" name="{P}[ort]">
<input type="text" name="{P}[e_mail]"><input type="text" name="{P}[telefon]">
<input type="hidden" name="{P}[datenschutzhinweis]" value="">
<input type="checkbox" name="{P}[datenschutzhinweis][]" value="1">
<input type="text" name="{P}[__hp]">
<input type="submit" value="Anfrage absenden"></form>"""

PERSON = dict(anrede="Herr", name="Mustermann", vorname="Max", strasse="Teststr. 1",
              plz="10115", ort="Berlin", email="max@example.com", telefon="0123")


def test_listings_and_filter():
    ls = parse_listings(LIST_HTML)
    assert len(ls) == 7, len(ls)
    hits = [l["url"].split("/")[-2] for l in ls if matches(l)]
    assert hits == ["e", "f", "h"], hits  # a (Spandau) raus, h (Bezirk unklar) nur melden
    assert [l["url"].split("/")[-2] for l in ls if matches_strict(l)] == ["e", "f"]
    # unklare Daten: melden ja, automatisch senden nein
    unklar = {"price": None, "rooms": 1, "wbs": False, "district": True}
    assert matches(unklar) and not matches_strict(unklar)


def test_payload():
    from bs4 import BeautifulSoup
    form = BeautifulSoup(FORM_HTML, "html.parser").form
    d = build_payload(form, PERSON)
    assert d["tx_powermail_pi1[__trustedProperties]"] == "TOKEN123"
    assert d["tx_powermail_pi1[field][objekt]"] == "OBJ-42"
    assert d[f"{P}[wbsvorhanden]"] == "0"
    assert d[f"{P}[anrede]"] == "Herr"
    assert d[f"{P}[datenschutzhinweis][]"] == "1"
    assert d[f"{P}[__hp]"] == ""
    assert d[f"{P}[e_mail]"] == "max@example.com"
    assert f"{P}[wbsmitbesonderemwohnbedarf][]" not in d  # nicht angehakt


def fake_get(url, **kw):
    return mock.Mock(text=FORM_HTML, status_code=200)


def test_dry_run_sends_nothing():
    l = {"url": "https://www.wbm.de/wohnungen-berlin/angebote/details/a/"}
    with mock.patch("wbm_bot.HTTP.get", fake_get), mock.patch("wbm_bot.HTTP.post") as post:
        status, _ = send_request(l, PERSON, send=False)
    assert status == "trockenlauf"
    post.assert_not_called()


def test_send_posts_once_and_detects_success():
    l = {"url": "https://www.wbm.de/wohnungen-berlin/angebote/details/a/"}
    ok = mock.Mock(status_code=200, text="<p>Vielen Dank für Ihre Anfrage</p>")
    with mock.patch("wbm_bot.HTTP.get", fake_get), mock.patch("wbm_bot.HTTP.post", return_value=ok) as post:
        status, _ = send_request(l, PERSON, send=True)
    assert status == "gesendet"
    assert post.call_count == 1
    assert post.call_args[0][0] == "https://www.wbm.de/wohnungen-berlin/angebote/details/"
    assert post.call_args[1]["headers"]["Referer"] == l["url"]
    # multipart wie im Browser, mit allen Feldern
    files = post.call_args[1]["files"]
    assert files[f"{P}[e_mail]"] == (None, "max@example.com") and "data" not in post.call_args[1]


def test_rating_parsing_and_score():
    import rating
    assert rating.parse_size("Warmmiete 46,16 m² Größe") == 46.16
    assert rating.parse_size("98,77 m²") == 98.77
    f = rating.parse_features("Bad mit Dusche Aufzug Neubau Balkon")
    assert f == {"balkon": True, "garten": False, "aufzug": True}
    assert rating.parse_features("Wohnung mit Garten")["garten"]
    assert rating.parse_features("EG mit Mietergarten")["garten"]
    assert rating.parse_features("Wohnung mit Gartenanteil")["garten"]
    for kein_garten in ("Tiergarten 2 Zimmer", "Kindergarten nebenan", "Gartenstraße 5, 10115 Berlin"):
        assert not rating.parse_features(kein_garten)["garten"], kein_garten
    assert rating.parse_floor("Wohnung im 3. OG mit Blick") == 3
    assert rating.parse_floor("Lage: Erdgeschoss") == 0
    assert rating.parse_floor("nichts dazu") is None
    # Feld im Exposé geht vor ("EG" kann sonst irgendwo auf der Seite stehen)
    assert rating.parse_floor("Größe: ca. 71.75 m² Etage: 4 Objektnummer EG") == 4
    assert rating.parse_floor("Etage: EG Objektnummer") == 0
    assert rating.parse_floor("Etage: DG Objektnummer") is None
    # S-Bahn-Ring ohne Netz: Kreuzberg und Alexanderplatz drinnen (auch weit weg von jedem Ring-Halt),
    # Pankow knapp draußen, Buckow, Neu-Hohenschönhausen und Spandau weit draußen
    assert rating.ring_outside_km((52.5005, 13.4290)) == 0.0  # Muskauer Straße, Kreuzberg
    assert rating.ring_outside_km((52.5219, 13.4132)) == 0.0  # Alexanderplatz
    assert rating.ring_outside_km((52.5466, 13.4037)) == 0.0  # Prenzlauer Berg, Gaudystraße
    assert 1.0 < rating.ring_outside_km((52.5700, 13.4130)) < 3.0  # Pankow, Damerowstraße
    assert rating.ring_outside_km((52.4180, 13.4450)) > rating.FAR_OUT_KM  # Buckow, Sandsteinweg
    assert rating.ring_outside_km((52.5680, 13.5000)) > rating.FAR_OUT_KM  # Neu-Hohenschönhausen
    assert rating.ring_outside_km((52.5350, 13.2000)) > rating.FAR_OUT_KM  # Spandau
    # Weit draußen höchstens 2 Sterne, auch wenn sonst alles passt
    feats = {"balkon": True, "garten": False, "aufzug": True}
    near = rating.rate(650, 60, 2, feats, (52.5005, 13.4290), 2)
    far = rating.rate(650, 60, 2, feats, (52.4180, 13.4450), 2)
    assert near.stars >= 4 and "innerhalb S-Bahn-Ring" in near[1], near
    assert far.stars <= 2 and "außerhalb S-Bahn-Ring (weit draußen)" in far[1], far
    assert len(rating.RINGBAHN) == 27
    assert wbm_bot.parse_rooms("Helle 2,5 Zimmer") == 2.5 and wbm_bot.parse_rooms("3 Zimmer mit Balkon 2 Zimmer") == 2
    assert wbm_bot.parse_cold_rent("<p>Mietkosten Nettokaltmiete 1.074,60 EUR Nebenkosten</p>") == 1074.60
    assert wbm_bot.parse_cold_rent("<p>nichts</p>") is None
    ok = {"price": 940.0, "rooms": 2, "wbs": False, "district": True}
    assert matches_strict(ok) and matches({**ok, "cold": 880.0}) and not matches({**ok, "cold": 910.0})
    c = rating.address_candidates("Helle Wohnung Bernauer Strasse 29, 10115 Berlin")
    assert c[0].endswith("10115 Berlin") and "29" in c[0] and c[-1] == "10115 Berlin", c
    kein = {"balkon": False, "garten": False, "aufzug": False}
    top = {"balkon": True, "garten": False, "aufzug": True}
    gut = rating.score(650, 70, 2, top, 1.0, 20, 0.0, 2, "Prenzlauer Berg", 1910, (400, 100), 5)
    schlecht = rating.score(990, 30, 1, kein, 9.0, 0, 6.0, 6, "Spandau")
    assert gut[0] == 5 and gut[1] == 100 and schlecht[0] == 1, (gut, schlecht)
    neutral = rating.score(None, None, None, kein, None, None, None, None)
    assert 1 <= neutral[0] <= 5
    # Preis: bis 850 okay, darüber höchstens 4 Sterne (außer fast perfekt), 1000 = Ende
    assert rating.price_score(700) == 1.0 and rating.price_score(1000) == 0.0
    assert rating.price_score(850) > rating.price_score(900) > rating.price_score(1000)
    teuer = rating.score(930, 70, 2, top, 1.0, 20, 1.0, 2, "Prenzlauer Berg", 1910, (400, 100), 5)
    assert teuer[0] == 4, teuer
    fast_perfekt = rating.score(860, 70, 2, top, 1.0, 20, 1.0, 2, "Prenzlauer Berg", 1910, (400, 100), 5)
    assert fast_perfekt[0] == 5, fast_perfekt
    # Aufzug: bis 2. Stock unwichtig, ab 3. Stock je höher desto wichtiger, Garten ersetzt ihn
    assert rating.lift_score(1, kein) >= 0.85
    assert rating.lift_score(3, kein) > rating.lift_score(4, kein) > rating.lift_score(5, kein) == 0.0
    assert rating.lift_score(5, top) == 1.0
    assert rating.lift_score(4, {"balkon": False, "garten": True, "aufzug": False}) == 1.0
    # Größe: 60-70 m² ideal, Zimmer: 2 ideal
    # Größe: je mehr Platz desto besser (ab 70 m² volle Punkte), Zimmer: 2 besser als 1
    assert rating.size_score(90) == rating.size_score(70) == 1.0 > rating.size_score(45) > rating.size_score(35) == 0.0
    assert rating.rooms_score(2) > rating.rooms_score(1.5) > rating.rooms_score(1)
    # Bauart über das Baujahr: Altbau vor Neubau vor Plattenbau-Jahren
    assert rating.year_score(1910) > rating.year_score(2020) > rating.year_score(None) > rating.year_score(1978)
    assert rating.parse_year("Energiekennzahlen Baujahr: 1930 Heizungsart") == 1930 and rating.parse_year("nix") is None
    # Altbau in Prenzlauer Berg schlägt sonst gleiche Platte in Lichtenberg deutlich
    # Altbau im lebendigen Kiez schlägt sonst gleiche Platte in der Hochhaussiedlung deutlich
    altbau = rating.score(700, 58, 2, top, 5.0, 12, 1.0, 2, "Prenzlauer Berg", 1930, (400, 100), 5)
    platte = rating.score(700, 58, 2, top, 5.0, 12, 1.0, 2, "Lichtenberg", 1978, (20, 100), 11)
    assert altbau[1] - platte[1] >= 20 and altbau[0] > platte[0], (altbau[:2], platte[:2])
    # Kiez: lebendig vor mittel vor Wohnsiedlung, Park in der Nähe hilft; Hochhaus gibt Abzug
    assert rating.kiez_score(430, 40) == 1.0 > rating.kiez_score(96, 140) > rating.kiez_score(14, 9999) == 0.0
    assert rating.kiez_score(96, 140) > rating.kiez_score(96, 900)
    assert rating.highrise_score(5) > rating.highrise_score(8) > rating.highrise_score(11) > rating.highrise_score(20)
    # kiez.json: Kollwitzplatz ist lebendig, Gropiusstadt nicht; funktioniert ohne Netz
    koll, gropius = rating.kiez((52.5363, 13.4177)), rating.kiez((52.4250, 13.4630))
    assert koll[0] > 200 and koll[1] <= 300 and gropius[0] < 60, (koll, gropius)
    assert sum(rating.W.values()) == 100
    assert rating.district_score("Prenzlauer Berg 2 Zimmer") > rating.district_score("Mitte") > rating.district_score("Treptow")


def test_rate_listing_survives_network_failure():
    import rating
    l = {"text": "Mitte Schöne Wohnung Bernauer Strasse 29, 10115 Berlin 900,00 € Warmmiete 40 m² 1 Zimmer",
         "price": 900.0}
    with mock.patch("rating.requests.get", side_effect=Exception("offline")), \
            mock.patch("rating.requests.post", side_effect=Exception("offline")), \
            mock.patch("rating.time.sleep"):
        stars, why = rating.rate_listing(l, "")
    assert "★" in stars and "/5" in stars


def test_daily_summary_once_per_day():
    from datetime import datetime
    from zoneinfo import ZoneInfo
    tz = ZoneInfo("Europe/Berlin")
    stats = {"day": "2026-10-13", "scanned": ["a", "b", "c"], "sent": 2, "unclear": 0, "summary_day": ""}
    msgs = []
    with mock.patch("wbm_bot.notify", side_effect=msgs.append):
        wbm_bot.daily_summary(stats, datetime(2026, 10, 13, 19, 50, tzinfo=tz))
        assert msgs == []  # noch zu früh
        wbm_bot.daily_summary(stats, datetime(2026, 10, 13, 20, 5, tzinfo=tz))
        wbm_bot.daily_summary(stats, datetime(2026, 10, 13, 20, 15, tzinfo=tz))
    assert len(msgs) == 1 and "3 Angebote gescannt" in msgs[0] and "2 Anfragen" in msgs[0], msgs
    # neuer Tag setzt Zähler zurück, summary_day bleibt erhalten
    with tempfile.TemporaryDirectory() as td:
        wbm_bot.STATS_FILE = Path(td) / "stats.json"
        wbm_bot.STATS_FILE.write_text(json.dumps(stats))
        s2 = wbm_bot.load_stats("2026-10-14")
    assert s2["scanned"] == [] and s2["sent"] == 0 and s2["summary_day"] == "2026-10-13"


def test_main_never_sends_twice():
    with tempfile.TemporaryDirectory() as td:
        wbm_bot.SEEN_FILE = Path(td) / "seen.json"
        wbm_bot.STATS_FILE = Path(td) / "stats.json"
        env = {"WBM_SEND": "1", "WBM_NAME": "M", "WBM_VORNAME": "M", "WBM_EMAIL": "m@x.de"}
        ok = mock.Mock(status_code=200, text="Vielen Dank")

        def get(url, **kw):
            return mock.Mock(text=LIST_HTML if url == wbm_bot.URL else FORM_HTML, status_code=200)

        with mock.patch.dict(os.environ, env), mock.patch("wbm_bot.HTTP.get", get), \
                mock.patch("wbm_bot.HTTP.post", return_value=ok) as post, mock.patch("wbm_bot.time.sleep"), \
                mock.patch("wbm_bot.rating.rate_listing", return_value=("★★★★☆ (4/5)", "42 m²")):
            wbm_bot.main()
            first = post.call_count
            wbm_bot.main()  # zweiter Lauf: nichts Neues
            assert post.call_count == first == 2, (first, post.call_count)
        assert len(json.loads(wbm_bot.SEEN_FILE.read_text())) == 3  # e, f gesendet; h nur gemeldet
        st = json.loads(wbm_bot.STATS_FILE.read_text())
        assert st["sent"] == 2 and len(st["scanned"]) == 7, st


def test_no_double_send_after_crash():
    import requests
    with tempfile.TemporaryDirectory() as td:
        wbm_bot.SEEN_FILE = Path(td) / "seen.json"
        wbm_bot.STATS_FILE = Path(td) / "stats.json"
        env = {"WBM_SEND": "1", "WBM_NAME": "M", "WBM_VORNAME": "M", "WBM_EMAIL": "m@x.de"}
        saved_before_post = []

        def get(url, **kw):
            return mock.Mock(text=LIST_HTML if url == wbm_bot.URL else FORM_HTML, status_code=200)

        def post_timeout(url, **kw):  # Anfrage hängt: evtl. trotzdem angekommen
            saved_before_post.append(len(json.loads(wbm_bot.SEEN_FILE.read_text())))
            raise requests.Timeout("hängt")

        def crash(*a, **kw):  # Lauf bricht nach dem Senden ab
            raise KeyboardInterrupt

        with mock.patch.dict(os.environ, env), mock.patch("wbm_bot.HTTP.get", get), \
                mock.patch("wbm_bot.time.sleep"), mock.patch("wbm_bot.notify", crash), \
                mock.patch("wbm_bot.rating.rate_listing", return_value=("★★★★☆ (4/5)", "")):
            with mock.patch("wbm_bot.HTTP.post", post_timeout):
                try:
                    wbm_bot.main()
                except KeyboardInterrupt:
                    pass
            assert saved_before_post == [1, 2], saved_before_post  # vor jedem POST gespeichert
            with mock.patch("wbm_bot.HTTP.post") as post:
                try:
                    wbm_bot.main()  # nächster Lauf: nichts erneut senden
                except KeyboardInterrupt:
                    pass
                post.assert_not_called()


def test_wbs_from_expose_field():
    assert wbm_bot.parse_wbs_required("<p>Bezugsfertig ab: sofort WBS erforderlich: Ja Merkmale</p>") is True
    assert wbm_bot.parse_wbs_required("<dt>WBS erforderlich:</dt> <dd>Nein</dd>") is False
    assert wbm_bot.parse_wbs_required(FORM_HTML) is None
    # 16.11.2026: Feld sagt "Nein", Titel und Text sagen WBS 100/140 zwingend erforderlich
    lichtenberger = ("<h1>Mit WBS100-140!2-Zimmer-Wohnung in Friedrichshain</h1><p>Hinweis: Bitte beachten Sie, dass zur "
                     "Anmietung ein gültiger WBS100/140 für zwei Zimmer ÜBER50m² zwingend erforderlich ist.</p>"
                     "<dt>WBS erforderlich:</dt> <dd>Nein</dd>")
    assert wbm_bot.parse_wbs_required(lichtenberger) is True
    assert wbm_bot.parse_wbs_required("<p>Wohnung ohne WBS, Balkon</p><dt>WBS erforderlich:</dt> <dd>Nein</dd>") is False
    assert wbm_bot.parse_wbs_required("<p>Ein WBS ist nicht erforderlich.</p>") is None
    assert wbm_bot.parse_wbs_required("<p>Der Vermietungsprozess erfolgt über eine Fotodokumentation.</p>") is None
    cards = "<div class='list'>" + "".join([
        card("ohne", "2 Zimmer, kein WBS nötig", "800,00", "60", 2),      # Karte sagt WBS, Exposé nein
        card("mit", "Schöne 2 Zimmer", "800,00", "60", 2),                # Karte sagt nichts, Exposé ja
        card("offen", "2-Zimmer WBS 100", "480,00", "52", 2, "<li>WBS</li>"),  # Exposé ohne Feld
    ]) + "</div>"
    field = {"ohne": "<p>WBS erforderlich: Nein</p>", "mit": "<p>WBS erforderlich: Ja</p>", "offen": ""}
    env = {"WBM_SEND": "1", "WBM_NAME": "M", "WBM_VORNAME": "M", "WBM_EMAIL": "m@x.de"}
    sent = []

    def get(url, **kw):
        text = cards if url == wbm_bot.URL else field[url.split("/")[-2]] + FORM_HTML
        return mock.Mock(text=text, status_code=200)

    def post(url, **kw):
        sent.append(kw["headers"]["Referer"].split("/")[-2])
        return mock.Mock(status_code=200, text="Vielen Dank")

    with tempfile.TemporaryDirectory() as td:
        wbm_bot.SEEN_FILE = Path(td) / "seen.json"
        wbm_bot.STATS_FILE = Path(td) / "stats.json"
        with mock.patch.dict(os.environ, env), mock.patch("wbm_bot.HTTP.get", get), \
                mock.patch("wbm_bot.HTTP.post", post), mock.patch("wbm_bot.time.sleep"), \
                mock.patch("wbm_bot.rating.rate_listing", return_value=("★★★★☆ (4/5)", "")):
            wbm_bot.main()
        assert sent == ["ohne"], sent
        seen = [u.split("/")[-2] for u in json.loads(wbm_bot.SEEN_FILE.read_text())]
        assert seen == ["mit", "ohne"], seen  # "offen" bleibt offen, wird nicht angefragt


def test_empty_page_vs_broken_page():
    import requests
    frame = "<h1>Wohnungsangebote</h1><h2>{n} Mietwohnungen in Berlin</h2><div class='tx-openimmo search'>{body}</div>"
    one = card("e", "Schöne 2 Zimmer", "1.940,00", "60", 2)
    assert wbm_bot.check_page(frame.format(n=0, body=""), []) is None  # wirklich leer
    assert wbm_bot.check_page(frame.format(n=1, body=one), parse_listings(one)) is None
    assert "2 Angebote" in wbm_bot.check_page(frame.format(n=2, body=one), parse_listings(one))
    assert wbm_bot.check_page("<html>Wartungsarbeiten</html>", [])
    assert wbm_bot.check_page("<div class='tx-openimmo'>850,00 € Warmmiete</div>", [])  # Karten nicht erkannt

    def run(get, runs=1):
        msgs, codes = [], []
        with tempfile.TemporaryDirectory() as td:
            wbm_bot.SEEN_FILE = Path(td) / "seen.json"
            wbm_bot.STATS_FILE = Path(td) / "stats.json"
            with mock.patch("wbm_bot.HTTP.get", get), mock.patch("wbm_bot.notify", side_effect=msgs.append), \
                    mock.patch("wbm_bot.SUMMARY_HOUR", 25):
                for _ in range(runs):
                    try:
                        wbm_bot.main()
                        codes.append(0)
                    except SystemExit as e:
                        codes.append(e.code)
        return msgs, codes

    # leer: normaler Lauf, keine Meldung
    assert run(lambda url, **kw: mock.Mock(text=frame.format(n=0, body=""), status_code=200)) == ([], [0])
    # kaputt, Serverfehler, Netz weg: kurzer Aussetzer -> still, Lauf gilt als gelungen (keine GitHub-Mail)
    broken = (lambda url, **kw: mock.Mock(text="<html>Wartung</html>", status_code=200),
              lambda url, **kw: mock.Mock(text="", status_code=503),
              mock.Mock(side_effect=requests.ConnectionError("weg")))
    for get in broken:
        assert run(get, runs=2) == ([], [0, 0])
    # dauert die Störung länger: genau eine Push-Meldung pro Tag
    with mock.patch("wbm_bot.OUTAGE_ALERT_AFTER", __import__("datetime").timedelta(0)):
        for get in broken:
            msgs, codes = run(get, runs=2)
            assert codes == [0, 0] and len(msgs) == 1 and "nicht sauber lesbar" in msgs[0], (msgs, codes)


def test_wbm_polls_until_new_offer():
    """Bis zu POLL_SECONDS alle 10 Sekunden nachsehen; sofort weiter, sobald ein neues passendes Angebot da ist."""
    frame = "<h1>Wohnungsangebote</h1><h2>{n} Mietwohnungen in Berlin</h2><div class='tx-openimmo search'>{body}</div>"
    old = card("alt", "Schöne 2 Zimmer", "800,00", "60", 2)
    new = card("neu", "Schöne 2 Zimmer", "800,00", "60", 2)
    teuer = card("teuer", "Schöne 2 Zimmer", "1.940,00", "60", 2)  # neu, aber passt nicht: kein Grund aufzuhören
    pages = [frame.format(n=1, body=old), frame.format(n=2, body=old + teuer), frame.format(n=3, body=old + teuer + new)]
    seen = {"https://www.wbm.de/wohnungen-berlin/angebote/details/alt/"}
    got, sleeps, clock = [], [], [0.0]

    def get(url, **kw):
        got.append(url)
        return mock.Mock(text=pages[min(len(got), len(pages)) - 1], status_code=200)

    def sleep(sec):
        sleeps.append(sec)
        clock[0] += sec

    with mock.patch("wbm_bot.HTTP.get", get), mock.patch("wbm_bot.time.sleep", sleep), \
            mock.patch("wbm_bot.time.monotonic", lambda: clock[0]):
        html, listings, problem = wbm_bot.wait_for_new(seen, 100)
        assert len(got) == 3 and sleeps == [10, 10] and problem is None
        assert any(l["url"].endswith("/neu/") for l in listings)
        got.clear(); sleeps.clear(); clock[0] = 0.0
        pages[:] = [frame.format(n=1, body=old)]
        wbm_bot.wait_for_new(seen, 35)  # nichts Neues: Blicke bei 0, 10, 20, 30 Sekunden, dann Schluss
        assert len(got) == 4 and sleeps == [10, 10, 10], (got, sleeps)
        got.clear(); sleeps.clear()
        wbm_bot.wait_for_new(seen, 0)  # ohne Wartezeit (Tests, Start von Hand): genau ein Blick
        assert len(got) == 1 and sleeps == []


def test_send_only_from_three_stars_but_report_all():
    cards = "<div class='list'>" + "".join(
        card(s, "Schöne 2 Zimmer", "800,00", "60", 2) for s in ("top", "mittel", "mau")) + "</div>"
    stars = {"top": 5, "mittel": 3, "mau": 1}
    env = {"WBM_SEND": "1", "WBM_NAME": "M", "WBM_VORNAME": "M", "WBM_EMAIL": "m@x.de"}
    sent, msgs = [], []

    def get(url, **kw):
        return mock.Mock(text=cards if url == wbm_bot.URL else FORM_HTML, status_code=200)

    def post(url, **kw):
        sent.append(kw["headers"]["Referer"].split("/")[-2])
        return mock.Mock(status_code=200, text="Vielen Dank")

    with tempfile.TemporaryDirectory() as td:
        wbm_bot.SEEN_FILE = Path(td) / "seen.json"
        wbm_bot.STATS_FILE = Path(td) / "stats.json"
        with mock.patch.dict(os.environ, env), mock.patch("wbm_bot.HTTP.get", get),                 mock.patch("wbm_bot.HTTP.post", post), mock.patch("wbm_bot.time.sleep"),                 mock.patch("wbm_bot.notify", side_effect=msgs.append), mock.patch("wbm_bot.SUMMARY_HOUR", 25),                 mock.patch("wbm_bot.rating.rate_listing",
                           lambda l, text="": ("★" * stars[l["url"].split("/")[-2]], "")):
            wbm_bot.main()
            wbm_bot.main()
    assert sent == ["top", "mittel"], sent  # nur ab 3 Sternen anfragen, die besten zuerst
    assert len(msgs) == 3, msgs   # aber alle drei melden, je einmal
    assert all("Anfrage: gesendet" in m for m in msgs[:2]) and "Keine Anfrage (unter 3 Sternen)" in msgs[2], msgs
    # Grenze für Anfragen (Einkommensregel): 800 € Miete bei Grenze 750 wird nur gemeldet
    sent.clear(); msgs.clear()
    with tempfile.TemporaryDirectory() as td:
        wbm_bot.SEEN_FILE = Path(td) / "seen.json"
        wbm_bot.STATS_FILE = Path(td) / "stats.json"
        with mock.patch.dict(os.environ, {**env, "MAX_WARM_SEND": "750"}), mock.patch("wbm_bot.HTTP.get", get), \
                mock.patch("wbm_bot.HTTP.post", post), mock.patch("wbm_bot.time.sleep"), \
                mock.patch("wbm_bot.notify", side_effect=msgs.append), mock.patch("wbm_bot.SUMMARY_HOUR", 25), \
                mock.patch("wbm_bot.rating.rate_listing",
                           lambda l, text="": ("★" * stars[l["url"].split("/")[-2]], "")):
            wbm_bot.main()
            assert sent == [] and "über deiner Grenze" in msgs[0], (sent, msgs)
        with mock.patch.dict(os.environ, {"MAX_WARM_SEND": "800"}):
            assert wbm_bot.send_cap() == 800.0
        with mock.patch.dict(os.environ, {"MAX_WARM_SEND": ""}):
            assert wbm_bot.send_cap() is None


def test_over_limit_best_stars_first_rest_next_run():
    many = "<div class='list'>" + "".join(
        card(f"w{i}", "Schöne 2 Zimmer", "800,00", "60", 2) for i in range(5)) + "</div>"
    env = {"WBM_SEND": "1", "WBM_NAME": "M", "WBM_VORNAME": "M", "WBM_EMAIL": "m@x.de"}
    ok = mock.Mock(status_code=200, text="Vielen Dank")
    stars = {"w0": 4, "w1": 5, "w2": 4, "w3": 5, "w4": 4}
    sent = []

    def get(url, **kw):
        return mock.Mock(text=many if url == wbm_bot.URL else FORM_HTML, status_code=200)

    def post(url, **kw):
        sent.append(kw["headers"]["Referer"].split("/")[-2])
        return ok

    def rate(l, text=""):
        return "★" * stars[l["url"].split("/")[-2]], ""

    with tempfile.TemporaryDirectory() as td:
        wbm_bot.SEEN_FILE = Path(td) / "seen.json"
        wbm_bot.STATS_FILE = Path(td) / "stats.json"
        with mock.patch.dict(os.environ, env), mock.patch("wbm_bot.HTTP.get", get), \
                mock.patch("wbm_bot.HTTP.post", post), mock.patch("wbm_bot.time.sleep"), \
                mock.patch("wbm_bot.rating.rate_listing", rate):
            wbm_bot.main()
            assert sent == ["w1", "w3", "w0"], sent  # die besten drei zuerst
            wbm_bot.main()
            assert sent == ["w1", "w3", "w0", "w2", "w4"], sent  # Rest beim nächsten Lauf
            wbm_bot.main()
            assert len(sent) == 5, sent  # danach nichts mehr, nie doppelt


def test_wbm_form_not_ready_yet_retry():
    """26.11.2026: Angebot stand schon in der Liste, die Seite zeigte aber noch kein Formular."""
    page = "<div class='list'>" + card("w0", "Schöne 2 Zimmer", "800,00", "60", 2) + "</div>"
    env = {"WBM_SEND": "1", "WBM_NAME": "M", "WBM_VORNAME": "M", "WBM_EMAIL": "m@x.de"}
    calls = {"expose": 0}
    sent, notes = [], []

    def get(url, **kw):
        if url == wbm_bot.URL:
            return mock.Mock(text=page, status_code=200)
        calls["expose"] += 1
        ready = calls["expose"] > (99 if calls.get("never") else 3)
        return mock.Mock(text=FORM_HTML if ready else "<h1>Angebot nicht mehr verfügbar</h1>", status_code=200)

    def post(url, **kw):
        sent.append(1)
        return mock.Mock(status_code=200, text="Vielen Dank")

    with tempfile.TemporaryDirectory() as td:
        wbm_bot.SEEN_FILE = Path(td) / "seen.json"
        wbm_bot.STATS_FILE = Path(td) / "stats.json"
        with mock.patch.dict(os.environ, env), mock.patch("wbm_bot.HTTP.get", get), \
                mock.patch("wbm_bot.HTTP.post", post), mock.patch("wbm_bot.time.sleep"), \
                mock.patch("wbm_bot.notify", notes.append), \
                mock.patch("wbm_bot.rating.rate_listing", lambda l, t="": ("★★★★", "")):
            wbm_bot.main()
            assert sent == [1], (sent, calls)  # im selben Lauf nachgesehen und gesendet
        # Formular kommt gar nicht: in den nächsten Läufen erneut, aber nur eine Push-Meldung
        wbm_bot.SEEN_FILE.unlink()
        wbm_bot.STATS_FILE.unlink()
        calls.update(expose=0, never=True)
        sent.clear(); notes.clear()
        with mock.patch.dict(os.environ, env), mock.patch("wbm_bot.HTTP.get", get), \
                mock.patch("wbm_bot.HTTP.post", post), mock.patch("wbm_bot.time.sleep"), \
                mock.patch("wbm_bot.notify", notes.append), \
                mock.patch("wbm_bot.rating.rate_listing", lambda l, t="": ("★★★★", "")):
            for _ in range(wbm_bot.FORM_RETRY_RUNS + 2):
                wbm_bot.main()
        hits = [n for n in notes if "WBM: " in n]  # Tagesbericht je nach Uhrzeit nicht mitzählen
        assert sent == [] and len(hits) == 1, notes
        assert json.loads(wbm_bot.SEEN_FILE.read_text())  # nach den Versuchen als gesehen gemerkt


def ibw_card(id, company="degewo", rooms="2,0", net="600,00", total="750,00 €", wbs="nicht erforderlich",
             bezirk="Pankow", plz="10439", lat="52.5480", lon="13.4190"):
    """Nachbau einer Karte von inberlinwohnen.de (Livewire-Format wie auf der echten Seite)."""
    arr = {"s": "arr"}
    item = {
        "id": id, "title": "Schöne Wohnung", "deeplink": f"https://example.org/{id}", "rooms": rooms,
        "area": "58,25", "level": 2, "rentNet": net, "rentGross": 700.0,
        "company": [{"intern": company, "name": company}, arr],
        "address": [{"street": "Teststraße", "number": "9", "zipCode": plz, "district": bezirk,
                     "lat": lat, "lon": lon}, arr],
        "details": [[[[{"label": "Gesamtmiete", "value": total}, arr], [{"label": "WBS", "value": wbs}, arr]], arr], arr],
    }
    snap = json.dumps({"data": {"item": [item, arr]}}).replace("'", "&#39;")
    return f"<div id='apartment-{id}' wire:snapshot='{snap}'>Gesamtmiete: {total} Balkon / Loggia / Terrasse</div>"


def test_ibw_parse_and_filter():
    import ibw_bot
    html = "".join([
        ibw_card(1),
        ibw_card(2, wbs="erforderlich"),
        ibw_card(3, company="wbm"),                  # macht der WBM-Bot
        ibw_card(4, bezirk="Spandau"),
        ibw_card(5, rooms="4,0"),
        ibw_card(6, total="1.074,60 €"),
        ibw_card(7, net="910,00", total="940,00 €"),  # zu teuer kalt
        ibw_card(8, bezirk="Lichtenberg", plz="10319"),
    ])
    ls = ibw_bot.parse_page(html)
    assert [l["id"] for l in ls] == [1, 2, 3, 4, 5, 6, 7, 8]
    a = ls[0]
    assert (a["rooms"], a["price"], a["cold"], a["size"], a["wbs"], a["floor"]) == (2, 750.0, 600.0, 58.25, False, 2), a
    assert a["coord"] == (52.548, 13.419) and a["company"] == "degewo" and a["url"] == "https://example.org/1"
    assert ls[5]["price"] == 1074.60 and ls[1]["wbs"] is True
    # falsche Koordinaten von der Seite (weit außerhalb Berlins) zählen als unbekannt
    wrong = ibw_bot.parse_page(ibw_card(9, lat="41.0", lon="-12.5"))[0]
    assert wrong["coord"] is None and "zur Arbeit" not in ibw_bot.rate(wrong)[2]
    assert [l["id"] for l in ls if ibw_bot.matches(l)] == [1, 8]
    # WBS, das inberlinwohnen nicht meldet: im Titel oder als Bild-Etikett bei der Gesellschaft
    assert ibw_bot.title_says_wbs("Ein WBS bis zu 220 % ist erforderlich!") and ibw_bot.title_says_wbs("mit WBS-Berechtigung 160-220")
    assert not ibw_bot.title_says_wbs("2-Zimmer-Wohnung (ohne WBS)") and not ibw_bot.title_says_wbs("Schöne Wohnung")
    assert not ibw_bot.matches({**a, "title": "Familienwohnung, WBS 160 erforderlich"})
    assert not ibw_bot.matches({**a, "title": "Seniorenresidenz, erst ab 60 Jahren"})
    assert ibw_bot.page_says_wbs("<figure><img><figcaption class='c'>\n 220er\n</figcaption></figure>")
    assert not ibw_bot.page_says_wbs("<figcaption>Wohnzimmer</figcaption><p>Nalepastraße 220er Block</p>")
    # Gewobag: Banner auf der Angebotsseite, aber nicht die allgemeine Navigation
    nav = "<nav><a>Angebote in Neubauprojekten</a><a>Alles zum Wohnberechtigungsschein (WBS)</a><a>Geförderte Wohnungen</a></nav>"
    assert not ibw_bot.page_says_wbs(nav)
    assert ibw_bot.page_says_wbs(nav + "<div>Geförderte Wohnung auch für mittlere Einkommen – jetzt checken!</div>")
    assert ibw_bot.page_says_wbs("<li>WBS erforderlich</li>")
    assert a["year"] is None and ibw_bot.parse_item({"id": 1, "constructionYear": "1930"}, "")["year"] == 1930
    n, stars, why = ibw_bot.rate(a)  # Prenzlauer Berg, innerhalb des S-Bahn-Rings, Balkon
    assert n >= 4 and "innerhalb S-Bahn-Ring" in why and "Balkon" in why, (stars, why)
    assert "Teststraße 9, 10439 Pankow" in ibw_bot.describe(a, stars, why)


def test_ibw_main_first_run_then_only_new():
    import ibw_bot
    pages = {1: ibw_card(12) + ibw_card(11), 2: ibw_card(10, bezirk="Spandau"), 3: ""}
    calls = []

    def get(url, params=None, **kw):
        if params is None:  # Seite der Gesellschaft: Angebot 11 hat dort ein WBS-Etikett
            return mock.Mock(text="<figcaption>220er</figcaption>" if url.endswith("/11") else "", status_code=200)
        calls.append(params["page"])
        return mock.Mock(text=pages.get(params["page"], ""), status_code=200)

    msgs = []
    with tempfile.TemporaryDirectory() as td:
        ibw_bot.SEEN_FILE = Path(td) / "seen_ibw.json"
        wbm_bot.STATS_FILE = Path(td) / "stats.json"
        with mock.patch("wbm_bot.HTTP.get", get), mock.patch("wbm_bot.notify", side_effect=msgs.append), \
                mock.patch("ibw_bot.time.sleep"):
            ibw_bot.main()  # erster Lauf: alle Seiten, eine Sammelmeldung
            assert calls == [1, 2, 3] and len(msgs) == 1 and "1 passende Angebote" in msgs[0], (calls, msgs)
            assert json.loads(ibw_bot.SEEN_FILE.read_text()) == [10, 11, 12]
            ibw_bot.main()  # nichts Neues: nur Seite 1, keine Meldung
            assert calls == [1, 2, 3, 1] and len(msgs) == 1
            pages[1] = ibw_card(13) + ibw_card(12)
            ibw_bot.main()  # ein neues Angebot: einzeln melden, bis zur ersten Seite ohne Neues
            assert len(msgs) == 2 and "example.org/13" in msgs[1], msgs
            ibw_bot.main()
            assert len(msgs) == 2  # nie doppelt
            # Seite kaputt: erst still, nach längerer Störung genau eine Meldung; der Lauf scheitert nie
            pages[1] = "<html>Wartung</html>"
            ibw_bot.main()
            assert len(msgs) == 2
            with mock.patch("wbm_bot.OUTAGE_ALERT_AFTER", __import__("datetime").timedelta(0)):
                ibw_bot.main()
                ibw_bot.main()
            assert len(msgs) == 3 and "nicht sauber lesbar" in msgs[2], msgs
            pages[1] = ibw_card(13) + ibw_card(12)
            ibw_bot.main()  # wieder lesbar: Störung beendet
            assert "alert_day_ibw_since" not in json.loads(wbm_bot.STATS_FILE.read_text())


def test_offers_list_for_app():
    from datetime import datetime, timedelta, timezone
    now = datetime(2026, 10, 13, 18, 0, tzinfo=timezone.utc)
    hours = lambda h: offers.iso(now - timedelta(hours=h))
    store = {"offers": {}}
    offers.add(store, "neu", {"title": "Neu", "online_since": hours(1)}, now)
    offers.add(store, "alt", {"title": "Alt", "online_since": hours(8 * 24)}, now)  # nicht angefragt: 7 Tage
    offers.add(store, "alt-angefragt", {"title": "Alt, angefragt", "online_since": hours(25), "requested": "gesendet"}, now)
    offers.add(store, "ohne-zeit", {"title": "Ohne Zeit", "online_since": None}, now)
    # spätere Aktualisierung ohne Status löscht die Anfrage nicht und verschiebt "online seit" nicht
    offers.add(store, "alt-angefragt", {"title": "Alt, angefragt", "stars": 4, "requested": None,
                                        "online_since": hours(0)}, now)
    old_file = offers.FILE
    with tempfile.TemporaryDirectory() as td:
        offers.FILE = Path(td) / "docs" / "offers.json"
        try:
            with mock.patch.dict(os.environ, {"GITHUB_EVENT_NAME": "schedule"}):
                offers.save(store, now)
            later = now + timedelta(minutes=10)
            with mock.patch.dict(os.environ, {"GITHUB_EVENT_NAME": "workflow_dispatch", "RUN_SOURCE": "app"}):
                offers.save(offers.load(), later)
            loaded = offers.load()
            # automatischer und händischer Lauf (Knopf in der App) werden getrennt gemerkt
            assert loaded["last_auto"] == offers.iso(now) and loaded["last_manual"] == offers.iso(later), loaded
            # der Wecker startet ebenfalls per workflow_dispatch, zählt aber als automatisch
            with mock.patch.dict(os.environ, {"GITHUB_EVENT_NAME": "workflow_dispatch", "RUN_SOURCE": "wecker"}):
                offers.save(offers.load(), later)
            assert offers.load()["last_auto"] == offers.iso(later)
            offers.save(store, now)
            loaded = offers.load()
        finally:
            offers.FILE = old_file
    assert sorted(loaded["offers"]) == ["alt-angefragt", "neu", "ohne-zeit"], sorted(loaded["offers"])
    a = loaded["offers"]["alt-angefragt"]
    assert a["requested"] == "gesendet" and a["stars"] == 4 and a["online_since"] == hours(25) and a["requested_at"]
    assert loaded["offers"]["ohne-zeit"]["online_since"] == offers.iso(now) and loaded["updated"] == offers.iso(now)


def test_bots_fill_app_list():
    import ibw_bot
    expose = """<h1>Schöne 2 Zimmer in Mitte</h1>
      <div class="openimmo-detail__intro-wrapper-col-1"><h2>Wohnungsdetails</h2>
      <p>Teststrasse 9, 10115 Berlin</p><p>Helle Wohnung mit Balkon.</p><p>Zweiter Absatz.</p></div>
      <img src="/_assets/logo.svg"><img src="/fileadmin/user_upload/tx_openimmo/c/images/1-a.jpg">
      <img src="/fileadmin/user_upload/tx_openimmo/c/images/1-a.jpg"><img data-src="/fileadmin/user_upload/tx_openimmo/c/images/1-b.jpg">
      <p>Etage: 3 Baujahr: 1910</p>""" + FORM_HTML
    d = wbm_bot.expose_details(expose, "https://www.wbm.de/x/")
    assert d["title"] == "Schöne 2 Zimmer in Mitte" and d["address"] == "Teststrasse 9, 10115 Berlin", d
    assert d["text"] == "Helle Wohnung mit Balkon.\nZweiter Absatz." and len(d["images"]) == 2, d
    assert d["images"][0] == "https://www.wbm.de/fileadmin/user_upload/tx_openimmo/c/images/1-a.jpg"

    cards = "<div class='list'>" + card("top", "Schöne 2 Zimmer", "800,00", "60", 2) \
        + card("mau", "Schöne 2 Zimmer", "800,00", "60", 2) + "</div>"
    stars = {"top": 5, "mau": 2}
    env = {"WBM_SEND": "1", "WBM_NAME": "M", "WBM_VORNAME": "M", "WBM_EMAIL": "m@x.de"}
    pages = {1: ibw_card(21) + ibw_card(22, wbs="erforderlich"), 2: ""}

    def get(url, params=None, **kw):
        if url == ibw_bot.URL:
            return mock.Mock(text=pages.get(params["page"], ""), status_code=200)
        return mock.Mock(text=cards if url == wbm_bot.URL else expose, status_code=200)

    old_file = offers.FILE
    with tempfile.TemporaryDirectory() as td:
        offers.FILE = Path(td) / "docs" / "offers.json"
        wbm_bot.SEEN_FILE, wbm_bot.STATS_FILE = Path(td) / "seen.json", Path(td) / "stats.json"
        ibw_bot.SEEN_FILE = Path(td) / "seen_ibw.json"
        try:
            with mock.patch.dict(os.environ, env), mock.patch("wbm_bot.HTTP.get", get), \
                    mock.patch("wbm_bot.HTTP.post", return_value=mock.Mock(status_code=200, text="Vielen Dank")), \
                    mock.patch("wbm_bot.time.sleep"), mock.patch("ibw_bot.time.sleep"), mock.patch("wbm_bot.notify"), \
                    mock.patch("wbm_bot.rating.rate_listing",
                               lambda l, text="": ("★" * stars[l["url"].split("/")[-2]], "gut")):
                wbm_bot.main()
                ibw_bot.main()
                ibw_bot.main()
                o = offers.load()
                # "mau" verschwindet von der WBM-Seite: bleibt in der App, aber als nicht mehr online
                cards = "<div class='list'>" + card("top", "Schöne 2 Zimmer", "800,00", "60", 2) + "</div>"
                wbm_bot.main()
                later = offers.load()["offers"]
                assert [k.split("/")[-2] for k, x in later.items() if x.get("gone")] == ["mau"], later
        finally:
            offers.FILE = old_file
    top, mau = (o["offers"][f"https://www.wbm.de/wohnungen-berlin/angebote/details/{k}/"] for k in ("top", "mau"))
    assert top["requested"] == "gesendet" and top["stars"] == 5 and top["floor"] == 3 and top["year"] == 1910, top
    assert mau.get("requested") is None and mau["stars"] == 2 and mau["bezirk"] == "Mitte" and mau["price"] == 800.0, mau
    assert top["title"] == "Schöne 2 Zimmer in Mitte" and len(top["images"]) == 2 and top["online_since"]
    assert not top.get("gone")
    i = o["offers"]["ibw-21"]
    assert "ibw-22" not in o["offers"] and o["ibw_seeded"] is True, sorted(o["offers"])  # 22 braucht WBS
    assert i["company"] == "degewo" and i["stars"] >= 1 and i["parts"]["Kiez"][1] == 16 and i["url"] == "https://example.org/21", i
    assert i["address"] == "Teststraße 9, 10439 Berlin" and i["images"] == [
        "https://example.org/fileadmin/user_upload/tx_openimmo/c/images/1-a.jpg",
        "https://example.org/fileadmin/user_upload/tx_openimmo/c/images/1-b.jpg"], i["images"]  # Fotos von der Seite der Gesellschaft


def test_add_missing_photos():
    import ibw_bot
    first = "https://www.inberlinwohnen.de/img/0.webp"
    store = {"offers": {f"ibw-{i}": {"url": f"https://example.org/{i}", "images": [first, "https://x/alt-teaser.jpg"]}
                        for i in range(7)}}
    store["offers"]["ibw-0"]["gone"] = True
    page = '<img src="/m/1.jpg"><img src="/m/2.jpg">'
    with mock.patch("wbm_bot.HTTP.get", return_value=mock.Mock(text=page, status_code=200)) as get:
        ibw_bot.add_missing_photos(store)
        assert get.call_count == 5  # höchstens 5 pro Lauf, verschwundene nicht
        ibw_bot.add_missing_photos(store)
        assert get.call_count == 6  # der Rest beim nächsten Lauf, jedes nur einmal
    # zwei eigene Fotos: das Vorschaubild von inberlinwohnen wäre doppelt und fällt weg
    assert store["offers"]["ibw-1"]["images"] == ["https://example.org/m/1.jpg", "https://example.org/m/2.jpg"]
    assert store["offers"]["ibw-0"]["images"] == [first, "https://x/alt-teaser.jpg"]  # verschwunden: unverändert
    # Fehlerseite (Angebot weg): keine Fotos von dort
    with mock.patch("wbm_bot.HTTP.get", return_value=mock.Mock(text=page, status_code=404)):
        assert ibw_bot.company_page({"url": "https://example.org/9"}) == (False, [], [])
    # Fotos noch nicht online: später nochmal (höchstens PHOTO_TRIES-mal); geförderte Wohnung fliegt raus
    store = {"offers": {"ibw-1": {"url": "https://example.org/1", "images": [first]},
                        "ibw-2": {"url": "https://example.org/2", "images": [first]},
                        "ibw-3": {"url": "https://example.org/3", "images": [first], "requested": "gesendet"}}}
    pages = {"https://example.org/1": "<p>noch keine Fotos</p>",
             "https://example.org/2": "<div>Geförderte Wohnung auch für mittlere Einkommen</div>",
             "https://example.org/3": "<div>Geförderte Wohnung auch für mittlere Einkommen</div>"}
    with mock.patch("wbm_bot.HTTP.get", side_effect=lambda u, **k: mock.Mock(text=pages[u], status_code=200)) as get:
        ibw_bot.add_missing_photos(store)
        assert sorted(store["offers"]) == ["ibw-1", "ibw-3"], store  # schon angefragt: bleibt
        assert store["offers"]["ibw-1"].get("photos_checked") is None and store["offers"]["ibw-1"]["photo_tries"] == 1
        for _ in range(ibw_bot.PHOTO_TRIES):
            ibw_bot.add_missing_photos(store)
        assert store["offers"]["ibw-1"]["photos_checked"] == ibw_bot.PHOTOS_VERSION
        n = get.call_count
        ibw_bot.add_missing_photos(store)
        assert get.call_count == n  # aufgegeben: keine weiteren Abrufe


def test_page_images():
    import ibw_bot
    html = """<meta property="og:image" content="https://cdn.example.org/flat/main.jpg">
    <img src="/assets/logo.jpg"><img src="/assets/icon-phone.png"><img src="/static/wbs-220.svg">
    <div class="gallery"><img data-src="/media/flat/1.jpg" src="data:image/gif;base64,AAA">
    <img srcset="/media/flat/2-small.webp 400w, /media/flat/2-large.webp 1200w"></div>
    <a href="/media/flat/3.jpeg?w=1600">Bild 3</a><a href="/media/flat/main.jpg">nochmal</a>
    <img src="/fileadmin/_processed_/b/4/csm_3_1a2b3c4d5e.jpeg"><img src="/fileadmin/user_upload/404/Wohnungssuche-teaser.jpg">"""
    got = ibw_bot.page_images(html, "https://www.example.org/media/flat/main.jpg")
    assert got == ["https://cdn.example.org/flat/main.jpg", "https://www.example.org/media/flat/1.jpg",
                   "https://www.example.org/media/flat/2-large.webp", "https://www.example.org/media/flat/3.jpeg?w=1600"], got
    # dasselbe Foto in anderer Größe (main.jpg, csm_3_...) und Teaser der Fehlerseite fallen weg
    # Gewobag: Fotos liegen in einem Ordner mit der Objektnummer, der Rest ist Navigation
    gewobag = """<img src="/wp-content/uploads/2026/09/42-47116379_flyout.jpg">
    <img src="/wp-content/uploads/2024/12/innovation_720x334.jpg">
    <img src="/wp-content/uploads/gewo-immo-media/0100-01707-0101-0008/gewobag_bild1-hausansicht.jpg.jpg">
    <img src="/wp-content/uploads/gewo-immo-media/0100-01707-0101-0008/gewobag_bild1-stadtkarte.jpg.jpg">
    <img src="/wp-content/uploads/gewo-immo-media/0100-01707-0101-0008/gewobag_90075a34.jpg">"""
    got = ibw_bot.page_images(gewobag, "https://www.gewobag.de/fuer-mietinteressentinnen/mietangebote/0100-01707-0101-0008")
    assert [u.rsplit("/", 1)[-1] for u in got] == ["gewobag_bild1-hausansicht.jpg.jpg", "gewobag_90075a34.jpg"], got
    # Angebot weg (Gewobag zeigt dann die Übersicht): keine allgemeinen Bilder als Wohnungsfotos
    overview = """<img src="/wp-content/uploads/2019/10/mietangebote_finden_header_1920x842px.jpg">
    <img src="/wp-content/uploads/2024/12/innovation_720x334.jpg">"""
    assert ibw_bot.page_images(overview, "https://www.gewobag.de/fuer-mietinteressentinnen/mietangebote/1000-00156-0504-0441") == []


def test_mail_replies():
    import mail_check
    from datetime import datetime, timezone
    from email.message import EmailMessage
    now = datetime(2026, 10, 13, 18, 30, tzinfo=timezone.utc)

    def mail(mid, subject, body, html=False):
        m = EmailMessage()
        m["Message-ID"], m["From"], m["Subject"] = mid, "Vermietung <info@wbm.de>", subject
        m.set_content(body, subtype="html" if html else "plain")
        return m

    absage = mail("<1@wbm.de>", "Ihre Anfrage", """Guten Tag Max Mustermann,
wir danken Ihnen für Ihr Interesse an unserer Wohnung
2.0 Zimmer, 56.78 m², Etage: 4, 731.42 € Gesamtmiete Kleine Andreasstraße 11, 10243 Berlin.
Aufgrund des hohen Anfrageaufkommens ist es derzeit nicht möglich, alle Anfragen für eine Besichtigung
zu berücksichtigen. Die Auswahl der möglichen Teilnehmer erfolgte auf Basis des zeitlichen Anfrageneingangs.""")
    einladung = mail("<2@wbm.de>", "Besichtigungstermin", "<p>Guten Tag,</p><p>wir laden Sie zur Besichtigung der "
                     "Wohnung Teststr. 5, 10115 Berlin ein. Termin am 20.10.2026 um 15 Uhr.</p>", html=True)
    sonstiges = mail("<3@wbm.de>", "Newsletter", "Neues aus dem Quartier.")
    assert [mail_check.classify(mail_check.body_text(m)) for m in (absage, einladung, sonstiges)] == \
        ["absage", "einladung", "antwort"]
    assert mail_check.street_of("Kleine Andreasstrasse 11, 10243 Berlin") == mail_check.norm("Kleine Andreasstraße 11") \
        == mail_check.norm("Kleine Andreasstr. 11") == mail_check.norm("Kleine AndreasstraÃ\x9fe 11") \
        == mail_check.norm("Kleine\nAndreasstraÃŸe\xa011")
    assert mail_check.norm("Köpenicker Straße 3a") == mail_check.norm("KÃ¶penicker Strasse 3A")
    # Inhalt nur im HTML-Teil, Nur-Text-Teil ist bloß ein Hinweis
    both = EmailMessage()
    both["Message-ID"], both["From"], both["Subject"] = "<9@wbm.de>", "info@wbm.de", "Ihre Anfrage"
    both.set_content("Bitte HTML-Ansicht verwenden.")
    both.add_alternative("<p>Wohnung <b>Kleine Andreasstra&szlig;e&nbsp;11</b>, leider vergeben.</p>", subtype="html")
    probe = {"offers": {"a": {"address": "Kleine Andreasstrasse 11, 10243 Berlin", "requested": "gesendet"}}}
    assert mail_check.process([both], probe, set(), now) == [] and probe["offers"]["a"]["reply"] == "absage"
    assert probe["mail_log"][-1]["matched"] is True and probe["mail_log"][-1]["kind"] == "absage"

    store = {"offers": {
        "a": {"address": "Kleine Andreasstrasse 11, 10243 Berlin", "requested": "gesendet"},
        "b": {"address": "Teststraße 5, 10115 Berlin", "requested": "unklar"},
        "c": {"address": "Kleine Andreasstrasse 1, 10243 Berlin", "requested": "gesendet"},  # andere Hausnummer
        "d": {"address": "Teststraße 5, 10115 Berlin"},                                      # nie angefragt
    }}
    seen = set()
    notes = mail_check.process([absage, einladung, sonstiges], store, seen, now)
    o = store["offers"]
    assert o["a"]["reply"] == "absage" and o["b"]["reply"] == "einladung" and o["a"]["reply_at"]
    assert "reply" not in o["c"] and "reply" not in o["d"]
    # Push nur für die Einladung; der Newsletter ohne Bezug zu einem Angebot bleibt still
    assert len(notes) == 1 and notes[0].startswith("EINLADUNG") and "Teststraße 5" in notes[0], notes
    assert not any("Mustermann" in n or "Quartier" in n for n in notes)  # nie Mail-Inhalt weitergeben
    assert len(seen) == 3 and all(len(x) == 16 for x in seen)
    assert mail_check.process([absage, einladung, sonstiges], store, seen, now) == []  # jede Mail nur einmal

    # ohne Zugangsdaten passiert nichts, bei Login-Fehler läuft der Bot weiter und meldet einmal
    msgs = []
    with tempfile.TemporaryDirectory() as td:
        wbm_bot.STATS_FILE, mail_check.SEEN_FILE = Path(td) / "stats.json", Path(td) / "mail_seen.json"
        with mock.patch.dict(os.environ, {"MAIL_USER": "", "MAIL_APP_PASSWORD": ""}), \
                mock.patch("mail_check.fetch_messages") as fetch:
            mail_check.main()
            fetch.assert_not_called()
        with mock.patch.dict(os.environ, {"MAIL_USER": "x@gmail.com", "MAIL_APP_PASSWORD": "abcd efgh"}), \
                mock.patch("wbm_bot.notify", side_effect=msgs.append), \
                mock.patch("mail_check.CHECK_EVERY", __import__("datetime").timedelta(0)):
            with mock.patch("mail_check.fetch_messages", side_effect=OSError("login")) as fetch:
                mail_check.main()
                mail_check.main()
                assert fetch.call_args[0][1] == "abcdefgh"  # Leerzeichen aus dem App-Passwort entfernt
            assert len(msgs) == 1 and "Mail-Abruf" in msgs[0], msgs
            with mock.patch("mail_check.fetch_messages", return_value=[sonstiges]):
                mail_check.main()
                mail_check.main()
            assert len(msgs) == 1 and len(json.loads(mail_check.SEEN_FILE.read_text())) == 1, msgs


HOWOGE_DETAIL = """<a href="/mieterservice/kontakt.html">Kontakt</a>
<a class="button" href="/immobiliensuche/wohnungssuche/besichtigung-vereinbaren/bewerbungsprozess.html?tx_howrealestate_visitform%5Baction%5D=showVisitForm&amp;tx_howrealestate_visitform%5Bobid%5D=1771-1-1&amp;cHash=abc">Besichtigung anfragen</a>"""
HV = "tx_howrealestate_visitform"
HOWOGE_FORM = f"""<form action="/suche.html" method="get"><input name="tx_kesearch_pi1[sword]"></form>
<div class="stage__content finished">Vielen Dank für Ihre Anfrage. Ihre Daten wurden erfolgreich übermittelt</div>
<input type="checkbox" id="checkbox--wbs"><input type="checkbox" id="checkbox--net-income">
<form id="show-visit-form" class="immo-form" method="post"
  action="/immobiliensuche/wohnungssuche/besichtigung-vereinbaren/bewerbungsprozess.html?{HV}%5Baction%5D=doiSend&amp;cHash=f30">
<input type="hidden" name="{HV}[__trustedProperties]" value="TOKEN">
<input type="hidden" name="{HV}[visitRequest][immoobject]" value="9820">
<input type="hidden" name="{HV}[visitRequest][type]" value="doi">
<input type="hidden" name="{HV}[visitRequest][linkDoiConfirm]" value="/immobiliensuche/wohnungssuche/besichtigung-vereinbaren/bewerbungsprozess/doi.html">
<input type="text" name="{HV}[visitRequest][firstName]" required><input type="text" name="{HV}[visitRequest][lastName]" required>
<input type="email" name="{HV}[visitRequest][email]" required></form>"""
DOI = "https://www.howoge.de/immobiliensuche/wohnungssuche/besichtigung-vereinbaren/bewerbungsprozess/doi.html?h=abc123"


def test_push_opens_offer():
    import ibw_bot
    l = ibw_bot.parse_page(ibw_card(40))[0]
    msg = ibw_bot.describe(l, "★★★★☆ (4/5)", "gut")
    h = wbm_bot.push_headers(msg)
    assert h == {"Click": "https://example.org/40#accordion-nl-rent-details"}, h  # degewo: zum Formular, normale Priorität
    sent = ibw_bot.describe({**l, "company": "howoge"}, "★★★★☆ (4/5)", "gut", ("unklar", "abgeschickt"))
    assert wbm_bot.push_headers(sent) == {"Click": "https://example.org/40"}
    assert wbm_bot.push_headers(ibw_bot.describe(l, "★★★☆☆ (3/5)", "ok")).get("Priority") is None
    assert wbm_bot.push_headers("WBM-Bot Tagesbericht: 3 Angebote gescannt") == {}
    with mock.patch.dict(os.environ, {"NTFY_TOPIC": "t"}), mock.patch("wbm_bot.requests.post") as post:
        wbm_bot.notify(msg)
    assert post.call_args[1]["headers"]["Click"].endswith("#accordion-nl-rent-details")


def test_page_watcher():
    import watch
    from datetime import datetime, timedelta, timezone
    now = datetime(2026, 10, 13, 20, 0, tzinfo=timezone.utc)
    page = "<html><nav>Menü 1</nav><main><h1>Wohnungssuche</h1><p>{}</p><script>var t={};</script></main><footer>x</footer></html>"
    text = ["Derzeit haben wir leider keine freien Wohnungen für neue Mitglieder im Angebot."]
    calls, msgs = [], []

    def get(url, **kw):
        calls.append(url)
        return mock.Mock(text=page.format(text[0], len(calls)), status_code=200)  # Skript ändert sich jedes Mal

    state = {}
    with mock.patch("wbm_bot.HTTP.get", get):
        assert watch.check("WGLi", "https://www.wgli.de/wohnungssuche/", state, now) is None  # erster Blick: nur merken
        assert watch.check("WGLi", "u", state, now + timedelta(minutes=10)) is None and len(calls) == 1  # zu früh
        assert watch.check("WGLi", "u", state, now + timedelta(minutes=31)) is None and len(calls) == 2  # unverändert
        text[0] = "Ab sofort nehmen wir wieder Bewerbungen für freie Wohnungen entgegen, hier bewerben."
        note = watch.check("WGLi", "https://www.wgli.de/wohnungssuche/", state, now + timedelta(minutes=62))
        assert note and "geändert" in note and note.endswith("https://www.wgli.de/wohnungssuche/"), note
        assert watch.check("WGLi", "u", state, now + timedelta(minutes=93)) is None  # nur einmal melden
    # Seite kaputt oder nicht erreichbar: keine Meldung, gemerkter Stand bleibt
    saved = dict(state["WGLi"])
    with mock.patch("wbm_bot.HTTP.get", lambda url, **kw: mock.Mock(text="<main>Fehler</main>", status_code=503)):
        assert watch.check("WGLi", "u", state, now + timedelta(hours=3)) is None and state["WGLi"] == saved
    with tempfile.TemporaryDirectory() as td:
        watch.STATE_FILE = Path(td) / "watch.json"
        with mock.patch("wbm_bot.HTTP.get", get), mock.patch("wbm_bot.notify", side_effect=msgs.append):
            watch.main()
            text[0] = "Neue Regeln für die Mitgliedschaft und die Vergabe von Wohnungen ab Januar."
            s2 = json.loads(watch.STATE_FILE.read_text())
            s2["WGLi Wohnungssuche"]["checked"] = "2026-01-01T00:00:00Z"
            watch.STATE_FILE.write_text(json.dumps(s2))
            watch.main()
        assert len(msgs) == 1 and msgs[0].startswith("WGLi Wohnungssuche"), msgs


def test_howoge_request():
    import howoge
    l = {"url": "https://www.howoge.de/wohnungen-gewerbe/wohnungssuche/detail/1771-1-1.html?t=ibw"}
    gets = []

    def get(url, **kw):
        gets.append(url)
        return mock.Mock(text=HOWOGE_FORM if "showVisitForm" in url else HOWOGE_DETAIL, status_code=200)

    with mock.patch("wbm_bot.HTTP.get", get), mock.patch("wbm_bot.HTTP.post") as post:
        assert howoge.send_request(l, PERSON, send=False)[0] == "trockenlauf"
        post.assert_not_called()
        post.return_value = mock.Mock(status_code=200, text="ok")
        status, info = howoge.send_request(l, PERSON, send=True)
    assert status == "unklar" and "Bestätigungslink" in info, (status, info)
    assert gets[1].startswith("https://www.howoge.de/immobiliensuche/") and "obid%5D=1771-1-1" in gets[1]
    url, kw = post.call_args[0][0], post.call_args[1]
    assert post.call_count == 1 and "doiSend" in url and url.startswith("https://www.howoge.de/immobiliensuche/"), url
    d = kw["data"]
    assert d[f"{HV}[visitRequest][firstName]"] == "Max" and d[f"{HV}[visitRequest][lastName]"] == "Mustermann"
    assert d[f"{HV}[visitRequest][email]"] == "max@example.com" and d[f"{HV}[__trustedProperties]"] == "TOKEN"
    assert d[f"{HV}[visitRequest][immoobject]"] == "9820" and len(d) == 7 and kw["headers"]["Referer"] == gets[1]
    # vergeben (kein Knopf), Captcha oder Serverfehler: nichts senden bzw. als Fehler melden
    with mock.patch("wbm_bot.HTTP.get", lambda url, **kw: mock.Mock(text="<p>weg</p>", status_code=200)), \
            mock.patch("wbm_bot.HTTP.post") as post:
        assert howoge.send_request(l, PERSON, send=True)[0] == "fehler"
        post.assert_not_called()
    captcha = HOWOGE_FORM.replace("</form>", '<div class="frc-captcha"></div></form>')
    with mock.patch("wbm_bot.HTTP.get", lambda url, **kw: mock.Mock(
            text=captcha if "showVisitForm" in url else HOWOGE_DETAIL, status_code=200)), mock.patch("wbm_bot.HTTP.post") as post:
        status, info = howoge.send_request(l, PERSON, send=True)
        assert status == "fehler" and "Captcha" in info
        post.assert_not_called()
    # nur echte Bestätigungslinks der HOWOGE werden geöffnet
    assert howoge.doi_links([DOI, "https://www.howoge.de/datenschutz.html", DOI.replace("https://www.howoge.de", "https://boese.example"),
                             DOI.replace("https://", "http://"), "https://www.howoge.de.boese.example/bewerbungsprozess/doi.html"]) == [DOI, DOI]  # http wird zu https


def test_ibw_requests_howoge_and_confirms_by_mail():
    import ibw_bot, mail_check
    from email.message import EmailMessage
    pages = {1: ibw_card(30, company="howoge") + ibw_card(31, company="degewo"), 2: ""}
    sent, opened, msgs, degewo_calls = [], [], [], []

    def get(url, params=None, **kw):
        if url == ibw_bot.URL:
            return mock.Mock(text=pages.get(params["page"], ""), status_code=200)
        if url == DOI:
            opened.append(url)
        return mock.Mock(text=HOWOGE_FORM if "showVisitForm" in url else HOWOGE_DETAIL, status_code=200)

    def post(url, **kw):
        sent.append(url)
        return mock.Mock(status_code=200, text="ok")

    env = {"WBM_NAME": "M", "WBM_VORNAME": "M", "WBM_EMAIL": "m@x.de", "MAX_WARM_SEND": "800", "WBM_SEND": "1"}
    five = rating.Rated("★★★★★ (5/5)", "top", 5, 90, {})
    old_file = offers.FILE
    with tempfile.TemporaryDirectory() as td:
        offers.FILE = Path(td) / "docs" / "offers.json"
        ibw_bot.SEEN_FILE, wbm_bot.STATS_FILE = Path(td) / "seen_ibw.json", Path(td) / "stats.json"
        ibw_bot.SEEN_FILE.write_text("[1]")   # nicht der allererste Lauf
        try:
            with mock.patch.dict(os.environ, env), mock.patch("wbm_bot.HTTP.get", get), mock.patch("wbm_bot.HTTP.post", post), \
                    mock.patch("ibw_bot.time.sleep"), mock.patch("wbm_bot.notify", side_effect=msgs.append), \
                    mock.patch("ibw_bot.rated", return_value=five), \
                    mock.patch.dict(ibw_bot.SENDERS, {"degewo": lambda l, p, s: degewo_calls.append(l["id"]) or ("unklar", "test")}):
                ibw_bot.main()
                ibw_bot.main()
                o = offers.load()
                # beide genau einmal angefragt: HOWOGE per POST, degewo über den Browser (hier ersetzt)
                assert len(sent) == 1 and "doiSend" in sent[0], sent
                assert degewo_calls == [31], degewo_calls
                assert o["offers"]["ibw-30"]["requested"] == "unklar" and o["offers"]["ibw-30"]["confirm"] == "offen"
                assert o["offers"]["ibw-31"]["requested"] == "unklar"
                assert len(msgs) == 2 and "Anfrage: unklar" in msgs[0] and "Anfrage: unklar" in msgs[1], msgs
                # Bestätigungsmail der HOWOGE: Link öffnen, Anfrage gilt als raus, kein Push
                m = EmailMessage()
                m["Message-ID"], m["From"], m["Subject"] = "<d1@howoge.de>", "HOWOGE <noreply@howoge.de>", "Bitte bestätigen Sie Ihre Anfrage"
                m.set_content("Bitte HTML ansehen")
                m.add_alternative(f'<p>Bitte bestätigen Sie: <a href="{DOI.replace("&", "&amp;")}">hier klicken</a></p>', subtype="html")
                seen = set()
                assert mail_check.process([m], o, seen, datetime_now()) == []
                assert opened == [DOI] and o["offers"]["ibw-30"]["requested"] == "gesendet"
                assert o["offers"]["ibw-30"]["confirm"] == "bestaetigt" and "reply" not in o["offers"]["ibw-30"]
                # Bestätigungsmail ohne offenen Vorgang des Bots (z.B. von Hand angefragt): Link trotzdem öffnen
                m2 = EmailMessage()
                m2["Message-ID"], m2["From"], m2["Subject"] = "<d2@howoge.de>", "noreply@howoge.de", "Bestätigung"
                m2.set_content(f"Link: {DOI}")
                assert mail_check.process([m2], o, seen, datetime_now()) == [] and opened == [DOI, DOI]
        finally:
            offers.FILE = old_file
    # Miete über der Einkommensgrenze (750 > 700): melden, aber nicht anfragen
    sent.clear()
    with tempfile.TemporaryDirectory() as td:
        offers.FILE = Path(td) / "docs" / "offers.json"
        ibw_bot.SEEN_FILE, wbm_bot.STATS_FILE = Path(td) / "seen_ibw.json", Path(td) / "stats.json"
        ibw_bot.SEEN_FILE.write_text("[1]")
        try:
            with mock.patch.dict(os.environ, {**env, "MAX_WARM_SEND": "700"}), mock.patch("wbm_bot.HTTP.get", get), \
                    mock.patch("wbm_bot.HTTP.post", post), mock.patch("ibw_bot.time.sleep"), \
                    mock.patch("wbm_bot.notify", side_effect=msgs.append), mock.patch("ibw_bot.rated", return_value=five):
                ibw_bot.main()
            assert sent == [] and "Anfrage" not in msgs[-2] and offers.load()["offers"]["ibw-30"].get("requested") is None
        finally:
            offers.FILE = old_file
    # scharf ohne MAX_WARM_SEND: keine Mietgrenze, es wird angefragt
    sent.clear()
    with tempfile.TemporaryDirectory() as td:
        offers.FILE = Path(td) / "docs" / "offers.json"
        ibw_bot.SEEN_FILE, wbm_bot.STATS_FILE = Path(td) / "seen_ibw.json", Path(td) / "stats.json"
        ibw_bot.SEEN_FILE.write_text("[1]")
        try:
            with mock.patch.dict(os.environ, {**env, "MAX_WARM_SEND": ""}), mock.patch("wbm_bot.HTTP.get", get), \
                    mock.patch("wbm_bot.HTTP.post", post), mock.patch("ibw_bot.time.sleep"), \
                    mock.patch("wbm_bot.notify", side_effect=msgs.append), mock.patch("ibw_bot.rated", return_value=five):
                ibw_bot.main()
            assert len(sent) == 1 and offers.load()["offers"]["ibw-30"]["requested"] == "unklar"
        finally:
            offers.FILE = old_file
    # ohne WBM_SEND=1 wird nichts abgeschickt (Trockenlauf)
    sent.clear()
    with tempfile.TemporaryDirectory() as td:
        offers.FILE = Path(td) / "docs" / "offers.json"
        ibw_bot.SEEN_FILE, wbm_bot.STATS_FILE = Path(td) / "seen_ibw.json", Path(td) / "stats.json"
        ibw_bot.SEEN_FILE.write_text("[1]")
        try:
            with mock.patch.dict(os.environ, {**env, "WBM_SEND": ""}), mock.patch("wbm_bot.HTTP.get", get), \
                    mock.patch("wbm_bot.HTTP.post", post), mock.patch("ibw_bot.time.sleep"), \
                    mock.patch("wbm_bot.notify", side_effect=msgs.append), mock.patch("ibw_bot.rated", return_value=five):
                ibw_bot.main()
            assert sent == [] and "Anfrage: trockenlauf" in msgs[-2] and offers.load()["offers"]["ibw-30"].get("requested") is None
        finally:
            offers.FILE = old_file


def test_howoge_real_confirmation_mail():
    """Nachbau der echten Mail vom 15.10.2026: Link nur im Text-Teil, mit http:// und in
    Klammern; im HTML-Teil nur ein Klickzähler. Wurde damals fälschlich als Einladung gewertet."""
    import mail_check
    from datetime import datetime, timedelta, timezone
    from email.message import EmailMessage
    now = datetime(2026, 10, 15, 9, 44, tzinfo=timezone.utc)
    link = ("http://www.howoge.de/immobiliensuche/wohnungssuche/besichtigung-vereinbaren/bewerbungsprozess/"
            "doi.html?type=doi&identifier=m@x.de&values=Wb+n4/M3=&lang=de")

    def mail(mid, with_link=True):
        m = EmailMessage()
        m["Message-ID"], m["From"], m["Subject"] = mid, "noreply@mailings.howoge.de", "Bitte bestätigen Sie Ihre Anmeldung"
        m.set_content("Sie haben mit dieser E-Mail-Adresse eine Besichtigungsanfrage für eine unserer Wohnungen gestellt.\n"
                      + (f"[ Anfrage bestätigen]({link})\n" if with_link else "Anfrage bestätigen\n"))
        m.add_alternative('<a href="https://r.sib.howoge.de/tr/cl/abc">Anfrage bestätigen</a>', subtype="html")
        return m

    def store(requested_at):
        return {"offers": {
            "ibw-1": {"address": "Rupprechtstraße 27, 10317 Berlin", "requested": "unklar", "confirm": "offen",
                      "requested_at": requested_at}}}

    opened = []
    get = lambda url, **kw: opened.append(url) or mock.Mock(status_code=200)
    with mock.patch("wbm_bot.HTTP.get", get):
        st = store("2026-10-15T09:42:18Z")
        assert mail_check.process([mail("<a@howoge.de>")], st, set(), now) == []
        assert opened == [link.replace("http://", "https://")], opened
        assert st["offers"]["ibw-1"]["confirm"] == "bestaetigt" and st["offers"]["ibw-1"]["requested"] == "gesendet"
        # Link nicht erkannt: keine "Einladung", sondern Hinweis zum Selbst-Klicken
        st = store("2026-10-15T09:42:18Z")
        notes = mail_check.process([mail("<b@howoge.de>", with_link=False)], st, set(), now)
        assert len(notes) == 1 and "selbst anklicken" in notes[0] and "EINLADUNG" not in notes[0], notes
        assert st["offers"]["ibw-1"]["confirm"] == "offen" and len(opened) == 1
        # nach 24 Stunden ist die alte Anfrage abgelaufen: eine neue Mail gehört nicht mehr zu ihr
        st = store("2026-10-15T09:42:18Z")
        assert mail_check.process([mail("<c@howoge.de>")], st, set(), now + timedelta(days=2)) == []
        assert st["offers"]["ibw-1"]["confirm"] == "abgelaufen" and st["offers"]["ibw-1"]["requested"] == "unklar"


def test_mail_check_only_every_10_minutes():
    """Postfach nur alle 10 Minuten öffnen, außer eine HOWOGE-Bestätigung wartet."""
    import mail_check
    from datetime import datetime, timedelta
    old_files = (offers.FILE, wbm_bot.STATS_FILE, mail_check.SEEN_FILE)
    with tempfile.TemporaryDirectory() as td:
        offers.FILE = Path(td) / "docs" / "offers.json"
        wbm_bot.STATS_FILE, mail_check.SEEN_FILE = Path(td) / "stats.json", Path(td) / "mail_seen.json"
        try:
            env = {"MAIL_USER": "u", "MAIL_APP_PASSWORD": "p"}
            with mock.patch.dict(os.environ, env), mock.patch("mail_check.fetch_messages", return_value=[]) as fetch:
                mail_check.main()
                mail_check.main()  # gleich danach: übersprungen
                assert fetch.call_count == 1
                stats = json.loads(wbm_bot.STATS_FILE.read_text())
                earlier = datetime.now(wbm_bot.TZ) - timedelta(minutes=11)
                stats["mail_checked_at"] = offers.iso(earlier)
                wbm_bot.STATS_FILE.write_text(json.dumps(stats))
                mail_check.main()  # 11 Minuten später: wieder
                assert fetch.call_count == 2
                store = offers.load()
                store["offers"]["ibw-1"] = {"confirm": "offen"}
                offers.save(store, datetime.now(wbm_bot.TZ))
                mail_check.main()  # Bestätigung offen: jedes Mal
                assert fetch.call_count == 3
        finally:
            offers.FILE, wbm_bot.STATS_FILE, mail_check.SEEN_FILE = old_files


def test_mail_other_companies():
    """Eingangsbestätigung (Gewobag/Stadt und Land), zweites Formular (degewo), Absage, alte Mails."""
    import mail_check
    from datetime import datetime, timezone
    from email.message import EmailMessage
    now = datetime(2026, 10, 23, 17, 0, tzinfo=timezone.utc)

    def mail(mid, sender, subject, body, date="Fri, 23 Oct 2026 16:43:58 +0000"):
        m = EmailMessage()
        m["Message-ID"], m["From"], m["Subject"], m["Date"] = mid, sender, subject, date
        m.set_content(body)
        return m

    eingang = mail("<g1@gewobag.de>", "do-not-reply@gewobag.de", 'Formularbestätigung - Immobilienanfrage "Vorfristig"',
                   "Sehr geehrter Herr M,\nwir danken Ihnen für das Ausfüllen des Formulars.\n"
                   "Grellstr. 47A, 10409 Berlin\n508,37 € Kaltmiete")
    formular = mail("<d1@degewo.de>", "do-not-reply@degewo.de", 'Bestätigung Ihrer Anfrage - Immobilienanfrage "Britz"',
                    "vielen Dank für Ihr Interesse an der Wohnung.\nBitte füllen Sie das beigefügte Formular aus, damit wir "
                    "Ihre Anfrage aufnehmen können.\nFormular ausfüllen:\nhttps://vermietung.degewo.de/1/2/property/"
                    "application/form/3/4/5\nFritz-Reuter-Allee 11, 12359 Berlin")
    absage = mail("<s1@wohnungshelden.de>", "do-not-reply@wohnungshelden.de", "Neue Nachricht - Immobilienanfrage",
                  "Leider müssen wir Ihnen mitteilen, dass das von Ihnen gewählte Mietobjekt bereits vergeben ist.\n"
                  "Grellstr. 47A, 10409 Berlin")
    alt = mail("<d2@degewo.de>", "do-not-reply@degewo.de", "Bestätigung Ihrer Anfrage",
               "Bitte füllen Sie das beigefügte Formular aus\nhttps://vermietung.degewo.de/9/application/form/9\n"
               "Teststraße 1, 10115 Berlin", date="Mon, 12 Oct 2026 10:00:00 +0000")
    store = {"offers": {
        "g": {"address": "Grellstraße 47A, 10409 Berlin", "company": "gewobag"},
        "d": {"address": "Fritz-Reuter-Allee 11, 12359 Berlin", "company": "degewo"},
        "t": {"address": "Teststraße 1, 10115 Berlin", "company": "degewo"},
    }}
    import degewo_form
    old_pending = degewo_form.PENDING
    with tempfile.TemporaryDirectory() as td:
        degewo_form.PENDING = Path(td) / "forms.json"
        try:
            store["offers"]["g"]["form_url"] = "https://alt/"  # früher öffentlich gespeichert: muss weg
            notes = mail_check.process([eingang, formular, absage, alt], store, set(), now)
            pending = json.loads(degewo_form.PENDING.read_text())
        finally:
            degewo_form.PENDING = old_pending
    o = store["offers"]
    assert o["g"]["requested"] == "gesendet" and o["g"]["via"] == "mail" and o["g"]["reply"] == "absage"
    assert o["d"]["confirm"] == "formular" and o["t"]["confirm"] == "formular"  # alte Mail: trotzdem eingetragen
    assert not any("form_url" in x for x in o.values())  # persönlicher Link nie in der öffentlichen Datei
    # nur das frische Formular wird gleich vom Bot ausgefüllt; kein Push nötig
    assert pending == [{"url": "https://vermietung.degewo.de/1/2/property/application/form/3/4/5", "key": "d",
                        "where": "Fritz-Reuter-Allee 11, 12359 Berlin"}], pending
    assert notes == [], notes


DEGEWO_FORM = """<!doctype html><html><head><meta charset="utf-8"></head><body><form id="f" onsubmit="return false">
<div><label for="t">Telefonnummer *</label><input id="t" type="text" required></div>
<div><label for="p">Anzahl einziehende Personen *</label><input id="p" type="number" required></div>
<div><label for="k">davon Anzahl Kinder *</label><input id="k" type="number" required></div>
<div><label for="e">Monatliches Haushaltsnettoeinkommen in Euro *</label><input id="e" type="number" required></div>
<div><span id="ql">Stellen Sie diese Wohnungsanfrage für sich selbst oder für eine andere Person/einen Dritten? *</span>
<div role="combobox" aria-labelledby="ql" tabindex="0" id="cb" onclick="document.getElementById('lb').hidden=false">Bitte wählen</div>
<div role="listbox" id="lb" hidden>
 <div role="option" onclick="pick(this)">Für eine andere Person</div><div role="option" onclick="pick(this)">Für mich selbst</div>
</div></div>
<button type="submit" onclick="send()">Absenden</button></form>
<script>
function pick(o){ document.getElementById('cb').textContent=o.textContent; document.getElementById('lb').hidden=true; }
function send(){ window.sent={t:t.value,p:p.value,k:k.value,e:e.value,cb:cb.textContent};
  document.body.innerHTML='<p>Vielen Dank, Ihre Angaben wurden übermittelt.</p>'; }
</script></body></html>"""


def test_degewo_form_fill():
    """Zweites degewo-Formular im echten Browser (Nachbau mit denselben Beschriftungen)."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("übersprungen: playwright fehlt")
        return
    import degewo_form
    with tempfile.TemporaryDirectory() as td:
        page_file = Path(td) / "form.html"
        page_file.write_text(DEGEWO_FORM)
        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path=os.environ.get("CHROMIUM_PATH") or None)
            item = {"url": page_file.as_uri(), "key": "d", "where": "X"}
            dry = degewo_form.run([item], "0151 2345", "2400", False, browser)
            assert [r[1] for r in dry] == ["trockenlauf"], dry
            res = degewo_form.run([item], "0151 2345", "2400", True, browser)
            assert [r[1] for r in res] == ["gesendet"], res
            page = browser.new_page()  # Werte prüfen: Seite erneut ausfüllen und abfangen
            page.goto(item["url"])
            degewo_form.fill(page, "0151 2345", "2400", True)
            assert page.evaluate("window.sent") == {"t": "0151 2345", "p": "1", "k": "0", "e": "2400",
                                                    "cb": "Für mich selbst"}
            browser.close()


def test_fetch_messages_one_search_and_only_new():
    """Eine Gmail-Suche, Kopfzeilen für alle, ganze Mail nur für neue."""
    import mail_check
    from datetime import datetime, timezone
    def raw(mid, frm):
        return f"Message-ID: {mid}\r\nFrom: {frm}\r\nSubject: Test\r\nDate: Wed, 28 Oct 2026 10:00:00 +0000\r\n\r\nText".encode()
    mails = {b"1": raw("<a@degewo.de>", "do-not-reply@degewo.de"), b"2": raw("<b@wbm.de>", "info@wbm.de"),
             b"3": raw("<c@newsletter.gewobag.de>", "no-reply@newsletter.gewobag.de")}
    box = mock.Mock()
    box.search.return_value = ("OK", [b"1 2 3"])
    def fetch(nums, what):
        if "HEADER" in what:
            return "OK", sum(([(n + b" (BODY[HEADER] {9}", mails[n]), b")"] for n in nums.split(b",")), [])
        return "OK", [(nums + b" (BODY[] {9}", mails[nums]), b")"]
    box.fetch.side_effect = fetch
    known = {mail_check.mail_id(mail_check.email.message_from_bytes(mails[b"2"]))}
    with mock.patch("mail_check.imaplib.IMAP4_SSL", return_value=box):
        got = mail_check.fetch_messages("u", "p", datetime(2026, 10, 28, tzinfo=timezone.utc), known)
    assert [m["Message-ID"] for m in got] == ["<a@degewo.de>"], got  # bekannte und Newsletter nicht geladen
    assert box.search.call_count == 1 and "X-GM-RAW" in box.search.call_args[0]
    assert "degewo.de" in box.search.call_args[0][2] and "-from:newsletter" in box.search.call_args[0][2]


def datetime_now():
    from datetime import datetime, timezone
    return datetime(2026, 10, 13, 19, 0, tzinfo=timezone.utc)




def test_howoge_portal_buttons():
    """Nur Annehmen-Knöpfe klicken, nie Absagen."""
    import howoge_portal as h
    ok = lambda t: bool(h.CONFIRM.search(t)) and not h.NEVER.search(t)
    assert ok("Termin bestätigen") and ok("Bestätigen") and ok("Termin buchen") and ok("Buchen")
    assert not ok("Termin absagen") and not ok("Absagen") and not ok("Termin nicht wahrnehmen")
    assert not ok("Termine anzeigen") and not ok("Anmelden") and not ok("Abbrechen")


def test_howoge_portal_mails():
    """HOWOGE-Portal (easysquare): Eingang ist kein Alarm, die Einladung schon (dringend)."""
    import mail_check
    import wbm_bot
    from datetime import datetime, timezone
    from email.message import EmailMessage
    assert "easysquare.com" in mail_check.SENDERS
    now = datetime(2026, 11, 10, 14, 30, tzinfo=timezone.utc)

    def mail(mid, subject, body):
        m = EmailMessage()
        m["Message-ID"], m["From"], m["Subject"] = mid, "HOWOGE Portal <noreply@easysquare.com>", subject
        m["Date"] = "Tue, 10 Nov 2026 14:02:25 +0000"
        m.set_content(body)
        return m

    eingang = mail("<e1@x>", "Anfrage zu Wohnungsangebot: Rotkamp 9, 0301, 13053 Berlin",
                   "Wir werden in den nächsten Tagen nach einem automatisierten Zufallsverfahren zu "
                   "Sammelbesichtigungen einladen. Sollten Sie keine Einladung erhalten, ...")
    registrieren = mail("<e2@x>", "Ihre Anfrage zur Immobilie Rotkamp 9, 0301, 13053 Berlin",
                        "Damit wir Ihre Anfrage bearbeiten und Ihnen gegebenenfalls eine Einladung zuschicken können")
    einladung = mail("<e3@x>", "Einladung Terminbuchung Rotkamp 9, 0301, 13053 Berlin",
                     "wir freuen uns, Ihnen zu Rotkamp 9 in 13053 Berlin einen Besichtigungstermin anbieten zu können. "
                     "Bitte loggen Sie sich zuerst im Portal ein und bestätigen Sie innerhalb der nächsten 24 Stunden "
                     "den vorgeschlagenen Termin. Falls Sie den Termin nicht wahrnehmen können, bitten wir Sie, "
                     "rechtzeitig abzusagen.\n\nTerminbestätigung: [Link zu Termin buchen](https://portal1s.easysquare.com/x)")
    # 1.12.2026: wegen "Terminbestätigung" unten als Eingang gewertet, keine Push-Meldung
    store = {"offers": {"r": {"address": "Rotkamp 9, 13053 Berlin", "company": "howoge", "requested": "gesendet"}}}
    notes = mail_check.process([eingang, registrieren], store, set(), now)
    assert notes == [] and store["offers"]["r"].get("reply") is None, (notes, store)
    gebucht = mail("<e4@x>", "Terminbestätigung: Rotkamp 9, 0301, 13053 Berlin",
                   "wir freuen uns, Ihnen einen Besichtigungstermin (AP944802) bestätigen zu können. "
                   "Bringen Sie bitte unbedingt ein Ausweisdokument mit")
    assert mail_check.process([gebucht], store, set(), now) == [] and store["offers"]["r"].get("reply") is None
    gebucht2 = mail("<e6@x>", "Terminbestätigung: Rotkamp 9, 0301, 13053 Berlin",
                    "Der Termin findet in Rotkamp 9, 0301, 13053 Berlin am 20.11.2026 um 13:00 Uhr statt.")
    mail_check.process([gebucht2], store, set(), now)
    assert store["offers"]["r"]["termin"] == "2026-11-20T12:00:00Z", store  # 13 Uhr Berlin = 12 Uhr UTC
    erinnerung = mail("<e5@x>", "Erinnerung Besichtigungstermin - Rotkamp 9, 0301, 13053 Berlin",
                      "in Kürze findet Ihr Wohnungsbesichtigungstermin (AP944802) statt. Unser Serviceteam freut sich, "
                      "Sie am 20.11.2026 um 13:00 Uhr in der Rotkamp 9 zu begrüßen.")
    assert mail_check.process([erinnerung], store, set(), now) == [] and store["offers"]["r"].get("reply") is None
    import howoge_portal
    pending = howoge_portal.PENDING
    howoge_portal.PENDING = Path(tempfile.mkdtemp()) / "termine.json"
    try:
        notes = mail_check.process([einladung], store, set(), now)
        # Einladung geht an howoge_portal.py, das den Termin im Portal bestätigt
        assert json.loads(howoge_portal.PENDING.read_text()) == [{"key": "r", "where": "Rotkamp 9, 13053 Berlin"}]
        auskunft = mail("<e7@x>", "Ihr Interesse Rotkamp 9, 0301, 13053 Berlin",
                        "Um Ihre Anfrage weiter bearbeiten zu können, bitten wir Sie, weitere Informationen zu Ihrem "
                        "Haushalt hochzuladen: [ Link in die Selbstauskunft](https://portal1s.easysquare.com/x)")
        chance = mail_check.process([auskunft], store, set(), now)
        assert len(chance) == 1 and chance[0].startswith("HOWOGE-CHANCE") and "WBM" not in chance[0], chance
    finally:
        howoge_portal.PENDING = pending
    assert store["offers"]["r"]["reply"] == "selbstauskunft"
    assert len(notes) == 1 and notes[0].startswith("EINLADUNG"), notes
    assert "Rotkamp 9" in notes[0] and "24 Stunden" in notes[0]
    assert wbm_bot.push_headers(notes[0], urgent=True)["Priority"] == "urgent"


def test_keep_requested_photos():
    """Fotos angefragter Wohnungen werden gesichert, die Liste zeigt dann die Kopien; Ordner von
    Angeboten, die aus der Liste fliegen, werden gelöscht."""
    import offers
    import wbm_bot
    from datetime import datetime, timezone
    old = offers.PHOTO_DIR
    with tempfile.TemporaryDirectory() as td:
        offers.PHOTO_DIR = Path(td) / "img"
        try:
            store = {"offers": {
                "a": {"requested": "gesendet", "images": ["https://x.de/1.jpg", "https://x.de/2.jpg", "https://x.de/kaputt.jpg"]},
                "b": {"images": ["https://x.de/3.jpg"]},  # nicht angefragt: bleibt, wie es ist
            }}

            def get(url, **kw):
                if "kaputt" in url:
                    return mock.Mock(status_code=404, headers={}, content=b"")
                return mock.Mock(status_code=200, headers={"Content-Type": "image/jpeg"}, content=b"JPEG" + url.encode())

            with mock.patch("wbm_bot.HTTP.get", side_effect=get) as g:
                wbm_bot.keep_requested_photos(store)
                wbm_bot.keep_requested_photos(store)  # nur einmal pro Angebot
                assert g.call_count == 3, g.call_count
            imgs = store["offers"]["a"]["images"]
            assert len(imgs) == 2 and all(u.startswith("img/") for u in imgs), imgs
            assert (offers.PHOTO_DIR / imgs[0][4:]).read_bytes() == b"JPEGhttps://x.de/1.jpg"
            assert store["offers"]["b"]["images"] == ["https://x.de/3.jpg"]
            # erneutes Eintragen (z.B. nächster Fund) überschreibt die Kopien nicht
            offers.add(store, "a", {"images": ["https://x.de/1.jpg"], "online_since": None}, datetime.now(timezone.utc))
            assert store["offers"]["a"]["images"] == imgs
            # Links überschrieben (Fehler vom 20.11.2026): beim Speichern wieder auf die Kopien zeigen
            store["offers"]["a"]["images"] = ["https://x.de/1.jpg"]
            offers.relink_kept_photos(store)
            assert store["offers"]["a"]["images"] == imgs, store["offers"]["a"]
            # Nachprüfen der Fotos (ibw_bot.add_missing_photos) ersetzt gesicherte Kopien nie
            import ibw_bot
            store["offers"]["ibw-9"] = {**store["offers"]["a"], "url": "https://example.org/9"}
            with mock.patch("ibw_bot.company_page", return_value=(False, ["https://x.de/neu.jpg"], [])):
                ibw_bot.add_missing_photos(store)
            assert store["offers"]["ibw-9"]["images"] == imgs
            del store["offers"]["ibw-9"]
            # Angebot weg aus der Liste: Ordner wird gelöscht
            folder = offers.PHOTO_DIR / imgs[0].split("/")[1]
            assert folder.is_dir()
            del store["offers"]["a"]
            offers.drop_unused_photos(store)
            assert not folder.exists()
        finally:
            offers.PHOTO_DIR = old


def test_mail_texts_encrypted_with_offer():
    """Mails landen verschlüsselt beim Angebot (die Liste ist öffentlich); nachträglich auch ältere."""
    import mail_check
    import secret_box
    from datetime import datetime, timezone
    from email.message import EmailMessage
    now = datetime(2026, 11, 17, 11, 0, tzinfo=timezone.utc)

    def mail(mid, subject, body, sender="WBM <vermietung@wbm.de>"):
        m = EmailMessage()
        m["Message-ID"], m["From"], m["Subject"] = mid, sender, subject
        m["Date"] = "Tue, 17 Nov 2026 10:30:00 +0000"
        m.set_content(body)
        return m

    absage = mail("<w1@wbm.de>", "Ihre Anfrage Muskauer Strasse 22",
                  "Sehr geehrter Herr Perlbach,\nleider können wir Ihnen für die Wohnung Muskauer Strasse 22, "
                  "10997 Berlin keinen Termin anbieten. Telefon 0170 1234567")
    store = {"offers": {"m": {"address": "Muskauer Strasse 22, 10997 Berlin", "requested": "gesendet"}}}
    mail_check.process([absage], store, set(), now, "geheim")
    mails = store["offers"]["m"]["mails"]
    assert len(mails) == 1 and mails[0]["kind"] == "absage" and mails[0]["from"] == "wbm.de", mails
    raw = json.dumps(store)
    assert "Perlbach" not in raw and "0170" not in raw and "Muskauer Strasse 22\"" not in raw.replace("address", "")
    opened = secret_box.unseal("geheim", mails[0]["box"])
    assert "Perlbach" in opened["text"] and opened["subject"] == "Ihre Anfrage Muskauer Strasse 22", opened
    # dieselbe Mail nicht doppelt, ohne Schlüssel gar nichts
    mail_check.process([absage], store, set(), now, "geheim")
    assert mail_check.backfill([absage], store, "geheim") == 0 and len(store["offers"]["m"]["mails"]) == 1
    other = {"offers": {"m": {"address": "Muskauer Strasse 22, 10997 Berlin", "requested": "gesendet"}}}
    mail_check.process([absage], other, set(), now, "")
    assert "mails" not in other["offers"]["m"]
    # Nachtragen: ältere Mails ohne Nebenwirkungen; HOWOGE-Bestätigungen (Links) nie
    doi = mail("<h1@howoge.de>", "Bitte bestätigen Sie Ihre Anmeldung", "Bitte bestätigen Sie Ihre Anmeldung. "
               "Muskauer Strasse 22", sender="noreply@mailings.howoge.de")
    assert mail_check.backfill([absage, doi], other, "geheim") == 1
    assert [m["kind"] for m in other["offers"]["m"]["mails"]] == ["absage"]


def test_wbm_selbstauskunft_is_a_chance_not_a_rejection():
    """WBM-Mail 'Selbstauskunft' (enthält 'leider' und 'Absagen'): dringender Hinweis statt Absage."""
    import mail_check
    from datetime import datetime, timezone
    from email.message import EmailMessage
    now = datetime(2026, 11, 17, 10, 40, tzinfo=timezone.utc)
    m = EmailMessage()
    m["Message-ID"], m["From"], m["Date"] = "<s1@wbm.de>", "noreply@wbm.de", "Tue, 17 Nov 2026 10:32:00 +0000"
    m["Subject"] = "Ihre Wohnungsanfrage - Selbstauskunft WBM Wohnungsbaugesellschaft Berlin-Mitte mbH"
    m.set_content("über die Fotodokumentation anbei, haben Sie die Möglichkeit, folgendes Objekt anzusehen:\n"
                  "2.0 Zimmer, 54.79 m², Etage: EG, 656.09 € Gesamtmiete Muskauer Straße 22, 10997 Berlin\n"
                  "Sollten Sie Interesse an einer Anmietung haben, können Sie im Folgenden Ihr Profil innerhalb der "
                  "nächsten 24 Stunden vervollständigen. ... können leider nicht berücksichtigt werden. Absagen "
                  "versenden wir ausschließlich an Personen, die wir zu einem Besichtigungstermin eingeladen haben.")
    store = {"offers": {"m": {"address": "Muskauer Strasse 22, 10997 Berlin", "requested": "gesendet", "company": "wbm"}}}
    notes = mail_check.process([m], store, set(), now)
    assert store["offers"]["m"]["reply"] == "selbstauskunft", store
    assert len(notes) == 1 and notes[0].startswith("WBM-CHANCE") and "Muskauer" in notes[0] and "24 Stunden" in notes[0]


def test_floor_plans():
    """Grundriss je Gesellschaft erkennen (Aufbau wie auf den echten Seiten, 20.11.2026)."""
    import ibw_bot
    import wbm_bot
    gewobag = """<img src="/wp-content/uploads/gewo-immo-media/0100-01608-0401-0252/gewobag_53f7.gif" alt="Grundriss">
    <img src="/wp-content/uploads/gewo-immo-media/0100-01608-0401-0252/gewobag_aaaa.jpg" alt="Wohnzimmer">"""
    assert ibw_bot.floor_plans(gewobag, "https://www.gewobag.de/x/") == [
        "https://www.gewobag.de/wp-content/uploads/gewo-immo-media/0100-01608-0401-0252/gewobag_53f7.gif"]
    degewo = """<figure><picture><img src="/fileadmin/_processed_/a/b/csm_plan_1a2b3c4d5e.jpg"
    data-srcset="/fileadmin/_processed_/a/b/csm_plan_1a2b3c4d5e.jpg 600w, /fileadmin/plan.jpg 1600w"></picture>
    <figcaption class="c-figure__figcaption"> MedienGrundrissPrimärbild.jpg </figcaption></figure>
    <figure><img src="/fileadmin/bad.jpg"><figcaption>MedienBildPrimärbild.jpg</figcaption></figure>"""
    assert ibw_bot.floor_plans(degewo, "https://www.degewo.de/de/properties/W1.html") == ["https://www.degewo.de/fileadmin/plan.jpg"]
    wbm = """<div class="openimmo-detail__layout"><h3 class="openimmo-detail__layout-title">Grundriss</h3>
    <a href="/fileadmin/user_upload/tx_openimmo/connection-3/images/79040-5e6e.jpg"><img alt="Bilder Grundriss"
    src="/fileadmin/user_upload/tx_openimmo/connection-3/images/79040-5e6e.jpg"></a></div>
    <img src="/fileadmin/user_upload/tx_openimmo/connection-3/images/79040-foto.jpg">"""
    d = wbm_bot.expose_details(wbm, "https://www.wbm.de/x/")
    assert d["plans"] == ["https://www.wbm.de/fileadmin/user_upload/tx_openimmo/connection-3/images/79040-5e6e.jpg"], d
    assert d["images"] == ["https://www.wbm.de/fileadmin/user_upload/tx_openimmo/connection-3/images/79040-foto.jpg"], d
    assert ibw_bot.floor_plans("<img src='/a.jpg' alt='Küche'>", "https://x.de/") == []

def test_restore_deleted_offers():
    from datetime import datetime, timedelta, timezone
    now = datetime(2026, 11, 25, 18, 0, tzinfo=timezone.utc)
    with tempfile.TemporaryDirectory() as td:
        f = Path(td) / "r.json"
        f.write_text(json.dumps({"a": {"online_since": offers.iso(now - timedelta(days=2))},
                                 "b": {"online_since": offers.iso(now - timedelta(days=9))},
                                 "c": {"online_since": offers.iso(now), "title": "alt"}}))
        store = {"offers": {"c": {"title": "neu"}}}
        offers.restore(store, now, f)
    assert sorted(store["offers"]) == ["a", "c"] and store["offers"]["c"]["title"] == "neu"


def test_three_rooms_listed_and_sent():
    import ibw_bot
    l = ibw_bot.parse_page(ibw_card(1, rooms="3,0"))[0]
    assert ibw_bot.matches(l)
    class R: stars = 5
    assert ibw_bot.can_request({**l, "district": True, "wbs": False}, R()) == (l["company"] in ibw_bot.SENDERS)
    four = ibw_bot.parse_page(ibw_card(3, rooms="4,0"))[0]
    assert not ibw_bot.matches(four) and not ibw_bot.can_request({**four, "district": True, "wbs": False}, R())
    two = ibw_bot.parse_page(ibw_card(2))[0]
    assert ibw_bot.can_request({**two, "district": True, "wbs": False}, R()) == (two["company"] in ibw_bot.SENDERS)


def test_mail_moves_dream_offer_to_list():
    import mail_check
    store = {"offers": {}, "dream": {"ibw-1": {"address": "Dunckerstraße 43, 10439 Berlin"}}}
    assert mail_check.find_offer(store, "Ihre Anfrage zur Wohnung Dunckerstr. 43 in Berlin", any_offer=True) == "ibw-1"
    assert "ibw-1" in store["offers"] and not store["dream"]


def test_stadtundland_photos_behind_next_image():
    import ibw_bot
    cdn = "https://d2396ha8oiavw0.cloudfront.net/wohnungshelden/stadt_und_land_Bildimport1-2024_1001_WE_6360_AA01_1001_6360.jpg.jpg"
    plan = "https://d2396ha8oiavw0.cloudfront.net/wohnungshelden/stadt_und_land_1001_6360_GE_002_MO_00022_GR01_1001_6360.jpg.jpg"
    from urllib.parse import quote
    html = (f'<img src="/_next/image?url={quote(cdn, safe="")}&w=750&q=75">'
            f'<img src="/_next/image?url={quote(plan, safe="")}&w=256&q=75">')
    base = "https://stadtundland.de/wohnungssuche/1001%2F6360%2F00022"
    plans = ibw_bot.floor_plans(html, base)
    assert plans == [plan], plans
    keys = {ibw_bot.photo_key(u) for u in plans}
    assert [u for u in ibw_bot.page_images(html, base) if ibw_bot.photo_key(u) not in keys] == [cdn]


def test_gewobag_skips_map_and_ads():
    import ibw_bot
    base = "https://www.gewobag.de/fuer-mietinteressentinnen/mietangebote/0100-01609-0701-0241"
    f = "https://www.gewobag.de/wp-content/uploads/gewo-immo-media/0100-01609-0701-0241/"
    html = (f'<a href="{f}a.jpg"><img src="{f}a.jpg" alt="Zimmer"></a>'
            f'<a href="{f}karte.jpg"><img src="{f}karte.jpg" alt="Lageplan"></a>'
            f'<img src="{f}kontakt.jpg" alt="Haben Sie Interesse? Anfrage senden">')
    assert ibw_bot.page_images(html, base) == [f + "a.jpg"]


def test_retry_request_when_button_missing():
    """7.12.2026 Grellstraße 51: Gewobag-Seite hatte den Anfrage-Knopf erst etwas später."""
    import ibw_bot
    import wohnungshelden
    from datetime import datetime, timezone
    now = datetime(2026, 12, 7, 16, 10, tzinfo=timezone.utc)
    store = {"offers": {"ibw-1": {"company": "gewobag", "url": "https://x/1", "address": "Grellstraße 51"},
                        "ibw-2": {"company": "gewobag", "url": "https://x/2"},
                        "ibw-3": {"company": "degewo", "url": "https://x/3"}},
             "request_retry": {"ibw-1": 0, "ibw-2": 0, "ibw-3": 0}}
    import degewo_anfrage
    answers = {"https://x/1": [("fehler", wohnungshelden.NO_BUTTON), ("gesendet", "ok")],
               "https://x/3": [("fehler", degewo_anfrage.NO_FORM), ("gesendet", "ok")],
               "https://x/2": [("fehler", wohnungshelden.NO_BUTTON)] * 5}
    notes = []
    send = lambda o, p, s: answers[o["url"]].pop(0)
    with mock.patch.dict(ibw_bot.SENDERS, {"gewobag": send, "degewo": send}), \
            mock.patch("wbm_bot.notify", notes.append):
        for _ in range(4):
            ibw_bot.retry_requests(store, {}, True, now)
    assert store["offers"]["ibw-1"]["requested"] == "gesendet" and store["offers"]["ibw-3"]["requested"] == "gesendet"
    assert len(notes) == 2 and all("nachgeholt" in n for n in notes)
    assert "request_retry" not in store and not store["offers"]["ibw-2"].get("requested")
    assert len(answers["https://x/2"]) == 5 - ibw_bot.REQUEST_RETRIES  # nur so oft versucht


def test_degewo_receipt_is_not_invitation():
    """7.12.2026: degewo-Eingang "Sofern wir Ihnen einen Besichtigungstermin anbieten können" war keine Einladung."""
    import mail_check
    from datetime import datetime, timezone
    from email.message import EmailMessage
    m = EmailMessage()
    m["Message-ID"], m["From"] = "<d1@x>", "degewo AG <do-not-reply@degewo.de>"
    m["Subject"] = 'Formularbestätigung - Immobilienanfrage "wohnen im Herzen von Charlottenburg"'
    m["Date"] = "Mon, 07 Dec 2026 14:01:00 +0000"
    m.set_content("danke, dass Sie das Formular ausgefüllt haben. Sofern wir Ihnen einen Besichtigungstermin anbieten "
                  "können, erhalten Sie eine weitere Nachricht von uns.\nCauerstraße 15, 10587 Berlin")
    store = {"offers": {"c": {"address": "Cauerstraße 15, 10587 Berlin", "company": "degewo", "requested": "gesendet"}}}
    notes = mail_check.process([m], store, set(), datetime(2026, 12, 7, 14, 5, tzinfo=timezone.utc))
    assert notes == [] and not store["offers"]["c"].get("reply"), (notes, store)


def test_street_number_split():
    import wohnungshelden as w
    assert w.split_street("Musterstr.21") == ("Musterstr.", "21")
    assert w.split_street("Musterstraße 21a, ") == ("Musterstraße", "21a")
    assert w.split_street("Straße des 17. Juni 110") == ("Straße des 17. Juni", "110")
    assert w.answer("text", "Nr.", [], {"strasse": "Musterstraße", "hausnummer": "7"}) == "7"
    assert w.answer("text", "Nr.", [], {"strasse": "Musterstraße"}) is None


def test_berlinovo_only_flat_photos():
    import ibw_bot
    base = "https://www.berlinovo.de/de/wohnung-id/1230-2388-3411"
    menu = "".join(f'<img src="/sites/default/files/styles/mega_menue_eintrag/public/2026-05/bild_{i}.jpg?itok=x">' for i in range(25))
    flat = '<img src="/sites/default/files/styles/object_details_thumb/public/images/wohnungen/berlinovo_abc.jpg?itok=y" alt="Bad">'
    assert ibw_bot.page_images(menu + flat, base) == ["https://www.berlinovo.de/sites/default/files/images/wohnungen/berlinovo_abc.jpg"]


def test_gewobag_reminder_is_not_rejection():
    import mail_check
    from datetime import datetime, timezone
    from email.message import EmailMessage
    m = EmailMessage()
    m["Message-ID"], m["From"] = "<g1@x>", "Gewobag <do-not-reply@gewobag.de>"
    m["Subject"] = 'Terminerinnerung - Immobilienanfrage "Renovierungsbedürftige Wohnung"'
    m["Date"] = "Mon, 14 Dec 2026 09:09:22 +0000"
    m.set_content("wir freuen uns auf den bevorstehenden Termin und möchten Sie nochmals an die Besichtigung erinnern. "
                  "Der Termin für das Objekt in 13055 Berlin, Große-Leege-Str. 75 findet am 15.12.2026 um 10:00 Uhr statt."
                  "\n\nTermin ändern/absagen:\nhttps://app.wohnungshelden.de/x")
    store = {"offers": {"g": {"address": "Große-Leege-Straße 75, 13055 Berlin", "company": "gewobag",
                              "requested": "gesendet", "reply": "einladung"}}}
    notes = mail_check.process([m], store, set(), datetime(2026, 12, 14, 9, 15, tzinfo=timezone.utc))
    o = store["offers"]["g"]
    assert o["reply"] == "einladung" and o["termin"] == "2026-12-15T09:00:00Z" and notes == [], (o, notes)


def test_house_number_with_letters():
    import mail_check
    store = {"offers": {"m": {"address": "Margaretenstraße 20HH, 10317 Berlin"}}}
    assert mail_check.find_offer(store, "Anfrage zu Wohnungsangebot: Margaretenstr. 20 HH, 0203, 10317 Berlin",
                                 any_offer=True) == "m"
    assert mail_check.norm("Dunckerstr. 43 in Berlin") == "dunckerstr 43 in berlin"


def test_unclear_wohnungshelden_request_asks_to_do_it_by_hand():
    import ibw_bot
    l = {"price": 700.0, "company": "stadtundland", "rooms": 2, "url": "https://x/1", "address": "Richardplatz 7",
         "plz": "12055", "bezirk": "Neukölln"}
    text = ibw_bot.describe(l, "★★★★", "", ("unklar", "abgeschickt, keine Bestätigung erkannt"))
    assert text.startswith("BITTE SELBST ANFRAGEN")
    assert not ibw_bot.describe(dict(l, company="howoge"), "★★★★", "", ("unklar", "x")).startswith("BITTE")


def test_stadtundland_source():
    import ibw_bot
    from datetime import datetime, timezone
    now = datetime(2026, 12, 31, 12, tzinfo=timezone.utc)
    item = {"headline": "Suhler Straße 42, 1.G RE", "address": {"postal_code": "12629", "street": "Suhler Straße",
            "house_number": "42", "precinct": "Kienberg-Viertel"},
            "details": {"immoNumber": "1050/8119/00207", "livingSpace": "56.29", "rooms": "3.00"},
            "costs": {"coldRent": "413,17", "totalRent": "607,17"}, "image": {"filename": "wohnungshelden/x.png"}}
    l = ibw_bot.sul_listing(item, {"Kienberg-Viertel": "Hellersdorf"}, now)
    assert l["id"] == "sul:1050/8119/00207" and l["url"].endswith("1050%2F8119%2F00207")
    assert (l["rooms"], l["size"], l["price"], l["cold"], l["floor"]) == (3, 56.29, 607.17, 413.17, 1), l
    assert l["bezirk"] == "Marzahn-Hellersdorf" and l["district"] is False and not ibw_bot.matches(l)
    page = [{"data": [item, dict(item, details={"immoNumber": "1001/0379/00025", "livingSpace": "57", "rooms": "2"})],
             "count": 2}]
    resp = lambda d: mock.Mock(json=lambda: d, content=b"[]")
    with mock.patch("wbm_bot.HTTP.post", side_effect=[resp(page[0])]), mock.patch("wbm_bot.HTTP.get", return_value=resp([])), \
            mock.patch("rating.geocode", return_value=None), mock.patch("ibw_bot.time.sleep"):
        got = ibw_bot.fetch_sul({"x"}, ["https://stadtundland.de/wohnungssuche/1001%2F0379%2F00025"], now)
    assert [g["id"] for g in got] == ["sul:1050/8119/00207"]  # das zweite kommt schon über inberlinwohnen


def test_howoge_skips_banner_and_map():
    import ibw_bot
    base = "https://www.howoge.de/wohnungen-gewerbe/wohnungssuche/detail/1771-10236-51.html"
    html = ('<img src="/fileadmin/user_upload/Wohnungen-und-Gewerbe/Wohnugsexpose/HOWOGE-Expose-WBS-xl.jpg">'
            '<img src="/typo3temp/assets/_processed_/b/2/csm_map-background_16c14e3882.webp">'
            '<img src="/fileadmin/_processed_/9/b/csm_haus_e9e82f3438.webp" alt="Hausansicht">'
            '<img src="/fileadmin/_processed_/1/2/csm_ad_1234567890.webp" alt="Bei uns zahlen Sie niemals Provision">')
    got = [u.rsplit("/", 1)[-1] for u in ibw_bot.page_images(html, base)]
    assert got == ["csm_haus_e9e82f3438.webp"], got


def test_dream_tab():
    import ibw_bot
    from datetime import datetime, timezone
    now = datetime(2026, 11, 26, 12, 0, tzinfo=timezone.utc)
    ls = ibw_bot.parse_page("".join([ibw_card(1), ibw_card(2, wbs="erforderlich"), ibw_card(3, company="wbm", total="1.400,00 €"),
                                     ibw_card(5, rooms="4,0", total="1.600,00 €"), ibw_card(6, total="1.274,60 €")]))
    cand = [l["id"] for l in ls if ibw_bot.dream_candidate(l)]
    assert sorted(map(str, cand)) == ["5", "6"], cand  # passend, WBS und WBM nicht
    l5 = next(l for l in ls if str(l["id"]) == "5")
    assert ibw_bot.dream_reasons(l5) == ["1600 € warm", "4 Zimmer"], ibw_bot.dream_reasons(l5)
    store = {"offers": {}}
    old_min = ibw_bot.DREAM_MIN
    ibw_bot.DREAM_MIN = 0
    try:
        for l in ls:
            if ibw_bot.dream_candidate(l):
                ibw_bot.add_dream(store, l, now)
    finally:
        ibw_bot.DREAM_MIN = old_min
    assert sorted(store["dream"]) == ["ibw-5", "ibw-6"] and store["dream"]["ibw-6"]["why_not"] == ["1275 € warm"]
    with mock.patch.object(ibw_bot, "company_page", lambda o: (o["url"].endswith("/5"), ["https://x.de/a.jpg"], [])):
        ibw_bot.check_dream(store)
    assert list(store["dream"]) == ["ibw-6"] and store["dream"]["ibw-6"]["dream_checked"]  # 5 hatte WBS-Banner


def test_berlinovo_full_size_photos():
    import ibw_bot
    thumb = ("https://www.berlinovo.de/sites/default/files/styles/object_details_thumb/public/images/"
             "wohnungen/berlinovo_ab.jpg?itok=X04n2Pxd")
    full = "https://www.berlinovo.de/sites/default/files/images/wohnungen/berlinovo_ab.jpg"
    assert offers.full_size(thumb) == full
    assert offers.full_size("https://www.wbm.de/a.jpg?x=1") == "https://www.wbm.de/a.jpg?x=1"
    store = {"offers": {"ibw-1": {"images": [thumb, full, "https://x.de/b.jpg"]}}}
    offers.use_full_size(store)
    assert store["offers"]["ibw-1"]["images"] == [full, "https://x.de/b.jpg"]
    assert ibw_bot.page_images(f'<img src="{thumb}">', "https://www.berlinovo.de/wohnung/x") == [full]


def test_howoge_post_error_and_direct_request_links():
    import howoge, ibw_bot
    l = {"url": "https://www.howoge.de/wohnungen-gewerbe/wohnungssuche/detail/1771-1-1.html?t=ibw"}

    def get(url, **kw):
        return mock.Mock(text=HOWOGE_FORM if "showVisitForm" in url else HOWOGE_DETAIL, status_code=200)

    with mock.patch("wbm_bot.HTTP.get", get), mock.patch("wbm_bot.HTTP.post") as post:
        post.return_value = mock.Mock(status_code=200, text="<p>Sie haben sich bereits beworben.</p>")
        assert howoge.send_request(l, PERSON, send=True)[0] == "fehler"
        err_form = HOWOGE_FORM.replace("</form>", '<div class="has-error">Ungültig</div></form>')
        post.return_value = mock.Mock(status_code=200, text=err_form)
        assert howoge.send_request(l, PERSON, send=True)[0] == "fehler"

    berl_html = '<a href="/de/wohnen/anfrage?u=https%3A%2F%2Fapp.wohnungshelden.de%2F1">Anfragen</a>'
    geso_html = '<a href="https://tenant.immomio.com/apply/abc-123">Bewerben</a>'
    with mock.patch("wbm_bot.HTTP.get", return_value=mock.Mock(text=berl_html, status_code=200)):
        b = {"url": "https://www.berlinovo.de/de/wohnung-id/1-2-3", "company": "berlinovo",
             "rooms": 2, "price": 750.0, "address": "A 1", "plz": "10439", "bezirk": "Pankow"}
        assert ibw_bot.company_page(b) == (False, [], [])
        assert b["request_url"] == "https://www.berlinovo.de/de/wohnen/anfrage?u=https%3A%2F%2Fapp.wohnungshelden.de%2F1"
        assert b["request_url"] in ibw_bot.describe(b, "★★★★☆", "gut")
    with mock.patch("wbm_bot.HTTP.get", return_value=mock.Mock(text=geso_html, status_code=200)):
        g = {"url": "https://www.gesobau.de/?immo_ref=123", "company": "gesobau"}
        ibw_bot.company_page(g)
        assert g["request_url"] == "https://tenant.immomio.com/apply/abc-123"



def test_browser_state_sealed_roundtrip():
    """Browser-Cookies: verschlüsselt speichern, Klartext weg, falscher Schlüssel -> ohne Cookies starten."""
    import secret_box
    with tempfile.TemporaryDirectory() as td:
        state, sealed = Path(td) / "state.json", Path(td) / "state.enc"
        data = {"cookies": [{"name": "sid", "value": "geheim", "domain": ".degewo.de"}], "origins": []}
        state.write_text(json.dumps(data))
        with mock.patch.dict(os.environ, {"BROWSER_STATE_KEY": "k1"}):
            assert browser.store(state, sealed) is True
            assert not state.exists() and "geheim" not in sealed.read_text()
            box = sealed.read_text()
            # nicht mit dem Mail-Schlüssel lesbar, auch bei gleichem Passwort
            try:
                secret_box.unseal("k1", box.strip())
                assert False, "Mail-Salt darf die Cookies nicht öffnen"
            except Exception:
                pass
            assert browser.restore(state, sealed) is True and json.loads(state.read_text()) == data
            assert browser.store(state, sealed) is False and sealed.read_text() == box  # unverändert: kein Commit
            assert not state.exists()
        with mock.patch.dict(os.environ, {"BROWSER_STATE_KEY": "falsch"}):
            state.write_text("{}")  # Rest eines alten Laufs
            assert browser.restore(state, sealed) is False and not state.exists()
        with mock.patch.dict(os.environ, {"BROWSER_STATE_KEY": ""}):
            state.write_text(json.dumps(data))
            assert browser.store(state, sealed) is False and not state.exists()  # ohne Secret: nur löschen
            assert sealed.read_text() == box



def test_wohnungshelden_answers():
    """Formular-Fragen: nur sichere Antworten, alles andere unbekannt (dann wird nichts gesendet)."""
    import wohnungshelden as wh
    person = dict(PERSON, telefon="0151", email="m@x.de")
    with mock.patch.dict(os.environ, {"HAUSHALT_EINKOMMEN": "2.000", "ANFRAGE_TEXT": ""}):
        a = lambda kind, label, opts=(): wh.answer(kind, label, list(opts), person)
        assert wh.split_street("Teststr. 1") == ("Teststr.", "1") and wh.split_street("Am Hang 12a") == ("Am Hang", "12a")
        assert a("text", "Vorname") == "Max" and a("text", "Nachname") == "Mustermann" and a("text", "Nr.") == "1"
        assert a("text", "Straße") == "Teststr." and a("text", "Anmerkungen").startswith("Guten Tag")
        assert a("text", "Gesamtzahl der einziehenden Personen (Erwachsene + Kinder) *") == "1"
        assert a("text", "Adresszusatz") is wh.SKIP and a("text", "Lieblingsfarbe") is None
        assert a("select", "Anrede Bitte auswählen") == "Herr" and a("select", "Stellen Sie diese Wohnungsanfrage für sich selbst") == "Für mich selbst"
        assert a("radio", "Liegt Ihnen ein Wohnberechtigungsschein (WBS) vor? Ja Nein") == "Nein"
        q = "Stehen Ihnen mehr als 1.333,00 € an monatlichem Netto-Haushaltseinkommen zur Verfügung"
        assert a("radio", q) == "Ja"
        span = "Richtwert für die Einkommensspanne: 1400 € - 2200 € # Liegt Ihr Haushaltsnettoeinkommen innerhalb oben stehender Einkommensspanne?"
        assert a("radio", span) == "Ja"
        assert a("radio", span.replace("1400 € - 2200 €", "2500 € - 3300 €")) == "Nein"
        assert a("radio", "Richtwert für die Einkommensspanne: 1 € - 2 € # " + span) is None  # zwei Spannen: nicht raten
        assert a("radio", "Seniorenwohnhaus. Sind Sie mindestens 55 Jahre alt?") is None
        assert a("text", "Anzahl der einziehenden Personen *") == "1" and a("text", "Davon Kinder *") == "0"
        assert re.fullmatch(r"\d{2}\.\d{2}\.\d{4}", a("text", "Ab wann können Sie die Wohnung anmieten? *"))
        sul = "Beträgt die monatliche Warmmiete höchstens 35 % Ihres monatlichen Netto-Haushaltseinkommens? * Ja Nein"
        assert wh.answer("radio", sul, [], person, {"price": 650.0}) == "Ja"   # 35 % von 2000 = 700
        assert wh.answer("radio", sul, [], person, {"price": 750.0}) == "Nein"
        assert a("radio", sul) is None  # Miete unbekannt: nicht raten
        assert a("radio", "Haben Sie einen Wohnberechtigungsschein (WBS) 140 oder 100mit besonderem Wohnbedarf für Rollstuhlfahrende?") == "Nein"
        assert a("checkbox", "Ihre Angaben werden verschlüsselt übertragen und wir garantieren die Einhaltung der Datenschutzbestimmungen.") is True
        assert a("checkbox", "Hiermit bestätigen Sie, dass die von Ihnen gemachten Angaben den Tatsachen entsprechen") is True
        assert a("checkbox", "Ihre Angaben für die Prüfung der Anmietvoraussetzungen sind freiwillig.") is wh.SKIP
        assert a("checkbox", "Ich möchte den Newsletter") is None
    with mock.patch.dict(os.environ, {"HAUSHALT_EINKOMMEN": ""}):
        assert wh.answer("radio", q, [], person) is None  # Einkommen fehlt: nicht raten
    assert wh.answer("text", "Telefonnummer", [], dict(person, telefon="")) is None  # Angabe fehlt


def test_ibw_all_senders_from_three_stars():
    """Seit 8.12.2026 fragen alle Gesellschaften ab 3 Sternen an (vorher Browser-Formulare erst ab 4)."""
    import ibw_bot
    l = {"company": "gewobag", "district": True, "wbs": False, "price": 700.0, "rooms": 2}
    two, three = rating.Rated("★★", "", 2, 45, {}), rating.Rated("★★★", "", 3, 60, {})
    for company in ("gewobag", "berlinovo", "stadtundland", "degewo", "howoge"):
        assert ibw_bot.can_request(dict(l, company=company), three), company
        assert not ibw_bot.can_request(dict(l, company=company), two), company
    assert not ibw_bot.can_request(dict(l, company="gesobau"), three)  # Immomio-Konto nötig: nie automatisch


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("OK", name)
