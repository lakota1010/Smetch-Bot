"""Killable spawned workers: no Discord objects or SQLite connections cross processes."""

import asyncio
import itertools
import multiprocessing
import time

from app.errors import UserError
from app.modules.ccl.engine import generate_pods, get_pod_sizes, pair_key

STOPPED = "Optimization was canceled or the worker stopped. Use /pods status."


def optimize(players, counts, previous, trials, new_count):
    result = generate_pods(players, get_pod_sizes(len(players)), counts, previous, trials)
    scores = dict.fromkeys(players, 0)
    pod_scores, repeats = [], 0
    for pod in result["pods"]:
        total = 0
        for a, b in itertools.combinations(pod, 2):
            key = pair_key(a, b)
            penalty = counts.get(key, 0) ** 2 + (10 if key in previous else 0)
            scores[a] += penalty
            scores[b] += penalty
            total += penalty
            repeats += key in previous
        pod_scores.append(total)
    result.update(
        players=len(players),
        number_of_pods=len(result["pods"]),
        pod_sizes=[len(p) for p in result["pods"]],
        historical_pairs=len(counts),
        previous_week_pairs=len(previous),
        repeated_previous_week_pairs=repeats,
        new_players=new_count,
        individual_scores=scores,
        pod_scores=pod_scores,
    )
    return result


def _entry(pipe, args):
    try:
        pipe.send(("ok", optimize(*args)))
    except BaseException as exc:
        pipe.send(("error", type(exc).__name__))
    finally:
        pipe.close()


class Workers:
    def __init__(self, concurrency=1, timeout=120):
        self.slots = asyncio.Semaphore(concurrency)
        self.timeout = timeout
        self.jobs = {}

    async def run(self, sid, args):
        if self.slots.locked():
            raise UserError("Optimization capacity is busy. Try again shortly.")
        async with self.slots:
            ctx = multiprocessing.get_context("spawn")
            parent, child = ctx.Pipe(duplex=False)
            process = ctx.Process(target=_entry, args=(child, args), daemon=True)
            process.start()
            child.close()
            self.jobs[sid] = process
            deadline = time.monotonic() + self.timeout
            try:
                while time.monotonic() < deadline:
                    if parent.poll():
                        # A closed writer can also make poll() report a readable pipe.
                        try:
                            kind, result = parent.recv()
                        except (EOFError, OSError):
                            raise UserError(STOPPED) from None
                        if kind != "ok":
                            raise UserError(
                                "Optimization worker failed. Cancel this session and retry; contact an administrator if it repeats."
                            )
                        return result
                    if not process.is_alive():
                        raise UserError(STOPPED)
                    await asyncio.sleep(0.1)
                raise UserError("Optimization exceeded the time limit. Start again with fewer trials.")
            finally:
                if process.is_alive():
                    process.terminate()
                await asyncio.to_thread(process.join, 5)
                parent.close()
                self.jobs.pop(sid, None)
                process.close()

    def cancel(self, sid):
        process = self.jobs.get(sid)
        if process is not None and process.is_alive():
            process.terminate()

    def close(self):
        for sid in list(self.jobs):
            self.cancel(sid)
