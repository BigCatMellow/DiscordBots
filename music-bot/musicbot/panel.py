"""Optional, loopback-only panel with Discord-issued expiring credentials."""
import os
import secrets
import time
from collections import deque
from pathlib import Path
from aiohttp import web
import discord
from discord import app_commands
from .catalog import search

def revision(queue):
    return str(queue.revision)

def track(t):
    return {"title":t.title,"duration":t.duration,"requester":t.requester_name} if t else None

class Panel:
    def __init__(self,bot):
        self.bot=bot
        self.enabled=os.getenv("CLUBHOUSE_PANEL","0")=="1"
        self.port=int(os.getenv("CLUBHOUSE_PORT","8765")) if self.enabled else 8765
        if not 1024<=self.port<=65535:
            raise ValueError("CLUBHOUSE_PORT must be between 1024 and 65535.")
        self.url=f"http://127.0.0.1:{self.port}"
        self.tokens={}
        self.runner=None
        self.busy=set()
        self.rates={}
    def issue(self,uid):
        now=time.monotonic()
        self.tokens={k:v for k,v in self.tokens.items() if v[1]>now and v[0]!=uid}
        if len(self.tokens)>=100:
            raise ValueError("Too many sessions.")
        key=secrets.token_urlsafe(32)
        self.tokens[key]=(uid,now+3600)
        return key
    def command(self):
        @app_commands.command(name="panel",description="Open the private local music dashboard")
        async def panel(interaction:discord.Interaction):
            if interaction.guild_id!=self.bot.target.id:
                return
            try:
                self.bot.music_commands.voice_of(interaction.user,interaction.guild)
                key=self.issue(interaction.user.id)
            except ValueError as e:
                return await interaction.response.send_message(str(e),ephemeral=True)
            await interaction.response.send_message(f"Open {self.url} on the host or an authorized SSH tunnel. Paste this private one-hour session code: `{key}`",ephemeral=True,allowed_mentions=discord.AllowedMentions.none())
        return panel
    @web.middleware
    async def guard(self,req,handler):
        try:
            response=await self.authorize(req,handler)
        except web.HTTPException as error:
            response=error
        response.headers.update({"Cache-Control":"no-store","X-Content-Type-Options":"nosniff","X-Frame-Options":"DENY","Content-Security-Policy":"default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"})
        return response
    async def authorize(self,req,handler):
        if req.remote!="127.0.0.1" or req.host!=f"127.0.0.1:{self.port}":
            raise web.HTTPForbidden()
        if req.headers.get("Origin") not in (None,self.url):
            raise web.HTTPForbidden()
        if req.path.startswith("/api/"):
            auth=req.headers.get("Authorization","")
            session=self.tokens.get(auth[7:]) if auth.startswith("Bearer ") else None
            if not session or session[1]<=time.monotonic():
                raise web.HTTPUnauthorized()
            req["session_key"]=auth[7:]
            now=time.monotonic()
            self.rates={uid:hits for uid,hits in self.rates.items() if hits and hits[-1]>now-60}
            hits=self.rates.setdefault(session[0],deque())
            while hits and hits[0]<=now-60:
                hits.popleft()
            if len(hits)>=120:
                raise web.HTTPTooManyRequests(text="Too many requests. Try again shortly.")
            hits.append(now)
            if req.path=="/api/logout":
                return await handler(req)
            guild=self.bot.get_guild(self.bot.target.id)
            member=guild.get_member(session[0]) if guild else None
            if member is None or member.bot:
                raise web.HTTPForbidden()
            try:
                self.bot.music_commands.voice_of(member,guild)
            except ValueError:
                raise web.HTTPForbidden(text="Join the bot's voice channel.")
            req["member"],req["guild"]=member,guild
        return await handler(req)
    def app(self):
        app=web.Application(middlewares=[self.guard],client_max_size=8192)
        app.router.add_get("/",self.index)
        app.router.add_get("/api/state",self.state)
        app.router.add_get("/api/search",self.search)
        app.router.add_post("/api/action",self.action)
        app.router.add_post("/api/logout",self.logout)
        return app
    async def logout(self,req):
        self.tokens.pop(req["session_key"],None)
        return web.json_response({"message":"Session revoked."})
    async def start(self):
        self.runner=web.AppRunner(self.app(),access_log=None)
        await self.runner.setup()
        try:
            await web.TCPSite(self.runner,"127.0.0.1",self.port).start()
        except Exception:
            await self.close()
            raise
    async def close(self):
        if self.runner:
            await self.runner.cleanup()
            self.runner=None
        self.tokens.clear()
        self.rates.clear()
    async def index(self,req):
        return web.Response(text=Path(__file__).with_name("panel.html").read_text(encoding="utf-8"),content_type="text/html")
    async def state(self,req):
        p=self.bot.player
        async with p.lock:
            try:
                _,vc=self.bot.music_commands.voice_of(req["member"],req["guild"])
            except ValueError:
                raise web.HTTPForbidden()
            return web.json_response({"current":track(p.queue.current),"queue":[track(t) for t in p.queue.pending],"revision":revision(p.queue),"elapsed":p.elapsed() if p.queue.current else 0,"paused":bool(vc and vc.is_paused()),"volume":round(p.volume*100),"repeat":p.queue.repeat,"sounds":self.bot.sounds.names()[:100]})
    async def search(self,req):
        return web.json_response([track(t) for t in search(self.bot.catalog,req.query.get("q","")[:200])[:20]])
    async def action(self,req):
        if req.content_type!="application/json":
            raise web.HTTPUnsupportedMediaType()
        try:
            data=await req.json()
            if not isinstance(data,dict):
                raise ValueError("Expected an object.")
            member,guild=req["member"],req["guild"]
            uid=member.id
            if uid in self.busy or len(self.busy)>=4:
                return web.json_response({"error":"Another request is running."},status=429)
            self.busy.add(uid)
            try:
                message=await self.execute(data,member,guild)
            finally:
                self.busy.discard(uid)
            return web.json_response({"message":message})
        except (ValueError,TypeError,KeyError) as e:
            return web.json_response({"error":str(e)},status=400)
    async def execute(self,data,member,guild):
        action=data.get("action")
        p=self.bot.player
        music=self.bot.music_commands
        if action=="request":
            q=data.get("query")
            if not isinstance(q,str) or not 1<=len(q.strip())<=200:
                raise ValueError("Enter a song or supported link.")
            return await music.request(member,guild,q.strip())
        if action=="sound":
            name=data.get("name")
            if not isinstance(name,str) or not 1<=len(name)<=64:
                raise ValueError("Invalid sound.")
            await self.bot.sound_commands.trigger(member,guild,name)
            return "Sound played."
        if action in ("toggle","pause","resume","skip","stop","shuffle","repeat","volume"):
            return await music.apply_control(member,guild,action,data.get("value"))
        if action in ("move","remove","previous"):
            async with p.lock:
                _,vc=music.voice_of(member,guild)
                if action=="previous":
                    if not vc or not vc.is_connected():
                        raise ValueError("Bot is not connected.")
                    p.previous(vc)
                else:
                    if data.get("revision")!=revision(p.queue):
                        raise ValueError("Queue changed; retry.")
                    pos,target=data.get("position"),data.get("target")
                    if type(pos) is not int or (action=="move" and type(target) is not int):
                        raise ValueError("Invalid queue position.")
                    if action=="remove":
                        p.queue.remove(pos)
                    else:
                        p.queue.move(pos,target)
                p.refresh_cache()
                p.changed()
            return "Queue updated."
        raise ValueError("Unknown action.")
