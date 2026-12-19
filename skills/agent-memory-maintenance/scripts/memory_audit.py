#!/usr/bin/env python3
"""CLI entry point for agent-memory-maintenance health audits and rotation verification."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from audit_core import Finding, check_inbox, check_memory_index, check_topic_files
from path_checks import (
    check_broken_refs,
    check_routing,
    check_skills,
    check_vector_manifest,
)
from rotate_verify import RotationReport, verify_rotation

SEV_ORDER = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3}
MAX_PRINTED_LINES = 20


def existing_dir(value: str) -> Path:
    """Turn a folder argument into an absolute path; a mistyped folder must not pass as a clean audit."""
    path = Path(value).expanduser().resolve()
    if not path.is_dir():
        raise argparse.ArgumentTypeError(f"not a folder: {value}")
    return path


def build_parser() -> argparse.ArgumentParser:
    """Create argument parser supporting full/weekly audits and lossless rotation verification."""
    p = argparse.ArgumentParser(
        description="Deterministic audit for layered LLM agent memory and routing."
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    a = sub.add_parser(
        "audit",
        help="Run health checks over memory, routing, skills, and optional vector manifest.",
    )
    a.add_argument(
        "--memory-dir",
        type=existing_dir,
        required=True,
        help="Directory holding MEMORY.md and topic files.",
    )
    a.add_argument(
        "--workspace-dir",
        type=existing_dir,
        help="Optional workspace root for project routes and _inbox.md.",
    )
    a.add_argument(
        "--rules-dir",
        type=existing_dir,
        help="Optional rules directory to scan for broken path references.",
    )
    a.add_argument(
        "--skills-dir",
        type=existing_dir,
        help="Optional skills directory for SKILL.md byte-size checks.",
    )
    a.add_argument(
        "--manifest",
        type=Path,
        help="Optional JSON manifest for vector index health checks.",
    )
    a.add_argument(
        "--baseline-chunks",
        type=int,
        help="Expected baseline chunk count for shrinkage detection.",
    )
    a.add_argument(
        "--baseline-ratio", type=float, help="Expected baseline chunks-per-file ratio."
    )
    a.add_argument(
        "--mode",
        choices=("full", "weekly"),
        default="full",
        help="Full audit or fast weekly drift sweep.",
    )
    a.add_argument(
        "--json", action="store_true", help="Emit machine-readable JSON output."
    )

    v = sub.add_parser(
        "verify-rotation",
        help="Verify lossless topic rotation against pristine backup snapshots.",
    )
    v.add_argument(
        "--snapshot-dir",
        type=Path,
        required=True,
        help="Directory holding pre-rotation backup copies.",
    )
    v.add_argument("--core", type=Path, required=True, help="Rotated core topic file.")
    v.add_argument(
        "--history", type=Path, required=True, help="Rotated <name>-history.md file."
    )
    v.add_argument(
        "--first-rotation",
        action="store_true",
        help="State that the history file did not exist before, so it has no backup.",
    )
    v.add_argument(
        "--json", action="store_true", help="Emit machine-readable JSON output."
    )
    return p


def run_audit(args: argparse.Namespace) -> list[Finding]:
    """Execute selected audit checks and return findings sorted by severity."""
    memory_dir, workspace_dir = args.memory_dir, args.workspace_dir
    findings: list[Finding] = []
    findings.extend(check_memory_index(memory_dir))
    findings.extend(check_topic_files(memory_dir))
    findings.extend(check_inbox(workspace_dir))
    if args.mode == "full":
        findings.extend(check_routing(memory_dir, workspace_dir))
        findings.extend(check_skills(args.skills_dir))
        scan_roots = [
            root for root in (memory_dir, args.rules_dir, args.skills_dir) if root
        ]
        if args.skills_dir:  # rglob does not walk into linked skill folders
            scan_roots.extend(
                p.resolve()
                for p in sorted(args.skills_dir.iterdir())
                if p.is_symlink() and p.is_dir()
            )
        findings.extend(check_broken_refs(scan_roots, workspace_dir or memory_dir))
        findings.extend(
            check_vector_manifest(
                args.manifest.expanduser() if args.manifest else None,
                args.baseline_chunks,
                args.baseline_ratio,
            )
        )
    return sorted(
        findings, key=lambda f: (SEV_ORDER.get(f.severity, 9), f.category, f.path)
    )


def _print_audit(findings: list[Finding], as_json: bool) -> int:
    """Format audit findings as JSON or compact table; exit 1 if CRITICAL or HIGH findings exist."""
    counts = {sev: sum(1 for f in findings if f.severity == sev) for sev in SEV_ORDER}
    if as_json:
        print(
            json.dumps(
                {"counts": counts, "findings": [f.to_dict() for f in findings]},
                indent=2,
            )
        )
    else:
        print(
            f"Summary: {len(findings)} findings (CRITICAL={counts['CRITICAL']} HIGH={counts['HIGH']} MEDIUM={counts['MEDIUM']} LOW={counts['LOW']})"
        )
        for idx, f in enumerate(findings, start=1):
            print(
                f"{idx:>3}. [{f.severity}] {f.category} | {f.path} | {f.message} -> {f.fix}"
            )
    return 1 if (counts["CRITICAL"] or counts["HIGH"]) else 0


def _print_rotation(report: RotationReport, as_json: bool) -> int:
    """Print the rotation verdict with the affected lines; exit 1 unless the rotation is lossless."""
    if as_json:
        print(json.dumps(report.to_dict(), indent=2))
        return 0 if report.ok else 1
    status = "PASS" if report.ok else "FAIL"
    print(
        f"Rotation check: {status} (core={report.core_lines} lines, history={report.history_lines} lines, missing={len(report.missing_lines)}, duplicates={len(report.duplicate_lines)}, errors={len(report.errors)})"
    )
    for label, lines in (
        ("ERROR", report.errors),
        ("MISSING", report.missing_lines),
        ("DUPLICATE", report.duplicate_lines),
    ):
        for line in lines[:MAX_PRINTED_LINES]:
            print(f"  {label}: {line}")
        if len(lines) > MAX_PRINTED_LINES:
            print(f"  {label}: {len(lines) - MAX_PRINTED_LINES} more, see --json")
    return 0 if report.ok else 1


def main(argv: list[str] | None = None) -> int:
    """Parse CLI arguments, execute subcommand, and return exit code."""
    args = build_parser().parse_args(argv)
    if args.cmd == "audit":
        try:
            return _print_audit(run_audit(args), args.json)
        except PermissionError as exc:
            print(f"error: no permission to read {exc.filename}", file=sys.stderr)
            return 2
    return _print_rotation(
        verify_rotation(
            args.snapshot_dir.expanduser(),
            args.core.expanduser(),
            args.history.expanduser(),
            args.first_rotation,
        ),
        args.json,
    )


if __name__ == "__main__":
    sys.exit(main())
