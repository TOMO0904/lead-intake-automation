"""Test doubles: a fake gspread client and notifiers that record or fail."""

from __future__ import annotations

import re
from email.message import EmailMessage


def _col_index(letters: str) -> int:
    n = 0
    for ch in letters:
        n = n * 26 + (ord(ch) - 64)
    return n - 1


class FakeWorksheet:
    """Implements only what GoogleSheetSource uses, with gspread's signatures."""

    def __init__(self, title: str, grid: list[list[str]], gid: int = 123456) -> None:
        self.title = title
        self.id = gid
        self.grid = [list(r) for r in grid]
        self.col_count = max((len(r) for r in grid), default=0)
        self.batch_calls: list[list[dict]] = []
        self.fail_next_write = False

    def get_all_values(self) -> list[list[str]]:
        width = self.col_count
        return [r + [""] * (width - len(r)) for r in (list(x) for x in self.grid)]

    def add_cols(self, cols: int) -> None:
        self.col_count += cols

    def batch_update(self, data, raw: bool = True, **_: object) -> dict:
        if self.fail_next_write:
            self.fail_next_write = False
            raise ConnectionError("simulated Sheets API outage")
        data = list(data)
        self.batch_calls.append(data)
        for item in data:
            m = re.fullmatch(r"([A-Z]+)(\d+)", item["range"])
            assert m, item["range"]
            col, row = _col_index(m.group(1)), int(m.group(2)) - 1
            if col >= self.col_count:
                raise ValueError(f"range {item['range']} exceeds grid limits")
            while len(self.grid) <= row:
                self.grid.append([])
            line = self.grid[row]
            line.extend([""] * (col + 1 - len(line)))
            line[col] = item["values"][0][0]
        return {"totalUpdatedCells": len(data)}


class FakeSpreadsheet:
    def __init__(self, key: str, worksheets: dict[str, FakeWorksheet]) -> None:
        self.id = key
        self._ws = worksheets

    def worksheet(self, title: str) -> FakeWorksheet:
        return self._ws[title]


class FakeClient:
    def __init__(self, spreadsheets: dict[str, FakeSpreadsheet]) -> None:
        self._sheets = spreadsheets

    def open_by_key(self, key: str) -> FakeSpreadsheet:
        return self._sheets[key]


class RecordingNotifier:
    def __init__(self) -> None:
        self.sent: list[EmailMessage] = []

    def send(self, msg: EmailMessage) -> None:
        self.sent.append(msg)


class FailingNotifier:
    """Fails for the given recipients (or all), records the rest."""

    def __init__(self, fail_for: set[str] | None = None) -> None:
        self.fail_for = fail_for
        self.sent: list[EmailMessage] = []

    def send(self, msg: EmailMessage) -> None:
        if self.fail_for is None or msg["To"] in self.fail_for:
            raise ConnectionRefusedError("simulated SMTP outage")
        self.sent.append(msg)
