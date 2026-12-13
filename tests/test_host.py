"""Offline host tests. No league dependencies or Discord credentials needed."""

import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord
import pytest
from discord import app_commands

from app.bot import Bot
from app.config import Config
from app.modules import ccl
from examples import hello
from tests.helpers import interaction


@pytest.fixture
def host(monkeypatch, tmp_path):
    monkeypatch.setenv("DISCORD_TOKEN", "offline")
    monkeypatch.setenv("DISCORD_GUILD_ID", "123")
    monkeypatch.delenv("DISCORD_ADMIN_ROLE_IDS", raising=False)
    monkeypatch.delenv("DISCORD_PODS_CHANNEL_ID", raising=False)
    monkeypatch.delenv("CCL_ENABLED", raising=False)
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "league.db"))
    return Config.from_env()


@pytest.mark.parametrize("disabled", [False, True])
async def test_host_only_has_no_league_resources(host, monkeypatch, tmp_path, disabled):
    if disabled:
        monkeypatch.setenv("CCL_ENABLED", "false")
        monkeypatch.setenv("DISCORD_PODS_CHANNEL_ID", "456")
    monkeypatch.setenv("MAX_TRIALS", "invalid")
    for name in ("pandas", "openpyxl", "app.modules.ccl.service", "app.modules.ccl.repository"):
        monkeypatch.setitem(sys.modules, name, None)
    bot = Bot(host, modules=(ccl,))
    bot.tree.sync = AsyncMock()
    try:
        await bot.setup_hook()
        guild = discord.Object(id=host.guild_id)
        bot.tree.sync.assert_awaited_once_with(guild=guild)
        assert not bot.tree.get_commands()
        commands = bot.tree.get_commands(guild=guild)
        assert [cmd.name for cmd in commands] == ["help"]
        i = interaction(role=0)
        await commands[0].callback(i)
        result = i.followup.send.call_args.kwargs
        assert result["ephemeral"]
        assert "Smetch Rat Social Club" in result["embed"].title
        assert "/pods" not in result["embed"].description
        assert not (tmp_path / "league.db").exists()
    finally:
        await bot.close()


async def test_example_module_works_without_league_settings(host):
    bot = Bot(host, modules=(hello,))
    bot.tree.sync = AsyncMock()
    try:
        await bot.setup_hook()
        guild = discord.Object(id=host.guild_id)
        commands = {cmd.name: cmd for cmd in bot.tree.get_commands(guild=guild)}
        assert set(commands) == {"hello", "help"}
        i = interaction(role=0)
        await commands["help"].callback(i)
        assert "/hello club" in i.followup.send.call_args.kwargs["embed"].description
        i.command = commands["hello"].club
        await i.command._invoke_with_namespace(i, SimpleNamespace())
        response = i.followup.send.call_args.kwargs
        assert response["ephemeral"] and "Welcome" in response["content"]
        i.guild_id = 999
        with pytest.raises(app_commands.CheckFailure):
            await i.command._invoke_with_namespace(i, SimpleNamespace())
    finally:
        await bot.close()


@pytest.mark.parametrize("failure", ["duplicate", "sync", "setup", None])
async def test_modules_clean_up_in_reverse_order_even_on_failure(host, failure):
    events = []

    async def setup(access, resources):
        assert not hasattr(access, "token")
        resources.callback(events.append, "first")
        resources.callback(events.append, "second")
        if failure == "setup":
            raise ValueError("Setup failed")
        return [hello.Hello(access)]

    modules = [SimpleNamespace(setup=setup)]
    if failure == "duplicate":
        modules.append(hello)
    bot = Bot(host, modules=modules)
    bot.tree.sync = AsyncMock(side_effect=ValueError("Sync failed") if failure == "sync" else None)
    try:
        if failure:
            with pytest.raises(
                app_commands.CommandAlreadyRegistered if failure == "duplicate" else ValueError
            ):
                await bot.setup_hook()
            assert events == ["second", "first"]
            if failure != "sync":
                bot.tree.sync.assert_not_awaited()
        else:
            await bot.setup_hook()
            assert not events
    finally:
        await bot.close()
    assert events == ["second", "first"]
