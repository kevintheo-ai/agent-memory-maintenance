#!/usr/bin/env python3
"""Offline unit tests for agent-memory-maintenance audit checks and rotation verification."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

SCRIPTS_DIR = (
    Path(__file__).resolve().parents[1]
    / "skills"
    / "agent-memory-maintenance"
    / "scripts"
)
sys.path.insert(0, str(SCRIPTS_DIR))

import audit_core  # noqa: E402
import memory_audit  # noqa: E402
import path_checks  # noqa: E402
import rotate_verify  # noqa: E402


class MemoryAuditTests(unittest.TestCase):
    """Verify every deterministic check and rotation proof on temporary synthetic workspaces."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.mem = self.root / "memory"
        self.ws = self.root / "workspace"
        self.rules = self.root / "rules"
        self.skills = self.root / "skills"
        for d in (self.mem, self.ws, self.rules, self.skills):
            d.mkdir(parents=True)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_memory_index_char_cliff_caught_under_200_lines(self) -> None:
        """MEMORY.md under 200 lines but over 24,400 chars must raise a CRITICAL finding."""
        dense = "\n".join(f"| row {i} | " + ("x" * 160) + " |" for i in range(160))
        (self.mem / "MEMORY.md").write_text(dense, encoding="utf-8")
        findings = audit_core.check_memory_index(self.mem)
        self.assertTrue(
            any(f.severity == "CRITICAL" and "chars" in f.message for f in findings)
        )

    def test_routing_catches_missing_deprecated_and_orphan(self) -> None:
        """Routing check catches dead targets, deprecated targets, and unrouted topic files."""
        (self.mem / "MEMORY.md").write_text(
            "# Memory\n\n| Domain | File |\n|---|---|\n"
            "| Missing | gone.md |\n"
            "| Old | old.md |\n"
            "| Good | good.md |\n",
            encoding="utf-8",
        )
        (self.mem / "old.md").write_text(
            "---\nstatus: archived\n---\nDEPRECATED: use good.md\n", encoding="utf-8"
        )
        (self.mem / "good.md").write_text(
            "---\nstatus: active\nupdated: 2026-12-19\n---\n# Good\n", encoding="utf-8"
        )
        (self.mem / "orphan.md").write_text(
            "---\nstatus: active\nupdated: 2026-12-19\n---\n# Orphan\n",
            encoding="utf-8",
        )

        findings = path_checks.check_routing(self.mem, self.ws)
        msgs = [f.message for f in findings]
        self.assertTrue(any("gone.md" in m for m in msgs))
        self.assertTrue(any("old.md" in m for m in msgs))
        self.assertTrue(any("orphan.md" in m for m in msgs))

    def test_topic_checks_size_monster_frontmatter_and_duplicates(self) -> None:
        """Topic audit flags broken YAML, >300 lines, monster lines, staleness, and duplicate tasks."""
        body = "\n".join(f"Line {i}" for i in range(305))
        monster = "A" * 4100
        table_monster = "| " + ("B" * 4100) + " |"
        content = (
            "---\n"
            "status: active\n"
            "updated: 2026-01-01\n"
            "description: broken: unquoted colon\n"
            "---\n"
            f"{body}\n{monster}\n{table_monster}\n"
            "- [ ] Rotate signing key\n"
            "- [x] Rotate   signing key\n"
        )
        (self.mem / "ops.md").write_text(content, encoding="utf-8")
        now_ts = time.mktime(time.strptime("2026-12-19", "%Y-%m-%d"))
        findings = audit_core.check_topic_files(self.mem, now_ts=now_ts)
        cats = {f.category for f in findings}
        self.assertIn("topic_size", cats)
        self.assertIn("monster_line", cats)
        self.assertIn("frontmatter", cats)
        self.assertIn("staleness", cats)
        self.assertIn("duplicate_tasks", cats)
        # Table row monster line must NOT be flagged
        monster_findings = [f for f in findings if f.category == "monster_line"]
        self.assertEqual(len(monster_findings), 1)

    def test_feedback_expiration_check(self) -> None:
        """Feedback files without expires or promoted_to produce a LOW hygiene finding."""
        (self.mem / "feedback_test.md").write_text(
            "---\nstatus: open\n---\nKeep replies short.\n", encoding="utf-8"
        )
        findings = audit_core.check_topic_files(self.mem)
        self.assertTrue(any(f.category == "feedback_hygiene" for f in findings))

    def test_skill_byte_size_follows_symlinks(self) -> None:
        """Oversized symlinked SKILL.md above 20 KB must be caught as HIGH."""
        real_skill = self.root / "external_skill"
        real_skill.mkdir()
        (real_skill / "SKILL.md").write_text("x" * 21_000, encoding="utf-8")
        (self.skills / "linked-skill").symlink_to(real_skill)
        (self.skills / "empty-skill").mkdir()

        findings = path_checks.check_skills(self.skills)
        self.assertTrue(
            any(f.category == "skill_size" and f.severity == "HIGH" for f in findings)
        )
        self.assertTrue(
            any(f.category == "skills" and "empty-skill" in f.message for f in findings)
        )

    def test_broken_refs_and_inbox_and_vector_manifest(self) -> None:
        """Broken references, inflated _inbox.md, and shrunk/leaked vector manifests are flagged."""
        (self.rules / "r.md").write_text(
            "See `./missing_script.py` for details.\n", encoding="utf-8"
        )
        refs = path_checks.check_broken_refs([self.rules], self.ws)
        self.assertEqual(len(refs), 1)

        (self.ws / "_inbox.md").write_text(
            "\n".join(f"- [ ] Task {i}" for i in range(35)), encoding="utf-8"
        )
        self.assertEqual(len(audit_core.check_inbox(self.ws)), 1)

        manifest = self.root / "manifest.json"
        manifest.write_text(
            json.dumps(
                {
                    "files": {
                        "proj/notes.md": {"chunk_count": 5},
                        "proj/WORKLOG.md": {"chunk_count": 5},
                        "proj-wt-feat/a.md": {"chunk_count": 5},
                    }
                }
            ),
            encoding="utf-8",
        )
        v_findings = path_checks.check_vector_manifest(
            manifest, baseline_chunks=100, baseline_ratio=25.0
        )
        self.assertEqual(len(v_findings), 3)

    def test_rotation_verifier_pass_and_fail_cases(self) -> None:
        """Lossless rotation passes; dropped line or >60-char duplicate fails."""
        snap = self.root / "snap"
        snap.mkdir()
        long_fact = "Decision 2026-10-12: Always keep database migrations reversible and store the rollback script beside them."
        orig_core = f"---\nstatus: active\nupdated: 2026-12-01\n---\n# Project\n- [ ] Active task\n{long_fact}\n"
        (snap / "proj.md").write_text(orig_core, encoding="utf-8")

        core = self.mem / "proj.md"
        hist = self.mem / "proj-history.md"
        core.write_text(
            "---\nstatus: active\nupdated: 2026-12-19\n---\n# Project\n- [ ] Active task\n- Older log in proj-history.md\n",
            encoding="utf-8",
        )
        hist.write_text(
            f"## Rotated 2026-12-19 from proj.md\n{long_fact}\n", encoding="utf-8"
        )
        ok_rep = rotate_verify.verify_rotation(snap, core, hist, first_rotation=True)
        self.assertTrue(ok_rep.ok)

        # Duplicate >60-char line left in both files must fail
        core.write_text(
            core.read_text(encoding="utf-8") + f"{long_fact}\n", encoding="utf-8"
        )
        dup_rep = rotate_verify.verify_rotation(snap, core, hist, first_rotation=True)
        self.assertFalse(dup_rep.ok)
        self.assertEqual(len(dup_rep.duplicate_lines), 1)

        # Missing fact line must fail
        core.write_text(
            "---\nstatus: active\nupdated: 2026-12-19\n---\n# Project\n- [ ] Active task\n",
            encoding="utf-8",
        )
        hist.write_text("## Rotated 2026-12-19 from proj.md\n", encoding="utf-8")
        miss_rep = rotate_verify.verify_rotation(snap, core, hist, first_rotation=True)
        self.assertFalse(miss_rep.ok)
        self.assertIn(long_fact, miss_rep.missing_lines)

        # Missing snapshot directory or missing pre-rotation core backup must fail loudly
        bad_snap_rep = rotate_verify.verify_rotation(
            self.root / "nonexistent-snap", core, hist
        )
        self.assertFalse(bad_snap_rep.ok)
        self.assertTrue(bad_snap_rep.errors)
        empty_snap = self.root / "empty-snap"
        empty_snap.mkdir()
        no_backup_rep = rotate_verify.verify_rotation(empty_snap, core, hist)
        self.assertFalse(no_backup_rep.ok)
        self.assertTrue(no_backup_rep.errors)
        self.assertEqual(
            memory_audit.main(
                [
                    "verify-rotation",
                    "--snapshot-dir",
                    str(empty_snap),
                    "--core",
                    str(core),
                    "--history",
                    str(hist),
                ]
            ),
            1,
        )

    def test_cli_json_and_exit_codes(self) -> None:
        """CLI returns exit 0 on clean workspace and exit 1 when CRITICAL/HIGH findings exist."""
        (self.mem / "MEMORY.md").write_text(
            "# Memory\n\n| Domain | File |\n|---|---|\n| Ops | ops.md |\n",
            encoding="utf-8",
        )
        (self.mem / "ops.md").write_text(
            "---\nstatus: active\nupdated: 2026-12-19\n---\n# Ops\n", encoding="utf-8"
        )
        res = subprocess.run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "memory_audit.py"),
                "audit",
                "--memory-dir",
                str(self.mem),
                "--json",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        payload = json.loads(res.stdout)
        self.assertEqual(payload["counts"]["CRITICAL"], 0)

        # Break a route -> exit 1
        (self.mem / "MEMORY.md").write_text(
            "# Memory\n\n| Domain | File |\n|---|---|\n| Dead | missing.md |\n",
            encoding="utf-8",
        )
        rc = memory_audit.main(["audit", "--memory-dir", str(self.mem), "--json"])
        self.assertEqual(rc, 1)

    def test_broken_refs_works_inside_dot_claude_directory(self) -> None:
        """Scanning under a hidden parent like .claude/ must still inspect files while skipping nested .hidden/archive dirs."""
        dot_claude = self.root / ".claude"
        dot_mem = dot_claude / "memory"
        dot_rules = dot_claude / "rules"
        dot_archive = dot_mem / "archive"
        dot_mem.mkdir(parents=True)
        dot_rules.mkdir(parents=True)
        dot_archive.mkdir(parents=True)
        (dot_mem / "topic.md").write_text(
            "See `./missing-guide.md` for details.\n", encoding="utf-8"
        )
        (dot_rules / "r.md").write_text(
            "Check `./gone-script.py` before deploy.\n", encoding="utf-8"
        )
        (dot_archive / "old.md").write_text(
            "Archived ref `./ignored-old.md`.\n", encoding="utf-8"
        )

        findings = path_checks.check_broken_refs([dot_mem, dot_rules], self.root)
        msgs = [f.message for f in findings]
        self.assertTrue(any("missing-guide.md" in m for m in msgs), msgs)
        self.assertTrue(any("gone-script.py" in m for m in msgs), msgs)
        self.assertFalse(any("ignored-old.md" in m for m in msgs), msgs)


if __name__ == "__main__":
    unittest.main()
