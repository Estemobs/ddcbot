# Fork of the Estemobs/ddcbot repository

# DDCBot 🤖

[![Tests](https://github.com/Estemobs/ddcbot/actions/workflows/tests.yml/badge.svg)](https://github.com/Estemobs/ddcbot/actions/workflows/tests.yml)
[![License GPL-3.0](https://img.shields.io/badge/license-GPL--3.0-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](requirements.txt)
[![discord.py](https://img.shields.io/badge/discord.py-2.7.1-5865F2.svg)](https://github.com/Rapptz/discord.py)

All-in-one Discord bot: moderation, economy/work, mini-games, RSS notifications, logs, notes/tags, AI assistant, AI auto-moderation, support tickets, webhooks, lockdown mode and self-diagnostic — all driven by one-click admin panels or a web dashboard.

<p align="center">
  <img src="docs/images/panel-preview.png" alt="Preview of the DDCBot moderation panel" width="720">
</p>

## Contents

- [Features](#features)
- [Web dashboard](#web-dashboard)
- [Quick start with Docker (recommended)](#quick-start-with-docker-recommended)
- [Auto-update](#auto-update)
- [Manual installation (venv)](#manual-installation-venv)
- [Configuration](#configuration)
- [Commands](#commands)
- [Development](#development)
- [Project status](#project-status)
- [License](#license)

## Features

| Module | Description |
|---|---|
| 🛡️ **Moderation** | warnings, sanctions, channel locking, `,modpanel` panel |
| 💰 **Economy** | balances, leaderboard, transfers, `,transactions` history, `,ecopanel` panel |
| 💼 **Work & income** | `,work` (configured per server), income linked to roles, `,incomepanel` panel |
| 🎮 **Mini-games & loot** | shop, prizes, quests, giveaways by reaction, `,gamepanel` panel |
| 📰 **RSS notifications** | follows episode/anime releases with `,subscribe` (aiohttp + HTTPS) |
| 📝 **Notes & tags** | text notes per server (`,addtag`, `,tag`, ...) |
| 🧠 **AI assistant** | answers and OCR with `g4f` / `easyocr`, rate limit per user |
| 📋 **Logs** | log channels and categories configurable per server, `,logspanel` panel |
| 🌐 **Translation** | `/translate` (ephemeral, only visible to its author), `,lang`/`,guildlang` languages (fr/en) |
| 🎭 **Reaction roles** | assigns a role by reaction (`reactrole`) |
| 📈 **Leveling** | XP per message, `,rank`, `,levels`, `,xpconfig` configuration |
| 👋 **Welcome** | welcome/leave messages with placeholders `,setwelcome`/`,setleave` |
| 🚫 **Auto-mod** | filter of banned words (`,automod`, `,badword`) |
| ⏰ **Reminders** | `,rmd` kept in the database, `,reminders`, `,rmcancel` |
| 🩺 **Self-diagnostic** | `,selftest` checks commands, cogs, modules and SQLite tables |
| 🔄 **Automatic changelog** | announces the bot updates in a Discord channel |
| 🛡️ **AI moderation** | smart moderation with AI (g4f), detection of toxic content, automatic actions `,aimod` |
| 🎫 **Tickets** | support ticket system with private channels and archiving `,ticket`, `,closeticket` |
| 🔗 **Webhooks** | automatic notifications to Discord webhooks for joins/bans/warnings `,webhookset` |
| 🔒 **Lockdown** | emergency mode: quickly locks all the channels `,lockdown`, `,unlockdown` |

<p align="center">
  <img src="docs/images/selftest-preview.png" alt="Example of the output of ,selftest" width="600">
</p>

The bot answers in English by default. The messages listed in `cogs/i18n.py` and the web dashboard are also available in French: `,guildlang fr` for a server, `,lang fr` for yourself.

## Web dashboard

DDCBot includes an admin web dashboard built with FastAPI, used from a browser. It manages all the configurations of the bot without going through Discord.

### Dashboard features

- **Home**: global statistics (servers, accounts, transactions, warnings)
- **Economy**: configuration, balances, add/remove money, transaction history
- **Moderation**: warning configuration, auto-timeout, reset per user
- **Leveling**: XP/cooldown configuration, leaderboard, reset
- **Welcome/Leave**: welcome/leave messages with placeholders
- **AutoMod**: activation, management of the banned words
- **Logs**: configuration of the channels and categories
- **Notes**: full CRUD of the notes
- **Transactions**: global history
- **Reminders**: pending reminders
- **Giveaways**: running and ended
- **JSON API**: `/api/guilds`, `/api/guild/{id}/economy`, `/api/stats`

### Starting the dashboard

The dashboard starts automatically with Docker (`dashboard` service). To start it by hand:

```bash
python -m web_dashboard.main
```

### Authentication (required)

The dashboard gives control over the whole configuration of the bot: it **refuses to serve
the pages (HTTP 503) as long as `DASHBOARD_TOKEN` is not set** in `.env`.
Generate a long random token, for example:

```bash
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

- Login with a form (24 h session cookie) or with the `X-API-Key` header
  (`DASHBOARD_TOKEN` or `DASHBOARD_API_KEY`) for the JSON API.
- For a strictly local use without a password: `DASHBOARD_ALLOW_NO_AUTH=1`.

The dashboard is available at `http://<IP>:<DASHBOARD_PORT>` (`http://localhost:8080` by default).

### Dashboard configuration

In the `.env` file:

```dotenv
DASHBOARD_HOST=0.0.0.0    # Listening address (0.0.0.0 = all the interfaces)
DASHBOARD_PORT=8080        # Port of the dashboard
```

## Quick start with Docker (recommended)

Requirements: [Docker](https://docs.docker.com/get-docker/) and the Compose plugin (`docker compose version`).

```bash
git clone https://github.com/Estemobs/ddcbot.git
cd ddcbot
cp .env.example .env
```

Edit `.env` and fill in at least:

```dotenv
DDC_TOKEN=your_discord_token
PROJECT_DIR=/absolute/path/to/ddcbot   # e.g. /home/you/ddcbot
```

> `PROJECT_DIR` must be the **absolute path on the host machine** to this cloned folder: the auto-update service drives the Docker daemon of the host through `docker.sock`, so it needs the real host path to mount the volumes correctly.

Then start everything:

```bash
docker compose up -d
```

Three services start:

- `ddcbot`: the bot itself
- `dashboard`: the admin web dashboard (port configurable with `DASHBOARD_PORT`)
- `updater`: watches the Git repository and redeploys the bot automatically as soon as a new commit is pushed (see below)

Follow the logs:

```bash
docker compose logs -f ddcbot
```

## Auto-update

The `updater` service (defined in [docker-compose.yml](docker-compose.yml) and [docker/updater](docker/updater)):

1. checks every `CHECK_INTERVAL` seconds (60s by default) whether the `GIT_BRANCH` branch (`master` by default) moved forward on GitHub;
2. if so: `git pull`, rebuilds the `ddcbot` image and restarts it (`docker compose up -d ddcbot`);
3. at startup, the bot compares the current commit with the last announced one and automatically posts a summary of the changes (`git log`) in the Discord channel set by `CHANGELOG_CHANNEL_ID` (optional — leave it empty to turn the Discord announcement off, the `,changelog` command stays available).

No public webhook is needed: the remote repository is polled, which works even when self-hosting behind a NAT.

## Manual installation (venv)

For local development without Docker:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
# optional: dependencies of the web dashboard
pip install -r requirements-dashboard.txt
```

Token configuration — two equivalent options:

- `DDC_TOKEN` environment variable (used first); or
- `secrets.json` file at the root of the project:

```json
{
  "ddc_token": "YOUR_DISCORD_TOKEN"
}
```

Start:

```bash
python main.py
```

## Configuration

| File / variable | Role |
|---|---|
| `DDC_TOKEN` (env) or `secrets.json` | Token of the Discord bot |
| `CHANGELOG_CHANNEL_ID` (env) | Channel where the automatic changelog is posted (optional) |
| `DASHBOARD_HOST`, `DASHBOARD_PORT` (env) | Address and port of the web dashboard (optional) |
| `PROJECT_DIR`, `GIT_BRANCH`, `CHECK_INTERVAL` (env) | Only used by `docker-compose.yml` / the `updater` service |
| `permission_config`, `moderation_config`, `economy_config`, `logs_config`, `ai_moderation_config`, `ticket_config`, `webhook_config`, `lockdown_config`, ... tables | Configuration per server, managed with the `,*panel` panels |

All the data of the bot lives in a single **SQLite** database, `data/ddcbot.sqlite3`, created automatically at the first start (schema defined in [data/migrations/0001_initial.sql](data/migrations/0001_initial.sql)). This file is deliberately kept out of the repository (`.gitignore`): it contains real Discord server/channel ids and real balances, and must never be committed, so that a `git reset`/`git pull` cannot overwrite the real data of a server.

## Commands

Full and up-to-date list in Discord with `,help`. To check that all the required commands and files are in place: `,selftest` (or `,selftest deep` for a thorough check). `,version` shows the hash of the deployed commit; `,changelog` shows the latest commits.

## Versioning

The only version number of the bot is the **commit hash** of the deployed branch (HEAD). It is shown in Discord with `,version` (and in the footer of `,help` / `,changelog`), and matches exactly the commit visible on the GitHub mirror (`git rev-parse HEAD`). No version file is maintained by hand.

## Development

```bash
flake8 . --count --select=E9,F63,F7,F82 --show-source --statistics   # blocking errors (CI)
python -m compileall -q .                                            # syntax check
pytest -q                                                             # test suite
```

The cogs live in [cogs/](cogs/) and the SQLite database / its migrations in [data/](data/); `main.py` stays at the root. See [docs/architecture.md](docs/architecture.md) for the details of the architecture (cogs, SQLite persistence, admin gate, diagnostics).

## Project status

Current version — the modules described above are delivered.
No open feature ticket; dependency updates are automated by Renovate.
As explained in Versioning, the deployed version is identified by the commit hash.

## License

This project is under the [GNU General Public License v3.0](https://www.gnu.org/licenses/gpl-3.0.html) (GPL-3.0): you can use, modify and redistribute it freely, provided that any modified or distributed version stays under GPL-3.0 with the source code. See the [LICENSE](LICENSE) file for more details.
