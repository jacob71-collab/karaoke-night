"""The web server that ties everything together.

Pages:
  /host     host controls (only from this PC)
  /display  the TV screen (only from this PC unless remote_display is on)
  /         guest page for phones (anyone on the same Wi-Fi)
"""
import asyncio
import concurrent.futures
import contextlib
import io
import json
import os
import re
import secrets
import shutil
import socket
import time
import urllib.parse
import uuid

from fastapi import FastAPI, File, Form, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from . import online
from .config import Config, DEFAULTS
from .creator import INPUT_EXT, MODES, AutoImporter, Creator
from .library import AUDIO_EXT, Library, song_id_for
from .spotify import Spotify, SpotifyError
from .state import State
from .tunnel import Tunnel
from .updater import RESTART_EXIT_CODE, Updater

LOCAL_HOSTS = {"127.0.0.1", "::1", "localhost", "testclient"}


def lan_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))  # no packets are sent; this just picks the Wi-Fi/LAN address
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


class Problem(Exception):
    pass


class KaraokeApp:
    def __init__(self, base_dir, port=None):
        self.base = base_dir
        self.data_dir = os.path.join(base_dir, "data")
        self.static_dir = os.path.join(base_dir, "static")
        self.library_dir = os.path.join(base_dir, "library")
        for d in (self.data_dir, self.library_dir, os.path.join(self.library_dir, "Created")):
            os.makedirs(d, exist_ok=True)
        self.config = Config(os.path.join(self.data_dir, "config.json"))
        self.port = port or self.config["port"]
        self.prefs_path = os.path.join(self.data_dir, "prefs.json")
        self.prefs = self._load_json(self.prefs_path, {})
        # YouTube videos that refused to play here; hidden from searches from then on.
        self.yt_blocked_path = os.path.join(self.data_dir, "youtube_blocked.json")
        self.yt_blocked = set(self._load_json(self.yt_blocked_path, []))
        # YouTube videos that passed a test play here (id -> when), so they aren't tested again for 30 days.
        self.yt_ok_path = os.path.join(self.data_dir, "youtube_ok.json")
        self.yt_ok = {k: v for k, v in self._load_json(self.yt_ok_path, {}).items() if time.time() - v < 30 * 86400}
        self.yt_unknown = set()      # tests that couldn't finish (e.g. no internet); not blocked, just unverified
        self.yt_queue = []           # videos waiting to be test-played by the TV window
        self.yt_testing = None       # (video id, when the test started)
        self.library = Library(lambda: [self.library_dir] + [f for f in self.config["library_folders"] if f],
                               lambda: self.config["brand_codes"])
        self.state = State(os.path.join(self.data_dir, "state.json"))
        # Singer history across nights (on phones, and to remember each singer's key for a song)
        self.history_path = os.path.join(self.data_dir, "history.json")
        self.singer_history = self._load_json(self.history_path, {})
        self.state.on_sung = self._record_sung
        # Filler music from files
        self.filler_dir = os.path.join(base_dir, "filler-music")
        os.makedirs(self.filler_dir, exist_ok=True)
        self.filler_tracks = {}
        self.filler_info = {"state": "off", "title": ""}
        self.loop = None
        self.clients = {}            # websocket -> {"role": host|display|guest, "token": str}
        self.player = {}             # last status reported by the TV display
        self.auto_task = None
        self.auto_at = None
        self.declined = []           # recently declined requests, shown on the guest's phone
        self._pending = False
        self.spotify = Spotify(self.data_dir, self.config)
        self.sp_exec = concurrent.futures.ThreadPoolExecutor(1, thread_name_prefix="spotify")  # keeps commands in order
        self.break_info = {"state": "off", "track": "", "artist": "", "device": "", "error": ""}
        self._sp_poll_at = 0
        self._sp_last_error = ""
        self.sdk = {"state": "off", "message": ""}   # in-app Spotify player status (reported by the TV window)
        self._fade_gen = 0           # bumps whenever a newer command should stop a fade-in
        self._starting = False       # a singer is being started (after the music fades out)
        self.public_port = self.port + 1   # guest-only server, used by the public link
        self.tunnel = Tunnel(self.data_dir, self.public_port, self.notify)
        self.tv = None               # TvWindow when running in app windows (set by main.py)
        self.updater = Updater(base_dir, self.config)
        self.version = self.updater.current_version()
        self._update_announced = None
        self.creator = Creator(base_dir, self.data_dir, self.config, self.notify, self._on_created)
        self.importer = AutoImporter(os.path.join(base_dir, "auto-import"), self.creator.incoming,
                                     self.creator, self.config)
        self.api = self._build()

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _load_json(path, default):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return default

    def _save_prefs(self):
        with open(self.prefs_path, "w", encoding="utf-8") as f:
            json.dump(self.prefs, f)

    def block_youtube(self, yt_id):
        self.yt_blocked.add(yt_id)
        with open(self.yt_blocked_path, "w", encoding="utf-8") as f:
            json.dump(sorted(self.yt_blocked), f)

    def lan_url(self):
        return f"http://{lan_ip()}:{self.port}/"

    # ------------------------------------------------------------------ singer history
    @staticmethod
    def _hkey(name):
        return (name or "").strip().casefold()

    def _record_sung(self, now):
        # A song skipped in its first 15 seconds doesn't count.
        if self.player.get("perf_id") == now.get("perf_id") and self.player.get("position", 99) < 15:
            return
        item = now.get("item") or {}
        entry = {"title": item.get("title"), "artist": item.get("artist"), "version": item.get("version", ""),
                 "source": item.get("source"), "song_id": item.get("song_id"), "yt_id": item.get("yt_id"),
                 "key": now.get("key", 0), "at": time.time()}
        rec = self.singer_history.setdefault(self._hkey(now.get("singer")), {"name": now.get("singer"), "songs": []})
        rec["name"] = now.get("singer")
        rec["songs"].append(entry)
        rec["songs"] = rec["songs"][-300:]
        try:
            tmp = self.history_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.singer_history, f)
            os.replace(tmp, self.history_path)
        except OSError as e:
            print(f"[history] couldn't save: {e}")

    def remembered_key(self, singer, item):
        """The key this singer last used for this exact song (0 if none)."""
        rec = self.singer_history.get(self._hkey(singer))
        if not rec:
            return 0
        for e in reversed(rec["songs"]):
            same = ((item.get("song_id") and e.get("song_id") == item.get("song_id"))
                    or (item.get("yt_id") and e.get("yt_id") == item.get("yt_id")))
            if same:
                return int(e.get("key") or 0)
        return 0

    def history_for(self, name, limit=100):
        rec = self.singer_history.get(self._hkey(name))
        out, seen = [], set()
        for e in reversed((rec or {}).get("songs", [])):
            ident = e.get("song_id") or e.get("yt_id") or f"{e.get('artist')}|{e.get('title')}"
            available = ((e.get("source") == "library" and self.library.get(e.get("song_id")) is not None)
                         or (e.get("source") == "youtube" and e.get("yt_id") not in self.yt_blocked))
            out.append({"title": e.get("title"), "artist": e.get("artist"), "version": e.get("version", ""),
                        "key": e.get("key", 0), "at": e.get("at"), "source": e.get("source"),
                        "song_id": e.get("song_id"), "yt_id": e.get("yt_id"), "available": available,
                        "again": ident in seen})
            seen.add(ident)
            if len(out) >= limit:
                break
        return out

    # ------------------------------------------------------------------ filler music from files
    def scan_filler(self):
        found = {}
        for folder in [self.filler_dir, (self.config["filler_folder"] or "").strip()]:
            if not folder or not os.path.isdir(folder):
                continue
            for root, _d, files in os.walk(folder):
                for f in files:
                    if os.path.splitext(f)[1].lower() in AUDIO_EXT:
                        path = os.path.join(root, f)
                        found[song_id_for(path)] = {"path": path, "title": os.path.splitext(f)[0]}
        self.filler_tracks = found
        return len(found)

    def filler_active(self):
        return (self.config["break_source"] == "files" and bool(self.config["spotify_enabled"])
                and bool(self.filler_tracks))

    # ------------------------------------------------------------------ YouTube test plays
    def yt_state(self, item):
        """'ok' (tested, plays here), 'checking' (test pending) or None (not YouTube / couldn't test)."""
        if item.get("source") != "youtube":
            return None
        vid = item.get("yt_id")
        if vid in self.yt_ok:
            return "ok"
        if vid in self.yt_unknown or vid in self.yt_blocked:
            return None
        return "checking"

    def queue_yt_check(self, vid):
        if not vid or vid in self.yt_ok or vid in self.yt_blocked or vid in self.yt_unknown:
            return
        if vid in self.yt_queue or (self.yt_testing and self.yt_testing[0] == vid):
            return
        self.yt_queue.append(vid)
        if self.loop:
            self.loop.call_soon_threadsafe(lambda: asyncio.ensure_future(self._dispatch_yt_check()))

    async def _dispatch_yt_check(self):
        """Ask the TV window to test-play the next video (one at a time)."""
        if self.yt_testing:
            vid, started = self.yt_testing
            if time.time() - started < 50:
                return
            self.yt_unknown.add(vid)                 # the test never reported back: leave it unverified
            self.yt_testing = None
            self.notify()
        while self.yt_queue:
            vid = self.yt_queue[0]
            if vid in self.yt_ok or vid in self.yt_blocked or not self._yt_still_wanted(vid):
                self.yt_queue.pop(0)
                continue
            display = next((ws for ws, i in self.clients.items() if i["role"] == "display" and i.get("hello")), None)
            if not display:
                return                               # tried again when the TV window connects
            self.yt_queue.pop(0)
            self.yt_testing = (vid, time.time())
            with contextlib.suppress(Exception):
                await display.send_json({"type": "yt_check", "yt_id": vid})
            return

    def _yt_still_wanted(self, vid):
        st = self.state
        return (any(it.get("yt_id") == vid for s in st.singers for it in s["queue"])
                or any(r["item"].get("yt_id") == vid for r in st.requests))

    async def handle_yt_result(self, msg):
        vid, result = msg.get("yt_id"), msg.get("result")
        if not self.yt_testing or self.yt_testing[0] != vid:
            return
        self.yt_testing = None
        if result == "ok":
            self.yt_ok[vid] = time.time()
            with open(self.yt_ok_path, "w", encoding="utf-8") as f:
                json.dump(self.yt_ok, f)
        elif result == "bad":
            self.block_youtube(vid)
            await self._remove_unplayable(vid, str(msg.get("message") or "YouTube won't play it here").rstrip("."))
        else:
            self.yt_unknown.add(vid)
        self.notify()
        await self._dispatch_yt_check()

    async def _remove_unplayable(self, vid, reason):
        """Take a video that failed its test out of every list, and tell whoever picked it."""
        st = self.state
        removed = []
        for s in st.singers:
            for it in [it for it in s["queue"] if it.get("yt_id") == vid]:
                st.remove_song(s["id"], it["uid"])
                removed.append((s["name"], it))
        for r in [r for r in st.requests if r["item"].get("yt_id") == vid]:
            st.take_request(r["id"])
            removed.append((r["name"], dict(r["item"], added_by=r.get("token"))))
        for name, it in removed:
            self.declined.append({"token": it.get("added_by"), "singer": name, "title": it.get("title"),
                                  "at": time.time(), "reason": "unplayable"})
            await self.toast(f"Removed “{it.get('title')}” for {name}: a test play showed {reason}. "
                             f"{'They were told on their phone to pick another version.' if it.get('added_by') not in (None, 'host', 'guest') else 'Pick another version for them.'}",
                             level="error")
        self.declined = self.declined[-200:]

    def guest_url(self):
        """What the QR code points to: the public link when it's up, otherwise this Wi-Fi."""
        if self.config["remote_guests"] and self.tunnel.state == "online" and self.tunnel.url:
            return f"{self.tunnel.url}/?code={self.join_code}"
        return self.lan_url()

    @property
    def join_code(self):
        code = str(self.config["remote_code"] or "")
        if not re.fullmatch(r"\d{4}", code):
            code = f"{secrets.randbelow(9000) + 1000}"
            self.config.update({"remote_code": code})
        return code

    def _on_created(self, path):
        self.library.scan()
        self.notify()
        return song_id_for(path)

    @staticmethod
    def is_public(conn):
        """True for visits that came in through the public guest link (the guest-only server)."""
        try:
            return bool(getattr(conn.app.state, "public", False))
        except Exception:
            return False

    def is_local(self, conn):
        if self.is_public(conn):
            return False                      # the tunnel connects from this PC, but it's never "local"
        client = conn.client
        return bool(client) and client.host in LOCAL_HOSTS

    def code_ok(self, conn, given=None):
        """Visits through the public link must carry tonight's join code (shown on the TV)."""
        if not self.is_public(conn):
            return True
        if given is None:
            given = conn.headers.get("x-join-code") or conn.query_params.get("code") or ""
        return str(given).strip() == self.join_code

    def media_for(self, item):
        if item.get("source") == "youtube":
            return {"kind": "youtube", "yt_id": item["yt_id"]}
        song = self.library.get(item.get("song_id"))
        if not song:
            return {"kind": "missing"}
        sid = song["id"]
        m = {"kind": song["kind"], "url": f"/media/{sid}/media"}
        if song.get("cdg"):
            m["cdg"] = f"/media/{sid}/cdg"
        if song.get("lyrics"):
            m["lyrics"] = f"/media/{sid}/lyrics"
            m["lyrics_kind"] = "synced" if song["lyrics"].lower().endswith(".lrc") else "plain"
        if song.get("vocals"):
            m["vocals"] = f"/media/{sid}/vocals"
        return m

    def make_item(self, song):
        if song.get("source") == "youtube":
            yt = online.parse_youtube_id(song.get("yt_id", ""))
            if not yt:
                raise Problem("That doesn't look like a YouTube video.")
            if yt in self.yt_blocked:
                raise Problem("That YouTube video can't be played outside YouTube. Try another version.")
            self.queue_yt_check(yt)
            return {"source": "youtube", "yt_id": yt, "kind": "youtube",
                    "title": (song.get("title") or "YouTube video")[:150],
                    "artist": (song.get("channel") or song.get("artist") or "YouTube")[:80]}
        s = self.library.get(song.get("song_id"))
        if not s:
            raise Problem("That song isn't in the library any more.")
        return {"source": "library", "song_id": s["id"], "kind": s["kind"],
                "title": s["title"], "artist": s["artist"], "version": s.get("version", "")}

    # ------------------------------------------------------------------ state for clients
    def now_payload(self, with_media):
        n = self.state.now
        if not n:
            return None
        item = n["item"]
        p = {"perf_id": n["perf_id"], "singer": n["singer"], "singer_id": n["singer_id"],
             "title": item.get("title"), "artist": item.get("artist"), "source": item.get("source"),
             "version": item.get("version", ""),
             "kind": item.get("kind"), "key": n["key"], "vocal": n["vocal"], "offset_ms": n["offset_ms"]}
        if with_media:
            p["media"] = self.media_for(item)
            if self.player.get("perf_id") == n["perf_id"]:
                p["position_hint"] = self.player.get("position", 0)
        return p

    def payload(self, info):
        role = info.get("role")
        st = self.state
        up = st.upcoming(30)
        base = {"type": "state", "role": role, "version": self.version, "status": st.status, "guest_url": self.guest_url(),
                "auto_at": self.auto_at, "server_time": time.time()}
        if role == "host":
            base.update({
                "now": self.now_payload(True),
                "upcoming": [{"singer": u["singer"], "singer_id": u["singer_id"], "title": u["item"].get("title"),
                              "artist": u["item"].get("artist"), "uid": u["item"]["uid"],
                              "version": u["item"].get("version", ""),
                              "source": u["item"].get("source"), "yt": self.yt_state(u["item"])} for u in up],
                "singers": [{"id": s["id"], "name": s["name"],
                             "queue": [dict(it, yt=self.yt_state(it)) for it in s["queue"]]} for s in st.singers],
                "next_id": st.next_id,
                "requests": [{"id": r["id"], "name": r["name"], "title": r["item"].get("title"),
                              "artist": r["item"].get("artist"), "kind": r["item"].get("kind"), "at": r["at"],
                              "yt": self.yt_state(r["item"])}
                             for r in st.requests],
                "approve_requests": bool(self.config["approve_requests"]),
                "tv_control": self.tv is not None,
                "break_source": self.config["break_source"],
                "filler": {"count": len(self.filler_tracks), **self.filler_info},
                "remote": {"enabled": bool(self.config["remote_guests"]), "code": self.join_code,
                           "lan_url": self.lan_url(), **self.tunnel.info()},
                "update": {"current": self.version, "latest": self.updater.latest, "installed": self.updater.installed},
                "spotify": {"connected": self.spotify.connected, "enabled": bool(self.config["spotify_enabled"]),
                            "in_app": bool(self.config["spotify_in_app"]), "can_stream": self.spotify.can_stream,
                            "sdk": self.sdk,
                            "starting": self._starting,
                            **self.break_info},
                "jobs": self.creator.public_jobs(),
                "displays": sum(1 for i in self.clients.values() if i["role"] == "display"),
                "guests": sum(1 for i in self.clients.values() if i["role"] == "guest"),
                "library_count": self.library.count(),
                "history": st.history[-15:][::-1],
                "player": self.player,
                "ffmpeg": bool(shutil.which("ffmpeg")),
                "youtube_search": bool(self.config["youtube_api_key"]),
                "auto_start_seconds": self.config["auto_start_seconds"],
            })
            return base
        base["now"] = self.now_payload(role == "display")
        if role == "display":
            base["join_code"] = self.join_code if self.guest_url() != self.lan_url() else None
            base["next_count"] = max(0, min(10, int(self.config["tv_next_count"] or 0)))
            base["filler"] = {"active": self.filler_active(),
                              "tracks": [{"id": k, "title": v["title"]} for k, v in self.filler_tracks.items()],
                              "volume": max(0, min(100, int(self.config["filler_volume"] or 0))) / 100,
                              "fade": float(self.config["spotify_fade_seconds"] or 0)}
            bg = self.config["bg_image"]
            bg_path = os.path.join(self.data_dir, bg) if bg else None
            base["background"] = (f"/background-image?v={int(os.path.getmtime(bg_path))}"
                                  if bg_path and os.path.exists(bg_path) else None)
            base["bg_dim"] = max(0, min(90, int(self.config["bg_dim"] or 0))) / 100
            base["ticker"] = {"messages": [m for m in self.config["ticker_messages"] if m.strip()],
                              "between": bool(self.config["ticker_enabled"]),
                              "during": bool(self.config["ticker_during_songs"])}
            base["spotify_sdk"] = bool(self.config["spotify_in_app"]) and self.spotify.can_stream
        base["upcoming"] = [{"singer": u["singer"], "title": u["item"].get("title"),
                             "artist": u["item"].get("artist")} for u in up[:12]]
        if role == "guest":
            token = info.get("token")
            mine = []
            for pos, u in enumerate(up):
                if token and u["item"].get("added_by") == token:
                    mine.append({"singer": u["singer"], "singer_id": u["singer_id"], "uid": u["item"]["uid"],
                                 "title": u["item"].get("title"), "artist": u["item"].get("artist"),
                                 "position": pos + 1, "yt": self.yt_state(u["item"])})
            base["mine"] = mine
            base["pending"] = [{"id": r["id"], "singer": r["name"], "title": r["item"].get("title"),
                                "artist": r["item"].get("artist"), "yt": self.yt_state(r["item"])}
                               for r in st.requests if token and r.get("token") == token]
            cutoff = time.time() - 1800
            base["declined"] = [{"title": d["title"], "singer": d["singer"], "reason": d.get("reason")} for d in self.declined
                                if token and d["token"] == token and d["at"] > cutoff]
            base["approve"] = bool(self.config["approve_requests"])
            base["youtube"] = bool(self.config["guest_youtube"])
            base["youtube_search"] = bool(self.config["guest_youtube"] and self.config["youtube_api_key"])
            base["max_songs"] = self.config["max_songs_per_singer"]
        return base

    def notify(self):
        """Thread-safe: push fresh state to every connected page (debounced)."""
        if not self.loop or self._pending:
            return
        self._pending = True
        self.loop.call_soon_threadsafe(lambda: asyncio.ensure_future(self._flush()))

    async def _flush(self):
        await asyncio.sleep(0.05)
        self._pending = False
        for ws, info in list(self.clients.items()):
            if not info.get("hello"):
                continue
            try:
                await ws.send_json(self.payload(info))
            except Exception:
                self.clients.pop(ws, None)

    async def send(self, role, message):
        for ws, info in list(self.clients.items()):
            if info["role"] == role and info.get("hello"):
                with contextlib.suppress(Exception):
                    await ws.send_json(message)

    async def cmd(self, cmd, **kw):
        await self.send("display", {"type": "cmd", "cmd": cmd, **kw})

    async def toast(self, message, ws=None, level="info"):
        msg = {"type": "toast", "message": message, "level": level}
        if ws is not None:
            with contextlib.suppress(Exception):
                await ws.send_json(msg)
        else:
            await self.send("host", msg)

    async def check_updates(self, announce=True):
        try:
            info = await asyncio.get_running_loop().run_in_executor(None, self.updater.check)
        except Exception as e:
            self.updater.error = str(e)
            raise
        if info["available"] and announce and self._update_announced != info["latest"]:
            self._update_announced = info["latest"]
            await self.toast(f"Karaoke Night {info['latest']} is available. Click “Update now” at the top of this window.")
        self.notify()
        return info

    async def _ticker(self):
        # Keeps Create Track progress moving on the host page, polls Spotify, and checks for updates.
        next_update_check = time.time() + 15
        while True:
            await asyncio.sleep(2)
            if self.creator.busy():
                self.notify()
            with contextlib.suppress(Exception):
                await self._poll_spotify()
            if self.yt_queue or self.yt_testing:
                with contextlib.suppress(Exception):
                    await self._dispatch_yt_check()
            if self.config["auto_check_updates"] and time.time() > next_update_check and not self.updater.installed:
                next_update_check = time.time() + 6 * 3600
                with contextlib.suppress(Exception):
                    await self.check_updates()

    # ------------------------------------------------------------------ auto start
    def cancel_auto(self):
        if self.auto_task:
            self.auto_task.cancel()
        self.auto_task, self.auto_at = None, None

    def schedule_auto(self):
        self.cancel_auto()
        secs = int(self.config["auto_start_seconds"] or 0)
        if secs > 0 and self.state.has_upcoming():
            self.auto_at = time.time() + secs

            async def go():
                await asyncio.sleep(secs)
                self.auto_task, self.auto_at = None, None
                if self.state.status != "playing" and self.state.has_upcoming():
                    await self.start_singer()
                    self.notify()

            self.auto_task = asyncio.ensure_future(go())

    # ------------------------------------------------------------------ Spotify break music
    def sp_ready(self):
        return (bool(self.config["spotify_enabled"]) and self.spotify.connected
                and self.config["break_source"] == "spotify")

    async def _sp(self, fn, *args):
        try:
            result = await asyncio.get_running_loop().run_in_executor(self.sp_exec, fn, *args)
            self.break_info["error"] = ""
            self._sp_last_error = ""
            return result
        except SpotifyError as e:
            self.break_info["error"] = str(e)
            if str(e) != self._sp_last_error:      # don't repeat the same message every break
                self._sp_last_error = str(e)
                await self.toast(f"Spotify: {e}", level="error")
            self.notify()
            raise
        except Exception as e:  # anything unexpected becomes a Spotify message, never a crash in the caller
            print(f"[spotify] unexpected error: {e!r}")
            raise SpotifyError(f"Something went wrong talking to Spotify ({e}).") from e

    def break_on(self, force=False):
        """Continue whatever Spotify was playing (between singers)."""
        if not (self.sp_ready() or (force and self.spotify.connected)):
            return

        self._fade_gen += 1
        gen = self._fade_gen

        async def go():
            vol = int(self.config["spotify_volume"] or 0) or None
            fade = float(self.config["spotify_fade_seconds"] or 0)
            with contextlib.suppress(SpotifyError):
                device = await self._sp(self.spotify.resume_break, vol, fade, lambda: self._fade_gen != gen)
                self.break_info.update(state="playing", device=device or "")
                self._sp_poll_at = 0
                self.notify()
        asyncio.ensure_future(go())

    def break_off(self, force=False):
        """Pause the music (a singer is starting)."""
        if not ((self.config["spotify_enabled"] or force) and self.spotify.connected):
            return

        asyncio.ensure_future(self.fade_out_music(force))

    async def fade_out_music(self, force=False):
        """Fade the break music out and pause it. Returns when it's quiet (or after a time limit)."""
        if not ((self.sp_ready() or force) and self.spotify.connected):
            return
        self._fade_gen += 1   # stop any fade-in that's still going
        fade = float(self.config["spotify_fade_seconds"] or 0)
        with contextlib.suppress(SpotifyError, asyncio.TimeoutError):
            await asyncio.wait_for(asyncio.shield(self._sp(self.spotify.fade_out_and_pause, fade)), fade + 6)
        self.break_info["state"] = "paused"
        self.notify()

    async def start_singer(self, sid=None, uid=None):
        """Fade the music out, then start the next singer (or a chosen song)."""
        if self._starting:
            return True   # a start is already under way (e.g. a double-click)
        self._starting = True
        self.notify()
        try:
            try:
                if self.break_info.get("state") == "playing":
                    await self.fade_out_music()
                elif self.sp_ready():
                    asyncio.ensure_future(self.fade_out_music())
            except Exception as e:  # Spotify trouble must never stop a singer from starting
                print(f"[spotify] fade before song failed: {e!r}")
            now = self.state.start(sid, uid)
            if now:
                key = self.remembered_key(now["singer"], now["item"])
                if key:
                    now["key"] = key
                    await self.toast(f"Key {key:+d} for {now['singer']}, the same as last time they sang this.")
            return now
        finally:
            self._starting = False

    async def _poll_spotify(self):
        if not self.spotify.connected or time.time() < self._sp_poll_at:
            return
        self._sp_poll_at = time.time() + (5 if self.state.status != "playing" else 20)
        try:
            np = await asyncio.get_running_loop().run_in_executor(self.sp_exec, self.spotify.now_playing)
        except Exception:
            return
        before = dict(self.break_info)
        if np:
            self.break_info.update(track=np["track"], artist=np["artist"], device=np["device"],
                                   state="playing" if np["playing"] else "paused")
        else:
            self.break_info.update(track="", artist="", state="off")
        if before != self.break_info:
            self.notify()

    # ------------------------------------------------------------------ host actions
    async def handle_action(self, msg, ws):
        a = msg.get("action")
        S = self.state
        now = S.now
        try:
            if a == "add_singer":
                S.add_singer(msg.get("name"))
            elif a == "remove_singer":
                S.remove_singer(msg.get("singer_id"))
            elif a == "rename_singer":
                S.rename_singer(msg.get("singer_id"), msg.get("name"))
            elif a == "move_singer":
                S.move_singer(msg.get("singer_id"), int(msg.get("dir", 1)))
            elif a == "reorder_singers":
                S.reorder(msg.get("order") or [])
            elif a == "set_next":
                S.set_next(msg.get("singer_id"))
            elif a == "add_song":
                item = self.make_item(msg.get("song") or {})
                sid = msg.get("singer_id")
                if not sid:
                    sid = S.add_singer(msg.get("singer_name"))["id"]
                S.add_song(sid, item, "host")
                await self.toast(f"Added “{item['title']}” for {S.singer(sid)['name']}.", ws)
            elif a == "accept_request":
                r = S.take_request(msg.get("id"))
                if r:
                    self._accept_request(r)
            elif a == "accept_all":
                for r in list(S.requests):
                    if S.take_request(r["id"]):
                        self._accept_request(r)
            elif a == "decline_request":
                r = S.take_request(msg.get("id"))
                if r:
                    self.declined.append({"token": r.get("token"), "singer": r["name"],
                                          "title": r["item"].get("title"), "at": time.time()})
                    self.declined = self.declined[-200:]
            elif a == "set_approve":
                self.config.update({"approve_requests": bool(msg.get("value"))})
            elif a == "check_updates":
                try:
                    info = await self.check_updates(announce=False)
                except Exception as e:
                    raise Problem(f"Couldn't check for updates: {e}")
                await self.toast(f"Update available: {info['latest']}." if info["available"]
                                 else f"You have the latest version ({info['current']}).", ws)
            elif a == "install_update":
                await self.toast("Downloading the update…", ws)
                try:
                    v = await asyncio.get_running_loop().run_in_executor(None, self.updater.install)
                except Exception as e:
                    raise Problem(f"The update failed and nothing was changed: {e}")
                await self.toast(f"Version {v} is installed. Restart Karaoke Night to use it.", ws)
            elif a == "restart_app":
                await self.toast("Restarting…", ws)
                self.state.save()
                with open(os.path.join(self.data_dir, "restarting"), "w") as f:
                    f.write(str(time.time()))
                self.tunnel.stop()
                asyncio.get_running_loop().call_later(0.8, lambda: os._exit(RESTART_EXIT_CODE))
            elif a == "set_remote":
                on = bool(msg.get("value"))
                self.config.update({"remote_guests": on})
                if on:
                    self.tunnel.start()
                else:
                    self.tunnel.stop()
            elif a == "new_join_code":
                self.config.update({"remote_code": f"{secrets.randbelow(9000) + 1000}"})
                await self.toast(f"New join code: {self.join_code}. Guests who joined with the old one must scan again.", ws)
            elif a in ("tv_move", "tv_fullscreen"):
                if not self.tv:
                    raise Problem("Moving the TV window only works when Karaoke Night runs in its own windows.")
                loop = asyncio.get_running_loop()
                try:
                    if a == "tv_move":
                        await loop.run_in_executor(None, self.tv.move_to, int(msg.get("index", 0)), True)
                    else:
                        await loop.run_in_executor(None, self.tv.toggle_fullscreen)
                except ValueError as e:
                    raise Problem(str(e))
                await ws.send_json({"type": "screens", **(await loop.run_in_executor(None, self.tv.screens))})
            elif a == "remove_song":
                S.remove_song(msg.get("singer_id"), msg.get("uid"))
            elif a == "move_song":
                S.move_song(msg.get("singer_id"), msg.get("uid"), int(msg.get("dir", 1)))
            elif a == "start_next":
                self.cancel_auto()
                if not S.has_upcoming():
                    raise Problem("Nobody has a song queued.")
                if not await self.start_singer():
                    raise Problem("Nobody has a song queued.")
            elif a == "play_now":
                self.cancel_auto()
                if not await self.start_singer(msg.get("singer_id"), msg.get("uid")):
                    raise Problem("That song isn't queued any more.")
            elif a == "stop":
                S.finish()
                await self.cmd("stop")
                self.schedule_auto()
                self.break_on()
            elif a == "requeue":
                S.requeue_current()
                await self.cmd("stop")
                self.break_on()
            elif a == "break_play":
                if S.status == "playing":
                    raise Problem("A song is playing. Break music starts again when it ends.")
                self.break_on(force=True)
            elif a == "break_pause":
                self.break_off(force=True)
            elif a == "break_next":
                with contextlib.suppress(SpotifyError):
                    await self._sp(self.spotify.next_track)
                    self._sp_poll_at = time.time() + 1
            elif a == "set_break_enabled":
                on = bool(msg.get("value"))
                self.config.update({"spotify_enabled": on})
                if on and S.status != "playing":
                    self.break_on()
                elif not on and self.config["break_source"] == "spotify":
                    self.break_off(force=True)
            elif a in ("pause", "resume", "restart"):
                await self.cmd(a)
            elif a == "seek":
                await self.cmd("seek", value=float(msg.get("value", 0)))
            elif a == "set_key" and now:
                now["key"] = max(-6, min(6, int(msg.get("value", 0))))
                await self.cmd("key", value=now["key"])
            elif a == "set_vocal" and now:
                now["vocal"] = max(0.0, min(1.0, float(msg.get("value", 0))))
                await self.cmd("vocal", value=now["vocal"])
            elif a == "set_offset" and now:
                now["offset_ms"] = max(-15000, min(15000, int(msg.get("value", 0))))
                sid = now["item"].get("song_id")
                if sid:
                    self.prefs.setdefault(sid, {})["offset_ms"] = now["offset_ms"]
                    self._save_prefs()
                await self.cmd("offset", value=now["offset_ms"])
            elif a == "set_volume":
                await self.cmd("volume", value=max(0.0, min(1.0, float(msg.get("value", 1)))))
            elif a == "clear_night":
                self.cancel_auto()
                S.clear()
                await self.cmd("stop")
                self.break_on()
            elif a == "rescan":
                n = await asyncio.get_running_loop().run_in_executor(None, self.library.scan)
                f = await asyncio.get_running_loop().run_in_executor(None, self.scan_filler)
                await self.toast(f"Library scanned: {n} songs, {f} filler tracks.", ws)
            elif a == "filler_cmd":
                if msg.get("value") in ("play", "pause", "next"):
                    await self.cmd("filler", value=msg["value"])
            elif a == "set_break_source":
                if msg.get("value") in ("spotify", "files", "off"):
                    old = self.config["break_source"]
                    self.config.update({"break_source": msg["value"]})
                    if old == "spotify" and msg["value"] != "spotify":
                        self.break_off(force=True)
                    elif msg["value"] == "spotify" and S.status != "playing":
                        self.break_on()
            elif a == "announce":
                text = str(msg.get("text") or "").strip()[:300]
                if text:
                    await self.cmd("announce", value=text)
                    await self.toast("Announcement sent to the TV.", ws)
            elif a == "dismiss_jobs":
                self.creator.dismiss_finished()
            elif a == "cancel_auto":
                self.cancel_auto()
            elif a == "fetch_lyrics":
                await self._fetch_lyrics(msg, ws)
            else:
                return
        except Problem as e:
            await self.toast(str(e), ws, "error")
        except ValueError as e:
            await self.toast(str(e), ws, "error")
        if a == "start_next" or a == "play_now":
            n = S.now
            if n and n["item"].get("song_id"):
                n["offset_ms"] = self.prefs.get(n["item"]["song_id"], {}).get("offset_ms", 0)
        self.notify()

    def _accept_request(self, r):
        singer = self.state.add_singer(r["name"], r.get("token"))
        self.state.add_song(singer["id"], r["item"], r.get("token") or "guest")

    async def _fetch_lyrics(self, msg, ws):
        song = self.library.get(msg.get("song_id"))
        if not song or song["kind"] != "audio":
            raise Problem("Lyrics can only be fetched for audio tracks.")
        artist = msg.get("artist") or song["artist"]
        title = msg.get("title") or song["title"]

        def work():
            duration = None
            try:
                import mutagen
                f = mutagen.File(song["media"])
                duration = f.info.length if f else None
            except Exception:
                pass
            return online.find_lyrics(artist, title, duration)

        lyr = await asyncio.get_running_loop().run_in_executor(None, work)
        if not lyr:
            raise Problem(f"No lyrics found for {artist} – {title}.")
        base = os.path.splitext(song["media"])[0]
        for ext in (".lrc", ".txt"):
            with contextlib.suppress(OSError):
                os.remove(base + ext)
        if lyr.get("synced"):
            with open(base + ".lrc", "w", encoding="utf-8") as f:
                f.write(lyr["synced"])
            text = "Synced lyrics saved."
        else:
            with open(base + ".txt", "w", encoding="utf-8") as f:
                f.write(lyr["plain"])
            text = "Only unsynced lyrics were found; saved them."
        await asyncio.get_running_loop().run_in_executor(None, self.library.scan)
        await self.toast(text, ws)

    async def handle_sdk(self, msg):
        """Status of the in-app Spotify player, reported by the TV window."""
        state, message = msg.get("state", "off"), msg.get("message", "")
        before = self.sdk.get("state")
        self.sdk = {"state": state, "message": message}
        if state == "ready" and msg.get("device_id"):
            self._sdk_last_error = None
            self.spotify.sdk_device_id = msg["device_id"]
            if before != "ready":
                await self.toast("🎵 The in-app Spotify player is ready. Break music now plays from the TV window.")
                if self.state.status != "playing" and self.sp_ready():
                    self.break_on()
        elif state in ("error", "off", "starting"):
            if self.spotify.sdk_device_id and state != "starting":
                self.spotify.sdk_device_id = None
            if state == "error" and message != getattr(self, "_sdk_last_error", None):
                self._sdk_last_error = message      # say each problem once, even if it keeps retrying
                await self.toast(f"In-app Spotify player: {message} Using the Spotify app on this PC instead.",
                                 level="error")
        self.notify()

    async def handle_player(self, msg):
        ev = msg.get("event")
        if ev == "sdk":
            await self.handle_sdk(msg)
            return
        if ev == "yt_check":
            await self.handle_yt_result(msg)
            return
        if ev == "filler":
            self.filler_info = {"state": msg.get("state", "off"), "title": msg.get("title", "")}
            self.notify()
            return
        now = self.state.now
        current = bool(now) and msg.get("perf_id") == now["perf_id"]
        if ev == "status" and current:
            self.player = {"perf_id": now["perf_id"], "position": msg.get("position", 0),
                           "duration": msg.get("duration", 0), "paused": bool(msg.get("paused")),
                           "needs_click": bool(msg.get("needs_click"))}
            await self.send("host", {"type": "player", **self.player})
        elif ev == "ended" and current:
            self.state.finish()
            self.player = {}
            self.schedule_auto()
            self.break_on()
            self.notify()
        elif ev == "error" and current:
            item = now["item"]
            reason = str(msg.get("message") or "unknown error").rstrip(". ")
            if item.get("source") == "youtube" and msg.get("code") in (2, 5, 100, 101, 150, 152, 153):
                # YouTube refused this video: hide it from future searches and move straight on.
                self.block_youtube(item["yt_id"])
                self.state.finish()
                self.player = {}
                await self.cmd("stop")
                self.schedule_auto()
                self.break_on()
                self.notify()
                await self.toast(f"Skipped “{item.get('title')}” for {now['singer']}: {reason}. "
                                 "It won't appear in YouTube searches again. Pick another version for them.",
                                 level="error")
            else:
                await self.toast(f"Couldn't play “{item.get('title')}”: {reason}. Press End song to move on.",
                                 level="error")

    # ------------------------------------------------------------------ web app
    def _build(self):
        @contextlib.asynccontextmanager
        async def lifespan(_app):
            self.loop = asyncio.get_running_loop()
            await self.loop.run_in_executor(None, self.library.scan)
            await self.loop.run_in_executor(None, self.scan_filler)
            if self.config["remote_guests"]:
                self.tunnel.start()
            for vid in {it.get("yt_id") for sg in self.state.singers for it in sg["queue"]} | \
                    {r["item"].get("yt_id") for r in self.state.requests}:
                self.queue_yt_check(vid)
            ticker = asyncio.ensure_future(self._ticker())
            yield
            ticker.cancel()

        app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
        app.mount("/static", StaticFiles(directory=self.static_dir), name="static")
        static = self.static_dir

        def page(name):
            return FileResponse(os.path.join(static, name), headers={"Cache-Control": "no-store"})

        @app.get("/")
        async def guest_page():
            return page("request.html")

        @app.get("/host")
        async def host_page(request: Request):
            if not self.is_local(request):
                return RedirectResponse("/")
            return page("host.html")

        @app.get("/display")
        async def display_page(request: Request):
            if not (self.is_local(request) or self.config["remote_display"]):
                return RedirectResponse("/")
            return page("display.html")

        @app.get("/favicon.ico")
        async def favicon():
            svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><rect width="64" height="64" rx="14" '
                   'fill="#ff4fa3"/><text x="32" y="44" font-size="34" text-anchor="middle">🎤</text></svg>')
            return Response(svg, media_type="image/svg+xml")

        @app.get("/api/qr.svg")
        async def qr():
            import segno
            buf = io.BytesIO()
            segno.make(self.guest_url(), error="m").save(buf, kind="svg", scale=10, border=2,
                                                         dark="#14101f", light="#ffffff")
            return Response(buf.getvalue(), media_type="image/svg+xml", headers={"Cache-Control": "no-store"})

        def need_code():
            return JSONResponse({"error": "Enter the code shown on the TV.", "need_code": True}, 401)

        @app.get("/api/search")
        async def search(request: Request, q: str = "", limit: int = 60):
            if not self.code_ok(request):
                return need_code()
            results, total = self.library.search(q, max(1, min(limit, 300)))
            return {"results": results, "total": total, "scanning": self.library.scanning}

        @app.get("/api/youtube/search")
        async def yt_search(request: Request, q: str):
            if not self.code_ok(request):
                return need_code()
            local = self.is_local(request)
            if not local and not self.config["guest_youtube"]:
                return JSONResponse({"error": "YouTube requests are turned off."}, 403)
            key = self.config["youtube_api_key"]
            if not key:
                return JSONResponse({"error": "YouTube search needs an API key (see Settings). "
                                              "You can still paste a YouTube link."}, 400)
            try:
                res = await asyncio.get_running_loop().run_in_executor(
                    None, lambda: online.youtube_search(key, q, region=self.config["youtube_region"].upper(),
                                                        blocked=self.yt_blocked))
            except Exception as e:
                return JSONResponse({"error": str(e)}, 502)
            return {"results": res}

        @app.get("/api/youtube/info")
        async def yt_info(request: Request, url: str):
            if not self.code_ok(request):
                return need_code()
            yt = online.parse_youtube_id(url)
            if not yt:
                return JSONResponse({"error": "That doesn't look like a YouTube link."}, 400)
            try:
                return await asyncio.get_running_loop().run_in_executor(None, online.youtube_info, yt)
            except Exception as e:
                return JSONResponse({"error": str(e)}, 400)

        @app.post("/api/request")
        async def guest_request(request: Request):
            if not self.code_ok(request):
                return need_code()
            body = await request.json()
            name = (body.get("name") or "").strip()
            token = (body.get("token") or "")[:64] or None
            song = body.get("song") or {}
            if not name:
                return JSONResponse({"error": "Enter your name first."}, 400)
            if song.get("source") == "youtube" and not self.config["guest_youtube"]:
                return JSONResponse({"error": "YouTube requests are turned off tonight."}, 403)
            try:
                item = self.make_item(song)
                existing = self.state.singer_by_name(name)
                waiting = (len(existing["queue"]) if existing else 0) + self.state.pending_count(name)
                limit = int(self.config["max_songs_per_singer"] or 0)
                if limit and waiting >= limit:
                    return JSONResponse({"error": f"You already have {limit} songs waiting. "
                                                  "Sing one first!"}, 400)
                if self.config["approve_requests"]:
                    self.state.add_request(name, token, item)
                    self.notify()
                    await self.toast(f"{name} wants to sing “{item['title']}”. Accept or decline it under "
                                     "Song requests.")
                    return {"ok": True, "pending": True}
                singer = self.state.add_singer(name, token)
                self.state.add_song(singer["id"], item, token or "guest")
            except (Problem, ValueError) as e:
                return JSONResponse({"error": str(e)}, 400)
            self.notify()
            await self.toast(f"{singer['name']} requested “{item['title']}”.")
            return {"ok": True, "singer_id": singer["id"]}

        @app.post("/api/request/remove")
        async def guest_remove(request: Request):
            if not self.code_ok(request):
                return need_code()
            body = await request.json()
            if body.get("request_id"):
                ok = self.state.cancel_request(body["request_id"], body.get("token") or "")
            else:
                ok = self.state.remove_song(body.get("singer_id"), body.get("uid"), token=body.get("token") or "")
            self.notify()
            return {"ok": ok}

        @app.post("/api/create")
        async def create(request: Request, files: list[UploadFile] = File(...), artist: str = Form(""),
                         title: str = Form(""), mode: str = Form("karaoke")):
            if not self.is_local(request):
                return JSONResponse({"error": "Only the host PC can create tracks."}, 403)
            jobs = []
            for uf in files:
                name = os.path.basename(uf.filename or "song")
                if os.path.splitext(name)[1].lower() not in INPUT_EXT:
                    return JSONResponse({"error": f"{name}: not an audio or video file."}, 400)
                dest = os.path.join(self.creator.incoming, f"{uuid.uuid4().hex[:8]}_{name}")
                with open(dest, "wb") as out:
                    shutil.copyfileobj(uf.file, out, 1024 * 1024)
                single = len(files) == 1
                jobs.append(self.creator.submit(dest, name, artist if single else "", title if single else "",
                                                mode)["id"])
            return {"ok": True, "jobs": jobs}

        @app.get("/spotify/login")
        async def spotify_login(request: Request):
            if not self.is_local(request):
                return RedirectResponse("/")
            try:
                return RedirectResponse(self.spotify.login_url(self.port))
            except SpotifyError as e:
                return RedirectResponse("/host?spotify_error=" + urllib.parse.quote(str(e)))

        @app.get("/spotify/callback")
        async def spotify_callback(request: Request, code: str = "", state: str = "", error: str = ""):
            if error:
                msg = "Spotify sign-in was cancelled." if error == "access_denied" else f"Spotify sign-in failed: {error}"
                return RedirectResponse("/host?spotify_error=" + urllib.parse.quote(msg))
            try:
                await asyncio.get_running_loop().run_in_executor(self.sp_exec, self.spotify.finish_login, code, state)
            except SpotifyError as e:
                return RedirectResponse("/host?spotify_error=" + urllib.parse.quote(str(e)))
            self._sp_last_error = ""
            self.break_info["error"] = ""
            self.notify()
            if self.state.status != "playing":
                self.break_on()
            return RedirectResponse("/host?spotify=connected")

        @app.get("/api/spotify/status")
        async def spotify_status(request: Request):
            if not self.is_local(request):
                return JSONResponse({"error": "forbidden"}, 403)
            out = {"client_id_set": bool(self.spotify.client_id), "connected": self.spotify.connected,
                   "redirect_uri": self.spotify.redirect_uri(self.port), "profile": None}
            if self.spotify.connected:
                loop = asyncio.get_running_loop()
                with contextlib.suppress(Exception):
                    out["profile"] = await loop.run_in_executor(self.sp_exec, self.spotify.profile)
            return out

        @app.get("/api/spotify/token")
        async def spotify_token(request: Request):
            # Only the TV window asks for this, to run the in-app player.
            if not (self.is_local(request) or self.config["remote_display"]):
                return JSONResponse({"error": "forbidden"}, 403)
            try:
                token = await asyncio.get_running_loop().run_in_executor(self.sp_exec, self.spotify.access_token)
            except SpotifyError as e:
                return JSONResponse({"error": str(e)}, 400)
            return JSONResponse({"access_token": token}, headers={"Cache-Control": "no-store"})

        @app.get("/api/spotify/devices")
        async def spotify_devices(request: Request):
            if not self.is_local(request):
                return JSONResponse({"error": "forbidden"}, 403)
            try:
                return {"devices": await asyncio.get_running_loop().run_in_executor(self.sp_exec, self.spotify.device_list)}
            except SpotifyError as e:
                return JSONResponse({"error": str(e)}, 400)

        @app.post("/api/spotify/disconnect")
        async def spotify_disconnect(request: Request):
            if not self.is_local(request):
                return JSONResponse({"error": "forbidden"}, 403)
            self.spotify.disconnect()
            self.break_info.update(state="off", track="", artist="", error="")
            self.notify()
            return {"ok": True}

        @app.get("/api/tv/screens")
        async def tv_screens(request: Request):
            if not self.is_local(request):
                return JSONResponse({"error": "forbidden"}, 403)
            if not self.tv:
                return {"available": False}
            return {"available": True, **(await asyncio.get_running_loop().run_in_executor(None, self.tv.screens))}

        @app.get("/filler/{fid}")
        async def filler_file(request: Request, fid: str):
            if not (self.is_local(request) or self.config["remote_display"]):
                return JSONResponse({"error": "forbidden"}, 403)
            t = self.filler_tracks.get(fid)
            if not t or not os.path.exists(t["path"]):
                return JSONResponse({"error": "not found"}, 404)
            return FileResponse(t["path"])

        @app.get("/background-image")
        async def background_image(request: Request):
            if not (self.is_local(request) or self.config["remote_display"]):
                return JSONResponse({"error": "forbidden"}, 403)
            bg = self.config["bg_image"]
            path = os.path.join(self.data_dir, bg) if bg else None
            if not path or not os.path.exists(path):
                return JSONResponse({"error": "not found"}, 404)
            return FileResponse(path, headers={"Cache-Control": "no-cache"})

        @app.post("/api/background")
        async def set_background(request: Request, file: UploadFile = File(...)):
            if not self.is_local(request):
                return JSONResponse({"error": "forbidden"}, 403)
            ext = os.path.splitext(file.filename or "")[1].lower()
            if ext not in (".jpg", ".jpeg", ".png", ".webp", ".gif"):
                return JSONResponse({"error": "Choose a JPG, PNG, WebP or GIF picture."}, 400)
            data = await file.read()
            if len(data) > 30 * 1024 * 1024:
                return JSONResponse({"error": "That picture is over 30 MB. Choose a smaller one."}, 400)
            old = self.config["bg_image"]
            if old:
                with contextlib.suppress(OSError):
                    os.remove(os.path.join(self.data_dir, old))
            name = f"background{ext}"
            with open(os.path.join(self.data_dir, name), "wb") as f:
                f.write(data)
            self.config.update({"bg_image": name})
            self.notify()
            return {"ok": True}

        @app.post("/api/background/remove")
        async def remove_background(request: Request):
            if not self.is_local(request):
                return JSONResponse({"error": "forbidden"}, 403)
            old = self.config["bg_image"]
            if old:
                with contextlib.suppress(OSError):
                    os.remove(os.path.join(self.data_dir, old))
            self.config.update({"bg_image": ""})
            self.notify()
            return {"ok": True}

        @app.get("/api/history")
        async def singer_history(request: Request, name: str = ""):
            if not self.code_ok(request):
                return need_code()
            if not name.strip():
                return {"songs": []}
            return {"songs": self.history_for(name)}

        @app.get("/api/settings")
        async def get_settings(request: Request):
            if not self.is_local(request):
                return JSONResponse({"error": "forbidden"}, 403)
            return {"settings": self.config.data, "modes": {k: v[1] for k, v in MODES.items()},
                    "paths": {"library": self.library_dir, "auto_import": self.importer.folder, "filler": self.filler_dir,
                              "created": self.creator.out_dir}}

        @app.post("/api/settings")
        async def set_settings(request: Request):
            if not self.is_local(request):
                return JSONResponse({"error": "forbidden"}, 403)
            body = await request.json()
            clean = {}
            for k, v in body.items():
                if k not in DEFAULTS or k == "port":
                    continue
                d = DEFAULTS[k]
                if isinstance(d, bool):
                    clean[k] = bool(v)
                elif isinstance(d, int):
                    clean[k] = max(0, int(v))
                elif isinstance(d, list):
                    clean[k] = [str(x).strip() for x in v if str(x).strip()]
                else:
                    clean[k] = str(v).strip()
            if "spotify_in_app" in clean and not clean["spotify_in_app"]:
                self.spotify.sdk_device_id = None
                self.sdk = {"state": "off", "message": ""}
            folders_changed = (("library_folders" in clean and clean["library_folders"] != self.config["library_folders"])
                               or ("brand_codes" in clean and clean["brand_codes"] != self.config["brand_codes"]))
            self.config.update(clean)
            if folders_changed:
                await asyncio.get_running_loop().run_in_executor(None, self.library.scan)
            if "filler_folder" in clean:
                await asyncio.get_running_loop().run_in_executor(None, self.scan_filler)
            self.notify()
            missing = [f for f in self.config["library_folders"] if not os.path.isdir(f)]
            return {"ok": True, "missing_folders": missing}

        parts = {"media": "media", "cdg": "cdg", "lyrics": "lyrics", "vocals": "vocals"}

        @app.get("/media/{sid}/{part}")
        async def media(request: Request, sid: str, part: str):
            if not (self.is_local(request) or self.config["remote_display"]):
                return JSONResponse({"error": "forbidden"}, 403)
            song = self.library.get(sid)
            path = song.get(parts.get(part, "")) if song else None
            if not path or not os.path.exists(path):
                return JSONResponse({"error": "not found"}, 404)
            kw = {}
            if part == "lyrics":
                kw["media_type"] = "text/plain; charset=utf-8"
            elif part == "cdg":
                kw["media_type"] = "application/octet-stream"
            return FileResponse(path, **kw)

        @app.websocket("/ws")
        async def ws_endpoint(ws: WebSocket):
            await ws.accept()
            info = {"role": "guest", "token": None}
            self.clients[ws] = info
            local = self.is_local(ws)
            try:
                while True:
                    msg = await ws.receive_json()
                    t = msg.get("type")
                    if t == "hello":
                        role = msg.get("role")
                        if role == "host" and not local:
                            role = "guest"
                        if role == "display" and not (local or (self.config["remote_display"] and not self.is_public(ws))):
                            role = "guest"
                        if not self.code_ok(ws, msg.get("code", "")):
                            await ws.send_json({"type": "need_code"})
                            await ws.close()
                            return
                        if role not in ("host", "display", "guest"):
                            role = "guest"
                        info.update(role=role, token=(msg.get("token") or None), hello=True)
                        await ws.send_json(self.payload(info))
                        if role == "display":
                            asyncio.ensure_future(self._dispatch_yt_check())   # tests waiting for a TV window
                        self.notify()
                    elif t == "action" and info["role"] == "host":
                        await self.handle_action(msg, ws)
                    elif t == "player" and info["role"] == "display":
                        await self.handle_player(msg)
                    elif t == "ping":
                        await ws.send_json({"type": "pong"})
            except (WebSocketDisconnect, RuntimeError):
                pass
            finally:
                self.clients.pop(ws, None)
                self.notify()

        # Guest-only server for the public link. Only these routes exist here: no host controls,
        # no TV screen, no settings, no media files, no Spotify sign-in.
        public = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
        public.state.public = True
        public.mount("/static", StaticFiles(directory=self.static_dir), name="static")
        public.add_api_route("/", guest_page, methods=["GET"])
        public.add_api_route("/favicon.ico", favicon, methods=["GET"])
        public.add_api_route("/api/search", search, methods=["GET"])
        public.add_api_route("/api/youtube/search", yt_search, methods=["GET"])
        public.add_api_route("/api/youtube/info", yt_info, methods=["GET"])
        public.add_api_route("/api/request", guest_request, methods=["POST"])
        public.add_api_route("/api/request/remove", guest_remove, methods=["POST"])
        public.add_api_route("/api/history", singer_history, methods=["GET"])
        public.add_api_websocket_route("/ws", ws_endpoint)
        self.public_api = public
        return app
