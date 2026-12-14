"""Moves the TV (lyrics) window between monitors. Only used when the app runs in its own windows."""
import threading
import time


def _screens():
    import webview
    return list(getattr(webview, "screens", []) or [])


class TvWindow:
    def __init__(self, window, fullscreen):
        self._window = window
        self.fullscreen = bool(fullscreen)
        self._lock = threading.Lock()

    def screens(self):
        """Every monitor, left to right, and which one the TV window is on now."""
        found = _screens()
        out = [{"index": i, "x": s.x, "y": s.y, "width": s.width, "height": s.height} for i, s in enumerate(found)]
        current = None
        try:
            cx = self._window.x + self._window.width // 2
            cy = self._window.y + self._window.height // 2
            for s in out:
                if s["x"] <= cx < s["x"] + s["width"] and s["y"] <= cy < s["y"] + s["height"]:
                    current = s["index"]
        except Exception:
            pass
        main_index = next((s["index"] for s in out if s["x"] == 0 and s["y"] == 0), 0)
        for n, s in enumerate(sorted(out, key=lambda s: (s["x"], s["y"])), start=1):
            s["number"] = n                     # numbered left to right (top to bottom when stacked)
            s["main"] = s["index"] == main_index
        return {"screens": out, "current": current, "fullscreen": self.fullscreen}

    def toggle_fullscreen(self):
        with self._lock:
            self._window.toggle_fullscreen()
            self.fullscreen = not self.fullscreen

    def move_to(self, index, fullscreen=True):
        found = _screens()
        if not 0 <= index < len(found):
            raise ValueError("That screen isn't connected any more.")
        s = found[index]
        with self._lock:
            if self.fullscreen:                 # full screen sticks to its monitor: leave it first
                self._window.toggle_fullscreen()
                self.fullscreen = False
                time.sleep(0.5)
            try:
                self._window.restore()          # un-maximize so it can move
            except Exception:
                pass
            self._window.resize(min(1280, s.width - 100), min(720, s.height - 100))
            self._window.move(s.x + 50, s.y + 50)
            time.sleep(0.4)
            if fullscreen:
                self._window.toggle_fullscreen()   # fills the monitor the window is now on
                self.fullscreen = True
