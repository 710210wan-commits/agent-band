import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class OfflineTests(unittest.TestCase):
    def test_new_commit_during_serial_run_discards_results_before_parallel(self):
        from unittest.mock import patch
        from scripts.orchestrator import Blocked, execute, simulate

        def move_head(*args, **kwargs):
            result = simulate(*args, **kwargs)
            self.git("commit", "--allow-empty", "-qm", "baseline changed")
            return result

        with patch("scripts.orchestrator.simulate", side_effect=move_head) as calls:
            with self.assertRaisesRegex(Blocked, "stale baseline"):
                execute(self.repo, "config/d1.json", {"kimi", "gemini"}, benchmark=True)
            self.assertEqual(calls.call_count, 1)

    def test_offline_no_sockets_or_provider_processes(self):
        guard = """
import os, runpy, shutil, subprocess, sys
git = shutil.which("git.exe" if os.name == "nt" else "git")
def audit(event, args):
    if event.startswith('socket.') or event == 'os.system':
        raise AssertionError(event)
    if event == 'subprocess.Popen':
        cmd = args[1]
        if not (cmd[0] == git if isinstance(cmd, list)
                else cmd.startswith(subprocess.list2cmdline([git]) + ' ')):
            raise AssertionError('unexpected process')
sys.addaudithook(audit)
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name='__main__')
"""
        p = subprocess.run([sys.executable, "-I", "-X", "utf8", "-c", guard,
                            str(ROOT / "scripts/orchestrator.py"), "--allow", "gemini", "kimi"],
                           cwd=self.repo, capture_output=True, encoding="utf8")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout)["parallel"]["peak"], 2)

    def test_packet_checks_and_dirty_tree_fail_closed(self):
        packet = self.repo / self.plan["jobs"][0]["packet"]
        good = packet.read_bytes()
        packet.write_bytes(b"invalid")
        self.run_cli("--preview", code=2)
        self.save()
        self.run_cli("--preview", code=2)
        packet.write_bytes(good + b"\nAPI_" + b"KEY=examplevalue\n")
        self.save()
        r = self.run_cli("--preview", code=2)
        self.assertNotIn("examplevalue", str(r))
        packet.write_bytes(good.replace(b"# Validation", b"# ignored"))
        self.save()
        self.run_cli("--preview", code=2)

    def test_directory_and_symlink_entries_not_allowed(self):
        j = self.plan["jobs"][0]
        j["writes"] = ["config"]
        self.save()
        self.run_cli("--preview", code=2)
        j["writes"] = ["alias"]
        self.save()
        blob = self.git("rev-parse", "HEAD:" + j["packet"]).decode().strip()
        self.git("config", "core.symlinks", "false")
        self.git("update-index", "--add", "--cacheinfo", "120000," + blob + ",alias")
        self.git("commit", "-qm", "link")
        (self.repo / "alias").write_bytes(self.git("cat-file", "blob", blob))
        self.assertEqual(self.git("status", "--porcelain"), b"")
        self.run_cli("--preview", code=2)

    def test_duplicate_json_key_is_ambiguous(self):
        self.config.write_text('{"jobs":[],' + json.dumps(self.plan)[1:], "utf8")
        self.git("add", ".")
        self.git("commit", "-qm", "ambiguous")
        self.run_cli("--preview", code=2)

    def git(self, *args):
        return subprocess.check_output(
            ["git", "-c", "core.autocrlf=false", "-c", "core.hooksPath=NUL",
             "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
             "-c", "commit.gpgsign=false", *args], cwd=self.repo,
            env={k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")})

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="离线 计划 ")
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        self.git("init", "-q", "-b", "main")
        self.config = self.repo / "config/d1.json"
        self.config.parent.mkdir()
        self.plan = json.loads((ROOT / "config/d1.json").read_text("utf8"))
        for j in self.plan["jobs"]:
            j["delay_ms"] = 15
            packet = self.repo / j["packet"]
            packet.parent.mkdir(parents=True, exist_ok=True)
            packet.write_bytes((ROOT / j["packet"]).read_bytes())
        self.save()

    def save(self):
        self.config.write_text(json.dumps(self.plan), "utf8")
        self.git("add", ".")
        self.git("commit", "-qm", "plan")

    def run_cli(self, *opts, code=0):
        p = subprocess.run([sys.executable, "-I", "-X", "utf8", str(ROOT / "scripts/orchestrator.py"),
                            *opts], cwd=self.repo, capture_output=True, encoding="utf8")
        self.assertEqual(p.returncode, code, p.stdout + p.stderr)
        self.assertNotIn("Implementation guidance", p.stdout + p.stderr)
        return json.loads(p.stdout)

    def test_cli_pins_scope_and_preserves_repository(self):
        args = ("--allow", "kimi", "gemini")
        head = self.git("rev-parse", "HEAD").decode().strip()
        preview = self.run_cli("--preview", *args)
        self.assertEqual(preview["head"], head)
        self.assertEqual(preview["mode"], "offline")
        self.assertEqual(len(preview["sha256"]), 64)
        self.assertNotIn("parallel", preview)
        report = self.run_cli(*args, "--benchmark", "--sha256", preview["sha256"])
        self.assertEqual(report["status"], "complete")
        self.assertEqual([report[k]["peak"] for k in ("serial", "parallel")], [1, 2])
        self.assertGreater(report["speedup"], 0)
        self.assertEqual(self.git("status", "--porcelain"), b"")
        self.assertEqual(self.git("rev-parse", "HEAD").decode().strip(), head)
        self.assertEqual(self.run_cli(code=3)["parallel"]["peak"], 0)
        self.run_cli("--allow", "kimi", "--sha256", preview["sha256"], code=2)
        self.git("commit", "--allow-empty", "-qm", "new baseline")
        self.run_cli(*args, "--sha256", preview["sha256"], code=2)
