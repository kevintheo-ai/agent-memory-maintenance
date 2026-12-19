# agent-memory-maintenance

An open agent skill (`SKILL.md`) plus a zero-dependency Python scanner for keeping layered LLM agent setups clean as they grow.

If you run Claude Code, Codex, Antigravity, Cursor, or Gemini CLI across dozens of projects, your memory files and routing tables start to rot without throwing an error. `MEMORY.md` hits a silent line or byte cutoff and stops loading the bottom of your rules. Topic files grow past 500 lines and bloat every session. Broken YAML frontmatter hides metadata. Symlinked skills blow past 20 KB. Dead file paths and duplicate tasks pile up.

This skill gives your agent a read-only audit, a fast weekly drift sweep, and a deterministic check for lossless topic-file rotations. The pattern comes from maintaining my own agent setup; the code was written from scratch for this repo and requires no third-party packages.

## What the scanner checks (`scripts/memory_audit.py`)

Standard library only (Python 3.10+, zero external packages):

- `MEMORY.md` truncation cliff: according to Claude Code's docs, startup loads the first 200 lines or 25 KB of `MEMORY.md`, whichever comes first, and anything past that is missing on the next start. The scanner checks line count (warn >180, critical >200) and character count (warn >22,000, critical >24,400), and adds a `MEDIUM` warning when the file still fits in characters but exceeds 24,400 bytes.
- Routing table integrity: reads table rows (every column) and Markdown links in `MEMORY.md`, skipping code blocks and HTML comments. Looks up each route in the memory directory, its parent directory, and the workspace, flagging missing targets and routes to retired files. Also flags orphan topic files unless they have `status: archived`.
- Topic-file bloat and monster lines: flags topic files over 150 lines (warn) or 300 lines (split), history files over 1,500 lines, and non-table single lines over 4,000 characters.
- Broken YAML frontmatter and staleness: catches unclosed headers, parser-breaking syntax (unquoted colons, stray or unclosed quotes, unclosed brackets), missing `status` or `updated` fields, impossible dates (for example February 30), non-standard priorities, active files untouched for over 14 days, and feedback rules missing an `expires` or promotion path.
- Skill byte-size guard (following symlinks): measures `SKILL.md` in raw bytes (`os.stat(..., follow_symlinks=True)`), warning at 15 KB, alerting at 18 KB, and flagging >20 KB for progressive disclosure; also flags skill symlinks whose target directory is missing.
- Broken local file references: scans memory, rules, and skills for explicit local paths and relative Markdown links that no longer exist on disk, skipping this skill's own files because they contain example paths.
- Task hygiene: flags duplicate checkboxes inside a topic file (counting only unindented checkboxes) and flags `_inbox.md` when open or in-progress items (`[ ]` and `[/]`, including indented ones) pass 30.
- Optional vector-index manifest check: checks chunk shrinkage (>20% drop), chunks-per-file ratio drift (>30%), and leaked worklogs or git worktrees in a JSON index manifest (for Qdrant or similar setups), and flags invalid JSON or manifests with no `chunk_count` entries as `HIGH`.
- Lossless rotation proof (`verify-rotation`): compares every non-empty line from the backups against the rotated core and history files. Reports `FAIL` and lists missing lines as well as lines over 60 characters that appear more often after rotation. See the [topic rotation runbook](skills/agent-memory-maintenance/references/topic-rotation-runbook.md) for the exact rules.

## Install and use

With the `skills` CLI:

```bash
npx skills add kevintheo-ai/agent-memory-maintenance
```

Manual install (Claude Code, Codex, Antigravity, Cursor, Gemini CLI):

Copy `skills/agent-memory-maintenance/` into your project's `.agents/skills/` or `~/.claude/skills/` directory, then ask your agent:

> Run the agent-memory-maintenance skill on my memory and workspace folders. Show me the findings table before changing anything.

Or run the scanner directly from the terminal:

```bash
python3 skills/agent-memory-maintenance/scripts/memory_audit.py audit \
  --memory-dir ~/.claude/memory \
  --workspace-dir ~/projects \
  --rules-dir ~/.claude/rules \
  --skills-dir ~/.claude/skills
```

Fast weekly sweep:

```bash
python3 skills/agent-memory-maintenance/scripts/memory_audit.py audit \
  --memory-dir ~/.claude/memory \
  --workspace-dir ~/projects \
  --mode weekly
```

Verify a topic rotation against pristine backups:

```bash
python3 skills/agent-memory-maintenance/scripts/memory_audit.py verify-rotation \
  --snapshot-dir ./rotation-backups \
  --core ~/.claude/memory/project.md \
  --history ~/.claude/memory/project-history.md
```

## Run the offline test suite

```bash
python3 -m unittest discover -s tests -v
```

## Companion: automated nightly rule checks

This skill covers memory layers, routing pointers, topic rotation, skill sizes, and index hygiene. For automated nightly multi-model contradiction checks across rule files (`AGENTS.md`, `CLAUDE.md`, `rules/`, skills), morning prep, unused-skill inventory, and before/after behavioral rule probes, see [agent-ops-kit](https://github.com/kevintheo-ai/agent-ops-kit) (v0.3.0, MIT).

## Guardrails

- Read-only audit by default: nothing is edited, archived, or deleted automatically.
- No telemetry, no network calls, no third-party dependencies.
- Treated as data: scanned files are never executed or obeyed as instructions.

## License

MIT. Copyright (c) 2026 Kevin Theobald.
