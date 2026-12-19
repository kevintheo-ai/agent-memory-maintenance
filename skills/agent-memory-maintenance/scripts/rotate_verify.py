#!/usr/bin/env python3
"""Programmatic line-balance verifier for lossless topic-file rotations."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import asdict, dataclass, field
from itertools import product
from pathlib import Path

from markdown_parse import frontmatter_end

DUP_MIN_CHARS = 60
# Frontmatter stamps get a new value on every rotation, so the old one may disappear.
STAMP_RE = re.compile(r"^(?:updated|modified|originSessionId):")
TABLE_ROW_RE = re.compile(r"^\s*\||\s\|\s")
TABLE_RULE_RE = re.compile(r"^[|:\s-]+$")


@dataclass(frozen=True)
class RotationReport:
    """Verification summary comparing pristine snapshots against rotated core and history files."""

    ok: bool
    core_lines: int = 0
    history_lines: int = 0
    missing_lines: list[str] = field(default_factory=list)
    duplicate_lines: list[str] = field(default_factory=list)
    added_non_meta_lines: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, object]:
        """Serialize rotation verification summary to JSON-safe dictionary."""
        return asdict(self)


def _raw_lines(path: Path) -> list[str]:
    """Read all lines of a file; undecodable bytes stay visible, so a changed byte is a changed line."""
    if not path.is_file():
        return []
    return path.read_text(encoding="utf-8-sig", errors="backslashreplace").splitlines()


def _content(lines: list[str]) -> list[str]:
    """Return the non-empty lines with their indentation, leaving out the frontmatter date stamps."""
    head = range(1, frontmatter_end(lines) or 1)
    return [
        line.rstrip()
        for i, line in enumerate(lines)
        if line.strip() and not (i in head and STAMP_RE.match(line))
    ]


def _is_rotation_note(line: str) -> bool:
    """Return True for lines a rotation is expected to add: its header, the pointer, separators."""
    return (
        bool(TABLE_RULE_RE.match(line))
        or line.startswith("## Rotated ")
        or "history.md" in line
    )


def _split_pattern(line: str) -> str:
    """Build a pattern for the line in which every gap between words may also be a line break."""
    parts = re.split(r"(\s+)", line.strip())
    pattern = re.escape(line[: len(line) - len(line.lstrip())] + parts[0])
    for gap, word in zip(parts[1::2], parts[2::2]):
        pattern += f"(?:{re.escape(gap)}|\\n[ \\t]*){re.escape(word)}"
    return f"^{pattern}$"


def _was_split(line: str, text: str, unclaimed: Counter[str]) -> bool:
    """Return True if a line survives as consecutive shorter lines, and claim those pieces."""
    if TABLE_ROW_RE.search(line):
        return False
    for match in re.finditer(_split_pattern(line), text, re.M):
        pieces = Counter(match.group(0).split("\n"))
        if not pieces - unclaimed:
            unclaimed.subtract(pieces)
            return True
    return False


def _missing_inputs(
    snapshots: list[Path], rotated: list[Path], first_rotation: bool
) -> list[str]:
    """List the files the comparison needs but cannot find; both lists hold core, then history."""
    (snap_core, snap_history), (core, history) = snapshots, rotated
    errors: list[str] = []
    if not snap_core.parent.is_dir():
        errors.append(f"Snapshot directory not found: {snap_core.parent}")
    if not snap_core.is_file():
        errors.append(f"Pre-rotation core backup missing: {snap_core}")
    if not snap_history.is_file() and not first_rotation:
        errors.append(
            f"Pre-rotation history backup missing: {snap_history} (if {history.name} did not exist before, pass --first-rotation)"
        )
    if not core.is_file():
        errors.append(f"Rotated core file missing: {core}")
    if not history.is_file():
        errors.append(f"Rotated history file missing: {history}")
    return errors


def _unusable_inputs(snapshots: list[Path], rotated: list[Path]) -> list[str]:
    """List files compared with themselves and files that lost their frontmatter header."""
    errors: list[str] = []
    if rotated[0].samefile(rotated[1]):
        errors.append(f"Core and history are the same file: {rotated[0]}")
    for snapshot, live in product(snapshots, rotated):
        if snapshot.is_file() and snapshot.samefile(live):
            errors.append(f"Snapshot and rotated file are the same file: {live}")
    for snapshot, live in zip(snapshots, rotated):
        if frontmatter_end(_raw_lines(snapshot)) and not frontmatter_end(
            _raw_lines(live)
        ):
            errors.append(f"Frontmatter header was lost: {live}")
    return errors


def verify_rotation(
    snapshot_dir: Path,
    core_path: Path,
    history_path: Path,
    first_rotation: bool = False,
) -> RotationReport:
    """Verify that rotating core_path into history_path lost no content lines and left no long duplicates."""
    snapshots = [snapshot_dir / core_path.name, snapshot_dir / history_path.name]
    rotated = [core_path, history_path]
    errors = _missing_inputs(snapshots, rotated, first_rotation) or _unusable_inputs(
        snapshots, rotated
    )
    if errors:
        return RotationReport(ok=False, errors=errors)

    core_raw, history_raw = _raw_lines(core_path), _raw_lines(history_path)
    new_core, new_history = _content(core_raw), _content(history_raw)
    before = Counter(
        line for snapshot in snapshots for line in _content(_raw_lines(snapshot))
    )
    after = Counter(new_core + new_history)

    unclaimed = after - before
    text = "\n".join([*new_core, "\0", *new_history])
    lost = sorted((before - after).elements(), key=len, reverse=True)
    missing = [line for line in lost if not _was_split(line, text, unclaimed)]
    added = +unclaimed
    duplicates = sorted(
        line
        for line, count in added.items()
        if len(line) > DUP_MIN_CHARS
        and before[line] + count > 1
        and not TABLE_RULE_RE.match(line)
    )

    return RotationReport(
        ok=not missing and not duplicates,
        core_lines=len(core_raw),
        history_lines=len(history_raw),
        missing_lines=missing,
        duplicate_lines=duplicates,
        added_non_meta_lines=[
            line for line in added.elements() if not _is_rotation_note(line)
        ],
    )
