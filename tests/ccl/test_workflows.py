import asyncio
import time
from unittest.mock import AsyncMock

import pandas as pd
import pytest

from app.access import Actor
from app.errors import UserError
from app.modules.ccl.service import Service
from tests.ccl.conftest import ROSTER


async def ready(svc, actor):
    s = await svc.start(actor, 456, 6, 50, ROSTER)
    assert len(s["data"]["roster"]) == 15
    assert s["data"]["auto_resolved"] == 12
    while s["status"] == "resolving":
        p = next(p for p in s["data"]["roster"] if p not in s["data"]["resolved"])
        s = await svc.resolve(actor, s["id"], s["version"], p, None)
    return s


async def test_complete_roster_workflow(svc, actor, repo):
    s = await ready(svc, actor)
    assert s["status"] == "confirming"
    s = await svc.generate(actor, s["id"], s["version"])
    assert sorted(s["data"]["draft"]["pod_sizes"]) == [3, 4, 4, 4]
    assert s["data"]["draft"]["new_players"] == 3
    send = AsyncMock(return_value=999)
    version = s["version"]
    published = await svc.publish(actor, s["id"], version, send)
    assert published["status"] == "published"
    assert send.await_count == 1
    with pytest.raises(UserError):
        await svc.publish(actor, s["id"], version, send)
    repo.recover()
    assert repo.get(s["id"])["status"] == "published"
    assert repo.mappings()["member15"]["pending"] == 1


@pytest.mark.parametrize(
    "a", [Actor(999, 789, frozenset({20})), Actor(123, 789, frozenset()), Actor(123, 789, frozenset({999}))]
)
async def test_permissions(svc, a):
    with pytest.raises(UserError):
        await svc.start(a, 456, 6, 10, ROSTER)


async def test_ownership_and_admin(svc, actor):
    s = await ready(svc, actor)
    with pytest.raises(UserError, match="initiating"):
        await svc.cancel(Actor(123, 100, frozenset({10})), s["id"], s["version"])
    result = await svc.cancel(Actor(123, 100, frozenset({20})), s["id"], s["version"])
    assert result["status"] == "canceled"


async def test_validation_before_download(svc, actor):
    svc.loader.load.side_effect = AssertionError("download must not run")
    for week, trials, text in [
        (0, 50, ROSTER),
        (6, 0, ROSTER),
        (6, svc.config.max_trials + 1, ROSTER),
        (6, 50, "A\nB"),
    ]:
        with pytest.raises(UserError):
            await svc.start(actor, 456, week, trials, text)


async def test_load_failure(svc, actor, repo):
    svc.loader.load.side_effect = UserError("Spreadsheet unavailable")
    with pytest.raises(UserError):
        await svc.start(actor, 456, 6, 50, ROSTER)
    assert repo.current(actor.guild)["status"] == "failed"


async def test_duplicate_selection_not_saved(svc, actor, repo):
    s = await svc.start(actor, 456, 6, 50, ROSTER)
    before = repo.mappings()
    with pytest.raises(UserError, match="already assigned"):
        await svc.resolve(actor, s["id"], s["version"], "Member    15", "Alias 1")
    assert repo.mappings() == before
    # Correction workflow can reopen a previously automatic mapping.
    s = await svc.edit_resolution(actor, s["id"], s["version"], "Member    1")
    assert "Member    1" not in s["data"]["resolved"]


async def test_parallel_clicks(svc, actor, repo):
    s = await svc.start(actor, 456, 6, 50, ROSTER)
    results = await asyncio.gather(
        *(svc.resolve(actor, s["id"], s["version"], "Member    15", None) for _ in range(2)),
        return_exceptions=True,
    )
    assert sum(isinstance(x, UserError) for x in results) == 1
    assert repo.get(s["id"])["version"] == s["version"] + 1


async def test_only_one_session(svc, actor):
    await ready(svc, actor)
    with pytest.raises(UserError, match="already active"):
        await svc.start(actor, 456, 7, 50, ROSTER)


async def test_expiration_and_restart(svc, actor, repo):
    s = await ready(svc, actor)
    with repo.connect() as c:
        c.execute("UPDATE sessions SET expires=? WHERE id=?", (time.time() - 1, s["id"]))
    await svc.sweep()
    assert repo.get(s["id"])["status"] == "expired"
    with pytest.raises(UserError):
        await svc.generate(actor, s["id"], s["version"])
    s = await ready(svc, actor)
    repo.recover()
    assert repo.get(s["id"])["status"] == "interrupted"


async def test_regeneration_records_attempts(svc, actor, repo):
    s = await ready(svc, actor)
    s = await svc.generate(actor, s["id"], s["version"])
    old_version = s["version"]
    s = await svc.generate(actor, s["id"], s["version"])
    assert s["data"]["attempt"] == 2
    assert len(repo.attempts(s["id"])) == 2
    with pytest.raises(UserError):
        await svc.publish(actor, s["id"], old_version, AsyncMock())


async def test_worker_failure(svc, actor, repo):
    s = await ready(svc, actor)
    svc.workers.run = AsyncMock(side_effect=UserError("worker failed"))
    with pytest.raises(UserError):
        await svc.generate(actor, s["id"], s["version"])
    assert repo.get(s["id"])["status"] == "failed"


async def test_cancellation_wins_worker_race(svc, actor, repo):
    s = await ready(svc, actor)
    started, finish = asyncio.Event(), asyncio.Event()
    original = svc.workers.run

    async def delayed(sid, args):
        started.set()
        await finish.wait()
        return await original(sid, args)

    svc.workers.run = delayed
    job = asyncio.create_task(svc.generate(actor, s["id"], s["version"]))
    await started.wait()
    running = repo.get(s["id"])
    await svc.cancel(actor, s["id"], running["version"])
    finish.set()
    with pytest.raises(UserError):
        await job
    assert repo.get(s["id"])["status"] == "canceled"
    assert repo.get(s["id"])["data"]["draft"] is None


async def test_publication_ambiguity_and_recovery(svc, actor, repo):
    s = await ready(svc, actor)
    s = await svc.generate(actor, s["id"], s["version"])
    with pytest.raises(UserError, match="could not be confirmed"):
        await svc.publish(actor, s["id"], s["version"], AsyncMock(side_effect=TimeoutError))
    assert repo.get(s["id"])["status"] == "publication_unknown"
    repo.recover()
    with pytest.raises(UserError, match="publication"):
        await svc.start(actor, 456, 6, 50, ROSTER)
    result = await svc.reconcile(Actor(123, 1, frozenset({20})), s["id"], 555)
    assert result["data"]["publication_message_id"] == 555


async def test_double_publication_race(svc, actor):
    s = await ready(svc, actor)
    s = await svc.generate(actor, s["id"], s["version"])
    send = AsyncMock(return_value=555)
    results = await asyncio.gather(
        *(svc.publish(actor, s["id"], s["version"], send) for _ in range(2)), return_exceptions=True
    )
    assert send.await_count == 1
    assert sum(isinstance(x, UserError) for x in results) == 1


def test_new_player_has_zero_history_even_on_name_collision():
    df = pd.DataFrame([(1, 1, "New Person"), (1, 1, "Known")], columns=["Week", "Pod ID", "Player"])
    counts, prev = Service.history_inputs(df, 2, {"New Person": None, "K": "Known"})
    assert ("K", "New Person") not in counts
    assert len(counts) == 1 and len(prev) == 1
