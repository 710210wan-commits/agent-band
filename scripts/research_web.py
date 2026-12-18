"""Bounded public-HTTPS reader and Kimi Code's native retrieval services."""
import hashlib
from html.parser import HTMLParser
import http.client
import ipaddress
import json
import re
import socket
import ssl
import time
from urllib.parse import unquote, urlsplit
from urllib.request import Request, build_opener
import uuid

from scripts import clients, quota
from scripts.snapshot import Blocked, SECRET, redact

MAX_BYTES = 1024 * 1024
MAX_TEXT = 32000
HOST = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")


def public_url(url, *, citation=False):
    if (not isinstance(url, str) or len(url) > 2048 or not url.isascii()
            or re.search(r'[\s\\<>"\x00-\x1f\x7f]', url) or not url.startswith("https://")):
        raise Blocked("expected a public HTTPS URL")
    p = urlsplit(url)
    host = p.netloc.lower()
    if (not HOST.fullmatch(host) or len(host) > 253 or
            host.endswith((".internal", ".local", ".localhost", ".lan", ".home", ".onion", ".arpa", ".test"))):
        raise Blocked("invalid public hostname")
    if not citation and ("?" in url or "#" in url):
        raise Blocked("remove URL query and fragment")
    decoded = unquote(url)
    if not decoded.isprintable() or SECRET.search(decoded) or redact(decoded)[1]:
        raise Blocked("unsafe URL")
    return host


def clean(text, limit):
    if not isinstance(text, str) or not text.strip() or len(text) > limit:
        raise Blocked("empty or oversized text")
    text = " ".join(text.split())
    if not text.isprintable() or SECRET.search(text) or redact(text)[1]:
        raise Blocked("possible secret or control character")
    return text


def addresses(host):
    # Only ordinary public IPv4 destinations. Pin the checked IP through connection setup.
    candidates = socket.getaddrinfo(host, 443, socket.AF_INET, socket.SOCK_STREAM)
    ips = list(dict.fromkeys(row[4][0] for row in candidates))
    for addr in ips:
        ip = ipaddress.IPv4Address(addr)
        if not ip.is_global or ip.is_multicast or ip.is_reserved or ip.is_loopback or ip.is_link_local:
            raise Blocked("nonpublic address")
    if not ips:
        raise Blocked("no public IPv4 address")
    return ips


class Text(HTMLParser):
    def __init__(self):
        super().__init__()
        self.skip = 0
        self.parts = []

    def mark(self, tag, delta):
        if tag in ("script", "style", "svg", "template", "noscript"):
            self.skip = max(0, self.skip + delta)
        elif tag in ("p", "br", "div", "td", "th", "tr", "li", "h1", "h2", "h3", "section", "pre"):
            self.parts.append(" ")

    def handle_starttag(self, tag, attrs):
        self.mark(tag, 1)

    def handle_endtag(self, tag):
        self.mark(tag, -1)

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def read_limited(response):
    deadline = time.monotonic() + 18
    data = bytearray()
    while len(data) <= MAX_BYTES and time.monotonic() < deadline:
        chunk = response.read1(16384)
        if not chunk:
            return bytes(data)
        data.extend(chunk)
    raise Blocked("page exceeds time or size limit")


def fetch(url):
    host = public_url(url)
    address = addresses(host)[0]
    # No automatic redirect, cookies, ambient proxy, auth, scripts, or secondary requests.
    with socket.create_connection((address, 443), timeout=10) as raw:
        with ssl.create_default_context().wrap_socket(raw, server_hostname=host) as sock:
            path = urlsplit(url).path or "/"
            sock.sendall((f"GET {path} HTTP/1.1\r\nHost: {host}\r\nUser-Agent: Agent-Band/0.3\r\n"
                          "Accept: text/plain,text/html,text/markdown\r\nConnection: close\r\n\r\n").encode("ascii"))
            with http.client.HTTPResponse(sock) as res:
                res.begin()
                kind = res.headers.get_content_type()
                if (res.status != 200 or not res.headers.get("Content-Type")
                        or kind not in ("text/html", "text/plain", "text/markdown")
                        or res.headers.get("Content-Encoding", "identity").lower() != "identity"):
                    raise Blocked("expected direct public text response, HTTP " + str(res.status))
                text = read_limited(res).decode("utf-8-sig")
    if kind == "text/html":
        parser = Text()
        parser.feed(text)
        parser.close()
        text = "".join(parser.parts)
    return page(text)


def page(text):
    normalized = " ".join(text.split())
    return dict(text=clean(normalized[:MAX_TEXT], MAX_TEXT), truncated=len(normalized) > MAX_TEXT,
                sha256=hashlib.sha256(normalized.encode()).hexdigest())


def kimi_api(action, body):
    if action not in ("search", "fetch"):
        raise Blocked("unknown retrieval action")
    req = Request("https://api.kimi.com/coding/v1/" + action, data=json.dumps(body).encode(),
                  headers={"Content-Type": "application/json", "User-Agent": "Agent-Band/0.3",
                           "X-Msh-Tool-Call-Id": str(uuid.uuid4())})
    req.add_unredirected_header("Authorization", "Bearer " + clients.kimi_token())
    with build_opener(quota.NoRedirect).open(req, timeout=36) as res:
        if res.status != 200:
            raise Blocked("Kimi retrieval unavailable")
        return read_limited(res).decode("utf8")


def kimi_fetch(url):
    addresses(public_url(url))
    return page(kimi_api("fetch", {"url": url}))


def kimi_search(query):
    raw = kimi_api("search", dict(text_query=query, limit=5, enable_page_crawling=False, timeout_seconds=30))
    rows = json.loads(raw)["search_results"]
    hits = {}
    for row in rows[:5]:
        try:
            url = row["url"]
            public_url(url, citation=True)
            hits[url] = dict(title=clean(row["title"], 400), url=url, snippet=clean(row["snippet"][:1200], 1200))
        except (KeyError, ValueError, TypeError):
            continue
    if not hits:
        raise Blocked("no usable search results")
    return list(hits.values())
