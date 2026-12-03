"""Einmalig: Fotos von Gewobag und Stadt und Land prüfen (Größe, Helligkeit) und bei Stadt und Land zeigen,
wo die Seite ihre Fotos versteckt. Gibt nur öffentliche Bildadressen aus, keine persönlichen Daten."""
import json

import fitz  # pymupdf: Bild dekodieren ohne Pillow
import requests
from playwright.sync_api import sync_playwright

UA = {"User-Agent": "Mozilla/5.0 (privates Projekt)"}
offers = json.load(open("docs/offers.json"))["offers"]


def stats(content):
    try:
        pix = fitz.Pixmap(content)
        if pix.n > 3:
            pix = fitz.Pixmap(fitz.csRGB, pix)
        s = pix.samples
        step = max(1, len(s) // 200000)
        sample = s[::step]
        return pix.width, pix.height, round(sum(sample) / len(sample))
    except Exception as e:
        return None, None, type(e).__name__


print("=== Gewobag (nicht angefragt, Bilder direkt von der Seite) ===")
for k, o in list(offers.items()):
    if o.get("company") != "gewobag" or o.get("requested"):
        continue
    print(k, o.get("url"))
    for u in (o.get("images") or [])[:14]:
        try:
            r = requests.get(u, headers=UA, timeout=20)
            w, h, mean = stats(r.content)
            print(f"  {r.status_code} {r.headers.get('content-type')} {len(r.content)//1024}KB {w}x{h} hell={mean}  {u.rsplit('/',1)[-1][:60]}")
        except Exception as e:
            print("  Fehler", type(e).__name__, u.rsplit("/", 1)[-1][:60])

print("=== Stadt und Land: Bilder auf der Seite ===")
DUMP = """() => {
  const out = [];
  document.querySelectorAll('img, source, [style*=background], a[href]').forEach(el => {
    const s = [el.currentSrc, el.src, el.getAttribute('data-src'), el.getAttribute('srcset'), el.getAttribute('data-srcset'),
               el.href, (el.getAttribute('style') || '').match(/url\\(([^)]+)\\)/)?.[1]].filter(Boolean).join(' ');
    if (/\\.(jpe?g|webp|png|gif|avif)|image|bild|media/i.test(s)) out.push(el.tagName + ' ' + (el.className || '').toString().slice(0, 40) + ' :: ' + s.slice(0, 220));
  });
  return out.slice(0, 60);
}"""
sul = [o for o in offers.values() if o.get("company") == "stadtundland"][:2]
with sync_playwright() as p:
    b = p.chromium.launch()
    page = b.new_page(locale="de-DE")
    for o in sul:
        print("Seite:", o["url"])
        resp = page.goto(o["url"], wait_until="networkidle", timeout=60000)
        page.wait_for_timeout(3000)
        print(" status", resp.status if resp else None, "title", page.title())
        for line in page.evaluate(DUMP):
            print("  ", line)
        raw = requests.get(o["url"], headers=UA, timeout=20)
        print(" ohne Browser:", raw.status_code, len(raw.text), "Zeichen,", raw.text.count("<img"), "img-Tags")
    b.close()
