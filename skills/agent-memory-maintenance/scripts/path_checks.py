#!/usr/bin/env python3
"""Checks on everything that points somewhere: routes, file references, skill folders, and index manifests."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from urllib.parse import unquote

from audit_core import Finding, is_topic_file
from markdown_parse import parse_frontmatter, read_text, without_code_blocks

SKILL_BYTES_WARN = 15_360
SKILL_BYTES_ALERT = 18_432
SKILL_BYTES_BLOCK = 20_480
PATH_REF_RE = re.compile(
    r"(?<![^\s`(\"'\[|])((?:~|\.\.?)?/[\w./-]+\.(?:md|py|sh|json|ya?ml))(?![\w/*-]|\.\w)"
)
URL_RE = re.compile(r"(?<!\w)\w+://[^\s|)]+")
TABLE_RULE_RE = re.compile(r"^:?-+:?\s*(?:\|\s*:?-+:?\s*)+$")
LINK_RE = re.compile(r"\[[^\]]*\]\([^)]*\)")
FILE_LINK_RE = re.compile(r"\]\(([^)\s#:]+\.(?:md|py|sh|json|ya?ml))(?=[)\s#])")
ROUTE_LINK_RE = re.compile(r"\]\(([^)\s#]+\.md)(?=[)\s#])")
ROUTE_TOKEN_RE = re.compile(r"(?<![\w./*>}~-])((?:~/)?[\w./-]+\.md)(?![\w-]|\.\w)")
DEPRECATED_RE = re.compile(
    r"^(?:[\W_]*(?:DEPRECATED|OBSOLETE|REPLACED BY|ARCHIVED)|[>#\s]*\*\*(?:Deprecated|Obsolete|Archived))\b",
    re.M,
)
HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.S)
RETIRED_STATUSES = {"archived", "deprecated", "obsolete"}
SKIPPED_DIRS = {"_archive", "_archived", "archive", "node_modules"}
OWN_SKILL_DIR = Path(__file__).resolve().parents[1]


def _extract_route_targets(memory_text: str) -> list[str]:
    """Extract markdown file pointers from routing tables and Markdown links, each one once."""
    targets: list[str] = []
    in_table = False
    for raw in HTML_COMMENT_RE.sub("", without_code_blocks(memory_text)).splitlines():
        line = URL_RE.sub(" ", raw.strip())
        in_table = (
            line.startswith("|")
            or bool(TABLE_RULE_RE.match(line))
            or (in_table and "|" in line)
        )
        targets.extend(unquote(link) for link in ROUTE_LINK_RE.findall(line))
        if in_table:
            first, *others = LINK_RE.sub(" ", line).strip("|").split("|")
            targets.extend(
                ROUTE_TOKEN_RE.findall(" | ".join(others))
                or ROUTE_TOKEN_RE.findall(first)
            )
    return list(dict.fromkeys(targets))


def _resolve_route(
    target: str, memory_dir: Path, workspace_dir: Path | None
) -> Path | None:
    """Return the existing file a route points to, or None; plain relative routes are tried from each known root."""
    roots = [memory_dir]
    if not target.startswith(("./", "../")):
        roots += [memory_dir.parent, *([workspace_dir] if workspace_dir else [])]
    candidates = [root / os.path.expanduser(target) for root in roots]
    return next((c.resolve() for c in candidates if os.path.isfile(c)), None)


def _is_retired(path: Path) -> bool:
    """Return True when a file says it is archived, through its status field or a marker near the top."""
    text = read_text(path)
    fields, _ = parse_frontmatter(text)
    return (fields or {}).get("status", "").lower() in RETIRED_STATUSES or bool(
        DEPRECATED_RE.search(without_code_blocks(text)[:800])
    )


def check_routing(memory_dir: Path, workspace_dir: Path | None) -> list[Finding]:
    """Verify MEMORY.md routing targets exist, are not deprecated, and cover active topic files."""
    index = memory_dir / "MEMORY.md"
    if not index.is_file():
        return []
    findings: list[Finding] = []
    routed: set[Path] = set()
    text = read_text(index)
    spaced_names = [p.name for p in memory_dir.glob("* *.md") if p.name in text]
    for name in spaced_names:  # the pattern for unquoted routes stops at a space
        text = text.replace(name, "")
    for target in [*_extract_route_targets(text), *spaced_names]:
        resolved = _resolve_route(target, memory_dir, workspace_dir)
        if resolved:
            routed.add(resolved)
            if _is_retired(resolved):
                findings.append(
                    Finding(
                        "CRITICAL",
                        "routing",
                        str(resolved),
                        f"Active route points to deprecated/archived file: {target}",
                        "Update MEMORY.md to point at the replacement file.",
                    )
                )
        elif (
            "/" in target
            and not workspace_dir
            and not target.startswith(("/", "~", "./", "../"))
        ):
            findings.append(
                Finding(
                    "LOW",
                    "routing",
                    str(index),
                    f"Route not checked, it may point into a workspace: {target}",
                    "Run again with --workspace-dir.",
                )
            )
        else:
            findings.append(
                Finding(
                    "CRITICAL",
                    "routing",
                    str(index),
                    f"Route points to missing file: {target}",
                    "Fix the path or remove the dead route from MEMORY.md.",
                )
            )
    for topic in sorted(
        p for p in memory_dir.glob("*.md") if p.is_file() and is_topic_file(p)
    ):
        if topic.resolve() not in routed and not _is_retired(topic):
            findings.append(
                Finding(
                    "MEDIUM",
                    "routing",
                    str(topic),
                    f"Orphan topic file has no route in MEMORY.md: {topic.name}",
                    "Add a routing row in MEMORY.md or archive the file.",
                )
            )
    return findings


def check_skills(skills_dir: Path | None) -> list[Finding]:
    """Check SKILL.md presence and raw byte size (following symlinks) across skills_dir."""
    if not skills_dir or not skills_dir.exists():
        return []
    findings: list[Finding] = []
    for entry in sorted(skills_dir.iterdir()):
        if entry.is_symlink() and not entry.exists():
            findings.append(
                Finding(
                    "MEDIUM",
                    "skills",
                    str(entry),
                    f"Skill link points to a missing folder: {entry.name}",
                    "Restore the target folder or remove the link.",
                )
            )
            continue
        if (
            not entry.is_dir()
            or entry.name.startswith(("_", "."))
            or entry.name == "synced"
        ):
            continue
        skill_md = entry / "SKILL.md"
        if not skill_md.is_file():
            findings.append(
                Finding(
                    "MEDIUM",
                    "skills",
                    str(entry),
                    f"Skill folder has no SKILL.md: {entry.name}",
                    "Add SKILL.md or archive the empty folder.",
                )
            )
            continue
        raw_bytes = os.stat(skill_md, follow_symlinks=True).st_size
        if raw_bytes > SKILL_BYTES_BLOCK:
            findings.append(
                Finding(
                    "HIGH",
                    "skill_size",
                    str(skill_md),
                    f"{entry.name}/SKILL.md is {raw_bytes} bytes (>20 KB block)",
                    "Split detail sections into references/ (progressive disclosure).",
                )
            )
        elif raw_bytes > SKILL_BYTES_ALERT:
            findings.append(
                Finding(
                    "MEDIUM",
                    "skill_size",
                    str(skill_md),
                    f"{entry.name}/SKILL.md is {raw_bytes} bytes (18 to 20 KB alert)",
                    "Refactor long sections into references/ soon.",
                )
            )
        elif raw_bytes > SKILL_BYTES_WARN:
            findings.append(
                Finding(
                    "LOW",
                    "skill_size",
                    str(skill_md),
                    f"{entry.name}/SKILL.md is {raw_bytes} bytes (15 to 18 KB warn)",
                    "Watch size before adding new instructions.",
                )
            )
    return findings


def _reference_exists(raw: str, source: Path, base_dir: Path) -> bool:
    """Return True if a path written in source exists as written or below base_dir."""
    path = Path(os.path.expanduser(raw))
    candidates = (source.parent / path, base_dir / raw.lstrip("/"))
    return any(
        os.path.exists(c) for c in candidates
    )  # Path.exists() raises on protected folders


def _markdown_files(root: Path) -> list[Path]:
    """List the markdown files to scan below root, without hidden, archived, vendored, or this skill's own files."""
    files = [root] if root.is_file() else sorted(root.rglob("*.md"))
    return [
        md
        for md in files
        if md.is_file()
        and OWN_SKILL_DIR not in md.resolve().parents
        and not any(
            part.startswith(".") or part in SKIPPED_DIRS
            for part in md.relative_to(root).parts
        )
    ]


def check_broken_refs(scan_dirs: list[Path], base_dir: Path) -> list[Finding]:
    """Scan markdown files for explicit local file paths and links that no longer exist on disk."""
    findings: list[Finding] = []
    files = {
        md.resolve(): md for root in reversed(scan_dirs) for md in _markdown_files(root)
    }
    for md in sorted(files.values()):
        text = read_text(md)
        links = [
            unquote(link) for link in FILE_LINK_RE.findall(without_code_blocks(text))
        ]
        for raw in dict.fromkeys([*PATH_REF_RE.findall(text), *links]):
            if not _reference_exists(raw, md, base_dir):
                findings.append(
                    Finding(
                        "MEDIUM",
                        "broken_ref",
                        str(md),
                        f"Missing referenced file: {raw}",
                        "Fix the path or remove the stale reference.",
                    )
                )
    return findings


def _is_noisy_index_path(path: str) -> bool:
    """Return True for indexed worklogs and git worktrees."""
    parts = Path(path).parts
    return parts[-1:] == ("WORKLOG.md",) or any(
        p in {"worklog.noindex", ".worktrees"} or "-wt-" in p for p in parts
    )


def check_vector_manifest(
    manifest_path: Path | None,
    baseline_chunks: int | None,
    baseline_ratio: float | None,
) -> list[Finding]:
    """Verify optional vector-index manifest for silent chunk shrinkage, ratio drift, and noisy worktree/worklog leaks."""
    if not manifest_path:
        return []
    if not manifest_path.is_file():
        return [
            Finding(
                "LOW",
                "vector_index",
                str(manifest_path),
                "Vector index manifest not found",
                "Check that the reindex job writes its manifest file.",
            )
        ]
    try:
        data = json.loads(read_text(manifest_path))
    except json.JSONDecodeError as exc:
        return [
            Finding(
                "HIGH",
                "vector_index",
                str(manifest_path),
                f"Vector index manifest is not valid JSON: {exc}",
                "Check whether the reindex job was interrupted.",
            )
        ]
    files = data.get("files") if isinstance(data, dict) else None
    entries = files.values() if isinstance(files, dict) else []
    counts = [
        e["chunk_count"]
        for e in entries
        if isinstance(e, dict) and isinstance(e.get("chunk_count"), int)
    ]
    if not counts:
        return [
            Finding(
                "HIGH",
                "vector_index",
                str(manifest_path),
                "Vector index manifest lists no files with a chunk_count",
                'Investigate the indexer. Expected shape: {"files": {"<path>": {"chunk_count": <n>}}}.',
            )
        ]
    chunks = sum(counts)
    ratio = chunks / len(files)
    findings: list[Finding] = []
    if baseline_chunks and chunks < baseline_chunks * 0.8:
        findings.append(
            Finding(
                "MEDIUM",
                "vector_index",
                str(manifest_path),
                f"Index shrank to {chunks} chunks (>20% below baseline {baseline_chunks})",
                "Check for silent index loss or broken reindex runs.",
            )
        )
    if baseline_ratio and round(abs(ratio - baseline_ratio) / baseline_ratio, 6) > 0.3:
        findings.append(
            Finding(
                "MEDIUM",
                "vector_index",
                str(manifest_path),
                f"Chunks/file ratio is {ratio:.1f} (>30% drift from baseline {baseline_ratio:.1f})",
                "Inspect chunker config or excluded file patterns.",
            )
        )
    noisy = [path for path in files if _is_noisy_index_path(path)]
    if noisy:
        findings.append(
            Finding(
                "MEDIUM",
                "vector_index",
                str(manifest_path),
                f"{len(noisy)} worklog or worktree path(s) leaked into the vector index",
                "Exclude worklogs and git worktrees from the markdown scanner.",
            )
        )
    return findings
