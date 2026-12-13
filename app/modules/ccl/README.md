# Competitive Commander League

CCL is an optional Smetch Bot module. Both `/pods` and `/players` belong to it. This folder owns the pairing engine, command handlers, private roster workflow, player mappings, spreadsheet processing, SQLite storage, background tasks and backup tools.

## Enable CCL

Start with the [host setup](../../../README.md#run-in-a-development-server). For direct Python installs, run `python -m pip install -r app/modules/ccl/requirements.txt` from the repository root. The supplied Docker image already includes those dependencies.

Set these values in the host's private `.env`. Replace the placeholders before starting the bot. These are additions to the bot token and guild ID.

```dotenv
CCL_ENABLED=true
DISCORD_ADMIN_ROLE_IDS=
DISCORD_ORGANIZER_ROLE_IDS=
DISCORD_PODS_CHANNEL_ID=
SPREADSHEET_URL=
SPREADSHEET_SHEET_NAME=Data Entry
DATABASE_PATH=./data/player_names.db
CCL_SEED_PATH=
```

- Configure at least one bot administrator role and a normal announcement text channel. Organizer and administrator IDs are comma-separated. Administrators can run generation without an organizer role. Give the bot View Channel, Send Messages, Embed Links, Attach Files and Read Message History in the announcement channel.
- Provide an HTTPS XLSX export reachable by the bot without a login. The first three columns must be `Week`, `Pod ID` and `Player` or `Player Name`. Keep the URL in private configuration. A load gets one total deadline for process startup, download, parsing and transfer. The shared loader stops on cancellation, timeout or shutdown.
- For a new league, leave `CCL_SEED_PATH` blank to start with empty mappings. A private SQLite seed can supply `player_names(normalized_name, input_name, spreadsheet_name, pending)`. It is opened read-only and imported only if no player table exists. Never point the writable database at the seed.
- For an existing installation, back up first. Preserve the runtime database and set the previously used spreadsheet URL explicitly. An existing `DISCORD_PODS_CHANNEL_ID` enables CCL when `CCL_ENABLED` is absent. Explicit `false` disables both groups and all league resources. An invalid enabled configuration stops startup before guild sync.
- Compose uses `/app/data/player_names.db` in the `league-data` volume. Changing the checkout directory can change Compose's project name. Reuse the original project name and volume when migrating. For a fresh seeded install, mount the private seed read-only and use its container path. Do not build it into an image.

## Commands

| Who | Commands |
| --- | --- |
| Members | `/pods help`, `/pods last`, `/pods history [week]` for official results |
| Organizers and admins | `/pods generate week [trials] [roster]`, `/pods stats [session_id]`, and expanded history |
| Session owner or admin | `/pods status`, `/pods cancel`, identity review, draft controls and publication |
| Admins | `/pods reconcile session_id message_id`, `/pods release session_id`, and `/players lookup`, `map`, `pending`, `remove`, `export`, `stats`, `audit` |

Use a UTF-8 text roster or paste one registration name per line. Review unknown, pending or conflicting identities. Confirm the roster to generate a private draft. You can regenerate, inspect statistics and export results before publishing. The optimizer minimizes the worst individual overlap first, then the total. Prior meetings contribute their count squared, plus 10 for meeting last week. Only earlier weeks count.

Run one bot instance per database. A guild has one active session and one official publication per week. A restart interrupts unfinished sessions. Published results and saved mappings survive. If sending an announcement has an uncertain outcome, check the channel before doing anything else. Use `/pods reconcile` with the existing bot message ID to finish recording it. Only release the reservation after confirming that no announcement exists. Never resend automatically.

## Operations

Defaults are `DEFAULT_TRIALS=100000`, `MAX_TRIALS=1000000`, `MAX_PLAYERS=100`, `MAX_CONCURRENT_GENERATIONS=1`, `WORKER_TIMEOUT_SECONDS=120`, `SESSION_TIMEOUT_MINUTES=30`, `SPREADSHEET_TIMEOUT_SECONDS=60` and `DISPLAY_HISTORICAL_NAMES=false`. The previous-week penalty stays fixed at 10.

Run `python -m app.modules.ccl.backup backups/league.db --source data/player_names.db` with a fresh output path. For Compose, run the backup inside the container against the mounted volume and copy it to protected storage. Stop the bot before restoring. Verify announcements against restored records before resuming. Avoid `docker compose down -v` because it removes persistent data.

Run `python -m pytest -q tests/ccl` for offline regression tests and `python -m app.modules.ccl.benchmark` for synthetic timing measurements. The tests use temporary databases and mocked Discord and spreadsheet interactions.
