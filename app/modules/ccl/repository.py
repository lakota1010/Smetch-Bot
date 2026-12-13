"""SQLite transactions. Call through asyncio.to_thread from async code."""

import csv
import io
import json
import sqlite3
import time
import uuid
from contextlib import contextmanager

from app.errors import UserError
from app.modules.ccl.engine import normalize_name

ACTIVE = ("loading", "resolving", "confirming", "running", "draft", "publishing")


class Repository:
    def __init__(self, path, seed):
        self.path, self.seed = path, seed

    @contextmanager
    def connect(self):
        con = sqlite3.connect(self.path, timeout=5)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys=ON")
        try:
            with con:
                yield con
        finally:
            con.close()

    def initialize(self):
        if self.seed is not None and self.path.resolve() == self.seed.resolve():
            raise UserError("Runtime database must not point to the immutable seed database.")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as c:
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("BEGIN IMMEDIATE")
            if c.execute("PRAGMA user_version").fetchone()[0] > 1:
                raise UserError(
                    "Database schema is newer than this application. Restore the matching application version."
                )
            exists = c.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='player_names'"
            ).fetchone()
            c.execute(
                "CREATE TABLE IF NOT EXISTS player_names (normalized_name TEXT PRIMARY KEY, input_name TEXT NOT NULL, spreadsheet_name TEXT, pending INTEGER NOT NULL DEFAULT 0)"
            )
            columns = {r[1] for r in c.execute("PRAGMA table_info(player_names)")}
            if "pending" not in columns:
                c.execute("ALTER TABLE player_names ADD COLUMN pending INTEGER NOT NULL DEFAULT 0")
                if "is_new" in columns:
                    c.execute("UPDATE player_names SET pending=1, spreadsheet_name=NULL WHERE is_new=1")
            if not exists and self.seed is not None:
                seed = sqlite3.connect(self.seed.resolve().as_uri() + "?mode=ro", uri=True)
                try:
                    rows = seed.execute(
                        "SELECT normalized_name,input_name,spreadsheet_name,pending FROM player_names"
                    ).fetchall()
                    c.executemany("INSERT INTO player_names VALUES (?,?,?,?)", rows)
                finally:
                    seed.close()
            c.execute(
                "CREATE TABLE IF NOT EXISTS sessions (id TEXT PRIMARY KEY, guild INTEGER NOT NULL, channel INTEGER NOT NULL, owner INTEGER NOT NULL, week INTEGER NOT NULL, status TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 0, created REAL NOT NULL, updated REAL NOT NULL, expires REAL NOT NULL, data TEXT NOT NULL)"
            )
            c.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS one_active_guild ON sessions(guild) WHERE status IN ('loading','resolving','confirming','running','draft','publishing')"
            )
            c.execute(
                "CREATE TABLE IF NOT EXISTS attempts (session_id TEXT NOT NULL REFERENCES sessions(id), number INTEGER NOT NULL, created REAL NOT NULL, result TEXT NOT NULL, PRIMARY KEY(session_id,number))"
            )
            c.execute(
                "CREATE TABLE IF NOT EXISTS publications (guild INTEGER NOT NULL, week INTEGER NOT NULL, session_id TEXT NOT NULL REFERENCES sessions(id), message_id INTEGER, PRIMARY KEY(guild,week))"
            )
            c.execute(
                "CREATE TABLE IF NOT EXISTS audit (id INTEGER PRIMARY KEY, created REAL NOT NULL, actor INTEGER NOT NULL, action TEXT NOT NULL, session_id TEXT, detail TEXT NOT NULL)"
            )
            c.execute("PRAGMA user_version=1")

    @staticmethod
    def unpack(row):
        if row is None:
            raise UserError("Session not found. Use /pods status or start a new session.")
        result = dict(row)
        result["data"] = json.loads(result["data"])
        return result

    @staticmethod
    def audit(c, actor, action, sid=None, detail=None):
        c.execute(
            "INSERT INTO audit(created,actor,action,session_id,detail) VALUES (?,?,?,?,?)",
            (time.time(), actor, action, sid, json.dumps(detail or {}, ensure_ascii=False)),
        )

    def recover(self):
        with self.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            rows = c.execute(
                "SELECT * FROM sessions WHERE status IN ('loading','resolving','confirming','running','draft','publishing')"
            ).fetchall()
            for row in rows:
                s = self.unpack(row)
                now = time.time()
                status = "publication_unknown" if s["status"] == "publishing" else "interrupted"
                s["data"]["completed_at"] = now
                c.execute(
                    "UPDATE sessions SET status=?,version=version+1,updated=?,data=? WHERE id=?",
                    (status, now, json.dumps(s["data"]), s["id"]),
                )
                self.audit(c, 0, "restart_" + status, s["id"])

    def expire(self):
        with self.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            rows = c.execute(
                "SELECT * FROM sessions WHERE expires<? AND status IN ('loading','resolving','confirming','running','draft')",
                (time.time(),),
            ).fetchall()
            for row in rows:
                s = self.unpack(row)
                now = time.time()
                s["data"]["completed_at"] = now
                c.execute(
                    "UPDATE sessions SET status='expired',version=version+1,updated=?,data=? WHERE id=?",
                    (now, json.dumps(s["data"]), s["id"]),
                )
                self.audit(c, 0, "session_expired", s["id"])

    def create(self, guild, channel, owner, week, roster, trials, minutes):
        now, sid = time.time(), uuid.uuid4().hex
        data = {
            "roster": roster,
            "resolved": {},
            "reasons": {},
            "trials": trials,
            "attempt": 0,
            "draft": None,
        }
        with self.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            if c.execute("SELECT 1 FROM publications WHERE guild=? AND week=?", (guild, week)).fetchone():
                raise UserError(
                    "This week already has a publication or an unresolved publication attempt. Check /pods history."
                )
            try:
                c.execute(
                    "INSERT INTO sessions VALUES (?,?,?,?,?,?,0,?,?,?,?)",
                    (
                        sid,
                        guild,
                        channel,
                        owner,
                        week,
                        "loading",
                        now,
                        now,
                        now + minutes * 60,
                        json.dumps(data),
                    ),
                )
            except sqlite3.IntegrityError:
                raise UserError(
                    "A generation session is already active. Use /pods status or /pods cancel."
                ) from None
            self.audit(
                c, owner, "session_created", sid, {"week": week, "players": len(roster), "trials": trials}
            )
        return self.get(sid)

    def get(self, sid):
        with self.connect() as c:
            return self.unpack(c.execute("SELECT * FROM sessions WHERE id=?", (sid,)).fetchone())

    def current(self, guild):
        self.expire()
        with self.connect() as c:
            row = c.execute(
                "SELECT * FROM sessions WHERE guild=? ORDER BY created DESC LIMIT 1", (guild,)
            ).fetchone()
            return self.unpack(row) if row else None

    def change(self, sid, version, states, actor, action, modify):
        with self.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            s = self.unpack(c.execute("SELECT * FROM sessions WHERE id=?", (sid,)).fetchone())
            if s["version"] != version or s["status"] not in states:
                raise UserError("These controls are outdated or this session is closed. Use /pods status.")
            if s["expires"] < time.time() and s["status"] not in ("publishing", "publication_unknown"):
                raise UserError("This session expired. Start a new generation.")
            modify(s, c)
            s["version"] += 1
            s["updated"] = time.time()
            c.execute(
                "UPDATE sessions SET status=?,version=version+1,updated=?,data=? WHERE id=?",
                (s["status"], s["updated"], json.dumps(s["data"], ensure_ascii=False), sid),
            )
            self.audit(c, actor, action, sid)
        return s

    def mappings(self):
        with self.connect() as c:
            return {
                r["normalized_name"]: dict(r)
                for r in c.execute("SELECT * FROM player_names ORDER BY normalized_name")
            }

    @staticmethod
    def put_mapping(c, incoming, target):
        c.execute(
            "INSERT INTO player_names(normalized_name,input_name,spreadsheet_name,pending) VALUES (?,?,?,?) ON CONFLICT(normalized_name) DO UPDATE SET input_name=excluded.input_name,spreadsheet_name=excluded.spreadsheet_name,pending=excluded.pending",
            (normalize_name(incoming), incoming, target, int(target is None)),
        )

    def map(self, incoming, target, actor):
        with self.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            before = c.execute(
                "SELECT * FROM player_names WHERE normalized_name=?", (normalize_name(incoming),)
            ).fetchone()
            self.put_mapping(c, incoming, target)
            self.audit(
                c,
                actor,
                "mapping_updated",
                detail={"before": dict(before) if before else None, "input": incoming, "target": target},
            )

    def remove(self, key, expected, actor):
        with self.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute("SELECT * FROM player_names WHERE normalized_name=?", (key,)).fetchone()
            if not row or dict(row) != expected:
                raise UserError("Mapping changed or was removed. Look it up and confirm removal again.")
            c.execute("DELETE FROM player_names WHERE normalized_name=?", (key,))
            self.audit(c, actor, "mapping_removed", detail=dict(row))

    def history(self, guild, week=None, published_only=False):
        with self.connect() as c:
            rows = c.execute(
                "SELECT * FROM sessions WHERE guild=? AND (? IS NULL OR week=?) AND (?=0 OR status='published') ORDER BY updated DESC LIMIT 20",
                (guild, week, week, int(published_only)),
            ).fetchall()
            return [self.unpack(r) for r in rows]

    def attempts(self, sid):
        with self.connect() as c:
            return [
                dict(r)
                for r in c.execute("SELECT * FROM attempts WHERE session_id=? ORDER BY number", (sid,))
            ]

    def audit_history(self):
        with self.connect() as c:
            return [dict(r) for r in c.execute("SELECT * FROM audit ORDER BY id DESC LIMIT 200")]

    def export_csv(self):
        output = io.StringIO(newline="")
        fields = ["normalized_name", "input_name", "spreadsheet_name", "pending"]
        writer = csv.DictWriter(output, fieldnames=fields)
        writer.writeheader()
        for row in self.mappings().values():
            # Prevent formula execution when opened in spreadsheet software.
            writer.writerow(
                {
                    k: ("'" + v if isinstance(v, str) and v.lstrip().startswith(("=", "+", "-", "@")) else v)
                    for k, v in row.items()
                    if k in fields
                }
            )
        return output.getvalue()
