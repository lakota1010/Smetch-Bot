"""Run with python -m app.modules.ccl.benchmark. No network or credentials required."""

import itertools
import json
import platform
import random
import statistics

from app.modules.ccl.engine import get_pod_sizes, pair_key
from app.modules.ccl.worker import optimize


def main():
    measurements = []
    for n in (15, 32, 64, 100):
        names = [f"Player {i}" for i in range(n)]
        counts = {
            pair_key(a, b): (i % 5) + 1
            for i, (a, b) in enumerate(itertools.combinations(names, 2))
            if i % 3 == 0
        }
        previous = {k for i, k in enumerate(counts) if i % 7 == 0}
        elapsed = []
        for seed in (41, 42, 43):
            random.seed(seed)
            result = optimize(names, counts, previous, 100000, 0)
            elapsed.append(result["elapsed_time"])
        measurements.append(
            {
                "players": n,
                "pod_sizes": get_pod_sizes(n),
                "trials": 100000,
                "runs_seconds": elapsed,
                "median_seconds": statistics.median(elapsed),
                "estimated_1000000_trials_seconds": statistics.median(elapsed) * 10,
            }
        )
    # Exercise the actual maximum as well as estimates.
    names = [f"Player {i}" for i in range(100)]
    counts = {
        pair_key(a, b): (i % 5) + 1 for i, (a, b) in enumerate(itertools.combinations(names, 2)) if i % 3 == 0
    }
    previous = {k for i, k in enumerate(counts) if i % 7 == 0}
    random.seed(44)
    maximum = optimize(names, counts, previous, 1000000, 0)
    print(
        json.dumps(
            {
                "python": platform.python_version(),
                "platform": platform.platform(),
                "processor": platform.processor(),
                "measurements": measurements,
                "actual_maximum": {"players": 100, "trials": 1000000, "seconds": maximum["elapsed_time"]},
                "default_trials": 100000,
                "max_trials": 1000000,
                "worker_timeout_seconds": 120,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
