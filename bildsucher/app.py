"""Bildsucher – lokale App. Start: python app.py  (öffnet den Browser auf 127.0.0.1)."""
import os, sys, json, io, threading, secrets, webbrowser, string, hashlib, base64, subprocess, mimetypes
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs, unquote
import logging, logging.handlers, collections, platform, traceback, time
import core, meta as metamod, autostart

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
PEOPLE_MEMBERS = {}       # Personen-Nr. -> [(pfad, idx)] des letzten Laufs
JOBS = {}                # name -> dict (Status)
STOPS = {}
THUMB_DIR = os.path.join(os.path.dirname(core.DB_PATH), "thumbs")
os.makedirs(THUMB_DIR, exist_ok=True)


def index():
    global INDEX
    if INDEX is None:
        INDEX = core.Index(EMB)
    return INDEX


DRIVE_MOVED = {}            # {"from": "E:", "to": "F:"}, wenn die Festplatte jetzt einen anderen Buchstaben hat


def check_drive():
    """Portable Nutzung: Hat die Festplatte an diesem PC einen anderen Laufwerksbuchstaben als beim letzten
    Mal, werden Index, Ordnerauswahl und gespeicherte Suchen auf den neuen Buchstaben umgeschrieben."""
    new = autostart.home_drive()
    if not new:
        return
    try:
        old = index().get_setting("home_drive")
        if old and old.upper() != new:
            n = index().relocate(old.upper() + "\\", new + "\\")
            DRIVE_MOVED.update({"from": old.upper(), "to": new, "entries": n})
            log.info("Festplatte hat jetzt Laufwerk %s (vorher %s) – %d Einträge angepasst", new, old, n)
        index().set_setting("home_drive", new)
    except Exception as e:
        log.exception("Laufwerksprüfung fehlgeschlagen: %s", e)


def log_index_info():
    try:
        i = index().info()
        log.info("Index-Datei: %s (%.1f MB) – KI-analysiert: %d Bilder, Aufnahmedaten: %d, Gesichter-Analyse: %d Bilder",
                 i["db"], i["size"] / 1048576, i["img"], i["meta"], i["faces"])
        if not i["img"] and not i["meta"]:
            log.info("Index ist leer – beim ersten Suchen werden die Bilder analysiert")
    except Exception as e:
        log.exception("Index nicht lesbar: %s", e)


def page():
    with open(os.path.join(HERE, "index.html"), encoding="utf-8") as f:
        html = f.read()
    try:
        prefs = index().prefs()
    except Exception as e:
        log.warning("Einstellungen nicht lesbar: %s", e)
        prefs = {}
    boot = json.dumps({"prefs": prefs, "moved": DRIVE_MOVED}, ensure_ascii=False).replace("</", "<\\/")
    return html.replace("__TOKEN__", TOKEN).replace("__BOOT__", boot)


def allowed(path):
    p = os.path.abspath(path)
    return any(os.path.commonpath([p, r]) == r for r in ROOTS if os.path.splitdrive(p)[0] == os.path.splitdrive(r)[0])


class UserError(Exception):
    pass


class NotFound(Exception):
    pass


def trash_file(path):
    from send2trash import send2trash
    send2trash(path)


_NOWIN = {"creationflags": 0x08000000} if os.name == "nt" else {}


def open_path(path):
    """Datei mit dem Standardprogramm öffnen."""
    if os.name == "nt":
        os.startfile(path)
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", path], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def reveal_path(path):
    """Ordner im Dateimanager öffnen und die Datei markieren (Linux: nur den Ordner)."""
    if os.name == "nt":
        subprocess.Popen(f'explorer /select,"{path}"', **_NOWIN)   # explorer liefert immer Exit-Code 1
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-R", path], stdin=subprocess.DEVNULL)
    else:
        subprocess.Popen(["xdg-open", os.path.dirname(path)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)


def take_roots(data):
    """data["root"]: ein Ordner oder eine Liste von Ordnern. Prüft, merkt sie als lesbar und liefert die Liste."""
    rs = [os.path.abspath(r) for r in core._roots(data.get("root"))]
    if not rs:
        raise UserError("Bitte zuerst mindestens einen Ordner wählen")
    missing = [r for r in rs if not os.path.isdir(r)]
    if missing:
        raise UserError("Ordner nicht gefunden (Festplatte angeschlossen?): " + ", ".join(missing))
    ROOTS.update(rs)
    return rs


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


def _cached(key, make):
    cp = os.path.join(THUMB_DIR, key + ".jpg")
    if not os.path.exists(cp):
        data = make()
        tmp = cp + f".{threading.get_ident()}.tmp"
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, cp)
    with open(cp, "rb") as f:
        return f.read()


def facethumb(path, idx, size):
    """Quadratischer Ausschnitt um das Gesicht idx (Rand ~40 %)."""
    from PIL import Image, ImageOps
    fa = index().faces_of(path)
    if fa is None or not 0 <= idx < len(fa):
        raise NotFound("Gesicht nicht im Index")
    key = hashlib.md5(f"face|{path}|{os.path.getmtime(path)}|{idx}|{size}".encode()).hexdigest()

    def make():
        im = ImageOps.exif_transpose(Image.open(path)).convert("RGB")
        W, H = im.size
        x, y, w, h = fa[idx][:4]
        side = min(max(w * W, h * H) * 1.8, W, H)
        cx = min(max(x * W + w * W / 2, side / 2), W - side / 2)
        cy = min(max(y * H + h * H / 2, side / 2), H - side / 2)
        im = im.crop((round(cx - side / 2), round(cy - side / 2), round(cx + side / 2), round(cy + side / 2)))
        im = im.resize((size, size), Image.LANCZOS)
        b = io.BytesIO(); im.save(b, "JPEG", quality=85)
        return b.getvalue()
    return _cached(key, make)


def vthumb(path, size):
    """Standbild eines Videos (ffmpeg); NotFound ohne ffmpeg oder wenn kein Bild möglich ist."""
    from PIL import Image
    if not metamod.ffmpeg_exe():
        raise NotFound("ffmpeg nicht verfügbar")
    key = hashlib.md5(f"video|{path}|{os.path.getmtime(path)}|{size}".encode()).hexdigest()

    def make():
        raw = metamod.video_frame(path, metamod.read_video_meta(path)["dur"])
        if not raw:
            raise NotFound("Kein Vorschaubild möglich")
        im = Image.open(io.BytesIO(raw)).convert("RGB")
        im.thumbnail((size, size))
        b = io.BytesIO(); im.save(b, "JPEG", quality=82)
        return b.getvalue()
    return _cached(key, make)


STATIC_TYPES = {".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8", ".png": "image/png",
                ".svg": "image/svg+xml", ".html": "text/html; charset=utf-8", ".json": "application/json",
                ".woff2": "font/woff2", ".ico": "image/x-icon", ".jpg": "image/jpeg", ".webp": "image/webp"}


def static_file(rel):
    """Datei aus HERE/static; None bei Pfad-Traversal oder fehlender Datei."""
    base = os.path.realpath(os.path.join(HERE, "static"))
    p = os.path.realpath(os.path.join(base, *[x for x in unquote(rel).replace("\\", "/").split("/") if x]))
    try:
        if os.path.commonpath([p, base]) != base or not os.path.isfile(p):
            return None
    except ValueError:   # anderes Laufwerk
        return None
    ext = os.path.splitext(p)[1].lower()
    with open(p, "rb") as f:
        return f.read(), STATIC_TYPES.get(ext) or mimetypes.guess_type(p)[0] or "application/octet-stream"


def ref_search(data):
    """Suche mit Referenzbild: markierter Bereich als Objekt (CLIP) oder als Gesicht (SFace)."""
    from PIL import Image, ImageOps
    root = take_roots(data)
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
        if isinstance(body, (dict, list, tuple)):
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
        LAST_SEEN[0] = time.time()
        u = urlparse(self.path); q = parse_qs(u.query)
        if u.path == "/":
            return self.send(200, page(), "text/html; charset=utf-8")
        if u.path.startswith("/static/"):
            f = static_file(u.path[len("/static/"):])
            return self.send(200, f[0], f[1]) if f else self.send(404, {"error": "not found"})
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
            if u.path == "/api/autostart":
                return self.send(200, autostart.status())
            if u.path == "/api/sysinfo":
                return self.send(200, {"lines": sysinfo()})
            if u.path == "/api/status":
                st = {k: v for k, v in JOBS.get(q["job"][0], {}).items() if k != "result"}
                return self.send(200, st)
            if u.path == "/api/result":
                r = JOBS.get(q["job"][0], {}).get("result")
                return self.send(200, [] if r is None else r)
            if u.path == "/thumb":
                p = q["path"][0]
                if not allowed(p):
                    return self.send(403, {"error": "forbidden"})
                return self.send(200, thumb(p, int(q.get("size", ["220"])[0])), "image/jpeg")
            if u.path == "/facethumb":
                p = q["path"][0]
                if not allowed(p):
                    return self.send(403, {"error": "forbidden"})
                return self.send(200, facethumb(p, int(q.get("idx", ["0"])[0]), int(q.get("size", ["160"])[0])), "image/jpeg")
            if u.path == "/vthumb":
                p = q["path"][0]
                if not allowed(p):
                    return self.send(403, {"error": "forbidden"})
                return self.send(200, vthumb(p, int(q.get("size", ["320"])[0])), "image/jpeg")
        except (NotFound, FileNotFoundError) as e:
            return self.send(404, {"error": str(e)})
        except Exception as e:
            log.warning("Fehler bei %s (%s): %s: %s", u.path, q.get("path", [""])[0], type(e).__name__, e)
            return self.send(500, {"error": str(e)})
        self.send(404, {"error": "not found"})

    def do_POST(self):
        LAST_SEEN[0] = time.time()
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
            if u.path == "/api/indexinfo":
                rs = data.get("roots") or []
                return self.send(200, index().info([r for r in rs if isinstance(r, str)][:50]))
            if u.path == "/api/prefs":
                k = str(data.get("k", ""))
                if not k or len(k) > 64:
                    raise UserError("ungültige Einstellung")
                index().set_setting("ui:" + k, data.get("v"))
                return self.send(200, {})
            if u.path == "/api/autostart":
                st = autostart.status()
                if not st["supported"]:
                    raise UserError(st.get("reason", "nicht verfügbar"))
                return self.send(200, autostart.enable() if data.get("on") else autostart.disable())
            if u.path == "/api/index":
                root = take_roots(data)
                ok = start_job("index", lambda pr, stop: index().update(root, pr, stop))
                return self.send(200, {"started": ok})
            if u.path == "/api/search":
                root = take_roots(data)
                res = index().search(root, data["query"], int(data.get("limit", 3000)), float(data.get("min_score", 0.2)))
                return self.send(200, {"results": index().with_meta(root, res), "indexed": index().count(root)})
            if u.path == "/api/index_faces":
                root = take_roots(data)
                ok = start_job("faces", lambda pr, stop: index().update_faces(root, pr, stop))
                return self.send(200, {"started": ok})
            if u.path == "/api/list_images":
                root = take_roots(data)
                if not index().count_meta(root):
                    return self.send(200, {"need": "meta"})
                return self.send(200, {"results": index().list_images(root)})
            if u.path == "/api/index_meta":
                root = take_roots(data)
                ok = start_job("meta", lambda pr, stop: index().update_meta(root, pr, stop))
                return self.send(200, {"started": ok})
            if u.path == "/api/tags":
                root = take_roots(data)
                if not index().count(root):
                    return self.send(200, {"need": "index"})
                return self.send(200, {"tags": index().tags(root, float(data.get("min_prob", 0.30)))})
            if u.path == "/api/ref_search":
                return self.send(200, ref_search(data))
            if u.path == "/api/videos":
                root = take_roots(data)
                ok = start_job("videos", lambda pr, stop: core.find_videos(root, data.get("filter", ""), stop, pr))
                return self.send(200, {"started": ok})
            if u.path == "/api/copy":
                paths = [p for p in data["paths"] if allowed(p) and os.path.isfile(p)]
                dest = os.path.abspath(data["dest"])
                layout, rename, move = data.get("layout", "flat"), bool(data.get("rename")), bool(data.get("move"))
                heic = bool(data.get("heic_to_jpg"))
                if layout not in core.LAYOUTS:
                    raise UserError("Unbekannte Ordnerstruktur: " + str(layout))
                if dest in ROOTS:
                    return self.send(400, {"error": "Zielordner darf nicht der durchsuchte Ordner selbst sein"})

                def job(pr, stop):
                    moved = []
                    try:
                        n, errs = core.copy_files(paths, dest, pr, stop, layout, rename, move, index().date_of, moved, heic)
                        return {"copied": n, "errors": errs}
                    finally:
                        if moved:
                            index().forget(moved)
                ok = start_job("copy", job)
                return self.send(200, {"started": ok, "count": len(paths)})
            if u.path == "/api/duplicates":
                root = take_roots(data)
                mode = data.get("mode", "exact")
                if mode not in ("exact", "similar"):
                    raise UserError("Unbekannter Modus: " + str(mode))
                thr = float(data.get("threshold", 0.95))
                if mode == "similar" and not index().count(root):
                    raise UserError("Bitte zuerst die Bilder analysieren lassen")
                ok = start_job("dupes", lambda pr, stop: index().duplicates(root, mode, thr, pr, stop))
                return self.send(200, {"started": ok})
            if u.path == "/api/trash":
                done, errors = [], []
                for p in data.get("paths", []):
                    p = os.path.abspath(p)
                    if not allowed(p):
                        errors.append(f"{p}: nicht im gewählten Ordner")
                    elif not os.path.isfile(p):
                        errors.append(f"{p}: Datei nicht gefunden")
                    else:
                        try:
                            trash_file(p)
                            done.append(p)
                            log.info("In den Papierkorb verschoben: %s", p)
                        except Exception as e:
                            errors.append(f"{p}: {e}")
                            log.error("Papierkorb fehlgeschlagen: %s (%s: %s)", p, type(e).__name__, e)
                if done:
                    index().forget(done)
                return self.send(200, {"trashed": len(done), "trashed_paths": done, "errors": errors})
            if u.path in ("/api/open", "/api/reveal"):
                p = os.path.abspath(data["path"])
                if not allowed(p):
                    return self.send(403, {"error": "forbidden"})
                if not os.path.exists(p):
                    raise UserError("Datei nicht gefunden: " + p)
                (open_path if u.path == "/api/open" else reveal_path)(p)
                return self.send(200, {"ok": True})
            if u.path == "/api/people":
                root = take_roots(data)
                if not index().count_faces(root):
                    return self.send(200, {"need": "faces"})
                mp = max(1, int(data.get("min_photos", 2)))

                def job(pr, stop):
                    people, members = index().people(root, mp, pr, stop)
                    PEOPLE_MEMBERS.clear(); PEOPLE_MEMBERS.update(members)
                    return {"people": people}
                return self.send(200, {"started": start_job("people", job)})
            if u.path == "/api/person_name":
                p = os.path.abspath(data["path"]); idx = int(data.get("idx", 0)); name = str(data.get("name", "")).strip()
                if not allowed(p):
                    return self.send(403, {"error": "forbidden"})
                pid = next((k for k, m in PEOPLE_MEMBERS.items() if (p, idx) in m), None)
                index().set_person_name(p, idx, name, PEOPLE_MEMBERS.get(pid, ()))
                res = JOBS.get("people", {}).get("result")
                if res and pid is not None:   # gespeichertes Ergebnis aktuell halten
                    for person in res["people"]:
                        if person["id"] == pid:
                            person["name"] = name
                log.info("Person benannt: %s (%s #%d) -> %r", pid, p, idx, name)
                return self.send(200, {"ok": True})
            if u.path == "/api/stop":
                if data["job"] in STOPS: STOPS[data["job"]].set()
                return self.send(200, {})
        except UserError as e:
            return self.send(400, {"error": str(e)})
        except Exception as e:
            log.error("Fehler bei %s:\n%s", u.path, traceback.format_exc())
            return self.send(500, {"error": f"{type(e).__name__}: {e} (Details im Protokoll)"})
        self.send(404, {"error": "not found"})


LAST_SEEN = [time.time()]


def idle_watch(srv):
    """Beendet das Programm, wenn das App-Fenster seit 3 Minuten zu ist und nichts mehr läuft."""
    while True:
        time.sleep(30)
        busy = any(j.get("running") for j in JOBS.values())
        if not busy and time.time() - LAST_SEEN[0] > 180 and "--no-browser" not in sys.argv:
            log.info("Kein Fenster mehr offen – Programm wird beendet")
            os._exit(0)


def _browser_exe():
    import shutil as _sh
    cands = []
    if os.name == "nt":
        for env in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
            base = os.environ.get(env)
            if base:
                cands += [os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe"),
                          os.path.join(base, "Google", "Chrome", "Application", "chrome.exe")]
    elif sys.platform == "darwin":
        cands += ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                  "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"]
    else:
        cands += [_sh.which(n) or "" for n in ("google-chrome", "chromium", "chromium-browser", "microsoft-edge")]
    return next((c for c in cands if c and os.path.isfile(c)), None)


def open_window(url):
    """Eigenes App-Fenster (Edge/Chrome ohne Adressleiste); sonst normaler Browser-Tab."""
    exe = None if "--browser" in sys.argv else _browser_exe()
    if exe:
        try:
            import subprocess
            prof = os.path.join(core.DATA_DIR, "fenster")
            subprocess.Popen([exe, f"--app={url}", "--window-size=1440,920", f"--user-data-dir={prof}",
                              "--no-first-run", "--no-default-browser-check"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            log.info("App-Fenster geöffnet mit %s", exe)
            return
        except Exception as e:
            log.warning("App-Fenster ging nicht (%s) – öffne Browser-Tab", e)
    webbrowser.open(url)


def main():
    _setup_logging()
    for l in sysinfo():
        log.info(l)
    check_drive()
    log_index_info()
    port = int(sys.argv[sys.argv.index("--port") + 1]) if "--port" in sys.argv else 0
    srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    url = f"http://127.0.0.1:{srv.server_port}/"
    log.info("Oberfläche erreichbar unter %s", url)
    print("Bildsucher läuft:", url, flush=True)
    print("Dieses Fenster offen lassen. Zum Beenden einfach schließen.", flush=True)
    if "--no-browser" not in sys.argv:
        open_window(url)
    threading.Thread(target=idle_watch, args=(srv,), daemon=True).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
