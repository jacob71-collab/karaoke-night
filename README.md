# 🎤 Karaoke Night

A karaoke hosting app for your PC. It has:

- **A host window** for you: the singer rotation, everyone's song lists, and playback controls (pause, restart, key change, guide vocals, lyrics timing).
- **A TV window** that plays the songs full screen on your TV or projector. Between songs it shows who's up next and a QR code.
- **A phone page** for guests: they scan the QR code, type their name and pick songs. No app to install.
- **Create Track**, which turns a song file into a karaoke track. It removes the vocals with AI on your own PC and adds synced lyrics.
- **YouTube**, which plays karaoke videos through YouTube's own player.

---

## 1. Install (one time)

1. Install **Python** (3.10 or newer) from <https://www.python.org/downloads/>.
   During setup, **tick "Add python.exe to PATH"**.
2. On this GitHub page, click **Code → Download ZIP**. Unzip it somewhere permanent, for example `Documents\KaraokeNight`.
3. Double-click **`start.bat`**.
   The first start downloads about 1 GB of libraries, which takes a few minutes. Later starts are quick.
4. When Windows Firewall asks, choose **Allow** on **private networks**, so phones can connect.

On macOS or Linux, run `./start.sh` instead.

## 2. Hosting a night

1. Connect the TV with HDMI and set Windows to **Extend** the displays (`Win + P` → Extend).
2. Start the app. The host window opens on your laptop. The TV window opens full screen on the second screen.
   - If it opens on the wrong screen, click **📺 TV screen** in the host window and pick the right monitor. (You can also drag it and **double-click** it to switch full screen on or off.)
   - Sound plays wherever the TV window is. Pick your TV or speakers as the Windows sound output.
3. Guests scan the QR code on the TV (or click **📱 Guest sign-up** to show it on your laptop). Their phones must be on **the same Wi-Fi** as the PC.
4. Press **▶ Start** for each singer. When a song ends, the next singer's name comes up on the TV.
   You can make the next song start automatically in **⚙ Settings → Auto-start**.

**Rotation:** everyone takes turns. Each turn, a singer sings the first song on their own list. New singers join at the end of the current round. Use ▲▼ to reorder; the singer at the top goes next. Each guest can have **3 songs** waiting at once (you can change this in Settings).

**During a song:**
- **Key:** move the song up or down by up to 6 semitones, so it fits the singer's range.
- **Guide vocals:** for tracks you created, fade the original singer back in quietly as a helper.
- **Lyrics timing:** nudge lyrics earlier or later. The change is remembered for that song.
- **Not ready:** puts the song back at the top of the singer's list.

## 3. Your karaoke library

Put karaoke files in the **`library`** folder, or add other folders in **⚙ Settings**. The app recognizes:

| Files | What it is |
|---|---|
| `Artist - Title.mp4` (also .mkv, .webm, .mov) | Karaoke videos with the lyrics on screen |
| `Artist - Title.mp3` + `Artist - Title.cdg` | Classic MP3+G karaoke discs. Unzip `.zip` packs first. |
| `Artist - Title.mp3` + `Artist - Title.lrc` | An instrumental plus synced lyrics (what Create Track makes) |

Names like `SC8001-01 - Artist - Title` work too. The disc code becomes the song's **version label**, so when you have several versions of a song you can tell them apart: `SC` = Sound Choice, `CB` = Chartbuster, `SF` = Sunfly, `PHM` = Pop Hits Monthly, `THM` = Top Hits Monthly. Name other codes in **⚙ Settings → Karaoke brand codes** (for example `SGB = Sing Hits`). Files without a code show their folder name instead, so a folder like `Sunfly Vol 12` works as a label too. You can also search by version, e.g. "prayer chartbuster".

## 4. Create Track: make your own karaoke tracks

Open the **✨ Create Track** tab and drop in a song file you own (MP3, FLAC, M4A, WAV or a music video). Then choose a mode:

| Mode | What it does | Speed without a graphics card |
|---|---|---|
| **Karaoke** (default) | Removes the lead singer and keeps the backing vocals | About as long as the song |
| **Instrumental** | Removes all vocals | About as long as the song |
| **Best quality** | Best separation (BS-RoFormer model) | Several times longer |

The app then:
1. removes the vocals on your PC (the model downloads automatically the first time),
2. saves the instrumental and the vocals in `library\Created`, and
3. looks up **synced lyrics** on [LRCLIB](https://lrclib.net), a free lyrics database. If none are found, use **Find lyrics** in the Library tab to try a different spelling, or save your own `.lrc` file next to the track.

**Auto-import folder:** anything saved into the **`auto-import`** folder becomes a karaoke track automatically. Point your browser's download folder there when you buy songs.

Start from the best file you have. A purchased MP3 or a CD rip separates much more cleanly than a low-quality copy.

### Faster with a graphics card (optional)
- **NVIDIA:** open a terminal in this folder and run
  `.venv\Scripts\python -m pip install "audio-separator[gpu]"` together with the CUDA build of PyTorch from <https://pytorch.org>.
- **AMD or Intel on Windows:** run `.venv\Scripts\python -m pip install "audio-separator[dml]"`, then tick **Use the graphics card** in Settings.

## 5. YouTube

- **Paste a link:** in the **▶ YouTube** tab (or on a guest's phone), paste a YouTube link to queue it. This needs no setup.
- **Search YouTube inside the app:** add a free API key in **⚙ Settings**:
  1. Go to <https://console.cloud.google.com>, sign in, and create a project.
  2. Open **APIs & Services → Library**, find **YouTube Data API v3** and click **Enable**.
  3. Open **APIs & Services → Credentials → Create credentials → API key**, copy the key and paste it into Settings.
  The free quota allows about 100 searches a day.

**Test plays:** some videos are blocked from playing outside youtube.com, and YouTube only says so once they start. So every requested video is quietly test-played on the TV window for about 10 seconds (muted and hidden). Videos that fail are removed straight away, and the guest's phone asks them to pick another version; videos that pass get a ✓. Keep the TV window open so the tests can run.

YouTube videos play through YouTube's official player, so they need internet. Key change doesn't work for them, and some videos can't be played outside youtube.com because their owners don't allow it. The app tells you when that happens.

## 6. Music between singers, pictures and messages

**Music from your own files:** put MP3/M4A/FLAC files in the **`filler-music`** folder (or choose another folder in Settings), then in **⚙ Settings → 🎶 Music between singers** choose **My music files**. They play shuffled from the TV window between singers, fading out before each song and back in afterwards. The 🎶 bar in the host window shows the track and has pause, play and next buttons. (Choose **Spotify** there instead to use the Spotify setup below.)

**Background picture:** **⚙ Settings → 🖼️ Picture behind the "next up" screen → Choose picture…** puts your own picture (bar logo, party photo…) behind the between-songs screen. The slider darkens it so the names stay readable.

**Message ticker:** **📣 Messages** in the host window. Type messages one per line (drink specials, last call, Wi-Fi password, birthdays) and they scroll along the bottom of the TV between songs. Tick **Also show quietly during songs** for one small pass every 4 minutes. **Announce now** sends a one-off message across the TV straight away, even mid-song ("Taxi for Mike is outside").

**Singer history:** every song a singer finishes is remembered across nights, with the key they used. On their phone, the **🕘 History** tab lists what they've sung, with **+ Again** to queue it. When someone sings a song again, the app sets the same key automatically. Singers keep their history by using the same name each time. Songs skipped in the first 15 seconds don't count.

## 6b. Spotify break music

With **Spotify Premium**, whatever you're playing on Spotify keeps going between singers. When you press Start, the music fades out over a few seconds and pauses before the singer's song begins, and it continues (fading back in) when the song ends. Change the fade length (or set 0 for no fade) in Settings. The music plays wherever Spotify plays on this PC, so set Windows' sound output to the TV or speakers.

**One-time setup (about 5 minutes):**
1. Open <https://developer.spotify.com/dashboard> and log in with your Spotify account.
2. Click **Create app**. Name it *Karaoke Night*; the description can be anything.
3. Under **Redirect URIs**, add exactly `http://127.0.0.1:8765/spotify/callback`, then click **Add**.
4. Tick **Web API**, accept the terms and click **Save**.
5. Copy the app's **Client ID**. In Karaoke Night open **⚙ Settings → Spotify break music**, paste it, and click **Connect Spotify**. Log in and click **Agree**.
6. Click **Save**.

Before the night starts, just play something on Spotify (a playlist, an album, a radio station), on this PC or any of your devices. Karaoke Night pauses and continues it. To always use one device, choose it under **Play on**. In the host window, the green 🎵 bar shows the current track, with pause/play, next track, and an **Auto** switch to turn break music on or off.

**Experimental: no Spotify app needed.** Tick **Play inside Karaoke Night** in the Spotify settings and click **Save**. If you connected Spotify before version 1.3.0, click **Disconnect** and **Connect Spotify** once more to give the extra permission. The TV window then becomes a Spotify player ("Karaoke Night") and the music plays from it. Spotify doesn't officially support its player in app windows like this one, so it may not work; Settings shows whether it's ready, and if it isn't, the app uses the Spotify app on this PC as before.

If Spotify says your account "isn't registered" for the app, open your app in the Spotify developer dashboard → **User Management** and add your Spotify email.

## 7. Guests from anywhere

Normally guests' phones must be on the same Wi-Fi as the PC. To let anyone join, including people on mobile data, open **⚙ Settings → 🌍 Guests from anywhere** and tick the box. The first time, the app downloads Cloudflare's free tunnel program (about 40 MB, no account needed). A moment later the QR code on the TV switches to a public `https://….trycloudflare.com` link.

- **Only the guest page is public.** The host controls, the TV screen, settings, your songs and your Spotify sign-in can't be reached through the link.
- **Join code:** the TV shows a 4-digit code under the QR. Scanning the QR fills it in automatically. Anyone who only has the link must type the code. Click **New code** in Settings to change it (guests then scan again).
- The link changes every time Karaoke Night starts, and it stops working when you close the app or switch the option off.
- Turning on **Approve guest requests** is a good idea when the link is public.

## 8. Updates

Karaoke Night checks GitHub for a new version when it starts (and every few hours). When one is out, a glowing **⬆ Update** button appears at the top of the host window. Click it to see what's new, then **Update now**. The app downloads the new version, restarts, and your open windows reload on their own.

Updates never touch your songs (`library`), your settings and Spotify connection (`data`), or the `auto-import` folder. The replaced app files are backed up in `data\backups`. You can also check by hand in **⚙ Settings → Check now**, or turn automatic checks off there.

## Troubleshooting

| Problem | Fix |
|---|---|
| Phones can't open the page | Check they're on the same Wi-Fi (not guest Wi-Fi or mobile data). Allow Python in Windows Firewall on private networks. |
| TV says "Click to start the sound" | Click the TV window once. Browsers block sound until someone clicks. |
| No app windows, only browser tabs | The app falls back to your browser. Drag the TV tab to the TV and press F11. |
| A video shows "format can't be played" | Convert it to MP4 (H.264), for example with HandBrake. |
| Lyrics are early or late | Use **Lyrics timing** while the song plays. The change is saved for that song. |
| Spotify: "No Spotify device is available" | Open the Spotify app on the PC (play and pause any song once), then press ▶ on the 🎵 bar. |
| Want a fresh start | **⚙ Settings → Start a new night**. |

Other options: `start.bat --browser` uses your web browser instead of app windows. `start.bat --port 9000` uses a different port.

## Where things are kept

- `library\`: your karaoke files. Created tracks go in `library\Created`.
- `auto-import\`: drop songs here to convert them automatically.
- `data\`: settings, the saved rotation (it survives a restart), and the downloaded AI models.

## Credits

- Vocal removal: [python-audio-separator](https://github.com/nomadkaraoke/python-audio-separator) with models from [Ultimate Vocal Remover](https://github.com/Anjok07/ultimatevocalremovergui) (MIT).
- Key change: [SoundTouchJS](https://github.com/cutterbl/SoundTouchJS) (MPL-2.0, see `static/vendor/soundtouch/LICENSE`).
- Synced lyrics: [LRCLIB](https://lrclib.net).
- Break music: the official [Spotify Web API](https://developer.spotify.com/documentation/web-api).

Use music you own or have the rights to. Hosting in a bar or other public venue usually needs a public-performance license.
