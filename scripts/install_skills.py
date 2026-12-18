"""Install skills for selected hosts. Preserve unknown or customized copies."""
import argparse
from hashlib import sha256
import os
import re
from pathlib import Path
import stat
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
NAMES = ("agent-band", "team-review", "team-quota")
FILES = ("agents/openai.yaml", "SKILL.md")
HOSTS = {"codex": ".codex/skills", "claude": ".claude/skills",
         "antigravity": ".gemini/config/skills", "gemini": ".gemini/skills", "kimi": ".kimi/skills"}
# LF-normalized template digests of the D5.2 / D5.2.5 distribution, in FILES order.
PREVIOUS = ("f60d40783606a6ceb5d25c92e5e22d19db65bebac0c88a4bf27b44ad056109b7",
            "a896ffaaf06397bdb60ac3dfeba5fcac6fc6b812751a16a9351ad2fb9d3bafc1")


PREVIOUS53 = ("39d460e7ba8f711e6c9eb357bd97f3cb2010120ea89d5a7ccd3eb1ab93e32677",
              "6997d7548460375b3e83ea61e28dfa3058931777865230fa589943e4666ef2ee")
PREVIOUS54 = (PREVIOUS53[0], "c019e85365681a41df066afa7ee3ddaac03afd4bd66d694f59172608ce262c99")
PREVIOUS55 = ("687f272fe816517a815d6d0a1390c3f345433f7c3368bad4d623139e806b6594",
              "326f8c90d38054aeef256594e14fd1515ada8a1f3a5c524924d3d3579803a58f")


PREVIOUS561 = ("ad41bbf8f7b383eb55cf9e1769f02d7fead9a3615dfdf9ac8289b2461fef30f1",
               "366801171d2c0a08f519df9ebbe4edb80fa77e675cac70b88ecd30a28be7892e")


PREVIOUS562 = (PREVIOUS561[0], "2c670d1c97ad1834e4530a15eff3fc5ea0c3e80d2c289dac6989857767573484")
PREVIOUS57 = (PREVIOUS561[0], "154b15ca8a7e05408acbec15748f4e8eee8e5686474fe8c2d847816d7f574965")
PREVIOUS58 = (PREVIOUS561[0], "ed8ae3f3c23b92f750c0ba0fc585b151f93736f69a303fb0f0c60f9747ff4c16")
PREVIOUS59 = (PREVIOUS561[0], "dba4623512028fc5bd9b601cbf71416ba965c88d3bdd5f0ce99d1062ca0188b2")
PREVIOUS510 = (PREVIOUS561[0], "1eb4718c18b53c4e6a1639117b0bbf8c84adec26f83b6c47337aff238bfce660")


def upgrade(target, expected, root):
    current = [(target / f).read_text("utf8") for f in FILES]
    home = str(root).replace("'", "''")
    hashes = tuple(sha256(text.replace(home, "<AGENT_BAND_HOME>").encode()).hexdigest() for text in current)
    if hashes not in (PREVIOUS, PREVIOUS53, PREVIOUS54, PREVIOUS55, PREVIOUS561, PREVIOUS562,
                      PREVIOUS57, PREVIOUS58, PREVIOUS59, PREVIOUS510):
        return False
    # Write instructions first. Enable automatic discovery only after the new safeguards exist.
    for file in reversed(FILES):
        with tempfile.NamedTemporaryFile("w", dir=target, delete=False, encoding="utf8", newline="\n") as tmp:
            tmp.write(expected[file])
        try:
            os.replace(tmp.name, target / file)
        finally:
            Path(tmp.name).unlink(missing_ok=True)
    return True


def plain(path, directory=True):
    info = path.lstat()
    return (not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT and
            (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode) and info.st_nlink == 1))


def render(text, root):
    """Bind a portable skill to a trusted standalone installation."""
    home = str(root).replace("'", "''")
    text = re.sub(r"\n<!-- portable -->\n.*?\n<!-- /portable -->\n", "", text, flags=re.S)
    text = re.sub(r'"\$env:LOCALAPPDATA\\AgentBand\\engine([^"\n]*)"',
                  lambda m: "'" + home + m[1] + "'", text)
    return text.replace(r"%LOCALAPPDATA%\AgentBand\engine", home)


def skills(install=False, *, home=None, root=ROOT, host="codex", update=False):
    home = Path.home() if home is None else home
    dest = home / HOSTS[host]
    status = {}
    for name in NAMES if host == "codex" else ("agent-band",):
        target = dest / name
        try:
            for directory in (*reversed(dest.parents[:len(dest.relative_to(home).parts)-1]),
                              dest, target, target / "agents"):
                if (directory.exists() or directory.is_symlink() or directory.is_junction()) and not plain(directory):
                    raise ValueError("unsafe destination")
            source = root / "skills" / name
            expected = {}
            for file in FILES:
                path = source / file
                if not all(plain(d) for d in (source.parent, source, path.parent)) or not plain(path, False):
                    raise ValueError("unsafe template")
                expected[file] = render(path.read_text("utf8"), root)
            if target.exists():
                if not all(plain(target / f, False) for f in expected):
                    raise ValueError("unsafe installation")
                if all((target / f).read_text("utf8") == v for f, v in expected.items()):
                    status[name] = "current"
                elif (install and update and name == "agent-band"
                      and upgrade(target, expected, root)):
                    status[name] = "updated"
                else:
                    status[name] = "preserved"
            elif install:
                target.mkdir(parents=True)
                (target / "agents").mkdir()
                for file, value in expected.items():
                    with (target / file).open("x", encoding="utf8", newline="\n") as out:
                        out.write(value)
                status[name] = "installed"
            else:
                status[name] = "missing"
        except (OSError, ValueError):
            status[name] = "preserved" if target.exists() else "unavailable"
    return status


def detected():
    from scripts import clients
    checks = {"codex": ("codex",), "claude": ("claude",), "antigravity": ("Antigravity", "agy"),
              "gemini": ("gemini",), "kimi": ("kimi",)}
    return [host for host, names in checks.items()
            if any(clients.find(name) for name in names)
            or (Path.home() / HOSTS[host] / "agent-band").is_dir()
            or (host == "codex" and clients.desktop())]


def main(argv=None):
    parser = argparse.ArgumentParser(allow_abbrev=False)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--host", action="append", choices=HOSTS)
    group.add_argument("--detected", action="store_true")
    parser.add_argument("--strict", action="store_true", help="Report any preserved skill as a conflict")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--update", action="store_true", help="Upgrade unchanged D5.2 through D5.10 agent-band skills")
    mode.add_argument("--check", action="store_true", help="List host skill status without making changes")
    args = parser.parse_args(argv)
    hosts = detected() if args.detected else args.host or ["codex"]
    if not hosts:
        print("No host detected. Select --host explicitly or see docs/d5.3.md.")
        return 1
    failed = False
    for host in dict.fromkeys(hosts):
        for name, state in skills(not args.check, host=host, update=args.update).items():
            print(host, name, state)
            failed |= state == "unavailable" or (state == "preserved" and (args.strict or (args.update and name == "agent-band")))
            if state == "preserved":
                print("  Existing copy differs or points elsewhere. Check the path before use. See docs/d5.3.md.")
    return int(failed)


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    sys.exit(main())
