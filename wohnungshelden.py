"""Anfrage über Wohnungshelden-Formulare (Gewobag, Berlinovo, Stadt und Land) im echten Browser.

Beide Gesellschaften betten ein Formular von app.wohnungshelden.de ein, aber in zwei Fassungen:
- Gewobag (Stand 05.12.2026): ältere Oberfläche (nz-form, ng-select), Formular steckt schon auf der
  Angebotsseite und wird mit "Anfrage senden" (button.rental-contact, außerhalb jedes <form>)
  aufgeklappt. Davor liegt ein Cookie-Banner (Borlabs): "Speichern wie ausgewählt" = nur notwendige.
- Berlinovo: neuere Oberfläche (Angular Material) auf einer eigenen Anfrage-Seite (request_url, die
  ibw_bot.company_page findet). Stellt je Angebot eigene Ja/Nein-Fragen (Einkommensgrenze, Senioren).
- Stadt und Land: dieselbe neuere Oberfläche, direkt auf der Angebotsseite eingebettet. Fragt
  "Ab wann?" (Antwort: ab sofort = heute) und "Warmmiete höchstens 35 % des Einkommens?".

Beide schicken über einen reCAPTCHA-Knopf ab (unsichtbar, kein Rätsel). Ein Captcha zu lösen
versucht der Bot nie: lehnt die Seite ab, kommt die Meldung mit Link aufs Handy.

Grundsatz: Jede sichtbare Frage braucht eine Regel in answer(). Kennt der Bot eine Frage nicht (oder
fehlt eine Angabe wie das Einkommen), wird NICHTS abgeschickt. Lieber eine Anfrage von Hand als eine
falsche Angabe. Im Protokoll (öffentlich) stehen nie Werte, nur Beschriftungen.
"""
import os
import re
from datetime import datetime

import browser
import wbm_bot
from degewo_form import KINDER, PERSONEN, SUCCESS

HOST = "https://app.wohnungshelden.de/"
MESSAGE = ("Guten Tag, ich interessiere mich sehr für die Wohnung und freue mich über einen "
           "Besichtigungstermin. Viele Grüße")
REJECTED = re.compile(r"captcha|nicht (gesendet|versendet|übermittelt)|fehler ist aufgetreten|"
                      r"bereits (beworben|angefragt)|nicht mehr verfügbar", re.I)
SKIP = object()  # Feld bewusst leer lassen

# Sichtbare Felder des Formulars einsammeln. Jedes bekommt data-bot-i als Griff für Playwright.
# label: Text der Frage (beim Optionsfeld die ganze Frage), options: Ja/Nein usw.
COLLECT = """() => {
  const shown = e => !!(e.offsetWidth || e.offsetHeight || e.getClientRects().length);
  const text = e => (e ? e.innerText : '').replace(/\\s+/g, ' ').trim();
  const block = e => e.closest('formly-field, nz-form-item, mat-form-field') || e.parentElement;
  const question = e => e.closest('formly-field') || block(e);  // Frage steht oft außerhalb des mat-form-field
  // Gewobag: "Liegt Ihr Einkommen innerhalb oben stehender Einkommensspanne?" meint die gerade
  // sichtbare Spanne (hängt an der Haushaltsgröße): die kommt mit in die Beschriftung der Frage
  const ranges = [...document.querySelectorAll('*')].filter(e => !e.children.length && shown(e)
      && /Einkommensspanne:/.test(e.innerText || '')).map(text);
  const withContext = q => /oben stehend/.test(q) ? ranges.join(' # ') + ' # ' + q : q;
  const out = [], radios = {};
  let i = 0;
  for (const e of document.querySelectorAll('input, textarea, ng-select, mat-select')) {
    if (e.type === 'hidden' || e.type === 'submit' || !shown(e)) continue;
    if (e.tagName !== 'NG-SELECT' && e.closest('ng-select')) continue;  // Suchfeld im Auswahlfeld
    if (e.tagName !== 'MAT-SELECT' && e.closest('mat-select')) continue;
    e.setAttribute('data-bot-i', i);
    const kind = ['NG-SELECT', 'MAT-SELECT'].includes(e.tagName) ? 'select' : e.tagName === 'TEXTAREA' ? 'text'
               : ['radio', 'checkbox'].includes(e.type) ? e.type : 'text';
    const own = e.labels && e.labels[0] ? text(e.labels[0]) : '';
    if (kind === 'radio') {
      const g = e.name || (e.closest('mat-radio-group') || {}).id || 'r';
      if (!radios[g]) { radios[g] = {i: [], kind, label: withContext(text(question(e))).slice(0, 600), options: []}; out.push(radios[g]); }
      radios[g].i.push(i); radios[g].options.push(own || e.value);
    } else {
      out.push({i: [i], kind, label: (kind === 'checkbox' ? text(question(e)) : (own || text(block(e)))).slice(0, 400),
                options: [], filled: !!e.value});
    }
    i++;
  }
  return out;
}"""

# Angular markiert ungültige Pflichtfelder mit ng-invalid
INVALID = """() => [...document.querySelectorAll('input.ng-invalid, textarea.ng-invalid, ng-select.ng-invalid, mat-select.ng-invalid, mat-radio-group.ng-invalid, mat-checkbox.ng-invalid')]
  .filter(e => e.offsetWidth || e.offsetHeight).map(e => (e.closest('formly-field, nz-form-item, mat-form-field') || e).innerText.replace(/\\s+/g, ' ').trim().slice(0, 60))"""


def split_street(strasse):
    """"Musterstr. 12a" -> ("Musterstr.", "12a")."""
    # auch ohne Leerzeichen ("Musterstr.12"), mit Komma ("Musterstr. 12,") oder "Nr." davor
    s = re.sub(r"[,;]\s*$", "", strasse.strip())
    m = re.match(r"^(.*?[^\d\s])\s*(?:Nr\.?\s*)?(\d+\s*[a-zA-Z]?(?:\s*[-/]\s*\d+\s*[a-zA-Z]?)?)$", s)
    return (m.group(1).strip(), m.group(2).replace(" ", "")) if m else (s, "")


def euro(text):
    """"1.333,00" -> 1333.0"""
    return float(text.replace(".", "").replace(",", "."))


def income():
    raw = re.sub(r"[^\d,.]", "", os.environ.get("HAUSHALT_EINKOMMEN", ""))
    try:
        return euro(raw) if "," in raw else float(raw.replace(".", "")) if raw else None
    except ValueError:
        return None


def answer(kind, label, options, person, listing=None):
    """Antwort auf eine Frage: Text, Option, True (Häkchen), SKIP (leer lassen) oder None (unbekannt).
    listing (optional): das Angebot, für Fragen zur Miete."""
    street, number = split_street(person.get("strasse", ""))
    if person.get("hausnummer"):  # eigene Angabe (Secret) geht vor
        number = person["hausnummer"]
    if kind == "text":
        rules = [
            (r"^Vorname", person.get("vorname")), (r"^Nachname", person.get("name")),
            (r"E-?Mail", person.get("email")), (r"Telefon|Mobil", person.get("telefon")),
            (r"^Straße", street), (r"^Nr\.?$|Hausnummer", number), (r"^PLZ|Postleitzahl", person.get("plz")),
            (r"^Ort$|^Wohnort|^Stadt", person.get("ort")),
            (r"Anzahl der einziehenden Erwachsenen", PERSONEN), (r"Anzahl der einziehenden Kinder", KINDER),
            (r"Gesamtzahl der einziehenden Personen|^Anzahl der einziehenden Personen", str(int(PERSONEN) + int(KINDER))),
            (r"^Davon Kinder", KINDER),
            (r"^Ab wann", datetime.now(wbm_bot.TZ).strftime("%d.%m.%Y")),  # ab sofort (Wunsch 05.12.2026)
            (r"^Anmerkung|Nachricht", os.environ.get("ANFRAGE_TEXT") or MESSAGE),
        ]
        if re.search(r"Adresszusatz", label, re.I):
            return SKIP
        for pattern, value in rules:
            if re.search(pattern, label, re.I):
                return value or None  # Angabe fehlt in den Secrets: lieber nicht senden
        return None
    if kind == "select":
        if re.search(r"Anrede", label, re.I):
            want = person.get("anrede", "")
            return next((o for o in ("Frau", "Herr") if o.lower() == want.lower()), "Keine")
        if re.search(r"für sich selbst|für wen", label, re.I):
            return "Für mich selbst"
        if re.search(r"aufmerksam geworden", label, re.I):  # Stadt und Land (22.12.2026)
            return ["inberlinwohnen", "Internet", "Homepage", "Webseite", "Website", "Sonstige"]
        return None
    if kind == "radio":
        if re.search(r"Wohnberechtigungsschein|WBS\)? vor", label, re.I):
            return "Nein"  # angefragt werden nur Wohnungen ohne WBS (ibw_bot.can_request)
        m = re.search(r"mehr als ([\d.]+,\d{2}) ?€.{0,40}Netto-?Haushaltseinkommen", label, re.I)
        if m:  # Berlinovo: Einkommensgrenze je Angebot
            have = income()
            return None if have is None else ("Ja" if have > euro(m.group(1)) else "Nein")
        m = re.search(r"Warmmiete höchstens (\d+) ?% Ihres monatlichen Netto-?Haushaltseinkommens", label, re.I)
        if m:  # Stadt und Land
            have, rent = income(), (listing or {}).get("price")
            return None if have is None or not rent else ("Ja" if rent <= have * int(m.group(1)) / 100 else "Nein")
        if re.search(r"innerhalb oben stehender Einkommensspanne", label, re.I):  # Gewobag
            spans = re.findall(r"Einkommensspanne: ([\d.]+) ?€ ?- ?([\d.]+) ?€", label)
            have = income()
            if len(spans) != 1 or have is None:
                return None  # keine oder mehrere Spannen sichtbar: nicht raten
            low, high = (float(x.replace(".", "")) for x in spans[0])
            return "Ja" if low <= have <= high else "Nein"
        return None  # z.B. Seniorenwohnhaus "mindestens 55?": weiß der Bot nicht
    if kind == "checkbox":
        if re.search(r"Datenschutz\w* zur Kenntnis|den Tatsachen entsprechen|Datenschutzhinweis zur Kenntnis|"
                     r"garantieren die Einhaltung der Datenschutzbestimmungen", label, re.I):
            return True
        if re.search(r"sind freiwillig", label, re.I):
            return SKIP  # Gewobag: freiwillige Einwilligung zur WBS-Prüfung, nicht nötig ohne WBS
        return None
    return None


NO_BUTTON = "kein Anfrage-Knopf (evtl. schon vergeben)"
BUTTON_RETRIES = 3
BUTTON_WAIT_MS = 8_000


def open_form(page, listing):
    """Seite öffnen und das Formular zeigen. Gibt den Wohnungshelden-Rahmen zurück (oder Fehlertext)."""
    company = listing.get("company")
    url = listing["url"] if company in ("gewobag", "stadtundland") else listing.get("request_url")
    if not url:
        return "kein Link zum Anfrageformular"
    resp = page.goto(url, wait_until="domcontentloaded", timeout=30_000)
    if resp and resp.status >= 400:
        return f"HTTP {resp.status}"
    page.wait_for_timeout(3_000)
    if company == "gewobag":
        consent = page.locator("#BorlabsCookieBox").get_by_role("button", name="Speichern wie ausgewählt", exact=True)
        if consent.count() and consent.first.is_visible():
            consent.first.click(timeout=5_000)
        opener = page.locator("button.rental-contact").first
        # Gewobag schaltet den Knopf manchmal erst kurz nach dem Erscheinen auf inberlinwohnen frei
        # (7.12.2026 Grellstraße 51: um 16:02 kein Knopf, später schon): ein paar Mal neu laden
        for _ in range(BUTTON_RETRIES):
            if opener.count():
                break
            page.wait_for_timeout(BUTTON_WAIT_MS)
            page.reload(wait_until="domcontentloaded", timeout=30_000)
            page.wait_for_timeout(2_000)
        if opener.count() == 0:
            return NO_BUTTON
        if opener.evaluate("b => !!b.closest('form')"):
            return "Anfrage-Knopf liegt in einem Formular, Seite geändert"
        opener.click(timeout=5_000)
    for _ in range(20):  # bis zu 10 s auf das Formular warten
        frame = next((f for f in page.frames if f.url.startswith(HOST)), None)
        if frame and frame.locator("input[type=email], input[formcontrolname=email]").count():
            return frame
        page.wait_for_timeout(500)
    return "Formular erscheint nicht"


def tick(frame, el):
    """Optionsfeld/Häkchen setzen. Erst direkt (Berlinovo: in der Beschriftung steckt ein Link zum
    Datenschutzhinweis), sonst über die Beschriftung (Gewobag reagiert nur darauf).
    Gibt zurück, ob es danach wirklich gesetzt ist."""
    if el.is_checked():
        return True
    try:
        el.check(force=True, timeout=5_000)
    except Exception:
        pass
    if not el.is_checked():
        el_id = el.get_attribute("id")
        label = frame.locator(f'label[for="{el_id}"]') if el_id else None
        if label is not None and label.count() and label.first.is_visible():
            label.first.click(timeout=5_000, position={"x": 3, "y": 3})  # Rand, nicht der Link mittendrin
    frame.wait_for_timeout(200)
    return el.is_checked()


def fill(frame, person, listing=None):
    """Alle sichtbaren Felder beantworten. Gibt (Anzahl, Liste unbekannter Fragen) zurück."""
    done = 0
    chosen = set()  # Auswahlfelder, die schon gesetzt sind (Anzeige-Text ist nicht immer der Eintrag)
    for _ in range(4):  # Antworten blenden Fragen ein und aus: einsammeln, bis sich nichts mehr ändert
        fresh, unknown = 0, []
        for item in frame.evaluate(COLLECT):
            value = answer(item["kind"], item["label"], item["options"], person, listing)
            short = item["label"][:70]
            if value is None:
                if short not in unknown:
                    unknown.append(short)
                continue
            if value is SKIP:
                continue
            el = frame.locator(f'[data-bot-i="{item["i"][0]}"]')
            if item["kind"] == "text":
                if el.input_value() != value:
                    el.fill(value)
                    fresh += 1
            elif item["kind"] == "select":
                wanted = value if isinstance(value, list) else [value]
                if item["i"][0] in chosen:
                    continue
                if not any(w in el.inner_text() for w in wanted):
                    # Klick per Skript: bei Stadt und Land liegt ein Cookie-Banner (#cmpwrapper) über allem
                    el.evaluate("e => (e.querySelector('.mat-mdc-select-trigger, .ng-select-container') || e).click()")
                    frame.wait_for_timeout(400)
                    # ng-select (Gewobag) oder mat-select (Stadt und Land): Liste aufklappen, Eintrag wählen
                    opts = frame.locator(".ng-dropdown-panel .ng-option, mat-option, [role=option]")
                    pick = next((opts.filter(has_text=w).first for w in wanted if opts.filter(has_text=w).count()), None)
                    if pick is None:
                        frame.keyboard.press("Escape")
                        unknown.append(f"keine passende Auswahl: {short}")
                        continue
                    pick.evaluate("o => o.click()")
                    frame.wait_for_timeout(300)
                    chosen.add(item["i"][0])
                    fresh += 1
            elif item["kind"] == "radio":
                if value not in item["options"]:
                    unknown.append(short)
                    continue
                radio = frame.locator(f'[data-bot-i="{item["i"][item["options"].index(value)]}"]')
                if not radio.is_checked():
                    if not tick(frame, radio):
                        unknown.append(f"lässt sich nicht setzen: {short}")
                        continue
                    fresh += 1
            elif item["kind"] == "checkbox":
                if not el.is_checked():
                    if not tick(frame, el):
                        unknown.append(f"lässt sich nicht setzen: {short}")
                        continue
                    fresh += 1
        done += fresh
        if not fresh:
            break
        frame.wait_for_timeout(700)
    return done, unknown


def send_request(listing, person, send):
    """Wie howoge.send_request: gibt (status, info) zurück. Ohne send nur ausfüllen (Trockenlauf)."""
    page, clicked = None, False
    try:
        page = browser.new_page()
        frame = open_form(page, listing)
        if isinstance(frame, str):
            return "fehler", frame
        filled, unknown = fill(frame, person, listing)
        if unknown:
            if any(re.match(r"^(Nr\.?|Hausnummer)$", u, re.I) for u in unknown) and not split_street(
                    person.get("strasse", ""))[1] and not person.get("hausnummer"):
                return "fehler", "Hausnummer fehlt: im Secret WBM_PERSON_JSON bei strasse die Nummer ergänzen oder \"hausnummer\" eintragen"
            return "fehler", "Frage unbekannt, bitte selbst anfragen: " + " | ".join(unknown)[:200]
        invalid = frame.evaluate(INVALID)
        if invalid:
            return "fehler", "Formular unvollständig: " + " | ".join(invalid)[:200]
        # Das ganze Formular ungültig, ohne dass ein bekanntes Feld rot ist (so blieben bis 22.12.2026 die
        # Stadt-und-Land-Anfragen hängen): nicht klicken, sondern sagen, welches Feld fehlt
        if frame.evaluate("() => !!document.querySelector('form.ng-invalid')"):
            rest = frame.evaluate("""() => [...document.querySelectorAll('form .ng-invalid')].filter(e => e.tagName !== 'FORM'
                && !e.querySelector('.ng-invalid')).map(e => ((e.closest('mat-form-field, nz-form-item, formly-field')
                || e.parentElement || e).innerText || e.getAttribute('formcontrolname') || e.tagName)
                .replace(/\\s+/g, ' ').trim().slice(0, 60))""")
            return "fehler", "Formular unvollständig (unbekanntes Pflichtfeld): " + " | ".join(rest)[:200]
        if not send:
            return "trockenlauf", f"{filled} Felder ausgefüllt, nichts gesendet"
        button = frame.locator("el-recaptcha-button button, app-recaptcha-button button, button[type=submit]").filter(
            has_text=re.compile(r"Anfrage versenden", re.I)).first
        if button.count() == 0:
            return "fehler", "kein Absende-Knopf gefunden"
        # Mitschreiben, was der Server beim Absenden antwortet (21.12.2026: viele "unklar" ohne Eingangsmail;
        # Captcha-Sperre oder Formularfehler?). Nur Adresse ohne Kennungen, Status, Fehlermeldung, keine Werte.
        replies = []

        def note(r):
            if r.request.method in ("POST", "PUT") and ("wohnungshelden" in r.url or "recaptcha" in r.url):
                path = re.sub(r"/\d{5,}", "", r.url.split("?")[0].split("//", 1)[-1])[-60:]
                body = ""
                if r.status >= 400 or "wohnungshelden" in r.url:
                    try:
                        body = re.sub(r"[\w.+-]+@[\w-]+\.[\w.]+|\d{4,}", "…", r.text())[:120]
                    except Exception:
                        pass
                replies.append(f"{r.request.method} {r.status} {path} {body}".strip())

        page.on("response", note)
        clicked = True  # ab hier kann die Anfrage angekommen sein
        button.click(timeout=10_000)
        for _ in range(30):  # bis zu 15 s auf eine Antwort warten
            page.wait_for_timeout(500)
            text = " ".join(f.inner_text("body") for f in (frame, page.main_frame) if not f.is_detached())
            if SUCCESS.search(text):
                return "gesendet", "Bestätigung auf der Seite"
            if REJECTED.search(frame.inner_text("body")):
                return "fehler", "Formular nicht angenommen (evtl. reCAPTCHA)"
        print("Wohnungshelden-Antworten:", replies or "keine POST-Anfrage an den Server")
        server = "; ".join(replies[-3:]) if replies else "kein Absenden beim Server angekommen"
        return "unklar", f"abgeschickt, keine Bestätigung erkannt; Server: {server}"[:300]
    except Exception as e:
        return ("unklar" if clicked else "fehler"), type(e).__name__
    finally:
        if page is not None:
            page.close()
