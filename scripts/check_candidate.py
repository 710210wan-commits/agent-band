"""Run only explicitly reviewed D3 additions inside a disposable Windows AppContainer."""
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


def isolated(files):
    """No shell, credentials, project code, site packages or network capabilities."""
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
            args = [work / "python.exe", "-I", "-S", "-B", "-X", "utf8", "-c", CHECK]
            with process(sid, work, args, pipes=True) as (handle, pipes):
                pipes[0].close()
                status = finish(handle, 20)
                if status == 1:
                    label = pipes[1].read(160).strip()
                    if re.fullmatch(rb"test_\w+\.\w+\.test_\w+", label):
                        raise Blocked("isolated test failed: " + label.decode("ascii"))
                return status == 71
