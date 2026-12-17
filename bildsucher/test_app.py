"""Tests ohne CLIP-Download: Fake-Embedder, echte Dateien. Start: python test_app.py"""
import os, sys, json, tempfile, threading, urllib.request, shutil
import numpy as np
from PIL import Image
import core, app
core.JUNK_FILTER = False   # Testbilder sind einfarbige Flächen

class Fake:  # "rot" -> Vektor 0, sonst Vektor 1
    def _load(self): pass
    def images(self, ims): return np.array([[1,0] if im.getpixel((0,0))[0]>200 else [0,1] for im in ims], dtype="float32")
    def text(self, q): return np.array([1,0] if "rot" in q else [0,1], dtype="float32")

tmp = tempfile.mkdtemp(); d = os.path.join(tmp, "drive"); os.makedirs(d + "/sub"); os.makedirs(d + "/$RECYCLE.BIN")
Image.new("RGB", (50, 50), (255, 0, 0)).save(d + "/rot.jpg")
Image.new("RGB", (50, 50), (0, 0, 255)).save(d + "/sub/blau.PNG")
open(d + "/sub/film.MKV", "wb").write(b"x" * 10); open(d + "/clip.mp4", "wb").write(b"y")
open(d + "/$RECYCLE.BIN/x.mp4", "wb").write(b"z"); open(d + "/kaputt.jpg", "wb").write(b"nix")

idx = core.Index(Fake(), os.path.join(tmp, "i.db")); ev = threading.Event()
idx.update(d, lambda **k: None, ev)
r = idx.search(d, "rote Katze", min_score=0.5)
assert [os.path.basename(x["path"]) for x in r] == ["rot.jpg"], r
assert idx.count(d) == 3  # kaputtes Bild wird gemerkt
idx.update(d, lambda **k: None, ev)  # inkrementell: nichts Neues
v = core.find_videos(d, "", ev); assert [os.path.basename(x["path"]) for x in v] == ["clip.mp4", "film.MKV"], v
assert len(core.find_videos(d, "film", ev)) == 1
dest = os.path.join(tmp, "out")
core.copy_files([d + "/rot.jpg", d + "/sub/film.MKV"], dest, lambda **k: None, ev)
core.copy_files([d + "/rot.jpg"], dest, lambda **k: None, ev)
assert sorted(os.listdir(dest)) == ["film.MKV", "rot (2).jpg", "rot.jpg"], os.listdir(dest)

# HTTP-Schicht
app.INDEX = idx; app.ROOTS.add(d)
from http.server import ThreadingHTTPServer
srv = ThreadingHTTPServer(("127.0.0.1", 0), app.H); threading.Thread(target=srv.serve_forever, daemon=True).start()
b = f"http://127.0.0.1:{srv.server_port}"
def call(path, data=None):
    req = urllib.request.Request(b + path + "?t=" + app.TOKEN + "&path=" + urllib.parse.quote(d + "/rot.jpg"),
                                 data=json.dumps(data).encode() if data is not None else None)
    return urllib.request.urlopen(req).read()
import urllib.parse
assert call("/thumb")[:2] == b"\xff\xd8"
assert b"Bildsucher" in urllib.request.urlopen(b + "/").read()
try: urllib.request.urlopen(b + "/thumb?path=x"); assert 0
except urllib.error.HTTPError as e: assert e.code == 403
import base64, io
buf = io.BytesIO(); Image.new("RGB", (40, 40), (250, 10, 10)).save(buf, "PNG")
r = json.loads(call("/api/ref_search", {"root": d, "mode": "objekt", "image": "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode(),
                                        "rect": [0, 0, 0.5, 0.5], "min_score": 0.5}))
assert [os.path.basename(x["path"]) for x in r["results"]] == ["rot.jpg"], r
r = json.loads(call("/api/ref_search", {"root": d, "mode": "objekt", "path": d + "/sub/blau.PNG", "min_score": 0.5}))
assert [os.path.basename(x["path"]) for x in r["results"]] == ["blau.PNG"], r
app.ROOTS.clear()
try: call("/thumb"); assert 0
except urllib.error.HTTPError as e: assert e.code == 403   # außerhalb gewählter Ordner
print("ALLE TESTS OK"); srv.shutdown(); idx.db.close(); shutil.rmtree(tmp, ignore_errors=True)

# ---------- Metadaten ----------
import meta, struct, datetime
tmp2 = tempfile.mkdtemp()
im = Image.new("RGB", (30, 20), (1, 2, 3)); ex = im.getexif()
ex[271] = "Canon"; ex[272] = "Canon EOS 80D"; ex[0x9C9B] = "Urlaub Ostsee".encode("utf-16-le") + b"\0\0"
ex.get_ifd(0x8769)[36867] = "2019:06:12 14:30:05"
im.save(tmp2 + "/a.jpg", exif=ex)
m = meta.read_image_meta(tmp2 + "/a.jpg")
assert m["date"] == "2019-06-12 14:30:05" and m["src"] == "EXIF" and m["cam"] == "Canon EOS 80D" and m["title"] == "Urlaub Ostsee", m
Image.new("RGB", (5, 5)).save(tmp2 + "/IMG_20180101_080910.png")
m = meta.read_image_meta(tmp2 + "/IMG_20180101_080910.png"); assert (m["date"], m["src"]) == ("2018-01-01 08:09:10", "Dateiname"), m
assert meta.date_from_name("VID-20200315-WA0001.mp4") == "2020-03-15 00:00:00"
assert meta.date_from_name("12345678.jpg") is None and meta.date_from_name("DSC_0042.JPG") is None
m = meta.read_image_meta(tmp2 + "/a.jpg".replace("a.jpg", "fehlt.jpg")); assert m["src"] == "Änderungsdatum"
# minimales MP4: ftyp + moov/mvhd (Erstellt 2021-07-04 10:00:00 UTC, 90 s)
ct = int((datetime.datetime(2021, 7, 4, 10, 0, tzinfo=datetime.timezone.utc) - datetime.datetime(1904, 1, 1, tzinfo=datetime.timezone.utc)).total_seconds())
mvhd = struct.pack(">I4sB3sIIII", 8 + 4 + 16 + 80, b"mvhd", 0, b"\0\0\0", ct, ct, 1000, 90000) + b"\0" * 80
moov = struct.pack(">I4s", 8 + len(mvhd), b"moov") + mvhd
open(tmp2 + "/v.mp4", "wb").write(struct.pack(">I4s", 16, b"ftyp") + b"isom\0\0\0\0" + struct.pack(">I4s", 12, b"mdat") + b"xxxx" + moov)
m = meta.read_video_meta(tmp2 + "/v.mp4")
exp = datetime.datetime(2021, 7, 4, 10, 0, tzinfo=datetime.timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M:%S")
assert (m["date"], m["src"], m["dur"]) == (exp, "Video", 90.0), m
idx2 = core.Index(Fake(), os.path.join(tmp2, "i.db")); idx2.update_meta(tmp2, lambda **k: None, threading.Event())
L = {os.path.basename(x["path"]): x for x in idx2.list_images(tmp2)}
assert L["a.jpg"]["cam"] == "Canon EOS 80D" and L["a.jpg"]["size"] > 0, L
v = core.find_videos(tmp2, "", threading.Event()); assert v[0]["dur"] == 90.0
idx2.db.close(); shutil.rmtree(tmp2, ignore_errors=True)
print("METADATEN-TESTS OK")

# ---------- Mehrere Ordner ----------
tmp3 = tempfile.mkdtemp()
for sub, col in (("A", (255, 0, 0)), ("B", (0, 0, 255)), ("C", (255, 0, 0))):
    os.makedirs(f"{tmp3}/{sub}/x"); Image.new("RGB", (20, 20), col).save(f"{tmp3}/{sub}/x/{sub}.jpg")
    open(f"{tmp3}/{sub}/{sub}.mp4", "wb").write(b"0")
idx3 = core.Index(Fake(), os.path.join(tmp3, "i.db")); ev = threading.Event()
sel3 = [tmp3 + "/A", tmp3 + "/B", tmp3 + "/A/x"]          # A/x liegt in A -> zählt nur einmal
assert sorted(core._roots(sel3)) == [os.path.join(os.path.abspath(tmp3), s, "") for s in ("A", "B")], core._roots(sel3)
idx3.update(sel3, lambda **k: None, ev)
assert idx3.count(sel3) == 2 and idx3.count(tmp3 + "/C") == 0
assert [os.path.basename(r["path"]) for r in idx3.search(sel3, "rot", min_score=0.5)] == ["A.jpg"]
assert sorted(os.path.basename(v["path"]) for v in core.find_videos(sel3, "", ev)) == ["A.mp4", "B.mp4"]
assert len(idx3.list_images(sel3)) == 2 and len(idx3.list_images([tmp3 + "/B"])) == 1
idx3.db.close(); shutil.rmtree(tmp3, ignore_errors=True)
print("MEHRORDNER-TESTS OK")


# ================= Erweiterungen: GPS, Duplikate, Kopieren, Papierkorb, Personen, Video, Statik =================
import time, subprocess, hashlib, urllib.error
ev = threading.Event()
NOP = lambda **k: None
tmp4 = tempfile.mkdtemp(); P = lambda *a: os.path.join(tmp4, *a)
for sub in ("lib", "lib/sub", "out", "aussen"):
    os.makedirs(P(*sub.split("/")))

# --- GPS ---
def gps_image(path, lat_ref, lat, lon_ref, lon, date="2019:06:12 14:30:05", color=(1, 2, 3)):
    im = Image.new("RGB", (30, 20), color); ex = im.getexif()
    ex.get_ifd(0x8769)[36867] = date
    if lat_ref:
        g = ex.get_ifd(0x8825); g[1], g[2], g[3], g[4] = lat_ref, lat, lon_ref, lon
    im.save(path, exif=ex)
os.makedirs(P("gps"))
gps_image(P("gps", "n.jpg"), "N", (52.0, 30.0, 0.0), "E", (13.0, 24.0, 36.0))
gps_image(P("gps", "s.jpg"), "S", (33.0, 52.0, 0.0), "W", (151.0, 12.0, 0.0))
gps_image(P("gps", "none.jpg"), None, None, None, None)
m = meta.read_image_meta(P("gps", "n.jpg")); assert (m["lat"], m["lon"]) == (52.5, 13.41), m
m = meta.read_image_meta(P("gps", "s.jpg")); assert m["lat"] < -33.86 and m["lon"] < -151.19, m
m = meta.read_image_meta(P("gps", "none.jpg")); assert m["lat"] is None and m["lon"] is None, m
print("GPS-TESTS OK")

# --- Fake-Embedder mit Winkel: Rotwert bestimmt die Richtung des Vektors ---
class Fake2:
    def _load(self): pass
    def images(self, ims):
        a = [np.radians(im.getpixel((0, 0))[0] / 255 * 90) for im in ims]
        return np.array([[np.cos(x), np.sin(x)] for x in a], dtype="float32")
    def text(self, q): return np.array([1, 0], dtype="float32")

def img(path, red, size=(40, 40), date=None):
    im = Image.new("RGB", size, (red, 0, 0)); ex = im.getexif()
    if date:
        ex.get_ifd(0x8769)[36867] = date
    im.save(path, exif=ex)
img(P("lib", "a.jpg"), 100, date="2019:06:12 14:30:05")
shutil.copy(P("lib", "a.jpg"), P("lib", "sub", "a_kopie_mit_langem_namen.jpg"))   # exaktes Duplikat
img(P("lib", "b.jpg"), 101, size=(60, 60), date="2018:01:01 10:00:00")            # ähnlich zu a, mehr Pixel
img(P("lib", "c.jpg"), 250, date="2020:03:04 05:06:07")                           # anders
big = os.urandom(70000)
with open(P("lib", "v1.mkv"), "wb") as f: f.write(big + b"AAA")
with open(P("lib", "sub", "v2.mkv"), "wb") as f: f.write(big + b"AAA")             # Video-Duplikat (> 64 KB)
with open(P("lib", "v3.mkv"), "wb") as f: f.write(big + b"BBB")                    # gleiche Größe, gleicher Anfang, anderes Ende
LIB = P("lib")
idx4 = core.Index(Fake2(), P("i4.db"))
idx4.update(LIB, NOP, ev)

# --- exakte Duplikate (Kern) ---
g = core.exact_duplicates(LIB, NOP, ev)
norm = sorted(sorted(os.path.relpath(p, LIB) for p in grp) for grp in g)
assert norm == sorted([sorted(["a.jpg", os.path.join("sub", "a_kopie_mit_langem_namen.jpg")]),
                       sorted([os.path.join("sub", "v2.mkv"), "v1.mkv"])]), norm
# --- ähnliche Gruppen (Kern, synthetisch) ---
rng = np.random.default_rng(1)
X = rng.normal(size=(600, 64)).astype("float32"); X /= np.linalg.norm(X, axis=1, keepdims=True)
X[300] = X[5]; X[599] = X[5] + 0.01 * rng.normal(size=64).astype("float32"); X[599] /= np.linalg.norm(X[599])
lab = core.similar_groups(X, 0.95, NOP, None, B=64)
assert lab[300] == lab[5] == lab[599] and len(set(lab.tolist())) == 598, len(set(lab.tolist()))

# --- HTTP-Schicht ---
app.INDEX = idx4; app.ROOTS.clear(); app.ROOTS.add(LIB)
srv = ThreadingHTTPServer(("127.0.0.1", 0), app.H); threading.Thread(target=srv.serve_forever, daemon=True).start()
B4 = f"http://127.0.0.1:{srv.server_port}"
def req(path, data=None, q="", token=True):
    r = urllib.request.Request(B4 + path + "?" + ("t=" + app.TOKEN if token else "x=1") + q,
                               data=json.dumps(data).encode() if data is not None else None)
    try:
        with urllib.request.urlopen(r) as resp:
            return resp.status, resp.read(), resp.headers.get("Content-Type")
    except urllib.error.HTTPError as e:
        b_ = e.read(); e.close(); return e.code, b_, None
def post(path, data):
    c, b, _ = req(path, data); return c, json.loads(b or b"{}")
def job(name, timeout=60):
    t = time.time()
    while time.time() - t < timeout:
        st = json.loads(req("/api/status", q="&job=" + name)[1])
        if st and not st.get("running"):
            assert not st.get("error"), st
            return json.loads(req("/api/result", q="&job=" + name)[1])
        time.sleep(0.05)
    raise AssertionError("Job " + name + " hängt")

c, r = post("/api/duplicates", {"root": LIB, "mode": "exact"}); assert c == 200 and r["started"]
res = job("dupes")["groups"]
assert len(res) == 2 and all(sum(i["keep"] for i in grp) == 1 for grp in res), res
bypic = {os.path.basename(grp[0]["path"]): grp for grp in res}
jp = [grp for grp in res if grp[0]["path"].endswith(".jpg")][0]
assert [os.path.basename(i["path"]) for i in jp if i["keep"]] == ["a.jpg"]          # kürzester Pfad
assert jp[0]["w"] == 40 and "date" in jp[0] and "lat" in jp[0] and jp[0]["size"] > 0, jp[0]
vd = [grp for grp in res if grp[0]["path"].endswith(".mkv")][0]
assert len(vd) == 2 and vd[0]["w"] == 0 and vd[0]["h"] == 0 and "dur" in vd[0], vd
c, r = post("/api/duplicates", {"root": LIB, "mode": "similar", "threshold": 0.999}); assert c == 200
res = job("dupes")["groups"]; assert res == [] or all(len(g) >= 2 for g in res)
c, r = post("/api/duplicates", {"root": LIB, "mode": "similar", "threshold": 0.97}); assert r["started"]
res = job("dupes")["groups"]
names = sorted(sorted(os.path.basename(i["path"]) for i in grp) for grp in res)
assert names == [["a.jpg", "a_kopie_mit_langem_namen.jpg", "b.jpg"]], names
keep = [os.path.basename(i["path"]) for i in res[0] if i["keep"]]
assert keep == ["b.jpg"], keep                                                       # meiste Pixel
c, r = post("/api/duplicates", {"root": LIB, "mode": "gibtsnicht"}); assert c == 400
empty = P("leer"); os.makedirs(empty)
c, r = post("/api/duplicates", {"root": empty, "mode": "similar"}); assert c == 400 and "analysieren" in r["error"], r
print("DUPLIKAT-TESTS OK")

# --- Kopieren mit Ordnung ---
dates = {"x1": "2019-06-12 14:30:05", "x2": "2019-06-12 14:30:05", "x3": "2020-12-01 00:00:00", "x4": ""}
srcdir = P("src"); os.makedirs(srcdir)
for k in dates:
    with open(os.path.join(srcdir, k + ".JPG"), "wb") as f: f.write(k.encode())
files = [os.path.join(srcdir, k + ".JPG") for k in dates]
dof = lambda p: dates[os.path.splitext(os.path.basename(p))[0]]
def tree(d): return sorted(os.path.relpath(os.path.join(dp, f), d).replace(os.sep, "/") for dp, _, fs in os.walk(d) for f in fs)
for layout, exp in {
    "flat": ["x1.JPG", "x2.JPG", "x3.JPG", "x4.JPG"],
    "year": ["2019/x1.JPG", "2019/x2.JPG", "2020/x3.JPG", "Ohne Datum/x4.JPG"],
    "year_month": ["2019/2019-06 Juni/x1.JPG", "2019/2019-06 Juni/x2.JPG", "2020/2020-12 Dezember/x3.JPG", "Ohne Datum/x4.JPG"],
    "year_month_day": ["2019/2019-06 Juni/2019-06-12/x1.JPG", "2019/2019-06 Juni/2019-06-12/x2.JPG",
                       "2020/2020-12 Dezember/2020-12-01/x3.JPG", "Ohne Datum/x4.JPG"]}.items():
    d_ = P("o_" + layout); n, errs = core.copy_files(files, d_, NOP, ev, layout=layout, date_of=dof)
    assert n == 4 and not errs and tree(d_) == sorted(exp), (layout, tree(d_), errs)
d_ = P("o_rename"); core.copy_files(files, d_, NOP, ev, layout="year", rename=True, date_of=dof)
assert tree(d_) == sorted(["2019/2019-06-12_143005.jpg", "2019/2019-06-12_143005_2.jpg", "2020/2020-12-01_000000.jpg", "Ohne Datum/x4.JPG"]), tree(d_)
core.copy_files(files[:1], d_, NOP, ev, layout="year", rename=True, date_of=dof)
assert "2019/2019-06-12_143005_3.jpg" in tree(d_)
core.copy_files(files[:1], P("o_flat"), NOP, ev, date_of=dof); assert "x1 (2).JPG" in tree(P("o_flat"))
# verschieben (Kern) + HTTP: Index-Einträge verschwinden
moved = []; n, _ = core.copy_files(files[:2], P("o_move"), NOP, ev, move=True, date_of=dof, moved=moved)
assert n == 2 and moved == files[:2] and not os.path.exists(files[0]) and tree(P("o_move")) == ["x1.JPG", "x2.JPG"]
mv_src = P("lib", "c.jpg"); assert idx4.count(LIB) == 4
c, r = post("/api/copy", {"paths": [mv_src, P("aussen", "nope.jpg")], "dest": P("out"), "layout": "year_month", "rename": True, "move": True})
assert c == 200 and r["count"] == 1, r        # Pfad außerhalb von ROOTS wird ignoriert
res = job("copy"); assert res["copied"] == 1 and res["errors"] == [] and tree(P("out")) == ["2020/2020-03 März/2020-03-04_050607.jpg"], (res, tree(P("out")))
assert not os.path.exists(mv_src) and idx4.count(LIB) == 3 and idx4.meta_map(LIB).get(mv_src) is None
c, r = post("/api/copy", {"paths": [], "dest": P("out"), "layout": "quatsch"}); assert c == 400
c, r = post("/api/copy", {"paths": [], "dest": LIB}); assert c == 400
print("KOPIER-TESTS OK")

# --- Papierkorb (Funktion ersetzt, damit nichts im echten Papierkorb landet) ---
fake_trash = P("trash"); os.makedirs(fake_trash)
app.trash_file = lambda p: shutil.move(p, os.path.join(fake_trash, os.path.basename(p)))
outside = P("aussen", "x.jpg"); Image.new("RGB", (4, 4)).save(outside)
victim = P("lib", "b.jpg")
c, r = post("/api/trash", {"paths": [victim, outside, P("lib", "gibtsnicht.jpg")]})
assert c == 200 and r["trashed"] == 1 and len(r["errors"]) == 2, r
assert os.listdir(fake_trash) == ["b.jpg"] and os.path.exists(outside) and not os.path.exists(victim)
assert idx4.count(LIB) == 2 and victim not in idx4.meta_map(LIB)
print("PAPIERKORB-TESTS OK")

# --- Öffnen / Anzeigen, Pfadschutz ---
calls = []
app.open_path = lambda p: calls.append(("open", p)); app.reveal_path = lambda p: calls.append(("reveal", p))
a_jpg = P("lib", "a.jpg")
assert post("/api/open", {"path": a_jpg})[0] == 200 and post("/api/reveal", {"path": a_jpg})[0] == 200
assert calls == [("open", a_jpg), ("reveal", a_jpg)], calls
assert post("/api/open", {"path": outside})[0] == 403 and post("/api/reveal", {"path": outside})[0] == 403
assert post("/api/open", {"path": P("lib", "weg.jpg")})[0] == 400
assert post("/api/trash", {"paths": [outside]})[1]["trashed"] == 0 and os.path.exists(outside)
assert req("/facethumb", q="&path=" + urllib.parse.quote(outside))[0] == 403
assert req("/vthumb", q="&path=" + urllib.parse.quote(outside))[0] == 403
assert req("/api/open", {"path": a_jpg}, token=False)[0] == 403
print("PFADSCHUTZ-TESTS OK")

# --- statische Dateien ---
here_old = app.HERE; app.HERE = P("prog"); os.makedirs(P("prog", "static", "js"))
for n_, body in (("js/x.js", b"var a=1;"), ("s.css", b"a{}"), ("l.svg", b"<svg/>"), ("p.png", b"\x89PNG")):
    with open(os.path.join(P("prog", "static"), *n_.split("/")), "wb") as f: f.write(body)
with open(P("prog", "geheim.txt"), "wb") as f: f.write(b"geheim")
for n_, ct in (("js/x.js", "text/javascript"), ("s.css", "text/css"), ("l.svg", "image/svg+xml"), ("p.png", "image/png")):
    c, b, t = req("/static/" + n_, token=False); assert c == 200 and t.startswith(ct) and b, (n_, c, t)
for bad in ("../geheim.txt", "%2e%2e/geheim.txt", "..%2fgeheim.txt", "js/../../geheim.txt", "fehlt.js", "..%5Cgeheim.txt"):
    c, b, t = req("/static/" + bad, token=False); assert c in (404, 403) and b"geheim" not in b, (bad, c)
app.HERE = here_old
print("STATIK-TESTS OK")

# --- Gesichtsindex v2 mit Fake-Modell (Position + Index), facethumb ---
class FakeFace:
    def all_vectors(self, bgr):
        H, W = bgr.shape[:2]
        out = []
        for k, (x, y) in enumerate([(0.1, 0.1), (0.6, 0.5)]):
            if k == 1 and bgr[0, 0, 2] < 200:   # zweites Gesicht nur auf "roten" Bildern
                continue
            v = np.zeros(128, dtype="float32"); v[k] = 1
            out.append(np.concatenate([np.array([x, y, 0.3, 0.3], dtype="float32"), v]))
        return np.concatenate(out).tobytes()
core._FM = FakeFace()
fdir = P("fotos"); os.makedirs(fdir)
img(os.path.join(fdir, "rot.jpg"), 255, size=(100, 80)); img(os.path.join(fdir, "dunkel.jpg"), 10, size=(80, 100))
app.ROOTS.add(fdir); app.INDEX = None
idx5 = app.INDEX = core.Index(Fake2(), P("i5.db"))
idx5.update_faces(fdir, NOP, ev)
fa = idx5.faces_of(os.path.join(fdir, "rot.jpg")); assert fa.shape == (2, 132) and abs(fa[1][0] - 0.6) < 1e-6
assert idx5.faces_of(os.path.join(fdir, "dunkel.jpg")).shape == (1, 132) and idx5.count_faces(fdir) == 2
q = np.zeros(128, dtype="float32"); q[1] = 1
r = idx5.search_face(fdir, q, min_score=0.5)
assert [(os.path.basename(x["path"]), x["face_idx"]) for x in r] == [("rot.jpg", 1)], r
q[:] = 0; q[0] = 1
assert sorted(x["face_idx"] for x in idx5.search_face(fdir, q, min_score=0.5)) == [0, 0]
c, b, t = req("/facethumb", q="&idx=1&size=64&path=" + urllib.parse.quote(os.path.join(fdir, "rot.jpg")))
assert c == 200 and t == "image/jpeg" and Image.open(io.BytesIO(b)).size == (64, 64)
assert req("/facethumb", q="&idx=5&path=" + urllib.parse.quote(os.path.join(fdir, "rot.jpg")))[0] == 404
print("GESICHTSINDEX-TESTS OK")

# --- Personen: Clustering mit synthetischen Vektoren ---
rng = np.random.default_rng(7)
ident = rng.normal(size=(3, 128)); ident /= np.linalg.norm(ident, axis=1, keepdims=True)
def noisy(i, s=0.045):
    v = ident[i] + s * rng.normal(size=128); return (v / np.linalg.norm(v)).astype("float32")
V, truth = [], []
for i, cnt in enumerate((40, 25, 12)):
    for _ in range(cnt): V.append(noisy(i)); truth.append(i)
V = np.array(V); truth = np.array(truth); perm = rng.permutation(len(V)); V, truth = V[perm], truth[perm]
lab, cent = core.cluster_vectors(V, np.arange(len(V)), 0.45, 0.6, NOP, None)
assert len(set(lab.tolist())) == 3, sorted(set(lab.tolist()))
assert all(len(set(lab[truth == i].tolist())) == 1 for i in range(3))
# in der Datenbank: 4 Fotos Person A (eines mit 2 Gesichtern), 2 Fotos Person B, 1 Foto Einzelgesicht
pdir = P("personen"); os.makedirs(pdir)
idx6 = core.Index(Fake2(), P("i6.db")); app.INDEX = idx6; app.ROOTS.add(pdir)
def face_row(vec, w=0.3): return np.concatenate([np.array([0.2, 0.2, w, w], dtype="float32"), vec.astype("float32")])
rows = {}
for n_ in range(4): rows[f"a{n_}.jpg"] = [face_row(noisy(0), 0.2 + 0.05 * n_)]
rows["a0.jpg"].append(face_row(noisy(1)))
for n_ in range(2): rows[f"b{n_}.jpg"] = [face_row(noisy(2))]
rows["solo.jpg"] = [face_row(noisy(1))]
rows["leer.jpg"] = []
for k, fr in rows.items():
    p_ = os.path.join(pdir, k); Image.new("RGB", (10, 10)).save(p_); st = os.stat(p_)
    idx6.db.execute("INSERT INTO face2 VALUES(?,?,?,?)", (p_, st.st_size, st.st_mtime, np.concatenate(fr).tobytes() if fr else b""))
idx6.db.commit()
assert post("/api/people", {"root": empty})[1] == {"need": "faces"}
c, r = post("/api/people", {"root": pdir, "min_photos": 2}); assert c == 200 and r["started"]
pp = job("people")["people"]
assert [p["count"] for p in pp] == [4, 2, 2] or [p["count"] for p in pp] == [4, 2], [p["count"] for p in pp]
top = pp[0]; assert top["paths"] == sorted(top["paths"]) and top["id"] == 0 and top["name"] == ""
assert set(top["cover"]) == {"path", "idx", "box"} and len(top["cover"]["box"]) == 4
assert os.path.basename(top["cover"]["path"]) == "a3.jpg", top["cover"]   # größtes Gesicht
# Namen: Anker setzen, neu clustern, Name taucht auf; leerer Name entfernt ihn
c, r = post("/api/person_name", {"path": top["cover"]["path"], "idx": top["cover"]["idx"], "name": "Anna"}); assert c == 200
assert job("people")["people"][0]["name"] == "Anna"
post("/api/people", {"root": pdir, "min_photos": 2}); pp = job("people")["people"]
assert pp[0]["name"] == "Anna" and pp[0]["count"] == 4 and all(p["name"] == "" for p in pp[1:]), pp
post("/api/person_name", {"path": pp[0]["cover"]["path"], "idx": pp[0]["cover"]["idx"], "name": "Anne"})  # umbenennen
post("/api/people", {"root": pdir, "min_photos": 2}); assert job("people")["people"][0]["name"] == "Anne"
post("/api/person_name", {"path": pp[0]["cover"]["path"], "idx": pp[0]["cover"]["idx"], "name": ""})
post("/api/people", {"root": pdir, "min_photos": 2}); assert job("people")["people"][0]["name"] == ""
assert post("/api/person_name", {"path": outside, "idx": 0, "name": "X"})[0] == 403
print("PERSONEN-TESTS OK")

# --- Video: ffmpeg (nur wenn verfügbar) ---
if meta.ffmpeg_exe():
    vdir = P("videos"); os.makedirs(vdir); app.ROOTS.add(vdir)
    def mk(name, *extra):
        r_ = subprocess.run([meta.ffmpeg_exe(), "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=duration=3:size=320x240:rate=10",
                             *extra, os.path.join(vdir, name)], capture_output=True)
        return r_.returncode == 0
    ok_avi = mk("alt.avi", "-c:v", "mpeg4")
    ok_mkv = mk("neu.mkv", "-c:v", "mpeg4", "-metadata", "creation_time=2021-07-04T10:00:00Z")
    vs = {os.path.basename(v["path"]): v for v in core.find_videos(vdir, "", ev)}
    if ok_mkv:
        v = vs["neu.mkv"]
        exp = datetime.datetime(2021, 7, 4, 10, 0, tzinfo=datetime.timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M:%S")
        assert (v["w"], v["h"]) == (320, 240) and 2.5 < v["dur"] < 3.6 and (v["date"], v["src"]) == (exp, "Video"), v
        c, b, t = req("/vthumb", q="&size=160&path=" + urllib.parse.quote(os.path.join(vdir, "neu.mkv")))
        assert c == 200 and t == "image/jpeg" and max(Image.open(io.BytesIO(b)).size) == 160, c
    if ok_avi:
        v = vs["alt.avi"]; assert (v["w"], v["h"]) == (320, 240) and v["dur"] > 2 and v["src"] == "Änderungsdatum", v
    c, b, t = req("/vthumb", q="&path=" + urllib.parse.quote(os.path.join(vdir, "fehlt.mp4"))); assert c in (404, 500)
    app.ROOTS.discard(vdir)
    saved = meta._FFMPEG[0]; meta._FFMPEG[0] = ""        # ohne ffmpeg: 404
    if ok_mkv: assert req("/vthumb", q="&path=" + urllib.parse.quote(os.path.join(vdir, "neu.mkv")))[0] in (403, 404)
    meta._FFMPEG[0] = saved
    print("VIDEO-TESTS OK")
else:
    print("VIDEO-TESTS ÜBERSPRUNGEN (kein ffmpeg)")

srv.shutdown()
for i_ in (idx4, idx5, idx6): i_.db.close()
shutil.rmtree(tmp4, ignore_errors=True)
print("ERWEITERUNGS-TESTS OK")

# ---------- HEIC -> JPG & Kategorien ----------
tmp5 = tempfile.mkdtemp()
im = Image.new("RGB", (40, 30), (200, 10, 10)); ex = im.getexif(); ex.get_ifd(0x8769)[36867] = "2020:01:02 03:04:05"
im.save(os.path.join(tmp5, "a.heic"), exif=ex.tobytes())
n, e = core.copy_files([os.path.join(tmp5, "a.heic")], os.path.join(tmp5, "out"), lambda **k: None, threading.Event(),
                       "year", True, False, None, None, True)
outf = os.path.join(tmp5, "out", "2020", "2020-01-02_030405.jpg")
assert n == 1 and not e and os.path.isfile(outf), (n, e, os.listdir(os.path.join(tmp5, "out")))
assert Image.open(outf).format == "JPEG" and meta.read_image_meta(outf)["date"] == "2020-01-02 03:04:05"


class FakeCat(Fake):
    def texts(self, qs):  # Kategorie "katze" passt zu roten Bildern, alles andere orthogonal
        return np.array([[1, 0] if "Katze" in q else [0, 0.01] for q in qs], dtype="float32")


for c in ("rot", "blau"):
    Image.new("RGB", (20, 20), (255, 0, 0) if c == "rot" else (0, 0, 255)).save(os.path.join(tmp5, c + ".jpg"))
idx5 = core.Index(FakeCat(), os.path.join(tmp5, "i.db")); idx5.update(tmp5, lambda **k: None, threading.Event())
tg = {t["key"]: [os.path.basename(p) for p in t["paths"]] for t in idx5.tags(tmp5)}
assert tg.get("katze") == ["rot.jpg"] or sorted(tg.get("katze", [])) == ["a.heic", "rot.jpg"], tg
idx5.db.close(); shutil.rmtree(tmp5, ignore_errors=True)
print("HEIC- UND KATEGORIE-TESTS OK")

# ---------- Portable Festplatte: Einstellungen, Laufwerkswechsel, Schutz bei abgezogener Platte ----------
import autostart
tmp5 = tempfile.mkdtemp(); d5 = os.path.join(tmp5, "platte"); os.makedirs(d5)
Image.new("RGB", (30, 30), (255, 0, 0)).save(os.path.join(d5, "a.jpg"))
Image.new("RGB", (30, 30), (0, 0, 255)).save(os.path.join(d5, "b.jpg"))
i5 = core.Index(Fake(), os.path.join(tmp5, "i.db")); ev5 = threading.Event()
i5.update(d5, lambda **k: None, ev5); assert i5.count(d5) == 2
# Platte weg (Ordner fehlt): Index bleibt erhalten
os.rename(d5, d5 + "_weg")
i5._sync(d5, "img", lambda **k: None, ev5, "x", lambda p: None, lambda ims: [])
with i5.lock: assert i5.db.execute("SELECT COUNT(*) FROM img").fetchone()[0] == 2
os.rename(d5 + "_weg", d5)
# Einstellungen
i5.set_setting("ui:bs_roots", ["E:\\Fotos", "D:\\Anderes"]); i5.set_setting("ui:bs_saved", [{"name": "x", "root": ["e:\\Fotos\\2020"]}])
i5.set_setting("home_drive", "E:")
assert i5.prefs()["bs_roots"] == ["E:\\Fotos", "D:\\Anderes"] and i5.get_setting("home_drive") == "E:"
# Laufwerkswechsel E: -> F: (nur Pfade auf E:, Groß/Klein egal; vorhandene F:-Einträge werden ersetzt)
with i5.lock:
    i5.db.executemany("INSERT INTO img VALUES(?,?,?,?)", [("E:\\Fotos\\k.jpg", 1, 1.0, b"1"), ("e:\\Fotos\\l.jpg", 1, 1.0, b"2"),
                                                          ("D:\\Anderes\\m.jpg", 1, 1.0, b"3"), ("F:\\Fotos\\k.jpg", 1, 1.0, b"alt")])
    i5.db.execute("INSERT INTO person_names VALUES('Anna','E:\\Fotos\\k.jpg',0)"); i5.db.commit()
i5.relocate("E:\\", "F:\\")
with i5.lock:
    got = {p: v for p, v in i5.db.execute("SELECT path, v FROM img").fetchall() if not p.startswith(d5)}
    names = i5.db.execute("SELECT path FROM person_names").fetchall()
assert got == {"F:\\Fotos\\k.jpg": b"1", "F:\\Fotos\\l.jpg": b"2", "D:\\Anderes\\m.jpg": b"3"}, got
assert names == [("F:\\Fotos\\k.jpg",)]
assert i5.prefs()["bs_roots"] == ["F:\\Fotos", "D:\\Anderes"] and i5.prefs()["bs_saved"][0]["root"] == ["F:\\Fotos\\2020"]
# check_drive über app (Laufwerk simuliert)
old_idx, old_hd = app.INDEX, autostart.home_drive
app.INDEX = i5; autostart.home_drive = lambda: "G:"
i5.set_setting("home_drive", "F:"); app.check_drive()
assert app.DRIVE_MOVED["from"] == "F:" and app.DRIVE_MOVED["to"] == "G:" and i5.get_setting("home_drive") == "G:"
assert i5.prefs()["bs_roots"][0] == "G:\\Fotos"
# Seite enthält die Einstellungen; /api/prefs speichert
srv5 = ThreadingHTTPServer(("127.0.0.1", 0), app.H); threading.Thread(target=srv5.serve_forever, daemon=True).start()
b5 = f"http://127.0.0.1:{srv5.server_port}"
html = urllib.request.urlopen(b5 + "/").read().decode()
boot = json.loads(html.split('id="boot">', 1)[1].split("</script>", 1)[0])
assert boot["prefs"]["bs_roots"][0] == "G:\\Fotos" and boot["moved"]["to"] == "G:", boot
rq = urllib.request.Request(b5 + "/api/prefs?t=" + app.TOKEN, data=json.dumps({"k": "bs_zoom", "v": 222}).encode())
urllib.request.urlopen(rq).read(); assert i5.prefs()["bs_zoom"] == 222
st = json.loads(urllib.request.urlopen(b5 + "/api/autostart?t=" + app.TOKEN).read())
assert st["on"] is False
srv5.shutdown(); app.INDEX, autostart.home_drive = old_idx, old_hd; app.DRIVE_MOVED.clear()
i5.db.close(); shutil.rmtree(tmp5, ignore_errors=True)
print("PORTABEL-TESTS OK")

# ---------- Index-Info (Transparenz) ----------
tmp6 = tempfile.mkdtemp(); d6 = os.path.join(tmp6, "p"); os.makedirs(os.path.join(d6, "u"))
for n in ("a", "b"): Image.new("RGB", (30, 30), (255, 0, 0)).save(os.path.join(d6, n + ".jpg"))
Image.new("RGB", (30, 30), (0, 0, 255)).save(os.path.join(d6, "u", "c.jpg"))
i6 = core.Index(Fake(), os.path.join(tmp6, "i.db")); seen = []
i6.update(os.path.join(d6, "u"), lambda **k: seen.append(k), threading.Event())
i6.update(d6, lambda **k: seen.append(k), threading.Event())
last = [k for k in seen if k.get("known") is not None][-1]
assert last["known"] == 1 and last["total"] == 2 and last["known_txt"] == "schon KI-analysiert", last
inf = i6.info([d6, os.path.join(d6, "u"), 5])
assert inf["img"] == 3 and inf["meta"] == 3 and inf["faces"] == 0 and inf["size"] > 0
assert [(r["img"], r["meta"]) for r in inf["roots"]] == [(3, 3), (1, 1)], inf
i6.db.close(); shutil.rmtree(tmp6, ignore_errors=True)
print("INDEX-INFO-TESTS OK")

# ---------- Leere Grafiken / Programmordner ----------
core.JUNK_FILTER = True
tmp7 = tempfile.mkdtemp(); d7 = os.path.join(tmp7, "p")
os.makedirs(os.path.join(d7, "Luminar.app", "Contents", "Resources")); os.makedirs(os.path.join(d7, "Fotos"))
noise = lambda c: Image.fromarray((np.random.default_rng(1).integers(0, 25, (60, 60, 3)) + np.array(c)).clip(0, 255).astype("uint8"))
noise((225, 0, 0)).save(os.path.join(d7, "Fotos", "foto.jpg"))
noise((225, 0, 0)).save(os.path.join(d7, "Luminar.app", "Contents", "Resources", "button.png"))
Image.new("RGB", (2, 50), (40, 40, 45)).save(os.path.join(d7, "Fotos", "linie.png"))
Image.new("RGB", (300, 300), (40, 40, 45)).save(os.path.join(d7, "Fotos", "leer.png"))
assert core.is_junk_path("E:\\x\\Luminar.app\\Contents\\a.png") and not core.is_junk_path("E:\\Fotos\\Apple\\a.png")
assert [os.path.basename(f[0]) for f in core.walk_files(d7, core.IMAGE_EXT)] != [] and \
    all("Luminar.app" not in f[0] for f in core.walk_files(d7, core.IMAGE_EXT))
assert core.load_for_embedding(os.path.join(d7, "Fotos", "linie.png")) is None
assert core.load_for_embedding(os.path.join(d7, "Fotos", "leer.png")) is None
assert core.load_for_embedding(os.path.join(d7, "Fotos", "foto.jpg")) is not None
class FakeQ(Fake):
    def query(self, q): return np.array([1, 0], dtype="float32")
    def images(self, ims): return np.array([[1, 0] if im.getpixel((0, 0))[0] > 200 and im.getpixel((0, 0))[1] < 100 else [0, 1]
                                            for im in ims], dtype="float32")
i7 = core.Index(FakeQ(), os.path.join(tmp7, "i.db"))
i7.update(d7, lambda **k: None, threading.Event())
with i7.lock:   # alter Index: Programm-Bild schon drin
    i7.db.execute("INSERT INTO img VALUES(?,?,?,?)", (os.path.join(d7, "Luminar.app", "Contents", "Resources", "button.png"), 1, 1.0,
                                                     np.array([1, 0], dtype="float32").tobytes())); i7.db.commit()
r = i7.search(d7, "katze", min_score=0.5)
assert [os.path.basename(x["path"]) for x in r] == ["foto.jpg"], r
i7.db.close(); shutil.rmtree(tmp7, ignore_errors=True); core.JUNK_FILTER = False
print("JUNK-FILTER-TESTS OK")
