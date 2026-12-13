import asyncio
import time

import pytest

from app.errors import UserError
from app.modules.ccl.commands import Players
from app.modules.ccl.spreadsheet_worker import SpreadsheetLoader
from tests.ccl.conftest import ROSTER
from tests.ccl.spreadsheet_fakes import offline_entry
from tests.ccl.test_spreadsheet_worker import assert_reaped, offline_config, wait_started
from tests.helpers import interaction


@pytest.mark.parametrize("action", ["cancel", "expire", "parent_cancel", "shutdown"])
async def test_loading_lifecycle_stops_real_process(svc, actor, repo, workbook, tmp_path, action):
    marker = tmp_path / "started"
    svc.config = offline_config(svc.config, workbook, marker, "parse")
    svc.loader = SpreadsheetLoader(target=offline_entry)
    task = asyncio.create_task(svc.start(actor, 456, 2, 50, ROSTER))
    pid = await wait_started(marker)
    s = repo.current(actor.guild)
    assert s["status"] == "loading"
    if action == "cancel":
        await svc.cancel(actor, s["id"], s["version"])
    elif action == "expire":
        with repo.connect() as c:
            c.execute("UPDATE sessions SET expires=? WHERE id=?", (time.time() - 1, s["id"]))
        await svc.sweep()
    elif action == "parent_cancel":
        task.cancel()
    else:
        await svc.close()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert repo.get(s["id"])["status"] == {"cancel": "canceled", "expire": "expired"}.get(action, "failed")
    assert not svc.loading_sessions and not svc.snapshots
    assert repo.get(s["id"])["data"]["draft"] is None
    assert_reaped(svc.loader, pid)


async def test_admin_mapping_shares_capacity_and_cannot_write_on_busy_or_cancel(
    svc, actor, repo, workbook, tmp_path
):
    marker = tmp_path / "started"
    svc.config = offline_config(svc.config, workbook, marker, "read")
    svc.loader = SpreadsheetLoader(target=offline_entry)
    initial = repo.mappings()
    # Hold the slot with a generation, then attempt an administrator mapping.
    task = asyncio.create_task(svc.start(actor, 456, 2, 50, ROSTER))
    pid = await wait_started(marker)
    group = Players(svc)
    i = interaction(role=20)
    with pytest.raises(UserError, match="Another spreadsheet"):
        await group.map.callback(group, i, "Registration", "A")
    assert repo.mappings() == initial
    s = repo.current(actor.guild)
    await svc.cancel(actor, s["id"], s["version"])
    with pytest.raises(asyncio.CancelledError):
        await task
    assert_reaped(svc.loader, pid)

    # Hold it with a mapping instead: shutdown must stop that load as well.
    marker = tmp_path / "admin-started"
    svc.config = offline_config(svc.config, workbook, marker, "parse")
    admin = asyncio.create_task(group.map.callback(group, interaction(role=20), "Registration", "A"))
    pid = await wait_started(marker)
    with pytest.raises(UserError, match="Another spreadsheet"):
        await svc.start(actor, 456, 2, 50, ROSTER)
    assert repo.current(actor.guild)["status"] == "failed"
    await svc.close()
    with pytest.raises(asyncio.CancelledError):
        await admin
    assert repo.mappings() == initial
    assert_reaped(svc.loader, pid)


async def test_successful_admin_mapping_uses_shared_loader(svc, repo):
    group = Players(svc)
    svc.loader.load.return_value = (None, ["Historical"])
    await group.map.callback(group, interaction(role=20), "Registration", "Historical")
    assert repo.mappings()["registration"]["spreadsheet_name"] == "Historical"
    assert svc.loader.load.call_args.args[0].startswith("mapping:")


async def test_cancel_before_load_registration_never_starts_worker(svc, actor, repo, monkeypatch):
    original = repo.create

    def canceled_before_return(*args):
        s = original(*args)

        def cancel(session, connection):
            session["status"] = "canceled"

        repo.change(s["id"], s["version"], ["loading"], actor.user, "session_canceled", cancel)
        return s

    monkeypatch.setattr(repo, "create", canceled_before_return)
    with pytest.raises(UserError, match="canceled"):
        await svc.start(actor, 456, 2, 50, ROSTER)
    svc.loader.load.assert_not_awaited()
    assert repo.current(actor.guild)["status"] == "canceled"
    assert not svc.loading_sessions


async def test_cancel_during_preflight_does_not_launch_download(svc, actor, repo, monkeypatch):
    original = svc.db
    entered, resume = asyncio.Event(), asyncio.Event()

    async def pause_get(method, *args):
        if method == repo.get and not entered.is_set():
            entered.set()
            await resume.wait()
        return await original(method, *args)

    monkeypatch.setattr(svc, "db", pause_get)
    task = asyncio.create_task(svc.start(actor, 456, 2, 50, ROSTER))
    await asyncio.wait_for(entered.wait(), 5)
    s = repo.current(actor.guild)
    await svc.cancel(actor, s["id"], s["version"])
    with pytest.raises(asyncio.CancelledError):
        await task
    svc.loader.load.assert_not_awaited()
    assert not svc.loading_sessions
