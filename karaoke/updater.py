"""In-app updates from GitHub.

Checks the VERSION file in the GitHub repository, downloads the branch as a zip, and copies the
new app files over this folder. Never touches: data/ (settings, Spotify sign-in, state), library/,
auto-import/ or .venv/. The replaced files are backed up to data/backups/<old version>/ first.
After updating, the app restarts (start.bat runs it again and installs any new libraries).
"""
import io
import os
import re
import shutil
import time
import urllib.request
import zipfile

DEFAULT_REPO = "jacob71-collab/karaoke-night"
BRANCH = "main"
RAW = os.environ.get("KN_UPDATE_RAW", "https://raw.githubusercontent.com")      # override only for testing
ZIP = os.environ.get("KN_UPDATE_ZIP", "https://codeload.github.com")
API = os.environ.get("KN_UPDATE_API", "https://api.github.com")
KEEP = {"data", "library", "auto-import", "filler-music", ".venv", ".git",   # never replaced or removed
        "start.bat", "start.sh"}                                # (Windows can't safely replace a running .bat)
APP_DIRS = ("karaoke", "static")                                # files no longer in the new version are removed here
RESTART_EXIT_CODE = 3                                           # start.bat / start.sh restart the app on this code


def parse_version(text):
    nums = re.findall(r"\d+", text or "")
    return tuple(int(n) for n in nums[:3]) if nums else (0,)


def _get(url, timeout=20, accept=None):
    headers = {"User-Agent": "KaraokeNight-updater", "Cache-Control": "no-cache"}
    if accept:
        headers["Accept"] = accept
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


class Updater:
    def __init__(self, base_dir, config):
        self.base = base_dir
        self.config = config
        self.latest = None        # {"version", "notes"} when an update is available
        self.checked_at = 0
        self.error = ""
        self.installed = None     # version installed and waiting for a restart
        self.latest_ref = BRANCH  # exact commit of the newest version (so downloads are never stale)

    @property
    def repo(self):
        return (self.config["update_repo"] or DEFAULT_REPO).strip().strip("/")

    def current_version(self):
        try:
            with open(os.path.join(self.base, "VERSION"), "r", encoding="utf-8") as f:
                return f.read().strip()
        except OSError:
            return "0.0.0"

    def check(self):
        """Returns {"current", "latest", "available", "notes"}. Raises on network errors."""
        self.checked_at = time.time()
        # Ask GitHub for the newest commit (not cached), then read files at that exact commit.
        # raw.githubusercontent.com caches branch files for up to 5 minutes, which hid fresh updates.
        try:
            ref = _get(f"{API}/repos/{self.repo}/commits/{BRANCH}", accept="application/vnd.github.sha").decode().strip()
            if not re.fullmatch(r"[0-9a-f]{40}", ref):
                raise ValueError("unexpected answer")
        except Exception:
            ref = BRANCH   # GitHub API unavailable (e.g. hourly limit): fall back to the branch
        self.latest_ref = ref
        latest = _get(f"{RAW}/{self.repo}/{ref}/VERSION?t={int(time.time())}").decode().strip()
        current = self.current_version()
        notes = ""
        available = parse_version(latest) > parse_version(current)
        if available:
            try:
                notes = self._notes_since(_get(f"{RAW}/{self.repo}/{ref}/CHANGELOG.md").decode(), current)
            except Exception:
                notes = ""
        self.latest = {"version": latest, "notes": notes} if available else None
        self.error = ""
        return {"current": current, "latest": latest, "available": available, "notes": notes}

    @staticmethod
    def _notes_since(changelog, current):
        """The changelog sections for versions newer than the one installed."""
        out, keep = [], False
        for line in changelog.splitlines():
            m = re.match(r"^##\s*\[?v?([\d.]+)", line)
            if m:
                keep = parse_version(m.group(1)) > parse_version(current)
            if keep:
                out.append(line)
        return "\n".join(out).strip()

    def install(self):
        """Download and install the latest version. Returns the installed version."""
        ref = self.latest_ref
        path = f"zip/{ref}" if ref != BRANCH else f"zip/refs/heads/{BRANCH}"
        data = _get(f"{ZIP}/{self.repo}/{path}", timeout=120)
        zf = zipfile.ZipFile(io.BytesIO(data))
        names = zf.namelist()
        root = names[0].split("/")[0] + "/" if names and "/" in names[0] else ""
        must_have = {"main.py", "VERSION", "karaoke/app.py", "static/host.html"}
        present = {n[len(root):] for n in names}
        if not must_have <= present:
            raise RuntimeError("The download doesn't look like Karaoke Night. Nothing was changed.")
        new_version = zf.read(root + "VERSION").decode().strip()

        # Back up the current app files.
        old = self.current_version()
        backup = os.path.join(self.base, "data", "backups", f"{old}-{time.strftime('%Y%m%d-%H%M%S')}")
        os.makedirs(backup, exist_ok=True)
        for entry in os.listdir(self.base):
            if entry in KEEP or entry.startswith("."):
                continue
            src = os.path.join(self.base, entry)
            if os.path.isdir(src):
                shutil.copytree(src, os.path.join(backup, entry), ignore=shutil.ignore_patterns("__pycache__"))
            else:
                shutil.copy2(src, backup)

        # Copy the new files in.
        new_files = set()
        for name in names:
            rel = name[len(root):]
            if not rel or rel.endswith("/"):
                continue
            top = rel.split("/")[0]
            if top in KEEP:
                continue
            new_files.add(os.path.normpath(rel))
            dest = os.path.join(self.base, *rel.split("/"))
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            tmp = dest + ".new"
            with zf.open(name) as src, open(tmp, "wb") as out:
                shutil.copyfileobj(src, out)
            os.replace(tmp, dest)
            if rel.endswith(".sh"):
                os.chmod(dest, 0o755)

        # Remove app files that the new version no longer has.
        for d in APP_DIRS:
            for dirpath, dirnames, filenames in os.walk(os.path.join(self.base, d)):
                dirnames[:] = [x for x in dirnames if x != "__pycache__"]
                for fn in filenames:
                    rel = os.path.relpath(os.path.join(dirpath, fn), self.base)
                    if os.path.normpath(rel) not in new_files:
                        try:
                            os.remove(os.path.join(dirpath, fn))
                        except OSError:
                            pass

        # Keep only the 3 newest backups.
        broot = os.path.join(self.base, "data", "backups")
        for old_backup in sorted(os.listdir(broot))[:-3]:
            shutil.rmtree(os.path.join(broot, old_backup), ignore_errors=True)

        self.installed = new_version
        self.latest = None
        return new_version
