"""进度回调与上传阶段事件：真实浏览器驱动的最小回归。"""
from __future__ import annotations

import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from benchmark.run import url_for  # noqa: E402


def test_run_episode_emits_progress_events():
    from playtest.agent import POLICIES, run_episode
    from playtest.env import shutdown_browser

    events = []
    try:
        result = run_episode(
            url_for("blocky-jump", "?maxgap=6"), 20261105,
            POLICIES["oracle"](seed=20261105), max_steps=3, horizon=17,
            progress=events.append,
        )
    finally:
        shutdown_browser()
    types = [e["type"] for e in events]
    assert types[0] == "browser_started", types
    assert "step" in types, types
    assert types[-1] == "episode_done", types
    step = next(e for e in events if e["type"] == "step")
    assert {"step", "action", "hash", "new"} <= step.keys(), step
    assert events[-1]["horizon"] == 17, events[-1]
    assert result.steps >= 1
    print("PASS test_run_episode_emits_progress_events")


def test_upload_trial_emits_phase_events():
    import tempfile
    from playtest.upload import run_upload_trial

    with tempfile.TemporaryDirectory() as tmp:
        sample = pathlib.Path(tmp) / "mine.html"
        sample.write_text("<button>Mine</button>", encoding="utf-8")
        events = []
        result = run_upload_trial(pathlib.Path(tmp), sample, progress=events.append)
    types = [e["type"] for e in events]
    assert types[0] == "stage", types
    assert "trial_started" in types, types
    assert types[-1] == "trial_done", types
    assert result.error is False, result
    print("PASS test_upload_trial_emits_phase_events")


def test_upload_trial_reports_real_outcome_in_done_event():
    import json
    import tempfile
    from types import SimpleNamespace
    from unittest.mock import patch
    from playtest import upload

    payload = {"error": False, "error_kind": "", "steps": 2, "distinct_states": 2,
               "reached_win": True}
    with tempfile.TemporaryDirectory() as tmp:
        sample = pathlib.Path(tmp) / "mine.html"
        sample.write_text("<button>Mine</button>", encoding="utf-8")
        events = []
        with patch.object(upload, "_run_worker",
                          return_value=SimpleNamespace(returncode=0, stdout=json.dumps(payload))):
            result = upload.run_upload_trial(pathlib.Path(tmp), sample, progress=events.append)
    done = events[-1]
    assert done == {"type": "trial_done", **payload}, done
    assert result.reached_win is True, result
    print("PASS test_upload_trial_reports_real_outcome_in_done_event")


def test_run_episode_honors_pre_cancel_without_starting_browser():
    import threading
    from unittest.mock import patch
    from playtest import agent

    cancel = threading.Event()
    cancel.set()
    events = []

    class UnexpectedBrowser:
        def __init__(self, *args, **kwargs):
            raise AssertionError("取消任务不应启动浏览器")

    with patch.object(agent, "BrowserEnv", UnexpectedBrowser):
        result = agent.run_episode("file:///unused", 1, agent.POLICIES["curiosity"](seed=1),
                                   progress=events.append, cancelled=cancel.is_set)
    assert result.error == "cancelled", result
    assert events and events[-1]["type"] == "episode_done", events
    print("PASS test_run_episode_honors_pre_cancel_without_starting_browser")


def test_run_episode_cancel_during_final_step_is_not_success():
    import threading
    from types import SimpleNamespace
    from unittest.mock import patch
    from playtest import agent

    cancelled = threading.Event()

    class Env:
        render_note = ""

        def __init__(self, *args, **kwargs):
            pass

        def start(self):
            pass

        def close(self):
            pass

        def actions(self):
            return ["a"]

    class Recorder:
        def __init__(self, env, seed):
            self.start = SimpleNamespace(hash="h0", frame=0, over=False, win=False, errors=0)
            self.actions = []

        def step(self, action):
            self.actions.append({"action": action})
            cancelled.set()
            return SimpleNamespace(hash="h1", frame=1, over=False, win=False, errors=0)

    policy = SimpleNamespace(name="fake", choose=lambda *args: "a")
    with patch.object(agent, "BrowserEnv", Env), \
         patch.object(agent, "TraceRecorder", Recorder), \
         patch.object(agent.detectors, "check_step", return_value=None), \
         patch.object(agent.detectors, "check_ui_dead_end", return_value=None):
        result = agent.run_episode("file:///unused", 1, policy, max_steps=1,
                                   cancelled=cancelled.is_set)
    assert result.error == "cancelled", result


def test_post_mortem_defect_emits_reproduction_evidence():
    from types import SimpleNamespace
    from unittest.mock import patch
    from playtest import agent

    class Env:
        render_note = ""

        def __init__(self, *args, **kwargs):
            pass

        def start(self):
            pass

        def close(self):
            pass

        def actions(self):
            return ["a"]

    class Recorder:
        def __init__(self, env, seed):
            self.start = SimpleNamespace(hash="h0", frame=0, over=False, win=False, errors=0)
            self.actions = []

        def step(self, action):
            self.actions.append({"action": action})
            over = len(self.actions) == 2
            return SimpleNamespace(hash=f"h{len(self.actions)}", frame=len(self.actions),
                                   over=over, win=False, errors=0)

        def record_defect(self, defect):
            return {"schema": "gspp/repro/1", "actions": self.actions, "defect": defect}

    defect = {"kind": "unwinnable", "signature": "unwinnable@abc", "detail": {"note": "no path"}}
    events = []
    policy = SimpleNamespace(name="fake", choose=lambda *args: "a")
    with patch.object(agent, "BrowserEnv", Env), \
         patch.object(agent, "TraceRecorder", Recorder), \
         patch.object(agent, "diagnose", return_value=defect), \
         patch.object(agent.detectors, "check_step", return_value=None), \
         patch.object(agent.detectors, "check_ui_dead_end", return_value=None):
        result = agent.run_episode("file:///unused", 1, policy, max_steps=2,
                                   progress=events.append)
    found = next(event for event in events if event["type"] == "defect")
    assert result.defect and result.defect["detail"]["post_mortem"] is True
    assert found["kind"] == "unwinnable"
    assert found["signature"] == "unwinnable@abc"
    assert found["witness"] == ["a"]


def test_upload_trial_preserves_defect_evidence():
    import tempfile
    from types import SimpleNamespace
    from unittest.mock import patch
    from playtest import upload

    defect = {"kind": "softlock", "signature": "softlock@abc", "detail": {
        "note": "stuck", "witness_prefix": ["wait", "left"]}}
    episode = SimpleNamespace(steps=2, distinct_states=3, reached_over=False, reached_win=False,
                              render_note="", action_trace=[], error=None, defect=defect)
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        (root / "index.html").write_text("<button>Mine</button>", encoding="utf-8")
        with patch("playtest.agent.run_episode", return_value=episode):
            report = upload._isolated_trial(root, root / "index.html")
    assert report["defect"]["kind"] == "softlock"
    assert report["defect"]["signature"] == "softlock@abc"
    assert report["defect"]["witness"] == ["wait", "left"]


def test_upload_trial_honors_pre_cancel_without_starting_worker():
    import tempfile
    from unittest.mock import patch
    from playtest import upload

    with tempfile.TemporaryDirectory() as tmp:
        sample = pathlib.Path(tmp) / "mine.html"
        sample.write_text("<button>Mine</button>", encoding="utf-8")
        events = []

        def unexpected_worker(*args, **kwargs):
            raise AssertionError("取消任务不应启动上传 worker")

        with patch.object(upload, "_run_worker", unexpected_worker):
            result = upload.run_upload_trial(pathlib.Path(tmp), sample, progress=events.append,
                                             cancelled=lambda: True)
    assert result.error is True
    assert result.error_kind == "cancelled", result
    assert events[-1]["type"] == "trial_done", events
    print("PASS test_upload_trial_honors_pre_cancel_without_starting_worker")


def test_diagnose_honors_pre_cancel_without_starting_browser():
    from unittest.mock import patch
    from playtest import agent

    class UnexpectedBrowser:
        def __init__(self, *args, **kwargs):
            raise AssertionError("取消诊断不应启动浏览器")

    with patch.object(agent, "BrowserEnv", UnexpectedBrowser):
        result = agent.diagnose("file:///unused", 1, ["ArrowLeft"], cancelled=lambda: True)
    assert result is None, result


def test_reachability_stops_promptly_when_cancelled():
    import threading
    from types import SimpleNamespace
    from playtest import detectors

    cancelled = threading.Event()
    steps = []

    class Env:
        def snapshot_state(self):
            return {"n": 0}

        def restore_state(self, state):
            return True

        def actions(self):
            return ["a"]

        def step(self, action):
            steps.append(action)
            cancelled.set()
            return SimpleNamespace(hash="h", over=False, win=False, eq_key=lambda: "h")

    result = detectors.reachability(Env(), horizon=3, cancelled=cancelled.is_set)
    assert result["reason"] == "cancelled", result
    assert steps == ["a"], steps


def main() -> int:
    test_run_episode_emits_progress_events()
    test_upload_trial_emits_phase_events()
    test_upload_trial_reports_real_outcome_in_done_event()
    test_run_episode_honors_pre_cancel_without_starting_browser()
    test_run_episode_cancel_during_final_step_is_not_success()
    test_post_mortem_defect_emits_reproduction_evidence()
    test_upload_trial_preserves_defect_evidence()
    test_upload_trial_honors_pre_cancel_without_starting_worker()
    test_diagnose_honors_pre_cancel_without_starting_browser()
    test_reachability_stops_promptly_when_cancelled()
    print("m13_progress: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())