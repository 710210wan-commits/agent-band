import json
import os
from pathlib import Path
import subprocess
import tempfile
from unittest import TestCase
from unittest.mock import patch

from scripts import install_skills as skills, runtime_manifest as runtime

ROOT = skills.ROOT
SCRIPT = ROOT / "skills/agent-band/scripts/prepare.ps1"


class DistributionTests(TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="band 新用户 ")
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)

    def test_marketplace_and_plugin_resolve_three_skills(self):
        def read(name):
            return json.loads((ROOT / ".claude-plugin" / name).read_bytes())
        plugin = read("plugin.json")
        market = read("marketplace.json")
        entry, = market["plugins"]
        self.assertEqual((entry["name"], entry["source"]), (plugin["name"], "./"))
        self.assertEqual(set(plugin["skills"]), {"./skills/" + k for k in skills.NAMES})
        for name in plugin["skills"]:
            guide = (ROOT / name / "SKILL.md").read_text("utf8")
            self.assertIn("$env:LOCALAPPDATA", guide)
            self.assertNotIn("<AGENT_BAND_HOME>", guide)

    def test_runtime_matches_manifest_and_excludes_private_paths(self):
        self.assertEqual(runtime.LOCK.read_text("ascii"), runtime.manifest())
        names = {line[66:] for line in runtime.manifest().splitlines()}
        self.assertTrue({"scripts/trial.py", "Install-Agent-Band.cmd", "tests/fixtures/discount.diff"} <= names)
        self.assertFalse(any(n.startswith((".local/", ".venv/", ".git/")) for n in names))

    def test_native_render_quotes_paths_and_excludes_bootstrap(self):
        for name in skills.NAMES:
            source = (ROOT / "skills" / name / "SKILL.md").read_text("utf8")
            script = skills.render(source, Path("Sam's workspace"))
            self.assertIn("'Sam''s workspace", script)
            for portable in ("$env:LOCALAPPDATA", "%LOCALAPPDATA%", "prepare.ps1", "<AGENT_BAND_HOME>"):
                self.assertNotIn(portable, script)

    def test_strict_install_reports_conflicting_companion(self):
        with patch.object(Path, "home", return_value=self.home), patch("builtins.print"):
            args = ["--host", "codex", "--strict", "--update"]
            self.assertEqual(skills.main(args), 0)
            self.assertEqual(skills.main(args), 0)
            custom = self.home / ".codex/skills/team-quota/SKILL.md"
            custom.write_text("personal")
            self.assertEqual(skills.main(args), 1)
            self.assertEqual(custom.read_text(), "personal")

    def run_setup(self, *args):
        return subprocess.run([str(Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"),
                               "-NoProfile", "-NonInteractive", "-File", str(SCRIPT), *args],
                              cwd=self.home, env=dict(os.environ, LOCALAPPDATA=str(self.home)),
                              capture_output=True, timeout=30)

    def test_portable_probe_is_read_only_and_preserves_existing_install(self):
        self.assertEqual(self.run_setup("-Check").returncode, 2)
        target = self.home / "AgentBand/engine"
        self.assertFalse(target.exists())
        target.mkdir(parents=True)
        existing = target / "Install-Agent-Band.cmd"
        existing.write_text("custom")
        self.assertNotEqual(self.run_setup("-Install", "-Source", str(ROOT)).returncode, 0)
        self.assertEqual(existing.read_text(), "custom")
        self.assertFalse((target / ".venv").exists())

    def test_tampered_install_script_never_runs(self):
        source = self.home / "altered"
        for row in runtime.LOCK.read_text("ascii").splitlines():
            name = row[66:]
            path = source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes((ROOT / name).read_bytes())
        (source / "Install-Agent-Band.cmd").write_text("@echo wrong>ran.txt")
        result = self.run_setup("-Install", "-Source", str(source))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"Version mismatch", result.stderr)
        self.assertFalse((self.home / "AgentBand/engine").exists())
        self.assertFalse(list(self.home.rglob("ran.txt")))
