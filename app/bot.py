"""Smetch Bot owns the Discord connection and the lifetime of installed modules."""

from contextlib import AsyncExitStack

import discord
from discord import app_commands

from app.access import Access
from app.framework import register_commands
from app.modules import MODULES
from app.ui import report_error


class Bot(discord.Client):
    def __init__(self, config, *, modules=MODULES):
        intents = discord.Intents.none()
        intents.guilds = True
        super().__init__(intents=intents, allowed_mentions=discord.AllowedMentions.none())
        self.access = Access(config.guild_id, config.admin_roles)
        self.modules = modules
        self.resources = AsyncExitStack()
        self.tree = app_commands.CommandTree(self)
        self.tree.on_error = self.command_error

    async def setup_hook(self):
        groups = []
        async with AsyncExitStack() as startup:
            for module in self.modules:
                groups.extend(await module.setup(self.access, startup))
            guild = register_commands(self.tree, self.access, groups)
            await self.tree.sync(guild=guild)
            self.resources = startup.pop_all()

    async def command_error(self, interaction, error):
        group = getattr(interaction.command, "parent", None)
        await report_error(
            interaction, getattr(error, "original", error), hint=getattr(group, "error_hint", None)
        )

    async def close(self):
        try:
            await self.resources.aclose()
        finally:
            await super().close()
