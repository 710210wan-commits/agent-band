"""Fetch only pinned TS compiler/type archives. No npm install hooks or project config."""
from base64 import b64decode
from hashlib import sha512
from io import BytesIO
import os
from pathlib import Path
import re
import stat
import sys
import tarfile
import tempfile
from urllib.request import urlopen

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.snapshot import Blocked

CACHE = Path(__file__).resolve().parents[1] / ".local/typescript"
PACKAGES = {
    "typescript": ("5.9.3", "jl1vZzPDinLr9eUt3J/t7V6FgNEw9QjvBPdysz9KfQDD41fQrC2Y4vKQdiaUpFT4bXlb1RHhLpp8wtm6M5TgSw=="),
    "@types/node": ("20.19.43", "6oYBAi5ikg4Pl+kGsoYtawUMBT2zZMCvPNF7pVLnHZfd1zf38DRiWn/gT01RYCdUqkv7Fhr+C9ot4/tb+2sVvA=="),
    "undici-types": ("6.21.0", "iwDZqg0QAGrg9Rav5H4n0M64c3mkR59cJ6wQp+7C4nI0gsmExaedaYLNO44eT4AtBBwjbTiGPMlt2Md0T9H9JQ=="),
}
LIMIT = 8 * 1024 * 1024


def archives(install=False):
    for folder in (CACHE.parent, CACHE):
        if install:
            folder.mkdir(exist_ok=True)
        if not folder.is_dir() or folder.is_symlink() or folder.is_junction():
            raise Blocked("TypeScript tools unavailable; run scripts/typescript_tools.py")
    for name, (version, integrity) in PACKAGES.items():
        filename = name.split("/")[-1] + "-" + version + ".tgz"
        path = CACHE / filename
        if not path.exists() and install:
            with urlopen("https://registry.npmjs.org/" + name + "/-/" + filename, timeout=45) as response:
                data = response.read(LIMIT + 1)
            if sha512(data).digest() != b64decode(integrity):
                raise Blocked("TypeScript download integrity mismatch")
            with tempfile.NamedTemporaryFile(dir=CACHE, delete=False) as tmp:
                tmp.write(data)
            try:
                os.rename(tmp.name, path)
            finally:
                Path(tmp.name).unlink(missing_ok=True)
        if not path.is_file() or path.is_symlink():
            raise Blocked("missing TypeScript tools; run scripts/typescript_tools.py")
        info = path.lstat()
        if info.st_nlink != 1 or info.st_size > LIMIT or info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise Blocked("invalid TypeScript tools")
        data = path.read_bytes()
        if sha512(data).digest() != b64decode(integrity):
            raise Blocked("TypeScript tools integrity mismatch")
        yield name, data


def stage(work):
    for name, data in archives():
        with tarfile.open(fileobj=BytesIO(data), mode="r:gz") as archive:
            for item in archive:
                rel = item.name.partition("/")[2]
                if (not item.isfile() or not re.fullmatch(r"(?:[\w.-]+/)*[\w.-]+", rel)
                        or any(p.startswith(".") for p in rel.split("/"))):
                    continue
                if not (rel.endswith(".d.ts") or rel == "package.json" or
                        (name == "typescript" and rel == "lib/_tsc.js")):
                    continue
                dest = work / "node_modules" / name / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(archive.extractfile(item).read())


if __name__ == "__main__":
    try:
        for name, _ in archives(install=True):
            print(name, PACKAGES[name][0], "verified")
    except (OSError, ValueError) as exc:
        sys.exit(str(exc) if isinstance(exc, Blocked) else type(exc).__name__)
