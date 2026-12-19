# Layered Memory & Pointer Architecture

Treat an AI agent's context like computer storage instead of dumping every rule and note into one giant file.

## Three Storage Layers

1. **RAM (always loaded, small token budget):**
   - Global `AGENTS.md` (core operating rules, safety rails, git discipline).
   - `MEMORY.md` (compact pointer table mapping domain keywords to topic files or project `AGENTS.md`).
   - Always-on `rules/` (only universal behavioral guardrails that apply in every session).
   - Hard ceiling: keep `MEMORY.md` under 200 lines AND under 22,000 characters. Many agent harnesses silently truncate at ~24.4 KB even if line count looks fine.

2. **SSD (loaded on demand via pointers or path triggers):**
   - **Topic files (`memory/<topic>.md`):** Active state, decisions, open tasks, and source-of-truth links for one project or domain. Target <= 150 lines (warn), hard split at 300 lines.
   - **Folder-level `AGENTS.md`:** Project-specific rules loaded only when an agent reads files inside that folder.
   - **Path-scoped `rules/*.md`:** YAML `paths:` globs (for example `**/*.py`, `**/scripts/**`, `**/pricing*`) so domain rules load only when touching matching files, keeping baseline context lean.
   - **Skills (`skills/<name>/SKILL.md`):** On-demand playbooks with deep details in `references/` so each `SKILL.md` stays under 15 to 18 KB.

3. **HDD (searchable long-term archive and vector index):**
   - **History & Archive files:** `<topic>-history.md` (verbatim rotated logs) and `archive/YYYY-MM-<topic>.md` (quarterly cold storage).
   - **Vector database (such as Qdrant with hybrid dense + sparse search):** Structured long-term memories (decisions, contacts, facts with staleness/superseded tracking) plus a full markdown corpus index for cross-project recall.

## Routing Table Pattern

Keep `MEMORY.md` rows short and deterministic:

```markdown
| Keywords / Domain | Pointer |
|---|---|
| Auth, sessions, tokens | auth.md |
| Background jobs, queues, retries | services/worker/AGENTS.md |
| API sync, webhooks | api-sync.md |
```

## Expiration Paths Prevent Silent Bloat

Every memory artifact needs a shrink path when created:
- Temporary feedback notes: either `expires: YYYY-MM-DD` or promotion into `rules/`.
- Topic files: top-level `status: active | paused | archived` plus `updated: YYYY-MM-DD`.
- Reference docs: named owner topic file so dead references get archived when the project ends.
