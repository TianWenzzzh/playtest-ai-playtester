"""Read-only reviewer probes: no network, browser, real model, or certification."""
from __future__ import annotations

import json
import pathlib
import sys
import tempfile
import time
from types import SimpleNamespace

REVIEW_DIR = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(REVIEW_DIR.parents[2]))

from playtest import analyze, agent, env as env_module, trace, upload
from playtest.agent import EpisodeResult
from playtest.fixer import fix


class FakeClient:
    def __init__(self, raw=None, *, error=""):
        self.raw = raw
        self.messages = None
        self.cfg = SimpleNamespace(available=lambda: True, reason_unavailable=lambda: "unused")
        self.stat = SimpleNamespace(last_error=error)

    def complete(self, messages, force_json=False, max_tokens=None):
        self.messages = messages
        return self.raw


def upload_trace_probe(root: pathlib.Path) -> dict:
    source = "const marker = 1;\n"
    (root / "index.html").write_text(source, encoding="utf-8")
    recorded = [{"i": 0, "action": "wait", "hash_before": "sha256:a", "hash_after": "sha256:a"}]
    result = EpisodeResult(seed=1, policy="curiosity", steps=1, frames=1,
                           distinct_states=1, reached_over=False, reached_win=False,
                           action_trace=recorded)
    originals = (agent.run_episode, env_module.shutdown_browser, upload._reap_children)
    agent.run_episode = lambda *args, **kwargs: result
    env_module.shutdown_browser = lambda: None
    upload._reap_children = lambda: None
    try:
        serialized = upload._isolated_trial(root, root / "index.html")
    finally:
        agent.run_episode, env_module.shutdown_browser, upload._reap_children = originals
    restored = SimpleNamespace(**json.loads(json.dumps(serialized)))
    response = json.dumps({"summary": "probe", "suggestions": [{
        "category": "UX", "problem": "wait unchanged", "suggestion": "add feedback",
        "priority": "low", "evidence": {"type": "behavior", "start_step": 1,
                                         "end_step": 1, "relation": "unchanged"},
    }]}, ensure_ascii=False)
    client = FakeClient(response)
    report = analyze.analyze_game(root, restored, client)
    prompt = client.messages[1]["content"]
    return {
        "recorded_trace_present": recorded[0] in result.action_trace,
        "worker_payload_keys": sorted(serialized),
        "worker_payload_has_action_trace": "action_trace" in serialized,
        "restored_has_action_trace": hasattr(restored, "action_trace"),
        "prompt_action_trace": '"action_trace": []' in prompt,
        "accepted": report.evidence_counts["accepted"],
        "rejected": report.evidence_counts["rejected"],
        "rejection_reason": report.rejected_suggestions[0]["reason"],
    }


def error_disclosure_probe(root: pathlib.Path) -> dict:
    (root / "index.html").write_text("const marker = 1;\n", encoding="utf-8")
    marker = "REVIEW_RAW_BODY_SECRET_MARKER"
    client = FakeClient(error=f"HTTPError 401: {marker}")
    report = analyze.analyze_game(root, None, client)
    rendered = analyze.render_report_md(report)
    return {
        "degraded": report.degraded,
        "degrade_reason": report.degrade_reason,
        "marker_in_degrade_reason": marker in report.degrade_reason,
        "marker_in_rendered_report": marker in rendered,
    }


def patch_escape_probe(root: pathlib.Path) -> dict:
    game = root / "game"
    game.mkdir()
    original = "const before = 1;\n"
    (game / "index.html").write_text(original, encoding="utf-8")
    outside = root / "outside.txt"
    outside.write_text("OUTSIDE_BEFORE\n", encoding="utf-8")
    work = root / "work"

    class FakeProposer:
        name = "llm"
        client = None

        def propose(self, pack, sources):
            return {"path": "../../outside.txt", "old": "OUTSIDE_BEFORE",
                    "new": "OUTSIDE_AFTER", "explanation": "probe"}

    originals = (agent.rerun_defect if hasattr(agent, "rerun_defect") else None)
    import playtest.fixer as fixer
    old_rerun, old_regression = fixer.rerun_defect, fixer.regression
    fixer.rerun_defect = lambda *args, **kwargs: None
    fixer.regression = lambda *args, **kwargs: {"seeds": 0, "defects": {}, "errors": 0}
    pack = {"defect": {"kind": "probe"}, "initial_state": {"seed": 1}, "actions": []}
    try:
        result = fix(game, pack, FakeProposer(), work)
    finally:
        fixer.rerun_defect, fixer.regression = old_rerun, old_regression
    return {
        "outside_before": "OUTSIDE_BEFORE",
        "outside_after": outside.read_text(encoding="utf-8").strip(),
        "outside_file_modified": outside.read_text(encoding="utf-8") == "OUTSIDE_AFTER\n",
        "original_game_unchanged": (game / "index.html").read_text(encoding="utf-8") == original,
        "fix_returned_ok": result.ok,
        "patch_path": result.patch["path"],
    }


def replay_budget_probe() -> dict:
    class FakeEnv:
        game_url = "about:blank"
        mode = "probe"

        def __init__(self):
            self.frame = 0
            self.setup_sleep = 0.04
            self.step_sleep = 0.06

        def reset(self, seed, fresh_storage=False):
            time.sleep(self.setup_sleep)
            return SimpleNamespace(hash="sha256:initial")

        def read(self):
            return SimpleNamespace(hash="sha256:initial", frame=self.frame)

        def persistent_state(self):
            return {}

        def load_persistent_state(self, state):
            pass

        def reboot(self, seed):
            pass

        def step(self, action):
            time.sleep(self.step_sleep)
            self.frame += 1
            return SimpleNamespace(hash="sha256:after", frame=self.frame)

        def _advance(self, frames):
            self.frame += frames

    pack = {
        "initial_state": {"seed": 1, "hash": "sha256:initial", "persistent": {}},
        "actions": [{"action": "wait", "frame": 1, "hash_after": "sha256:after"}],
    }
    old_limit = trace.MAX_REPLAY_SECONDS
    trace.MAX_REPLAY_SECONDS = 0.02
    started = time.monotonic()
    try:
        verification = trace.replay(FakeEnv(), pack)
    finally:
        trace.MAX_REPLAY_SECONDS = old_limit
    elapsed = time.monotonic() - started
    return {
        "configured_budget_seconds": 0.02,
        "setup_sleep_seconds": 0.04,
        "single_step_sleep_seconds": 0.06,
        "elapsed_seconds": round(elapsed, 4),
        "timed_out": verification["timed_out"],
        "replayed": verification["replayed"],
        "level": verification["determinism_class"]["level"],
        "step_was_not_interrupted": elapsed >= 0.06,
        "setup_excluded_from_budget": verification["timed_out"] and elapsed > 0.06,
    }


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="task-7-final-review-probe-", dir=REVIEW_DIR) as td:
        root = pathlib.Path(td)
        upload_root = root / "upload"
        error_root = root / "error"
        patch_root = root / "patch"
        upload_root.mkdir()
        error_root.mkdir()
        patch_root.mkdir()
        output = {
            "probe_constraints": {"network": False, "browser": False, "real_model": False,
                                  "certification": False},
            "upload_action_trace": upload_trace_probe(upload_root),
            "analyzer_error_disclosure": error_disclosure_probe(error_root),
            "model_patch_escape": patch_escape_probe(patch_root),
            "replay_budget": replay_budget_probe(),
        }
    print(json.dumps(output, ensure_ascii=False, indent=2))
    assert output["upload_action_trace"]["rejection_reason"] == "behavior_trace_unavailable"
    assert output["analyzer_error_disclosure"]["marker_in_rendered_report"]
    assert output["model_patch_escape"]["outside_file_modified"]
    assert output["replay_budget"]["step_was_not_interrupted"]
    print("ALL_REVIEW_PROBES_REPRODUCED")


if __name__ == "__main__":
    main()
