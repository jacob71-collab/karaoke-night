"""Create Track: turns a song file into a karaoke track.

Pipeline (runs in a background thread, one song at a time):
  1. ffmpeg converts the input (any audio or video file) to a WAV
  2. audio-separator removes the vocals with a UVR model (downloaded on first use)
  3. instrumental and vocal stems are saved as MP3s in library/Created
  4. synced lyrics are looked up on LRCLIB and saved as an .lrc file next to the track
"""
import json
import logging
import os
import queue
import re
import shutil
import subprocess
import threading
import time
import traceback
import uuid

from . import online
from .library import AUDIO_EXT, VIDEO_EXT, parse_name

INPUT_EXT = AUDIO_EXT | VIDEO_EXT | {".wma", ".aiff", ".aif", ".alac"}

MODES = {
    "karaoke": ("model_karaoke", "Karaoke (keeps backing vocals)"),
    "instrumental": ("model_instrumental", "Instrumental (removes all vocals)"),
    "best": ("model_best", "Best quality (slow without a GPU)"),
}

# Rough seconds of processing per second of audio on a CPU, per mode (refined after each run).
DEFAULT_SPEED = {"karaoke": 1.2, "instrumental": 1.2, "best": 6.0}

NO_WINDOW = 0x08000000 if os.name == "nt" else 0  # hide console windows on Windows


def safe_filename(text, fallback="Untitled"):
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", text or "").strip().strip(".")
    return text[:80] or fallback


def read_tags(path):
    try:
        import mutagen
        f = mutagen.File(path, easy=True)
        if f and f.tags:
            artist = (f.tags.get("artist") or [""])[0]
            title = (f.tags.get("title") or [""])[0]
            return artist.strip(), title.strip()
    except Exception:
        pass
    return "", ""


def run_ffmpeg(args):
    ff = shutil.which("ffmpeg")
    if not ff:
        raise RuntimeError("FFmpeg is missing. Restart the app with start.bat, or install FFmpeg.")
    p = subprocess.run([ff, "-hide_banner", "-loglevel", "error", "-y"] + args,
                       capture_output=True, text=True, creationflags=NO_WINDOW)
    if p.returncode != 0:
        raise RuntimeError("FFmpeg could not read this file: " + (p.stderr.strip().splitlines() or ["unknown error"])[-1])


class Creator:
    def __init__(self, base_dir, data_dir, config, on_change, on_created):
        self.config = config
        self.on_change = on_change      # called whenever a job changes (to refresh the host page)
        self.on_created = on_created    # called with the new file path when a track is ready
        self.out_dir = os.path.join(base_dir, "library", "Created")
        self.work_dir = os.path.join(data_dir, "work")
        self.incoming = os.path.join(data_dir, "incoming")
        self.models_dir = os.path.join(data_dir, "models")
        self.speed_path = os.path.join(data_dir, "speed.json")
        for d in (self.out_dir, self.work_dir, self.incoming, self.models_dir):
            os.makedirs(d, exist_ok=True)
        self.jobs = []
        self.q = queue.Queue()
        self._separators = {}
        self._speed = dict(DEFAULT_SPEED)
        try:
            with open(self.speed_path, "r") as f:
                self._speed.update(json.load(f))
        except Exception:
            pass
        threading.Thread(target=self._worker, daemon=True, name="create-track").start()

    # ---------- public ----------
    def submit(self, src_path, original_name, artist="", title="", mode="karaoke", keep_source=False):
        if mode not in MODES:
            mode = "karaoke"
        base = os.path.splitext(os.path.basename(original_name))[0]
        if not artist and not title:
            artist, title = read_tags(src_path)
            if not title:
                artist, title = parse_name(base)
        job = {"id": uuid.uuid4().hex[:10], "name": original_name, "artist": artist.strip(),
               "title": (title or base).strip(), "mode": mode, "mode_label": MODES[mode][1],
               "status": "queued", "message": "Waiting…", "progress": 0.0, "created_at": time.time(),
               "song_id": None, "lyrics": None, "error": None, "_src": src_path, "_keep": keep_source}
        self.jobs.append(job)
        self.jobs = self.jobs[-50:]
        self.q.put(job)
        self.on_change()
        return job

    def public_jobs(self):
        now = time.time()
        out = []
        for j in self.jobs:
            p = {k: v for k, v in j.items() if not k.startswith("_")}
            if j["status"] == "separating" and j.get("_eta"):
                elapsed = now - j["_t0"]
                p["progress"] = min(0.97, elapsed / j["_eta"])
                left = max(0, j["_eta"] - elapsed)
                p["message"] = (f"Removing vocals… about {int(left // 60) + 1} min left" if left > 50
                                else "Removing vocals… almost done")
            out.append(p)
        return out

    def busy(self):
        return any(j["status"] not in ("done", "error") for j in self.jobs)

    def dismiss_finished(self):
        self.jobs = [j for j in self.jobs if j["status"] not in ("done", "error")]
        self.on_change()

    # ---------- worker ----------
    def _set(self, job, **kw):
        job.update(kw)
        self.on_change()

    def _worker(self):
        while True:
            job = self.q.get()
            try:
                self._process(job)
            except Exception as e:
                traceback.print_exc()
                self._set(job, status="error", error=str(e), message=f"Failed: {e}")
            finally:
                if not job.get("_keep"):
                    try:
                        os.remove(job["_src"])
                    except OSError:
                        pass

    def _separator(self, model):
        if model not in self._separators:
            from audio_separator.separator import Separator  # heavy import, done on first use
            sep = Separator(log_level=logging.WARNING, model_file_dir=self.models_dir,
                            output_dir=self.work_dir, output_format="WAV",
                            use_directml=bool(self.config["use_directml"]))
            sep.load_model(model_filename=model)
            self._separators = {model: sep}  # keep one model in memory at a time
        return self._separators[model]

    def _process(self, job):
        jid = job["id"]
        wav = os.path.join(self.work_dir, f"{jid}_input.wav")
        self._set(job, status="converting", message="Reading the file…", progress=0.02)
        run_ffmpeg(["-i", job["_src"], "-vn", "-ac", "2", "-ar", "44100", wav])
        import soundfile
        duration = soundfile.info(wav).duration

        model = self.config[MODES[job["mode"]][0]]
        first_time = not os.path.exists(os.path.join(self.models_dir, model))
        self._set(job, status="loading", progress=0.05,
                  message="Downloading the vocal-removal model (first time only)…" if first_time
                  else "Loading the vocal-removal model…")
        sep = self._separator(model)

        eta = max(10.0, duration * self._speed.get(job["mode"], 1.5))
        job["_eta"], job["_t0"] = eta, time.time()
        self._set(job, status="separating", message="Removing vocals…")
        outputs = sep.separate(wav, custom_output_names={"Vocals": f"{jid}_vocals",
                                                          "Instrumental": f"{jid}_instrumental"})
        took = time.time() - job["_t0"]
        self._learn_speed(job["mode"], took / max(duration, 1))
        paths = [p if os.path.isabs(p) else os.path.join(self.work_dir, p) for p in outputs]
        inst = next((p for p in paths if "_instrumental" in os.path.basename(p)), None)
        voc = next((p for p in paths if "_vocals" in os.path.basename(p)), None)
        if not inst:
            raise RuntimeError("Vocal removal produced no instrumental track.")

        self._set(job, status="saving", message="Saving the track…", progress=0.97)
        base = safe_filename(f"{job['artist']} - {job['title']}" if job["artist"] else job["title"])
        dest = os.path.join(self.out_dir, base)
        n = 2
        while os.path.exists(dest + ".mp3"):
            dest = os.path.join(self.out_dir, f"{base} ({n})")
            n += 1
        run_ffmpeg(["-i", inst, "-codec:a", "libmp3lame", "-q:a", "2", dest + ".mp3"])
        if voc:
            run_ffmpeg(["-i", voc, "-codec:a", "libmp3lame", "-q:a", "4", dest + ".vocals.mp3"])

        self._set(job, status="lyrics", message="Looking up synced lyrics…", progress=0.98)
        lyr = None
        try:
            lyr = online.find_lyrics(job["artist"], job["title"], duration)
        except Exception as e:
            print(f"[create] lyrics lookup failed: {e}")
        lyrics_kind = None
        if lyr and lyr.get("synced"):
            with open(dest + ".lrc", "w", encoding="utf-8") as f:
                f.write(lyr["synced"])
            lyrics_kind = "synced"
        elif lyr and lyr.get("plain"):
            with open(dest + ".txt", "w", encoding="utf-8") as f:
                f.write(lyr["plain"])
            lyrics_kind = "plain"

        with open(dest + ".karaoke.json", "w", encoding="utf-8") as f:
            json.dump({"artist": job["artist"], "title": job["title"], "source_file": job["name"],
                       "model": model, "created": time.strftime("%Y-%m-%d %H:%M"),
                       "lyrics_source": (lyr or {}).get("source")}, f, indent=2)

        for p in [wav] + paths:
            try:
                os.remove(p)
            except OSError:
                pass

        song_id = self.on_created(dest + ".mp3")
        msg = {"synced": "Ready, with synced lyrics.",
               "plain": "Ready. Only unsynced lyrics were found, so they will scroll on their own.",
               None: "Ready, but no lyrics were found. Add an .lrc file next to the track to show lyrics."}[lyrics_kind]
        self._set(job, status="done", progress=1.0, message=msg, song_id=song_id, lyrics=lyrics_kind)

    def _learn_speed(self, mode, ratio):
        old = self._speed.get(mode, ratio)
        self._speed[mode] = round(old * 0.5 + ratio * 0.5, 3)
        try:
            with open(self.speed_path, "w") as f:
                json.dump(self._speed, f)
        except OSError:
            pass


class AutoImporter:
    """Watches the auto-import folder and sends new song files to Create Track."""

    def __init__(self, folder, incoming_dir, creator, config):
        self.folder, self.incoming, self.creator, self.config = folder, incoming_dir, creator, config
        os.makedirs(folder, exist_ok=True)
        self._sizes = {}
        threading.Thread(target=self._loop, daemon=True, name="auto-import").start()

    def _loop(self):
        while True:
            try:
                self._scan()
            except Exception as e:
                print(f"[auto-import] {e}")
            time.sleep(4)

    def _scan(self):
        seen = {}
        for name in os.listdir(self.folder):
            path = os.path.join(self.folder, name)
            if not os.path.isfile(path) or os.path.splitext(name)[1].lower() not in INPUT_EXT:
                continue
            size = os.path.getsize(path)
            seen[path] = size
            # Only take files whose size has stopped changing (finished downloading/copying).
            if size > 0 and self._sizes.get(path) == size:
                dest = os.path.join(self.incoming, f"{uuid.uuid4().hex[:8]}_{name}")
                try:
                    shutil.move(path, dest)
                except OSError:
                    continue  # still locked by another program; try again later
                seen.pop(path, None)
                self.creator.submit(dest, name, mode=self.config["auto_import_mode"])
        self._sizes = seen
