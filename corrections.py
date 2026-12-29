"""UTC observation keys and read/modify/write handling for correction tables."""

from __future__ import annotations

import csv
import math
import os
import re
import stat
import tempfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

PARAM_KEYS = ("px0", "px1", "py0", "py1")
COLUMNS = {
    "Time": ("Time", "time", "DATE-OBS"),
    "px0": ("px0", "px0_smooth"),
    "px1": ("px1",),
    "py0": ("py0", "py0_smooth"),
    "py1": ("py1",),
}
_TIME = re.compile(
    r"(\d{4}-\d\d-\d\d)[T ](\d{2}:\d{2}:\d{2}|\d{6})(?:\.(\d+))?(Z|[+-]\d\d:?\d\d)?"
)


def normalize_time(value: str | None) -> str | None:
    """Return a canonical UTC key without losing digits beyond microseconds."""
    match = _TIME.fullmatch((value or "").strip())
    if not match:
        return None
    date, clock, digits, zone = match.groups()
    try:
        dt = datetime.fromisoformat(f"{date}T{clock}{zone or 'Z'}").astimezone(timezone.utc)
    except (ValueError, OverflowError):
        return None
    fraction = (digits or "").rstrip("0")
    return dt.replace(tzinfo=None).isoformat() + (f".{fraction}" if fraction else "")


def filename_time(filename: str) -> str | None:
    match = re.search(r"\d{4}-\d{2}-\d{2}T\d{6}(?:\.\d+)?Z", filename)
    return normalize_time(match.group()) if match else None


def _row_time(row):
    for key in COLUMNS["Time"]:
        timestamp = normalize_time(row.get(key))
        if timestamp:
            return timestamp
    return None


class CorrectionTable:
    """One snapshot. Only exact duplicates compete, and the last valid row wins."""

    def __init__(self, path: Path, observation_times: Iterable[str]):
        self.path = path
        self.fields = list(COLUMNS)
        self.raw = []
        if path.is_file() and path.stat().st_size:
            with path.open(newline="", encoding="utf-8-sig") as stream:
                reader = csv.DictReader(stream)
                self.fields = reader.fieldnames or self.fields
                self.raw = list(reader)

        self.keys = {
            name: next((alias for alias in aliases if alias in self.fields), name)
            for name, aliases in COLUMNS.items()
        }
        self.times = [_row_time(row) for row in self.raw]
        self.rows = {}
        self.indices = {}
        for index, (time, row) in enumerate(zip(self.times, self.raw)):
            if time is None:
                continue
            try:
                values = {
                    key: 0.0 if key in ("px1", "py1") and key not in self.fields
                    else float(row[self.keys[key]])
                    for key in PARAM_KEYS
                }
            except (KeyError, TypeError, ValueError):
                continue
            if all(math.isfinite(v) for v in values.values()):
                self.rows[time] = {"Time": time, **values}
                self.indices[time] = index

        # Old tables stored whole seconds even for fractional DATE-OBS. Only
        # associate a legacy row when neither side has a competing timestamp.
        observations = dict.fromkeys(observation_times)
        counts = Counter(t[:19] for t in observations)
        fractional = {t[:19] for t in self.times if t and len(t) > 19}
        self.legacy = {}
        for t in observations:
            second = t[:19]
            if (t != second and counts[second] == 1 and second in self.rows
                    and second not in fractional):
                self.legacy[t] = second
        if self.legacy:
            exact = {old: new for new, old in self.legacy.items()}
            self.rows = {
                exact.get(time, time): {**row, "Time": exact.get(time, time)}
                for time, row in self.rows.items()
            }

    def _ensure_columns(self) -> None:
        # Backfill *only* newly introduced columns. Existing blanks still
        # denote invalid fits and must never silently become valid zeros.
        for name, key in self.keys.items():
            if key not in self.fields:
                self.fields.append(key)
                if name in ("px1", "py1"):
                    for row in self.raw:
                        row[key] = "0"

    def add_new(self, proposals: dict[str, dict[str, float]]) -> None:
        """Append only new times, preserving all existing rows in one atomic write."""
        if set(proposals).intersection(self.rows):
            raise ValueError("A proposed time is already committed. Reload and review the CSV.")
        self._ensure_columns()
        for time, params in proposals.items():
            self.raw.append({self.keys["Time"]: time,
                             **{self.keys[k]: f"{params[k]:.16e}" for k in PARAM_KEYS}})
        self._save()

    def commit(self, time: str, params: dict[str, float]) -> None:
        self._ensure_columns()
        target = self.legacy.get(time, time)
        matches = [i for i, t in enumerate(self.times) if t == target]
        if matches:
            index = self.indices.get(target, matches[-1])
            row = self.raw[index]
            self.raw = [r for i, r in enumerate(self.raw) if self.times[i] != target or i == index]
        else:
            row = {}
            self.raw.append(row)
        row[self.keys["Time"]] = time
        for name in PARAM_KEYS:
            row[self.keys[name]] = f"{params[name]:.16e}"
        self._save()

    def remove(self, time: str) -> bool:
        if time not in self.rows:
            return False
        target = self.legacy.get(time, time)
        self.raw = [r for t, r in zip(self.times, self.raw) if t != target]
        self._save()
        return True

    def _save(self) -> None:
        # A reader sees either complete version, even if serialization fails.
        self.path.parent.mkdir(parents=True, exist_ok=True)
        stream = tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="", dir=self.path.parent, delete=False
        )
        temp = Path(stream.name)
        try:
            with stream:
                writer = csv.DictWriter(stream, fieldnames=self.fields)
                writer.writeheader()
                writer.writerows(self.raw)
            if self.path.exists():
                temp.chmod(stat.S_IMODE(self.path.stat().st_mode))
            os.replace(temp, self.path)
        finally:
            temp.unlink(missing_ok=True)
