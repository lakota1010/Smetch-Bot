import logging
from io import BytesIO
from urllib.request import Request, urlopen
from zipfile import BadZipFile, ZipFile

import pandas as pd

from app.errors import UserError
from app.modules.ccl.roster import validate_name

MAX_DOWNLOAD = 20 * 1024 * 1024


def parse_spreadsheet(data, sheet_name):
    try:
        with ZipFile(BytesIO(data)) as archive:
            if sum(x.file_size for x in archive.infolist()) > 100 * 1024 * 1024:
                raise UserError("Spreadsheet expands beyond 100 MB; reduce its size.")
        df = pd.read_excel(BytesIO(data), sheet_name=sheet_name, usecols=[0, 1, 2], engine="openpyxl")
        if list(df.columns) not in (["Week", "Pod ID", "Player"], ["Week", "Pod ID", "Player Name"]):
            raise UserError(
                "The first three worksheet columns must be Week, Pod ID, Player (or Player Name)."
            )
        df.columns = ["Week", "Pod ID", "Player"]
        df = df.dropna(subset=["Week", "Pod ID", "Player"]).copy()
        df["Week"] = pd.to_numeric(df["Week"], errors="coerce")
        df = df.dropna(subset=["Week"])
        df["Player"] = df["Player"].astype(str).str.strip()
        df = df[df["Player"] != ""]
        if df.empty or len(df) > 100_000:
            raise UserError("Spreadsheet contains no usable rows or exceeds 100,000 rows.")
        if ((df["Week"] % 1 != 0) | (df["Week"] < 1)).any():
            raise UserError("Spreadsheet week numbers must be positive integers.")
        if (df.groupby(["Week", "Pod ID"])["Player"].nunique() > 5).any():
            raise UserError(
                "A historical Week/Pod ID group has more than five distinct players. Correct the spreadsheet pod IDs before generating."
            )
        names = sorted(df["Player"].unique().tolist(), key=str.casefold)
        for name in names:
            validate_name(name)
        return df, names
    except UserError:
        raise
    except (ValueError, KeyError, BadZipFile, OSError):
        raise UserError(
            f"Cannot read worksheet {sheet_name!r}. Verify the XLSX export and column layout."
        ) from None


def download(config):
    try:
        request = Request(config.spreadsheet_url, headers={"User-Agent": "SmetchRatBot/1.0"})
        with urlopen(request, timeout=config.spreadsheet_timeout) as response:
            data = response.read(MAX_DOWNLOAD + 1)
        if len(data) > MAX_DOWNLOAD:
            raise UserError("Spreadsheet download exceeds 20 MB.")
        return parse_spreadsheet(data, config.sheet_name)
    except UserError:
        raise
    except Exception as exc:
        logging.getLogger(__name__).warning("Spreadsheet retrieval failed: %s", type(exc).__name__)
        raise UserError(
            "Spreadsheet download failed or timed out. Check the published XLSX URL and retry. No pods were generated."
        ) from None
