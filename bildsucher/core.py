"""Kernlogik: Dateisuche, Bild-Index (CLIP), Kopieren. Keine GUI-Abhängigkeiten."""
import os, sqlite3, threading, shutil, time, logging, json
import meta as metamod
from concurrent.futures import ThreadPoolExecutor

log = logging.getLogger("bildsucher")

IMAGE_EXT = {".jpg", ".jpeg", ".jpe", ".png", ".gif", ".bmp", ".tif", ".tiff", ".webp",
             ".heic", ".heif", ".avif", ".ico", ".jfif", ".ppm", ".pgm", ".tga", ".dib"}
VIDEO_EXT = {".mp4", ".mkv", ".avi", ".mov", ".wmv", ".flv", ".webm", ".m4v", ".mpg", ".mpeg",
             ".m2ts", ".mts", ".ts", ".3gp", ".3g2", ".vob", ".ogv", ".divx", ".asf", ".rm",
             ".rmvb", ".f4v", ".mxf", ".qt"}
SKIP_DIRS = {"$recycle.bin", "system volume information", ".trashes", ".spotlight-v100",
             ".fseventsd", ".trash", "lost+found", "__macosx"}
import sys
if getattr(sys, "frozen", False):
    # Portable .exe: alles (Index, Vorschaubilder, KI-Modelle) im Ordner "daten" neben der exe
    DATA_DIR = os.path.join(os.path.dirname(sys.executable), "daten")
    os.environ.setdefault("HF_HOME", os.path.join(DATA_DIR, "modelle"))
    if os.path.isdir(os.path.join(DATA_DIR, "modelle", "hub")) or os.path.isdir(os.path.join(DATA_DIR, "modelle", "clip-ViT-B-32")):
        # Modelle liegen bei: nie ins Internet gehen (Firmen-Firewalls lassen sonst alles hängen)
        os.environ.setdefault("HF_HUB_OFFLINE", "1")
else:
    DATA_DIR = os.path.join(os.path.expanduser("~"), ".bildsucher")
DB_PATH = os.path.join(DATA_DIR, "index.db")


def walk_files(root, exts, stop=None):
    """Liefert (pfad, größe, mtime) aller Dateien mit passender Endung (ein oder mehrere Ordner)."""
    for r in _roots(root):
        yield from _walk_one(r, exts, stop)  # mit Endtrenner: "E:\\" bleibt Laufwerkswurzel


def _walk_one(root, exts, stop):
    for dp, dns, fns in os.walk(root, onerror=lambda e: log.warning("Ordner nicht lesbar: %s", e)):
        if stop and stop.is_set():
            return
        dns[:] = [d for d in dns if d.lower() not in SKIP_DIRS]
        for fn in fns:
            if fn.startswith("._"):
                continue
            if os.path.splitext(fn)[1].lower() in exts:
                p = os.path.join(dp, fn)
                try:
                    st = os.stat(p)
                except OSError:
                    continue
                yield p, st.st_size, st.st_mtime


def _model_path(name):
    """Mitgelieferter Modellordner (daten/modelle/<name>) oder Name für den Download."""
    local = os.path.join(DATA_DIR, "modelle", name)
    return local if os.path.isfile(os.path.join(local, "modules.json")) else name


class Embedder:
    """CLIP: Bilder mit clip-ViT-B-32, Text (auch Deutsch) mit der multilingualen Variante."""
    def __init__(self):
        self._img = self._txt = None

    def _load(self):
        if self._img is None:
            t = time.time()
            log.info("Lade KI-Modelle: %s | %s", _model_path("clip-ViT-B-32"), _model_path("clip-ViT-B-32-multilingual-v1"))
            from sentence_transformers import SentenceTransformer
            self._img = SentenceTransformer(_model_path("clip-ViT-B-32"))
            self._txt = SentenceTransformer(_model_path("clip-ViT-B-32-multilingual-v1"))
            import torch
            log.info("KI-Modelle geladen in %.1f s (torch %s, %d CPU-Threads, GPU: %s)", time.time() - t,
                     torch.__version__, torch.get_num_threads(), torch.cuda.is_available())

    def images(self, pil_images):
        self._load()
        return self._img.encode(pil_images, batch_size=len(pil_images), convert_to_numpy=True,
                                normalize_embeddings=True, show_progress_bar=False)

    def text(self, q):
        self._load()
        return self._txt.encode([q], convert_to_numpy=True, normalize_embeddings=True)[0]


def load_for_embedding(path):
    from PIL import Image
    try:
        im = Image.open(path)
        im.draft("RGB", (448, 448))  # JPEG: schnelles Teil-Dekodieren
        im = im.convert("RGB")
        im.thumbnail((448, 448))
        return im
    except Exception as e:
        log.warning("Bild nicht lesbar, übersprungen: %s (%s: %s)", path, type(e).__name__, e)
        return None


FACE_MODELS = {
    "yunet.onnx": "face_detection_yunet/face_detection_yunet_2023mar.onnx",
    "sface.onnx": "face_recognition_sface/face_recognition_sface_2021dec.onnx",
}


def _face_model_dir():
    """Mitgelieferte Modelle (exe/Programmordner) oder einmaliger Download nach DATA_DIR."""
    for d in (os.path.join(getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__))), "gesichtsmodelle"),
              os.path.join(DATA_DIR, "gesichtsmodelle")):
        if all(os.path.isfile(os.path.join(d, f)) for f in FACE_MODELS):
            return d
    import urllib.request
    d = os.path.join(DATA_DIR, "gesichtsmodelle")
    log.warning("Gesichtsmodelle nicht mitgeliefert – lade sie herunter nach %s", d)
    os.makedirs(d, exist_ok=True)
    for f, u in FACE_MODELS.items():
        urllib.request.urlretrieve("https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/" + u,
                                   os.path.join(d, f))
    return d


class FaceModel:
    """Gesichter finden (YuNet) und als 128er-Vektor beschreiben (SFace). Ähnlichkeit ~0,36+ = gleiche Person."""
    def __init__(self):
        import cv2
        self.cv2 = cv2
        d = _face_model_dir()
        log.info("Lade Gesichtserkennung aus %s (OpenCV %s)", d, cv2.__version__)
        self.det = cv2.FaceDetectorYN.create(os.path.join(d, "yunet.onnx"), "", (320, 320), 0.8, 0.3, 5000)
        self.rec = cv2.FaceRecognizerSF.create(os.path.join(d, "sface.onnx"), "")
        self.lock = threading.Lock()  # OpenCV-Netze sind nicht threadsicher

    def detect(self, bgr):
        with self.lock:
            self.det.setInputSize((bgr.shape[1], bgr.shape[0]))
            _, f = self.det.detect(bgr)
        return [] if f is None else list(f)

    def vector(self, bgr, face):
        import numpy as np
        with self.lock:
            v = self.rec.feature(self.rec.alignCrop(bgr, face)).flatten().astype("float32")
        return v / (np.linalg.norm(v) + 1e-9)

    def all_vectors(self, bgr):
        import numpy as np
        fs = [f for f in self.detect(bgr) if min(f[2], f[3]) >= 24]  # winzige Gesichter sind unzuverlässig
        return b"".join(self.vector(bgr, f).tobytes() for f in fs) if fs else b""  # kein Gesicht: leerer Eintrag, wird bei der Suche übersprungen

    def face_in_region(self, bgr, rect):
        """Gesicht im markierten Bereich (x,y,w,h); ohne Rahmen das größte Gesicht im Bild."""
        fs = self.detect(bgr)
        if rect:
            x, y, w, h = rect
            inside = [f for f in fs if x <= f[0] + f[2] / 2 <= x + w and y <= f[1] + f[3] / 2 <= y + h]
            if not inside:  # Gesicht evtl. zu klein: Ausschnitt vergrößert erneut prüfen
                import numpy as np
                crop = bgr[int(y):int(y + h), int(x):int(x + w)]
                if crop.size:
                    sc = max(1.0, 640 / max(crop.shape[:2]))
                    crop = self.cv2.resize(crop, None, fx=sc, fy=sc)
                    cf = self.detect(crop)
                    if cf:
                        f = max(cf, key=lambda f: f[2] * f[3])
                        return self.vector(crop, f)
                return None
            fs = inside
        return self.vector(bgr, max(fs, key=lambda f: f[2] * f[3])) if fs else None


_FM = None


def faces():
    global _FM
    if _FM is None:
        _FM = FaceModel()
    return _FM


def pil_to_bgr(im, max_side=1280):
    import numpy as np
    from PIL import ImageOps
    im = ImageOps.exif_transpose(im).convert("RGB")
    im.thumbnail((max_side, max_side))
    return np.ascontiguousarray(np.asarray(im)[:, :, ::-1])


def load_for_faces(path):
    from PIL import Image
    try:
        im = Image.open(path)
        im.draft("RGB", (1600, 1600))
        return pil_to_bgr(im)
    except Exception as e:
        log.warning("Bild nicht lesbar, übersprungen: %s (%s: %s)", path, type(e).__name__, e)
        return None


class Index:
    def __init__(self, embedder, db_path=DB_PATH):
        import numpy as np
        self.np = np
        self.emb = embedder
        os.makedirs(os.path.dirname(db_path), exist_ok=True)
        self.db = sqlite3.connect(db_path, check_same_thread=False)
        self.db.create_function("inroots", 2, _inroots, deterministic=True)
        self.lock = threading.Lock()
        with self.lock:
            self.db.execute("CREATE TABLE IF NOT EXISTS img(path TEXT PRIMARY KEY, size INT, mtime REAL, v BLOB)")
            self.db.execute("CREATE TABLE IF NOT EXISTS face(path TEXT PRIMARY KEY, size INT, mtime REAL, v BLOB)")
            self.db.execute("CREATE TABLE IF NOT EXISTS meta(path TEXT PRIMARY KEY, size INT, mtime REAL, v BLOB)")
            self.db.commit()

    def _load_with_progress(self, progress, found):
        """Lädt das Modell; ein Download (~1,1 GB) wird über die wachsende Cache-Größe als Fortschritt gemeldet."""
        try:
            from huggingface_hub.constants import HF_HUB_CACHE
        except Exception:
            HF_HUB_CACHE = None
        size = lambda: sum(os.path.getsize(os.path.join(dp, f)) for dp, _, fs in os.walk(HF_HUB_CACHE or "")
                           for f in fs if os.path.isfile(os.path.join(dp, f)))
        start = size() if HF_HUB_CACHE else 0
        done_ev = threading.Event()

        def watch():
            while not done_ev.wait(1):
                mb = (size() - start) // 1048576
                if mb > 5:
                    progress(phase="Lade KI-Modell herunter (einmalig) …", done=min(mb, 1150), total=1150,
                             unit="MB", found=found)
        progress(phase="Lade KI-Modell …", done=0, total=0, unit="", found=found)
        threading.Thread(target=watch, daemon=True).start()
        try:
            self.emb._load()
        finally:
            done_ev.set()

    def _sync(self, root, table, progress, stop, label, load, encode, before=None, B=32):
        """Gemeinsamer Ablauf für Bild- und Gesichtsindex: nur neue/geänderte Dateien werden bearbeitet."""
        progress(phase="Suche Bilder auf dem Laufwerk …", done=0, total=0, unit="", rate=0)
        log.info("[%s] Durchsuche %s nach Bildern …", table, root)
        t_scan = time.time()
        files = list(walk_files(root, IMAGE_EXT, stop))
        log.info("[%s] %d Bilddateien gefunden in %.1f s", table, len(files), time.time() - t_scan)
        with self.lock:
            known = {r[0]: (r[1], r[2]) for r in
                     self.db.execute(f"SELECT path,size,mtime FROM {table} WHERE inroots(path, ?)",
                                     (_roots_json(root),))}
        todo = [f for f in files if known.get(f[0]) != (f[1], f[2])]
        present = {f[0] for f in files}
        gone = [p for p in known if p not in present]
        if gone:
            with self.lock:
                self.db.executemany(f"DELETE FROM {table} WHERE path=?", [(p,) for p in gone])
                self.db.commit()
        total, done = len(todo), 0
        log.info("[%s] Schon im Index: %d, neu/geändert: %d, nicht mehr vorhanden (entfernt): %d",
                 table, len(files) - total, total, len(gone))
        if total and before:
            before(len(files))
        progress(phase=label, done=0, total=total, found=len(files), unit="")
        t0, bad_n, last_log = time.time(), 0, time.time()
        with ThreadPoolExecutor(max_workers=min(8, os.cpu_count() or 4)) as ex:
            for i in range(0, total, B):
                if stop.is_set():
                    break
                chunk = todo[i:i + B]
                ims = list(ex.map(lambda f: load(f[0]), chunk))
                ok = [(f, im) for f, im in zip(chunk, ims) if im is not None]
                bad_n += len(chunk) - len(ok)
                vals = encode([im for _, im in ok]) if ok else []
                rows = [(f[0], f[1], f[2], v) for (f, _), v in zip(ok, vals)]
                # Defekte Bilder merken (leerer Eintrag), damit sie nicht jedes Mal neu versucht werden
                rows += [(f[0], f[1], f[2], b"") for f, im in zip(chunk, ims) if im is None]
                with self.lock:
                    self.db.executemany(f"INSERT OR REPLACE INTO {table} VALUES(?,?,?,?)", rows)
                    self.db.commit()
                done += len(chunk)
                rate = done / max(time.time() - t0, 1e-6)
                progress(done=done, total=total, rate=round(rate, 1), eta=int((total - done) / rate))
                if time.time() - last_log > 30:
                    last_log = time.time()
                    log.info("[%s] %d / %d (%.1f Bilder/s, noch ca. %d Min, nicht lesbar bisher: %d)",
                             table, done, total, rate, (total - done) / rate / 60, bad_n)
        if stop.is_set():
            log.warning("[%s] Abgebrochen bei %d / %d – Fortschritt ist gespeichert", table, done, total)
        log.info("[%s] Fertig: %d bearbeitet, davon nicht lesbar: %d, Dauer %.1f Min",
                 table, done, bad_n, (time.time() - t0) / 60)
        progress(phase="Fertig", unit="", done=done, total=total, found=len(files))

    def update_meta(self, root, progress, stop):
        """Aufnahmedatum, Kamera, Titel aller Bilder (schnell, nur Dateikopf wird gelesen)."""
        self._sync(root, "meta", progress, stop, "Lese Aufnahmedaten (EXIF) …", metamod.read_image_meta,
                   lambda ms: [json.dumps(m, ensure_ascii=False).encode() for m in ms], B=64)

    def meta_map(self, root):
        with self.lock:
            rows = self.db.execute("SELECT path,size,v FROM meta WHERE inroots(path, ?) AND length(v)>0",
                                   (_roots_json(root),)).fetchall()
        out = {}
        for p, size, v in rows:
            try:
                m = json.loads(v); m["size"] = size; out[p] = m
            except ValueError:
                pass
        return out

    def with_meta(self, root, results):
        mm = self.meta_map(root)
        for r in results:
            r.update(mm.get(r["path"]) or metamod.read_image_meta(r["path"]))
        return results

    def list_images(self, root):
        return [dict(path=p, **m) for p, m in self.meta_map(root).items()]

    def count_meta(self, root):
        with self.lock:
            return self.db.execute("SELECT COUNT(*) FROM meta WHERE inroots(path, ?)",
                                   (_roots_json(root),)).fetchone()[0]

    def update(self, root, progress, stop):
        """Erst Metadaten (schnell), dann Bild-Index (CLIP) für alle Bilder unterhalb von root."""
        self.update_meta(root, progress, stop)
        if stop.is_set():
            return
        self._sync(root, "img", progress, stop, "Analysiere Bilder (erster Lauf kann dauern)",
                   load_for_embedding,
                   lambda ims: [v.tobytes() for v in self.emb.images(ims).astype("float32")],
                   before=lambda n: self._load_with_progress(progress, n))

    def update_faces(self, root, progress, stop):
        """Gesichts-Index: pro Bild alle gefundenen Gesichter als 128er-Vektoren (leer = kein Gesicht)."""
        fm = faces()
        self._sync(root, "face", progress, stop, "Analysiere Gesichter (einmalig, kann dauern)",
                   load_for_faces, lambda ims: [fm.all_vectors(im) for im in ims], B=16)

    def _search_vec(self, root, table, q, limit, min_score, per_face=False):
        np = self.np
        with self.lock:
            rows = self.db.execute(f"SELECT path,v FROM {table} WHERE inroots(path, ?) AND length(v)>0",
                                   (_roots_json(root),)).fetchall()
        if not rows:
            log.warning("Suche in %s: keine analysierten Bilder (%s) im Index", root, table)
            return []
        q = q.astype("float32")
        if per_face:  # bester Treffer unter allen Gesichtern eines Bildes
            s = np.array([float((np.frombuffer(v, dtype="float32").reshape(-1, 128) @ q).max()) for _, v in rows])
        else:
            s = np.vstack([np.frombuffer(v, dtype="float32") for _, v in rows]) @ q
        order = np.argsort(-s)[:limit]
        res = [{"path": rows[i][0], "score": float(s[i])} for i in order if s[i] >= min_score]
        log.info("Suche (%s): %d Bilder verglichen, bester Wert %.3f, %d Treffer ab Schwelle %.2f",
                 table, len(rows), float(s.max()), len(res), min_score)
        return res

    def search_image(self, root, pil_crop, limit=300, min_score=0.6):
        return self._search_vec(root, "img", self.emb.images([pil_crop])[0], limit, min_score)

    def search_face(self, root, face_vec, limit=300, min_score=0.36):
        return self._search_vec(root, "face", face_vec, limit, min_score, per_face=True)

    def count_faces(self, root):
        with self.lock:
            return self.db.execute("SELECT COUNT(*) FROM face WHERE inroots(path, ?)",
                                   (_roots_json(root),)).fetchone()[0]

    def search(self, root, query, limit=200, min_score=0.20):
        return self._search_vec(root, "img", self.emb.text(query), limit, min_score)

    def count(self, root):
        with self.lock:
            return self.db.execute("SELECT COUNT(*) FROM img WHERE inroots(path, ?)",
                                   (_roots_json(root),)).fetchone()[0]


def _roots(root):
    """Ein Ordner oder eine Liste von Ordnern -> bereinigte Liste (Unterordner eines gewählten Ordners entfallen)."""
    rs = [root] if isinstance(root, str) else list(root or [])
    rs = sorted({os.path.join(os.path.abspath(r), "") for r in rs if r}, key=len)
    out = []
    for r in rs:
        if not any(r.startswith(o) for o in out):
            out.append(r)
    return out


def _roots_json(root):
    return json.dumps(_roots(root))


_PREFIX_CACHE = {}


def _inroots(path, roots_json):
    pre = _PREFIX_CACHE.get(roots_json)
    if pre is None:
        pre = _PREFIX_CACHE[roots_json] = tuple(json.loads(roots_json))
    return 1 if path and path.startswith(pre) else 0


def find_videos(root, name_filter, stop, progress=lambda **k: None):
    out = []
    q = (name_filter or "").lower().strip()
    t = time.time()
    log.info("Suche Videos in %s (Filter: %r) …", root, q)
    for p, size, mt in walk_files(root, VIDEO_EXT, stop):
        if q and q not in p.lower():
            continue
        out.append(dict({"path": p, "size": size, "mtime": mt}, **metamod.read_video_meta(p)))
        if len(out) % 50 == 0:
            progress(found=len(out))
    out.sort(key=lambda x: x["date"], reverse=True)
    log.info("%d Videos gefunden (%.1f GB) in %.1f s", len(out), sum(x["size"] for x in out) / 1e9, time.time() - t)
    return out


def copy_files(paths, dest, progress, stop):
    """Kopiert Dateien nach dest; bei Namenskonflikt wird (2), (3) … angehängt. Originale bleiben unverändert."""
    log.info("Kopiere %d Dateien nach %s", len(paths), dest)
    os.makedirs(dest, exist_ok=True)
    errors, copied = [], 0
    for i, src in enumerate(paths):
        if stop.is_set():
            break
        base, ext = os.path.splitext(os.path.basename(src))
        target, n = os.path.join(dest, base + ext), 2
        while os.path.exists(target):
            target = os.path.join(dest, f"{base} ({n}){ext}")
            n += 1
        try:
            shutil.copy2(src, target)
            copied += 1
        except Exception as e:
            errors.append(f"{src}: {e}")
            log.error("Kopieren fehlgeschlagen: %s -> %s (%s: %s)", src, target, type(e).__name__, e)
        progress(done=i + 1, total=len(paths), copied=copied, errors=errors)
    log.info("Kopieren fertig: %d kopiert, %d Fehler", copied, len(errors))
    return copied, errors
