# How Smetch Bot loads modules

## Decision 001 — One host with explicitly registered modules

Smetch Bot owns a Discord client, the guild command tree, shared member and administrator checks, private replies, and the command directory. A feature owns its command groups, optional settings, resources and domain rules. The host can run with an empty module list.

1. `app/main.py` loads the environment. The host reads the token, guild ID, optional administrator roles and log level. A module receives an `Access` object containing only the guild and bot administrator role IDs.
2. `app/bot.py` calls each reviewed module's `setup(access, resources)` in [registry order](../app/modules/__init__.py). A module returns its command groups or an empty list if disabled. Keep optional imports inside setup after the enablement check.
3. `app/framework.py` registers the groups and `/help` on the configured guild. Invalid access levels or duplicate group names stop startup before sync. The host syncs once after every setup succeeds. No global commands are registered.
4. The directory reads command names, descriptions, required options and roles from the same group objects that handle requests. Group autocomplete checks access independently. Ownership, workflow state and Discord channel restrictions can still limit an action.
5. An `AsyncExitStack` runs cleanup callbacks in reverse order on shutdown or failed startup, including a failed sync. Register cleanup as soon as a resource is acquired.

Explicit registration makes the code loaded by the bot visible in each PR. Contributions are ordinary trusted Python after review. The registry does not fetch code from GitHub or load arbitrary files at runtime. It provides organizational separation, not a security sandbox.

The [CCL module](../app/modules/ccl/README.md) adds its own organizer role, database, worker processes and session expiry task. The host does not use any of those resources. CCL tests live in `tests/ccl` so contributors can run the rest independently.
