"""Prüft die Angaben für Anfragen, OHNE Werte auszugeben: nur welche Schlüssel da sind und ob die
Straße eine Hausnummer enthält (das Protokoll ist öffentlich)."""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import wbm_bot
import wohnungshelden

blob = os.environ.get("WBM_PERSON_JSON") or "{}"
print("Schlüssel im Secret:", sorted(json.loads(blob)))
person, missing = wbm_bot.load_person()
street, number = wohnungshelden.split_street(person.get("strasse", ""))
print("Straße angegeben:", bool(street), "| Hausnummer erkannt:", bool(number or person.get("hausnummer")))
print("Fehlende Pflichtangaben:", missing)
