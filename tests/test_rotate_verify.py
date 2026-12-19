#!/usr/bin/env python3
"""Edge cases for the rotation proof: each test is a rotation that once got the wrong verdict."""

from __future__ import annotations

import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = (
    Path(__file__).resolve().parents[1]
    / "skills"
    / "agent-memory-maintenance"
    / "scripts"
)
sys.path.insert(0, str(SCRIPTS_DIR))

import memory_audit  # noqa: E402
import rotate_verify  # noqa: E402

FACT = "Decision 2026-10-12: keep every database migration reversible and store its rollback script beside it."


class RotationCases(unittest.TestCase):
    """Run verify_rotation on small synthetic before/after pairs."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.snap = Path(self.tmp.name) / "snap"
        self.mem = Path(self.tmp.name) / "memory"
        self.snap.mkdir()
        self.mem.mkdir()
        self.core = self.mem / "p.md"
        self.hist = self.mem / "p-history.md"

    def rotate(
        self, old_core: str, new_core: str, new_hist: str, old_hist: str | None = None
    ) -> rotate_verify.RotationReport:
        """Write the before/after pair and return the verdict."""
        (self.snap / "p.md").write_text(old_core, encoding="utf-8")
        if old_hist is not None:
            (self.snap / "p-history.md").write_text(old_hist, encoding="utf-8")
        self.core.write_text(new_core, encoding="utf-8")
        self.hist.write_text(new_hist, encoding="utf-8")
        return rotate_verify.verify_rotation(
            self.snap, self.core, self.hist, first_rotation=old_hist is None
        )

    def test_lost_line_that_mentions_the_history_file_fails(self) -> None:
        fact = "- Moved the parser notes to p-history.md and dropped the old tokenizer for good"
        rep = self.rotate(
            f"# P\n{fact}\n", "# P\n", "## Rotated 2026-12-19 from p.md\n"
        )
        self.assertFalse(rep.ok)
        self.assertEqual(rep.missing_lines, [fact])

    def test_lost_comment_and_lost_updated_sentence_fail(self) -> None:
        old = (
            "# P\n<!-- never deploy on Friday -->\nupdated: timeout is now 5 seconds\n"
        )
        rep = self.rotate(old, "# P\n", "x\n")
        self.assertEqual(len(rep.missing_lines), 2)

    def test_new_date_stamp_is_not_a_lost_line(self) -> None:
        rep = self.rotate(
            "---\nupdated: 2026-12-01\n---\n# P\n",
            "---\nupdated: '2026-12-19'\n---\n# P\n",
            "x\n",
        )
        self.assertTrue(rep.ok, rep)

    def test_block_appended_twice_to_history_fails(self) -> None:
        rep = self.rotate(f"# P\n{FACT}\n", "# P\n", f"{FACT}\n{FACT}\n")
        self.assertFalse(rep.ok)
        self.assertEqual(rep.duplicate_lines, [FACT])

    def test_duplicate_that_existed_before_is_not_blamed_on_the_rotation(self) -> None:
        rep = self.rotate(
            f"# P\n{FACT}\n- done\n",
            f"# P\n{FACT}\n",
            f"{FACT}\n- done\n",
            old_hist=f"{FACT}\n",
        )
        self.assertTrue(rep.ok, rep)

    def test_table_separator_is_not_a_duplicate(self) -> None:
        sep = "|" + "---|" * 20
        rep = self.rotate(
            f"| a |\n{sep}\n| 1 |\n", f"| a |\n{sep}\n", f"{sep}\n| 1 |\n"
        )
        self.assertTrue(rep.ok, rep)

    def test_long_line_split_at_spaces_counts_as_kept(self) -> None:
        rep = self.rotate(
            "First sentence. Second sentence.\n",
            "# P\n",
            "First sentence.\n\nSecond sentence.\n",
        )
        self.assertTrue(rep.ok, rep)

    def test_split_pieces_cannot_stand_in_for_other_lost_lines(self) -> None:
        rep = self.rotate("A B\nA\nB\n", "# P\n", "A\nB\n")
        self.assertEqual(rep.missing_lines, ["A B"])

    def test_snapshot_folder_that_is_the_live_folder_fails(self) -> None:
        self.core.write_text("# P\n", encoding="utf-8")
        self.hist.write_text("x\n", encoding="utf-8")
        rep = rotate_verify.verify_rotation(self.mem, self.core, self.hist)
        self.assertFalse(rep.ok)
        self.assertTrue(any("same file" in e for e in rep.errors))

    def test_core_given_as_history_fails(self) -> None:
        (self.snap / "p.md").write_text("# P\n", encoding="utf-8")
        self.core.write_text("# P\n", encoding="utf-8")
        self.assertTrue(
            rotate_verify.verify_rotation(self.snap, self.core, self.core).errors
        )

    def test_missing_history_backup_fails_unless_it_is_the_first_rotation(self) -> None:
        self.rotate("# P\nx\n", "# P\n", "x\n")
        rep = rotate_verify.verify_rotation(self.snap, self.core, self.hist)
        self.assertFalse(rep.ok)
        self.assertIn("--first-rotation", rep.errors[0])
        argv = [
            "verify-rotation",
            "--snapshot-dir",
            str(self.snap),
            "--core",
            str(self.core),
            "--history",
            str(self.hist),
        ]
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(memory_audit.main(argv), 1)
            self.assertEqual(memory_audit.main([*argv, "--first-rotation"]), 0)

    def test_stamps_in_the_body_and_table_rows_are_content(self) -> None:
        old = "# P\nupdated: 2026-12-01\noriginSessionId: abc\n|---|---|\n"
        self.assertEqual(len(self.rotate(old, "# P\n", "x\n").missing_lines), 3)

    def test_stamp_with_comment_may_change(self) -> None:
        rep = self.rotate(
            "---\nupdated: 2026-12-01 # old\n---\n",
            "---\nupdated: 2026-12-19 # new\n---\n",
            "x\n",
        )
        self.assertTrue(rep.ok, rep)

    def test_lost_frontmatter_header_fails(self) -> None:
        rep = self.rotate(
            "---\nstatus: active\n---\n# P\n", "status: active\n# P\n", "x\n"
        )
        self.assertTrue(any("header was lost" in e for e in rep.errors), rep)

    def test_lost_indentation_fails(self) -> None:
        self.assertEqual(
            self.rotate(
                "if ready:\n    publish()\n", "if ready:\npublish()\n", "x\n"
            ).missing_lines,
            ["    publish()"],
        )

    def test_changed_undecodable_byte_fails(self) -> None:
        self.rotate("", "# P\n", "x\n")
        (self.snap / "p.md").write_bytes(b"caf\xe9\n")
        self.hist.write_bytes(b"caf\xe8\n")
        self.assertFalse(
            rotate_verify.verify_rotation(
                self.snap, self.core, self.hist, first_rotation=True
            ).ok
        )

    def test_table_row_must_not_be_split(self) -> None:
        self.assertEqual(
            self.rotate("| A | B |\n", "# P\n", "| A |\nB |\n").missing_lines,
            ["| A | B |"],
        )

    def test_split_list_item_with_indented_continuation_counts_as_kept(self) -> None:
        for second in ("Second part.", "  Second part."):
            rep = self.rotate(
                "- First part. Second part.\n", "# P\n", f"- First part.\n{second}\n"
            )
            self.assertTrue(rep.ok, rep)

    def test_changed_spacing_is_not_a_split(self) -> None:
        line = "grep -F 'ERROR  timeout' app.log"
        self.assertEqual(
            self.rotate(
                line + "\n", "# P\n", "grep -F 'ERROR timeout' app.log\n"
            ).missing_lines,
            [line],
        )

    def test_table_without_outer_pipes_must_not_be_split(self) -> None:
        for pieces in ("Cloud API |\nOps\n", "Cloud\nAPI | Ops\n"):
            rep = self.rotate("Cloud API | Ops\n", "# P\n", pieces)
            self.assertEqual(rep.missing_lines, ["Cloud API | Ops"])

    def test_lost_separator_line_fails(self) -> None:
        old = "```\nkind: A\n---\nkind: B\n```\n"
        self.assertEqual(
            self.rotate(old, "# P\n", "```\nkind: A\nkind: B\n```\n").missing_lines,
            ["---"],
        )

    def test_split_lines_that_share_sentences(self) -> None:
        a, b, c = (f"Sentence {name} " + "word " * 15 + "end." for name in "ABC")
        self.assertTrue(
            self.rotate(f"{a} {b}\n{a} {c}\n", "# P\n", f"{a}\n{b}\n{a}\n{c}\n").ok
        )
        self.assertTrue(self.rotate(f"{a}  {b}\n", "# P\n", f"{a}\n{b}\n").ok)
        self.assertTrue(self.rotate("A B C\nA B C D\n", "A\nB\nC\nD\n", "A\nB C\n").ok)

    def test_history_can_be_verified_against_its_archive(self) -> None:
        archive = self.mem / "archive" / "2026-12-p.md"
        archive.parent.mkdir()
        (self.snap / "p-history.md").write_text("old\nnew\n", encoding="utf-8")
        self.hist.write_text("new\n", encoding="utf-8")
        archive.write_text("old\n", encoding="utf-8")
        self.assertTrue(
            rotate_verify.verify_rotation(
                self.snap, self.hist, archive, first_rotation=True
            ).ok
        )

    def test_text_output_names_the_lost_line(self) -> None:
        self.rotate(f"# P\n{FACT}\n", "# P\n", "x\n", old_hist="")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = memory_audit.main(
                [
                    "verify-rotation",
                    "--snapshot-dir",
                    str(self.snap),
                    "--core",
                    str(self.core),
                    "--history",
                    str(self.hist),
                ]
            )
        self.assertEqual(code, 1)
        self.assertIn(FACT, out.getvalue())


if __name__ == "__main__":
    unittest.main()
