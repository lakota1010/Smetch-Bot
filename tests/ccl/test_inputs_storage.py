import sqlite3
from io import BytesIO
from unittest.mock import patch

import pandas as pd
import pytest

from app.errors import UserError
from app.modules.ccl.engine import normalize_name
from app.modules.ccl.repository import Repository
from app.modules.ccl.roster import auto_resolve, check_identity, decode_attachment, parse_roster
from app.modules.ccl.spreadsheet import download, parse_spreadsheet


def test_input_forms(cfg):
    names = parse_roster("  van der Test\tÉlodie\r\nO’Neil   Sean\n\nTwin A  ", cfg)
    assert names == ["van der Test\tÉlodie", "O’Neil   Sean", "Twin A"]
    assert normalize_name("  VAN\tder Test ÉLODIE!") == "vandertestélodie"
    assert normalize_name("Straße") == "strasse"


@pytest.mark.parametrize(
    "text", ["", "A\nB", "Twin A\ntwin\tA\nC", "A\nB\n!!!", "A\nB\nC\x00", "A\nB\n" + "x" * 81]
)
def test_bad_rosters(cfg, text):
    with pytest.raises(UserError):
        parse_roster(text, cfg)


def test_oversized(cfg):
    with pytest.raises(UserError):
        parse_roster("a" * 17000, cfg)
    with pytest.raises(UserError):
        parse_roster("\n".join(f"Player {x}" for x in range(101)), cfg)


def test_attachments(cfg):
    assert decode_attachment("roster.TXT", 10, b"\xef\xbb\xbfA\nB\nC", cfg) == "A\nB\nC"
    for filename, size, data in [("a.exe", 1, b"a"), ("a.txt", 20000, b""), ("a.txt", 1, b"\xff")]:
        with pytest.raises(UserError):
            decode_attachment(filename, size, data, cfg)


def test_seed_idempotence(repo):
    assert len(repo.mappings()) == 37
    assert sum(r["pending"] for r in repo.mappings().values()) == 2
    repo.map("New Alias", "Existing Identity", 1)
    repo.map("Future Player", None, 1)
    repo.initialize()
    assert len(repo.mappings()) == 39
    assert repo.mappings()["futureplayer"]["pending"] == 1
    assert len(repo.audit_history()) == 2


def test_old_schema_migration(tmp_path, cfg):
    path = tmp_path / "old.db"
    with sqlite3.connect(path) as c:
        c.execute(
            "CREATE TABLE player_names(normalized_name TEXT PRIMARY KEY,input_name TEXT NOT NULL,spreadsheet_name TEXT,is_new INTEGER)"
        )
        c.execute("INSERT INTO player_names VALUES ('abc','ABC','Old',1)")
    repo = Repository(path, cfg.seed)
    repo.initialize()
    repo.initialize()
    assert len(repo.mappings()) == 1
    assert repo.mappings()["abc"]["pending"] == 1
    assert repo.mappings()["abc"]["spreadsheet_name"] is None


def test_resolution(repo):
    players = ["Member\t1", "Member 13", "Unknown Person", "Twin A", "Twin B", "Missing Person"]
    repo.map("Missing Person", "Gone", 9)
    resolved, reasons = auto_resolve(players, repo.mappings(), ["Alias 1", "Shared"])
    assert resolved == {"Member\t1": "Alias 1", "Twin A": "Shared"}
    assert len(reasons) == 4
    assert "already" in reasons["Twin B"]
    assert "Previously" in reasons["Member 13"]
    with pytest.raises(UserError):
        check_identity(resolved, "Twin B", "Shared")


def test_spreadsheet_validation():
    stream = BytesIO()
    pd.DataFrame([(1, 1, " A "), (2, 1, "B")], columns=["Week", "Pod ID", "Player"]).to_excel(
        stream, sheet_name="Data Entry", index=False
    )
    df, names = parse_spreadsheet(stream.getvalue(), "Data Entry")
    assert names == ["A", "B"]
    assert len(df) == 2
    with pytest.raises(UserError):
        parse_spreadsheet(stream.getvalue(), "Wrong Sheet")
    with pytest.raises(UserError):
        parse_spreadsheet(b"not xlsx", "Data Entry")
    bad = BytesIO()
    pd.DataFrame([(1, 2, 3)], columns=["x", "y", "z"]).to_excel(bad, index=False, sheet_name="Data Entry")
    with pytest.raises(UserError, match="first three"):
        parse_spreadsheet(bad.getvalue(), "Data Entry")


def test_download_failure(cfg):
    with patch("app.modules.ccl.spreadsheet.urlopen", side_effect=TimeoutError):
        with pytest.raises(UserError, match="download failed"):
            download(cfg)


def test_live_published_header_format():
    stream = BytesIO()
    pd.DataFrame([(1, 1, "A"), (1, 1, "B"), (1, 1, "C")], columns=["Week", "Pod ID", "Player Name"]).to_excel(
        stream, sheet_name="Data Entry", index=False
    )
    df, names = parse_spreadsheet(stream.getvalue(), "Data Entry")
    assert list(df.columns) == ["Week", "Pod ID", "Player"]
    assert names == ["A", "B", "C"]


def test_seed_cannot_be_runtime(cfg):
    with pytest.raises(UserError, match="immutable seed"):
        Repository(cfg.seed, cfg.seed).initialize()


def test_remove_compare_and_swap(repo):
    expected = repo.mappings()["member1"]
    repo.map(expected["input_name"], "Different", 1)
    with pytest.raises(UserError):
        repo.remove("member1", expected, 1)


def test_csv_formula_escape(repo):
    repo.map("=2+2", "@example", 1)
    assert "'=2+2" in repo.export_csv()
