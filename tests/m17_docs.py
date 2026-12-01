"""文档链接、过期主张与候选摘要一致性的红绿回归。"""
from __future__ import annotations

import json
import pathlib
import re
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.certify import source_digest


def _docs_gate():
    try:
        from tools import check_docs
    except ImportError:
        raise AssertionError("docs gate is not implemented") from None
    return check_docs


def test_code_examples_do_not_count_as_markdown_links() -> None:
    gate = _docs_gate()
    with tempfile.TemporaryDirectory() as directory:
        root = pathlib.Path(directory)
        docs = root / "docs"
        docs.mkdir()
        (docs / "a.md").write_text(
            "# A\n\n"
            "`[inline](missing-inline.md)`\n\n"
            "```md\n[fenced](missing-fenced.md)\n```\n\n"
            "[real](missing-real.md)\n",
            encoding="utf-8",
        )
        missing = gate.missing_local_links(root)
        assert len(missing) == 1, missing
        assert missing[0][0].as_posix().endswith("docs/a.md")
        assert missing[0][1] == "missing-real.md"


def test_relative_link_resolves_from_the_document_directory() -> None:
    gate = _docs_gate()
    with tempfile.TemporaryDirectory() as directory:
        root = pathlib.Path(directory)
        docs = root / "docs"
        docs.mkdir()
        (docs / "a.md").write_text("[capture](offline-capture.md)\n", encoding="utf-8")
        (docs / "offline-capture.md").write_text("# Capture\n", encoding="utf-8")
        assert gate.missing_local_links(root) == []


def test_stale_linux_and_metric_claims_are_rejected() -> None:
    gate = _docs_gate()
    with tempfile.TemporaryDirectory() as directory:
        root = pathlib.Path(directory)
        (root / "README.md").write_text(
            "当前候选尚未完成目标 Linux 的精确字节复验\n"
            "Windows release_ui：43/43；fast 17/17；包 414 个文件、339 个改动文件、414/414。\n",
            encoding="utf-8",
        )
        stale = gate.stale_claims(root)
        joined = "\n".join(item[1] for item in stale)
        assert "尚未完成目标 Linux" in joined, stale
        assert "43/43" in joined and "17/17" in joined and "414/414" in joined, stale


def test_release_evidence_must_match_current_source_digest() -> None:
    gate = _docs_gate()
    with tempfile.TemporaryDirectory() as directory:
        base = pathlib.Path(directory)
        root = base / "source"
        root.mkdir()
        (root / "module.py").write_text("value = 1\n", encoding="utf-8")
        evidence = base / "candidate-release-evidence.json"
        evidence.write_text(json.dumps({"source_sha256": "0" * 64}), encoding="utf-8")
        errors = gate.audit_evidence_digest(root, evidence)
        assert errors, "a stale release evidence digest must fail"
        evidence.write_text(json.dumps({"source_sha256": source_digest(root)}), encoding="utf-8")
        assert gate.audit_evidence_digest(root, evidence) == []


def test_architecture_code_paths_must_exist() -> None:
    gate = _docs_gate()
    with tempfile.TemporaryDirectory() as directory:
        root = pathlib.Path(directory)
        docs = root / "docs"
        docs.mkdir()
        (docs / "architecture.md").write_text(
            "# Architecture\n\n| 层 | 代码 |\n|---|---|\n| UI | `playtest/ui.py` |\n",
            encoding="utf-8",
        )
        errors = gate.audit_architecture(root)
        assert any("playtest/ui.py" in error for error in errors), errors


def test_handnote_length_and_required_disclosures() -> None:
    text = (ROOT / "docs" / "handnote.md").read_text(encoding="utf-8")
    han_chars = len(re.findall(r"[\u4e00-\u9fff]", text))
    assert 1500 <= han_chars <= 2500, f"handnote has {han_chars} Han characters"
    required = (
        "## 失败与修复",
        "默认 seccomp 臂：rc=1",
        "不宣称默认臂通过",
        "不冒领",
        "公开创空间是否已部署当前候选",
    )
    missing = [marker for marker in required if marker not in text]
    assert missing == [], f"handnote missing disclosures: {missing}"


def test_candidate_docs_and_community_files_pass() -> None:
    gate = _docs_gate()
    errors = gate.audit_docs(ROOT)
    assert errors == [], errors


def test_docs_cli_runs_from_repository_root() -> None:
    result = subprocess.run(
        [sys.executable, "-B", str(ROOT / "tools" / "check_docs.py"), "--help"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


def main() -> int:
    tests = (
        test_code_examples_do_not_count_as_markdown_links,
        test_relative_link_resolves_from_the_document_directory,
        test_stale_linux_and_metric_claims_are_rejected,
        test_release_evidence_must_match_current_source_digest,
        test_architecture_code_paths_must_exist,
        test_handnote_length_and_required_disclosures,
        test_candidate_docs_and_community_files_pass,
        test_docs_cli_runs_from_repository_root,
    )
    failed = 0
    for test in tests:
        try:
            test()
        except Exception as exc:
            failed += 1
            print(f"FAIL {test.__name__}: {type(exc).__name__}: {exc}")
        else:
            print(f"PASS {test.__name__}")
    print(f"m17_docs: {'PASS' if not failed else 'FAIL'} {len(tests) - failed}/{len(tests)}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
