"""Management cog for the plugins/extensions.

Commands (admin): ,plugins list / enable / disable / reload
"""

import discord
from discord.ext import commands

import plugin_loader


class cmdplugins(commands.Cog):
    def __init__(self, bot, db):
        self.bot = bot
        self.db = db

    def _available(self):
        return set(plugin_loader.discover_plugins())

    @commands.group(name="plugins", invoke_without_command=True)
    async def plugins(self, ctx):
        """Plugin management: ,plugins list | enable | disable | reload"""
        await ctx.send(
            "Plugin management.\n"
            "` ,plugins list` - lists the plugins\n"
            "` ,plugins enable <name>` - enables a plugin\n"
            "` ,plugins disable <name>` - disables a plugin\n"
            "` ,plugins reload [name]` - reloads the plugins"
        )

    @plugins.command(name="list")
    async def plugins_list(self, ctx):
        """List the available plugins and their status."""
        available = self._available()
        if not available:
            await ctx.send("No plugin available in the `plugins/` folder.")
            return
        enabled = plugin_loader.get_enabled(self.db)
        lines = []
        for name in sorted(available):
            meta = plugin_loader.plugin_metadata(name)
            status = "enabled" if enabled.get(name, True) else "disabled"
            lines.append(f"- **{name}** v{meta.get('version', '?')} ({status})")
        embed = discord.Embed(
            title="Plugins",
            description="\n".join(lines) or "No plugin.",
            color=discord.Color.blue(),
        )
        await ctx.send(embed=embed)

    @plugins.command(name="enable")
    async def plugins_enable(self, ctx, name: str):
        """Enable a plugin and load it."""
        if name not in self._available():
            await ctx.send(f"Unknown plugin: `{name}`.")
            return
        plugin_loader.set_enabled(self.db, name, True)
        await ctx.send(f"Plugin `{name}` enabled. Loading...")
        await plugin_loader.reload_plugins(self.bot, self.db, [name])

    @plugins.command(name="disable")
    async def plugins_disable(self, ctx, name: str):
        """Disable a plugin and unload it."""
        if name not in self._available():
            await ctx.send(f"Unknown plugin: `{name}`.")
            return
        await plugin_loader.unload_plugins(self.bot, self.db, [name])
        plugin_loader.set_enabled(self.db, name, False)
        await ctx.send(f"Plugin `{name}` disabled.")

    @plugins.command(name="reload")
    async def plugins_reload(self, ctx, name: str = None):
        """Reload all the plugins (or a single one)."""
        if name is not None and name not in self._available():
            await ctx.send(f"Unknown plugin: `{name}`.")
            return
        targets = [name] if name else None
        loaded = await plugin_loader.reload_plugins(self.bot, self.db, targets)
        if name:
            await ctx.send(f"Plugin `{name}` reloaded.")
        else:
            await ctx.send(f"Plugins reloaded: {', '.join(loaded) if loaded else 'none'}.")


def setup(bot, db):
    bot.add_cog(cmdplugins(bot, db))
