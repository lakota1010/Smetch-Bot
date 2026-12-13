"""Guild command registration, access rules and the private command directory."""

import discord
from discord import app_commands

from app.errors import UserError
from app.ui import actor, reply, text_file


class CommandAccessError(app_commands.CheckFailure, UserError):
    """Route safe authorization failures from Discord checks to the bot's error handler."""


@app_commands.guild_only()
class CommandGroup(app_commands.Group):
    """One feature per group. New groups default to administrator access."""

    default_access = "admin"
    levels = ("member", "admin")
    category = "Social Club"
    error_hint = None

    def __init__(self, access):
        super().__init__()
        self.access = access
        for command in self.commands:
            if not isinstance(command, app_commands.Command):
                raise ValueError(f"/{self.name} must contain direct slash commands.")
            if self.access_for(command) not in self.levels:
                raise ValueError(f"Invalid access level for /{command.qualified_name}.")

    def access_for(self, command):
        return command.extras.get("access", self.default_access)

    async def interaction_check(self, interaction):
        command = getattr(interaction, "command", None)
        level = self.access_for(command) if command else self.default_access
        try:
            self.access.authorize(actor(interaction), level)
        except UserError as exc:
            raise CommandAccessError(str(exc)) from None
        return True


def _usage(command):
    parts = [f"/{command.qualified_name}"]
    for param in command.parameters:
        name = param.display_name
        parts.append(f"<{name}>" if param.required else f"[{name}]")
    return " ".join(parts)


def register_commands(tree, access, groups):
    """Register the complete set once, with a directory built from the same instances."""
    guild = discord.Object(id=access.guild_id)
    for group in groups:
        if not isinstance(group, CommandGroup):
            raise TypeError("Registered groups must inherit from CommandGroup.")
        tree.add_command(group, guild=guild)

    def visible_groups(user):
        access.authorize(user, "member")
        visible = {}
        for group in groups:
            for command in group.commands:
                try:
                    group.access.authorize(user, group.access_for(command))
                except UserError:
                    continue
                visible.setdefault(group.name, []).append(command)
        return visible

    @app_commands.command(name="help", description="Browse commands available to your roles")
    @app_commands.guild_only()
    @app_commands.describe(group="Show one command group")
    async def directory(i: discord.Interaction, group: str | None = None):
        visible = visible_groups(actor(i))
        if group is not None:
            name = group.strip().removeprefix("/").casefold()
            if name not in visible:
                raise UserError("No matching group is available to you. Use /help to see your commands.")
            visible = {name: visible[name]}

        lines = ["`/help [group]` — Browse all groups or choose one.", "`<required>` · `[optional]`"]
        if not visible:
            lines.append("No additional commands are available to your roles yet.")
        for name, commands in visible.items():
            lines.append(f"\n**{commands[0].parent.category} · /{name}**")
            lines.extend(f"`{_usage(command)}` — {command.description}" for command in commands)
        body = "\n".join(lines)
        if len(body) > 3900:
            await reply(
                i, content="Your command directory is attached.", file=text_file("commands.txt", body)
            )
        else:
            embed = discord.Embed(title="Smetch Bot · Smetch Rat Social Club", description=body)
            embed.add_field(
                name="Have a command idea?",
                value="[Contribute on GitHub](https://github.com/lakota1010/Smetch-Bot/blob/main/CONTRIBUTING.md)",
                inline=False,
            )
            await reply(i, embed=embed)

    @directory.autocomplete("group")
    async def suggest_groups(i: discord.Interaction, current: str):
        try:
            visible = visible_groups(actor(i))
        except UserError:
            return []
        query = current.strip().removeprefix("/").casefold()
        return [app_commands.Choice(name=f"/{name}", value=name) for name in visible if query in name][:25]

    tree.add_command(directory, guild=guild)
    return guild
