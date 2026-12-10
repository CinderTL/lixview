"""Subtitle helpers for the media player.

WebKit's GStreamer player stalls before the first frame when a Matroska file
carries embedded subtitles that start late: it waits for a subtitle buffer
that doesn't come. The media server therefore serves Matroska files with the
subtitle tracks' TrackType byte zeroed, which makes the demuxer drop them, and
the viewer gets the subtitles as WebVTT from here instead. External .srt,
.vtt, .ass and .ssa files next to the video are offered too.
"""

import html
import os
import re
import threading
from pathlib import Path

EBML, SEGMENT, SEEKHEAD, SEEK, SEEKID, SEEKPOS = 0x1A45DFA3, 0x18538067, 0x114D9B74, 0x4DBB, 0x53AB, 0x53AC
INFO, TIMESCALE, TRACKS, TRACKENTRY = 0x1549A966, 0x2AD7B1, 0x1654AE6B, 0xAE
TRACKNUM, TRACKTYPE, CODECID, LANG, LANG_BCP47, NAME = 0xD7, 0x83, 0x86, 0x22B59C, 0x22B59D, 0x536E
FLAGDEFAULT, FLAGFORCED = 0x88, 0x55AA
CLUSTER, TIMESTAMP, SIMPLEBLOCK, BLOCKGROUP, BLOCK, BLOCKDURATION = 0x1F43B675, 0xE7, 0xA3, 0xA0, 0xA1, 0x9B
SUBTITLE = 0x11
TEXT_CODECS = {"S_TEXT/UTF8", "S_TEXT/ASCII", "S_TEXT/ASS", "S_TEXT/SSA", "S_TEXT/WEBVTT", "S_ASS", "S_SSA"}
MATROSKA_EXTS = {".mkv", ".mka", ".webm", ".mk3d"}
EXTERNAL_EXTS = {".srt", ".vtt", ".ass", ".ssa"}

# ISO 639-2 codes Matroska files use, for readable subtitle menu entries.
LANG_NAMES = {
    "eng": "English", "en": "English", "spa": "Spanish", "es": "Spanish", "fre": "French", "fra": "French", "fr": "French",
    "ger": "German", "deu": "German", "de": "German", "ita": "Italian", "it": "Italian", "por": "Portuguese", "pt": "Portuguese",
    "rus": "Russian", "ru": "Russian", "jpn": "Japanese", "ja": "Japanese", "chi": "Chinese", "zho": "Chinese", "zh": "Chinese",
    "kor": "Korean", "ko": "Korean", "ara": "Arabic", "ar": "Arabic", "hin": "Hindi", "hi": "Hindi", "urd": "Urdu", "ur": "Urdu",
    "tur": "Turkish", "tr": "Turkish", "dut": "Dutch", "nld": "Dutch", "nl": "Dutch", "swe": "Swedish", "sv": "Swedish",
    "nor": "Norwegian", "nob": "Norwegian", "no": "Norwegian", "dan": "Danish", "da": "Danish", "fin": "Finnish", "fi": "Finnish",
    "pol": "Polish", "pl": "Polish", "cze": "Czech", "ces": "Czech", "cs": "Czech", "slo": "Slovak", "slk": "Slovak",
    "hun": "Hungarian", "hu": "Hungarian", "rum": "Romanian", "ron": "Romanian", "ro": "Romanian", "bul": "Bulgarian",
    "bg": "Bulgarian", "gre": "Greek", "ell": "Greek", "el": "Greek", "heb": "Hebrew", "he": "Hebrew", "ind": "Indonesian",
    "id": "Indonesian", "may": "Malay", "msa": "Malay", "ms": "Malay", "tha": "Thai", "th": "Thai", "vie": "Vietnamese",
    "vi": "Vietnamese", "ukr": "Ukrainian", "uk": "Ukrainian", "hrv": "Croatian", "hr": "Croatian", "srp": "Serbian",
    "sr": "Serbian", "slv": "Slovenian", "sl": "Slovenian", "est": "Estonian", "et": "Estonian", "lav": "Latvian",
    "lv": "Latvian", "lit": "Lithuanian", "lt": "Lithuanian", "ice": "Icelandic", "isl": "Icelandic", "per": "Persian",
    "fas": "Persian", "fa": "Persian", "ben": "Bengali", "bn": "Bengali", "tam": "Tamil", "ta": "Tamil", "tel": "Telugu",
    "fil": "Filipino", "cat": "Catalan", "ca": "Catalan", "baq": "Basque", "eus": "Basque", "glg": "Galician",
}


def language_name(code):
    base = code.split("-")[0].lower()
    name = LANG_NAMES.get(base, code.upper() if code and code != "und" else "")
    region = code.split("-")[1] if "-" in code else ""
    return f"{name} ({region})" if name and region else name


_probe_cache = {}  # (path, mtime, size) -> info
_extract_cache = {}  # same key -> {track number: [(start, end, text)]}
_lock = threading.Lock()


def _vint(f, is_id):
    b = f.read(1)
    if not b:
        raise EOFError
    first, n, mask = b[0], 1, 0x80
    while n <= 8 and not first & mask:
        mask >>= 1
        n += 1
    if n > (4 if is_id else 8):
        raise ValueError("bad EBML number")
    rest = f.read(n - 1)
    if len(rest) != n - 1:
        raise EOFError
    if is_id:
        return int.from_bytes(b + rest, "big")
    value = first & (mask - 1)
    all_ones = value == mask - 1
    for c in rest:
        value = (value << 8) | c
        all_ones = all_ones and c == 0xFF
    return None if all_ones else value  # None: unknown size


def _children(f, start, size):
    pos, end = start, start + size
    while pos < end:
        f.seek(pos)
        eid, esize = _vint(f, True), _vint(f, False)
        if esize is None:
            return
        data = f.tell()
        yield eid, data, esize
        pos = data + esize


def _read(f, at, size):
    f.seek(at)
    return f.read(size)


def _key(path):
    st = path.stat()
    return (str(path), st.st_mtime_ns, st.st_size)


def probe(path: Path):
    """Track list, timestamp scale and first cluster offset of a Matroska file, or None."""
    if path.suffix.lower() not in MATROSKA_EXTS:
        return None
    key = _key(path)
    if key in _probe_cache:
        return _probe_cache[key]
    info = None
    try:
        with open(path, "rb") as f:
            info = _probe(f, key[2])
    except (OSError, EOFError, ValueError):
        pass
    _probe_cache[key] = info
    return info


def _probe(f, file_size):
    if _vint(f, True) != EBML:
        return None
    f.seek(_vint(f, False), 1)
    if _vint(f, True) != SEGMENT:
        return None
    size = _vint(f, False)
    seg = f.tell()
    end = seg + size if size is not None else file_size
    info = {"scale": 1_000_000, "tracks": [], "clusters": seg}
    tracks_at = None
    pos = seg
    while pos < end:
        f.seek(pos)
        eid, esize = _vint(f, True), _vint(f, False)
        data = f.tell()
        if eid == CLUSTER:
            info["clusters"] = pos
            break
        if esize is None:
            break
        if eid == SEEKHEAD:
            for sid, sdata, ssize in _children(f, data, esize):
                if sid != SEEK:
                    continue
                target = offset = None
                for cid, cdata, csize in _children(f, sdata, ssize):
                    raw = _read(f, cdata, csize)
                    if cid == SEEKID:
                        target = int.from_bytes(raw, "big")
                    elif cid == SEEKPOS:
                        offset = int.from_bytes(raw, "big")
                if target == TRACKS and offset is not None:
                    tracks_at = seg + offset
        elif eid == INFO:
            for cid, cdata, csize in _children(f, data, esize):
                if cid == TIMESCALE:
                    info["scale"] = int.from_bytes(_read(f, cdata, csize), "big") or 1_000_000
        elif eid == TRACKS:
            info["tracks"] = _tracks(f, data, esize)
            tracks_at = None
        pos = data + esize
    if not info["tracks"] and tracks_at:
        f.seek(tracks_at)
        if _vint(f, True) == TRACKS:
            size = _vint(f, False)
            info["tracks"] = _tracks(f, f.tell(), size)
    return info


def _tracks(f, start, size):
    tracks = []
    for eid, data, esize in _children(f, start, size):
        if eid != TRACKENTRY:
            continue
        t = {"num": 0, "type": 0, "type_at": None, "type_len": 0, "codec": "", "lang": "", "name": "",
             "default": True, "forced": False}
        for cid, cdata, csize in _children(f, data, esize):
            if cid == TRACKTYPE:
                t["type"] = int.from_bytes(_read(f, cdata, csize), "big")
                t["type_at"], t["type_len"] = cdata, csize
            elif cid in (TRACKNUM, FLAGDEFAULT, FLAGFORCED):
                v = int.from_bytes(_read(f, cdata, csize), "big")
                t[{TRACKNUM: "num", FLAGDEFAULT: "default", FLAGFORCED: "forced"}[cid]] = v if cid == TRACKNUM else bool(v)
            elif cid in (CODECID, LANG, NAME) or (cid == LANG_BCP47 and not t["lang"]):
                text = _read(f, cdata, csize).decode("utf-8", "replace").rstrip("\0")
                t[{CODECID: "codec", LANG: "lang", LANG_BCP47: "lang", NAME: "name"}[cid]] = text
        tracks.append(t)
    return tracks


def mask_patches(path: Path):
    """(offset, bytes) edits that hide every subtitle track from the demuxer."""
    info = probe(path)
    if not info:
        return []
    return [(t["type_at"], bytes(t["type_len"])) for t in info["tracks"]
            if t["type"] == SUBTITLE and t["type_at"] is not None]


def apply_patches(chunk, offset, patches):
    for at, data in patches:
        lo, hi = max(at, offset), min(at + len(data), offset + len(chunk))
        if lo < hi:
            chunk = chunk[:lo - offset] + data[lo - at:hi - at] + chunk[hi - offset:]
    return chunk


def subtitle_list(path: Path):
    """Embedded text subtitle tracks plus matching external files, for the player menu."""
    subs = []
    info = probe(path)
    for t in (info or {}).get("tracks", []):
        if t["type"] == SUBTITLE and t["codec"] in TEXT_CODECS:
            lang = language_name(t["lang"])
            label = " · ".join(x for x in (lang, t["name"] if t["name"] != lang else "") if x) or f"Track {t['num']}"
            if t["forced"]:
                label += " · forced"
            subs.append({"key": f"m{t['num']}", "label": label, "lang": t["lang"],
                         "default": t["default"], "forced": t["forced"]})
    for i, p in enumerate(external_files(path)):
        tag = p.name[len(path.stem):].strip(".").rsplit(".", 1)[0]
        subs.append({"key": f"x{i}", "label": f"{tag or 'External'} · {p.suffix[1:].upper()} file",
                     "lang": tag.split(".")[0] if tag else "", "default": False, "forced": False})
    return subs


def external_files(path: Path):
    try:
        found = [p for p in path.parent.iterdir()
                 if p.suffix.lower() in EXTERNAL_EXTS and p.name.startswith(path.stem) and p.is_file()]
    except OSError:
        return []
    return sorted(found, key=lambda p: p.name.casefold())


def subtitle_vtt(path: Path, key: str):
    if key.startswith("x"):
        files = external_files(path)
        return external_to_vtt(files[int(key[1:])])
    num = int(key[1:])
    info = probe(path)
    track = next(t for t in info["tracks"] if t["num"] == num)
    k = _key(path)
    with _lock:  # one pass extracts every text track; later requests reuse it
        if k not in _extract_cache:
            _extract_cache[k] = _extract(path, info)
    return cues_to_vtt(_extract_cache[k].get(num, []), track["codec"])


def _extract(path, info):
    want = {t["num"] for t in info["tracks"] if t["type"] == SUBTITLE and t["codec"] in TEXT_CODECS}
    cues = {n: [] for n in want}
    tick = info["scale"] / 1e9  # seconds per timestamp unit
    pending = None

    def finish():
        if pending:
            track, start, dur, payload = pending
            cues[track].append([start, start + dur if dur else None, payload.decode("utf-8", "replace")])

    with open(path, "rb") as f:
        size = os.fstat(f.fileno()).st_size
        pos, cluster_ts = info["clusters"], 0
        while pos < size:
            f.seek(pos)
            try:
                eid, esize = _vint(f, True), _vint(f, False)
            except (EOFError, ValueError):
                break
            data = f.tell()
            if eid in (CLUSTER, BLOCKGROUP):  # walk into containers instead of skipping them
                if eid == CLUSTER:
                    finish()
                    pending = None
                pos = data
                continue
            if esize is None:
                break
            if eid == TIMESTAMP:
                cluster_ts = int.from_bytes(f.read(esize), "big")
            elif eid in (SIMPLEBLOCK, BLOCK):
                finish()
                pending = None
                head = f.read(min(esize, 8))
                n = 1
                while n <= 8 and not head[0] & (0x80 >> (n - 1)):
                    n += 1
                track = int.from_bytes(head[:n], "big") & ((1 << (7 * n)) - 1)
                if track in want:
                    raw = head + f.read(esize - len(head))
                    rel = int.from_bytes(raw[n:n + 2], "big", signed=True)
                    pending = [track, (cluster_ts + rel) * tick, None, raw[n + 3:]]
            elif eid == BLOCKDURATION and pending:
                pending[2] = int.from_bytes(f.read(esize), "big") * tick
            pos = data + esize
        finish()
    return cues


def _ts(s):
    ms = int(round(s * 1000))
    return f"{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02}.{ms % 1000:03}"


_ALLOWED = re.compile(r"&lt;(/?)([ibu])&gt;", re.I)
_ASS_TAGS = re.compile(r"\{[^}]*\}")


def _clean(text, ass=False):
    if ass:
        text = _ASS_TAGS.sub("", text).replace("\\N", "\n").replace("\\n", "\n").replace("\\h", " ")
    text = html.escape(re.sub(r"<(?!/?[ibu]>)[^>]*>", "", text, flags=re.I), quote=False)
    text = _ALLOWED.sub(lambda m: f"<{m.group(1)}{m.group(2).lower()}>", text)
    return "\n".join(line for line in text.replace("\r", "").split("\n") if line.strip())


def cues_to_vtt(cues, codec):
    ass = "ASS" in codec or "SSA" in codec
    packed = ass and codec.startswith("S_")  # Matroska stores ASS events as CSV rows
    out = ["WEBVTT", ""]
    cues = sorted(cues, key=lambda c: c[0])
    for i, (start, end, text) in enumerate(cues):
        if packed:  # ReadOrder, Layer, Style, Name, MarginL, MarginR, MarginV, Effect, Text
            text = text.split(",", 8)[-1]
        if end is None:
            end = min(cues[i + 1][0], start + 6) if i + 1 < len(cues) else start + 4
        text = _clean(text, ass)
        if text:
            out += [f"{_ts(start)} --> {_ts(end)}", text, ""]
    return "\n".join(out)


def _decode(raw):
    for enc in ("utf-8-sig", "utf-16") if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else ("utf-8-sig", "cp1252"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            pass
    return raw.decode("latin-1")


_SRT_TIME = re.compile(r"(\d+):(\d+):(\d+)[,.](\d+)")


def _secs(m):
    h, mi, s, frac = m.groups()
    return int(h) * 3600 + int(mi) * 60 + int(s) + int(frac) / 10 ** len(frac)


def external_to_vtt(p: Path):
    text = _decode(p.read_bytes()).replace("\r\n", "\n")
    if p.suffix.lower() == ".vtt":
        return text
    cues = []
    if p.suffix.lower() == ".srt":
        for block in re.split(r"\n\s*\n", text):
            lines = block.strip("\n").split("\n")
            for i, line in enumerate(lines):
                times = list(_SRT_TIME.finditer(line))
                if "-->" in line and len(times) == 2:
                    cues.append([_secs(times[0]), _secs(times[1]), "\n".join(lines[i + 1:])])
                    break
        return cues_to_vtt(cues, "S_TEXT/UTF8")
    fields = None  # .ass / .ssa
    for line in text.split("\n"):
        if line.startswith("Format:") and fields is None and "Text" in line:
            fields = [x.strip().lower() for x in line[7:].split(",")]
        elif line.startswith("Dialogue:") and fields:
            parts = line[9:].split(",", len(fields) - 1)
            row = dict(zip(fields, (x.strip() if f != "text" else x for x, f in zip(parts, fields))))
            t = [re.match(r"(\d+):(\d+):(\d+)[.](\d+)", row.get(k, "")) for k in ("start", "end")]
            if all(t):
                cues.append([_secs(t[0]), _secs(t[1]), row.get("text", "")])
    return cues_to_vtt(cues, "ASS")
