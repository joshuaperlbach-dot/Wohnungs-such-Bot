#!/usr/bin/env python3
"""Einmaliges Werkzeug: im HOWOGE-Portal anmelden und "Termin buchen" nur ansehen. Klickt NICHTS an.

Gibt aus: ob die Anmeldung klappt und wie viele Bestätigen-Knöpfe howoge_portal.py finden würde.
Alle Knopf-Beschriftungen, aber Ziffern geschwärzt (#) und gekürzt: sie könnten Adresse oder
Datum enthalten, und das Protokoll ist öffentlich. Braucht HOWOGE_PASSWORT und WBM_PERSON_JSON (oder HOWOGE_EMAIL).
"""
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import browser  # noqa: E402
import howoge_portal  # noqa: E402
import wbm_bot  # noqa: E402


def main():
    person, _ = wbm_bot.load_person()
    mail = os.environ.get("HOWOGE_EMAIL", "").strip() or person.get("email")
    password = os.environ.get("HOWOGE_PASSWORT", "")
    if not mail or not password:
        sys.exit("HOWOGE_PASSWORT oder E-Mail fehlt.")
    page = browser.new_page()
    why = howoge_portal.login(page, mail, password)
    print("Anmeldung:", why or "ok")
    if not why:
        howoge_portal.open_booking(page)
        found = howoge_portal.confirm_buttons(page)
        all_buttons = howoge_portal.buttons(page)
        print(f"Bestätigen-Knöpfe: {len(found)} {sorted({t for t, _ in found})}")
        print(f"Tabu-Knöpfe (absagen o.ä.): {sum(1 for t, _ in all_buttons if howoge_portal.NEVER.search(t))}")
        print(f"Knöpfe insgesamt: {len(all_buttons)}")
        for t, _ in all_buttons:
            mark = "OK  " if (t, _) in found else "TABU" if howoge_portal.NEVER.search(t) else "    "
            print(f"   {mark} {re.sub(r'[0-9]', '#', ' '.join(t.split()))[:40]}")
    page.close()
    browser.close()


if __name__ == "__main__":
    main()
