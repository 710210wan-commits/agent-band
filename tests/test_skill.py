import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills/team-review"


class SkillTests(unittest.TestCase):
    def test_only_explicit_invocation_and_trusted_programs(self):
        policy = (SKILL / "agents/openai.yaml").read_text("utf8")
        self.assertIn("allow_implicit_invocation: false", policy)
        guide = (SKILL / "SKILL.md").read_text("utf8")
        for term in ("$team-review working", "$team-review branch main deep", "--sha256",
                     "--report", "--repo", "--live", "未完成", "待核实", "--trio", "宿主机",
                     "gemini-4-neon-high", "默认双审不调用 Google", "无系统级只读隔离",
                     r"S:\Projects\team-review", "snapshot.py", "review.py"):
            self.assertIn(term, guide)

    def exercise(self, live=False, trio=False, mode="normal"):
        with tempfile.TemporaryDirectory(prefix="审查 样例 ") as tmp:
            repo = Path(tmp)
            def git(*args):
                return subprocess.check_output(
                    ["git", "-c", "core.autocrlf=false", "-c", "core.hooksPath=NUL",
                     "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                     "-c", "commit.gpgsign=false", *args], cwd=repo,
                    env={k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")})

            def call(script, *args):
                return subprocess.run([sys.executable, "-I", "-X", "utf8", str(ROOT / "scripts" / script),
                                       "--repo", str(repo), "--scope", "staged", *args], cwd=repo,
                                      stdout=subprocess.PIPE, encoding="utf8")

            def snapshot_state():
                return [hashlib.sha256(data).hexdigest() for data in (
                    git("rev-parse", "HEAD"), git("status", "--porcelain", "-z"),
                    git("diff", "--cached"), git("diff"), sentinel.read_bytes(), source.read_bytes())]

            git("init", "-q", "-b", "main")
            source = repo / "pricing.py"
            sentinel = repo / "sentinel"
            base = b'def discounted_price(amount):\n    """Return the amount after a 10% discount."""\n    return amount * 0.9\n'
            source.write_bytes(base)
            git("add", "pricing.py")
            git("commit", "-qm", "baseline")
            source.write_bytes(base.replace(b"0.9", b"9"))
            git("add", "pricing.py")
            source.write_bytes(base + b"# unstaged work\n")
            sentinel.write_bytes(b"keep this unchanged")
            before = snapshot_state()
            if live:
                self.assertEqual(before[2], "9cf74a8a338f505805207456d42cc01a9c65f1835579f6d746e6414a8777cb96")
            preview = call("snapshot.py")
            self.assertEqual(preview.returncode, 0)
            snap = json.loads(preview.stdout)
            self.assertEqual(snap["files"], ["pricing.py"])
            self.assertEqual(snap["untracked_count"], 1)
            self.assertEqual(snap["sha256"], before[2])
            result = call("review.py", "--report", "--live" if live else "--mock",
                          "--mode", mode, *(["--trio"] if trio else []),
                          "--sha256", snap["sha256"])
            self.assertEqual(snapshot_state(), before)
            if live:
                print(result.stdout)
                print("Unchanged HEAD, status, index patch, working patch, sentinel and source")
            self.assertEqual(result.returncode, 0, result.stdout)
            self.assertIn("审查完成" if live else "模拟", result.stdout)
            self.assertNotIn("unstaged work", result.stdout)
            if trio:
                self.assertIn("3/3" if live else "模拟 3 席", result.stdout)
                if live:
                    self.assertIn("Antigravity (gemini-4-neon-high) 有效票", result.stdout)
                    self.assertIn("宿主机三审", result.stdout)
                    self.assertIn("第 3 行", result.stdout)
            else:
                self.assertNotIn("宿主机三审", result.stdout)

    def test_report_round_trip_without_mutating_git(self):
        self.exercise()

    def test_deep_trio_round_trip_without_mutating_git(self):
        self.exercise(trio=True, mode="deep")
