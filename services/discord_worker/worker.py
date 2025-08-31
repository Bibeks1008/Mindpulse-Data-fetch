import os
import asyncio
import logging
from typing import Optional, Dict, Any

import httpx
import discord
from dotenv import load_dotenv
from urllib.parse import urljoin

load_dotenv()

TOKEN = os.getenv("DISCORD_BOT_TOKEN")
BACKEND_URL = os.getenv("BACKEND_URL")
ALLOWED_CHANNEL_IDS = {cid.strip() for cid in (os.getenv("ALLOWED_CHANNEL_IDS") or "").split(",") if cid.strip()}

BASE = BACKEND_URL.rstrip("/") + "/"
CHANNELS_URL = urljoin(BASE, "channels/")
MESSAGES_URL = urljoin(BASE, "messages/")

if not TOKEN or not BACKEND_URL:
    raise SystemExit("Missing DISCORD_BOT_TOKEN or BACKEND_URL")

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("discord-worker")

intents = discord.Intents.default()
intents.guilds = True
intents.message_content = True   # also toggle in the Dev Portal (privileged)  # docs: intents + message content
# https://discordpy.readthedocs.io/en/latest/intents.html
# https://support-dev.discord.com/hc/en-us/articles/4404772028055-Message-Content-Privileged-Intent-FAQ

client = discord.Client(intents=intents)
http = httpx.AsyncClient(timeout=10)

def channel_allowed(channel_id: int) -> bool:
    return (not ALLOWED_CHANNEL_IDS) or (str(channel_id) in ALLOWED_CHANNEL_IDS)

_CHANNEL_ID_CACHE: Dict[str, str] = {}

async def get_or_create_channel_id(ch: discord.TextChannel) -> Optional[str]:
    external_id = str(ch.id)
    if external_id in _CHANNEL_ID_CACHE:
        return _CHANNEL_ID_CACHE[external_id]

    channel_payload = {
        "name": ch.name,
        "type": "discord",
        "external_id": external_id,
    }
    log.info("POST %s payload=%s", CHANNELS_URL, channel_payload)   # <-- see it in logs
    try:
        r = await http.post(CHANNELS_URL, json=channel_payload)
        log.info("POST %s -> %s %s", CHANNELS_URL, r.status_code, r.text)
        r.raise_for_status()
        body = r.json() or {}
        channel_id = str(((body.get("data") or {}).get("id")) or "")
        if not channel_id:
            log.error("No channel_id in /channels/ response: %s", body)
            return None
        _CHANNEL_ID_CACHE[external_id] = channel_id
        return channel_id
    except httpx.HTTPError as e:
        log.error("POST %s failed: %r", CHANNELS_URL, e)
        return None

@client.event
async def on_ready():
    log.info("Logged in as %s (%s)", client.user, client.user.id)
    for guild in client.guilds:
        log.info("Guild: %s (%s)", guild.name, guild.id)
        for ch in guild.channels:
            if isinstance(ch, discord.TextChannel):
                log.info("  # %s — id=%s", ch.name, ch.id)

@client.event
async def on_message(message: discord.Message):
    if message.author.bot or not isinstance(message.channel, discord.TextChannel):
        return
    if not channel_allowed(message.channel.id):
        return
    

    # Reply context
    reply_to: Optional[Dict[str, Any]] = None
    ref = message.reference
    if ref:
        ref_msg = getattr(ref, "resolved", None) or getattr(ref, "cached_message", None)
        if not ref_msg and getattr(ref, "message_id", None):
            try:
                ref_msg = await message.channel.fetch_message(ref.message_id)
            except discord.DiscordException:
                ref_msg = None
        if ref_msg:
            reply_to = {
                "message_id": str(ref_msg.id),
                "author_id": str(ref_msg.author.id),
                "author_name": f"{ref_msg.author.name}#{ref_msg.author.discriminator}",
                "timestamp": ref_msg.created_at.isoformat(),
                "content": ref_msg.content,
            }

    channel_id = await get_or_create_channel_id(message.channel)
    if not channel_id:
        log.error("Skipping /messages/: missing channel_id for #%s", message.channel.name)
        return

    payload = {
        "source": "discord",
        "guild_id": str(message.guild.id) if message.guild else None,
        "guild_name": message.guild.name if message.guild else None,
        "channel_id": str(message.channel.id),
        "channel_name": message.channel.name,
        "message_id": str(message.id),
        "author_id": str(message.author.id),
        "author_name": f"{message.author.name}#{message.author.discriminator}",
        "timestamp": message.created_at.isoformat(),
        "content": message.content,
        "reply_to": reply_to,
    }

    channel_payload = {
        "name":message.channel.name,
        "type":"discord",
        "external_id":str(message.channel.id)
    }

    # channel_id = ""
    # try:
    #     r = await http.post(f"{BACKEND_URL}/channels/", json=channel_payload)
    #     r.raise_for_status()

    #     body = r.json()
    #     # your API returns the ID at data.id
    #     channel_id = str(((body or {}).get("data") or {}).get("id") or "")
    # except httpx.HTTPError as e:
    #     log.error("POST failed: %s", e)

    #     print("channel_id ======", channel_id)

    message_payload = {
        "channel_id":channel_id,
        "external_ref":f"{message.channel.name}-{message.id}",
        "username":f"{message.author.name}",
        "message": message.content
    }
    msg = {
        "channel_id": channel_id,
        "external_ref": f"{message.channel.name}-{message.id}",
        "username": message.author.name,
        "message": message.content or "",
    }

    try:
        r = await http.post(MESSAGES_URL, json=msg)
        r.raise_for_status()
        log.info("Forwarded message %s from #%s", message.id, message.channel.name)
    except httpx.HTTPError as e:
        log.error("POST failed: %s", e)

async def main():
    try:
        await client.start(TOKEN)
    finally:
        await http.aclose()

if __name__ == "__main__":
    asyncio.run(main())
