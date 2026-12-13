"""Failure injection at the Discord-send / SQLite-commit boundary."""

import asyncio
import sqlite3
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import discord
import pytest

from app.access import Actor
from app.errors import UserError
from app.modules.ccl.commands import Pods
from tests.ccl.test_workflows import ready
from tests.helpers import interaction

ADMIN = Actor(123, 42, frozenset({20}))
MESSAGE_ID = 987654321


async def draft(svc, actor):
    s = await ready(svc, actor)
    return await svc.generate(actor, s["id"], s["version"])


def fail_changes(repo, monkeypatch, actions):
    original = repo.change

    def change(sid, version, states, actor, action, modify):
        if action in actions:
            raise sqlite3.OperationalError("injected database failure; private detail")
        return original(sid, version, states, actor, action, modify)

    monkeypatch.setattr(repo, "change", change)


async def test_receipt_is_reported_and_recoverable_after_commit_failure(svc, actor, repo, monkeypatch):
    s = await draft(svc, actor)
    fail_changes(repo, monkeypatch, {"pods_published"})
    send = AsyncMock(return_value=MESSAGE_ID)
    with pytest.raises(UserError) as exc:
        await svc.publish(actor, s["id"], s["version"], send)
    assert str(MESSAGE_ID) in str(exc.value)
    assert s["id"] in str(exc.value)
    assert "/pods reconcile" in str(exc.value)
    assert "private detail" not in str(exc.value)
    assert repo.get(s["id"])["status"] == "publication_unknown"
    with pytest.raises(UserError):
        await svc.publish(actor, s["id"], s["version"], send)
    send.assert_awaited_once()
    recovered = await svc.reconcile(ADMIN, s["id"], MESSAGE_ID)
    assert recovered["status"] == "published"
    with repo.connect() as c:
        assert (
            c.execute("SELECT message_id FROM publications WHERE session_id=?", (s["id"],)).fetchone()[0]
            == MESSAGE_ID
        )


async def test_reconcile_stuck_publishing_without_restart(svc, actor, repo, monkeypatch):
    s = await draft(svc, actor)
    fail_changes(repo, monkeypatch, {"pods_published", "publication_uncertain"})
    with pytest.raises(UserError) as exc:
        await svc.publish(actor, s["id"], s["version"], AsyncMock(return_value=MESSAGE_ID))
    assert str(MESSAGE_ID) in str(exc.value)
    assert repo.get(s["id"])["status"] == "publishing"
    # Do not release a reservation while a send might still be in flight.
    with pytest.raises(UserError):
        await svc.release_publication(ADMIN, s["id"], repo.get(s["id"])["version"])
    recovered = await svc.reconcile(ADMIN, s["id"], MESSAGE_ID)
    assert recovered["status"] == "published"
    assert s["id"] not in svc.snapshots


async def test_same_receipt_reconciliation_is_idempotent(svc, actor, repo):
    s = await draft(svc, actor)
    with pytest.raises(UserError):
        await svc.publish(actor, s["id"], s["version"], AsyncMock(side_effect=TimeoutError))
    first = await svc.reconcile(ADMIN, s["id"], MESSAGE_ID)
    second = await svc.reconcile(ADMIN, s["id"], MESSAGE_ID)
    assert second == first
    assert sum(r["action"] == "publication_reconciled" for r in repo.audit_history()) == 1
    with pytest.raises(UserError):
        await svc.reconcile(ADMIN, s["id"], MESSAGE_ID + 1)
    assert repo.get(s["id"])["data"]["publication_message_id"] == MESSAGE_ID


async def test_reconcile_can_win_race_with_sender_without_demoting_publication(svc, actor, repo):
    s = await draft(svc, actor)
    sent, acknowledge = asyncio.Event(), asyncio.Event()

    async def send(_):
        sent.set()
        await acknowledge.wait()
        return MESSAGE_ID

    send_mock = AsyncMock(side_effect=send)
    task = asyncio.create_task(svc.publish(actor, s["id"], s["version"], send_mock))
    await sent.wait()
    try:
        recovered = await svc.reconcile(ADMIN, s["id"], MESSAGE_ID)
    finally:
        acknowledge.set()
        result = await task
    assert recovered["status"] == result["status"] == "published"
    assert result["version"] == recovered["version"]
    send_mock.assert_awaited_once()
    assert not any(r["action"] == "publication_uncertain" for r in repo.audit_history())


async def test_task_cancellation_stays_cancellation_and_keeps_reservation(svc, actor, repo):
    s = await draft(svc, actor)
    with pytest.raises(asyncio.CancelledError):
        await svc.publish(actor, s["id"], s["version"], AsyncMock(side_effect=asyncio.CancelledError))
    assert repo.get(s["id"])["status"] == "publication_unknown"
    with repo.connect() as c:
        assert (
            c.execute("SELECT count(*) FROM publications WHERE session_id=?", (s["id"],)).fetchone()[0] == 1
        )


@pytest.mark.parametrize("valid_author,valid_footer", [(False, True), (True, False), (True, True)])
async def test_reconcile_verifies_existing_message_before_repair(
    svc, actor, repo, monkeypatch, valid_author, valid_footer
):
    s = await draft(svc, actor)
    fail_changes(repo, monkeypatch, {"pods_published", "publication_uncertain"})
    with pytest.raises(UserError):
        await svc.publish(actor, s["id"], s["version"], AsyncMock(return_value=MESSAGE_ID))
    embed = discord.Embed()
    embed.set_footer(
        text=f"Session {s['id']} | Generation {s['data']['attempt']}" if valid_footer else "Wrong session"
    )
    channel = SimpleNamespace(
        fetch_message=AsyncMock(
            return_value=SimpleNamespace(
                id=MESSAGE_ID, author=SimpleNamespace(id=999 if valid_author else 998), embeds=[embed]
            )
        )
    )
    i = interaction(role=20, user=42)
    i.client = SimpleNamespace(user=SimpleNamespace(id=999), get_channel=Mock(return_value=channel))
    pods = Pods(svc)
    if valid_author and valid_footer:
        await pods.reconcile.callback(pods, i, s["id"], str(MESSAGE_ID))
        assert repo.get(s["id"])["status"] == "published"
    else:
        with pytest.raises(UserError, match="not this bot"):
            await pods.reconcile.callback(pods, i, s["id"], str(MESSAGE_ID))
        assert repo.get(s["id"])["status"] == "publishing"
    channel.fetch_message.assert_awaited_once_with(MESSAGE_ID)
    i.client.get_channel.assert_called_once_with(svc.config.channel_id)


async def test_reconcile_requires_admin_even_when_already_published(svc, actor):
    s = await draft(svc, actor)
    await svc.publish(actor, s["id"], s["version"], AsyncMock(return_value=MESSAGE_ID))
    with pytest.raises(UserError, match="administrator"):
        await svc.reconcile(actor, s["id"], MESSAGE_ID)


async def test_failed_commit_rolls_back_receipt_and_audit_together(svc, actor, repo, monkeypatch):
    s = await draft(svc, actor)
    original = repo.change

    def fail_after_receipt(sid, version, states, user, action, modify):
        if action == "pods_published":

            def fail_commit(session, connection):
                modify(session, connection)
                raise sqlite3.OperationalError("simulated failure inside the transaction")

            return original(sid, version, states, user, action, fail_commit)
        return original(sid, version, states, user, action, modify)

    monkeypatch.setattr(repo, "change", fail_after_receipt)
    with pytest.raises(UserError, match=str(MESSAGE_ID)):
        await svc.publish(actor, s["id"], s["version"], AsyncMock(return_value=MESSAGE_ID))
    assert repo.get(s["id"])["status"] == "publication_unknown"
    with repo.connect() as c:
        assert (
            c.execute("SELECT message_id FROM publications WHERE session_id=?", (s["id"],)).fetchone()[0]
            is None
        )
    assert not any(r["action"] == "pods_published" for r in repo.audit_history())
    await svc.reconcile(ADMIN, s["id"], MESSAGE_ID)
    assert repo.get(s["id"])["data"]["publication_message_id"] == MESSAGE_ID


async def test_total_database_outage_does_not_hide_receipt(svc, actor, repo, monkeypatch):
    s = await draft(svc, actor)

    def unavailable(*args, **kwargs):
        raise sqlite3.OperationalError("private database details")

    async def send(_):
        monkeypatch.setattr(repo, "change", unavailable)
        monkeypatch.setattr(repo, "get", unavailable)
        return MESSAGE_ID

    with pytest.raises(UserError, match=str(MESSAGE_ID)) as exc:
        await svc.publish(actor, s["id"], s["version"], send)
    assert "private database details" not in str(exc.value)
    monkeypatch.undo()
    assert repo.get(s["id"])["status"] == "publishing"
    assert (await svc.reconcile(ADMIN, s["id"], MESSAGE_ID))["status"] == "published"


async def test_simultaneous_reconciliation_records_one_audit_event(svc, actor, repo):
    s = await draft(svc, actor)
    with pytest.raises(UserError):
        await svc.publish(actor, s["id"], s["version"], AsyncMock(side_effect=TimeoutError))
    results = await asyncio.gather(*(svc.reconcile(ADMIN, s["id"], MESSAGE_ID) for _ in range(2)))
    assert results[0] == results[1]
    assert sum(r["action"] == "publication_reconciled" for r in repo.audit_history()) == 1


async def test_reconcile_cannot_publish_an_unreserved_draft(svc, actor, repo):
    s = await draft(svc, actor)
    with pytest.raises(UserError):
        await svc.reconcile(ADMIN, s["id"], MESSAGE_ID)
    assert repo.get(s["id"])["status"] == "draft"
