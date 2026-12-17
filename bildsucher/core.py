"""Kernlogik: Dateisuche, Bild-Index (CLIP), Kopieren. Keine GUI-Abhängigkeiten."""
import os, sqlite3, threading, shutil, time
from concurrent.futures import ThreadPoolExecutor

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
    if os.path.isdir(os.path.join(DATA_DIR, "modelle", "hub")):
        # Modelle liegen bei: nie ins Internet gehen (Firmen-Firewalls lassen sonst alles hängen)
        os.environ.setdefault("HF_HUB_OFFLINE", "1")
else:
    DATA_DIR = os.path.join(os.path.expanduser("~"), ".bildsucher")
DB_PATH = os.path.join(DATA_DIR, "index.db")


def walk_files(root, exts, stop=None):
    """Liefert (pfad, größe, mtime) aller Dateien mit passender Endung. Fehler werden übersprungen."""
    for dp, dns, fns in os.walk(root, onerror=lambda e: None):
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


class Embedder:
    """CLIP: Bilder mit clip-ViT-B-32, Text (auch Deutsch) mit der multilingualen Variante."""
    def __init__(self):
        self._img = self._txt = None

    def _load(self):
        if self._img is None:
            from sentence_transformers import SentenceTransformer
            self._img = SentenceTransformer("clip-ViT-B-32")
            self._txt = SentenceTransformer("clip-ViT-B-32-multilingual-v1")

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
    except Exception:
        return None


class Index:
    def __init__(self, embedder, db_path=DB_PATH):
        import numpy as np
        self.np = np
        self.emb = embedder
        os.makedirs(os.path.dirname(db_path), exist_ok=True)
        self.db = sqlite3.connect(db_path, check_same_thread=False)
        self.lock = threading.Lock()
        with self.lock:
            self.db.execute("CREATE TABLE IF NOT EXISTS img(path TEXT PRIMARY KEY, size INT, mtime REAL, v BLOB)")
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

    def update(self, root, progress, stop):
        """Indexiert neue/geänderte Bilder unterhalb von root. progress(dict) wird laufend aufgerufen."""
        np = self.np
        progress(phase="Suche Bilder auf dem Laufwerk …", done=0, total=0, unit="")
        files = list(walk_files(root, IMAGE_EXT, stop))
        with self.lock:
            known = {r[0]: (r[1], r[2]) for r in
                     self.db.execute("SELECT path,size,mtime FROM img WHERE path LIKE ? ESCAPE '\\'",
                                     (_like(root) + "%",))}
        todo = [f for f in files if known.get(f[0]) != (f[1], f[2])]
        present = {f[0] for f in files}
        gone = [p for p in known if p not in present]
        if gone:
            with self.lock:
                self.db.executemany("DELETE FROM img WHERE path=?", [(p,) for p in gone])
                self.db.commit()
        total, done, B = len(todo), 0, 32
        if total:
            self._load_with_progress(progress, len(files))
        progress(phase="Analysiere Bilder (erster Lauf kann dauern)", done=0, total=total, found=len(files), unit="")
        t0 = time.time()
        with ThreadPoolExecutor(max_workers=min(8, os.cpu_count() or 4)) as ex:
            for i in range(0, total, B):
                if stop.is_set():
                    break
                chunk = todo[i:i + B]
                ims = list(ex.map(lambda f: load_for_embedding(f[0]), chunk))
                ok = [(f, im) for f, im in zip(chunk, ims) if im is not None]
                rows = []
                if ok:
                    vecs = self.emb.images([im for _, im in ok]).astype("float32")
                    rows = [(f[0], f[1], f[2], v.tobytes()) for (f, _), v in zip(ok, vecs)]
                # Defekte Bilder merken (leerer Vektor), damit sie nicht jedes Mal neu versucht werden
                bad = [(f[0], f[1], f[2], b"") for f, im in zip(chunk, ims) if im is None]
                with self.lock:
                    self.db.executemany("INSERT OR REPLACE INTO img VALUES(?,?,?,?)", rows + bad)
                    self.db.commit()
                done += len(chunk)
                rate = done / max(time.time() - t0, 1e-6)
                progress(done=done, total=total, rate=round(rate, 1), eta=int((total - done) / rate))
        progress(phase="Fertig", unit="", done=done, total=total, found=len(files))

    def search(self, root, query, limit=200, min_score=0.20):
        np = self.np
        with self.lock:
            rows = self.db.execute("SELECT path,v FROM img WHERE path LIKE ? ESCAPE '\\' AND length(v)>0",
                                   (_like(root) + "%",)).fetchall()
        if not rows:
            return []
        M = np.vstack([np.frombuffer(v, dtype="float32") for _, v in rows])
        s = M @ self.emb.text(query).astype("float32")
        order = np.argsort(-s)[:limit]
        return [{"path": rows[i][0], "score": float(s[i])} for i in order if s[i] >= min_score]

    def count(self, root):
        with self.lock:
            return self.db.execute("SELECT COUNT(*) FROM img WHERE path LIKE ? ESCAPE '\\'",
                                   (_like(root) + "%",)).fetchone()[0]


def _like(root):
    root = os.path.join(os.path.abspath(root), "")
    return root.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def find_videos(root, name_filter, stop, progress=lambda **k: None):
    out = []
    q = (name_filter or "").lower().strip()
    for p, size, mt in walk_files(root, VIDEO_EXT, stop):
        if q and q not in p.lower():
            continue
        out.append({"path": p, "size": size, "mtime": mt})
        if len(out) % 50 == 0:
            progress(found=len(out))
    out.sort(key=lambda x: x["path"].lower())
    return out


def copy_files(paths, dest, progress, stop):
    """Kopiert Dateien nach dest; bei Namenskonflikt wird (2), (3) … angehängt. Originale bleiben unverändert."""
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
        progress(done=i + 1, total=len(paths), copied=copied, errors=errors)
    return copied, errors
