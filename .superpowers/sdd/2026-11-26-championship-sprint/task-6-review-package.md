# Task 6 独立评审包
## 范围与基线
- 基线：Task 6 开始前 `playtest/fixer.py` 快照；两个新文件当时不存在。HEAD `157941ec35d525adea1d2d53ce5e4485492567e2`。
- 未 commit/push/deploy/publish；未访问模型端点；未读取凭据。
## 当前文件 SHA-256
- `playtest/fixer.py`: `0497e918404a23ad28c318f11ffa38218a6eaecc68a70a2295dd1cc13134b8bf`; before `4f661b2225a9f533a38a46f609966afbcf4e2b54824999078045e5eb20d9abbe`- `benchmark/fixes.py`: `63fc6eb6ac32bed045aab1cbec870bf26801c69ec744d11ce59f18bd33e9e816`; before `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855`- `tests/m12_fix_benchmark.py`: `29b698147c61354f7aaf9bb1f9bea84bfbb7b5aae9bb06f4b506a21ab1a57aac`; before `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855`
## Task 6 完整增量 diff
### playtest/fixer.py

```diff
--- a/playtest/fixer.py
+++ b/playtest/fixer.py
@@ -60,6 +60,7 @@
     """
 
     name = "llm"
+    PROMPT_VERSION = "fix-proposer/1"
 
     def __init__(self, client: Any = None, max_diff_chars: int = 1200) -> None:
         from .llm import LLMClient
```
### benchmark/fixes.py

```diff
--- /dev/null
+++ b/benchmark/fixes.py
@@ -0,0 +1,327 @@
+"""固定三样本、单次尝试的模型修复评测。
+
+模型配置先于浏览器检查；全部基线通过 preflight 后才进入修复。
+单个补丁或运行失败保留在分母里，不中断整批，也不记录端点错误原文。
+"""
+from __future__ import annotations
+
+import hashlib
+import json
+import os
+import pathlib
+import re
+from dataclasses import asdict, dataclass
+from datetime import datetime, timezone
+from typing import Any
+from urllib.error import HTTPError
+
+from benchmark.run import CONTROL_BY_KIND, ROOT, url_for
+from playtest.agent import POLICIES, run_episode
+from playtest.env import shutdown_browser
+from playtest.fixer import LLMProposer, FixResult, fix
+from playtest.llm import LLMClient
+from playtest.trace import save_pack
+
+SCHEMA = "playtest-fix-benchmark/1"
+REPORT_PATH = ROOT / "out" / "fix-benchmark.json"
+PACK_DIR = ROOT / "out" / "fix-benchmark" / "packs"
+OUTCOMES = (
+    "success", "defect_remains", "regression_defect", "regression_error",
+    "no_patch", "invalid_patch", "model_error", "unexpected_error",
+)
+_HTTP_STATUS = re.compile(r"^HTTP(?:Error)?\s+(\d{3})(?::|\s|$)")
+
+
+@dataclass(frozen=True)
+class FixSample:
+    sample_id: str
+    game: str
+    query: str
+    seed: int
+    expected_kind: str
+    policy: str
+
+
+SUITE: tuple[FixSample, ...] = (
+    FixSample("blocky-unwinnable", "blocky-jump", "?maxgap=6", 20261105, "unwinnable", "oracle"),
+    FixSample("maze-softlock", "maze-exit", "?plant=keywall", 20261105, "softlock", "oracle"),
+    FixSample("clicker-deadend", "clicker-quest", "?plant=deadend", 20261105, "ui_dead_end", "sweep"),
+)
+
+
+def suite_sha256() -> str:
+    payload = json.dumps(
+        [asdict(s) for s in SUITE], ensure_ascii=False, sort_keys=True, separators=(",", ":"),
+    ).encode("utf-8")
+    return hashlib.sha256(payload).hexdigest()
+
+
+def classify_outcome(result: FixResult) -> str:
+    if result.ok:
+        return "success"
+    if result.defect_after:
+        return "defect_remains"
+    if result.regression.get("defects"):
+        return "regression_defect"
+    if result.regression.get("errors"):
+        return "regression_error"
+    return "no_patch" if not result.patch else "unexpected_error"
+
+
+def safe_error(exc: BaseException) -> str:
+    if isinstance(exc, HTTPError):
+        return f"HTTP {exc.code}"
+    return type(exc).__name__
+
+
+def _safe_client_error(last_error: str) -> str:
+    match = _HTTP_STATUS.match(last_error)
+    return f"HTTP {match.group(1)}" if match else "LLMClient"
+
+
+def _cost(stat: Any) -> dict[str, Any]:
+    return {**stat.as_dict(), "total_ms": stat.total_ms}
+
+
+def stat_delta(before: dict, after: dict) -> dict:
+    return {
+        "calls": after["calls"] - before["calls"],
+        "failures": after["failures"] - before["failures"],
+        "prompt_tokens": after["prompt_tokens"] - before["prompt_tokens"],
+        "completion_tokens": after["completion_tokens"] - before["completion_tokens"],
+        "total_ms": after["total_ms"] - before["total_ms"],
+    }
+
+
+def summarize(rows: list[dict]) -> dict:
+    counts = dict.fromkeys(OUTCOMES, 0)
+    for row in rows:
+        counts[row["outcome"]] += 1
+    total = len(rows)
+
+    def average(field: str) -> float | None:
+        return sum(row.get("cost", {}).get(field, 0) for row in rows) / total if total else None
+
+    return {
+        "total": total,
+        "successes": counts["success"],
+        "outcome_counts": counts,
+        "attempts_per_sample": 1,
+        "single_attempt_success_rate": counts["success"] / total if total else None,
+        "average_calls_per_sample": average("calls"),
+        "average_prompt_tokens_per_sample": average("prompt_tokens"),
+        "average_completion_tokens_per_sample": average("completion_tokens"),
+        "average_total_ms_per_sample": average("total_ms"),
+    }
+
+
+def preflight(samples: list[dict]) -> list[str]:
+    problems: list[str] = []
+    fixed_by_id = {s.sample_id: s for s in SUITE}
+    seen: set[str] = set()
+    for row in samples:
+        sample_id = row.get("sample_id")
+        if sample_id in seen:
+            problems.append(f"{sample_id}: duplicate baseline sample")
+            continue
+        if sample_id not in fixed_by_id:
+            problems.append(f"{sample_id}: baseline sample is not in SUITE")
+            continue
+        seen.add(sample_id)
+        fixed = fixed_by_id[sample_id]
+        expected_kind = row.get("expected_kind")
+        if not isinstance(expected_kind, str):
+            problems.append(f"{sample_id}: expected_kind must be a string")
+            continue
+        if expected_kind != fixed.expected_kind:
+            problems.append(f"{sample_id}: expected_kind does not match SUITE")
+        if row.get("policy") != CONTROL_BY_KIND.get(expected_kind):
+            problems.append(f"{sample_id}: policy does not match CONTROL_BY_KIND")
+        if row.get("seed") != fixed.seed:
+            problems.append(f"{sample_id}: seed does not match SUITE")
+        if row.get("query") != fixed.query:
+            problems.append(f"{sample_id}: query does not match SUITE")
+        if row.get("error") is not None:
+            problems.append(f"{sample_id}: baseline episode has an error")
+        if row.get("defect_kind") != expected_kind:
+            problems.append(f"{sample_id}: defect_kind does not match expected_kind")
+        if not isinstance(row.get("pack"), dict):
+            problems.append(f"{sample_id}: baseline pack must be a dict")
+    for sample in SUITE:
+        if sample.sample_id not in seen:
+            problems.append(f"{sample.sample_id}: missing baseline sample")
+    return problems
+
+
+def _now() -> str:
+    return datetime.now(timezone.utc).isoformat()
+
+
+def _base_report(client: Any, started_at: str) -> dict[str, Any]:
+    cfg = client.cfg
+    summary = summarize([])
+    summary.pop("single_attempt_success_rate")
+    return {
+        "schema": SCHEMA,
+        "status": "not_run",
+        "started_at": started_at,
+        "finished_at": _now(),
+        "suite_sha256": suite_sha256(),
+        "model": cfg.model,
+        "temperature": cfg.temperature,
+        "max_tokens": cfg.max_tokens,
+        "timeout_s": cfg.timeout_s,
+        "prompt_version": LLMProposer.PROMPT_VERSION,
+        "preflight": [],
+        "samples": [],
+        "summary": summary,
+    }
+
+
+def _write_report(report: dict[str, Any]) -> None:
+    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
+    REPORT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
+
+
+def _relative_path(path: pathlib.Path) -> str:
+    return pathlib.Path(os.path.relpath(path, ROOT)).as_posix()
+
+
+def _result_json(result: FixResult, client: Any) -> dict[str, Any]:
+    data = result.to_json()
+    raw_error = client.stat.last_error
+    if raw_error:
+        safe = _safe_client_error(raw_error)
+        data["notes"] = [safe if raw_error in str(note) else note for note in data["notes"]]
+    return data
+
+
+def _model_failed(before: dict, after: dict) -> bool:
+    return after["failures"] > before["failures"] or bool(after.get("last_error"))
+
+
+def run_batch(client_factory=LLMClient, proposer_factory=LLMProposer) -> tuple[int, dict]:
+    started_at = _now()
+    first_client = client_factory()
+    if not first_client.cfg.available():
+        report = _base_report(first_client, started_at)
+        report["not_run_reason"] = "model_config_unavailable"
+        _write_report(report)
+        return 2, report
+    if not SUITE:
+        report = _base_report(first_client, started_at)
+        report["not_run_reason"] = "empty_suite"
+        _write_report(report)
+        return 2, report
+
+    baselines: list[dict[str, Any]] = []
+    for sample in SUITE:
+        row = {
+            **asdict(sample), "error": None, "defect_kind": None, "pack": None,
+        }
+        try:
+            episode = run_episode(
+                url_for(sample.game, sample.query), sample.seed,
+                POLICIES[sample.policy](seed=sample.seed), max_steps=120,
+            )
+            row.update({
+                "error": episode.error,
+                "defect_kind": (episode.defect or {}).get("kind"),
+                "pack": episode.pack,
+            })
+        except Exception as exc:  # noqa: BLE001 - 坏基线必须整批拒绝，不能越过 preflight
+            row["error"] = safe_error(exc)
+        baselines.append(row)
+
+    problems = preflight(baselines)
+    if problems:
+        report = _base_report(first_client, started_at)
+        report["not_run_reason"] = "baseline_preflight_failed"
+        report["preflight"] = problems
+        _write_report(report)
+        return 2, report
+
+    rows: list[dict[str, Any]] = []
+    for index, (sample, baseline) in enumerate(zip(SUITE, baselines)):
+        client = first_client if index == 0 else client_factory()
+        proposer = proposer_factory(client)
+        before = _cost(client.stat)
+        value: FixResult | None = None
+        exc: Exception | None = None
+        try:
+            value = fix(
+                ROOT / "games" / sample.game, baseline["pack"], proposer,
+                PACK_DIR.parent / "work" / sample.sample_id,
+                regression_seeds=[sample.seed + i for i in range(1, 6)],
+            )
+        except (ValueError, FileNotFoundError) as caught:
+            exc = caught
+        except Exception as caught:  # noqa: BLE001 - 保留坏样本并继续其余样本
+            exc = caught
+        after = _cost(client.stat)
+        cost = stat_delta(before, after)
+        model_failed = _model_failed(before, after)
+        error = None
+
+        if exc is not None:
+            if isinstance(exc, (ValueError, FileNotFoundError)):
+                outcome = "invalid_patch"
+                error = safe_error(exc)
+            elif model_failed:
+                outcome = "model_error"
+                error = _safe_client_error(after.get("last_error", ""))
+            else:
+                outcome = "unexpected_error"
+                error = safe_error(exc)
+        else:
+            outcome = classify_outcome(value)
+            if outcome == "no_patch" and model_failed:
+                outcome = "model_error"
+                error = _safe_client_error(after.get("last_error", ""))
+
+        pack_path = save_pack(baseline["pack"], PACK_DIR / f"{sample.sample_id}.json")
+        rows.append({
+            "sample_id": sample.sample_id,
+            "game": sample.game,
+            "query": sample.query,
+            "seed": sample.seed,
+            "regression_seeds": [sample.seed + i for i in range(1, 6)],
+            "outcome": outcome,
+            "cost": cost,
+            "error": error,
+            "result": _result_json(value, client) if value is not None else None,
+            "baseline": {
+                "defect_kind": baseline["defect_kind"],
+                "pack_path": _relative_path(pack_path),
+                "pack_sha256": hashlib.sha256(pack_path.read_bytes()).hexdigest(),
+            },
+        })
+        print(f"{sample.sample_id}: {outcome}")
+
+    summary = summarize(rows)
+    report = _base_report(client, started_at)
+    report.update({
+        "status": "completed",
+        "finished_at": _now(),
+        "samples": rows,
+        "summary": summary,
+    })
+    _write_report(report)
+    print(f"single_attempt_success_rate: {summary['successes']}/{summary['total']}")
+    return 0, report
+
+
+def main(argv: list[str] | None = None) -> int:
+    rc, report = run_batch()
+    if rc == 2:
+        print(f"not_run: {report['not_run_reason']}")
+        for problem in report["preflight"]:
+            print(f"preflight: {problem}")
+    return rc
+
+
+if __name__ == "__main__":
+    try:
+        raise SystemExit(main())
+    finally:
+        shutdown_browser()
```
### tests/m12_fix_benchmark.py

```diff
--- /dev/null
+++ b/tests/m12_fix_benchmark.py
@@ -0,0 +1,411 @@
+"""M12 固定批次修复评测：纯逻辑、fake 边界与安全负控，不启动浏览器或联网。"""
+from __future__ import annotations
+
+import hashlib
+import io
+import pathlib
+import sys
+import tempfile
+import unittest
+from contextlib import contextmanager, redirect_stdout
+from dataclasses import FrozenInstanceError, asdict
+from types import SimpleNamespace
+from unittest.mock import patch
+from urllib.error import HTTPError, URLError
+
+sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
+
+from benchmark import fixes
+from playtest.fixer import FixResult, LLMProposer
+from playtest.llm import CallStat
+
+EXPECTED_SUITE = [
+    {"sample_id": "blocky-unwinnable", "game": "blocky-jump", "query": "?maxgap=6",
+     "seed": 20261105, "expected_kind": "unwinnable", "policy": "oracle"},
+    {"sample_id": "maze-softlock", "game": "maze-exit", "query": "?plant=keywall",
+     "seed": 20261105, "expected_kind": "softlock", "policy": "oracle"},
+    {"sample_id": "clicker-deadend", "game": "clicker-quest", "query": "?plant=deadend",
+     "seed": 20261105, "expected_kind": "ui_dead_end", "policy": "sweep"},
+]
+EXPECTED_SUITE_SHA256 = "edb211f15b98c29098d454c0b1d61ee8d01453f75c704b71e496f35b5e5c0567"
+OUTCOMES = (
+    "success", "defect_remains", "regression_defect", "regression_error",
+    "no_patch", "invalid_patch", "model_error", "unexpected_error",
+)
+SECRET_BODY = "SYNTHETIC_PRIVATE_ERROR_BODY"
+
+
+def result(*, ok: bool = False, patch_data: dict | None = None,
+           after: dict | None = None, regression: dict | None = None,
+           notes: list[str] | None = None) -> FixResult:
+    return FixResult(
+        ok=ok, proposer="llm", patch=patch_data or {},
+        defect_before={"kind": "unwinnable"}, defect_after=after,
+        regression=regression or {}, notes=notes or [],
+    )
+
+
+def baseline(sample: fixes.FixSample) -> dict:
+    return {
+        **asdict(sample), "error": None, "defect_kind": sample.expected_kind,
+        "pack": {"defect": {"kind": sample.expected_kind},
+                 "initial_state": {"seed": sample.seed}},
+    }
+
+
+class FakeConfig:
+    def __init__(self, available: bool = True) -> None:
+        self._available = available
+        self.model = "fake-model"
+        self.temperature = 0.2
+        self.max_tokens = 400
+        self.timeout_s = 90.0
+
+    def available(self) -> bool:
+        return self._available
+
+
+class FakeClient:
+    instances: list["FakeClient"] = []
+
+    def __init__(self) -> None:
+        self.cfg = FakeConfig()
+        self.stat = CallStat(calls=10, total_ms=1000)
+        self.complete_calls = 0
+        self.instances.append(self)
+
+    def complete(self, *args, **kwargs):
+        self.complete_calls += 1
+        raise AssertionError("pure tests must not call a model endpoint")
+
+
+class FakeProposer:
+    def __init__(self, client: FakeClient) -> None:
+        self.client = client
+        self.name = "llm"
+
+
+@contextmanager
+def batch_paths():
+    with tempfile.TemporaryDirectory(prefix="task-6-m12-") as tmp:
+        root = pathlib.Path(tmp)
+        with patch.multiple(
+            fixes, ROOT=root,
+            REPORT_PATH=root / "out" / "fix-benchmark.json",
+            PACK_DIR=root / "out" / "fix-benchmark" / "packs",
+        ):
+            yield root
+
+
+def fake_episode(url: str, seed: int, policy, max_steps: int) -> SimpleNamespace:
+    sample = next(s for s in fixes.SUITE if fixes.url_for(s.game, s.query) == url)
+    return SimpleNamespace(
+        error=None, defect={"kind": sample.expected_kind},
+        pack={"defect": {"kind": sample.expected_kind},
+              "initial_state": {"seed": seed}},
+    )
+
+
+def successful_fix(game_dir, pack, proposer, workdir, regression_seeds=None):
+    stat = proposer.client.stat
+    stat.calls += 2
+    stat.failures += 0
+    stat.total_prompt_tokens += 30
+    stat.total_completion_tokens += 10
+    stat.total_ms += 450
+    return result(
+        ok=True,
+        patch_data={"path": "index.html", "old": "a", "new": "b", "explanation": "fake"},
+        regression={"seeds": len(regression_seeds or []), "defects": {}, "errors": 0},
+    )
+
+
+class ClassificationTests(unittest.TestCase):
+    def test_all_fix_result_branches_are_classified(self) -> None:
+        cases = [
+            (result(ok=True, after={"kind": "unwinnable"}), "success"),
+            (result(after={"kind": "unwinnable"}), "defect_remains"),
+            (result(regression={"defects": {"crash": 1}}), "regression_defect"),
+            (result(regression={"errors": 1}), "regression_error"),
+            (result(), "no_patch"),
+            (result(patch_data={"path": "index.html", "old": "a", "new": "b"}),
+             "unexpected_error"),
+        ]
+        for value, expected in cases:
+            with self.subTest(expected=expected):
+                self.assertEqual(fixes.classify_outcome(value), expected)
+
+    def test_denominator_includes_every_outcome_once(self) -> None:
+        summary = fixes.summarize([
+            {"outcome": "success"}, {"outcome": "no_patch"}, {"outcome": "invalid_patch"},
+        ])
+        self.assertEqual(summary["single_attempt_success_rate"], 1 / 3)
+        self.assertEqual(summary["total"], 3)
+        self.assertEqual(sum(summary["outcome_counts"].values()), 3)
+        self.assertEqual(summary["attempts_per_sample"], 1)
+        self.assertNotIn("average_rounds", summary)
+
+    def test_outcome_counts_always_include_eight_categories(self) -> None:
+        summary = fixes.summarize([{"outcome": "success"}])
+        self.assertEqual(tuple(summary["outcome_counts"]), OUTCOMES)
+        self.assertEqual(summary["outcome_counts"]["success"], 1)
+        self.assertEqual(summary["outcome_counts"]["model_error"], 0)
+
+    def test_empty_batch_has_no_success_rate(self) -> None:
+        summary = fixes.summarize([])
+        self.assertIsNone(summary["single_attempt_success_rate"])
+        self.assertEqual(summary["total"], 0)
+        self.assertEqual(sum(summary["outcome_counts"].values()), 0)
+        self.assertEqual(summary["attempts_per_sample"], 1)
+        self.assertNotIn("average_rounds", summary)
+
+    def test_cost_delta_and_average_use_delta_calls(self) -> None:
+        before = CallStat(calls=10, failures=3, total_ms=1000,
+                          total_prompt_tokens=100, total_completion_tokens=40)
+        after = CallStat(calls=13, failures=5, total_ms=1450,
+                         total_prompt_tokens=130, total_completion_tokens=50)
+        before_snapshot = {**before.as_dict(), "total_ms": before.total_ms}
+        after_snapshot = {**after.as_dict(), "total_ms": after.total_ms}
+        delta = fixes.stat_delta(before_snapshot, after_snapshot)
+        self.assertEqual(delta, {
+            "calls": 3, "failures": 2, "prompt_tokens": 30,
+            "completion_tokens": 10, "total_ms": 450,
+        })
+        summary = fixes.summarize([
+            {"outcome": "success", "cost": delta},
+            {"outcome": "no_patch", "cost": {**delta, "calls": 0}},
+            {"outcome": "invalid_patch", "cost": {**delta, "calls": 6}},
+        ])
+        self.assertEqual(summary["average_calls_per_sample"], 3)
+        self.assertEqual(summary["average_prompt_tokens_per_sample"], 30)
+        self.assertEqual(summary["average_completion_tokens_per_sample"], 10)
+        self.assertEqual(summary["average_total_ms_per_sample"], 450)
+
+
+class SuiteAndPreflightTests(unittest.TestCase):
+    def test_suite_is_frozen_ordered_and_hash_pinned(self) -> None:
+        self.assertIsInstance(fixes.SUITE, tuple)
+        self.assertEqual([asdict(s) for s in fixes.SUITE], EXPECTED_SUITE)
+        self.assertEqual(fixes.suite_sha256(), EXPECTED_SUITE_SHA256)
+        with self.assertRaises(FrozenInstanceError):
+            fixes.SUITE[0].seed = 1
+
+    def test_valid_baselines_pass_preflight(self) -> None:
+        self.assertEqual(fixes.preflight([baseline(s) for s in fixes.SUITE]), [])
+
+    def test_preflight_rejects_each_required_mismatch(self) -> None:
+        mutations = [
+            ("sample_id", "unknown"), ("error", "browser failed"),
+            ("defect_kind", "crash"), ("pack", None), ("policy", "random"),
+            ("seed", 20261106), ("query", "?plant=none"), ("expected_kind", "crash"),
+        ]
+        for field, value in mutations:
+            rows = [baseline(s) for s in fixes.SUITE]
+            rows[1][field] = value
+            with self.subTest(field=field):
+                problems = fixes.preflight(rows)
+                self.assertTrue(problems)
+                self.assertIn("maze-softlock", " ".join(problems))
+
+    def test_preflight_rejects_duplicate_and_missing_samples(self) -> None:
+        rows = [baseline(s) for s in fixes.SUITE]
+        rows[1]["sample_id"] = rows[0]["sample_id"]
+        problems = fixes.preflight(rows)
+        self.assertTrue(any("duplicate" in p.lower() for p in problems))
+        self.assertTrue(any("maze-softlock" in p and "missing" in p.lower() for p in problems))
+
+    def test_one_bad_baseline_prevents_every_proposer_call(self) -> None:
+        FakeClient.instances.clear()
+        proposer_calls = []
+
+        def proposer_factory(client):
+            proposer_calls.append(client)
+            return FakeProposer(client)
+
+        def bad_episode(url, seed, policy, max_steps):
+            episode = fake_episode(url, seed, policy, max_steps)
+            if "maze-exit" in url:
+                episode.defect = {"kind": "unwinnable"}
+            return episode
+
+        with batch_paths() as root, patch.object(fixes, "run_episode", bad_episode):
+            rc, report = fixes.run_batch(FakeClient, proposer_factory)
+        self.assertEqual(rc, 2)
+        self.assertEqual(report["status"], "not_run")
+        self.assertEqual(report["not_run_reason"], "baseline_preflight_failed")
+        self.assertTrue(report["preflight"])
+        self.assertEqual(proposer_calls, [])
+        self.assertNotIn("single_attempt_success_rate", report["summary"])
+        self.assertFalse((root / "out" / "fix-benchmark" / "packs").exists())
+
+
+class BatchTests(unittest.TestCase):
+    def setUp(self) -> None:
+        FakeClient.instances.clear()
+
+    def test_unavailable_model_writes_not_run_without_browser_or_calls(self) -> None:
+        def unavailable_client():
+            client = FakeClient()
+            client.cfg = FakeConfig(available=False)
+            client.stat = CallStat()
+            return client
+
+        with batch_paths() as root, \
+                patch.object(fixes, "run_episode", side_effect=AssertionError("browser started")), \
+                redirect_stdout(io.StringIO()):
+            rc, report = fixes.run_batch(unavailable_client, FakeProposer)
+            report_exists = (root / "out" / "fix-benchmark.json").is_file()
+        self.assertEqual(rc, 2)
+        self.assertEqual(report["status"], "not_run")
+        self.assertEqual(report["not_run_reason"], "model_config_unavailable")
+        self.assertNotIn("single_attempt_success_rate", report["summary"])
+        self.assertEqual(report["samples"], [])
+        self.assertEqual(FakeClient.instances[0].complete_calls, 0)
+        self.assertEqual(FakeClient.instances[0].stat.calls, 0)
+        self.assertTrue(report_exists)
+
+    def test_empty_suite_is_not_run_not_zero_percent(self) -> None:
+        with batch_paths(), patch.object(fixes, "SUITE", ()), \
+                patch.object(fixes, "run_episode", side_effect=AssertionError("browser started")), \
+                redirect_stdout(io.StringIO()):
+            rc, report = fixes.run_batch(FakeClient, FakeProposer)
+        self.assertEqual(rc, 2)
+        self.assertEqual(report["status"], "not_run")
+        self.assertEqual(report["not_run_reason"], "empty_suite")
+        self.assertNotIn("single_attempt_success_rate", report["summary"])
+
+    def test_completed_batch_uses_fresh_clients_delta_cost_and_pack_hashes(self) -> None:
+        events = []
+        fix_calls = []
+
+        def episode(url, seed, policy, max_steps):
+            events.append(("baseline", pathlib.Path(url.split("?")[0]).parent.name))
+            self.assertEqual(max_steps, 120)
+            self.assertEqual(policy.name, next(s.policy for s in fixes.SUITE
+                                               if fixes.url_for(s.game, s.query) == url))
+            return fake_episode(url, seed, policy, max_steps)
+
+        def fix_spy(game_dir, pack, proposer, workdir, regression_seeds=None):
+            events.append(("fix", game_dir.name))
+            fix_calls.append((proposer.client, list(regression_seeds or [])))
+            return successful_fix(game_dir, pack, proposer, workdir, regression_seeds)
+
+        stdout = io.StringIO()
+        with batch_paths() as root, patch.object(fixes, "run_episode", episode), \
+                patch.object(fixes, "fix", fix_spy), redirect_stdout(stdout):
+            rc, report = fixes.run_batch(FakeClient, FakeProposer)
+            pack_bytes = {
+                row["sample_id"]: (root / row["baseline"]["pack_path"]).read_bytes()
+                for row in report["samples"]
+            }
+            serialized = (root / "out" / "fix-benchmark.json").read_text(encoding="utf-8")
+        self.assertEqual(rc, 0)
+        self.assertEqual(report["schema"], "playtest-fix-benchmark/1")
+        self.assertEqual(report["status"], "completed")
+        self.assertEqual(report["suite_sha256"], EXPECTED_SUITE_SHA256)
+        self.assertEqual(report["prompt_version"], "fix-proposer/1")
+        self.assertEqual(report["model"], "fake-model")
+        self.assertEqual(report["temperature"], 0.2)
+        self.assertEqual(report["max_tokens"], 400)
+        self.assertEqual(report["timeout_s"], 90.0)
+        self.assertEqual(report["preflight"], [])
+        self.assertEqual([e[0] for e in events], ["baseline"] * 3 + ["fix"] * 3)
+        self.assertEqual(len({id(client) for client, _ in fix_calls}), 3)
+        self.assertIs(fix_calls[0][0], FakeClient.instances[0])
+        self.assertEqual(len(FakeClient.instances), 3)
+        for sample, row, (_, seeds) in zip(fixes.SUITE, report["samples"], fix_calls):
+            self.assertEqual(row["sample_id"], sample.sample_id)
+            self.assertEqual(row["seed"], sample.seed)
+            self.assertEqual(seeds, [sample.seed + i for i in range(1, 6)])
+            self.assertEqual(row["regression_seeds"], seeds)
+            self.assertEqual(row["outcome"], "success")
+            self.assertEqual(row["cost"], {
+                "calls": 2, "failures": 0, "prompt_tokens": 30,
+                "completion_tokens": 10, "total_ms": 450,
+            })
+            self.assertIsNone(row["error"])
+            self.assertTrue(row["result"]["ok"])
+            rel = f"out/fix-benchmark/packs/{sample.sample_id}.json"
+            self.assertEqual(row["baseline"]["pack_path"], rel)
+            self.assertEqual(row["baseline"]["pack_sha256"], hashlib.sha256(pack_bytes[sample.sample_id]).hexdigest())
+        self.assertEqual(report["summary"]["single_attempt_success_rate"], 1.0)
+        self.assertEqual(report["summary"]["average_calls_per_sample"], 2)
+        self.assertIn("3/3", stdout.getvalue())
+        self.assertNotIn("last_error", serialized)
+        self.assertNotIn("avg_ms", serialized)
+        self.assertNotIn("api_key", serialized)
+        self.assertNotIn("base_url", serialized)
+
+    def test_sample_exceptions_do_not_interrupt_batch_and_hide_messages(self) -> None:
+        calls = []
+
+        def fix_spy(game_dir, pack, proposer, workdir, regression_seeds=None):
+            calls.append(game_dir.name)
+            if game_dir.name == "blocky-jump":
+                raise ValueError(SECRET_BODY)
+            if game_dir.name == "maze-exit":
+                return successful_fix(game_dir, pack, proposer, workdir, regression_seeds)
+            raise RuntimeError(SECRET_BODY)
+
+        with batch_paths() as root, patch.object(fixes, "run_episode", fake_episode), \
+                patch.object(fixes, "fix", fix_spy), redirect_stdout(io.StringIO()):
+            rc, report = fixes.run_batch(FakeClient, FakeProposer)
+            serialized = (root / "out" / "fix-benchmark.json").read_text(encoding="utf-8")
+        self.assertEqual(rc, 0)
+        self.assertEqual(calls, ["blocky-jump", "maze-exit", "clicker-quest"])
+        self.assertEqual([r["outcome"] for r in report["samples"]],
+                         ["invalid_patch", "success", "unexpected_error"])
+        self.assertEqual([r["error"] for r in report["samples"]],
+                         ["ValueError", None, "RuntimeError"])
+        self.assertIsNone(report["samples"][0]["result"])
+        self.assertEqual(report["summary"]["single_attempt_success_rate"], 1 / 3)
+        self.assertNotIn(SECRET_BODY, serialized)
+
+    def test_no_patch_with_client_failure_is_model_error_and_redacts_notes(self) -> None:
+        def failed_fix(game_dir, pack, proposer, workdir, regression_seeds=None):
+            stat = proposer.client.stat
+            stat.calls += 1
+            stat.failures += 1
+            stat.last_error = f"HTTPError 429: {SECRET_BODY}"
+            return result(notes=[stat.last_error])
+
+        with batch_paths() as root, patch.object(fixes, "run_episode", fake_episode), \
+                patch.object(fixes, "fix", failed_fix), redirect_stdout(io.StringIO()):
+            rc, report = fixes.run_batch(FakeClient, FakeProposer)
+            serialized = (root / "out" / "fix-benchmark.json").read_text(encoding="utf-8")
+        self.assertEqual(rc, 0)
+        self.assertEqual([r["outcome"] for r in report["samples"]], ["model_error"] * 3)
+        self.assertEqual([r["error"] for r in report["samples"]], ["HTTP 429"] * 3)
+        self.assertEqual(report["samples"][0]["result"]["notes"], ["HTTP 429"])
+        self.assertNotIn(SECRET_BODY, serialized)
+        self.assertNotIn("last_error", serialized)
+
+    def test_runtime_exception_with_http_failure_is_model_error(self) -> None:
+        def failed_fix(game_dir, pack, proposer, workdir, regression_seeds=None):
+            proposer.client.stat.failures += 1
+            proposer.client.stat.last_error = f"HTTPError 503: {SECRET_BODY}"
+            raise RuntimeError(SECRET_BODY)
+
+        with batch_paths(), patch.object(fixes, "run_episode", fake_episode), \
+                patch.object(fixes, "fix", failed_fix), redirect_stdout(io.StringIO()):
+            rc, report = fixes.run_batch(FakeClient, FakeProposer)
+        self.assertEqual(rc, 0)
+        self.assertEqual([r["outcome"] for r in report["samples"]], ["model_error"] * 3)
+        self.assertEqual([r["error"] for r in report["samples"]], ["HTTP 503"] * 3)
+
+
+class SafetyTests(unittest.TestCase):
+    def test_safe_error_never_returns_exception_text(self) -> None:
+        self.assertEqual(fixes.safe_error(ValueError(SECRET_BODY)), "ValueError")
+        self.assertEqual(fixes.safe_error(URLError(SECRET_BODY)), "URLError")
+        exc = HTTPError("https://secret.invalid", 401, SECRET_BODY, {}, None)
+        self.assertEqual(fixes.safe_error(exc), "HTTP 401")
+        self.assertNotIn(SECRET_BODY, fixes.safe_error(exc))
+
+    def test_prompt_version_is_exposed_without_changing_proposer_name(self) -> None:
+        self.assertEqual(LLMProposer.PROMPT_VERSION, "fix-proposer/1")
+        self.assertEqual(LLMProposer.name, "llm")
+
+
+if __name__ == "__main__":
+    unittest.main(verbosity=2)
```

## task-6-brief.md
### Task 6: Implement Fixed-Batch Repair Evaluation

**Files:**
- Create: `benchmark/fixes.py`
- Create: `tests/m12_fix_benchmark.py`
- Modify: `playtest/fixer.py:55-109`

**Interfaces:**
- `SUITE: tuple[FixSample, ...]` with the three fixed samples from the spec.
- `classify_outcome(result: FixResult) -> str`
- `safe_error(exc: BaseException) -> str`
- `stat_delta(before: dict, after: dict) -> dict`
- `summarize(rows: list[dict]) -> dict`
- `preflight(samples: list[dict]) -> list[str]`
- `run_batch(client_factory=LLMClient, proposer_factory=LLMProposer) -> tuple[int, dict]`
- `main(argv: list[str] | None = None) -> int`
- Output: `out/fix-benchmark.json`, schema `playtest-fix-benchmark/1`.

- [ ] **Step 1: Write classification and denominator tests**

Create fake `FixResult` objects for all outcomes. Assert:

```python
assert summarize([
    {"outcome": "success"}, {"outcome": "no_patch"}, {"outcome": "invalid_patch"},
])["single_attempt_success_rate"] == 1 / 3
```

Assert `total == sum(outcome_counts.values())`, `attempts_per_sample == 1`, no `average_rounds` key, and an empty batch returns RC=2 / no rate rather than 0%.

- [ ] **Step 2: Write cost and preflight tests**

Assert `stat_delta` subtracts calls, failures, prompt tokens, completion tokens, and total milliseconds; recomputed average uses delta calls, not cumulative calls. Assert one bad preflight sample prevents every proposer call. Assert unavailable model config returns RC=2 and `status == "not_run"`.

- [ ] **Step 3: Run and verify RED**

```bash
PYTHONUTF8=1 ../.venv/Scripts/python.exe tests/m12_fix_benchmark.py
```

Expected: import failure because `benchmark.fixes` does not exist.

- [ ] **Step 4: Add prompt version metadata**

In `LLMProposer`, add:

```python
PROMPT_VERSION = "fix-proposer/1"
```

Do not change patch generation behavior in this task.

- [ ] **Step 5: Implement preflight and sample execution**

Preflight uses `CONTROL_BY_KIND` semantics: `oracle` for unwinnable / softlock, `sweep` for ui_dead_end. Require `episode.error is None`, expected defect kind, and a pack. Save each baseline pack under `out/fix-benchmark/packs/` using existing `save_pack`.

For each sample, use a fresh client. Record before / after `CallStat.as_dict()`. Call `fix()` with `regression_seeds=[seed + i for i in range(1, 6)]`. Catch `ValueError / FileNotFoundError` from patch application as `invalid_patch`; catch model / runtime exceptions as `model_error / unexpected_error` while retaining the sample row.

- [ ] **Step 6: Implement outcome classification**

Use the existing three-leg result:

```python
if result.ok:
    return "success"
if result.defect_after:
    return "defect_remains"
if result.regression.get("defects"):
    return "regression_defect"
if result.regression.get("errors"):
    return "regression_error"
return "no_patch" if not result.patch else "unexpected_error"
```

A model client failure with no patch is `model_error` when `failures` increased or `last_error` is non-empty; otherwise `no_patch`.

- [ ] **Step 7: Write a complete report and safe summary**

Report fields: `schema`, `status`, `started_at`, `finished_at`, `suite_sha256`, `model`, `temperature`, `max_tokens`, `timeout_s`, `prompt_version`, `preflight`, `samples`, `summary`, `not_run_reason` when applicable. Never store `api_key` or raw endpoint error bodies. `safe_error` returns an exception class or `HTTP <status>` only.

Print every sample outcome and the final rate as `success/total`; do not print a percentage alone. Return RC=0 when the batch ran to completion, regardless of individual repair failures; RC=2 means the batch did not run.

- [ ] **Step 8: Verify pure logic and fixture preflight**

```bash
PYTHONUTF8=1 ../.venv/Scripts/python.exe tests/m12_fix_benchmark.py
PYTHONUTF8=1 ../.venv/Scripts/python.exe tests/m2_fix.py
```

Expected: both RC=0. Then run the real command only after checking model availability as a boolean. If unavailable, require `status=not_run`, RC=2, and zero model calls.

---

## 主控补充裁决（与上文冲突时以本节约定的可验证形状为准）

1. 只创建 `benchmark/fixes.py`、`tests/m12_fix_benchmark.py`，只给 `playtest/fixer.py` 的 `LLMProposer` 增加 `PROMPT_VERSION = "fix-proposer/1"`。不改 `llm.py`、浏览器/detector/fixture 或其他模块。
2. `FixSample` 使用 frozen dataclass，字段固定为 `sample_id / game / query / seed / expected_kind / policy`；`SUITE` 是 tuple，依次为 blocky-unwinnable/oracle、maze-softlock/oracle、clicker-deadend/sweep，seed 均为 20261105。游戏 URL 用 `benchmark.run.url_for()`，复用 `CONTROL_BY_KIND` 校验声明。
3. `suite_sha256` 对 `[asdict(s) for s in SUITE]` 的 `json.dumps(..., ensure_ascii=False, sort_keys=True, separators=(",", ":"))` UTF-8 字节取 SHA-256。测试必须钉住具体值，防止 suite 静默漂移。
4. 模型配置检查先于基线浏览器运行；不可用时写完整 `not_run` 报告、RC=2、零 `complete()` 调用、不产成功率。配置探针 client 可作为第一个样本的 fresh client，随后每个样本各建一个新 client；任何样本不得共用前一个样本的 stat。
5. `CallStat.as_dict()` 不提供精确 `total_ms`，只提供四舍五入的 `avg_ms`。成本快照使用 `{**client.stat.as_dict(), "total_ms": client.stat.total_ms}`；`stat_delta` 输出且只输出 `calls / failures / prompt_tokens / completion_tokens / total_ms`。报告不得保存 `last_error`、端点地址、key 或原始错误体。
6. `preflight(samples)` 接收已收集的 baseline 字典列表，至少读取 `sample_id / error / defect_kind / pack / policy / expected_kind / seed / query`。逐项要求：id 唯一且属于 SUITE、policy 等于 CONTROL_BY_KIND[expected_kind]、seed/query 与固定样本一致、error 为空、defect_kind 精确等于 expected_kind、pack 为 dict。返回稳定、可读的问题字符串列表；空列表才允许调用 proposer。测试用 fake baseline，不启动浏览器。
7. baseline 用 `run_episode(..., max_steps=120)`，每个样本先收集齐再统一 preflight；任何坏样本整批不进入 fix。合法 pack 用 `save_pack` 写到 `out/fix-benchmark/packs/<sample_id>.json`，报告只记录相对路径与 pack 的 SHA-256。
8. `run_batch` 的样本级异常边界：`ValueError / FileNotFoundError` → `invalid_patch`；其他异常若该样本 failures 增加或原客户端 `last_error` 非空 → `model_error`，否则 `unexpected_error`。正常返回的 no-patch 也按同一 failures/last_error 规则分流。所有异常都保留样本行，不中断整批。
9. `safe_error(exc)` 只返回 `type(exc).__name__`；若为 HTTPError 则只返回 `HTTP <status>`。客户端已有 last_error 时，报告错误字段只写 `HTTP <status>`（可无歧义提取时）或 `LLMClient`，绝不摘录其文本。
10. `summarize(rows)` 的 outcome_counts 固定包含八类，即使为 0；`total == len(rows) == sum(outcome_counts.values())`；空批次 `single_attempt_success_rate=None`；`attempts_per_sample=1`；绝不出现 `average_rounds`。
11. 报告固定 schema=`playtest-fix-benchmark/1`。status 为 `completed` 或 `not_run`；not_run 必须含 `not_run_reason`，summary 不含成功率键。completed 的 summary 含 `success/total` 对应分子分母和 `single_attempt_success_rate`。每样本保留 seed、五个 regression_seeds、outcome、cost、error、FixResult.to_json()；人工补丁不得进入此批次。
12. 为可测性暴露模块级 `REPORT_PATH = ROOT / "out" / "fix-benchmark.json"` 与 `PACK_DIR = ROOT / "out" / "fix-benchmark" / "packs"`，测试可用临时目录 patch 它们。生产默认路径不得改变。
13. m12 必须先 RED：在 `benchmark.fixes` 尚不存在时 import failure。随后覆盖八种分类、1/3 分母、空批次、成本 delta、suite 哈希、preflight 一样本坏则零 proposer、模型不可用零调用、单样本异常不中断、无原始错误体、completed/not_run 报告字段与 RC。fake client/proposer/fix/baseline 不得产生网络费用。
14. 真实命令的端点可用性只能用 `cfg.available()` 布尔检查，不读/打印环境变量值。若不可用，运行真实 `python -m benchmark.fixes` 并保存 RC=2 的 not_run 报告；若可用，真实批次单独执行并保留所有失败样本，不进入 fast/full。
15. 不修改或删除 `out` 中其他任务产物；测试优先使用临时目录。报告和日志写进本任务 SDD workspace 或规定的 `out/fix-benchmark*`。

## task-6-report.md
# Task 6 实施报告：固定批次单次修复评测

## 结论

实现完成。纯逻辑与 fake 边界测试全绿；现有修复闭环回归全绿；真实 `python -m benchmark.fixes` 在模型配置不可用时按设计返回 RC=2，并写出 `not_run` 报告。真实模型修复成功率未测量，原因是端点不可用，且本任务禁止访问真实端点。

## 修改文件

仅修改以下三个源码文件：

- 新增 `D:\AI游戏比赛\repo-upload-safety\benchmark\fixes.py`
- 新增 `D:\AI游戏比赛\repo-upload-safety\tests\m12_fix_benchmark.py`
- 修改 `D:\AI游戏比赛\repo-upload-safety\playtest\fixer.py`：只给 `LLMProposer` 增加 `PROMPT_VERSION = "fix-proposer/1"`，未改变补丁生成行为。

另外按任务要求生成：

- `D:\AI游戏比赛\repo-upload-safety\out\fix-benchmark.json`：真实命令产生的 `not_run` 报告。
- 本报告及 `task-6-*` 日志 / `.rc`：均位于本任务 SDD workspace。
- `tests/m2_fix.py` 按既定行为写了 `out/fix-work/` 测试产物；未修改或删除其他任务的 `out` 产物。

未 commit、push、deploy、publish、contact 或 formal submit。

## 设计与接口

- `FixSample` 是 frozen dataclass，字段固定为 `sample_id / game / query / seed / expected_kind / policy`。
- `SUITE` 是 tuple，依次为：
  1. `blocky-unwinnable`：`blocky-jump?maxgap=6`，seed `20261105`，`unwinnable/oracle`
  2. `maze-softlock`：`maze-exit?plant=keywall`，seed `20261105`，`softlock/oracle`
  3. `clicker-deadend`：`clicker-quest?plant=deadend`，seed `20261105`，`ui_dead_end/sweep`
- 游戏 URL 复用 `benchmark.run.url_for()`；preflight 的 policy 声明复用 `CONTROL_BY_KIND`。
- `suite_sha256()` 对 `[asdict(s) for s in SUITE]` 的规范 JSON UTF-8 字节取 SHA-256；m12 钉住具体值，防止 suite 静默漂移。
- 模型配置检查先于浏览器运行。不可用或空 suite 直接写完整 `not_run` 报告并返回 RC=2，不产成功率键。
- 可用时先以 `max_steps=120` 收集全部 baseline，再统一 preflight；任一坏样本都会阻止全部 proposer 调用。
- preflight 校验样本 ID 唯一且属于 SUITE、policy 与 `CONTROL_BY_KIND` 一致、seed/query/expected_kind 与固定样本一致、`error is None`、缺陷 kind 精确匹配、pack 为 dict。
- 合法 baseline pack 复用 `save_pack` 写到 `out/fix-benchmark/packs/<sample_id>.json`；报告只记录相对路径和 pack SHA-256。
- 配置探针 client 作为第一个样本的 fresh client；之后每个样本各建一个新 client，不共享 stat。
- 每个样本调用现有 `fix()`，固定五个 regression seeds 为 `seed + 1` 到 `seed + 5`。
- `ValueError / FileNotFoundError` 归为 `invalid_patch`；其他异常按 failures 增量和 `last_error` 分流为 `model_error / unexpected_error`。正常返回的 no-patch 使用同一 model-error 规则。单样本异常不中断整批。
- `classify_outcome()` 沿用既有三腿判定；八种 outcome 全部进入分母，`attempts_per_sample=1`，不生成 `average_rounds`。
- 成本快照使用 `{**client.stat.as_dict(), "total_ms": client.stat.total_ms}`；`stat_delta()` 只输出 `calls / failures / prompt_tokens / completion_tokens / total_ms`。汇总平均值使用 delta calls，而非累计 calls。
- `safe_error()` 只返回异常类名或 `HTTP <status>`；客户端错误只保留可无歧义提取的 HTTP 状态，否则为 `LLMClient`。`FixResult.to_json()` 的 notes 中若含客户端原始错误文本，也替换为安全标签。
- 报告 schema 固定为 `playtest-fix-benchmark/1`。completed 返回 RC=0（即使单样本修复失败）；not_run 返回 RC=2 且 summary 不含 `single_attempt_success_rate`。

### suite_sha256

```text
edb211f15b98c29098d454c0b1d61ee8d01453f75c704b71e496f35b5e5c0567
```

## RED / GREEN 与真实 RC

所有命令 cwd 均为 `D:\AI游戏比赛\repo-upload-safety`，并设置 `PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1`。长命令未接管道，RC 由 shell 在命令结束后直接保存。

### RED：先写 m12， benchmark.fixes 尚不存在

```bash
PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 ../.venv/Scripts/python.exe tests/m12_fix_benchmark.py
```

- 真实 RC：`1`
- 证据：`task-6-red.log`
- RC 文件：`task-6-red.rc`
- 失败原因：`ImportError: cannot import name 'fixes' from 'benchmark'`，符合要求的 import-failure RED。

### GREEN：最终 m12

```bash
PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 ../.venv/Scripts/python.exe tests/m12_fix_benchmark.py
```

- 真实 RC：`0`
- 证据：`task-6-green-m12.log`
- RC 文件：`task-6-green-m12.rc`
- 测试计数：18 个 unittest，全部通过。

调试期间两次中间 GREEN 尝试的失败证据也保留为 `task-6-green-m12-attempt1.log/.rc` 与 `task-6-green-m12-attempt2.log/.rc`（均为 RC=1）。根因分别是测试在临时目录清理后读文件、生产 not_run 仍含 rate 键、手算期望/样本 ID 笔误，以及 unavailable fake 初始 stat 非零；均已修正，最终结果以 `task-6-green-m12.log/.rc` 为准。

### 现有修复闭环回归

```bash
PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 ../.venv/Scripts/python.exe tests/m2_fix.py
```

- 真实 RC：`0`
- 证据：`task-6-green-m2.log`
- RC 文件：`task-6-green-m2.rc`
- 测试计数：33 个 `PASS`；末行 `M2 修复闭环全部通过`。
- 运行时模型配置已先测得不可用，因此 m2 的 LLM 分支不会调用真实端点。

### 安全负控

```bash
PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 ../.venv/Scripts/python.exe tests/m12_fix_benchmark.py SafetyTests BatchTests.test_no_patch_with_client_failure_is_model_error_and_redacts_notes BatchTests.test_runtime_exception_with_http_failure_is_model_error BatchTests.test_sample_exceptions_do_not_interrupt_batch_and_hide_messages
```

- 真实 RC：`0`
- 证据：`task-6-safety-negative.log`
- RC 文件：`task-6-safety-negative.rc`
- 测试计数：5 个，全部通过。
- 负控输入使用合成错误体与合成 HTTP 状态，不涉及真实凭据或端点。断言覆盖：异常文本不进入 `safe_error()`；HTTP 错误只留状态；no-patch 的 `FixResult.notes` 原始客户端错误被替换；异常样本行保留且后续样本继续；报告序列化不含合成错误体。

### 真实 not_run 验证

先仅用布尔探针检查配置：

```bash
PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 ../.venv/Scripts/python.exe -c 'from playtest.llm import LLMClient; print("available=" + str(LLMClient().cfg.available()))'
```

- 真实 RC：`0`
- 证据：`task-6-availability.log`
- RC 文件：`task-6-availability.rc`
- 输出：`available=False`。未读取、打印或记录任何环境变量值。

在 `available=False` 后运行真实命令：

```bash
PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 ../.venv/Scripts/python.exe -m benchmark.fixes
```

- 真实 RC：`2`（预期）
- 证据：`task-6-real-not-run.log`
- RC 文件：`task-6-real-not-run.rc`
- 输出：`not_run: model_config_unavailable`
- 实测报告：`out/fix-benchmark.json` 为 `status=not_run`、`not_run_reason=model_config_unavailable`、`samples=[]`、summary 无成功率键。
- 零模型调用：真实命令在配置分支直接返回，未进入 baseline 或 `fix()`；m12 的 fake-client 负控同时实测 `complete_calls=0`、`stat.calls=0`，并以 browser guard 证明未启动基线浏览器。真实进程没有跨进程网络计数，因此“零调用”由真实控制流分支与 fake 边界实测共同支撑，而非网络抓包结论。

真实报告安全审计：

执行内联 Python 递归审计，检查 `out/fix-benchmark.json` 的禁止字段与 not_run 形状：

- 真实 RC：`0`
- 证据：`task-6-real-report-safety.log`
- RC 文件：`task-6-real-report-safety.rc`
- 输出：`status=not_run`、`rate_key_absent=True`、`forbidden_keys_absent=True`。

## 未验证项与已知限制

- 端点不可用，未运行真实三样本模型修复批次；因此没有真实成功率、token 成本或修复质量结论。
- 真实三样本浏览器 baseline/preflight 未在本次真实批次中执行，这是“模型配置先于浏览器”设计的结果。m12 用 fake baseline 覆盖完整 preflight 与 pack 落盘；m2 另外实测了现有浏览器修复闭环。
- 未进行真实模型 HTTP 失败注入；模型错误安全分类由 fake client/proposer/fix 与合成 HTTP 状态验证。
- 未执行 commit/push/deploy/publish/contact/formal submit。

## 当前文件 SHA-256

由 `task-6-sha256.log` 保存，命令真实 RC=`0`（`task-6-sha256.rc`）：

```text
63fc6eb6ac32bed045aab1cbec870bf26801c69ec744d11ce59f18bd33e9e816  benchmark/fixes.py
29b698147c61354f7aaf9bb1f9bea84bfbb7b5aae9bb06f4b506a21ab1a57aac  tests/m12_fix_benchmark.py
0497e918404a23ad28c318f11ffa38218a6eaecc68a70a2295dd1cc13134b8bf  playtest/fixer.py
05aa91ff72d2aa55e1865d715184b6f29e9d03e1e06d6fb7cff7f98ff7a13210  out/fix-benchmark.json
```

`git diff --check -- playtest/fixer.py` 真实 RC=`0`，证据文件为 `task-6-diff-check.rc`。

## task-6-availability.log

```text
available=False
```

## task-6-controller-availability.log

```text
available=False
```

## task-6-controller-diff-check.log

```text
```

## task-6-controller-m12.log

```text
test_completed_batch_uses_fresh_clients_delta_cost_and_pack_hashes (__main__.BatchTests.test_completed_batch_uses_fresh_clients_delta_cost_and_pack_hashes) ... ok
test_empty_suite_is_not_run_not_zero_percent (__main__.BatchTests.test_empty_suite_is_not_run_not_zero_percent) ... ok
test_no_patch_with_client_failure_is_model_error_and_redacts_notes (__main__.BatchTests.test_no_patch_with_client_failure_is_model_error_and_redacts_notes) ... ok
test_runtime_exception_with_http_failure_is_model_error (__main__.BatchTests.test_runtime_exception_with_http_failure_is_model_error) ... ok
test_sample_exceptions_do_not_interrupt_batch_and_hide_messages (__main__.BatchTests.test_sample_exceptions_do_not_interrupt_batch_and_hide_messages) ... ok
test_unavailable_model_writes_not_run_without_browser_or_calls (__main__.BatchTests.test_unavailable_model_writes_not_run_without_browser_or_calls) ... ok
test_all_fix_result_branches_are_classified (__main__.ClassificationTests.test_all_fix_result_branches_are_classified) ... ok
test_cost_delta_and_average_use_delta_calls (__main__.ClassificationTests.test_cost_delta_and_average_use_delta_calls) ... ok
test_denominator_includes_every_outcome_once (__main__.ClassificationTests.test_denominator_includes_every_outcome_once) ... ok
test_empty_batch_has_no_success_rate (__main__.ClassificationTests.test_empty_batch_has_no_success_rate) ... ok
test_outcome_counts_always_include_eight_categories (__main__.ClassificationTests.test_outcome_counts_always_include_eight_categories) ... ok
test_prompt_version_is_exposed_without_changing_proposer_name (__main__.SafetyTests.test_prompt_version_is_exposed_without_changing_proposer_name) ... ok
test_safe_error_never_returns_exception_text (__main__.SafetyTests.test_safe_error_never_returns_exception_text) ... ok
test_one_bad_baseline_prevents_every_proposer_call (__main__.SuiteAndPreflightTests.test_one_bad_baseline_prevents_every_proposer_call) ... ok
test_preflight_rejects_duplicate_and_missing_samples (__main__.SuiteAndPreflightTests.test_preflight_rejects_duplicate_and_missing_samples) ... ok
test_preflight_rejects_each_required_mismatch (__main__.SuiteAndPreflightTests.test_preflight_rejects_each_required_mismatch) ... ok
test_suite_is_frozen_ordered_and_hash_pinned (__main__.SuiteAndPreflightTests.test_suite_is_frozen_ordered_and_hash_pinned) ... ok
test_valid_baselines_pass_preflight (__main__.SuiteAndPreflightTests.test_valid_baselines_pass_preflight) ... ok

----------------------------------------------------------------------
Ran 18 tests in 0.070s

OK
```

## task-6-controller-m2.log

```text
== 0. 先拿到一个真实开火的复现包 ==
  PASS  基线开火
      unwinnable unwinnable@fa610641321a|terminals=2|horizon=12
== 1. 锚点纪律：0 次与 2 次都必须炸 ==
  PASS  源文件被复制而非原地改  [['index.html']]
  PASS  锚点 0 次 被拒  [锚点出现 0 次，要求恰好 1 次：index.html :: '这一行在本文件里不存在']
  PASS  锚点 2 次 被拒  [锚点出现 3 次，要求恰好 1 次：index.html :: 'G.platforms[G.idx + 1]']
  PASS  空操作 被拒  [补丁是空操作（old == new），这类'修复'永远不会改变判据]
== 2. 真补丁：缺陷消失 ==
  PASS  修复闭环 ok  [缺陷判据不再开火; 补丁由人工提供，本次验证的是验证机器本身，不是模型的修复能力]
     回归: {"seeds": 5, "defects": {}, "errors": 0}
  PASS  其余种子无新缺陷  [{}]
  PASS  报告里标明补丁来自人工
== 3. 负控：改无关行时缺陷必须还在 ==
  PASS  无关改动没有把它判绿  [缺陷仍存在：unwinnable; 补丁由人工提供，本次验证的是验证机器本身，不是模型的修复能力]
  PASS  负控后缺陷仍在原位  [{'kind': 'unwinnable', 'first_seen_step': 88, 'signature': 'unwinnable@fa610641321a|terminals=2|horizon=12', 'detail': {'state': {'cooldown': 0, 'dead': False, 'hp': 1, 'level': 1, 'maxGap': 6, 'nextGap': 4, 'reach': 3, 'score': 13, 'total': 11, 'won': False}, 'horizon': 12, 'terminals_reachable': [{'hash': 'sha256:7c1e50031f9df3fd9c31b4baa868bde16b3c4bc2505b9baee62b1d6065e8068d', 'win': False, 'depth': 1, 'action': 'jump'}, {'hash': 'sha256:7c1e50031f9df3fd9c31b4baa868bde16b3c4bc2505b9baee62b1d6065e8068d', 'win': False, 'depth': 2, 'action': 'jump'}], 'note': '可达终局全部为失败结局：该局面已不可能通关'}}]
== 4. LLM 生成器在无端点时如实返回 None，不编造补丁 ==
  PASS  无端点时不产出补丁  [缺少配置: base_url,api_key]
== 5. 「修好了」这个词的三条腿：回归必须进布尔值，不能只进备注 ==
  PASS  植入回归 ⇒ 判红（旧代码这里会判绿）  [["引入回归：其余种子出现新缺陷 {'crash': 2}"]]
  PASS  判红要说清是哪条腿  [["引入回归：其余种子出现新缺陷 {'crash': 2}"]]
  PASS  其余种子跑炸也不算修好  [["其余种子有 3 局跑炸 —— 崩溃不是'修好了'的一部分"]]
  PASS  缺陷仍在原位 ⇒ 判红
  PASS  三条腿都过 ⇒ 判绿（正向对照，防我把判据写死成恒红）  [['缺陷判据不再开火']]
  PASS  真夹具那一次仍然判绿（说明新布尔没被写死成恒红）  [缺陷判据不再开火; 补丁由人工提供，本次验证的是验证机器本身，不是模型的修复能力]
  PASS  真夹具的回归读数干净  [{"seeds": 5, "defects": {}, "errors": 0}]
== 6. 复现包 ingestion 结构校验：坏包干净拒绝，真实合法包仍接受 ==
  PASS  缺 game 键被干净拒绝  [缺 game 对象（或类型错）]
  PASS  缺 initial_state.seed 被干净拒绝  [缺 initial_state.seed（整数）]
  PASS  缺 initial_state.hash 被干净拒绝  [缺 initial_state.hash（非空字符串）]
  PASS  缺 actions 被干净拒绝  [缺 actions（非空动作序列）]
  PASS  缺 defect.signature 被干净拒绝  [缺 defect.signature（非空字符串）]
  PASS  game 类型错（非 dict）被干净拒绝  [缺 game 对象（或类型错）]
  PASS  actions 类型错（非 list）被干净拒绝  [缺 actions（非空动作序列）]
  PASS  空 actions 被干净拒绝  [缺 actions（非空动作序列）]
  PASS  seed 类型错（非 int）被干净拒绝  [缺 initial_state.seed（整数）]
  PASS  action 项缺 hash_after 被干净拒绝  [actions[0].hash_after 必须是字符串]
  PASS  真实合法包仍被接受（正对照，防恒红把合法包也拒了）
== 6b. UI ingestion（do_replay/do_fix）同样干净拒绝，不在坏包上开浏览器 ==
  PASS  do_replay 缺 game 干净拒绝（不 KeyError 崩）  [复现包结构不完整：`缺 game 对象（或类型错）`]
  PASS  do_fix 缺 game 干净拒绝（不裸崩）  [复现包结构不完整：`缺 game 对象（或类型错）`]
== 6c. replay_repeat ingestion 同样干净拒绝坏包（堵 tools/replay_repeat.py:97 裸 json.loads 旁路） ==
输入快照 dummy.har：15 B / sha256=0ef36482f5ea57d9…
  PASS  replay_repeat 坏包干净拒绝（不 KeyError 裸崩）  [缺 initial_state 对象（或类型错）]
输入快照 dummy.har：15 B / sha256=0ef36482f5ea57d9…
  cee30306021d9582 第 1 遍 rc=0 1/1 hashes_match=True

已写 D:\AI游戏比赛\repo-upload-safety\out\fix-work\schema\replay_repeat\repeat.json：1 枚包 × 1 遍；不一致 0 枚
  PASS  replay_repeat 好包仍被接受（正对照，防恒红）  [rc=0]

M2 修复闭环全部通过
```

## task-6-controller-real-not-run.log

```text
not_run: model_config_unavailable
```

## task-6-green-m12-attempt1.log

```text
test_completed_batch_uses_fresh_clients_delta_cost_and_pack_hashes (__main__.BatchTests.test_completed_batch_uses_fresh_clients_delta_cost_and_pack_hashes) ... ERROR
test_empty_suite_is_not_run_not_zero_percent (__main__.BatchTests.test_empty_suite_is_not_run_not_zero_percent) ... FAIL
test_no_patch_with_client_failure_is_model_error_and_redacts_notes (__main__.BatchTests.test_no_patch_with_client_failure_is_model_error_and_redacts_notes) ... ERROR
test_runtime_exception_with_http_failure_is_model_error (__main__.BatchTests.test_runtime_exception_with_http_failure_is_model_error) ... ok
test_sample_exceptions_do_not_interrupt_batch_and_hide_messages (__main__.BatchTests.test_sample_exceptions_do_not_interrupt_batch_and_hide_messages) ... ERROR
test_unavailable_model_writes_not_run_without_browser_or_calls (__main__.BatchTests.test_unavailable_model_writes_not_run_without_browser_or_calls) ... FAIL
test_all_fix_result_branches_are_classified (__main__.ClassificationTests.test_all_fix_result_branches_are_classified) ... ok
test_cost_delta_and_average_use_delta_calls (__main__.ClassificationTests.test_cost_delta_and_average_use_delta_calls) ... FAIL
test_denominator_includes_every_outcome_once (__main__.ClassificationTests.test_denominator_includes_every_outcome_once) ... ok
test_empty_batch_has_no_success_rate (__main__.ClassificationTests.test_empty_batch_has_no_success_rate) ... ok
test_outcome_counts_always_include_eight_categories (__main__.ClassificationTests.test_outcome_counts_always_include_eight_categories) ... ok
test_prompt_version_is_exposed_without_changing_proposer_name (__main__.SafetyTests.test_prompt_version_is_exposed_without_changing_proposer_name) ... ok
test_safe_error_never_returns_exception_text (__main__.SafetyTests.test_safe_error_never_returns_exception_text) ... ok
test_one_bad_baseline_prevents_every_proposer_call (__main__.SuiteAndPreflightTests.test_one_bad_baseline_prevents_every_proposer_call) ... FAIL
test_preflight_rejects_duplicate_and_missing_samples (__main__.SuiteAndPreflightTests.test_preflight_rejects_duplicate_and_missing_samples) ... FAIL
test_preflight_rejects_each_required_mismatch (__main__.SuiteAndPreflightTests.test_preflight_rejects_each_required_mismatch) ... ok
test_suite_is_frozen_ordered_and_hash_pinned (__main__.SuiteAndPreflightTests.test_suite_is_frozen_ordered_and_hash_pinned) ... ok
test_valid_baselines_pass_preflight (__main__.SuiteAndPreflightTests.test_valid_baselines_pass_preflight) ... ok

======================================================================
ERROR: test_completed_batch_uses_fresh_clients_delta_cost_and_pack_hashes (__main__.BatchTests.test_completed_batch_uses_fresh_clients_delta_cost_and_pack_hashes)
----------------------------------------------------------------------
Traceback (most recent call last):
  File "D:\AI游戏比赛\repo-upload-safety\tests\m12_fix_benchmark.py", line 325, in test_completed_batch_uses_fresh_clients_delta_cost_and_pack_hashes
    pack_bytes = (root / rel).read_bytes()
  File "D:\anaconda\Lib\pathlib\_abc.py", line 625, in read_bytes
    with self.open(mode='rb') as f:
         ~~~~~~~~~^^^^^^^^^^^
  File "D:\anaconda\Lib\pathlib\_local.py", line 537, in open
    return io.open(self, mode, buffering, encoding, errors, newline)
           ~~~~~~~^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
FileNotFoundError: [Errno 2] No such file or directory: 'C:\\Users\\天问\\AppData\\Local\\Temp\\task-6-m12-k47bpw3a\\out\\fix-benchmark\\packs\\blocky-unwinnable.json'

======================================================================
ERROR: test_no_patch_with_client_failure_is_model_error_and_redacts_notes (__main__.BatchTests.test_no_patch_with_client_failure_is_model_error_and_redacts_notes)
----------------------------------------------------------------------
Traceback (most recent call last):
  File "D:\AI游戏比赛\repo-upload-safety\tests\m12_fix_benchmark.py", line 376, in test_no_patch_with_client_failure_is_model_error_and_redacts_notes
    serialized = (root / "out" / "fix-benchmark.json").read_text(encoding="utf-8")
  File "D:\anaconda\Lib\pathlib\_local.py", line 546, in read_text
    return PathBase.read_text(self, encoding, errors, newline)
           ~~~~~~~~~~~~~~~~~~^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
  File "D:\anaconda\Lib\pathlib\_abc.py", line 632, in read_text
    with self.open(mode='r', encoding=encoding, errors=errors, newline=newline) as f:
         ~~~~~~~~~^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
  File "D:\anaconda\Lib\pathlib\_local.py", line 537, in open
    return io.open(self, mode, buffering, encoding, errors, newline)
           ~~~~~~~^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
FileNotFoundError: [Errno 2] No such file or directory: 'C:\\Users\\天问\\AppData\\Local\\Temp\\task-6-m12-epku4dkk\\out\\fix-benchmark.json'

======================================================================
ERROR: test_sample_exceptions_do_not_interrupt_batch_and_hide_messages (__main__.BatchTests.test_sample_exceptions_do_not_interrupt_batch_and_hide_messages)
----------------------------------------------------------------------
Traceback (most recent call last):
  File "D:\AI游戏比赛\repo-upload-safety\tests\m12_fix_benchmark.py", line 358, in test_sample_exceptions_do_not_interrupt_batch_and_hide_messages
    serialized = (root / "out" / "fix-benchmark.json").read_text(encoding="utf-8")
  File "D:\anaconda\Lib\pathlib\_local.py", line 546, in read_text
    return PathBase.read_text(self, encoding, errors, newline)
           ~~~~~~~~~~~~~~~~~~^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
  File "D:\anaconda\Lib\pathlib\_abc.py", line 632, in read_text
    with self.open(mode='r', encoding=encoding, errors=errors, newline=newline) as f:
         ~~~~~~~~~^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
  File "D:\anaconda\Lib\pathlib\_local.py", line 537, in open
    return io.open(self, mode, buffering, encoding, errors, newline)
           ~~~~~~~^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
FileNotFoundError: [Errno 2] No such file or directory: 'C:\\Users\\天问\\AppData\\Local\\Temp\\task-6-m12-wxy8361d\\out\\fix-benchmark.json'

======================================================================
FAIL: test_empty_suite_is_not_run_not_zero_percent (__main__.BatchTests.test_empty_suite_is_not_run_not_zero_percent)
----------------------------------------------------------------------
Traceback (most recent call last):
  File "D:\AI游戏比赛\repo-upload-safety\tests\m12_fix_benchmark.py", line 275, in test_empty_suite_is_not_run_not_zero_percent
    self.assertNotIn("single_attempt_success_rate", report["summary"])
    ~~~~~~~~~~~~~~~~^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
AssertionError: 'single_attempt_success_rate' unexpectedly found in {'total': 0, 'successes': 0, 'outcome_counts': {'success': 0, 'defect_remains': 0, 'regression_defect': 0, 'regression_error': 0, 'no_patch': 0, 'invalid_patch': 0, 'model_error': 0, 'unexpected_error': 0}, 'attempts_per_sample': 1, 'single_attempt_success_rate': None, 'average_calls_per_sample': None, 'average_prompt_tokens_per_sample': None, 'average_completion_tokens_per_sample': None, 'average_total_ms_per_sample': None}

======================================================================
FAIL: test_unavailable_model_writes_not_run_without_browser_or_calls (__main__.BatchTests.test_unavailable_model_writes_not_run_without_browser_or_calls)
----------------------------------------------------------------------
Traceback (most recent call last):
  File "D:\AI游戏比赛\repo-upload-safety\tests\m12_fix_benchmark.py", line 261, in test_unavailable_model_writes_not_run_without_browser_or_calls
    self.assertNotIn("single_attempt_success_rate", report["summary"])
    ~~~~~~~~~~~~~~~~^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
AssertionError: 'single_attempt_success_rate' unexpectedly found in {'total': 0, 'successes': 0, 'outcome_counts': {'success': 0, 'defect_remains': 0, 'regression_defect': 0, 'regression_error': 0, 'no_patch': 0, 'invalid_patch': 0, 'model_error': 0, 'unexpected_error': 0}, 'attempts_per_sample': 1, 'single_attempt_success_rate': None, 'average_calls_per_sample': None, 'average_prompt_tokens_per_sample': None, 'average_completion_tokens_per_sample': None, 'average_total_ms_per_sample': None}

======================================================================
FAIL: test_cost_delta_and_average_use_delta_calls (__main__.ClassificationTests.test_cost_delta_and_average_use_delta_calls)
----------------------------------------------------------------------
Traceback (most recent call last):
  File "D:\AI游戏比赛\repo-upload-safety\tests\m12_fix_benchmark.py", line 182, in test_cost_delta_and_average_use_delta_calls
    self.assertEqual(summary["average_prompt_tokens_per_sample"], 20)
    ~~~~~~~~~~~~~~~~^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
AssertionError: 30.0 != 20

======================================================================
FAIL: test_one_bad_baseline_prevents_every_proposer_call (__main__.SuiteAndPreflightTests.test_one_bad_baseline_prevents_every_proposer_call)
----------------------------------------------------------------------
Traceback (most recent call last):
  File "D:\AI游戏比赛\repo-upload-safety\tests\m12_fix_benchmark.py", line 240, in test_one_bad_baseline_prevents_every_proposer_call
    self.assertNotIn("single_attempt_success_rate", report["summary"])
    ~~~~~~~~~~~~~~~~^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
AssertionError: 'single_attempt_success_rate' unexpectedly found in {'total': 0, 'successes': 0, 'outcome_counts': {'success': 0, 'defect_remains': 0, 'regression_defect': 0, 'regression_error': 0, 'no_patch': 0, 'invalid_patch': 0, 'model_error': 0, 'unexpected_error': 0}, 'attempts_per_sample': 1, 'single_attempt_success_rate': None, 'average_calls_per_sample': None, 'average_prompt_tokens_per_sample': None, 'average_completion_tokens_per_sample': None, 'average_total_ms_per_sample': None}

======================================================================
FAIL: test_preflight_rejects_duplicate_and_missing_samples (__main__.SuiteAndPreflightTests.test_preflight_rejects_duplicate_and_missing_samples)
----------------------------------------------------------------------
Traceback (most recent call last):
  File "D:\AI游戏比赛\repo-upload-safety\tests\m12_fix_benchmark.py", line 217, in test_preflight_rejects_duplicate_and_missing_samples
    self.assertTrue(any("clicker-deadend" in p and "missing" in p.lower() for p in problems))
    ~~~~~~~~~~~~~~~^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
AssertionError: False is not true

----------------------------------------------------------------------
Ran 18 tests in 0.066s

FAILED (failures=5, errors=3)
```

## task-6-green-m12-attempt2.log

```text
test_completed_batch_uses_fresh_clients_delta_cost_and_pack_hashes (__main__.BatchTests.test_completed_batch_uses_fresh_clients_delta_cost_and_pack_hashes) ... ok
test_empty_suite_is_not_run_not_zero_percent (__main__.BatchTests.test_empty_suite_is_not_run_not_zero_percent) ... ok
test_no_patch_with_client_failure_is_model_error_and_redacts_notes (__main__.BatchTests.test_no_patch_with_client_failure_is_model_error_and_redacts_notes) ... ok
test_runtime_exception_with_http_failure_is_model_error (__main__.BatchTests.test_runtime_exception_with_http_failure_is_model_error) ... ok
test_sample_exceptions_do_not_interrupt_batch_and_hide_messages (__main__.BatchTests.test_sample_exceptions_do_not_interrupt_batch_and_hide_messages) ... ok
test_unavailable_model_writes_not_run_without_browser_or_calls (__main__.BatchTests.test_unavailable_model_writes_not_run_without_browser_or_calls) ... FAIL
test_all_fix_result_branches_are_classified (__main__.ClassificationTests.test_all_fix_result_branches_are_classified) ... ok
test_cost_delta_and_average_use_delta_calls (__main__.ClassificationTests.test_cost_delta_and_average_use_delta_calls) ... ok
test_denominator_includes_every_outcome_once (__main__.ClassificationTests.test_denominator_includes_every_outcome_once) ... ok
test_empty_batch_has_no_success_rate (__main__.ClassificationTests.test_empty_batch_has_no_success_rate) ... ok
test_outcome_counts_always_include_eight_categories (__main__.ClassificationTests.test_outcome_counts_always_include_eight_categories) ... ok
test_prompt_version_is_exposed_without_changing_proposer_name (__main__.SafetyTests.test_prompt_version_is_exposed_without_changing_proposer_name) ... ok
test_safe_error_never_returns_exception_text (__main__.SafetyTests.test_safe_error_never_returns_exception_text) ... ok
test_one_bad_baseline_prevents_every_proposer_call (__main__.SuiteAndPreflightTests.test_one_bad_baseline_prevents_every_proposer_call) ... ok
test_preflight_rejects_duplicate_and_missing_samples (__main__.SuiteAndPreflightTests.test_preflight_rejects_duplicate_and_missing_samples) ... ok
test_preflight_rejects_each_required_mismatch (__main__.SuiteAndPreflightTests.test_preflight_rejects_each_required_mismatch) ... ok
test_suite_is_frozen_ordered_and_hash_pinned (__main__.SuiteAndPreflightTests.test_suite_is_frozen_ordered_and_hash_pinned) ... ok
test_valid_baselines_pass_preflight (__main__.SuiteAndPreflightTests.test_valid_baselines_pass_preflight) ... ok

======================================================================
FAIL: test_unavailable_model_writes_not_run_without_browser_or_calls (__main__.BatchTests.test_unavailable_model_writes_not_run_without_browser_or_calls)
----------------------------------------------------------------------
Traceback (most recent call last):
  File "D:\AI游戏比赛\repo-upload-safety\tests\m12_fix_benchmark.py", line 265, in test_unavailable_model_writes_not_run_without_browser_or_calls
    self.assertEqual(FakeClient.instances[0].stat.calls, 0)
    ~~~~~~~~~~~~~~~~^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
AssertionError: 10 != 0

----------------------------------------------------------------------
Ran 18 tests in 0.055s

FAILED (failures=1)
```

## task-6-green-m12.log

```text
test_completed_batch_uses_fresh_clients_delta_cost_and_pack_hashes (__main__.BatchTests.test_completed_batch_uses_fresh_clients_delta_cost_and_pack_hashes) ... ok
test_empty_suite_is_not_run_not_zero_percent (__main__.BatchTests.test_empty_suite_is_not_run_not_zero_percent) ... ok
test_no_patch_with_client_failure_is_model_error_and_redacts_notes (__main__.BatchTests.test_no_patch_with_client_failure_is_model_error_and_redacts_notes) ... ok
test_runtime_exception_with_http_failure_is_model_error (__main__.BatchTests.test_runtime_exception_with_http_failure_is_model_error) ... ok
test_sample_exceptions_do_not_interrupt_batch_and_hide_messages (__main__.BatchTests.test_sample_exceptions_do_not_interrupt_batch_and_hide_messages) ... ok
test_unavailable_model_writes_not_run_without_browser_or_calls (__main__.BatchTests.test_unavailable_model_writes_not_run_without_browser_or_calls) ... ok
test_all_fix_result_branches_are_classified (__main__.ClassificationTests.test_all_fix_result_branches_are_classified) ... ok
test_cost_delta_and_average_use_delta_calls (__main__.ClassificationTests.test_cost_delta_and_average_use_delta_calls) ... ok
test_denominator_includes_every_outcome_once (__main__.ClassificationTests.test_denominator_includes_every_outcome_once) ... ok
test_empty_batch_has_no_success_rate (__main__.ClassificationTests.test_empty_batch_has_no_success_rate) ... ok
test_outcome_counts_always_include_eight_categories (__main__.ClassificationTests.test_outcome_counts_always_include_eight_categories) ... ok
test_prompt_version_is_exposed_without_changing_proposer_name (__main__.SafetyTests.test_prompt_version_is_exposed_without_changing_proposer_name) ... ok
test_safe_error_never_returns_exception_text (__main__.SafetyTests.test_safe_error_never_returns_exception_text) ... ok
test_one_bad_baseline_prevents_every_proposer_call (__main__.SuiteAndPreflightTests.test_one_bad_baseline_prevents_every_proposer_call) ... ok
test_preflight_rejects_duplicate_and_missing_samples (__main__.SuiteAndPreflightTests.test_preflight_rejects_duplicate_and_missing_samples) ... ok
test_preflight_rejects_each_required_mismatch (__main__.SuiteAndPreflightTests.test_preflight_rejects_each_required_mismatch) ... ok
test_suite_is_frozen_ordered_and_hash_pinned (__main__.SuiteAndPreflightTests.test_suite_is_frozen_ordered_and_hash_pinned) ... ok
test_valid_baselines_pass_preflight (__main__.SuiteAndPreflightTests.test_valid_baselines_pass_preflight) ... ok

----------------------------------------------------------------------
Ran 18 tests in 0.054s

OK
```

## task-6-green-m2.log

```text
== 0. 先拿到一个真实开火的复现包 ==
  PASS  基线开火
      unwinnable unwinnable@fa610641321a|terminals=2|horizon=12
== 1. 锚点纪律：0 次与 2 次都必须炸 ==
  PASS  源文件被复制而非原地改  [['index.html']]
  PASS  锚点 0 次 被拒  [锚点出现 0 次，要求恰好 1 次：index.html :: '这一行在本文件里不存在']
  PASS  锚点 2 次 被拒  [锚点出现 3 次，要求恰好 1 次：index.html :: 'G.platforms[G.idx + 1]']
  PASS  空操作 被拒  [补丁是空操作（old == new），这类'修复'永远不会改变判据]
== 2. 真补丁：缺陷消失 ==
  PASS  修复闭环 ok  [缺陷判据不再开火; 补丁由人工提供，本次验证的是验证机器本身，不是模型的修复能力]
     回归: {"seeds": 5, "defects": {}, "errors": 0}
  PASS  其余种子无新缺陷  [{}]
  PASS  报告里标明补丁来自人工
== 3. 负控：改无关行时缺陷必须还在 ==
  PASS  无关改动没有把它判绿  [缺陷仍存在：unwinnable; 补丁由人工提供，本次验证的是验证机器本身，不是模型的修复能力]
  PASS  负控后缺陷仍在原位  [{'kind': 'unwinnable', 'first_seen_step': 88, 'signature': 'unwinnable@fa610641321a|terminals=2|horizon=12', 'detail': {'state': {'cooldown': 0, 'dead': False, 'hp': 1, 'level': 1, 'maxGap': 6, 'nextGap': 4, 'reach': 3, 'score': 13, 'total': 11, 'won': False}, 'horizon': 12, 'terminals_reachable': [{'hash': 'sha256:7c1e50031f9df3fd9c31b4baa868bde16b3c4bc2505b9baee62b1d6065e8068d', 'win': False, 'depth': 1, 'action': 'jump'}, {'hash': 'sha256:7c1e50031f9df3fd9c31b4baa868bde16b3c4bc2505b9baee62b1d6065e8068d', 'win': False, 'depth': 2, 'action': 'jump'}], 'note': '可达终局全部为失败结局：该局面已不可能通关'}}]
== 4. LLM 生成器在无端点时如实返回 None，不编造补丁 ==
  PASS  无端点时不产出补丁  [缺少配置: base_url,api_key]
== 5. 「修好了」这个词的三条腿：回归必须进布尔值，不能只进备注 ==
  PASS  植入回归 ⇒ 判红（旧代码这里会判绿）  [["引入回归：其余种子出现新缺陷 {'crash': 2}"]]
  PASS  判红要说清是哪条腿  [["引入回归：其余种子出现新缺陷 {'crash': 2}"]]
  PASS  其余种子跑炸也不算修好  [["其余种子有 3 局跑炸 —— 崩溃不是'修好了'的一部分"]]
  PASS  缺陷仍在原位 ⇒ 判红
  PASS  三条腿都过 ⇒ 判绿（正向对照，防我把判据写死成恒红）  [['缺陷判据不再开火']]
  PASS  真夹具那一次仍然判绿（说明新布尔没被写死成恒红）  [缺陷判据不再开火; 补丁由人工提供，本次验证的是验证机器本身，不是模型的修复能力]
  PASS  真夹具的回归读数干净  [{"seeds": 5, "defects": {}, "errors": 0}]
== 6. 复现包 ingestion 结构校验：坏包干净拒绝，真实合法包仍接受 ==
  PASS  缺 game 键被干净拒绝  [缺 game 对象（或类型错）]
  PASS  缺 initial_state.seed 被干净拒绝  [缺 initial_state.seed（整数）]
  PASS  缺 initial_state.hash 被干净拒绝  [缺 initial_state.hash（非空字符串）]
  PASS  缺 actions 被干净拒绝  [缺 actions（非空动作序列）]
  PASS  缺 defect.signature 被干净拒绝  [缺 defect.signature（非空字符串）]
  PASS  game 类型错（非 dict）被干净拒绝  [缺 game 对象（或类型错）]
  PASS  actions 类型错（非 list）被干净拒绝  [缺 actions（非空动作序列）]
  PASS  空 actions 被干净拒绝  [缺 actions（非空动作序列）]
  PASS  seed 类型错（非 int）被干净拒绝  [缺 initial_state.seed（整数）]
  PASS  action 项缺 hash_after 被干净拒绝  [actions[0].hash_after 必须是字符串]
  PASS  真实合法包仍被接受（正对照，防恒红把合法包也拒了）
== 6b. UI ingestion（do_replay/do_fix）同样干净拒绝，不在坏包上开浏览器 ==
  PASS  do_replay 缺 game 干净拒绝（不 KeyError 崩）  [复现包结构不完整：`缺 game 对象（或类型错）`]
  PASS  do_fix 缺 game 干净拒绝（不裸崩）  [复现包结构不完整：`缺 game 对象（或类型错）`]
== 6c. replay_repeat ingestion 同样干净拒绝坏包（堵 tools/replay_repeat.py:97 裸 json.loads 旁路） ==
输入快照 dummy.har：15 B / sha256=0ef36482f5ea57d9…
  PASS  replay_repeat 坏包干净拒绝（不 KeyError 裸崩）  [缺 initial_state 对象（或类型错）]
输入快照 dummy.har：15 B / sha256=0ef36482f5ea57d9…
  cee30306021d9582 第 1 遍 rc=0 1/1 hashes_match=True

已写 D:\AI游戏比赛\repo-upload-safety\out\fix-work\schema\replay_repeat\repeat.json：1 枚包 × 1 遍；不一致 0 枚
  PASS  replay_repeat 好包仍被接受（正对照，防恒红）  [rc=0]

M2 修复闭环全部通过
```

## task-6-real-not-run.log

```text
not_run: model_config_unavailable
```

## task-6-real-report-safety.log

```text
status=not_run
rate_key_absent=True
forbidden_keys_absent=True
```

## task-6-red.log

```text
Traceback (most recent call last):
  File "D:\AI游戏比赛\repo-upload-safety\tests\m12_fix_benchmark.py", line 20, in <module>
    from benchmark import fixes
ImportError: cannot import name 'fixes' from 'benchmark' (D:\AI游戏比赛\repo-upload-safety\benchmark\__init__.py)
```

## task-6-report-audit.log

```text
report_sections=OK
source_hashes=OK
recorded_rcs=OK
test_counts=OK
real_not_run_shape=OK
fixer_scope=single_constant
```

## task-6-safety-negative.log

```text
test_prompt_version_is_exposed_without_changing_proposer_name (__main__.SafetyTests.test_prompt_version_is_exposed_without_changing_proposer_name) ... ok
test_safe_error_never_returns_exception_text (__main__.SafetyTests.test_safe_error_never_returns_exception_text) ... ok
test_no_patch_with_client_failure_is_model_error_and_redacts_notes (__main__.BatchTests.test_no_patch_with_client_failure_is_model_error_and_redacts_notes) ... ok
test_runtime_exception_with_http_failure_is_model_error (__main__.BatchTests.test_runtime_exception_with_http_failure_is_model_error) ... ok
test_sample_exceptions_do_not_interrupt_batch_and_hide_messages (__main__.BatchTests.test_sample_exceptions_do_not_interrupt_batch_and_hide_messages) ... ok

----------------------------------------------------------------------
Ran 5 tests in 0.041s

OK
```

## task-6-sha256.log

```text
63fc6eb6ac32bed045aab1cbec870bf26801c69ec744d11ce59f18bd33e9e816  benchmark/fixes.py
29b698147c61354f7aaf9bb1f9bea84bfbb7b5aae9bb06f4b506a21ab1a57aac  tests/m12_fix_benchmark.py
0497e918404a23ad28c318f11ffa38218a6eaecc68a70a2295dd1cc13134b8bf  playtest/fixer.py
05aa91ff72d2aa55e1865d715184b6f29e9d03e1e06d6fb7cff7f98ff7a13210  out/fix-benchmark.json
```

## task-6-availability.rc

```text
0
```

## task-6-controller-diff-check.rc

```text
0
```

## task-6-controller-m12.rc

```text
0
```

## task-6-controller-m2.rc

```text
0
```

## task-6-controller-real-not-run.rc

```text
2
```

## task-6-diff-check.rc

```text
0
```

## task-6-green-m12-attempt1.rc

```text
1
```

## task-6-green-m12-attempt2.rc

```text
1
```

## task-6-green-m12.rc

```text
0
```

## task-6-green-m2.rc

```text
0
```

## task-6-real-not-run.rc

```text
2
```

## task-6-real-report-safety.rc

```text
0
```

## task-6-red.rc

```text
1
```

## task-6-report-audit.rc

```text
0
```

## task-6-safety-negative.rc

```text
0
```

## task-6-sha256.rc

```text
0
```

## out/fix-benchmark.json

```json
{
  "schema": "playtest-fix-benchmark/1",
  "status": "not_run",
  "started_at": "2026-11-25T20:58:33.647395+00:00",
  "finished_at": "2026-11-25T20:58:33.647444+00:00",
  "suite_sha256": "edb211f15b98c29098d454c0b1d61ee8d01453f75c704b71e496f35b5e5c0567",
  "model": "Qwen/Qwen3.5-35B-A3B",
  "temperature": 0.2,
  "max_tokens": 400,
  "timeout_s": 90.0,
  "prompt_version": "fix-proposer/1",
  "preflight": [],
  "samples": [],
  "summary": {
    "total": 0,
    "successes": 0,
    "outcome_counts": {
      "success": 0,
      "defect_remains": 0,
      "regression_defect": 0,
      "regression_error": 0,
      "no_patch": 0,
      "invalid_patch": 0,
      "model_error": 0,
      "unexpected_error": 0
    },
    "attempts_per_sample": 1,
    "average_calls_per_sample": null,
    "average_prompt_tokens_per_sample": null,
    "average_completion_tokens_per_sample": null,
    "average_total_ms_per_sample": null
  },
  "not_run_reason": "model_config_unavailable"
}```
