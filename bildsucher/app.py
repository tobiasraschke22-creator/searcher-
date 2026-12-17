"""Bildsucher – lokale App. Start: python app.py  (öffnet den Browser auf 127.0.0.1)."""
import os, sys, json, io, threading, secrets, webbrowser, string, hashlib, base64
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs
import logging, logging.handlers, collections, platform, traceback, time
import core

# ---------- Protokoll (Konsole in der App + Datei daten/bildsucher.log) ----------
LOG_LINES = collections.deque(maxlen=5000)   # (nr, level, text)
LOG_NR = [0]
LOG_LOCK = threading.Lock()


class _MemHandler(logging.Handler):
    def emit(self, rec):
        txt = self.format(rec)
        with LOG_LOCK:
            LOG_NR[0] += 1
            LOG_LINES.append((LOG_NR[0], rec.levelname, txt))


def _setup_logging():
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s", "%H:%M:%S")
    handlers = [_MemHandler(), logging.StreamHandler(sys.stdout)]
    try:
        os.makedirs(core.DATA_DIR, exist_ok=True)
        handlers.append(logging.handlers.RotatingFileHandler(os.path.join(core.DATA_DIR, "bildsucher.log"),
                                                             maxBytes=5_000_000, backupCount=2, encoding="utf-8"))
    except Exception:
        pass
    root = logging.getLogger()
    root.setLevel(logging.WARNING)            # fremde Bibliotheken: nur Warnungen/Fehler
    for h in handlers:
        h.setFormatter(fmt); root.addHandler(h)
    logging.getLogger("bildsucher").setLevel(logging.INFO)
    logging.captureWarnings(True)

    def hook(et, ev, tb):
        logging.getLogger("bildsucher").critical("Unbehandelter Fehler:\n%s", "".join(traceback.format_exception(et, ev, tb)))
    sys.excepthook = hook
    threading.excepthook = lambda a: hook(a.exc_type, a.exc_value, a.exc_traceback)


log = logging.getLogger("bildsucher")


def version():
    try:
        with open(os.path.join(HERE, "version.txt"), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return "Entwicklerversion"


def sysinfo():
    import shutil as _sh
    lines = [f"Bildsucher {version()}", f"System: {platform.platform()} | Python {platform.python_version()} | "
             f"CPU-Kerne: {os.cpu_count()} | portable exe: {bool(getattr(sys, 'frozen', False))}",
             f"Programmordner: {os.path.dirname(sys.executable if getattr(sys, 'frozen', False) else os.path.abspath(__file__))}",
             f"Datenordner: {core.DATA_DIR}",
             f"KI-Modelle: {core._model_path('clip-ViT-B-32')} | offline: {os.environ.get('HF_HUB_OFFLINE', '0')}"]
    try:
        tot, used, free = _sh.disk_usage(core.DATA_DIR)
        lines.append(f"Freier Speicher am Datenordner: {free / 1e9:.1f} GB")
    except Exception:
        pass
    return lines

HERE = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
TOKEN = secrets.token_urlsafe(16)
EMB = core.Embedder()
INDEX = None
ROOTS = set()            # nur Ordner, die der Nutzer gewählt hat, sind lesbar
JOBS = {}                # name -> dict (Status)
STOPS = {}
THUMB_DIR = os.path.join(os.path.dirname(core.DB_PATH), "thumbs")
os.makedirs(THUMB_DIR, exist_ok=True)


def index():
    global INDEX
    if INDEX is None:
        INDEX = core.Index(EMB)
    return INDEX


def allowed(path):
    p = os.path.abspath(path)
    return any(os.path.commonpath([p, r]) == r for r in ROOTS if os.path.splitdrive(p)[0] == os.path.splitdrive(r)[0])


def start_job(name, fn):
    if JOBS.get(name, {}).get("running"):
        return False
    st = JOBS[name] = {"running": True, "error": None, "result": None}
    STOPS[name] = stop = threading.Event()

    def progress(**kw):
        st.update(kw)

    def run():
        t = time.time()
        log.info("Aufgabe gestartet: %s", name)
        try:
            st["result"] = fn(progress, stop)
            log.info("Aufgabe beendet: %s (%.1f s)", name, time.time() - t)
        except Exception as e:
            st["error"] = f"{type(e).__name__}: {e}"
            log.error("Aufgabe %s fehlgeschlagen:\n%s", name, traceback.format_exc())
        finally:
            st["running"] = False
    threading.Thread(target=run, daemon=True).start()
    return True


def browse(path):
    if not path:
        if os.name == "nt":
            ds = [f"{c}:\\" for c in string.ascii_uppercase if os.path.exists(f"{c}:\\")]
            return {"path": "", "parent": None, "dirs": [{"name": d, "path": d} for d in ds]}
        path = os.path.expanduser("~")
        extra = [d for d in ("/media", "/mnt", "/Volumes", "/run/media") if os.path.isdir(d)]
    else:
        extra = []
    path = os.path.abspath(path)
    dirs = []
    try:
        for e in sorted(os.scandir(path), key=lambda e: e.name.lower()):
            if e.is_dir(follow_symlinks=False) and not e.name.startswith("."):
                dirs.append({"name": e.name, "path": e.path})
    except OSError:
        pass
    parent = os.path.dirname(path)
    return {"path": path, "parent": parent if parent != path else ("" if os.name == "nt" else None),
            "dirs": [{"name": d, "path": d} for d in extra] + dirs}


def thumb(path, size):
    from PIL import Image
    key = hashlib.md5(f"{path}|{os.path.getmtime(path)}|{size}".encode()).hexdigest()
    cp = os.path.join(THUMB_DIR, key + ".jpg")
    if not os.path.exists(cp):
        im = Image.open(path)
        im.draft("RGB", (size * 2, size * 2))
        from PIL import ImageOps
        im = ImageOps.exif_transpose(im).convert("RGB")
        im.thumbnail((size, size))
        im.save(cp, "JPEG", quality=82)
    with open(cp, "rb") as f:
        return f.read()


def ref_search(data):
    """Suche mit Referenzbild: markierter Bereich als Objekt (CLIP) oder als Gesicht (SFace)."""
    from PIL import Image, ImageOps
    root = os.path.abspath(data["root"]); ROOTS.add(root)
    if data.get("path"):
        if not allowed(data["path"]):
            return {"error": "Bild liegt nicht im gewählten Ordner"}
        im = Image.open(data["path"])
    else:
        im = Image.open(io.BytesIO(base64.b64decode(data["image"].split(",", 1)[-1])))
    im = ImageOps.exif_transpose(im).convert("RGB")
    rect, ms, limit = data.get("rect"), float(data.get("min_score", 0)), int(data.get("limit", 3000))
    if data.get("mode") == "gesicht":
        if not index().count_faces(root):
            return {"need": "faces"}
        bgr = core.pil_to_bgr(im)
        H, W = bgr.shape[:2]
        v = core.faces().face_in_region(bgr, [rect[0] * W, rect[1] * H, rect[2] * W, rect[3] * H] if rect else None)
        if v is None:
            log.warning("Referenzbild: kein Gesicht im markierten Bereich %s gefunden (Bildgröße %dx%d)", rect, W, H)
            return {"error": "Im markierten Bereich wurde kein Gesicht erkannt – Rahmen etwas größer ziehen "
                             "oder ein Foto nehmen, auf dem das Gesicht gut von vorn zu sehen ist."}
        return {"results": index().with_meta(root, index().search_face(root, v, limit, ms))}
    if not index().count(root):
        return {"need": "index"}
    if rect:
        im = im.crop((rect[0] * im.width, rect[1] * im.height,
                      (rect[0] + rect[2]) * im.width, (rect[1] + rect[3]) * im.height))
    return {"results": index().with_meta(root, index().search_image(root, im, limit, ms))}


class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def send(self, code, body, ctype="application/json"):
        if code >= 400 and isinstance(body, dict):
            log.warning("Antwort %d auf %s: %s", code, urlparse(self.path).path, body.get("error"))
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
        elif isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "max-age=3600" if ctype == "image/jpeg" else "no-store")
        self.end_headers()
        self.wfile.write(body)

    def authed(self, q):
        return q.get("t", [""])[0] == TOKEN and self.headers.get("Host", "").split(":")[0] in ("127.0.0.1", "localhost")

    def do_GET(self):
        u = urlparse(self.path); q = parse_qs(u.query)
        if u.path == "/":
            with open(os.path.join(HERE, "index.html"), encoding="utf-8") as f:
                return self.send(200, f.read().replace("__TOKEN__", TOKEN), "text/html; charset=utf-8")
        if not self.authed(q):
            return self.send(403, {"error": "forbidden"})
        try:
            if u.path == "/api/browse":
                return self.send(200, browse(q.get("path", [""])[0]))
            if u.path == "/api/log":
                since = int(q.get("since", ["0"])[0])
                with LOG_LOCK:
                    lines = [l for l in LOG_LINES if l[0] > since]
                return self.send(200, {"lines": lines, "last": LOG_NR[0]})
            if u.path == "/api/sysinfo":
                return self.send(200, {"lines": sysinfo()})
            if u.path == "/api/status":
                st = {k: v for k, v in JOBS.get(q["job"][0], {}).items() if k != "result"}
                return self.send(200, st)
            if u.path == "/api/result":
                return self.send(200, JOBS.get(q["job"][0], {}).get("result") or [])
            if u.path == "/thumb":
                p = q["path"][0]
                if not allowed(p):
                    return self.send(403, {"error": "forbidden"})
                return self.send(200, thumb(p, int(q.get("size", ["220"])[0])), "image/jpeg")
        except Exception as e:
            log.warning("Fehler bei %s (%s): %s: %s", u.path, q.get("path", [""])[0], type(e).__name__, e)
            return self.send(500, {"error": str(e)})
        self.send(404, {"error": "not found"})

    def do_POST(self):
        u = urlparse(self.path); q = parse_qs(u.query)
        if not self.authed(q):
            return self.send(403, {"error": "forbidden"})
        data = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        short = {k: (v if k not in ("image", "paths") else (f"<{len(v)} Einträge>" if k == "paths" else "<Bilddaten>"))
                 for k, v in data.items()}
        if u.path != "/api/log_client":
            log.info("Aktion %s %s", u.path, json.dumps(short, ensure_ascii=False))
        try:
            if u.path == "/api/log_client":   # Fehler aus der Oberfläche (JavaScript)
                log.error("Oberfläche: %s", str(data.get("msg", ""))[:2000])
                return self.send(200, {})
            if u.path == "/api/index":
                root = os.path.abspath(data["root"])
                if not os.path.isdir(root):
                    return self.send(400, {"error": "Ordner nicht gefunden"})
                ROOTS.add(root)
                ok = start_job("index", lambda pr, stop: index().update(root, pr, stop))
                return self.send(200, {"started": ok})
            if u.path == "/api/search":
                root = os.path.abspath(data["root"]); ROOTS.add(root)
                res = index().search(root, data["query"], int(data.get("limit", 3000)), float(data.get("min_score", 0.2)))
                return self.send(200, {"results": index().with_meta(root, res), "indexed": index().count(root)})
            if u.path == "/api/index_faces":
                root = os.path.abspath(data["root"])
                if not os.path.isdir(root):
                    return self.send(400, {"error": "Ordner nicht gefunden"})
                ROOTS.add(root)
                ok = start_job("faces", lambda pr, stop: index().update_faces(root, pr, stop))
                return self.send(200, {"started": ok})
            if u.path == "/api/list_images":
                root = os.path.abspath(data["root"]); ROOTS.add(root)
                if not index().count_meta(root):
                    return self.send(200, {"need": "meta"})
                return self.send(200, {"results": index().list_images(root)})
            if u.path == "/api/index_meta":
                root = os.path.abspath(data["root"])
                if not os.path.isdir(root):
                    return self.send(400, {"error": "Ordner nicht gefunden"})
                ROOTS.add(root)
                ok = start_job("meta", lambda pr, stop: index().update_meta(root, pr, stop))
                return self.send(200, {"started": ok})
            if u.path == "/api/ref_search":
                return self.send(200, ref_search(data))
            if u.path == "/api/videos":
                root = os.path.abspath(data["root"])
                if not os.path.isdir(root):
                    return self.send(400, {"error": "Ordner nicht gefunden"})
                ROOTS.add(root)
                ok = start_job("videos", lambda pr, stop: core.find_videos(root, data.get("filter", ""), stop, pr))
                return self.send(200, {"started": ok})
            if u.path == "/api/copy":
                paths = [p for p in data["paths"] if allowed(p) and os.path.isfile(p)]
                dest = os.path.abspath(data["dest"])
                if dest in ROOTS:
                    return self.send(400, {"error": "Zielordner darf nicht der durchsuchte Ordner selbst sein"})
                ok = start_job("copy", lambda pr, stop: core.copy_files(paths, dest, pr, stop))
                return self.send(200, {"started": ok, "count": len(paths)})
            if u.path == "/api/stop":
                if data["job"] in STOPS: STOPS[data["job"]].set()
                return self.send(200, {})
        except Exception as e:
            log.error("Fehler bei %s:\n%s", u.path, traceback.format_exc())
            return self.send(500, {"error": f"{type(e).__name__}: {e} (Details im Protokoll)"})
        self.send(404, {"error": "not found"})


def main():
    _setup_logging()
    for l in sysinfo():
        log.info(l)
    port = int(sys.argv[sys.argv.index("--port") + 1]) if "--port" in sys.argv else 0
    srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    url = f"http://127.0.0.1:{srv.server_port}/"
    log.info("Oberfläche erreichbar unter %s", url)
    print("Bildsucher läuft:", url, flush=True)
    print("Dieses Fenster offen lassen. Zum Beenden einfach schließen.", flush=True)
    if "--no-browser" not in sys.argv:
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
