# Changelog

## 1.7.0
- Music between singers from your own files: put music in the new filler-music folder (or pick a folder) and choose "My music files" in Settings. It plays shuffled from the TV window, fading out for each singer and back in afterwards, with pause/play/next in the host window.
- Background picture: choose your own picture for the between-songs screen in Settings, with a darkening slider.
- Message ticker: 📣 Messages in the host window. Scrolling messages between songs (optionally a quiet pass during songs), plus "Announce now" for one-off messages.
- Singer history: songs each singer has sung are remembered across nights with their key. Phones get a 🕘 History tab with "+ Again", and the app sets the remembered key automatically.
- Fixed: quick double-clicks on Key + / − only counted once.

## 1.6.0
- Song versions: library songs now show which version they are (e.g. "Sound Choice · SC8001-01", "Chartbuster · CB30001-05"), taken from the disc code in the file name, or the folder name when there's no code. Shown in search results (host and phones), singer queues, Up next and Now playing; searching by brand works too. Name unknown codes in Settings → Karaoke brand codes.
- Singer queues in the Rotation panel are easier to read: title and version on two lines, with the buttons appearing when you hover.

## 1.5.1
- The TV now lists the next few singers in the corner while a song plays: small and faint, brightening for a few seconds when the line-up changes. Choose how many (or 0 to hide it) in Settings → "Next singers shown on the TV during a song". Default: 3.

## 1.5.0
- Spotify break music now simply continues whatever Spotify is already playing (on the device it's playing on), fading out for each singer and back in afterwards. The playlist picker and shuffle option are gone. "Play on" can still force this PC or a specific device.
- YouTube test plays: every requested YouTube video is test-played (muted, hidden) on the TV window for about 10 seconds. Videos that YouTube blocks are removed from the queue right away and the guest's phone asks them to pick another version; videos that pass show ✓.

## 1.4.0
- Guests from anywhere: turn it on in Settings and the QR code works on any phone, even on mobile data, through a free Cloudflare link (no account needed). Only the guest page is reachable through the link; host controls, the TV screen, settings and your Spotify sign-in are not. Guests using the link need a 4-digit code shown on the TV (scanning the QR fills it in). The link changes each time Karaoke Night starts.

## 1.3.0
- Experimental: play Spotify inside Karaoke Night. Turn on "Play inside Karaoke Night" in Settings → Spotify break music; the TV window becomes a Spotify player, so the Spotify app isn't needed. If it can't start, the app explains why and uses the Spotify app on this PC instead. Existing connections need to reconnect Spotify once to allow it.

## 1.2.6
- Fixed "Expecting value: line 1 column 1" when starting a song with Spotify break music: Spotify sometimes replies in plain text, which the app now handles.
- A Spotify problem can no longer stop a singer's song from starting; the music is paused without a fade if needed.

## 1.2.5
- New 📺 TV screen button in the host window: a map of your monitors. Click one to move the lyrics window there, full screen. It also has a full-screen on/off switch.

## 1.2.4
- YouTube: closed captions are switched off (karaoke videos already show the lyrics).
- TV screen: removed the "Double-click for full screen" text (double-clicking still works).

## 1.2.3
- Spotify break music now always plays in the Spotify app on this PC, never on another device that happened to be active (like an Echo or a phone). You can choose a different device under Settings → Spotify → Play on.
- Playlists made by Spotify (Today's Top Hits, Daily Mix, Discover Weekly…) are shown separately, because Spotify doesn't let apps play them. Choosing one explains how to make your own copy.
- A clearer message instead of "Not found." when Spotify can't start the music, plus an automatic retry when the device was asleep.

## 1.2.2
- Updates show up right away: the update check no longer sees GitHub's 5-minute-old cached copy.

## 1.2.1
- Spotify: "My playlists" now lists every playlist in your library, including saved ones, grouped into "Made by you" and "Saved playlists" (it used to stop after 50).

## 1.2.0
- Updates: Karaoke Night checks GitHub for new versions and updates itself from the host window.
- Spotify break music fades out before each singer and back in afterwards.

## 1.1.0
- Spotify break music between singers.
- Approve guest requests before they join the queue.
- YouTube search hides videos that can't play here; videos that fail are skipped automatically.

## 1.0.0
- First version: host window, TV display, phone requests, Create Track, YouTube.
