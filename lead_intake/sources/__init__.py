"""Row sources. Add a new one by implementing describe/read_rows/write_status."""

from __future__ import annotations

from ..config import Config
from .base import Source, StatusUpdate
from .csv_source import CsvSource
from .gsheet_source import GoogleSheetSource


def source_from_config(cfg: Config) -> Source:
    if cfg.source_type == "csv":
        assert cfg.csv_path is not None
        return CsvSource(cfg.csv_path, cfg.columns)
    return GoogleSheetSource.from_config(cfg.gsheet, cfg.columns)


__all__ = ["CsvSource", "GoogleSheetSource", "Source", "StatusUpdate", "source_from_config"]
