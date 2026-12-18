"""Local development choices. Never let a catalog entry supply CLI flags or grant a seat."""
import json
from hashlib import sha256
import os
from pathlib import Path
import re
import stat
import tempfile

from scripts.dispatch import MODELS
from scripts import providers, routing

PREFS = Path(__file__).resolve().parents[1] / ".local/gui-band.json"
PREVIOUS = PREFS.with_name("gui-teams.json")
LEGACY = PREFS.with_name("gui-models.json")
FAST = "k3.1-pro-highspeed"
GEMINI = {f"gemini-4-{family}-{level}" for family in ("carbon", "hydrogen", "neon")
          for level in ("low", "medium", "high", "xhigh")
          if (family, level) != ("carbon", "xhigh")}
ALLOWED = {"kimi": {MODELS["kimi"], FAST}, "gemini": GEMINI}


def checked(values):
    if (not isinstance(values, dict) or values.keys() != MODELS.keys()
            or any(not isinstance(v, str) or v not in ALLOWED[k] for k, v in values.items())):
        raise ValueError("invalid model preferences")
    return dict(values)


def check_path(path):
    for p in [path.parent, path]:
        try:
            info = p.lstat()
        except FileNotFoundError:
            continue
        valid = stat.S_ISDIR(info.st_mode) if p == path.parent else stat.S_ISREG(info.st_mode) and info.st_nlink == 1
        if not valid or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError("unsafe preference file")


ROLES = dict(architect="codex", impl="auto", test="auto", panel="dual", mode="normal")
BUILTINS = {
    "自动均衡": ROLES,
    "Kimi 单席": dict(ROLES, impl="kimi", test="kimi"),
    "双席并行": dict(ROLES, impl="kimi", test="gemini"),
    "深度协作": dict(ROLES, impl="gemini", test="kimi", panel="trio", mode="deep"),
}
MAX_CUSTOM = 16
RESEARCH = {"search": ["codex"], "read": ["codex"]}


def check_research(value):
    if not isinstance(value, dict) or value.keys() != RESEARCH.keys():
        raise ValueError("invalid research settings")
    for seats in value.values():
        if (not isinstance(seats, list) or not 1 <= len(seats) <= 3
                or any(w not in ("kimi", "codex", "gemini") for w in seats)
                or len(seats) != len(set(seats))):
            raise ValueError("invalid research seats")
    return value


def change_research(book, request, path):
    if request.get("revision") != revision(book):
        raise FileExistsError("settings changed")
    if set(request) != {"revision", "research"}:
        raise ValueError("unexpected research fields")
    updated = dict(book, research=check_research(request["research"]))
    store(updated, {}, path, validate_models=False)
    return updated


def check_roles(roles, connections=()):
    options = dict(architect=("codex", "manual", "kimi", "gemini"), impl=("auto", "kimi", "gemini"),
                   test=("auto", "kimi", "gemini"), panel=("dual", "trio"), mode=("normal", "deep"))
    if (not isinstance(roles, dict) or roles.keys() != options.keys()
            or any(not isinstance(v, str) or (v not in options[k] and
                   (k not in ("architect", "impl", "test") or v not in connections))
                   for k, v in roles.items())):
        raise ValueError("invalid team roles")
    return dict(roles)


def check_team(team, connections=()):
    if not isinstance(team, dict) or set(team) != {"roles", "models"}:
        raise ValueError("invalid team")
    return dict(roles=check_roles(team["roles"], connections), models=checked(team["models"]))


def profile_catalog(book):
    from scripts.review import SEATS
    records = book.get("providers", {})
    models = {w: sorted(ids) for w, ids in ALLOWED.items()}
    models["codex"] = [SEATS["codex"][1]]
    models.update({w: [rec["model"]] for w, rec in records.items()})
    return {routing.key(w, m): dict(worker=w, model=m, defaults=routing.default(w, records))
            for w, ids in models.items() for m in ids}


def change_profile(book, request, path):
    if request.get("revision") != revision(book):
        raise FileExistsError("profiles changed")
    if set(request) != {"revision", "key", "profile"}:
        raise ValueError("invalid profile change")
    key, profile = request["key"], request["profile"]
    base = profile_catalog(book)[key]["defaults"]
    updated = dict(book)
    profiles = dict(book.get("profiles", {}))
    if profile is None or routing.validate(profile, base) == base:
        profiles.pop(key, None)
    else:
        profiles[key] = profile
    if profiles:
        updated["profiles"] = profiles
    else:
        updated.pop("profiles", None)
    store(updated, {}, path, validate_models=False)
    return updated


def validate_book(book):
    if (not isinstance(book, dict) or not {"active", "custom"} <= book.keys() <= {
            "active", "custom", "providers", "profiles", "research"}
            or not isinstance(book["custom"], dict) or len(book["custom"]) > MAX_CUSTOM
            or not isinstance(book["active"], str) or book["active"] not in (BUILTINS.keys() | book["custom"].keys())):
        raise ValueError("invalid presets")
    check_research(book.get("research", RESEARCH))
    connections = providers.registry(book.get("providers", {}))
    catalog = profile_catalog(book)
    profiles = book.get("profiles", {})
    if not isinstance(profiles, dict) or not profiles.keys() <= catalog.keys():
        raise ValueError("unknown profile")
    for key, profile in profiles.items():
        routing.validate(profile, catalog[key]["defaults"])
    names = {k.casefold() for k in BUILTINS}
    for name, team in book["custom"].items():
        if (not isinstance(name, str) or name.casefold() in names or name != name.strip()
                or not re.fullmatch(r"[\w\u4e00-\u9fff][\w \u4e00-\u9fff.-]{0,31}", name)):
            raise ValueError("invalid preset name")
        names.add(name.casefold())
        check_team(team, connections)
    return book


def legacy(models):
    if checked(models) == MODELS:
        return dict(active="自动均衡", custom={})
    return dict(active="本机偏好", custom={"本机偏好": dict(models=models, roles=dict(ROLES))})


def read_book(path=PREFS):
    check_path(path)
    # Older dashboards must not overwrite the new collection.
    if path == PREFS and not path.exists():
        for path in (PREVIOUS, LEGACY):
            check_path(path)
            if path.exists():
                break
    if not path.exists():
        return legacy(MODELS)
    if path.stat().st_size > 262144:
        raise ValueError("invalid preference size")
    data = json.loads(path.read_bytes())
    if isinstance(data, dict) and data.keys() == MODELS.keys():
        return legacy(data)
    return validate_book(data)


def teams(book):
    return {k: dict(models=dict(MODELS), roles=dict(v)) for k, v in BUILTINS.items()} | book["custom"]


def revision(book):
    return sha256(json.dumps(book, sort_keys=True).encode()).hexdigest()


def select(book, name=None):
    return teams(book)[book["active"] if name is None else name]


def load(path=PREFS):
    return select(read_book(path))["models"]


def save(values, catalogs, path=PREFS):
    # D5.0 API accepted model IDs only. Never erase a D5.1 collection from an old tab.
    book = read_book(path)
    if book != legacy(select(book)["models"]):
        raise ValueError("use the preset editor")
    store(legacy(values), catalogs, path)


def change(book, request, catalogs, path):
    if request.get("revision") != revision(book):
        raise FileExistsError("presets changed")
    op, name = request["action"], request["name"]
    if not isinstance(name, str):
        raise ValueError("invalid name")
    custom = dict(book["custom"])
    if op in ("create", "update") and set(request) == {"action", "name", "revision", "team"}:
        if (op == "create" and name in custom) or (op == "update" and name not in custom):
            raise ValueError("name conflict")
        custom[name] = check_team(request["team"], book.get("providers", {}))
    elif op == "delete" and set(request) == {"action", "name", "revision"} and name in custom:
        del custom[name]
        name = "自动均衡" if book["active"] == name else book["active"]
    elif op != "activate" or set(request) != {"action", "name", "revision"}:
        raise ValueError("invalid preset action")
    updated = dict(book, active=name, custom=custom)
    store(updated, catalogs, path, validate_models=op != "delete")
    return updated


def change_provider(book, request, path):
    if request.get("revision") != revision(book):
        raise FileExistsError("connections changed")
    records = dict(book.get("providers", {}))
    op, old_id = request["action"], request.get("id")
    if op == "delete" and old_id in records:
        if any(old_id in team["roles"].values() for team in book["custom"].values()):
            raise providers.Failure("in_use")
        del records[old_id]
    elif op in ("create", "update"):
        if op == "update" and old_id not in records:
            raise providers.Failure("invalid")
        worker, rec = providers.create(request["spec"], request.get("key"), records.get(old_id))
        if op == "create" and worker in records:
            raise providers.Failure("duplicate")
        if op == "update" and old_id != worker:
            raise providers.Failure("binding")
        records[worker] = rec
    else:
        raise providers.Failure("invalid")
    updated = dict(book, providers=records)
    if op == "delete" and "profiles" in book:
        updated["profiles"] = {k: v for k, v in book["profiles"].items() if k in profile_catalog(updated)}
        if not updated["profiles"]:
            del updated["profiles"]
    store(updated, {}, path, validate_models=False)
    return updated


def store(book, catalogs, path, *, validate_models=True):
    validate_book(book)
    check_path(path)
    for worker, model in select(book)["models"].items():
        if validate_models and model != MODELS[worker] and model not in catalogs.get(worker, []):
            raise ValueError("selected model not in current catalog")
    path.parent.mkdir(exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False, encoding="utf8") as f:
        json.dump(book, f, ensure_ascii=False)
    try:
        os.replace(f.name, path)
    finally:
        Path(f.name).unlink(missing_ok=True)


def catalog(provider):
    from scripts import quota
    if provider == "gemini":
        from scripts import agy
        proc, routes = agy.invoke(["models"], timeout=18)
        if proc.returncode or not {"aicode.googleapis.com", "daily-cloudcode-pa.googleapis.com"}.intersection(routes):
            raise ValueError("model list unavailable")
        ids = re.findall(r"\bgemini-[a-zA-Z0-9.-]+", proc.stdout)
    else:
        read = {"kimi": quota.read_kimi, "codex": quota.read_codex}[provider]
        ids = [row.get("model") or row.get("id") for row in read(models=True)["data"]
               if not row.get("hidden")]
    return sorted({v for v in ids if isinstance(v, str) and re.fullmatch(r"[a-zA-Z0-9][\w.:-]{0,70}", v)})[:100]
