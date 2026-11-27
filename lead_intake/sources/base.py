"""Common pieces for row sources (CSV file, Google Sheet)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from ..models import SourceRow

WRITEBACK_FIELDS = ("status", "lead_id", "processed_at")
REQUIRED_HEADERS = ("submitted_at", "name", "email")


@dataclass
class StatusUpdate:
    row_number: int
    status: str
    lead_id: str
    processed_at: str


class Source(Protocol):
    def describe(self) -> str: ...

    def read_rows(self) -> list[SourceRow]: ...

    def write_status(self, updates: list[StatusUpdate]) -> int: ...


def header_index(header: list[str], columns: dict[str, str]) -> dict[str, int]:
    """Map internal field names to column positions (case/space-insensitive)."""
    normalized = {str(h).strip().lower(): i for i, h in enumerate(header)}
    found = {}
    for field, title in columns.items():
        idx = normalized.get(title.strip().lower())
        if idx is not None:
            found[field] = idx
    missing = [columns[f] for f in REQUIRED_HEADERS if f not in found]
    if missing:
        raise ValueError(f"sheet is missing required column(s): {', '.join(missing)}")
    return found


def rows_from_grid(grid: list[list[str]], columns: dict[str, str], link_for) -> list[SourceRow]:
    """Turn a list of rows (first row = header) into SourceRow objects."""
    if not grid:
        return []
    index = header_index(grid[0], columns)
    rows = []
    for offset, cells in enumerate(grid[1:]):
        if not any(str(c).strip() for c in cells):
            continue  # blank row
        values = {f: "" for f in columns}  # optional columns missing from the sheet read as ""
        values.update({f: (str(cells[i]) if i < len(cells) else "") for f, i in index.items()})
        row_number = offset + 2
        rows.append(SourceRow(row_number=row_number, values=values, link=link_for(row_number)))
    return rows


def column_letter(index: int) -> str:
    """0 -> A, 25 -> Z, 26 -> AA."""
    letters = ""
    index += 1
    while index:
        index, rem = divmod(index - 1, 26)
        letters = chr(65 + rem) + letters
    return letters
