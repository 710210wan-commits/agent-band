"""Installation-local onboarding state. Never modify Windows network settings."""
import json
import os
from pathlib import Path
import tempfile
from scripts.model_choices import check_path, revision

ROOT = Path(__file__).resolve().parents[1]
SETUP = ROOT / ".local/onboarding.json"


def validate(value):
    if (not isinstance(value, dict) or set(value) != {"complete", "port"}
            or type(value["complete"]) is not bool or
            (value["port"] is not None and (type(value["port"]) is not int or not 1 <= value["port"] <= 65535))):
        raise ValueError("invalid setup")
    return value


def read(path=SETUP):
    check_path(path)
    if not path.exists():
        return dict(complete=False, port=None)
    if path.stat().st_size > 1024:
        raise ValueError("invalid setup")
    return validate(json.loads(path.read_bytes()))


def change(body, path=SETUP):
    current = read(path)
    if "revision" not in body:
        raise ValueError("missing setup revision")
    if body.get("revision") != revision(current):
        raise FileExistsError("setup changed")
    if set(body) == {"revision", "complete"} and body["complete"] is True:
        updated = dict(current, complete=True)
    elif set(body) == {"revision", "port"}:
        updated = validate(dict(current, port=body["port"]))
    else:
        raise ValueError("invalid change")
    path.parent.mkdir(exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False, encoding="utf8") as tmp:
        json.dump(updated, tmp)
    try:
        os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)
    return updated


def public(state):
    return dict(state, revision=revision(state))
