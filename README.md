# Smetch Bot

The Discord bot for the **Smetch Rat Social Club**. Members can build commands for the club, try them offline, and submit a pull request. Start with [your first command](CONTRIBUTING.md) or [fork the repository](https://github.com/lakota1010/Smetch-Bot/fork).

In Discord, run **`/help`** for a private directory of the commands available to your roles. Type a group name to narrow the list. New modules appear in the same directory after a maintainer reviews and deploys them.

## What runs

| Component | Purpose |
| --- | --- |
| [Smetch Bot](app/bot.py) | One Discord connection, one server, shared roles, module lifecycle and `/help`. |
| [Community modules](app/modules/__init__.py) | Register a new module here. The [hello example](examples/hello.py) is for development only. |
| [Competitive Commander League](app/modules/ccl/README.md) | Optional `/pods` and `/players` groups, roster matching, pairing, drafts, publication and recovery. |

## Try the bot offline

Use Python 3.12 in a virtual environment. Activate it with `source .venv/bin/activate` on Linux or macOS, or `.\.venv\Scripts\Activate.ps1` in PowerShell.

```sh
python -m venv .venv
# Activate the environment, then run
python -m pip install -r requirements-dev.txt
python -m pytest -q --ignore=tests/ccl
python -m ruff check .
python -m ruff format --check .
```

The core tests include the example module and need no Discord account, server, token or league data. For the full suite, also install `python -m pip install -r app/modules/ccl/requirements.txt` and run `python -m pytest -q`. The league tests use only synthetic fixtures.

## Run in a development server

1. Create a separate development application in the [Discord Developer Portal](https://discord.com/developers/applications). Use a guild installation with `bot` and `applications.commands`. Grant access to the test channel, Send Messages, Embed Links and Attach Files. Leave privileged intents off.
2. Copy `.env.example` to `.env`. Set the bot token and guild ID privately. Set `DISCORD_ADMIN_ROLE_IDS` to comma-separated role IDs if your commands use bot-admin access. The club host needs no organizer roles, spreadsheet, channel ID or database.
3. Run `python -m app.main` from the project root, or `docker compose up -d --build` for the bundled image. Startup connects to Discord and replaces this application's guild commands with the registered set. Test in a separate guild and application. No inbound port is required.
4. Try `/help`. With no feature groups enabled, it shows the contribution link. Follow the [CCL setup guide](app/modules/ccl/README.md) to enable league features.

## Maintenance

See the [architecture](docs/ARCHITECTURE.md), [roadmap](ROADMAP.md) and [backlog](BACKLOG.md). This repository contains source and offline tests. Merging a PR does not deploy the bot. Keep production secrets, spreadsheets, real rosters, databases and backups outside Git.
