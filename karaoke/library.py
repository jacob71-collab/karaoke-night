"""Scans karaoke folders and keeps a searchable song index.

Recognised songs:
  * Video files (.mp4 .m4v .webm .mkv .mov) - karaoke videos with lyrics burned in
  * MP3+G pairs: song.mp3 + song.cdg
  * Audio + lyrics: song.mp3 + song.lrc (synced) or song.txt (plain), e.g. tracks made with Create Track
Audio files with no lyrics/graphics next to them are ignored (they are probably original songs:
use Create Track on them instead).
"""
import hashlib
import json
import os
import re
import threading

VIDEO_EXT = {".mp4", ".m4v", ".webm", ".mkv", ".mov"}
AUDIO_EXT = {".mp3", ".m4a", ".ogg", ".opus", ".wav", ".flac", ".aac"}

# Disc codes in file names, e.g. "SC8001-01 - Artist - Title" or "Artist - Title - CB30001-05"
DISC_ID_RE = re.compile(r"^[A-Z]{1,6}[\s_-]?\d{2,}[A-Z]?(?:[\s_-]?\d{1,3})?$")
LEAD_ID_RE = re.compile(r"^([A-Z]{1,6}[_-]?\d{2,}[A-Z]?(?:[_-]\d{1,3})?)\s+(.+)$")

# Well-known karaoke brands by disc-code prefix. More can be added in Settings → "Karaoke brand codes".
BRANDS = {
    "SC": "Sound Choice",
    "CB": "Chartbuster",
    "SF": "Sunfly",
    "PHM": "Pop Hits Monthly",
    "THM": "Top Hits Monthly",
}


def song_id_for(path):
    return hashlib.sha1(os.path.normcase(os.path.abspath(path)).encode("utf-8")).hexdigest()[:12]


def parse_filename(base):
    """'SC8001-01 - Artist - Title' -> (artist, title, disc code or None)."""
    parts = [p.strip() for p in re.split(r"\s+-\s+|_-_", base) if p.strip()]
    disc = None
    if len(parts) >= 3 and DISC_ID_RE.match(parts[0]):
        disc = parts.pop(0)
    elif len(parts) >= 3 and DISC_ID_RE.match(parts[-1]):
        disc = parts.pop()
    elif parts:
        m = LEAD_ID_RE.match(parts[0])                 # "SC8001-01 Artist - Title"
        if m and len(parts) >= 2:
            disc, parts[0] = m.group(1), m.group(2).strip()
    if len(parts) >= 2:
        return parts[0], " - ".join(parts[1:]), disc
    return "", (parts[0] if parts else base.strip()), disc


def parse_name(base):
    """'Artist - Title' -> (artist, title), without the disc code."""
    artist, title, _disc = parse_filename(base)
    return artist, title


def parse_brand_codes(text):
    """Settings text like 'SGB = Sing Hits' (one per line) -> {"SGB": "Sing Hits"}."""
    out = {}
    for line in (text or "").splitlines():
        if "=" in line:
            code, name = line.split("=", 1)
            code, name = code.strip().upper(), name.strip()
            if re.fullmatch(r"[A-Z]{1,6}", code) and name:
                out[code] = name
    return out


def version_label(disc, brands):
    """'SC8001-01' -> 'Sound Choice · SC8001-01'; unknown brands show just the code."""
    m = re.match(r"[A-Z]+", disc or "")
    brand = brands.get(m.group(0)) if m else None
    return f"{brand} · {disc}" if brand else disc


def _norm(text):
    return re.sub(r"[^\w\s]", " ", (text or "").casefold())


class Library:
    def __init__(self, folders_fn, brands_fn=lambda: ""):
        self.folders_fn = folders_fn  # returns the list of folders to scan
        self.brands_fn = brands_fn    # returns the extra brand codes from Settings
        self.songs = {}
        self.lock = threading.Lock()
        self.scanning = False

    # ---------- scanning ----------
    def scan(self):
        self.scanning = True
        found = {}
        brands = dict(BRANDS)
        brands.update(parse_brand_codes(self.brands_fn()))
        try:
            for folder in self.folders_fn():
                if not folder or not os.path.isdir(folder):
                    continue
                for root, _dirs, files in os.walk(folder):
                    lower = {f.lower(): f for f in files}

                    def sibling(base, ext):
                        name = lower.get((base + ext).lower())
                        return os.path.join(root, name) if name else None

                    for f in files:
                        base, ext = os.path.splitext(f)
                        ext = ext.lower()
                        if base.lower().endswith(".vocals"):
                            continue
                        path = os.path.join(root, f)
                        song = None
                        if ext in VIDEO_EXT:
                            song = {"kind": "video", "media": path}
                        elif ext in AUDIO_EXT:
                            cdg = sibling(base, ".cdg")
                            lrc = sibling(base, ".lrc")
                            txt = sibling(base, ".txt")
                            meta = sibling(base, ".karaoke.json")
                            if cdg:
                                song = {"kind": "cdg", "media": path, "cdg": cdg}
                            elif lrc or txt or meta:
                                song = {"kind": "audio", "media": path, "lyrics": lrc or txt}
                            if song is not None:
                                vocals = None
                                for vext in AUDIO_EXT:
                                    vocals = sibling(base + ".vocals", vext)
                                    if vocals:
                                        break
                                song["vocals"] = vocals
                                song["meta_path"] = meta
                        if song is None:
                            continue
                        artist, title, disc = parse_filename(base)
                        if disc:
                            version = version_label(disc, brands)
                        elif os.path.normcase(root) != os.path.normcase(folder):
                            version = os.path.basename(root)       # e.g. a "Sunfly Vol 12" folder
                        else:
                            version = ""
                        meta_path = song.get("meta_path")
                        if meta_path:
                            try:
                                with open(meta_path, "r", encoding="utf-8") as mf:
                                    meta = json.load(mf)
                                artist = meta.get("artist", artist) or artist
                                title = meta.get("title", title) or title
                                song["created"] = True
                                version = "Made with Create Track"
                            except Exception:
                                pass
                        sid = song_id_for(path)
                        song.update({"id": sid, "artist": artist, "title": title, "version": version,
                                     "file": os.path.basename(path),
                                     "search": _norm(f"{artist} {title} {version}")})
                        found[sid] = song
        finally:
            with self.lock:
                self.songs = found
            self.scanning = False
        return len(found)

    # ---------- queries ----------
    def get(self, sid):
        with self.lock:
            return self.songs.get(sid)

    def count(self):
        with self.lock:
            return len(self.songs)

    @staticmethod
    def public(song):
        return {
            "id": song["id"], "kind": song["kind"], "artist": song["artist"], "title": song["title"],
            "version": song.get("version", ""), "file": song.get("file", ""),
            "has_lyrics": bool(song.get("lyrics")) or song["kind"] in ("video", "cdg"),
            "has_vocals": bool(song.get("vocals")), "created": bool(song.get("created")),
            "lyrics_kind": ("synced" if (song.get("lyrics") or "").lower().endswith(".lrc")
                            else "plain" if song.get("lyrics") else None),
        }

    def search(self, query, limit=60):
        tokens = _norm(query).split()
        with self.lock:
            songs = list(self.songs.values())
        if tokens:
            songs = [s for s in songs if all(t in s["search"] for t in tokens)]
            # titles/artists that start with the query first
            q = " ".join(tokens)
            songs.sort(key=lambda s: (not (_norm(s["title"]).startswith(q) or _norm(s["artist"]).startswith(q)),
                                      s["artist"].casefold(), s["title"].casefold()))
        else:
            songs.sort(key=lambda s: (s["artist"].casefold(), s["title"].casefold()))
        return [self.public(s) for s in songs[:limit]], len(songs)
