"""Metadaten lesen: Aufnahmedatum, Kamera, Titel/Beschreibung (Bilder) sowie Datum und Dauer (Videos).

Datumsangaben werden als sortierbarer Text "JJJJ-MM-TT HH:MM:SS" (Ortszeit) geliefert, dazu die Quelle
("EXIF", "Video", "Dateiname" oder "Änderungsdatum").
"""
import os, re, struct, datetime, logging

log = logging.getLogger("bildsucher")

# EXIF-Tags
T_DESC, T_MAKE, T_MODEL, T_DATETIME, T_ARTIST = 270, 271, 272, 306, 315
T_EXIF_IFD, T_DT_ORIG, T_DT_DIGI = 0x8769, 36867, 36868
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


def read_image_meta(path):
    """Liefert immer ein dict (auch wenn das Bild nicht lesbar ist)."""
    meta = {"date": "", "src": "", "cam": "", "title": "", "w": 0, "h": 0}
    try:
        from PIL import Image
        with Image.open(path) as im:
            meta["w"], meta["h"] = im.size
            ex = im.getexif()
            sub = ex.get_ifd(T_EXIF_IFD) if ex else {}
            d = _exif_date(sub.get(T_DT_ORIG)) or _exif_date(sub.get(T_DT_DIGI)) or _exif_date(ex.get(T_DATETIME))
            if d:
                meta["date"], meta["src"] = d, "EXIF"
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
_CONTAINERS = {b"moov", b"trak", b"mdia", b"udta", b"meta"}


def _mp4_mvhd(f, end):
    """Sucht moov/mvhd in einer MP4/MOV-Datei; liefert (Erstellzeit UTC, Dauer s)."""
    pos = 0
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
            inner, iend = pos + hl, pos + size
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
                    return when, (dur / ts if ts else 0)
                inner += s2
            break
        pos += size
    return None, 0


def read_video_meta(path):
    meta = {"date": "", "src": "", "dur": 0}
    if os.path.splitext(path)[1].lower() in (".mp4", ".mov", ".m4v", ".3gp", ".3g2", ".qt", ".f4v"):
        try:
            with open(path, "rb") as f:
                f.seek(0, 2)
                when, dur = _mp4_mvhd(f, f.tell())
            meta["dur"] = round(dur, 1)
            # manche Geräte schreiben ein Fantasiedatum (z. B. 1904/1970 oder Zukunft): dann nicht verwenden
            if when and datetime.datetime(1980, 1, 1, tzinfo=datetime.timezone.utc) < when < \
                    datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=2):
                meta["date"], meta["src"] = _fmt(when.astimezone().replace(tzinfo=None)), "Video"
        except Exception as e:
            log.debug("Videometadaten nicht lesbar: %s (%s)", path, e)
    if not meta["date"]:
        meta["date"], meta["src"] = _fallback(path)
    return meta
