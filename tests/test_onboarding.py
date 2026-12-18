import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
from unittest import TestCase
from unittest.mock import Mock, patch

from scripts import agy, clients, discovery, install_agy, install_skills, onboarding
from scripts import model_choices as mc, develop


class OnboardingTests(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.root = Path(tmp.name)
        self.addCleanup(tmp.cleanup)

    def test_proxy_port_is_loopback_only_and_used_in_route(self):
        for value in ("127.0.0.1:18080", "http://127.0.0.1:18080"):
            self.assertEqual(agy.proxy_port(1, value), 18080)
        for bad in ("127.0.0.1:65536", "https://127.0.0.1:90", "10.0.0.2:80", "127.0.0.1:90/"):
            with self.assertRaises(agy.Blocked):
                agy.proxy_port(1, bad)
        with patch.object(onboarding, "read", return_value={"port": 3128}), \
                patch.object(agy.socket, "create_connection") as connect:
            self.assertEqual(agy.route(), "agy-host-3128")
            self.assertEqual(agy.endpoint(), 3128)
            connect.assert_called_once_with(("127.0.0.1", 3128), timeout=3)
        with patch.object(onboarding, "read", side_effect=ValueError):
            with self.assertRaises(agy.Blocked):
                agy.endpoint()

    def test_setup_first_run_update_and_return_to_auto(self):
        path = self.root / ".local/onboarding.json"
        state = onboarding.read(path)
        self.assertFalse(path.exists())
        for key, value in (("port", 10080), ("complete", True), ("port", None)):
            state = onboarding.change({key: value, "revision": mc.revision(state)}, path)
            self.assertEqual(onboarding.read(path), state)
        self.assertEqual(state, dict(port=None, complete=True))
        path.with_suffix(".other").hardlink_to(path)
        with self.assertRaises(ValueError):
            onboarding.read(path)

    def test_discover_without_executing_path_shims_or_unsigned_programs(self):
        (self.root / "claude.exe").touch()
        (self.root / "kimi.cmd").touch()
        with patch.object(Path, "home", return_value=self.root), patch.dict(os.environ, PATH=str(self.root)), \
                patch.object(clients, "publisher", return_value="Wrong publisher"), \
                patch.object(subprocess, "run", side_effect=AssertionError):
            self.assertEqual(clients.find("kimi"), self.root / "kimi.cmd")
            self.assertIsNone(clients.claude())
            self.assertEqual(discovery.status(None, []), "missing")

    def test_codex_prefers_desktop_and_refuses_invalid_user_override(self):
        with patch.dict(os.environ):
            os.environ.pop("CODEX_APP_RUNTIME_CLI_PATH", None)
            with patch.object(clients, "desktop", return_value=Path("desktop")), \
                    patch.object(clients, "signed", side_effect=AssertionError):
                self.assertEqual(clients.codex(), "desktop")
            with patch.object(clients, "desktop", return_value=None), \
                    patch.object(clients, "signed", return_value=Path("cli")):
                self.assertEqual(clients.codex(), "cli")
                os.environ["CODEX_APP_RUNTIME_CLI_PATH"] = "untrusted"
                with self.assertRaises(RuntimeError):
                    clients.codex()

    def test_kimi_never_takes_an_unrelated_anthropic_token(self):
        config = dict(ANTHROPIC_AUTH_TOKEN="sk-kimi-demo", ANTHROPIC_BASE_URL="https://wrong.example")
        def read(_, name):
            return config.get(name, ""), 1
        with patch.object(clients.winreg, "OpenKey"), patch.object(clients.winreg, "QueryValueEx", side_effect=read):
            with self.assertRaises(ValueError):
                clients.kimi_token()
            config["ANTHROPIC_BASE_URL"] = "https://api.kimi.com/coding/"
            self.assertEqual(clients.kimi_token(), "sk-kimi-demo")

    def test_native_status_redaction_and_failure_isolation(self):
        proc = Mock(returncode=0, stdout=b'{"loggedIn":true,"apiProvider":"firstParty","secret":"private"}')
        with patch.object(subprocess, "run", return_value=proc) as run:
            self.assertEqual(discovery.status("claude.exe", ["auth", "status"], native=True), "signed_in")
            self.assertNotIn("MOONSHOT_API_KEY", run.call_args.kwargs["env"])
            proc.stdout = b'{"loggedIn":false}'
            self.assertEqual(discovery.status("claude.exe", [], native=True), "login")
        with patch.object(discovery, "claude", side_effect=ValueError("private")), \
                patch.object(discovery, "codex", return_value={"auth": "unknown"}), \
                patch.object(discovery, "antigravity", return_value={}), \
                patch.object(discovery, "ollama", return_value={"online": False}), \
                patch.object(clients, "find", return_value=None), \
                patch.object(install_skills, "skills", return_value={}):
            result = discovery.scan()
            self.assertIsNone(result["claude"])
            self.assertNotIn("private", json.dumps(result))
            self.assertFalse(result["ollama"]["online"])

    def test_skill_install_is_repeatable_and_preserves_existing_files(self):
        home = self.root / "user"
        first = install_skills.skills(True, home=home)
        self.assertEqual(list(first.values()), ["installed"] * 3)
        self.assertEqual(set(install_skills.skills(True, home=home).values()), {"current"})
        skill = home / ".codex/skills/agent-band/SKILL.md"
        self.assertNotIn("<AGENT_BAND_HOME>", skill.read_text("utf8"))
        skill.write_text("custom")
        self.assertEqual(install_skills.skills(True, home=home)["agent-band"], "preserved")
        self.assertEqual(skill.read_text(), "custom")

    def test_host_preview_is_read_only_and_install_is_explicit(self):
        home = self.root / "new user"
        with patch.object(Path, "home", return_value=home), patch("builtins.print") as log:
            args = ["--host", "claude", "--host", "gemini"]
            self.assertEqual(install_skills.main(args + ["--check"]), 0)
            self.assertFalse(home.exists())
            log.assert_any_call("claude", "agent-band", "missing")
            self.assertEqual(install_skills.main(args), 0)
            self.assertEqual(install_skills.main(args + ["--check"]), 0)
            log.assert_any_call("gemini", "agent-band", "current")
            self.assertFalse((home / ".codex").exists())
            custom = home / ".claude/skills/agent-band/SKILL.md"
            custom.write_text("custom")
            self.assertEqual(install_skills.main(args + ["--update"]), 1)
            self.assertEqual(custom.read_text(), "custom")

    def test_approved_download_rejects_redirect_wrong_hash_and_truncation(self):
        with patch.object(install_agy, "SIZE", 3), patch.object(agy, "DIGEST", hashlib.sha512(b"abc").hexdigest()):
            for status, content in ((302, b"abc"), (200, b"x"), (200, b"123"), (200, b"abc")):
                stream = io.BytesIO(content)
                stream.status = status
                stream.getheader = lambda key: "3"
                out = io.BytesIO()
                if status == 200 and content == b"abc":
                    install_agy.receive(stream, out, float("inf"))
                    self.assertEqual(out.getvalue(), b"abc")
                else:
                    with self.assertRaises(ValueError):
                        install_agy.receive(stream, out, float("inf"))

    def test_no_codex_manual_architecture_is_never_dispatched(self):
        roles = dict(mc.ROLES, architect="manual", impl="kimi", test="kimi")
        payload = {"jobs": [dict(id="a.impl", workers=["kimi"])]}
        develop.assign_roles(payload, {}, roles, {"kimi"})
        self.assertNotIn("design", payload)
        self.assertEqual(payload["jobs"][0]["workers"], ["kimi"])
        with self.assertRaises(ValueError):
            mc.check_roles(dict(roles, test="manual"))
