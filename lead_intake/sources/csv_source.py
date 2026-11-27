"""A local CSV file standing in for the Google Sheet (demo, tests, exports)."""

from __future__ import annotations

import csv
import os
import tempfile
from pathlib import Path

from ..models import SourceRow
from .base import WRITEBACK_FIELDS, StatusUpdate, header_index, rows_from_grid


class CsvSource:
    def __init__(self, path: str | Path, columns: dict[str, str]) -> None:
        self.path = Path(path)
        self.columns = columns

    def describe(self) -> str:
        return f"csv:{self.path.name}"

    def link_for(self, row_number: int) -> str:
        # File name only (no absolute path), so emails do not leak local folders.
        return f"{self.path.name}#row={row_number}"

    def _read_grid(self) -> list[list[str]]:
        if not self.path.is_file():
            raise FileNotFoundError(f"input CSV not found: {self.path}")
        with self.path.open(newline="", encoding="utf-8-sig") as fh:
            return [row for row in csv.reader(fh)]

    def read_rows(self) -> list[SourceRow]:
        return rows_from_grid(self._read_grid(), self.columns, self.link_for)

    def write_status(self, updates: list[StatusUpdate]) -> int:
        if not updates:
            return 0
        grid = self._read_grid()
        header = grid[0]
        index = header_index(header, self.columns)
        for field in WRITEBACK_FIELDS:
            if field not in index:
                header.append(self.columns[field])
                index[field] = len(header) - 1
        width = len(header)
        for update in updates:
            pos = update.row_number - 1
            if pos >= len(grid):
                continue
            row = grid[pos]
            row.extend([""] * (width - len(row)))
            row[index["status"]] = update.status
            row[index["lead_id"]] = update.lead_id
            row[index["processed_at"]] = update.processed_at
        for row in grid[1:]:
            row.extend([""] * (width - len(row)))
        # Write to a temp file and swap it in, so a crash never leaves half a file.
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".tmp-", suffix=".csv")
        try:
            with os.fdopen(fd, "w", newline="", encoding="utf-8") as fh:
                csv.writer(fh).writerows(grid)
            os.replace(tmp, self.path)
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)
        return len(updates)
