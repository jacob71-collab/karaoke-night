"""Online lookups: synced lyrics (LRCLIB) and YouTube (official Data API + oEmbed)."""
import html
import json
import re
import urllib.error
import urllib.parse
import urllib.request

USER_AGENT = "KaraokeNight/1.0 (home karaoke app)"


def _get_json(url, timeout=15):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


# ---------------- Lyrics (https://lrclib.net, free, no key) ----------------
def find_lyrics(artist, title, duration=None):
    """Return {"synced": str|None, "plain": str|None, "source": str} or None."""
    base = "https://lrclib.net/api/search?"
    queries = []
    if artist:
        queries.append({"track_name": title, "artist_name": artist})
    queries.append({"q": f"{artist} {title}".strip()})
    for params in queries:
        try:
            results = _get_json(base + urllib.parse.urlencode(params))
        except (urllib.error.URLError, TimeoutError, ValueError) as e:
            print(f"[lyrics] lookup failed: {e}")
            continue
        if not results:
            continue

        def score(r):
            synced = bool(r.get("syncedLyrics"))
            diff = abs((r.get("duration") or 0) - duration) if duration else 0
            close = diff <= 3 if duration else True
            return (not (synced and close), not synced, diff)

        results = [r for r in results if not r.get("instrumental")] or results
        best = sorted(results, key=score)[0]
        if duration and best.get("duration") and abs(best["duration"] - duration) > 15:
            # Very different length: probably another version. Still usable for plain lyrics.
            best = dict(best, syncedLyrics=None)
        if best.get("syncedLyrics") or best.get("plainLyrics"):
            return {"synced": best.get("syncedLyrics"), "plain": best.get("plainLyrics"),
                    "source": f"LRCLIB: {best.get('artistName')} - {best.get('trackName')}"}
    return None


# ---------------- YouTube ----------------
YT_ID_RE = re.compile(r"(?:v=|youtu\.be/|/embed/|/shorts/|/live/|^)([A-Za-z0-9_-]{11})(?:[?&#/]|$)")


def parse_youtube_id(text):
    text = (text or "").strip()
    m = YT_ID_RE.search(text)
    return m.group(1) if m else None


def _api_error(e):
    try:
        return json.loads(e.read().decode())["error"]["message"]
    except Exception:
        return str(e)


def youtube_search(api_key, query, karaoke=True, region="", blocked=()):
    """Search YouTube, keeping only videos that should play inside this app."""
    q = query.strip()
    if karaoke and "karaoke" not in q.lower():
        q += " karaoke"
    params = {"part": "snippet", "type": "video", "maxResults": "40", "q": q, "key": api_key,
              "videoEmbeddable": "true",    # owner allows the embedded player
              "videoSyndicated": "true"}    # playable outside youtube.com
    if region:
        params["regionCode"] = region       # viewable in your country
    try:
        data = _get_json("https://www.googleapis.com/youtube/v3/search?" + urllib.parse.urlencode(params))
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"YouTube search failed: {_api_error(e)}")
    found = []
    for it in data.get("items", []):
        vid = (it.get("id") or {}).get("videoId")
        sn = it.get("snippet") or {}
        if not vid or vid in blocked or sn.get("liveBroadcastContent", "none") != "none":
            continue
        thumbs = sn.get("thumbnails") or {}
        found.append({"yt_id": vid, "title": html.unescape(sn.get("title", "")),
                      "channel": html.unescape(sn.get("channelTitle", "")),
                      "thumb": (thumbs.get("medium") or thumbs.get("default") or {}).get("url")})
    if not found:
        return []
    # Second check per video (costs 1 quota unit): embeddable, public, not age-restricted, not region-blocked.
    try:
        details = _get_json("https://www.googleapis.com/youtube/v3/videos?" + urllib.parse.urlencode(
            {"part": "status,contentDetails", "id": ",".join(v["yt_id"] for v in found), "key": api_key}))
    except Exception:
        return found[:20]
    ok = set()
    for it in details.get("items", []):
        st, cd = it.get("status") or {}, it.get("contentDetails") or {}
        if not st.get("embeddable", True) or st.get("privacyStatus") != "public":
            continue
        if st.get("uploadStatus", "processed") != "processed":
            continue
        if (cd.get("contentRating") or {}).get("ytRating") == "ytAgeRestricted":
            continue  # age-restricted videos never play in embedded players
        rr = cd.get("regionRestriction") or {}
        if region and (region in rr.get("blocked", []) or ("allowed" in rr and region not in rr["allowed"])):
            continue
        ok.add(it.get("id"))
    return [v for v in found if v["yt_id"] in ok][:20]


def youtube_info(yt_id):
    """Title and channel of a video, without an API key."""
    url = "https://www.youtube.com/oembed?format=json&url=" + urllib.parse.quote(
        f"https://www.youtube.com/watch?v={yt_id}", safe="")
    try:
        d = _get_json(url, timeout=10)
        return {"yt_id": yt_id, "title": d.get("title") or yt_id, "channel": d.get("author_name", ""),
                "thumb": f"https://i.ytimg.com/vi/{yt_id}/mqdefault.jpg"}
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise RuntimeError("That video's owner doesn't allow it to be played in other apps.")
        if e.code in (400, 404):
            raise RuntimeError("Couldn't find that YouTube video.")
        raise RuntimeError(f"YouTube lookup failed ({e.code}).")
    except Exception:
        # Offline or blocked: still allow queueing it.
        return {"yt_id": yt_id, "title": f"YouTube video {yt_id}", "channel": "",
                "thumb": f"https://i.ytimg.com/vi/{yt_id}/mqdefault.jpg"}
