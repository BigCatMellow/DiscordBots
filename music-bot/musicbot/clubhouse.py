"""Explicit clubhouse records. Never harvest messages or voice."""
import asyncio
import os
import re
import secrets
import sqlite3
import time
from pathlib import Path
from contextlib import contextmanager
import discord
from discord import app_commands

def roll(expression, randbelow=secrets.randbelow):
    m=re.fullmatch(r"(\d{1,2})?d(\d{1,5})([+-]\d{1,5})?",expression.strip(),re.I)
    if not m:
        raise ValueError("Use NdM+K, e.g. 2d6+3.")
    n,s,k=int(m[1] or 1),int(m[2]),int(m[3] or 0)
    if not 1<=n<=50 or not 2<=s<=10000 or abs(k)>10000:
        raise ValueError("1–50 dice, 2–10000 sides, modifier ±10000.")
    values=[randbelow(s)+1 for _ in range(n)]
    return values,sum(values)+k

class Store:
    def __init__(self,path):
        self.path=Path(path)
    @contextmanager
    def db(self):
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd=os.open(self.path, os.O_CREAT | os.O_WRONLY, 0o600)
        os.close(fd)
        self.path.chmod(0o600)
        c=sqlite3.connect(self.path,timeout=2)
        try:
            c.executescript("""
            CREATE TABLE IF NOT EXISTS rolls(id INTEGER PRIMARY KEY,g TEXT,u TEXT,expr TEXT,total INTEGER);
            CREATE TABLE IF NOT EXISTS counters(g TEXT,name TEXT,total INTEGER,PRIMARY KEY(g,name));
            CREATE TABLE IF NOT EXISTS records(id INTEGER PRIMARY KEY,g TEXT,u TEXT,kind TEXT,body TEXT,outcome TEXT);
            CREATE TABLE IF NOT EXISTS sounds(g TEXT,u TEXT,event TEXT,name TEXT,PRIMARY KEY(g,u,event));
            """)
            with c:
                yield c
        finally:
            c.close()
    def backup(self,directory):
        """Consistent daily SQLite snapshot, including committed WAL contents."""
        if not self.path.is_file():
            return
        day=Path(directory)/time.strftime("%Y-%m-%d")
        day.mkdir(parents=True,exist_ok=True,mode=0o700)
        target=day/self.path.name
        if target.exists():
            return
        temporary=target.with_name(target.name+".tmp")
        try:
            fd=os.open(temporary,os.O_CREAT | os.O_WRONLY | os.O_TRUNC,0o600)
            os.close(fd)
            with self.db() as source:
                with sqlite3.connect(temporary) as destination:
                    source.backup(destination)
            temporary.chmod(0o600)
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)
    def dice(self,g,u,expr):
        values,total=roll(expr)
        with self.db() as c:
            c.execute("INSERT INTO rolls(g,u,expr,total) VALUES(?,?,?,?)",(str(g),str(u),expr,total))
        return values,total
    def stats(self,g,u):
        with self.db() as c:
            return c.execute("SELECT COUNT(*),MIN(total),MAX(total),AVG(total) FROM rolls WHERE g=? AND u=?",(str(g),str(u))).fetchone(),c.execute("SELECT expr,total FROM rolls WHERE g=? AND u=? ORDER BY id DESC LIMIT 10",(str(g),str(u))).fetchall()
    def count(self,g,name,delta):
        name=name.strip().casefold()
        if not 1<=len(name)<=40 or abs(delta)>100000:
            raise ValueError("Invalid counter name or delta.")
        with self.db() as c:
            c.execute("INSERT INTO counters VALUES(?,?,?) ON CONFLICT(g,name) DO UPDATE SET total=total+excluded.total",(str(g),name,delta))
            return c.execute("SELECT total FROM counters WHERE g=? AND name=?",(str(g),name)).fetchone()[0]
    def counters(self,g):
        with self.db() as c:
            return c.execute("SELECT name,total FROM counters WHERE g=? ORDER BY name LIMIT 20",(str(g),)).fetchall()
    def save(self,g,u,kind,body):
        if kind not in ("quote","note","prediction","link") or not 1<=len(body.strip())<=500:
            raise ValueError("Invalid record.")
        with self.db() as c:
            return c.execute("INSERT INTO records(g,u,kind,body) VALUES(?,?,?,?)",(str(g),str(u),kind,body.strip())).lastrowid
    def recall(self,g,kind,query=""):
        with self.db() as c:
            return c.execute("SELECT id,body,outcome FROM records WHERE g=? AND kind=? AND instr(lower(body),lower(?))>0 ORDER BY id DESC LIMIT 5",(str(g),kind,query)).fetchall()
    def resolve(self,g,u,number,outcome):
        with self.db() as c:
            return c.execute("UPDATE records SET outcome=? WHERE g=? AND u=? AND id=? AND kind='prediction' AND outcome IS NULL",(outcome,str(g),str(u),number)).rowcount==1
    def remove(self,g,u,number):
        with self.db() as c:
            return c.execute("DELETE FROM records WHERE g=? AND u=? AND id=?",(str(g),str(u),number)).rowcount==1
    def sound(self,g,u,event,name=None):
        with self.db() as c:
            key=(str(g),str(u),event)
            if name=="off":
                c.execute("DELETE FROM sounds WHERE g=? AND u=? AND event=?",key)
            elif name is not None:
                c.execute("INSERT INTO sounds VALUES(?,?,?,?) ON CONFLICT(g,u,event) DO UPDATE SET name=excluded.name",(*key,name))
            row=c.execute("SELECT name FROM sounds WHERE g=? AND u=? AND event=?",key).fetchone()
            return row[0] if row else None
    def forget(self,g,u):
        with self.db() as c:
            for table in ("rolls","records","sounds"):
                c.execute(f"DELETE FROM {table} WHERE g=? AND u=?",(str(g),str(u)))

class SocialCommands(app_commands.Group):
    def __init__(self,bot):
        super().__init__(name="club",description="Shared clubhouse records")
        self.bot=bot
        self.store=bot.social
    async def interaction_check(self,i):
        return i.guild_id==self.bot.target.id
    async def reply(self,i,text):
        sender=i.followup.send if i.response.is_done() else i.response.send_message
        await sender(text[:1900],ephemeral=True,allowed_mentions=discord.AllowedMentions.none())
    async def on_error(self,interaction,error):
        await self.bot.music_commands.on_error(interaction,error)
    async def call(self,i,method,*args):
        await i.response.defer(ephemeral=True,thinking=True)
        return await asyncio.to_thread(method,*args)
    @app_commands.command(description="Roll dice; explicitly requested rolls are saved")
    async def roll(self,interaction:discord.Interaction,expression:app_commands.Range[str,1,30]):
        try:
            values,total=await self.call(interaction,self.store.dice,interaction.guild_id,interaction.user.id,expression)
            await self.reply(interaction,f"{expression}: {values} → **{total}**")
        except ValueError as e:
            await self.reply(interaction,str(e))
    @app_commands.command(description="View your roll history and statistics")
    async def rolls(self,interaction:discord.Interaction):
        (n,lo,hi,avg),history=await self.call(interaction,self.store.stats,interaction.guild_id,interaction.user.id)
        await self.reply(interaction,(f"{n} rolls · min {lo} · max {hi} · mean {avg:.2f}\n" if n else "No rolls.\n")+"\n".join(f"{e}: {t}" for e,t in history))
    @app_commands.command(description="Choose between comma-separated options or flip a coin")
    async def choose(self,interaction:discord.Interaction,options:app_commands.Range[str,1,500]="heads,tails"):
        items=[s.strip() for s in options.split(",") if s.strip()]
        await self.reply(interaction,"The gnome chooses: "+secrets.choice(items) if 2<=len(items)<=50 else "Enter 2–50 choices.")
    @app_commands.command(description="Create or adjust a shared counter")
    async def count(self,interaction:discord.Interaction,name:app_commands.Range[str,1,40],delta:app_commands.Range[int,-100000,100000]=1):
        try:
            value=await self.call(interaction,self.store.count,interaction.guild_id,name,delta)
            await self.reply(interaction,f"{name}: **{value}**")
        except ValueError as e:
            await self.reply(interaction,str(e))
    @app_commands.command(description="List shared counters")
    async def counters(self,interaction:discord.Interaction):
        rows=await self.call(interaction,self.store.counters,interaction.guild_id)
        await self.reply(interaction,"\n".join(f"{n}: {v}" for n,v in rows) or "No counters.")
    @app_commands.command(description="Save a group record, visible to other server members")
    @app_commands.choices(kind=[app_commands.Choice(name=k,value=k) for k in ("quote","note","prediction","link")])
    async def save(self,interaction:discord.Interaction,kind:str,text:app_commands.Range[str,1,500]):
        try:
            n=await self.call(interaction,self.store.save,interaction.guild_id,interaction.user.id,kind,text)
            await self.reply(interaction,f"Recorded {kind} #{n} for posterity.")
        except ValueError as e:
            await self.reply(interaction,str(e))
    @app_commands.command(description="Find explicitly saved records")
    @app_commands.choices(kind=[app_commands.Choice(name=k,value=k) for k in ("quote","note","prediction","link")])
    async def recall(self,interaction:discord.Interaction,kind:str,query:app_commands.Range[str,1,100]|None=None):
        rows=await self.call(interaction,self.store.recall,interaction.guild_id,kind,query or "")
        await self.reply(interaction,"\n".join(f"#{n} {body[:250]}"+(f" — {out[:100]}" if out else "") for n,body,out in rows) or "Nothing found.")
    @app_commands.command(description="Resolve your own prediction")
    async def resolve(self,interaction:discord.Interaction,number:int,outcome:app_commands.Range[str,1,200]):
        ok=await self.call(interaction,self.store.resolve,interaction.guild_id,interaction.user.id,number,outcome)
        await self.reply(interaction,"Resolved." if ok else "No unresolved prediction of yours.")
    @app_commands.command(description="Delete a record you saved")
    async def remove(self,interaction:discord.Interaction,number:int):
        ok=await self.call(interaction,self.store.remove,interaction.guild_id,interaction.user.id,number)
        await self.reply(interaction,"Deleted." if ok else "No matching record of yours.")
    @app_commands.command(description="Delete your saved records, roll history and sound preferences")
    async def forget(self,interaction:discord.Interaction,confirm:bool=False):
        if confirm:
            await self.call(interaction,self.store.forget,interaction.guild_id,interaction.user.id)
        await self.reply(interaction,"Deleted your records and preferences; shared counters remain." if confirm else "Use confirm=true to delete your records and preferences.")
