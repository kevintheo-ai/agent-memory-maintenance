#!/usr/bin/env python3
"""Shared finding type, file parsing, and the checks on MEMORY.md, topic files, and the inbox."""

from __future__ import annotations

import re
import time
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path

from markdown_parse import parse_frontmatter, read_text, without_code_blocks

MEMORY_LINE_WARN = 180
MEMORY_LINE_MAX = 200
MEMORY_CHAR_WARN = 22_000
MEMORY_CHAR_MAX = 24_400
TOPIC_LINE_WARN = 150
TOPIC_LINE_SPLIT = 300
HISTORY_LINE_WARN = 1500
MONSTER_LINE_CHARS = 4000
STALE_DAYS = 14
INBOX_MAX_OPEN = 30

TASK_RE = re.compile(r"^([ \t]*)[-*+] \[([ xX/])\] (.+)$", re.M)
VALID_STATUSES = {"active", "paused", "archived"}
VALID_PRIORITIES = {"high", "medium", "low"}
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


@dataclass(frozen=True)
class Finding:
    """Single deterministic maintenance finding with severity, category, target, and action."""

    severity: str
    category: str
    path: str
    message: str
    fix: str

    def to_dict(self) -> dict[str, str]:
        """Serialize finding into a plain JSON-friendly dictionary."""
        return asdict(self)


def is_topic_file(path: Path) -> bool:
    """Return True when a markdown file in memory_dir counts as a project topic file."""
    name = path.name
    if path.suffix != ".md":
        return False
    if name in {"MEMORY.md", "README.md", "maintenance.md"}:
        return False
    return not (
        name.startswith(("feedback_", "reference_")) or name.endswith("-history.md")
    )


def check_memory_index(memory_dir: Path) -> list[Finding]:
    """Check MEMORY.md against the line-count and size limits of agent loaders."""
    index = memory_dir / "MEMORY.md"
    if not index.is_file():
        return [
            Finding(
                "CRITICAL",
                "memory_index",
                str(index),
                "MEMORY.md is missing",
                "Create a compact MEMORY.md routing table.",
            )
        ]
    text = read_text(index)
    lines = len(text.splitlines())
    chars = len(text)
    size = index.stat().st_size
    findings: list[Finding] = []
    if lines > MEMORY_LINE_MAX:
        findings.append(
            Finding(
                "CRITICAL",
                "memory_index",
                str(index),
                f"MEMORY.md has {lines} lines (limit {MEMORY_LINE_MAX})",
                "Move details into topic files and keep MEMORY.md as pointers.",
            )
        )
    elif lines > MEMORY_LINE_WARN:
        findings.append(
            Finding(
                "MEDIUM",
                "memory_index",
                str(index),
                f"MEMORY.md has {lines} lines (warning at {MEMORY_LINE_WARN})",
                "Trim notes before it crosses 200 lines.",
            )
        )
    if chars > MEMORY_CHAR_MAX:
        findings.append(
            Finding(
                "CRITICAL",
                "memory_index",
                str(index),
                f"MEMORY.md has {chars} chars (truncation cliff ~{MEMORY_CHAR_MAX})",
                "Move archive/reference lists into a linked index file.",
            )
        )
    elif size > MEMORY_CHAR_MAX:
        findings.append(
            Finding(
                "MEDIUM",
                "memory_index",
                str(index),
                f"MEMORY.md has {chars} chars but {size} bytes (limit ~{MEMORY_CHAR_MAX})",
                "Trim it: a loader that counts bytes cuts this file off.",
            )
        )
    elif chars > MEMORY_CHAR_WARN:
        findings.append(
            Finding(
                "MEDIUM",
                "memory_index",
                str(index),
                f"MEMORY.md has {chars} chars (warning at {MEMORY_CHAR_WARN})",
                "Leave at least 2 KB of headroom below the loader cutoff.",
            )
        )
    return findings


def _days_since(updated: str, now_ts: float) -> int | None:
    """Return the age of a YYYY-MM-DD date in days, or None when it is not a real date."""
    if not DATE_RE.match(updated):
        return None
    try:
        return (date.fromtimestamp(now_ts) - date.fromisoformat(updated)).days
    except ValueError:
        return None


def _check_topic_frontmatter(path: Path, text: str, now_ts: float) -> list[Finding]:
    """Check frontmatter syntax, status, date, staleness, and priority of one topic file."""
    fm, fm_errors = parse_frontmatter(text)
    findings = [
        Finding(
            "HIGH",
            "frontmatter",
            str(path),
            err,
            "Quote values containing colons or double quotes.",
        )
        for err in fm_errors
    ]
    if fm is None:
        if not fm_errors:
            findings.append(
                Finding(
                    "LOW",
                    "frontmatter",
                    str(path),
                    "Missing YAML frontmatter (status, updated)",
                    "Add top-level status and updated: YYYY-MM-DD fields.",
                )
            )
        return findings
    status, updated, prio = (
        fm.get("status", ""),
        fm.get("updated", ""),
        fm.get("priority", ""),
    )
    age_days = _days_since(updated, now_ts)
    if status not in VALID_STATUSES:
        findings.append(
            Finding(
                "LOW",
                "frontmatter",
                str(path),
                f"Missing or invalid status '{status}'",
                "Set status to active, paused, or archived.",
            )
        )
    if age_days is None:
        findings.append(
            Finding(
                "LOW",
                "frontmatter",
                str(path),
                f"Missing or invalid updated date '{updated}'",
                "Set updated to YYYY-MM-DD.",
            )
        )
    elif status == "active" and age_days > STALE_DAYS:
        findings.append(
            Finding(
                "LOW",
                "staleness",
                str(path),
                f"Active topic file last updated {age_days} days ago",
                "Refresh status/priorities or switch status to paused.",
            )
        )
    if prio and prio not in VALID_PRIORITIES:
        findings.append(
            Finding(
                "LOW",
                "frontmatter",
                str(path),
                f"Non-standard priority '{prio}'",
                "Use high, medium, or low.",
            )
        )
    return findings


def _check_single_topic(path: Path, now_ts: float) -> list[Finding]:
    """Run size, monster-line, frontmatter, and duplicate-task checks on one topic file."""
    text = read_text(path)
    lines = text.splitlines()
    findings: list[Finding] = []
    if len(lines) > TOPIC_LINE_SPLIT:
        findings.append(
            Finding(
                "HIGH",
                "topic_size",
                str(path),
                f"{path.name} has {len(lines)} lines (split limit {TOPIC_LINE_SPLIT})",
                "Rotate older logs verbatim into <name>-history.md.",
            )
        )
    elif len(lines) > TOPIC_LINE_WARN:
        findings.append(
            Finding(
                "MEDIUM",
                "topic_size",
                str(path),
                f"{path.name} has {len(lines)} lines (warning at {TOPIC_LINE_WARN})",
                "Plan a rotation before it crosses 300 lines.",
            )
        )
    for idx, line in enumerate(lines, start=1):
        if len(line) > MONSTER_LINE_CHARS and not line.lstrip().startswith("|"):
            findings.append(
                Finding(
                    "MEDIUM",
                    "monster_line",
                    f"{path}:{idx}",
                    f"Single line is {len(line)} chars (limit {MONSTER_LINE_CHARS})",
                    "Split at sentence boundaries or rotate into history.",
                )
            )
    findings.extend(_check_topic_frontmatter(path, text, now_ts))
    tasks = [
        re.sub(r"\s+", " ", m.group(3).strip().lower())
        for m in TASK_RE.finditer(without_code_blocks(text))
        if not m.group(
            1
        )  # indented steps such as "run tests" may repeat under different tasks
    ]
    dups = [t for t, count in Counter(tasks).items() if count > 1]
    if dups:
        findings.append(
            Finding(
                "MEDIUM",
                "duplicate_tasks",
                str(path),
                f"{len(dups)} duplicate task text(s) found",
                "Keep one master ## Tasks list and remove repeated checkboxes.",
            )
        )
    return findings


def _check_feedback_file(path: Path) -> list[Finding]:
    """Check that a feedback rule has readable frontmatter and a way to expire."""
    fm, fm_errors = parse_frontmatter(read_text(path))
    if fm is None and fm_errors:
        return [
            Finding(
                "HIGH", "frontmatter", str(path), err, "Fix broken YAML frontmatter."
            )
            for err in fm_errors
        ]
    findings = [
        Finding("HIGH", "frontmatter", str(path), err, "Fix broken YAML frontmatter.")
        for err in fm_errors
    ]
    fields = fm or {}
    if not fields.get("expires") and not fields.get("promoted_to"):
        findings.append(
            Finding(
                "LOW",
                "feedback_hygiene",
                str(path),
                "Feedback rule has no expires date or promotion path",
                "Add expires: YYYY-MM-DD or promote into rules/.",
            )
        )
    return findings


def check_topic_files(memory_dir: Path, now_ts: float | None = None) -> list[Finding]:
    """Audit all topic files, history sizes, and feedback expiration paths inside memory_dir."""
    now = time.time() if now_ts is None else now_ts
    findings: list[Finding] = []
    for path in sorted(p for p in memory_dir.glob("*.md") if p.is_file()):
        if is_topic_file(path):
            findings.extend(_check_single_topic(path, now))
        elif path.name.endswith("-history.md"):
            line_count = len(read_text(path).splitlines())
            if line_count > HISTORY_LINE_WARN:
                findings.append(
                    Finding(
                        "MEDIUM",
                        "history_size",
                        str(path),
                        f"History file has {line_count} lines (limit {HISTORY_LINE_WARN})",
                        "Move the oldest quarter into archive/YYYY-MM-<name>.md.",
                    )
                )
        elif path.name.startswith("feedback_"):
            findings.extend(_check_feedback_file(path))
    return findings


def check_inbox(workspace_dir: Path | None) -> list[Finding]:
    """Flag _inbox.md when open checkbox items exceed the triage threshold."""
    if not workspace_dir:
        return []
    inbox = workspace_dir / "_inbox.md"
    if not inbox.is_file():
        return []
    tasks = TASK_RE.finditer(without_code_blocks(read_text(inbox)))
    open_count = sum(1 for m in tasks if m.group(2) in " /")
    if open_count > INBOX_MAX_OPEN:
        return [
            Finding(
                "MEDIUM",
                "inbox",
                str(inbox),
                f"_inbox.md has {open_count} open items (limit {INBOX_MAX_OPEN})",
                "Triage items into project topic files, complete, or drop them.",
            )
        ]
    return []
