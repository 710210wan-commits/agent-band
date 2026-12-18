"""Verify explicit candidate files in a disposable isolated workspace."""
from pathlib import Path
import re
import shutil
import sys
import tempfile

from scripts.agy_isolation import finish, identity, process
from scripts.snapshot import Blocked


CHECK = """
import io, pathlib, sys, unittest
sys.path.insert(0, '.')
targets = sorted(pathlib.Path('tests').glob('test_*.py'))
if not targets:
    sys.exit(1)
for f in targets:
    tests = unittest.defaultTestLoader.discover('tests', pattern=f.name)
    result = unittest.TextTestRunner(stream=io.StringIO()).run(tests)
    if not result.wasSuccessful() or not result.testsRun or result.skipped:
        for test, _ in (result.failures + result.errors + result.skipped)[:1]:
            print(test.id().split(' ')[0][:128], flush=True)
        sys.exit(1)
sys.exit(71)
"""


# CPython 3.13 on Windows requests a user-only ACL for mkdtemp (0700).
# An AppContainer cannot set that ACL. Only for tempfile's own direct children
# of a fresh scratch folder, inherit the private sandbox directory ACL instead.
CONTAINER_TEMP = """
import os, pathlib, tempfile
_scratch = pathlib.Path.cwd() / "_scratch"
_scratch.mkdir()
tempfile.tempdir = str(_scratch)
class _TempOS:
    def __getattr__(self, name):
        return getattr(os, name)
    def mkdir(self, path, mode=0o777):
        if mode == 0o700 and pathlib.Path(os.fsdecode(path)).parent == _scratch:
            return os.mkdir(path)
        return os.mkdir(path, mode)
tempfile._os = _TempOS()
"""


def isolated(files, *, verify_package=None, fixtures=None, container_temp=False):
    """Only the approved source subset enters a disposable workspace."""
    from scripts import languages
    if languages.family(files) != "python":
        if verify_package or fixtures or container_temp:
            raise Blocked("unexpected verification package")
        from scripts import language_tools
        return language_tools.isolated(files)
    if verify_package:
        from scripts import integration
        if verify_package != {"ai_jury": integration.JURY_SOURCES}:
            raise Blocked("unknown verification package")
        files = {**files, **integration.jury_sources()}
    if fixtures:
        if any(not re.fullmatch(r"tests/fixtures/[a-zA-Z0-9_-]{1,80}\.(?:json|diff|txt|csv)", f) for f in fixtures):
            raise Blocked("unsafe fixture path")
        files = {**files, **fixtures}
    base = Path(sys._base_executable).parent
    with tempfile.TemporaryDirectory(prefix="band-verify-") as td:
        work = Path(td) / "workspace"
        work.mkdir()
        with identity(work) as sid:
            for file in [base / "python.exe", *base.glob("*.dll")]:
                shutil.copyfile(file, work / file.name)
            for folder in ("DLLs", "Lib"):
                shutil.copytree(base / folder, work / folder, copy_function=shutil.copyfile,
                                ignore=shutil.ignore_patterns("__pycache__", "site-packages",
                                                              "idlelib", "test", "tkinter"))
            for path, code in files.items():
                dest = work / path
                dest.parent.mkdir(exist_ok=True)
                dest.write_bytes(code.encode())
            args = [work / "python.exe", "-I", "-S", "-B", "-X", "utf8", "-c", (CONTAINER_TEMP if container_temp else "") + CHECK]
            with process(sid, work, args, pipes=True) as (handle, pipes):
                pipes[0].close()
                status = finish(handle, 20)
                if status == 1:
                    label = pipes[1].read(160).strip()
                    if re.fullmatch(rb"test_\w+\.\w+\.test_\w+", label):
                        raise Blocked("isolated test failed: " + label.decode("ascii"))
                return status == 71
