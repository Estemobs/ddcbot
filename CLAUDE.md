# Agent rules — DDCBot

Keep the context small: read only the section of `docs/architecture.md` you need.

## Stack
- English-first Discord bot (French as a translation), `discord.py` (`commands.Bot`, prefix `,`). Cogs in `cogs/` (`cmd<Name>` classes), registered in `main.py`.
- SQLite `data/ddcbot.sqlite3` via `data/db.py` (WAL, numbered migrations in `data/migrations/`); one `Database` injected into storage cogs.
- FastAPI dashboard in `web_dashboard/` on the same DB; Docker compose with a self-updating `updater` service.
- Design notes per feature (casino, shop, achievements, social alerts, tickets, i18n…): `docs/architecture.md`.

## Commands
```bash
python main.py                      # token: DDC_TOKEN env, else secrets.json (never committed)
docker compose up -d                # needs .env (DDC_TOKEN, PROJECT_DIR)
pytest -q                           # tests (unittest style, MagicMock bot + Database(":memory:"))
pytest -q tests/test_diagnostics_deep.py
flake8 . --count --select=E9,F63,F7,F82 --show-source --statistics   # blocking lint (CI)
python -m compileall -q .
```

## Rules that break the build if forgotten
- New admin-only command → `ADMIN_COMMANDS` in `admin.py` (single source of truth).
- New command → `EXPECTED_COMMANDS` in `cogs/diagnostics.py`; new table → `EXPECTED_TABLES`.
- Everything in English: command names, aliases, replies; French only in the i18n dicts (`tests/test_command_language.py`).
- Every dashboard setting also reachable from Discord via `settings_fields.py` (`tests/test_settings_fields.py`).
- New dashboard page → one entry in `GUILD_MODULES` (`web_dashboard/main.py`) + its i18n keys.
- No third-party API key, ever: keyless public endpoints only, otherwise do not build the feature.
- Casino games are data, not code; keep RTP ≤ 100% (`casino_engine.expected_value`).
- Engines (`casino_engine`, `shop_engine`, `achievements_engine`, `social_feeds`) import no discord.py.
- Version = deployed commit hash (`versioning.py`); no semver.
