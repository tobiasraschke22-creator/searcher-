"""Metadaten lesen: Aufnahmedatum, Kamera, Titel/Beschreibung (Bilder) sowie Datum und Dauer (Videos).

Datumsangaben werden als sortierbarer Text "JJJJ-MM-TT HH:MM:SS" (Ortszeit) geliefert, dazu die Quelle
("EXIF", "Video", "Dateiname" oder "Änderungsdatum").
"""
import os, re, struct, datetime, logging, subprocess, shutil, sys

log = logging.getLogger("bildsucher")

# EXIF-Tags
T_DESC, T_MAKE, T_MODEL, T_DATETIME, T_ARTIST = 270, 271, 272, 306, 315
T_EXIF_IFD, T_DT_ORIG, T_DT_DIGI, T_GPS_IFD = 0x8769, 36867, 36868, 0x8825
T_XPTITLE, T_XPCOMMENT, T_XPKEYWORDS, T_XPSUBJECT = 0x9C9B, 0x9C9C, 0x9C9E, 0x9C9F

_FN_DATE = re.compile(r"(?<!\d)((?:19[7-9]\d|20[0-4]\d))[-_.]?(0[1-9]|1[0-2])[-_.]?(0[1-9]|[12]\d|3[01])"
                      r"(?:[-_. T]?([01]\d|2[0-3])[-_.:]?([0-5]\d)[-_.:]?([0-5]\d))?(?!\d)")


def _fmt(dt):
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def date_from_name(name):
    """Datum aus Dateinamen wie IMG_20190612_143005.jpg, 2019-06-12 14.30.05.jpg, VID-20190612-WA0001.mp4."""
    m = _FN_DATE.search(name)
    if not m:
        return None
    y, mo, d, h, mi, s = (int(x) if x else 0 for x in m.groups())
    try:
        return _fmt(datetime.datetime(y, mo, d, h, mi, s))
    except ValueError:
        return None


def _mtime_date(path):
    try:
        return _fmt(datetime.datetime.fromtimestamp(os.path.getmtime(path)))
    except (OSError, ValueError, OverflowError):
        return ""


def _fallback(path):
    d = date_from_name(os.path.basename(path))
    return (d, "Dateiname") if d else (_mtime_date(path), "Änderungsdatum")


def _exif_date(v):
    if not v:
        return None
    v = str(v).strip().replace("\x00", "")
    m = re.match(r"(\d{4})[:\-](\d{2})[:\-](\d{2})[ T](\d{2}):(\d{2}):(\d{2})", v)
    if not m or m.group(1) == "0000":
        return None
    try:
        return _fmt(datetime.datetime(*map(int, m.groups())))
    except ValueError:
        return None


def _xp(v):
    """Windows-Felder (XPTitle usw.) sind UTF-16LE-Bytes."""
    if isinstance(v, (bytes, tuple, list)):
        try:
            return bytes(v).decode("utf-16-le", "ignore").rstrip("\x00").strip()
        except Exception:
            return ""
    return str(v or "").strip()


def _txt(v):
    if isinstance(v, bytes):
        v = v.decode("utf-8", "ignore")
    return str(v or "").replace("\x00", "").strip()


def _xmp_fields(xmp):
    """Titel/Beschreibung/Schlagwörter aus XMP (z. B. von Lightroom, Windows-Fotos)."""
    if isinstance(xmp, bytes):
        xmp = xmp.decode("utf-8", "ignore")
    out = []
    for tag in ("dc:title", "dc:description", "dc:subject"):
        m = re.search(rf"<{tag}>(.*?)</{tag}>", xmp or "", re.S)
        if m:
            out += [re.sub(r"\s+", " ", x).strip() for x in re.findall(r"<rdf:li[^>]*>(.*?)</rdf:li>", m.group(1), re.S)]
    return [x for x in out if x]


def _gps(ex):
    """Dezimalgrad (lat, lon) aus dem EXIF-GPS-IFD oder (None, None)."""
    try:
        g = ex.get_ifd(T_GPS_IFD)
        if not g or not all(k in g for k in (1, 2, 3, 4)):
            return None, None

        def deg(v, ref, neg):
            d, m, s = (float(x) for x in v)
            r = d + m / 60 + s / 3600
            return -r if _txt(ref).upper().startswith(neg) else r
        lat, lon = deg(g[2], g[1], "S"), deg(g[4], g[3], "W")
        if abs(lat) > 90 or abs(lon) > 180 or (lat == 0 and lon == 0):  # 0/0 = "kein Fix" bei vielen Kameras
            return None, None
        return round(lat, 6), round(lon, 6)
    except Exception:
        return None, None


def read_image_meta(path):
    """Liefert immer ein dict (auch wenn das Bild nicht lesbar ist)."""
    meta = {"date": "", "src": "", "cam": "", "title": "", "w": 0, "h": 0, "lat": None, "lon": None}
    try:
        from PIL import Image
        with Image.open(path) as im:
            meta["w"], meta["h"] = im.size
            ex = im.getexif()
            sub = ex.get_ifd(T_EXIF_IFD) if ex else {}
            d = _exif_date(sub.get(T_DT_ORIG)) or _exif_date(sub.get(T_DT_DIGI)) or _exif_date(ex.get(T_DATETIME))
            if d:
                meta["date"], meta["src"] = d, "EXIF"
            meta["lat"], meta["lon"] = _gps(ex)
            make, model = _txt(ex.get(T_MAKE)), _txt(ex.get(T_MODEL))
            meta["cam"] = model if make and model.lower().startswith(make.split()[0].lower()) else f"{make} {model}".strip()
            texts = [_xp(ex.get(t)) for t in (T_XPTITLE, T_XPSUBJECT, T_XPCOMMENT, T_XPKEYWORDS)]
            desc = _txt(ex.get(T_DESC))
            if desc and desc.upper() not in ("", "OLYMPUS DIGITAL CAMERA", "SONY DSC", "DIGITAL CAMERA"):
                texts.append(desc)
            texts += _xmp_fields(im.info.get("xmp") or im.info.get("XML:com.adobe.xmp"))
            for k in ("Title", "Description", "Comment"):  # PNG-Textfelder
                if isinstance(im.info.get(k), str):
                    texts.append(im.info[k])
            seen, uniq = set(), []
            for t in texts:
                if t and t.lower() not in seen:
                    seen.add(t.lower()); uniq.append(t)
            meta["title"] = " · ".join(uniq)[:300]
    except Exception as e:
        log.debug("Metadaten nicht lesbar: %s (%s)", path, e)
    if not meta["date"]:
        meta["date"], meta["src"] = _fallback(path)
    return meta


# ---------- Videos ----------
_QT_EPOCH = datetime.datetime(1904, 1, 1, tzinfo=datetime.timezone.utc)
_NOWIN = {"creationflags": 0x08000000} if os.name == "nt" else {}   # CREATE_NO_WINDOW: kein Konsolenfenster
_FFMPEG = [None]


def ffmpeg_exe():
    """Pfad zu ffmpeg (imageio-ffmpeg, sonst System-ffmpeg) oder None."""
    if _FFMPEG[0] is None:
        exe = ""
        try:
            import imageio_ffmpeg
            exe = imageio_ffmpeg.get_ffmpeg_exe()
        except Exception as e:
            log.info("imageio-ffmpeg nicht verfügbar (%s: %s)", type(e).__name__, e)
        if not exe or not os.path.isfile(exe):
            exe = shutil.which("ffmpeg") or ""
        if exe:
            log.info("ffmpeg gefunden: %s", exe)
        else:
            log.warning("ffmpeg nicht gefunden – keine Video-Vorschaubilder, Videodaten nur aus MP4/MOV")
        _FFMPEG[0] = exe
    return _FFMPEG[0] or None


def run_ffmpeg(args, timeout=10, binary=False):
    """ffmpeg ausführen (ohne Konsolenfenster, mit Zeitlimit). Liefert (stdout, stderr) oder None bei Fehler."""
    exe = ffmpeg_exe()
    if not exe:
        return None
    try:
        r = subprocess.run([exe, "-hide_banner", "-nostdin"] + args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, timeout=timeout, **_NOWIN)
        return r.stdout, r.stderr.decode("utf-8", "replace")
    except subprocess.TimeoutExpired:
        log.warning("ffmpeg: Zeitlimit (%d s) überschritten bei %s", timeout, args[-1] if args else "")
    except Exception as e:
        log.warning("ffmpeg konnte nicht gestartet werden (%s: %s)", type(e).__name__, e)
    return None


def _valid_when(when):
    # manche Geräte schreiben ein Fantasiedatum (z. B. 1904/1970 oder Zukunft): dann nicht verwenden
    return bool(when) and datetime.datetime(1980, 1, 1, tzinfo=datetime.timezone.utc) < when < \
        datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=2)


def ffmpeg_video_info(path, timeout=10):
    """Dauer, Erstelldatum (UTC) und Auflösung aus der Ausgabe von `ffmpeg -i` (AVI, MKV, WMV …)."""
    r = run_ffmpeg(["-i", path], timeout)
    if not r:
        return None
    err = r[1]
    info = {"dur": 0, "when": None, "w": 0, "h": 0}
    m = re.search(r"Duration:\s*(\d+):(\d{2}):(\d{2}(?:\.\d+)?)", err)
    if m:
        info["dur"] = round(int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)), 1)
    m = re.search(r"creation_time\s*:\s*(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2}):(\d{2})", err)
    if m:
        try:
            info["when"] = datetime.datetime(*map(int, m.groups()), tzinfo=datetime.timezone.utc)
        except ValueError:
            pass
    m = re.search(r"Video:.*?\b(\d{2,5})x(\d{2,5})\b", err)
    if m:
        info["w"], info["h"] = int(m.group(1)), int(m.group(2))
    if not (info["dur"] or info["w"]):
        (log.info if "Input #" in err else log.warning)("ffmpeg konnte keine Videodaten lesen: %s (%s)", path,
                                                        (err.strip().splitlines() or ["?"])[-1][:200])
    return info


def _mp4_info(f, end):
    """Sucht moov/mvhd und trak/tkhd in einer MP4/MOV-Datei; liefert (Erstellzeit UTC, Dauer s, Breite, Höhe)."""
    pos, when, dur, w, h = 0, None, 0, 0, 0
    while pos + 8 <= end:
        f.seek(pos)
        hdr = f.read(8)
        if len(hdr) < 8:
            break
        size, typ = struct.unpack(">I4s", hdr)
        hl = 8
        if size == 1:
            size = struct.unpack(">Q", f.read(8))[0]; hl = 16
        elif size == 0:
            size = end - pos
        if size < hl:
            break
        if typ == b"moov":
            inner, iend = pos + hl, min(pos + size, end)
            while inner + 8 <= iend:
                f.seek(inner)
                s2, t2 = struct.unpack(">I4s", f.read(8))
                if s2 < 8:
                    break
                if t2 == b"mvhd":
                    ver = f.read(1)[0]; f.read(3)
                    if ver == 1:
                        ct, _mt, ts, dur = struct.unpack(">QQIQ", f.read(28))
                    else:
                        ct, _mt, ts, dur = struct.unpack(">IIII", f.read(16))
                    when = _QT_EPOCH + datetime.timedelta(seconds=ct) if ct > 86400 * 365 * 10 else None
                    dur = dur / ts if ts else 0
                elif t2 == b"trak" and not w:
                    w, h = _tkhd_size(f, inner + 8, inner + s2)
                inner += s2
            break
        pos += size
    return when, dur, w, h


def _tkhd_size(f, pos, end):
    """Breite/Höhe (mit Drehung) aus dem tkhd-Kasten einer Spur; Audiospuren liefern 0."""
    while pos + 8 <= end:
        f.seek(pos)
        s, t = struct.unpack(">I4s", f.read(8))
        if s < 8:
            break
        if t == b"tkhd":
            body = f.read(min(s - 8, 100))
            ver = body[0]
            o = 4 + (32 if ver == 1 else 20) + 16   # bis hinter layer/volume
            if len(body) < o + 36 + 8:
                return 0, 0
            a, b = struct.unpack(">ii", body[o:o + 8])
            w, h = struct.unpack(">II", body[o + 36:o + 44])
            w, h = w >> 16, h >> 16
            return (h, w) if a == 0 and b != 0 else (w, h)   # um 90° gedreht (Hochkant-Handyvideo)
        pos += s
    return 0, 0


def read_video_meta(path):
    meta = {"date": "", "src": "", "dur": 0, "w": 0, "h": 0}
    when = None
    if os.path.splitext(path)[1].lower() in (".mp4", ".mov", ".m4v", ".3gp", ".3g2", ".qt", ".f4v"):
        try:
            with open(path, "rb") as f:
                f.seek(0, 2)
                when, dur, meta["w"], meta["h"] = _mp4_info(f, f.tell())
            meta["dur"] = round(dur, 1)
        except Exception as e:
            log.debug("Videometadaten nicht lesbar: %s (%s)", path, e)
    if not (_valid_when(when) and meta["dur"] and meta["w"]):   # AVI, MKV … oder unvollständig: ffmpeg fragen
        info = ffmpeg_video_info(path)
        if info:
            meta["dur"] = meta["dur"] or info["dur"]
            meta["w"], meta["h"] = (meta["w"], meta["h"]) if meta["w"] else (info["w"], info["h"])
            when = when if _valid_when(when) else info["when"]
    if _valid_when(when):
        meta["date"], meta["src"] = _fmt(when.astimezone().replace(tzinfo=None)), "Video"
    else:
        meta["date"], meta["src"] = _fallback(path)
    return meta


def video_frame(path, dur=0, timeout=30):
    """JPEG-Bytes eines Standbilds (bei ~10 % der Dauer, mind. 1 s; sonst Sekunde 0) oder None."""
    t = max(1.0, dur * 0.1) if dur > 1 else 0.0
    for ts in ([t, 0.0] if t else [0.0]):
        r = run_ffmpeg(["-ss", f"{ts:.2f}", "-i", path, "-frames:v", "1", "-q:v", "3", "-f", "mjpeg", "pipe:1"], timeout)
        if r and r[0][:2] == b"\xff\xd8":
            return r[0]
    log.warning("Kein Vorschaubild für Video möglich: %s", path)
    return None
