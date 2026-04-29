---
name: remember
argument-hint: "[write|get|search|forget|list|gc] [args]"
description: >
  Manage persistent agent memories using the remember CLI. ALWAYS trigger when
  the user says "remember X" or "remember this" — treat it as an explicit
  instruction to write a memory immediately, without asking for confirmation.
  Also trigger on: "save this for later", "what do you know about X",
  "forget that", "what did we decide about X".
---

# remember — agent memory management

> **"remember X"** — when the user says this, write a memory immediately.
> Pick an appropriate name, tier, and triggers; confirm with the ID returned.
> Do not ask "are you sure" or "what tier" — just write it.

`remember` is a CLI tool giving agents self-managed persistent memory. Memories
are markdown files with frontmatter, indexed by SQLite, and retrieved at three
urgency tiers.

## CLI reference

```
./remember write --name <name> --tier <tier> --triggers <t1,t2> "<content>"
./remember get <id>
./remember search "<query>"
./remember forget <id>
./remember tier <id> <tier>
./remember list
./remember session-init
./remember gc [--dry-run]
./remember rebuild-index
./remember init
```

All `<id>` arguments accept a prefix (first 4+ chars).

All commands exit 0 on success, 1 on error, with a clear message to stderr — run them directly, no error-guard needed.

## Tiers

| Tier | Session-init behaviour |
|------|------------------------|
| `always` | Full content injected every session. Use for critical invariants (≤10). |
| `index_only` | ID + name + triggers shown; agent fetches full body on demand. Use for reference knowledge (≤50). |
| `on_search` | Invisible at session start; surfaced only by `search`. Use for historical/archival entries. |

## When to write a memory

Write a memory when you learn something that will matter in a future session and
is NOT already obvious from reading the code or git history:

- A non-obvious architectural decision and its reason
- A constraint that isn't documented anywhere
- A gotcha or footgun that bit you during work
- A recurring preference the user has expressed
- Context about an ongoing initiative (deadline, owner, motivation)

**Don't write** memories for things derivable from the codebase, git log, or
existing docs.

## When to retrieve

- At session start: `session-init` is auto-injected via hook — read the index
- When working on something where a trigger word matches: `./remember search "<keyword>"`
- When the session-init index shows a relevant `index_only` entry: `./remember get <id>`

## Choosing triggers

Triggers drive search ranking. Use:
- Technical terms directly related to the content (`auth`, `payment`, `migration`)
- File or module names if the memory is scoped to them
- Action words if relevant (`refactor`, `deploy`, `freeze`)

Avoid generic words (`important`, `note`, `info`).

## Lifecycle management

- Run `./remember gc --dry-run` periodically to see stale candidates
- Use `--replaces <id>` on `write` to atomically supersede an old memory
- Demote memories to `on_search` when they're no longer actively relevant
- `forget` memories that are outright wrong or fully superseded

### Updating stale memories

When you encounter a memory whose content conflicts with current observed state
(code, files, git log), **update it immediately** — don't silently act on stale
facts. The pattern:

```bash
./remember write --name "<same-or-updated-name>" --tier <tier> \
  --triggers "<triggers>" --replaces <old-id> "<new content>"
```

Use `--replaces` so the old entry is atomically removed. If only a field
changed (tier, triggers), prefer `./remember tier` or re-writing rather than
leaving two copies. After updating, note to the user that the memory was stale
and has been refreshed.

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
