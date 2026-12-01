"""M12 固定批次修复评测：纯逻辑、fake 边界与安全负控，不启动浏览器或联网。"""
from __future__ import annotations

import hashlib
import io
import json
import pathlib
import sys
import tempfile
import unittest
from contextlib import contextmanager, redirect_stdout
from dataclasses import FrozenInstanceError, asdict
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import HTTPError, URLError

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from benchmark import fixes
from playtest import agent, detectors
from playtest.env import Snapshot
from playtest.fixer import (FixResult, LLMProposer, PatchRejected, apply_patch, fix,
                            fix_verdict, rerun_defect)
from playtest.llm import CallStat
from playtest.trace import PackValidationError, validate_pack
from tools.certify import source_digest

EXPECTED_SUITE = [
    {"sample_id": "blocky-unwinnable", "game": "blocky-jump", "query": "?maxgap=6",
     "seed": 20261105, "expected_kind": "unwinnable", "policy": "oracle"},
    {"sample_id": "maze-softlock", "game": "maze-exit", "query": "?plant=keywall",
     "seed": 20261105, "expected_kind": "softlock", "policy": "oracle"},
    {"sample_id": "clicker-deadend", "game": "clicker-quest", "query": "?plant=deadend",
     "seed": 20261105, "expected_kind": "ui_dead_end", "policy": "sweep"},
]
EXPECTED_SUITE_SHA256 = "edb211f15b98c29098d454c0b1d61ee8d01453f75c704b71e496f35b5e5c0567"
OUTCOMES = (
    "success", "defect_remains", "regression_defect", "regression_error",
    "no_patch", "invalid_patch", "model_error", "unexpected_error", "inconclusive",
)
SECRET_BODY = "SYNTHETIC_PRIVATE_ERROR_BODY"


def result(*, ok: bool = False, patch_data: dict | None = None,
           after: dict | None = None, regression: dict | None = None,
           notes: list[str] | None = None) -> FixResult:
    return FixResult(
        ok=ok, proposer="llm", patch=patch_data or {},
        defect_before={"kind": "unwinnable"}, defect_after=after,
        regression=regression or {}, notes=notes or [],
    )


def baseline(sample: fixes.FixSample) -> dict:
    return {
        **asdict(sample), "error": None, "defect_kind": sample.expected_kind,
        "pack": {"defect": {"kind": sample.expected_kind},
                 "initial_state": {"seed": sample.seed}},
    }


class FakeConfig:
    def __init__(self, available: bool = True) -> None:
        self._available = available
        self.model = "fake-model"
        self.temperature = 0.2
        self.max_tokens = 400
        self.timeout_s = 90.0

    def available(self) -> bool:
        return self._available


class FakeClient:
    instances: list["FakeClient"] = []

    def __init__(self) -> None:
        self.cfg = FakeConfig()
        self.stat = CallStat(calls=10, total_ms=1000)
        self.complete_calls = 0
        self.instances.append(self)

    def complete(self, *args, **kwargs):
        self.complete_calls += 1
        raise AssertionError("pure tests must not call a model endpoint")


class FakeProposer:
    def __init__(self, client: FakeClient) -> None:
        self.client = client
        self.name = "llm"


@contextmanager
def batch_paths():
    with tempfile.TemporaryDirectory(prefix="task-6-m12-") as tmp:
        root = pathlib.Path(tmp)
        with patch.multiple(
            fixes, ROOT=root,
            REPORT_PATH=root / "out" / "fix-benchmark.json",
            PACK_DIR=root / "out" / "fix-benchmark" / "packs",
        ):
            yield root


def fake_episode(url: str, seed: int, policy, max_steps: int) -> SimpleNamespace:
    sample = next(s for s in fixes.SUITE if fixes.url_for(s.game, s.query) == url)
    return SimpleNamespace(
        error=None, defect={"kind": sample.expected_kind},
        pack={"defect": {"kind": sample.expected_kind},
              "initial_state": {"seed": seed}},
    )


def successful_fix(game_dir, pack, proposer, workdir, regression_seeds=None):
    stat = proposer.client.stat
    stat.calls += 2
    stat.failures += 0
    stat.total_prompt_tokens += 30
    stat.total_completion_tokens += 10
    stat.total_ms += 450
    return result(
        ok=True,
        patch_data={"path": "index.html", "old": "a", "new": "b", "explanation": "fake"},
        regression={"seeds": len(regression_seeds or []), "defects": {}, "errors": 0},
    )


class ClassificationTests(unittest.TestCase):
    def test_all_fix_result_branches_are_classified(self) -> None:
        cases = [
            (result(ok=True, after={"kind": "unwinnable"}), "success"),
            (result(after={"kind": "unwinnable"}), "defect_remains"),
            (result(regression={"defects": {"crash": 1}}), "regression_defect"),
            (result(regression={"errors": 1}), "regression_error"),
            (result(), "no_patch"),
            (result(patch_data={"path": "index.html", "old": "a", "new": "b"}),
             "unexpected_error"),
            (FixResult(False, "llm", {"path": "index.html", "old": "a", "new": "b"},
                       {"kind": "unwinnable"}, None, defect_check="inconclusive",
                       defect_check_reason="truncated"),
             "inconclusive"),
        ]
        for value, expected in cases:
            with self.subTest(expected=expected):
                self.assertEqual(fixes.classify_outcome(value), expected)

    def test_denominator_includes_every_outcome_once(self) -> None:
        summary = fixes.summarize([
            {"outcome": "success"}, {"outcome": "no_patch"}, {"outcome": "invalid_patch"},
        ])
        self.assertEqual(summary["single_attempt_success_rate"], 1 / 3)
        self.assertEqual(summary["total"], 3)
        self.assertEqual(sum(summary["outcome_counts"].values()), 3)
        self.assertEqual(summary["attempts_per_sample"], 1)
        self.assertNotIn("average_rounds", summary)

    def test_outcome_counts_always_include_nine_categories(self) -> None:
        summary = fixes.summarize([{"outcome": "success"}])
        self.assertEqual(tuple(summary["outcome_counts"]), OUTCOMES)
        self.assertEqual(summary["outcome_counts"]["success"], 1)
        self.assertEqual(summary["outcome_counts"]["model_error"], 0)

    def test_empty_batch_has_no_success_rate(self) -> None:
        summary = fixes.summarize([])
        self.assertIsNone(summary["single_attempt_success_rate"])
        self.assertEqual(summary["total"], 0)
        self.assertEqual(sum(summary["outcome_counts"].values()), 0)
        self.assertIsNone(summary["attempts_per_sample"])
        self.assertNotIn("average_rounds", summary)

    def test_cost_delta_and_average_use_delta_calls(self) -> None:
        before = CallStat(calls=10, failures=3, total_ms=1000,
                          total_prompt_tokens=100, total_completion_tokens=40)
        after = CallStat(calls=13, failures=5, total_ms=1450,
                         total_prompt_tokens=130, total_completion_tokens=50)
        before_snapshot = {**before.as_dict(), "total_ms": before.total_ms}
        after_snapshot = {**after.as_dict(), "total_ms": after.total_ms}
        delta = fixes.stat_delta(before_snapshot, after_snapshot)
        self.assertEqual(delta, {
            "calls": 3, "failures": 2, "prompt_tokens": 30,
            "completion_tokens": 10, "total_ms": 450,
        })
        summary = fixes.summarize([
            {"outcome": "success", "cost": delta},
            {"outcome": "no_patch", "cost": {**delta, "calls": 0}},
            {"outcome": "invalid_patch", "cost": {**delta, "calls": 6}},
        ])
        self.assertEqual(summary["average_calls_per_sample"], 3)
        self.assertEqual(summary["average_prompt_tokens_per_sample"], 30)
        self.assertEqual(summary["average_completion_tokens_per_sample"], 10)
        self.assertEqual(summary["average_total_ms_per_sample"], 450)


class DefectCheckOutcomeTests(unittest.TestCase):
    def test_probe_outcome_separates_clear_from_inconclusive(self) -> None:
        outcome_fn = getattr(detectors, "probe_deadend_outcome", None)
        self.assertIsNotNone(outcome_fn, "missing explicit probe outcome API")
        snap = Snapshot(frame=0, hash="h:0", data={})
        cases = [
            ({"terminals": [{"win": True}], "states_seen": 1, "truncated": False}, "clear"),
            ({"terminals": [], "states_seen": 1, "truncated": True}, "inconclusive"),
            ({"terminals": [], "states_seen": 2, "truncated": False,
              "distinct_positions": 1, "distinct_full": 2}, "inconclusive"),
            ({"terminals": [], "states_seen": 0, "truncated": False,
              "distinct_positions": 0, "distinct_full": 0}, "defect"),
        ]
        for reachability, expected in cases:
            with self.subTest(expected=expected), patch.object(
                    detectors, "reachability", return_value=reachability):
                self.assertEqual(outcome_fn(object(), snap)["status"], expected)

    def test_terminal_probe_is_not_silently_clear(self) -> None:
        outcome_fn = getattr(detectors, "probe_deadend_outcome", None)
        self.assertIsNotNone(outcome_fn, "missing explicit probe outcome API")
        snap = Snapshot(frame=1, hash="h:1", data={}, over=True)
        with patch.object(detectors, "reachability", side_effect=AssertionError("must not probe")):
            outcome = outcome_fn(object(), snap)
        self.assertEqual(outcome["status"], "inconclusive")
        self.assertEqual(outcome["reason"], "terminal")

    def test_fix_verdict_rejects_inconclusive_even_with_clean_regression(self) -> None:
        try:
            ok, why = fix_verdict(None, {"seeds": 5, "defects": {}, "errors": 0},
                                  "inconclusive", "truncated")
        except TypeError as exc:
            self.fail(f"fix_verdict lacks explicit check status: {exc}")
        self.assertFalse(ok)
        self.assertTrue(any("不可判定" in note for note in why), why)

    def test_fix_uses_explicit_clear_and_inconclusive_outcomes(self) -> None:
        for outcome, expected_ok, expected_status in (
            ({"status": "clear"}, True, "clear"),
            ({"status": "inconclusive", "reason": "truncated"}, False, "inconclusive"),
        ):
            with self.subTest(status=expected_status), tempfile.TemporaryDirectory() as td:
                root = pathlib.Path(td)
                game = root / "game"
                game.mkdir()
                (game / "index.html").write_text("a", encoding="utf-8")
                proposer = SimpleNamespace(
                    name="manual", propose=lambda pack, sources: {
                        "path": "index.html", "old": "a", "new": "b"},
                )
                pack = {"defect": {"kind": "softlock", "signature": "fixture"},
                        "initial_state": {"seed": 1}}
                with patch("playtest.fixer.rerun_defect", return_value=outcome), \
                        patch("playtest.fixer.regression", return_value={
                            "seeds": 5, "defects": {}, "errors": 0}):
                    value = fix(game, pack, proposer, root / "work")
                self.assertEqual(value.ok, expected_ok)
                self.assertEqual(getattr(value, "defect_check", None), expected_status)
                self.assertIsNone(value.defect_after)

    def test_diagnose_outcome_surfaces_crash_and_nonwin_terminal(self) -> None:
        diagnose_outcome = getattr(agent, "diagnose_outcome", None)
        self.assertIsNotNone(diagnose_outcome, "missing explicit diagnose outcome API")
        for snap, expected_status, expected_kind in (
            (Snapshot(frame=1, hash="h:1", data={}, errors=1), "defect", "crash"),
            (Snapshot(frame=1, hash="h:1", data={}, over=True), "inconclusive", None),
            (Snapshot(frame=1, hash="h:1", data={}, over=True, win=True), "clear", None),
        ):
            class FakeEnv:
                def __init__(self, *args, **kwargs):
                    self.value = snap

                def start(self):
                    return None

                def reset(self, seed):
                    return None

                def step(self, action):
                    return self.value

                def read(self):
                    return self.value

                def close(self):
                    return None

            with self.subTest(status=expected_status), patch.object(agent, "BrowserEnv", FakeEnv), \
                    patch.object(detectors, "probe_deadend_outcome", return_value={
                        "status": "clear", "defect": None}) as probe:
                outcome = diagnose_outcome("file:///fixture", 1, [])
            self.assertEqual(outcome["status"], expected_status)
            self.assertEqual((outcome.get("defect") or {}).get("kind"), expected_kind)
            if expected_status == "defect":
                probe.assert_not_called()

    def test_rerun_defect_converts_execution_exception_to_inconclusive(self) -> None:
        pack = {"defect": {"kind": "softlock", "detail": {}},
                "initial_state": {"seed": 1}, "actions": []}
        with patch("playtest.fixer.diagnose_outcome", side_effect=RuntimeError("secret detail")):
            outcome = rerun_defect("file:///fixture", pack)
        self.assertEqual(outcome["status"], "inconclusive")
        self.assertEqual(outcome["reason"], "execution_error")
        self.assertNotIn("secret detail", json.dumps(outcome))


class SuiteAndPreflightTests(unittest.TestCase):
    def test_suite_is_frozen_ordered_and_hash_pinned(self) -> None:
        self.assertIsInstance(fixes.SUITE, tuple)
        self.assertEqual([asdict(s) for s in fixes.SUITE], EXPECTED_SUITE)
        self.assertEqual(fixes.suite_sha256(), EXPECTED_SUITE_SHA256)
        with self.assertRaises(FrozenInstanceError):
            fixes.SUITE[0].seed = 1

    def test_valid_baselines_pass_preflight(self) -> None:
        self.assertEqual(fixes.preflight([baseline(s) for s in fixes.SUITE]), [])

    def test_preflight_rejects_each_required_mismatch(self) -> None:
        mutations = [
            ("sample_id", "unknown"), ("error", "browser failed"),
            ("defect_kind", "crash"), ("pack", None), ("policy", "random"),
            ("seed", 20261106), ("query", "?plant=none"), ("expected_kind", "crash"),
        ]
        for field, value in mutations:
            rows = [baseline(s) for s in fixes.SUITE]
            rows[1][field] = value
            with self.subTest(field=field):
                problems = fixes.preflight(rows)
                self.assertTrue(problems)
                self.assertIn("maze-softlock", " ".join(problems))

    def test_preflight_rejects_duplicate_and_missing_samples(self) -> None:
        rows = [baseline(s) for s in fixes.SUITE]
        rows[1]["sample_id"] = rows[0]["sample_id"]
        problems = fixes.preflight(rows)
        self.assertTrue(any("duplicate" in p.lower() for p in problems))
        self.assertTrue(any("maze-softlock" in p and "missing" in p.lower() for p in problems))

    def test_one_bad_baseline_prevents_every_proposer_call(self) -> None:
        FakeClient.instances.clear()
        proposer_calls = []

        def proposer_factory(client):
            proposer_calls.append(client)
            return FakeProposer(client)

        def bad_episode(url, seed, policy, max_steps):
            episode = fake_episode(url, seed, policy, max_steps)
            if "maze-exit" in url:
                episode.defect = {"kind": "unwinnable"}
            return episode

        with batch_paths() as root, patch.object(fixes, "run_episode", bad_episode):
            rc, report = fixes.run_batch(FakeClient, proposer_factory)
        self.assertEqual(rc, 2)
        self.assertEqual(report["status"], "not_run")
        self.assertEqual(report["not_run_reason"], "baseline_preflight_failed")
        self.assertTrue(report["preflight"])
        self.assertEqual(proposer_calls, [])
        self.assertNotIn("single_attempt_success_rate", report["summary"])
        self.assertFalse((root / "out" / "fix-benchmark" / "packs").exists())


class BatchTests(unittest.TestCase):
    def setUp(self) -> None:
        FakeClient.instances.clear()

    def test_unavailable_model_writes_not_run_without_browser_or_calls(self) -> None:
        def unavailable_client():
            client = FakeClient()
            client.cfg = FakeConfig(available=False)
            client.stat = CallStat()
            return client

        with batch_paths() as root, \
                patch.object(fixes, "run_episode", side_effect=AssertionError("browser started")), \
                redirect_stdout(io.StringIO()):
            rc, report = fixes.run_batch(unavailable_client, FakeProposer)
            report_exists = (root / "out" / "fix-benchmark.json").is_file()
        self.assertEqual(rc, 2)
        self.assertEqual(report["status"], "not_run")
        self.assertEqual(report["not_run_reason"], "model_config_unavailable")
        self.assertNotIn("single_attempt_success_rate", report["summary"])
        self.assertEqual(report["samples"], [])
        self.assertEqual(FakeClient.instances[0].complete_calls, 0)
        self.assertEqual(FakeClient.instances[0].stat.calls, 0)
        self.assertTrue(report_exists)

    def test_empty_suite_is_not_run_not_zero_percent(self) -> None:
        with batch_paths(), patch.object(fixes, "SUITE", ()), \
                patch.object(fixes, "run_episode", side_effect=AssertionError("browser started")), \
                redirect_stdout(io.StringIO()):
            rc, report = fixes.run_batch(FakeClient, FakeProposer)
        self.assertEqual(rc, 2)
        self.assertEqual(report["status"], "not_run")
        self.assertEqual(report["not_run_reason"], "empty_suite")
        self.assertNotIn("single_attempt_success_rate", report["summary"])

    def test_completed_batch_uses_fresh_clients_delta_cost_and_pack_hashes(self) -> None:
        events = []
        fix_calls = []

        def episode(url, seed, policy, max_steps):
            events.append(("baseline", pathlib.Path(url.split("?")[0]).parent.name))
            self.assertEqual(max_steps, 120)
            self.assertEqual(policy.name, next(s.policy for s in fixes.SUITE
                                               if fixes.url_for(s.game, s.query) == url))
            return fake_episode(url, seed, policy, max_steps)

        def fix_spy(game_dir, pack, proposer, workdir, regression_seeds=None, **kwargs):
            events.append(("fix", game_dir.name))
            fix_calls.append((proposer.client, list(regression_seeds or [])))
            return successful_fix(game_dir, pack, proposer, workdir, regression_seeds)

        stdout = io.StringIO()
        with batch_paths() as root, patch.object(fixes, "run_episode", episode), \
                patch.object(fixes, "fix", fix_spy), redirect_stdout(stdout):
            rc, report = fixes.run_batch(FakeClient, FakeProposer)
            pack_bytes = {
                row["sample_id"]: (root / row["baseline"]["pack_path"]).read_bytes()
                for row in report["samples"]
            }
            serialized = (root / "out" / "fix-benchmark.json").read_text(encoding="utf-8")
        self.assertEqual(rc, 0)
        self.assertEqual(report["schema"], "playtest-fix-benchmark/2")
        self.assertEqual(report["status"], "completed")
        self.assertEqual(report["suite_sha256"], EXPECTED_SUITE_SHA256)
        self.assertEqual(report["prompt_version"], "fix-proposer/2")
        self.assertEqual(report["model"], "fake-model")
        self.assertEqual(report["temperature"], 0.2)
        self.assertEqual(report["max_tokens"], 400)
        self.assertEqual(report["timeout_s"], 90.0)
        self.assertEqual(report["preflight"], [])
        self.assertEqual([e[0] for e in events], ["baseline"] * 3 + ["fix"] * 3)
        self.assertEqual(len({id(client) for client, _ in fix_calls}), 3)
        self.assertIs(fix_calls[0][0], FakeClient.instances[0])
        self.assertEqual(len(FakeClient.instances), 3)
        for sample, row, (_, seeds) in zip(fixes.SUITE, report["samples"], fix_calls):
            self.assertEqual(row["sample_id"], sample.sample_id)
            self.assertEqual(row["seed"], sample.seed)
            self.assertEqual(seeds, [sample.seed + i for i in range(1, 6)])
            self.assertEqual(row["regression_seeds"], seeds)
            self.assertEqual(row["outcome"], "success")
            self.assertEqual(row["cost"], {
                "calls": 2, "failures": 0, "prompt_tokens": 30,
                "completion_tokens": 10, "total_ms": 450,
            })
            self.assertIsNone(row["error"])
            self.assertTrue(row["result"]["ok"])
            rel = f"out/fix-benchmark/packs/{sample.sample_id}.json"
            self.assertEqual(row["baseline"]["pack_path"], rel)
            self.assertEqual(row["baseline"]["pack_sha256"], hashlib.sha256(pack_bytes[sample.sample_id]).hexdigest())
        self.assertEqual(report["summary"]["single_attempt_success_rate"], 1.0)
        self.assertEqual(report["summary"]["average_calls_per_sample"], 2)
        self.assertIn("3/3", stdout.getvalue())
        self.assertNotIn("last_error", serialized)
        self.assertNotIn("avg_ms", serialized)
        self.assertNotIn("api_key", serialized)
        self.assertNotIn("base_url", serialized)

    def test_sample_exceptions_do_not_interrupt_batch_and_hide_messages(self) -> None:
        calls = []

        def fix_spy(game_dir, pack, proposer, workdir, regression_seeds=None, **kwargs):
            calls.append(game_dir.name)
            if game_dir.name == "blocky-jump":
                raise ValueError(SECRET_BODY)
            if game_dir.name == "maze-exit":
                return successful_fix(game_dir, pack, proposer, workdir, regression_seeds)
            raise RuntimeError(SECRET_BODY)

        with batch_paths() as root, patch.object(fixes, "run_episode", fake_episode), \
                patch.object(fixes, "fix", fix_spy), redirect_stdout(io.StringIO()):
            rc, report = fixes.run_batch(FakeClient, FakeProposer)
            serialized = (root / "out" / "fix-benchmark.json").read_text(encoding="utf-8")
        self.assertEqual(rc, 0)
        self.assertEqual(calls, ["blocky-jump", "maze-exit", "clicker-quest"])
        self.assertEqual([r["outcome"] for r in report["samples"]],
                         ["invalid_patch", "success", "unexpected_error"])
        self.assertEqual([r["error"] for r in report["samples"]],
                         ["ValueError", None, "RuntimeError"])
        self.assertIsNone(report["samples"][0]["result"])
        self.assertEqual(report["summary"]["single_attempt_success_rate"], 1 / 3)
        self.assertNotIn(SECRET_BODY, serialized)

    def test_invalid_patch_reports_validation_codes_without_source_text(self) -> None:
        proposals = iter((
            {"path": "index.html", "old": "空操作 SECRET_SOURCE_LINE", "new": "after"},
            {"path": "unlisted-game.js", "old": "before", "new": "after"},
            {"path": "index.html", "old": "before", "new": "before"},
        ))

        def proposer_factory(client):
            proposal = next(proposals)
            return SimpleNamespace(name="llm", client=client,
                                   propose=lambda pack, sources, feedback=None: proposal)

        with batch_paths() as root, patch.object(fixes, "run_episode", fake_episode), \
                patch("playtest.fixer.rerun_defect") as rerun, \
                patch("playtest.fixer.regression") as regress, redirect_stdout(io.StringIO()):
            for sample in fixes.SUITE:
                game = root / "games" / sample.game
                game.mkdir(parents=True)
                (game / "index.html").write_bytes(b"before")
            rc, report = fixes.run_batch(FakeClient, proposer_factory)
            serialized = (root / "out" / "fix-benchmark.json").read_text(encoding="utf-8")
        self.assertEqual(rc, 0)
        self.assertEqual([row["outcome"] for row in report["samples"]], ["invalid_patch"] * 3)
        self.assertEqual([row["error_code"] for row in report["samples"]],
                         ["anchor_not_unique", "patch_path_not_allowed", "patch_is_noop"])
        self.assertNotIn("SECRET_SOURCE_LINE", serialized)
        self.assertNotIn("unlisted-game.js", serialized)
        rerun.assert_not_called()
        regress.assert_not_called()

    def test_unclassified_value_error_still_has_a_reason_code(self) -> None:
        def fix_spy(game_dir, pack, proposer, workdir, regression_seeds=None, **kwargs):
            raise ValueError(f"{SECRET_BODY} mentions 空操作")

        with batch_paths() as root, patch.object(fixes, "run_episode", fake_episode), \
                patch.object(fixes, "fix", fix_spy), redirect_stdout(io.StringIO()):
            rc, report = fixes.run_batch(FakeClient, FakeProposer)
            serialized = (root / "out" / "fix-benchmark.json").read_text(encoding="utf-8")
        self.assertEqual(rc, 0)
        row = report["samples"][0]
        self.assertEqual(row["outcome"], "invalid_patch")
        self.assertEqual(row["error_code"], "patch_rejected")
        self.assertNotIn(SECRET_BODY, serialized)

    def test_no_patch_with_client_failure_is_model_error_and_redacts_notes(self) -> None:
        def failed_fix(game_dir, pack, proposer, workdir, regression_seeds=None, **kwargs):
            stat = proposer.client.stat
            stat.calls += 1
            stat.failures += 1
            stat.last_error = f"HTTPError 429: {SECRET_BODY}"
            return result(notes=[stat.last_error])

        with batch_paths() as root, patch.object(fixes, "run_episode", fake_episode), \
                patch.object(fixes, "fix", failed_fix), redirect_stdout(io.StringIO()):
            rc, report = fixes.run_batch(FakeClient, FakeProposer)
            serialized = (root / "out" / "fix-benchmark.json").read_text(encoding="utf-8")
        self.assertEqual(rc, 0)
        self.assertEqual([r["outcome"] for r in report["samples"]], ["model_error"] * 3)
        self.assertEqual([r["error"] for r in report["samples"]], ["HTTP 429"] * 3)
        self.assertEqual(report["samples"][0]["result"]["notes"], ["HTTP 429"])
        self.assertNotIn(SECRET_BODY, serialized)
        self.assertNotIn("last_error", serialized)

    def test_runtime_exception_with_http_failure_is_model_error(self) -> None:
        def failed_fix(game_dir, pack, proposer, workdir, regression_seeds=None, **kwargs):
            proposer.client.stat.failures += 1
            proposer.client.stat.last_error = f"HTTPError 503: {SECRET_BODY}"
            raise RuntimeError(SECRET_BODY)

        with batch_paths(), patch.object(fixes, "run_episode", fake_episode), \
                patch.object(fixes, "fix", failed_fix), redirect_stdout(io.StringIO()):
            rc, report = fixes.run_batch(FakeClient, FakeProposer)
        self.assertEqual(rc, 0)
        self.assertEqual([r["outcome"] for r in report["samples"]], ["model_error"] * 3)
        self.assertEqual([r["error"] for r in report["samples"]], ["HTTP 503"] * 3)


class BatchHistoryTests(unittest.TestCase):
    def test_existing_report_is_archived_before_overwrite(self) -> None:
        def fix_spy(game_dir, pack, proposer, workdir, regression_seeds=None, **kwargs):
            return successful_fix(game_dir, pack, proposer, workdir, regression_seeds)

        with batch_paths() as root:
            report_path = root / "out" / "fix-benchmark.json"
            report_path.parent.mkdir(parents=True)
            previous = b'{"historical": true}\n'
            report_path.write_bytes(previous)
            with patch.object(fixes, "run_episode", fake_episode), \
                    patch.object(fixes, "fix", fix_spy), redirect_stdout(io.StringIO()):
                rc, report = fixes.run_batch(FakeClient, FakeProposer)
            archives = list((root / "out" / "history").glob("*.json"))
            self.assertEqual(rc, 0)
            self.assertEqual(report["status"], "completed")
            self.assertEqual(len(archives), 1)
            self.assertEqual(archives[0].read_bytes(), previous)

    def test_completed_batch_records_attempts_and_first_outcome(self) -> None:
        attempts = [
            {"attempt": 1, "result": {"ok": False, "patch": {},
             "defect_after": None, "regression": {}, "notes": []},
             "error_code": "anchor_not_unique", "cost": {"calls": 1}},
            {"attempt": 2, "result": {"ok": True, "patch": {"path": "index.html"},
             "defect_after": None, "regression": {"defects": {}, "errors": 0}, "notes": []},
             "error_code": None, "cost": {"calls": 1}},
        ]

        def fix_spy(game_dir, pack, proposer, workdir, regression_seeds=None, **kwargs):
            value = successful_fix(game_dir, pack, proposer, workdir, regression_seeds)
            value.attempts = [SimpleNamespace(to_json=lambda item=item: item) for item in attempts]
            return value

        with batch_paths(), patch.object(fixes, "run_episode", fake_episode), \
                patch.object(fixes, "fix", fix_spy), redirect_stdout(io.StringIO()):
            rc, report = fixes.run_batch(FakeClient, FakeProposer)

        self.assertEqual(rc, 0)
        row = report["samples"][0]
        self.assertEqual(row["attempts"], attempts)
        self.assertEqual(row["first_attempt_outcome"], "invalid_patch")
        self.assertEqual(row["outcome"], "success")
        self.assertEqual(report["summary"]["single_attempt_success_rate"], 0.0)
        self.assertEqual(report["summary"]["repaired_success_rate"], 1.0)
        self.assertEqual(report["summary"]["revision_recovered_count"], 3)


class FeedbackLoopTests(unittest.TestCase):
    def test_fix_retries_rejected_patch_with_structured_feedback(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            game = root / "game"
            game.mkdir()
            (game / "index.html").write_text("before", encoding="utf-8")
            proposals = iter((
                {"path": "index.html", "old": "missing", "new": "after"},
                {"path": "index.html", "old": "before", "new": "after"},
            ))
            feedback_calls = []
            stat = CallStat()

            def propose(pack, sources, feedback=None):
                feedback_calls.append(feedback)
                stat.calls += 1
                return next(proposals)

            proposer = SimpleNamespace(
                name="llm", client=SimpleNamespace(stat=stat), propose=propose,
            )
            pack = {"defect": {"kind": "deadend"}, "initial_state": {"seed": 1}}
            with patch("playtest.fixer.rerun_defect", return_value={"status": "clear", "defect": None}), \
                    patch("playtest.fixer.regression", return_value={"defects": {}, "errors": 0}):
                value = fix(game, pack, proposer, root / "work", max_revisions=2)

            self.assertTrue(value.ok)
            self.assertEqual(len(value.attempts), 2)
            self.assertEqual(value.attempts[0].error_code, "anchor_not_unique")
            self.assertEqual(value.attempts[0].cost["calls"], 1)
            self.assertIsNone(feedback_calls[0])
            self.assertEqual(feedback_calls[1]["attempt"], 1)
            self.assertEqual(feedback_calls[1]["error_code"], "anchor_not_unique")
            self.assertEqual(feedback_calls[1]["rejected_patch"]["path"], "index.html")

    def test_fix_retries_defect_and_regression_feedback(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            game = root / "game"
            game.mkdir()
            (game / "index.html").write_text("before", encoding="utf-8")
            feedback_calls = []
            stat = CallStat()

            def propose(pack, sources, feedback=None):
                feedback_calls.append(feedback)
                stat.calls += 1
                return {"path": "index.html", "old": "before", "new": "after"}

            proposer = SimpleNamespace(
                name="llm", client=SimpleNamespace(stat=stat), propose=propose,
            )
            pack = {"defect": {"kind": "deadend"}, "initial_state": {"seed": 1}}
            defect = {"kind": "ui_dead_end", "signature": "fixture@1", "found_by_step": 3}
            with patch("playtest.fixer.rerun_defect", side_effect=[
                    {"status": "defect", "reason": "ui_dead_end", "defect": defect},
                    {"status": "clear", "defect": None},
                ]), \
                    patch("playtest.fixer.regression", return_value={"defects": {}, "errors": 0}):
                value = fix(game, pack, proposer, root / "work", max_revisions=2)

            self.assertTrue(value.ok)
            self.assertEqual(len(value.attempts), 2)
            self.assertEqual(feedback_calls[1]["attempt"], 1)
            self.assertEqual(feedback_calls[1]["defect_after"]["kind"], "ui_dead_end")
            self.assertEqual(feedback_calls[1]["regression"], {"defects": {}, "errors": 0})

    def test_successful_fix_serializes_attempts_without_recursion(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            game = root / "game"
            game.mkdir()
            (game / "index.html").write_text("before", encoding="utf-8")
            proposer = SimpleNamespace(
                name="manual",
                propose=lambda pack, sources, feedback=None: {
                    "path": "index.html", "old": "before", "new": "after",
                },
            )
            pack = {"defect": {"kind": "deadend"}, "initial_state": {"seed": 1}}
            with patch("playtest.fixer.rerun_defect", return_value={"status": "clear", "defect": None}), \
                    patch("playtest.fixer.regression", return_value={"defects": {}, "errors": 0}):
                value = fix(game, pack, proposer, root / "work")

            data = value.to_json()
            self.assertTrue(data["ok"])
            self.assertEqual(data["attempts"][0]["result"]["ok"], True)
            self.assertNotIn("attempts", data["attempts"][0]["result"])
            json.dumps(data)

    def test_fix_records_attempt_cost_deltas(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            game = root / "game"
            game.mkdir()
            (game / "index.html").write_text("before", encoding="utf-8")
            stat = CallStat(
                calls=10, failures=2, total_ms=100,
                total_prompt_tokens=100, total_completion_tokens=40,
            )
            proposals = iter((
                {"path": "index.html", "old": "missing", "new": "after"},
                {"path": "index.html", "old": "before", "new": "after"},
            ))

            def propose(pack, sources, feedback=None):
                stat.calls += 1
                stat.total_prompt_tokens += 7
                stat.total_completion_tokens += 3
                stat.total_ms += 11
                return next(proposals)

            proposer = SimpleNamespace(
                name="llm", client=SimpleNamespace(stat=stat), propose=propose,
            )
            pack = {"defect": {"kind": "deadend"}, "initial_state": {"seed": 1}}
            with patch("playtest.fixer.rerun_defect", return_value={"status": "clear", "defect": None}), \
                    patch("playtest.fixer.regression", return_value={"defects": {}, "errors": 0}):
                value = fix(game, pack, proposer, root / "work", max_revisions=1)

            self.assertEqual([attempt.cost for attempt in value.attempts], [
                {"calls": 1, "failures": 0, "prompt_tokens": 7,
                 "completion_tokens": 3, "total_ms": 11},
                {"calls": 1, "failures": 0, "prompt_tokens": 7,
                 "completion_tokens": 3, "total_ms": 11},
            ])

    def test_fix_stops_after_two_revisions(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            game = root / "game"
            game.mkdir()
            (game / "index.html").write_text("before", encoding="utf-8")
            calls = []

            def propose(pack, sources, feedback=None):
                calls.append(feedback)
                return {"path": "index.html", "old": "missing", "new": "after"}

            proposer = SimpleNamespace(name="llm", propose=propose)
            pack = {"defect": {"kind": "deadend"}, "initial_state": {"seed": 1}}
            with self.assertRaises(PatchRejected) as caught:
                fix(game, pack, proposer, root / "work", max_revisions=2)

            self.assertEqual(len(calls), 3)
            self.assertEqual(len(caught.exception.attempts), 3)
            self.assertEqual(
                [attempt.error_code for attempt in caught.exception.attempts],
                ["anchor_not_unique"] * 3,
            )

    def test_fix_preserves_attempts_when_later_execution_raises(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            game = root / "game"
            game.mkdir()
            (game / "index.html").write_text("before", encoding="utf-8")
            proposals = iter((
                {"path": "index.html", "old": "missing", "new": "after"},
                {"path": "index.html", "old": "before", "new": "after"},
            ))
            proposer = SimpleNamespace(
                name="llm",
                propose=lambda pack, sources, feedback=None: next(proposals),
            )
            pack = {"defect": {"kind": "deadend"}, "initial_state": {"seed": 1}}
            with patch("playtest.fixer.rerun_defect", side_effect=RuntimeError("browser crashed")):
                with self.assertRaises(RuntimeError) as caught:
                    fix(game, pack, proposer, root / "work", max_revisions=2)

            self.assertEqual(str(caught.exception), "browser crashed")
            self.assertEqual(len(caught.exception.attempts), 2)
            self.assertEqual(caught.exception.attempts[0].error_code, "anchor_not_unique")
            self.assertEqual(caught.exception.attempts[1].error_code, "execution_error")

    def test_fix_does_not_retry_missing_patch(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            game = root / "game"
            game.mkdir()
            (game / "index.html").write_text("before", encoding="utf-8")
            calls = []

            def propose(pack, sources, feedback=None):
                calls.append(feedback)
                return None

            proposer = SimpleNamespace(name="llm", propose=propose)
            pack = {"defect": {"kind": "deadend"}, "initial_state": {"seed": 1}}
            value = fix(game, pack, proposer, root / "work", max_revisions=2)

            self.assertFalse(value.ok)
            self.assertEqual(len(calls), 1)
            self.assertEqual(len(value.attempts), 1)

    def test_summary_separates_first_attempt_and_repaired_success(self) -> None:
        summary = fixes.summarize([
            {"outcome": "success", "first_attempt_outcome": "invalid_patch",
             "attempts": [{}, {}], "cost": {}},
            {"outcome": "no_patch", "first_attempt_outcome": "no_patch",
             "attempts": [{}], "cost": {}},
        ])
        self.assertEqual(summary["single_attempt_success_rate"], 0.0)
        self.assertEqual(summary["repaired_success_rate"], 0.5)
        self.assertEqual(summary["revision_recovered_count"], 1)
        self.assertEqual(summary["attempts_per_sample"], 1.5)


class SafetyTests(unittest.TestCase):
    def test_validate_pack_rejects_null_defect_detail(self) -> None:
        pack = {
            "game": {"url": "file:///game/index.html"},
            "initial_state": {"seed": 1, "hash": "initial"},
            "actions": [{"action": "wait", "hash_after": "after"}],
            "defect": {"kind": "unwinnable", "signature": "fixture@1", "detail": None},
        }
        with self.assertRaises(PackValidationError):
            validate_pack(pack)

    def test_validate_pack_rejects_malformed_persistent_storage(self) -> None:
        pack = {
            "game": {"url": "file:///game/index.html"},
            "initial_state": {"seed": 1, "hash": "initial"},
            "actions": [{"action": "wait", "hash_after": "after"}],
            "defect": {"kind": "unwinnable", "signature": "fixture@1"},
        }
        for persistent in (
            "bad", [], 1, True,
            {"localStorage": "bad"}, {"localStorage": []},
            {"sessionStorage": "bad"}, {"sessionStorage": []},
            {"localStorage": {"key": {}}}, {"localStorage": {"key": 1}},
            {"sessionStorage": {"key": []}}, {"sessionStorage": {"key": None}},
        ):
            with self.subTest(persistent=persistent):
                pack["initial_state"]["persistent"] = persistent
                with self.assertRaises(PackValidationError):
                    validate_pack(pack)

    def test_fix_rejects_source_drift_before_proposer_or_browser(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            game = root / "game"
            game.mkdir()
            source = game / "index.html"
            source.write_bytes(b"GAME_BEFORE")
            expected = source_digest(game)
            source.write_bytes(b"GAME_DRIFTED")
            proposer = SimpleNamespace(
                name="fake", propose=lambda pack, sources: self.fail("must not propose"),
            )
            pack = {"defect": {"kind": "deadend"}, "initial_state": {"seed": 1}}
            with patch("playtest.fixer.rerun_defect") as rerun, \
                    patch("playtest.fixer.regression") as regression:
                with self.assertRaises(PatchRejected) as caught:
                    fix(game, pack, proposer, root / "work", expected_source_digest=expected)
            self.assertEqual(caught.exception.code, "source_digest_drift")
            rerun.assert_not_called()
            regression.assert_not_called()

    def test_apply_patch_accepts_allowed_nested_source(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            staged = pathlib.Path(td) / "staged"
            target = staged / "js" / "nested" / "game.js"
            target.parent.mkdir(parents=True)
            target.write_bytes(b"before")
            apply_patch(staged, {"path": "js/nested/game.js", "old": "before", "new": "after"},
                        {"js/nested/game.js"})
            self.assertEqual(target.read_bytes(), b"after")

    def test_apply_patch_rejects_untrusted_paths_without_external_writes(self) -> None:
        cases = [
            ("traversal", "../../outside.txt"),
            ("absolute", None),
            ("backslash", r"..\..\outside.txt"),
            ("windows_drive", r"C:\outside.txt"),
            ("empty_segment", "js//game.js"),
            ("dot_segment", "js/./game.js"),
            ("not_allowed", "other.js"),
            ("empty", ""),
            ("dot", "."),
            ("parent", ".."),
            ("nul", "js/game.js\0"),
            ("non_string", 7),
        ]
        for label, untrusted in cases:
            with self.subTest(path=label), tempfile.TemporaryDirectory() as td:
                root = pathlib.Path(td)
                staged = root / "staged"
                allowed = staged / "js" / "game.js"
                other = staged / "other.js"
                allowed.parent.mkdir(parents=True)
                allowed.write_bytes(b"allowed-before")
                other.write_bytes(b"other-before")
                outside = root / "outside.txt"
                outside.write_bytes(b"OUTSIDE_BEFORE")
                path = str(outside) if untrusted is None else untrusted
                with self.assertRaises(ValueError):
                    apply_patch(staged, {"path": path, "old": "BEFORE", "new": "AFTER"},
                                {"js/game.js"})
                self.assertEqual(outside.read_bytes(), b"OUTSIDE_BEFORE")
                self.assertEqual(allowed.read_bytes(), b"allowed-before")
                self.assertEqual(other.read_bytes(), b"other-before")

    def test_fix_rejects_external_patch_before_browser_verification(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            game = root / "game"
            game.mkdir()
            original = game / "index.html"
            original.write_bytes(b"GAME_BEFORE")
            outside = root / "outside.txt"
            outside.write_bytes(b"OUTSIDE_BEFORE")
            proposer = SimpleNamespace(
                name="fake", propose=lambda pack, sources: {
                    "path": "../../outside.txt", "old": "OUTSIDE_BEFORE", "new": "OUTSIDE_AFTER",
                },
            )
            pack = {"defect": {"kind": "deadend"}, "initial_state": {"seed": 1}}
            with patch("playtest.fixer.rerun_defect") as rerun, \
                    patch("playtest.fixer.regression") as regression:
                with self.assertRaises(ValueError):
                    fix(game, pack, proposer, root / "work")
            self.assertEqual(outside.read_bytes(), b"OUTSIDE_BEFORE")
            self.assertEqual(original.read_bytes(), b"GAME_BEFORE")
            rerun.assert_not_called()
            regression.assert_not_called()

    def test_fix_no_patch_redacts_client_error_in_notes_and_json(self) -> None:
        for error, expected in (
            (f"HTTPError 401: {SECRET_BODY}", "HTTP 401"),
            (f"ConnectionError: {SECRET_BODY}", "LLMClient"),
        ):
            with self.subTest(error=error), tempfile.TemporaryDirectory() as td:
                root = pathlib.Path(td)
                game = root / "game"
                game.mkdir()
                (game / "index.html").write_bytes(b"GAME_BEFORE")
                proposer = SimpleNamespace(
                    name="llm", propose=lambda pack, sources: None,
                    client=SimpleNamespace(stat=CallStat(last_error=error)),
                )
                pack = {"defect": {"kind": "deadend"}, "initial_state": {"seed": 1}}
                result = fix(game, pack, proposer, root / "work")
                self.assertFalse(result.ok)
                self.assertEqual(result.notes, ["llm 未给出补丁", expected])
                self.assertNotIn(SECRET_BODY, json.dumps(result.to_json()))

    def test_safe_error_never_returns_exception_text(self) -> None:
        self.assertEqual(fixes.safe_error(ValueError(SECRET_BODY)), "ValueError")
        self.assertEqual(fixes.safe_error(URLError(SECRET_BODY)), "URLError")
        exc = HTTPError("https://secret.invalid", 401, SECRET_BODY, {}, None)
        self.assertEqual(fixes.safe_error(exc), "HTTP 401")
        self.assertNotIn(SECRET_BODY, fixes.safe_error(exc))

    def test_prompt_version_is_exposed_without_changing_proposer_name(self) -> None:
        self.assertEqual(LLMProposer.PROMPT_VERSION, "fix-proposer/2")
        self.assertEqual(LLMProposer.name, "llm")


if __name__ == "__main__":
    unittest.main(verbosity=2)
