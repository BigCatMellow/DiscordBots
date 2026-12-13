# Discord Music Bot and Clubhouse

A single-server, self-hosted Discord music bot for Linux Mint 22.x / Python 3.12.
Uses discord.py 2.7.1 (DAVE voice encryption support) and FFmpeg, no Java or
Lavalink required for this version. No inbound ports, subscription or public
web server. Only play audio you are authorized to share.

## Implemented

- Local MP3, FLAC, WAV, OGG, Opus, M4A and AAC library, recursive search by filename.
- Operator-configured HTTP(S) direct audio streams (e.g. permitted internet radio).
- YouTube: `/music youtube <search or link>` plays one video via yt-dlp. Only
  single-video youtube.com / youtu.be links are accepted (no playlists, live
  streams or videos over 3 hours); input is reduced to a validated video ID
  before reaching yt-dlp. Streaming outside YouTube's player is against
  YouTube's terms of service; use at your own risk.
- Queued YouTube tracks are downloaded ahead (next 10, two at a time) into
  CACHE_DIR (default ./cache) and played from disk. A track played with nothing
  ahead of it, or not yet downloaded, streams immediately and is downloaded in
  the background. Files of the last 3 played tracks are kept for instant
  replays (also across restarts); older ones are deleted.
- YouTube playlists: `/music play` or `/music youtube` with a
  youtube.com/playlist link queues up to 50 videos.
- Now-playing message with buttons (pause/resume, skip, stop, shuffle, queue),
  posted in the channel where music was last requested.
- Queue editing: `/music remove`, `/music move`, `/music jump`.
- Saved playlists: `/music playlist save|load|list|delete` (stored in
  PLAYLISTS_FILE, default ./playlists.json).
- Autoplay: `/music autoplay on` keeps playing related YouTube songs when the
  queue runs out.
- Queue survives restarts (STATE_FILE, default ./state.json). After a restart
  the bot rejoins its last voice channel and resumes if anyone is in it.
- Lyrics: `/music lyrics` for the current song (or `song:` to name one), from
  lrclib.net; only the song title is sent.
- Request channel: `/music setup` (server managers) creates #music-requests (or
  uses a channel you pick), posts and pins instructions, and makes it the home
  of the now-playing message. Anything typed there is queued (library match,
  else YouTube) and the message is removed. Needs Message Content Intent enabled
  on the Bot page of the developer portal, plus Manage Channels, Manage
  Messages, Pin Messages and Read Message History. Without the intent the bot
  still runs; only typed requests are disabled.
  Every 5 minutes, messages older than 30 minutes are removed from the request
  channel (pins, the current now-playing message and the newest message stay).
- Radio: `/music radio <genre>` (or `radio: <genre>` in the request channel)
  queues 10 song-length YouTube results for the genre and keeps refilling with
  more of it when the queue runs low, until `/music stop` or `/music autoplay off`.
- Now playing shows who requested the song, a progress bar (updated every 15s)
  and what's next. ⏮️ / `/music previous` goes back; `/music history` lists
  recent songs.
- Fair queue: requests take turns between people; radio/autoplay picks always
  wait behind real requests.
- Empty channel: if everyone leaves voice the bot pauses, leaves after 5 minutes
  and keeps the queue; it rejoins and resumes when someone comes back.
- Spotify song links (open.spotify.com/track/…, spotify:track:…) are matched to
  YouTube using the public page's title/artist. Albums/playlists aren't supported.
- `/music stats`: top requesters and most played songs (stats.json).
- Daily restart at 05:00 (deploy/music-bot-restart.timer) keeps yt-dlp current;
  playlists.json and stats.json are backed up to ./backups/ daily (14 kept).
  Install: copy both deploy/music-bot-restart.* files to ~/.config/systemd/user/,
  then `systemctl --user daemon-reload && systemctl --user enable --now music-bot-restart.timer`.
- Personality: replies come with sarcastic gnome commentary (musicbot/persona.py).
  Set FAVORITE_USER_ID in .env to the one Discord user the gnome actually likes;
  they get the warm lines instead. `/music play` also accepts YouTube links, or a bare video ID like `3sUGkclhvV8` (a cache filename like `3sUGkclhvV8.webm` works too).
- Shared bounded FIFO queue (100 pending tracks), pause, resume, skip, stop,
  shuffle, repeat, volume, leave, search, queue and administrator rescan.
- Controls require the user's voice channel to match the bot's; commands are
  registered only in the configured guild. Idle disconnect after 3 minutes.
- systemd user service and restart-on-failure; no token in repository.

Not yet implemented: Spotify/Apple Music playback, EQ, crossfade.
Network streams are operator-trusted, not user-submitted URLs. Live Discord
voice playback needs a real token and a manual smoke test.

## 1. Create Discord application

1. Visit https://discord.com/developers/applications and create an application.
2. Open Bot, reset/copy its token into the local .env only. Never share it.
3. Under Installation use Guild Install with bot and applications.commands
   scopes; grant View Channels, Send Messages, Connect and Speak. Do not grant
   Administrator. Install it into your intended Discord server.
4. Enable Developer Mode in Discord settings and copy your server ID.
   Message Content Intent is optional for typed requests; slash commands and
   voice do not require privileged intents. Allow outbound HTTPS and voice UDP;
   no router port forwarding is needed.

## 2. Install on Linux Mint

Run these on the Dell under a normal, dedicated Linux user account.
The systemd sample expects the checkout at ~/DiscordBots.

```sh
sudo apt update
sudo apt install git python3 python3-venv ffmpeg libopus0
cd ~
git clone https://github.com/BigCatMellow/DiscordBots.git
cd DiscordBots/music-bot
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env
chmod 600 .env
mkdir -p music
nano .env
```

Set DISCORD_TOKEN and DISCORD_GUILD_ID in .env. Keep the file private.
Put authorized audio into music/ or set MUSIC_DIR to an absolute library path.
Optional: copy streams.example.json to streams.json and replace the example
with trusted direct audio URLs for stations that permit your use. Do not put
secrets in stream URLs or give untrusted users access to the config/library.
FFmpeg will read operator-controlled input; do not point at untrusted playlists
or untrusted files. No network streams are enabled by default.

## 3. Test interactively

```sh
.venv/bin/python -m unittest discover -s tests -v
set -a
. ./.env
set +a
.venv/bin/python -m musicbot.bot
```

Use shell-compatible values in .env (quote paths containing spaces).
In Discord, join a regular voice channel and run /music search followed by
/music play with a unique title. Check that audio is audible, queue two songs,
test skip/pause/resume/repeat/volume, confirm a user in another channel cannot
control playback, then leave and verify the bot disconnects. Ctrl+C stops the
foreground process. Do not run foreground and systemd instances simultaneously.

## 4. Start automatically

```sh
mkdir -p ~/.config/systemd/user
cp deploy/music-bot.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now music-bot
sudo loginctl enable-linger "$USER"
systemctl --user status music-bot
```

The service upgrades yt-dlp each time it starts. If YouTube playback stops
working, run `systemctl --user restart music-bot` to pull the latest yt-dlp.

Inspect logs with `journalctl --user -u music-bot -n 100 --no-pager`.
Disable automatic suspend in Mint's power settings. If supported, configure
BIOS power recovery separately. Stop with `systemctl --user stop music-bot`.
After a reviewed update, stop the service, pull the intended branch, reinstall
requirements, run tests, and restart. Do not overwrite .env. To uninstall the
service: disable --now it, remove its unit file and daemon-reload.

## Security and operational boundaries

The owner controls the music directory and stream configuration. No arbitrary
URLs (YouTube input is restricted to single-video IDs), remote command execution, file uploads, listening/recording, public
dashboard, or external music-account credentials. Do not share the bot token;
rotate it in the developer portal if leaked. Only invite the bot to your
intended server. Music title matching is deterministic and refuses ambiguity.
Logs are local. For multiple servers or more complex online sources, add
explicit source adapters and isolated per-guild state, rather than opening
arbitrary FFmpeg input to Discord users.

## Development roadmap

1. Complete real Discord voice and reboot smoke tests on the Dell.
2. Add interactive player controls and persistent favorites/playlists.
3. Evaluate permitted online music source adapters, with reliability and
   platform restrictions documented before enabling them.
4. Consider Lavalink if multi-guild playback or heavier audio features justify it.

## Clubhouse core (first implementation)

- `/club roll 2d6+3`, `/club rolls`, `/club choose`, `/club count`,
  `/club counters`, `/club save`, `/club recall`, `/club resolve`, `/club remove`.
  Explicit records (quote, note, link, prediction) are shared with guild members.
  Do not save private material. `/club forget confirm:true` deletes your
  saved records, roll history and sound preferences; shared counters remain.
- `/sound list`, `/sound play fanfare`, `/sound personal Entrance fanfare`.
  Select Exit instead for departure sounds, or name off to disable.
  An original synthesized fanfare is included. Operator-managed authorized
  PCM WAV clips (48 kHz, stereo, 16-bit, max eight seconds) go in sounds/
  beside STATE_FILE. No uploads. Effects overlay music with fixed ducking.
  Paused music refuses effects; track transitions can interrupt them.
  Entrances only play when the bot is connected in that voice channel;
  empty channels, reconnect spam and overlapping effects are suppressed.
- New records are stored in clubhouse.sqlite3 beside STATE_FILE with private
  file permissions. The daily restart also snapshots this database alongside
  playlists/stats (14 daily backups kept). Snapshots use SQLite backup, so
  committed data is consistent. Database operations run outside the Discord
  event loop. Existing music JSON is unchanged.

### Local web dashboard (optional)

Set CLUBHOUSE_PANEL=1 in .env, optionally CLUBHOUSE_PORT=8765, and restart.
Join voice and run /panel; open http://127.0.0.1:8765 on the server or via
an already-authorized SSH tunnel and paste the private session code.
The code expires after one hour, is replaced when reissued, is revoked by
Disconnect, and is not in the URL or browser storage. The panel uses the
existing queue and player with two-second state refresh, search, requests, controls, queue edits and sound buttons.
Every API call checks the requesting member's guild/voice state; mutations
recheck voice permissions under the player lock. Queue edits reject stale
revisions, including changes involving duplicate tracks. API requests are
limited to 120 per minute per member and one concurrent mutation per member.
The dashboard is off by default and binds only loopback. Do not expose it
through public forwarding, a reverse proxy or a tunnel to the internet.
OAuth2 and reviewed remote access are future work.

Not implemented: web social editing, reminders/polls, AI catch-up, voice
recording, advanced audio mixing, uploads, private previews and other
roadmap items. No passive conversation archive. Live Discord audible
playback and restart smoke tests still require the operator. See
[release checks and update steps](../docs/clubhouse-release.md) and the
[roadmap](../docs/clubhouse-roadmap.md).
