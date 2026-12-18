"""Erzeugt Prüfdaten für die Kotlin-Tests aus der Windows-Version (Python):
- tokens.json: Text -> Token-IDs (Tokenizer der Windows-Version)
- queries.json: Suchtext -> Suchvektor (core.Embedder.query, inkl. Großschreibung + "ein Foto von")
- bilder/*.jpg|png + bilder.json: synthetische Testbilder -> Bildvektor (core.load_for_embedding + CLIP)
- blank.bin: Vektoren einfarbiger Flächen (für das Ausblenden leerer Grafiken; auch App-Asset)
Aufruf: python make_fixtures.py <zielordner> [<asset-ordner für blank.bin>]"""
import os, sys, json, struct
import numpy as np
from PIL import Image, ImageDraw, ImageFilter
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "bildsucher"))
import core

out = sys.argv[1]
os.makedirs(os.path.join(out, "bilder"), exist_ok=True)
emb = core.Embedder()
emb._load()

texte = ["Katze", "katze", "ein Foto von Katze", "rote Katze am Strand", "Sonnenuntergang über dem Meer!",
         "Hochzeitstorte mit Erdbeeren", "café über Ölmühle 2019", "Straße in München", "l'été à Paris",
         "Hund, Katze & Maus", "東京の夜景", "Supercalifragilisticexpialidocious", "  viele   Leerzeichen\tTab ",
         "e-mail@adresse.de", "😀 Smiley", "Fußball-Weltmeisterschaft 2014", "ÄÖÜ äöü ß", "ＡＢＣ voll breit"]
tok = emb._txt.tokenizer
json.dump([{"text": t, "ids": tok(t)["input_ids"]} for t in texte],
          open(os.path.join(out, "tokens.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=0)

queries = ["katze", "rote katze", "skifahrer im schnee", "motorrad am strand", "Sonnenuntergang", "küche"]
json.dump([{"q": q, "v": [round(float(x), 7) for x in emb.query(q)]} for q in queries],
          open(os.path.join(out, "queries.json"), "w", encoding="utf-8"), ensure_ascii=False)

# synthetische Testbilder (verschiedene Größen/Formate; frei erzeugt, keine Fremdbilder)
rng = np.random.default_rng(7)
def bild(w, h, seed):
    r = np.random.default_rng(seed)
    a = np.zeros((h, w, 3), dtype=np.float32)
    yy, xx = np.mgrid[0:h, 0:w]
    for c in range(3):
        a[..., c] = 128 + 100 * np.sin(xx / (w / (2 + c)) + yy / (h / (3 - c / 2)) + seed)
    im = Image.fromarray(a.clip(0, 255).astype("uint8"))
    d = ImageDraw.Draw(im)
    for _ in range(12):
        x0, y0 = int(r.integers(0, w)), int(r.integers(0, h))
        x1, y1 = x0 + int(r.integers(w // 20, w // 3)), y0 + int(r.integers(h // 20, h // 3))
        col = tuple(int(v) for v in r.integers(0, 256, 3))
        (d.ellipse if r.random() < .5 else d.rectangle)([x0, y0, x1, y1], fill=col)
    noise = r.integers(-12, 13, (h, w, 3))
    return Image.fromarray((np.asarray(im).astype(int) + noise).clip(0, 255).astype("uint8")).filter(ImageFilter.SMOOTH)
specs = [("quer_gross.jpg", 4000, 3000), ("hoch.jpg", 1080, 1920), ("klein.png", 180, 140),
         ("quadrat.png", 512, 512), ("panorama.jpg", 2400, 600), ("mittel.jpg", 801, 533)]
res = []
for n, (name, w, h) in enumerate(specs):
    p = os.path.join(out, "bilder", name)
    im = bild(w, h, n)
    im.save(p, quality=92) if name.endswith(".jpg") else im.save(p)
    v = emb.images([core.load_for_embedding(p)])[0]
    res.append({"datei": name, "v": [round(float(x), 7) for x in v]})
json.dump(res, open(os.path.join(out, "bilder.json"), "w"))

cols = [(0, 0, 0), (40, 40, 45), (128, 128, 128), (200, 200, 200), (255, 255, 255)]   # wie core._junk_mask
B = emb.images([Image.new("RGB", (224, 224), c) for c in cols]).astype("<f4")
for d in [out] + sys.argv[2:]:
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "blank.bin"), "wb") as f:
        f.write(struct.pack("<ii", *B.shape)); f.write(B.tobytes())
print("Prüfdaten erzeugt:", out)

# index.db genau wie die Windows-Version sie schreibt (Pfade "E:\Fotos\…"), für den Android-Test
import sqlite3, tempfile
dbp = os.path.join(out, "pc_index.db")
if os.path.exists(dbp): os.remove(dbp)
idx = core.Index(emb, dbp)
rows = []
for r in res:
    p = os.path.join(out, "bilder", r["datei"])
    rows.append(("E:\\Fotos\\" + r["datei"], os.path.getsize(p), 1700000000.0, np.array(r["v"], dtype="float32").tobytes()))
rows.append(("E:\\Programme\\Luminar.app\\Contents\\btn.png", 100, 1700000000.0, B[1].tobytes()))   # Programm-Grafik
rows.append(("E:\\Fotos\\leer.png", 100, 1700000000.0, B[2].tobytes()))                           # leere Fläche
rows.append(("E:\\Fotos\\kaputt.jpg", 3, 1700000000.0, b""))                                       # defekt
rows.append(("C:\\Users\\x\\anderes.jpg", 100, 1700000000.0, np.array(res[0]["v"], dtype="float32").tobytes()))
with idx.lock:
    idx.db.executemany("INSERT INTO img VALUES(?,?,?,?)", rows)
    idx.db.execute("INSERT INTO meta2 VALUES(?,?,?,?)", ("E:\\Fotos\\mittel.jpg", 1, 1700000000.0,
                   json.dumps({"date": "2019-08-17 20:51:07", "src": "EXIF", "cam": "Google Pixel 3", "w": 801, "h": 533}).encode()))
    idx.db.commit()
idx.set_setting("home_drive", "E:")
idx.set_setting("ui:bs_roots", ["E:\\Fotos"])
idx.db.close()
print("PC-Index:", dbp)
