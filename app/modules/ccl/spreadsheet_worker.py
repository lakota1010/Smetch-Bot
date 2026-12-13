"""One killable spreadsheet load shared by generation and mapping commands."""

import asyncio
import logging
import multiprocessing
from dataclasses import dataclass

from app.errors import UserError
from app.modules.ccl.spreadsheet import download


@dataclass(frozen=True)
class SpreadsheetRequest:
    # Deliberately exclude the Discord token and database paths from the child.
    spreadsheet_url: str
    sheet_name: str
    spreadsheet_timeout: float


def _load_entry(pipe, request):
    try:
        pipe.send(("ok", download(request)))
    except UserError as exc:
        pipe.send(("error", str(exc)))
    except Exception as exc:
        logging.getLogger(__name__).warning("Spreadsheet worker failed: %s", type(exc).__name__)
        pipe.send(("error", "Spreadsheet processing failed. Check the workbook and retry."))
    finally:
        pipe.close()


class SpreadsheetLoader:
    def __init__(self, target=_load_entry):
        self.target = target
        self.jobs = {}
        self.closed = False

    async def load(self, key, config):
        if self.closed:
            raise UserError("Spreadsheet loading is shutting down. Try again after the bot restarts.")
        # No await between admission and registration: reject excess work rather
        # than building a queue of downloads or allowing admin calls to bypass it.
        if self.jobs:
            raise UserError("Another spreadsheet is loading. Retry shortly; no new download was started.")
        self.jobs[key] = asyncio.current_task()
        deadline = asyncio.get_running_loop().time() + config.spreadsheet_timeout
        request = SpreadsheetRequest(config.spreadsheet_url, config.sheet_name, config.spreadsheet_timeout)
        process = parent = child = receiver = None
        try:
            ctx = multiprocessing.get_context("spawn")
            parent, child = ctx.Pipe(duplex=False)
            process = ctx.Process(target=self.target, args=(child, request), daemon=True)
            process.start()
            child.close()
            # A pipe may be readable before its entire payload has arrived.
            # Receive off-loop; killing the sole writer also unblocks this read.
            receiver = asyncio.create_task(asyncio.to_thread(parent.recv))
            remaining = max(0, deadline - asyncio.get_running_loop().time())
            done, _ = await asyncio.wait({receiver}, timeout=remaining)
            if not done or asyncio.get_running_loop().time() >= deadline:
                raise UserError(
                    "Spreadsheet download and parsing exceeded the time limit. Retry or check the workbook size and connection."
                )
            kind, payload = receiver.result()
            if kind != "ok":
                raise UserError(payload)
            return payload
        except (EOFError, OSError, RuntimeError) as exc:
            logging.getLogger(__name__).warning("Spreadsheet process failed: %s", type(exc).__name__)
            raise UserError(
                "Spreadsheet worker could not start or stopped unexpectedly. Retry; contact an administrator if it repeats."
            ) from None
        finally:
            if child is not None:
                child.close()
            cleanup = asyncio.create_task(self._reap(process, parent, receiver))
            interrupted = False
            # Repeated cancellation must not abandon the process or the receiver
            # thread. Hold the admission slot until cleanup has actually finished.
            while not cleanup.done():
                try:
                    await asyncio.shield(cleanup)
                except asyncio.CancelledError:
                    interrupted = True
            cleanup.result()
            self.jobs.pop(key, None)
            if interrupted:
                raise asyncio.CancelledError

    @staticmethod
    async def _reap(process, parent, receiver):
        if process is not None and process.pid is not None:
            if process.is_alive():
                process.terminate()
            await asyncio.to_thread(process.join, 1)
            if process.is_alive():
                process.kill()
                await asyncio.to_thread(process.join, 1)
            if process.is_alive():
                # Fail closed: load() retains its occupied slot rather than
                # letting additional children accumulate after an OS failure.
                raise UserError(
                    "Spreadsheet worker could not be stopped. An administrator must restart the bot."
                )
        if receiver is not None:
            await asyncio.gather(receiver, return_exceptions=True)
        if parent is not None:
            parent.close()
        if process is not None:
            process.close()

    async def close(self):
        self.closed = True
        tasks = list(self.jobs.values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
