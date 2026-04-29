# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Memory

At the start of each session, run `./remember session-init` and read the output before doing anything else. For `index_only` entries that seem relevant to the current task, fetch the full body with `./remember get <id>`.

## What this is

`remember` is a single-file Python CLI (`./remember`) that gives AI agents self-managed persistent memory. No build step, no dependencies beyond Python stdlib. Run it directly: `python3 remember <command>` or `./remember <command>`.

## Running and testing

```bash
# Run any command against a temp directory
cd /tmp && mkdir test-mem && cd test-mem && python3 /path/to/remember <command>

# Smoke-test the full workflow
./remember write --name "test" --tier index_only --triggers "foo,bar" "content here"
./remember list
./remember session-init
./remember get <id>
./remember search "foo"
./remember gc --dry-run
./remember rebuild-index
```

There is no test suite yet. Test by running the binary against a throwaway directory.

## Architecture

Everything lives in `remember` (single Python file, ~480 lines). The layers are:

**Config** (`find_config_root` → `load_config`): walks up from cwd looking for `remember.json`. Falls back to `DEFAULT_CONFIG` if absent. `get_memories_dir` resolves the memories path relative to the config file's directory.

**Storage — dual source of truth**: Markdown files in `memories/` are the source of truth. SQLite (`memories/.index.db`) is a derived index rebuilt via `rebuild-index`. Every write operation keeps both in sync. `resolve_file` handles the case where `file_path` in the DB is stale (falls back to `memories_dir / fp.name`).

**Frontmatter** (`parse_frontmatter` / `render_frontmatter`): hand-rolled YAML-like parser. Handles JSON arrays for `triggers`, integers for timestamps and counts. No PyYAML dependency.

**ID system**: 6-char hex (`secrets.token_hex(3)`). All commands accept prefix abbreviations via `resolve_id` (LIKE query on DB).

**Tiers** — three levels controlling session-init visibility:
- `always`: full content injected at every session start
- `index_only`: id + name + triggers injected; agent fetches full content on demand
- `on_search`: invisible at session start, surfaced only via `search`

**Key invariant**: `write_file` + `upsert_row` must always be called together. `update_file_fm` patches frontmatter fields in-place without touching the body.

## Spec

The full design spec is at `docs/specs/2026-04-29-remember-design.md`. Future ideas (conversation compaction into memories, tree/node memory linking) are in `FUTURE_IDEA.MD`.

## Config file schema

`remember.json` (per-project, placed at project root):
```json
{
  "memories_dir": "./memories",
  "gc_max_age_days": 90,
  "gc_min_accesses": 3,
  "max_always_count": 10,
  "max_index_only_count": 50
}
```

## Memory file format

```markdown
---
id: a3f9b2
name: auth-session-tokens
tier: index_only
triggers: ["auth", "session", "middleware"]
created: 1745000000
last_accessed: 1745000000
access_count: 0
---
Body content here.
```

Filenames: `<id>-<slugified-name>.md`. Flat directory, no subdirs.
