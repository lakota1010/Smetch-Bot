from types import SimpleNamespace

import discord
import pytest
from discord import app_commands

from app.bot import Bot
from app.config import Config
from app.framework import CommandGroup, register_commands
from app.ui import reply
from tests.helpers import interaction


@pytest.fixture
async def bot():
    client = Bot(Config("offline", 123, frozenset({20})))
    try:
        yield client
    finally:
        await client.close()


def registered(bot, groups):
    guild = register_commands(bot.tree, bot.access, [group(bot.access) for group in groups])
    return {cmd.name: cmd for cmd in bot.tree.get_commands(guild=guild)}


async def directory(command, role, group=None):
    i = interaction(role=role)
    i.response.is_done.return_value = False
    await command.callback(i, group)
    response = i.response.send_message.call_args.kwargs
    assert response["ephemeral"] and not response["allowed_mentions"].everyone
    return response["embed"].description


class Sample(CommandGroup, name="sample", description="Test-only extension"):
    @app_commands.command(description="Read a topic", extras={"access": "member"})
    async def read(self, i: discord.Interaction, topic: str):
        await reply(i, content=topic)

    @app_commands.command(description="Edit a topic")
    async def edit(self, i: discord.Interaction):
        await reply(i, content="Edited")


async def test_new_group_is_discoverable_and_admin_only_by_default(bot):
    commands = registered(bot, (Sample,))
    body = await directory(commands["help"], 0)
    assert "/sample read <topic>" in body and "/sample edit" not in body
    assert "/sample edit" in await directory(commands["help"], 20)
    i = interaction(role=10)
    i.command = commands["sample"].edit
    with pytest.raises(app_commands.CheckFailure):
        await i.command._invoke_with_namespace(i, SimpleNamespace())
    i.followup.send.assert_not_awaited()
    i.command = commands["sample"].read
    await i.command._invoke_with_namespace(i, SimpleNamespace(topic="Welcome"))
    assert i.followup.send.call_args.kwargs["content"] == "Welcome"
    await bot.command_error(i, RuntimeError("private details"))
    message = i.followup.send.call_args.kwargs["content"]
    assert "/help" in message and "/pods" not in message and "private details" not in message


async def test_duplicate_names_and_invalid_permissions_fail_before_sync(bot):
    class Typo(CommandGroup, name="typo", description="Invalid permissions"):
        default_access = "memeber"

        @app_commands.command(description="Invalid")
        async def invalid(self, i: discord.Interaction):
            pass

    with pytest.raises(ValueError, match="Invalid access"):
        registered(bot, (Typo,))
    with pytest.raises(app_commands.CommandAlreadyRegistered):
        registered(bot, (Sample, Sample))


async def test_large_directory_preserves_all_commands_in_private_attachment(bot):
    groups = [
        type(f"Module{n}", (Sample,), {}, name=f"module{n}", description="Test group") for n in range(60)
    ]
    commands = registered(bot, groups)
    i = interaction(role=20)
    await commands["help"].callback(i)
    response = i.followup.send.call_args.kwargs
    assert response["ephemeral"]
    text = response["file"].fp.read().decode()
    assert "/module0 read <topic>" in text and "/module59 edit" in text
