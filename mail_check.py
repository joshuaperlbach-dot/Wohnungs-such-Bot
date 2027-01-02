#!/usr/bin/env python3
"""Liest die Antworten der Wohnungsgesellschaften aus dem Postfach.

Nach einer Anfrage kommt die Antwort per Mail: Absage oder Einladung zur Besichtigung.
Dieses Skript schaut nur lesend ins Postfach (nichts wird als gelesen markiert, verschoben
oder gelöscht), ordnet die Mails den angefragten Angeboten zu und trägt das Ergebnis in die
Handy-Ansicht ein. Bei einer Einladung kommt sofort eine Push-Meldung.

Zugang über Umgebungsvariablen (GitHub-Secrets), nie im Code:
  MAIL_USER           z.B. name@gmail.com
  MAIL_APP_PASSWORD   App-Passwort von Google (nicht das normale Passwort)
Fehlen sie, macht das Skript nichts.

Das Repo ist öffentlich, die Logs auch: es wird nie Mail-Inhalt ausgegeben.
"""
import email
import email.policy
import email.utils
import hashlib
import imaplib
import json
import os
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path

from bs4 import BeautifulSoup

import degewo_form
import secret_box
import howoge
import howoge_portal
import offers
import wbm_bot

HOST = "imap.gmail.com"
# nur Mails von diesen Absendern werden überhaupt abgerufen (wohnungshelden.de verschickt für Stadt und Land);
# Newsletter (z.B. newsletter.gewobag.de mit neuen Angeboten) werden übersprungen
# easysquare.com verschickt für die HOWOGE Eingangsbestätigungen und die EINLADUNGEN zur Besichtigung
SENDERS = ["wbm.de", "howoge.de", "degewo.de", "gewobag.de", "wohnungshelden.de", "easysquare.com"]
LOOK_BACK = timedelta(days=14)
# Postfach nur alle 10 Minuten öffnen (Antworten eilen nicht, und Gmail bremst bei sehr häufigem
# Anmelden). Wartet eine HOWOGE-Bestätigung, wird bei jedem Lauf nachgesehen.
CHECK_EVERY = timedelta(minutes=10)
SEEN_FILE = Path(__file__).with_name("mail_seen.json")

# Eingangsbestätigung nach einer Anfrage über das Formular (Gewobag, Stadt und Land, ...)
# HOWOGE (easysquare): "Wir werden ... nach einem automatisierten Zufallsverfahren ... einladen" ist nur der
# Eingang (enthält aber das Wort "Einladung"); die echte Einladung sagt "Besichtigungstermin anbieten".
RECEIPT = (r"Formularbestätigung|für das Ausfüllen des Formulars"
           r"|automatisierten Zufallsverfahren|Damit wir Ihre Anfrage bearbeiten"
           # HOWOGE: Bestätigung eines schon gebuchten Termins (kein neuer Alarm)
           r"|Terminbestätigung|Besichtigungstermin \(\w+\) bestätigen zu können"
           # HOWOGE: Erinnerung an einen schon gebuchten Termin
           r"|Erinnerung Besichtigungstermin|in Kürze findet Ihr Wohnungsbesichtigungstermin"
           # Gewobag: Erinnerung an den gebuchten Termin, enthält "Termin ändern/absagen" (15.12.2026 als Absage gewertet)
           r"|Terminerinnerung|an die Besichtigung erinnern|freuen uns auf den bevorstehenden Termin")
# Echte Einladung der HOWOGE. Sie enthält unten "Terminbestätigung: Link zu Termin buchen" und wurde deshalb
# am 1.12.2026 (Joachimsthaler Str. 20) als Eingang gewertet, ohne Push. Darum VOR dem Eingang prüfen.
# Nur die festen HOWOGE-Formulierungen: degewo schreibt im Eingang "Sofern wir Ihnen einen Besichtigungstermin
# anbieten können, ..." (7.12.2026 Cauerstraße 15 fälschlich als Einladung gemeldet).
REAL_INVITE = r"Besichtigungstermin anbieten zu können|Einladung Terminbuchung|bestätigen Sie innerhalb der nächsten 24 Stunden"
# degewo will nach der Anfrage noch ein zweites Formular; erst dann wird die Anfrage aufgenommen
FORM_NEEDED = r"füllen Sie das beigefügte Formular aus"
FORM_LINK = re.compile(r"https://[a-z.]*degewo\.de/\S*/application/form/\S+")

# WBM (seit 11/2026) und HOWOGE: "Selbstauskunft" innerhalb von 24 Stunden über einen Link ausfüllen, danach Losverfahren.
# Enthält auch "leider" und "Absagen versenden wir ...", ist aber die Chance auf eine Besichtigung!
SELF_DISCLOSURE = r"Selbstauskunft|Ihr Profil innerhalb der nächsten 24 Stunden"

# Absage zuerst prüfen: auch sie enthält das Wort "Besichtigung"
DECLINE = r"nicht möglich, alle Anfragen|leider|nicht berücksichtig|bereits vergeben|abgesagt|\bAbsage\b"
INVITE = r"einlad|Besichtigungstermin|Termin (am|für|zur)|laden wir Sie|Bitte bestätigen Sie"


def is_howoge(msg):
    """Mail von der HOWOGE (eigene Domain oder ihr Portal easysquare)?"""
    sender = email.utils.parseaddr(str(msg.get("From", "")))[1].lower()
    return sender.endswith(("howoge.de", "easysquare.com"))


def classify(text):
    """'selbstauskunft', 'absage', 'einladung' oder 'antwort' (unklar, selbst nachsehen)."""
    if re.search(SELF_DISCLOSURE, text, re.I):
        return "selbstauskunft"
    if re.search(DECLINE, text, re.I):
        return "absage"
    if re.search(INVITE, text, re.I):
        return "einladung"
    return "antwort"


def norm(text):
    """Für den Adressvergleich: 'Kleine Andreasstraße 11' == 'Kleine Andreasstrasse 11' ==
    'Kleine Andreasstr. 11'. Umlaute und ß fallen ganz weg, damit auch Mails mit kaputt
    kodierten Sonderzeichen ("straÃŸe") noch passen."""
    t = "".join(c if ord(c) < 128 else " " if c.isspace() else "" for c in text.lower())
    t = re.sub(r"[^a-z0-9]+", " ", t)
    t = re.sub(r"\b(\d+) (hh|vh|gh|sf|qg|[a-h])\b", r"\1\2", t)  # "20 HH" == "20HH" (17.12.2026 Margaretenstr.)
    return re.sub(r"stra(?:ss)?e\b|str\b", "str", t).strip()


def street_of(address):
    """'Kleine Andreasstrasse 11, 10243 Berlin' -> 'kleine andreasstrasse 11'."""
    return norm(address.split(",")[0])


def find_offer(store, text, any_offer=False):
    """Das angefragte Angebot (mit any_offer: irgendein Angebot), dessen Straße und Hausnummer in der Mail steht.
    Mit any_offer zählen auch Angebote aus dem Traum-Tab: die wandern dann in die normale Liste."""
    haystack = f" {norm(text)} "
    for key, o in store["offers"].items():
        street = street_of(o.get("address") or "")
        if (any_offer or o.get("requested") in offers.REQUESTED) and street and f" {street} " in haystack:
            return key
    if any_offer:
        for key, o in list((store.get("dream") or {}).items()):
            street = street_of(o.get("address") or "")
            if street and f" {street} " in haystack:
                store["offers"][key] = store["dream"].pop(key)
                return key
    return None


# Einmalig: von Hand angefragt, die Bestätigung kam, als das Angebot noch im Traum-Tab lag (26.11.2026)
REQUESTED_FROM_DREAM = {"ibw-24870": "2026-11-26T18:43:20Z"}


DUNCKER_PHOTOS = [
    "https://www.degewo.de/fileadmin/user_upload/tx_openimmo/connection-1/images/6766-degewo_bdb7035f-a54b-4354-8d91-7bc20ac4c1f9.jpg",
    "https://www.degewo.de/fileadmin/user_upload/tx_openimmo/connection-1/images/6766-degewo_3f09b8ea-8ab8-454b-9b53-06066fccf1b0.jpg",
    "https://www.degewo.de/fileadmin/user_upload/tx_openimmo/connection-1/images/6766-degewo_183fef26-17bc-47ad-90b4-a36a1ac1e166.jpg",
    "https://www.degewo.de/fileadmin/user_upload/tx_openimmo/connection-1/images/6766-degewo_e8a02413-987d-4634-ae1c-09847b02c8c9.jpg",
    "https://www.degewo.de/fileadmin/user_upload/tx_openimmo/connection-1/images/6766-degewo_d4766fe0-d646-47dd-8d22-56abeee75d3c.jpg",
    "https://www.degewo.de/fileadmin/user_upload/tx_openimmo/connection-1/images/6766-degewo_dd56a796-9040-4971-9585-ab1cd7492d39.jpg",
    "https://www.degewo.de/fileadmin/user_upload/tx_openimmo/connection-1/images/6766-degewo_c1a5c703-e1f5-49ab-b68d-de9eb549d456.jpg",
    "https://www.degewo.de/fileadmin/user_upload/tx_openimmo/connection-1/images/6766-degewo_9c95d577-de52-4eff-b4ce-1d6d0dbf125a.jpg",
    "https://www.degewo.de/fileadmin/user_upload/tx_openimmo/connection-1/images/6766-degewo_cf78887d-70aa-4c27-ac7c-bc303b019eb7.jpg",
    "https://www.degewo.de/fileadmin/user_upload/tx_openimmo/connection-1/images/6766-degewo_4f27a232-aef4-4685-bd51-b2c7adf8a868.jpg",
    "https://www.degewo.de/fileadmin/user_upload/tx_openimmo/connection-1/images/6766-degewo_442daf31-0098-482c-a8d0-ce20d6e06e93.jpg",
    "https://www.degewo.de/fileadmin/user_upload/tx_openimmo/connection-1/images/6766-degewo_7039dad4-f311-471b-91e6-d7c134e3fdf1.jpg",
    "https://www.degewo.de/fileadmin/user_upload/tx_openimmo/connection-1/images/6766-degewo_fcc8346e-dfb5-41c2-b88e-52b1de17d00a.jpg",
    "https://www.degewo.de/fileadmin/user_upload/tx_openimmo/connection-1/images/6766-degewo_8361c053-7b00-4455-a0cd-52050dc69880.jpg"
]


def promote_requested_dream(store):
    moved = False
    for key, at in REQUESTED_FROM_DREAM.items():
        o = (store.get("dream") or {}).pop(key, None)
        if o and key not in store["offers"]:
            o.update(requested="gesendet", requested_at=at, via="mail")
            store["offers"][key] = o
            moved = True
    return moved


def body_text(msg):
    """Der ganze Text der Mail. Manche Absender schicken den Inhalt nur als HTML und im
    Nur-Text-Teil bloß einen Hinweis, deshalb werden alle Textteile zusammengenommen."""
    texts = []
    for part in msg.walk():
        if part.get_content_maintype() != "text" or part.get_filename():
            continue
        try:
            content = part.get_content()
        except Exception:
            continue
        if part.get_content_subtype() == "html":
            content = BeautifulSoup(content, "html.parser").get_text(" ", strip=True)
        texts.append(content)
    return "\n".join(texts)


def links(msg):
    """Alle Links der Mail (aus HTML-Teilen die Verweise, aus Text-Teilen ausgeschriebene Adressen)."""
    found = []
    for part in msg.walk():
        if part.get_content_maintype() != "text" or part.get_filename():
            continue
        try:
            content = part.get_content()
        except Exception:
            continue
        if part.get_content_subtype() == "html":
            found += [a["href"] for a in BeautifulSoup(content, "html.parser").find_all("a", href=True)]
        else:
            # Links im Text stehen manchmal in Klammern: "[Anfrage bestätigen](http://...)"
            found += [u.rstrip(").,]>") for u in re.findall(r"https?://[^\s<>\"']+", content)]
    return found


# Der Bestätigungslink der HOWOGE gilt nur 24 Stunden
CONFIRM_VALID = timedelta(hours=24)
# Bestätigungsmail der HOWOGE, auch wenn der Link darin nicht erkannt wird
DOI_MAIL = r"bestätigen Sie Ihre Anmeldung|Besichtigungsanfrage für eine unserer Wohnungen gestellt"


def expire_confirmations(store, now):
    """Offene Bestätigungen, deren Link schon abgelaufen ist, als 'abgelaufen' markieren,
    damit eine spätere Bestätigungsmail nicht dem falschen Angebot zugeordnet wird."""
    for o in store["offers"].values():
        since = offers.parse_time(o.get("requested_at"))
        if o.get("confirm") == "offen" and since and now - since > CONFIRM_VALID and o.get("company", "howoge") == "howoge":
            o["confirm"] = "abgelaufen"


def pending_confirmation(store, text):
    """Angefragtes Angebot, das noch auf den Bestätigungslink wartet: das aus der Mail,
    sonst das älteste offene."""
    waiting = {k: o for k, o in store["offers"].items() if o.get("confirm") == "offen"}
    key = find_offer({"offers": waiting}, text)
    if key is None and waiting:
        key = min(waiting, key=lambda k: waiting[k].get("requested_at") or "")
    return key


def mail_id(msg):
    raw = (msg.get("Message-ID") or f"{msg.get('Date')}{msg.get('Subject')}").encode("utf-8", "replace")
    return hashlib.sha256(raw).hexdigest()[:16]  # nur ein Fingerabdruck landet im Repo


# HOWOGE-Terminbestätigung: "Der Termin findet in Damerowstraße 59, ... am 20.11.2026 um 13:00 Uhr statt."
TERMIN = re.compile(r"Termin (?:für [^\n]{0,120}? )?findet\b.{0,120}?\bam (\d{1,2})\.(\d{1,2})\.(\d{4}) um (\d{1,2}):(\d{2})", re.S)


def note_termin(store, key, text):
    """Datum und Uhrzeit einer gebuchten Besichtigung beim Angebot merken (für die Handy-Ansicht)."""
    m = TERMIN.search(text)
    if not (m and key and key in store["offers"]):
        return
    d, mo, y, h, mi = map(int, m.groups())
    store["offers"][key]["termin"] = offers.iso(datetime(y, mo, d, h, mi, tzinfo=wbm_bot.TZ))


MAX_MAILS_PER_OFFER = 10
MAIL_TEXT_CHARS = 12000


def readable_text(msg):
    """Lesbarer Mailtext für die Handy-Ansicht: der Nur-Text-Teil, wenn er etwas taugt, sonst das HTML als Text."""
    plain, html = [], []
    for part in msg.walk():
        if part.get_content_maintype() != "text" or part.get_filename():
            continue
        try:
            content = part.get_content()
        except Exception:
            continue
        if part.get_content_subtype() == "html":
            html.append(BeautifulSoup(content, "html.parser").get_text("\n", strip=True))
        else:
            plain.append(content)
    text = "\n".join(plain).strip()
    if len(text) < 200 and html:
        text = "\n".join(html)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text[:MAIL_TEXT_CHARS]


def attach_mail(store, key, msg, kind, passphrase):
    """Mail (verschlüsselt) beim Angebot ablegen, damit man sie in der Handy-Ansicht lesen kann.
    Im Klartext stehen nur Datum, Absender-Domain und Art (Absage, Einladung, ...)."""
    if not (passphrase and key and key in store["offers"]):
        return False
    mails = store["offers"][key].setdefault("mails", [])
    mid = mail_id(msg)
    if any(m.get("id") == mid for m in mails):
        return False
    try:
        at = offers.iso(email.utils.parsedate_to_datetime(msg.get("Date")))
    except (TypeError, ValueError):
        at = None
    sender = email.utils.parseaddr(str(msg.get("From", "")))[1].rsplit("@", 1)[-1].lower()
    box = secret_box.seal(passphrase, {"subject": str(msg.get("Subject", "")), "text": readable_text(msg)})
    mails.append({"id": mid, "at": at, "from": sender, "kind": kind, "box": box})
    mails.sort(key=lambda m: m.get("at") or "")
    del mails[:-MAX_MAILS_PER_OFFER]
    return True


def kind_of(text):
    """Art einer Mail ohne Nebenwirkungen (für das Nachtragen alter Mails)."""
    if re.search(DOI_MAIL, text, re.I):
        return "bestaetigung"
    if re.search(FORM_NEEDED, text, re.I):
        return "formular"
    if re.search(RECEIPT, text, re.I) and not re.search(REAL_INVITE, text, re.I):
        return "eingang"
    return classify(text)


def backfill(messages, store, passphrase):
    """Einmalig: Mails der letzten Tage nachträglich bei den Angeboten ablegen."""
    n = 0
    for msg in messages:
        text = f"{msg.get('Subject', '')}\n{body_text(msg)}"
        kind = kind_of(text)
        if kind != "bestaetigung":  # HOWOGE-Bestätigungslinks gehören nirgends hin
            n += attach_mail(store, find_offer(store, text, any_offer=True), msg, kind, passphrase)
    return n


def process(messages, store, seen, now, passphrase=None):
    """Neue Mails auswerten. Gibt die Push-Meldungen zurück (ohne Mail-Inhalt)."""
    notes = []
    forms = []  # zweite degewo-Formulare, die degewo_form.py gleich ausfüllt
    termine = []  # HOWOGE-Einladungen, die howoge_portal.py gleich im Portal bestätigt
    expire_confirmations(store, now)
    promote_requested_dream(store)
    for o in store["offers"].values():  # früher gespeicherte persönliche Links aus der öffentlichen Datei entfernen
        o.pop("form_url", None)
    for msg in messages:
        mid = mail_id(msg)
        if mid in seen:
            continue
        seen.add(mid)
        # Alte Mails (z.B. beim ersten Abruf eines neuen Absenders) nur eintragen, keine Push-Meldung
        try:
            fresh = now - email.utils.parsedate_to_datetime(msg.get("Date")) < timedelta(days=1)
        except (TypeError, ValueError):
            fresh = True
        before = len(notes)
        text = f"{msg.get('Subject', '')}\n{body_text(msg)}"
        confirm_links = howoge.doi_links(links(msg))
        if confirm_links:
            # HOWOGE: die Anfrage zählt erst, wenn der Link aus der Mail geöffnet wurde
            kind, key = "bestaetigung", pending_confirmation(store, text)
            where = store["offers"][key].get("address", "") if key else "ein Angebot"
            if key is None:
                # von Hand angefragt (oder schon bestätigt): Link trotzdem öffnen, das spart dir den Klick
                howoge.confirm(confirm_links[0])
            elif howoge.confirm(confirm_links[0]):
                store["offers"][key].update(requested="gesendet", confirm="bestaetigt")
            else:
                notes.append(f"HOWOGE-Anfrage für {where}: Bestätigungslink ließ sich nicht öffnen.\n"
                             "Bitte in der Mail selbst anklicken!")
        elif re.search(DOI_MAIL, text, re.I):
            # Bestätigungsmail, aber kein Link erkannt: nicht als Einladung werten, sondern Bescheid geben
            kind, key = "bestaetigung", pending_confirmation(store, text)
            if key:
                where = store["offers"][key].get("address", "")
                notes.append(f"HOWOGE-Anfrage für {where}: Bestätigungslink nicht erkannt.\n"
                             "Bitte in der Mail selbst anklicken (gilt 24 Stunden)!")
        elif re.search(FORM_NEEDED, text, re.I):
            # degewo: Anfrage ist erst vollständig mit dem zweiten Formular. degewo_form.py füllt es im
            # selben Lauf aus; der persönliche Link bleibt dafür nur in einer Datei, die nie ins Repo kommt.
            kind, key = "formular", find_offer(store, text, any_offer=True)
            link = next((u for u in links(msg) if FORM_LINK.match(u)), None)
            where = store["offers"][key].get("address", "") if key else "eine Wohnung"
            if key:
                store["offers"][key].update(requested="gesendet", requested_at=store["offers"][key].get("requested_at")
                                            or offers.iso(now), confirm="formular")
            if link and fresh:
                forms.append({"url": link, "key": key, "where": where})
            elif not link:
                notes.append(f"degewo will für {where} noch ein zweites Formular, sonst zählt die Anfrage nicht!\n"
                             "Link steht in der Mail von degewo.")
        elif re.search(RECEIPT, text, re.I) and not re.search(REAL_INVITE, text, re.I):
            # Eingangsbestätigung: von Hand angefragt -> in der Handy-Ansicht als angefragt eintragen
            kind, key = "eingang", find_offer(store, text, any_offer=True)
            if key and store["offers"][key].get("requested") not in offers.REQUESTED:
                store["offers"][key].update(requested="gesendet", requested_at=offers.iso(now), via="mail")
        else:
            kind = classify(text)
            key = find_offer(store, text)
            where = store["offers"][key].get("address", "") if key else "ein Angebot (nicht zugeordnet)"
            if key:
                store["offers"][key].update(reply=kind, reply_at=offers.iso(now))
        print(f"Mail ausgewertet: {kind}, {'zugeordnet' if key else 'nicht zugeordnet'}")
        note_termin(store, key, text)
        if kind != "bestaetigung":  # Bestätigungslinks der HOWOGE nicht ablegen
            attach_mail(store, key, msg, kind, passphrase)
        # kurzes Protokoll ohne Inhalt (die letzten 10), zur Kontrolle in offers.json
        store["mail_log"] = (store.get("mail_log") or [])[-9:] + [
            {"at": offers.iso(now), "kind": kind, "matched": bool(key), "chars": len(text)}]
        howoge_mail = is_howoge(msg)
        if kind == "selbstauskunft" and howoge_mail:
            notes.append(f"HOWOGE-CHANCE: {where}\nHOWOGE will eine Selbstauskunft. Innerhalb von 24 Stunden im "
                         "Portal hochladen (Link in der HOWOGE-Mail), sonst bist du raus!")
        elif kind == "selbstauskunft":
            notes.append(f"WBM-CHANCE: {where}\nWBM will eine Selbstauskunft. Innerhalb von 24 Stunden über den "
                         "LINK in der WBM-Mail ausfüllen, sonst bist du raus! Danach lost WBM die Besichtigungen aus.")
        elif kind == "einladung" and howoge_mail:
            if fresh:
                termine.append({"key": key, "where": where})
            notes.append(f"EINLADUNG zur Besichtigung: {where}\nHOWOGE-Termin innerhalb 24 Stunden im Portal "
                         "bestätigen, sonst ist er weg! Der Bot versucht es gleich selbst und meldet sich.")
        elif kind == "einladung":
            notes.append(f"EINLADUNG zur Besichtigung: {where}\nTermin schnell bestätigen, sonst ist er weg! "
                         "Steht in deinen Mails.")
        elif kind == "antwort" and key:  # sonstige Mails ohne Bezug zu einem Angebot: kein Push
            notes.append(f"Antwort einer Wohnungsgesellschaft zu: {where}\nBitte in den Mails nachsehen.")
        if not fresh:
            del notes[before:]
    if forms:
        degewo_form.PENDING.write_text(json.dumps(forms))
    if termine:
        howoge_portal.PENDING.write_text(json.dumps(termine))
    return notes


MAX_NEW = 30  # höchstens so viele neue Mails pro Lauf ganz laden, der Rest beim nächsten Mal


def fetch_messages(user, password, now, seen=(), limit=None):
    """Neue Mails der bekannten Absender aus den letzten Tagen holen (nur lesend).
    Gmail ist hier langsam: deshalb nur EINE Suche (Gmail-Suchsyntax über X-GM-RAW) und von
    bereits bekannten Mails nur die Kopfzeilen, ganz geladen werden nur neue."""
    days = LOOK_BACK.days
    query = f'from:({" OR ".join(SENDERS)}) -from:newsletter newer_than:{days}d'
    box = imaplib.IMAP4_SSL(HOST, timeout=30)
    try:
        box.login(user, password)
        box.select("INBOX", readonly=True)
        _, data = box.search(None, "X-GM-RAW", f'"{query}"')
        nums = data[0].split()
        if not nums:
            return []
        # Kopfzeilen aller Treffer in einem Rutsch
        _, heads = box.fetch(b",".join(nums), "(BODY.PEEK[HEADER.FIELDS (MESSAGE-ID DATE SUBJECT FROM)])")
        new = []
        for item in heads:
            if not isinstance(item, tuple):
                continue
            num = item[0].split()[0]
            head = email.message_from_bytes(item[1], policy=email.policy.default)
            if mail_id(head) not in seen and "newsletter" not in str(head.get("From", "")).lower():
                new.append(num)
        messages = []
        for num in new[:limit or MAX_NEW]:
            _, parts = box.fetch(num, "(BODY.PEEK[])")
            messages.append(email.message_from_bytes(parts[0][1], policy=email.policy.default))
        return messages
    finally:
        try:
            box.logout()
        except Exception:
            pass


def main():
    user, password = os.environ.get("MAIL_USER"), os.environ.get("MAIL_APP_PASSWORD")
    if not user or not password:
        print("[Mail] nicht eingerichtet (MAIL_USER / MAIL_APP_PASSWORD fehlen).")
        return
    now = datetime.now(wbm_bot.TZ)
    stats = wbm_bot.load_stats(now.strftime("%Y-%m-%d"))
    store = offers.load()
    if any("form_url" in o for o in store["offers"].values()):  # persönliche Links gehören nicht in die öffentliche Datei
        for o in store["offers"].values():
            o.pop("form_url", None)
        offers.save(store, now)
    if store.get("fix_termin") != 1:
        # Die Terminbestätigung für die Damerowstraße (20.11.2026, 13 Uhr) kam, bevor der Bot Termine las
        for o in store["offers"].values():
            if str(o.get("address", "")).startswith("Damerowstraße 59") and not o.get("termin"):
                o["termin"] = "2026-11-20T12:00:00Z"
        store["fix_termin"] = 1
        offers.save(store, now)
    if store.get("fix_kma") != 1:
        # Laut Josh war die WBM-Mail zur Karl-Marx-Allee 23 (27.10.2026) eine Selbstauskunft, keine Absage
        for o in store["offers"].values():
            if str(o.get("address", "")).startswith("Karl-Marx-Allee 23") and o.get("reply") == "absage":
                o["reply"] = "selbstauskunft"
        store["fix_kma"] = 1
        offers.save(store, now)
    if store.get("fix_selbstauskunft") != 1:
        # 17.11.2026: zwei WBM-Mails "Selbstauskunft" wurden fälschlich als Absage eingetragen
        for o in store["offers"].values():
            if o.get("company") == "wbm" and o.get("reply") == "absage" and str(o.get("reply_at", "")) >= "2026-11-17":
                o["reply"] = "selbstauskunft"
        store["fix_selbstauskunft"] = 1
        offers.save(store, now)
    if promote_requested_dream(store):
        offers.save(store, now)
    if store.get("fix_leege") != 1:
        # 11.12.2026: Einladung Große-Leege-Straße 75, Besichtigung Di 15.12. 10 Uhr (Josh, Mail kommt noch).
        # Außerdem: "confirm" (HOWOGE-Bestätigungslink) war auch bei anderen Gesellschaften gesetzt und lief ab,
        # dann stand die Anfrage fälschlich unter "Nicht bekommen"
        for o in store["offers"].values():
            if o.get("company") != "howoge" and o.get("confirm") in ("offen", "abgelaufen"):
                o.pop("confirm")
            if str(o.get("address", "")).startswith("Große-Leege-Straße 75"):
                o.update(requested="gesendet", reply="einladung", termin=o.get("termin") or "2026-12-15T09:00:00Z")
                o.setdefault("reply_at", "2026-12-11T12:00:00Z")
        store["fix_leege"] = 1
        offers.save(store, now)
    if store.get("fix_wern_fotos") != 1:
        # 2.1.2027: bei der Werneuchener Str. 16D waren Panorama, Karte und Provisions-Werbung mitgesichert
        for key in ("ibw-25755", "ibw-25774"):
            o = store["offers"].get(key)
            if o:
                o["images"] = [u for u in o.get("images") or [] if u.endswith("/02.webp")] or o.get("images")
        store["fix_wern_fotos"] = 1
        offers.save(store, now)
    if store.get("fix_margareten") != 1:
        # 17.12.2026: HOWOGE-Anfrage kam an (Bestätigungslink und Eingang per Mail), der Bot meldete "fehler"
        for o in store["offers"].values():
            if str(o.get("address", "")).startswith("Margaretenstraße 20HH") and not o.get("requested"):
                o.update(requested="gesendet", requested_at="2026-12-17T09:52:00Z", confirm="bestaetigt")
        store["fix_margareten"] = 1
        offers.save(store, now)
    if store.get("fix_leege2") != 1:
        # 15.12.2026: Gewobag-Terminerinnerung ("Termin ändern/absagen") wurde als Absage gewertet
        for o in store["offers"].values():
            if str(o.get("address", "")).startswith("Große-Leege-Straße 75") and o.get("reply") == "absage":
                o.update(reply="einladung")
                for m in o.get("mails") or []:
                    if m.get("kind") == "absage":
                        m["kind"] = "eingang"
        store["fix_leege2"] = 1
        offers.save(store, now)
    if store.get("fix_cauerstr") != 1:
        # 7.12.2026: degewo-Eingang zur Cauerstraße 15 wurde als Einladung gewertet: zurücknehmen
        for o in store["offers"].values():
            if str(o.get("address", "")).startswith("Cauerstraße 15") and o.get("reply") == "einladung":
                o.pop("reply", None)
                o.pop("reply_at", None)
                for m in o.get("mails") or []:
                    if m.get("kind") == "einladung":
                        m["kind"] = "eingang"
        store["fix_cauerstr"] = 1
        offers.save(store, now)
    if store.get("fix_joachimsthaler") != 1:
        # Einladung vom 1.12.2026 wurde als Eingang gewertet (siehe REAL_INVITE): nachtragen, damit sie zählt
        for o in store["offers"].values():
            if str(o.get("address", "")).startswith("Joachimsthaler Straße 20") and not o.get("reply"):
                o.update(reply="einladung", reply_at="2026-12-01T14:47:27Z")
        store["fix_joachimsthaler"] = 1
        offers.save(store, now)
    if store.get("fix_duncker_photos") != 1 and "ibw-24870" in store["offers"]:
        # 27.11.2026: Beim Sichern der Fotos gingen 14 Bilder verloren (nicht kopierbare wurden verworfen)
        o = store["offers"]["ibw-24870"]
        o["images"] = list(dict.fromkeys((o.get("images") or []) + DUNCKER_PHOTOS))
        store["fix_duncker_photos"] = 1
        offers.save(store, now)
    last = offers.parse_time(stats.get("mail_checked_at"))
    waiting = any(o.get("confirm") == "offen" for o in store["offers"].values())
    if last and now - last < CHECK_EVERY and not waiting:
        print("[Mail] zuletzt vor weniger als 10 Minuten geprüft, übersprungen.")
        return
    # Schon VOR dem Abruf merken: hängt das Postfach, kostet das höchstens alle 10 Minuten Zeit
    stats["mail_checked_at"] = offers.iso(now)
    wbm_bot.STATS_FILE.write_text(json.dumps(stats, indent=1, ensure_ascii=False))
    seen = set(json.loads(SEEN_FILE.read_text())) if SEEN_FILE.exists() else set()
    known = len(seen)
    try:
        messages = fetch_messages(user, password.replace(" ", ""), now, seen)
    except Exception as e:  # falsches Passwort, Netz weg: melden, aber den Lauf nicht abbrechen
        wbm_bot.alert(stats, f"Mail-Abruf klappt nicht ({type(e).__name__}). App-Passwort prüfen.",
                      key="alert_day_mail")
        wbm_bot.STATS_FILE.write_text(json.dumps(stats, indent=1, ensure_ascii=False))
        return
    passphrase = os.environ.get("MAIL_VIEW_KEY", "").strip()
    notes = process(messages, store, seen, now, passphrase)
    changed = len(seen) > known  # es gab neue Mails
    if passphrase and store.get("mail_texts") != 1:
        # Einmalig: Mails der letzten 14 Tage nachtragen (danach kommt jede neue Mail direkt dazu)
        try:
            added = backfill(fetch_messages(user, password.replace(" ", ""), now, limit=120), store, passphrase)
            store["mail_texts"] = 1
            changed = True
            print(f"[Mail] {added} ältere Mails bei den Angeboten abgelegt.")
        except Exception as e:
            print(f"[Mail] Nachtragen klappte nicht ({type(e).__name__}), nächster Versuch beim nächsten Lauf.")
    if changed:
        offers.save(store, now)
        SEEN_FILE.write_text(json.dumps(sorted(seen)))
    for note in notes:
        wbm_bot.notify(note, urgent=note.startswith(("EINLADUNG", "WBM-CHANCE", "HOWOGE-CHANCE")))
    print(f"[Mail] {len(messages)} Mails geprüft, {len(notes)} Meldungen.")


if __name__ == "__main__":
    main()
