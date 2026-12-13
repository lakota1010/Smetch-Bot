"""Shared server and role checks. Modules can extend these with their own rules."""

from dataclasses import dataclass

from app.errors import UserError


@dataclass(frozen=True)
class Actor:
    guild: int
    user: int
    roles: frozenset[int]


@dataclass(frozen=True)
class Access:
    guild_id: int
    admin_roles: frozenset[int]

    def authorize(self, actor, level="member"):
        if actor.guild != self.guild_id:
            raise UserError("This bot is restricted to its configured server.")
        if level not in ("member", "admin"):
            raise UserError("This command has an invalid access level.")
        if level == "admin" and not actor.roles & self.admin_roles:
            raise UserError("A configured bot administrator role is required.")
