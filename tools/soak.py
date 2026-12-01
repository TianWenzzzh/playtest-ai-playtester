"""串行重复 full 认证；任一失败立即停止，证据全部写在源树外。"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys
from datetime import datetime, timezone
from typing import Callable

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools import certify

Certifier = Callable[..., tuple[int, dict]]


def _certify(root: pathlib.Path, tier: str, **kwargs) -> tuple[int, dict]:
    return certify.certify(root, tier, **kwargs)


def _write_summary(evidence_dir: pathlib.Path, report: dict) -> None:
    evidence_dir.mkdir(parents=True, exist_ok=True)
    temporary = evidence_dir / "summary.json.tmp"
    temporary.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    temporary.replace(evidence_dir / "summary.json")
    (evidence_dir / "soak.rc").write_text(f"{report.get('rc', 0 if report['ok'] else 1)}\n", encoding="utf-8")


def run_soak(
    root: pathlib.Path,
    runs: int = 3,
    evidence_dir: pathlib.Path | None = None,
    certifier: Certifier = _certify,
) -> tuple[int, dict]:
    started = datetime.now(timezone.utc)
    root = root.resolve()
    evidence_dir = (
        evidence_dir or root.parent / "raw" / "sprint-1126" / f"soak-{started.strftime('%Y%m%d-%H%M%S')}"
    ).resolve()
    report: dict = {
        "schema": "playtest-soak/1",
        "started_at": started.isoformat(),
        "source_root": str(root),
        "evidence_root": str(evidence_dir),
        "requested_runs": runs,
        "completed_runs": 0,
        "runs": [],
        "ok": False,
    }
    if evidence_dir.exists() and (not evidence_dir.is_dir() or any(evidence_dir.iterdir())):
        report["rc"] = 2
        report["error"] = "evidence directory must be empty"
        report["finished_at"] = datetime.now(timezone.utc).isoformat()
        return 2, report
    if isinstance(runs, bool) or not isinstance(runs, int) or runs < 1:
        report["rc"] = 2
        report["error"] = "runs must be a positive integer"
        report["finished_at"] = datetime.now(timezone.utc).isoformat()
        _write_summary(evidence_dir, report)
        return 2, report

    first_digest: str | None = None
    rc = 0
    for attempt in range(1, runs + 1):
        run_evidence = evidence_dir / f"run-{attempt:02d}"
        try:
            run_rc, run_report = certifier(root, "full", evidence_root=run_evidence)
        except Exception as exc:
            run_rc, run_report = 1, {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        digest = run_report.get("source", {}).get("sha256")
        row = {
            "attempt": attempt,
            "rc": run_rc,
            "ok": run_rc == 0 and run_report.get("ok") is True,
            "source_sha256": digest,
            "evidence_root": str(run_evidence),
        }
        if run_report.get("error"):
            row["error"] = run_report["error"]
        report["runs"].append(row)
        if not row["ok"]:
            rc = 1
            report["error"] = f"full run {attempt} failed with rc={run_rc}"
            break
        if not digest:
            rc = 1
            report["error"] = f"full run {attempt} has no source digest"
            break
        if first_digest is None:
            first_digest = digest
        elif digest != first_digest:
            rc = 1
            report["error"] = f"source digest changed between full runs: {first_digest} -> {digest}"
            break

    report["completed_runs"] = len(report["runs"])
    report["ok"] = rc == 0 and len(report["runs"]) == runs
    report["rc"] = rc
    report["finished_at"] = datetime.now(timezone.utc).isoformat()
    _write_summary(evidence_dir, report)
    return rc, report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run serial full-certification soak")
    parser.add_argument("root", nargs="?", type=pathlib.Path, default=ROOT)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--evidence", type=pathlib.Path)
    args = parser.parse_args(argv)
    rc, report = run_soak(args.root, args.runs, args.evidence)
    print(f"soak: {'PASS' if report['ok'] else 'FAIL'} rc={rc} runs={report['completed_runs']}/{args.runs}")
    print(f"evidence={report['evidence_root']}")
    if report.get("error"):
        print(report["error"], file=sys.stderr)
    return rc


if __name__ == "__main__":
    sys.exit(main())
