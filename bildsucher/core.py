"""Kernlogik: Dateisuche, Bild-Index (CLIP), Kopieren. Keine GUI-Abhängigkeiten."""
import os, sqlite3, threading, shutil, time, logging, json, hashlib
import meta as metamod
from concurrent.futures import ThreadPoolExecutor

log = logging.getLogger("bildsucher")

# HEIC/HEIF (iPhone) und AVIF für Pillow freischalten
try:
    import pillow_heif
    pillow_heif.register_heif_opener()
    if hasattr(pillow_heif, "register_avif_opener"):
        pillow_heif.register_avif_opener()
except Exception as _e:  # ohne pillow-heif werden HEIC-Fotos übersprungen
    log.warning("HEIC-Unterstützung nicht verfügbar: %s", _e)

HEIC_EXT = {".heic", ".heif", ".avif"}


def convert_to_jpg(src, target):
    """HEIC/AVIF -> JPEG (Qualität 92), EXIF bleibt erhalten, Ausrichtung wird übernommen."""
    from PIL import Image, ImageOps
    with Image.open(src) as im:
        exif = im.getexif()
        out = ImageOps.exif_transpose(im).convert("RGB")
        if exif:
            exif[0x0112] = 1  # Ausrichtung ist jetzt in den Pixeln
        out.save(target, "JPEG", quality=92, exif=exif.tobytes() if exif else b"")

IMAGE_EXT = {".jpg", ".jpeg", ".jpe", ".png", ".gif", ".bmp", ".tif", ".tiff", ".webp",
             ".heic", ".heif", ".avif", ".ico", ".jfif", ".ppm", ".pgm", ".tga", ".dib"}
VIDEO_EXT = {".mp4", ".mkv", ".avi", ".mov", ".wmv", ".flv", ".webm", ".m4v", ".mpg", ".mpeg",
             ".m2ts", ".mts", ".ts", ".3gp", ".3g2", ".vob", ".ogv", ".divx", ".asf", ".rm",
             ".rmvb", ".f4v", ".mxf", ".qt"}
SKIP_DIRS = {"$recycle.bin", "system volume information", ".trashes", ".spotlight-v100",
             ".fseventsd", ".trash", "lost+found", "__macosx"}
# Ordner mit Programm-Grafiken (Icons, Buttons) statt Fotos: werden nicht durchsucht
JUNK_DIR_SUFFIX = (".app", ".framework", ".bundle", ".xcassets", ".lproj", ".plugin", ".appex", ".kext", ".imageset")
JUNK_DIRS = {"node_modules", "site-packages", ".git", "__pycache__", ".cache", "program files", "program files (x86)",
             "programdata", "$windows.~bt", "$windows.~ws", "windows.old"}


JUNK_FILTER = True   # leere/einfarbige Grafiken überspringen bzw. aus Treffern nehmen (Tests schalten es ab)


def is_junk_dir(name):
    n = name.lower()
    return n in JUNK_DIRS or n in SKIP_DIRS or n.endswith(JUNK_DIR_SUFFIX)


def is_junk_path(path):
    parts = path.replace("\\", "/").split("/")[:-1]
    return any(is_junk_dir(p) for p in parts if p)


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
        dns[:] = [d for d in dns if not is_junk_dir(d)]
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

    def texts(self, qs):
        self._load()
        return self._txt.encode(list(qs), convert_to_numpy=True, normalize_embeddings=True)

    def query(self, q):
        """Suchtext -> Vektor. Das Sprachmodell unterscheidet Groß/Klein ("katze" trifft deutlich schlechter als
        "Katze"); deshalb Wortanfänge groß und Mittel mit "ein Foto von …" (gemessen: klarere Trennung)."""
        import numpy as np
        c = " ".join(w[:1].upper() + w[1:] for w in q.split())
        v = self.texts([c, "ein Foto von " + c]).astype("float32").mean(0)
        return v / (np.linalg.norm(v) or 1)


def load_for_embedding(path):
    from PIL import Image
    try:
        im = Image.open(path)
        if JUNK_FILTER and min(im.size) < 32:      # Icons, Linien, Buttons: kein Foto
            log.debug("Zu klein, übersprungen: %s %s", path, im.size)
            return None
        im.draft("RGB", (448, 448))  # JPEG: schnelles Teil-Dekodieren
        im = im.convert("RGB")
        im.thumbnail((448, 448))
        from PIL import ImageStat
        if JUNK_FILTER and max(ImageStat.Stat(im).stddev) < 3:   # einfarbige Fläche
            log.debug("Einfarbig, übersprungen: %s", path)
            return None
        return im
    except Exception as e:
        log.warning("Bild nicht lesbar, übersprungen: %s (%s: %s)", path, type(e).__name__, e)
        return None


FACE_W = 132   # pro Gesicht: 4 Werte Rahmen + 128 Werte Vektor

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


# Automatische Schlagwörter: (Schlüssel, Anzeige, Symbol, Beschreibung für die KI)
CATEGORIES = [
    ("strand", "Strand & Meer", "🏖", "ein Urlaubsfoto vom Strand und Meer"),
    ("berge", "Berge", "⛰", "ein Foto von Bergen und Gebirge"),
    ("schnee", "Schnee & Winter", "❄", "ein Foto mit Schnee im Winter"),
    ("wald", "Wald & Natur", "🌲", "ein Foto von einem Wald und Natur"),
    ("sonnenuntergang", "Sonnenuntergang", "🌅", "ein Foto von einem Sonnenuntergang"),
    ("stadt", "Stadt", "🏙", "ein Foto von einer Stadt mit Straßen und Häusern"),
    ("gebaeude", "Gebäude & Sehenswürdigkeiten", "🏛", "ein Foto von einem berühmten Gebäude oder einer Kirche"),
    ("essen", "Essen", "🍽", "ein Foto von Essen auf einem Teller"),
    ("geburtstag", "Geburtstag & Torte", "🎂", "ein Foto von einer Geburtstagstorte mit Kerzen"),
    ("hochzeit", "Hochzeit", "💍", "ein Hochzeitsfoto mit Braut im weißen Kleid"),
    ("feier", "Party & Feier", "🎉", "ein Foto von einer Party mit feiernden Menschen"),
    ("weihnachten", "Weihnachten", "🎄", "ein Foto von Weihnachten mit Weihnachtsbaum"),
    ("hund", "Hunde", "🐕", "ein Foto von einem Hund"),
    ("katze", "Katzen", "🐈", "ein Foto von einer Katze"),
    ("pferd", "Pferde", "🐎", "ein Foto von einem Pferd"),
    ("voegel", "Vögel", "🐦", "ein Foto von einem Vogel"),
    ("tiere", "Andere Tiere", "🦁", "ein Foto von wilden Tieren im Zoo"),
    ("blumen", "Blumen & Garten", "🌷", "ein Foto von Blumen im Garten"),
    ("baby", "Babys", "👶", "ein Foto von einem Baby"),
    ("kinder", "Kinder", "🧒", "ein Foto von spielenden Kindern"),
    ("gruppe", "Gruppenfotos", "👨‍👩‍👧", "ein Gruppenfoto von vielen Menschen"),
    ("portraet", "Porträts & Selfies", "🤳", "ein Porträtfoto oder Selfie von einer Person"),
    ("auto", "Autos", "🚗", "ein Foto von einem Auto"),
    ("motorrad", "Motorräder", "🏍", "ein Foto von einem Motorrad"),
    ("flugzeug", "Flugzeuge & Flughafen", "✈", "ein Foto von einem Flugzeug"),
    ("schiff", "Boote & Schiffe", "⛵", "ein Foto von einem Boot oder Schiff auf dem Wasser"),
    ("zug", "Züge", "🚆", "ein Foto von einem Zug"),
    ("fahrrad", "Fahrrad", "🚲", "ein Foto von einem Fahrrad"),
    ("sport", "Sport", "⚽", "ein Foto von Sport und Fußball"),
    ("schwimmen", "Pool & Schwimmen", "🏊", "ein Foto von einem Schwimmbad"),
    ("konzert", "Konzerte", "🎸", "ein Foto von einem Konzert auf einer Bühne"),
    ("nacht", "Nacht & Lichter", "🌃", "ein Foto bei Nacht mit Lichtern"),
    ("feuerwerk", "Feuerwerk", "🎆", "ein Foto von einem Feuerwerk"),
    ("innen", "Wohnung & Innenräume", "🛋", "ein Foto von einem Wohnzimmer oder einer Küche"),
    ("dokument", "Dokumente & Text", "📄", "ein Foto von einem Dokument oder Papier mit Text"),
    ("screenshot", "Screenshots", "📱", "ein Screenshot von einem Handy oder Computer"),
    ("kunst", "Kunst & Grafiken", "🎨", "ein Gemälde oder eine Zeichnung"),
    ("camping", "Camping", "⛺", "ein Foto von einem Zelt beim Camping"),
]
NULL_PROMPTS = ["ein Foto", "ein Bild", "ein unscharfes Foto"]  # fangen Bilder ohne klare Kategorie ab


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
        """Pro Gesicht 132 float32: Box [x,y,w,h] (0..1 des Bildes) + 128er-Vektor. Kein Gesicht: leerer Blob."""
        import numpy as np
        H, W = bgr.shape[:2]
        fs = [f for f in self.detect(bgr) if min(f[2], f[3]) >= 24]  # winzige Gesichter sind unzuverlässig
        rows = []
        for f in fs:
            box = np.clip(np.array([f[0] / W, f[1] / H, f[2] / W, f[3] / H], dtype="float32"), 0, 1)
            rows.append(np.concatenate([box, self.vector(bgr, f)]).astype("float32"))
        return np.concatenate(rows).tobytes() if rows else b""  # leer: wird bei der Suche übersprungen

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
        self.db_path = os.path.abspath(db_path)
        self.db = sqlite3.connect(db_path, check_same_thread=False)
        self.db.create_function("inroots", 2, _inroots, deterministic=True)
        self.lock = threading.Lock()
        with self.lock:
            self.db.execute("CREATE TABLE IF NOT EXISTS img(path TEXT PRIMARY KEY, size INT, mtime REAL, v BLOB)")
            self.db.execute("CREATE TABLE IF NOT EXISTS face2(path TEXT PRIMARY KEY, size INT, mtime REAL, v BLOB)")
            self.db.execute("CREATE TABLE IF NOT EXISTS meta2(path TEXT PRIMARY KEY, size INT, mtime REAL, v BLOB)")
            self.db.execute("CREATE TABLE IF NOT EXISTS person_names(name TEXT, path TEXT, idx INT, PRIMARY KEY(path, idx))")
            self.db.execute("CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY, v TEXT)")
            # alte Tabellen (ohne GPS bzw. ohne Gesichtsposition) werden nicht mehr gebraucht
            for old in ("meta", "face"):
                self.db.execute(f"DROP TABLE IF EXISTS {old}")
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

    # ---------- Einstellungen und Laufwerkswechsel (portable Nutzung auf externer Festplatte) ----------
    def get_setting(self, k, default=None):
        with self.lock:
            r = self.db.execute("SELECT v FROM settings WHERE k=?", (k,)).fetchone()
        return json.loads(r[0]) if r else default

    def set_setting(self, k, v):
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (k, json.dumps(v, ensure_ascii=False)))
            self.db.commit()

    def prefs(self):
        """Einstellungen der Oberfläche (Ordnerauswahl, gespeicherte Suchen, Zoom …)."""
        with self.lock:
            rows = self.db.execute("SELECT k,v FROM settings WHERE k LIKE 'ui:%'").fetchall()
        return {k[3:]: json.loads(v) for k, v in rows}

    def relocate(self, old, new):
        """Alle gespeicherten Pfade mit Präfix old (z. B. 'E:\\') auf new ('F:\\') umschreiben.
        Wird gebraucht, wenn die externe Festplatte an einem anderen PC einen anderen Laufwerksbuchstaben hat."""
        n = len(old)
        total = 0
        with self.lock:
            for table in ("img", "face2", "meta2", "person_names"):
                c = self.db.execute(f"UPDATE OR REPLACE {table} SET path = ? || substr(path, ?) "
                                    f"WHERE upper(substr(path, 1, ?)) = upper(?)", (new, n + 1, n, old))
                total += c.rowcount
            rows = self.db.execute("SELECT k,v FROM settings WHERE k LIKE 'ui:%'").fetchall()

            def fix(x):
                if isinstance(x, str):
                    return new + x[n:] if x[:n].upper() == old.upper() else x
                if isinstance(x, list):
                    return [fix(y) for y in x]
                if isinstance(x, dict):
                    return {k: fix(y) for k, y in x.items()}
                return x
            for k, v in rows:
                self.db.execute("UPDATE settings SET v=? WHERE k=?", (json.dumps(fix(json.loads(v)), ensure_ascii=False), k))
            self.db.commit()
        log.info("Laufwerkswechsel %s -> %s: %d Index-Einträge angepasst", old, new, total)
        return total

    def info(self, roots=()):
        """Was steht im Index? Für die Anzeige in der Oberfläche (Transparenz)."""
        out = {"db": self.db_path, "size": os.path.getsize(self.db_path) if os.path.exists(self.db_path) else 0}
        with self.lock:
            for key, table in (("img", "img"), ("meta", "meta2"), ("faces", "face2")):
                out[key] = self.db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            out["roots"] = []
            for r in roots or []:
                if not isinstance(r, str) or not r:
                    continue
                rj = _roots_json(r)
                out["roots"].append({"root": r, **{key: self.db.execute(
                    f"SELECT COUNT(*) FROM {table} WHERE inroots(path, ?)", (rj,)).fetchone()[0]
                    for key, table in (("img", "img"), ("meta", "meta2"), ("faces", "face2"))}})
        return out

    def _sync(self, root, table, progress, stop, label, load, encode, before=None, B=32):
        """Gemeinsamer Ablauf für Bild- und Gesichtsindex: nur neue/geänderte Dateien werden bearbeitet."""
        progress(phase="Suche Bilder auf dem Laufwerk …", done=0, total=0, unit="", rate=0, found=0, known=None)
        log.info("[%s] Durchsuche %s nach Bildern …", table, root)
        t_scan = time.time()
        files, t_prog = [], time.time()
        for f in walk_files(root, IMAGE_EXT, stop):
            files.append(f)
            if time.time() - t_prog > 0.5:
                t_prog = time.time()
                progress(phase="Suche Bilder auf dem Laufwerk …", found=len(files))
        log.info("[%s] %d Bilddateien gefunden in %.1f s", table, len(files), time.time() - t_scan)
        with self.lock:
            known = {r[0]: (r[1], r[2]) for r in
                     self.db.execute(f"SELECT path,size,mtime FROM {table} WHERE inroots(path, ?)",
                                     (_roots_json(root),))}
        todo = [f for f in files if known.get(f[0]) != (f[1], f[2])]
        present = {f[0] for f in files}
        # Nur in Ordnern aufräumen, die noch erreichbar sind: wird die Festplatte während der Suche
        # abgezogen, darf der Index nicht gelöscht werden.
        alive = tuple(r for r in _roots(root) if os.path.isdir(r))
        gone = [p for p in known if p not in present and p.startswith(alive)] if alive else []
        if gone:
            with self.lock:
                self.db.executemany(f"DELETE FROM {table} WHERE path=?", [(p,) for p in gone])
                self.db.commit()
        total, done = len(todo), 0
        log.info("[%s] Schon im Index: %d, neu/geändert: %d, nicht mehr vorhanden (entfernt): %d",
                 table, len(files) - total, total, len(gone))
        if total and before:
            before(len(files))
        progress(phase=label, done=0, total=total, found=len(files), known=len(files) - total, unit="",
                 known_txt={"img": "schon KI-analysiert", "meta2": "Aufnahmedaten schon gelesen",
                            "face2": "schon auf Gesichter geprüft"}.get(table, "schon im Index"))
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
        self._sync(root, "meta2", progress, stop, "Lese Aufnahmedaten (EXIF) …", metamod.read_image_meta,
                   lambda ms: [json.dumps(m, ensure_ascii=False).encode() for m in ms], B=64)

    def meta_map(self, root):
        with self.lock:
            rows = self.db.execute("SELECT path,size,v FROM meta2 WHERE inroots(path, ?) AND length(v)>0",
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
            if "size" not in r:
                try:
                    r["size"] = os.path.getsize(r["path"])
                except OSError:
                    r["size"] = 0
        return results

    def list_images(self, root):
        return [dict(path=p, **m) for p, m in self.meta_map(root).items()]

    def count_meta(self, root):
        with self.lock:
            return self.db.execute("SELECT COUNT(*) FROM meta2 WHERE inroots(path, ?)",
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
        self._sync(root, "face2", progress, stop, "Analysiere Gesichter (einmalig, kann dauern)",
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
        idx = None
        if per_face:  # bester Treffer unter allen Gesichtern eines Bildes
            s, idx = np.zeros(len(rows), dtype="float32"), np.zeros(len(rows), dtype=int)
            for n, (_, v) in enumerate(rows):
                sc = np.frombuffer(v, dtype="float32").reshape(-1, FACE_W)[:, 4:] @ q
                idx[n] = int(sc.argmax()); s[n] = sc[idx[n]]
        else:
            M = np.vstack([np.frombuffer(v, dtype="float32") for _, v in rows])
            s = M @ q
            if table == "img":
                bad = self._junk_mask(M, [p for p, _ in rows])
                if bad.any():
                    s[bad] = -1.0
                    log.info("Suche: %d leere/einfarbige Grafiken oder Programm-Bilder ausgeblendet", int(bad.sum()))
        order = np.argsort(-s)[:limit]
        res = [{"path": rows[i][0], "score": float(s[i]), **({"face_idx": int(idx[i])} if per_face else {})}
               for i in order if s[i] >= min_score]
        log.info("Suche (%s): %d Bilder verglichen, bester Wert %.3f, %d Treffer ab Schwelle %.2f",
                 table, len(rows), float(s.max()), len(res), min_score)
        return res

    def _junk_mask(self, M, paths):
        """Bilder, die fast wie eine einfarbige Fläche aussehen (leere Grafiken, Buttons), und Bilder aus
        Programmordnern. Solche Bilder landen sonst bei fast jeder Textsuche weit oben."""
        np = self.np
        if not JUNK_FILTER:
            return np.array([is_junk_path(p) for p in paths], dtype=bool)
        if getattr(self, "_blank_vecs", None) is None:
            from PIL import Image
            cols = [(0, 0, 0), (40, 40, 45), (128, 128, 128), (200, 200, 200), (255, 255, 255)]
            self._blank_vecs = self.emb.images([Image.new("RGB", (224, 224), c) for c in cols]).astype("float32")
        bad = (M @ self._blank_vecs.T).max(axis=1) > 0.88   # gemessen: Fotos <= 0.75, leere Grafiken >= 0.93
        bad |= np.array([is_junk_path(p) for p in paths], dtype=bool)
        return bad

    def search_image(self, root, pil_crop, limit=300, min_score=0.6):
        return self._search_vec(root, "img", self.emb.images([pil_crop])[0], limit, min_score)

    def search_face(self, root, face_vec, limit=300, min_score=0.36):
        return self._search_vec(root, "face2", face_vec, limit, min_score, per_face=True)

    def count_faces(self, root):
        with self.lock:
            return self.db.execute("SELECT COUNT(*) FROM face2 WHERE inroots(path, ?)",
                                   (_roots_json(root),)).fetchone()[0]

    def forget(self, paths):
        """Einträge gelöschter/verschobener Dateien aus allen Index-Tabellen entfernen."""
        paths = [(p,) for p in paths]
        with self.lock:
            for t in ("img", "face2", "meta2"):
                self.db.executemany(f"DELETE FROM {t} WHERE path=?", paths)
            self.db.executemany("DELETE FROM person_names WHERE path=?", paths)
            self.db.commit()

    def faces_of(self, path):
        """Gesichter eines Bildes als (n, 132)-Array (Box + Vektor) oder None, wenn nicht im Index."""
        with self.lock:
            r = self.db.execute("SELECT v FROM face2 WHERE path=?", (path,)).fetchone()
        return None if r is None else self.np.frombuffer(r[0], dtype="float32").reshape(-1, FACE_W)

    def date_of(self, path):
        """Aufnahmedatum "JJJJ-MM-TT HH:MM:SS" aus dem Index, sonst direkt aus der Datei gelesen."""
        with self.lock:
            r = self.db.execute("SELECT v FROM meta2 WHERE path=? AND length(v)>0", (path,)).fetchone()
        if r:
            try:
                return json.loads(r[0]).get("date") or ""
            except ValueError:
                pass
        return file_date(path)

    def decorate(self, root, paths):
        """Ergebnis-Elemente (Metadaten + Größe) für Bilder und Videos."""
        mm = self.meta_map(root)
        out = []
        for p in paths:
            if os.path.splitext(p)[1].lower() in VIDEO_EXT:
                try:
                    st = os.stat(p)
                except OSError:
                    continue
                m = metamod.read_video_meta(p)
                out.append({"path": p, "size": st.st_size, "mtime": st.st_mtime, **m, "w": 0, "h": 0})
            else:
                m = mm.get(p) or metamod.read_image_meta(p)
                if "size" not in m:
                    try:
                        m = dict(m, size=os.path.getsize(p))
                    except OSError:
                        continue
                out.append({"path": p, **m})
        return out

    def duplicates(self, root, mode, threshold, progress, stop):
        """Gruppen identischer (exact) bzw. sehr ähnlicher (similar, nur Bilder) Dateien; pro Gruppe genau ein keep."""
        if mode == "similar":
            with self.lock:
                rows = self.db.execute("SELECT path,v FROM img WHERE inroots(path, ?) AND length(v)>0",
                                       (_roots_json(root),)).fetchall()
            if not rows:
                raise ValueError("Bitte zuerst die Bilder analysieren lassen")
            X = self.np.vstack([self.np.frombuffer(v, dtype="float32") for _, v in rows])
            log.info("Ähnliche Bilder: vergleiche %d Bilder (Schwelle %.2f)", len(rows), threshold)
            labels = similar_groups(X, threshold, progress, stop)
            by = {}
            for (p, _), l in zip(rows, labels):
                by.setdefault(int(l), []).append(p)
            groups = [g for g in by.values() if len(g) > 1]
        else:
            groups = exact_duplicates(root, progress, stop)
        progress(phase="Lese Dateiinformationen …", done=0, total=len(groups), unit="Gruppen")
        out = []
        for n, g in enumerate(groups):
            items = self.decorate(root, g)
            if len(items) < 2:
                continue
            best = min(items, key=lambda i: (-(i.get("w") or 0) * (i.get("h") or 0), i.get("date") or "9999",
                                             len(i["path"]), i["path"]))
            for i in items:
                i["keep"] = i is best
            out.append(items)
            if n % 50 == 0:
                progress(done=n)
        out.sort(key=lambda g: (-len(g), g[0]["path"]))
        log.info("Duplikate (%s): %d Gruppen, %d überzählige Dateien", mode, len(out), sum(len(g) - 1 for g in out))
        progress(phase="Fertig", done=len(groups), total=len(groups))
        return {"groups": out}

    def people(self, root, min_photos, progress, stop, thr=0.45, merge=0.6):
        """Gesichter aller Fotos zu Personen gruppieren. Liefert (Personenliste, {id: [(pfad, idx), ...]})."""
        np = self.np
        progress(phase="Lade Gesichter …", done=0, total=0, unit="")
        with self.lock:
            rows = self.db.execute("SELECT path,v FROM face2 WHERE inroots(path, ?) AND length(v)>0",
                                   (_roots_json(root),)).fetchall()
            anchors = {(p, i): n for n, p, i in self.db.execute("SELECT name,path,idx FROM person_names")}
        paths, fidx, blocks = [], [], []
        for pi, (p, v) in enumerate(rows):
            a = np.frombuffer(v, dtype="float32").reshape(-1, FACE_W)
            blocks.append(a)
            paths += [pi] * len(a); fidx += range(len(a))
        if not blocks:
            return [], {}
        A = np.concatenate(blocks)
        paths, fidx = np.array(paths), np.array(fidx)
        boxes, V = A[:, :4], np.ascontiguousarray(A[:, 4:])
        log.info("Personen: %d Gesichter in %d Fotos werden gruppiert", len(V), len(rows))
        area = boxes[:, 2] * boxes[:, 3]
        labels, cent = cluster_vectors(V, np.argsort(-area), thr, merge, progress, stop)
        if stop.is_set():
            return [], {}
        names = {}   # Cluster -> Name aus Anker-Gesichtern (häufigster Name)
        for n in range(len(V)):
            nm = anchors.get((rows[paths[n]][0], int(fidx[n])))
            if nm:
                names.setdefault(int(labels[n]), []).append(nm)
        by_name = {}
        for c, l in names.items():
            nm = max(set(l), key=l.count)
            by_name.setdefault(nm, []).append(c)
        for nm, cs in by_name.items():   # gleicher Name = gleiche Person: Cluster zusammenführen
            for c in cs[1:]:
                labels[labels == c] = cs[0]
        cname = {cs[0]: nm for nm, cs in by_name.items()}
        people = []
        for c in np.unique(labels):
            m = np.nonzero(labels == c)[0]
            ph = sorted({rows[paths[n]][0] for n in m})
            if len(ph) < min_photos and int(c) not in cname:
                continue
            cen = V[m].sum(0); cen /= (np.linalg.norm(cen) + 1e-9)
            sim = V[m] @ cen
            ok = sim >= max(thr, float(np.median(sim)) * 0.9) if len(m) > 3 else sim >= -1
            cand = m[ok] if ok.any() else m
            n0 = cand[int(np.argmax(area[cand] * sim[np.searchsorted(m, cand)]))]
            people.append({"name": cname.get(int(c), ""), "count": len(ph),
                           "cover": {"path": rows[paths[n0]][0], "idx": int(fidx[n0]),
                                     "box": [round(float(x), 4) for x in boxes[n0]]},
                           "paths": ph, "_m": [(rows[paths[n]][0], int(fidx[n])) for n in m]})
        people.sort(key=lambda p: (-p["count"], p["cover"]["path"]))
        members = {}
        for i, p in enumerate(people):
            p["id"] = i
            members[i] = p.pop("_m")
        log.info("Personen: %d Gruppen gefunden (%d benannt)", len(people), sum(1 for p in people if p["name"]))
        progress(phase="Fertig", done=len(people), total=len(people), unit="")
        return people, members

    def set_person_name(self, path, idx, name, members=()):
        """Name dauerhaft an ein Gesicht (Anker) hängen; leerer Name entfernt ihn. members = alle Gesichter der Person."""
        name = (name or "").strip()
        with self.lock:
            self.db.executemany("DELETE FROM person_names WHERE path=? AND idx=?", [(p, i) for p, i in members])
            self.db.execute("DELETE FROM person_names WHERE path=? AND idx=?", (path, idx))
            if name:
                self.db.execute("INSERT INTO person_names VALUES(?,?,?)", (name, path, idx))
            self.db.commit()

    def tags(self, root, min_prob=0.30):
        """Automatische Kategorien: jedes Bild wird gegen CATEGORIES verglichen (CLIP, Softmax mit Leerklasse)."""
        np = self.np
        with self.lock:
            rows = self.db.execute("SELECT path,v FROM img WHERE inroots(path, ?) AND length(v)>0",
                                   (_roots_json(root),)).fetchall()
        if not rows:
            return []
        if getattr(self, "_cat_vecs", None) is None:
            self._cat_vecs = self.emb.texts([c[3] for c in CATEGORIES] + NULL_PROMPTS).astype("float32")
        C = self._cat_vecs
        out = {c[0]: [] for c in CATEGORIES}
        for i in range(0, len(rows), 4096):
            part = rows[i:i + 4096]
            M = np.vstack([np.frombuffer(v, dtype="float32") for _, v in part])
            lg = 100.0 * (M @ C.T)
            lg[self._junk_mask(M, [p for p, _ in part])] = -1e9   # -> keine Kategorie
            lg -= lg.max(axis=1, keepdims=True)
            P = np.exp(lg); P /= P.sum(axis=1, keepdims=True)
            P = P[:, :len(CATEGORIES)]
            for r, c in zip(*np.nonzero(P >= min_prob)):
                out[CATEGORIES[c][0]].append((float(P[r, c]), part[r][0]))
        res = []
        for key, label, icon, _ in CATEGORIES:
            lst = sorted(out[key], reverse=True)
            if lst:
                res.append({"key": key, "label": label, "icon": icon, "count": len(lst), "cover": lst[0][1],
                            "paths": [p for _, p in lst], "scores": [round(s, 3) for s, _ in lst]})
        res.sort(key=lambda x: -x["count"])
        log.info("Kategorien: %d Bilder geprüft, %d Kategorien belegt", len(rows), len(res))
        return res

    def search(self, root, query, limit=200, min_score=0.20):
        return self._search_vec(root, "img", (self.emb.query(query) if hasattr(self.emb, "query") else self.emb.text(query)), limit, min_score)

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


def file_date(path):
    """Datum einer beliebigen Datei (EXIF / Video / Dateiname / Änderungsdatum)."""
    if os.path.splitext(path)[1].lower() in VIDEO_EXT:
        return metamod.read_video_meta(path)["date"]
    return metamod.read_image_meta(path)["date"]


def find_videos(root, name_filter, stop, progress=lambda **k: None):
    out = []
    q = (name_filter or "").lower().strip()
    t = time.time()
    log.info("Suche Videos in %s (Filter: %r) …", root, q)
    for p, size, mt in walk_files(root, VIDEO_EXT, stop):
        if q and q not in p.lower():
            continue
        try:
            m = metamod.read_video_meta(p)
        except Exception as e:
            log.warning("Videodaten nicht lesbar: %s (%s: %s)", p, type(e).__name__, e)
            m = {"date": metamod._fallback(p)[0], "src": "Änderungsdatum", "dur": 0, "w": 0, "h": 0}
        out.append(dict({"path": p, "size": size, "mtime": mt}, **m))
        if len(out) % 20 == 0:
            progress(found=len(out))
    out.sort(key=lambda x: x["date"], reverse=True)
    log.info("%d Videos gefunden (%.1f GB) in %.1f s", len(out), sum(x["size"] for x in out) / 1e9, time.time() - t)
    return out


# ---------- Duplikate ----------
def _sha1(path, limit=None):
    h = hashlib.sha1()
    with open(path, "rb") as f:
        if limit:
            h.update(f.read(limit))
        else:
            for b in iter(lambda: f.read(1 << 20), b""):
                h.update(b)
    return h.digest()


def exact_duplicates(root, progress, stop):
    """Byte-identische Bilder/Videos: erst Dateigröße, dann SHA-1 der ersten 64 KB, dann komplett (nur Kandidaten)."""
    progress(phase="Suche Dateien …", done=0, total=0, unit="")
    by_size = {}
    for p, size, _ in walk_files(root, IMAGE_EXT | VIDEO_EXT, stop):
        if size > 0:
            by_size.setdefault(size, []).append(p)
    cand = [(s, ps) for s, ps in by_size.items() if len(ps) > 1]
    n_files = sum(len(ps) for _, ps in cand)
    log.info("Duplikate: %d Dateigrößen mit mehreren Dateien (%d Kandidaten)", len(cand), n_files)
    done, groups, stage2 = 0, [], []
    progress(phase="Prüfe Dateianfänge …", done=0, total=n_files, unit="Dateien")
    for size, ps in cand:
        if stop.is_set():
            return groups
        heads = {}
        for p in ps:
            try:
                heads.setdefault(_sha1(p, 65536), []).append(p)
            except OSError as e:
                log.warning("Datei nicht lesbar (Duplikatsuche): %s (%s)", p, e)
        done += len(ps)
        for g in heads.values():
            if len(g) > 1:
                (groups if size <= 65536 else stage2).append(g)   # bis 64 KB ist der Anfang schon die ganze Datei
        progress(done=done, found=len(groups))
    total2 = sum(len(g) for g in stage2)
    done = 0
    progress(phase="Vergleiche Dateien vollständig …", done=0, total=total2, unit="Dateien")
    for g in stage2:
        if stop.is_set():
            break
        full = {}
        for p in g:
            try:
                full.setdefault(_sha1(p), []).append(p)
            except OSError as e:
                log.warning("Datei nicht lesbar (Duplikatsuche): %s (%s)", p, e)
        groups += [x for x in full.values() if len(x) > 1]
        done += len(g)
        progress(done=done, found=len(groups))
    return groups


def _find(parent, i):
    while parent[i] != i:
        parent[i] = parent[parent[i]]
        i = parent[i]
    return i


def similar_groups(X, thr, progress, stop, B=256):
    """Zeilen von X (normiert) mit Kosinus >= thr zu Gruppen verbinden (blockweise, nur j>i). Liefert Gruppennummern."""
    import numpy as np
    n = len(X)
    parent = list(range(n))
    for i0 in range(0, n, B):
        if stop is not None and stop.is_set():
            break
        i1 = min(i0 + B, n)
        S = X[i0:i1] @ X[i0:].T
        b = i1 - i0
        S[:, :b][np.tril_indices(b)] = -1   # nur j > i
        ii, jj = np.nonzero(S >= thr)
        for a, c in zip((ii + i0).tolist(), (jj + i0).tolist()):
            ra, rc = _find(parent, a), _find(parent, c)
            if ra != rc:
                parent[rc] = ra
        progress(done=i1, total=n, unit="Bilder")
    return np.array([_find(parent, i) for i in range(n)])


def cluster_vectors(V, order, thr, merge, progress, stop, B=512):
    """Leader-Clustering mit laufenden Zentroiden (größte Gesichter zuerst), eine Verfeinerung, dann Zentroide
    mit Ähnlichkeit >= merge zusammenführen. Liefert (Labels 0..K-1, Zentroide)."""
    import numpy as np
    N, D = V.shape
    C = np.zeros((256, D), dtype="float32"); Ssum = np.zeros_like(C); K = 0
    labels = np.full(N, -1, dtype=int)
    progress(phase="Gruppiere Gesichter …", done=0, total=N, unit="Gesichter")
    for b0 in range(0, N, B):
        if stop is not None and stop.is_set():
            break
        ids = order[b0:b0 + B]
        X = V[ids]; K0 = K
        if K:
            Sm = X @ C[:K].T
            best = Sm.argmax(1); bs = Sm[np.arange(len(ids)), best]
        else:
            best, bs = np.zeros(len(ids), dtype=int), np.full(len(ids), -2.0)
        for k, i in enumerate(ids):
            c = int(best[k]) if bs[k] >= thr else -1
            if c < 0 and K > K0:   # passt zu einer in diesem Block neu angelegten Gruppe?
                sc = C[K0:K] @ X[k]; j = int(sc.argmax())
                if sc[j] >= thr:
                    c = K0 + j
            if c < 0:
                if K == len(C):
                    C = np.vstack([C, np.zeros_like(C)]); Ssum = np.vstack([Ssum, np.zeros_like(Ssum)])
                c = K; K += 1
            Ssum[c] += X[k]; labels[i] = c
            if c >= K0:
                C[c] = Ssum[c] / (np.linalg.norm(Ssum[c]) + 1e-9)
        C[:K0] = Ssum[:K0] / (np.linalg.norm(Ssum[:K0], axis=1, keepdims=True) + 1e-9)
        progress(done=min(b0 + B, N))
    C = C[:K]
    if not K:
        return labels, C
    for _ in range(2):   # Verfeinerung: jedes Gesicht zur nächsten Gruppe, Zentroide neu berechnen
        for b0 in range(0, N, 4096):
            labels[b0:b0 + 4096] = (V[b0:b0 + 4096] @ C.T).argmax(1)
        Ssum = np.zeros_like(C); np.add.at(Ssum, labels, V)
        used = np.nonzero(np.linalg.norm(Ssum, axis=1) > 0)[0]
        remap = np.full(len(C), -1); remap[used] = np.arange(len(used))
        labels = remap[labels]; C = Ssum[used] / np.linalg.norm(Ssum[used], axis=1, keepdims=True)
    if len(C) > 1:   # ähnliche Zentroide = dieselbe Person
        g = similar_groups(C, merge, lambda **k: None, None)
        _, g = np.unique(g, return_inverse=True)
        labels = g[labels]
        Ssum = np.zeros((g.max() + 1, D), dtype="float32"); np.add.at(Ssum, labels, V)
        C = Ssum / np.linalg.norm(Ssum, axis=1, keepdims=True)
    return labels, C


# ---------- Kopieren / Verschieben ----------
MONATE = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober",
          "November", "Dezember"]
LAYOUTS = ("flat", "year", "year_month", "year_month_day")


def target_folder(dest, layout, date):
    """Unterordner nach Datum "JJJJ-MM-TT HH:MM:SS": 2019 / 2019-06 Juni / 2019-06-12; ohne Datum "Ohne Datum"."""
    if layout == "flat":
        return dest
    try:
        y, m, d = int(date[0:4]), int(date[5:7]), int(date[8:10])
        MONATE[m - 1]
    except (ValueError, IndexError, TypeError):
        return os.path.join(dest, "Ohne Datum")
    parts = [f"{y:04d}"]
    if layout in ("year_month", "year_month_day"):
        parts.append(f"{y:04d}-{m:02d} {MONATE[m - 1]}")
    if layout == "year_month_day":
        parts.append(f"{y:04d}-{m:02d}-{d:02d}")
    return os.path.join(dest, *parts)


def copy_files(paths, dest, progress, stop, layout="flat", rename=False, move=False, date_of=None, moved=None,
               heic_to_jpg=False):
    """Kopiert (oder verschiebt) Dateien nach dest, optional in Datums-Unterordner und mit Datum als Dateiname.
    Namenskonflikte: " (2)" bzw. bei rename "_2". Verschobene Originalpfade werden an moved (Liste) angehängt."""
    if layout not in LAYOUTS:
        raise ValueError(f"Unbekanntes Layout: {layout}")
    date_of = date_of or file_date
    log.info("%s %d Dateien nach %s (Ordner: %s, umbenennen: %s)", "Verschiebe" if move else "Kopiere",
             len(paths), dest, layout, rename)
    os.makedirs(dest, exist_ok=True)
    errors, copied = [], 0
    for i, src in enumerate(paths):
        if stop.is_set():
            break
        target = src
        try:
            date = date_of(src) if (layout != "flat" or rename) else ""
            folder = target_folder(dest, layout, date)
            os.makedirs(folder, exist_ok=True)
            base, ext = os.path.splitext(os.path.basename(src))
            sep = " (%d)"
            if rename and date:
                base, ext, sep = date[:10] + "_" + date[11:].replace(":", ""), ext.lower(), "_%d"
            convert = heic_to_jpg and ext.lower() in HEIC_EXT
            if convert:
                ext = ".jpg"
            target, n = os.path.join(folder, base + ext), 2
            while os.path.exists(target):
                target = os.path.join(folder, base + (sep % n) + ext)
                n += 1
            if convert:
                convert_to_jpg(src, target)
                shutil.copystat(src, target)
                if move:
                    os.remove(src)
                    if moved is not None:
                        moved.append(src)
            elif move:
                shutil.move(src, target)
                if moved is not None:
                    moved.append(src)
            else:
                shutil.copy2(src, target)
            copied += 1
        except Exception as e:
            errors.append(f"{src}: {e}")
            log.error("%s fehlgeschlagen: %s -> %s (%s: %s)", "Verschieben" if move else "Kopieren", src, target,
                      type(e).__name__, e)
        progress(done=i + 1, total=len(paths), copied=copied, errors=errors)
    log.info("Fertig: %d %s, %d Fehler", copied, "verschoben" if move else "kopiert", len(errors))
    return copied, errors
