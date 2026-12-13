"""Bounded, local PCM soundboard. Audio only goes to the active voice connection."""
import asyncio
import array
import audioop
import math
import threading
import time
import wave
from pathlib import Path
import discord
from discord import app_commands

FRAME=3840
RATE=48000

def fanfare():
    pcm=array.array("h")
    for hz,seconds in ((392,.18),(523.25,.18),(659.25,.18),(783.99,.55)):
        n=int(RATE*seconds)
        for i in range(n):
            x=2*math.pi*hz*i/RATE
            envelope=min(1,i/480,(n-i)/960)
            v=int(5000*envelope*(math.sin(x)+.35*math.sin(2*x)+.18*math.sin(3*x)))
            pcm.extend((v,v))
    return pcm.tobytes()

class Library:
    def __init__(self,root):
        self.root=Path(root)
    def names(self):
        return sorted({"fanfare"} | {p.stem for p in self.root.glob("*.wav") if p.is_file() and not p.is_symlink() and len(p.stem)<=64})
    def load(self,name):
        if name=="fanfare":
            return fanfare()
        if name not in self.names():
            raise ValueError("Unknown sound. Use /sound list.")
        p=self.root/(name+".wav")
        if p.is_symlink() or not p.resolve().is_relative_to(self.root.resolve()):
            raise ValueError("Invalid sound path.")
        try:
            with wave.open(str(p),"rb") as w:
                if (w.getnchannels(),w.getsampwidth(),w.getframerate(),w.getcomptype())!=(2,2,RATE,"NONE"):
                    raise ValueError("Use 48 kHz stereo 16-bit PCM WAV.")
                if not 0<w.getnframes()<=RATE*8:
                    raise ValueError("Clips must be at most eight seconds.")
                data=w.readframes(w.getnframes())
                if len(data)!=w.getnframes()*4:
                    raise ValueError("Incomplete WAV.")
                return data
        except (OSError,wave.Error,EOFError) as e:
            raise ValueError("Invalid WAV.") from e

class Clip(discord.AudioSource):
    def __init__(self,data):
        self.data=audioop.mul(data,2,.5)
        self.offset=0
    def read(self):
        frame=self.data[self.offset:self.offset+FRAME]
        self.offset+=FRAME
        return frame.ljust(FRAME,b"\0") if frame else b""

class Mixer(discord.AudioSource):
    def __init__(self,music):
        self.music=music
        self.lock=threading.Lock()
        self.effect=None
        self.closed=False
    def add(self,data):
        with self.lock:
            if self.closed or self.effect is not None:
                return False
            self.effect=Clip(data)
            return True
    def read(self):
        music=self.music.read()
        if not music:
            with self.lock:
                self.closed=True
                self.effect=None
            return b""
        with self.lock:
            if self.effect is None:
                return music
            effect=self.effect.read()
            if not effect:
                self.effect=None
                return music
            return audioop.add(audioop.mul(music,2,.45),effect,2)
    def cleanup(self):
        with self.lock:
            self.closed=True
            self.effect=None
        self.music.cleanup()

class SoundCommands(app_commands.Group):
    def __init__(self,bot):
        super().__init__(name="sound",description="Local soundboard and personal entrances")
        self.bot=bot
        self.last=float("-inf")
        self.member_last={}
    async def interaction_check(self,i):
        return i.guild_id==self.bot.target.id
    async def on_error(self,interaction,error):
        await self.bot.music_commands.on_error(interaction,error)
    async def reply(self,i,text):
        if i.response.is_done():
            await i.followup.send(text,ephemeral=True,allowed_mentions=discord.AllowedMentions.none())
        else:
            await i.response.send_message(text,ephemeral=True,allowed_mentions=discord.AllowedMentions.none())
    def play_locked(self,vc,data):
        now=time.monotonic()
        if now-self.last<3:
            raise ValueError("Sound cooldown; try again shortly.")
        if vc.is_paused():
            raise ValueError("Resume music before playing a sound.")
        if vc.is_playing():
            if not isinstance(vc.source,Mixer) or not vc.source.add(data):
                raise ValueError("Another sound is playing.")
        else:
            if self.bot.player.queue.current is not None:
                raise ValueError("Music is changing tracks.")
            vc.play(Clip(data))
            self.bot.player.idle_since=now
        self.last=now
    async def trigger(self,member,guild,name):
        self.bot.music_commands.voice_of(member,guild)
        data=await asyncio.to_thread(self.bot.sounds.load,name)
        async with self.bot.player.lock:
            channel,vc=self.bot.music_commands.voice_of(member,guild)
            now=time.monotonic()
            key=(member.id,"manual")
            if now-self.member_last.get(key,float("-inf"))<10:
                raise ValueError("Your sound cooldown is ten seconds.")
            if vc is None:
                vc=await channel.connect(timeout=20,self_deaf=True)
            if not vc.is_connected():
                raise ValueError("Voice reconnect in progress.")
            current_channel,_=self.bot.music_commands.voice_of(member,guild)
            if current_channel!=channel or vc.channel!=channel:
                raise ValueError("Voice channel changed; try again.")
            self.play_locked(vc,data)
            self.member_last[key]=now
    async def event(self,member,vc,kind,channel):
        # Called while holding the player lock. Never joins a channel automatically.
        key=(member.id,kind)
        now=time.monotonic()
        if now-self.member_last.get(key,float("-inf"))<120:
            return
        try:
            name=await asyncio.to_thread(self.bot.social.sound,member.guild.id,member.id,kind)
            if not name:
                return
            data=await asyncio.to_thread(self.bot.sounds.load,name)
            # Recheck after disk access: the bot or member may have moved.
            current=member.guild.voice_client
            state=getattr(member,"voice",None)
            member_channel=state.channel if state else None
            valid=member_channel==channel if kind=="join" else member_channel!=channel
            if current is vc and vc.channel==channel and valid and vc.is_connected() and self.bot.people(channel):
                self.play_locked(vc,data)
                self.member_last[key]=now
        except (ValueError,OSError,discord.ClientException):
            return
    @app_commands.command(name="list",description="List local sound effects")
    async def list_(self,interaction:discord.Interaction):
        await self.reply(interaction,", ".join(self.bot.sounds.names())[:1800])
    @app_commands.command(description="Play a sound in your voice channel")
    async def play(self,interaction:discord.Interaction,name:app_commands.Range[str,1,64]):
        await interaction.response.defer(ephemeral=True,thinking=True)
        try:
            await self.trigger(interaction.user,interaction.guild,name)
            await self.reply(interaction,"Sound played.")
        except ValueError as e:
            await self.reply(interaction,str(e))
    @app_commands.command(description="Set your own entrance or exit sound; off disables it")
    @app_commands.choices(event=[app_commands.Choice(name="Entrance",value="join"),app_commands.Choice(name="Exit",value="exit")])
    async def personal(self,interaction:discord.Interaction,event:str,name:app_commands.Range[str,1,64]):
        if name!="off" and name not in self.bot.sounds.names():
            return await self.reply(interaction,"Unknown sound. Use /sound list.")
        await interaction.response.defer(ephemeral=True,thinking=True)
        await asyncio.to_thread(self.bot.social.sound,interaction.guild_id,interaction.user.id,event,name)
        await self.reply(interaction,f"{event}: {name}")
