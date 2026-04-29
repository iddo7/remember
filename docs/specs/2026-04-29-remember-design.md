# Design: remember — agent memory management tool
Date: 2026-04-29

## Summary

`remember` is a CLI tool that lets AI agents self-manage persistent knowledge about a codebase. Memories are flat markdown files with rich frontmatter, indexed by SQLite, and retrieved at three levels of urgency. Agents write, retrieve, compact, and forget memories using shell commands — no embedding APIs, no daemons, no external services.

## Problem

A single CLAUDE.md grows into a large file that is fully loaded into context every session, regardless of relevance. It is hard to maintain as a codebase evolves. There is no mechanism for agents to forget outdated knowledge, compact redundant entries, or retrieve context selectively.

## Architecture

```
<project-root>/
├── remember.json          # config: where memories live, gc thresholds
└── memories/
    ├── .index.db          # SQLite — derived index, rebuilt from markdown files
    ├── a3f9b2-auth-rules.md
    ├── c7d1e4-payment-migration.md
    └── ...
```

**Source of truth**: markdown files. SQLite is a derived index for metadata queries and ranking. If they diverge, `remember rebuild-index` regenerates the index from files.

### remember.json

```json
{
  "memories_dir": "./memories",
  "gc_max_age_days": 90,
  "gc_min_accesses": 3,
  "max_always_count": 10,
  "max_index_only_count": 50
}
```

### Memory file format

```markdown
---
id: a3f9b2
name: auth-session-tokens
tier: index_only
triggers: ["auth", "session", "middleware", "tokens", "legacy"]
created: 2026-01-15
last_accessed: 2026-04-20
access_count: 12
---
Do not use session token storage in old auth middleware. Legal flagged
it for compliance. New middleware lives in src/auth/v2. Never touch
src/auth/legacy — it is frozen pending deletion.
```

File naming: `<short-id>-<slug>.md`. Flat directory, no subdirs.

### SQLite schema

```sql
CREATE TABLE memories (
  id          TEXT PRIMARY KEY,
  name        TEXT,
  tier        TEXT,       -- always | index_only | on_search
  triggers    TEXT,       -- JSON array
  created     INTEGER,    -- unix timestamp
  last_accessed INTEGER,
  access_count INTEGER,
  file_path   TEXT
);
```

Search is grep-based across file content and triggers. SQLite handles metadata, ranking, and gc queries only. No FTS5.

## Tiers

| Tier | Session behavior | Use for |
|---|---|---|
| `always` | Full content injected unconditionally | Hard rules, team conventions. Keep short. |
| `index_only` | id + name + triggers injected as index | Most memories. Agent decides whether to load full content. |
| `on_search` | Not visible at session start | Historical context, old decisions, rarely needed. |

## Session Lifecycle

```
session start
  → remember session-init
      → inject full content of all `always` memories
      → inject id + name + triggers of all `index_only` memories
      → on_search memories: silent
  → agent reads index, calls `remember get <id>` for relevant entries

mid-session
  → agent calls `remember write` when it learns something worth keeping
  → agent calls `remember get <id>` for specific memories
  → agent calls `remember search "..."` to surface on_search memories

session end (optional)
  → agent calls `remember gc --dry-run` to review stale candidates
  → agent calls `remember forget <id>` or `remember compact <id1> <id2>`
```

### session-init output format

```
=== ALWAYS MEMORIES ===
[full content of each always memory]

=== AVAILABLE MEMORIES (index_only) ===
[a3f9b2] auth-session-tokens       triggers: auth, session, middleware, tokens
[c7d1e4] payment-flow-migration    triggers: payments, stripe, webhook
[b2a8f1] remember-tool-next-steps  triggers: remember, memory-tool, improvements
```

## CLI Reference

### Write
```bash
remember write \
  --name "auth-session-tokens" \
  --tier index_only \
  --triggers "auth,session,middleware,tokens" \
  "content here"
```

`--replaces "id1,id2"` deletes those memories atomically after the new one is written. Used for compaction.

### Get
```bash
remember get a3f9b2
```
Updates `last_accessed` and increments `access_count`.

### Search
```bash
remember search "rust binary"
```
Grep across all memory content and triggers. Results ranked by `recency × access_count`.

### Forget
```bash
remember forget a3f9b2
```

### Change tier
```bash
remember tier a3f9b2 always       # promote
remember tier a3f9b2 on_search    # demote
```

### Compact
Agent reads source memories, synthesizes merged content, writes in one shot:
```bash
# step 1: read sources
remember get a3f9b2
remember get c7d1e4

# step 2: write merged, delete originals
remember write \
  --name "auth-consolidated" \
  --replaces "a3f9b2,c7d1e4" \
  --tier index_only \
  --triggers "auth,session,middleware" \
  "merged content"
```

### GC
```bash
remember gc --dry-run
```
Output:
```
FORGET CANDIDATES:
[e5c3d9] old-api-design   age: 94d  accessed: 2x  last: 87d ago  → never used, very old
[f1a2b3] temp-workaround  age: 34d  accessed: 0x  last: never    → never accessed

STATS:
  always:     3 memories  (max recommended: 10)
  index_only: 12 memories (max recommended: 50)
  on_search:  28 memories
  total:      43 memories

No action taken. Run `remember gc` to apply or `remember forget <id>` manually.
```

```bash
remember gc    # apply thresholds from remember.json
```

### Other
```bash
remember list            # table of all memories with metadata
remember rebuild-index   # regenerate SQLite from markdown files
```

## Atomic Memory Principle

One concern per memory. The atom is the *concern*, not the sentence — a memory can be a list as long as every item is about the same topic. If you find yourself writing "and also...", split it.

Hard cap: ~400 tokens per memory. Anything longer should be two memories.

**Good triggers** are specific. Write the words you'd naturally search for when you need this information:
```
bad:  ["code", "function", "important"]
good: ["auth", "session", "middleware", "tokens", "legacy"]
```

## The Skill

Loaded via Claude Code hook or as an `always` memory. Teaches agents:

**At session start**: run `remember session-init`. Load `index_only` entries relevant to your current task before starting work.

**During work**: write a memory when you learn a constraint, decision, gotcha, or future idea not obvious from the code.

**Tier selection**: `always` for universal rules (keep short). `index_only` for most memories. `on_search` when unsure.

**At session end**: run `remember gc --dry-run`. Compact related memories, forget stale ones.

**Never**: duplicate information already in the code. Write memories over ~400 tokens. Let `always` memories accumulate without pruning.

## Open Questions / Future Work

- Token budget tracking: count tokens across `always` memories, warn when approaching context limits
- Folder categories: deliberately omitted v1, may revisit if users want it
- Rust binary: target once shell/Python CLI is stable and iteration is complete
- Conversation compaction: compact a long conversation into several focused memories rather than one large file (see FUTURE_IDEA.MD)
- Semantic search: optional embedding-based retrieval for `on_search` deep dives, if keyword search proves insufficient
