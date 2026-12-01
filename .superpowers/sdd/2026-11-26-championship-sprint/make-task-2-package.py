from __future__ import annotations

import difflib
import hashlib
import io
import pathlib
import subprocess
import tarfile
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[3]
WORK = pathlib.Path(__file__).resolve().parent
PATCH = ROOT.parent / "out/submission_1123/playtest-upload-safety-5a917c81852c.patch"
FILES = ("playtest/agent.py", "tests/m0_smoke.py")


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


with tempfile.TemporaryDirectory(dir=WORK) as td:
    before_root = pathlib.Path(td)
    archive = subprocess.check_output(["git", "archive", "HEAD"], cwd=ROOT)
    with tarfile.open(fileobj=io.BytesIO(archive)) as tf:
        tf.extractall(before_root, filter="data")
    subprocess.run(["git", "apply", "--whitespace=nowarn", str(PATCH)],
                   cwd=before_root, check=True)

    parts = [
        "# Task 2 review package",
        "",
        "BASE=157941ec35d525adea1d2d53ce5e4485492567e2",
        "Pre-task tracked state reconstructed from HEAD plus the accepted Task 1 patch.",
        "",
    ]
    for name in FILES:
        before = (before_root / name).read_bytes()
        after = (ROOT / name).read_bytes()
        parts.extend([
            f"## {name}",
            f"before_sha256={sha(before)}",
            f"after_sha256={sha(after)}",
            "```diff",
            "".join(difflib.unified_diff(
                before.decode("utf-8").splitlines(keepends=True),
                after.decode("utf-8").splitlines(keepends=True),
                fromfile=f"a/{name}", tofile=f"b/{name}", n=10,
            )).rstrip(),
            "```",
            "",
        ])
    for name in ("task-2-red.log", "task-2-green-m0.log", "task-2-green-m2.log"):
        parts.extend([f"## {name}", "```text", (WORK / name).read_text(encoding="utf-8").rstrip(), "```", ""])
    out = WORK / "task-2-review-package.md"
    out.write_text("\n".join(parts) + "\n", encoding="utf-8")
    print(out)
    print({"bytes": out.stat().st_size, "sha256": sha(out.read_bytes())})
