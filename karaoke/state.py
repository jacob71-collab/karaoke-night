"""Singer rotation, per-singer song lists and what is playing now.

Rotation rules (the usual karaoke-host convention):
  * Singers take turns in rotation order; each turn sings the first song on their own list.
  * Singers with nothing queued are skipped but keep their place.
  * A new singer joins at the end of the current round, so nobody who is waiting gets bumped.
"""
import json
import os
import threading
import time
import uuid


def _uid():
    return uuid.uuid4().hex[:10]


class State:
    def __init__(self, path):
        self.path = path
        self.lock = threading.RLock()
        self.singers = []        # [{id, name, queue: [item], tokens: [str]}]
        self.next_id = None      # id of the singer whose turn is next
        self.now = None          # current performance
        self.status = "idle"     # idle | playing | between
        self.history = []
        self.requests = []       # guest requests waiting for the host's OK
        self.on_sung = None      # callback(now) when a performance ends (for singer history)
        self._load()

    # ---------- persistence ----------
    def _load(self):
        if not os.path.exists(self.path):
            return
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                d = json.load(f)
            self.singers = d.get("singers", [])
            self.next_id = d.get("next_id")
            self.history = d.get("history", [])
            self.requests = d.get("requests", [])
            # A song that was playing when the app closed goes back to the top of its singer's list.
            now = d.get("now")
            if now:
                s = self.singer(now.get("singer_id"))
                if s:
                    s["queue"].insert(0, now["item"])
            self.status = "idle"
        except Exception as e:
            print(f"[state] Could not read saved state: {e}")

    def save(self):
        with self.lock:
            d = {"singers": self.singers, "next_id": self.next_id, "now": self.now,
                 "history": self.history[-300:], "requests": self.requests}
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(d, f, indent=1)
            os.replace(tmp, self.path)

    # ---------- singers ----------
    def singer(self, sid):
        return next((s for s in self.singers if s["id"] == sid), None)

    def singer_by_name(self, name):
        key = (name or "").strip().casefold()
        return next((s for s in self.singers if s["name"].casefold() == key), None)

    def _index(self, sid):
        for i, s in enumerate(self.singers):
            if s["id"] == sid:
                return i
        return -1

    def add_singer(self, name, token=None):
        name = (name or "").strip()[:40]
        if not name:
            raise ValueError("Enter a name.")
        with self.lock:
            s = self.singer_by_name(name)
            if s:
                if token and token not in s["tokens"]:
                    s["tokens"].append(token)
                return s
            s = {"id": _uid(), "name": name, "queue": [], "tokens": [token] if token else []}
            idx = self._index(self.next_id)
            if idx >= 0:
                # Inserting just before the next singer = the end of the current round.
                self.singers.insert(idx, s)
            else:
                self.singers.append(s)
                self.next_id = s["id"]
            self.save()
            return s

    def remove_singer(self, sid):
        with self.lock:
            idx = self._index(sid)
            if idx < 0:
                return
            if self.next_id == sid:
                n = len(self.singers)
                self.next_id = self.singers[(idx + 1) % n]["id"] if n > 1 else None
            self.singers.pop(idx)
            self.save()

    def rename_singer(self, sid, name):
        name = (name or "").strip()[:40]
        with self.lock:
            s = self.singer(sid)
            if s and name:
                s["name"] = name
                self.save()

    def move_singer(self, sid, direction):
        with self.lock:
            i = self._index(sid)
            j = i + (1 if direction > 0 else -1)
            if i < 0 or j < 0 or j >= len(self.singers):
                return
            self.singers[i], self.singers[j] = self.singers[j], self.singers[i]
            self.save()

    def reorder(self, ids):
        """Set the rotation from a list of singer ids; the first one sings next."""
        with self.lock:
            by_id = {s["id"]: s for s in self.singers}
            order = [by_id[i] for i in ids if i in by_id]
            order += [s for s in self.singers if s not in order]
            if order:
                self.singers = order
                self.next_id = order[0]["id"]
                self.save()

    def set_next(self, sid):
        with self.lock:
            if self.singer(sid):
                self.next_id = sid
                self.save()

    def rotation_order(self):
        """Singers in the order their turns will come, starting with the next singer."""
        with self.lock:
            idx = self._index(self.next_id)
            if idx < 0:
                return list(self.singers)
            return self.singers[idx:] + self.singers[:idx]

    # ---------- songs ----------
    def add_song(self, sid, item, added_by="host"):
        with self.lock:
            s = self.singer(sid)
            if not s:
                raise ValueError("Singer not found.")
            item = dict(item)
            item["uid"] = _uid()
            item["added_by"] = added_by
            s["queue"].append(item)
            self.save()
            return item

    def remove_song(self, sid, uid, token=None):
        with self.lock:
            s = self.singer(sid)
            if not s:
                return False
            for i, it in enumerate(s["queue"]):
                if it["uid"] == uid:
                    if token is not None and it.get("added_by") != token:
                        return False
                    s["queue"].pop(i)
                    self.save()
                    return True
            return False

    def move_song(self, sid, uid, direction):
        with self.lock:
            s = self.singer(sid)
            if not s:
                return
            q = s["queue"]
            i = next((k for k, it in enumerate(q) if it["uid"] == uid), -1)
            j = i + (1 if direction > 0 else -1)
            if i < 0 or j < 0 or j >= len(q):
                return
            q[i], q[j] = q[j], q[i]
            self.save()

    # ---------- requests waiting for approval ----------
    def add_request(self, name, token, item):
        with self.lock:
            r = {"id": _uid(), "name": (name or "").strip()[:40], "token": token, "item": dict(item),
                 "at": time.time()}
            self.requests.append(r)
            self.save()
            return r

    def take_request(self, rid):
        with self.lock:
            for i, r in enumerate(self.requests):
                if r["id"] == rid:
                    self.requests.pop(i)
                    self.save()
                    return r
            return None

    def cancel_request(self, rid, token):
        with self.lock:
            for i, r in enumerate(self.requests):
                if r["id"] == rid and r.get("token") == token:
                    self.requests.pop(i)
                    self.save()
                    return True
            return False

    def pending_count(self, name):
        key = (name or "").strip().casefold()
        return sum(1 for r in self.requests if r["name"].casefold() == key)

    # ---------- turns ----------
    def upcoming(self, limit=25):
        """Simulate the rotation: who sings what, in order."""
        with self.lock:
            order = self.rotation_order()
            queues = {s["id"]: list(s["queue"]) for s in order}
            out = []
            while len(out) < limit:
                added = False
                for s in order:
                    q = queues[s["id"]]
                    if q:
                        out.append({"singer_id": s["id"], "singer": s["name"], "item": q.pop(0)})
                        added = True
                        if len(out) >= limit:
                            break
                if not added:
                    break
            return out

    def has_upcoming(self):
        return any(s["queue"] for s in self.singers)

    def start(self, sid=None, uid=None):
        """Start the next turn, or a specific singer's song when sid/uid are given (host override)."""
        with self.lock:
            if sid is None:
                s = next((s for s in self.rotation_order() if s["queue"]), None)
                if not s:
                    return None
            else:
                s = self.singer(sid)
                if not s or not s["queue"]:
                    return None
            q = s["queue"]
            k = 0
            if uid:
                k = next((i for i, it in enumerate(q) if it["uid"] == uid), 0)
            item = q.pop(k)
            self._archive()
            # Advance the rotation only when this was the singer's normal turn.
            if self.next_id == s["id"] or self._index(self.next_id) < 0:
                i = self._index(s["id"])
                self.next_id = self.singers[(i + 1) % len(self.singers)]["id"]
            self.now = {"perf_id": _uid(), "singer_id": s["id"], "singer": s["name"], "item": item,
                        "key": 0, "vocal": 0.0, "offset_ms": 0, "started_at": time.time()}
            self.status = "playing"
            self.save()
            return self.now

    def finish(self):
        with self.lock:
            self._archive()
            self.status = "between" if self.has_upcoming() else "idle"
            self.save()

    def requeue_current(self):
        """Put the current song back at the top of its singer's list (e.g. 'not ready yet')."""
        with self.lock:
            if not self.now:
                return
            s = self.singer(self.now["singer_id"])
            if s:
                s["queue"].insert(0, self.now["item"])
            self.now = None
            self.status = "between" if self.has_upcoming() else "idle"
            self.save()

    def _archive(self):
        if self.now and self.on_sung:
            try:
                self.on_sung(dict(self.now))
            except Exception as e:
                print(f"[history] {e}")
        if self.now:
            self.history.append({"singer": self.now["singer"], "title": self.now["item"].get("title"),
                                 "artist": self.now["item"].get("artist"), "at": self.now["started_at"]})
            self.now = None

    def clear(self):
        with self.lock:
            self.singers, self.next_id, self.now, self.history = [], None, None, []
            self.requests = []
            self.status = "idle"
            self.save()
