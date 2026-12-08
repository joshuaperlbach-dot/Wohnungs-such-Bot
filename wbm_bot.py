#!/usr/bin/env python3
"""WBM-Wohnungsbot.

Stufe 1: neue passende Angebote melden.
Stufe 2: bei passenden Angeboten automatisch eine Besichtigungsanfrage senden.

Standardmäßig TROCKENLAUF: es wird nichts abgeschickt. Echtes Senden nur mit
WBM_SEND=1. Persönliche Daten kommen aus Umgebungsvariablen, nie in den Code:

  WBM_ANREDE (Herr/Frau/Offen)  WBM_NAME  WBM_VORNAME  WBM_STRASSE
  WBM_PLZ  WBM_ORT  WBM_EMAIL  WBM_TELEFON
Optional Push aufs Handy: NTFY_TOPIC=dein-geheimer-topic
"""
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urljoin
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

import offers
import rating

URL = "https://www.wbm.de/wohnungen-berlin/angebote/"
SEEN_FILE = Path(__file__).with_name("seen.json")
STATS_FILE = Path(__file__).with_name("stats.json")
TZ = ZoneInfo("Europe/Berlin")
SUMMARY_HOUR = 20  # Tagesbericht ab 20 Uhr (Berliner Zeit)
HEADERS = {"User-Agent": "Mozilla/5.0"}
# Eine Sitzung wie im Browser: das Cookie der Seite geht beim Absenden mit
# (der Spamschutz des Formulars kann sonst einen Bot vermuten).
HTTP = requests.Session()
HTTP.headers.update(HEADERS)
P = "tx_powermail_pi1[field]"

# --- Kriterien ---
MIN_ROOMS = 1
MAX_ROOMS = 3        # in der Liste (3 Zimmer seit 26.11.2026)
MAX_ROOMS_SEND = 3   # auch 3 Zimmer automatisch anfragen (Wunsch 26.11.2026), gleiche Sternegrenze
MAX_WARMMIETE = 950.0
MAX_KALTMIETE = 900.0  # steht nur im Exposé; unbekannt = kein Ausschluss
ALLOW_WBS = False
MIN_STARS_SEND = 3  # automatisch anfragen erst ab so vielen Sternen (bis 03.11.2026: 4); gemeldet wird alles
MAX_SENDS_PER_RUN = 3 # Sicherung gegen Fehlalarm; der Rest kommt beim nächsten Lauf dran

# Erlaubte Bezirke/Ortsteile (steht am Anfang jeder Angebotskarte)
ALLOWED_DISTRICTS = [
    "Charlottenburg", "Friedrichshain", "Kreuzberg", "Lichtenberg", "Mitte",
    "Neukölln", "Pankow", "Prenzlauer Berg", "Tiergarten", "Treptow", "Wedding",
]
# Bekannte, nicht gewünschte Bezirke (damit "unbekannt" von "nein" unterscheidbar ist)
OTHER_DISTRICTS = [
    "Spandau", "Reinickendorf", "Marzahn", "Hellersdorf", "Köpenick", "Tempelhof",
    "Schöneberg", "Steglitz", "Zehlendorf", "Wilmersdorf", "Hohenschönhausen",
    "Weißensee", "Britz", "Buckow", "Rudow", "Gropiusstadt", "Adlershof",
]


def send_cap():
    """Höchste Gesamtmiete, bis zu der automatisch angefragt wird (Secret MAX_WARM_SEND, im Log verdeckt; alte Repo-Variable geht auch).
    Vermieter verlangen meist das Dreifache der Miete als Nettoeinkommen; teurere Angebote
    werden nur gemeldet. None = keine Grenze gesetzt."""
    try:
        return float(os.environ.get("MAX_WARM_SEND", "").replace(",", "."))
    except ValueError:
        return None


def district_ok(text):
    """True = gewünscht, False = nicht gewünscht, None = nicht erkennbar."""
    if any(text.startswith(d) for d in ALLOWED_DISTRICTS):
        return True
    if any(text.startswith(d) for d in OTHER_DISTRICTS):
        return False
    return None


def parse_price(text):
    m = re.search(r"([\d.]+,\d{2})\s*€\s*Warmmiete", text)
    return float(m.group(1).replace(".", "").replace(",", ".")) if m else None


def parse_rooms(text):
    hits = re.findall(r"(\d+(?:,\d)?)\s+Zimmer\b", text)
    if not hits:
        return None
    rooms = float(hits[-1].replace(",", "."))  # auch "2,5 Zimmer"
    return int(rooms) if rooms.is_integer() else rooms


def parse_cold_rent(expose_html):
    """Nettokaltmiete aus dem Exposé; None = steht nicht da."""
    text = BeautifulSoup(expose_html, "html.parser").get_text(" ", strip=True)
    m = re.search(r"Nettokaltmiete:?\s*([\d.]+,\d{2})", text)
    return float(m.group(1).replace(".", "").replace(",", ".")) if m else None


def parse_listings(html):
    soup = BeautifulSoup(html, "html.parser")
    anchors = soup.select('a[href*="/angebote/details/"]')
    listings = {}
    for a in anchors:
        href = a["href"]
        if href in listings:
            continue
        node = a
        # Hochgehen bis zum Container, der genau dieses eine Angebot samt Preis enthält
        while node.parent is not None:
            node = node.parent
            inner = {x["href"] for x in node.select('a[href*="/angebote/details/"]')}
            if len(inner) > 1:
                break
            if "Warmmiete" in node.get_text(" ", strip=True):
                text = node.get_text(" ", strip=True)
                listings[href] = {
                    "url": urljoin(URL, href),
                    "text": text,
                    "price": parse_price(text),
                    "rooms": parse_rooms(text),
                    "wbs": bool(re.search(r"\bWBS\b", text)),
                    "district": district_ok(text),
                }
                break
    return list(listings.values())


def check_page(html, listings):
    """None = alles gut (auch wenn gerade wirklich keine Angebote online sind),
    sonst das Problem als kurzer Text."""
    soup = BeautifulSoup(html, "html.parser")
    # Die Seite nennt die Anzahl selbst in einer Überschrift ("8 Mietwohnungen in Berlin")
    for h in soup.find_all(["h1", "h2"]):
        m = re.match(r"\s*(\d+)\s+Mietwohnung", h.get_text(" ", strip=True))
        if m and int(m.group(1)) != len(listings):
            return f"Seite nennt {m.group(1)} Angebote, gelesen {len(listings)}"
    if listings:
        return None
    if soup.select_one(".tx-openimmo") and "Warmmiete" not in html:
        return None  # Angebotsliste ist da, nur leer
    return "Seitenaufbau evtl. geändert"


def matches(l):
    """Für Benachrichtigung: im Zweifel lieber melden als verpassen."""
    if l.get("district") is False:
        return False
    if (l.get("cold") or 0) > MAX_KALTMIETE:
        return False
    if l["price"] is None or l["rooms"] is None:
        return True
    if l.get("district") is None:  # Bezirk unklar: melden, aber Zimmer/Preis müssen passen
        return (MIN_ROOMS <= l["rooms"] <= MAX_ROOMS and l["price"] <= MAX_WARMMIETE
                and (ALLOW_WBS or not l["wbs"]))
    return matches_strict(l, MAX_ROOMS)


def matches_strict(l, max_rooms=MAX_ROOMS_SEND):
    """Für automatisches Senden: nur wenn alles sicher bekannt ist und passt."""
    if l.get("district") is not True:  # nur senden, wenn der Bezirk sicher passt
        return False
    if l["price"] is None or l["rooms"] is None:
        return False
    if not (MIN_ROOMS <= l["rooms"] <= max_rooms):
        return False
    if l["price"] > MAX_WARMMIETE:
        return False
    if l["wbs"] and not ALLOW_WBS:
        return False
    return True


def form_defaults(form):
    """Alle Felder eines Formulars mit ihren Standardwerten, so wie ein Browser sie schickt.
    Versteckte Felder (Token, Objekt) kommen damit frisch von der Seite."""
    data = {}
    for el in form.find_all(["input", "select", "textarea"]):
        name = el.get("name")
        if not name or el.get("type") in ("submit", "button"):
            continue
        t = el.get("type")
        if t in ("radio", "checkbox"):
            if el.has_attr("checked"):
                data[name] = el.get("value", "on")
        elif el.name == "select":
            opt = el.find("option", selected=True) or el.find("option")
            data[name] = opt.get("value", opt.get_text(strip=True)) if opt else ""
        else:
            data[name] = el.get("value", "")
    return data


def build_payload(form, person):
    """Formular der WBM: Standardwerte, dann deine Daten drüber."""
    data = form_defaults(form)
    data[f"{P}[wbsvorhanden]"] = "0"  # WBS: nein
    data[f"{P}[anrede]"] = person["anrede"]
    data[f"{P}[name]"] = person["name"]
    data[f"{P}[vorname]"] = person["vorname"]
    data[f"{P}[strasse]"] = person["strasse"]
    data[f"{P}[plz]"] = person["plz"]
    data[f"{P}[ort]"] = person["ort"]
    data[f"{P}[e_mail]"] = person["email"]
    data[f"{P}[telefon]"] = person["telefon"]
    data[f"{P}[datenschutzhinweis][]"] = "1"
    data[f"{P}[__hp]"] = ""  # Honeypot muss leer bleiben
    return data


def load_person():
    keys = {
        "anrede": "WBM_ANREDE", "name": "WBM_NAME", "vorname": "WBM_VORNAME",
        "strasse": "WBM_STRASSE", "plz": "WBM_PLZ", "ort": "WBM_ORT",
        "email": "WBM_EMAIL", "telefon": "WBM_TELEFON",
    }
    person = {k: os.environ.get(v, "") for k, v in keys.items()}
    person["hausnummer"] = os.environ.get("WBM_HAUSNUMMER", "")  # freiwillig, sonst aus der Straße
    blob = os.environ.get("WBM_PERSON_JSON")  # alle Daten in einem Secret
    if blob:
        data = json.loads(blob)
        person.update({k: str(v) for k, v in data.items() if k in keys})
        nr = next((data[k] for k in ("hausnummer", "hausnr", "nr", "Hausnummer") if data.get(k)), None)
        if nr:
            person["hausnummer"] = str(nr)
    # Hausnummer extra (Secret WBM_HAUSNUMMER): an die Straße hängen, wenn dort keine Nummer steht,
    # damit auch Formulare mit nur einem Straßenfeld (WBM, HOWOGE) sie bekommen
    if person.get("hausnummer") and not re.search(r"\d", person.get("strasse", "")):
        person["strasse"] = f"{person['strasse']} {person['hausnummer']}".strip()
    missing = [v for k, v in keys.items() if k in ("name", "vorname", "email") and not person[k]]
    return person, missing


def fetch_expose(url):
    try:
        return HTTP.get(url, timeout=20).text
    except requests.RequestException:
        return ""


# WBS-Pflicht im Titel oder in der Beschreibung ("Mit WBS100-140!", "ein gültiger WBS100/140 ...
# zwingend erforderlich"). Am 16.11.2026 stand im Feld "WBS erforderlich: Nein", im Text aber das Gegenteil.
WBS_IN_TEXT = re.compile(r"\bmit\s+WBS|\bWBS\s*-?\s*\d{3}|WBS\b[^.!?]{0,80}\b(zwingend|erforderlich|notwendig|benötigt|"
                         r"voraussetzung|nur mit)|Wohnberechtigungsschein[^.!?]{0,80}\b(zwingend|erforderlich|notwendig)", re.I)
WBS_NOT_NEEDED = re.compile(r"\b(ohne|kein|keinen)\s+WBS|WBS\s*(ist\s*)?(nicht|kein)\s*(erforderlich|notwendig|nötig)", re.I)


def parse_wbs_required(expose_html):
    """Braucht die Wohnung einen WBS? True/False, None = steht nirgends. Ein ausdrücklicher Hinweis im
    Text schlägt das Feld "WBS erforderlich", denn das Feld war schon falsch ausgefüllt."""
    text = BeautifulSoup(expose_html, "html.parser").get_text(" ", strip=True)
    field = r"WBS erforderlich:\s*(Ja|Nein)"
    if WBS_IN_TEXT.search(WBS_NOT_NEEDED.sub(" ", re.sub(field, " ", text, flags=re.I))):
        return True
    m = re.search(field, text, re.I)
    return m.group(1).lower() == "ja" if m else None


def expose_details(html, base):
    """Titel, Adresse, Beschreibung und Bilder aus dem Exposé (für die Handy-Ansicht)."""
    soup = BeautifulSoup(html, "html.parser")
    h1 = soup.find("h1")
    intro = soup.select_one(".openimmo-detail__intro-wrapper-col-1")
    lines = [x for x in intro.get_text("\n", strip=True).split("\n")] if intro else []
    lines = [x for x in lines if x != "Wohnungsdetails"]
    address = next((x for x in lines if re.search(r"\d{5}\s+Berlin", x)), "")
    import ibw_bot  # Grundriss-Erkennung ist für alle Seiten dieselbe
    plans = ibw_bot.floor_plans(html, base)
    images = []
    for img in soup.find_all("img"):
        src = img.get("src") or img.get("data-src") or ""
        if "tx_openimmo" in src and "/images/" in src and urljoin(base, src) not in images:
            images.append(urljoin(base, src))
    return {
        "title": h1.get_text(" ", strip=True) if h1 else "",
        "address": address,
        "text": "\n".join(x for x in lines if x != address),
        "images": [u for u in images if u not in plans][:12],
        "plans": plans,
    }


def send_request(listing, person, send, html=None):
    """Besichtigungsanfrage für ein Angebot. Gibt (status, info) zurück."""
    html = html or fetch_expose(listing["url"])
    soup = BeautifulSoup(html, "html.parser")
    form = next((f for f in soup.find_all("form") if f.find(attrs={"name": f"{P}[e_mail]"})), None)
    if form is None:
        return "fehler", "Formular nicht gefunden"
    data = build_payload(form, person)
    if not send:
        return "trockenlauf", f"{len(data)} Felder vorbereitet, nichts gesendet"
    action = urljoin(listing["url"], form.get("action", ""))
    # Im selben Format senden wie der Browser (das Formular verlangt multipart)
    if "multipart" in form.get("enctype", ""):
        body = {"files": {k: (None, v) for k, v in data.items()}}
    else:
        body = {"data": data}
    try:
        resp = HTTP.post(action, headers={"Referer": listing["url"]}, timeout=20, **body)
    except requests.RequestException as e:
        # Kann trotzdem angekommen sein: als unklar werten, nicht erneut senden
        return "unklar", type(e).__name__
    ok = resp.status_code == 200 and re.search(
        r"vielen dank|erfolgreich|wurde.*(gesendet|übermittelt)", resp.text, re.I
    )
    return ("gesendet" if ok else "unklar"), f"HTTP {resp.status_code}"


def keep_requested_photos(store, limit=3):
    """Fotos angefragter Angebote sichern (die Gesellschaften löschen sie, sobald das Angebot weg ist).
    Läuft nach dem Senden, kostet also keine Zeit bei der Anfrage. Höchstens ein paar Angebote pro Lauf."""
    todo = [k for k, o in store["offers"].items() if o.get("requested") in offers.REQUESTED
            and not o.get("photos_kept") and (o.get("images") or o.get("plans"))]
    for key in todo[:limit]:
        try:
            offers.keep_photos(store, key, HTTP)
        except Exception as e:  # Fotos dürfen den Bot nie stoppen
            print(f"Fotos sichern: {type(e).__name__}", file=sys.stderr)


def app_offer(l, expose_html, rated, status):
    """Ein Treffer so, wie ihn die Handy-Ansicht (docs/index.html) braucht."""
    d = expose_details(expose_html, l["url"])
    text = BeautifulSoup(expose_html, "html.parser").get_text(" ", strip=True)
    return {
        "source": "wbm", "company": "wbm", "url": l["url"],
        "title": d["title"], "address": d["address"], "text": d["text"], "images": d["images"], "plans": d["plans"] or None,
        "bezirk": next((x for x in ALLOWED_DISTRICTS + OTHER_DISTRICTS if l["text"].startswith(x)), ""),
        "rooms": l["rooms"], "price": l["price"], "cold": l.get("cold"),
        "size": rating.parse_size(l["text"]), "floor": rating.parse_floor(text),
        "year": rating.parse_year(text),
        "stars": getattr(rated, "stars", rated[0].count("★")), "why": rated[1],
        "points": getattr(rated, "points", None), "parts": getattr(rated, "parts", None),
        "requested": status if status in offers.REQUESTED else None,
    }


def push_headers(msg, urgent=False):
    """Antippen der Push-Meldung öffnet direkt das Angebot. Meldungen mit normaler Priorität
    (ntfy "high" vibriert lang und kräftig, das war zu viel); nur Einladungen zur Besichtigung
    sind dringend, die verfallen nach 24 Stunden."""
    headers = {"Priority": "urgent", "Tags": "rotating_light"} if urgent else {}
    links = re.findall(r"https://\S+", msg)
    if links:
        headers["Click"] = links[-1]
    return headers


def notify(msg, urgent=False):
    print(msg + "\n")
    topic = os.environ.get("NTFY_TOPIC")
    if topic:
        try:
            requests.post(f"https://ntfy.sh/{topic}", data=msg.encode("utf-8"),
                          headers=push_headers(msg, urgent), timeout=10)
        except requests.RequestException:
            pass


# Kurze Aussetzer der Seiten (Timeout, Fehler 500) sind normal: erst melden, wenn es länger dauert
OUTAGE_ALERT_AFTER = timedelta(minutes=30)


def outage(stats, msg, now, key="alert_day"):
    """Seite nicht lesbar: merken seit wann, Push erst nach OUTAGE_ALERT_AFTER (dann höchstens einmal pro Tag)."""
    print(msg, file=sys.stderr)
    since = offers.parse_time(stats.setdefault(key + "_since", offers.iso(now)))
    if since and now - since >= OUTAGE_ALERT_AFTER:
        alert(stats, msg, key)


def outage_over(stats, key="alert_day"):
    """Seite wieder lesbar. True, wenn vorher eine Störung lief (dann stats speichern)."""
    return stats.pop(key + "_since", None) is not None


def alert(stats, msg, key="alert_day"):
    """Störung melden: aufs Handy höchstens einmal pro Tag."""
    print(msg, file=sys.stderr)
    if stats.get(key) != stats["day"]:
        notify(msg)
        stats[key] = stats["day"]


def save_seen(seen):
    SEEN_FILE.write_text(json.dumps(sorted(seen), indent=1))


def load_stats(today):
    s = json.loads(STATS_FILE.read_text()) if STATS_FILE.exists() else {}
    if s.get("day") != today:  # neuer Tag: Zähler zurücksetzen
        s = {"day": today, "scanned": [], "sent": 0, "unclear": 0,
             "summary_day": s.get("summary_day", "")}
    s.setdefault("unclear", 0)
    return s


def daily_summary(stats, now):
    """Einmal pro Tag ab SUMMARY_HOUR eine Zusammenfassung melden."""
    if now.hour >= SUMMARY_HOUR and stats["summary_day"] != stats["day"]:
        msg = (f"WBM-Bot Tagesbericht: {len(stats['scanned'])} Angebote gescannt, "
               f"{stats['sent']} Anfragen abgeschickt.")
        if stats["unclear"]:
            msg += f" ({stats['unclear']} davon ohne klare Bestätigung, bitte prüfen)"
        notify(msg)
        stats["summary_day"] = stats["day"]


POLL_EVERY = 10  # Sekunden zwischen zwei Blicken auf die Angebotsseite


def fetch_page():
    """Angebotsseite laden: (html, Angebote, Problem oder None)."""
    try:
        resp = HTTP.get(URL, timeout=20)
        html = resp.text if resp.status_code == 200 else ""
        problem = None if html else f"HTTP {resp.status_code}"
    except requests.RequestException as e:
        html, problem = "", type(e).__name__
    listings = parse_listings(html)
    return html, listings, problem or check_page(html, listings)


# WBM zeigt ein Angebot manchmal schon in der Liste, bevor die Seite mit dem Formular frei ist
# ("Angebot nicht mehr verfügbar"), 26.11.2026 so verpasst. Dann im Lauf ein paar Mal nachsehen
# und in den nächsten Läufen erneut versuchen (ohne neue Push-Meldung).
FORM_RETRIES = 6
FORM_RETRY_WAIT = 5
FORM_RETRY_RUNS = 5
NO_FORM = "Formular nicht gefunden"


def wait_for_new(seen, deadline):
    """Seite laden, bis ein neues passendes Angebot da ist, die Seite klemmt oder die Zeit um ist."""
    while True:
        html, listings, problem = fetch_page()
        fresh = any(l["url"] not in seen and matches({**l, "wbs": False}) for l in listings)
        if fresh or problem or time.monotonic() + POLL_EVERY > deadline:
            return html, listings, problem
        time.sleep(POLL_EVERY)


def main():
    send = os.environ.get("WBM_SEND") == "1"
    person, missing = load_person()
    if send and missing:
        print(f"Fehlende Variablen: {', '.join(missing)}", file=sys.stderr)
        sys.exit(2)

    seen = set(json.loads(SEEN_FILE.read_text())) if SEEN_FILE.exists() else set()
    # Schnell sein zählt (WBM vergibt nach Reihenfolge): bis zu POLL_SECONDS lang alle POLL_EVERY
    # Sekunden nachsehen und sofort loslegen, sobald ein neues passendes Angebot auftaucht
    html, listings, problem = wait_for_new(seen, time.monotonic() + float(os.environ.get("POLL_SECONDS") or 0))
    now = datetime.now(TZ)
    stats = load_stats(now.strftime("%Y-%m-%d"))
    if problem:
        outage(stats, f"WBM-Bot: Angebotsseite nicht sauber lesbar ({problem}). Bitte prüfen.", now)
        if not listings:  # nichts zu tun; beim nächsten Lauf (2 Minuten) neu versuchen
            STATS_FILE.write_text(json.dumps(stats, indent=1, ensure_ascii=False))
            return
    else:
        outage_over(stats)
    stats["scanned"] = sorted(set(stats["scanned"]) | {l["url"] for l in listings})
    store = offers.load()
    # WBM nimmt Angebote oft nach wenigen Minuten wieder von der Seite: in der App kennzeichnen
    for key, o in store["offers"].items():
        if o.get("source") == "wbm":
            o["gone"] = key not in {l["url"] for l in listings}
    exposes, rated = {}, {}

    def expose(l):
        if l["url"] not in exposes:
            exposes[l["url"]] = fetch_expose(l["url"])
        return exposes[l["url"]]

    # WBS: das Wort auf der Karte ist nur ein Hinweis ("kein WBS nötig" enthält es auch).
    # Verbindlich ist das Feld im Exposé, wenn es dort steht.
    new_hits = []
    for l in listings:
        if l["url"] in seen or not matches({**l, "wbs": False}):
            continue
        required = parse_wbs_required(expose(l))
        if required is not None:
            l["wbs"] = required
        l["cold"] = parse_cold_rent(expose(l))
        if matches(l):
            new_hits.append(l)
        elif required:
            seen.add(l["url"])  # sicher mit WBS: nicht bei jedem Lauf neu prüfen

    def rate(l):
        if l["url"] not in rated:
            try:
                expose_text = BeautifulSoup(expose(l), "html.parser").get_text(" ", strip=True)
                rated[l["url"]] = rating.rate_listing(l, expose_text)
            except Exception as e:  # Bewertung darf nie den Bot stoppen
                print(f"Bewertung fehlgeschlagen: {e}", file=sys.stderr)
                rated[l["url"]] = ("", "")
        return rated[l["url"]]

    def stars_of(l):
        return rate(l)[0].count("★")

    # Automatisch anfragen nur bei sicher passenden Angeboten ab MIN_STARS_SEND Sternen,
    # die besten zuerst. Gemeldet wird trotzdem jeder Treffer.
    cap = send_cap()
    good = sorted((l for l in new_hits if matches_strict(l) and stars_of(l) >= MIN_STARS_SEND
                   and (cap is None or l["price"] <= cap)), key=lambda l: -stars_of(l))
    sending = {l["url"] for l in good[:MAX_SENDS_PER_RUN]}
    # Über dem Limit: bleibt ungesehen und kommt beim nächsten Lauf dran
    waiting = {l["url"] for l in good[MAX_SENDS_PER_RUN:]}
    results = []
    for l in good[:MAX_SENDS_PER_RUN] + [l for l in new_hits if l["url"] not in sending | waiting]:
        status = info = None
        expose(l)
        # Schon VOR dem Senden merken und speichern: bricht der Lauf danach ab
        # (Absturz, Timeout), geht die Anfrage beim nächsten Lauf nicht doppelt raus.
        seen.add(l["url"])
        save_seen(seen)
        if l["url"] in sending:
            status, info = send_request(l, person, send, expose(l))
            for _ in range(FORM_RETRIES):
                if (status, info) != ("fehler", NO_FORM):
                    break
                time.sleep(FORM_RETRY_WAIT)
                exposes[l["url"]] = fetch_expose(l["url"])
                status, info = send_request(l, person, send, exposes[l["url"]])
            if (status, info) == ("fehler", NO_FORM):
                tries = stats.setdefault("form_retry", {})
                tries[l["url"]] = tries.get(l["url"], 0) + 1
                if tries[l["url"]] < FORM_RETRY_RUNS:
                    seen.discard(l["url"])  # beim nächsten Lauf noch einmal
                    save_seen(seen)
            if status in ("gesendet", "unklar"):
                stats["sent"] += 1
            if status == "unklar":
                stats["unclear"] += 1
            time.sleep(2)
        results.append((l, status, info))
    for l, status, info in results:
        if (status, info) == ("fehler", NO_FORM) and stats.get("form_retry", {}).get(l["url"], 0) > 1:
            continue  # schon gemeldet, nur erneuter Versuch
        line = f"WBM: {l['rooms']} Zi, {l['price']} € warm"
        stars, why = rate(l)
        if stars:
            line = f"{stars}  {line}" + (f"\n{why}" if why else "")
        line += f"\n{l['url']}"
        if status:
            line += f"\nAnfrage: {status} ({info})"
        elif matches_strict(l) and cap is not None and l["price"] > cap:
            line += "\nKeine Anfrage (Miete über deiner Grenze für Anfragen)"
        elif matches_strict(l):
            line += f"\nKeine Anfrage (unter {MIN_STARS_SEND} Sternen)"
        notify(line)
        try:  # Handy-Ansicht darf den Bot nie stoppen
            offers.add(store, l["url"], app_offer(l, expose(l), rate(l), status), now)
        except Exception as e:
            print(f"Handy-Ansicht: {e}", file=sys.stderr)
    keep_requested_photos(store)
    offers.save(store, now)
    save_seen(seen)
    daily_summary(stats, now)
    STATS_FILE.write_text(json.dumps(stats, indent=1, ensure_ascii=False))
    mode = "SENDEN" if send else "TROCKENLAUF"
    print(f"[{mode}] {len(listings)} Angebote geprüft, {len(new_hits)} neue Treffer.")


if __name__ == "__main__":
    main()
