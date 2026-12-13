from dataclasses import replace
from unittest.mock import AsyncMock

import pandas as pd
import pytest

from app.access import Actor
from app.modules.ccl.config import Config
from app.modules.ccl.repository import Repository
from app.modules.ccl.service import Service
from app.modules.ccl.worker import optimize

ROSTER = "\n".join(f"Member    {n}" for n in range(1, 16))


def synthetic_seed(path):
    # Twelve confirmed roster entries, two pending and one missing.
    import sqlite3
    from contextlib import closing

    from app.modules.ccl.engine import normalize_name

    rows = [(f"Member {n}", f"Alias {n}" if n <= 12 else None) for n in range(1, 15)]
    rows.extend([("Twin A", "Shared"), ("Twin B", "Shared")])
    rows.extend((f"Extra {n}", f"Extra alias {n}") for n in range(21))
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(
            "CREATE TABLE player_names (normalized_name TEXT PRIMARY KEY, input_name TEXT, spreadsheet_name TEXT, pending INTEGER)"
        )
        db.executemany(
            "INSERT INTO player_names VALUES (?,?,?,?)",
            [(normalize_name(name), name, target, int(target is None)) for name, target in rows],
        )
    return path


@pytest.fixture
def cfg(tmp_path):
    return replace(
        Config(),
        seed=synthetic_seed(tmp_path / "seed.db"),
        guild_id=123,
        channel_id=456,
        organizer_roles=frozenset({10}),
        admin_roles=frozenset({20}),
        database=tmp_path / "runtime.db",
        default_trials=50,
    )


@pytest.fixture
def repo(cfg):
    result = Repository(cfg.database, cfg.seed)
    result.initialize()
    return result


@pytest.fixture
def actor():
    return Actor(123, 789, frozenset({10}))


@pytest.fixture
def historical(repo):
    names = sorted({r["spreadsheet_name"] for r in repo.mappings().values() if r["spreadsheet_name"]})
    df = pd.DataFrame(
        [(week, index // 4 + 1, name) for week in (1, 2, 3, 6) for index, name in enumerate(names)],
        columns=["Week", "Pod ID", "Player"],
    )
    return df, names


class InlineWorker:
    def __init__(self):
        self.canceled = []

    async def run(self, sid, args):
        return optimize(*args)

    def cancel(self, sid):
        self.canceled.append(sid)


@pytest.fixture
def svc(cfg, repo, historical):
    loader = AsyncMock()
    loader.load.return_value = historical
    return Service(cfg, repo, InlineWorker(), loader=loader)


@pytest.fixture
def workbook(tmp_path):
    path = tmp_path / "history.xlsx"
    pd.DataFrame(
        [(1, 1, " A "), (1, 1, "B"), (1, 1, "C")], columns=["Week", "Pod ID", "Player Name"]
    ).to_excel(path, sheet_name="Data Entry", index=False)
    return path
