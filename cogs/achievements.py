"""Achievements, automations and welcome channel.

Three modules that share the same mechanism: watch what the members do, then
trigger something. The rules live in achievements_engine, without
discord.py; this cog keeps the counters up to date, listens to the events and
applies the rewards and actions.

Commands:
  ,achievements                       — your achievements and your progress
  ,achievementadd <name> <counter> <goal> [reward] [value]
  ,achievementdel <name>
  ,autos                        — configured automations
  ,autotoggle <id>
  ,welcomepanel                      — state of the welcome channel
"""

import asyncio
import json
import time

import discord
from discord.ext import commands

import achievements_engine as engine
from achievements_engine import METRICS, progress
from embed_utils import FIELD_LIMIT, NAME_LIMIT
from settings_fields import Field, FieldError, apply_field, describe_fields
from mentions import asked_by

ACHIEVEMENT_CONFIG_FIELDS = {
    "channel": Field("id", "Channel where unlocked achievements are announced"),
    "enabled": Field("bool", "Achievements enabled"),
}
ACHIEVEMENT_CONFIG_COLUMNS = {"channel": "channel_id", "enabled": "enabled"}

WELCOME_PANEL_FIELDS = {
    "channel": Field("id", "Welcome channel"),
    "embed": Field("text", "Name of the embed shown at the top of the channel"),
    "message": Field("text", "Message sent to new members"),
    "enabled": Field("bool", "Welcome channel enabled"),
}
WELCOME_PANEL_COLUMNS = {
    "channel": "channel_id", "embed": "embed_name",
    "message": "greet_template", "enabled": "enabled",
}

VOICE_FLUSH_SECONDS = 60


class cmdachievements(commands.Cog):
    def __init__(self, bot, db):
        self.bot = bot
        self.db = db
        # Current voice sessions: (guild_id, user_id) -> arrival timestamp.
        self._voice_since = {}

    # --- activity counters ---

    def touch(self, guild_id: int, user_id: int, **increments):
        """Create the activity row if needed and increment counters."""
        self.db.execute(
            "INSERT OR IGNORE INTO member_activity (guild_id, user_id) VALUES (?, ?)",
            (guild_id, user_id),
        )
        allowed = {"messages", "voice_seconds", "reactions"}
        parts = [f"{k} = {k} + ?" for k in increments if k in allowed]
        values = [increments[k] for k in increments if k in allowed]
        parts.append("last_seen = unixepoch()")
        self.db.execute(
            f"UPDATE member_activity SET {', '.join(parts)} WHERE guild_id = ? AND user_id = ?",
            values + [guild_id, user_id],
        )

    def get_activity(self, guild_id: int, user_id: int) -> dict:
        row = self.db.fetchone(
            "SELECT * FROM member_activity WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        )
        return dict(row) if row else {}

    # --- achievements ---

    def get_ach_config(self, guild_id: int) -> dict:
        self.db.execute(
            "INSERT OR IGNORE INTO achievement_config (guild_id) VALUES (?)", (guild_id,)
        )
        return dict(self.db.fetchone(
            "SELECT * FROM achievement_config WHERE guild_id = ?", (guild_id,)
        ))

    def list_achievements(self, guild_id: int, include_disabled: bool = False) -> list:
        sql = "SELECT * FROM achievements WHERE guild_id = ?"
        if not include_disabled:
            sql += " AND enabled = 1"
        sql += " ORDER BY metric, goal"
        return [dict(r) for r in self.db.fetchall(sql, (guild_id,))]

    def create_achievement(self, guild_id: int, name: str, metric: str, goal: int,
                           reward_kind: str = "none", reward_value: str = "",
                           description: str = "", icon: str = "🏅") -> int:
        if metric not in METRICS:
            raise engine.AutomationError(f"Unknown counter: {metric[:NAME_LIMIT]}")
        if reward_kind not in engine.REWARD_KINDS:
            raise engine.AutomationError(f"Unknown reward: {reward_kind[:NAME_LIMIT]}")
        name = name[:NAME_LIMIT]
        self.db.execute(
            "INSERT INTO achievements (guild_id, name, description, icon, metric, goal, "
            "reward_kind, reward_value) VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(guild_id, name) DO UPDATE SET description=excluded.description, "
            "icon=excluded.icon, metric=excluded.metric, goal=excluded.goal, "
            "reward_kind=excluded.reward_kind, reward_value=excluded.reward_value",
            (guild_id, name, description, icon, metric, max(1, goal),
             reward_kind, str(reward_value)),
        )
        # lastrowid is another row's id when the conflict clause updated a row
        return self.db.fetchone(
            "SELECT id FROM achievements WHERE guild_id = ? AND name = ?", (guild_id, name)
        )["id"]

    def delete_achievement(self, guild_id: int, name: str) -> bool:
        row = self.db.fetchone(
            "SELECT id FROM achievements WHERE guild_id = ? AND LOWER(name) = LOWER(?)",
            (guild_id, name[:NAME_LIMIT]),
        )
        if row is None:
            return False
        self.db.execute("DELETE FROM achievement_unlocks WHERE achievement_id = ?", (row["id"],))
        self.db.execute("DELETE FROM achievements WHERE id = ?", (row["id"],))
        return True

    def is_unlocked(self, achievement_id: int, user_id: int) -> bool:
        return self.db.fetchone(
            "SELECT 1 FROM achievement_unlocks WHERE achievement_id = ? AND user_id = ?",
            (achievement_id, user_id),
        ) is not None

    def unlock(self, achievement_id: int, user_id: int):
        self.db.execute(
            "INSERT OR IGNORE INTO achievement_unlocks (achievement_id, user_id) VALUES (?, ?)",
            (achievement_id, user_id),
        )

    def newly_unlocked(self, guild_id: int, user_id: int) -> list:
        """Achievements reached and not unlocked yet."""
        due = []
        for achievement in self.list_achievements(guild_id):
            if self.is_unlocked(achievement["id"], user_id):
                continue
            _, _, reached = progress(self.db, achievement, guild_id, user_id)
            if reached:
                due.append(achievement)
        return due

    async def grant_reward(self, guild, member, kind: str, value: str) -> str:
        if kind == "money":
            try:
                amount = float(value)
            except (TypeError, ValueError):
                return ""
            self.db.execute(
                "INSERT INTO balances (user_id, amount) VALUES (?, ?) "
                "ON CONFLICT(user_id) DO UPDATE SET amount = amount + excluded.amount",
                (member.id, amount),
            )
            self.db.log_transaction(guild.id, member.id, amount, "achievement", "achievements")
            return f"{amount:.0f} coins"
        if kind == "role":
            try:
                role = guild.get_role(int(value))
            except (TypeError, ValueError):
                role = None
            if role is None:
                return ""
            try:
                await member.add_roles(role, reason="Achievement unlocked")
            except (discord.Forbidden, discord.HTTPException):
                return ""
            return f"the **{role.name}** role"
        return ""

    async def check_achievements(self, guild, member):
        """Unlock, reward and announce the achievements reached by this member."""
        cfg = self.get_ach_config(guild.id)
        if not cfg["enabled"]:
            return
        for achievement in self.newly_unlocked(guild.id, member.id):
            self.unlock(achievement["id"], member.id)
            reward = await self.grant_reward(
                guild, member, achievement["reward_kind"], achievement["reward_value"]
            )
            if not achievement["announce"] or not cfg["channel_id"]:
                continue
            channel = guild.get_channel(cfg["channel_id"])
            if channel is None:
                continue
            embed = discord.Embed(
                title=f"{achievement['icon']} {achievement['name']}",
                description=achievement["description"] or None,
                color=discord.Color.gold(),
            )
            embed.set_author(name=str(member), icon_url=getattr(member.display_avatar, "url", None))
            if reward:
                embed.add_field(name="Reward", value=reward, inline=True)
            try:
                await channel.send(embed=embed)
            except (discord.Forbidden, discord.HTTPException):
                pass

    # --- automations ---

    def list_automations(self, guild_id: int, event: str = None,
                         only_enabled: bool = False) -> list:
        sql = "SELECT * FROM automations WHERE guild_id = ?"
        params = [guild_id]
        if event:
            sql += " AND event = ?"
            params.append(event)
        if only_enabled:
            sql += " AND enabled = 1"
        sql += " ORDER BY id"
        return [dict(r) for r in self.db.fetchall(sql, params)]

    def mark_run(self, rule_id: int):
        self.db.execute(
            "UPDATE automations SET runs = runs + 1, last_run = ? WHERE id = ?",
            (time.time(), rule_id),
        )

    async def run_actions(self, rule: dict, guild, member=None, channel=None,
                          message=None, context: dict = None):
        """Apply the actions of a rule. Each failure is isolated."""
        context = context or {}
        for action in engine.parse_actions(rule["actions_json"]):
            kind = action["kind"]
            text = engine.render(action["value"], context)
            try:
                if kind == "send_message":
                    target = guild.get_channel(int(action["target"])) if action["target"] else channel
                    if target is not None:
                        await target.send(text, allowed_mentions=asked_by(action["value"]))
                elif kind == "send_dm" and member is not None:
                    await member.send(text)
                elif kind in ("add_role", "remove_role") and member is not None:
                    role = guild.get_role(int(action["target"] or action["value"] or 0))
                    if role is not None:
                        if kind == "add_role":
                            await member.add_roles(role, reason=f"Automation {rule['name']}")
                        else:
                            await member.remove_roles(role, reason=f"Automation {rule['name']}")
                elif kind == "add_money" and member is not None:
                    amount = float(action["value"] or 0)
                    self.db.execute(
                        "INSERT INTO balances (user_id, amount) VALUES (?, ?) "
                        "ON CONFLICT(user_id) DO UPDATE SET amount = amount + excluded.amount",
                        (member.id, amount),
                    )
                    self.db.log_transaction(
                        guild.id, member.id, amount, "automation", rule["name"]
                    )
                elif kind == "react" and message is not None:
                    await message.add_reaction(action["value"])
            except (discord.Forbidden, discord.HTTPException, ValueError, TypeError):
                continue
        self.mark_run(rule["id"])

    async def fire(self, event: str, guild, *, member=None, channel=None, message=None,
                   text="", role_ids=None, context=None):
        """Trigger the rules of an event whose condition is met."""
        if guild is None:
            return
        for rule in self.list_automations(guild.id, event, only_enabled=True):
            if engine.on_cooldown(rule):
                continue
            if not engine.matches(rule, text=text, role_ids=role_ids,
                                  channel_id=getattr(channel, "id", None)):
                continue
            await self.run_actions(rule, guild, member, channel, message, context)

    # --- welcome channel ---

    def get_welcome_panel(self, guild_id: int) -> dict:
        self.db.execute(
            "INSERT OR IGNORE INTO welcome_panel (guild_id) VALUES (?)", (guild_id,)
        )
        return dict(self.db.fetchone(
            "SELECT * FROM welcome_panel WHERE guild_id = ?", (guild_id,)
        ))

    async def refresh_welcome_panel(self, guild):
        """Publish again or update the welcome embed at the top of the channel."""
        cfg = self.get_welcome_panel(guild.id)
        if not cfg["enabled"] or not cfg["channel_id"] or not cfg["embed_name"]:
            return
        channel = guild.get_channel(cfg["channel_id"])
        if channel is None:
            return
        stored = self.db.fetchone(
            "SELECT * FROM embeds WHERE guild_id = ? AND name = ?",
            (guild.id, cfg["embed_name"]),
        )
        if stored is None:
            return
        import embed_builder
        from cogs.embeds import build_discord_embed
        resolved = dict(stored)
        for key in ("title", "description", "footer_text", "author_name"):
            resolved[key] = embed_builder.render_variables(resolved.get(key), guild)
        built = build_discord_embed(embed_builder.to_payload(resolved))

        if cfg["message_id"]:
            try:
                message = await channel.fetch_message(cfg["message_id"])
                await message.edit(embed=built)
                return
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                pass
        try:
            message = await channel.send(embed=built)
        except (discord.Forbidden, discord.HTTPException):
            return
        self.db.execute(
            "UPDATE welcome_panel SET message_id = ? WHERE guild_id = ?",
            (message.id, guild.id),
        )

    async def greet(self, member):
        cfg = self.get_welcome_panel(member.guild.id)
        if not cfg["enabled"] or not cfg["channel_id"]:
            return
        channel = member.guild.get_channel(cfg["channel_id"])
        if channel is None:
            return
        text = engine.render(cfg["greet_template"], {
            "user": member.mention,
            "name": member.display_name,
            "server": member.guild.name,
            "count": member.guild.member_count or "",
        })
        try:
            await channel.send(text, allowed_mentions=asked_by(cfg["greet_template"]))
        except (discord.Forbidden, discord.HTTPException):
            pass

    # --- events ---

    @commands.Cog.listener()
    async def on_message(self, message):
        if message.author.bot or message.guild is None:
            return
        self.touch(message.guild.id, message.author.id, messages=1)
        await self.check_achievements(message.guild, message.author)
        await self.fire(
            "message", message.guild, member=message.author, channel=message.channel,
            message=message, text=message.content,
            role_ids=[r.id for r in getattr(message.author, "roles", [])],
            context={"user": message.author.mention, "name": message.author.display_name,
                     "server": message.guild.name},
        )

    @commands.Cog.listener()
    async def on_raw_reaction_add(self, payload):
        if payload.guild_id is None or payload.user_id == getattr(self.bot.user, "id", None):
            return
        self.touch(payload.guild_id, payload.user_id, reactions=1)
        guild = self.bot.get_guild(payload.guild_id)
        if guild is None:
            return
        member = guild.get_member(payload.user_id)
        await self.fire(
            "reaction_add", guild, member=member,
            channel=guild.get_channel(payload.channel_id), text=str(payload.emoji),
            role_ids=[r.id for r in getattr(member, "roles", [])] if member else [],
            context={"user": member.mention if member else "", "server": guild.name},
        )

    @commands.Cog.listener()
    async def on_voice_state_update(self, member, before, after):
        if member.bot:
            return
        key = (member.guild.id, member.id)
        now = time.time()
        if before.channel is None and after.channel is not None:
            self._voice_since[key] = now
        elif before.channel is not None and after.channel is None:
            started = self._voice_since.pop(key, None)
            if started is not None:
                seconds = int(now - started)
                if seconds >= VOICE_FLUSH_SECONDS:
                    self.touch(member.guild.id, member.id, voice_seconds=seconds)
                    await self.check_achievements(member.guild, member)

    @commands.Cog.listener()
    async def on_member_join(self, member):
        if member.bot:
            return
        self.touch(member.guild.id, member.id)
        await self.greet(member)
        await self.fire(
            "member_join", member.guild, member=member,
            context={"user": member.mention, "name": member.display_name,
                     "server": member.guild.name, "count": member.guild.member_count or ""},
        )

    @commands.Cog.listener()
    async def on_member_remove(self, member):
        await self.fire(
            "member_leave", member.guild, member=member,
            context={"user": str(member), "name": member.display_name,
                     "server": member.guild.name, "count": member.guild.member_count or ""},
        )

    @commands.Cog.listener()
    async def on_ready(self):
        for guild in self.bot.guilds:
            # Members already in a voice channel: counted from now, not lost
            for channel in guild.voice_channels:
                for member in channel.members:
                    if not member.bot:
                        self._voice_since.setdefault((guild.id, member.id), time.time())
            try:
                await self.refresh_welcome_panel(guild)
            except Exception as exc:
                print(f"[DEBUG] Could not update the welcome channel for {guild.id}: {exc}")
            await asyncio.sleep(0)

    # --- commands ---

    @commands.command()
    async def achievements(self, ctx, member: discord.Member = None):
        """Progress on the achievements of the server."""
        member = member or ctx.author
        achievements = self.list_achievements(ctx.guild.id)
        if not achievements:
            await ctx.send(
                "No achievement configured. Add some with `,achievementadd` or from the dashboard."
            )
            return
        embed = discord.Embed(
            title=f"🏅 Achievements of {member.display_name}", color=discord.Color.gold()
        )
        unlocked = 0
        for achievement in achievements[:20]:
            value, goal, reached = progress(self.db, achievement, ctx.guild.id, member.id)
            done = self.is_unlocked(achievement["id"], member.id) or reached
            unlocked += 1 if done else 0
            filled = min(10, int(10 * value / goal)) if goal else 10
            bar = "▰" * filled + "▱" * (10 - filled)
            embed.add_field(
                name=f"{'✅' if done else achievement['icon']} {achievement['name']} "
                     f"({min(value, goal)}/{goal})",
                value=f"{bar}\n{engine.metric_label(achievement['metric'])}",
                inline=False,
            )
        embed.set_footer(text=f"{unlocked}/{len(achievements)} unlocked")
        await ctx.send(embed=embed)

    @commands.command()
    async def achievementadd(self, ctx, name: str, metric: str, goal: int,
                             reward_kind: str = "none", reward_value: str = ""):
        """,achievementadd <name> <counter> <goal> [none|money|role] [value]"""
        try:
            self.create_achievement(ctx.guild.id, name, metric.lower(), goal,
                                    reward_kind.lower(), reward_value)
        except engine.AutomationError as exc:
            await ctx.send(f"❌ {exc}\nCompteurs : " + ", ".join(f"`{m}`" for m in METRICS))
            return
        await ctx.send(f"✅ Achievement **{name[:NAME_LIMIT]}** saved.")

    @commands.command()
    async def achievementdel(self, ctx, *, name: str):
        if self.delete_achievement(ctx.guild.id, name):
            await ctx.send(f"✅ Achievement **{name}** deleted.")
        else:
            await ctx.send("❌ This achievement does not exist.")

    @commands.command()
    async def achievementconfig(self, ctx, field: str = None, *, value: str = None):
        """,achievementconfig <field> <value>: announcement channel and activation."""
        cfg = self.get_ach_config(ctx.guild.id)
        if field is None:
            current = {k: cfg[c] for k, c in ACHIEVEMENT_CONFIG_COLUMNS.items()}
            await ctx.send(embed=discord.Embed(
                title="🏅 Achievement settings",
                description=describe_fields(ACHIEVEMENT_CONFIG_FIELDS, current),
                color=discord.Color.gold(),
            ))
            return
        try:
            key, parsed = apply_field(ACHIEVEMENT_CONFIG_FIELDS, field, value)
        except FieldError as exc:
            await ctx.send(f"❌ {exc}")
            return
        column = ACHIEVEMENT_CONFIG_COLUMNS[key]
        self.db.execute(
            f"UPDATE achievement_config SET {column} = ? WHERE guild_id = ?",
            (parsed, ctx.guild.id),
        )
        await ctx.send(f"✅ `{key}` = **{parsed}**")

    @commands.command()
    async def autoadd(self, ctx, name: str = None, event: str = None,
                      action: str = None, *, value: str = None):
        """,autoadd <name> <event> <action> <value>: simple rule with one action."""
        if not all((name, event, action, value)):
            await ctx.send(
                "Usage: `,autoadd <name> <event> <action> <value>`\n"
                "Events: " + ", ".join(f"`{e}`" for e in engine.EVENTS) + "\n"
                "Actions: " + ", ".join(f"`{a}`" for a in engine.ACTION_KINDS) + "\n"
                "Example: `,autoadd welcome member_join send_dm Hi {user}!`\n"
                "Rules with several actions or with a condition are built in "
                "the dashboard."
            )
            return
        if event not in engine.EVENTS:
            await ctx.send("❌ Events: " + ", ".join(f"`{e}`" for e in engine.EVENTS))
            return
        if action not in engine.ACTION_KINDS:
            await ctx.send("❌ Actions : " + ", ".join(f"`{a}`" for a in engine.ACTION_KINDS))
            return

        # Actions that target a role or a channel take the id as their value; the
        # others take a text.
        target = ""
        text = value
        if action in ("add_role", "remove_role"):
            target, text = value.strip().strip("<@&>"), ""
            if not target.isdigit():
                await ctx.send("❌ Give the role id.")
                return
        actions = json.dumps([{"kind": action, "target": target, "value": text}])
        self.db.execute(
            "INSERT INTO automations (guild_id, name, event, actions_json) "
            "VALUES (?, ?, ?, ?) ON CONFLICT(guild_id, name) DO UPDATE SET "
            "event=excluded.event, actions_json=excluded.actions_json",
            (ctx.guild.id, name, event, actions),
        )
        await ctx.send(f"✅ Automation **{name}** saved on `{event}`.")

    @commands.command()
    async def autodel(self, ctx, rule_id: int):
        """Delete an automation by its id."""
        cur = self.db.execute(
            "DELETE FROM automations WHERE id = ? AND guild_id = ?", (rule_id, ctx.guild.id)
        )
        if cur.rowcount:
            await ctx.send("✅ Automation deleted.")
        else:
            await ctx.send("❌ This automation does not exist.")

    @commands.command()
    async def autos(self, ctx):
        """List the automations of the server."""
        rules = self.list_automations(ctx.guild.id)
        if not rules:
            await ctx.send(
                "No automation. They are built from the dashboard "
                "(event → condition → actions)."
            )
            return
        lines = []
        for rule in rules:
            actions = engine.parse_actions(rule["actions_json"])
            state = "" if rule["enabled"] else " · ⏸"
            lines.append(
                f"`#{rule['id']}` **{rule['name']}** — {rule['event']} → "
                f"{len(actions)} action(s) · {rule['runs']} runs{state}"
            )
        await ctx.send(embed=discord.Embed(
            title="⚙️ Automations",
            description="\n".join(lines),
            color=discord.Color.blurple(),
        ))

    @commands.command()
    async def autotoggle(self, ctx, rule_id: int):
        """Enable or pause an automation."""
        cur = self.db.execute(
            "UPDATE automations SET enabled = 1 - enabled WHERE id = ? AND guild_id = ?",
            (rule_id, ctx.guild.id),
        )
        if not cur.rowcount:
            await ctx.send("❌ This automation does not exist.")
            return
        row = self.db.fetchone("SELECT enabled FROM automations WHERE id = ?", (rule_id,))
        await ctx.send("✅ " + ("Enabled." if row["enabled"] else "Paused."))

    @commands.command()
    async def welcomepanel(self, ctx, field: str = None, *, value: str = None):
        """,welcomepanel [field] [value]: without an argument, shows the state."""
        if field is not None:
            try:
                key, parsed = apply_field(WELCOME_PANEL_FIELDS, field, value)
            except FieldError as exc:
                await ctx.send(f"❌ {exc}")
                return
            self.get_welcome_panel(ctx.guild.id)
            column = WELCOME_PANEL_COLUMNS[key]
            self.db.execute(
                f"UPDATE welcome_panel SET {column} = ? WHERE guild_id = ?",
                (parsed, ctx.guild.id),
            )
            await ctx.send(f"✅ `{key}` = **{parsed}**")
            await self.refresh_welcome_panel(ctx.guild)
            return
        cfg = self.get_welcome_panel(ctx.guild.id)
        channel = ctx.guild.get_channel(cfg["channel_id"]) if cfg["channel_id"] else None
        embed = discord.Embed(title="👋 Welcome channel", color=discord.Color.blurple())
        embed.add_field(name="State", value="Enabled" if cfg["enabled"] else "Disabled", inline=True)
        embed.add_field(name="Channel", value=channel.mention if channel else "Not set",
                        inline=True)
        embed.add_field(name="Displayed embed", value=cfg["embed_name"] or "None", inline=True)
        embed.add_field(name="Welcome message", value=cfg["greet_template"][:FIELD_LIMIT], inline=False)
        embed.set_footer(text="Change: ,welcomepanel <field> <value>")
        embed.add_field(name="Fields", value=describe_fields(WELCOME_PANEL_FIELDS),
                        inline=False)
        await ctx.send(embed=embed)


def setup(bot, db):
    bot.add_cog(cmdachievements(bot, db))
