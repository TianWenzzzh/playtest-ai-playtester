"""Task 2：RunStore 纯逻辑回归（脚本约定，与 m13 一致）。"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

os.environ["NO_PROXY"] = "127.0.0.1,localhost"
os.environ["no_proxy"] = "127.0.0.1,localhost"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from playtest.approvals import (
    PatchProposal, evaluate_risk, issue_approval, transition, transition_approval,
    verify_approval,
)
from playtest.export import render_json, render_markdown, write_export
from playtest.runs import RunEvent, RunStore


def test_run_store_round_trip(root: Path) -> None:
    store = RunStore(root / "runs.sqlite3")
    run = store.create("maze-exit", 20261105)
    store.append(run.run_id, RunEvent(
        0, "2026-11-28T10:00:00+08:00", "plan", "拆解任务", {"steps": 3}, None))
    store.append(run.run_id, RunEvent(
        1, "2026-11-28T10:00:01+08:00", "defect", "softlock",
        {"kind": "softlock"}, "out/packs/a.json"))
    store.finish(run.run_id, "succeeded", "发现 softlock", "out/packs/a.json")
    got = store.get(run.run_id)
    assert got is not None
    assert got.status == "succeeded"
    assert got.pack_path == "out/packs/a.json"
    assert [event.kind for event in got.events] == ["plan", "defect"]
    assert store.list()[0].run_id == run.run_id


def test_run_store_rejects_unknown_run(root: Path) -> None:
    store = RunStore(root / "runs.sqlite3")
    try:
        store.append("missing", RunEvent(0, "x", "plan", "x", {}, None))
    except KeyError:
        return
    raise AssertionError("unknown run must raise KeyError")


def test_compare_reports_delta(root: Path) -> None:
    store = RunStore(root / "runs.sqlite3")
    a = store.create("maze-exit", 1)
    store.append(a.run_id, RunEvent(
        0, "2026-11-28T10:00:00+08:00", "defect", "softlock",
        {"kind": "softlock"}, None))
    store.append(a.run_id, RunEvent(
        1, "2026-11-28T10:00:01+08:00", "metric", "覆盖率",
        {"coverage": 0.27, "cost": 0.004}, None))
    store.finish(a.run_id, "succeeded", "softlock")
    b = store.create("maze-exit", 1)
    store.finish(b.run_id, "succeeded", "")
    delta = store.compare(a.run_id, b.run_id)
    assert delta["defects"] == -1
    assert delta["status_changed"] is False
    assert delta["coverage_a"] == 0.27
    assert delta["coverage_b"] is None


def test_compare_reads_episode_metrics_without_inventing_missing_values(root: Path) -> None:
    store = RunStore(root / "runs.sqlite3")
    a = store.create("maze-exit", 1)
    store.append(a.run_id, RunEvent(
        0, "2026-11-28T10:00:00+08:00", "episode_done", "试玩结束",
        {"steps": 8, "distinct_states": 6, "horizon": 12, "wall_ms": 420}, None))
    store.append(a.run_id, RunEvent(
        1, "2026-11-28T10:00:01+08:00", "metric", "模型用量",
        {"tokens": 120, "cost": 0.004}, None))
    store.finish(a.run_id, "succeeded", "未发现缺陷")
    b = store.create("maze-exit", 2)
    store.finish(b.run_id, "failed", "运行出错")
    delta = store.compare(a.run_id, b.run_id)
    assert delta["states_a"] == 6
    assert delta["states_b"] is None
    assert delta["coverage_a"] is None
    assert delta["coverage_b"] is None
    assert delta["horizon_a"] == 12
    assert delta["horizon_b"] is None
    assert delta["wall_ms_a"] == 420
    assert delta["wall_ms_b"] is None
    assert delta["tokens_a"] == 120
    assert delta["tokens_b"] is None
    assert delta["cost_a"] == 0.004
    assert delta["cost_b"] is None
    assert delta["summary_a"] == "未发现缺陷"
    assert delta["summary_b"] == "运行出错"


def test_issue_export_uses_run_evidence_and_pack_signature(root: Path) -> None:
    from playtest.issues import render_issue

    store = RunStore(root / "runs.sqlite3")
    run = store.create("maze-exit", 20261105)
    store.append(run.run_id, RunEvent(
        0, "2026-11-28T10:00:00+08:00", "defect", "softlock",
        {"kind": "softlock", "witness_prefix": ["wait", "left"]}, None))
    store.finish(run.run_id, "succeeded", "发现 softlock", "out/packs/a.json")
    text = render_issue(store.get(run.run_id), {
        "schema": "gspp/repro/1", "signature": "softlock@abc|horizon=12",
    })
    assert run.run_id in text and "maze-exit" in text and "20261105" in text
    assert "softlock@abc|horizon=12" in text
    assert "1. `wait`" in text and "2. `left`" in text
    assert "未自动创建 Issue" in text
    assert "http" not in text


def test_issue_export_without_pack_is_honest_and_has_no_link(root: Path) -> None:
    from playtest.issues import render_issue

    store = RunStore(root / "runs.sqlite3")
    run = store.create("clicker-quest", 7)
    store.finish(run.run_id, "succeeded", "未发现缺陷")
    text = render_issue(store.get(run.run_id), None)
    assert "复现包: 未生成" in text
    assert "未自动创建 Issue" in text
    assert "http" not in text


def test_issue_export_does_not_show_stale_pack_path_when_pack_is_unavailable(root: Path) -> None:
    from playtest.issues import render_issue

    store = RunStore(root / "runs.sqlite3")
    run = store.create("clicker-quest", 71)
    store.finish(run.run_id, "succeeded", "复现包不可用", "out/packs/stale.json")
    text = render_issue(store.get(run.run_id), None)
    assert "复现包: 未生成" in text
    assert "out/packs/stale.json" not in text
    assert "http" not in text


def test_issue_export_uses_pack_actions_when_event_omits_witness(root: Path) -> None:
    from playtest.issues import render_issue

    store = RunStore(root / "runs.sqlite3")
    run = store.create("maze-exit", 8)
    store.append(run.run_id, RunEvent(
        0, "2026-11-28T10:00:00+08:00", "defect", "softlock", {"kind": "softlock"}, None))
    store.finish(run.run_id, "succeeded", "发现 softlock", "out/packs/a.json")
    text = render_issue(store.get(run.run_id), {
        "schema": "gspp/repro/1", "signature": "softlock@abc|horizon=12",
        "actions": [{"action": "wait"}, {"action": "left"}],
    })
    assert "1. `wait`" in text and "2. `left`" in text
    assert "1. `softlock`" not in text


def test_issue_export_reads_current_defect_event_evidence(root: Path) -> None:
    from playtest.issues import render_issue

    store = RunStore(root / "runs.sqlite3")
    run = store.create("maze-exit", 10)
    store.append(run.run_id, RunEvent(
        0, "2026-11-28T10:00:00+08:00", "defect", "softlock",
        {"kind": "softlock", "signature": "softlock@abc", "witness": ["wait", "left"]}, None))
    store.finish(run.run_id, "succeeded", "发现 softlock")
    text = render_issue(store.get(run.run_id), None)
    assert "softlock@abc" in text
    assert "1. `wait`" in text and "2. `left`" in text


def test_issue_export_without_reproduction_evidence_says_not_collected(root: Path) -> None:
    from playtest.issues import render_issue

    store = RunStore(root / "runs.sqlite3")
    run = store.create("maze-exit", 9)
    store.append(run.run_id, RunEvent(
        0, "2026-11-28T10:00:00+08:00", "defect", "softlock", {"kind": "softlock"}, None))
    store.finish(run.run_id, "succeeded", "发现 softlock")
    text = render_issue(store.get(run.run_id), None)
    assert "### 复现步骤\n未采集" in text
    assert "1. `softlock`" not in text


def test_compare_does_not_treat_probe_depth_as_total_states(root: Path) -> None:
    store = RunStore(root / "runs.sqlite3")
    run = store.create("maze-exit", 1)
    store.append(run.run_id, RunEvent(
        0, "2026-11-28T10:00:00+08:00", "episode_done", "试玩结束",
        {"distinct_states": 18, "horizon": 12}, None))
    store.finish(run.run_id, "succeeded", "")
    delta = store.compare(run.run_id, run.run_id)
    assert delta["states_a"] == 18
    assert delta["horizon_a"] == 12
    assert delta["coverage_a"] is None


def test_comparison_html_shows_missing_metrics_and_escapes_conclusions(root: Path) -> None:
    from playtest.ui import _comparison_html

    store = RunStore(root / "runs.sqlite3")
    a = store.create("maze-exit", 1)
    store.append(a.run_id, RunEvent(
        0, "2026-11-28T10:00:00+08:00", "defect", "softlock",
        {"kind": "softlock"}, None))
    store.append(a.run_id, RunEvent(
        1, "2026-11-28T10:00:01+08:00", "episode_done", "试玩结束",
        {"distinct_states": 3, "horizon": 12, "wall_ms": 250}, None))
    store.finish(a.run_id, "succeeded", "<script>alert(1)</script>")
    b = store.create("maze-exit", 2)
    store.finish(b.run_id, "succeeded", "无缺陷")
    text = _comparison_html(store.get(a.run_id), store.get(b.run_id))
    assert "<th>指标</th>" in text and "运行 A ·" in text and "运行 B ·" in text
    assert "25.0%" not in text and "150.0%" not in text
    assert "250 ms" in text and "12" in text
    assert "探测深度" in text
    assert text.count("未采集") >= 3
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in text
    assert "<script>alert(1)</script>" not in text


def test_issue_export_writes_draft_beside_run_export(root: Path) -> None:
    from playtest.issues import render_issue, write_issue

    store = RunStore(root / "runs.sqlite3")
    run = store.create("maze-exit", 1)
    store.finish(run.run_id, "succeeded", "无缺陷")
    record = store.get(run.run_id)
    path = write_issue(record, None, root)
    assert path == root / "exports" / run.run_id / "issue.md"
    assert path.read_text(encoding="utf-8") == render_issue(record, None)


def test_generated_downloads_stay_in_the_guarded_export_directory(root: Path) -> None:
    import asyncio
    import gradio as gr
    from playtest import ui

    run = RunStore(root / "runs.sqlite3").create("maze-exit", 1)
    issue = ui.write_issue(run, None, root)
    demo = ui.build()
    downloads = {
        block.label: block for block in demo.blocks.values()
        if isinstance(block, gr.File) and block.label in {"Markdown 报告", "JSON 报告", "GitHub Issue 草稿"}
    }
    assert set(downloads) == {"Markdown 报告", "JSON 报告", "GitHub Issue 草稿"}
    for label, component in downloads.items():
        cached = asyncio.run(component.async_move_resource_to_block_cache(issue))
        assert Path(cached).is_relative_to(ui.WORK / "exports"), (label, cached)


def test_gradio_server_forces_both_proxy_variables(root: Path) -> None:
    import release_ui

    class FakeProcess:
        def poll(self):
            return None

        def terminate(self):
            pass

        def wait(self, timeout=None):
            return 0

    captured = {}
    out = root / "release-ui-env"
    out.mkdir()

    def fake_popen(command, **kwargs):
        captured.update(kwargs["env"])
        return FakeProcess()

    extra_env = {
        "NO_PROXY": "[::1]",
        "no_proxy": "[::1]",
        "PLAYTEST_BASE_URL": "https://example.invalid/injected",
        "PLAYTEST_API_KEY": "injected-test-only",
        "MODELSCOPE_API_TOKEN": "injected-test-only",
        "PLAYTEST_BROWSER": "disabled",
        "PLAYTEST_ENV_SENTINEL": "preserved",
    }
    inherited = {
        "NO_PROXY": "127.0.0.1,localhost",
        "no_proxy": "[::1]",
        "PLAYTEST_BASE_URL": "https://example.invalid/v1",
        "PLAYTEST_API_KEY": "test-only",
        "MODELSCOPE_API_TOKEN": "test-only",
    }
    with patch.object(release_ui, "OUT", out), \
            patch.dict(os.environ, inherited), \
            patch.object(release_ui, "wait_http"), \
            patch.object(release_ui.subprocess, "Popen", side_effect=fake_popen):
        with release_ui.gradio_server("proxy-regression", extra_env):
            pass
    assert captured["NO_PROXY"] == "127.0.0.1,localhost"
    assert captured["no_proxy"] == "127.0.0.1,localhost", captured["no_proxy"]
    assert captured["PLAYTEST_BROWSER"] == "disabled"
    assert captured["PLAYTEST_ENV_SENTINEL"] == "preserved"
    assert all(key not in captured for key in ("PLAYTEST_BASE_URL", "PLAYTEST_API_KEY", "MODELSCOPE_API_TOKEN"))


def test_export_contains_evidence_chain(root: Path) -> None:
    store = RunStore(root / "runs.sqlite3")
    run = store.create("maze-exit", 20261105)
    store.append(run.run_id, RunEvent(
        0, "2026-11-28T10:00:00+08:00", "plan", "拆解任务",
        {"steps": 3}, None))
    store.finish(run.run_id, "succeeded", "softlock", "out/packs/a.json")
    record = store.get(run.run_id)
    markdown = render_markdown(record)
    payload = render_json(record)
    assert record.run_id in markdown
    assert "softlock" in markdown
    assert "out/packs/a.json" in markdown
    assert "api_key" not in markdown.lower()
    assert "token" not in markdown.lower()
    assert '"schema": "playtest/run-export/1"' in payload
    md_file, json_file = write_export(record, root)
    assert md_file.is_file() and json_file.is_file()


def test_patch_requires_approval() -> None:
    pending = PatchProposal("a", "b")
    assert pending.status == "pending"
    assert transition(pending, "approve").status == "approved"
    assert transition(pending, "reject").status == "rejected"
    try:
        transition(pending, "apply")
    except ValueError:
        pass
    else:
        raise AssertionError("apply must require approval")
    assert evaluate_risk("a", "a") == "low"
    assert evaluate_risk("a", "b") in ("medium", "high")


def test_approval_token_rejects_context_or_patch_drift() -> None:
    context = {
        "pack_id": "pack-1",
        "pack_sha256": "c" * 64,
        "source_digest": "a" * 64,
        "path": "index.html",
        "old": "var gap = 1;",
        "new": "var gap = 2;",
        "proposer": "manual",
        "risk": "medium",
    }
    pending = issue_approval(**context)
    assert not verify_approval(pending, **context)
    approved = transition_approval(pending, "approve")
    assert verify_approval(approved, **context)
    assert approved.old == context["old"] and approved.new == context["new"]

    mutations = [
        {"pack_id": "pack-2"},
        {"pack_sha256": "d" * 64},
        {"source_digest": "b" * 64},
        {"path": "other.html"},
        {"old": "var gap = 3;"},
        {"new": "var gap = 4;"},
        {"proposer": "llm"},
        {"risk": "high"},
    ]
    for mutation in mutations:
        assert not verify_approval(approved, **{**context, **mutation}), mutation


def test_approval_token_signature_rejects_forged_status_and_synchronized_fields() -> None:
    import hashlib

    context = {
        "pack_id": "pack-1",
        "pack_sha256": "c" * 64,
        "source_digest": "a" * 64,
        "path": "index.html",
        "old": "var gap = 1;",
        "new": "var gap = 2;",
        "proposer": "manual",
        "risk": "medium",
    }
    pending = issue_approval(**context)
    forged_status = replace(pending, status="approved")
    assert not verify_approval(forged_status, **context)

    forged_context = {
        **context,
        "new": "var gap = 99;",
        "proposer": "llm",
        "risk": "high",
    }
    forged_patch = replace(
        pending,
        status="approved",
        new=forged_context["new"],
        new_sha256=hashlib.sha256(forged_context["new"].encode("utf-8")).hexdigest(),
        proposer=forged_context["proposer"],
        risk=forged_context["risk"],
    )
    assert not verify_approval(forged_patch, **forged_context)
    try:
        transition_approval(forged_status, "approve")
    except ValueError:
        pass
    else:
        raise AssertionError("forged approval token must not transition")


def _fix_fixture(root: Path) -> tuple[Path, Path, dict]:
    from playtest import ui

    getattr(ui, "_FIX_ATTEMPTS", {}).clear()
    game_dir = root / "games" / "fixture"
    game_dir.mkdir(parents=True, exist_ok=True)
    (game_dir / "index.html").write_text("<html>fixture</html>", encoding="utf-8")
    pack = {
        "game": {"url": (game_dir / "index.html").resolve().as_uri()},
        "initial_state": {"seed": 7, "hash": "initial", "frame": 0},
        "actions": [{"action": "wait", "hash_after": "after", "frame": 1}],
        "defect": {"kind": "unwinnable", "signature": "fixture@1", "detail": {}},
    }
    pack_path = root / "pack.json"
    pack_path.write_text(json.dumps(pack, ensure_ascii=False), encoding="utf-8")
    return game_dir, pack_path, pack


def test_do_replay_rejects_malformed_persistent_before_browser_slot(root: Path) -> None:
    from playtest import ui

    _game_dir, pack_path, pack = _fix_fixture(root)
    pack["initial_state"]["persistent"] = "not-an-object"
    pack_path.write_text(json.dumps(pack), encoding="utf-8")

    class ExplodingSlot:
        def acquire(self, timeout):
            raise AssertionError("malformed pack must not acquire browser slot")

    with patch.object(ui, "GAMES_DIR", root / "games"), \
            patch.object(ui, "_BROWSER_SLOT", ExplodingSlot()), \
            patch.object(ui, "_pw", side_effect=AssertionError("must not start browser")):
        md, payload = ui.do_replay(str(pack_path), "")

    assert json.loads(payload)["skipped"] is True
    assert "persistent" in md


def test_fix_rejects_pack_from_another_game_before_approval(root: Path) -> None:
    from playtest import ui

    _game_dir, pack_path, _pack = _fix_fixture(root)
    other = root / "games" / "other"
    other.mkdir(parents=True)
    (other / "index.html").write_text("<html>other</html>", encoding="utf-8")
    with patch.object(ui, "GAMES_DIR", root / "games"), \
            patch.object(ui._client.cfg, "available", return_value=False), \
            patch.object(ui, "issue_approval", side_effect=AssertionError("must not sign foreign pack")):
        md, state, approve_update, reject_update = ui.propose_fix(
            "other", str(pack_path), "manual-old", "manual-new")
    assert state is None
    assert "不属于" in md
    assert approve_update["interactive"] is False and reject_update["interactive"] is False


def test_do_fix_requires_valid_approval_and_never_regenerates(root: Path) -> None:
    import hashlib
    from playtest import ui
    from playtest.fixer import FixResult
    from playtest.trace import pack_id
    from tools.certify import source_digest

    game_dir, pack_path, pack = _fix_fixture(root)
    pack_bytes = pack_path.read_bytes()
    context = {
        "pack_id": pack_id(pack),
        "pack_sha256": hashlib.sha256(pack_bytes).hexdigest(),
        "source_digest": source_digest(game_dir),
        "path": "index.html",
        "old": "approved-old",
        "new": "approved-new",
        "proposer": "llm",
        "risk": "medium",
    }
    pending = issue_approval(**context)
    approved = transition_approval(pending, "approve")
    captured: list[dict] = []

    def fake_fix(game_arg, pack_arg, proposer, workdir, expected_source_digest=None, progress=None):
        assert expected_source_digest == context["source_digest"]
        patch_obj = proposer.propose(pack_arg, {})
        captured.append(patch_obj)
        return FixResult(True, patch_obj["proposer"], patch_obj, pack_arg["defect"], None,
                         {"seeds": 5, "defects": {}, "errors": 0}, [])

    with patch.object(ui, "GAMES_DIR", root / "games"), \
            patch.object(ui._client.cfg, "available", return_value=True), \
            patch.object(ui, "LLMProposer", side_effect=AssertionError("must not regenerate")), \
            patch.object(ui, "fix", side_effect=fake_fix), \
            patch.object(ui, "_pw", side_effect=lambda fn, *args, **kwargs: fn(*args, **kwargs)):
        md, payload = ui.do_fix("fixture", str(pack_path), approved)
        assert json.loads(payload)["ok"] is True
        assert captured == [{"path": "index.html", "old": "approved-old",
                             "new": "approved-new", "proposer": "llm"}]
        assert "模型生成" in md

        captured.clear()
        md, payload = ui.do_fix("fixture", str(pack_path), pending)
        assert json.loads(payload)["skipped"] is True and captured == []

        captured.clear()
        md, payload = ui.do_fix("fixture", str(pack_path), replace(approved, new="tampered"))
        assert json.loads(payload)["skipped"] is True and captured == []

        pack_path.write_bytes(pack_bytes + b" ")
        captured.clear()
        md, payload = ui.do_fix("fixture", str(pack_path), approved)
        assert json.loads(payload)["skipped"] is True and captured == []

        pack_path.write_bytes(pack_bytes)
        game_file = game_dir / "index.html"
        game_file.write_text("<html>drifted</html>", encoding="utf-8")
        captured.clear()
        md, payload = ui.do_fix("fixture", str(pack_path), approved)
        assert json.loads(payload)["skipped"] is True and captured == []


def test_do_fix_source_drift_after_slot_is_counted(root: Path) -> None:
    import hashlib
    from playtest import ui
    from playtest.trace import pack_id
    from tools.certify import source_digest

    game_dir, pack_path, pack = _fix_fixture(root)
    context = {
        "pack_id": pack_id(pack),
        "pack_sha256": hashlib.sha256(pack_path.read_bytes()).hexdigest(),
        "source_digest": source_digest(game_dir),
        "path": "index.html",
        "old": "approved-old",
        "new": "approved-new",
        "proposer": "manual",
        "risk": "medium",
    }
    approved = transition_approval(issue_approval(**context), "approve")

    class DriftingSlot:
        def acquire(self, timeout):
            (game_dir / "index.html").write_text("<html>drifted</html>", encoding="utf-8")
            return True

        def release(self):
            pass

    with patch.object(ui, "GAMES_DIR", root / "games"), \
            patch.object(ui, "_BROWSER_SLOT", DriftingSlot()), \
            patch.object(ui, "_pw", side_effect=AssertionError("must not run drifted source")):
        md, payload = ui.do_fix("fixture", str(pack_path), approved)
    data = json.loads(payload)
    assert data["skipped"] is True
    assert data["counts_as_attempt"] is True
    assert data["retryable"] is False
    assert data["error_code"] == "source_digest_drift"
    assert "源码" in md


def test_do_fix_inconclusive_title_is_not_red(root: Path) -> None:
    import hashlib
    from playtest import ui
    from playtest.fixer import FixResult
    from playtest.trace import pack_id
    from tools.certify import source_digest

    game_dir, pack_path, pack = _fix_fixture(root)
    context = {
        "pack_id": pack_id(pack),
        "pack_sha256": hashlib.sha256(pack_path.read_bytes()).hexdigest(),
        "source_digest": source_digest(game_dir),
        "path": "index.html",
        "old": "approved-old",
        "new": "approved-new",
        "proposer": "manual",
        "risk": "medium",
    }
    approved = transition_approval(issue_approval(**context), "approve")

    def fake_fix(game_arg, pack_arg, proposer, workdir, expected_source_digest=None, progress=None):
        patch_obj = proposer.propose(pack_arg, {})
        return FixResult(
            False, patch_obj["proposer"], patch_obj, pack_arg["defect"], None,
            {"seeds": 5, "defects": {}, "errors": 0},
            ["缺陷复验不可判定：truncated"], defect_check="inconclusive",
            defect_check_reason="truncated",
        )

    with patch.object(ui, "GAMES_DIR", root / "games"), \
            patch.object(ui, "fix", side_effect=fake_fix), \
            patch.object(ui, "_pw", side_effect=lambda fn, *args, **kwargs: fn(*args, **kwargs)):
        md, payload = ui.do_fix("fixture", str(pack_path), approved)
    assert md.splitlines()[0] == "## 修复结果：不可判定"
    assert "仍然红" not in md
    assert json.loads(payload)["defect_check"] == "inconclusive"


def test_do_fix_regression_break_is_not_reported_as_still_red(root: Path) -> None:
    import hashlib
    from playtest import ui
    from playtest.fixer import FixResult
    from playtest.trace import pack_id
    from tools.certify import source_digest

    game_dir, pack_path, pack = _fix_fixture(root)
    context = {
        "pack_id": pack_id(pack),
        "pack_sha256": hashlib.sha256(pack_path.read_bytes()).hexdigest(),
        "source_digest": source_digest(game_dir),
        "path": "index.html",
        "old": "approved-old",
        "new": "approved-new",
        "proposer": "manual",
        "risk": "medium",
    }
    approved = transition_approval(issue_approval(**context), "approve")

    def fake_fix(game_arg, pack_arg, proposer, workdir, expected_source_digest=None, progress=None):
        patch_obj = proposer.propose(pack_arg, {})
        return FixResult(
            False, patch_obj["proposer"], patch_obj, pack_arg["defect"], None,
            {"seeds": 5, "defects": {"seed=2": "crash"}, "errors": 0},
            ["引入回归：其余种子出现新缺陷 {'seed=2': 'crash'}"],
            defect_check="clear",
        )

    with patch.object(ui, "GAMES_DIR", root / "games"), \
            patch.object(ui, "fix", side_effect=fake_fix), \
            patch.object(ui, "_pw", side_effect=lambda fn, *args, **kwargs: fn(*args, **kwargs)):
        md, payload = ui.do_fix("fixture", str(pack_path), approved)

    data = json.loads(payload)
    assert md.splitlines()[0] == "## 修复结果：回归破坏 🔴"
    assert "bug 还在" not in md
    assert "- 修复后判据：`不再开火`" in md
    assert data["ok"] is False and data["defect_check"] == "clear"

    verdict = ui._verdict_after_fix(md, data, "")
    assert "原缺陷不再开火，但回归未通过" in verdict
    assert "没有同时通过原判据与回归复核" in verdict


def test_apply_fix_returns_approved_state_and_rejects_replay(root: Path) -> None:
    from playtest import ui

    _game_dir, pack_path, _pack = _fix_fixture(root)
    with patch.object(ui, "GAMES_DIR", root / "games"), \
            patch.object(ui._client.cfg, "available", return_value=False):
        _md, pending, _approve_update, _reject_update = ui.propose_fix(
            "fixture", str(pack_path), "manual-old", "manual-new")

    with patch.object(ui, "do_fix", return_value=("ok", json.dumps({"ok": True}))) as apply:
        first = ui.apply_fix("fixture", str(pack_path), pending)
        approved = first[5]
        assert approved.status == "approved"
        second = ui.apply_fix("fixture", str(pack_path), pending)
        assert "不允许" in second[0]
        third = ui.apply_fix("fixture", str(pack_path), approved)
        assert "不允许" in third[0]
        assert apply.call_count == 1


def test_apply_fix_counted_skip_preserves_execution_history(root: Path) -> None:
    from playtest import ui

    _game_dir, pack_path, pack = _fix_fixture(root)
    context = _fix_test_context(root, pack_path, pack)
    previous = _failed_fix_payload(context)
    pending = issue_approval(
        **context, path="index.html", old="second-old", new="second-new",
        proposer="manual", risk="medium",
    )
    with patch.object(ui, "GAMES_DIR", root / "games"), \
            patch.object(ui, "do_fix", return_value=(
                "❌ 补丁执行前校验失败", ui._note_json(
                    "invalid_patch", counts_as_attempt=True, retryable=False))):
        skipped = ui.apply_fix(
            "fixture", str(pack_path), pending, previous_fix=previous)
        no_approval = ui.apply_fix(
            "fixture", str(pack_path), None, previous_fix=previous)
    payload = json.loads(skipped[1])
    assert len(ui._fix_history(payload)) == 2
    assert ui._fix_history(payload)[1]["reason"] == "invalid_patch"
    assert json.loads(no_approval[1]) == previous

    captured: list[dict | None] = []

    class FakeLLMProposer:
        name = "llm"

        def __init__(self, client):
            pass

        def propose(self, pack, sources, feedback=None):
            captured.append(feedback)
            return {"path": "index.html", "old": "third-old", "new": "third-new"}

    with patch.object(ui, "GAMES_DIR", root / "games"), \
            patch.object(ui._client.cfg, "available", return_value=True), \
            patch.object(ui, "LLMProposer", FakeLLMProposer):
        md, state, _approve_update, _reject_update = ui.propose_fix(
            "fixture", str(pack_path), "manual-old", "manual-new",
            previous_fix=json.loads(skipped[1]))
    assert captured[0]["attempt"] == 2
    assert captured[0]["error_code"] == "invalid_patch"
    assert "第 3 次补丁待审批" in md and "first-new" in md
    assert state.status == "pending" and state.new == "third-new"


def test_propose_fix_manual_patch_binds_before_approval(root: Path) -> None:
    from playtest import ui

    _game_dir, pack_path, _pack = _fix_fixture(root)
    with patch.object(ui, "GAMES_DIR", root / "games"), \
            patch.object(ui._client.cfg, "available", return_value=False), \
            patch.object(ui, "LLMProposer", side_effect=AssertionError("must not generate")):
        md, state, approve_update, reject_update = ui.propose_fix(
            "fixture", str(pack_path), "manual-old", "manual-new")
        assert state.status == "pending"
        assert state.proposer == "manual"
        assert state.old == "manual-old" and state.new == "manual-new"
        assert "manual-old" in md and "manual-new" in md
        assert approve_update["interactive"] is True
        assert reject_update["interactive"] is True

        rejected_md, rejected_state, _approve_update, _reject_update = ui.reject_fix(state)
        assert rejected_state.status == "rejected"
        assert "拒绝" in rejected_md


def test_propose_fix_binds_exact_llm_patch_before_approval(root: Path) -> None:
    from playtest import ui

    _game_dir, pack_path, _pack = _fix_fixture(root)

    class FakeLLMProposer:
        name = "llm"

        def __init__(self, client):
            pass

        def propose(self, pack, sources, feedback=None):
            return {"path": "index.html", "old": "model-old", "new": "model-new",
                    "explanation": "fixture", "proposer": "llm"}

    with patch.object(ui, "GAMES_DIR", root / "games"), \
            patch.object(ui._client.cfg, "available", return_value=True), \
            patch.object(ui, "LLMProposer", FakeLLMProposer):
        md, state, _approve_update, _reject_update = ui.propose_fix(
            "fixture", str(pack_path), "manual-old", "manual-new")
        assert state.status == "pending"
        assert state.old == "model-old" and state.new == "model-new"
        assert "model-old" in md and "manual-old" not in md

        with patch.object(ui, "do_fix", return_value=("ok", json.dumps({"ok": True}))) as apply:
            ui.apply_fix("fixture", str(pack_path), state)
            approved = apply.call_args.args[2]
            assert approved.status == "approved"
            assert approved.old == "model-old" and approved.new == "model-new"


def _fix_test_context(root: Path, pack_path: Path, pack: dict) -> dict:
    import hashlib
    from playtest.trace import pack_id
    from tools.certify import source_digest

    return {
        "pack_id": pack_id(pack),
        "pack_sha256": hashlib.sha256(pack_path.read_bytes()).hexdigest(),
        "source_digest": source_digest(root / "games" / "fixture"),
    }


def _failed_fix_payload(context: dict | None = None) -> dict:
    return {
        **(context or {}),
        "ok": False,
        "proposer": "llm",
        "patch": {"path": "index.html", "old": "first-old", "new": "first-new"},
        "defect_before": {"kind": "unwinnable"},
        "defect_after": {"kind": "unwinnable"},
        "regression": {"seeds": 5, "defects": {}, "errors": 0},
        "notes": ["缺陷仍存在：unwinnable"],
    }


def test_propose_fix_uses_execution_feedback_for_second_approval(root: Path) -> None:
    from playtest import ui

    _game_dir, pack_path, pack = _fix_fixture(root)
    context = _fix_test_context(root, pack_path, pack)
    captured: list[dict | None] = []

    class FakeLLMProposer:
        name = "llm"

        def __init__(self, client):
            pass

        def propose(self, pack, sources, feedback=None):
            captured.append(feedback)
            return {"path": "index.html", "old": "second-old", "new": "second-new",
                    "explanation": "针对首次执行反馈修订", "proposer": "llm"}

    with patch.object(ui, "GAMES_DIR", root / "games"), \
            patch.object(ui._client.cfg, "available", return_value=True), \
            patch.object(ui, "LLMProposer", FakeLLMProposer):
        md, state, approve_update, reject_update = ui.propose_fix(
            "fixture", str(pack_path), "manual-old", "manual-new",
            previous_fix=json.dumps(_failed_fix_payload(context)))

    feedback = captured[0]
    assert feedback["defect_after"]["kind"] == "unwinnable"
    assert feedback["regression"] == {"seeds": 5, "defects": {}, "errors": 0}
    assert feedback["patch"]["new"] == "first-new"
    assert feedback["notes"] == ["缺陷仍存在：unwinnable"]
    assert state.status == "pending" and state.new == "second-new"
    assert "第 2 次补丁待审批" in md
    assert "首次执行反馈" in md and "unwinnable" in md
    assert approve_update["interactive"] is True and reject_update["interactive"] is True


def test_propose_fix_ignores_feedback_from_stale_context(root: Path) -> None:
    from playtest import ui

    _game_dir, pack_path, pack = _fix_fixture(root)
    context = _fix_test_context(root, pack_path, pack)
    captured: list[dict | None] = []

    class FakeLLMProposer:
        name = "llm"

        def __init__(self, client):
            pass

        def propose(self, pack, sources, feedback=None):
            captured.append(feedback)
            return {"path": "index.html", "old": "fresh-old", "new": "fresh-new"}

    with patch.object(ui, "GAMES_DIR", root / "games"), \
            patch.object(ui._client.cfg, "available", return_value=True), \
            patch.object(ui, "LLMProposer", FakeLLMProposer):
        for key in context:
            stale = _failed_fix_payload(context)
            stale[key] = "stale"
            md, state, _approve_update, _reject_update = ui.propose_fix(
                "fixture", str(pack_path), "manual-old", "manual-new", previous_fix=stale)
            assert captured[-1] is None
            assert state.status == "pending" and state.new == "fresh-new"
            assert "第 1 次补丁待审批" in md and "first-new" not in md


def test_propose_fix_stops_after_three_attempts(root: Path) -> None:
    from playtest import ui

    _game_dir, pack_path, pack = _fix_fixture(root)
    context = _fix_test_context(root, pack_path, pack)
    previous = _failed_fix_payload(context)
    previous["history"] = [_failed_fix_payload(context), _failed_fix_payload(context)]
    with patch.object(ui, "GAMES_DIR", root / "games"), \
            patch.object(ui._client.cfg, "available", return_value=True), \
            patch.object(ui, "LLMProposer", side_effect=AssertionError("must not propose fourth attempt")):
        md, state, approve_update, reject_update = ui.propose_fix(
            "fixture", str(pack_path), "manual-old", "manual-new", previous_fix=previous)
    assert state is None
    assert "3 次" in md
    assert approve_update["interactive"] is False and reject_update["interactive"] is False


def test_apply_fix_keeps_first_failure_and_shows_second_regression(root: Path) -> None:
    from playtest import ui
    from playtest.fixer import FixResult

    _game_dir, pack_path, pack = _fix_fixture(root)
    context = _fix_test_context(root, pack_path, pack)
    with patch.object(ui, "GAMES_DIR", root / "games"), \
            patch.object(ui._client.cfg, "available", return_value=False):
        _md, pending, _approve_update, _reject_update = ui.propose_fix(
            "fixture", str(pack_path), "second-old", "second-new")

    def fake_fix(game_arg, pack_arg, proposer, workdir, expected_source_digest=None, progress=None):
        patch_obj = proposer.propose(pack_arg, {})
        return FixResult(
            True, patch_obj["proposer"], patch_obj, pack_arg["defect"], None,
            {"seeds": 5, "defects": {}, "errors": 0}, ["缺陷判据不再开火"],
        )

    with patch.object(ui, "GAMES_DIR", root / "games"), \
            patch.object(ui, "fix", side_effect=fake_fix), \
            patch.object(ui, "_pw", side_effect=lambda fn, *args, **kwargs: fn(*args, **kwargs)):
        result = ui.apply_fix(
            "fixture", str(pack_path), pending, previous_fix=_failed_fix_payload(context))
    md, payload = result[0], json.loads(result[1])
    assert payload["ok"] is True
    assert payload["history"][0]["patch"]["new"] == "first-new"
    assert payload["history"][0]["ok"] is False
    assert "第 1 次执行反馈" in md and "first-new" in md
    assert "第 2 次修复结果" in md
    assert "回归（其余种子）" in md and "defects" in md


def test_reset_fix_outputs_clears_stale_approval_with_valid_json() -> None:
    from playtest import ui

    fix_json, fix_md, approval_md, approval_state, approve_update, reject_update, stale_verdict = \
        ui._reset_fix_outputs()
    assert json.loads(fix_json)["skipped"] is True
    assert fix_md == "" and approval_md == "" and stale_verdict == ""
    assert approval_state is None
    assert approve_update["interactive"] is False and reject_update["interactive"] is False


def test_reset_fix_outputs_also_clears_stale_fix_verdict() -> None:
    from playtest import ui

    reset = ui._reset_fix_outputs()
    assert len(reset) == 7
    assert reset[-1] == ""


def _assert_stale_fix_outputs(result: tuple) -> None:
    from gradio.helpers import skip

    assert result == (skip(),) * 7


def test_apply_fix_discards_result_when_pack_reset_happens_during_execution(root: Path) -> None:
    from playtest import ui

    _game_dir, pack_path, _pack = _fix_fixture(root)
    with patch.object(ui, "GAMES_DIR", root / "games"), \
            patch.object(ui._client.cfg, "available", return_value=False):
        _md, pending, _approve_update, _reject_update = ui.propose_fix(
            "fixture", str(pack_path), "manual-old", "manual-new")

    def reset_during_fix(*args, **kwargs):
        ui._reset_fix_outputs()
        return "ok", json.dumps({"ok": True, "patch": {"path": "index.html", "old": "a", "new": "b"}})

    with patch.object(ui, "GAMES_DIR", root / "games"), \
            patch.object(ui, "do_fix", side_effect=reset_during_fix):
        result = ui.apply_fix("fixture", str(pack_path), pending)
    _assert_stale_fix_outputs(result)


def test_first_same_pack_reset_discards_inflight_fix(root: Path) -> None:
    from types import SimpleNamespace
    from playtest import ui

    _game_dir, pack_path, _pack = _fix_fixture(root)
    session = SimpleNamespace(session_hash="first-same-pack-reset")
    with patch.object(ui, "GAMES_DIR", root / "games"), \
            patch.object(ui._client.cfg, "available", return_value=False):
        _md, pending, _approve_update, _reject_update = ui.propose_fix(
            "fixture", str(pack_path), "manual-old", "manual-new")

    def reset_during_fix(*args, **kwargs):
        ui._reset_fix_outputs(str(pack_path), request=session)
        return "ok", json.dumps({"ok": True, "patch": {"path": "index.html", "old": "a", "new": "b"}})

    with patch.object(ui, "GAMES_DIR", root / "games"), \
            patch.object(ui, "do_fix", side_effect=reset_during_fix):
        result = ui.apply_fix("fixture", str(pack_path), pending, request=session)
    _assert_stale_fix_outputs(result)


def test_reset_same_session_to_no_pack_discards_inflight_fix(root: Path) -> None:
    from types import SimpleNamespace
    from playtest import ui

    _game_dir, pack_path, _pack = _fix_fixture(root)
    session = SimpleNamespace(session_hash="same-session-no-pack-reset")
    ui._reset_fix_outputs(str(pack_path), request=session)
    with patch.object(ui, "GAMES_DIR", root / "games"), \
            patch.object(ui._client.cfg, "available", return_value=False):
        _md, pending, _approve_update, _reject_update = ui.propose_fix(
            "fixture", str(pack_path), "manual-old", "manual-new")

    def reset_during_fix(*args, **kwargs):
        ui._reset_fix_outputs(None, request=session)
        return "ok", json.dumps({"ok": True, "patch": {"path": "index.html", "old": "a", "new": "b"}})

    with patch.object(ui, "GAMES_DIR", root / "games"), \
            patch.object(ui, "do_fix", side_effect=reset_during_fix):
        result = ui.apply_fix("fixture", str(pack_path), pending, request=session)
    _assert_stale_fix_outputs(result)


def test_propose_fix_cannot_bypass_server_attempt_limit(root: Path) -> None:
    from playtest import ui

    _game_dir, pack_path, _pack = _fix_fixture(root)
    with patch.object(ui, "GAMES_DIR", root / "games"), \
            patch.object(ui._client.cfg, "available", return_value=False), \
            patch.object(ui, "do_fix", return_value=(
                "仍然红", json.dumps(_failed_fix_payload()))):
        for _ in range(3):
            _md, pending, _approve_update, _reject_update = ui.propose_fix(
                "fixture", str(pack_path), "manual-old", "manual-new")
            assert pending is not None
            ui.apply_fix("fixture", str(pack_path), pending)

        md, state, approve_update, reject_update = ui.propose_fix(
            "fixture", str(pack_path), "manual-old", "manual-new")
    assert state is None
    assert "3 次" in md
    assert approve_update["interactive"] is False and reject_update["interactive"] is False


def test_fix_attempt_limit_is_isolated_between_sessions(root: Path) -> None:
    from types import SimpleNamespace
    from playtest import ui

    _game_dir, pack_path, pack = _fix_fixture(root)
    context = _fix_test_context(root, pack_path, pack)
    session_a = SimpleNamespace(session_hash="fix-cap-session-a")
    session_b = SimpleNamespace(session_hash="fix-cap-session-b")
    failure = json.dumps(_failed_fix_payload(context), ensure_ascii=False)
    with patch.object(ui, "GAMES_DIR", root / "games"), \
            patch.object(ui._client.cfg, "available", return_value=False), \
            patch.object(ui, "do_fix", return_value=("仍然红", failure)):
        for _ in range(3):
            _md, pending, _approve_update, _reject_update = ui.propose_fix(
                "fixture", str(pack_path), "manual-old", "manual-new", request=session_a)
            assert pending is not None
            ui.apply_fix("fixture", str(pack_path), pending, request=session_a)

        md_a, state_a, _approve_update, _reject_update = ui.propose_fix(
            "fixture", str(pack_path), "manual-old", "manual-new", request=session_a)
        md_b, state_b, approve_update, reject_update = ui.propose_fix(
            "fixture", str(pack_path), "manual-old", "manual-new", request=session_b)

    assert state_a is None and "3 次" in md_a
    assert state_b is not None and state_b.status == "pending"
    assert approve_update["interactive"] is True and reject_update["interactive"] is True

    with patch.object(ui, "GAMES_DIR", root / "games"), \
            patch.object(ui, "do_fix", return_value=("仍然红", failure)):
        result_b = ui.apply_fix(
            "fixture", str(pack_path), state_b, request=session_b)
    assert "第 1 次补丁已批准并执行" in result_b[2]


def test_reset_for_another_pack_preserves_inflight_fix(root: Path) -> None:
    from playtest import ui

    _game_dir, pack_path, _pack = _fix_fixture(root)
    other_pack = root / "other-pack.json"
    other_pack.write_bytes(pack_path.read_bytes())
    with patch.object(ui, "GAMES_DIR", root / "games"), \
            patch.object(ui._client.cfg, "available", return_value=False):
        _md, pending, _approve_update, _reject_update = ui.propose_fix(
            "fixture", str(pack_path), "manual-old", "manual-new")

    def reset_other_pack_during_fix(*args, **kwargs):
        ui._reset_fix_outputs(str(other_pack))
        return "ok", json.dumps({"ok": True, "patch": {"path": "index.html", "old": "a", "new": "b"}})

    with patch.object(ui, "GAMES_DIR", root / "games"), \
            patch.object(ui, "do_fix", side_effect=reset_other_pack_during_fix):
        result = ui.apply_fix("fixture", str(pack_path), pending)
    assert result[0] == "ok"
    assert json.loads(result[1])["ok"] is True
    assert result[5] is not None


def test_reset_in_another_session_does_not_invalidate_current_pack(root: Path) -> None:
    from types import SimpleNamespace
    from playtest import ui

    _game_dir, pack_path, _pack = _fix_fixture(root)
    other_pack = root / "other-pack.json"
    other_pack.write_bytes(pack_path.read_bytes())
    session_a = SimpleNamespace(session_hash="session-a")
    session_b = SimpleNamespace(session_hash="session-b")
    ui._reset_fix_outputs(str(pack_path), request=session_a)
    ui._reset_fix_outputs(str(other_pack), request=session_b)
    with patch.object(ui, "GAMES_DIR", root / "games"), \
            patch.object(ui._client.cfg, "available", return_value=False):
        _md, pending, _approve_update, _reject_update = ui.propose_fix(
            "fixture", str(pack_path), "manual-old", "manual-new")

    def reset_other_session_during_fix(*args, **kwargs):
        ui._reset_fix_outputs(None, request=session_b)
        return "ok", json.dumps({"ok": True, "patch": {"path": "index.html", "old": "a", "new": "b"}})

    with patch.object(ui, "GAMES_DIR", root / "games"), \
            patch.object(ui, "do_fix", side_effect=reset_other_session_during_fix):
        result = ui.apply_fix("fixture", str(pack_path), pending)
    assert result[0] == "ok"
    assert json.loads(result[1])["ok"] is True


def test_reset_same_pack_in_other_session_preserves_inflight_fix(root: Path) -> None:
    from types import SimpleNamespace
    from playtest import ui

    _game_dir, pack_path, _pack = _fix_fixture(root)
    session_a = SimpleNamespace(session_hash="same-pack-session-a")
    session_b = SimpleNamespace(session_hash="same-pack-session-b")
    ui._reset_fix_outputs(str(pack_path), request=session_a)
    ui._reset_fix_outputs(str(pack_path), request=session_b)
    with patch.object(ui, "GAMES_DIR", root / "games"), \
            patch.object(ui._client.cfg, "available", return_value=False):
        _md, pending, _approve_update, _reject_update = ui.propose_fix(
            "fixture", str(pack_path), "manual-old", "manual-new")

    def reset_other_session_during_fix(*args, **kwargs):
        ui._reset_fix_outputs(None, request=session_b)
        return "ok", json.dumps({"ok": True, "patch": {"path": "index.html", "old": "a", "new": "b"}})

    with patch.object(ui, "GAMES_DIR", root / "games"), \
            patch.object(ui, "do_fix", side_effect=reset_other_session_during_fix):
        result = ui.apply_fix("fixture", str(pack_path), pending, request=session_a)
    assert result[0] == "ok"
    assert json.loads(result[1])["ok"] is True
    assert result[5] is not None


def test_reset_same_session_to_another_pack_discards_inflight_fix(root: Path) -> None:
    from types import SimpleNamespace
    from playtest import ui

    _game_dir, pack_path, _pack = _fix_fixture(root)
    other_pack = root / "same-session-other-pack.json"
    other_pack.write_bytes(pack_path.read_bytes())
    session = SimpleNamespace(session_hash="same-session-pack-switch")
    ui._reset_fix_outputs(str(pack_path), request=session)
    with patch.object(ui, "GAMES_DIR", root / "games"), \
            patch.object(ui._client.cfg, "available", return_value=False):
        _md, pending, _approve_update, _reject_update = ui.propose_fix(
            "fixture", str(pack_path), "manual-old", "manual-new")

    def reset_same_session_during_fix(*args, **kwargs):
        ui._reset_fix_outputs(str(other_pack), request=session)
        return "ok", json.dumps({"ok": True, "patch": {"path": "index.html", "old": "a", "new": "b"}})

    with patch.object(ui, "GAMES_DIR", root / "games"), \
            patch.object(ui, "do_fix", side_effect=reset_same_session_during_fix):
        result = ui.apply_fix("fixture", str(pack_path), pending, request=session)
    _assert_stale_fix_outputs(result)


def test_apply_fix_discards_result_when_reset_happens_during_verdict(root: Path) -> None:
    from playtest import ui

    _game_dir, pack_path, _pack = _fix_fixture(root)
    with patch.object(ui, "GAMES_DIR", root / "games"), \
            patch.object(ui._client.cfg, "available", return_value=False):
        _md, pending, _approve_update, _reject_update = ui.propose_fix(
            "fixture", str(pack_path), "manual-old", "manual-new")
    original_verdict = ui._verdict_after_fix

    def reset_during_verdict(*args, **kwargs):
        ui._reset_fix_outputs()
        return original_verdict(*args, **kwargs)

    with patch.object(ui, "GAMES_DIR", root / "games"), \
            patch.object(ui, "do_fix", return_value=(
                "ok", json.dumps({"ok": True, "patch": {"path": "index.html", "old": "a", "new": "b"}}))), \
            patch.object(ui, "_verdict_after_fix", side_effect=reset_during_verdict):
        result = ui.apply_fix("fixture", str(pack_path), pending)
    _assert_stale_fix_outputs(result)


def test_gradio_injects_request_into_apply_fix() -> None:
    from types import SimpleNamespace
    from gradio.helpers import special_args
    from playtest import ui

    request = SimpleNamespace(session_hash="apply-request-session")
    injected, _, _, _ = special_args(
        ui.apply_fix,
        inputs=["fixture", "pack.json", None, None, ""],
        request=request,
    )
    assert injected[-1] is request


def test_apply_fix_discards_preserved_payload_when_reset_precedes_early_error(root: Path) -> None:
    from playtest import ui

    _game_dir, pack_path, _pack = _fix_fixture(root)
    with patch.object(ui, "GAMES_DIR", root / "games"), \
            patch.object(ui._client.cfg, "available", return_value=False):
        _md, pending, _approve_update, _reject_update = ui.propose_fix(
            "fixture", str(pack_path), "manual-old", "manual-new")

    def reset_then_reject(*args, **kwargs):
        ui._reset_fix_outputs()
        raise ValueError("reset during approval")

    with patch.object(ui, "GAMES_DIR", root / "games"), \
            patch.object(ui, "consume_approval", side_effect=reset_then_reject):
        result = ui.apply_fix(
            "fixture", str(pack_path), pending,
            previous_fix=_failed_fix_payload())
    _assert_stale_fix_outputs(result)


def test_stale_early_error_does_not_clear_new_proposal(root: Path) -> None:
    from playtest import ui

    _game_dir, pack_path, _pack = _fix_fixture(root)
    with patch.object(ui, "GAMES_DIR", root / "games"), \
            patch.object(ui._client.cfg, "available", return_value=False):
        _md, pending, _approve_update, _reject_update = ui.propose_fix(
            "fixture", str(pack_path), "manual-old", "manual-new")
        fresh: list = []

        def reset_then_propose(*args, **kwargs):
            ui._reset_fix_outputs(str(pack_path))
            fresh.extend(ui.propose_fix(
                "fixture", str(pack_path), "fresh-old", "fresh-new"))
            raise ValueError("reset during approval")

        with patch.object(ui, "consume_approval", side_effect=reset_then_propose):
            result = ui.apply_fix("fixture", str(pack_path), pending)
    _assert_stale_fix_outputs(result)
    assert fresh[0] and fresh[1].status == "pending"


def test_propose_fix_discards_result_when_reset_happens_during_generation(root: Path) -> None:
    from types import SimpleNamespace
    from gradio.helpers import skip
    from playtest import ui

    _game_dir, pack_path, _pack = _fix_fixture(root)
    session = SimpleNamespace(session_hash="stale-proposal-session")
    ui._reset_fix_outputs(str(pack_path), request=session)

    def reset_during_stage(*args, **kwargs):
        ui._reset_fix_outputs(str(pack_path), request=session)
        return {"index.html": "<html>fixture</html>"}

    class FakeLLMProposer:
        name = "llm"

        def __init__(self, client):
            pass

        def propose(self, pack, sources, feedback=None):
            return {"path": "index.html", "old": "stale-old", "new": "stale-new"}

    from playtest.memory import EvidenceMemory

    with patch.object(ui, "GAMES_DIR", root / "games"), \
            patch.object(ui, "_MEMORY", EvidenceMemory(root / "empty-memory.sqlite3")), \
            patch.object(ui._client.cfg, "available", return_value=True), \
            patch.object(ui, "stage_sources", side_effect=reset_during_stage), \
            patch.object(ui, "LLMProposer", FakeLLMProposer):
        result = ui.propose_fix(
            "fixture", str(pack_path), "manual-old", "manual-new", request=session)
    assert result == (skip(),) * 4


def test_reject_fix_discards_result_when_reset_happens_during_transition(root: Path) -> None:
    from types import SimpleNamespace
    from gradio.helpers import skip
    from playtest import ui

    _game_dir, pack_path, pack = _fix_fixture(root)
    context = _fix_test_context(root, pack_path, pack)
    pending = issue_approval(
        **context, path="index.html", old="old", new="new",
        proposer="manual", risk="medium",
    )
    session = SimpleNamespace(session_hash="stale-reject-session")
    ui._reset_fix_outputs(str(pack_path), request=session)
    original = ui.consume_approval

    def reset_during_reject(*args, **kwargs):
        ui._reset_fix_outputs(str(pack_path), request=session)
        return original(*args, **kwargs)

    with patch.object(ui, "consume_approval", side_effect=reset_during_reject):
        result = ui.reject_fix(pending, str(pack_path), request=session)
    assert result == (skip(),) * 4


def test_apply_fix_keeps_counted_skip_and_feeds_it_to_next_proposal(root: Path) -> None:
    from playtest import ui

    _game_dir, pack_path, pack = _fix_fixture(root)
    context = _fix_test_context(root, pack_path, pack)
    previous = _failed_fix_payload(context)
    pending = issue_approval(
        **context, path="index.html", old="second-old", new="second-new",
        proposer="manual", risk="medium",
    )
    skipped_payload = json.loads(ui._note_json("anchor_not_unique"))
    skipped_payload.update({
        **context,
        "counts_as_attempt": True,
        "retryable": False,
        "attempt": 2,
        "error_code": "anchor_not_unique",
        "patch": {"path": "index.html", "old": "second-old", "new": "second-new"},
        "notes": ["锚点出现 0 次"],
    })
    ui._FIX_ATTEMPTS.pop(ui._fix_attempt_key(context), None)
    with patch.object(ui, "GAMES_DIR", root / "games"), \
            patch.object(ui, "do_fix", return_value=(
                "❌ 补丁校验失败", json.dumps(skipped_payload, ensure_ascii=False))):
        result = ui.apply_fix(
            "fixture", str(pack_path), pending, previous_fix=previous)
    payload = json.loads(result[1])
    assert len(ui._fix_history(payload)) == 2
    assert ui._fix_history(payload)[1]["error_code"] == "anchor_not_unique"
    assert "执行失败" in result[0] and "不再开火" not in result[0]

    captured: list[dict | None] = []

    class FakeLLMProposer:
        name = "llm"

        def __init__(self, client):
            pass

        def propose(self, pack, sources, feedback=None):
            captured.append(feedback)
            return {"path": "index.html", "old": "third-old", "new": "third-new"}

    with patch.object(ui, "GAMES_DIR", root / "games"), \
            patch.object(ui._client.cfg, "available", return_value=True), \
            patch.object(ui, "LLMProposer", FakeLLMProposer):
        md, state, _approve_update, _reject_update = ui.propose_fix(
            "fixture", str(pack_path), "manual-old", "manual-new",
            previous_fix=payload)
    assert captured, md
    assert captured[0]["attempt"] == 2
    assert captured[0]["error_code"] == "anchor_not_unique"
    assert captured[0]["patch"]["new"] == "second-new"
    assert "第 3 次补丁待审批" in md and "anchor_not_unique" in md
    assert state.status == "pending"


def test_apply_fix_transient_skip_rolls_back_attempt_quota(root: Path) -> None:
    from playtest import ui

    _game_dir, pack_path, pack = _fix_fixture(root)
    context = _fix_test_context(root, pack_path, pack)
    pending = issue_approval(
        **context, path="index.html", old="first-old", new="first-new",
        proposer="manual", risk="medium",
    )
    transient = json.loads(ui._note_json("浏览器槽位被占用"))
    transient.update({"counts_as_attempt": False, "retryable": True})
    with patch.object(ui, "GAMES_DIR", root / "games"), \
            patch.object(ui, "do_fix", return_value=(
                "⏳ 浏览器槽位被占用。", json.dumps(transient, ensure_ascii=False))):
        ui.apply_fix("fixture", str(pack_path), pending)
    assert ui._fix_attempt_count(ui._fix_attempt_key(context)) == 0

    with patch.object(ui, "GAMES_DIR", root / "games"), \
            patch.object(ui._client.cfg, "available", return_value=False):
        md, state, _approve_update, _reject_update = ui.propose_fix(
            "fixture", str(pack_path), "first-old", "first-new")
    assert "第 1 次补丁待审批" in md and state.status == "pending"


def test_do_fix_serializes_execution_exception_attempts(root: Path) -> None:
    import hashlib
    from playtest import ui
    from playtest.trace import pack_id
    from tools.certify import source_digest

    game_dir, pack_path, pack = _fix_fixture(root)
    context = {
        "pack_id": pack_id(pack),
        "pack_sha256": hashlib.sha256(pack_path.read_bytes()).hexdigest(),
        "source_digest": source_digest(game_dir),
        "path": "index.html",
        "old": "approved-old",
        "new": "approved-new",
        "proposer": "manual",
        "risk": "medium",
    }
    approved = transition_approval(issue_approval(**context), "approve")

    class ExplodingSlot:
        def acquire(self, timeout):
            return True

        def release(self):
            pass

    error = RuntimeError("secret browser detail")
    error.attempts = []
    with patch.object(ui, "GAMES_DIR", root / "games"), \
            patch.object(ui, "_BROWSER_SLOT", ExplodingSlot()), \
            patch.object(ui, "_pw", side_effect=error):
        md, payload = ui.do_fix("fixture", str(pack_path), approved)
    data = json.loads(payload)
    assert data["skipped"] is True and data["counts_as_attempt"] is True
    assert data["error_code"] == "execution_error"
    assert data["attempts"] == []
    assert "secret browser detail" not in payload


def test_render_fix_history_marks_inconclusive_as_unverified() -> None:
    from playtest import ui

    rendered = ui._render_fix_history([{
        "ok": False,
        "patch": {"path": "index.html", "old": "a", "new": "b"},
        "defect_after": None,
        "defect_check": "inconclusive",
        "defect_check_reason": "truncated",
        "regression": {"seeds": 5, "defects": {}, "errors": 0},
        "notes": ["缺陷复验不可判定：truncated"],
    }])
    assert "不可判定" in rendered and "truncated" in rendered
    assert "不再开火" not in rendered


def test_fix_outputs_share_one_gradio_concurrency_group() -> None:
    from playtest import ui

    demo = ui.build()
    names = (ui.propose_fix, ui.apply_fix, ui.reject_fix, ui._reset_fix_outputs)
    groups = []
    for name in names:
        fns = [fn for fn in demo.fns.values() if fn.fn is name]
        assert len(fns) == 1, name.__name__
        groups.append(fns[0])
    assert groups[0].concurrency_id is not None
    assert len({fn.concurrency_id for fn in groups}) == 1
    assert all(fn.concurrency_limit == 1 for fn in groups)


def test_empty_fix_result_does_not_override_current_verdict() -> None:
    from playtest import ui

    assert ui._verdict_after_fix("", "{}", "## 本局结论：**未开火** ✅") == \
        "## 本局结论：**未开火** ✅"


def test_malformed_pack_url_is_rejected_without_crashing(root: Path) -> None:
    from playtest import ui

    _game_dir, pack_path, pack = _fix_fixture(root)
    pack["game"]["url"] = "http://["
    pack_path.write_text(json.dumps(pack), encoding="utf-8")
    with patch.object(ui, "GAMES_DIR", root / "games"):
        loaded, _raw, error = ui._read_fix_pack(str(pack_path), "fixture")
    assert loaded is None
    assert error and "不属于" in error


def main() -> None:
    from playtest import ui
    from playtest.memory import EvidenceMemory

    with tempfile.TemporaryDirectory(prefix="playtest-m14-") as directory:
        root = Path(directory)
        ui._MEMORY = EvidenceMemory(root / "m14-memory.sqlite3")
        memory_lookup = patch.object(EvidenceMemory, "lookup", return_value=None)
        memory_lookup.start()
        test_run_store_round_trip(root)
        test_run_store_rejects_unknown_run(root)
        test_compare_reports_delta(root)
        test_compare_reads_episode_metrics_without_inventing_missing_values(root)
        test_issue_export_uses_run_evidence_and_pack_signature(root)
        test_issue_export_without_pack_is_honest_and_has_no_link(root)
        test_issue_export_does_not_show_stale_pack_path_when_pack_is_unavailable(root)
        test_issue_export_uses_pack_actions_when_event_omits_witness(root)
        test_issue_export_reads_current_defect_event_evidence(root)
        test_issue_export_without_reproduction_evidence_says_not_collected(root)
        test_compare_does_not_treat_probe_depth_as_total_states(root)
        test_comparison_html_shows_missing_metrics_and_escapes_conclusions(root)
        test_issue_export_writes_draft_beside_run_export(root)
        test_generated_downloads_stay_in_the_guarded_export_directory(root)
        test_gradio_server_forces_both_proxy_variables(root)
        test_export_contains_evidence_chain(root)
        test_patch_requires_approval()
        test_approval_token_rejects_context_or_patch_drift()
        test_approval_token_signature_rejects_forged_status_and_synchronized_fields()
        test_do_replay_rejects_malformed_persistent_before_browser_slot(root)
        test_fix_rejects_pack_from_another_game_before_approval(root)
        test_do_fix_requires_valid_approval_and_never_regenerates(root)
        test_do_fix_source_drift_after_slot_is_counted(root)
        test_do_fix_inconclusive_title_is_not_red(root)
        test_do_fix_regression_break_is_not_reported_as_still_red(root)
        test_apply_fix_returns_approved_state_and_rejects_replay(root)
        test_apply_fix_counted_skip_preserves_execution_history(root)
        test_propose_fix_manual_patch_binds_before_approval(root)
        test_propose_fix_binds_exact_llm_patch_before_approval(root)
        test_propose_fix_uses_execution_feedback_for_second_approval(root)
        test_propose_fix_ignores_feedback_from_stale_context(root)
        test_propose_fix_stops_after_three_attempts(root)
        test_apply_fix_keeps_first_failure_and_shows_second_regression(root)
        test_reset_fix_outputs_clears_stale_approval_with_valid_json()
        test_reset_fix_outputs_also_clears_stale_fix_verdict()
        test_apply_fix_discards_result_when_pack_reset_happens_during_execution(root)
        test_first_same_pack_reset_discards_inflight_fix(root)
        test_reset_same_session_to_no_pack_discards_inflight_fix(root)
        test_propose_fix_cannot_bypass_server_attempt_limit(root)
        test_fix_attempt_limit_is_isolated_between_sessions(root)
        test_reset_for_another_pack_preserves_inflight_fix(root)
        test_reset_in_another_session_does_not_invalidate_current_pack(root)
        test_reset_same_pack_in_other_session_preserves_inflight_fix(root)
        test_reset_same_session_to_another_pack_discards_inflight_fix(root)
        test_apply_fix_discards_result_when_reset_happens_during_verdict(root)
        test_gradio_injects_request_into_apply_fix()
        test_apply_fix_discards_preserved_payload_when_reset_precedes_early_error(root)
        test_stale_early_error_does_not_clear_new_proposal(root)
        test_propose_fix_discards_result_when_reset_happens_during_generation(root)
        test_reject_fix_discards_result_when_reset_happens_during_transition(root)
        test_apply_fix_keeps_counted_skip_and_feeds_it_to_next_proposal(root)
        test_apply_fix_transient_skip_rolls_back_attempt_quota(root)
        test_do_fix_serializes_execution_exception_attempts(root)
        test_render_fix_history_marks_inconclusive_as_unverified()
        test_fix_outputs_share_one_gradio_concurrency_group()
        test_empty_fix_result_does_not_override_current_verdict()
        test_malformed_pack_url_is_rejected_without_crashing(root)
        memory_lookup.stop()
    print("m14_runs: PASS")


if __name__ == "__main__":
    main()
