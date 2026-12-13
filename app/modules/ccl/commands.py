import json

import discord
from discord import app_commands

from app.errors import UserError
from app.framework import CommandGroup
from app.modules.ccl.engine import normalize_name
from app.modules.ccl.presentation import assignment_payload, stats_payload
from app.modules.ccl.roster import decode_attachment, validate_name
from app.modules.ccl.ui import Actions, TextModal, recovery_hint, show_session
from app.ui import actor, reply, safe, text_file

HELP = """**Smetch Rat — Competitive Commander League**
`/pods generate week trials roster` starts a private workflow. Upload a UTF-8 .txt roster or paste it into the modal: one registration name per line, in its original order. Tabs, spaces and multi-part names work. At least three unique players are required.
Saved identities are verified against a freshly downloaded spreadsheet. Review unknown, pending or stale mappings; search or page through all historical names, select a match, or mark a player new. New players are reviewed again next time. Correct mappings before confirming the roster.
Generation tests randomized assignments, minimizing maximum individual overlap first, then total overlap. Repeated meetings cost the square of their count, plus 10 for last week. Four-player pods are preferred under the original size rules.
Drafts are private. **Publish Pods** makes a draft official; **Regenerate** requires explicit confirmation and records another attempt. Stats and exports are separate controls.
`/pods status` refreshes controls; `/pods cancel` stops your session; `/pods stats` shows details; `/pods history` lists recent sessions; `/pods last` retrieves official assignments.
Members: help, last, published history. Configured organizer roles: generation, own-session controls and stats. Configured admin roles: all sessions, `/players` mappings/exports/audit, publication recovery. Role names and Discord Administrator permission alone do not grant access.
Controls expire after ten minutes; use `/pods status`. Sessions expire after the configured time. Restarts interrupt drafts; begin a new session."""


class LeagueGroup(CommandGroup):
    category = "Competitive Commander League"
    levels = ("member", "organizer", "admin")

    def __init__(self, service):
        super().__init__(service)
        self.svc = service


class Pods(LeagueGroup, name="pods", description="Competitive Commander League pods"):
    default_access = "organizer"
    error_hint = staticmethod(recovery_hint)

    @app_commands.command(
        name="generate", description="Generate optimized pods from a pasted or attached roster"
    )
    async def generate(
        self,
        i: discord.Interaction,
        week: app_commands.Range[int, 1, 10000],
        trials: app_commands.Range[int, 1] | None = None,
        roster: discord.Attachment | None = None,
    ):
        self.svc.authorize(actor(i))
        trials = trials if trials is not None else self.svc.config.default_trials
        if trials > self.svc.config.max_trials:
            raise UserError(f"Maximum trials: {self.svc.config.max_trials:,}.")

        async def submit(i, text):
            s = await self.svc.start(actor(i), i.channel_id, week, trials, text)
            await show_session(i, self.svc, s)

        if roster is None:
            await i.response.send_modal(
                TextModal(
                    "CCL player roster",
                    "One registration name per line",
                    submit,
                    paragraph=True,
                    max_length=4000,
                )
            )
        else:
            await i.response.defer(ephemeral=True, thinking=True)
            decode_attachment(roster.filename, roster.size, b"", self.svc.config)
            text = decode_attachment(roster.filename, roster.size, await roster.read(), self.svc.config)
            await submit(i, text)

    @app_commands.command(
        name="help",
        description="Commands, roster format, workflow and permissions",
        extras={"access": "member"},
    )
    async def help(self, i: discord.Interaction):
        self.svc.authorize(actor(i), "member")
        await reply(i, embed=discord.Embed(title="CCL bot help", description=HELP))

    @app_commands.command(name="status", description="Current session and fresh controls")
    async def status(self, i: discord.Interaction):
        self.svc.authorize(actor(i))
        await i.response.defer(ephemeral=True, thinking=True)
        s = await self.svc.db(self.svc.repo.current, i.guild_id)
        if not s:
            await reply(i, content="No generation session exists yet.")
            return
        self.svc.authorize(actor(i), session=s)
        await show_session(i, self.svc, s)

    @app_commands.command(
        name="cancel", description="Cancel your active session; administrators can cancel any session"
    )
    async def cancel(self, i: discord.Interaction):
        self.svc.authorize(actor(i))
        await i.response.defer(ephemeral=True, thinking=True)
        s = await self.svc.db(self.svc.repo.current, i.guild_id)
        if not s:
            raise UserError("No session to cancel.")
        await self.svc.cancel(actor(i), s["id"], s["version"])
        await reply(i, content="Session canceled. Its worker cannot publish results.")

    @app_commands.command(
        name="history",
        description="Recent sessions or official publications, optionally filtered by week",
        extras={"access": "member"},
    )
    async def history(self, i: discord.Interaction, week: app_commands.Range[int, 1] | None = None):
        a = actor(i)
        self.svc.authorize(a, "member")
        await i.response.defer(ephemeral=True, thinking=True)
        member = not a.roles & (self.svc.config.organizer_roles | self.svc.config.admin_roles)
        rows = await self.svc.db(self.svc.repo.history, i.guild_id, week, member)
        lines = [
            f"Week {s['week']} | {s['status']} | {s['data']['attempt']} attempts | {s['id']}" for s in rows
        ]
        for index, s in enumerate(rows):
            if s["status"] == "published":
                channel = s["data"].get("publication_channel_id", self.svc.config.channel_id)
                lines[index] += (
                    f"\nhttps://discord.com/channels/{s['guild']}/{channel}/{s['data']['publication_message_id']}"
                )
        text = "\n".join(lines) or "No matching history."
        await reply(
            i,
            content=text[:1900],
            **({"file": text_file("session-history.txt", text)} if len(text) > 1900 else {}),
        )

    @app_commands.command(
        name="last", description="Retrieve the latest official assignments", extras={"access": "member"}
    )
    async def last(self, i: discord.Interaction):
        self.svc.authorize(actor(i), "member")
        await i.response.defer(ephemeral=True, thinking=True)
        rows = await self.svc.db(self.svc.repo.history, i.guild_id, None, True)
        if not rows:
            raise UserError("No official assignments have been published.")
        await reply(i, **assignment_payload(rows[0], self.svc.config.display_historical))

    @app_commands.command(
        name="stats", description="Detailed optimization statistics and generation attempts"
    )
    async def stats(self, i: discord.Interaction, session_id: str | None = None):
        self.svc.authorize(actor(i))
        await i.response.defer(ephemeral=True, thinking=True)
        s = (
            await self.svc.db(self.svc.repo.get, session_id)
            if session_id
            else await self.svc.db(self.svc.repo.current, i.guild_id)
        )
        if not s or s["guild"] != i.guild_id:
            raise UserError("No matching session.")
        attempts = await self.svc.db(self.svc.repo.attempts, s["id"])
        await reply(i, **stats_payload(s, attempts))

    @app_commands.command(
        name="reconcile",
        description="Admin: recover an uncertain publication using its existing message ID",
        extras={"access": "admin"},
    )
    async def reconcile(self, i: discord.Interaction, session_id: str, message_id: str):
        self.svc.authorize(actor(i), "admin")
        await i.response.defer(ephemeral=True, thinking=True)
        s = await self.svc.checked(actor(i), session_id)
        if not message_id.isdecimal():
            raise UserError("Provide the existing announcement message ID.")
        channel_id = s["data"].get("publication_channel_id", self.svc.config.channel_id)
        channel = i.client.get_channel(channel_id) or await i.client.fetch_channel(channel_id)
        message = await channel.fetch_message(int(message_id))
        marker = f"Session {s['id']} | Generation {s['data']['attempt']}"
        if message.author.id != i.client.user.id or not any(e.footer.text == marker for e in message.embeds):
            raise UserError("That message is not this bot’s announcement for this session.")
        await self.svc.reconcile(actor(i), session_id, message.id)
        await reply(i, content="Existing publication reconciled. No new message was sent.")

    @app_commands.command(
        name="release",
        description="Admin: release an uncertain publication only after checking the channel",
        extras={"access": "admin"},
    )
    async def release(self, i: discord.Interaction, session_id: str):
        self.svc.authorize(actor(i), "admin")
        await i.response.defer(ephemeral=True, thinking=True)
        s = await self.svc.checked(actor(i), session_id)
        view = Actions(self.svc, admin=True)

        async def confirm(i):
            await i.response.defer(ephemeral=True, thinking=True)
            await self.svc.release_publication(actor(i), session_id, s["version"])
            await reply(i, content="Reservation released and session closed. Start a new generation.")

        view.button("I verified no announcement exists", confirm, discord.ButtonStyle.danger)
        await reply(
            i,
            content="Inspect the announcement channel first. If this session was posted, use /pods reconcile. Release ONLY when no announcement exists; this manual override is audited.",
            view=view,
        )


class Players(LeagueGroup, name="players", description="Administrator player mapping tools"):
    @app_commands.command(name="lookup", description="Find registration or historical player mappings")
    async def lookup(self, i: discord.Interaction, name: str):
        await i.response.defer(ephemeral=True, thinking=True)
        key = normalize_name(name)
        rows = await self.svc.db(self.svc.repo.mappings)
        matches = [
            r
            for r in rows.values()
            if key in r["normalized_name"] or key in normalize_name(r["spreadsheet_name"] or "")
        ]
        text = "\n".join(
            f"{r['input_name']} -> {r['spreadsheet_name'] or '(new)'} | pending={r['pending']}"
            for r in matches
        )
        await reply(
            i,
            content=safe(text)[:1800] or "No matching mappings.",
            **({"file": text_file("lookup.txt", text)} if len(safe(text)) > 1800 else {}),
        )

    @app_commands.command(
        name="map", description="Save an exact historical identity, or mark an incoming player pending"
    )
    async def map(self, i: discord.Interaction, registration_name: str, historical_name: str | None = None):
        await i.response.defer(ephemeral=True, thinking=True)
        incoming = validate_name(registration_name)
        if historical_name is not None:
            _, names = await self.svc.load_history()
            if historical_name not in names:
                raise UserError(
                    "Historical name must exactly match the spreadsheet. Use /pods generation search to review identities interactively."
                )
        await self.svc.db(self.svc.repo.map, incoming, historical_name, i.user.id)
        await reply(
            i,
            content="Mapping saved and audited. Active session snapshots are unchanged; use Correct a roster mapping there if needed.",
        )

    @map.autocomplete("historical_name")
    async def historical_autocomplete(self, i: discord.Interaction, current: str):
        try:
            self.svc.authorize(actor(i), "admin")
        except UserError:
            return []
        names = set()
        for df in self.svc.snapshots.values():
            names.update(df["Player"].unique())
        return [
            app_commands.Choice(name=n[:100], value=n)
            for n in sorted(names, key=str.casefold)
            if normalize_name(current) in normalize_name(n)
        ][:25]

    @app_commands.command(name="pending", description="List pending mappings for review")
    async def pending(self, i: discord.Interaction):
        await i.response.defer(ephemeral=True, thinking=True)
        rows = await self.svc.db(self.svc.repo.mappings)
        text = "\n".join(r["input_name"] for r in rows.values() if r["pending"])
        await reply(
            i,
            content="Pending mappings are attached." if text else "No pending mappings.",
            **({"file": text_file("pending.txt", text)} if text else {}),
        )

    @app_commands.command(name="remove", description="Remove a registration mapping after confirmation")
    async def remove(self, i: discord.Interaction, registration_name: str):
        await i.response.defer(ephemeral=True, thinking=True)
        key = normalize_name(registration_name)
        rows = await self.svc.db(self.svc.repo.mappings)
        if key not in rows:
            raise UserError("No saved mapping for that registration name.")
        view = Actions(self.svc, admin=True)

        async def confirm(i):
            await i.response.defer(ephemeral=True, thinking=True)
            self.svc.authorize(actor(i), "admin")
            await self.svc.db(self.svc.repo.remove, key, rows[key], i.user.id)
            await reply(i, content="Mapping removed and audited.")

        view.button("Confirm removal", confirm, discord.ButtonStyle.danger)
        await reply(i, content=f"Remove mapping for {safe(rows[key]['input_name'])}?", view=view)

    @app_commands.command(name="export", description="Privately export all player mappings as CSV")
    async def export(self, i: discord.Interaction):
        await i.response.defer(ephemeral=True, thinking=True)
        csv = await self.svc.db(self.svc.repo.export_csv)
        await reply(i, file=text_file("player-mappings.csv", csv))

    @app_commands.command(name="stats", description="Saved, confirmed and pending mapping counts")
    async def stats(self, i: discord.Interaction):
        await i.response.defer(ephemeral=True, thinking=True)
        rows = await self.svc.db(self.svc.repo.mappings)
        pending = sum(bool(r["pending"]) for r in rows.values())
        await reply(i, content=f"Total: {len(rows)} | Confirmed: {len(rows) - pending} | Pending: {pending}")

    @app_commands.command(
        name="audit", description="Privately export the latest 200 administrative audit events"
    )
    async def audit(self, i: discord.Interaction):
        await i.response.defer(ephemeral=True, thinking=True)
        rows = await self.svc.db(self.svc.repo.audit_history)
        await reply(i, file=text_file("audit.json", json.dumps(rows, ensure_ascii=False, indent=2)))
