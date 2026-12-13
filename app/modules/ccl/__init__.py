"""Optional Competitive Commander League module."""

import asyncio
import logging
import os
from contextlib import suppress


def enabled():
    flag = os.getenv("CCL_ENABLED")
    if flag is None:
        # Older installations already identify their announcement channel.
        return bool(os.getenv("DISCORD_PODS_CHANNEL_ID", "").strip())
    if flag.strip().lower() not in ("true", "false"):
        raise ValueError("CCL_ENABLED must be true or false.")
    return flag.strip().lower() == "true"


async def _sweep(service):
    while True:
        await asyncio.sleep(30)
        try:
            await service.sweep()
        except Exception as exc:
            logging.getLogger(__name__).error("Session sweep failed: %s", type(exc).__name__)


async def _stop(task):
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task


async def setup(access, resources):
    if not enabled():
        return []

    from .config import Config

    config = Config.from_env(access)
    try:
        from .commands import Players, Pods
        from .service import Service
    except ModuleNotFoundError as exc:
        if exc.name not in {"pandas", "openpyxl", "defusedxml", "numpy"}:
            raise
        raise ValueError("Install app/modules/ccl/requirements.txt to enable CCL.") from None
    from .repository import Repository
    from .worker import Workers

    repo = Repository(config.database, config.seed)
    workers = Workers(config.max_jobs, config.worker_timeout)
    resources.callback(workers.close)
    service = Service(config, repo, workers)
    resources.push_async_callback(service.close)
    await service.db(repo.initialize)
    await service.db(repo.recover)
    resources.push_async_callback(_stop, asyncio.create_task(_sweep(service), name="ccl-expiry"))
    return [Pods(service), Players(service)]
