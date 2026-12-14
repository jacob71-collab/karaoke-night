"""Guests from anywhere: a Cloudflare quick tunnel to the guest-only server.

Runs Cloudflare's free `cloudflared` program (downloaded once into data/bin), which gives the guest
page a public https://….trycloudflare.com address without opening anything on your router.
The tunnel only ever points at the guest-only server (see app.py), never at the host controls.
The address changes each time the tunnel starts.
"""
import io
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import threading
import time
import urllib.request

URL_RE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")
DOWNLOAD = "https://github.com/cloudflare/cloudflared/releases/latest/download/"
NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def _asset():
    machine = platform.machine().lower()
    arm = machine in ("arm64", "aarch64")
    if os.name == "nt":
        return "cloudflared-windows-amd64.exe"   # also runs on ARM Windows
    if sys.platform == "darwin":
        return "cloudflared-darwin-arm64.tgz" if arm else "cloudflared-darwin-amd64.tgz"
    return "cloudflared-linux-arm64" if arm else "cloudflared-linux-amd64"


class _KillWithUs:
    """Makes sure cloudflared stops when Karaoke Night stops, however it stops (even if the window is closed)."""

    def __init__(self):
        self.job = None
        if os.name != "nt":
            return
        try:
            import ctypes
            from ctypes import wintypes
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.CreateJobObjectW.restype = wintypes.HANDLE
            k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
            k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]

            class Basic(ctypes.Structure):
                _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                            ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                            ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                            ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                            ("SchedulingClass", wintypes.DWORD)]

            class IoCounters(ctypes.Structure):
                _fields_ = [(n, ctypes.c_uint64) for n in ("Read", "Write", "Other", "ReadT", "WriteT", "OtherT")]

            class Extended(ctypes.Structure):
                _fields_ = [("Basic", Basic), ("Io", IoCounters), ("ProcessMemoryLimit", ctypes.c_size_t),
                            ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                            ("PeakJobMemoryUsed", ctypes.c_size_t)]

            info = Extended()
            info.Basic.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            job = k32.CreateJobObjectW(None, None)
            if job and k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):
                self.job, self.k32 = job, k32
        except Exception as e:
            print(f"[tunnel] couldn't tie cloudflared to the app: {e}")

    def add(self, proc):
        if self.job:
            try:
                self.k32.AssignProcessToJobObject(self.job, int(proc._handle))
            except Exception:
                pass

    @staticmethod
    def preexec():
        if sys.platform.startswith("linux"):     # stop with the parent on Linux too
            try:
                import ctypes
                import signal
                ctypes.CDLL("libc.so.6").prctl(1, signal.SIGTERM)
            except Exception:
                pass


class Tunnel:
    def __init__(self, data_dir, port, on_change):
        self.bin_dir = os.path.join(data_dir, "bin")
        self.port = port
        self.on_change = on_change
        self.state = "off"          # off | starting | online | error
        self.message = ""
        self.url = None
        self.proc = None
        self._want = False
        self._thread = None
        self._killer = _KillWithUs()

    def info(self):
        return {"state": self.state, "message": self.message, "url": self.url}

    def _set(self, state, message="", url=None):
        self.state, self.message, self.url = state, message, url
        self.on_change()

    # ---------------------------------------------------------------- program
    def binary(self):
        override = os.environ.get("KN_CLOUDFLARED")          # for testing
        if override:
            return override
        name = "cloudflared.exe" if os.name == "nt" else "cloudflared"
        local = os.path.join(self.bin_dir, name)
        if os.path.exists(local):
            return local
        return shutil.which("cloudflared") or local

    def _ensure_binary(self):
        path = self.binary()
        if os.path.exists(path):
            return path
        self._set("starting", "Downloading Cloudflare's tunnel program (first time only, about 40 MB)…")
        os.makedirs(self.bin_dir, exist_ok=True)
        asset = _asset()
        req = urllib.request.Request(DOWNLOAD + asset, headers={"User-Agent": "KaraokeNight"})
        with urllib.request.urlopen(req, timeout=300) as r:
            data = r.read()
        tmp = path + ".download"
        if asset.endswith(".tgz"):
            with tarfile.open(fileobj=io.BytesIO(data)) as tar:
                member = next(m for m in tar.getmembers() if m.name.endswith("cloudflared"))
                with tar.extractfile(member) as src, open(tmp, "wb") as out:
                    shutil.copyfileobj(src, out)
        else:
            with open(tmp, "wb") as out:
                out.write(data)
        os.chmod(tmp, 0o755)
        os.replace(tmp, path)
        return path

    # ---------------------------------------------------------------- run
    def start(self):
        self._want = True
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._run, daemon=True, name="tunnel")
        self._thread.start()

    def stop(self):
        self._want = False
        p = self.proc
        if p and p.poll() is None:
            try:
                p.terminate()
                p.wait(timeout=5)
            except Exception:
                try:
                    p.kill()
                except Exception:
                    pass
        self.proc = None
        if self.state != "off":
            self._set("off")

    def _run(self):
        backoff = 5
        while self._want:
            try:
                exe = self._ensure_binary()
            except Exception as e:
                self._set("error", f"Couldn't download Cloudflare's tunnel program ({e}). Retrying in a minute.")
                time.sleep(60)
                continue
            if not self._want:
                break
            self._set("starting", "Opening the public guest link…")
            try:
                self.proc = subprocess.Popen(
                    [exe, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{self.port}"],
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                    text=True, encoding="utf-8", errors="replace", creationflags=NO_WINDOW,
                    preexec_fn=_KillWithUs.preexec if os.name != "nt" else None)
            except Exception as e:
                self._set("error", f"Couldn't start the tunnel ({e}).")
                time.sleep(30)
                continue
            self._killer.add(self.proc)
            started, url, last = time.time(), None, ""
            for line in self.proc.stdout:
                line = line.strip()
                if line:
                    last = line
                m = URL_RE.search(line)
                if m and not url:
                    url = m.group(0)
                    self._set("starting", "Connecting the public link…", url)
                    # If cloudflared goes quiet, treat the link as up after a short wait.
                    threading.Timer(20, lambda u=url: self._set("online", "", u)
                                    if self.state == "starting" and self.url == u and self._want else None).start()
                if url and self.state != "online" and ("Registered tunnel connection" in line
                                                       or time.time() - started > 25):
                    self._set("online", "", url)
                    backoff = 5
                if not self._want:
                    break
            code = self.proc.poll() if self.proc else None
            if not self._want:
                break
            self._set("starting", f"The public link dropped; reconnecting in {backoff} seconds…")
            print(f"[tunnel] cloudflared stopped (code {code}): {last[-200:]}")
            time.sleep(backoff)
            backoff = min(backoff * 2, 60)
        self.proc = None
