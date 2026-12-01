"""固定三样本、单次尝试的模型修复评测。

模型配置先于浏览器检查；全部基线通过 preflight 后才进入修复。
单个补丁或运行失败保留在分母里，不中断整批，也不记录端点错误原文。
"""
from __future__ import annotations

import hashlib
import json
import os
import pathlib
import re
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any
from urllib.error import HTTPError

from benchmark.run import CONTROL_BY_KIND, ROOT, url_for
from playtest.agent import POLICIES, run_episode
from playtest.env import shutdown_browser
from playtest.fixer import FixResult, LLMProposer, PatchRejected, fix
from playtest.llm import LLMClient
from playtest.trace import save_pack

SCHEMA = "playtest-fix-benchmark/2"
MAX_REVISIONS = 2
REPORT_PATH = ROOT / "out" / "fix-benchmark.json"
PACK_DIR = ROOT / "out" / "fix-benchmark" / "packs"
OUTCOMES = (
    "success", "defect_remains", "regression_defect", "regression_error",
    "no_patch", "invalid_patch", "model_error", "unexpected_error", "inconclusive",
)
_HTTP_STATUS = re.compile(r"^HTTP(?:Error)?\s+(\d{3})(?::|\s|$)")


@dataclass(frozen=True)
class FixSample:
    sample_id: str
    game: str
    query: str
    seed: int
    expected_kind: str
    policy: str


SUITE: tuple[FixSample, ...] = (
    FixSample("blocky-unwinnable", "blocky-jump", "?maxgap=6", 20261105, "unwinnable", "oracle"),
    FixSample("maze-softlock", "maze-exit", "?plant=keywall", 20261105, "softlock", "oracle"),
    FixSample("clicker-deadend", "clicker-quest", "?plant=deadend", 20261105, "ui_dead_end", "sweep"),
)


def suite_sha256() -> str:
    payload = json.dumps(
        [asdict(s) for s in SUITE], ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _classify_data(data: dict[str, Any]) -> str:
    if data.get("ok"):
        return "success"
    if data.get("defect_check") == "inconclusive":
        return "inconclusive"
    if data.get("defect_after"):
        return "defect_remains"
    regression = data.get("regression") or {}
    if regression.get("defects"):
        return "regression_defect"
    if regression.get("errors"):
        return "regression_error"
    return "no_patch" if not data.get("patch") else "unexpected_error"


def classify_outcome(result: FixResult) -> str:
    return _classify_data(result.to_json())


def classify_attempt(attempt: dict[str, Any]) -> str:
    if attempt.get("error_code"):
        return "invalid_patch"
    data = attempt.get("result")
    if not isinstance(data, dict):
        return "unexpected_error"
    outcome = _classify_data(data)
    if outcome == "no_patch" and (attempt.get("cost") or {}).get("failures"):
        return "model_error"
    return outcome


def safe_error(exc: BaseException) -> str:
    if isinstance(exc, HTTPError):
        return f"HTTP {exc.code}"
    return type(exc).__name__


def _safe_client_error(last_error: str) -> str:
    match = _HTTP_STATUS.match(last_error)
    return f"HTTP {match.group(1)}" if match else "LLMClient"


def _cost(stat: Any) -> dict[str, Any]:
    return {**stat.as_dict(), "total_ms": stat.total_ms}


def stat_delta(before: dict, after: dict) -> dict:
    return {
        "calls": after["calls"] - before["calls"],
        "failures": after["failures"] - before["failures"],
        "prompt_tokens": after["prompt_tokens"] - before["prompt_tokens"],
        "completion_tokens": after["completion_tokens"] - before["completion_tokens"],
        "total_ms": after["total_ms"] - before["total_ms"],
    }


def summarize(rows: list[dict]) -> dict:
    counts = dict.fromkeys(OUTCOMES, 0)
    for row in rows:
        counts[row["outcome"]] += 1
    total = len(rows)

    def average(field: str) -> float | None:
        return sum(row.get("cost", {}).get(field, 0) for row in rows) / total if total else None

    first_successes = sum(
        1 for row in rows
        if row.get("first_attempt_outcome", row["outcome"]) == "success"
    )
    attempt_counts = [len(row.get("attempts") or [1]) for row in rows]
    recovered = sum(
        1 for row in rows
        if row.get("first_attempt_outcome", row["outcome"]) != "success"
        and row["outcome"] == "success"
    )
    return {
        "total": total,
        "successes": counts["success"],
        "outcome_counts": counts,
        "attempts_per_sample": sum(attempt_counts) / total if total else None,
        "single_attempt_success_rate": first_successes / total if total else None,
        "repaired_success_rate": counts["success"] / total if total else None,
        "revision_recovered_count": recovered,
        "average_calls_per_sample": average("calls"),
        "average_prompt_tokens_per_sample": average("prompt_tokens"),
        "average_completion_tokens_per_sample": average("completion_tokens"),
        "average_total_ms_per_sample": average("total_ms"),
    }


def preflight(samples: list[dict]) -> list[str]:
    problems: list[str] = []
    fixed_by_id = {s.sample_id: s for s in SUITE}
    seen: set[str] = set()
    for row in samples:
        sample_id = row.get("sample_id")
        if sample_id in seen:
            problems.append(f"{sample_id}: duplicate baseline sample")
            continue
        if sample_id not in fixed_by_id:
            problems.append(f"{sample_id}: baseline sample is not in SUITE")
            continue
        seen.add(sample_id)
        fixed = fixed_by_id[sample_id]
        expected_kind = row.get("expected_kind")
        if not isinstance(expected_kind, str):
            problems.append(f"{sample_id}: expected_kind must be a string")
            continue
        if expected_kind != fixed.expected_kind:
            problems.append(f"{sample_id}: expected_kind does not match SUITE")
        if row.get("policy") != CONTROL_BY_KIND.get(expected_kind):
            problems.append(f"{sample_id}: policy does not match CONTROL_BY_KIND")
        if row.get("seed") != fixed.seed:
            problems.append(f"{sample_id}: seed does not match SUITE")
        if row.get("query") != fixed.query:
            problems.append(f"{sample_id}: query does not match SUITE")
        if row.get("error") is not None:
            problems.append(f"{sample_id}: baseline episode has an error")
        if row.get("defect_kind") != expected_kind:
            problems.append(f"{sample_id}: defect_kind does not match expected_kind")
        if not isinstance(row.get("pack"), dict):
            problems.append(f"{sample_id}: baseline pack must be a dict")
    for sample in SUITE:
        if sample.sample_id not in seen:
            problems.append(f"{sample.sample_id}: missing baseline sample")
    return problems


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _base_report(client: Any, started_at: str) -> dict[str, Any]:
    cfg = client.cfg
    summary = summarize([])
    summary.pop("single_attempt_success_rate")
    return {
        "schema": SCHEMA,
        "status": "not_run",
        "started_at": started_at,
        "finished_at": _now(),
        "suite_sha256": suite_sha256(),
        "model": cfg.model,
        "temperature": cfg.temperature,
        "max_tokens": cfg.max_tokens,
        "timeout_s": cfg.timeout_s,
        "prompt_version": LLMProposer.PROMPT_VERSION,
        "max_revisions": MAX_REVISIONS,
        "preflight": [],
        "samples": [],
        "summary": summary,
    }


def _write_report(report: dict[str, Any]) -> None:
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    if REPORT_PATH.exists():
        previous = REPORT_PATH.read_bytes()
        history = REPORT_PATH.parent / "history"
        history.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256(previous).hexdigest()[:16]
        archive = history / f"fix-benchmark-{digest}.json"
        if not archive.exists():
            archive.write_bytes(previous)
    REPORT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")


def _relative_path(path: pathlib.Path) -> str:
    return pathlib.Path(os.path.relpath(path, ROOT)).as_posix()


def _result_json(result: FixResult, client: Any) -> dict[str, Any]:
    data = result.to_json()
    raw_error = client.stat.last_error
    if raw_error:
        safe = _safe_client_error(raw_error)
        data["notes"] = [safe if raw_error in str(note) else note for note in data["notes"]]
    return data


def _model_failed(before: dict, after: dict) -> bool:
    return after["failures"] > before["failures"] or bool(after.get("last_error"))


def run_batch(client_factory=LLMClient, proposer_factory=LLMProposer) -> tuple[int, dict]:
    started_at = _now()
    first_client = client_factory()
    if not first_client.cfg.available():
        report = _base_report(first_client, started_at)
        report["not_run_reason"] = "model_config_unavailable"
        _write_report(report)
        return 2, report
    if not SUITE:
        report = _base_report(first_client, started_at)
        report["not_run_reason"] = "empty_suite"
        _write_report(report)
        return 2, report

    baselines: list[dict[str, Any]] = []
    for sample in SUITE:
        row = {
            **asdict(sample), "error": None, "defect_kind": None, "pack": None,
        }
        try:
            episode = run_episode(
                url_for(sample.game, sample.query), sample.seed,
                POLICIES[sample.policy](seed=sample.seed), max_steps=120,
            )
            row.update({
                "error": episode.error,
                "defect_kind": (episode.defect or {}).get("kind"),
                "pack": episode.pack,
            })
        except Exception as exc:  # noqa: BLE001 - 坏基线必须整批拒绝，不能越过 preflight
            row["error"] = safe_error(exc)
        baselines.append(row)

    problems = preflight(baselines)
    if problems:
        report = _base_report(first_client, started_at)
        report["not_run_reason"] = "baseline_preflight_failed"
        report["preflight"] = problems
        _write_report(report)
        return 2, report

    rows: list[dict[str, Any]] = []
    for index, (sample, baseline) in enumerate(zip(SUITE, baselines)):
        client = first_client if index == 0 else client_factory()
        proposer = proposer_factory(client)
        before = _cost(client.stat)
        value: FixResult | None = None
        exc: Exception | None = None
        try:
            value = fix(
                ROOT / "games" / sample.game, baseline["pack"], proposer,
                PACK_DIR.parent / "work" / sample.sample_id,
                regression_seeds=[sample.seed + i for i in range(1, 6)],
                max_revisions=MAX_REVISIONS,
            )
        except (ValueError, FileNotFoundError) as caught:
            exc = caught
        except Exception as caught:  # noqa: BLE001 - 保留坏样本并继续其余样本
            exc = caught
        after = _cost(client.stat)
        cost = stat_delta(before, after)
        model_failed = _model_failed(before, after)
        error = None
        error_code = None

        if exc is not None:
            if isinstance(exc, (ValueError, FileNotFoundError)):
                outcome = "invalid_patch"
                error = safe_error(exc)
                error_code = exc.code if isinstance(exc, PatchRejected) else "patch_rejected"
            elif model_failed:
                outcome = "model_error"
                error = _safe_client_error(after.get("last_error", ""))
            else:
                outcome = "unexpected_error"
                error = safe_error(exc)
        else:
            outcome = classify_outcome(value)
            if outcome == "no_patch" and model_failed:
                outcome = "model_error"
                error = _safe_client_error(after.get("last_error", ""))

        if value is not None:
            attempts = [attempt.to_json() for attempt in getattr(value, "attempts", [])]
            if not attempts:
                attempts = [{
                    "attempt": 1,
                    "result": _result_json(value, client),
                    "error_code": None,
                    "cost": cost,
                }]
        else:
            attempts = [attempt.to_json() for attempt in getattr(exc, "attempts", [])]
            if not attempts:
                attempts = [{
                    "attempt": 1,
                    "result": None,
                    "error_code": error_code,
                    "cost": cost,
                }]
        first_attempt_outcome = classify_attempt(attempts[0])
        if model_failed and first_attempt_outcome in ("no_patch", "unexpected_error"):
            first_attempt_outcome = "model_error"

        pack_path = save_pack(baseline["pack"], PACK_DIR / f"{sample.sample_id}.json")
        rows.append({
            "sample_id": sample.sample_id,
            "game": sample.game,
            "query": sample.query,
            "seed": sample.seed,
            "regression_seeds": [sample.seed + i for i in range(1, 6)],
            "outcome": outcome,
            "first_attempt_outcome": first_attempt_outcome,
            "attempts": attempts,
            "cost": cost,
            "error": error,
            "error_code": error_code,
            "result": _result_json(value, client) if value is not None else None,
            "baseline": {
                "defect_kind": baseline["defect_kind"],
                "pack_path": _relative_path(pack_path),
                "pack_sha256": hashlib.sha256(pack_path.read_bytes()).hexdigest(),
            },
        })
        print(f"{sample.sample_id}: {outcome}")

    summary = summarize(rows)
    report = _base_report(client, started_at)
    report.update({
        "status": "completed",
        "finished_at": _now(),
        "samples": rows,
        "summary": summary,
    })
    _write_report(report)
    print(f"single_attempt_success_rate: {summary['single_attempt_success_rate']}")
    print(f"repaired_success_rate: {summary['successes']}/{summary['total']}")
    return 0, report


def main(argv: list[str] | None = None) -> int:
    rc, report = run_batch()
    if rc == 2:
        print(f"not_run: {report['not_run_reason']}")
        for problem in report["preflight"]:
            print(f"preflight: {problem}")
    return rc


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    finally:
        shutdown_browser()
