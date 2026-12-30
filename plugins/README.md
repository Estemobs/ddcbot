# DDCBot plugins

Plugins are extensions loaded at startup in addition to the cogs of the
bot.

## Structure

A plugin is a folder in `plugins/` that contains at least a `plugin.py`
module:

```
plugins/
  my_plugin/
    plugin.py        # required
    manifest.json    # optional (name, version, description)
    ...
```

`plugin.py` must expose:

- `setup(bot, db)` — required. Registers the cogs: `bot.add_cog(...)`
  (can be asynchronous).
- `teardown(bot, db)` — optional. Cleanup (the cogs added by the plugin
  are removed automatically).

Minimal example:

```python
from discord.ext import commands


class MyCog(commands.Cog):
    @commands.command()
    async def ping(self, ctx):
        await ctx.send("pong!")


def setup(bot, db):
    bot.add_cog(MyCog(bot, db))
```

`manifest.json` (optional):

```json
{
  "name": "my_plugin",
  "version": "1.0.0",
  "description": "Short description"
}
```

## Management

- `,plugins list` — lists the plugins and their status (admin).
- `,plugins enable <name>` — enables and loads a plugin (admin).
- `,plugins disable <name>` — disables and unloads a plugin (admin).
- `,plugins reload [name]` — reloads all the plugins or a single one (admin).

The state (enabled/disabled) is kept in the `plugins` table. A plugin that is
not listed there is enabled by default at startup.

Note: if a plugin adds Discord commands, they end up in the registry of the
bot; manage them with `,plugins` / `,selftest`, but `EXPECTED_COMMANDS`
(selftest) does not expect them and will not report an error for additional
commands.
