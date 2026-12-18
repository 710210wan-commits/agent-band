"""Pin the text-only engine used by portable skill installers."""
import argparse
import hashlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOCK = ROOT / "skills/agent-band/scripts/runtime.sha256"


def manifest(root=ROOT):
    files = {"requirements.lock", "tests/fixtures/discount.diff"}
    for pattern in ("*-Agent-Band.cmd", "scripts/*.py", "scripts/*.cjs", "config/*.toml",
                    "config/*.json", "dashboard/*.js", "dashboard/*.html", "dashboard/*.css",
                    "skills/*/SKILL.md", "skills/*/agents/openai.yaml"):
        files.update(p.relative_to(root).as_posix() for p in root.glob(pattern) if p.is_file())
    rows = []
    for name in sorted(files):
        data = (root / name).read_bytes().replace(b"\r\n", b"\n")
        rows.append(f"{hashlib.sha256(data).hexdigest()}  {name}\n")
    return "".join(rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true")
    if parser.parse_args().write:
        LOCK.write_text(manifest(), encoding="ascii", newline="\n")
    elif LOCK.read_text("ascii") != manifest():
        raise SystemExit("Runtime changed. Review files and run scripts/runtime_manifest.py --write.")
