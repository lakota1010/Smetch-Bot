import sqlite3
import sys
from unittest.mock import AsyncMock

import pandas as pd
import pytest

from app.access import Actor
from app.errors import UserError
from app.modules.ccl.backup import main as backup
from app.modules.ccl.spreadsheet import parse_spreadsheet
from tests.ccl.test_workflows import ready


def test_backup_includes_runtime_changes(repo, tmp_path, monkeypatch):
    repo.map("New Alias", "Historical Name", 11)
    destination = tmp_path / "backup.db"
    monkeypatch.setattr(sys, "argv", ["backup", str(destination), "--source", str(repo.path)])
    backup()
    with sqlite3.connect(destination) as c:
        assert c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert c.execute("SELECT count(*) FROM player_names").fetchone()[0] == 38
        assert c.execute("SELECT count(*) FROM audit").fetchone()[0] == 1
    with pytest.raises(SystemExit, match="exists"):
        backup()


def test_oversized_historical_pod_rejected():
    from io import BytesIO

    stream = BytesIO()
    pd.DataFrame(
        [(1, 1, f"Person {x}") for x in range(6)], columns=["Week", "Pod ID", "Player Name"]
    ).to_excel(stream, sheet_name="Data Entry", index=False)
    with pytest.raises(UserError, match="more than five"):
        parse_spreadsheet(stream.getvalue(), "Data Entry")


async def test_restart_during_publication(svc, actor, repo):
    s = await ready(svc, actor)
    s = await svc.generate(actor, s["id"], s["version"])

    def publishing(s, c):
        s["status"] = "publishing"
        c.execute("INSERT INTO publications VALUES (?,?,?,NULL)", (s["guild"], s["week"], s["id"]))

    repo.change(s["id"], s["version"], ["draft"], actor.user, "publication_reserved", publishing)
    repo.recover()
    recovered = repo.get(s["id"])
    assert recovered["status"] == "publication_unknown"
    assert recovered["data"]["completed_at"]
    assert repo.audit_history()[0]["action"] == "restart_publication_unknown"


async def test_release_requires_admin_and_rejects_second_click(svc, actor, repo):
    s = await ready(svc, actor)
    s = await svc.generate(actor, s["id"], s["version"])
    with pytest.raises(UserError):
        await svc.publish(actor, s["id"], s["version"], AsyncMock(side_effect=TimeoutError))
    s = repo.get(s["id"])
    with pytest.raises(UserError, match="administrator"):
        await svc.release_publication(actor, s["id"], s["version"])
    admin = Actor(123, 42, frozenset({20}))
    result = await svc.release_publication(admin, s["id"], s["version"])
    assert result["status"] == "failed"
    with pytest.raises(UserError):
        await svc.release_publication(admin, s["id"], s["version"])
    assert (await ready(svc, actor))["status"] == "confirming"


async def test_database_error_is_sanitized(svc):
    def broken():
        raise sqlite3.DatabaseError("sensitive internal string")

    with pytest.raises(UserError, match="Database operation failed") as exc:
        await svc.db(broken)
    assert "sensitive" not in str(exc.value)
