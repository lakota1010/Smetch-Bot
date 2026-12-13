import os
from dataclasses import dataclass, field


def number(key, default):
    try:
        return int(os.getenv(key, str(default)))
    except ValueError:
        raise ValueError(f"{key} must be an integer.") from None


def roles(key):
    try:
        values = frozenset(int(x.strip()) for x in os.getenv(key, "").split(",") if x.strip())
        if any(x <= 0 for x in values):
            raise ValueError
        return values
    except ValueError:
        raise ValueError(f"{key} must contain comma-separated role IDs.") from None


@dataclass(frozen=True)
class Config:
    token: str = field(repr=False)
    guild_id: int
    admin_roles: frozenset[int] = frozenset()
    log_level: str = "INFO"

    @classmethod
    def from_env(cls):
        cfg = cls(
            token=os.getenv("DISCORD_TOKEN", "").strip(),
            guild_id=number("DISCORD_GUILD_ID", 0),
            admin_roles=roles("DISCORD_ADMIN_ROLE_IDS"),
            log_level=os.getenv("LOG_LEVEL", "INFO").upper(),
        )
        if not cfg.token or cfg.guild_id <= 0:
            raise ValueError("Set DISCORD_TOKEN and DISCORD_GUILD_ID.")
        if cfg.log_level not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            raise ValueError("Invalid LOG_LEVEL.")
        return cfg
