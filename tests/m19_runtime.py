"""Task 3：B-lite 持久化 Agent 运行时的红绿回归。

覆盖：图校验、摘要落盘、断点续跑、单写者、幂等键、能力授权、取消、漂移拒绝、
并发互斥、输出不可序列化、CLI 扫描接入、UI 分析接入。
"""
from __future__ import annotations

import json
import os
import pathlib
import sys
import tempfile
import threading

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from playtest.runtime import (  # noqa: E402
    AgentRuntime,
    DigestDrift,
    GraphError,
    NodeFailed,
    NodeSpec,
    RuntimeStore,
    TaskGraph,
    ToolRegistry,
    WriterBusy,
)


def _store(root: pathlib.Path) -> RuntimeStore:
    return RuntimeStore(root / "runtime.sqlite3")


def _registry(handler=None) -> ToolRegistry:
    registry = ToolRegistry()
    registry.register("noop", handler or (lambda ctx: {"ok": True}))
    return registry


def test_graph_validation_rejects_duplicates_missing_deps_and_cycles() -> None:
    with tempfile.TemporaryDirectory(prefix="playtest-m19-") as directory:
        root = pathlib.Path(directory)

        try:
            TaskGraph(nodes=(NodeSpec("a", "noop"), NodeSpec("a", "noop"))).validate()
        except GraphError as exc:
            assert "重复" in str(exc), exc
        else:
            raise AssertionError("重复节点必须被拒绝")

        try:
            TaskGraph(nodes=(NodeSpec("a", "noop", deps=("missing",)),)).validate()
        except GraphError as exc:
            assert "missing" in str(exc), exc
        else:
            raise AssertionError("缺依赖必须被拒绝")

        try:
            TaskGraph(nodes=(
                NodeSpec("a", "noop", deps=("b",)),
                NodeSpec("b", "noop", deps=("a",)),
            )).validate()
        except GraphError as exc:
            assert "环" in str(exc), exc
        else:
            raise AssertionError("有环必须被拒绝")


def test_start_persists_graph_digest_and_input_digest() -> None:
    with tempfile.TemporaryDirectory(prefix="playtest-m19-") as directory:
        root = pathlib.Path(directory)
        store = _store(root)
        runtime = AgentRuntime(store, _registry())
        graph = TaskGraph(nodes=(NodeSpec("a", "noop", inputs={"x": 1}),))

        run_id = runtime.start(graph, {"game": "demo"})

        run = store.get_run(run_id)
        assert run is not None
        assert run["graph_digest"] == graph.digest
        assert len(run["input_digest"]) == 64
        assert run["status"] == "pending"
        states = store.node_states(run_id)
        assert states["a"]["status"] == "pending"
        assert states["a"]["inputs"]["x"] == 1


def test_resume_skips_completed_nodes_and_does_not_repeat_side_effects() -> None:
    with tempfile.TemporaryDirectory(prefix="playtest-m19-") as directory:
        root = pathlib.Path(directory)
        calls: list[str] = []

        def flaky(ctx):
            calls.append(ctx.node.name)
            if ctx.node.name == "b" and calls.count("b") == 1:
                raise RuntimeError("boom")
            return {"node": ctx.node.name}

        store = _store(root)
        runtime = AgentRuntime(store, _registry(flaky))
        graph = TaskGraph(nodes=(
            NodeSpec("a", "noop"),
            NodeSpec("b", "noop", deps=("a",)),
        ))
        run_id = runtime.start(graph, {})

        try:
            runtime.run(run_id)
        except NodeFailed as exc:
            assert exc.node == "b", exc.node
        else:
            raise AssertionError("节点失败必须显式抛出")

        assert calls == ["a", "b"], calls
        outcome = runtime.run(run_id)
        assert calls == ["a", "b", "b"], calls
        assert outcome.status == "succeeded"
        assert outcome.outputs["a"] == {"node": "a"}


def test_resume_refuses_to_take_over_a_running_writer() -> None:
    with tempfile.TemporaryDirectory(prefix="playtest-m19-") as directory:
        root = pathlib.Path(directory)
        store = _store(root)
        runtime = AgentRuntime(store, _registry())
        graph = TaskGraph(nodes=(NodeSpec("a", "noop"),))
        run_id = runtime.start(graph, {})

        assert store.acquire_lease(run_id, "other-writer", 300.0) is True
        try:
            runtime.run(run_id)
        except WriterBusy:
            pass
        else:
            raise AssertionError("活跃写者必须挡住接管")

        outcome = runtime.run(run_id, takeover=True)
        assert outcome.status == "succeeded"


def test_idempotency_key_prevents_duplicate_tool_side_effects() -> None:
    with tempfile.TemporaryDirectory(prefix="playtest-m19-") as directory:
        root = pathlib.Path(directory)
        side_effects: list[str] = []

        def charge(ctx):
            side_effects.append(ctx.node.name)
            return {"charged": True}

        store = _store(root)
        runtime = AgentRuntime(store, _registry(charge))
        graph = TaskGraph(nodes=(NodeSpec("a", "noop", idempotency_key="k1"),))

        first = runtime.start(graph, {})
        runtime.run(first)
        second = runtime.start(graph, {})
        outcome = runtime.run(second)

        assert side_effects == ["a"], side_effects
        assert outcome.outputs["a"] == {"charged": True}


def test_missing_capability_is_denied_before_the_handler_runs() -> None:
    with tempfile.TemporaryDirectory(prefix="playtest-m19-") as directory:
        root = pathlib.Path(directory)
        called: list[int] = []
        registry = ToolRegistry()
        registry.register("write", lambda ctx: called.append(1) or {}, capabilities=("fs.write",))
        store = _store(root)
        runtime = AgentRuntime(store, registry)
        graph = TaskGraph(nodes=(NodeSpec("a", "write"),))
        run_id = runtime.start(graph, {})

        try:
            runtime.run(run_id)
        except NodeFailed as exc:
            assert exc.code == "capability_denied", exc.code
        else:
            raise AssertionError("缺能力必须被拒绝")

        assert called == [], called
        state = store.node_states(run_id)["a"]
        assert state["error_code"] == "capability_denied"

        granted = AgentRuntime(store, registry, capabilities=("fs.write",))
        outcome = granted.run(run_id)
        assert outcome.status == "succeeded"
        assert called == [1]


def test_cancel_between_nodes_keeps_completed_checkpoints() -> None:
    with tempfile.TemporaryDirectory(prefix="playtest-m19-") as directory:
        root = pathlib.Path(directory)
        calls: list[str] = []

        def record(ctx):
            calls.append(ctx.node.name)
            return {"n": ctx.node.name}

        store = _store(root)
        runtime = AgentRuntime(store, _registry(record))
        graph = TaskGraph(nodes=(
            NodeSpec("a", "noop"),
            NodeSpec("b", "noop", deps=("a",)),
        ))
        run_id = runtime.start(graph, {})

        outcome = runtime.run(run_id, cancel=lambda: len(calls) >= 1)

        assert outcome.status == "cancelled"
        assert calls == ["a"], calls
        states = store.node_states(run_id)
        assert states["a"]["status"] == "succeeded"
        assert states["b"]["status"] != "succeeded"


def test_digest_drift_refuses_to_resume() -> None:
    with tempfile.TemporaryDirectory(prefix="playtest-m19-") as directory:
        root = pathlib.Path(directory)
        store = _store(root)
        runtime = AgentRuntime(store, _registry())
        graph = TaskGraph(nodes=(NodeSpec("a", "noop", inputs={"x": 1}),))
        run_id = runtime.start(graph, {"game": "demo"})

        try:
            runtime.resume(run_id, graph=TaskGraph(nodes=(NodeSpec("a", "noop", inputs={"x": 2}),)))
        except DigestDrift:
            pass
        else:
            raise AssertionError("图摘要漂移必须被拒绝")

        try:
            runtime.resume(run_id, inputs={"game": "other"})
        except DigestDrift:
            pass
        else:
            raise AssertionError("输入摘要漂移必须被拒绝")

        assert runtime.resume(run_id) == run_id


def test_concurrent_runners_are_mutually_exclusive() -> None:
    with tempfile.TemporaryDirectory(prefix="playtest-m19-") as directory:
        root = pathlib.Path(directory)
        started = threading.Event()
        release = threading.Event()

        def slow(ctx):
            started.set()
            release.wait(10)
            return {"ok": True}

        store = _store(root)
        registry = _registry(slow)
        runtime_a = AgentRuntime(store, registry, owner="writer-a")
        runtime_b = AgentRuntime(store, registry, owner="writer-b")
        graph = TaskGraph(nodes=(NodeSpec("a", "noop"),))
        run_id = runtime_a.start(graph, {})

        def worker() -> None:
            runtime_a.run(run_id)

        thread = threading.Thread(target=worker)
        thread.start()
        assert started.wait(10), "第一个写者没有启动"
        try:
            runtime_b.run(run_id)
        except WriterBusy:
            busy = True
        else:
            busy = False
        release.set()
        thread.join(10)
        assert busy, "第二个写者必须被挡住"


def test_non_serializable_output_fails_explicitly() -> None:
    with tempfile.TemporaryDirectory(prefix="playtest-m19-") as directory:
        root = pathlib.Path(directory)
        store = _store(root)
        runtime = AgentRuntime(store, _registry(lambda ctx: object()))
        graph = TaskGraph(nodes=(NodeSpec("a", "noop"),))
        run_id = runtime.start(graph, {})

        try:
            runtime.run(run_id)
        except NodeFailed as exc:
            assert exc.code == "output_not_serializable", exc.code
        else:
            raise AssertionError("不可序列化的输出必须显式失败")

        state = store.node_states(run_id)["a"]
        assert state["error_code"] == "output_not_serializable"
        assert store.get_run(run_id)["status"] == "failed"


def test_handler_node_failed_is_persisted() -> None:
    with tempfile.TemporaryDirectory(prefix="playtest-m19-") as directory:
        root = pathlib.Path(directory)
        store = _store(root)

        def reject(ctx):
            raise NodeFailed(ctx.node.name, "rejected_by_policy", "no")

        runtime = AgentRuntime(store, _registry(reject))
        run_id = runtime.start(TaskGraph(nodes=(NodeSpec("a", "noop"),)), {})
        try:
            runtime.run(run_id)
        except NodeFailed as exc:
            assert exc.code == "rejected_by_policy", exc.code
        else:
            raise AssertionError("主动 NodeFailed 必须显式抛出")
        assert store.node_states(run_id)["a"]["status"] == "failed"
        assert store.node_states(run_id)["a"]["error_code"] == "rejected_by_policy"
        assert store.get_run(run_id)["status"] == "failed"


def test_unknown_tool_fails_explicitly() -> None:
    with tempfile.TemporaryDirectory(prefix="playtest-m19-") as directory:
        root = pathlib.Path(directory)
        store = _store(root)
        runtime = AgentRuntime(store, ToolRegistry())
        run_id = runtime.start(TaskGraph(nodes=(NodeSpec("a", "missing"),)), {})
        try:
            runtime.run(run_id)
        except NodeFailed as exc:
            assert exc.code == "tool_not_registered", exc.code
        else:
            raise AssertionError("未注册工具必须显式失败")
        assert store.node_states(run_id)["a"]["status"] == "failed"
        assert store.node_states(run_id)["a"]["error_code"] == "tool_not_registered"
        assert store.get_run(run_id)["status"] == "failed"


def test_lease_refresh_cannot_steal_back_after_takeover() -> None:
    with tempfile.TemporaryDirectory(prefix="playtest-m19-") as directory:
        root = pathlib.Path(directory)
        store = _store(root)
        run_id_holder: list[str] = []

        def steal(ctx):
            assert store.acquire_lease(run_id_holder[0], "new-writer", 300.0, takeover=True)
            return {"ok": True}

        runtime = AgentRuntime(store, _registry(steal), owner="old-writer")
        run_id = runtime.start(TaskGraph(nodes=(NodeSpec("a", "noop"),)), {})
        run_id_holder.append(run_id)
        try:
            runtime.run(run_id)
        except WriterBusy:
            pass
        else:
            raise AssertionError("租约被显式接管后，原写者不能抢回")
        with store._conn() as db:
            owner = db.execute("SELECT owner FROM runtime_leases WHERE run_id=?", (run_id,)).fetchone()[0]
        assert owner == "new-writer", owner


def test_cli_scan_is_durable_and_keeps_exit_codes() -> None:
    from types import SimpleNamespace

    from playtest import agent as agent_module
    from playtest import cli

    with tempfile.TemporaryDirectory(prefix="playtest-m19-") as directory:
        root = pathlib.Path(directory)
        out_dir = root / "out"
        calls: list[int] = []

        def fake_run_episode(url, seed, policy, max_steps=60, **kwargs):
            calls.append(seed)
            return agent_module.EpisodeResult(
                seed=seed, policy="curiosity", steps=3, frames=3, distinct_states=2,
                reached_over=False, reached_win=False, error=None,
                policy_trace={}, render_note="",
            )

        args = SimpleNamespace(
            game="demo/index.html", seeds="1,2", policy="curiosity", max_steps=5,
            out=str(out_dir), fail_on_defect=False, har=None, resume=None,
            runtime_db=str(root / "runtime.sqlite3"),
        )

        original = agent_module.run_episode
        agent_module.run_episode = fake_run_episode
        try:
            code = cli.cmd_scan(args)
            run_id = cli.LAST_SCAN_RUN_ID
            assert code == 0, code
            assert len(calls) == 2, calls

            # 续跑：同一个 run 已有完成节点，不该重复跑局
            args.resume = run_id
            code = cli.cmd_scan(args)
        finally:
            agent_module.run_episode = original

        assert code == 0, code
        assert len(calls) == 2, calls
        store = RuntimeStore(root / "runtime.sqlite3")
        run = store.get_run(run_id)
        assert run is not None and run["status"] == "succeeded"


def test_cli_scan_idempotency_is_scoped_to_output_directory() -> None:
    from types import SimpleNamespace

    from playtest import agent as agent_module
    from playtest import cli

    with tempfile.TemporaryDirectory(prefix="playtest-m19-") as directory:
        root = pathlib.Path(directory)
        calls: list[str] = []

        def fake_run_episode(url, seed, policy, max_steps=60, **kwargs):
            calls.append(str(kwargs.get("out_dir", "")))
            return agent_module.EpisodeResult(
                seed=seed, policy="curiosity", steps=3, frames=3, distinct_states=2,
                reached_over=False, reached_win=False, error=None,
                policy_trace={}, render_note="",
            )

        args = SimpleNamespace(
            game="demo/index.html", seeds="1", policy="curiosity", max_steps=5,
            out=str(root / "out-a"), fail_on_defect=False, har=None, resume=None,
            runtime_db=str(root / "runtime.sqlite3"),
        )
        original = agent_module.run_episode
        agent_module.run_episode = fake_run_episode
        try:
            assert cli.cmd_scan(args) == 0
            args.out = str(root / "out-b")
            assert cli.cmd_scan(args) == 0
        finally:
            agent_module.run_episode = original
        assert len(calls) == 2, calls


def test_ui_analysis_resumes_from_checkpoint_without_replaying() -> None:
    from types import SimpleNamespace

    from playtest import agent as agent_module
    from playtest import ui

    with tempfile.TemporaryDirectory(prefix="playtest-m19-") as directory:
        root = pathlib.Path(directory)
        games = root / "games"
        game_dir = games / "fixture"
        game_dir.mkdir(parents=True)
        (game_dir / "index.html").write_text("<html>fixture</html>", encoding="utf-8")
        calls: list[int] = []

        def fake_run_episode(url, seed, policy, max_steps=20, **kwargs):
            calls.append(seed)
            return agent_module.EpisodeResult(
                seed=seed, policy="curiosity", steps=2, frames=2, distinct_states=1,
                reached_over=False, reached_win=False, error=None,
                policy_trace={}, render_note="",
            )

        # 密封 LLM：本测试验的是 checkpoint/resume 确定性，不是模型输出质量。
        # 共享端点瞬时失败会让首跑降级、resume 成功 ⇒ 两份报告不等而假红，故注入固定 stub。
        class _FakeLLM:
            class cfg:
                @staticmethod
                def available(): return True
                @staticmethod
                def reason_unavailable(): return ""
            class stat:
                last_error = ""
            def complete(self, messages, **kwargs):
                return '{"summary": "确定性总结（测试 stub）", "suggestions": []}'

        store = RuntimeStore(root / "runtime.sqlite3")
        runtime = AgentRuntime(store, ToolRegistry(), capabilities=("browser", "llm"))

        original_episode = ui.run_episode
        original_pw = ui._pw
        original_games = ui.GAMES_DIR
        original_client = ui._client
        ui.run_episode = fake_run_episode
        ui._pw = lambda fn, *args, **kwargs: fn(*args, **kwargs)
        ui.GAMES_DIR = games
        ui._client = _FakeLLM()
        try:
            outcome = ui.do_analyze_outcome("fixture", runtime=runtime)
            assert "AI" in outcome.report or outcome.report
            assert len(calls) == 1, calls
            run_id = runtime.store.list_runs(limit=1)[0]["run_id"]

            # 模拟「分析节点还没跑完就崩了」：把 analyze 节点打回 pending
            store.mark_node(run_id, "analyze", "pending")
            resumed = ui.do_analyze_outcome("fixture", runtime=runtime, resume_run_id=run_id)
        finally:
            ui.run_episode = original_episode
            ui._pw = original_pw
            ui.GAMES_DIR = original_games
            ui._client = original_client

        assert len(calls) == 1, calls
        assert resumed.report == outcome.report
        assert store.node_states(run_id)["analyze"]["status"] == "succeeded"


def main() -> int:
    tests = [
        test_graph_validation_rejects_duplicates_missing_deps_and_cycles,
        test_start_persists_graph_digest_and_input_digest,
        test_resume_skips_completed_nodes_and_does_not_repeat_side_effects,
        test_resume_refuses_to_take_over_a_running_writer,
        test_idempotency_key_prevents_duplicate_tool_side_effects,
        test_missing_capability_is_denied_before_the_handler_runs,
        test_cancel_between_nodes_keeps_completed_checkpoints,
        test_digest_drift_refuses_to_resume,
        test_concurrent_runners_are_mutually_exclusive,
        test_non_serializable_output_fails_explicitly,
        test_handler_node_failed_is_persisted,
        test_unknown_tool_fails_explicitly,
        test_lease_refresh_cannot_steal_back_after_takeover,
        test_cli_scan_is_durable_and_keeps_exit_codes,
        test_cli_scan_idempotency_is_scoped_to_output_directory,
        test_ui_analysis_resumes_from_checkpoint_without_replaying,
    ]
    for test in tests:
        try:
            test()
        except Exception as exc:  # noqa: BLE001 - 脚本约定：逐条报错再继续
            print(f"FAIL {test.__name__}: {type(exc).__name__}: {exc}", flush=True)
            raise
        print(f"PASS {test.__name__}", flush=True)
    print("m19_runtime: PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
