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

# Disc ids at the start of a file name, e.g. "SC8001-01 - Artist - Title"
DISC_ID_RE = re.compile(r"^[A-Z]{0,5}[\s_-]?\d{3,}[\w-]*$")


def song_id_for(path):
    return hashlib.sha1(os.path.normcase(os.path.abspath(path)).encode("utf-8")).hexdigest()[:12]


def parse_name(base):
    """'Artist - Title' -> (artist, title). Drops a leading disc id."""
    parts = [p.strip() for p in re.split(r"\s+-\s+|_-_", base) if p.strip()]
    if len(parts) >= 3 and DISC_ID_RE.match(parts[0]):
        parts = parts[1:]
    if len(parts) >= 2:
        return parts[0], " - ".join(parts[1:])
    return "", base.strip()


def _norm(text):
    return re.sub(r"[^\w\s]", " ", (text or "").casefold())


class Library:
    def __init__(self, folders_fn):
        self.folders_fn = folders_fn  # returns the list of folders to scan
        self.songs = {}
        self.lock = threading.Lock()
        self.scanning = False

    # ---------- scanning ----------
    def scan(self):
        self.scanning = True
        found = {}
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
                        artist, title = parse_name(base)
                        meta_path = song.get("meta_path")
                        if meta_path:
                            try:
                                with open(meta_path, "r", encoding="utf-8") as mf:
                                    meta = json.load(mf)
                                artist = meta.get("artist", artist) or artist
                                title = meta.get("title", title) or title
                                song["created"] = True
                            except Exception:
                                pass
                        sid = song_id_for(path)
                        song.update({"id": sid, "artist": artist, "title": title,
                                     "search": _norm(f"{artist} {title}")})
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
