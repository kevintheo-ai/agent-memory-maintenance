# Lossless Topic-File Rotation Runbook

Use this runbook whenever a topic file crosses 300 lines, regrows sharply after a prior rotation, or contains single lines over 4,000 characters.

## Before You Touch Anything

1. **Check for parallel sessions.** If a topic file's modification timestamp is from today and another agent session is editing it, skip that file and note it for the human.
2. **Save pristine snapshots first.** Copy the current `<topic>.md` and `<topic>-history.md` (if it exists) into a dedicated backup directory (`./rotation-backups/`). Never overwrite this backup folder during retries.

## What Stays in Core vs. What Moves to History

**Keep in `<topic>.md` (core):**
- YAML frontmatter (`status`, `priority`, `updated`, short `next-action`).
- Current status summary, active links, and Source of Truth section.
- Open `## Tasks` (`- [ ]` and `- [/]`).
- The most recent ~14 days of active entries.

**Move verbatim to `<topic>-history.md`:**
- Completed task blocks (`- [x]`) and older session chronicles.
- Superseded technical details or resolved incident logs.
- Wrap moved sections under `## Rotated YYYY-MM-DD from <topic>.md` and leave a single one-line pointer in the core file.

**Cold archive (`archive/YYYY-MM-<topic>.md`):**
- When `<topic>-history.md` crosses 1,500 lines, move the oldest quarter verbatim into `archive/YYYY-MM-<topic>.md` with `status: archived`.
- Run this as a separate step with its own snapshot directory, then verify it the same way with `verify-rotation` using `<topic>-history.md` as `--core` and the archive file as `--history` (plus `--first-rotation` when the archive file is new).

## Handling Monster Lines (>4,000 Characters)

- Never split Markdown table rows (lines starting with `|`).
- For long prose paragraphs or bloated frontmatter `next-action` fields, split at sentence boundaries into lines under 3,500 characters or move the older history out of frontmatter into the history file.

## Mandatory Programmatic Proof

Never rely on visual eyeballing after a rotation. Run:

```bash
python3 scripts/memory_audit.py verify-rotation \
  --snapshot-dir ./rotation-backups \
  --core ~/.claude/memory/topic.md \
  --history ~/.claude/memory/topic-history.md
```

What the script verifies:
- Every non-empty line is compared including leading indentation (trailing spaces are ignored). Only the frontmatter fields `updated`, `modified`, and `originSessionId` may disappear. Horizontal rules (`---`) count as content and must not disappear.
- An existing pointer line to the history file also counts as content: leave it as it is or move it along into history.
- A long line may be split at spaces into consecutive lines and still counts as preserved. Continuation lines may be indented (as in Markdown lists). Other changes to spaces within the line count as lost content. Table rows must not be split.
- A duplicate means a line longer than 60 characters appears more often after rotation than before (in both files or twice in one file).
- Both files need a backup in the snapshot directory. If the history file did not exist before rotation, pass `--first-rotation`; without a backup and without that option, the result is `FAIL`.
- The check also returns `FAIL` if a backup and the checked file are the same file, or if the frontmatter header was lost.
- Output lists the missing and duplicate lines (up to 20 of each type, or all with `--json`). Exit code is `0` on `PASS` and `1` on `FAIL`. Only finish when it prints `PASS`.

For a cold archive step (moving the oldest quarter of `<topic>-history.md` into `archive/`), use a separate snapshot directory and run the same check with the history file as `--core` and the archive file as `--history` (add `--first-rotation` when the archive file is new):

```bash
python3 scripts/memory_audit.py verify-rotation \
  --snapshot-dir ./archive-backups \
  --core ~/.claude/memory/topic-history.md \
  --history ~/.claude/memory/archive/YYYY-MM-topic.md \
  --first-rotation
```
