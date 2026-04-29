#!/usr/bin/env python3
"""Tests for the remember CLI."""

import importlib.util
import json
import secrets
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

SCRIPT = Path(__file__).parent / "remember"


# ── Load module for unit tests ────────────────────────────────────────────────

def _load_mod():
    from importlib.machinery import SourceFileLoader
    loader = SourceFileLoader("_remember", str(SCRIPT))
    spec = importlib.util.spec_from_loader("_remember", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod

MOD = _load_mod()


# ── Test helpers ──────────────────────────────────────────────────────────────

class Project:
    """Isolated temp project for integration tests."""

    def __init__(self, extra_config=None):
        self._td = tempfile.TemporaryDirectory()
        self.root = Path(self._td.name)
        cfg = dict(MOD.DEFAULT_CONFIG)
        if extra_config:
            cfg.update(extra_config)
        (self.root / "remember.json").write_text(json.dumps(cfg))

    def cleanup(self):
        self._td.cleanup()

    def run(self, *args, stdin=None):
        return subprocess.run(
            [sys.executable, str(SCRIPT)] + list(args),
            capture_output=True, text=True, cwd=self.root,
            input=stdin,
        )

    def write(self, name, content, *, tier="on_search", triggers="", replaces=""):
        cmd = ["write", "--name", name, "--tier", tier]
        if triggers:
            cmd += ["--triggers", triggers]
        if replaces:
            cmd += ["--replaces", replaces]
        cmd.append(content)
        return self.run(*cmd)

    def mem_dir(self):
        return self.root / "memories"

    def db_rows(self):
        db_path = self.mem_dir() / ".index.db"
        if not db_path.exists():
            return []
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        rows = conn.execute("SELECT * FROM memories").fetchall()
        conn.close()
        return [dict(r) for r in rows]

    def written_id(self, result):
        import re
        m = re.match(r"\[([0-9a-f]{6})\]", result.stdout)
        return m.group(1) if m else None

    def write_backdated(self, name, age_days, access_count=0, tier="on_search"):
        """Write a memory file with backdated timestamps, then rebuild index."""
        mem_id = secrets.token_hex(3)
        now = int(time.time())
        old_ts = now - age_days * 86400
        last_ts = old_ts if access_count == 0 else now - 86400

        mem_dir = self.mem_dir()
        mem_dir.mkdir(parents=True, exist_ok=True)
        filename = f"{mem_id}-{MOD.slug(name)}.md"
        filepath = mem_dir / filename

        fm = {
            "id": mem_id, "name": name, "tier": tier,
            "triggers": [], "created": old_ts,
            "last_accessed": last_ts, "access_count": access_count,
        }
        filepath.write_text(MOD.render_frontmatter(fm) + "\nbody\n")
        self.run("rebuild-index")
        return mem_id


# ── Unit tests: pure functions ────────────────────────────────────────────────

class TestParseFrontmatter(unittest.TestCase):
    def test_no_frontmatter(self):
        fm, body = MOD.parse_frontmatter("Hello world")
        self.assertEqual(fm, {})
        self.assertEqual(body, "Hello world")

    def test_empty_text(self):
        fm, body = MOD.parse_frontmatter("")
        self.assertEqual(fm, {})
        self.assertEqual(body, "")

    def test_basic_fields(self):
        text = "---\nid: abc123\nname: test\ntier: always\n---\nBody here."
        fm, body = MOD.parse_frontmatter(text)
        self.assertEqual(fm["id"], "abc123")
        self.assertEqual(fm["name"], "test")
        self.assertEqual(fm["tier"], "always")
        self.assertEqual(body, "Body here.")

    def test_integer_fields(self):
        text = "---\ncreated: 1745000000\naccess_count: 5\n---\n"
        fm, _ = MOD.parse_frontmatter(text)
        self.assertEqual(fm["created"], 1745000000)
        self.assertEqual(fm["access_count"], 5)

    def test_json_array_triggers(self):
        text = '---\ntriggers: ["auth", "session"]\n---\n'
        fm, _ = MOD.parse_frontmatter(text)
        self.assertEqual(fm["triggers"], ["auth", "session"])

    def test_empty_triggers_array(self):
        text = "---\ntriggers: []\n---\n"
        fm, _ = MOD.parse_frontmatter(text)
        self.assertEqual(fm["triggers"], [])

    def test_unclosed_frontmatter_treated_as_no_frontmatter(self):
        text = "---\nid: abc\n"
        fm, _ = MOD.parse_frontmatter(text)
        self.assertEqual(fm, {})

    def test_body_stripped(self):
        text = "---\nid: a\n---\n\n  body content  \n\n"
        _, body = MOD.parse_frontmatter(text)
        self.assertEqual(body, "body content")

    def test_multiline_body(self):
        text = "---\nid: a\n---\nline1\nline2\nline3"
        _, body = MOD.parse_frontmatter(text)
        self.assertEqual(body, "line1\nline2\nline3")


class TestRenderFrontmatter(unittest.TestCase):
    def test_roundtrip(self):
        fm = {
            "id": "abc123", "name": "test", "tier": "index_only",
            "triggers": ["foo", "bar"], "created": 1745000000,
            "last_accessed": 1745000000, "access_count": 3,
        }
        rendered = MOD.render_frontmatter(fm)
        parsed, _ = MOD.parse_frontmatter(rendered + "\nbody")
        self.assertEqual(parsed["id"], fm["id"])
        self.assertEqual(parsed["triggers"], fm["triggers"])
        self.assertEqual(parsed["created"], fm["created"])
        self.assertEqual(parsed["access_count"], fm["access_count"])

    def test_starts_and_ends_with_dashes(self):
        rendered = MOD.render_frontmatter({"id": "x"})
        lines = rendered.split("\n")
        self.assertEqual(lines[0], "---")
        self.assertEqual(lines[-1], "---")

    def test_list_serialized_as_json(self):
        rendered = MOD.render_frontmatter({"triggers": ["a", "b"]})
        self.assertIn('["a", "b"]', rendered)


class TestSlug(unittest.TestCase):
    def test_lowercases(self):
        self.assertEqual(MOD.slug("Hello World"), "hello-world")

    def test_replaces_special_chars(self):
        self.assertEqual(MOD.slug("auth/session tokens!"), "auth-session-tokens")

    def test_no_leading_trailing_dashes(self):
        result = MOD.slug("  test  ")
        self.assertFalse(result.startswith("-"))
        self.assertFalse(result.endswith("-"))

    def test_already_slug(self):
        self.assertEqual(MOD.slug("foo-bar"), "foo-bar")

    def test_consecutive_special_chars_collapsed(self):
        self.assertNotIn("--", MOD.slug("foo  bar"))


# ── Integration tests ─────────────────────────────────────────────────────────

class TestWrite(unittest.TestCase):
    def setUp(self):
        self.p = Project()

    def tearDown(self):
        self.p.cleanup()

    def test_creates_file_and_db_row(self):
        r = self.p.write("my-memory", "content here", tier="on_search", triggers="foo,bar")
        self.assertEqual(r.returncode, 0)
        rows = self.p.db_rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["name"], "my-memory")
        self.assertEqual(rows[0]["tier"], "on_search")
        self.assertEqual(len(list(self.p.mem_dir().glob("*.md"))), 1)

    def test_file_has_correct_frontmatter(self):
        r = self.p.write("test-mem", "body text", tier="always", triggers="x,y")
        mem_id = self.p.written_id(r)
        md = next(self.p.mem_dir().glob("*.md"))
        fm, body = MOD.parse_frontmatter(md.read_text())
        self.assertEqual(fm["id"], mem_id)
        self.assertEqual(fm["name"], "test-mem")
        self.assertEqual(fm["tier"], "always")
        self.assertEqual(fm["triggers"], ["x", "y"])
        self.assertEqual(body, "body text")

    def test_output_format(self):
        import re
        r = self.p.write("hello", "content")
        self.assertRegex(r.stdout.strip(), r"\[[0-9a-f]{6}\] hello → [0-9a-f]{6}-hello\.md")

    def test_triggers_stored_as_list(self):
        self.p.write("t", "c", triggers="a,b,c")
        rows = self.p.db_rows()
        self.assertEqual(json.loads(rows[0]["triggers"]), ["a", "b", "c"])

    def test_empty_triggers_stored_as_empty_list(self):
        self.p.write("t", "c")
        rows = self.p.db_rows()
        self.assertEqual(json.loads(rows[0]["triggers"]), [])

    def test_replaces_deletes_old_db_row(self):
        r1 = self.p.write("old-mem", "old content")
        old_id = self.p.written_id(r1)
        self.p.write("new-mem", "new content", replaces=old_id)
        ids = [row["id"] for row in self.p.db_rows()]
        self.assertNotIn(old_id, ids)
        self.assertEqual(len(ids), 1)

    def test_replaces_deletes_old_file(self):
        r1 = self.p.write("old-mem", "old content")
        old_id = self.p.written_id(r1)
        self.p.write("new-mem", "new content", replaces=old_id)
        self.assertEqual(list(self.p.mem_dir().glob(f"{old_id}-*.md")), [])

    def test_oversized_content_rejected(self):
        big = "x" * (MOD.DEFAULT_CONFIG["max_memory_tokens"] * 4 + 100)
        r = self.p.write("big", big)
        self.assertEqual(r.returncode, 1)
        self.assertIn("too large", r.stderr)
        self.assertEqual(len(self.p.db_rows()), 0)

    def test_access_count_initialized_to_zero(self):
        self.p.write("mem", "c")
        self.assertEqual(self.p.db_rows()[0]["access_count"], 0)


class TestGet(unittest.TestCase):
    def setUp(self):
        self.p = Project()

    def tearDown(self):
        self.p.cleanup()

    def test_returns_body(self):
        self.p.write("mem", "the body content")
        mem_id = self.p.db_rows()[0]["id"]
        r = self.p.run("get", mem_id)
        self.assertEqual(r.returncode, 0)
        self.assertIn("the body content", r.stdout)

    def test_does_not_include_frontmatter(self):
        self.p.write("mem", "body only")
        mem_id = self.p.db_rows()[0]["id"]
        r = self.p.run("get", mem_id)
        self.assertNotIn("---", r.stdout)
        self.assertNotIn("tier:", r.stdout)

    def test_increments_access_count_in_db(self):
        self.p.write("mem", "content")
        mem_id = self.p.db_rows()[0]["id"]
        self.p.run("get", mem_id)
        self.p.run("get", mem_id)
        self.assertEqual(self.p.db_rows()[0]["access_count"], 2)

    def test_increments_access_count_in_file(self):
        self.p.write("mem", "content")
        mem_id = self.p.db_rows()[0]["id"]
        self.p.run("get", mem_id)
        md = next(self.p.mem_dir().glob("*.md"))
        fm, _ = MOD.parse_frontmatter(md.read_text())
        self.assertEqual(fm["access_count"], 1)

    def test_prefix_abbreviation(self):
        self.p.write("mem", "body text")
        mem_id = self.p.db_rows()[0]["id"]
        r = self.p.run("get", mem_id[:3])
        self.assertIn("body text", r.stdout)

    def test_missing_id_exits_1(self):
        r = self.p.run("get", "ffffff")
        self.assertEqual(r.returncode, 1)
        self.assertIn("not found", r.stderr)


class TestSearch(unittest.TestCase):
    def setUp(self):
        self.p = Project()

    def tearDown(self):
        self.p.cleanup()

    def test_finds_by_trigger(self):
        self.p.write("auth-mem", "some content", triggers="auth,session")
        self.p.write("other-mem", "other content", triggers="db,cache")
        r = self.p.run("search", "auth")
        self.assertIn("auth-mem", r.stdout)
        self.assertNotIn("other-mem", r.stdout)

    def test_finds_by_body(self):
        self.p.write("mem-a", "contains the keyword elephant")
        self.p.write("mem-b", "nothing special here")
        r = self.p.run("search", "elephant")
        self.assertIn("mem-a", r.stdout)
        self.assertNotIn("mem-b", r.stdout)

    def test_no_results_message(self):
        self.p.write("mem", "content")
        r = self.p.run("search", "zzznomatch")
        self.assertIn("No memories found", r.stdout)
        self.assertEqual(r.returncode, 0)

    def test_shows_tier_and_triggers(self):
        self.p.write("mem", "content", tier="index_only", triggers="foo,bar")
        r = self.p.run("search", "foo")
        self.assertIn("index_only", r.stdout)
        self.assertIn("foo", r.stdout)

    def test_trigger_match_scores_higher_than_body(self):
        # Both match the query but one only by body, other by trigger
        self.p.write("trigger-match", "unrelated body", triggers="keyword")
        self.p.write("body-match", "keyword in body", triggers="unrelated")
        r = self.p.run("search", "keyword")
        lines = r.stdout.strip().split("\n")
        names = [l for l in lines if "trigger-match" in l or "body-match" in l]
        self.assertTrue(len(names) == 2)
        # trigger-match should appear first (higher score)
        self.assertLess(
            next(i for i, l in enumerate(names) if "trigger-match" in l),
            next(i for i, l in enumerate(names) if "body-match" in l),
        )


class TestForget(unittest.TestCase):
    def setUp(self):
        self.p = Project()

    def tearDown(self):
        self.p.cleanup()

    def test_removes_db_row(self):
        self.p.write("to-forget", "content")
        mem_id = self.p.db_rows()[0]["id"]
        r = self.p.run("forget", mem_id)
        self.assertEqual(r.returncode, 0)
        self.assertEqual(len(self.p.db_rows()), 0)

    def test_removes_file(self):
        self.p.write("to-forget", "content")
        mem_id = self.p.db_rows()[0]["id"]
        self.p.run("forget", mem_id)
        self.assertEqual(list(self.p.mem_dir().glob("*.md")), [])

    def test_output_confirms_name(self):
        self.p.write("named-mem", "content")
        mem_id = self.p.db_rows()[0]["id"]
        r = self.p.run("forget", mem_id)
        self.assertIn("named-mem", r.stdout)

    def test_missing_id_exits_1(self):
        r = self.p.run("forget", "ffffff")
        self.assertEqual(r.returncode, 1)

    def test_other_memories_unaffected(self):
        self.p.write("keep", "keep this")
        self.p.write("delete-me", "bye")
        delete_id = next(r["id"] for r in self.p.db_rows() if r["name"] == "delete-me")
        self.p.run("forget", delete_id)
        remaining = self.p.db_rows()
        self.assertEqual(len(remaining), 1)
        self.assertEqual(remaining[0]["name"], "keep")


class TestTier(unittest.TestCase):
    def setUp(self):
        self.p = Project()

    def tearDown(self):
        self.p.cleanup()

    def test_changes_tier_in_db(self):
        self.p.write("mem", "content", tier="on_search")
        mem_id = self.p.db_rows()[0]["id"]
        self.p.run("tier", mem_id, "always")
        self.assertEqual(self.p.db_rows()[0]["tier"], "always")

    def test_changes_tier_in_file(self):
        self.p.write("mem", "content", tier="on_search")
        mem_id = self.p.db_rows()[0]["id"]
        self.p.run("tier", mem_id, "index_only")
        md = next(self.p.mem_dir().glob("*.md"))
        fm, _ = MOD.parse_frontmatter(md.read_text())
        self.assertEqual(fm["tier"], "index_only")

    def test_does_not_modify_body(self):
        self.p.write("mem", "original body", tier="on_search")
        mem_id = self.p.db_rows()[0]["id"]
        self.p.run("tier", mem_id, "always")
        md = next(self.p.mem_dir().glob("*.md"))
        _, body = MOD.parse_frontmatter(md.read_text())
        self.assertEqual(body, "original body")

    def test_missing_id_exits_1(self):
        r = self.p.run("tier", "ffffff", "always")
        self.assertEqual(r.returncode, 1)


class TestGc(unittest.TestCase):
    def setUp(self):
        self.p = Project(extra_config={"gc_max_age_days": 90, "gc_min_accesses": 3})

    def tearDown(self):
        self.p.cleanup()

    def test_dry_run_shows_candidates_without_deleting(self):
        self.p.write_backdated("never-accessed", age_days=10, access_count=0)
        r = self.p.run("gc", "--dry-run")
        self.assertEqual(r.returncode, 0)
        self.assertIn("never-accessed", r.stdout)
        self.assertEqual(len(self.p.db_rows()), 1)

    def test_gc_deletes_never_accessed_old_memory(self):
        self.p.write_backdated("stale-mem", age_days=10, access_count=0)
        r = self.p.run("gc")
        self.assertEqual(r.returncode, 0)
        self.assertEqual(len(self.p.db_rows()), 0)

    def test_gc_deletes_file_for_removed_memory(self):
        self.p.write_backdated("stale-mem", age_days=10, access_count=0)
        self.p.run("gc")
        self.assertEqual(list(self.p.mem_dir().glob("*.md")), [])

    def test_gc_deletes_old_rarely_used(self):
        self.p.write_backdated("barely-used", age_days=100, access_count=1)
        self.p.run("gc")
        self.assertEqual(len(self.p.db_rows()), 0)

    def test_gc_keeps_frequently_used(self):
        self.p.write_backdated("active", age_days=100, access_count=10)
        self.p.run("gc")
        self.assertEqual(len(self.p.db_rows()), 1)

    def test_gc_keeps_fresh_never_accessed(self):
        # Never accessed but only 3 days old — under the 7-day threshold
        self.p.write_backdated("fresh", age_days=3, access_count=0)
        self.p.run("gc")
        self.assertEqual(len(self.p.db_rows()), 1)

    def test_always_shows_stats(self):
        self.p.write("mem", "content", tier="always")
        r = self.p.run("gc", "--dry-run")
        self.assertIn("STATS:", r.stdout)
        self.assertIn("always:", r.stdout)
        self.assertIn("index_only:", r.stdout)
        self.assertIn("on_search:", r.stdout)


class TestList(unittest.TestCase):
    def setUp(self):
        self.p = Project()

    def tearDown(self):
        self.p.cleanup()

    def test_empty_shows_no_memories(self):
        r = self.p.run("list")
        self.assertIn("No memories", r.stdout)

    def test_shows_all_memories(self):
        self.p.write("alpha", "c1", tier="always")
        self.p.write("beta", "c2", tier="index_only")
        r = self.p.run("list")
        self.assertIn("alpha", r.stdout)
        self.assertIn("beta", r.stdout)

    def test_shows_tier_column(self):
        self.p.write("mem", "content", tier="always")
        r = self.p.run("list")
        self.assertIn("always", r.stdout)

    def test_shows_header(self):
        self.p.write("mem", "content")
        r = self.p.run("list")
        self.assertIn("ID", r.stdout)
        self.assertIn("TIER", r.stdout)
        self.assertIn("NAME", r.stdout)


class TestSessionInit(unittest.TestCase):
    def setUp(self):
        self.p = Project()

    def tearDown(self):
        self.p.cleanup()

    def test_always_tier_shows_body(self):
        self.p.write("always-mem", "the important content", tier="always")
        r = self.p.run("session-init")
        self.assertIn("=== ALWAYS MEMORIES ===", r.stdout)
        self.assertIn("the important content", r.stdout)

    def test_index_only_shows_name_and_triggers_not_body(self):
        self.p.write("idx-mem", "hidden body", tier="index_only", triggers="foo,bar")
        r = self.p.run("session-init")
        self.assertIn("=== AVAILABLE MEMORIES (index_only) ===", r.stdout)
        self.assertIn("idx-mem", r.stdout)
        self.assertIn("foo", r.stdout)
        self.assertNotIn("hidden body", r.stdout)

    def test_on_search_not_shown(self):
        self.p.write("hidden-mem", "secret body", tier="on_search")
        r = self.p.run("session-init")
        self.assertNotIn("hidden-mem", r.stdout)
        self.assertNotIn("secret body", r.stdout)

    def test_empty_produces_no_output(self):
        r = self.p.run("session-init")
        self.assertEqual(r.stdout.strip(), "")

    def test_multiple_tiers_shown_in_correct_sections(self):
        self.p.write("a-mem", "always body", tier="always")
        self.p.write("i-mem", "index body", tier="index_only", triggers="t1")
        r = self.p.run("session-init")
        always_pos = r.stdout.find("ALWAYS MEMORIES")
        index_pos = r.stdout.find("AVAILABLE MEMORIES")
        a_body_pos = r.stdout.find("always body")
        i_name_pos = r.stdout.find("i-mem")
        # always section comes before index_only section
        self.assertLess(always_pos, index_pos)
        # always body appears in the always section
        self.assertGreater(a_body_pos, always_pos)
        self.assertLess(a_body_pos, index_pos)
        # index_only name appears in the index section
        self.assertGreater(i_name_pos, index_pos)


class TestRebuildIndex(unittest.TestCase):
    def setUp(self):
        self.p = Project()

    def tearDown(self):
        self.p.cleanup()

    def test_rebuilds_from_files(self):
        self.p.write("mem-a", "content a")
        self.p.write("mem-b", "content b")
        # wipe the DB
        db_path = self.p.mem_dir() / ".index.db"
        conn = sqlite3.connect(db_path)
        conn.execute("DELETE FROM memories")
        conn.commit()
        conn.close()
        r = self.p.run("rebuild-index")
        self.assertEqual(r.returncode, 0)
        self.assertEqual(len(self.p.db_rows()), 2)

    def test_count_in_output(self):
        for i in range(3):
            self.p.write(f"m{i}", "content")
        r = self.p.run("rebuild-index")
        self.assertIn("3 memories", r.stdout)

    def test_corrects_stale_file_path(self):
        self.p.write("mem", "content")
        # corrupt the path in the DB
        db_path = self.p.mem_dir() / ".index.db"
        conn = sqlite3.connect(db_path)
        conn.execute("UPDATE memories SET file_path = '/old/stale/path.md'")
        conn.commit()
        conn.close()
        self.p.run("rebuild-index")
        rows = self.p.db_rows()
        self.assertEqual(len(rows), 1)
        self.assertTrue(Path(rows[0]["file_path"]).exists())

    def test_idempotent(self):
        self.p.write("mem-a", "content a")
        self.p.write("mem-b", "content b")
        self.p.run("rebuild-index")
        self.p.run("rebuild-index")
        self.assertEqual(len(self.p.db_rows()), 2)


class TestIdResolution(unittest.TestCase):
    def setUp(self):
        self.p = Project()

    def tearDown(self):
        self.p.cleanup()

    def test_full_id_works(self):
        self.p.write("mem", "body")
        mem_id = self.p.db_rows()[0]["id"]
        r = self.p.run("get", mem_id)
        self.assertEqual(r.returncode, 0)

    def test_prefix_abbreviation(self):
        self.p.write("mem", "body text")
        mem_id = self.p.db_rows()[0]["id"]
        r = self.p.run("get", mem_id[:4])
        self.assertIn("body text", r.stdout)

    def test_ambiguous_prefix_exits_1(self):
        self.p.write("mem-a", "content a")
        self.p.write("mem-b", "content b")
        rows = self.p.db_rows()
        db_path = self.p.mem_dir() / ".index.db"
        conn = sqlite3.connect(db_path)
        conn.execute("UPDATE memories SET id = 'aaa001' WHERE id = ?", (rows[0]["id"],))
        conn.execute("UPDATE memories SET id = 'aaa002' WHERE id = ?", (rows[1]["id"],))
        conn.commit()
        conn.close()
        r = self.p.run("get", "aaa")
        self.assertEqual(r.returncode, 1)
        self.assertIn("ambiguous", r.stderr)


class TestInit(unittest.TestCase):
    def test_creates_config_and_memories_dir(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            r = subprocess.run(
                [sys.executable, str(SCRIPT), "init"],
                capture_output=True, text=True, cwd=root, input="n\n",
            )
            self.assertEqual(r.returncode, 0)
            self.assertTrue((root / "remember.json").exists())
            self.assertTrue((root / "memories").is_dir())

    def test_config_has_default_keys(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            subprocess.run(
                [sys.executable, str(SCRIPT), "init"],
                capture_output=True, text=True, cwd=root, input="n\n",
            )
            cfg = json.loads((root / "remember.json").read_text())
            for key in ["memories_dir", "gc_max_age_days", "gc_min_accesses",
                        "max_always_count", "max_index_only_count"]:
                self.assertIn(key, cfg)

    def test_already_initialized_prints_message(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            (root / "remember.json").write_text("{}")
            r = subprocess.run(
                [sys.executable, str(SCRIPT), "init"],
                capture_output=True, text=True, cwd=root,
            )
            self.assertIn("Already initialized", r.stdout)

    def test_updates_claude_md_when_confirmed(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            r = subprocess.run(
                [sys.executable, str(SCRIPT), "init"],
                capture_output=True, text=True, cwd=root, input="y\n",
            )
            self.assertTrue((root / "CLAUDE.md").exists())
            content = (root / "CLAUDE.md").read_text()
            self.assertIn("session-init", content)

    def test_skips_claude_md_when_declined(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            subprocess.run(
                [sys.executable, str(SCRIPT), "init"],
                capture_output=True, text=True, cwd=root, input="n\n",
            )
            self.assertFalse((root / "CLAUDE.md").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
