"""
The normalised grid: what the file-worker extracts from an uploaded questionnaire.

Untrusted files (XLSX, CSV) are parsed once, in the hardened file-worker, into this plain JSON
form and stored next to the original. Everything downstream (structure detection, the mapping
preview, question extraction) reads the grid, never the raw file, so the API process does not
parse untrusted spreadsheets.

Rows and columns are 1-based like spreadsheets: `cell(sheet, row=1, col="A")`.
"""

from __future__ import annotations

import gzip
import re
from typing import Literal

from pydantic import BaseModel, Field

MAX_ROWS = 6000
MAX_COLS = 40
MAX_CELL_CHARS = 4000

_CELL = re.compile(r"^([A-Z]{1,3})([1-9][0-9]*)$")
_RANGE = re.compile(r"^\$?([A-Z]{1,3})\$?([1-9][0-9]*)(?::\$?([A-Z]{1,3})\$?([1-9][0-9]*))?$")


def col_index(letters: str) -> int:
    """'A' -> 1, 'Z' -> 26, 'AA' -> 27."""
    n = 0
    for ch in letters.upper():
        if not "A" <= ch <= "Z":
            raise ValueError(f"invalid column {letters!r}")
        n = n * 26 + (ord(ch) - 64)
    return n


def col_letter(index: int) -> str:
    """1 -> 'A', 27 -> 'AA'."""
    if index < 1:
        raise ValueError("columns start at 1")
    out = ""
    while index:
        index, rem = divmod(index - 1, 26)
        out = chr(65 + rem) + out
    return out


def parse_cell(ref: str) -> tuple[str, int]:
    match = _CELL.match(ref.upper())
    if not match:
        raise ValueError(f"invalid cell reference {ref!r}")
    return match.group(1), int(match.group(2))


class Validation(BaseModel):
    """A list data-validation (dropdown): the cells it covers and its allowed values."""

    ranges: list[str]
    values: list[str]

    def covers(self, col: str, row: int) -> bool:
        c = col_index(col)
        for rng in self.ranges:
            match = _RANGE.match(rng.upper())
            if not match:
                continue
            c1, r1 = col_index(match.group(1)), int(match.group(2))
            c2 = col_index(match.group(3)) if match.group(3) else c1
            r2 = int(match.group(4)) if match.group(4) else r1
            if c1 <= c <= c2 and r1 <= row <= r2:
                return True
        return False


class Sheet(BaseModel):
    name: str
    hidden: bool = False
    rows: list[list[str | None]] = Field(default_factory=list)
    validations: list[Validation] = Field(default_factory=list)
    truncated: bool = False

    @property
    def max_row(self) -> int:
        return len(self.rows)

    @property
    def max_col(self) -> int:
        return max((len(r) for r in self.rows), default=0)

    def cell(self, row: int, col: str) -> str | None:
        if row < 1 or row > len(self.rows):
            return None
        values = self.rows[row - 1]
        index = col_index(col)
        if index > len(values):
            return None
        value = values[index - 1]
        return value if value and value.strip() else None

    def allowed_values(self, col: str, row: int) -> list[str] | None:
        for validation in self.validations:
            if validation.values and validation.covers(col, row):
                return validation.values
        return None


class Grid(BaseModel):
    format: Literal["xlsx", "csv"]
    sheets: list[Sheet]

    def sheet(self, name: str) -> Sheet:
        for sheet in self.sheets:
            if sheet.name == name:
                return sheet
        raise KeyError(name)

    def dumps(self) -> bytes:
        return gzip.compress(self.model_dump_json().encode(), compresslevel=6)

    @classmethod
    def loads(cls, data: bytes) -> Grid:
        return cls.model_validate_json(gzip.decompress(data))
