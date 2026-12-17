"""Tests ohne CLIP-Download: Fake-Embedder, echte Dateien. Start: python test_app.py"""
import os, sys, json, tempfile, threading, urllib.request, shutil
import numpy as np
from PIL import Image
import core, app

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
