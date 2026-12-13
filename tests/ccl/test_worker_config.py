import asyncio
import os
import time
from unittest.mock import Mock

import pytest

from app.access import Access
from app.config import Config as BotConfig
from app.errors import UserError
from app.modules.ccl.config import Config
from app.modules.ccl.worker import Workers


async def test_real_process_and_event_loop_responsiveness():
    workers = Workers(timeout=20)
    players = [f"Player {i}" for i in range(15)]
    task = asyncio.create_task(workers.run("one", (players, {}, set(), 10000, 15)))
    ticks = 0
    while not task.done():
        ticks += 1
        await asyncio.sleep(0.02)
    result = await task
    assert ticks > 2
    assert result["successful_trials"] == 10000
    assert len(workers.jobs) == 0


async def test_real_worker_cancellation_and_capacity():
    workers = Workers(timeout=20)
    players = [f"Player {i}" for i in range(100)]
    job = asyncio.create_task(workers.run("cancel", (players, {}, set(), 10000000, 100)))
    while "cancel" not in workers.jobs:
        await asyncio.sleep(0.01)
    with pytest.raises(UserError, match="capacity"):
        await workers.run("second", (players, {}, set(), 10, 100))
    workers.cancel("cancel")
    with pytest.raises(UserError):
        await job
    assert not workers.jobs


@pytest.mark.parametrize("failure", [EOFError, OSError])
async def test_worker_pipe_closes_before_result(monkeypatch, failure):
    context = Mock()
    parent, child = Mock(), Mock()
    context.Pipe.return_value = (parent, child)
    parent.poll.return_value = True
    parent.recv.side_effect = failure("private pipe details")
    process = context.Process.return_value
    process.is_alive.return_value = False
    monkeypatch.setattr("app.modules.ccl.worker.multiprocessing.get_context", lambda _: context)
    workers = Workers()
    with pytest.raises(UserError, match="worker stopped") as exc:
        await workers.run("stopped", ())
    assert "private pipe details" not in str(exc.value)
    assert not workers.jobs and not workers.slots.locked()
    parent.close.assert_called_once()
    child.close.assert_called_once()
    process.join.assert_called_once()
    process.close.assert_called_once()


async def test_real_worker_timeout():
    workers = Workers(timeout=0.05)
    before = time.monotonic()
    with pytest.raises(UserError, match="time limit"):
        await workers.run("timeout", ([f"P{i}" for i in range(100)], {}, set(), 10000000, 100))
    assert time.monotonic() - before < 10
    assert not workers.jobs


def test_config_validation(monkeypatch):
    for name in list(os.environ):
        if name.startswith(
            ("DISCORD_", "MAX_", "DEFAULT_TRIALS", "PREVIOUS_WEEK_", "SPREADSHEET_", "WORKER_", "SESSION_")
        ):
            monkeypatch.delenv(name)
    with pytest.raises(ValueError, match="Set DISCORD"):
        BotConfig.from_env()
    for key, value in {
        "DISCORD_TOKEN": "test-secret",
        "DISCORD_GUILD_ID": "123",
        "DISCORD_PODS_CHANNEL_ID": "456",
        "DISCORD_ADMIN_ROLE_IDS": "20",
        "DISCORD_ORGANIZER_ROLE_IDS": "10, 11",
    }.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("SPREADSHEET_URL", "https://offline.invalid/test")
    host = BotConfig.from_env()
    access = Access(host.guild_id, host.admin_roles)
    config = Config.from_env(access)
    assert config.organizer_roles == frozenset({10, 11})
    assert "test-secret" not in repr(config)
    monkeypatch.setenv("PREVIOUS_WEEK_PENALTY", "11")
    with pytest.raises(ValueError, match="League rules"):
        Config.from_env(access)
