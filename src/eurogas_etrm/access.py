"""The organisation's market access: where it is registered to act and who it has onboarded.

One flat table, one row per access, keyed by an ``access_id`` that is given once and never
reused for anything else:

- ``tso``: registered as a shipper with a transmission system operator;
- ``terminal``: a user of an LNG terminal;
- ``storage``: a customer of a storage operator or facility;
- ``hub``: allowed to trade, and to notify trades, at a virtual trading point;
- ``platform``: a member of an exchange or of a capacity booking platform;
- ``counterparty``: a counterparty onboarded for bilateral business.

The list is a CSV file an administrator keeps (``examples/market_access.example.csv`` shows
the shape with invented rows). :func:`read` checks a file line by line, :func:`against` checks
it against the version before it (a key never disappears and never changes its meaning),
:func:`export_csv` writes the checked list in the column order EurogasNexus Core imports as
``etrm.market_access.v1`` and :func:`export_json` writes the same rows for any other system.
The table and its keys are meant to move unchanged into another trade system later.

The list says where the organisation may act, not how it signs in: it holds no password,
token, certificate or account number, and a file with such a column is refused whole.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import re
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path

MARKET_ACCESS_CONTRACT_VERSION = "etrm.market_access.v1"

KINDS = ("tso", "terminal", "storage", "hub", "platform", "counterparty")
#: ``active``: in force within its dates. ``pending``: applied for, not usable yet.
#: ``suspended``: held but not usable now. ``ended``: over; the row stays so its key is kept.
STATUSES = ("active", "pending", "suspended", "ended")

REQUIRED_COLUMNS = ("access_id", "kind", "party", "status")
OPTIONAL_COLUMNS = ("valid_from", "valid_to", "party_name", "reference")
COLUMNS = REQUIRED_COLUMNS + OPTIONAL_COLUMNS

#: Column names that would carry a secret or bank details; a file with one is refused whole.
_FORBIDDEN = re.compile(
    r"pass(word|phrase)?|secret|token|api_?key|private_?key|certificate|credential|pin\b|"
    r"iban|account_?(no|number)|swift|bic\b",
    re.IGNORECASE,
)
_ACCESS_ID = re.compile(r"^[A-Z0-9][A-Z0-9_.-]{2,63}$")
_HUB = re.compile(r"^[A-Z0-9]{2,12}$")
_MAX = {"party": 128, "party_name": 160, "reference": 128}


@dataclass(frozen=True)
class Access:
    """One row of the list."""

    access_id: str
    kind: str
    party: str
    status: str
    valid_from: date | None = None
    valid_to: date | None = None
    party_name: str = ""
    reference: str = ""

    def in_force(self, on: date) -> bool:
        """Whether the access can be used on gas day ``on``."""

        if self.status != "active":
            return False
        if self.valid_from is not None and on < self.valid_from:
            return False
        return self.valid_to is None or on <= self.valid_to

    def as_row(self) -> dict[str, str]:
        return {
            "access_id": self.access_id,
            "kind": self.kind,
            "party": self.party,
            "status": self.status,
            "valid_from": self.valid_from.isoformat() if self.valid_from else "",
            "valid_to": self.valid_to.isoformat() if self.valid_to else "",
            "party_name": self.party_name,
            "reference": self.reference,
        }


@dataclass(frozen=True)
class Problem:
    """Something wrong with a file; ``line`` 1 is the header."""

    line: int
    code: str
    message: str
    access_id: str = ""

    def __str__(self) -> str:
        key = f" {self.access_id}" if self.access_id else ""
        return f"line {self.line}{key}: {self.message} [{self.code}]"


@dataclass(frozen=True)
class AccessList:
    """A file as read: the rows that passed and everything that is wrong with it."""

    rows: tuple[Access, ...] = ()
    problems: tuple[Problem, ...] = ()

    @property
    def ok(self) -> bool:
        return not self.problems

    def in_force(self, on: date, kind: str | None = None) -> tuple[Access, ...]:
        return tuple(
            row for row in self.rows if row.in_force(on) and (kind is None or row.kind == kind)
        )


def _day(text: str, name: str) -> date | None:
    if not text:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(f"{name} {text!r} is not a date (YYYY-MM-DD)") from exc


def _overlap(a: Access, b: Access) -> bool:
    first = max(a.valid_from or date.min, b.valid_from or date.min)
    last = min(a.valid_to or date.max, b.valid_to or date.max)
    return first <= last


def read(text: str) -> AccessList:
    """Check a CSV file (UTF-8, header row, comma-separated) and return its rows.

    Every problem is returned, not only the first. A row with a problem is left out of
    ``rows``; a problem on line 1 is about the file as a whole.
    """

    lines = list(csv.reader(io.StringIO(text.lstrip("﻿"))))
    lines = [line for line in lines if any(cell.strip() for cell in line)]
    if not lines:
        return AccessList(problems=(Problem(1, "file_empty", "the file holds no header row"),))
    header = [cell.strip().lower() for cell in lines[0]]
    problems: list[Problem] = []
    for name in header:
        if _FORBIDDEN.search(name):
            problems.append(
                Problem(
                    1,
                    "column_forbidden",
                    f"column {name!r} is not taken: the list holds no secrets or bank details",
                )
            )
        elif name not in COLUMNS:
            problems.append(Problem(1, "column_unknown", f"column {name!r} is not known"))
    for name in REQUIRED_COLUMNS:
        if name not in header:
            problems.append(Problem(1, "column_missing", f"column {name!r} is required"))
    if len(set(header)) != len(header):
        problems.append(Problem(1, "column_repeated", "a column is named twice"))
    if problems:
        return AccessList(problems=tuple(problems))

    rows: list[tuple[int, Access]] = []
    seen: dict[str, int] = {}
    for number, raw in enumerate(lines[1:], start=2):
        if len(raw) > len(header):
            problems.append(Problem(number, "cells_extra", "more cells than the header names"))
            continue
        cells = dict(zip(header, (cell.strip() for cell in raw), strict=False))
        access_id = cells.get("access_id", "").upper()
        try:
            row = _row(cells, access_id)
        except ValueError as exc:
            code, _, message = str(exc).partition("|")
            problems.append(Problem(number, code, message, access_id))
            continue
        if access_id in seen:
            problems.append(
                Problem(
                    number,
                    "key_repeated",
                    f"access_id is already used on line {seen[access_id]}",
                    access_id,
                )
            )
            continue
        seen[access_id] = number
        rows.append((number, row))

    # The same access given twice for the same days leaves it unclear which row holds.
    kept: list[Access] = []
    for number, row in rows:
        clash = next(
            (
                other
                for other in kept
                if (other.kind, other.party.casefold()) == (row.kind, row.party.casefold())
                and "ended" not in (other.status, row.status)
                and _overlap(other, row)
            ),
            None,
        )
        if clash is not None:
            problems.append(
                Problem(
                    number,
                    "access_repeated",
                    f"{row.kind} {row.party!r} is already listed for these days as "
                    f"{clash.access_id}",
                    row.access_id,
                )
            )
            continue
        kept.append(row)
    return AccessList(rows=tuple(kept), problems=tuple(problems))


def _row(cells: dict[str, str], access_id: str) -> Access:
    """One row, or ``ValueError("code|message")``."""

    if not _ACCESS_ID.match(access_id):
        raise ValueError(
            "key_invalid|access_id must be 3 to 64 characters: letters, digits, '.', '_', '-'"
        )
    kind = cells.get("kind", "").lower()
    if kind not in KINDS:
        raise ValueError(f"kind_invalid|kind must be one of {', '.join(KINDS)}")
    party = cells.get("party", "")
    if not party:
        raise ValueError("value_required|party is required")
    if kind == "hub":
        party = party.upper()
        if not _HUB.match(party):
            raise ValueError("party_invalid|a hub is named by its code (TTF, NBP, THE)")
    status = cells.get("status", "").lower()
    if status not in STATUSES:
        raise ValueError(f"status_invalid|status must be one of {', '.join(STATUSES)}")
    for name, limit in _MAX.items():
        if len(cells.get(name, "")) > limit:
            raise ValueError(f"value_too_long|{name} is at most {limit} characters")
    try:
        valid_from = _day(cells.get("valid_from", ""), "valid_from")
        valid_to = _day(cells.get("valid_to", ""), "valid_to")
    except ValueError as exc:
        raise ValueError(f"date_invalid|{exc}") from exc
    if valid_from and valid_to and valid_to < valid_from:
        raise ValueError("dates_reversed|valid_to is before valid_from")
    return Access(
        access_id=access_id,
        kind=kind,
        party=party,
        status=status,
        valid_from=valid_from,
        valid_to=valid_to,
        party_name=cells.get("party_name", ""),
        reference=cells.get("reference", ""),
    )


def against(previous: AccessList, current: AccessList) -> tuple[Problem, ...]:
    """What breaks the keys between the version before and this one.

    A key stays in the list for good (an access that is over is marked ``ended``, not
    deleted) and keeps its kind and party, so a system that took the earlier list can take
    this one row for row.
    """

    now = {row.access_id: row for row in current.rows}
    problems: list[Problem] = []
    for old in previous.rows:
        new = now.get(old.access_id)
        if new is None:
            problems.append(
                Problem(
                    1,
                    "key_removed",
                    "the row is gone; mark an access that is over as ended instead",
                    old.access_id,
                )
            )
        elif (new.kind, new.party.casefold()) != (old.kind, old.party.casefold()):
            problems.append(
                Problem(
                    1,
                    "key_reused",
                    f"was {old.kind} {old.party!r}, now {new.kind} {new.party!r}; "
                    "give a new access its own access_id",
                    old.access_id,
                )
            )
    return tuple(problems)


def _sorted(rows: Iterable[Access]) -> list[Access]:
    return sorted(
        rows, key=lambda row: (KINDS.index(row.kind), row.party.casefold(), row.access_id)
    )


def export_csv(rows: Iterable[Access]) -> str:
    """The list as ``etrm.market_access.v1``: one header row, rows in a fixed order."""

    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=list(COLUMNS), lineterminator="\n")
    writer.writeheader()
    for row in _sorted(rows):
        writer.writerow(row.as_row())
    return out.getvalue()


def export_json(rows: Iterable[Access]) -> str:
    """The same rows as JSON, for a system that does not take CSV."""

    document = {
        "contract": MARKET_ACCESS_CONTRACT_VERSION,
        "key": "access_id",
        "columns": list(COLUMNS),
        "rows": [row.as_row() for row in _sorted(rows)],
    }
    return json.dumps(document, indent=2, ensure_ascii=False) + "\n"


#: The names the package exports (``eurogas_etrm.read_access_list`` and so on).
AccessProblem = Problem
read_access_list = read
check_access_keys = against
export_access_csv = export_csv
export_access_json = export_json


# --------------------------------------------------------------------------- command line


def _load(path: str) -> AccessList:
    return read(Path(path).read_text(encoding="utf-8-sig"))


def _checked(args: argparse.Namespace) -> tuple[AccessList, list[Problem]]:
    current = _load(args.file)
    problems = list(current.problems)
    if getattr(args, "previous", None):
        previous = _load(args.previous)
        if not previous.ok:
            problems.append(
                Problem(1, "previous_invalid", f"{args.previous} does not pass the check itself")
            )
        problems.extend(against(previous, current))
    return current, problems


def main(argv: Sequence[str] | None = None) -> int:
    """``python -m eurogas_etrm.access_cli check|export|show FILE``; 0 when the file is sound."""

    parser = argparse.ArgumentParser(
        prog="python -m eurogas_etrm.access_cli",
        description="Check, export or show the organisation's market access list.",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    for name, text in (
        ("check", "say what is wrong with the file"),
        ("export", "write the checked list for another system"),
    ):
        command = commands.add_parser(name, help=text)
        command.add_argument("file")
        command.add_argument("--previous", help="the version before, to check the keys against")
    export = commands.choices["export"]
    export.add_argument("--format", choices=("csv", "json"), default="csv")
    export.add_argument("--out", help="write here (default: standard output)")
    show = commands.add_parser("show", help="list what is in force on a gas day")
    show.add_argument("file")
    show.add_argument("--on", help="gas day, YYYY-MM-DD (default: today)")
    args = parser.parse_args(argv)

    if args.command == "show":
        current = _load(args.file)
        on = date.fromisoformat(args.on) if args.on else date.today()
        for problem in current.problems:
            print(problem, file=sys.stderr)
        for kind in KINDS:
            names = [row.party_name or row.party for row in _sorted(current.in_force(on, kind))]
            print(f"{kind}: {', '.join(names) if names else 'none in force'}")
        return 0 if current.ok else 1

    current, problems = _checked(args)
    for problem in problems:
        print(problem, file=sys.stderr)
    if problems:
        print(f"{len(problems)} problem(s); nothing exported", file=sys.stderr)
        return 1
    if args.command == "check":
        print(f"{len(current.rows)} row(s), no problems")
        return 0
    text = export_json(current.rows) if args.format == "json" else export_csv(current.rows)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
        print(f"{len(current.rows)} row(s) written to {args.out}")
    else:
        sys.stdout.write(text)
    return 0
