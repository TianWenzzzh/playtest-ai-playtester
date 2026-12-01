"""串行 full soak 与仓外认证证据的红绿回归。"""
from __future__ import annotations

import json
import pathlib
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools import certify


def _soak_tool():
    try:
        from tools import soak
    except ImportError:
        raise AssertionError("soak runner is not implemented") from None
    return soak


def _fake_ok(step, root, log_path):
    log_path.write_text(f"PASS {step.name}\nRC=0\n", encoding="utf-8")
    return 0


def test_certification_can_write_all_evidence_outside_source_tree() -> None:
    with tempfile.TemporaryDirectory() as directory:
        base = pathlib.Path(directory)
        root = base / "source"
        root.mkdir()
        (root / "module.py").write_text("value = 1\n", encoding="utf-8")
        evidence = base / "external-evidence"
        rc, report = certify.certify(root, "fast", runner=_fake_ok, evidence_root=evidence)
        latest = json.loads((evidence / "latest.json").read_text(encoding="utf-8"))
        assert rc == 0 and latest["ok"] is True
        assert not (root / "evidence").exists()
        assert latest["evidence_root"] == str(evidence.resolve())
        assert all(pathlib.Path(step["log"]).is_file() for step in latest["steps"])


def test_soak_stops_immediately_when_second_full_run_fails() -> None:
    tool = _soak_tool()
    with tempfile.TemporaryDirectory() as directory:
        base = pathlib.Path(directory)
        root = base / "source"
        root.mkdir()
        (root / "module.py").write_text("value = 1\n", encoding="utf-8")
        calls: list[int] = []

        def certifier(root, tier, **kwargs):
            calls.append(len(calls) + 1)
            ok = len(calls) != 2
            return (0 if ok else 1), {"ok": ok, "source": {"sha256": "a" * 64}}

        rc, report = tool.run_soak(root, 3, base / "soak", certifier=certifier)
        assert rc == 1 and report["ok"] is False
        assert calls == [1, 2], calls
        assert len(report["runs"]) == 2
        assert not (base / "soak" / "run-03").exists()
        assert (base / "soak" / "soak.rc").read_text(encoding="utf-8").strip() == "1"


def test_zero_runs_cannot_produce_a_green_soak() -> None:
    tool = _soak_tool()
    with tempfile.TemporaryDirectory() as directory:
        base = pathlib.Path(directory)
        root = base / "source"
        root.mkdir()
        calls: list[int] = []

        def certifier(root, tier, **kwargs):
            calls.append(1)
            return 0, {"ok": True, "source": {"sha256": "a" * 64}}

        rc, report = tool.run_soak(root, 0, base / "soak", certifier=certifier)
        assert rc == 2 and report["ok"] is False
        assert calls == []
        assert report["runs"] == []
        assert report["completed_runs"] == 0
        assert (base / "soak" / "soak.rc").read_text(encoding="utf-8").strip() == "2"


def test_soak_cli_reports_invalid_run_count_without_crashing() -> None:
    with tempfile.TemporaryDirectory() as directory:
        base = pathlib.Path(directory)
        result = subprocess.run(
            [
                sys.executable,
                "-B",
                str(ROOT / "tools" / "soak.py"),
                str(base / "source"),
                "--runs",
                "0",
                "--evidence",
                str(base / "soak"),
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        assert result.returncode == 2, result.stderr
        assert "runs=0/0" in result.stdout
        assert "KeyError" not in result.stderr
        assert (base / "soak" / "soak.rc").read_text(encoding="utf-8").strip() == "2"


def test_soak_refuses_nonempty_evidence_without_overwriting_history() -> None:
    tool = _soak_tool()
    with tempfile.TemporaryDirectory() as directory:
        base = pathlib.Path(directory)
        root = base / "source"
        root.mkdir()
        evidence = base / "soak"
        evidence.mkdir()
        history = {
            "summary.json": b'{"historical": true}\n',
            "soak.rc": b"1\n",
            "other.txt": b"keep\n",
        }
        for name, content in history.items():
            (evidence / name).write_bytes(content)

        rc, report = tool.run_soak(root, 3, evidence)

        assert rc == 2 and report["ok"] is False
        assert {name: (evidence / name).read_bytes() for name in history} == history
        assert report["completed_runs"] == 0


def test_soak_rejects_a_zero_rc_report_that_is_not_ok() -> None:
    tool = _soak_tool()
    with tempfile.TemporaryDirectory() as directory:
        base = pathlib.Path(directory)
        root = base / "source"
        root.mkdir()
        rc, report = tool.run_soak(
            root,
            3,
            base / "soak",
            certifier=lambda root, tier, **kwargs: (0, {"ok": False, "source": {"sha256": "a" * 64}}),
        )
        assert rc == 1 and report["ok"] is False
        assert len(report["runs"]) == 1


def test_soak_rejects_source_drift_between_runs() -> None:
    tool = _soak_tool()
    with tempfile.TemporaryDirectory() as directory:
        base = pathlib.Path(directory)
        root = base / "source"
        root.mkdir()
        calls: list[int] = []

        def certifier(root, tier, **kwargs):
            calls.append(len(calls) + 1)
            digest = "a" * 64 if len(calls) == 1 else "b" * 64
            return 0, {"ok": True, "source": {"sha256": digest}}

        rc, report = tool.run_soak(root, 3, base / "soak", certifier=certifier)
        assert rc == 1 and report["ok"] is False
        assert calls == [1, 2]
        assert "source" in report["error"].lower()


def test_three_clean_full_runs_pass() -> None:
    tool = _soak_tool()
    with tempfile.TemporaryDirectory() as directory:
        base = pathlib.Path(directory)
        root = base / "source"
        root.mkdir()
        calls: list[int] = []

        def certifier(root, tier, **kwargs):
            calls.append(len(calls) + 1)
            return 0, {"ok": True, "source": {"sha256": "a" * 64}}

        rc, report = tool.run_soak(root, 3, base / "soak", certifier=certifier)
        assert rc == 0 and report["ok"] is True
        assert calls == [1, 2, 3]
        assert (base / "soak" / "soak.rc").read_text(encoding="utf-8").strip() == "0"


def test_soak_cli_runs_from_repository_root() -> None:
    result = subprocess.run(
        [sys.executable, "-B", str(ROOT / "tools" / "soak.py"), "--help"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


def test_certification_cli_accepts_external_evidence_root() -> None:
    with tempfile.TemporaryDirectory() as directory:
        evidence = pathlib.Path(directory) / "evidence"
        calls: list[tuple[str, pathlib.Path | None]] = []
        original = certify.certify

        def fake_certify(root, tier, **kwargs):
            calls.append((tier, kwargs.get("evidence_root")))
            return 0, {"ok": True, "steps": []}

        certify.certify = fake_certify
        try:
            rc = certify.main(["fast", "--evidence", str(evidence)])
        finally:
            certify.certify = original

        assert rc == 0
        assert calls == [("fast", evidence.resolve())]


def main() -> int:
    tests = (
        test_certification_can_write_all_evidence_outside_source_tree,
        test_certification_cli_accepts_external_evidence_root,
        test_soak_stops_immediately_when_second_full_run_fails,
        test_zero_runs_cannot_produce_a_green_soak,
        test_soak_cli_reports_invalid_run_count_without_crashing,
        test_soak_refuses_nonempty_evidence_without_overwriting_history,
        test_soak_rejects_a_zero_rc_report_that_is_not_ok,
        test_soak_rejects_source_drift_between_runs,
        test_three_clean_full_runs_pass,
        test_soak_cli_runs_from_repository_root,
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
    print(f"m18_soak: {'PASS' if not failed else 'FAIL'} {len(tests) - failed}/{len(tests)}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
