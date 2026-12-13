import asyncio
from unittest.mock import AsyncMock

import discord
import pytest

from app.bot import Bot
from app.config import Config
from app.modules import ccl
from examples import hello
from tests.helpers import interaction


@pytest.fixture
def league_bot(monkeypatch, tmp_path):
    monkeypatch.delenv("CCL_ENABLED", raising=False)
    monkeypatch.delenv("CCL_SEED_PATH", raising=False)
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "league.db"))
    monkeypatch.setenv("DISCORD_PODS_CHANNEL_ID", "456")
    monkeypatch.setenv("SPREADSHEET_URL", "https://offline.invalid/history.xlsx")
    bot = Bot(Config("offline", 123, frozenset({20})), modules=(hello, ccl))
    bot.tree.sync = AsyncMock()
    return bot


async def test_club_and_league_share_one_sync_and_clean_shutdown(league_bot):
    bot = league_bot
    try:
        await bot.setup_hook()
        guild = discord.Object(id=123)
        bot.tree.sync.assert_awaited_once_with(guild=guild)
        commands = {cmd.name: cmd for cmd in bot.tree.get_commands(guild=guild)}
        assert set(commands) == {"hello", "pods", "players", "help"}
        service = commands["pods"].svc
        assert service is commands["players"].svc
        assert service is not commands["hello"].access
        assert not service.repo.mappings()
        i = interaction(role=0)
        await commands["help"].callback(i)
        body = i.followup.send.call_args.kwargs["embed"].description
        assert "/hello club" in body and "/pods last" in body and "/players" not in body
        task = next(t for t in asyncio.all_tasks() if t.get_name() == "ccl-expiry")
    finally:
        await bot.close()
    assert task.done() and service.loader.closed


@pytest.mark.parametrize("key,value", [("CCL_ENABLED", "maybe"), ("SPREADSHEET_URL", "")])
async def test_misconfiguration_does_not_sync_a_partial_directory(league_bot, monkeypatch, key, value):
    monkeypatch.setenv(key, value)
    try:
        with pytest.raises(ValueError):
            await league_bot.setup_hook()
        league_bot.tree.sync.assert_not_awaited()
    finally:
        await league_bot.close()
