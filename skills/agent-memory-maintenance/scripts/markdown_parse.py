#!/usr/bin/env python3
"""Reading helpers for Markdown files: tolerant text loading, code-block removal, and frontmatter parsing."""

from __future__ import annotations

import re
from itertools import takewhile
from pathlib import Path

FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})")
FIELD_RE = re.compile(r"^([^\s#][^\n]*?):(?:\s+(.*))?$")
QUOTED = r"\"(?:[^\"\\]|\\.)*\"|'(?:[^']|'')*'"
QUOTED_VALUE_RE = re.compile(rf"^({QUOTED})(?:\s+#.*)?$", re.S)
COMMENT_RE = re.compile(r"(?:^|(?<!\s)\s+)#.*$")


def read_text(path: Path) -> str:
    """Read a text file without failing on a byte-order mark or on bytes that are not UTF-8."""
    return path.read_text(encoding="utf-8-sig", errors="replace")


def without_code_blocks(text: str) -> str:
    """Return the text with fenced code blocks blanked out, so examples are not read as content."""
    kept: list[str] = []
    fence = ""
    for line in text.splitlines():
        match = FENCE_RE.match(line)
        if fence:
            if match and match.group(1).startswith(fence) and not line.strip(" \t`~"):
                fence = ""
            kept.append("")
        elif match:
            fence = match.group(1)
            kept.append("")
        else:
            kept.append(line)
    return "\n".join(kept)


def frontmatter_end(lines: list[str]) -> int | None:
    """Return the line index of the closing frontmatter delimiter, or None without a closed header."""
    if not lines or lines[0].rstrip() != "---":
        return None
    return next((i for i in range(1, len(lines)) if lines[i].rstrip() == "---"), None)


def _is_valid_value(value: str) -> bool:
    """Return True when a complete top-level value, continuation lines included, is valid YAML."""
    if not value or value[0] in "|>&!":
        return True
    if value[0] in "\"'":
        return bool(QUOTED_VALUE_RE.match(value))
    if value[0] in "[{":
        bare = re.sub(QUOTED, "", value)
        return bare.count("[") == bare.count("]") and bare.count("{") == bare.count("}")
    if value[0] in "*@`%,]}" or value.startswith(("- ", "? ")):
        return False
    return ": " not in value and not value.endswith(":")


def _clean_value(value: str) -> str:
    """Return a one-line value without its trailing comment and surrounding quotes."""
    quoted = QUOTED_VALUE_RE.match(value)
    return quoted.group(1)[1:-1] if quoted else COMMENT_RE.sub("", value)


def parse_frontmatter(text: str) -> tuple[dict[str, str] | None, list[str]]:
    """Parse top-level YAML frontmatter without third-party dependencies and report syntax issues."""
    lines = text.splitlines()
    if not lines or lines[0].rstrip() != "---":
        return None, []
    end_idx = frontmatter_end(lines)
    if end_idx is None:
        return None, ["Unclosed YAML frontmatter delimiter '---'"]
    fields: dict[str, str] = {}
    errors: list[str] = []
    for idx in range(1, end_idx):
        raw = lines[idx]
        if not raw.strip() or raw.startswith(("#", " ", "\t", "-")):
            continue
        match = FIELD_RE.match(raw)
        if not match:
            errors.append(
                f"Line {idx + 1}: missing ': ' in top-level frontmatter entry"
            )
            continue
        key, value = match.group(1), (match.group(2) or "").strip()
        if value[:1] not in {'"', "'"}:
            value = COMMENT_RE.sub("", value)
        following = takewhile(
            lambda line: not line.strip() or line[0] in " \t", lines[idx + 1 : end_idx]
        )
        continued = [
            line.strip() for line in following if not line.lstrip().startswith("#")
        ]
        full_value = " ".join([value, *continued]).strip()
        if value and not _is_valid_value(full_value):
            errors.append(
                f"Line {idx + 1} ({key}): value breaks YAML (unquoted colon, stray quote, or open bracket)"
            )
        fields[key] = _clean_value(value)
    return fields, errors
