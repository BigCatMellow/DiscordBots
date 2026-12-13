# Clubhouse core release

This release finishes the first implementation in [PR #9](https://github.com/BigCatMellow/DiscordBots/pull/9).
It is a bounded first release of the [roadmap](clubhouse-roadmap.md), not the
completion of every proposed feature. The deployed bot was inspected at
`f86df45`, running from `~/DiscordBots/music-bot` under the `music-bot` user
service. Development and tests used a separate `~/DiscordBots-clubhouse`
worktree. The running service, `.env`, music library and persisted queue have
not been changed by this work.

## Included

- The existing music player remains authoritative for Discord and the browser.
- Optional loopback dashboard: current track/progress, local search, supported
  music requests (including radio), transport/volume/repeat, queue edits and
  local sounds. Two-second polling synchronizes clients and recovers on reload.
- Private Discord-issued sessions expire after an hour, reissuing or logout.
  Host/origin checks, current guild/voice authorization, mutation locks,
  request limits and queue revisions cover stale edits, including duplicate
  tracks. Credentials stay out of URLs, browser storage and HTTP access logs.
- Local bounded WAV soundboard with a built-in fanfare, ducking that restores
  music gain, opt-in entrances/exits and cooldowns. Paused music refuses
  effects; a music track transition can interrupt a clip. Sound-only playback
  cooperates with previous, skip, jump and new music requests.
- Explicit dice, choices, shared counters and saved quotes/notes/links/predictions.
  Record owners can resolve/delete their entries or forget their data.
- Private SQLite storage, database work outside the Discord event loop, and
  consistent daily snapshots alongside the existing 14-day JSON backups.

Remote access/OAuth, uploads, private clip previews, ambient layers,
EQ/crossfade, polls/reminders, social web editing and AI/conversation retrieval
remain future roadmap work. There is no voice recording or passive chat archive.

## Validation

- Python 3.12; discord.py 2.7.1; davey 0.1.7; aiohttp 3.14.5.
- `python -m compileall -q musicbot tests` and `git diff --check` passed.
- `python -m unittest discover -s tests -v`: **108 tests, 106 passed,
  2 optional live YouTube tests skipped**. Tests include real local HTTP,
  stale/duplicate queue edits, revoked/expired sessions, voice changes while
  awaiting the player lock or voice connection, rate limits, mixer/decoder
  lifecycle, sound opt-in/cooldowns/empty channels and SQLite backup restore.
- Headless Chromium at 1280×900 and 390×844: login, transport, volume/repeat,
  empty library search, safe text rendering, no horizontal overflow and no
  script errors. Two browser clients synchronize queue edits; logout revokes
  the code. Browser checks used temporary fake voice/music state, no bot token
  and no live Discord connection.

Audible Discord output, real slash-command synchronization and recovery through
a live service restart still require an operator/listener. Automated PCM checks
do not establish what Discord listeners hear. Keep the davey 0.1.7 pin.

## Install after review

Merge PR #9 only after its GitHub checks pass. On the host, check that the main
checkout has no local code changes (`git -C ~/DiscordBots status --short`).
Stop the service before changing its checkout; restarting interrupts playback.
The optional web panel stays disabled unless explicitly enabled in `.env`.
No systemd unit changes are required.

```sh
cd ~/DiscordBots/music-bot
systemctl --user stop music-bot
bot_backup=$(mktemp -d "$HOME/DiscordBots-update.XXXXXXXX")
git rev-parse HEAD > "$bot_backup/revision"
.venv/bin/python -m pip freeze > "$bot_backup/requirements.txt"
for item in .env state.json playlists.json stats.json clubhouse.sqlite3 clubhouse.sqlite3-wal clubhouse.sqlite3-shm; do
    if test -f "$item"; then cp -p "$item" "$bot_backup/"; fi
done
# Keep the printed path for rollback. It contains a private .env copy.
printf 'Update backup: %s\n' "$bot_backup"
git fetch origin
git merge --ff-only origin/main
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m compileall -q musicbot tests
.venv/bin/python -m unittest discover -s tests -v
```

If a step fails, fix it or use rollback below before restarting. After all
checks pass:

```sh
systemctl --user start music-bot
systemctl --user is-active music-bot
```

In Discord, verify `/music` still works, queue two songs and listen. Play
`/sound play fanfare` over music: the song should continue, duck then recover.
Try previous/skip/stop, paused playback and empty-channel return. Opt in with
`/sound personal` and verify entrance/exit behavior with two listeners.
Save a `/club` record, restart the service, and confirm both the music queue
and record recover. Enable the optional local panel only if wanted, restart,
run `/panel` while in voice, and verify a browser action appears in Discord.
Keep logs local and redact any credentials before sharing excerpts.

## Rollback

Use the recorded backup path in place of `/path/to/update-backup`. Keep the
service stopped while switching revisions. This restores code and dependencies;
the older bot ignores the new SQLite database. Do not delete that database.
If restoring data too, copy only the intended saved files while stopped;
doing so discards changes made since the backup.

```sh
systemctl --user stop music-bot
cd ~/DiscordBots
bot_backup=/path/to/update-backup
bot_previous=$(cat "$bot_backup/revision")
git switch --detach "$bot_previous"
cd music-bot
.venv/bin/python -m pip install -r "$bot_backup/requirements.txt"
systemctl --user start music-bot
```

To return to the updated release later, stop the service, switch back to `main`,
install its requirements, run the checks and start the service again.
