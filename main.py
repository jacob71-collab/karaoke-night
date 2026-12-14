"""Karaoke Night - start the app.

    python main.py            open the host window and the TV window
    python main.py --browser  use your web browser instead of app windows
    python main.py --port 9000
"""
import argparse
import os
import shutil
import sys
import threading
import time
import webbrowser

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)


def ensure_ffmpeg():
    """Use the system FFmpeg, or the copy that comes with the imageio-ffmpeg package."""
    if shutil.which("ffmpeg"):
        return True
    try:
        import imageio_ffmpeg
        src = imageio_ffmpeg.get_ffmpeg_exe()
        bin_dir = os.path.join(BASE, "data", "bin")
        os.makedirs(bin_dir, exist_ok=True)
        dest = os.path.join(bin_dir, "ffmpeg.exe" if os.name == "nt" else "ffmpeg")
        if not os.path.exists(dest):
            shutil.copy2(src, dest)
            os.chmod(dest, 0o755)
        os.environ["PATH"] = bin_dir + os.pathsep + os.environ.get("PATH", "")
        return bool(shutil.which("ffmpeg"))
    except Exception as e:
        print(f"[ffmpeg] not available: {e}")
        return False


def main():
    ap = argparse.ArgumentParser(description="Karaoke Night")
    ap.add_argument("--browser", action="store_true", help="open in your web browser instead of app windows")
    ap.add_argument("--port", type=int, default=None)
    ap.add_argument("--no-open", action="store_true", help="just run the server")
    args = ap.parse_args()

    # Let the TV window play sound without a click first (app windows on Windows use Edge WebView2).
    os.environ.setdefault("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS", "--autoplay-policy=no-user-gesture-required")
    ensure_ffmpeg()

    import uvicorn
    from karaoke.app import KaraokeApp

    # After an in-app update the app restarts itself; in browser mode the old tabs just reconnect.
    marker = os.path.join(BASE, "data", "restarting")
    restarted = False
    if os.path.exists(marker):
        try:
            restarted = time.time() - os.path.getmtime(marker) < 120
            os.remove(marker)
        except OSError:
            pass

    app = KaraokeApp(BASE, port=args.port)
    port = app.port
    server = uvicorn.Server(uvicorn.Config(app.api, host="0.0.0.0", port=port, log_level="warning"))
    # Guest-only server for the public link: reachable only from this PC (the tunnel connects to it here).
    public = uvicorn.Server(uvicorn.Config(app.public_api, host="127.0.0.1", port=app.public_port, log_level="warning"))

    def run_servers():
        # Both servers share one event loop, so live updates reach guests on either one safely.
        import asyncio

        async def both():
            await asyncio.gather(server.serve(), public.serve())
        asyncio.run(both())
    import atexit
    atexit.register(app.tunnel.stop)

    host_url = f"http://127.0.0.1:{port}/host"
    display_url = f"http://127.0.0.1:{port}/display"
    print(f"\n  Karaoke Night {app.version} is running")
    print(f"  Host controls : {host_url}")
    print(f"  TV display    : {display_url}")
    print(f"  Guests (phone): {app.guest_url()}\n")

    if args.no_open:
        run_servers()
        return

    t = threading.Thread(target=run_servers, daemon=True)
    t.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.1)

    if not args.browser:
        try:
            open_app_windows(app, host_url, display_url)
            return
        except Exception as e:
            print(f"[windows] Couldn't open app windows ({e}); using the web browser instead.")

    if not restarted:
        webbrowser.open(host_url)
        time.sleep(1)
        webbrowser.open_new(display_url)
        print("  Drag the TV display window onto the TV and press F11 for full screen.")
    else:
        print("  Restarted. Your open browser tabs reconnect by themselves.")
    print("  Close this window to stop Karaoke Night.")
    try:
        while t.is_alive():
            t.join(1)
    except KeyboardInterrupt:
        pass


def open_app_windows(app, host_url, display_url):
    import webview
    from karaoke.tvwindow import TvWindow

    class DisplayApi:
        # Only methods are shared with the page. Anything stored here must start with "_":
        # pywebview walks every public attribute, and walking the native window object hangs the app.
        def __init__(self):
            self._tv = None

        def toggle_fullscreen(self):
            if self._tv:
                self._tv.toggle_fullscreen()

    api = DisplayApi()
    host = webview.create_window("Karaoke Night - Host", host_url, width=1440, height=900, min_size=(1000, 650))
    screens = list(getattr(webview, "screens", []) or [])
    kw = {"width": 1280, "height": 720, "js_api": api, "background_color": "#000000"}
    start_fullscreen = len(screens) > 1
    if start_fullscreen:
        kw.update(screen=screens[1], fullscreen=True)   # second screen = the TV
    try:
        disp = webview.create_window("Karaoke Night - TV", display_url, **kw)
    except TypeError:  # older pywebview without the screen option
        kw.pop("screen", None)
        disp = webview.create_window("Karaoke Night - TV", display_url, **kw)
    api._tv = app.tv = TvWindow(disp, start_fullscreen)   # lets the host window move the TV window
    def quit_app():
        app.tunnel.stop()
        os._exit(0)
    host.events.closed += quit_app
    webview.start()
    app.tunnel.stop()
    os._exit(0)


if __name__ == "__main__":
    main()
