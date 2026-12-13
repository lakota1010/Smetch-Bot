import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from app.config import number, roles


@dataclass(frozen=True)
class Config:
    guild_id: int = 0
    organizer_roles: frozenset[int] = frozenset()
    admin_roles: frozenset[int] = frozenset()
    channel_id: int = 0
    database: Path = Path("data/player_names.db")
    seed: Path | None = None
    default_trials: int = 100_000
    max_trials: int = 1_000_000
    max_players: int = 100
    max_jobs: int = 1
    worker_timeout: int = 120
    session_minutes: int = 30
    spreadsheet_timeout: int = 60
    spreadsheet_url: str = ""
    sheet_name: str = "Data Entry"
    display_historical: bool = False
    max_roster_bytes: int = 16_384

    @classmethod
    def from_env(cls, access):
        seed = os.getenv("CCL_SEED_PATH", "").strip()
        cfg = cls(
            guild_id=access.guild_id,
            admin_roles=access.admin_roles,
            seed=Path(seed) if seed else None,
            organizer_roles=roles("DISCORD_ORGANIZER_ROLE_IDS"),
            channel_id=number("DISCORD_PODS_CHANNEL_ID", 0),
            database=Path(os.getenv("DATABASE_PATH", "data/player_names.db")),
            default_trials=number("DEFAULT_TRIALS", 100000),
            max_trials=number("MAX_TRIALS", 1000000),
            max_players=number("MAX_PLAYERS", 100),
            max_jobs=number("MAX_CONCURRENT_GENERATIONS", 1),
            worker_timeout=number("WORKER_TIMEOUT_SECONDS", 120),
            session_minutes=number("SESSION_TIMEOUT_MINUTES", 30),
            spreadsheet_timeout=number("SPREADSHEET_TIMEOUT_SECONDS", 60),
            spreadsheet_url=os.getenv("SPREADSHEET_URL", "").strip(),
            sheet_name=os.getenv("SPREADSHEET_SHEET_NAME", "Data Entry"),
            display_historical=os.getenv("DISPLAY_HISTORICAL_NAMES", "false").lower() == "true",
        )
        if cfg.channel_id <= 0 or not cfg.admin_roles:
            raise ValueError("Set DISCORD_PODS_CHANNEL_ID and DISCORD_ADMIN_ROLE_IDS for CCL.")
        if not 1 <= cfg.default_trials <= cfg.max_trials <= 10_000_000:
            raise ValueError("Require 1 <= DEFAULT_TRIALS <= MAX_TRIALS <= 10000000.")
        if not 3 <= cfg.max_players <= 100 or not 1 <= cfg.max_jobs <= 4:
            raise ValueError("MAX_PLAYERS must be 3..100; MAX_CONCURRENT_GENERATIONS must be 1..4.")
        if (
            not 1 <= cfg.worker_timeout <= 300
            or not 1 <= cfg.spreadsheet_timeout <= 120
            or not 1 <= cfg.session_minutes <= 1440
        ):
            raise ValueError(
                "Worker timeout: 1..300s; spreadsheet timeout: 1..120s; session: 1..1440 minutes."
            )
        if number("PREVIOUS_WEEK_PENALTY", 10) != 10:
            raise ValueError("League rules require PREVIOUS_WEEK_PENALTY=10.")
        url = urlparse(cfg.spreadsheet_url)
        if url.scheme != "https" or not url.hostname or not cfg.sheet_name.strip():
            raise ValueError("Spreadsheet URL must use HTTPS and worksheet name must be nonempty.")
        return cfg
