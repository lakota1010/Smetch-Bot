import asyncio
import multiprocessing
import time
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import urlencode

import pytest

from app.errors import UserError
from app.modules.ccl.spreadsheet_worker import SpreadsheetLoader
from tests.ccl.spreadsheet_fakes import large_result_entry, offline_entry


def offline_config(cfg, workbook, marker, mode="success", timeout=10):
    query = urlencode({"fixture": str(workbook), "marker": str(marker)})
    return replace(
        cfg, spreadsheet_url=f"https://offline.invalid/{mode}?{query}", spreadsheet_timeout=timeout
    )


async def wait_started(marker):
    async with asyncio.timeout(10):
        while not marker.exists():
            await asyncio.sleep(0.01)
        return int(marker.read_text(encoding="ascii"))


def assert_reaped(loader, pid=None):
    assert not loader.jobs
    if pid is not None:
        assert pid not in {p.pid for p in multiprocessing.active_children()}


async def test_successful_real_parse_and_large_pipe_transfer(cfg, workbook, tmp_path):
    loader = SpreadsheetLoader(target=offline_entry)
    df, names = await loader.load("first", offline_config(cfg, workbook, tmp_path / "start"))
    assert list(df.columns) == ["Week", "Pod ID", "Player"]
    assert df["Player"].tolist() == names == ["A", "B", "C"]
    assert_reaped(loader)
    loader.target = large_result_entry
    task = asyncio.create_task(loader.load("large", cfg))
    ticks = 0
    while not task.done():
        ticks += 1
        await asyncio.sleep(0.01)
    payload, _ = await task
    assert len(payload) == 2 * 1024 * 1024
    assert ticks > 1
    assert_reaped(loader)


@pytest.mark.parametrize("mode", ["read", "parse"])
async def test_total_deadline_terminates_download_or_parser(cfg, workbook, tmp_path, mode):
    loader = SpreadsheetLoader(target=offline_entry)
    marker = tmp_path / "started"
    config = offline_config(cfg, workbook, marker, mode, timeout=4)
    before = time.monotonic()
    task = asyncio.create_task(loader.load("slow", config))
    pid = await wait_started(marker)
    with pytest.raises(UserError, match="time limit"):
        await task
    assert time.monotonic() - before < 8
    assert_reaped(loader, pid)
    # Capacity is usable again, rather than left occupied by the old thread.
    assert (await loader.load("retry", offline_config(cfg, workbook, marker)))[1] == ["A", "B", "C"]


@pytest.mark.parametrize("mode", ["read", "parse"])
async def test_repeated_cancellation_never_accumulates_children(cfg, workbook, tmp_path, mode):
    loader = SpreadsheetLoader(target=offline_entry)
    baseline = {p.pid for p in multiprocessing.active_children()}
    for index in range(3):
        marker = tmp_path / f"start-{index}"
        task = asyncio.create_task(loader.load(str(index), offline_config(cfg, workbook, marker, mode)))
        pid = await wait_started(marker)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert_reaped(loader, pid)
        assert {p.pid for p in multiprocessing.active_children()} <= baseline


async def test_slot_stays_occupied_through_repeated_cancellation_during_cleanup(
    cfg, workbook, tmp_path, monkeypatch
):
    loader = SpreadsheetLoader(target=offline_entry)
    entered, release = asyncio.Event(), asyncio.Event()
    original = loader._reap

    async def delayed_cleanup(*args):
        entered.set()
        await release.wait()
        await original(*args)

    monkeypatch.setattr(loader, "_reap", delayed_cleanup)
    marker = tmp_path / "started"
    task = asyncio.create_task(loader.load("one", offline_config(cfg, workbook, marker, "read")))
    try:
        pid = await wait_started(marker)
        task.cancel()
        await asyncio.wait_for(entered.wait(), 10)
        task.cancel()
        with pytest.raises(UserError, match="Another spreadsheet"):
            await loader.load("two", cfg)
        assert "one" in loader.jobs
    finally:
        release.set()
        task.cancel()
        result = (await asyncio.gather(task, return_exceptions=True))[0]
    assert isinstance(result, asyncio.CancelledError)
    assert_reaped(loader, pid)


@pytest.mark.parametrize(
    "mode,match",
    [
        ("abrupt", "stopped unexpectedly"),
        ("unexpected", "download failed"),
        ("oversized", "exceeds"),
    ],
)
async def test_worker_failure_is_sanitized_and_releases_slot(cfg, workbook, tmp_path, mode, match):
    loader = SpreadsheetLoader(target=offline_entry)
    config = offline_config(cfg, workbook, tmp_path / "started", mode)
    with pytest.raises(UserError, match=match) as exc:
        await loader.load("bad", config)
    assert "private payload" not in str(exc.value)
    assert_reaped(loader)
    assert (await loader.load("retry", offline_config(cfg, workbook, tmp_path / "retry")))[1] == [
        "A",
        "B",
        "C",
    ]


async def test_shutdown_drains_and_rejects_further_loads(cfg, workbook, tmp_path):
    loader = SpreadsheetLoader(target=offline_entry)
    marker = tmp_path / "started"
    task = asyncio.create_task(loader.load("one", offline_config(cfg, workbook, marker, "parse")))
    pid = await wait_started(marker)
    await loader.close()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert_reaped(loader, pid)
    await loader.close()
    with pytest.raises(UserError, match="shutting down"):
        await loader.load("again", cfg)


async def test_start_failure_closes_handles_and_releases_slot(cfg, monkeypatch):
    parent, child, process = Mock(), Mock(), Mock()
    process.pid = None
    process.start.side_effect = OSError("private startup details")
    context = SimpleNamespace(Pipe=Mock(return_value=(parent, child)), Process=Mock(return_value=process))
    monkeypatch.setattr("app.modules.ccl.spreadsheet_worker.multiprocessing.get_context", lambda _: context)
    loader = SpreadsheetLoader()
    with pytest.raises(UserError, match="could not start") as exc:
        await loader.load("failed", cfg)
    assert "private startup" not in str(exc.value)
    parent.close.assert_called_once()
    child.close.assert_called_once()
    process.close.assert_called_once()
    assert_reaped(loader)


async def test_reaping_escalates_to_kill_when_terminate_does_not_stop_process():
    process, parent = Mock(), Mock()
    process.pid = 123
    process.is_alive.side_effect = [True, True, False]
    await SpreadsheetLoader._reap(process, parent, None)
    process.terminate.assert_called_once()
    process.kill.assert_called_once()
    assert process.join.call_count == 2
    parent.close.assert_called_once()
    process.close.assert_called_once()
