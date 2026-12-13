"""Copy to app/modules/hello.py and register hello in app/modules/__init__.py."""

import discord
from discord import app_commands

from app.framework import CommandGroup
from app.ui import reply


class Hello(CommandGroup, name="hello", description="A welcome from the club"):
    default_access = "member"

    @app_commands.command(description="Say hello to Smetch Bot")
    async def club(self, i: discord.Interaction):
        await reply(i, content="Welcome to the Smetch Rat Social Club!")


async def setup(access, resources):
    return [Hello(access)]
