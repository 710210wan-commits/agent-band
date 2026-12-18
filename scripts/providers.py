"""User-configured development endpoints. No provider SDK, redirects or automatic inference."""
import base64
import ctypes
from hashlib import sha256
import http.client
import ipaddress
import json
import os
import re
from time import monotonic
from urllib.parse import urlsplit

DEFAULTS = {
    "openai": "https://api.openai.com/v1",
    "deepseek": "https://api.deepseek.com",
    "qwen": "https://dashscope.aliyuncs.com/compatible-mode/v1",
    "ollama": "http://127.0.0.1:11434",
}
ENV = {"openai": "OPENAI_API_KEY", "deepseek": "DEEPSEEK_API_KEY", "qwen": "DASHSCOPE_API_KEY"}
MAX_COUNT = 24
ID = re.compile(r"ext-[a-f0-9]{16}")
MODEL = re.compile(r"[a-zA-Z0-9_][a-zA-Z0-9_.:+/-]{0,159}")
LABEL = re.compile(r"[\w][\w .()/-]{0,39}")
QWEN = re.compile(r"(?:dashscope(?:-intl|-us)?\.aliyuncs\.com|[a-z0-9-]+\.[a-z0-9-]+\.maas\.aliyuncs\.com)")
FIELDS = {"kind", "base", "model", "name", "auth", "response"}
LOOPBACK = ("127.0.0.1", "localhost", "::1")


class Failure(ValueError):
    """Only fixed error codes may cross a UI or CLI boundary."""


def endpoint(kind, base):
    if (kind not in DEFAULTS or not isinstance(base, str) or len(base) > 320 or not base.isascii()
            or not re.fullmatch(r"https?://[a-zA-Z0-9.:\[\]-]+(?:/[\w.-]+)*/?", base)):
        raise Failure("endpoint")
    try:
        u = urlsplit(base.rstrip("/"))
        host, port = u.hostname, u.port
    except ValueError:
        raise Failure("endpoint") from None
    if not host or port == 0 or any(x in (".", "..") for x in u.path.split("/")):
        raise Failure("endpoint")
    authority = ("[" + host + "]" if ":" in host else host) + (f":{port}" if port else "")
    if authority != u.netloc.lower():
        raise Failure("endpoint")
    if host not in LOOPBACK:
        if u.scheme != "https" or "." not in host or host.endswith((".local", ".localhost", ".")):
            raise Failure("endpoint")
        try:
            if not ipaddress.ip_address(host).is_global:
                raise Failure("endpoint")
        except ValueError as exc:
            if isinstance(exc, Failure) or not re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}", host):
                raise Failure("endpoint") from None
    normalized = u.scheme + "://" + authority + u.path
    if kind == "ollama" and (host not in LOOPBACK or u.path):
        raise Failure("endpoint")
    if kind == "deepseek" and normalized not in (DEFAULTS[kind], DEFAULTS[kind]+"/v1"):
        raise Failure("endpoint")
    if kind == "qwen" and (not QWEN.fullmatch(host) or port or u.path != "/compatible-mode/v1"):
        raise Failure("endpoint")
    return normalized


def validate(data):
    if not isinstance(data, dict) or set(data) != FIELDS or not all(isinstance(v, str) for v in data.values()):
        raise Failure("invalid")
    kind, model, auth = data["kind"], data["model"], data["auth"]
    base = endpoint(kind, data["base"])
    if (not LABEL.fullmatch(data["name"]) or not MODEL.fullmatch(model)
            or (data["response"] and not MODEL.fullmatch(data["response"]))
            or any(v.startswith(("sk-", "Bearer ")) for v in (model, data["name"], data["response"]))):
        raise Failure("invalid")
    if (auth not in ("none", "env", "saved") or (kind == "ollama" and auth != "none")
            or (auth == "env" and (kind not in ENV or (kind == "openai" and base != DEFAULTS["openai"])))
            or (auth == "none" and kind not in ("openai", "ollama"))):
        raise Failure("auth")
    return dict(data, base=base)


def identity(spec):
    # A new destination, model, expected identity or auth mode always needs a new approval.
    binding = {k: spec[k] for k in FIELDS - {"name"}}
    return "ext-" + sha256(json.dumps(binding, sort_keys=True).encode()).hexdigest()[:16]


def public(record):
    return {key: record[key] for key in FIELDS}


def registry(records):
    if not isinstance(records, dict) or len(records) > MAX_COUNT:
        raise Failure("limit")
    names = set()
    for worker, rec in records.items():
        if not isinstance(rec, dict) or set(rec) != FIELDS | {"sealed"}:
            raise Failure("invalid")
        spec = validate(public(rec))
        if (spec != public(rec) or worker != identity(spec) or not isinstance(rec["sealed"], str)
                or bool(rec["sealed"]) != (spec["auth"] == "saved") or len(rec["sealed"]) > 8192):
            raise Failure("invalid")
        name = spec["name"].casefold()
        if name in names or name in {"kimi", "kimi code", "gemini", "codex", "auto", "自动分配"}:
            raise Failure("duplicate")
        names.add(name)
    return records


def dpapi(data, binding, decrypt=False):
    """Windows current-user DPAPI with the connection ID as additional entropy."""
    class Blob(ctypes.Structure):
        _fields_ = [("size", ctypes.c_uint32), ("data", ctypes.c_void_p)]

    def blob(buf):
        return Blob(len(buf.raw), ctypes.addressof(buf))

    source = ctypes.create_string_buffer(data, len(data))
    salt = ctypes.create_string_buffer(binding.encode("ascii"))
    out = Blob()
    crypt = ctypes.windll.crypt32
    fn = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    if not fn(ctypes.byref(blob(source)), None, ctypes.byref(blob(salt)), None, None, 1, ctypes.byref(out)):
        raise Failure("credential")
    try:
        return ctypes.string_at(out.data, out.size)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(out.data))


def token(value):
    if not isinstance(value, str) or not re.fullmatch(r"[!-~]{1,2048}", value):
        raise Failure("credential")
    return value


def create(spec, key, old=None):
    spec = validate(spec)
    worker = identity(spec)
    if key and spec["auth"] != "saved":
        raise Failure("auth")
    sealed = ""
    if spec["auth"] == "saved":
        if not key and old and worker == identity(old):
            sealed = old["sealed"]
        else:
            sealed = base64.b64encode(dpapi(token(key).encode(), worker)).decode("ascii")
    return worker, dict(spec, sealed=sealed)


def credential(rec):
    if rec["auth"] == "none":
        return None
    if rec["auth"] == "saved":
        try:
            raw = base64.b64decode(rec["sealed"], validate=True)
            return token(dpapi(raw, identity(rec), True).decode("ascii"))
        except (OSError, ValueError):
            raise Failure("credential") from None
    name = ENV[rec["kind"]]
    value = os.environ.get(name)
    if not value and os.name == "nt":
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as reg:
                value = winreg.QueryValueEx(reg, name)[0]
        except OSError:
            pass
    return token(value)


def call(rec, suffix, payload=None, timeout=20, stop=None):
    spec = validate(public(rec))
    u = urlsplit(spec["base"])
    headers = {"Accept": "application/json"}
    key = credential(rec)
    if key:
        headers["Authorization"] = "Bearer " + key
    data = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload, ensure_ascii=False).encode()
    cls = http.client.HTTPSConnection if u.scheme == "https" else http.client.HTTPConnection
    conn = cls(u.hostname, u.port, timeout=timeout)
    end = monotonic() + timeout
    try:
        if stop and stop.is_set():
            raise Failure("cancelled")
        conn.request("GET" if data is None else "POST", u.path + suffix, data, headers)
        response = conn.getresponse()
        if response.status in (401, 403):
            raise Failure("unauthorized")
        if response.status == 429:
            raise Failure("rate_limit")
        if response.status != 200:
            raise Failure("http_" + str(response.status))
        raw = bytearray()
        while True:
            part = response.read1(65536)
            if stop and stop.is_set():
                raise Failure("cancelled")
            if monotonic() > end:
                raise Failure("timeout")
            if not part:
                break
            raw.extend(part)
            if len(raw) > 2097152:
                raise Failure("oversize")
        doc = json.loads(raw)
        if not isinstance(doc, dict) or doc.get("error"):
            raise Failure("invalid_response")
        return doc
    except Failure:
        raise
    except TimeoutError:
        raise Failure("timeout") from None
    except (OSError, http.client.HTTPException):
        raise Failure("connection") from None
    except (ValueError, RecursionError):
        raise Failure("invalid_response") from None
    finally:
        conn.close()


def catalog(rec, *, timeout=20):
    ollama = rec["kind"] == "ollama"
    doc = call(rec, "/api/tags" if ollama else "/models", timeout=timeout)
    rows = doc.get("models" if ollama else "data")
    if not isinstance(rows, list):
        raise Failure("invalid_response")
    field = "name" if ollama else "id"
    return sorted({r[field] for r in rows if isinstance(r, dict) and isinstance(r.get(field), str)
                   and MODEL.fullmatch(r[field]) and not r[field].startswith("sk-")})[:1000]


def chat(rec, prompt, stop=None, timeout=120):
    ollama = rec["kind"] == "ollama"
    payload = dict(model=rec["model"], stream=False, messages=[dict(role="user", content=prompt)])
    doc = call(rec, "/api/chat" if ollama else "/chat/completions", payload, timeout, stop)
    if doc.get("model") != (rec["response"] or rec["model"]):
        raise Failure("model_mismatch")
    if ollama:
        if doc.get("done") is not True or doc.get("done_reason", "stop") != "stop":
            raise Failure("incomplete")
        msg = doc.get("message")
    else:
        rows = doc.get("choices")
        if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
            raise Failure("invalid_response")
        if rows[0].get("finish_reason") != "stop":
            raise Failure("incomplete")
        msg = rows[0].get("message")
    if (not isinstance(msg, dict) or msg.get("role") != "assistant" or msg.get("tool_calls")
            or msg.get("function_call") or msg.get("refusal") or not isinstance(msg.get("content"), str)
            or not msg["content"].strip()):
        raise Failure("invalid_response")
    return msg["content"]
