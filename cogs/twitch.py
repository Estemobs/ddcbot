"""Twitch alerts, without any API key.

The old version asked for a Twitch client_id and client_secret per server
(developer console, OAuth, token refresh). The cog now queries the public GraphQL
endpoint of twitch.tv, the one used by the website itself: no account, no key,
nothing to configure on the user side.

`TWITCH_WEB_CLIENT_ID` is not a personal key: it is the id of Twitch's public web
client, the same for everyone and publicly known (streamlink and yt-dlp use it).
It is hard-coded here, like a URL.

Commands:
  ,twitchconfig channel #channel  — where to announce the streams
  ,twitchconfig add <channel>     — follow a channel
  ,twitchconfig remove <channel>  — stop following it
  ,twitchconfig list              — followed channels
  ,twitchconfig enable|disable    — turn the alerts on or off
  ,twitch status [channel]        — state of the alerts, or of a channel
"""

import asyncio

import aiohttp
import discord
from discord.ext import commands

TWITCH_GQL_URL = "https://gql.twitch.tv/gql"
TWITCH_WEB_CLIENT_ID = "kimne78kx3ncx6brgo4mv6wki5h1ko"
CHECK_INTERVAL_SECONDS = 300

_STREAM_QUERY = (
    '{user(login:"%s"){id displayName profileImageURL(width:150) '
    'stream{id title type viewersCount previewImageURL game{name}}}}'
)


def preview_url(stream: dict, width: int = 640, height: int = 360) -> str:
    """URL of the stream preview.

    Twitch returns a template containing {width}/{height}: left as is, Discord
    refuses the image.
    """
    raw = (stream or {}).get("previewImageURL") or ""
    return raw.replace("{width}", str(width)).replace("{height}", str(height))


class cmdtwitch(commands.Cog):
    def __init__(self, bot, db):
        self.bot = bot
        self.db = db
        self._twitch_task = None
        self._session = None

    async def _http(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                headers={"Client-Id": TWITCH_WEB_CLIENT_ID,
                         "Content-Type": "application/json"}
            )
        return self._session

    async def cog_unload(self):
        if self._twitch_task is not None:
            self._twitch_task.cancel()
        if self._session is not None and not self._session.closed:
            await self._session.close()

    # --- configuration ---

    def get_config(self, guild_id: int) -> dict:
        row = self.db.fetchone(
            "SELECT channel_id, enabled FROM twitch_config WHERE guild_id = ?", (guild_id,)
        )
        if row is None:
            return {"channel_id": None, "enabled": False}
        return {"channel_id": row["channel_id"], "enabled": bool(row["enabled"])}

    def set_config(self, guild_id: int, **fields):
        self.db.execute(
            "INSERT OR IGNORE INTO twitch_config (guild_id) VALUES (?)", (guild_id,)
        )
        allowed = {"channel_id", "enabled"}
        fields = {k: v for k, v in fields.items() if k in allowed}
        if not fields:
            return
        sets = ", ".join(f"{k} = ?" for k in fields)
        self.db.execute(
            f"UPDATE twitch_config SET {sets} WHERE guild_id = ?",
            list(fields.values()) + [guild_id],
        )

    def list_watched(self, guild_id: int) -> list:
        return [
            row["user_login"] for row in self.db.fetchall(
                "SELECT user_login FROM twitch_watch WHERE guild_id = ? ORDER BY user_login",
                (guild_id,),
            )
        ]

    def watch(self, guild_id: int, user_login: str, added_by: int = None):
        self.db.execute(
            "INSERT OR IGNORE INTO twitch_watch (guild_id, user_login, added_by) "
            "VALUES (?, ?, ?)",
            (guild_id, user_login.lower(), added_by),
        )

    def unwatch(self, guild_id: int, user_login: str) -> bool:
        cur = self.db.execute(
            "DELETE FROM twitch_watch WHERE guild_id = ? AND user_login = ?",
            (guild_id, user_login.lower()),
        )
        return bool(cur.rowcount)

    def already_announced(self, guild_id: int, stream_id: str) -> bool:
        return self.db.fetchone(
            "SELECT 1 FROM twitch_notifications WHERE guild_id = ? AND stream_id = ? LIMIT 1",
            (guild_id, stream_id),
        ) is not None

    def mark_announced(self, guild_id: int, user_login: str, stream_id: str,
                       title: str, url: str):
        self.db.execute(
            "INSERT INTO twitch_notifications (guild_id, user_id, user_login, "
            "stream_title, stream_url, stream_id) VALUES (?, ?, ?, ?, ?, ?)",
            (guild_id, 0, user_login, title, url, stream_id),
        )

    # --- Twitch access, without a key ---

    async def fetch_channel(self, user_login: str):
        """State of a channel. None if it does not exist, `stream` None if offline."""
        session = await self._http()
        payload = {"query": _STREAM_QUERY % user_login.lower()}
        try:
            async with session.post(TWITCH_GQL_URL, json=payload, timeout=15) as resp:
                if resp.status != 200:
                    return None
                data = await resp.json(content_type=None)
        except (aiohttp.ClientError, ValueError, asyncio.TimeoutError):
            return None
        if not isinstance(data, dict):
            return None
        return (data.get("data") or {}).get("user")

    async def is_live(self, user_login: str):
        """Return the current stream, or None."""
        user = await self.fetch_channel(user_login)
        if not user:
            return None
        stream = user.get("stream")
        if not stream or stream.get("type") != "live":
            return None
        return {"user": user, "stream": stream}

    def build_embed(self, user_login: str, live: dict) -> discord.Embed:
        user, stream = live["user"], live["stream"]
        name = user.get("displayName") or user_login
        url = f"https://www.twitch.tv/{user_login.lower()}"
        embed = discord.Embed(
            title=stream.get("title") or "En direct",
            url=url,
            description=f"🔴 **{name}** is live!",
            color=discord.Color.purple(),
        )
        game = (stream.get("game") or {}).get("name")
        if game:
            embed.add_field(name="Game", value=game, inline=True)
        if stream.get("viewersCount") is not None:
            embed.add_field(name="Spectateurs", value=str(stream["viewersCount"]), inline=True)
        if user.get("profileImageURL"):
            embed.set_thumbnail(url=user["profileImageURL"])
        preview = preview_url(stream)
        if preview:
            embed.set_image(url=preview)
        embed.set_footer(text="Twitch")
        return embed

    # --- announcement loop ---

    async def check_streams(self):
        guilds = self.db.fetchall(
            "SELECT guild_id, channel_id FROM twitch_config WHERE enabled = 1 "
            "AND channel_id IS NOT NULL"
        )
        for row in guilds:
            guild_id, channel_id = row["guild_id"], row["channel_id"]
            channel = self.bot.get_channel(channel_id)
            if channel is None:
                continue
            for user_login in self.list_watched(guild_id):
                live = await self.is_live(user_login)
                if live is None:
                    continue
                stream_id = str(live["stream"].get("id") or "")
                if not stream_id or self.already_announced(guild_id, stream_id):
                    continue
                url = f"https://www.twitch.tv/{user_login}"
                try:
                    await channel.send(embed=self.build_embed(user_login, live))
                except (discord.Forbidden, discord.HTTPException):
                    continue
                self.mark_announced(
                    guild_id, user_login, stream_id,
                    live["stream"].get("title") or "", url,
                )

    async def _twitch_check_loop(self):
        await self.bot.wait_until_ready()
        while not self.bot.is_closed():
            try:
                await self.check_streams()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                print(f"[DEBUG] Twitch loop error: {exc}")
            await asyncio.sleep(CHECK_INTERVAL_SECONDS)

    def setup_twitch_task(self):
        if self._twitch_task is None or self._twitch_task.done():
            self._twitch_task = asyncio.create_task(self._twitch_check_loop())

    @commands.Cog.listener()
    async def on_ready(self):
        self.setup_twitch_task()

    # --- commands ---

    @commands.command()
    async def twitchconfig(self, ctx, action: str = None, *, value: str = None):
        cfg = self.get_config(ctx.guild.id)
        if action is None:
            channel = ctx.guild.get_channel(cfg["channel_id"]) if cfg["channel_id"] else None
            watched = self.list_watched(ctx.guild.id)
            embed = discord.Embed(title="Alertes Twitch", color=discord.Color.purple())
            embed.add_field(name="State",
                            value="Enabled" if cfg["enabled"] else "Disabled", inline=True)
            embed.add_field(name="Channel",
                            value=channel.mention if channel else "Not set", inline=True)
            embed.add_field(name="Followed channels",
                            value=", ".join(watched) if watched else "None", inline=False)
            embed.set_footer(text="No API key is needed.")
            await ctx.send(embed=embed)
            return

        action = action.lower()
        if action == "channel":
            channel = None
            if ctx.message.channel_mentions:
                channel = ctx.message.channel_mentions[0]
            elif value and value.strip().isdigit():
                channel = ctx.guild.get_channel(int(value.strip()))
            if channel is None:
                await ctx.send("Usage: `,twitchconfig channel #channel`")
                return
            self.set_config(ctx.guild.id, channel_id=channel.id)
            await ctx.send(f"✅ Streams will be announced in {channel.mention}.")

        elif action == "add":
            if not value:
                await ctx.send("Usage: `,twitchconfig add <channel>`")
                return
            login = value.strip().lower().rsplit("/", 1)[-1]
            user = await self.fetch_channel(login)
            if user is None:
                await ctx.send(f"❌ The channel `{login}` was not found on Twitch.")
                return
            self.watch(ctx.guild.id, login, ctx.author.id)
            await ctx.send(f"✅ **{user.get('displayName') or login}** is now followed.")

        elif action == "remove":
            if not value:
                await ctx.send("Usage: `,twitchconfig remove <channel>`")
                return
            if self.unwatch(ctx.guild.id, value.strip()):
                await ctx.send(f"✅ `{value.strip()}` is no longer followed.")
            else:
                await ctx.send("❌ This channel was not followed.")

        elif action == "list":
            watched = self.list_watched(ctx.guild.id)
            await ctx.send("Followed channels: " + (", ".join(watched) if watched else "none"))

        elif action in ("enable", "disable"):
            self.set_config(ctx.guild.id, enabled=1 if action == "enable" else 0)
            state = "enabled." if action == "enable" else "disabled."
            await ctx.send(f"✅ Alertes Twitch {state}")
        else:
            await ctx.send(
                "Actions: `channel #channel`, `add <channel>`, `remove <channel>`, "
                "`list`, `enable`, `disable`."
            )

    @commands.command()
    async def twitch(self, ctx, action: str = None, *, value: str = None):
        """,twitch status [channel]: state of the alerts, or of a channel."""
        if action is None or action.lower() != "status":
            await ctx.send("Usage: `,twitch status [channel]`")
            return
        if value:
            login = value.strip().lower().rsplit("/", 1)[-1]
            live = await self.is_live(login)
            if live is None:
                await ctx.send(f"⚫ `{login}` is not live.")
            else:
                await ctx.send(embed=self.build_embed(login, live))
            return
        cfg = self.get_config(ctx.guild.id)
        watched = self.list_watched(ctx.guild.id)
        await ctx.send(
            f"Twitch alerts: {'enabled' if cfg['enabled'] else 'disabled'} · "
            f"{len(watched)} followed channel(s)."
        )


def setup(bot, db):
    bot.add_cog(cmdtwitch(bot, db))
