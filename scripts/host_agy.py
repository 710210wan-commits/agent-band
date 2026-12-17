"""Explicit host-mode adapter. This seat is not an OS-level read-only sandbox."""
import subprocess
from time import monotonic

from ai_jury import adapters, config, privilege
from scripts import agy
from scripts.probe import valid_block


class HostAgy(adapters.Adapter):
    def available(self):
        return agy.CLI.is_file()

    def run(self, prompt, phase="review", timeout=None, role_policy=None):
        start = monotonic()
        try:
            if (phase not in ("review", "debate") or role_policy is not None
                    or self.name != "antigravity" or self.spec.vendor != "google"
                    or self.resolved_model() != agy.MODEL or self.spec.extra_args != ["--sandbox"]
                    or self.spec.command != "agy"):
                raise agy.Blocked("unsupported_host_request")
            budget = min(125, timeout if timeout is not None else 125)
            proc, routes = agy.invoke(["--sandbox", *agy.arguments(agy.MODEL)], prompt,
                                      timeout=budget, deadline=start + budget)
            if not {"aicode.googleapis.com", "daily-cloudcode-pa.googleapis.com"}.intersection(routes):
                raise agy.Blocked("proxy_unverified")
            answer = agy.parse(proc, agy.MODEL, host=True)
            if phase == "review" and not valid_block(answer, phase):
                raise agy.Blocked("invalid_ballot")
            return adapters.AgentResult(self.name, "google", True, answer, monotonic()-start,
                                        model=agy.MODEL, exit_code=0)
        except agy.Blocked as exc:
            reason = str(exc)
        except (TimeoutError, subprocess.TimeoutExpired):
            reason = adapters.ERR_TIMEOUT
        except (OSError, UnicodeError, subprocess.SubprocessError):
            reason = "host_cli_error"
        return adapters.AgentResult(self.name, "google", False, "", monotonic()-start,
                                    error=reason, error_code=reason, model=agy.MODEL)


def check_panel(path):
    """Replace all-or-nothing --strict only for the explicit three-seat host panel."""
    from scripts.probe import DesktopCodex, Kimi
    seats = config.load_config(path, validate=True, strict=True).enabled_agents
    expected = {"codex": DesktopCodex, "kimi": Kimi, "antigravity": HostAgy}
    if len(seats) != 3 or {s.name for s in seats} != set(expected):
        raise agy.Blocked("unexpected_panel")
    for spec in seats:
        warnings = [agy.HOST_AUDIT] if spec.name == "antigravity" else []
        agent = adapters.make_adapter(spec)
        if (type(agent) is not expected[spec.name] or privilege.audit_agent(spec) != warnings
                or not agent.available()):
            raise agy.Blocked("host_panel_preflight_failed")
