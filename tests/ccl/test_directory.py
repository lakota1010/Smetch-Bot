from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from discord import app_commands

from app.bot import Bot
from app.errors import UserError
from app.framework import register_commands
from app.modules.ccl.commands import Players, Pods
from tests.helpers import interaction


@pytest.fixture
async def bot(cfg, svc):
    client = Bot(cfg)
    client.league = svc
    try:
        yield client
    finally:
        await client.close()


def registered(bot):
    guild = register_commands(bot.tree, bot.access, [Pods(bot.league), Players(bot.league)])
    return {cmd.name: cmd for cmd in bot.tree.get_commands(guild=guild)}


async def directory(command, role, group=None):
    i = interaction(role=role)
    i.response.is_done.return_value = False
    await command.callback(i, group)
    response = i.response.send_message.call_args.kwargs
    assert response["ephemeral"] and not response["allowed_mentions"].everyone
    return response["embed"].description


@pytest.mark.parametrize("role", [0, 10, 20])
async def test_directory_matches_runtime_access(bot, role):
    commands = registered(bot)
    body = await directory(commands["help"], role)
    allowed = {"pods help", "pods history", "pods last"}
    if role in (10, 20):
        allowed.update({"pods generate", "pods status", "pods cancel", "pods stats"})
        assert "/pods generate <week> [trials] [roster]" in body
    if role == 20:
        allowed.update({"pods reconcile", "pods release"})
        allowed.update(
            f"players {name}" for name in ("lookup", "map", "pending", "remove", "export", "stats", "audit")
        )
    else:
        assert "/players" not in body
    for group in (commands["pods"], commands["players"]):
        for cmd in group.commands:
            i = interaction(role=role)
            i.command = cmd
            assert (f"`/{cmd.qualified_name}" in body) == (cmd.qualified_name in allowed)
            if cmd.qualified_name in allowed:
                assert await group.interaction_check(i)
            else:
                with pytest.raises(app_commands.CheckFailure) as denied:
                    await group.interaction_check(i)
                await bot.command_error(i, denied.value)
                response = i.followup.send.call_args.kwargs
                assert response["ephemeral"] and "role is required" in response["content"]
    bot.league.loader.load.assert_not_awaited()


async def test_group_lookup_and_autocomplete_cannot_reveal_restricted_groups(bot):
    command = registered(bot)["help"]
    body = await directory(command, 20, " /PLAYERS ")
    assert "/players map <registration_name> [historical_name]" in body
    assert "/pods" not in body
    for name in ("players", "missing"):
        with pytest.raises(UserError, match="No matching group"):
            await directory(command, 0, name)
    for role, guild, query, expected in [
        (0, 123, "", ["pods"]),
        (10, 123, "play", []),
        (20, 123, "/PLA", ["players"]),
        (20, 999, "", []),
        (20, None, "", []),
    ]:
        i = interaction(role=role, guild=guild)
        i.response.is_done.return_value = False
        i.response.autocomplete = AsyncMock()
        await command._invoke_autocomplete(i, "group", SimpleNamespace(group=query))
        assert [c.value for c in i.response.autocomplete.call_args.args[0]] == expected


@pytest.mark.parametrize("guild", [None, 999])
async def test_directory_and_groups_reject_other_servers(bot, guild):
    commands = registered(bot)
    i = interaction(role=20, guild=guild)
    with pytest.raises(UserError, match="configured server"):
        await commands["help"].callback(i)
    for group in (commands["pods"], commands["players"]):
        i.command = group.commands[0]
        with pytest.raises(app_commands.CheckFailure, match="configured server"):
            await group.interaction_check(i)
    i.followup.send.assert_not_awaited()
