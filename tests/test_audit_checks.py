#!/usr/bin/env python3
"""Edge cases for the audit checks: wrong alarms, silent misses, and crashes on odd input."""

from __future__ import annotations

import contextlib
import io
import json
import os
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
import markdown_parse  # noqa: E402
import memory_audit  # noqa: E402
import path_checks  # noqa: E402

FM = "---\nstatus: active\nupdated: 2026-12-19\n---\n"
TABLE = "# Memory\n\n| Domain | File |\n|---|---|\n"
NOW = time.mktime(time.strptime("2026-12-20", "%Y-%m-%d"))


class AuditCases(unittest.TestCase):
    """Run single checks on small synthetic folders."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.mem = self.root / "memory"
        self.ws = self.root / "workspace"
        self.mem.mkdir()
        self.ws.mkdir()

    def write(self, rel: str, text: str | bytes) -> Path:
        """Create a file below the temporary root and return its path."""
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))
        return path

    def routing(self, index: str, with_workspace: bool = True) -> list[tuple[str, str]]:
        """Return (severity, message) pairs of the routing check for one MEMORY.md text."""
        self.write("memory/MEMORY.md", index)
        return [
            (f.severity, f.message)
            for f in path_checks.check_routing(
                self.mem, self.ws if with_workspace else None
            )
        ]

    def topic(self, text: str | bytes) -> list[audit_core.Finding]:
        """Return the findings for a single topic file."""
        self.write("memory/a.md", text)
        return audit_core.check_topic_files(self.mem, now_ts=NOW)

    # --- MEMORY.md ---

    def test_index_in_other_encoding_does_not_crash(self) -> None:
        self.write("memory/MEMORY.md", b"# M\xe9moire\n")
        self.assertEqual(audit_core.check_memory_index(self.mem), [])

    def test_index_over_the_limit_only_in_bytes_is_a_warning(self) -> None:
        self.write("memory/MEMORY.md", "\n".join("\u00fc" * 130 for _ in range(150)))
        found = audit_core.check_memory_index(self.mem)
        self.assertEqual([f.severity for f in found], ["MEDIUM"])
        self.assertIn("bytes", found[0].message)

    # --- routing ---

    def test_word_archived_in_prose_is_not_a_deprecated_file(self) -> None:
        self.write(
            "memory/a.md", FM + "# Billing\nOld invoices are archived in the ledger.\n"
        )
        self.assertEqual(self.routing(TABLE + "| a | a.md |\n"), [])

    def test_deprecated_marker_and_archived_status_are_found(self) -> None:
        self.write("memory/a.md", FM + "> **DEPRECATED** use b.md\n")
        self.write("memory/b.md", "---\nstatus: archived\nupdated: 2026-01-01\n---\n")
        self.assertEqual(len(self.routing(TABLE + "| a | a.md |\n| b | b.md |\n")), 2)

    def test_routes_in_any_column_and_as_links_count(self) -> None:
        for name in ("a", "b", "c"):
            self.write(f"memory/{name}.md", FM)
        index = "| D | Note | File |\n|---|---|---|\n| x | n | a.md |\n\n- [B](b.md)\n- [C](./c.md#tasks)\n"
        self.assertEqual(self.routing(index), [])

    def test_route_bases(self) -> None:
        self.write("memory/a.md", FM)
        self.write("workspace/proj/AGENTS.md", "x")
        absolute = self.write("elsewhere/z.md", "x")
        self.assertEqual(
            self.routing(TABLE + f"| a | memory/a.md, proj/AGENTS.md, {absolute} |\n"),
            [],
        )

    def test_home_route_is_expanded(self) -> None:
        msgs = self.routing(TABLE + "| a | ~/no-such-dir-4711/x.md |\n")
        self.assertEqual(
            [m for _, m in msgs],
            ["Route points to missing file: ~/no-such-dir-4711/x.md"],
        )

    def test_urls_globs_and_placeholders_are_not_routes(self) -> None:
        self.assertEqual(
            self.routing(
                TABLE
                + "| a | https://example.com/README.md, feedback_*.md, <name>-history.md |\n"
            ),
            [],
        )

    def test_project_route_without_workspace_is_not_critical(self) -> None:
        self.assertEqual(
            [
                s
                for s, _ in self.routing(
                    TABLE + "| a | proj/AGENTS.md |\n", with_workspace=False
                )
            ],
            ["LOW"],
        )

    def test_archived_topic_needs_no_route(self) -> None:
        self.write("memory/old.md", "---\nstatus: archived\nupdated: 2026-01-01\n---\n")
        self.assertEqual(self.routing(TABLE), [])

    def test_route_table_shapes(self) -> None:
        gone = [("CRITICAL", "Route points to missing file: gone.md")]
        self.assertEqual(
            self.routing("| File | Domain |\n|---|---|\n| gone.md | x |\n"), gone
        )
        self.assertEqual(self.routing("Domain | File\n--- | ---\nx | gone.md\n"), gone)
        self.assertEqual(
            self.routing(TABLE + "|A|https://example.org|gone.md|\n"), gone
        )
        self.assertEqual(
            self.routing("```\n| a | gone.md |\n```\n| a | gone.md.bak |\n"), []
        )

    def test_file_name_with_space_is_one_route(self) -> None:
        self.write("memory/Project Plan.md", FM)
        self.assertEqual(self.routing(TABLE + "| a | `Project Plan.md` |\n"), [])

    def test_commented_out_route_is_ignored(self) -> None:
        self.assertEqual(self.routing("<!-- [Old](old.md)\n| a | gone.md | -->\n"), [])

    def test_bold_deprecated_marker_is_found(self) -> None:
        self.write("memory/a.md", FM + "> **Deprecated** use b.md\n")
        self.assertEqual(
            [s for s, _ in self.routing(TABLE + "| a | a.md |\n")], ["CRITICAL"]
        )

    def test_list_item_about_archived_parts_is_not_a_marker(self) -> None:
        self.write("memory/a.md", FM + "# Releases\n- Archived: older versions\n")
        self.assertEqual(self.routing(TABLE + "| a | a.md |\n"), [])

    def test_link_label_and_encoded_link(self) -> None:
        self.write("memory/docs/a.md", "x")
        self.write("memory/Project Plan.md", FM)
        self.assertEqual(
            self.routing(
                TABLE + "| a | [a.md](docs/a.md) |\n| b | [Plan](Project%20Plan.md) |\n"
            ),
            [],
        )

    def test_explicit_relative_route_is_not_looked_up_elsewhere(self) -> None:
        self.write("workspace/guide.md", "x")
        for with_workspace in (True, False):
            found = self.routing("[G](./guide.md)\n", with_workspace)
            self.assertEqual([s for s, _ in found], ["CRITICAL"])

    def test_route_to_unknown_user_home_does_not_crash(self) -> None:
        self.assertEqual(
            [s for s, _ in self.routing("[D](~no-such-user-4711/plan.md)\n")],
            ["CRITICAL"],
        )

    def test_deprecated_marker_in_code_example_is_ignored(self) -> None:
        self.write("memory/a.md", FM + "```\nDEPRECATED: use v2\n```\n")
        self.assertEqual(self.routing(TABLE + "| a | a.md |\n"), [])

    def test_very_long_word_is_scanned_in_linear_time(self) -> None:
        start = time.perf_counter()
        self.routing("a" * 200_000)
        markdown_parse.parse_frontmatter(f"---\nk: A{' ' * 200_000}B\n---\n")
        self.assertLess(time.perf_counter() - start, 2)

    # --- topic files ---

    def test_impossible_date_is_a_finding(self) -> None:
        found = self.topic("---\nstatus: active\nupdated: 2026-02-30\n---\n")
        self.assertTrue(any("updated date" in f.message for f in found))

    def test_bom_and_trailing_comment_are_accepted(self) -> None:
        self.assertEqual(
            self.topic(
                b"\xef\xbb\xbf---\nstatus: active # yes\nupdated: 2026-12-19\n---\n"
            ),
            [],
        )

    def test_frontmatter_syntax(self) -> None:
        broken = (
            '"a" and b',
            '"unclosed',
            "a: b",
            "a:",
            "*bold* text",
            "@user",
            "`code`",
            "- item",
            ", x",
        )
        valid = (
            "https://x.y/z",
            '5" pipe',
            '"a: b"',
            "'it''s'",
            '"a \\" b"',
            "[a, b]",
            "|",
            "text # note: it's ok",
            '"q" # note',
        )
        for value in broken:
            self.assertEqual(
                len(markdown_parse.parse_frontmatter(f"---\nk: {value}\n---\n")[1]),
                1,
                value,
            )
        for value in valid:
            self.assertEqual(
                markdown_parse.parse_frontmatter(f"---\nk: {value}\n---\n")[1],
                [],
                value,
            )
        self.assertEqual(
            markdown_parse.parse_frontmatter('---\nk: "one\n  two"\n---\n')[1], []
        )

    def test_frontmatter_structure(self) -> None:
        cases = {
            '---\nk: "open\n  still open\n---\n': 1,
            "---\nk: [a, b\n---\n": 1,
            "---\nk: [a,\n  b]\n---\n": 0,
            "---\nstatus:active\n---\n": 1,
            "---\nk: a\n  # TODO: later\nj: b\n---\n": 0,
            "---\nk: |\n  ---\n  a: b: c\nj: x\n---\n": 0,
            '---\nk: "active" # it\'s current\n---\n': 0,
            '---\nk: "a"\n\nj: b\n---\n': 0,
        }
        for text, errors in cases.items():
            self.assertEqual(
                len(markdown_parse.parse_frontmatter(text)[1]), errors, text
            )
        self.assertEqual(
            markdown_parse.parse_frontmatter('---\nk: "active" # it\'s\n---\n')[0],
            {"k": "active"},
        )

    def test_folder_and_dangling_link_named_like_a_topic_are_skipped(self) -> None:
        self.write("memory/MEMORY.md", TABLE)
        (self.mem / "folder.md").mkdir()
        (self.mem / "link.md").symlink_to(self.root / "nowhere.md")
        self.assertEqual(audit_core.check_topic_files(self.mem), [])
        self.assertEqual(path_checks.check_routing(self.mem, None), [])

    def test_tasks_in_code_blocks_and_repeated_steps_are_not_duplicates(self) -> None:
        text = "- [ ] Deploy\n  - [ ] run tests\n- [ ] Release\n  - [ ] run tests\n```\n- [ ] Deploy\n```\n"
        self.assertEqual(self.topic(FM + text), [])

    def test_inbox_counts_started_and_indented_items(self) -> None:
        self.write(
            "workspace/_inbox.md", "- [ ] a\n" * 29 + "- [/] b\n  - [ ] c\n- [x] d\n"
        )
        self.assertIn("31 open items", audit_core.check_inbox(self.ws)[0].message)

    def test_duplicate_tasks_with_capital_x_and_star(self) -> None:
        found = self.topic(FM + "- [X] Renew it\n* [ ] renew it\n")
        self.assertEqual([f.category for f in found], ["duplicate_tasks"])

    def test_feedback_file_without_frontmatter_is_flagged(self) -> None:
        self.write("memory/feedback_x.md", "Keep replies short.\n")
        self.assertEqual(
            [f.category for f in audit_core.check_topic_files(self.mem)],
            ["feedback_hygiene"],
        )

    # --- references, skills, manifest ---

    def test_references_at_line_ends_and_before_punctuation(self) -> None:
        text = "./g1.md ./g2.md\nsee ./g3.md, and ./g4.md.\n[x](./g5.md#a)\n'./g6.md'\n../g7.md"
        path = self.write("rules/r.md", text)
        found = path_checks.check_broken_refs([path.parent], self.ws)
        self.assertEqual(
            [f.message.split("/g")[1] for f in found], [f"{i}.md" for i in range(1, 8)]
        )

    def test_things_that_are_not_references(self) -> None:
        path = self.write(
            "rules/r.md",
            "https://example.com/a/b.md <root>/x.md either/or.md ./x.md.bak ./*.md\n",
        )
        self.assertEqual(path_checks.check_broken_refs([path.parent], self.ws), [])

    def test_hidden_folder_reference_resolves_from_workspace(self) -> None:
        self.write("workspace/.agents/x.md", "x")
        path = self.write("rules/r.md", "See ./.agents/x.md\n")
        self.assertEqual(path_checks.check_broken_refs([path.parent], self.ws), [])

    def test_file_below_two_scan_roots_is_reported_once(self) -> None:
        self.write("memory/rules/r.md", "See ./gone.md\n")
        self.assertEqual(
            len(path_checks.check_broken_refs([self.mem, self.mem / "rules"], self.ws)),
            1,
        )

    def test_linked_skill_is_scanned_and_dangling_link_is_flagged(self) -> None:
        self.write("external/SKILL.md", "Read ./references/gone.md\n")
        skills = self.root / "skills"
        skills.mkdir()
        (skills / "linked").symlink_to(self.root / "external")
        (skills / "dangling").symlink_to(self.root / "nowhere")
        args = memory_audit.build_parser().parse_args(
            ["audit", "--memory-dir", str(self.mem), "--skills-dir", str(skills)]
        )
        msgs = [f.message for f in memory_audit.run_audit(args)]
        self.assertTrue(any("references/gone.md" in m for m in msgs), msgs)
        self.assertTrue(any("dangling" in m for m in msgs), msgs)

    def test_plain_relative_link_is_checked(self) -> None:
        path = self.write(
            "rules/r.md",
            "[a](references/gone.md) [b](https://example.com/x.md) [c](my%20file.md)\n",
        )
        self.write("rules/my file.md", "x")
        found = path_checks.check_broken_refs([path.parent], self.ws)
        self.assertEqual(
            [f.message for f in found], ["Missing referenced file: references/gone.md"]
        )

    def test_this_skill_does_not_report_its_own_examples(self) -> None:
        self.assertEqual(
            path_checks.check_broken_refs([SCRIPTS_DIR.parent], self.ws), []
        )

    def test_manifest_boundaries(self) -> None:
        self.write("folder.json/x", "")
        self.assertEqual(
            [
                f.severity
                for f in path_checks.check_vector_manifest(
                    self.root / "folder.json", None, None
                )
            ],
            ["LOW"],
        )
        exact = {
            "files": {f"docs/{i}NETWORKLOG.md": {"chunk_count": 13} for i in range(3)}
        }
        self.assertEqual(
            path_checks.check_vector_manifest(
                self.write("m.json", json.dumps(exact)), None, 10.0
            ),
            [],
        )

    def test_unusable_manifest_is_high_not_a_crash(self) -> None:
        for text in (
            "{",
            "[]",
            json.dumps({"files": ["a"]}),
            json.dumps({"files": {}}),
            json.dumps({"files": {"a": {"chunk_count": "12"}, "b": 42}}),
        ):
            found = path_checks.check_vector_manifest(
                self.write("m.json", text), 10, 1.0
            )
            self.assertEqual([f.severity for f in found], ["HIGH"], text)
        null_count = self.write(
            "m.json",
            json.dumps(
                {
                    "files": {
                        "a": {"chunk_count": None},
                        ".worktrees/x/b.md": {"chunk_count": 1},
                    }
                }
            ),
        )
        self.assertIn(
            "1 worklog or worktree",
            path_checks.check_vector_manifest(null_count, None, None)[0].message,
        )

    @unittest.skipIf(
        not hasattr(os, "geteuid") or os.geteuid() == 0,
        "needs a user without root rights",
    )
    def test_unreadable_file_is_named_instead_of_a_traceback(self) -> None:
        self.write("memory/locked.md", FM).chmod(0)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(
                memory_audit.main(["audit", "--memory-dir", str(self.mem)]), 2
            )
        self.assertIn("locked.md", err.getvalue())

    def test_mistyped_folder_is_a_usage_error(self) -> None:
        for option in (
            "--memory-dir",
            "--workspace-dir",
            "--rules-dir",
            "--skills-dir",
        ):
            argv = [
                "audit",
                "--memory-dir",
                str(self.mem),
                option,
                str(self.root / "typo"),
            ]
            with (
                self.assertRaises(SystemExit) as caught,
                contextlib.redirect_stderr(io.StringIO()),
            ):
                memory_audit.main(argv)
            self.assertEqual(caught.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
