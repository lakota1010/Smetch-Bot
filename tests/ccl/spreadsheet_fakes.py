"""Spawn-safe child targets. All HTTP is replaced locally; no network is used."""

import os
import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from app.modules.ccl import spreadsheet
from app.modules.ccl.spreadsheet_worker import _load_entry


def offline_entry(pipe, request):
    url = urlparse(request.spreadsheet_url)
    query = parse_qs(url.query)
    mode = url.path.strip("/")
    fixture = Path(query["fixture"][0])
    marker = Path(query["marker"][0])
    assert set(vars(request)) == {"spreadsheet_url", "sheet_name", "spreadsheet_timeout"}

    def stalled(*args, **kwargs):
        # Publish the complete PID atomically; exists() can otherwise observe
        # the file between creation and write, especially in the full suite.
        staged = marker.with_suffix(".ready")
        staged.write_text(str(os.getpid()), encoding="ascii")
        staged.replace(marker)
        while True:
            time.sleep(0.02)

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def read(self, count):
            if mode == "read":
                return stalled()
            if mode == "oversized":
                return b"x" * count
            return fixture.read_bytes()[:count]

    def unexpected(*args, **kwargs):
        raise RuntimeError("private payload that must not escape the child")

    spreadsheet.urlopen = lambda *args, **kwargs: Response()
    if mode == "parse":
        spreadsheet.pd.read_excel = stalled
    elif mode == "unexpected":
        spreadsheet.pd.read_excel = unexpected
    elif mode == "abrupt":
        os._exit(7)
    elif mode == "oversized":
        spreadsheet.MAX_DOWNLOAD = 64
    _load_entry(pipe, request)


def large_result_entry(pipe, request):
    try:
        # Larger than OS pipe buffers: a blocking recv on the event loop would
        # make cancellation/progress fragile while results are transferred.
        pipe.send(("ok", (b"x" * (2 * 1024 * 1024), [])))
    finally:
        pipe.close()
