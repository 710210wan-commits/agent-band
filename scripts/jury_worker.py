"""Internal ai-jury process. Parent passes a checked patch on stdin only."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def arguments(mode, panel):
    deep = mode == "deep"
    trio = panel in ("trio", "mock-trio")
    quorum = "3" if trio else "2"
    config = Path.cwd() / "trio.toml" if trio else ROOT / "config/dual.toml"
    args = [
        "--config", str(config), "--strict-config",
        "--diff-file", "-", "--format", "json", "--events-file", "steps.jsonl",
        "--context-mode", "diff-only", "--redact", "--rounds", "2" if deep else "1",
        "--no-auto", "--no-early-stop", "--verify" if deep else "--no-verify",
        "--decision", "vote", "--no-hints", "--no-chunk", "--max-diff-bytes", "131072",
        "--min-vendors", quorum, "--min-reviews", quorum,
        "--total-timeout", "600" if deep else "300", "--retries", "0",
    ]
    if panel != "trio":
        args.append("--strict")
    if panel.startswith("mock"):
        args.append("--mock")
    return args


def main():
    if (len(sys.argv) != 3 or sys.argv[1] not in ("normal", "deep")
            or sys.argv[2] not in ("mock", "dual", "mock-trio", "trio") or not sys.stdin.buffer.peek(1)):
        return 2
    # No adapter import or child launch until the parent has attached its job.
    sys.path.insert(0, str(ROOT))
    from scripts.probe import DesktopCodex, Kimi, clean_environment
    from ai_jury import adapters, cli

    clean_environment()
    adapters.register_adapter("kimi", Kimi)
    adapters.register_adapter("anthropic", Kimi)
    adapters.register_adapter("openai", DesktopCodex)
    if sys.argv[2] in ("mock-trio", "trio"):
        from scripts.agy import MODEL
        live = sys.argv[2] == "trio"
        if live:
            from scripts.host_agy import HostAgy, check_panel
            adapters.register_adapter("google", HostAgy)
        with Path("trio.toml").open("x", encoding="utf8") as out:
            out.write((ROOT / "config/dual.toml").read_text("utf8"))
            out.write(f'\n[[agent]]\nname="antigravity"\nvendor="google"\nmodel="{MODEL}"\n')
            if live:
                out.write('command="agy"\nextra_args=["--sandbox"]\n')
            else:
                out.write('adapter="google-api"\n')  # offline mock only
        if live:
            check_panel(Path("trio.toml"))
    return cli.main(arguments(*sys.argv[1:]))


if __name__ == "__main__":
    raise SystemExit(main())
