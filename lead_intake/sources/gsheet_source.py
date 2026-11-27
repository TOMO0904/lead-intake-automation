"""Google Sheets source via gspread and a service account.

Only the small part of the gspread API used here is needed, so tests pass in a
fake client with the same methods (see tests/fakes.py). Running against a real
sheet needs your own service account; see README "Using a real Google Sheet".
"""

from __future__ import annotations

from typing import Any

from ..models import SourceRow
from .base import WRITEBACK_FIELDS, StatusUpdate, column_letter, header_index, rows_from_grid


class GoogleSheetSource:
    def __init__(self, client: Any, spreadsheet_id: str, worksheet: str, columns: dict[str, str]) -> None:
        self.spreadsheet_id = spreadsheet_id
        self.worksheet_name = worksheet
        self.columns = columns
        self.ws = client.open_by_key(spreadsheet_id).worksheet(worksheet)

    @classmethod
    def from_config(cls, gsheet: dict[str, Any], columns: dict[str, str]) -> "GoogleSheetSource":
        import gspread  # imported lazily: not needed for the CSV source or tests

        client = gspread.service_account(filename=gsheet["service_account_file"])
        return cls(client, gsheet["spreadsheet_id"], gsheet["worksheet"], columns)

    def describe(self) -> str:
        return f"gsheet:{self.worksheet_name}"

    def link_for(self, row_number: int) -> str:
        return (
            f"https://docs.google.com/spreadsheets/d/{self.spreadsheet_id}/edit"
            f"#gid={self.ws.id}&range=A{row_number}"
        )

    def read_rows(self) -> list[SourceRow]:
        return rows_from_grid(self.ws.get_all_values(), self.columns, self.link_for)

    def write_status(self, updates: list[StatusUpdate]) -> int:
        if not updates:
            return 0
        header = self.ws.get_all_values()[0]
        index = header_index(header, self.columns)
        new_headers = []
        for field in WRITEBACK_FIELDS:
            if field not in index:
                index[field] = len(header) + len(new_headers)
                new_headers.append((index[field], self.columns[field]))
        needed = max(index[f] for f in WRITEBACK_FIELDS) + 1
        if needed > self.ws.col_count:
            self.ws.add_cols(needed - self.ws.col_count)

        data = [{"range": f"{column_letter(i)}1", "values": [[title]]} for i, title in new_headers]
        for u in updates:
            for field, value in (("status", u.status), ("lead_id", u.lead_id), ("processed_at", u.processed_at)):
                data.append({"range": f"{column_letter(index[field])}{u.row_number}", "values": [[value]]})
        # One API call for all cells; RAW so Sheets does not reinterpret the text.
        self.ws.batch_update(data, raw=True)
        return len(updates)
