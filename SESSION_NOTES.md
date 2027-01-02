# Session Notes: WBM-Wohnungsbot

Stand: 13.10.2026. Zum Weiterarbeiten in Claude Code. Enthält bewusst keine persönlichen Daten.

## Ziel
Bot für die Wohnungssuche bei der WBM (Wohnungsbaugesellschaft Berlin-Mitte): neue Angebote erkennen,
nach Kriterien filtern, bei Treffern automatisch eine Besichtigungsanfrage senden und eine
Push-Meldung mit Sternebewertung und Link schicken. Einmal täglich ein Tagesbericht.
Später evtl. weitere Gesellschaften als eigene Module (Gewobag, Gesobau, degewo, Howoge, Stadt und Land).

## Aufbau
- `wbm_bot.py`: Hauptskript. Angebote von `https://www.wbm.de/wohnungen-berlin/angebote/` parsen,
  filtern, Anfrage senden, melden, Statistik.
- `rating.py`: Sternebewertung (1-5) mit Kurzbegründung. Alle Gewichte und Wünsche stehen als Konstanten oben.
- `ibw_bot.py`: zweiter Bot für `https://www.inberlinwohnen.de/wohnungsfinder/` (alle landeseigenen
  Gesellschaften plus Berlinovo, ca. 450 Angebote). Nur finden und melden, keine Anfrage. Siehe unten.
- `offers.py` + `docs/`: Handy-Ansicht. Beide Bots tragen ihre Treffer in `docs/offers.json` ein,
  `docs/index.html` zeigt sie an (GitHub Pages, Quelle: Branch main, Ordner /docs). Siehe unten.
- `mail_check.py` (seit 28.10.2026 auch degewo, Gewobag, Stadt und Land über `wohnungshelden.de`; Newsletter
  ausgenommen): Eingangsbestätigungen markieren Handanfragen als angefragt (`via: mail`); degewo verlangt nach
  der Anfrage ein zweites Formular (Link per Mail, `confirm: formular`, Push + Knopf in der Handy-Ansicht).
  Mails älter als 1 Tag werden eingetragen, lösen aber keine Push-Meldung aus.
- `mail_check.py`: liest die Antworten der Gesellschaften aus dem Postfach (nur lesend, IMAP) und trägt
  Absage/Einladung in die Handy-Ansicht ein; bei Einladung Push. Merkt sich Mails als Fingerabdruck in `mail_seen.json`.
- `howoge.py`: automatische Besichtigungsanfrage bei der HOWOGE (aufgerufen von `ibw_bot.py`). Siehe unten.
- `watch.py`: Seiten-Wächter. Prüft alle 30 Minuten den Text der WGLi-Wohnungssuche (Wohnungsgenossenschaft
  Lichtenberg, hat keine Angebote online) und meldet per Push, wenn er sich ändert. Zustand in `watch.json`.
- `test_bot.py`: Tests mit Mocks (`python3 test_bot.py`), kein Netzwerk nötig.
- `.github/workflows/wbm.yml`: GitHub Actions, Cron alle 10 Min (`*/10 * * * *`), manuell startbar.
  Führt erst `wbm_bot.py`, dann `ibw_bot.py` aus. Committet `seen.json`, `seen_ibw.json` und `stats.json` zurück ins Repo.
- `seen.json`: bereits gemeldete/angefragte Angebote (verhindert Doppelanfragen).
- Seit 28.10.2026: Checkout immer von `main` (wartende Läufe holten sonst einen alten Stand und scheiterten beim
  Speichern an Konflikten in `offers.json`); Speichern mit `pull --rebase -X theirs` und bis zu 3 Versuchen.
  `mail_check.py` öffnet das Postfach nur alle 10 Minuten (`mail_checked_at` in `stats.json`), außer eine
  HOWOGE-Bestätigung ist offen; IMAP-Timeout 30 s. Bestätigungslinks werden auch bei Handanfragen geöffnet.
- `stats.json`: Tageszähler (gescannte Angebote, gesendete Anfragen, Tag des letzten Berichts).

## Konfiguration (GitHub, nicht im Code)
- Secret `WBM_PERSON_JSON`: JSON mit anrede, name, vorname, strasse, plz, ort, email, telefon.
- Secrets `MAIL_USER` (Gmail-Adresse) und `MAIL_APP_PASSWORD` (Google-App-Passwort): für `mail_check.py`.
  Fehlen sie, wird der Mail-Abruf übersprungen. Der echte Abruf ist nur mit Mocks getestet.
- Externer Anstoß: cron-job.org ruft alle 2 Minuten `workflow_dispatch` auf (Token des Nutzers, läuft am 11.01.2027 ab).
- Secret `NTFY_TOPIC`: geheimer Topic für Push über ntfy.sh. Alle Meldungen mit normaler Priorität
  (bis 16.10.2026 kamen 4-Sterne-Treffer als "high", das vibrierte dem Nutzer zu stark).
- Variable `WBM_SEND`: `1` = echt senden (WBM und HOWOGE), sonst Trockenlauf.
- Repo ist öffentlich (damit Actions-Minuten reichen), deshalb keine personenbezogenen Daten im Code.

## Funktionsweise
1. Angebotsseite laden, Karten parsen (Container um jeden Link `/angebote/details/`): Preis (Warmmiete),
   Zimmer, WBS-Flag, Bezirk (steht am Textanfang der Karte).
2. Benachrichtigen (`matches`): Bezirk nicht ausgeschlossen, Zimmer/Preis passen, kein WBS. Bei unklaren Daten lieber melden.
   WBS und Kaltmiete kommen aus den Feldern im Exposé ("WBS erforderlich: Ja/Nein", "Nettokaltmiete"),
   das Wort "WBS" auf der Karte ist nur ein Hinweis.
3. Automatisch anfragen (`matches_strict`): nur wenn Bezirk sicher passt und alle Daten bekannt sind.
   Max. 3 Anfragen pro Lauf: bei mehr Treffern die mit den meisten Sternen zuerst, der Rest beim nächsten Lauf.
   Nie zweimal dasselbe Angebot: `seen.json` wird schon VOR dem Senden gespeichert, und der Workflow
   committet sie auch nach Absturz/Timeout.
4. Formular: Powermail (TYPO3) im Exposé, POST multipart an `/wohnungen-berlin/angebote/details/`.
   Versteckte Felder (`__trustedProperties`, `objekt`, `mail[form]`) werden frisch von der Seite gelesen.
   WBS=nein (`wbsvorhanden`=0), Datenschutz-Häkchen `datenschutzhinweis[]`=1, Honeypot `__hp` leer lassen.
   Kein Login, kein Upload, kein Captcha beobachtet.
   Gesendet wird wie im Browser: eine Sitzung (Cookie `fe_typo_user`), Referer, multipart.
5. Erfolgserkennung per Text ("Vielen Dank", "erfolgreich", ...). Sonst Status "unklar" (zählt trotzdem als gesendet, wird im Tagesbericht markiert).
6. Bewertung läuft NACH dem Senden (Geschwindigkeit zuerst) und darf den Bot nie stoppen (try/except).
7. Tagesbericht ab 20:00 Berliner Zeit, einmal pro Tag.
8. Störung (`check_page`, seit 03.11.2026 über `outage`): Kurze Aussetzer (Timeout, HTTP 500) sind normal; der Lauf
   endet dann still und erfolgreich (keine GitHub-Fehlermails), Push erst nach 30 Minuten Störung.
   Früher: Die Seite nennt die Anzahl selbst ("8 Mietwohnungen in Berlin"). Weicht die
   gelesene Anzahl ab oder ist die Seite nicht lesbar, gibt es höchstens eine Push-Meldung pro Tag.
   Eine wirklich leere Angebotsliste ist kein Fehler.

## Tempo WBM (seit 03.11.2026)
- Der WBM-Schritt läuft als letzter vor dem Speichern und schaut `POLL_SECONDS` (100) lang alle 10 Sekunden
  auf die Angebotsseite (`wait_for_new`). Sobald ein neues passendes Angebot auftaucht, geht es sofort weiter.
  Zusammen mit dem Anstoß alle 2 Minuten ist die Seite so fast durchgehend im Blick (vorher im Schnitt ~1 Min Verzug).

## inberlinwohnen-Bot (`ibw_bot.py`)
- Jede Karte enthält ihre Daten als JSON (`wire:snapshot`, Livewire): Zimmer, Fläche, Kaltmiete, Etage,
  Gesellschaft, Link zur Gesellschaft, Adresse mit Bezirk und Koordinaten. Gesamtmiete und WBS stehen in `details`.
- 10 Angebote pro Seite, neueste zuerst, weitere Seiten per `?page=N`. Der Bot blättert, bis eine Seite nichts
  Neues enthält. Erster Lauf (ohne `seen_ibw.json`): alle Seiten (ca. 1 Minute), eine Sammelmeldung mit den besten 10.
- Filter wie beim WBM-Bot (Konstanten aus `wbm_bot.py`), aber nur Bezirk statt Ortsteil bekannt (`ALLOWED_BEZIRKE`).
  Deshalb zusätzlich: nur melden ab `MIN_STARS` = 3 Sternen. WBM-Angebote werden übersprungen (macht `wbm_bot.py`).
- Bewertung ohne Netz (Koordinaten kommen von der Seite). Prenzlauer Berg wird über die PLZ erkannt.
- WBS-Angabe der Seite ist unzuverlässig: zusätzlich Titel prüfen und bei Treffern die Seite der Gesellschaft
  (degewo kennzeichnet WBS-Wohnungen nur mit einem Bild-Etikett wie "220er"). Der Nutzer liegt knapp über WBS 220.
- Automatische Anfrage je Gesellschaft (`SENDERS` in `ibw_bot.py`), Stand 13.10.2026:
  - HOWOGE: gebaut (`howoge.py`). Formular fragt nur Vorname, Nachname, E-Mail; davor drei Hinweise zum Abhaken
    (WBS, Haushaltsnettoeinkommen mind. 3x Gesamtmiete, Bonitätsauskunft). Nach dem Absenden kommt eine Mail mit
    Bestätigungslink (`.../bewerbungsprozess/doi.html`), den `mail_check.py` öffnet; erst dann zählt die Anfrage.
    Scharf mit demselben Schalter wie WBM (`WBM_SEND=1`, seit 16.10.2026), sonst Trockenlauf. Optional begrenzt
    `MAX_WARM_SEND` die Gesamtmiete (= Netto / 3, weil die HOWOGE das Dreifache der Miete als Einkommen verlangt);
    leer = keine Grenze. Dieselbe Variable begrenzt auch die WBM-Anfragen; gemeldet und angezeigt wird weiter alles bis `MAX_WARMMIETE`. Gleiche Regeln wie WBM: ab 3 Sternen (seit 03.11.2026, vorher 4),
    Bezirk sicher passend, kein WBS, max. 3 pro Lauf, nie doppelt. Echtes Senden und die Bestätigungsmail sind
    noch nicht live geprüft (Trockenlauf gegen die echte Seite klappt).
    Erste echte Anfrage am 15.10.2026 (nach 12 Sekunden raus). Die Bestätigungsmail kam von
    `noreply@mailings.howoge.de`; der Link steht nur im Nur-Text-Teil und mit `http://`, im HTML nur ein
    Klickzähler (`r.sib.howoge.de`). Der Bot hatte ihn deshalb nicht erkannt (behoben 21.10.2026).
    Der Link gilt nur 24 Stunden; ältere offene Bestätigungen werden als `abgelaufen` markiert.
  - degewo: Formular hat ein Captcha (Friendly Captcha). Wird bewusst nicht umgangen, dort nur melden.
  - Gewobag, Stadt und Land: Formular von Wohnungshelden mit reCAPTCHA, ebenfalls nur melden.
  - Gesobau, Berlinovo: noch nicht angesehen.

## Handy-Ansicht (`docs/index.html`)
- Adresse: https://joshuaperlbach-dot.github.io/Wohnungs-such-Bot/ (öffentlich, aber `noindex`; enthält nur
  öffentliche Angebote und ob angefragt wurde, keine persönlichen Daten).
- Liste aller Treffer mit Sternen, Klick öffnet Bilder, Eckdaten, Sterne-Aufschlüsselung und Beschreibung.
  Seit 28.10.2026: alle Fotos als Wischleiste direkt in der Liste, Bezirk vor der Straße. Für inberlinwohnen-
  Treffer sammelt `ibw_bot.page_images` die Fotos von der Seite der Gesellschaft (grob: alle JPG/WebP außer
  Logos/Symbolen; an den echten Seiten nicht geprüft).
- Button: grün = Anfrage raus (vom Bot oder von Hand markiert), grau = nicht angefragt,
  rötlich = seit über 2 Stunden online und nicht angefragt.
- Von Hand markieren speichert nur im Browser des Geräts (`localStorage`); die Seite kann nichts ins Repo schreiben.
- Nicht angefragte Angebote fliegen nach 24 Stunden raus, angefragte nach 30 Tagen (`offers.py`).
- `offers.json` wird bei jedem Lauf neu geschrieben (Feld `updated`); die Seite warnt, wenn der Bot über 45 Minuten
  nicht gelaufen ist.

## Zweites degewo-Formular (`degewo_form.py`, seit 03.11.2026)
- Nach der Anfrage schickt degewo eine Mail mit Link zu einem zweiten Formular (vermietung.degewo.de,
  Wohnungshelden, kein Captcha): Telefon, Personen (1), Kinder (0), Haushaltsnettoeinkommen, "für mich selbst".
- `mail_check.py` legt den Link in `.degewo_forms.json` (nie im Repo), der Workflow startet dann `degewo_form.py`
  mit Playwright. Einkommen aus Secret `HAUSHALT_EINKOMMEN`. Klappt es nicht, kommt eine Push-Meldung mit Link.
- Aufbau einmalig mit `tools/formular_ansehen.py` (Workflow "Formular ansehen") ermittelt; Test gegen Nachbau.

## Ausfüll-Hilfe für Formulare mit Captcha (`docs/ausfuellen.user.js`)
- Userscript für Tampermonkey (Firefox auf Android). Läuft auf den Seiten von degewo, Gewobag, Stadt und Land,
  Wohnungshelden (eingebettete Formulare), Gesobau, Berlinovo, HOWOGE, WBM.
- Füllt leere Felder anhand ihrer Beschriftung aus (Anrede, Name, E-Mail, Telefon, Adresse, Personen) und hakt
  nur Datenschutz-Häkchen an. Schickt nie selbst ab; Captcha und Absenden macht der Nutzer.
- Persönliche Daten stehen nur im Tampermonkey-Speicher auf dem Handy, nicht im Repo. Langes Drücken auf den
  grünen Knopf ändert sie.
- Feldnamen der echten Formulare waren beim Bau nicht einsehbar (kein Netz), daher Erkennung per Text.
  Getestet nur gegen Testformulare. Captchas werden bewusst nicht automatisch gelöst.
- v1.1 (23.10.2026) nach erstem Einsatz bei Stadt und Land (Formular in eingebettetem Frame): versteckte Felder
  (Ausklapp-Listen) nie anfassen, Anrede nur in echte Auswahllisten, jedes Feld nur einmal, Adresszusatz und
  Kinderzahl als eigene Angaben, Freitext/Einkommen/Einzugsdatum werden nie ausgefüllt.

## Kriterien und Bewertung
- Filter: 1-2 Zimmer, max. 950 € Warmmiete, ohne WBS.
  Bezirke: Charlottenburg, Friedrichshain, Kreuzberg, Lichtenberg, Mitte, Neukölln, Pankow, Prenzlauer Berg, Tiergarten, Treptow, Wedding.
- Preis: bis 750 € volle Punkte, 850 € Wunschgrenze, 950 € Maximum (nur für ansonsten perfekte Wohnungen).
  Über 850 € höchstens 4 Sterne, außer Punkte >= 88.
- Aufzug nur ab 3. Stock wichtig (je höher, desto mehr), Garten ersetzt Aufzug.
- Traumwohnung: 60-70 m², zwei Zimmer (ein kleines, ein großes), Küche, Bad, Balkon, nahe Ringbahn, am liebsten Prenzlauer Berg.
- Arbeitsweg: Luftlinie zum Moritzplatz (keine echte Fahrzeit).
- Gewichte (Summe 100): Kosten 20, Kiez 16, Lage 10, Ringbahn 6, ÖPNV 3, Bezirk 3, Baujahr 9, Hochhaus 5,
  Größe 10, Zimmer 7, Außenbereich 6, Aufzug 5.
- Kiez-Wert (Nutzerwunsch 13.10.2026: "Lage zählt mehr als Bezirk, lebendige Ecke statt Wohnsiedlung,
  Hochhaussiedlung am schlimmsten"): Lokale und Läden im 500-m-Umkreis plus Park in der Nähe, aus `kiez.json`.
  Die Datei baut `build_kiez.py` einmalig aus der Berlin-Karte von OpenStreetMap (Geofabrik), der Bot braucht
  dafür kein Netz. Overpass war am 13.10.2026 durchgehend nicht erreichbar (504) und wird nicht mehr benutzt.
  Richtwerte: Kollwitzplatz ~430, Boxhagener Platz ~580, Wedding ~100, Gropiusstadt ~15.
- Hochhaus: Etagenzahl des Hauses (nur bei inberlinwohnen bekannt), ab 9 Etagen deutlicher Abzug.
- Nutzerwunsch (13.10.2026): Altbau in Prenzlauer Berg schlägt Plattenbau in Lichtenberg, 2 Zimmer besser als 1,
  je mehr Platz desto besser. Bauart wird über das Baujahr geschätzt (bis 1949 top, 1960-1990 schwach).
- Automatische Anfrage (WBM, HOWOGE) ab 3 Sternen (`MIN_STARS_SEND`, bis 03.11.2026: 4), gemeldet wird jeder Treffer.
- Sterne ab Punkten: 5 >= 85, 4 >= 70, 3 >= 55, 2 >= 40.
- Bewusst NICHT bewertet: Lärm (unwichtig, "laut sein können" lässt sich vorher nicht prüfen).
- Kaltmiete: Obergrenze 900 € kalt (`MAX_KALTMIETE`), aus dem Exposé gelesen; unbekannt = kein Ausschluss.
- Ringbahn: feste Liste der 27 Halte in `rating.py`, braucht kein Netz.

## Bekannte Schwächen / ungetestet
- Echtes Senden funktioniert: Am 13.10.2026 ging die erste Anfrage raus (Kleine Andreasstraße 11, Status "gesendet"),
  WBM hat per Mail geantwortet. Es war eine Absage mit dem Satz "Die Auswahl der möglichen Teilnehmer erfolgte auf
  Basis des zeitlichen Anfrageneingangs": WBM vergibt Besichtigungen also nach Reihenfolge, nicht per Los.
  Das Angebot war rund 20 Minuten nach dem Fund schon wieder offline. Geschwindigkeit entscheidet, der Bot muss
  im Minutentakt laufen (externer Anstoß, siehe Zeitplan unten).
- Adresse wird aus dem Kartentext geraten (Straße + Hausnummer, Fallback nur PLZ).
- Etage "DG" (Dachgeschoss) hat keine Zahl und zählt als unbekannt.
- Bezirk wird per Textanfang erkannt, unbekannte Labels werden nur gemeldet, nicht angefragt.
- Der Zeitplan (Cron) ist am 13.10.2026 in den ersten 3 Stunden kein einziges Mal von selbst gelaufen, nur manuelle
  Starts. Cron steht jetzt auf `3-59/10` (weg von der vollen Stunde). Falls das nicht reicht: externer Anstoß über
  `workflow_dispatch` (z.B. cron-job.org mit Token).
- GitHub kann Cron-Läufe verzögern; geplante Workflows werden nach 60 Tagen ohne Repo-Aktivität deaktiviert (die täglichen Commits von `stats.json` halten es aktiv).
- Seitenaufbau von wbm.de kann sich ändern: Bot bricht mit Fehler ab, wenn keine Angebote gefunden werden.

## Ideen / nächste Schritte
- Gewichte nach Feedback des Nutzers nachjustieren (welche Wohnungen gut/schlecht waren).
- Energieklasse und Heizkosten aus dem Exposé in die Kosten einrechnen.
- Automatische Anfrage für weitere Gesellschaften (gefunden werden sie schon über `ibw_bot.py`):
  Howoge und degewo zuerst (die meisten Angebote), dann Gewobag, Stadt und Land, Gesobau (über Immomio).
- Optional: Anfrage-Button in der Push-Meldung (ntfy-Aktion + GitHub-Token), statt vollautomatisch.
- Echte Fahrzeit zur Arbeit statt Luftlinie.

## Gewobag-Fotos (04.11.2026)
Ist ein Gewobag-Angebot weg, zeigt gewobag.de die Übersicht mit allgemeinen Bildern (Header, Waterkant-Tower).
Bei gewobag.de zählen jetzt nur Fotos aus dem Ordner mit der Objektnummer, sonst keine. PHOTOS_VERSION 4.

## Gewobag: geförderte Wohnungen, Fotos später (04.11.2026)
- Gewobag kennzeichnet geförderte Wohnungen (WBS 140–220) nur auf der eigenen Seite mit dem Banner
  "Geförderte Wohnung auch für mittlere Einkommen". page_says_wbs erkennt das jetzt (Einzahl; die
  Navigation sagt nur allgemein "Wohnberechtigungsschein"). Schon gelistete werden beim Nachprüfen entfernt
  (außer schon angefragt).
- Fotos fehlen manchmal beim ersten Abruf: bis zu 10 Läufe lang wird nachgesehen (photo_tries). PHOTOS_VERSION 5.
- Gewobag-Anfrageformular (Wohnungshelden) hat ein unsichtbares Google-reCAPTCHA: keine automatische Anfrage.

## HOWOGE-Einladungen verpasst (12.11.2026)
Die Einladung zur Besichtigung (Rotkamp 9, 10.11.) kam von noreply@easysquare.com (HOWOGE-Portal); der Absender
fehlte in SENDERS, also kein Push. Die Einladung verfällt nach 24 Stunden. Jetzt: easysquare.com wird gelesen,
Eingangsmails ("Zufallsverfahren", "Damit wir Ihre Anfrage bearbeiten") zählen als Eingang, Einladungen
kommen als dringende Push-Meldung (ntfy Priority urgent, nur dafür).

## Fotos sichern, Bildbetrachter, Karte (17.11.2026)
- Fotos angefragter Wohnungen (WBM und inberlinwohnen) werden nach dem Senden nach docs/img/<sha1(key)[:12]>/
  kopiert (offers.keep_photos, max. 15 Bilder, 4 MB, ein Versuch pro Angebot, 3 Angebote pro Lauf), die Liste
  zeigt dann die Kopien. Ordner von Angeboten, die aus der Liste fliegen, löscht offers.save. Der Workflow
  committet docs/img mit (git add -A docs/img).
- Handy-Ansicht: Foto antippen öffnet alle Bilder in voller Größe zum Wischen (dialog#viewer).
- Anzeige: Karte "Lage" (Leaflet 1.9.4 von cdnjs, OpenStreetMap-Kacheln) mit Wohnung und eigenen Orten plus
  Luftlinie. Eigene Orte (Zuhause usw.) stehen NUR im localStorage des Geräts, nie im öffentlichen Repo;
  einrichten über "Eigene Orte ändern" oder einmal einen Link mit #orte=Name: Adresse; Name: Adresse.
  Ohne eigene Orte zeigt die Karte "Arbeit neu" (Engelbecken). Koordinaten: inberlinwohnen liefert sie
  (offer.coord), sonst sucht die Seite die Adresse bei Nominatim (Ergebnis im localStorage gemerkt).

## Bewertung: "Zentrum" statt "Ringbahn" (17.11.2026)
Wunsch: Weit draußen (Buckow ~10 km, Neu-Hohenschönhausen) weniger Sterne; Kreuzberg zählt zur Stadt, auch wenn
kein Ringbahn-Halt nah ist. Neu: Kriterium "Zentrum" (10 Punkte) = innerhalb des S-Bahn-Rings voll, außerhalb
linear weniger bis 0 bei 4,5 km (ring_outside_km, Polygon aus den 27 Halten, 500 m Toleranz). Mehr als 3 km
außerhalb: höchstens 2 Sterne. Gewichte neu: Lage 8, Baujahr 8, Außenbereich 5 (Summe weiter 100).
Gilt für neue Angebote; schon gelistete behalten ihre Sterne.

## Mailtexte in der Handy-Ansicht (17.11.2026)
Jede Mail einer Gesellschaft wird beim passenden Angebot abgelegt (offers[key]["mails"]): Datum, Absender-Domain
und Art im Klartext, Betreff und Text NUR verschlüsselt (secret_box.py, AES-256-GCM, Schlüssel per PBKDF2-SHA256
aus dem GitHub-Secret MAIL_VIEW_KEY, Salz "wohnungsbot-mails-v1", 200 000 Runden). docs/index.html entschlüsselt
mit WebCrypto; den Schlüssel gibt Josh einmal auf dem Handy ein (oder Link #mailkey=...). HOWOGE-Bestätigungsmails
(DOI-Links) werden nie abgelegt. Beim ersten Lauf mit Schlüssel werden die Mails der letzten 14 Tage einmal
nachgetragen (store["mail_texts"] = 1). Ohne MAIL_VIEW_KEY wird nichts abgelegt.
Hintergrund: Die Gmail-Verbindung von Claude zeigt keine einzige WBM-Mail (filtert sie), der Bot liest per IMAP.

## WBM-Ablauf (Stand 17.11.2026, aus Joshs Mails)
Zweistufig: Die ersten Anfragen (nach Eingangszeit) bekommen die Mail "Selbstauskunft" (Profil innerhalb 24 h über
einmal gültigen Link auf immoblue.aareon.com), alle anderen eine Absage "Auswahl ... auf Basis des zeitlichen
Anfrageeingangs" (z.B. Kleine Andreasstr. 13.10., Wedekindstr. 6.11.). Unter den Selbstauskünften lost WBM die
Besichtigungen aus; wer nicht gezogen wird, bekommt keine Nachricht. Selbstauskunft kam bei Karl-Marx-Allee 23
(27.10., damals fälschlich als Absage gewertet und verpasst), Lichtenberger Str. 26 (WBS, irrelevant) und
Muskauer Str. 22 (17.11., von Josh ausgefüllt). Automatisches Ausfüllen: Formular noch unbekannt (Link nur einmal
gültig, der Bot darf ihn nicht zum Ansehen öffnen); Josh schickt beim nächsten Mal Screenshots. Fehlt noch das
Secret MIETE_VERFUEGBAR, HAUSHALT_EINKOMMEN ist da.

## Grundrisse (20.11.2026)
ibw_bot.floor_plans(html, base) findet den Grundriss: Gewobag <img alt="Grundriss"> (GIF im Objektordner), degewo
<figure> mit figcaption "MedienGrundriss...", WBM Kasten "openimmo-detail__layout" (Link aufs große Bild). HOWOGE
liefert im HTML keinen (vermutlich per JS nachgeladen). Gespeichert als offer["plans"], aus den Fotos herausgenommen,
nach einer Anfrage mitgesichert (docs/img/<ordner>/grundriss-NN.ext). PHOTOS_VERSION 6 holt sie für gelistete
inberlinwohnen-Angebote nach. Anzeige: Abschnitt "Grundriss" in der Anzeige, Hinweis "Grundriss" auf der Karte.

## Gesicherte Fotos überschrieben (20./21.11.2026)
Durch PHOTOS_VERSION 6 hat add_missing_photos bei angefragten Wohnungen die Links auf die gesicherten Kopien durch
Originallinks ersetzt, drop_unused_photos hat die Kopien dann gelöscht (23 Wohnungen, 193 Bilder). Wiederhergestellt
aus dem Git-Verlauf. Seitdem: add_missing_photos fasst gesicherte Fotos nie an, und offers.save ruft vor dem
Aufräumen relink_kept_photos auf (liegt ein Ordner für das Angebot vor, zeigt die Liste auf die Kopien).

## Statistik-Tab und Archiv (22.11.2026)
docs/history.json: dauerhaftes Archiv, ein knapper Eintrag je Angebot, das je in der Liste stand (offers.update_history
in offers.save, Felder HISTORY_FIELDS, nie gelöscht). Einmalig aus 1893 Ständen von docs/offers.json seit 13.10.2026
nachgebaut (319 Angebote). Der Workflow committet docs/history.json mit. Handy-Ansicht: Tab "Statistik" mit
Kennzahlen, Weg der Anfragen (Angefragt → Antwort → weiter → eingeladen → besichtigt), Gesellschaften, Bezirken,
Angeboten pro Woche und Sterneverteilung (eine Farbe --viz, Balken mit 4px runden Enden, Tooltip per title).
"du" = von Hand markiert (nur auf dem Gerät) oder Eingang per Mail (via="mail").

## Statistik "Nachtplan" (22.11.2026)
Neu gestaltet mit dem frontend-design-Skill nach Joshs Referenzen (dunkle Stadtkarte mit Lichtpunkten, Kachel-Dashboard,
Punkt-Raster, River Chart). Thema: Berlin bei Nacht. Natriumdampf-Bernstein (#ffb547) = Wohnungen, S-Bahn-Grün
(#00a65a) = Ring und "eine Runde weiter", Nachtblau #0d1422. Schrift Barlow / Barlow Semi Condensed (Google Fonts).
Teile: drei Einstiegssätze, Karte mit jeder Wohnung als Licht (Koordinaten aus docs/coords.json, gefüllt von
tools/geocode.py über "Formular ansehen"; die Datei fasst der Bot nicht an), River Chart Gesellschaft -> Ergebnis,
Punkt-Uhr Wochentag x Stunde, Gesellschaften-Raster, Preis/Größe, Wochen. Karte: OSM-Kacheln per CSS-Filter
eingedunkelt (kein API-Schlüssel nötig). history.json enthält jetzt auch address und coord.

## 22.11.2026 – Netzdiagramm + WorkTime-Design
- Jede Karte zeigt ein Netzdiagramm (6 Achsen aus o.parts: Preis=Kosten, Größe=Größe+Zimmer, Haus=Baujahr+Hochhaus+Aufzug+Außenbereich,
  Arbeit=Lage, Zentrum=Zentrum+Ringbahn+ÖPNV, Kiez=Kiez+Bezirk), groß mit Prozenten in der Anzeige. "Schnitt" gibt es in den Daten nicht.
- Ganze Seite im Look der WorkTime-App (immer dunkel, Geist/Geist Mono, erhabene Kacheln, eingelassene Schalter, Gold #c99a3b).
- Bugfix: globale Variable `history` (Statistik) hat window.history überdeckt -> Zurück-Taste/Anzeige kaputt. Heißt jetzt histData.

## 22.11.2026 – Statistik-Karte neu
- Eigene Grundkarte docs/basemap.json (tools/basemap.py über formular.yml, Overpass): Ring, S/U-Bahn, Hauptstraßen, Wasser,
  Parks (Rasterpunkte), Knotenbahnhöfe (Rang 1/2), Ortsteile. Beschriftungen überlappen nie (wichtigste zuerst).
  Ab Zoom 14 blendet der normale OSM-Plan (negativ) für Straßennamen ein.
- Wohnungspunkte in den Farben des Netzdiagramms. coords.json jetzt mit 318 Einträgen (geocode.py mit 12-min-Limit).

## Fahrt zur Arbeit + leiserer Stadtplan (22.11.2026)
- Kachel und Detail zeigen die Fahrt mit Bus und Bahn zu den eigenen Orten mit "Arbeit" im Namen (max. 2), z.B.
  "Arbeit neu 28 Min U8 › M29". Fahrplan von v6.vbb.transport.rest, direkt vom Handy, Abfahrt nächster Werktag 8 Uhr,
  Ergebnis im localStorage. Die alte Arbeitsadresse steht NICHT im Repo; Josh trägt sie über "Eigene Orte ändern" ein.
- Lage-Karte im Detail zeichnet die Strecke in Linienfarben (S grün, U blau, Tram gold, Bus lila), Fußwege gestrichelt.
- Statistik-Karte: Startansicht ohne Text, Bahnhofsnamen ab Zoom 12, Ortsteile ab 12,5, der Rest später.
- 23.11.2026: Arbeitsweg-Ziel für die Bewertung ("Lage") ist jetzt die Arbeit in Alt-Hohenschönhausen, absichtlich auf
  ~1 km gerundet (52.55, 13.50). Genaue Adresse nur in den eigenen Orten auf dem Handy. Gilt für neue Angebote.
- 25.11.2026: Nicht angefragte Angebote bleiben 7 Tage in der Liste (offers.KEEP_LISTED), vorher 24 Stunden.
  ibw_bot schaut ein Angebot weiter nur 24 h lang erneut an (KEEP_UNREQUESTED). 22 schon gelöschte Angebote der
  letzten Woche kommen aus docs/restore_offers.json (aus dem Git-Verlauf) zurück, offers.save fügt sie einmal ein.
- 26.11.2026: 3-Zimmer-Wohnungen kommen in die Liste (MAX_ROOMS 3), automatisch angefragt auch (MAX_ROOMS_SEND 3, gleiche Sternegrenze).
- 26.11.2026: Tab "Traum" (if money didn't matter). ibw_bot sammelt Angebote, die nur wegen Preis, Zimmerzahl
  oder Bezirk nicht passen (ohne WBS, ohne WBM), bewertet ohne "Kosten" (dream_points, ab 62, max. 40, 7 Tage)
  in offers.json "dream". Pro Lauf 3 davon auf der Seite der Gesellschaft ansehen (Fotos, WBS-Banner raus).
  Beim ersten Lauf einmal alle Seiten von inberlinwohnen. Der Tab zeigt dazu passende Angebote ab 62.
- 27.11.2026: WBM-Angebot 26.11. 19:37 (1 Zi, Friedrichshain) verpasst: in der Liste, aber die Seite zeigte schon
  "Angebot nicht mehr verfügbar" (kein Formular). Jetzt: im Lauf bis 6x alle 5 s nachsehen, danach bis zu 5 Läufe
  erneut versuchen (stats.form_retry), nur eine Push-Meldung.
- 2.12.2026: Arbeit Kreuzberg (Engelbecken) wieder im Rennen und wichtiger: "Lage" = Mittel aus Kreuzberg (Gewicht 2)
  und Alt-Hohenschönhausen (Gewicht 1), rating.WORKS. App: eigene Orte einmalig um "Arbeit Kreuzberg" ergänzt,
  "Arbeit" heißt "Arbeit Hohenschönhausen". Gilt für neue Angebote.
- 3.12.2026: Stadt und Land zeigt Fotos über /_next/image?url=<Cloudfront-Bild>: wird jetzt aufgelöst (real_image),
  Grundrisse am Dateinamen _GR01_. PHOTOS_VERSION 7 (alle Angebote einmal neu geprüft). Ausfüll-Skript 1.2:
  ng-select-Auswahllisten (Gewobag/Wohnungshelden): Anrede und "für sich selbst" werden angetippt.
- 3.12.2026: Fotos ohne Lageplan/Stadtkarte/Werbetafel (Beschriftung alt=..., NOT_PHOTO), Vorschaubild von
  inberlinwohnen nur noch, wenn die Gesellschaft weniger als 2 eigene Fotos hat (sonst doppelt). PHOTOS_VERSION 8.
- 5.12.2026: HOWOGE-Einladung (Joachimsthaler Str. 20, 1.12.) verpasst: die Mail enthält unten "Terminbestätigung:
  Link zu Termin buchen" und passte deshalb auf RECEIPT. Jetzt REAL_INVITE vor dem Eingang. Einmalig nachgetragen.
- 7.12.2026: Gewobag Grellstraße 51 (4 Sterne) nicht angefragt: "kein Anfrage-Knopf", später war er da. Jetzt
  lädt wohnungshelden.open_form bis zu 3x neu (je 8 s), und ibw_bot.retry_requests versucht es in den nächsten
  3 Läufen erneut (store.request_retry), Push nur bei Erfolg.
- 8.12.2026: Alle Gesellschaften fragen ab 3 Sternen an (SEND_MIN_STARS leer), vorher Browser-Formulare ab 4.
- 8.12.2026: Gewobag-Feld "Nr." blieb leer (Hausnummer nicht aus der Straße erkannt). split_street robuster, "hausnummer" im Secret erlaubt, klare Push-Meldung, tools/person_pruefen.py prüft ohne Werte.
- WBM_HAUSNUMMER (Secret) wird an die Straße gehängt, wenn dort keine Nummer steht (WBM_PERSON_JSON hat keine).
- 8.12.2026: Berlinovo-Seite umgebaut (20 Menübilder vor den Fotos): nur Bilder aus /images/wohnungen/ (PHOTO_FOLDER). PHOTOS_VERSION 9.
- 10.12.2026: degewo zeigte das Formular erst kurz nach inberlinwohnen (2 Angebote verpasst). degewo_anfrage lädt bis zu 3x neu, retry_requests auch für degewo (NOT_YET).
- 11.12.2026: Einladung Große-Leege-Str. 75, Besichtigung Di 15.12. 10 Uhr (eingetragen). Bug: confirm="offen" (HOWOGE-Link) wurde bei allen Gesellschaften gesetzt und lief ab -> Anfrage stand unter "Nicht bekommen". Jetzt nur HOWOGE, alte Einträge bereinigt. Anfragen-Tab: Besichtigungen/Einladungen oben.
- 15.12.2026: Gewobag-Terminerinnerung ("Termin ändern/absagen") als Absage gewertet. DECLINE "\bAbsage\b", Terminerinnerung zählt als Eingang, Gewobag-Terminzeit wird gelesen. Große-Leege zurückgesetzt.
- 17.12.2026: HOWOGE Margaretenstr. 20HH: Bot meldete "Fehler auf der Seite" (auch bei Josh von Hand), Anfrage kam aber an. Fehler-Kasten allein -> "unklar" statt "fehler". norm(): "20 HH" == "20HH". Eingetragen.
- 17.12.2026: Kachel Große-Leege-Str. 68 (Gewobag, nach Besichtigung angeboten) von Hand über docs/restore_offers.json, Fotos/Grundriss in docs/img/813a2ab72c69.
- 21.12.2026: Gewobag/Stadt und Land automatisch (Wohnungshelden, reCAPTCHA): 8.-18.12. kamen 12 von 14 "unklar"-Anfragen nicht an (keine Bestätigungsmail). Push bei "unklar" jetzt dringend: "BITTE SELBST ANFRAGEN".
- 21.12.2026: App markiert Gewobag/Stadt-und-Land/Berlinovo-Anfragen des Bots ohne Eingangsbestätigung als "Nicht angekommen – selbst anfragen" (botFailed).
- 21.12.2026: wohnungshelden.send_request schreibt bei "unklar" die Server-Antworten beim Absenden mit (Log + Push), um zu klären, ob Captcha-Sperre oder Formularfehler. Testkandidaten (Richardplatz, Werbellin, Erich-Weinert) waren schon offline.
- 22.12.2026: Ursache der "unklar"-Anfragen bei Stadt und Land gefunden: zwei mat-select-Felder (Anrede, "Wie aufmerksam geworden?") wurden nicht erkannt, Formular blieb ungültig, Klick schickte nichts. COLLECT/fill/INVALID können jetzt mat-select. Push "BITTE SELBST" wieder normal statt dringend.
- 22.12.2026: Stadt und Land verifiziert: mit mat-select-Feldern POST 200 create-application und "Vielen Dank" (Bergaustr. 55). Neue Sicherung: form.ng-invalid -> "fehler" mit dem fehlenden Feld statt stillem Klick.
- 31.12.2026: Stadt und Land direkt als zweite Quelle (ibw_bot.fetch_sul, Schnittstelle d2396ha8oiavw0.cloudfront.net/sul-main/immoSearch), nur was nicht schon über inberlinwohnen kommt (WoGeHe 1050/...). Bezirk über die Ortsteil-Liste, Marzahn-Hellersdorf bleibt ausgeschlossen. IDs "sul:<Objektnummer>" in seen_ibw.json.
- 2.1.2027: HOWOGE-Fotos ohne Panorama-Banner (Expose-WBS), Kartenhintergrund, Teaser und Provisions-Hinweis (alt). PHOTOS_VERSION 10.
