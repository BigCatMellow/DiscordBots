"""Single-guild, self-hosted music bot. Run with python -m musicbot.bot."""
import asyncio
import datetime
import io
import logging
import os
from pathlib import Path
import shutil
import random
import sqlite3
import time
from collections import deque
import dataclasses

import discord
from discord import app_commands
from .catalog import Track, load_catalog, local_path, search
from .queue import Playlist
from . import youtube
from .prefetch import Prefetcher
from .stats import Stats
from . import lyrics, persona, spotify
from .state import Playlists, backup, dump_track, load_tracks, read_json, write_json
from .clubhouse import Store, SocialCommands
from .sounds import Library, SoundCommands, Mixer, Clip
from .panel import Panel

log = logging.getLogger("musicbot")
NO_MENTIONS = discord.AllowedMentions.none()
INSTRUCTIONS = """# 🎵  Music Requests
*Oh good, more people who want things from me. Fine. Read this, because I'm not repeating myself.*

🙋  **How to request**
1. Join a voice channel
2. Type a song name, or paste a YouTube or Spotify song link here
3. Your message disappears and the song gets queued

▶️  **Playing**
`/music play <song or link>` — library song, YouTube link/playlist, Spotify song
`/music youtube <search>` — search YouTube
`/music autoplay on|off` — related songs when the queue ends

📻  **Radio** — plays a genre and keeps going
`/music radio <genre>` — e.g. `/music radio 90s hip hop`
`radio: <genre>` — type it here, e.g. `radio: lofi`
`/music stop` or `/music autoplay off` — ends the radio

🎛️  **Controls**
`/music pause` · `/music resume` · `/music skip` · `/music previous`
`/music stop` — clears the queue
`/music leave` — disconnects
`/music volume <0-100>`
`/music repeat off|track|queue`

📜  **Queue**
`/music queue` — what's coming up · `/music history` — what just played
`/music remove <#>` · `/music move <#> <to>` · `/music jump <#>`
`/music shuffle`

💾  **Playlists**
`/music playlist save <name>` · `/music playlist load <name>`
`/music playlist list` · `/music playlist delete <name>`

✨  **Extras**
`/music lyrics` — lyrics for the current song
`/music stats` — top requesters and most played (prepare to be judged)

-# Requests take turns between people, so nobody can hog the queue. If everyone leaves voice, I pause, and after 5 minutes I leave too. The queue is kept for when you're back.

🔘  **Buttons** on the *Now playing* message
⏮️ previous · ⏯️ pause/resume · ⏭️ skip · ⏹️ stop · 🔀 shuffle · 📜 queue"""

def label(track: Track) -> str:
    return discord.utils.escape_markdown(track.title[:85])

def is_link(text: str) -> bool:
    text = text.strip().lower()
    return text.startswith(("http://", "https://", "spotify:"))

def fmt_time(seconds: float) -> str:
    seconds = int(seconds)
    h, rest = divmod(seconds, 3600)
    return f"{h}:{rest // 60:02d}:{rest % 60:02d}" if h else f"{rest // 60}:{rest % 60:02d}"

def progress_bar(elapsed: float, duration: int | None, width: int = 14) -> str:
    if not duration:
        return f"⏱️ `{fmt_time(elapsed)}`"
    elapsed = min(elapsed, duration)
    pos = min(width - 1, int(elapsed / duration * width))
    return f"`{fmt_time(elapsed)}` {'━' * pos}●{'─' * (width - pos - 1)} `{fmt_time(duration)}`"

def requested_by(track: Track, radio: str | None) -> str:
    if track.requester_name:
        return f"🙋 Requested by **{discord.utils.escape_markdown(track.requester_name)}**"
    return f"📻 Radio pick" if radio else "🤖 Autoplay pick"

def status_line(player) -> str:
    """Small grey line of active modes, e.g. '📻 lofi radio · 🔁 repeat queue'."""
    q = player.queue
    parts = []
    if player.radio:
        parts.append(f"📻 {discord.utils.escape_markdown(player.radio)} radio")
    elif player.autoplay:
        parts.append("🤖 autoplay")
    if q.repeat != "off":
        parts.append(f"🔁 repeat {q.repeat}")
    parts.append(f"🔊 {round(player.volume * 100)}%")
    return " · ".join(parts)

class PipedAudio(discord.FFmpegPCMAudio):
    """FFmpeg reading from a helper process (yt-dlp); cleanup also stops the helper."""
    def __init__(self, helper, **kwargs):
        self.helper = helper
        super().__init__(helper.stdout, pipe=True, **kwargs)

    def cleanup(self):
        try:
            super().cleanup()
        finally:
            stop_helper(self.helper)

def stop_helper(proc):
    if proc.poll() is None:
        proc.kill()
    try:
        proc.wait(timeout=5)
    except Exception:
        pass
    if proc.stdout:
        proc.stdout.close()

class Player:
    def __init__(self, root: Path, cache: Prefetcher | None = None):
        self.root = root
        self.cache = cache
        self.queue = Playlist()
        self.lock = asyncio.Lock()
        self.volume = 0.60
        self.generation = 0
        self.skipping = False
        self.idle_since = time.monotonic()
        self.autoplay = False
        self.radio: str | None = None  # genre: the queue is topped up from genre searches
        self.refilling = False
        self.last_track: Track | None = None
        self.history: deque[str] = deque(maxlen=30)  # recent YouTube IDs, for autoplay
        self.played: deque[Track] = deque(maxlen=20)  # previously played tracks, oldest first
        self.going_back = False
        self.started_at = time.monotonic()
        self.paused_at: float | None = None
        self.paused_total = 0.0
        self.on_change = None  # called (under lock) after any queue/state change
        self.on_start = None   # called with the started track, or None when idle

    def changed(self):
        if self.on_change:
            self.on_change()

    def elapsed(self) -> float:
        now = self.paused_at or time.monotonic()
        return max(0.0, now - self.started_at - self.paused_total)

    def mark_paused(self):
        if self.paused_at is None:
            self.paused_at = time.monotonic()

    def mark_resumed(self):
        if self.paused_at is not None:
            self.paused_total += time.monotonic() - self.paused_at
            self.paused_at = None

    def park(self):
        """Stop tracking playback but keep the queue: the current track goes back to the front."""
        self.generation += 1
        self.skipping = False
        if self.queue.current is not None:
            self.queue.pending.appendleft(self.queue.current)
            self.queue.current = None
            self.queue.touch()
        self.paused_at = None
        self.idle_since = time.monotonic()
        self.refresh_cache()
        self.changed()

    def previous(self, vc) -> Track:
        """Go back one track; the current one plays again after it."""
        if not self.played:
            raise ValueError("Nothing to go back to yet.")
        prev = self.played.pop()
        if self.queue.current is not None:
            self.queue.pending.appendleft(self.queue.current)
        self.queue.pending.appendleft(prev)
        self.queue.touch()
        self.going_back = True
        if isinstance(getattr(vc, "source", None), Clip):
            self.start_next(vc)
        elif vc.is_playing() or vc.is_paused():
            self.skipping = True
            vc.stop()
        else:
            self.start_next(vc)
        return prev

    def reset(self):
        self.generation += 1
        self.skipping = False
        self.radio = None
        self.queue.clear()
        self.idle_since = time.monotonic()
        self.refresh_cache()
        self.changed()
        if self.on_start:
            self.on_start(None)

    def refresh_cache(self):
        if self.cache:
            self.cache.sync(self.queue.current, self.queue.pending)

    def start_next(self, vc: discord.VoiceClient, completed=False):
        """Called only under lock. Generation rejects old playback callbacks."""
        if isinstance(getattr(vc, 'source', None), Clip):
            vc.stop()
        while True:
            track = self.queue.advance(completed)
            completed = False
            self.refresh_cache()
            self.changed()
            if track is None:
                self.idle_since = time.monotonic()
                if self.radio and self.autoplay:
                    self.maybe_top_up(vc)
                    if not self.refilling and self.on_start:
                        self.on_start(None)
                elif self.autoplay and self.last_track is not None and self.last_track.youtube:
                    asyncio.get_running_loop().create_task(self.autoplay_next(vc, self.generation, self.last_track))
                elif self.on_start:
                    self.on_start(None)
                return
            self.generation += 1
            generation = self.generation
            self.skipping = False
            audio = None
            helper = None
            try:
                cached = self.cache.path_for(track) if self.cache and track.youtube else None
                if cached:
                    source = str(cached)
                    before = "-nostdin -protocol_whitelist file,pipe"
                elif track.youtube:
                    helper = youtube.open_stream(track)
                    audio = discord.PCMVolumeTransformer(
                        PipedAudio(helper, before_options="-protocol_whitelist pipe,fd", options="-vn -sn -dn"),
                        volume=self.volume,
                    )
                    helper = None
                elif track.remote:
                    source = track.source
                    before = "-nostdin -rw_timeout 15000000 -protocol_whitelist http,https,tcp,tls,crypto"
                else:
                    source = str(local_path(self.root, track.source))
                    before = "-nostdin -protocol_whitelist file,pipe"
                if audio is None:
                    audio = discord.PCMVolumeTransformer(
                        discord.FFmpegPCMAudio(source, before_options=before, options="-vn -sn -dn"),
                        volume=self.volume,
                    )
                loop = asyncio.get_running_loop()

                def finished(error, token=generation):
                    try:
                        loop.call_soon_threadsafe(
                            lambda: asyncio.create_task(self.on_finished(vc, token, error))
                        )
                    except RuntimeError:
                        pass

                audio = Mixer(audio)
                vc.play(audio, after=finished, bitrate=128)
                log.info("Started track%s", " (prefetched)" if cached else " (streaming)" if track.youtube else "")
                if self.last_track is not None and not self.going_back:
                    self.played.append(self.last_track)
                self.going_back = False
                self.last_track = track
                self.started_at, self.paused_at, self.paused_total = time.monotonic(), None, 0.0
                if track.youtube:
                    self.history.append(youtube.video_id_of(track))
                if self.on_start:
                    self.on_start(track)
                self.maybe_top_up(vc)
                return
            except Exception:
                if helper is not None:
                    stop_helper(helper)
                if audio is not None:
                    audio.cleanup()
                log.exception("Unable to start track; advancing")
                if track.youtube:
                    self.history.append(youtube.video_id_of(track))  # don't autoplay it again

    RADIO_LOW_WATER = 3
    RADIO_BATCH = 5

    def maybe_top_up(self, vc):
        """Radio: when few songs are left, fetch more of the genre in the background."""
        if self.radio and self.autoplay and not self.refilling and len(self.queue.pending) < self.RADIO_LOW_WATER:
            self.refilling = True
            asyncio.get_running_loop().create_task(self.radio_top_up(vc, self.radio))

    async def radio_top_up(self, vc, radio):
        q = self.queue
        exclude = set(self.history) | {youtube.video_id_of(t) for t in [q.current, *q.pending] if t and t.youtube}
        try:
            tracks = await asyncio.wait_for(asyncio.to_thread(youtube.genre_tracks, radio, exclude, self.RADIO_BATCH), timeout=45)
        except Exception:
            log.exception("Radio top-up failed")
            tracks = []
        async with self.lock:
            self.refilling = False
            if self.radio != radio or not self.autoplay or not vc.is_connected():
                return
            room = q.capacity - len(q.pending)
            for track in tracks[:max(room, 0)]:
                q.enqueue(track)
            self.refresh_cache()
            self.changed()
            if q.current is None:
                if q.pending:
                    self.start_next(vc)
                elif self.on_start:
                    self.on_start(None)

    async def autoplay_next(self, vc, generation, seed: Track):
        """Autoplay (no radio): queue a related YouTube track when the queue runs dry."""
        try:
            track = await asyncio.wait_for(asyncio.to_thread(youtube.related, seed, set(self.history)), timeout=30)
        except Exception:
            log.exception("Autoplay lookup failed")
            track = None
        async with self.lock:
            idle = generation == self.generation and self.queue.current is None and not self.queue.pending
            if not idle or not self.autoplay or self.radio or not vc.is_connected():
                return
            if track is None:
                if self.on_start:
                    self.on_start(None)
                return
            self.queue.enqueue(track)
            self.start_next(vc)

    async def on_finished(self, vc, generation, error):
        async with self.lock:
            if generation != self.generation:
                return
            if error:
                log.warning("Playback failed: %s", type(error).__name__)
            if not vc.is_connected():
                self.reset()
                return
            self.start_next(vc, completed=not self.skipping and error is None)


class MusicBot(discord.Client):
    def __init__(self, guild_id, root, streams, idle_seconds, cache_dir=Path("./cache"),
                 state_file=Path("./state.json"), playlists_file=Path("./playlists.json"), message_content=True,
                 stats_file=None):
        intents = discord.Intents.none()
        intents.guilds = True
        intents.voice_states = True
        # Request channel: plain messages become song requests (privileged intent, enable in the portal).
        intents.guild_messages = message_content
        intents.message_content = message_content
        self.reads_messages = message_content
        super().__init__(intents=intents, allowed_mentions=NO_MENTIONS,
                         activity=discord.Activity(type=discord.ActivityType.listening, name=persona.STATUS))
        self.target = discord.Object(id=guild_id)
        self.root = root
        self.streams = streams
        self.idle_seconds = idle_seconds
        self.state_file = state_file
        self.playlists = Playlists(playlists_file)
        self.player = Player(root, Prefetcher(cache_dir))
        self.player.on_change = self.save_state
        self.player.on_start = self.track_started
        self.stats = Stats(stats_file or state_file.with_name("stats.json"))
        self.catalog = []
        self.tree = app_commands.CommandTree(self)
        self.music_commands = MusicCommands(self)
        self.social = Store(state_file.with_name('clubhouse.sqlite3'))
        self.sounds = Library(state_file.with_name('sounds'))
        self.sound_commands = SoundCommands(self)
        self.panel = Panel(self)
        self.watchdog = None
        self.janitor = None
        self.progress = None
        self.now_quip = None
        self.empty_since: float | None = None   # bot's channel has no people in it since
        self.paused_for_empty = False
        self.last_reaction = float("-inf")
        self.reacted_to: dict[int, float] = {}
        self.closing = False
        self.resumed = False
        self.voice_channel_id = None
        self.text_channel_id = None
        self.request_channel_id = None
        self.now_message = None
        self.announce_lock = asyncio.Lock()

    def stream_urls(self):
        return {t.source for t in self.catalog if t.remote and not t.youtube}

    async def setup_hook(self):
        self.catalog = await asyncio.to_thread(load_catalog, self.root, self.streams)
        await asyncio.to_thread(self.player.cache.start)
        try:
            await asyncio.to_thread(backup, [self.playlists.path, self.stats.path], self.state_file.with_name("backups"))
            await asyncio.to_thread(self.social.backup, self.state_file.with_name("backups"))
        except (OSError, sqlite3.Error):
            log.exception("Backup failed")
        self.restore_state()
        self.tree.add_command(self.music_commands, guild=self.target)
        self.tree.add_command(SocialCommands(self), guild=self.target)
        self.tree.add_command(self.sound_commands, guild=self.target)
        if self.panel.enabled:
            await self.panel.start()
            self.tree.add_command(self.panel.command(), guild=self.target)
        self.add_view(Controls(self.music_commands))
        synced = await self.tree.sync(guild=self.target)
        log.info("Synced %s guild command groups; %s tracks; %s restored in queue",
                 len(synced), len(self.catalog), len(self.player.queue.pending))
        self.watchdog = asyncio.create_task(self.idle_watchdog())
        self.janitor = asyncio.create_task(self.tidy_loop())
        self.progress = asyncio.create_task(self.progress_loop())

    # --- persistent queue -------------------------------------------------
    def save_state(self):
        if self.closing:
            return
        q = self.player.queue
        data = {
            "queue": [dump_track(t) for t in ([q.current] if q.current else []) + list(q.pending)],
            "repeat": q.repeat,
            "volume": self.player.volume,
            "autoplay": self.player.autoplay,
            "radio": self.player.radio,
            "voice_channel_id": self.voice_channel_id,
            "text_channel_id": self.text_channel_id,
            "request_channel_id": self.request_channel_id,
        }
        try:
            write_json(self.state_file, data)
        except OSError:
            log.exception("Could not save queue state")

    def restore_state(self):
        data = read_json(self.state_file, {})
        if not isinstance(data, dict):
            return
        for track in load_tracks(data.get("queue"), self.root, self.stream_urls())[: self.player.queue.capacity]:
            self.player.queue.enqueue(track)
        if data.get("repeat") in ("off", "track", "queue"):
            self.player.queue.repeat = data["repeat"]
        volume = data.get("volume")
        if isinstance(volume, (int, float)) and 0 <= volume <= 1:
            self.player.volume = float(volume)
        self.player.autoplay = data.get("autoplay") is True
        if isinstance(data.get("radio"), str) and data["radio"].strip():
            self.player.radio = data["radio"].strip()[:60]
        for key in ("voice_channel_id", "text_channel_id", "request_channel_id"):
            if isinstance(data.get(key), int):
                setattr(self, key, data[key])

    async def refresh_instructions(self):
        """Keep the pinned instructions in the request channel up to date with this version."""
        channel = self.get_channel(self.request_channel_id) if self.request_channel_id else None
        if not isinstance(channel, discord.TextChannel):
            return
        try:
            async for pin in channel.pins():
                if pin.author.id == self.user.id:
                    if pin.content != INSTRUCTIONS:
                        await pin.edit(content=INSTRUCTIONS)
                        log.info("Updated pinned instructions")
                    return
        except discord.HTTPException:
            log.warning("Could not update pinned instructions")

    async def on_ready(self):
        """After a restart, rejoin the saved voice channel and resume if people are there."""
        if self.resumed:
            return
        self.resumed = True
        await self.refresh_instructions()
        channel = self.get_channel(self.voice_channel_id) if self.voice_channel_id else None
        if not isinstance(channel, discord.VoiceChannel) or channel.guild.id != self.target.id:
            return
        if not self.player.queue.pending or not any(not m.bot for m in channel.members):
            return
        async with self.player.lock:
            try:
                vc = await channel.connect(timeout=20, self_deaf=True)
            except Exception:
                log.exception("Could not rejoin voice after restart")
                return
            self.player.start_next(vc)
            log.info("Resumed saved queue after restart")

    # --- now-playing message with buttons ----------------------------------
    def track_started(self, track):
        if track is not None:
            self.stats.record(track)
        self.announce(track)

    def announce(self, track):
        asyncio.get_running_loop().create_task(self._announce(track))

    async def _announce(self, track):
        """One now-playing message: edited in place while it's the newest message in the
        channel, otherwise replaced. Always sent silently (no push notifications)."""
        async with self.announce_lock:
            target = self.request_channel_id or self.text_channel_id
            channel = self.get_channel(target) if target else None
            old = self.now_message
            if track is None or not isinstance(channel, discord.abc.Messageable):
                self.now_message = None
                if old is not None:
                    try:
                        await old.delete()
                    except discord.HTTPException:
                        pass
                return
            self.now_quip = persona.line("nowplaying", track.requester_id) if random.random() < 0.5 else None
            text = self.render_now_playing(track)
            if old is not None and old.channel.id == channel.id and getattr(channel, "last_message_id", None) == old.id:
                try:
                    self.now_message = await old.edit(content=text, view=Controls(self.music_commands))
                    return
                except discord.HTTPException:
                    pass
            self.now_message = None
            if old is not None:
                try:
                    await old.delete()
                except discord.HTTPException:
                    pass
            try:
                self.now_message = await channel.send(text, view=Controls(self.music_commands),
                                                      allowed_mentions=NO_MENTIONS, silent=True)
            except discord.HTTPException:
                log.warning("Could not post now-playing message")

    def render_now_playing(self, track: Track) -> str:
        p, q = self.player, self.player.queue
        lines = ["🎶 **Now playing**" + ("  ⏸️ *paused*" if p.paused_at else ""), f"### {label(track)}",
                 progress_bar(p.elapsed(), track.duration),
                 f"-# {requested_by(track, p.radio)}"]
        if q.pending:
            lines.append(f"-# ⏭️ Up next: {label(q.pending[0])}" + (f"  (+{len(q.pending) - 1} more)" if len(q.pending) > 1 else ""))
        lines.append(f"-# {status_line(p)}")
        if self.now_quip:
            lines.append(f"-# *{self.now_quip}*")
        return "\n".join(lines)

    async def progress_loop(self):
        """Refresh the now-playing message (progress bar) every PROGRESS_EVERY seconds."""
        await self.wait_until_ready()
        last = None
        while not self.is_closed():
            await asyncio.sleep(self.PROGRESS_EVERY)
            async with self.announce_lock:
                track, message = self.player.queue.current, self.now_message
                if track is None or message is None:
                    continue
                text = self.render_now_playing(track)
                if text == last:
                    continue
                try:
                    await message.edit(content=text)
                    last = text
                except discord.NotFound:
                    self.now_message = None
                except discord.HTTPException:
                    pass

    PROGRESS_EVERY = 15

    async def on_message(self, message: discord.Message):
        if (not self.request_channel_id or message.channel.id != self.request_channel_id
                or message.author.bot or message.guild is None or message.guild.id != self.target.id):
            return
        query = message.content.strip()
        try:
            await message.delete()
        except discord.HTTPException:
            pass
        if not query:
            return
        try:
            text = await self.music_commands.request(message.author, message.guild, query[:200])
        except ValueError as exc:
            text = str(exc)
        except Exception:
            log.exception("Request failed")
            text = "Request failed. Check the server logs."
        text = persona.flavour(persona.kind_of(text), message.author.id, text)
        try:
            await message.channel.send(f"-# Request from **{discord.utils.escape_markdown(message.author.display_name)}**\n{text}",
                                       delete_after=15, allowed_mentions=NO_MENTIONS, silent=True)
        except discord.HTTPException:
            pass

    TIDY_AGE = datetime.timedelta(minutes=30)
    TIDY_EVERY = 300

    async def tidy_loop(self):
        await self.wait_until_ready()
        while not self.is_closed():
            try:
                await self.tidy_request_channel()
            except Exception:
                log.exception("Tidying the request channel failed")
            await asyncio.sleep(self.TIDY_EVERY)

    async def tidy_request_channel(self) -> int:
        """Delete request-channel messages older than TIDY_AGE, keeping pins, the
        current now-playing message and the newest message in the channel."""
        channel = self.get_channel(self.request_channel_id) if self.request_channel_id else None
        if not isinstance(channel, discord.TextChannel):
            return 0
        newest = channel.last_message_id
        keep = {newest, self.now_message.id if self.now_message else None}
        cutoff = discord.utils.utcnow() - self.TIDY_AGE
        deleted = await channel.purge(
            limit=200, before=cutoff, oldest_first=False, reason="Music bot: tidy request channel",
            check=lambda m: not m.pinned and m.id not in keep)
        if deleted:
            log.info("Tidied %s old messages from the request channel", len(deleted))
        return len(deleted)

    async def idle_watchdog(self):
        await self.wait_until_ready()
        while not self.is_closed():
            await asyncio.sleep(10)
            async with self.player.lock:
                guild = self.get_guild(self.target.id)
                vc = guild.voice_client if guild else None
                if not isinstance(vc, discord.VoiceClient):
                    continue
                if self.empty_since and time.monotonic() - self.empty_since >= self.EMPTY_LEAVE:
                    log.info("Voice channel empty; leaving and keeping the queue")
                    self.empty_since, self.paused_for_empty = None, False
                    self.player.park()
                    self.announce(None)
                    try:
                        await asyncio.wait_for(vc.disconnect(force=True), timeout=20)
                    except Exception:
                        log.exception("Empty-channel disconnect failed")
                    continue
                if self.player.queue.current is None and time.monotonic() - self.player.idle_since >= self.idle_seconds:
                    self.player.reset()
                    try:
                        await asyncio.wait_for(vc.disconnect(force=True), timeout=20)
                    except Exception:
                        log.exception("Idle disconnect failed")

    EMPTY_LEAVE = 300  # seconds alone before leaving (queue is kept)

    @staticmethod
    def people(channel) -> list:
        return [m for m in getattr(channel, "members", []) if not m.bot]

    async def on_voice_state_update(self, member, before, after):
        if member.guild.id != self.target.id or self.closing:
            return
        if self.user and member.id == self.user.id:
            if after.channel is not None:
                self.voice_channel_id = after.channel.id
                return
            async with self.player.lock:
                vc = member.guild.voice_client
                if not vc or not vc.is_connected():
                    self.player.park()  # disconnected (kicked, network, idle): keep the queue
                    self.empty_since, self.paused_for_empty = None, False
                    self.announce(None)
            return
        if member.bot or before.channel == after.channel:
            return
        async with self.player.lock:
            vc = member.guild.voice_client
            connected = isinstance(vc, discord.VoiceClient) and vc.is_connected()
            here = vc.channel if connected else None
            joined = after.channel is not None and after.channel == here
            left = before.channel is not None and before.channel == here
            if connected and left and not self.people(here):
                self.empty_since = time.monotonic()
                if vc.is_playing():
                    vc.pause()
                    self.player.mark_paused()
                    self.paused_for_empty = True
                    log.info("Everyone left; paused")
                self.react("empty", None)
                return
            if connected and joined:
                self.empty_since = None
                if self.paused_for_empty and vc.is_paused():
                    vc.resume()
                    self.player.mark_resumed()
                    log.info("Someone came back; resumed")
                self.paused_for_empty = False
                self.react("join", member)
                await self.sound_commands.event(member, vc, "join", after.channel)
                return
            if connected and left:
                if self.player.queue.current is not None:
                    self.react("left_mid", member)
                await self.sound_commands.event(member, vc, "exit", before.channel)
                return
            # Bot parked with a queue: come back when someone joins its old channel.
            if (not connected and after.channel is not None and after.channel.id == self.voice_channel_id
                    and self.player.queue.pending and isinstance(after.channel, discord.VoiceChannel)):
                try:
                    vc = await after.channel.connect(timeout=20, self_deaf=True)
                except Exception:
                    log.exception("Could not rejoin voice")
                    return
                self.player.start_next(vc)
                log.info("Rejoined for a returning listener; resumed queue")
                self.react("join", member)
                await self.sound_commands.event(member, vc, "join", after.channel)

    def react(self, kind, member):
        """Stumpy comments on people coming and going. Rate-limited; messages vanish after a while."""
        now = time.monotonic()
        uid = member.id if member else None
        if now - self.last_reaction < 60 or (uid and now - self.reacted_to.get(uid, float("-inf")) < 600):
            return
        quip = persona.line(kind, uid)
        target = self.request_channel_id or self.text_channel_id
        channel = self.get_channel(target) if target else None
        if not quip or not isinstance(channel, discord.abc.Messageable):
            return
        self.last_reaction = now
        if uid:
            self.reacted_to[uid] = now
        who = f"**{discord.utils.escape_markdown(member.display_name)}** " if member else ""
        icon = {"join": "👋", "left_mid": "🚪", "empty": "🦗"}.get(kind, "👻")
        text = f"{icon} {who}{quip}" if kind != "empty" else f"{icon} *{quip}*"

        async def send():
            try:
                await channel.send(text, delete_after=120, silent=True, allowed_mentions=NO_MENTIONS)
            except discord.HTTPException:
                pass
        asyncio.get_running_loop().create_task(send())

    async def close(self):
        self.closing = True  # keep the saved queue for the next start
        await self.panel.close()
        for task in (self.watchdog, self.janitor, self.progress):
            if task:
                task.cancel()
        async with self.player.lock:
            self.player.on_start = None
            self.player.reset()
            for vc in list(self.voice_clients):
                try:
                    await asyncio.wait_for(vc.disconnect(force=True), timeout=20)
                except Exception:
                    log.exception("Voice disconnect during shutdown failed")
        await super().close()


class Controls(discord.ui.View):
    """Buttons under the now-playing message. Persistent across restarts via fixed custom IDs."""
    def __init__(self, commands: "MusicCommands"):
        super().__init__(timeout=None)
        self.commands = commands

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return await self.commands.interaction_check(interaction)

    @discord.ui.button(emoji="⏮️", style=discord.ButtonStyle.secondary, custom_id="music:previous", row=0)
    async def previous(self, interaction, button):
        await self.commands.go_back(interaction)

    @discord.ui.button(emoji="⏯️", style=discord.ButtonStyle.secondary, custom_id="music:toggle", row=0)
    async def toggle(self, interaction, button):
        await self.commands.control(interaction, "toggle")

    @discord.ui.button(emoji="⏭️", style=discord.ButtonStyle.secondary, custom_id="music:skip", row=0)
    async def skip(self, interaction, button):
        await self.commands.control(interaction, "skip")

    @discord.ui.button(emoji="⏹️", style=discord.ButtonStyle.danger, custom_id="music:stop", row=0)
    async def stop_(self, interaction, button):
        await self.commands.control(interaction, "stop")

    @discord.ui.button(emoji="🔀", style=discord.ButtonStyle.secondary, custom_id="music:shuffle", row=1)
    async def shuffle(self, interaction, button):
        await self.commands.control(interaction, "shuffle")

    @discord.ui.button(emoji="📜", style=discord.ButtonStyle.secondary, custom_id="music:queue", row=1)
    async def queue(self, interaction, button):
        await self.commands.show_queue(interaction)


class MusicCommands(app_commands.Group):
    def __init__(self, bot: MusicBot):
        super().__init__(name="music", description="Play and control music")
        self.bot = bot
        self.add_command(PlaylistCommands(self))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.guild_id != self.bot.target.id:
            await interaction.response.send_message("This server is not configured.", ephemeral=True)
            return False
        return True

    async def on_error(self, interaction: discord.Interaction, error: app_commands.AppCommandError):
        log.error("Command failed", exc_info=(type(error), error, error.__traceback__))
        await self.reply(interaction, "Command failed. Check the server logs.", kind="error")

    async def reply(self, interaction, text, kind=None, **kwargs):
        if kind:
            text = persona.flavour(kind, getattr(interaction.user, "id", None), text)
        if interaction.response.is_done():
            await interaction.followup.send(text, ephemeral=True, allowed_mentions=NO_MENTIONS, **kwargs)
        else:
            await interaction.response.send_message(text, ephemeral=True, allowed_mentions=NO_MENTIONS, **kwargs)

    def voice(self, interaction):
        return self.voice_of(interaction.user, interaction.guild)

    def voice_of(self, member, guild):
        state = getattr(member, "voice", None)
        channel = state.channel if state else None
        if not isinstance(channel, discord.VoiceChannel):
            raise ValueError("Join a regular voice channel first.")
        vc = guild.voice_client
        if vc and vc.channel != channel:
            raise ValueError("Join the bot's voice channel first.")
        return channel, vc

    # --- adding music ------------------------------------------------------
    @app_commands.command(name="search", description="Find tracks or configured radio stations")
    async def find(self, interaction: discord.Interaction, query: str):
        if is_link(query):
            return await self.reply(interaction, "Search is for your music library. For links use /music play or /music youtube.")
        matches = search(self.bot.catalog, query)
        await self.reply(interaction, "\n".join(label(t) for t in matches[:10]) or "No matching tracks.")

    @app_commands.command(description="Play a library song, YouTube link/playlist or Spotify song link")
    async def play(self, interaction: discord.Interaction, query: str):
        await interaction.response.defer(ephemeral=True, thinking=True)
        if is_link(query):
            return await self.play_youtube(interaction, query)
        matches = search(self.bot.catalog, query)
        if not matches:
            return await self.reply(interaction, "No matches. Try /music search.", kind="error")
        if len(matches) > 1:
            return await self.reply(interaction, "Multiple matches. Enter a more specific title:\n" + "\n".join(label(t) for t in matches[:10]), kind="error")
        await self.enqueue(interaction, [matches[0]])

    @app_commands.command(description="Play or queue a YouTube video or playlist by search or link")
    async def youtube(self, interaction: discord.Interaction, query: app_commands.Range[str, 1, 200]):
        await interaction.response.defer(ephemeral=True, thinking=True)
        await self.play_youtube(interaction, query)

    async def lookup_youtube(self, query):
        try:
            if spotify.is_spotify(query):
                search, display = await spotify.song_query(query)
                track = await asyncio.wait_for(asyncio.to_thread(youtube.resolve, search), timeout=60)
                return [dataclasses.replace(track, title=display)]
            return await asyncio.wait_for(asyncio.to_thread(youtube.resolve_many, query), timeout=60)
        except ValueError:
            raise
        except Exception:
            log.exception("YouTube lookup failed")
            raise ValueError("YouTube lookup failed. Try again later.")

    async def play_youtube(self, interaction, query):
        try:
            self.voice(interaction)
            tracks = await self.lookup_youtube(query)
        except ValueError as exc:
            return await self.reply(interaction, str(exc), kind="error")
        await self.enqueue(interaction, tracks)

    async def request(self, member, guild, query) -> str:
        """Request-channel message: links and non-library text go to YouTube; "radio: <genre>" starts a radio."""
        self.voice_of(member, guild)
        if query.lower().startswith("radio:"):
            return await self.start_radio(member, guild, None, query[6:])
        matches = [] if is_link(query) else search(self.bot.catalog, query)
        tracks = [matches[0]] if len(matches) == 1 else await self.lookup_youtube(query)
        return await self.add_tracks(member, guild, None, tracks)

    async def enqueue(self, interaction, tracks):
        try:
            text = await self.add_tracks(interaction.user, interaction.guild, interaction.channel_id, tracks)
        except ValueError as exc:
            text = str(exc)
        await self.reply(interaction, text, kind=persona.kind_of(text))

    async def add_tracks(self, member, guild, text_channel_id, tracks, filler=False) -> str:
        """Queue tracks for member (fair, round-robin). filler=True marks radio picks (no requester)."""
        p = self.bot.player
        async with p.lock:
            channel, vc = self.voice_of(member, guild)
            room = p.queue.capacity - len(p.queue.pending)
            if room <= 0:
                raise ValueError("Queue is full.")
            if vc is None or not vc.is_connected():
                p.park()  # keep any saved queue; the current track goes back to the front
                if vc is not None:
                    await vc.disconnect(force=True)
                vc = await channel.connect(timeout=20, self_deaf=True)
            if text_channel_id:
                self.bot.text_channel_id = text_channel_id
            added = [t if filler else dataclasses.replace(t, requester_id=member.id, requester_name=member.display_name[:64])
                     for t in tracks[:room]]
            position = None
            for track in added:
                pos = p.queue.enqueue_fair(track)
                position = position or pos
            p.refresh_cache()
            p.changed()
            more = f"\n-# ➕ {len(added) - 1} more queued" if len(added) > 1 else ""
            cut = f"\n-# ⚠️ Queue full: {len(tracks) - len(added)} not added" if len(added) < len(tracks) else ""
            if p.queue.current is None:
                p.start_next(vc)
                if p.queue.current is None:
                    return "Could not start playback; check server logs."
                return "▶️ **Now playing:** " + label(p.queue.current) + more + cut
            return f"➕ **Queued** (#{position}): " + label(added[0]) + more + cut

    # --- queue -------------------------------------------------------------
    @app_commands.command(description="Show the current track and upcoming queue")
    async def queue(self, interaction: discord.Interaction):
        await self.show_queue(interaction)

    async def show_queue(self, interaction):
        p = self.bot.player
        async with p.lock:
            now = f"**{label(p.queue.current)}**" if p.queue.current else "*Nothing*"
            upcoming = "\n".join(f"`{i:>2}.` {label(t)}" for i, t in enumerate(list(p.queue.pending)[:15], 1))
            more = f"\n-# …and {len(p.queue.pending) - 15} more" if len(p.queue.pending) > 15 else ""
            await self.reply(interaction, f"🎶 **Now playing**\n{now}\n-# {status_line(p)}\n\n"
                                          f"📜 **Up next** ({len(p.queue.pending)})\n{upcoming or '*Empty*'}{more}")

    async def edit(self, interaction, fn, kind=None):
        """Run fn(player) under the lock for a user in the bot's channel; fn returns the reply."""
        await interaction.response.defer(ephemeral=True, thinking=True)
        p = self.bot.player
        async with p.lock:
            try:
                _, vc = self.voice(interaction)
                text = fn(p, vc)
            except ValueError as exc:
                return await self.reply(interaction, str(exc), kind="error")
            p.refresh_cache()
            p.changed()
            await self.reply(interaction, text, kind=kind)

    @app_commands.command(description="Remove a track from the queue by its position")
    async def remove(self, interaction: discord.Interaction, position: app_commands.Range[int, 1, 100]):
        await self.edit(interaction, lambda p, vc: "🗑️ **Removed:** " + label(p.queue.remove(position)), kind="remove")

    @app_commands.command(description="Move a queued track to another position")
    async def move(self, interaction: discord.Interaction, position: app_commands.Range[int, 1, 100], to: app_commands.Range[int, 1, 100]):
        await self.edit(interaction, lambda p, vc: f"↕️ **Moved to #{to}:** " + label(p.queue.move(position, to)), kind="move")

    @app_commands.command(description="Skip ahead to a position in the queue")
    async def jump(self, interaction: discord.Interaction, position: app_commands.Range[int, 1, 100]):
        def go(p, vc):
            track = p.queue.drop_before(position)
            if isinstance(vc, discord.VoiceClient) and isinstance(vc.source, Clip):
                p.start_next(vc)
            elif isinstance(vc, discord.VoiceClient) and (vc.is_playing() or vc.is_paused()):
                p.skipping = True
                vc.stop()
            elif isinstance(vc, discord.VoiceClient) and vc.is_connected():
                p.start_next(vc)
            return "⏩ **Jumping to:** " + label(track)
        await self.edit(interaction, go, kind="jump")

    @app_commands.command(description="Keep playing related YouTube songs when the queue ends")
    @app_commands.choices(mode=[app_commands.Choice(name=m, value=m) for m in ("on", "off")])
    async def autoplay(self, interaction: discord.Interaction, mode: str):
        def go(p, vc):
            p.autoplay = mode == "on"
            if not p.autoplay:
                p.radio = None
            if p.autoplay and p.queue.current is None and not p.queue.pending and p.last_track and p.last_track.youtube \
                    and isinstance(vc, discord.VoiceClient) and vc.is_connected():
                asyncio.get_running_loop().create_task(p.autoplay_next(vc, p.generation, p.last_track))
            return f"🤖 **Autoplay {mode}**" + ("\n-# Related YouTube songs will play when the queue runs out" if p.autoplay else "\n-# Radio off too" if mode == "off" else "")
        await self.edit(interaction, go, kind="autoplay")

    @app_commands.command(description="Play a genre and keep playing more of it (e.g. lofi, 90s hip hop)")
    async def radio(self, interaction: discord.Interaction, genre: app_commands.Range[str, 1, 60]):
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            text = await self.start_radio(interaction.user, interaction.guild, interaction.channel_id, genre)
        except ValueError as exc:
            return await self.reply(interaction, str(exc), kind="error")
        await self.reply(interaction, text, kind=persona.kind_of(text))

    async def start_radio(self, member, guild, text_channel_id, genre) -> str:
        genre = " ".join(genre.split())[:60]
        self.voice_of(member, guild)
        p = self.bot.player
        try:
            tracks = await asyncio.wait_for(asyncio.to_thread(youtube.genre_tracks, genre, set(p.history), 10), timeout=60)
        except ValueError:
            raise
        except Exception:
            log.exception("Radio lookup failed")
            raise ValueError("YouTube lookup failed. Try again later.")
        result = await self.add_tracks(member, guild, text_channel_id, tracks, filler=True)
        async with p.lock:
            p.radio, p.autoplay = genre, True
            p.changed()
        return f"📻 **{discord.utils.escape_markdown(genre)} radio** is on\n{result}\n-# Keeps going until /music stop"

    @app_commands.command(description="Go back to the previous song")
    async def previous(self, interaction: discord.Interaction):
        await self.go_back(interaction)

    async def go_back(self, interaction):
        def go(p, vc):
            if not isinstance(vc, discord.VoiceClient) or not vc.is_connected():
                raise ValueError("Bot is not connected.")
            return "⏮️ **Back to:** " + label(p.previous(vc))
        await self.edit(interaction, go, kind="previous")

    @app_commands.command(description="Show recently played songs")
    async def history(self, interaction: discord.Interaction):
        p = self.bot.player
        async with p.lock:
            played = list(p.played)[-10:][::-1]
        if not played:
            return await self.reply(interaction, "Nothing played yet.", kind="error")
        rows = "\n".join(f"`{i:>2}.` {label(t)}"
                         + (f"  ·  *{discord.utils.escape_markdown(t.requester_name)}*" if t.requester_name else "")
                         for i, t in enumerate(played, 1))
        await self.reply(interaction, f"🕘 **Recently played**\n{rows}\n-# ⏮️ or /music previous to go back")

    # --- playback controls -------------------------------------------------
    async def control(self, interaction, action, value=None):
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            done = await self.apply_control(interaction.user, interaction.guild, action, value)
        except ValueError as exc:
            return await self.reply(interaction, str(exc), kind="error")
        await self.reply(interaction, done, kind=action)

    async def apply_control(self, member, guild, action, value=None):
        p = self.bot.player
        async with p.lock:
            _, vc = self.voice_of(member, guild)
            if not isinstance(vc, discord.VoiceClient) or not vc.is_connected():
                raise ValueError("Bot is not connected.")
            if action == "toggle":
                action = "pause" if vc.is_playing() else "resume"
            if action == "pause" and vc.is_playing():
                vc.pause()
                p.mark_paused()
            elif action == "resume" and vc.is_paused():
                vc.resume()
                p.mark_resumed()
            elif action == "skip" and (vc.is_playing() or vc.is_paused()):
                if isinstance(vc.source, Clip):
                    p.start_next(vc)
                else:
                    p.skipping = True
                    vc.stop()
            elif action == "stop":
                p.reset()
                vc.stop()
            elif action == "leave":
                p.reset()
                vc.stop()
                await vc.disconnect(force=True)
            elif action == "shuffle":
                p.queue.shuffle()
                p.refresh_cache()
            elif action == "repeat" and value in ("off", "track", "queue"):
                p.queue.repeat = value
            elif action == "volume" and type(value) is int and 0 <= value <= 100:
                p.volume = value / 100
                if isinstance(vc.source, Mixer):
                    vc.source.music.volume = p.volume
                elif isinstance(vc.source, discord.PCMVolumeTransformer):
                    vc.source.volume = p.volume
            else:
                raise ValueError("Nothing to do or invalid control.")
            p.changed()
            done = {"pause": "⏸️ **Paused**", "resume": "▶️ **Resumed**", "skip": "⏭️ **Skipped**",
                    "stop": "⏹️ **Stopped** and cleared the queue", "leave": "👋 **Left** the voice channel",
                    "shuffle": "🔀 **Shuffled** the queue", "repeat": f"🔁 **Repeat:** {value}",
                    "volume": f"🔊 **Volume:** {value}%"}[action]
            return done

    @app_commands.command(description="Pause playback")
    async def pause(self, interaction: discord.Interaction):
        await self.control(interaction, "pause")

    @app_commands.command(description="Resume playback")
    async def resume(self, interaction: discord.Interaction):
        await self.control(interaction, "resume")

    @app_commands.command(description="Skip the current track")
    async def skip(self, interaction: discord.Interaction):
        await self.control(interaction, "skip")

    @app_commands.command(description="Clear playback and the queue")
    async def stop(self, interaction: discord.Interaction):
        await self.control(interaction, "stop")

    @app_commands.command(description="Disconnect and clear the queue")
    async def leave(self, interaction: discord.Interaction):
        await self.control(interaction, "leave")

    @app_commands.command(description="Shuffle pending tracks")
    async def shuffle(self, interaction: discord.Interaction):
        await self.control(interaction, "shuffle")

    @app_commands.command(description="Set volume between zero and 100 percent")
    async def volume(self, interaction: discord.Interaction, percent: app_commands.Range[int, 0, 100]):
        await self.control(interaction, "volume", percent)

    @app_commands.command(description="Choose repeat mode")
    @app_commands.choices(mode=[app_commands.Choice(name=m, value=m) for m in ("off", "track", "queue")])
    async def repeat(self, interaction: discord.Interaction, mode: str):
        await self.control(interaction, "repeat", mode)

    # --- extras ------------------------------------------------------------
    @app_commands.command(description="Show lyrics for the current song, or a song you name")
    async def lyrics(self, interaction: discord.Interaction, song: app_commands.Range[str, 1, 150] | None = None):
        await interaction.response.defer(ephemeral=True, thinking=True)
        title = song
        if title is None:
            async with self.bot.player.lock:
                current = self.bot.player.queue.current
            if current is None:
                return await self.reply(interaction, "Nothing is playing. Name a song: /music lyrics song:<title>")
            title = current.title.replace("/", " ")
        try:
            found = await lyrics.find(title)
        except Exception:
            log.exception("Lyrics lookup failed")
            return await self.reply(interaction, "Lyrics lookup failed. Try again later.")
        if not found:
            return await self.reply(interaction, "No lyrics found. Try /music lyrics song:<artist and title>")
        name, text = found
        header = f"**{discord.utils.escape_markdown(name[:100])}**\n"
        if len(header) + len(text) <= 1900:
            return await self.reply(interaction, header + text, kind="lyrics")
        file = discord.File(io.BytesIO(text.encode()), filename="lyrics.txt")
        await self.reply(interaction, header + "Full lyrics attached.", kind="lyrics", file=file)

    @app_commands.command(description="Who requests the most, and the most played songs")
    async def stats(self, interaction: discord.Interaction):
        st = self.bot.stats
        if not st.total:
            return await self.reply(interaction, "No stats yet. Play something first.", kind="error")
        medals = ["🥇", "🥈", "🥉", "4.", "5."]
        users = "\n".join(f"{medals[i]} **{discord.utils.escape_markdown(name)}** — {plays}"
                          for i, (_, name, plays) in enumerate(st.top_users()))
        songs = "\n".join(f"{medals[i]} {discord.utils.escape_markdown(title[:70])} — {plays}"
                          for i, (title, plays) in enumerate(st.top_songs()))
        text = (f"📊 **Stats** · {st.total} songs played · 📻 {st.radio} radio/autoplay picks\n\n"
                f"🙋 **Top requesters**\n{users or '*Nobody yet*'}\n\n🎵 **Most played**\n{songs}")
        top = st.top_users(1)
        if top:
            uid, name, _ = top[0]
            quip = persona.line("stats", uid)
            if quip:
                text += f"\n\n-# *{quip.format(name=discord.utils.escape_markdown(name))}*"
        await self.reply(interaction, text)

    @app_commands.command(description="Create or choose the song request channel and pin instructions (server manager only)")
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.checks.has_permissions(manage_guild=True)
    async def setup(self, interaction: discord.Interaction, channel: discord.TextChannel | None = None):
        await interaction.response.defer(ephemeral=True, thinking=True)
        guild = interaction.guild
        try:
            if channel is None:
                channel = discord.utils.get(guild.text_channels, name="music-requests") or await guild.create_text_channel(
                    "music-requests", topic="Type a song name or YouTube link to play it. Join a voice channel first.",
                    reason="Music bot request channel")
            existing = None
            try:
                async for pin in channel.pins():
                    if pin.author.id == self.bot.user.id:
                        existing = pin
                        break
            except discord.HTTPException:
                pass
            pinned = True
            if existing is not None:
                await existing.edit(content=INSTRUCTIONS)  # update in place, no duplicate pin
                log.info("Setup: updated pinned instructions")
            else:
                message = await channel.send(INSTRUCTIONS, allowed_mentions=NO_MENTIONS, silent=True)
                try:
                    await message.pin(reason="Music bot instructions")
                except discord.HTTPException:
                    pinned = False
        except discord.Forbidden:
            return await self.reply(interaction, "Missing permissions. Re-invite the bot with Manage Channels, "
                                                 "Manage Messages, Pin Messages and Read Message History.")
        async with self.bot.player.lock:
            self.bot.request_channel_id = channel.id
            self.bot.player.changed()
        notes = []
        if not pinned:
            notes.append("Could not pin the instructions (needs Pin Messages).")
        if not self.bot.reads_messages:
            notes.append("Typed requests are off: enable Message Content Intent in the developer portal, then restart the bot.")
        await self.reply(interaction, f"Request channel: {channel.mention}" + ("\n" + "\n".join(notes) if notes else ""))

    @app_commands.command(description="Rescan the music library (server manager only)")
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.checks.has_permissions(manage_guild=True)
    async def rescan(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        self.bot.catalog = await asyncio.to_thread(load_catalog, self.bot.root, self.bot.streams)
        await self.reply(interaction, f"Loaded {len(self.bot.catalog)} tracks and stations.")

class PlaylistCommands(app_commands.Group):
    """/music playlist save|load|list|delete"""
    def __init__(self, music: "MusicCommands"):
        super().__init__(name="playlist", description="Saved playlists")
        self.music = music
        self.bot = music.bot

    @app_commands.command(description="Save the current song and queue as a named playlist")
    async def save(self, interaction: discord.Interaction, name: app_commands.Range[str, 1, 40]):
        await interaction.response.defer(ephemeral=True, thinking=True)
        p = self.bot.player
        async with p.lock:
            tracks = ([p.queue.current] if p.queue.current else []) + list(p.queue.pending)
        try:
            count = await asyncio.to_thread(self.bot.playlists.save, name, tracks)
        except ValueError as exc:
            return await self.music.reply(interaction, str(exc), kind="error")
        await self.music.reply(interaction, f"💾 **Saved** {count} songs as **{discord.utils.escape_markdown(name.strip())}**", kind="save")

    @app_commands.command(description="Queue a saved playlist")
    async def load(self, interaction: discord.Interaction, name: app_commands.Range[str, 1, 40]):
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            self.music.voice(interaction)
            tracks = await asyncio.to_thread(self.bot.playlists.load, name, self.bot.root, self.bot.stream_urls())
        except ValueError as exc:
            return await self.music.reply(interaction, str(exc), kind="error")
        if not tracks:
            return await self.music.reply(interaction, "That playlist has no playable songs any more.", kind="error")
        await self.music.enqueue(interaction, tracks)

    @load.autocomplete("name")
    async def names(self, interaction: discord.Interaction, current: str):
        names = await asyncio.to_thread(self.bot.playlists.names)
        return [app_commands.Choice(name=n, value=n) for n in names if current.casefold() in n.casefold()][:25]

    @app_commands.command(name="list", description="List saved playlists")
    async def list_(self, interaction: discord.Interaction):
        names = await asyncio.to_thread(self.bot.playlists.names)
        await self.music.reply(interaction, "💾 **Saved playlists**\n" + "\n".join("• " + discord.utils.escape_markdown(n) for n in names)
                               if names else "No saved playlists yet. Use /music playlist save.")

    @app_commands.command(description="Delete a saved playlist")
    async def delete(self, interaction: discord.Interaction, name: app_commands.Range[str, 1, 40]):
        try:
            await asyncio.to_thread(self.bot.playlists.delete, name)
        except ValueError as exc:
            return await self.music.reply(interaction, str(exc), kind="error")
        await self.music.reply(interaction, f"🗑️ **Deleted** playlist **{discord.utils.escape_markdown(name.strip())}**")

    delete.autocomplete("name")(names)


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    token = os.environ.get("DISCORD_TOKEN", "")
    guild_id = int(os.environ.get("DISCORD_GUILD_ID", "0"))
    idle = int(os.environ.get("IDLE_SECONDS", "180"))
    if not token or token == "replace_me" or guild_id <= 0 or idle < 30:
        raise SystemExit("Configure DISCORD_TOKEN, DISCORD_GUILD_ID and IDLE_SECONDS >= 30")
    if not shutil.which("ffmpeg"):
        raise SystemExit("Install FFmpeg first")
    if not discord.opus.is_loaded():
        discord.opus.load_opus("libopus.so.0")
    def path(var, default):
        return Path(os.environ.get(var, default)).expanduser().resolve()
    root = path("MUSIC_DIR", "./music")
    root.mkdir(parents=True, exist_ok=True)
    args = (guild_id, root, path("STREAMS_FILE", "./streams.json"), idle, path("CACHE_DIR", "./cache"),
            path("STATE_FILE", "./state.json"), path("PLAYLISTS_FILE", "./playlists.json"))
    try:
        MusicBot(*args).run(token, log_handler=None)
    except discord.PrivilegedIntentsRequired:
        log.warning("Message Content Intent is not enabled in the developer portal; "
                    "typed requests in the request channel are disabled")
        MusicBot(*args, message_content=False).run(token, log_handler=None)

if __name__ == "__main__":
    main()
