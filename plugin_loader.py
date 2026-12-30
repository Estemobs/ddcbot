"""Plugin/extension loader for DDCBot.

A plugin is a folder under `plugins/<name>/` that contains a `plugin.py`
module exposing `setup(bot, db)` (required) and optionally
`teardown(bot, db)`. Metadata (name, version) can be given in a
`manifest.json` file in the plugin folder.

Enabled/disabled plugins are tracked in the `plugins` table.
By default, a plugin that is not listed there counts as enabled.
"""

import importlib
import importlib.util
import inspect
import json
import os
import sys

PLUGINS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "plugins")

_loaded_cogs = {}


def discover_plugins():
    """List the names of the plugins available in the plugins/ folder."""
    if not os.path.isdir(PLUGINS_DIR):
        return []
    return sorted(
        name for name in os.listdir(PLUGINS_DIR)
        if os.path.isdir(os.path.join(PLUGINS_DIR, name))
        and not name.startswith("_")
        and not name.startswith(".")
    )


def _plugin_dir(name):
    return os.path.join(PLUGINS_DIR, name)


def plugin_metadata(name):
    """Return the metadata of a plugin (manifest.json + defaults)."""
    metadata = {"name": name, "version": "0.0.0"}
    manifest = os.path.join(_plugin_dir(name), "manifest.json")
    if os.path.exists(manifest):
        try:
            with open(manifest) as f:
                data = json.load(f)
            if isinstance(data, dict):
                metadata.update(data)
        except (json.JSONDecodeError, OSError):
            pass
    return metadata


def get_enabled(db):
    """Return {plugin_name: bool} from the plugins table ({} if missing)."""
    try:
        rows = db.fetchall("SELECT name, enabled FROM plugins")
        return {row["name"]: bool(row["enabled"]) for row in rows}
    except Exception:
        return {}


def is_enabled(db, name):
    """A plugin that is not listed counts as enabled by default."""
    return get_enabled(db).get(name, True)


def set_enabled(db, name, enabled):
    """Enable/disable a plugin in the plugins table."""
    db.execute(
        "INSERT INTO plugins (name, enabled, installed_at) VALUES (?, ?, datetime('now')) "
        "ON CONFLICT(name) DO UPDATE SET enabled = excluded.enabled",
        (name, int(bool(enabled))),
    )


async def load_plugins(bot, db):
    """Load the enabled plugins. Return the list of the loaded plugins."""
    loaded = []
    for name in discover_plugins():
        if not is_enabled(db, name):
            continue
        module_name = f"plugins.{name}.plugin"
        if module_name in sys.modules:
            loaded.append(name)
            continue
        plugin_file = os.path.join(_plugin_dir(name), "plugin.py")
        if not os.path.exists(plugin_file):
            continue
        try:
            spec = importlib.util.spec_from_file_location(module_name, plugin_file)
            if spec is None or spec.loader is None:
                continue
            module = importlib.util.module_from_spec(spec)
            sys.modules[module_name] = module
            spec.loader.exec_module(module)
            setup = getattr(module, "setup", None)
            if not callable(setup):
                continue
            before = set(bot.cogs.keys())
            result = setup(bot, db)
            if inspect.isawaitable(result):
                await result
            _loaded_cogs[name] = set(bot.cogs.keys()) - before
            loaded.append(name)
            print(f"[PLUGINS] Plugin charge: {name}")
        except Exception as exc:
            print(f"[PLUGINS] Failed to load '{name}': {exc}")
    return loaded


async def unload_plugins(bot, db, names=None):
    """Unload the plugins (by default all those currently loaded)."""
    for name in names or list(_loaded_cogs):
        module = sys.modules.get(f"plugins.{name}.plugin")
        if module is None:
            _loaded_cogs.pop(name, None)
            continue
        teardown = getattr(module, "teardown", None)
        try:
            if callable(teardown):
                result = teardown(bot, db)
                if inspect.isawaitable(result):
                    await result
            for cog_name in _loaded_cogs.get(name, ()):
                if bot.get_cog(cog_name) is not None:
                    await bot.remove_cog(cog_name)
            del sys.modules[f"plugins.{name}.plugin"]
        except Exception as exc:
            print(f"[PLUGINS] Failed to unload '{name}': {exc}")
        _loaded_cogs.pop(name, None)
        print(f"[PLUGINS] Plugin decharge: {name}")


async def reload_plugins(bot, db, names=None):
    """Reload the given plugins (or all of them if names is None)."""
    targets = names or list(_loaded_cogs)
    await unload_plugins(bot, db, targets)
    return await load_plugins(bot, db)
