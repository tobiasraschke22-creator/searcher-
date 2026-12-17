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
