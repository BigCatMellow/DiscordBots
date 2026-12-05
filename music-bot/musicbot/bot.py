"""Single-guild, self-hosted music bot. Run with python -m musicbot.bot."""
import asyncio
import logging
import os
from pathlib import Path
import shutil
import time

import discord
from discord import app_commands
from .catalog import Track, load_catalog, local_path, search
from .queue import Playlist
from . import youtube
from .prefetch import Prefetcher

log = logging.getLogger("musicbot")
NO_MENTIONS = discord.AllowedMentions.none()

def label(track: Track) -> str:
    return discord.utils.escape_markdown(track.title[:85])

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

    def reset(self):
        self.generation += 1
        self.skipping = False
        self.queue.clear()
        self.idle_since = time.monotonic()
        self.refresh_cache()

    def refresh_cache(self):
        if self.cache:
            self.cache.sync([self.queue.current, *self.queue.pending])

    def start_next(self, vc: discord.VoiceClient, completed=False):
        """Called only under lock. Generation rejects old playback callbacks."""
        while True:
            track = self.queue.advance(completed)
            completed = False
            self.refresh_cache()
            if track is None:
                self.idle_since = time.monotonic()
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

                vc.play(audio, after=finished, bitrate=128)
                log.info("Started track%s", " (prefetched)" if cached else " (streaming)" if track.youtube else "")
                return
            except Exception:
                if helper is not None:
                    stop_helper(helper)
                if audio is not None:
                    audio.cleanup()
                log.exception("Unable to start track; advancing")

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
    def __init__(self, guild_id, root, streams, idle_seconds, cache_dir=Path("./cache")):
        intents = discord.Intents.none()
        intents.guilds = True
        intents.voice_states = True
        super().__init__(intents=intents, allowed_mentions=NO_MENTIONS)
        self.target = discord.Object(id=guild_id)
        self.root = root
        self.streams = streams
        self.idle_seconds = idle_seconds
        self.player = Player(root, Prefetcher(cache_dir))
        self.catalog = []
        self.tree = app_commands.CommandTree(self)
        self.watchdog = None

    async def setup_hook(self):
        self.catalog = await asyncio.to_thread(load_catalog, self.root, self.streams)
        await asyncio.to_thread(self.player.cache.start)
        self.tree.add_command(MusicCommands(self), guild=self.target)
        synced = await self.tree.sync(guild=self.target)
        log.info("Synced %s guild command groups; %s tracks", len(synced), len(self.catalog))
        self.watchdog = asyncio.create_task(self.idle_watchdog())

    async def idle_watchdog(self):
        await self.wait_until_ready()
        while not self.is_closed():
            await asyncio.sleep(10)
            async with self.player.lock:
                guild = self.get_guild(self.target.id)
                vc = guild.voice_client if guild else None
                if not isinstance(vc, discord.VoiceClient):
                    continue
                if self.player.queue.current is None and time.monotonic() - self.player.idle_since >= self.idle_seconds:
                    self.player.reset()
                    try:
                        await asyncio.wait_for(vc.disconnect(force=True), timeout=20)
                    except Exception:
                        log.exception("Idle disconnect failed")

    async def on_voice_state_update(self, member, before, after):
        if self.user and member.id == self.user.id and member.guild.id == self.target.id and after.channel is None:
            async with self.player.lock:
                vc = member.guild.voice_client
                if not vc or not vc.is_connected():
                    self.player.reset()

    async def close(self):
        if self.watchdog:
            self.watchdog.cancel()
        async with self.player.lock:
            self.player.reset()
            for vc in list(self.voice_clients):
                try:
                    await asyncio.wait_for(vc.disconnect(force=True), timeout=20)
                except Exception:
                    log.exception("Voice disconnect during shutdown failed")
        await super().close()

class MusicCommands(app_commands.Group):
    def __init__(self, bot: MusicBot):
        super().__init__(name="music", description="Play and control music")
        self.bot = bot

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.guild_id != self.bot.target.id:
            await interaction.response.send_message("This server is not configured.", ephemeral=True)
            return False
        return True

    async def on_error(self, interaction: discord.Interaction, error: app_commands.AppCommandError):
        log.error("Command failed", exc_info=(type(error), error, error.__traceback__))
        await self.reply(interaction, "Command failed. Check the server logs.")

    async def reply(self, interaction, text):
        if interaction.response.is_done():
            await interaction.followup.send(text, ephemeral=True, allowed_mentions=NO_MENTIONS)
        else:
            await interaction.response.send_message(text, ephemeral=True, allowed_mentions=NO_MENTIONS)

    def voice(self, interaction):
        member = interaction.user
        state = getattr(member, "voice", None)
        channel = state.channel if state else None
        if not isinstance(channel, discord.VoiceChannel):
            raise ValueError("Join a regular voice channel first.")
        vc = interaction.guild.voice_client
        if vc and vc.channel != channel:
            raise ValueError("Join the bot's voice channel first.")
        return channel, vc

    @app_commands.command(name="search", description="Find tracks or configured radio stations")
    async def find(self, interaction: discord.Interaction, query: str):
        if query.strip().lower().startswith(("http://", "https://")):
            return await self.reply(interaction, "Search is for your music library. For links use /music play or /music youtube.")
        matches = search(self.bot.catalog, query)
        await self.reply(interaction, "\n".join(label(t) for t in matches[:10]) or "No matching tracks.")

    @app_commands.command(description="Play a library track, station, or YouTube link")
    async def play(self, interaction: discord.Interaction, query: str):
        await interaction.response.defer(ephemeral=True, thinking=True)
        if query.strip().lower().startswith(("http://", "https://")):
            return await self.play_youtube(interaction, query)
        matches = search(self.bot.catalog, query)
        if not matches:
            return await self.reply(interaction, "No matches. Try /music search.")
        if len(matches) > 1:
            return await self.reply(interaction, "Multiple matches. Enter a more specific title:\n" + "\n".join(label(t) for t in matches[:10]))
        await self.enqueue(interaction, matches[0])

    @app_commands.command(description="Play or queue a YouTube video by search or link")
    async def youtube(self, interaction: discord.Interaction, query: app_commands.Range[str, 1, 200]):
        await interaction.response.defer(ephemeral=True, thinking=True)
        await self.play_youtube(interaction, query)

    async def play_youtube(self, interaction, query):
        try:
            self.voice(interaction)
            track = await asyncio.wait_for(asyncio.to_thread(youtube.resolve, query), timeout=30)
        except ValueError as exc:
            return await self.reply(interaction, str(exc))
        except Exception:
            log.exception("YouTube lookup failed")
            return await self.reply(interaction, "YouTube lookup failed. Try again later.")
        await self.enqueue(interaction, track)

    async def enqueue(self, interaction, track):
        p = self.bot.player
        async with p.lock:
            try:
                channel, vc = self.voice(interaction)
                if len(p.queue.pending) >= p.queue.capacity:
                    raise ValueError("Queue is full.")
            except ValueError as exc:
                return await self.reply(interaction, str(exc))
            if vc is None or not vc.is_connected():
                p.reset()
                if vc is not None:
                    await vc.disconnect(force=True)
                vc = await channel.connect(timeout=20, self_deaf=True)
            p.queue.enqueue(track)
            p.refresh_cache()
            if p.queue.current is None:
                p.start_next(vc)
                if p.queue.current is None:
                    return await self.reply(interaction, "Could not start playback; check server logs.")
                return await self.reply(interaction, "Now playing: " + label(p.queue.current))
            await self.reply(interaction, "Queued: " + label(track))

    @app_commands.command(description="Show the current track and upcoming queue")
    async def queue(self, interaction: discord.Interaction):
        p = self.bot.player
        async with p.lock:
            now = label(p.queue.current) if p.queue.current else "Nothing"
            upcoming = "\n".join(f"{i}. {label(t)}" for i, t in enumerate(list(p.queue.pending)[:9], 1))
            await self.reply(interaction, f"Now: {now}\nRepeat: {p.queue.repeat}\nUpcoming ({len(p.queue.pending)}):\n{upcoming or 'Empty'}")

    async def control(self, interaction, action, value=None):
        await interaction.response.defer(ephemeral=True, thinking=True)
        p = self.bot.player
        async with p.lock:
            try:
                _, vc = self.voice(interaction)
            except ValueError as exc:
                return await self.reply(interaction, str(exc))
            if not isinstance(vc, discord.VoiceClient) or not vc.is_connected():
                return await self.reply(interaction, "Bot is not connected.")
            if action == "pause" and vc.is_playing():
                vc.pause()
            elif action == "resume" and vc.is_paused():
                vc.resume()
            elif action == "skip" and (vc.is_playing() or vc.is_paused()):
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
            elif action == "repeat":
                p.queue.repeat = value
            elif action == "volume":
                p.volume = value / 100
                if isinstance(vc.source, discord.PCMVolumeTransformer):
                    vc.source.volume = p.volume
            else:
                return await self.reply(interaction, "Nothing to do.")
            await self.reply(interaction, f"{action.capitalize()}" + (f": {value}" if value is not None else " complete."))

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

    @app_commands.command(description="Rescan the music library (server manager only)")
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.checks.has_permissions(manage_guild=True)
    async def rescan(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        self.bot.catalog = await asyncio.to_thread(load_catalog, self.bot.root, self.bot.streams)
        await self.reply(interaction, f"Loaded {len(self.bot.catalog)} tracks and stations.")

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
    root = Path(os.environ.get("MUSIC_DIR", "./music")).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    streams = Path(os.environ.get("STREAMS_FILE", "./streams.json")).expanduser().resolve()
    cache_dir = Path(os.environ.get("CACHE_DIR", "./cache")).expanduser().resolve()
    MusicBot(guild_id, root, streams, idle, cache_dir).run(token, log_handler=None)

if __name__ == "__main__":
    main()
