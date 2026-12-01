"""Task 4：完整 trace 与精确证据记忆的红绿回归。

记忆只在「同源码 + 同复现包 + 同缺陷签名 + 同工具版本」时命中，
而且命中也只是提示 —— 补丁仍然要走审批与本次复验。
"""
from __future__ import annotations

import hashlib
import json
import pathlib
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from playtest import __version__  # noqa: E402
from playtest.memory import EvidenceMemory, TraceLog, memory_key  # noqa: E402


def _kwargs(**overrides):
    data = {
        "source_digest": "src-1",
        "pack_id": "pack-1",
        "defect_signature": "sig-1",
        "tool_version": __version__,
    }
    data.update(overrides)
    return data


def test_memory_key_binds_all_four_dimensions() -> None:
    key = memory_key(**_kwargs())
    assert len(key) == 64
    assert key == memory_key(**_kwargs())
    for field in ("source_digest", "pack_id", "defect_signature", "tool_version"):
        assert memory_key(**_kwargs(**{field: "other"})) != key, field


def test_memory_records_and_looks_up_only_exact_key() -> None:
    with tempfile.TemporaryDirectory(prefix="playtest-m20-") as directory:
        memory = EvidenceMemory(pathlib.Path(directory) / "memory.sqlite3")
        patch = {"path": "index.html", "old": "a", "new": "b"}
        memory.record(**_kwargs(), patch=patch, ok=True, defect_check="clear",
                      regression={"seeds": 5, "defects": {}, "errors": 0},
                      notes=["缺陷判据不再开火"], cost={"calls": 1})

        hit = memory.lookup(**_kwargs())
        assert hit is not None
        assert hit["patch"]["new"] == "b"
        assert hit["ok"] is True

        assert memory.lookup(**_kwargs(source_digest="src-2")) is None
        assert memory.lookup(**_kwargs(defect_signature="sig-2")) is None
        assert memory.stats()["entries"] == 1


def test_failed_outcomes_are_not_returned_as_verified_hints() -> None:
    with tempfile.TemporaryDirectory(prefix="playtest-m20-") as directory:
        memory = EvidenceMemory(pathlib.Path(directory) / "memory.sqlite3")
        memory.record(**_kwargs(), patch={"path": "index.html", "old": "a", "new": "bad"},
                      ok=False, defect_check="defect", regression={}, notes=["缺陷仍存在"],
                      cost={})
        assert memory.lookup(**_kwargs()) is None
        assert memory.lookup(**_kwargs(), only_verified=False) is not None


def test_trace_log_records_tool_calls_in_order() -> None:
    with tempfile.TemporaryDirectory(prefix="playtest-m20-") as directory:
        trace = TraceLog(pathlib.Path(directory) / "trace.sqlite3")
        trace.record(run_id="r1", tool="propose", inputs={"pack": "p"}, output={"ok": True},
                     cost={"calls": 1}, wall_ms=10)
        trace.record(run_id="r1", tool="execute", inputs={"patch": "x"}, output={"ok": False},
                     cost={"calls": 2}, wall_ms=20)
        trace.record(run_id="r2", tool="propose", inputs={}, output={}, cost={}, wall_ms=1)

        rows = trace.list("r1")
        assert [row["tool"] for row in rows] == ["propose", "execute"]
        assert rows[1]["cost"]["calls"] == 2
        assert rows[1]["wall_ms"] == 20
        assert len(trace.list("r2")) == 1


def test_trace_log_paginates_in_stable_order() -> None:
    with tempfile.TemporaryDirectory(prefix="playtest-m20-") as directory:
        trace = TraceLog(pathlib.Path(directory) / "trace.sqlite3")
        for index in range(5):
            trace.record(run_id="r1", tool="propose", inputs={"index": index},
                         output={"ok": True}, cost={}, wall_ms=index)
        page = trace.page("r1", limit=2, offset=1)
        assert page["total"] == 5
        assert [row["seq"] for row in page["items"]] == [2, 3]
        assert [row["inputs"]["index"] for row in page["items"]] == [1, 2]
        try:
            trace.page("r1", limit=0)
        except ValueError:
            pass
        else:
            raise AssertionError("limit=0 必须被拒绝")


def test_do_fix_skipped_outcome_is_traced() -> None:
    from unittest.mock import patch

    from playtest import ui

    with tempfile.TemporaryDirectory(prefix="playtest-m20-") as directory:
        trace = TraceLog(pathlib.Path(directory) / "trace.sqlite3")
        with patch.object(ui, "_TRACE", trace):
            md, payload = ui.do_fix("fixture", None, None)
        rows = trace.list("fix:missing-pack")
        assert len(rows) == 1, rows
        assert rows[0]["tool"] == "fix"
        assert rows[0]["output"]["reason"] == "还没有复现包"
        assert rows[0]["output"]["counts_as_attempt"] is False
        assert "先跑一次试玩" in md
        assert json.loads(payload)["counts_as_attempt"] is False


def test_analyze_episode_persists_complete_policy_trace() -> None:
    from types import SimpleNamespace
    from unittest.mock import patch

    from playtest import analyze, ui

    with tempfile.TemporaryDirectory(prefix="playtest-m20-") as directory:
        root = pathlib.Path(directory)
        trace = TraceLog(root / "trace.sqlite3")
        episode = SimpleNamespace(
            seed=7, error="boom", error_kind="browser_error", resources_blocked=False,
            policy_trace={"calls": {"llm": 2}, "decisions": [{"action": "wait"}]},
            action_trace=[{"i": 0, "action": "wait", "hash_before": "a", "hash_after": "a"}],
            pack=None,
        )
        with patch.object(ui, "_TRACE", trace), \
                patch.object(analyze, "analyze_game", return_value=SimpleNamespace(usage={})), \
                patch.object(analyze, "render_report_md", return_value="report"):
            report = ui._analyze_episode(root, root, episode)
        rows = trace.list(f"analysis:{root.name}:7")
        assert len(rows) == 1, rows
        assert rows[0]["output"]["policy_trace"] == episode.policy_trace
        assert rows[0]["output"]["action_trace"] == episode.action_trace
        assert rows[0]["output"]["error"] == "boom"
        assert "report" in report


def _fixture(root: pathlib.Path):
    from playtest import ui

    game_dir = root / "games" / "fixture"
    game_dir.mkdir(parents=True, exist_ok=True)
    (game_dir / "index.html").write_text("<html>fixture</html>", encoding="utf-8")
    pack = {
        "game": {"url": (game_dir / "index.html").resolve().as_uri()},
        "initial_state": {"seed": 7, "hash": "initial", "frame": 0},
        "actions": [{"action": "wait", "hash_after": "after", "frame": 1}],
        "defect": {"kind": "unwinnable", "signature": "sig-1", "detail": {}},
    }
    pack_path = root / "pack.json"
    pack_path.write_text(json.dumps(pack, ensure_ascii=False), encoding="utf-8")
    return game_dir, pack_path, pack


def test_propose_fix_uses_verified_memory_without_calling_the_model() -> None:
    from unittest.mock import patch

    from playtest import ui
    from playtest.trace import pack_id
    from tools.certify import source_digest

    with tempfile.TemporaryDirectory(prefix="playtest-m20-") as directory:
        root = pathlib.Path(directory)
        game_dir, pack_path, pack = _fixture(root)
        memory = EvidenceMemory(root / "memory.sqlite3")
        memory.record(source_digest=source_digest(game_dir), pack_id=pack_id(pack),
                      defect_signature="sig-1", tool_version=__version__,
                      patch={"path": "index.html", "old": "remembered-old",
                             "new": "remembered-new"},
                      ok=True, defect_check="clear", regression={}, notes=[], cost={})

        def explode(*args, **kwargs):
            raise AssertionError("记忆命中时不该再调用模型")

        with patch.object(ui, "GAMES_DIR", root / "games"), \
                patch.object(ui, "_MEMORY", memory), \
                patch.object(ui._client.cfg, "available", return_value=True), \
                patch.object(ui, "LLMProposer", explode):
            md, approval, approve_update, reject_update = ui.propose_fix(
                "fixture", str(pack_path), "", "")

        assert approval is not None
        assert approval.proposer == "memory"
        assert approval.new == "remembered-new"
        assert "记忆" in md
        assert approve_update["interactive"] is True


def test_propose_fix_ignores_memory_from_another_source_tree() -> None:
    from unittest.mock import patch

    from playtest import ui
    from playtest.trace import pack_id
    from tools.certify import source_digest

    with tempfile.TemporaryDirectory(prefix="playtest-m20-") as directory:
        root = pathlib.Path(directory)
        game_dir, pack_path, pack = _fixture(root)
        memory = EvidenceMemory(root / "memory.sqlite3")
        memory.record(source_digest="some-other-tree", pack_id=pack_id(pack),
                      defect_signature="sig-1", tool_version=__version__,
                      patch={"path": "index.html", "old": "a", "new": "b"},
                      ok=True, defect_check="clear", regression={}, notes=[], cost={})

        with patch.object(ui, "GAMES_DIR", root / "games"), \
                patch.object(ui, "_MEMORY", memory), \
                patch.object(ui._client.cfg, "available", return_value=False):
            md, approval, _approve_update, _reject_update = ui.propose_fix(
                "fixture", str(pack_path), "manual-old", "manual-new")

        assert approval is not None
        assert approval.proposer == "manual"
        assert approval.new == "manual-new"


def test_explicit_manual_patch_wins_over_memory_when_model_unavailable() -> None:
    from unittest.mock import patch

    from playtest import ui
    from playtest.trace import pack_id
    from tools.certify import source_digest

    with tempfile.TemporaryDirectory(prefix="playtest-m20-") as directory:
        root = pathlib.Path(directory)
        game_dir, pack_path, pack = _fixture(root)
        memory = EvidenceMemory(root / "memory.sqlite3")
        memory.record(source_digest=source_digest(game_dir), pack_id=pack_id(pack),
                      defect_signature="sig-1", tool_version=__version__,
                      patch={"path": "index.html", "old": "remembered-old",
                             "new": "remembered-new"},
                      ok=True, defect_check="clear", regression={}, notes=[], cost={})

        with patch.object(ui, "GAMES_DIR", root / "games"), \
                patch.object(ui, "_MEMORY", memory), \
                patch.object(ui._client.cfg, "available", return_value=False):
            md, approval, _approve_update, _reject_update = ui.propose_fix(
                "fixture", str(pack_path), "manual-old", "manual-new")

        assert approval is not None
        assert approval.proposer == "manual"
        assert approval.old == "manual-old"
        assert approval.new == "manual-new"
        assert "remembered-new" not in md


def test_do_fix_records_the_outcome_into_memory() -> None:
    from unittest.mock import patch

    from playtest import ui
    from playtest.approvals import issue_approval, transition_approval
    from playtest.fixer import FixResult
    from playtest.trace import pack_id
    from tools.certify import source_digest

    with tempfile.TemporaryDirectory(prefix="playtest-m20-") as directory:
        root = pathlib.Path(directory)
        game_dir, pack_path, pack = _fixture(root)
        memory = EvidenceMemory(root / "memory.sqlite3")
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
            return FixResult(True, patch_obj["proposer"], patch_obj, pack_arg["defect"], None,
                             {"seeds": 5, "defects": {}, "errors": 0}, ["缺陷判据不再开火"])

        with patch.object(ui, "GAMES_DIR", root / "games"), \
                patch.object(ui, "_MEMORY", memory), \
                patch.object(ui, "fix", side_effect=fake_fix), \
                patch.object(ui, "_pw", side_effect=lambda fn, *args, **kwargs: fn(*args, **kwargs)):
            md, payload = ui.do_fix("fixture", str(pack_path), approved)

        assert "红转绿" in md
        hit = memory.lookup(source_digest=context["source_digest"], pack_id=context["pack_id"],
                            defect_signature="sig-1", tool_version=__version__)
        assert hit is not None
        assert hit["patch"]["new"] == "approved-new"
        assert hit["ok"] is True


def main() -> int:
    tests = [
        test_memory_key_binds_all_four_dimensions,
        test_memory_records_and_looks_up_only_exact_key,
        test_failed_outcomes_are_not_returned_as_verified_hints,
        test_trace_log_records_tool_calls_in_order,
        test_trace_log_paginates_in_stable_order,
        test_do_fix_skipped_outcome_is_traced,
        test_analyze_episode_persists_complete_policy_trace,
        test_propose_fix_uses_verified_memory_without_calling_the_model,
        test_propose_fix_ignores_memory_from_another_source_tree,
        test_explicit_manual_patch_wins_over_memory_when_model_unavailable,
        test_do_fix_records_the_outcome_into_memory,
    ]
    for test in tests:
        try:
            test()
        except Exception as exc:  # noqa: BLE001
            print(f"FAIL {test.__name__}: {type(exc).__name__}: {exc}", flush=True)
            raise
        print(f"PASS {test.__name__}", flush=True)
    print("m20_memory: PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
