import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from scripts.snapshot import Blocked, capture

ROOT = Path(__file__).resolve().parents[1]


class SnapshotTests(unittest.TestCase):
    def git(self, *args):
        return subprocess.check_output(
            ["git", "-c", "core.autocrlf=false", "-c", "core.hooksPath=NUL",
             "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
             "-c", "commit.gpgsign=false", *args], cwd=self.repo,
            env={k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
        )

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        self.git("init", "-q", "-b", "main")
        self.name = "折 扣.py"
        self.file = self.repo / self.name
        self.file.write_bytes(b"v1\n")
        self.git("add", ".")
        self.git("commit", "-qm", "initial")

    def test_partial_staging_and_utf8_names(self):
        self.file.write_bytes("暂存\n".encode())
        self.git("add", ".")
        self.file.write_bytes("未暂存\n".encode())
        (self.repo / "hidden.txt").write_text("excluded")
        before = self.git("status", "--porcelain", "-z")
        staged = capture(self.repo, "staged")
        self.assertEqual(staged.files, (self.name,))
        self.assertEqual(staged.untracked_count, 1)
        self.assertIn("+暂存\n", staged.diff.decode())
        self.assertNotIn("未暂存", staged.diff.decode())
        self.assertNotIn(b"hidden.txt", staged.diff)
        self.assertEqual(staged.sha256, hashlib.sha256(staged.diff).hexdigest())
        self.assertEqual(staged, capture(self.repo, "staged"))
        working = capture(self.repo, "working")
        self.assertIn("+未暂存\n", working.diff.decode())
        self.assertNotEqual(staged.sha256, working.sha256)
        self.assertEqual(before, self.git("status", "--porcelain", "-z"))

    def test_working_blocks_git_filters_before_reading_changed_file(self):
        marker = self.repo / "filter-ran"
        (self.repo / ".gitattributes").write_bytes(b"*.py filter=demo\n")
        self.file.write_bytes(b"changed\n")
        for kind in ("clean", "process"):
            key = "filter.demo." + kind
            self.git("config", key, "echo ran >filter-ran && cat")
            with self.assertRaises(Blocked):
                capture(self.repo, "working")
            self.assertFalse(marker.exists())
            self.git("config", "--unset", key)
        self.assertFalse(capture(self.repo, "staged").diff)
        self.assertFalse(marker.exists())

    def test_clean_preview_does_not_print_untracked_names(self):
        (self.repo / "private.txt").write_text("hidden")
        out = subprocess.check_output([sys.executable, "-I", "-X", "utf8",
                                       str(ROOT / "scripts/snapshot.py"), "--repo", str(self.repo)])
        summary = json.loads(out)
        self.assertEqual(summary["bytes"], 0)
        self.assertEqual(summary["untracked_count"], 1)
        self.assertNotIn(b"private.txt", out)

    def test_branch_uses_merge_base_and_excludes_dirty_changes(self):
        initial = self.git("rev-parse", "HEAD").decode().strip()
        self.git("switch", "-qc", "feature")
        self.file.write_bytes(b"committed\n")
        self.git("commit", "-qam", "feature")
        self.git("switch", "-q", "main")
        (self.repo / "base.txt").write_text("base")
        self.git("add", ".")
        self.git("commit", "-qm", "other side")
        self.git("switch", "-q", "feature")
        self.file.write_bytes(b"unsaved\n")
        data = capture(self.repo, "branch", "main")
        self.assertEqual(data.baseline, initial)
        self.assertEqual(data.files, (self.name,))
        self.assertIn(b"+committed", data.diff)
        self.assertNotIn(b"unsaved", data.diff)

    def test_invalid_scopes_and_bases_fail_closed(self):
        for scope, base in [("branch", None), ("branch", "missing"), ("branch", "--help"),
                            ("staged", "HEAD"), ("bad", None)]:
            with self.subTest(scope=scope, base=base), self.assertRaises(Blocked):
                capture(self.repo, scope, base)

    def test_unsafe_content_blocks_the_whole_snapshot(self):
        for data, reason in [(b"abc\0def", "binary"), (b"\xff", "UTF-8"),
                             (b"x" * 131072, "128 KiB"), (b"sk-" + b"q" * 25, "secret"),
                             (b'{"password": "' + b"fake-value" + b'"}', "secret")]:
            with self.subTest(reason=reason):
                self.file.write_bytes(data)
                self.git("add", ".")
                with self.assertRaisesRegex(Blocked, reason) as exc:
                    capture(self.repo, "staged")
                self.assertNotIn("fake-value", str(exc.exception))

    def test_sensitive_deletion_or_rename_is_not_hidden(self):
        path = self.repo / ".env.local"
        path.write_bytes(b"example")
        self.git("add", ".")
        self.git("commit", "-qm", "env")
        self.git("mv", ".env.local", "ordinary.txt")
        with self.assertRaisesRegex(Blocked, "sensitive"):
            capture(self.repo, "staged")

    def test_gitlink_is_blocked(self):
        head = self.git("rev-parse", "HEAD").decode().strip()
        self.git("update-index", "--add", "--cacheinfo", "160000," + head + ",lib")
        with self.assertRaisesRegex(Blocked, "submodule"):
            capture(self.repo, "staged")

    def test_working_blocks_gitlinks_before_inspecting_nested_repository(self):
        from unittest.mock import patch
        from scripts import snapshot
        head = self.git("rev-parse", "HEAD").decode().strip()
        self.git("update-index", "--add", "--cacheinfo", "160000," + head + ",lib")
        with patch.object(snapshot, "_git", wraps=snapshot._git) as git:
            with self.assertRaisesRegex(Blocked, "submodule"):
                capture(self.repo, "working")
            self.assertNotIn("diff", [call.args[1] for call in git.call_args_list])

    def test_unused_plus_filter_does_not_block_ordinary_files(self):
        self.git("config", "filter.foo+bar.clean", "cat")
        self.file.write_bytes(b"new\n")
        self.assertIn(b"+new", capture(self.repo, "working").diff)

    def test_ignores_inherited_repository_and_external_diff(self):
        from unittest.mock import patch
        self.file.write_bytes(b"new\n")
        self.git("add", ".")
        with patch.dict(os.environ, GIT_DIR=str(ROOT / ".git"), GIT_EXTERNAL_DIFF="missing-command"):
            self.assertIn(b"+new", capture(self.repo, "staged").diff)

    def test_self_review_empty_and_wrong_hash_stop_before_jury(self):
        folder = self.repo / "scripts"
        folder.mkdir()
        for name in ("probe.py", "snapshot.py", "path_policy.py"):
            shutil.copy(ROOT / "scripts" / name, folder)
        cmd = [sys.executable, "-I", "-X", "utf8", str(folder / "probe.py"),
               "--self", "--live", "--sha256", "0" * 64]
        # No usable CLI or config here, so entering the runner is a test failure.
        empty = subprocess.run(cmd, capture_output=True, env={"SystemRoot": os.environ.get("SystemRoot", ""),
                                "PATH": os.environ["PATH"]})
        self.assertEqual(empty.returncode, 0, empty.stderr)
        self.assertEqual(json.loads(empty.stdout)["bytes"], 0)
        self.file.write_bytes(b"changed\n")
        self.git("add", self.name)
        mismatch = subprocess.run(cmd, capture_output=True, env={"SystemRoot": os.environ.get("SystemRoot", ""),
                                   "PATH": os.environ["PATH"]})
        self.assertNotEqual(mismatch.returncode, 0)
        self.assertIn(b"SHA-256", mismatch.stderr)

    def test_removed_secret_is_checked(self):
        self.file.write_bytes(b"ghp_" + b"f" * 36)
        self.git("commit", "-qam", "old data")
        self.file.write_bytes(b"clean")
        self.git("add", ".")
        with self.assertRaisesRegex(Blocked, "secret"):
            capture(self.repo, "staged")

    def test_secret_directories_and_short_assignments(self):
        for key, value in [(b"password", b": hunter2"), (b"DB_PASSWORD", b': "fixture-demo"'),
                           (b"API_KEY", b"=abc1234")]:
            self.file.write_bytes(key + value)
            self.git("add", ".")
            with self.subTest(key=key), self.assertRaisesRegex(Blocked, "secret"):
                capture(self.repo, "staged")
        self.file.write_bytes(b"safe")
        folder = self.repo / "secrets"
        folder.mkdir()
        (folder / "prod.json").write_text("{}")
        self.git("add", ".")
        with self.assertRaisesRegex(Blocked, "sensitive"):
            capture(self.repo, "staged")

    def test_ambiguous_short_ref_rejected_but_full_ref_works(self):
        self.git("tag", "main")
        self.file.write_bytes(b"different")
        self.git("commit", "-qam", "moved")
        with self.assertRaises(Blocked):
            capture(self.repo, "branch", "main")
        self.assertFalse(capture(self.repo, "branch", "refs/heads/main").diff)
        self.assertTrue(capture(self.repo, "branch", "refs/tags/main").diff)

    def test_jury_keeps_lockfile_bytes(self):
        import tomllib
        from ai_jury.largediff import plan_diff
        (self.repo / "poetry.lock").write_text("version = 1")
        self.file.write_bytes(b"edit")
        self.git("add", ".")
        snapshot = capture(self.repo, "staged")
        cfg = tomllib.loads((ROOT / "config/dual.toml").read_text("utf8"))
        plan = plan_diff(snapshot.diff.decode(), max_bytes=131072, chunk=False,
                         **cfg["jury"].get("diff", {}))
        self.assertEqual(plan.excluded, [])
        self.assertEqual(plan.kept_bytes, len(snapshot.diff))
