# Vector Index Hygiene (Qdrant or Equivalent)

When you index a Markdown workspace into a vector database (for example Qdrant with BGE-M3 hybrid search), index failures are usually silent. Queries keep returning results even after half the corpus disappears or noisy logs drown out real decisions.

## Two Signals That Catch Silent Index Decay

1. **Chunk shrinkage (>20% below baseline):**
   An organic workspace grows over time. Growth above your recorded baseline is normal (just update the baseline with today's date). A drop of more than 20% below baseline signals silent deletion, a broken mount, or a failed reindex.
2. **Chunks-per-file ratio (>30% drift from baseline):**
   This ratio is scale-free. If your corpus normally averages 25 to 30 chunks per file and suddenly drops to 10 or jumps to 60, your chunker broke or giant append-only logs entered the index.

Never auto-update your baseline from the script itself: if real data disappears slowly, a self-updating baseline walks downhill with it and hides the loss. Keep a dated manual baseline instead.

## Manifest Format and Scanner Options

The scanner expects the JSON index manifest in this shape:

```
{
  "files": {
    "<path>": {
      "chunk_count": <number>
    }
  }
}
```

A manifest that is not valid JSON, or where no file entry has a `chunk_count`, is reported as a `HIGH` finding.

Pass the manifest and recorded baselines to `scripts/memory_audit.py audit`:

```bash
python3 scripts/memory_audit.py audit \
  --memory-dir ~/.claude/memory \
  --workspace-dir ~/projects \
  --manifest /path/to/markdown_manifest.json \
  --baseline-chunks 50000 \
  --baseline-ratio 25.0
```

- `--manifest`: path to the JSON index manifest.
- `--baseline-chunks`: recorded baseline total chunk count (flags drops over 20%).
- `--baseline-ratio`: recorded baseline chunks-per-file ratio (flags drift over 30%).

## What to Exclude from Semantic Indexing

- Append-only raw worklogs (`WORKLOG.md`, `worklog.noindex/`). One giant worklog can generate thousands of noisy chunks that outrank clean decision files.
- Temporary git worktrees (`*-wt-*`, `.worktrees/`). Deleting a worktree without cleaning manifest-less points leaves thousands of orphan chunks behind.
- Backups and generated build artifacts (`_backups/`, `node_modules/`, `dist/`).

## Structured Memory Cleanup

If you also store structured memories alongside Markdown chunks:
- Keep implementation trivia (line fixes, temporary debug output) out of long-term memory; code and topic files own those.
- Mark superseded facts instead of leaving conflicting versions active side by side.
- Audit stale or TTL-expired memories (for example old prices or temporary deadlines) during monthly cleanup.
