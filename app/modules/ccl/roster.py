import unicodedata
from difflib import SequenceMatcher

from app.errors import UserError
from app.modules.ccl.engine import normalize_name


def validate_name(name):
    name = name.strip()
    if not name or len(name) > 80 or not normalize_name(name):
        raise UserError("Each name must contain letters or numbers and be at most 80 characters.")
    if any(unicodedata.category(c).startswith("C") and c != "\t" for c in name):
        raise UserError("Names cannot contain control or invisible formatting characters.")
    return name


def parse_roster(text, config):
    if len(text.encode("utf-8")) > config.max_roster_bytes:
        raise UserError(f"Roster exceeds {config.max_roster_bytes} UTF-8 bytes.")
    players = [validate_name(line) for line in text.splitlines() if line.strip()]
    if not 3 <= len(players) <= config.max_players:
        raise UserError(f"Provide between 3 and {config.max_players} players, one per line.")
    seen = {}
    for name in players:
        key = normalize_name(name)
        if key in seen:
            raise UserError(f"Duplicate names: {seen[key]!r} and {name!r}. Remove the duplicate entry.")
        seen[key] = name
    return players


def decode_attachment(filename, size, data, config):
    if not filename.lower().endswith(".txt"):
        raise UserError("Upload a UTF-8 .txt file with one player per line.")
    if size > config.max_roster_bytes or len(data) > config.max_roster_bytes:
        raise UserError(f"Roster attachment must be at most {config.max_roster_bytes} bytes.")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise UserError("Save the roster as UTF-8 text and upload it again.") from None


def auto_resolve(players, mappings, historical_names):
    lookup = {}
    for name in historical_names:
        lookup.setdefault(normalize_name(name), []).append(name)
    resolved, reasons = {}, {}
    for name in players:
        saved = mappings.get(normalize_name(name))
        if not saved:
            reasons[name] = "No saved mapping."
        elif saved["pending"]:
            reasons[name] = "Previously marked as new; review again."
        else:
            matches = lookup.get(normalize_name(saved["spreadsheet_name"] or ""), [])
            if len(matches) != 1:
                reasons[name] = "Saved identity is absent or ambiguous in the spreadsheet."
            elif any(normalize_name(x) == normalize_name(matches[0]) for x in resolved.values() if x):
                reasons[name] = (
                    "Saved identity is already assigned to another roster entry; choose a different identity."
                )
            else:
                resolved[name] = matches[0]
    return resolved, reasons


def check_identity(resolved, incoming, selected):
    if selected is not None:
        for other, target in resolved.items():
            if other != incoming and target and normalize_name(target) == normalize_name(selected):
                raise UserError(
                    f"{selected!r} is already assigned to {other!r}. Choose another identity or correct that mapping."
                )


def suggested_names(incoming, names, query=""):
    if query:
        return [n for n in names if normalize_name(query) in normalize_name(n)]
    return sorted(
        names,
        key=lambda n: (
            -SequenceMatcher(None, normalize_name(incoming), normalize_name(n)).ratio(),
            n.casefold(),
        ),
    )
