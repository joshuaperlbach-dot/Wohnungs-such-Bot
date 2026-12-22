"""Einmalig: Was passiert beim Absenden eines Wohnungshelden-Formulars (Gewobag, Stadt und Land)?
ARG = "<Angebot>[,senden]". Ohne "senden" nur ausfüllen. Protokoll ist öffentlich: nur Feldnamen,
Netzwerk-Adressen ohne Kennungen, Statuscodes und Fehlermeldungen des Servers, keine eigenen Werte."""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import browser  # noqa: E402
import wbm_bot  # noqa: E402
import wohnungshelden as wh  # noqa: E402

key, _, mode = (os.environ.get("ARG") or "").partition(",")
o = json.load(open("docs/offers.json"))["offers"][key.strip()]
listing = dict(o)
person, _ = wbm_bot.load_person()
secrets = [v for v in person.values() if v and len(v) > 2]


def clean(t):
    t = str(t)
    for v in secrets:
        t = t.replace(v, "<…>")
    t = re.sub(r"[\w.+-]+@[\w-]+\.[\w.]+", "<mail>", t)
    return re.sub(r"\d{4,}", "<n>", t)


log = []


def on_response(r):
    u = r.url
    if "wohnungshelden" in u or "recaptcha" in u or "google" in u or "gstatic" in u:
        path = re.sub(r"/\d{6,}", "/<id>", u.split("?")[0])
        body = ""
        if r.request.method in ("POST", "PUT") and "wohnungshelden" in u:
            try:
                body = clean(r.text()[:400])
            except Exception as e:
                body = type(e).__name__
        log.append(f"{r.request.method} {r.status} {path} {body}")


page = browser.new_page()
page.on("response", on_response)
frame = wh.open_form(page, listing)
if isinstance(frame, str):
    print("Formular nicht offen:", frame)
    sys.exit()
filled, unknown = wh.fill(frame, person, listing)
print("ausgefüllt:", filled, "| unbekannt:", unknown, "| ungültig:", frame.evaluate(wh.INVALID))
ALL_INVALID = """() => [...document.querySelectorAll('form .ng-invalid')].filter(e => e.tagName !== 'FORM').map(e => {
  const box = e.closest('formly-field, mat-form-field, nz-form-item') || e.parentElement;
  return e.tagName + ' name=' + (e.getAttribute('formcontrolname') || e.name || e.id || '') + ' type=' + (e.type || '')
    + ' sichtbar=' + !!(e.offsetWidth || e.offsetHeight) + ' | ' + (box ? box.innerText.replace(/\\s+/g, ' ').trim().slice(0, 120) : '');
}).slice(0, 20)"""
for line in frame.evaluate(ALL_INVALID):
    print("  ungültig:", clean(line))
if mode.strip() == "senden":
    log.clear()
    button = frame.locator("el-recaptcha-button button, app-recaptcha-button button, button[type=submit]").filter(
        has_text=re.compile(r"Anfrage versenden", re.I)).first
    print("Absende-Knopf:", button.count(), "aktiv:", button.is_enabled() if button.count() else None)
    alle = frame.evaluate("""() => [...document.querySelectorAll('button, input[type=submit]')].map(b =>
        (b.innerText || b.value || '').trim().slice(0, 40) + ' | ' + b.tagName + ' type=' + b.type + ' disabled=' + b.disabled
        + ' sichtbar=' + !!(b.offsetWidth || b.offsetHeight) + ' in=' + (b.parentElement ? b.parentElement.tagName : ''))""")
    print("Knöpfe im Formular:", alle)
    if button.count():
        print("Knopf-HTML:", clean(button.evaluate("b => b.outerHTML.slice(0, 400)")))
        print("Knopf-Eltern:", button.evaluate("b => { const a=[]; let e=b.parentElement; for (let i=0;e&&i<4;i++,e=e.parentElement) a.push(e.tagName+'.'+(e.className||'').toString().slice(0,40)); return a; }"))
    page.on("console", lambda m: print("Konsole:", m.type, clean(m.text[:200])))
    page.on("pageerror", lambda e: print("Seitenfehler:", clean(str(e)[:200])))
    button.click(timeout=10000)
    page.wait_for_timeout(15000)
    text = " ".join(f.inner_text("body") for f in (frame, page.main_frame) if not f.is_detached())
    print("Erfolg erkannt:", bool(wh.SUCCESS.search(text)), "| Ablehnung erkannt:", bool(wh.REJECTED.search(text)))
    msgs = frame.evaluate("() => [...document.querySelectorAll('mat-error, .ant-form-item-explain, .error, [role=alert], "
                          ".mat-mdc-snack-bar-label, .toast, .notification, .alert')].filter(e => e.offsetWidth || e.offsetHeight)"
                          ".map(e => e.innerText.trim()).filter(Boolean).slice(0, 10)")
    print("Meldungen im Formular:", [clean(m) for m in msgs])
    print("Captcha-Rätsel sichtbar:", any("bframe" in f.url for f in page.frames))
    print("Text im Formular danach (Anfang):", clean(re.sub(r"\s+", " ", frame.inner_text("body"))[:500]))
print("Netzwerk:")
for line in log[-40:]:
    print("  ", line)
