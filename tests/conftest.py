from __future__ import annotations

import csv
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from lead_intake.config import Config, load_config  # noqa: E402

SAMPLE = ROOT / "data" / "sample_leads.csv"


@pytest.fixture
def cfg(tmp_path: Path) -> Config:
    """The shipped config.yaml, pointed at a private copy of the sample sheet."""
    config = load_config(ROOT / "config.yaml")
    sheet = tmp_path / "leads_sheet.csv"
    shutil.copyfile(SAMPLE, sheet)
    config.csv_path = sheet
    config.database_path = tmp_path / "leads.db"
    return config


def read_grid(path: Path) -> list[list[str]]:
    with path.open(newline="", encoding="utf-8-sig") as fh:
        return list(csv.reader(fh))


def append_row(path: Path, values: dict[str, str]) -> None:
    grid = read_grid(path)
    header = grid[0]
    grid.append([values.get(h, "") for h in header])
    with path.open("w", newline="", encoding="utf-8") as fh:
        csv.writer(fh).writerows(grid)
