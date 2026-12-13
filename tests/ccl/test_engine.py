import itertools
import json
import random
from pathlib import Path

import pandas as pd
import pytest

from app.modules.ccl import engine

# Recorded from the original league engine with synthetic Player N inputs.
EXPECTED = json.loads(Path(__file__).with_name("expected.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize(
    "n,expected",
    [
        (3, [3]),
        (4, [4]),
        (5, [5]),
        (6, [3, 3]),
        (7, [3, 4]),
        (8, [4, 4]),
        (9, [4, 5]),
        (10, [3, 3, 4]),
        (11, [3, 4, 4]),
        (12, [4, 4, 4]),
        (13, [4, 4, 5]),
        (14, [3, 3, 4, 4]),
        (15, [3, 4, 4, 4]),
        (16, [4, 4, 4, 4]),
    ],
)
def test_sizes(n, expected):
    assert sorted(engine.get_pod_sizes(n)) == expected


@pytest.mark.parametrize("n", [0, 1, 2, -1])
def test_invalid_counts(n):
    with pytest.raises(ValueError):
        engine.get_pod_sizes(n)


@pytest.mark.parametrize("trials", [0, -1, 1.5, True])
def test_invalid_trials(trials):
    with pytest.raises(ValueError):
        engine.generate_pods(["a", "b", "c"], [3], {}, set(), trials)


def test_scoring_and_history():
    df = pd.DataFrame(
        [
            (1, 1, "A"),
            (1, 1, "B"),
            (1, 1, "B"),
            (2, 1, "A"),
            (2, 1, "B"),
            (2, 1, "C"),
            (3, 1, "A"),
            (3, 1, "B"),
            (4, 1, "A"),
            (4, 1, "B"),
        ],
        columns=["Week", "Pod ID", "Player"],
    )
    resolved = {"incoming a": "A", "incoming b": "B", "incoming c": "C"}
    counts, prev = engine.get_historical_data(df, 3, resolved)
    assert counts == {
        ("incoming a", "incoming b"): 2,
        ("incoming a", "incoming c"): 1,
        ("incoming b", "incoming c"): 1,
    }
    assert prev == set(counts)
    assert counts[("incoming a", "incoming b")] == 2
    assert len(prev) == 3
    assert engine.score_pods([list(resolved)], counts, prev) == (25, 36)
    assert engine.score_pods([["a", "b", "c"]], {("a", "b"): 3}, {("a", "b")}) == (19, 19)


@pytest.mark.parametrize("seed", [0, 1, 42, 919])
@pytest.mark.parametrize("n", [3, 7, 15, 32])
def test_seeded_exact_regression(seed, n):
    players = [f"Player {i}" for i in range(n)]
    counts = {
        engine.pair_key(a, b): (i % 4) + 1
        for i, (a, b) in enumerate(itertools.combinations(players, 2))
        if i % 3
    }
    prev = {k for i, k in enumerate(counts) if i % 5 == 0}
    args = (players, engine.get_pod_sizes(n), counts, prev, 300)
    expected = EXPECTED[f"{n}-{seed}"]
    random.seed(seed)
    actual = engine.generate_pods(*args)
    actual.pop("elapsed_time")
    assert actual == expected
    assert sorted(p for pod in actual["pods"] for p in pod) == sorted(players)


def test_reservoir_tie_selection(monkeypatch):
    assignments = [[["a", "b", "c"]], [["c", "a", "b"]], [["b", "c", "a"]]]
    iterator = iter(assignments)
    calls = []
    monkeypatch.setattr(engine, "assign_groups", lambda *args: next(iterator))
    monkeypatch.setattr(engine.random, "randrange", lambda count: calls.append(count) or 0)
    result = engine.generate_pods(["a", "b", "c"], [3], {}, set(), 3)
    assert calls == [2, 3]
    assert result["pods"] == assignments[-1]


def test_lexicographic_priority(monkeypatch):
    scores = iter([(9, 10), (8, 100), (8, 90), (9, 1)])
    monkeypatch.setattr(engine, "test_assignment", lambda *args: next(scores))
    result = engine.generate_pods(["a", "b", "c"], [3], {}, set(), 4)
    assert (result["best_maximum_overlap"], result["best_total_overlap"]) == (8, 90)
