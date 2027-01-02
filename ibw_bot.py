#!/usr/bin/env python3
"""Wohnungsbot für inberlinwohnen.de.

Die Seite bündelt die Angebote der landeseigenen Gesellschaften (degewo, Gesobau,
Gewobag, Howoge, Stadt und Land, WBM, dazu Berlinovo). Dieser Bot findet und meldet nur:
neue passende Angebote kommen als Push mit Sternen und Link zur Gesellschaft.
Angefragt wird hier nichts. WBM-Angebote übernimmt weiter wbm_bot.py (mit Anfrage).

Kriterien (Zimmer, Miete, WBS) kommen aus wbm_bot.py, die Bewertung aus rating.py.
"""
import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urljoin, urlsplit

import requests
from bs4 import BeautifulSoup

import browser
import degewo_anfrage
import howoge
import offers
import rating
import wbm_bot
import wohnungshelden
from wbm_bot import ALLOW_WBS, MAX_KALTMIETE, MAX_ROOMS, MAX_WARMMIETE, MIN_ROOMS

URL = "https://www.inberlinwohnen.de/wohnungsfinder/"
SEEN_FILE = Path(__file__).with_name("seen_ibw.json")
MAX_PAGES = 80          # 10 Angebote pro Seite, neueste zuerst
MIN_STARS = 3           # schlechter bewertete Angebote nicht melden
FIRST_RUN_TOP = 10      # erster Lauf: nur die besten als eine Sammelmeldung
SKIP_COMPANIES = {"wbm"}  # macht wbm_bot.py

# Die Seite nennt nur den Bezirk, nicht den Ortsteil. Erlaubt sind die Bezirke,
# in denen die gewünschten Ortsteile aus wbm_bot.ALLOWED_DISTRICTS liegen.
ALLOWED_BEZIRKE = [
    "Charlottenburg-Wilmersdorf", "Friedrichshain-Kreuzberg", "Lichtenberg", "Mitte",
    "Neukölln", "Pankow", "Treptow-Köpenick",
]
OTHER_BEZIRKE = [
    "Spandau", "Reinickendorf", "Marzahn-Hellersdorf", "Steglitz-Zehlendorf",
    "Tempelhof-Schöneberg",
]
# Für die Bewertung: Postleitzahlen, die ganz in Prenzlauer Berg liegen
PRENZLAUER_BERG_PLZ = {"10405", "10407", "10409", "10435", "10437", "10439"}


def plain(v):
    """Livewire verpackt Werte als [wert, {"s": ...}] - auspacken."""
    if isinstance(v, list) and len(v) == 2 and isinstance(v[1], dict) and "s" in v[1]:
        return plain(v[0])
    if isinstance(v, list):
        return [plain(x) for x in v]
    if isinstance(v, dict):
        return {k: plain(x) for k, x in v.items()}
    return v


def num(v):
    """'1.074,60 €' / '2,0' / 680.32 -> Zahl; None wenn nicht lesbar."""
    if isinstance(v, (int, float)):
        return float(v)
    m = re.search(r"\d[\d.]*(?:,\d+)?", str(v or ""))
    return float(m.group(0).replace(".", "").replace(",", ".")) if m else None


def district_ok(district):
    """True = gewünscht, False = nicht gewünscht, None = nicht erkennbar."""
    if district in ALLOWED_BEZIRKE:
        return True
    if district in OTHER_BEZIRKE:
        return False
    return None


def parse_page(html):
    """Alle Angebote einer Ergebnisseite. Die Daten stecken als JSON in jeder Karte."""
    listings = []
    for card in BeautifulSoup(html, "html.parser").select('[id^="apartment-"][wire\\:snapshot]'):
        try:
            item = plain(json.loads(card["wire:snapshot"])["data"]["item"])
            listings.append(parse_item(item, card.get_text(" ", strip=True)))
        except (KeyError, TypeError, ValueError) as e:
            print(f"Karte {card.get('id')} nicht lesbar: {e}", file=sys.stderr)
    return listings


def parse_item(item, text):
    addr = item.get("address") or {}
    # Sichtbare Zeilen der Karte ("Gesamtmiete", "WBS", ...) als label -> wert
    details = {}
    for group in item.get("details") or []:
        for d in group if isinstance(group, list) else [group]:
            if isinstance(d, dict) and d.get("label"):
                details[d["label"]] = d.get("value")
    wbs_text = str(details.get("WBS") or "").lower()
    rooms = num(item.get("rooms"))
    try:
        coord = (float(addr["lat"]), float(addr["lon"]))
    except (KeyError, TypeError, ValueError):
        coord = None
    # Manche Angebote haben falsche Koordinaten: außerhalb Berlins = unbekannt
    if coord and not (52.3 <= coord[0] <= 52.7 and 13.0 <= coord[1] <= 13.8):
        coord = None
    return {
        "id": int(item["id"]),
        "url": item.get("deeplink") or URL,
        "title": item.get("title") or "",
        "company": ((item.get("company") or {}).get("intern") or "").strip().lower(),
        "rooms": int(rooms) if rooms is not None and rooms.is_integer() else rooms,
        "size": num(item.get("area")),
        "cold": num(item.get("rentNet")),
        # Gesamtmiete (mit Heizung) steht nur in den sichtbaren Zeilen
        "price": num(details.get("Gesamtmiete")) or num(item.get("rentGross")),
        "wbs": None if not wbs_text else "nicht" not in wbs_text,
        "floor": item.get("level") if isinstance(item.get("level"), int) else None,
        "levels": item.get("levelsTotal") if isinstance(item.get("levelsTotal"), int) else None,
        "year": int(year) if (year := num(item.get("constructionYear"))) and 1800 < year < 2100 else None,
        "coord": coord,
        "bezirk": addr.get("district") or "",
        "plz": str(addr.get("zipCode") or ""),
        "address": f"{addr.get('street', '')} {addr.get('number', '')}".strip(),
        "district": district_ok(addr.get("district")),
        "text": text,
        "online_since": item.get("createdAt"),
        "image": f"https://www.inberlinwohnen.de/img/{item['imagePath']}?q=80&w=900&fm=jpg"
                 if item.get("imagePath") else None,
    }


# ---- Stadt und Land direkt (31.12.2026): die Tochter WoGeHe (Objektnummern 1050/...) steht nicht auf
# inberlinwohnen. Die Wohnungssuche von stadtundland.de liest ihre Angebote aus dieser Schnittstelle.
SUL_API = "https://d2396ha8oiavw0.cloudfront.net/sul-main/"
SUL_PAGE = "https://www.stadtundland.de/wohnungssuche/"
# Ortsteile der Schnittstelle -> Bezirk (wie auf inberlinwohnen)
SUL_BEZIRK = {"hellersdorf": "Marzahn-Hellersdorf", "marzahn": "Marzahn-Hellersdorf", "köpenick": "Treptow-Köpenick",
              "treptow": "Treptow-Köpenick", "neukölln": "Neukölln", "tempelhof": "Tempelhof-Schöneberg",
              "schöneberg": "Tempelhof-Schöneberg", "spandau": "Spandau", "reinickendorf": "Reinickendorf",
              "lichtenberg": "Lichtenberg", "mitte": "Mitte", "pankow": "Pankow", "friedrichshain": "Friedrichshain-Kreuzberg",
              "kreuzberg": "Friedrichshain-Kreuzberg", "charlottenburg": "Charlottenburg-Wilmersdorf",
              "wilmersdorf": "Charlottenburg-Wilmersdorf", "steglitz": "Steglitz-Zehlendorf", "zehlendorf": "Steglitz-Zehlendorf"}


def dotnum(v):
    """'56.29' / '3.00' (Punkt als Komma) -> Zahl."""
    try:
        return float(str(v).strip())
    except (TypeError, ValueError):
        return None


def sul_listing(item, precincts, now):
    addr, det, costs = item.get("address") or {}, item.get("details") or {}, item.get("costs") or {}
    immo = det.get("immoNumber") or ""
    district = precincts.get(addr.get("precinct") or "", "")
    bezirk = SUL_BEZIRK.get(district.lower(), "")
    rooms = dotnum(det.get("rooms"))
    floor = re.search(r",\s*(\d+)\.\s*G\b", item.get("headline") or "")
    img = (item.get("image") or {}).get("filename")
    return {
        "id": f"sul:{immo}", "url": SUL_PAGE + quote(immo, safe=""), "title": item.get("headline") or "",
        "company": "stadtundland", "rooms": int(rooms) if rooms is not None and rooms.is_integer() else rooms,
        "size": dotnum(det.get("livingSpace")), "cold": num(costs.get("coldRent")),
        "price": num(costs.get("totalRent") or costs.get("warmRent")), "wbs": None,
        "floor": int(floor.group(1)) if floor else (0 if re.search(r"\bEG\b", item.get("headline") or "") else None),
        "levels": None, "year": None, "coord": None,
        "bezirk": bezirk, "plz": str(addr.get("postal_code") or ""),
        "address": f"{addr.get('street', '')} {addr.get('house_number', '')}".strip(),
        "district": district_ok(bezirk) if bezirk else None,
        "text": f"{item.get('headline', '')} {addr.get('precinct', '')}",
        "online_since": offers.iso(now),
        "image": f"{SUL_API.split('/sul-main')[0]}/{img}" if img else None,
    }


def fetch_sul(seen, known_urls, now):
    """Neue Angebote der Stadt-und-Land-Suche, die nicht schon über inberlinwohnen kommen."""
    try:
        raw = wbm_bot.HTTP.get(SUL_API + "districts", timeout=20).content.decode("utf-8")
        precincts = {sub: d["district"] for d in json.loads(raw) for sub in d.get("subdistrict") or []}
    except Exception:
        precincts = {}
    out, offset = [], 0
    for _ in range(10):  # 10 Angebote pro Abruf
        try:
            r = wbm_bot.HTTP.post(SUL_API + "immoSearch", data=json.dumps({"offset": offset, "cat": "wohnung"}),
                                  headers={"Content-Type": "text/plain;charset=UTF-8"}, timeout=20)
            d = r.json()
        except Exception as e:
            print(f"[Stadt und Land] Suche nicht lesbar ({type(e).__name__})")
            break
        items = d.get("data") or []
        for item in items:
            l = sul_listing(item, precincts, now)
            immo = unquote(l["url"].rsplit("/", 1)[-1])
            if l["id"] in seen or any(immo in unquote(u) for u in known_urls):
                continue
            if l["address"] and l["plz"]:
                try:
                    l["coord"] = rating.geocode(f"{l['address']}, {l['plz']} Berlin")
                    time.sleep(1.1)
                except Exception:
                    pass
            out.append(l)
        offset += len(items)
        if not items or offset >= int(d.get("count") or 0):
            break
    return out


def title_says_wbs(title):
    """WBS im Titel, ohne dass er verneint wird ("ohne WBS", "kein WBS", "WBS nicht nötig")."""
    return bool(re.search(r"WBS|Wohnberechtigung", title, re.I)
                and not re.search(r"\b(ohne|kein|keine|keinen|nicht)\b", title, re.I))


def page_says_wbs(html):
    """Die Seite der Gesellschaft kennzeichnet WBS-Wohnungen teils nur mit einem Bild-Etikett
    wie "220er" (degewo), auch wenn inberlinwohnen "nicht erforderlich" sagt."""
    soup = BeautifulSoup(html, "html.parser")
    if any(re.fullmatch(r"\s*(100|140|160|180|220)er\s*", cap.get_text()) for cap in soup.find_all("figcaption")):
        return True
    # Gewobag: Banner "Geförderte Wohnung auch für mittlere Einkommen" (WBS 140 bis 220 nötig).
    # Nur die Einzahl: in der Navigation steht allgemein "Alles zum Wohnberechtigungsschein".
    return bool(PAGE_WBS.search(soup.get_text(" ")))


PAGE_WBS = re.compile(r"Geförderte Wohnung\b(?!en)|WBS[\s-]*(ist\s*)?(erforderlich|notwendig|benötigt)"
                      r"|Wohnberechtigungsschein\s*(ist\s*)?(erforderlich|notwendig|benötigt)", re.I)


def matches(l):
    """Im Zweifel lieber melden als verpassen: unbekannte Werte schließen nicht aus."""
    if l["company"] in SKIP_COMPANIES or l["district"] is False:
        return False
    if (l["wbs"] or title_says_wbs(l["title"])) and not ALLOW_WBS:
        return False
    if re.search(r"Senioren|ab \d\d Jahre", l["title"], re.I):
        return False
    if l["rooms"] is not None and not (MIN_ROOMS <= l["rooms"] <= MAX_ROOMS):
        return False
    if (l["price"] or 0) > MAX_WARMMIETE or (l["cold"] or 0) > MAX_KALTMIETE:
        return False
    return True


def rated(l):
    """Bewertung als rating.Rated. Braucht kein Netz."""
    where = "Prenzlauer Berg" if l["plz"] in PRENZLAUER_BERG_PLZ else l["bezirk"]
    return rating.rate(l["price"], l["size"], l["rooms"], rating.parse_features(l["text"]),
                       l["coord"], l["floor"], where, year=l["year"], levels=l["levels"])


def rate(l):
    """(Anzahl Sterne, Sterne-Text, Kurzbegründung)."""
    r = rated(l)
    return r.stars, r[0], r[1]


def app_offer(l, r):
    """Ein Angebot so, wie es die Handy-Ansicht (docs/index.html) braucht."""
    return {
        "source": "ibw", "company": l["company"], "url": l["url"], "title": l["title"],
        "address": f"{l['address']}, {l['plz']} Berlin", "bezirk": l["bezirk"],
        "images": list(dict.fromkeys(([l["image"]] if l["image"] and len(l.get("more_images") or []) < 2 else [])
                                     + l.get("more_images", []))),
        # Gewobag stellt die Fotos manchmal erst etwas später online: dann später nachholen
        "photos_checked": PHOTOS_VERSION if l.get("more_images") else None,
        "plans": l.get("plans") or None,
        "rooms": l["rooms"], "price": l["price"], "cold": l["cold"], "size": l["size"],
        "floor": l["floor"], "levels": l["levels"], "year": l["year"],
        "stars": r.stars, "why": r[1], "points": r.points, "parts": r.parts,
        "online_since": l["online_since"],
        "request_url": l.get("request_url"),
        "coord": list(l["coord"]) if l.get("coord") else None,  # für die Karte in der Handy-Ansicht
    }


def describe(l, stars, why, request=None):
    price = f"{l['price']:.0f} € warm" if l["price"] else "Miete unbekannt"
    line = f"{stars}  {l['company'] or 'Angebot'}: {l['rooms']} Zi, {price}"
    if why:
        line += f"\n{why}"
    # Link springt, wo möglich, direkt zum Anfrage-Formular der Gesellschaft
    link = l.get("request_url") or (l["url"] + FORM_ANCHOR.get(l["company"], "") if "#" not in l["url"] else l["url"])
    line += f"\n{l['address']}, {l['plz']} {l['bezirk']}\n{link}"
    if request:
        line += f"\nAnfrage: {request[0]} ({request[1]})"
        # Gewobag/Stadt und Land (Wohnungshelden-Formular mit reCAPTCHA): ohne Bestätigung auf der Seite kam
        # die Anfrage 8.-18.12.2026 in 12 von 14 Fällen nicht an. Dann lieber gleich selbst anfragen.
        if request[0] == "unklar" and l["company"] in ("gewobag", "stadtundland", "berlinovo"):
            line = "BITTE SELBST ANFRAGEN – automatisch wohl nicht angekommen\n" + line
    return line


# degewo: Der Link in der Meldung öffnet direkt das Formular (falls der Bot nicht selbst anfragt).
FORM_ANCHOR = {"degewo": "#accordion-nl-rent-details"}

# Gesellschaften, bei denen der Bot selbst anfragen kann
SENDERS = {"howoge": howoge.send_request,
           "gewobag": wohnungshelden.send_request,     # Formular im echten Browser (Wunsch 05.12.2026)
           "berlinovo": wohnungshelden.send_request,
           "stadtundland": wohnungshelden.send_request,
           "degewo": degewo_anfrage.send_request}      # Friendly Captcha rechnet im Browser selbst
# Eigene Sternegrenze je Gesellschaft (sonst wbm_bot.MIN_STARS_SEND)
SEND_MIN_STARS = {}  # 8.12.2026: überall ab wbm_bot.MIN_STARS_SEND (3), mehr Anfragen statt weniger (Wunsch)


def can_request(l, r):
    """Automatisch anfragen nur, wenn alles sicher bekannt ist und passt (wie beim WBM-Bot)."""
    return (l["company"] in SENDERS and l["district"] is True and l["wbs"] is False
            and l["price"] is not None and l["rooms"] is not None and l["rooms"] <= wbm_bot.MAX_ROOMS_SEND
            and r.stars >= SEND_MIN_STARS.get(l["company"], wbm_bot.MIN_STARS_SEND))


# Bilder, die nicht zur Wohnung gehören (Logos, Symbole, WBS-Etiketten ...)
IMG_SKIP = re.compile(r"logo|icon|sprite|favicon|avatar|placeholder|banner|badge|siegel|teaser|/404/"
                      r"|flyout|og_image|stadtkarte"
                      # HOWOGE: Panorama-Banner, Kartenhintergrund, Teaser (auf jeder Angebotsseite gleich)
                      r"|Expose-WBS|map-background|Wohnungssuche-teaser"
                      r"|\.svg|\.gif|\.png", re.I)
IMG_FILE = re.compile(r"\.(jpe?g|webp)(\?|$)", re.I)
MAX_IMAGES = 20
PHOTO_TRIES = 10  # so oft (einmal pro Lauf) nach Fotos sehen, bevor wir aufgeben
# Seiten, deren Wohnungsfotos immer im Ordner mit der Objektnummer liegen: sonst keine Fotos
OWN_FOLDER_ONLY = ("gewobag.de",)
# Seiten, deren Wohnungsfotos immer in einem festen Ordner liegen (Berlinovo seit 12/2026: davor 20 Menübilder)
PHOTO_FOLDER = {"berlinovo.de": "/images/wohnungen/"}
PHOTOS_VERSION = 10  # erhöhen, wenn sich das Foto-Sammeln ändert: dann werden alle Angebote neu geprüft


PLAN_HINT = re.compile(r"grundriss|floor.?plan", re.I)
PLAN_BOX = re.compile(r"grundriss|floor.?plan|openimmo-detail__layout|rental-plan", re.I)
PLAN_FILE = re.compile(r"\.(jpe?g|webp|png|gif)(\?|$)", re.I)


def real_image(url):
    """Bild-Weiterleitung auflösen: Stadt und Land (Next.js) zeigt Fotos als /_next/image?url=<echtes Bild>&w=750."""
    if "/_next/image" in url:
        inner = parse_qs(urlsplit(url).query).get("url")
        if inner and inner[0].startswith("https://"):
            return inner[0]
    return url


# Stadt und Land kennzeichnet Grundrisse im Dateinamen: ..._GR01_...
PLAN_NAME = re.compile(r"_GR\d{2}[_.]", re.I)


NOT_PHOTO = re.compile(r"lageplan|stadtkarte|stadtplan|\bkarte\b|umgebungskarte|kontakt|anfrage|interesse|"
                       r"hinweis|logo|werbung|banner|grundriss|provision|bestechung|piktogramm|icon", re.I)


def floor_plans(html, base):
    """Grundriss-Bilder der Seite: Bild mit alt/title "Grundriss" (Gewobag, WBM), Bildunterschrift mit
    "Grundriss" (degewo) oder Bild bzw. Link in einem Grundriss-Kasten (WBM: openimmo-detail__layout)."""
    soup = BeautifulSoup(html, "html.parser")
    out, keys = [], set()

    def add(u):
        u = real_image(urljoin(base, (u or "").strip()))
        if u.startswith("https://") and PLAN_FILE.search(u) and not re.search(r"logo|icon|favicon|sprite", u, re.I):
            k = photo_key(u)
            if k not in keys:
                keys.add(k)
                out.append(u)

    for img in soup.find_all("img"):
        label = f"{img.get('alt', '')} {img.get('title', '')}"
        fig = img.find_parent("figure")
        cap = fig.find("figcaption") if fig else None
        box = img.find_parent(class_=PLAN_BOX)
        if PLAN_HINT.search(label) or (cap and PLAN_HINT.search(cap.get_text(" "))) or box:
            link = img.find_parent("a", href=True)
            srcset = img.get("data-srcset") or img.get("srcset")
            best = (link["href"] if link and PLAN_FILE.search(link["href"]) else
                    srcset.split(",")[-1].strip().split(" ")[0] if srcset else
                    img.get("data-src") or img.get("src"))
            add(best)
        else:
            src = real_image(urljoin(base, img.get("src") or ""))
            if PLAN_NAME.search(src):
                add(src)
    return out[:4]


def page_images(html, base):
    """Fotos der Wohnung von der Seite der Gesellschaft (og:image, Bilder, Links auf Fotos).
    Die Seiten sind verschieden gebaut, deshalb grob: alle JPG/WebP außer Logos und Symbolen."""
    soup = BeautifulSoup(html, "html.parser")
    found = []
    og = soup.find("meta", attrs={"property": "og:image"})
    if og and og.get("content"):
        found.append(og["content"])
    for tag in soup.find_all(["img", "source"]):
        srcset = tag.get("data-srcset") or tag.get("srcset")
        if srcset:  # größte Variante: der letzte Eintrag
            found.append(srcset.split(",")[-1].strip().split(" ")[0])
        found += [tag.get(a) for a in ("data-src", "data-lazy-src", "src") if tag.get(a)]
    found += [a["href"] for a in soup.find_all("a", href=True)]
    # Bilder, die laut Beschriftung keine Fotos der Wohnung sind (Gewobag: alt="Lageplan", "Stadtkarte" ...):
    # auch die Links auf dieselbe Datei auslassen
    bad = set()
    for tag in soup.find_all("img"):
        if NOT_PHOTO.search(f"{tag.get('alt', '')} {tag.get('title', '')}"):
            for a in ("data-src", "data-lazy-src", "src"):
                if tag.get(a):
                    bad.add(photo_key(offers.full_size(real_image(urljoin(base, tag[a].strip())))))
    out, keys = [], {}
    for u in found:
        u = offers.full_size(real_image(urljoin(base, u.strip())))
        if not (u.startswith("https://") and IMG_FILE.search(u) and not IMG_SKIP.search(u)):
            continue
        key = photo_key(u)
        if key in bad:
            continue
        if key not in keys:
            keys[key] = len(out)
            out.append(u)
        elif "_processed_" in out[keys[key]] and "_processed_" not in u:
            out[keys[key]] = u  # lieber das Original als die verkleinerte Fassung
    # Enthalten Bildadressen die Objektnummer aus der Adresse des Angebots (z.B. Gewobag:
    # .../gewo-immo-media/0100-01707-0101-0008/...), sind nur diese Fotos der Wohnung
    folder = next((f for h, f in PHOTO_FOLDER.items() if h in base), None)
    if folder:
        return [u for u in out if folder in u][:MAX_IMAGES]
    token = base.split("?")[0].rstrip("/").rsplit("/", 1)[-1].rsplit(".", 1)[0]
    own = [u for u in out if len(token) >= 6 and token in u]
    if not own and any(h in base for h in OWN_FOLDER_ONLY):
        return []  # Angebot weg oder Übersichtsseite: dort sind nur allgemeine Bilder der Gesellschaft
    return (own or out)[:MAX_IMAGES]


def photo_key(url):
    """Dasselbe Foto in verschiedenen Größen erkennen: TYPO3 macht aus "5723.jpg" etwa
    "_processed_/b/4/csm_5723_1a2b3c4d5e.jpg"."""
    name = url.split("?")[0].rsplit("/", 1)[-1].rsplit(".", 1)[0]
    return re.sub(r"_[0-9a-f]{10}$", "", re.sub(r"^csm_", "", name))


def add_missing_photos(store, limit=5):
    """Angebote, die schon vor dem Foto-Sammeln in der Liste waren: pro Lauf ein paar nachholen."""
    todo = [(k, o) for k, o in store["offers"].items() if k.startswith("ibw-") and not o.get("gone")
            and o.get("photos_checked") != PHOTOS_VERSION and safe_url(o.get("url"))]
    for key, o in todo[:limit]:
        wbs, more, plans = company_page(o)
        if wbs and not ALLOW_WBS and not o.get("requested"):
            del store["offers"][key]  # gefördert/WBS: erst auf der Seite der Gesellschaft erkennbar
            continue
        o["photo_tries"] = 0 if more else o.get("photo_tries", 0) + 1
        if more or o["photo_tries"] >= PHOTO_TRIES:
            o["photos_checked"] = PHOTOS_VERSION
        # Schon gesicherte Fotos (angefragte Wohnung) nie ersetzen: die Originale sind oft schon gelöscht.
        # 20.11.2026 hat genau das die Kopien von 23 Wohnungen gekostet.
        if not (o.get("photos_kept") or any(offers.is_local(u) for u in o.get("images") or [])):
            # Bild von inberlinwohnen behalten, Fotos der Gesellschaft neu (frühere Versuche hatten Ausschuss)
            first = [u for u in (o.get("images") or [])[:1] if "inberlinwohnen.de" in u and len(more) < 2]
            o["images"] = list(dict.fromkeys(first + more))
        if plans and not any(offers.is_local(u) for u in o.get("plans") or []):
            o["plans"] = plans


# ---- "Wenn Geld egal wäre" (Wunsch 26.11.2026): die krassesten Angebote, auch zu teuer, zu groß oder
# außerhalb der Wunschbezirke. Bewertet wird alles außer dem Preis. Nur ohne WBS, nicht WBM (eigener Bot).
DREAM_MIN = 62          # Punkte ohne Kosten (0-100), ab hier kommt ein Angebot in den Traum-Tab
DREAM_MAX = 40          # höchstens so viele (die besten)
DREAM_PAGES = 3         # Seiten der Gesellschaft pro Lauf (Fotos, WBS-Banner)


def dream_points(r):
    parts = {k: v for k, v in (r.parts or {}).items() if k != "Kosten"}
    total = sum(v[1] for v in parts.values())
    return round(100 * sum(v[0] for v in parts.values()) / total) if total else 0


def dream_reasons(l):
    """Warum das Angebot nicht in der normalen Liste steht."""
    why = []
    if (l["price"] or 0) > MAX_WARMMIETE:
        why.append(f"{l['price']:.0f} € warm")
    elif (l["cold"] or 0) > MAX_KALTMIETE:
        why.append(f"{l['cold']:.0f} € kalt")
    if l["rooms"] is not None and l["rooms"] > MAX_ROOMS:
        why.append(f"{l['rooms']:g} Zimmer")
    if l["district"] is False:
        why.append(f"{l['bezirk']}")
    return why


def dream_candidate(l):
    if l["company"] in SKIP_COMPANIES or (l["wbs"] or title_says_wbs(l["title"])) and not ALLOW_WBS:
        return False
    if re.search(r"Senioren|ab \d\d Jahre", l["title"], re.I):
        return False
    return not matches(l) and bool(dream_reasons(l))


def add_dream(store, l, now):
    r = rated(l)
    pts = dream_points(r)
    if pts < DREAM_MIN:
        return
    entry = app_offer(l, r)
    entry.update(dream=pts, why_not=dream_reasons(l))
    old = store.setdefault("dream", {}).get(f"ibw-{l['id']}")
    if old:  # Fotos und Prüfung vom letzten Mal behalten
        entry.update({k: old[k] for k in ("images", "plans", "dream_checked") if old.get(k)})
    store["dream"][f"ibw-{l['id']}"] = entry


def check_dream(store, limit=DREAM_PAGES):
    """Pro Lauf ein paar Traum-Angebote auf der Seite der Gesellschaft ansehen: Fotos holen, WBS aussortieren."""
    dream = store.get("dream") or {}
    todo = sorted(((k, o) for k, o in dream.items() if not o.get("dream_checked") and safe_url(o.get("url"))),
                  key=lambda x: -x[1].get("dream", 0))
    for key, o in todo[:limit]:
        wbs, more, plans = company_page(o)
        if wbs and not ALLOW_WBS:
            del dream[key]
            continue
        first = [u for u in (o.get("images") or [])[:1] if "inberlinwohnen.de" in u]
        o["images"] = list(dict.fromkeys(first + more))
        o["plans"] = plans or None
        o["dream_checked"] = True
    # nur die besten behalten
    keep = sorted(dream, key=lambda k: -dream[k].get("dream", 0))[:DREAM_MAX]
    store["dream"] = {k: dream[k] for k in keep}


REQUEST_RETRIES = 3
# Fehler, bei denen die Seite nur noch nicht so weit war: in den nächsten Läufen erneut versuchen
NOT_YET = (wohnungshelden.NO_BUTTON, degewo_anfrage.NO_FORM, degewo_anfrage.CAPTCHA_SLOW)


def retry_requests(store, person, send, now, skip=()):
    """Anfragen nachholen, bei denen der Anfrage-Knopf noch fehlte (höchstens REQUEST_RETRIES Läufe).
    Push nur, wenn es jetzt geklappt hat."""
    retry = store.get("request_retry") or {}
    for key in list(retry):
        o = store["offers"].get(key)
        if key in skip:
            continue
        if not o or o.get("requested") in offers.REQUESTED or o.get("company") not in SENDERS:
            del retry[key]
            continue
        retry[key] += 1
        status, info = SENDERS[o["company"]](o, person, send)
        if status in offers.REQUESTED:
            o.update(requested=status, requested_at=offers.iso(now))
            if o.get("company") == "howoge":  # nur die HOWOGE schickt einen Bestätigungslink per Mail
                o["confirm"] = "offen"
            wbm_bot.notify(f"Anfrage nachgeholt: {o.get('address', '')}\nAnfrage: {status} ({info})\n{o.get('url', '')}")
            del retry[key]
        elif retry[key] >= REQUEST_RETRIES or info not in NOT_YET:
            del retry[key]
    if not retry:
        store.pop("request_retry", None)


def safe_url(u):
    return u if isinstance(u, str) and u.startswith("https://") else None


def request_link(html, base, company=""):
    """Direkter Link zum Bewerbungsformular (Berlinovo: Wohnungshelden-Frame, Gesobau: Immomio)."""
    soup = BeautifulSoup(html, "html.parser")
    if company == "berlinovo":
        a = soup.find("a", href=re.compile(r"/de/wohnen/anfrage\?"))
        return safe_url(urljoin(base, a["href"])) if a else None
    if company == "gesobau":
        a = soup.find("a", href=re.compile(r"^https://tenant\.immomio\.com/apply/"))
        return safe_url(a["href"]) if a else None
    return None


def company_page(l):
    """Seite der Gesellschaft (nur für Treffer): (WBS-Etikett gefunden?, Fotos der Wohnung, Grundrisse)."""
    # HOWOGE weiter über requests (dort fragt der Bot per POST an), alle anderen im echten Browser
    get = wbm_bot.HTTP.get if l.get("company") == "howoge" else browser.get
    try:
        resp = get(l["url"], timeout=20)
    except (requests.RequestException, browser.BrowserError):
        return False, [], []
    if resp.status_code != 200:  # z.B. Angebot schon weg: Fehlerseite hat keine Wohnungsfotos
        return False, [], []
    req_url = request_link(resp.text, l["url"], l.get("company", ""))
    if req_url:
        l["request_url"] = req_url
    plans = floor_plans(resp.text, l["url"])
    keys = {photo_key(u) for u in plans}
    photos = [u for u in page_images(resp.text, l["url"]) if photo_key(u) not in keys]
    return page_says_wbs(resp.text), photos, plans


def fetch_new(seen, first_run):
    """Seiten durchgehen, bis eine Seite nichts Neues mehr enthält (neueste stehen vorn).
    Gibt (neue Angebote, Problem) zurück."""
    new = {}
    for page in range(1, MAX_PAGES + 1):
        try:
            resp = browser.get(URL, params={"page": page}, timeout=30)
        except (requests.RequestException, browser.BrowserError) as e:
            return list(new.values()), str(e) or type(e).__name__
        if resp.status_code != 200:
            return list(new.values()), f"HTTP {resp.status_code}"
        blocked = browser.blockers(resp.visible)
        if blocked:
            return list(new.values()), "Sperrseite (" + ", ".join(blocked) + ")"
        listings = parse_page(resp.text)
        if not listings:
            # Seite 1 ohne Karten: Aufbau geändert (oder wirklich leer, bei 6 Gesellschaften unwahrscheinlich)
            return list(new.values()), "keine Angebote lesbar" if page == 1 else None
        fresh = [l for l in listings if l["id"] not in seen and l["id"] not in new]
        new.update((l["id"], l) for l in fresh)
        if not fresh and not first_run:
            break
        time.sleep(0.5)
    return list(new.values()), None


def main():
    now = datetime.now(wbm_bot.TZ)
    stats = wbm_bot.load_stats(now.strftime("%Y-%m-%d"))
    first_run = not SEEN_FILE.exists()
    seen = set() if first_run else set(json.loads(SEEN_FILE.read_text()))
    store = offers.load()
    # Handy-Ansicht zum ersten Mal füllen: einmal alle Seiten ansehen
    seed = not store.get("ibw_seeded")

    new, problem = fetch_new(set() if seed else seen, first_run or seed)
    if problem:
        wbm_bot.outage(stats, f"inberlinwohnen-Bot: Seite nicht sauber lesbar ({problem}). Bitte prüfen.", now,
                       key="alert_day_ibw")
        wbm_bot.STATS_FILE.write_text(json.dumps(stats, indent=1, ensure_ascii=False))
        if not new or first_run:  # nichts Brauchbares (oder unvollständiger erster Lauf): beim nächsten Mal neu
            return
    elif wbm_bot.outage_over(stats, key="alert_day_ibw"):
        wbm_bot.STATS_FILE.write_text(json.dumps(stats, indent=1, ensure_ascii=False))
    # Stadt und Land direkt dazu (nur, was inberlinwohnen nicht schon hat)
    if not first_run and os.environ.get("SUL_SOURCE", "1") == "1":
        known = [l["url"] for l in new] + [o.get("url") or "" for o in store["offers"].values()]
        try:
            new += fetch_sul(seen, known, now)
        except Exception as e:  # zweite Quelle darf den Lauf nie stoppen
            print(f"[Stadt und Land] übersprungen ({type(e).__name__})")

    # Scharf mit demselben Schalter wie der WBM-Bot (WBM_SEND=1), sonst Trockenlauf.
    # Die HOWOGE verlangt ein Haushaltsnettoeinkommen von mindestens dem Dreifachen der
    # Gesamtmiete: MAX_WARM_SEND (falls gesetzt) ist die höchste Gesamtmiete, bis zu der angefragt wird.
    max_warm = wbm_bot.send_cap()
    send = os.environ.get("WBM_SEND") == "1"
    person, missing = wbm_bot.load_person()
    sends = 0
    hits = []
    # Traum-Tab einmal mit allen Angeboten füllen, danach nur noch die neuen
    dream_pool = new
    if "dream" not in store and not first_run:
        dream_pool, _ = fetch_new(set(), True)
        store["dream"] = {}
    for l in dream_pool:
        if dream_candidate(l):
            add_dream(store, l, now)
    for l in new:
        fresh = l["id"] not in seen
        since = offers.parse_time(l["online_since"])
        recent = since is None or now - since < offers.KEEP_UNREQUESTED
        if not matches(l) or not (fresh or recent):
            continue
        wbs, l["more_images"], l["plans"] = company_page(l)
        if wbs and not ALLOW_WBS:
            continue
        r = rated(l)
        request = None
        if (fresh and not first_run and can_request(l, r) and sends < wbm_bot.MAX_SENDS_PER_RUN
                and not (send and (missing or (max_warm is not None and l["price"] > max_warm)))):
            sends += 1
            # Schon VOR dem Senden merken und speichern: nie doppelt anfragen, auch nach Absturz
            seen.add(l["id"])
            SEEN_FILE.write_text(json.dumps(sorted(seen, key=str)))
            request = SENDERS[l["company"]](l, person, send)
        if recent or request:  # in die Handy-Ansicht kommt jeder Treffer, egal wie viele Sterne
            entry = app_offer(l, r)
            old = store["offers"].get(f"ibw-{l['id']}", {})
            if len(old.get("images") or []) > len(entry["images"]):  # Seite gerade nicht erreichbar
                entry["images"] = old["images"]
            if request and request[0] in offers.REQUESTED:
                entry.update(requested=request[0])
                if l["company"] == "howoge":  # nur die HOWOGE schickt einen Bestätigungslink per Mail
                    entry["confirm"] = "offen"
            offers.add(store, f"ibw-{l['id']}", entry, now)
        if fresh and r.stars >= MIN_STARS:
            hits.append((r.stars, l, r[0], r[1], request))
    hits.sort(key=lambda h: -h[0])  # beste zuerst
    # Knopf fehlte: in den nächsten Läufen noch einmal versuchen (Seite oft erst kurz danach frei)
    retry_requests(store, person, send, now, skip={f"ibw-{h[1]['id']}" for h in hits})
    for _, l, _, _, request in hits:
        if request and request[0] == "fehler" and request[1] in NOT_YET:
            store.setdefault("request_retry", {})[f"ibw-{l['id']}"] = 0
    add_missing_photos(store)
    check_dream(store)
    wbm_bot.keep_requested_photos(store)  # Fotos angefragter Wohnungen sichern (auch die von WBM)
    store["ibw_seeded"] = store.get("ibw_seeded") or not problem
    offers.save(store, now)

    if first_run and hits:
        # Alles ist "neu": eine Sammelmeldung statt vieler einzelner
        top = hits[:FIRST_RUN_TOP]
        wbm_bot.notify(f"inberlinwohnen-Bot gestartet: {len(hits)} passende Angebote online, "
                       f"die besten {len(top)}:\n\n" + "\n\n".join(describe(l, s, w) for _, l, s, w, _ in top))
    else:
        for _, l, stars, why, request in hits:
            text = describe(l, stars, why, request)
            wbm_bot.notify(text)  # "BITTE SELBST ANFRAGEN" normal, nicht dringend (Wunsch 22.12.2026)

    seen |= {l["id"] for l in new}
    SEEN_FILE.write_text(json.dumps(sorted(seen, key=str)))
    print(f"[inberlinwohnen] {len(new)} Angebote geprüft, {len(hits)} Treffer gemeldet.")


if __name__ == "__main__":
    main()
