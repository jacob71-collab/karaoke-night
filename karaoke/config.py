"""Settings stored in data/config.json."""
import json
import os
import threading

DEFAULTS = {
    "port": 8765,
    # Names for karaoke disc codes the app doesn't know yet, one per line: "SGB = Sing Hits"
    "brand_codes": "",
    # Extra folders to scan for karaoke files (the built-in "library" folder is always scanned).
    "library_folders": [],
    # Free key from Google Cloud Console (YouTube Data API v3). Empty = paste-a-link only.
    "youtube_api_key": "",
    # Let guests queue YouTube videos from their phones.
    "guest_youtube": True,
    # Two-letter country code, so YouTube search hides videos blocked in your country.
    "youtube_region": "US",
    # Guest requests wait for the host to accept them instead of joining the queue straight away.
    "approve_requests": False,
    # Most songs a guest may have waiting at once (the host is not limited).
    "max_songs_per_singer": 3,
    # Seconds before the next singer starts automatically (0 = wait for the host).
    "auto_start_seconds": 0,
    # How many upcoming singers the TV lists (small, in the corner) while a song plays. 0 = don't show.
    "tv_next_count": 3,
    # Vocal-removal models (downloaded automatically the first time they are used).
    "model_karaoke": "UVR_MDXNET_KARA_2.onnx",            # removes the lead singer, keeps backing vocals
    "model_instrumental": "UVR-MDX-NET-Inst_HQ_5.onnx",   # removes all vocals
    "model_best": "model_bs_roformer_ep_317_sdr_12.9755.ckpt",  # best quality, much slower without a GPU
    # Mode used for files dropped into the auto-import folder: karaoke | instrumental | best
    "auto_import_mode": "karaoke",
    # Use DirectML for AMD / Intel / NVIDIA GPUs on Windows (needs: pip install "audio-separator[dml]").
    "use_directml": False,
    # Music between singers: "spotify", "files" (the filler-music folder) or "off"
    "break_source": "spotify",
    "filler_folder": "",           # another folder of filler music (the built-in "filler-music" folder is always used)
    "filler_volume": 60,           # % for filler music from files
    # Picture behind the "next up" screen between songs, and how much to darken it (%)
    "bg_image": "",
    "bg_dim": 45,
    # Message ticker on the TV
    "ticker_messages": [],
    "ticker_enabled": True,        # scrolls between songs
    "ticker_during_songs": False,  # also runs quietly during songs, every few minutes
    # Spotify break music (needs Spotify Premium and your own free Spotify developer app).
    "spotify_client_id": "",
    "spotify_playlist": "",        # no longer used (break music continues whatever Spotify is playing)
    "spotify_enabled": True,       # pause/continue Spotify around each singer (once connected)
    "spotify_shuffle": True,       # no longer used
    "spotify_volume": 0,
    "spotify_fade_seconds": 3,     # fade the music out before a singer starts and back in afterwards (0 = off)           # Spotify volume % during breaks (0 = leave it as it is)
    "spotify_device": "",
    "spotify_in_app": False,       # experimental: play Spotify inside the TV window (no Spotify app needed)          # name of the Spotify device to use (empty = this PC / the active one)
    # Guests from anywhere (public link through a free Cloudflare tunnel) and its 4-digit join code
    "remote_guests": False,
    "remote_code": "",
    # Updates from GitHub
    "update_repo": "jacob71-collab/karaoke-night",
    "auto_check_updates": True,
    # Allow the TV display page to be opened from another device on the network (e.g. a smart TV browser).
    "remote_display": False,
}


class Config:
    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        self.data = dict(DEFAULTS)
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    self.data.update(json.load(f))
            except Exception as e:  # keep defaults if the file is broken
                print(f"[config] Could not read {path}: {e}")
        self.save()

    def __getitem__(self, key):
        return self.data.get(key, DEFAULTS.get(key))

    def get(self, key, default=None):
        return self.data.get(key, default)

    def update(self, values):
        with self.lock:
            for k, v in values.items():
                if k in DEFAULTS:
                    self.data[k] = v
        self.save()

    def save(self):
        with self.lock:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.data, f, indent=2)
            os.replace(tmp, self.path)
