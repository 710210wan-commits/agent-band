import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class ProbeTests(unittest.TestCase):
    def test_mock_has_two_distinct_reviewers_not_counting_chair(self):
        self.assertTrue((ROOT / "config/dual.toml").exists(), "Missing dual.toml")
        run = subprocess.run(
            [sys.executable, "-I", "-X", "utf8", "scripts/probe.py", "--mock"], cwd=ROOT,
            capture_output=True, encoding="utf-8", timeout=40,
        )
        self.assertEqual(run.returncode, 0, run.stderr[-1000:])
        report = json.loads(run.stdout)
        seats = [s for s in report["reviewers"] if s["role"] == "panelist"]
        self.assertCountEqual([s["name"] for s in seats], ["kimi", "codex"])
        self.assertTrue(all(s["round1_ok"] for s in seats))
        self.assertTrue(all(s["counts_as_review"] for s in seats))
        self.assertEqual({s["vendor"] for s in seats}, {"kimi", "openai"})

    def test_explicit_utf8_required_before_any_model_access(self):
        run = subprocess.run(
            [sys.executable, "-I", "-X", "utf8=0", "scripts/probe.py", "--validate"],
            cwd=ROOT, capture_output=True, timeout=20,
        )
        self.assertNotEqual(run.returncode, 0)
        self.assertIn(b"-X utf8", run.stderr)

    def test_untrusted_desktop_path_rejected(self):
        import os
        import runpy
        from unittest.mock import patch

        probe = runpy.run_path(str(ROOT / "scripts/probe.py"))
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            fake = Path(folder) / "OpenAI.Codex_fake__2p2nqsd0c76g0/app/resources/codex.exe"
            fake.parent.mkdir(parents=True)
            fake.touch()
            with patch.dict(os.environ, CODEX_APP_RUNTIME_CLI_PATH=str(fake)):
                with self.assertRaises(RuntimeError):
                    probe["desktop_cli"]()

    def test_kimi_credential_not_in_codex_environment(self):
        import os
        import runpy
        from unittest.mock import patch

        probe = runpy.run_path(str(ROOT / "scripts/probe.py"))
        with patch.dict(os.environ, MOONSHOT_API_KEY="dummy", ANTHROPIC_AUTH_TOKEN="dummy"):
            probe["clean_environment"]()
            self.assertNotIn("MOONSHOT_API_KEY", os.environ)
            self.assertNotIn("ANTHROPIC_AUTH_TOKEN", os.environ)

    def test_missing_desktop_runtime_is_unavailable_without_raising(self):
        import os
        import runpy
        from types import SimpleNamespace
        from unittest.mock import patch

        probe = runpy.run_path(str(ROOT / "scripts/probe.py"))
        with patch.dict(os.environ, CODEX_APP_RUNTIME_CLI_PATH=""):
            seat = probe["DesktopCodex"](SimpleNamespace(command="codex"))
            self.assertFalse(seat.available())
            with self.assertRaises(RuntimeError):
                probe["desktop_cli"]()

    def test_availability_uses_the_executed_files_even_without_path(self):
        import os
        import runpy
        import tempfile
        from types import SimpleNamespace
        from unittest.mock import patch

        probe = runpy.run_path(str(ROOT / "scripts/probe.py"))
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, PATH=""):
            home = Path(folder)
            claude = home / ".local/bin/claude.exe"
            claude.parent.mkdir(parents=True)
            claude.touch()
            desktop = home / "codex.exe"
            desktop.touch()
            with patch("scripts.clients.publisher", return_value="Anthropic, PBC"), \
                    patch.object(Path, "home", return_value=home), patch.dict(
                probe["DesktopCodex"].build_argv.__globals__, desktop_cli=lambda: str(desktop)
            ):
                for cls, command in (("DesktopCodex", "codex"), ("Kimi", "claude")):
                    with self.subTest(cls=cls):
                        seat = probe[cls](SimpleNamespace(command=command))
                        self.assertTrue(seat.available())
