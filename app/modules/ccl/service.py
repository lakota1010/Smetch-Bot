import asyncio
import hashlib
import json
import logging
import sqlite3
import time
import uuid

from app.access import Access
from app.errors import UserError
from app.modules.ccl.engine import get_historical_data
from app.modules.ccl.repository import ACTIVE
from app.modules.ccl.roster import auto_resolve, check_identity, parse_roster
from app.modules.ccl.spreadsheet_worker import SpreadsheetLoader


class Service(Access):
    def __init__(self, config, repository, workers, loader=None):
        super().__init__(config.guild_id, config.admin_roles)
        self.config, self.repo, self.workers = config, repository, workers
        self.loader = loader if loader is not None else SpreadsheetLoader()
        self.snapshots = {}
        self.loading_sessions = {}

    async def load_history(self):
        """Administrator reads use the same admission limit as generation."""
        return await self.loader.load(f"mapping:{uuid.uuid4().hex}", self.config)

    async def _load_session(self, s):
        # Registered before this read: cancellation either cancels this task or
        # is already visible in SQLite. Never start a load after a prior cancel.
        current = await self.db(self.repo.get, s["id"])
        if current["status"] != "loading" or current["version"] != s["version"]:
            raise UserError("This generation was canceled or superseded.")
        return await self.loader.load(s["id"], self.config)

    async def _cancel_load(self, sid):
        task = self.loading_sessions.get(sid)
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def close(self):
        tasks = list(self.loading_sessions.values())
        for task in tasks:
            task.cancel()
        await self.loader.close()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    def authorize(self, actor, level="organizer", session=None):
        super().authorize(actor, "member" if level == "organizer" else level)
        admin = bool(actor.roles & self.admin_roles)
        if level == "organizer" and not (admin or actor.roles & self.config.organizer_roles):
            raise UserError("A configured league organizer role is required.")
        if session and (session["guild"] != actor.guild or (session["owner"] != actor.user and not admin)):
            raise UserError("Only the initiating organizer or a bot administrator can control this session.")

    async def db(self, method, *args):
        try:
            return await asyncio.to_thread(method, *args)
        except sqlite3.Error as exc:
            logging.getLogger(__name__).error(
                "Database operation %s failed: %s code=%s",
                method.__name__,
                type(exc).__name__,
                getattr(exc, "sqlite_errorcode", None),
            )
            raise UserError(
                "Database operation failed. Retry shortly; if it persists, ask an administrator to check storage, locking and backups."
            ) from None

    async def checked(self, actor, sid):
        self.authorize(actor)
        await self.db(self.repo.expire)
        s = await self.db(self.repo.get, sid)
        self.authorize(actor, session=s)
        return s

    async def start(self, actor, channel, week, trials, text):
        self.authorize(actor)
        if isinstance(week, bool) or not isinstance(week, int) or not 1 <= week <= 10000:
            raise UserError("Week must be a positive integer at most 10000.")
        if (
            isinstance(trials, bool)
            or not isinstance(trials, int)
            or not 1 <= trials <= self.config.max_trials
        ):
            raise UserError(f"Trials must be between 1 and {self.config.max_trials:,}.")
        roster = parse_roster(text, self.config)
        await self.db(self.repo.expire)
        s = await self.db(
            self.repo.create,
            actor.guild,
            channel,
            actor.user,
            week,
            roster,
            trials,
            self.config.session_minutes,
        )
        loading = asyncio.create_task(self._load_session(s))
        self.loading_sessions[s["id"]] = loading
        try:
            df, names = await loading
            if week > 1 and df[df["Week"] < week].empty:
                raise UserError(
                    "No historical rows exist before this week. Verify the league week and spreadsheet."
                )
            mappings = await self.db(self.repo.mappings)
            resolved, reasons = auto_resolve(roster, mappings, names)

            def ready(s, c):
                s["data"].update(
                    resolved=resolved,
                    reasons=reasons,
                    historical_names=names,
                    auto_resolved=len(resolved),
                    spreadsheet_fetched=time.time(),
                    spreadsheet_sha256=hashlib.sha256(df.to_json().encode()).hexdigest(),
                )
                s["status"] = "resolving" if reasons else "confirming"

            result = await self.db(
                self.repo.change, s["id"], s["version"], ["loading"], actor.user, "spreadsheet_loaded", ready
            )
            self.snapshots[s["id"]] = df
            return result
        except BaseException:
            await self.fail(s, "loading")
            raise
        finally:
            self.loading_sessions.pop(s["id"], None)

    async def fail(self, s, stage):
        def failed(s, c):
            s["status"] = "failed"
            s["data"]["completed_at"] = time.time()

        try:
            await self.db(self.repo.change, s["id"], s["version"], [stage], 0, "session_failed", failed)
        except UserError:
            pass  # A cancellation/expiration/version change always wins.
        self.snapshots.pop(s["id"], None)

    async def resolve(self, actor, sid, version, incoming, target):
        await self.checked(actor, sid)

        def apply(s, c):
            d = s["data"]
            if incoming not in d["roster"] or incoming in d["resolved"]:
                raise UserError("This player has already been reviewed. Use the latest controls.")
            if target is not None and target not in d["historical_names"]:
                raise UserError("Select a name from this session’s historical spreadsheet.")
            check_identity(d["resolved"], incoming, target)
            self.repo.put_mapping(c, incoming, target)
            self.repo.audit(c, actor.user, "mapping_resolved", sid, {"input": incoming, "target": target})
            d["resolved"][incoming] = target
            d["reasons"].pop(incoming, None)
            if len(d["resolved"]) == len(d["roster"]):
                s["status"] = "confirming"

        return await self.db(
            self.repo.change, sid, version, ["resolving"], actor.user, "player_reviewed", apply
        )

    async def edit_resolution(self, actor, sid, version, incoming):
        await self.checked(actor, sid)

        def edit(s, c):
            if incoming not in s["data"]["roster"]:
                raise UserError("Choose a player in this roster.")
            s["data"]["resolved"].pop(incoming, None)
            s["data"]["reasons"][incoming] = "Organizer requested a correction."
            s["status"] = "resolving"

        return await self.db(
            self.repo.change,
            sid,
            version,
            ["resolving", "confirming"],
            actor.user,
            "resolution_reopened",
            edit,
        )

    @staticmethod
    def history_inputs(df, week, resolved):
        # Namespace all unrelated historical names. This prevents a new incoming
        # registration name from accidentally inheriting another person's history.
        transformed = df.copy()
        confirmed = {target for target in resolved.values() if target is not None}
        transformed["Player"] = transformed["Player"].map(lambda x: x if x in confirmed else "\0history:" + x)
        return get_historical_data(transformed, week, resolved)

    async def generate(self, actor, sid, version):
        await self.checked(actor, sid)

        def begin(s, c):
            d = s["data"]
            if len(d["resolved"]) != len(d["roster"]):
                raise UserError("Resolve all players first.")
            d["attempt"] += 1
            d["draft"] = None
            s["status"] = "running"
            c.execute(
                "INSERT INTO attempts VALUES (?,?,?,?)",
                (sid, d["attempt"], time.time(), json.dumps({"status": "started"})),
            )

        s = await self.db(
            self.repo.change, sid, version, ["confirming", "draft"], actor.user, "generation_requested", begin
        )
        try:
            df = self.snapshots.get(sid)
            if df is None:
                raise UserError("Spreadsheet snapshot is unavailable. Cancel and start a new session.")
            d = s["data"]
            counts, previous = await asyncio.to_thread(self.history_inputs, df, s["week"], d["resolved"])
            current = await self.db(self.repo.get, sid)
            if current["version"] != s["version"] or current["status"] != "running":
                raise UserError("This generation was canceled or superseded.")
            result = await self.workers.run(
                sid,
                (d["roster"], counts, previous, d["trials"], sum(x is None for x in d["resolved"].values())),
            )

            def done(s, c):
                s["status"] = "draft"
                s["data"]["draft"] = result
                s["data"]["completed_at"] = time.time()
                c.execute(
                    "UPDATE attempts SET result=? WHERE session_id=? AND number=?",
                    (json.dumps(result), sid, s["data"]["attempt"]),
                )

            return await self.db(
                self.repo.change, sid, s["version"], ["running"], actor.user, "draft_generated", done
            )
        except BaseException:
            await self.fail(s, "running")
            raise

    async def cancel(self, actor, sid, version):
        await self.checked(actor, sid)

        def cancel(s, c):
            s["status"] = "canceled"
            s["data"]["canceled_at"] = time.time()
            s["data"]["completed_at"] = time.time()

        result = await self.db(
            self.repo.change,
            sid,
            version,
            [x for x in ACTIVE if x != "publishing"],
            actor.user,
            "session_canceled",
            cancel,
        )
        self.workers.cancel(sid)
        await self._cancel_load(sid)
        self.snapshots.pop(sid, None)
        return result

    async def publish(self, actor, sid, version, send):
        await self.checked(actor, sid)

        def reserve(s, c):
            if not s["data"]["draft"]:
                raise UserError("Generate a draft before publishing.")
            try:
                c.execute("INSERT INTO publications VALUES (?,?,?,NULL)", (s["guild"], s["week"], sid))
            except sqlite3.IntegrityError:
                raise UserError(
                    "This week already has a publication reservation. Ask an administrator to inspect history."
                ) from None
            s["status"] = "publishing"
            s["data"]["publication_channel_id"] = self.config.channel_id

        s = await self.db(
            self.repo.change, sid, version, ["draft"], actor.user, "publication_reserved", reserve
        )
        try:
            message_id = await send(s)
        except asyncio.CancelledError:
            await self._mark_publication_unknown(actor, s)
            raise
        except Exception:
            await self._mark_publication_unknown(actor, s)
            raise UserError(
                f"Publication could not be confirmed for session {sid}. Do not retry blindly. "
                "An administrator must inspect the announcement channel and use /pods reconcile."
            ) from None

        try:
            return await self._complete_publication(actor, s, message_id, "pods_published", ["publishing"])
        except asyncio.CancelledError:
            await self._mark_publication_unknown(actor, s)
            raise
        except UserError:
            await self._mark_publication_unknown(actor, s)
            raise UserError(
                f"Discord accepted message {message_id}, but its publication record could not be confirmed. "
                f"Do not publish again. After database access is restored, an administrator can use "
                f"/pods reconcile session_id:{sid} message_id:{message_id}."
            ) from None

    async def _mark_publication_unknown(self, actor, s):
        """Best effort only: a database outage must not hide the Discord receipt/error."""

        def unknown(s, c):
            s["status"] = "publication_unknown"

        try:
            await self.db(
                self.repo.change,
                s["id"],
                s["version"],
                ["publishing"],
                actor.user,
                "publication_uncertain",
                unknown,
            )
        except UserError:
            # Keep the reservation. A verified receipt can repair 'publishing'
            # once storage recovers. A newer state must never be downgraded.
            logging.getLogger(__name__).warning(
                "Could not mark publication uncertain for session %s; reservation unchanged", s["id"]
            )
        self.snapshots.pop(s["id"], None)

    async def _complete_publication(self, actor, s, message_id, action, states):
        """Persist a receipt without sending. Repeating the same receipt is safe."""
        sid = s["id"]

        def finish(s, c):
            s["status"] = "published"
            s["data"].update(publication_message_id=message_id, published_at=time.time())
            c.execute("UPDATE publications SET message_id=? WHERE session_id=?", (message_id, sid))

        try:
            result = await self.db(self.repo.change, sid, s["version"], states, actor.user, action, finish)
        except UserError:
            # A reconciler or the original commit may already have completed.
            # Accept only this exact receipt; never replace another publication.
            result = await self.db(self.repo.get, sid)
            if result["status"] != "published" or result["data"].get("publication_message_id") != message_id:
                raise
        self.snapshots.pop(sid, None)
        return result

    async def reconcile(self, actor, sid, message_id):
        self.authorize(actor, "admin")
        s = await self.checked(actor, sid)

        # The Discord command verifies the message's channel, bot author and
        # session/generation footer before passing its receipt to this service.
        return await self._complete_publication(
            actor, s, message_id, "publication_reconciled", ["publishing", "publication_unknown"]
        )

    async def release_publication(self, actor, sid, version):
        self.authorize(actor, "admin")
        await self.checked(actor, sid)

        def release(s, c):
            c.execute("DELETE FROM publications WHERE session_id=? AND message_id IS NULL", (sid,))
            s["status"] = "failed"
            s["data"]["completed_at"] = time.time()

        return await self.db(
            self.repo.change,
            sid,
            version,
            ["publication_unknown"],
            actor.user,
            "publication_manually_released",
            release,
        )

    async def sweep(self):
        await self.db(self.repo.expire)
        for sid in set(self.snapshots) | set(self.loading_sessions):
            s = await self.db(self.repo.get, sid)
            if s["status"] not in ACTIVE:
                self.workers.cancel(sid)
                await self._cancel_load(sid)
                self.snapshots.pop(sid, None)
