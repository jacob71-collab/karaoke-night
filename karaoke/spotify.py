"""Spotify break music: plays your playlist in the Spotify app between singers.

Uses Spotify's official Web API (needs Spotify Premium) to control the Spotify app on this PC,
or any of your devices, through Spotify Connect. Sign-in uses the PKCE flow, so no client secret
is stored: only the Client ID of your own free Spotify developer app.
"""
import base64
import hashlib
import json
import os
import re
import secrets
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

API = os.environ.get("KN_SPOTIFY_API", "https://api.spotify.com/v1")          # override only for testing
ACCOUNTS = os.environ.get("KN_SPOTIFY_ACCOUNTS", "https://accounts.spotify.com")
SCOPES = ("user-modify-playback-state user-read-playback-state user-read-currently-playing "
          "playlist-read-private playlist-read-collaborative "
          "streaming user-read-email user-read-private")   # the last three are for the in-app player
IN_APP_NAME = "Karaoke Night"
CALLBACK_PATH = "/spotify/callback"


class SpotifyError(Exception):
    def __init__(self, message, status=None, reason=None):
        super().__init__(message)
        self.status, self.reason = status, reason


def parse_context(text):
    """Playlist/album link or URI -> spotify:<type>:<id>."""
    text = (text or "").strip()
    m = re.search(r"(playlist|album|artist)[/:]([A-Za-z0-9]{22})", text)
    return f"spotify:{m.group(1)}:{m.group(2)}" if m else None


# Playlists that Spotify makes (Today's Top Hits, Daily Mix, Discover Weekly...) have ids starting with this.
SPOTIFY_MADE_PREFIX = "37i9dQZ"
SPOTIFY_MADE_MSG = ("This playlist is made by Spotify, and Spotify doesn't let personal apps play its own playlists "
                    "(like Today's Top Hits, Daily Mix or Discover Weekly). Use a playlist you made or one made by "
                    "another person. Tip: open the Spotify playlist, press Ctrl+A to select every song, right-click → "
                    "Add to playlist → New playlist, and pick that copy in Settings.")


def is_spotify_made(uri_or_id, owner_id=None):
    pid = (uri_or_id or "").split(":")[-1]
    return owner_id == "spotify" or pid.startswith(SPOTIFY_MADE_PREFIX)


def _b64url(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


class Spotify:
    def __init__(self, data_dir, config):
        self.config = config
        self.path = os.path.join(data_dir, "spotify.json")
        self.lock = threading.RLock()
        self.tokens = {}
        self._pkce = {}              # state -> (verifier, redirect_uri)
        self.started_context = None  # playlist we started this session (so later we just resume)
        self.saved_volume = None     # the volume to fade back up to
        self.sdk_device_id = None    # the in-app player's Spotify device, once the TV window has it ready
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                self.tokens = json.load(f)
        except Exception:
            self.tokens = {}

    # ---------------------------------------------------------------- sign-in
    @property
    def client_id(self):
        return (self.config["spotify_client_id"] or "").strip()

    @property
    def connected(self):
        return bool(self.tokens.get("refresh_token")) and self.tokens.get("client_id") == self.client_id

    @property
    def can_stream(self):
        """Whether the sign-in allows the in-app player (needs the 'streaming' permission)."""
        return self.connected and "streaming" in (self.tokens.get("scope") or "").split()

    def access_token(self):
        return self._access_token()

    @staticmethod
    def redirect_uri(port):
        return f"http://127.0.0.1:{port}{CALLBACK_PATH}"

    def login_url(self, port):
        if not self.client_id:
            raise SpotifyError("Add your Spotify Client ID in Settings first.")
        verifier = _b64url(secrets.token_bytes(64))
        challenge = _b64url(hashlib.sha256(verifier.encode()).digest())
        state = secrets.token_urlsafe(16)
        redirect = self.redirect_uri(port)
        self._pkce = {state: (verifier, redirect)}
        return f"{ACCOUNTS}/authorize?" + urllib.parse.urlencode({
            "client_id": self.client_id, "response_type": "code", "redirect_uri": redirect,
            "code_challenge_method": "S256", "code_challenge": challenge, "scope": SCOPES, "state": state})

    def finish_login(self, code, state):
        if state not in self._pkce:
            raise SpotifyError("This sign-in link expired. Press Connect Spotify again.")
        verifier, redirect = self._pkce.pop(state)
        data = self._token_request({"grant_type": "authorization_code", "code": code, "redirect_uri": redirect,
                                    "client_id": self.client_id, "code_verifier": verifier})
        self._store(data)

    def disconnect(self):
        with self.lock:
            self.tokens = {}
            self.started_context = None
            try:
                os.remove(self.path)
            except OSError:
                pass

    def _token_request(self, fields):
        req = urllib.request.Request(f"{ACCOUNTS}/api/token", data=urllib.parse.urlencode(fields).encode(),
                                     headers={"Content-Type": "application/x-www-form-urlencoded"})
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                return json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            try:
                d = json.loads(e.read().decode())
                msg = d.get("error_description") or d.get("error") or str(e)
            except Exception:
                msg = str(e)
            raise SpotifyError(f"Spotify sign-in failed: {msg}", e.code)
        except urllib.error.URLError as e:
            raise SpotifyError(f"Couldn't reach Spotify: {e.reason}")

    def _store(self, data):
        with self.lock:
            self.tokens.update({
                "access_token": data["access_token"],
                "refresh_token": data.get("refresh_token") or self.tokens.get("refresh_token"),
                "expires_at": time.time() + int(data.get("expires_in", 3600)),
                "client_id": self.client_id,
                "scope": data.get("scope") or self.tokens.get("scope", ""),
            })
            with open(self.path, "w", encoding="utf-8") as f:
                json.dump(self.tokens, f)

    def _access_token(self, force_refresh=False):
        with self.lock:
            if not self.connected:
                raise SpotifyError("Spotify isn't connected. Connect it in Settings.")
            if force_refresh or time.time() > self.tokens.get("expires_at", 0) - 60:
                data = self._token_request({"grant_type": "refresh_token", "client_id": self.client_id,
                                            "refresh_token": self.tokens["refresh_token"]})
                self._store(data)
            return self.tokens["access_token"]

    # ---------------------------------------------------------------- Web API
    def _api(self, method, path, params=None, body=None, _retry=True):
        url = API + path + ("?" + urllib.parse.urlencode(params) if params else "")
        headers = {"Authorization": f"Bearer {self._access_token()}"}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        elif method in ("PUT", "POST"):
            data = b""
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                raw = r.read()
                if not raw.strip():
                    return None
                try:
                    return json.loads(raw.decode("utf-8", "replace"))
                except ValueError:
                    # Spotify sometimes answers a command with plain text instead of JSON. The command still worked.
                    print(f"[spotify] {method} {path}: reply wasn't JSON ({raw[:80]!r}), continuing")
                    return None
        except urllib.error.HTTPError as e:
            if e.code == 401 and _retry:
                self._access_token(force_refresh=True)
                return self._api(method, path, params, body, _retry=False)
            reason, msg = None, str(e)
            try:
                err = json.loads(e.read().decode()).get("error", {})
                reason, msg = err.get("reason"), err.get("message") or msg
            except Exception:
                pass
            if e.code == 403 and reason == "PREMIUM_REQUIRED":
                msg = "Spotify only lets apps control playback on Premium accounts."
            elif e.code == 403 and "not registered" in msg.lower():
                msg = ("Your Spotify account isn't allowed to use your developer app yet. In the Spotify developer "
                       "dashboard, open the app → User Management, and add your Spotify email.")
            elif e.code == 429:
                msg = "Spotify is asking the app to slow down. Try again in a minute."
            print(f"[spotify] {method} {path} -> HTTP {e.code} {reason or ''} {msg}".rstrip())
            raise SpotifyError(msg, e.code, reason)
        except urllib.error.URLError as e:
            raise SpotifyError(f"Couldn't reach Spotify: {e.reason}")

    def profile(self):
        d = self._api("GET", "/me") or {}
        return {"name": d.get("display_name") or d.get("id") or "Spotify user"}

    def playlists(self):
        """Every playlist in your library: ones you made and ones you saved (followed)."""
        my_id = (self._api("GET", "/me") or {}).get("id")
        out, offset = [], 0
        for _ in range(40):                      # up to 2,000 playlists, 50 per page
            d = self._api("GET", "/me/playlists", {"limit": 50, "offset": offset}) or {}
            for p in d.get("items", []):
                if not p or not p.get("uri"):
                    continue
                owner = p.get("owner") or {}
                out.append({"name": p.get("name") or "Untitled", "uri": p["uri"],
                            "tracks": (p.get("items") or p.get("tracks") or {}).get("total"),
                            "mine": bool(my_id) and owner.get("id") == my_id,
                            "spotify_made": is_spotify_made(p["uri"], owner.get("id")),
                            "owner": owner.get("display_name") or owner.get("id") or ""})
            if not d.get("next"):
                break
            offset += 50
        return out

    def context_name(self, uri):
        kind, _, cid = uri.split(":")
        try:
            d = self._api("GET", f"/{kind}s/{cid}", {"fields": "name"} if kind == "playlist" else None) or {}
            return d.get("name")
        except SpotifyError:
            return None

    def devices(self):
        return (self._api("GET", "/me/player/devices") or {}).get("devices", [])

    def pick_device(self):
        """The Spotify app on this PC, unless another device is chosen in Settings.

        Never falls back to some other device that happens to be active (an Echo, a phone...),
        so break music doesn't suddenly play in another room."""
        devs = [d for d in self.devices() if not d.get("is_restricted")]
        # In-app player (inside the TV window), when it's switched on and ready.
        if self.config["spotify_in_app"] and self.sdk_device_id:
            for d in devs:
                if d.get("id") == self.sdk_device_id:
                    return d
            return {"id": self.sdk_device_id, "name": IN_APP_NAME, "type": "Computer", "is_active": False,
                    "supports_volume": True, "volume_percent": None}
        wanted = (self.config["spotify_device"] or "").strip().casefold()
        if wanted:
            for d in devs:
                if d.get("name", "").casefold() == wanted:
                    return d
            names = ", ".join(d.get("name", "?") for d in devs) or "none"
            raise SpotifyError(f"The Spotify device “{self.config['spotify_device']}” chosen in Settings isn't available. "
                               f"Devices Spotify can see right now: {names}.")
        computers = [d for d in devs if d.get("type") == "Computer"]
        host = socket.gethostname().casefold()
        for d in computers:
            if d.get("name", "").casefold() == host:        # the Spotify app is named after the PC
                return d
        if computers:
            return next((d for d in computers if d.get("is_active")), computers[0])
        others = ", ".join(d.get("name", "?") for d in devs)
        if self.config["spotify_in_app"]:
            raise SpotifyError("The in-app Spotify player isn't ready (see Settings → Spotify), and the Spotify app "
                               "isn't open on this PC either. Open the Spotify app here, or check the in-app player.")
        raise SpotifyError("Spotify isn't open on this PC. Open the Spotify app here and press ▶ again"
                           + (f", or choose one of your other devices ({others}) in Settings." if others else "."))

    def device_list(self):
        host = socket.gethostname().casefold()
        return [{"name": d.get("name"), "type": d.get("type"), "active": bool(d.get("is_active")),
                 "this_pc": d.get("type") == "Computer" and d.get("name", "").casefold() == host}
                for d in self.devices() if not d.get("is_restricted")]

    # ---------------------------------------------------------------- break music
    # ---- volume helpers for fades ----
    def _set_volume(self, percent, device_id=None):
        params = {"volume_percent": int(max(0, min(100, round(percent))))}
        if device_id:
            params["device_id"] = device_id
        self._api("PUT", "/me/player/volume", params)

    @staticmethod
    def _steps(seconds):
        # ~3-4 volume changes per second keeps fades smooth without hitting Spotify's rate limits
        n = max(4, min(12, int(seconds * 3.5)))
        return n, seconds / n

    def _ramp(self, start, end, seconds, device_id=None, cancelled=lambda: False):
        n, wait = self._steps(seconds)
        for i in range(1, n + 1):
            if cancelled():
                return False
            x = i / n
            # loudness feels more natural on a curve than a straight line
            level = start + (end - start) * (x * x if end > start else 1 - (1 - x) * (1 - x))
            self._set_volume(level, device_id)
            if i < n:
                time.sleep(wait)
        return True

    def play_break(self, context_uri, shuffle=True, volume=None, fade=0.0, cancelled=lambda: False):
        """Start (or resume) the break playlist, fading in over `fade` seconds."""
        dev = self.pick_device()
        did = dev["id"]
        can_fade = fade > 0 and dev.get("supports_volume", True)
        target = volume or self.saved_volume or dev.get("volume_percent") or 70
        if can_fade:
            try:
                self._set_volume(2, did)             # start almost silent
            except SpotifyError:
                can_fade = False
        elif volume:
            try:
                self._set_volume(volume, did)
            except SpotifyError:
                pass
        try:
            self._start(context_uri, dev, shuffle)
        except SpotifyError:
            if can_fade:                             # don't leave Spotify turned almost all the way down
                try:
                    self._set_volume(target, did)
                except SpotifyError:
                    pass
            raise
        if can_fade:
            time.sleep(0.35)                         # let playback actually begin before fading up
            self._ramp(2, target, fade, did, cancelled)
        return dev.get("name")

    def _start(self, context_uri, dev, shuffle):
        did = dev["id"]
        if self.started_context == context_uri and dev.get("is_active"):
            try:
                self._api("PUT", "/me/player/play", {"device_id": did})
                return
            except SpotifyError as e:
                if e.status == 403:          # usually "already playing"
                    return
                if e.status != 404:
                    raise
                self.started_context = None  # fall through and start the playlist again
        for attempt in (1, 2):
            try:
                if not dev.get("is_active") or attempt == 2:
                    self._api("PUT", "/me/player", body={"device_ids": [did], "play": False})
                    time.sleep(0.6)
                try:
                    self._api("PUT", "/me/player/shuffle", {"state": "true" if shuffle else "false", "device_id": did})
                except SpotifyError:
                    pass
                self._api("PUT", "/me/player/play", {"device_id": did}, body={"context_uri": context_uri})
                self.started_context = context_uri
                return
            except SpotifyError as e:
                if e.status != 404:
                    raise
                if is_spotify_made(context_uri):
                    raise SpotifyError(SPOTIFY_MADE_MSG, 404, "SPOTIFY_MADE")
                if attempt == 2:
                    raise SpotifyError("Spotify couldn't find that playlist, or couldn't reach the Spotify app. "
                                       "Check the playlist link in Settings, and make sure Spotify is open on this PC "
                                       "(play and pause any song once, then press ▶ again).", 404)
                # 404 can also mean the device went to sleep: wake it up and try once more.

    def fade_out_and_pause(self, fade=0.0):
        """Fade the music down, pause it, then put the volume back (while paused, so it's silent)."""
        st = self._api("GET", "/me/player")
        if not isinstance(st, dict) or not st.get("device"):
            self.pause()      # couldn't read the player: pause without a fade rather than risk playing over the singer
            return
        dev = st.get("device") or {}
        if not st.get("is_playing"):
            return
        start = dev.get("volume_percent")
        if fade <= 0 or start is None or not dev.get("supports_volume", True):
            self.pause()
            return
        if start > 5:
            self.saved_volume = start
        self._ramp(start, 0, fade, dev.get("id"))
        self.pause()
        time.sleep(0.6)
        try:
            self._set_volume(self.saved_volume or start, dev.get("id"))
        except SpotifyError:
            pass

    def pause(self):
        try:
            self._api("PUT", "/me/player/pause")
        except SpotifyError as e:
            if e.status not in (403, 404):  # already paused / nothing playing
                raise

    def resume(self):
        self._api("PUT", "/me/player/play")

    def next_track(self):
        self._api("POST", "/me/player/next")

    def now_playing(self):
        d = self._api("GET", "/me/player")
        if not d:
            return None
        item = d.get("item") or {}
        artists = ", ".join(a.get("name", "") for a in item.get("artists", []) if a)
        return {"playing": bool(d.get("is_playing")), "track": item.get("name") or "",
                "artist": artists, "device": (d.get("device") or {}).get("name", "")}
