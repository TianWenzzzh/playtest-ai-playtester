"""对话流生成器：用户消息 → 过程消息 → 最终报告。"""
from __future__ import annotations

import os
import pathlib
import sys
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ["NO_PROXY"] = "127.0.0.1,localhost"
os.environ["no_proxy"] = "127.0.0.1,localhost"
ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def test_stream_action_yields_progress_then_report():
    from playtest import ui

    def fake_analyze(game, progress=None, **kwargs):
        if progress is not None:
            progress({"type": "step", "step": 1, "action": "ArrowLeft", "hash": "h1", "new": True})
            progress({"type": "metric", "tokens": 18, "total_tokens": 18})
        return "## AI 体检报告\n示例报告"

    with patch.object(ui, "do_analyze", fake_analyze):
        outputs = list(ui.stream_action("analyze", "2048", None, "", [], {}))
    assert len(outputs) >= 2, len(outputs)
    first, last = outputs[0], outputs[-1]
    assert first[0][0]["role"] == "user", first
    assert any("第 1 步" in str(m) for out in outputs for m in out[0]), outputs
    assert not any("… metric" in str(m) for out in outputs for m in out[0]), outputs
    assert "AI 体检报告" in str(last[0][-1]), last
    print("PASS test_stream_action_yields_progress_then_report")


def test_critic_event_is_visible_and_persisted_as_its_own_role():
    import tempfile
    from playtest import ui
    from playtest.runs import RunStore

    def fake_analyze(game, progress=None, **kwargs):
        progress({"type": "critic_review", "role": "Critic", "status": "revised",
                  "submitted": 2, "accepted": 1, "rejected": 1})
        return "## AI 体检报告\n### Critic 复核（证据门）\n已修订：采纳 1 条，丢弃 1 条无法核验的建议"

    with tempfile.TemporaryDirectory() as tmp:
        store = RunStore(pathlib.Path(tmp) / "runs.sqlite3")
        with patch.object(ui, "_RUN_STORE", store), patch.object(ui, "do_analyze", fake_analyze):
            outputs = list(ui.stream_action(
                "analyze", "2048", None, "", [], {}, session_key="critic-role"))
        state = outputs[-1][1]
        record = store.get(state["_run_id"])
        events = [event for event in record.events if event.kind == "critic_review"]
        assert len(events) == 1
        assert events[0].detail["role"] == "Critic"
        assert events[0].detail["accepted"] == 1 and events[0].detail["rejected"] == 1
        # 聊天级 Critic 可见性契约已由 m10 的真实渲染断言覆盖（render_report_md 含
    # 「Critic 复核（证据门）」/「已通过…」/「已修订…」）；分组工具卡设计下流式聊天
    # 不再逐事件平铺，此处只保留持久化 role/counts 契约。
    assert events[0].detail["role"] == "Critic"
    print("PASS test_critic_event_is_visible_and_persisted_as_its_own_role")


def test_stream_send_url_routes_to_upload_without_stale_file():
    from playtest import ui
    seen = {}

    def fake_upload(file, url, progress=None, **kwargs):
        seen.update(file=file, url=url)
        return "上传分析报告"

    with patch.object(ui, "do_analyze_upload", fake_upload):
        outputs = list(ui._stream_send(
            "https://example.com/x.html", "2048", "old-upload.zip", "", [], {}))
    assert seen == {"file": None, "url": "https://example.com/x.html"}, seen
    assert "上传分析报告" in str(outputs[-1][0][-1])
    print("PASS test_stream_send_url_routes_to_upload_without_stale_file")


def test_explicit_current_game_command_ignores_stale_upload_url():
    from playtest import ui

    seen = {}

    def fake_analyze(game, progress=None, **kwargs):
        seen["route"] = "analyze"
        return "当前游戏报告"

    def fake_upload(file, url, progress=None, **kwargs):
        seen["route"] = "upload"
        return "上传报告"

    with patch.object(ui, "do_analyze", fake_analyze), patch.object(ui, "do_analyze_upload", fake_upload):
        outputs = list(ui._stream_send("分析当前游戏", "2048", None, "https://example.com/stale.html", [], {}))
    assert seen["route"] == "analyze", seen
    assert "当前游戏报告" in str(outputs[-1][0][-1])


def test_concurrent_stream_is_rejected_without_overwriting_active_history():
    from playtest import ui

    started = threading.Event()
    release = threading.Event()
    calls = []

    def fake_analyze(game, progress=None, **kwargs):
        calls.append(game)
        if progress is not None:
            progress({"type": "stage"})
        started.set()
        release.wait(2)
        return f"{game} 报告"

    with patch.object(ui, "do_analyze", fake_analyze):
        first = ui.stream_action("analyze", "2048", None, "", [], {})
        first_history, first_state = next(first)
        next(first)
        try:
            assert started.wait(1)
            second = list(ui.stream_action("analyze", "maze-exit", None, "", first_history, first_state))
        finally:
            release.set()
        rest = list(first)
    assert calls == ["2048"], calls
    assert second == [], "busy 事件不得再用陈旧快照回写 Chatbot"
    assert "上一条分析" in str(rest[-1][0]), rest[-1]
    assert "2048 报告" in str(rest[-1][0][-1]), rest[-1]


def test_busy_message_survives_active_stream_final_output():
    from playtest import ui

    started = threading.Event()
    release = threading.Event()

    def fake_analyze(game, progress=None, **kwargs):
        if progress is not None:
            progress({"type": "stage"})
        started.set()
        release.wait(2)
        return "2048 最终报告"

    with patch.object(ui, "do_analyze", fake_analyze):
        first = ui.stream_action("analyze", "2048", None, "", [], {})
        first_history, first_state = next(first)
        next(first)
        try:
            assert started.wait(1)
            second = list(ui.stream_action("analyze", "maze-exit", None, "", first_history, first_state))
        finally:
            release.set()
        rest = list(first)
    assert second == [], "busy 事件不得产出可覆盖活动流的旧快照"
    assert "上一条分析" in str(rest[-1][0]), rest[-1]
    assert "2048 最终报告" in str(rest[-1][0][-1]), rest[-1]


def test_busy_after_sentinel_is_visible_in_final_output():
    import queue
    from playtest import ui

    entered = threading.Event()
    resume = threading.Event()
    queues = []
    outputs = []
    done = threading.Event()

    class GatedQueue(queue.Queue):
        def __init__(self):
            super().__init__()
            queues.append(self)

        def get(self, *args, **kwargs):
            entered.set()
            resume.wait(2)
            return super().get(*args, **kwargs)

    def fake_analyze(game, progress=None, **kwargs):
        return "2048 最终报告"

    def consume():
        try:
            stream = ui.stream_action("analyze", "2048", None, "", [], {}, session_key="late-busy")
            outputs.append(next(stream))
            outputs.extend(stream)
        finally:
            done.set()

    with patch.object(ui.queue, "Queue", GatedQueue), patch.object(ui, "do_analyze", fake_analyze):
        consumer = threading.Thread(target=consume, daemon=True)
        consumer.start()
        try:
            assert entered.wait(1)
            deadline = time.monotonic() + 1
            while queues[0].empty() and time.monotonic() < deadline:
                time.sleep(0.005)
            assert not queues[0].empty(), "worker 结束信号尚未入队"
            duplicate = list(ui.stream_action("analyze", "maze-exit", None, "", [], {},
                                              session_key="late-busy"))
            assert duplicate == [], duplicate
        finally:
            resume.set()
            done.wait(2)
            consumer.join(2)
    assert any("上一条分析" in str(message.get("content")) for item in outputs for message in item[0]), outputs
    assert any("2048 最终报告" in str(message.get("content")) for message in outputs[-1][0]), outputs[-1]


def test_report_is_visible_only_after_task_lock_is_released():
    from playtest import ui

    def fake_analyze(game, progress=None, **kwargs):
        return f"{game} 最终报告"

    with patch.object(ui, "do_analyze", fake_analyze):
        first = ui.stream_action("analyze", "2048", None, "", [], {}, session_key="report-ready")
        for _ in range(20):
            history, state = next(first)
            if "2048 最终报告" in str(history[-1]):
                break
        else:
            raise AssertionError("未拿到最终报告")
        assert not ui._CHAT_TASK_LOCK.locked(), "前端已见报告但下一轮仍会误判 busy"
        first.close()
        assert list(first) == [], "关闭后的流不应再产出旧快照"
        second = list(ui.stream_action("analyze", "maze-exit", None, "", history, state,
                                       session_key="report-ready"))
    assert any(m.get("content") == "分析当前选中的游戏" for m in second[-1][0])
    assert "maze-exit" in str(ui._CHAT_CANONICAL_HISTORIES["report-ready"][-1])


def test_task_lock_release_happens_outside_state_lock():
    from playtest import ui

    class ProbeLock:
        def __init__(self):
            self.inner = threading.Lock()
            self.outcome = []
            self.probe_thread = None

        def acquire(self, **kwargs):
            return self.inner.acquire(**kwargs)

        def release(self):
            self.inner.release()

            def probe():
                acquired = ui._CHAT_STATE_LOCK.acquire(blocking=False)
                self.outcome.append("free" if acquired else "blocked")
                if acquired:
                    ui._CHAT_STATE_LOCK.release()

            self.probe_thread = threading.Thread(target=probe, daemon=True)
            self.probe_thread.start()
            self.probe_thread.join(1)
            if self.probe_thread.is_alive():
                self.outcome.append("timeout")

        def locked(self):
            return self.inner.locked()

    probe_lock = ProbeLock()

    def fake_analyze(game, progress=None, **kwargs):
        return "2048 最终报告"

    with patch.object(ui, "_CHAT_TASK_LOCK", probe_lock), patch.object(ui, "do_analyze", fake_analyze):
        list(ui.stream_action("analyze", "2048", None, "", [], {}, session_key="release-boundary"))
    probe_lock.probe_thread.join(1)
    assert probe_lock.outcome[0] == "free", probe_lock.outcome


def test_old_final_snapshot_does_not_drop_new_turn_started_after_lock_release():
    from playtest import ui

    class InterleavingLock:
        def __init__(self):
            self.inner = threading.Lock()
            self.hooked = False
            self.second = None
            self.outputs = []

        def acquire(self, **kwargs):
            return self.inner.acquire(**kwargs)

        def release(self):
            self.inner.release()
            if not self.hooked:
                self.hooked = True
                self.second = ui.stream_action(
                    "upload", "", None, "https://example.invalid/game", [], {},
                    session_key="stale-final",
                )
                self.outputs.append(("second-initial", next(self.second)))
                self.second.close()

        def locked(self):
            return self.inner.locked()

    paused = InterleavingLock()

    def fake_analyze(game, progress=None, **kwargs):
        return "2048 最终报告"

    with patch.object(ui, "_CHAT_TASK_LOCK", paused), patch.object(ui, "do_analyze", fake_analyze):
        first = ui.stream_action("analyze", "2048", None, "", [], {}, session_key="stale-final")
        paused.outputs.append(("first-initial", next(first)))
        while True:
            item = next(first)
            paused.outputs.append(("first", item))
            if any("2048 最终报告" in str(message.get("content")) for message in item[0]):
                break
        paused.second.close()
        list(first)

    labels = [label for label, _ in paused.outputs]
    assert labels.index("second-initial") < len(labels) - 1, labels
    first_final = paused.outputs[-1][1][0]
    assert any(message.get("content") == "分析上传的游戏" for message in first_final), first_final
    assert not ui._CHAT_TASK_LOCK.locked()


def _assert_final_output_never_rolls_back(start_error=False):
    from playtest import ui

    real_thread = threading.Thread

    class InterleavingStateLock:
        def __init__(self):
            self.inner = threading.RLock()
            self.depth = 0
            self.hooked = False
            self.second = None
            self.second_thread = None
            self.second_done = threading.Event()
            self.outputs = []

        def __enter__(self):
            self.inner.acquire()
            self.depth += 1
            return self

        def __exit__(self, exc_type, exc, tb):
            caller = sys._getframe(1).f_code.co_name
            self.depth -= 1
            self.inner.release()
            if caller == "refresh_from_canonical" and not self.hooked:
                self.hooked = True
                self.second = ui.stream_action(
                    "upload", "", None, "https://example.invalid/game", [], {},
                    session_key=session_key,
                )

                def consume_second():
                    try:
                        self.outputs.append(("second-initial", next(self.second)))
                    finally:
                        self.second_done.set()

                self.second_thread = real_thread(target=consume_second, daemon=True)
                self.second_thread.start()

    paused = InterleavingStateLock()
    session_key = f"post-refresh-{start_error}-{id(paused)}"
    expected = "无法启动分析任务" if start_error else "2048 最终报告"

    class BrokenThread:
        def __init__(self, *args, **kwargs):
            pass

        def start(self):
            raise RuntimeError("forced start failure")

    def fake_analyze(game, progress=None, **kwargs):
        return "2048 最终报告"

    with patch.object(ui, "_CHAT_STATE_LOCK", paused), patch.object(ui, "do_analyze", fake_analyze):
        first = ui.stream_action("analyze", "2048", None, "", [], {}, session_key=session_key)
        if start_error:
            with patch.object(ui.threading, "Thread", BrokenThread):
                paused.outputs.append(("first-initial", next(first)))
                while True:
                    item = next(first)
                    if any(expected in str(message.get("content")) for message in item[0]):
                        paused.outputs.append(("first-final", item))
                        break
                list(first)
        else:
            paused.outputs.append(("first-initial", next(first)))
            while True:
                item = next(first)
                if any(expected in str(message.get("content")) for message in item[0]):
                    paused.outputs.append(("first-final", item))
                    break
            list(first)
    assert paused.second_done.wait(2), "新一轮初始输出未完成"
    paused.second_thread.join(2)
    try:
        labels = [label for label, _ in paused.outputs]
        assert labels.index("first-final") < labels.index("second-initial"), labels
        second_initial = dict(paused.outputs)["second-initial"][0]
        assert any(expected in str(message.get("content")) for message in second_initial), second_initial
        assert any(message.get("content") == "分析上传的游戏" for message in second_initial), second_initial
        assert any(message.get("content") == "分析上传的游戏"
                   for message in ui._CHAT_CANONICAL_HISTORIES[session_key])
    finally:
        paused.second.close()
        ui._CHAT_CANONICAL_HISTORIES.pop(session_key, None)
        ui._CHAT_OUTPUT_EPOCHS.pop(session_key, None)
    assert not ui._CHAT_TASK_LOCK.locked()


def test_final_snapshot_publication_is_serialized_after_refresh():
    _assert_final_output_never_rolls_back()


def test_thread_start_failure_final_publication_is_serialized_after_refresh():
    _assert_final_output_never_rolls_back(start_error=True)


def test_gradio_thread_migration_does_not_leak_state_lock():
    import asyncio
    from gradio.utils import SyncToAsyncIterator
    from playtest import ui

    async def consume(start_error=False):
        session_key = f"gradio-migration-{start_error}-{threading.get_ident()}"

        class BrokenThread:
            def __init__(self, *args, **kwargs):
                pass

            def start(self):
                raise RuntimeError("forced start failure")

        def fake_analyze(game, progress=None, **kwargs):
            return "2048 最终报告"

        with patch.object(ui, "do_analyze", fake_analyze):
            if start_error:
                with patch.object(ui.threading, "Thread", BrokenThread):
                    stream = ui.stream_action("analyze", "2048", None, "", [], {}, session_key=session_key)
                    iterator = SyncToAsyncIterator(stream, limiter=None)
                    await anext(iterator)
                    while True:
                        history, _ = await anext(iterator)
                        if any("无法启动分析任务" in str(message.get("content")) for message in history):
                            break
                    await iterator.aclose()
            else:
                stream = ui.stream_action("analyze", "2048", None, "", [], {}, session_key=session_key)
                iterator = SyncToAsyncIterator(stream, limiter=None)
                await anext(iterator)
                while True:
                    history, _ = await anext(iterator)
                    if any("2048 最终报告" in str(message.get("content")) for message in history):
                        break
                await iterator.aclose()
        ui._CHAT_CANONICAL_HISTORIES.pop(session_key, None)
        ui._CHAT_OUTPUT_EPOCHS.pop(session_key, None)

    for start_error in (False, True):
        asyncio.run(consume(start_error))
        assert ui._CHAT_STATE_LOCK.acquire(blocking=False), "Gradio 线程迁移后状态锁泄漏"
        ui._CHAT_STATE_LOCK.release()
        assert not ui._CHAT_TASK_LOCK.locked()


def test_session_registration_is_atomic_against_duplicate_trigger():
    from playtest import ui

    class PausedLock:
        def __init__(self):
            self.inner = threading.Lock()
            self.acquired = threading.Event()
            self.resume = threading.Event()

        def acquire(self, **kwargs):
            acquired = self.inner.acquire(**kwargs)
            if acquired:
                self.acquired.set()
                self.resume.wait(2)
            return acquired

        def release(self):
            self.inner.release()

        def locked(self):
            return self.inner.locked()

    paused = PausedLock()
    worker_release = threading.Event()
    outputs = []
    done = threading.Event()

    def fake_analyze(game, progress=None, **kwargs):
        worker_release.wait(2)
        return f"{game} 报告"

    def run_first():
        try:
            stream = ui.stream_action("analyze", "2048", None, "", [], {}, session_key="atomic")
            outputs.append(next(stream))
            outputs.extend(stream)
        finally:
            done.set()

    with patch.object(ui, "_CHAT_TASK_LOCK", paused), patch.object(ui, "do_analyze", fake_analyze):
        worker = threading.Thread(target=run_first, daemon=True)
        worker.start()
        try:
            assert paused.acquired.wait(1)
            duplicate = list(ui.stream_action("analyze", "maze-exit", None, "", [], {},
                                              session_key="atomic"))
        finally:
            paused.resume.set()
            worker_release.set()
            done.wait(2)
            worker.join(2)
    assert duplicate == [], "注册完成前重复触发不得回写陈旧快照"
    assert any("上一条分析" in str(item[0]) for item in outputs), outputs


def test_canonical_history_is_bounded_per_session_and_across_sessions():
    from playtest import ui

    history = [{"role": "assistant", "content": f"old-{index}"} for index in range(500)]
    with patch.object(ui, "do_analyze", return_value="bounded report"):
        list(ui.stream_action("analyze", "2048", None, "", history, {}, session_key="history-limit"))
        bounded = ui._CHAT_CANONICAL_HISTORIES["history-limit"]
        for index in range(130):
            list(ui.stream_action("analyze", "2048", None, "", [], {}, session_key=f"session-limit-{index}"))
    assert len(bounded) <= 400, len(bounded)
    assert len(ui._CHAT_CANONICAL_HISTORIES) <= 128, len(ui._CHAT_CANONICAL_HISTORIES)
    assert "session-limit-0" not in ui._CHAT_CANONICAL_HISTORIES
    assert "session-limit-129" in ui._CHAT_CANONICAL_HISTORIES


def test_thread_start_failure_is_reported_and_releases_lock():
    from playtest import ui

    class BrokenThread:
        def __init__(self, *args, **kwargs):
            pass

        def start(self):
            raise RuntimeError("thread unavailable")

    with patch.object(ui.threading, "Thread", BrokenThread):
        outputs = list(ui.stream_action("analyze", "2048", None, "", [], {}))
    assert "thread unavailable" in str(outputs[-1][0][-1]), outputs
    assert not ui._CHAT_TASK_LOCK.locked()


def test_local_episode_without_upload_metadata_uses_play_report():
    import tempfile
    from types import SimpleNamespace
    from playtest import analyze, ui

    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        entry = root / "index.html"
        entry.write_text("<button>Mine</button>", encoding="utf-8")
        with patch.object(ui, "_pw", return_value=SimpleNamespace(error=None, steps=20)), \
             patch.object(analyze, "analyze_game", return_value={}), \
             patch.object(analyze, "render_report_md", return_value="完整试玩报告") as render:
            report = ui._analyze_dir(root)
    assert report == "完整试玩报告", report
    assert render.call_args.kwargs["trial_completed"] is True, render.call_args


def test_incomplete_upload_result_falls_back_to_source_report():
    import tempfile
    from types import SimpleNamespace
    from playtest import analyze, ui

    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        entry = root / "index.html"
        entry.write_text("<button>Mine</button>", encoding="utf-8")
        with patch.object(ui, "run_upload_trial", return_value=SimpleNamespace(error=False)), \
             patch.object(analyze, "analyze_game", return_value={}), \
             patch.object(analyze, "render_report_md", return_value="读码报告"):
            report = ui._analyze_dir(root, uploaded_entry=entry)
    assert "试玩中断" in report and "读码报告" in report, report


def test_upload_preparation_receives_cancel_callback():
    from playtest import ui

    seen = {}

    def fake_fetch(url, **kwargs):
        seen.update(kwargs)
        return b"<button>Mine</button>"

    def fake_stage(source, root, **kwargs):
        seen.update(kwargs)
        (root / "index.html").write_text("<button>Mine</button>", encoding="utf-8")

    cancelled = lambda: False
    with patch.object(ui, "fetch_public_html", fake_fetch), \
         patch.object(ui, "stage_upload", fake_stage), \
         patch.object(ui, "entry_point", side_effect=lambda root: root / "index.html"), \
         patch.object(ui, "_analyze_dir", return_value="ok"):
        assert ui.do_analyze_upload(None, "https://example.com/game.html", cancelled=cancelled) == "ok"
        assert seen.get("cancelled") is cancelled, seen
        seen.clear()
        assert ui.do_analyze_upload("game.zip", None, cancelled=cancelled) == "ok"
        assert seen.get("cancelled") is cancelled, seen


def test_chat_listeners_allow_duplicate_triggers_to_reach_busy_guard():
    from playtest import ui

    demo = ui.build()
    names = {"_stream_analyze", "_stream_upload", "_stream_send"}
    listeners = [fn for fn in demo.fns.values() if getattr(fn.fn, "__name__", "") in names]
    assert len(listeners) == 3, [(fn.fn.__name__, fn.trigger_mode) for fn in listeners]
    for listener in listeners:
        assert listener.trigger_mode == "multiple", listener.fn.__name__
        assert listener.concurrency_limit is None, listener.fn.__name__


def test_concurrent_empty_states_share_request_session():
    from playtest import ui

    started = threading.Event()
    release = threading.Event()

    def fake_analyze(game, progress=None, **kwargs):
        if progress is not None:
            progress({"type": "stage"})
        started.set()
        release.wait(2)
        return "最终报告"

    with patch.object(ui, "do_analyze", fake_analyze):
        first = ui.stream_action("analyze", "2048", None, "", [], {}, session_key="session-a")
        first_history, _ = next(first)
        next(first)
        try:
            assert started.wait(1)
            second = list(ui.stream_action("analyze", "maze-exit", None, "", [], {}, session_key="session-a"))
        finally:
            release.set()
        rest = list(first)
    assert second == [], second
    assert "上一条分析" in str(rest[-1][0]), rest[-1]


def test_closing_stream_returns_before_worker_and_releases_lock_after_exit():
    from playtest import ui

    real_thread = ui.threading.Thread
    thread_calls = []
    worker_started = threading.Event()
    release_worker = threading.Event()

    class BrokenThread:
        def __init__(self, *args, **kwargs):
            thread_calls.append("waiter")

        def start(self):
            thread_calls.append("waiter-start")
            raise RuntimeError("waiter unavailable")

    def make_thread(*args, **kwargs):
        if "worker" not in thread_calls:
            thread_calls.append("worker")
            return real_thread(*args, **kwargs)
        return BrokenThread(*args, **kwargs)

    def slow_analyze(game, progress=None, **kwargs):
        if progress is not None:
            progress({"type": "stage"})
        worker_started.set()
        release_worker.wait(8)
        return "迟到的报告"

    with patch.object(ui, "do_analyze", slow_analyze), \
         patch.object(ui.threading, "Thread", side_effect=make_thread):
        stream = ui.stream_action("analyze", "2048", None, "", [], {})
        next(stream)
        next(stream)
        closer = real_thread(target=stream.close, daemon=True)
        closer.start()
        try:
            assert worker_started.wait(1)
            closer.join(0.5)
            assert not closer.is_alive(), "close 不应等待后台 worker 而阻塞调用方"
            assert ui._CHAT_TASK_LOCK.locked(), "worker 仍存活时锁被提前释放，允许重叠分析"
            assert thread_calls == ["worker", "waiter", "waiter-start"], thread_calls
        finally:
            release_worker.set()
            closer.join(2)
    deadline = time.monotonic() + 2
    while ui._CHAT_TASK_LOCK.locked() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert not closer.is_alive(), "worker 结束后关闭流仍卡住"
    assert not ui._CHAT_TASK_LOCK.locked(), "worker 结束后任务锁没有释放"


def test_cancel_during_fallback_llm_skips_report():
    import tempfile
    import threading
    from types import SimpleNamespace
    from playtest import analyze, ui

    cancelled = threading.Event()

    def fake_analyze_game(*args, **kwargs):
        callback = kwargs.get("cancelled")
        assert callable(callback) and callback() is False, kwargs
        cancelled.set()
        return {}

    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        (root / "index.html").write_text("<button>Mine</button>", encoding="utf-8")
        with patch.object(ui, "run_episode", return_value=SimpleNamespace(error="boom")), \
             patch.object(analyze, "analyze_game", fake_analyze_game), \
             patch.object(analyze, "render_report_md", return_value="不应渲染"):
            report = ui._analyze_dir(root, cancelled=cancelled.is_set)
    assert report == "已取消", report


def test_closing_stream_cancels_background_analysis():
    from playtest import ui

    started = threading.Event()
    observed_cancel = threading.Event()
    cancel_api = []

    def fake_analyze(game, progress=None, cancelled=None, **kwargs):
        cancel_api.append(cancelled)
        if progress is not None:
            progress({"type": "stage"})
        started.set()
        deadline = time.monotonic() + 2
        while cancelled is not None and not cancelled():
            if time.monotonic() >= deadline:
                break
            time.sleep(0.01)
        observed_cancel.set()
        return "已取消"

    with patch.object(ui, "do_analyze", fake_analyze):
        stream = ui.stream_action("analyze", "2048", None, "", [], {})
        next(stream)
        next(stream)
        try:
            assert started.wait(1)
        finally:
            stream.close()
    assert cancel_api and callable(cancel_api[0]), "后台任务没有收到可查询的取消接口"
    assert observed_cancel.wait(1), "generator 关闭后后台任务没有收到取消信号"
    deadline = time.monotonic() + 2
    while ui._CHAT_TASK_LOCK.locked() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert not ui._CHAT_TASK_LOCK.locked(), "关闭后后台任务锁未释放"


def test_cancelled_report_is_not_recorded_as_succeeded():
    import tempfile
    from playtest import ui
    from playtest.runs import RunStore

    with tempfile.TemporaryDirectory() as tmp:
        store = RunStore(pathlib.Path(tmp) / "runs.sqlite3")

        def cancelled_analyze(game, progress=None, **kwargs):
            return "已取消"

        with patch.object(ui, "_RUN_STORE", store), patch.object(ui, "do_analyze", cancelled_analyze):
            outputs = list(ui.stream_action("analyze", "2048", None, "", [], {}))
        record = store.get(outputs[-1][1]["_run_id"])
    assert record.status == "cancelled", record.status


def test_upload_defect_reaches_run_event_stream():
    import tempfile
    from types import SimpleNamespace
    from playtest import analyze, ui

    defect = {"kind": "softlock", "signature": "softlock@abc",
              "detail": {"witness_prefix": ["wait", "left"], "found_by_step": 1}}
    episode = SimpleNamespace(error="", resources_blocked=False, defect=defect, pack=None)
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        entry = root / "index.html"
        entry.write_text("<button>Mine</button>", encoding="utf-8")
        events = []
        with patch.object(ui, "run_upload_trial", return_value=episode), \
             patch.object(analyze, "analyze_game", return_value={}), \
             patch.object(analyze, "render_report_md", return_value="report"):
            ui._analyze_dir(root, uploaded_entry=entry, progress=events.append)
    found = next(event for event in events if event.get("type") == "defect")
    assert found["signature"] == "softlock@abc"
    assert found["witness"] == ["wait", "left"]


def test_run_usage_accumulates_policy_and_report_calls():
    import tempfile
    from types import SimpleNamespace
    from playtest import analyze, ui

    class Policy:
        def __init__(self, seed=0, usage=None, **kwargs):
            self.usage = usage

        def choose(self, *args):
            self.usage.update({"prompt_tokens": 4, "completion_tokens": 6, "total_tokens": 10})
            return "a"

    def episode(uri, seed, policy, **kwargs):
        policy.choose()
        return SimpleNamespace(error="", resources_blocked=False, pack=None)

    def report(*args, **kwargs):
        target = kwargs["usage"]
        target["prompt_tokens"] = target.get("prompt_tokens", 0) + 7
        target["completion_tokens"] = target.get("completion_tokens", 0) + 3
        target["total_tokens"] = target["prompt_tokens"] + target["completion_tokens"]
        return SimpleNamespace(usage=target)

    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        (root / "index.html").write_text("<button>Mine</button>", encoding="utf-8")
        events = []
        with patch.dict(ui.POLICIES, {"llm": Policy}), \
             patch.object(ui, "run_episode", episode), \
             patch.object(analyze, "analyze_game", report), \
             patch.object(analyze, "render_report_md", return_value="report"):
            ui._analyze_dir(root, policy="llm", progress=events.append)
    metric = next(event for event in events if event.get("type") == "metric")
    assert metric == {"type": "metric", "tokens": 20, "prompt_tokens": 11,
                      "completion_tokens": 9, "total_tokens": 20}, metric


def test_analyze_dir_pre_cancelled_skips_episode_and_llm():
    import tempfile
    from playtest import analyze, ui

    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        (root / "index.html").write_text("<button>Mine</button>", encoding="utf-8")

        def unexpected_episode(*args, **kwargs):
            raise AssertionError("取消后不应启动试玩")

        def unexpected_llm(*args, **kwargs):
            raise AssertionError("取消后不应调用 LLM")

        with patch.object(ui, "run_episode", unexpected_episode), \
             patch.object(analyze, "analyze_game", unexpected_llm):
            report = ui._analyze_dir(root, cancelled=lambda: True)
    assert report == "已取消", report


def test_analyze_dir_cancel_at_llm_started_skips_request():
    import tempfile
    from types import SimpleNamespace
    from playtest import analyze, ui

    for label, episode in (
        ("fallback", SimpleNamespace(error="boom")),
        ("normal", SimpleNamespace(error="", resources_blocked=False)),
    ):
        cancelled = threading.Event()
        calls = []

        def progress(event):
            if event.get("type") == "llm_started":
                cancelled.set()

        def unexpected_llm(*args, **kwargs):
            calls.append((label, args, kwargs))
            return {}

        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            (root / "index.html").write_text("<button>Mine</button>", encoding="utf-8")
            with patch.object(ui, "run_episode", return_value=episode), \
                 patch.object(analyze, "analyze_game", unexpected_llm), \
                 patch.object(analyze, "render_report_md", return_value="不应渲染"):
                report = ui._analyze_dir(root, progress=progress, cancelled=cancelled.is_set)
        assert calls == [], f"{label} 在 llm_started 后仍发起请求: {calls}"
        assert report == "已取消", (label, report)


def test_analyze_dir_error_fallback_emits_llm_stage():
    import tempfile
    from types import SimpleNamespace
    from playtest import analyze, ui

    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        (root / "index.html").write_text("<button>Mine</button>", encoding="utf-8")
        events = []
        with patch.object(ui, "run_episode", return_value=SimpleNamespace(error="boom")), \
             patch.object(analyze, "analyze_game", return_value={}), \
             patch.object(analyze, "render_report_md", return_value="fallback report"):
            report = ui._analyze_dir(root, progress=events.append)
    types = [event["type"] for event in events]
    assert "read_sources" in types, types
    assert "llm_started" in types, types
    assert "fallback report" in report, report


def test_stream_send_clears_input_once_without_erasing_later_draft():
    from playtest import ui

    def fake_analyze(game, progress=None, **kwargs):
        progress({"type": "stage"})
        return "当前游戏报告"

    assert "#chat-input" in ui._CLEAR_CHAT_INPUT_JS
    with patch.object(ui, "do_analyze", fake_analyze):
        outputs = list(ui._stream_send("分析当前游戏", "2048", None, "", [], {}))
    assert len(outputs) >= 3, outputs
    assert all(len(out) == 3 for out in outputs), outputs
    assert all(out[1]["_pack_path"] is None for out in outputs), outputs


def test_clear_chat_input_js_preserves_backend_inputs():
    from playtest import ui

    assert "(text, game, file, url, history, state, arm, policy, seed) =>" in ui._CLEAR_CHAT_INPUT_JS
    assert "return inputs;" in ui._CLEAR_CHAT_INPUT_JS


def test_agent_three_column_layout_single_selector():
    import gradio as gr
    from playtest import ui

    demo = ui.build()
    blocks = list(demo.blocks.values())
    game_dropdowns = [b for b in blocks if isinstance(b, gr.Dropdown)
                      and b.label in ("分析的游戏", "夹具游戏")]
    assert len(game_dropdowns) == 1, [d.label for d in game_dropdowns]
    assert game_dropdowns[0].label == "分析的游戏"

    console_rows = [b for b in blocks if isinstance(b, gr.Row)
                    and "console" in (b.elem_classes or [])]
    assert len(console_rows) == 1, len(console_rows)
    rails = [b for b in blocks if isinstance(b, gr.Column)
             and "rail" in (b.elem_classes or [])]
    assert len(rails) == 2, len(rails)
    assert any("rail-right" in (c.elem_classes or []) for c in rails)

    htmls = [b.value for b in blocks if isinstance(b, gr.HTML)]
    assert not any("开发者模式 · 完整复现闭环" in v for v in htmls)
    assert not any("pt-guide" in v for v in htmls)

    chatbots = [b for b in blocks if isinstance(b, gr.Chatbot)]
    assert len(chatbots) == 1
    assert "在对话里输入" in str(chatbots[0].value), chatbots[0].value

    def in_right_rail(block):
        node = block
        while node is not None:
            if isinstance(node, gr.Column) and "rail-right" in (node.elem_classes or []):
                return True
            node = getattr(node, "parent", None)
        return False

    banners = [b for b in blocks if isinstance(b, gr.Markdown)
               and "status-banner" in (b.elem_classes or [])]
    assert any(in_right_rail(b) for b in banners), "模型横幅须落在右栏状态区"


def test_chatbot_disallows_raw_html_tags():
    import gradio as gr
    from playtest import ui

    demo = ui.build()
    chatbots = [block for block in demo.blocks.values() if isinstance(block, gr.Chatbot)]
    assert len(chatbots) == 1, chatbots
    assert chatbots[0].sanitize_html is True
    assert chatbots[0].allow_tags is False, chatbots[0].allow_tags


def test_wait_chat_reports_uses_one_deadline_snapshot():
    import release_ui

    class Page:
        def wait_for_timeout(self, milliseconds):
            raise AssertionError("已到截止线，不应继续等待")

    snapshots = iter([
        {"text": "", "reports": 0},
        {"text": "AI 体检报告", "reports": 1},
    ])

    with patch.object(release_ui, "time", SimpleNamespace(monotonic=Mock(return_value=0.0))), \
         patch.object(release_ui, "chat_snapshot", side_effect=lambda page: next(snapshots)) as snapshot:
        release_ui.wait_chat_reports(Page(), 1, timeout_s=0)
    assert snapshot.call_count == 2, snapshot.call_count


def test_wait_chat_reports_deadline_without_report_still_fails():
    import release_ui

    class Page:
        def wait_for_timeout(self, milliseconds):
            raise AssertionError("已到截止线，不应继续等待")

    snapshots = iter([
        {"text": "", "reports": 0},
        {"text": "过程消息", "reports": 0},
    ])

    with patch.object(release_ui, "time", SimpleNamespace(monotonic=Mock(return_value=0.0))), \
         patch.object(release_ui, "chat_snapshot", side_effect=lambda page: next(snapshots)) as snapshot:
        try:
            release_ui.wait_chat_reports(Page(), 1, timeout_s=0)
        except AssertionError as exc:
            assert "过程消息" in str(exc), exc
        else:
            raise AssertionError("截止时仍无报告，必须判红")
    assert snapshot.call_count == 2, snapshot.call_count


def test_wait_chat_active_progress_ignores_previous_report_in_merged_bubble():
    import release_ui

    class Page:
        def wait_for_timeout(self, milliseconds):
            pass

    previous = "AI 体检报告\n第一轮报告"
    active_text = f"{previous}\n分析当前选中的游戏\n正在等待浏览器资源…"
    progressed_text = f"{active_text}\n🌐 浏览器已启动，开始试玩。"
    snapshots = iter([
        {"text": active_text, "reports": 1, "last_text": active_text,
         "last_class": "message-row bot-row"},
        {"text": progressed_text, "reports": 1, "last_text": progressed_text,
         "last_class": "message-row bot-row"},
    ])
    with patch.object(release_ui, "time", SimpleNamespace(monotonic=Mock(side_effect=[0.0, 0.0, 2.0]))), \
         patch.object(release_ui, "chat_snapshot", side_effect=lambda page: next(snapshots)):
        active = release_ui.wait_chat_active_progress(Page(), 1, timeout_s=1)
    assert active["round_text"] == "正在等待浏览器资源…", active

    snapshots = iter([
        {"text": progressed_text, "reports": 1, "last_text": progressed_text,
         "last_class": "message-row bot-row"},
    ])
    with patch.object(release_ui, "time", SimpleNamespace(monotonic=Mock(side_effect=[0.0, 0.0]))), \
         patch.object(release_ui, "chat_snapshot", side_effect=lambda page: next(snapshots)):
        progressed = release_ui.wait_chat_active_progress(
            Page(), 1, previous_text=active["round_text"], timeout_s=1)
    assert progressed["round_text"] == "正在等待浏览器资源…\n🌐 浏览器已启动，开始试玩。", progressed
    assert progressed["round_text"] != active["round_text"], progressed


def test_wait_chat_active_progress_checks_deadline_snapshot():
    import release_ui

    class Page:
        def wait_for_timeout(self, milliseconds):
            pass

    snapshot = {"text": "分析当前选中的游戏\n正在等待浏览器资源…", "reports": 1,
                "last_text": "正在等待浏览器资源…", "last_class": "message-row bot-row"}
    with patch.object(release_ui, "time", SimpleNamespace(monotonic=Mock(side_effect=[0.0, 2.0]))), \
         patch.object(release_ui, "chat_snapshot", return_value=snapshot):
        active = release_ui.wait_chat_active_progress(Page(), 1, timeout_s=1)
    assert active["round_text"] == "正在等待浏览器资源…", active


def test_wait_chat_busy_waits_for_async_guard_message():
    import release_ui

    class Page:
        def wait_for_timeout(self, milliseconds):
            pass

    with patch.object(release_ui, "time", SimpleNamespace(monotonic=Mock(side_effect=[0.0, 0.0, 2.0]))), \
         patch.object(release_ui, "chat_text", side_effect=["", "分析当前选中的游戏\n上一条分析还在运行"]):
        text = release_ui.wait_chat_busy(Page(), timeout_s=1)
    assert "上一条分析还在运行" in text, text


def test_wait_chat_busy_deadline_without_guard_still_fails():
    import release_ui

    class Page:
        def wait_for_timeout(self, milliseconds):
            pass

    with patch.object(release_ui, "time", SimpleNamespace(monotonic=Mock(side_effect=[0.0, 0.0, 2.0]))), \
         patch.object(release_ui, "chat_text", return_value="分析当前选中的游戏"):
        try:
            release_ui.wait_chat_busy(Page(), timeout_s=1)
        except AssertionError as exc:
            assert "上一条分析还在运行" in str(exc), exc
        else:
            raise AssertionError("截止时仍无 busy 消息，必须判红")


def test_upload_trial_done_message_exposes_steps_and_win():
    from playtest import ui

    message = ui._event_message({"type": "trial_done", "error": False,
                                 "steps": 2, "distinct_states": 2, "reached_win": True})
    assert "2 步" in message and "2 状态" in message and "到达胜利结局" in message, message


def test_closing_stream_before_worker_starts_releases_task_lock():
    from playtest import ui

    with patch.object(ui, "do_analyze", return_value="不应执行") as analyze:
        stream = ui.stream_action("analyze", "2048", None, "", [], {})
        next(stream)
        stream.close()
    assert not ui._CHAT_TASK_LOCK.locked(), "首个 yield 后断连泄漏了任务锁"
    analyze.assert_not_called()


def test_delayed_listener_merges_canonical_history_before_analysis():
    from playtest import ui

    reports = iter(["第一轮最终报告", "第二轮最终报告"])

    def fake_analyze(game, progress=None, **kwargs):
        return next(reports)

    with patch.object(ui, "do_analyze", fake_analyze):
        first = ui.stream_action("analyze", "2048", None, "", [], {}, session_key="session-a")
        stale_history = [dict(message) for message in next(first)[0]]
        list(first)
        second = list(ui.stream_action(
            "analyze", "maze-exit", None, "", stale_history, {}, session_key="session-a"))
    merged = str(second[0][0])
    assert "第一轮最终报告" in merged, second[0]
    assert "第二轮最终报告" in str(second[-1][0]), second[-1]
    assert merged.count("第一轮最终报告") == 1, merged


def test_other_session_busy_returns_visible_message_without_starting_analysis():
    from playtest import ui

    started = threading.Event()
    release = threading.Event()
    calls = []

    def fake_analyze(game, progress=None, **kwargs):
        calls.append(game)
        if progress is not None:
            progress({"type": "stage"})
        started.set()
        release.wait(2)
        return "会话 A 报告"

    with patch.object(ui, "do_analyze", fake_analyze):
        first = ui.stream_action("analyze", "2048", None, "", [], {}, session_key="session-a")
        next(first)
        next(first)
        try:
            assert started.wait(1)
            second = list(ui.stream_action(
                "analyze", "maze-exit", None, "", [], {}, session_key="session-b"))
        finally:
            release.set()
        list(first)
    assert calls == ["2048"], calls
    assert second and "上一条分析还在运行" in str(second[-1][0]), second


def test_aclose_during_pending_next_does_not_block_event_loop():
    import asyncio
    from gradio.utils import SyncToAsyncIterator
    from playtest import ui

    async def consume():
        session_key = f"aclose-pending-{threading.get_ident()}"
        started = threading.Event()
        observed_cancel = threading.Event()
        release = threading.Event()

        def slow_analyze(game, progress=None, cancelled=None, **kwargs):
            started.set()
            deadline = time.monotonic() + 5
            while cancelled is not None and not cancelled() and time.monotonic() < deadline:
                time.sleep(0.01)
            if cancelled is not None and cancelled():
                observed_cancel.set()
            release.wait(2)
            return "迟到的报告"

        stream = None
        pending = None
        timed_out = False
        with patch.object(ui, "do_analyze", slow_analyze):
            stream = ui.stream_action("analyze", "2048", None, "", [], {}, session_key=session_key)
            iterator = SyncToAsyncIterator(stream, limiter=None)
            await anext(iterator)
            pending = asyncio.create_task(anext(iterator))
            assert await asyncio.to_thread(started.wait, 1), "分析未启动"
            before = time.monotonic()
            try:
                await asyncio.wait_for(iterator.aclose(), timeout=0.5)
            except asyncio.TimeoutError:
                timed_out = True
            elapsed = time.monotonic() - before
            release.set()
            try:
                await asyncio.wait_for(pending, timeout=3)
            except (asyncio.TimeoutError, StopAsyncIteration):
                pass
            if not stream._done.is_set():
                stream.close()
        ui._CHAT_CANONICAL_HISTORIES.pop(session_key, None)
        ui._CHAT_OUTPUT_EPOCHS.pop(session_key, None)
        assert not timed_out and elapsed < 0.5, f"aclose 等待 pending next：{elapsed:.3f}s"
        assert observed_cancel.is_set(), "aclose 未立即传播取消信号"
        deadline = time.monotonic() + 2
        while ui._CHAT_TASK_LOCK.locked() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert not ui._CHAT_TASK_LOCK.locked(), "关闭后任务锁泄漏"

    asyncio.run(consume())
    print("PASS test_aclose_during_pending_next_does_not_block_event_loop")


def test_other_session_busy_is_not_blocked_by_paused_initial_yield():
    from playtest import ui

    outputs = []
    done = threading.Event()

    def consume_second():
        try:
            outputs.extend(ui.stream_action(
                "analyze", "maze-exit", None, "", [], {}, session_key="publish-session-b"))
        finally:
            done.set()

    with patch.object(ui, "do_analyze", return_value="unused") as analyze:
        first = ui.stream_action("analyze", "2048", None, "", [], {}, session_key="publish-session-a")
        next(first)
        consumer = threading.Thread(target=consume_second, daemon=True)
        consumer.start()
        try:
            assert done.wait(0.5), "另一 session 的 busy 发布被暂停的 initial yield 阻塞"
            assert outputs and "上一条分析还在运行" in str(outputs[-1][0]), outputs
        finally:
            first.close()
            consumer.join(2)
        analyze.assert_not_called()
    assert not consumer.is_alive(), "另一 session 的消费者未退出"
    assert not ui._CHAT_TASK_LOCK.locked(), "跨 session busy 测试泄漏任务锁"
    print("PASS test_other_session_busy_is_not_blocked_by_paused_initial_yield")


def test_throw_closing_generator_also_stops_wrapper_worker():
    from playtest import ui

    stream = ui.stream_action("analyze", "2048", None, "", [], {}, session_key="throw-worker")
    next(stream)
    try:
        try:
            stream.throw(RuntimeError("injected"))
        except RuntimeError:
            pass
        assert stream._done.wait(0.5), "throw 关闭 generator 后 wrapper worker 仍在等待"
        stream._thread.join(0.5)
        assert not stream._thread.is_alive(), "throw 关闭 generator 后 wrapper worker 未退出"
    finally:
        stream.close()
        stream._thread.join(1)
    assert not ui._CHAT_TASK_LOCK.locked(), "throw 后任务锁泄漏"
    print("PASS test_throw_closing_generator_also_stops_wrapper_worker")


def test_stale_finally_cannot_split_active_session_maps():
    import uuid
    from playtest import ui

    session_key = f"active-cleanup-{uuid.uuid4().hex}"

    class PausedActiveDict(dict):
        def __init__(self):
            super().__init__()
            self.at_get = threading.Event()
            self.resume = threading.Event()
            self.paused = False

        def get(self, key, default=None):
            value = super().get(key, default)
            if key == session_key and value is not None and not self.paused:
                self.paused = True
                self.at_get.set()
                assert self.resume.wait(3), "active cleanup 探针超时"
            return value

    class SignalingEventsDict(dict):
        def __init__(self):
            super().__init__()
            self.installed = threading.Event()

        def __setitem__(self, key, value):
            super().__setitem__(key, value)
            if key == session_key:
                self.installed.set()

    active = PausedActiveDict()
    active_events = SignalingEventsDict()
    release = threading.Event()
    started = threading.Event()
    consume_done = threading.Event()
    outputs = []
    duplicate = []

    def fake_analyze(game, progress=None, **kwargs):
        started.set()
        release.wait(5)
        return "second report"

    def consume_second():
        try:
            second = ui.stream_action(
                "analyze", "maze-exit", None, "", [], {}, session_key=session_key)
            outputs.append(next(second))
            outputs.extend(second)
        finally:
            consume_done.set()

    with patch.object(ui, "_CHAT_ACTIVE_HISTORIES", active), \
         patch.object(ui, "_CHAT_ACTIVE_EVENTS", active_events), \
         patch.object(ui, "do_analyze", fake_analyze):
        first = ui.stream_action("analyze", "2048", None, "", [], {}, session_key=session_key)
        next(first)
        active_events.installed.clear()
        closer = threading.Thread(target=first.close, daemon=True)
        closer.start()
        assert active.at_get.wait(1), "旧 finally 未到达 active-map 清理"
        consumer = threading.Thread(target=consume_second, daemon=True)
        consumer.start()
        premature = active_events.installed.wait(0.2)
        active.resume.set()
        closer.join(2)
        assert started.wait(1), "新分析未启动"
        history_present = session_key in active
        events_present = session_key in active_events
        duplicate = list(ui.stream_action(
            "analyze", "2048", None, "", [], {}, session_key=session_key))
        release.set()
        consumer.join(3)
        assert consume_done.is_set() and not consumer.is_alive(), "新流未结束"
        assert session_key not in active and session_key not in active_events, "active map 清理不完整"
    ui._CHAT_CANONICAL_HISTORIES.pop(session_key, None)
    ui._CHAT_OUTPUT_EPOCHS.pop(session_key, None)
    assert not premature, "旧流清理暂停时新流替换了 active map，造成分裂窗口"
    assert history_present and events_present, (history_present, events_present)
    assert duplicate == [], duplicate
    assert "上一条分析还在运行" in str(outputs[-1][0]), outputs[-1]
    assert not ui._CHAT_TASK_LOCK.locked(), "active cleanup 测试泄漏任务锁"
    print("PASS test_stale_finally_cannot_split_active_session_maps")


def test_close_after_published_next_exception_does_not_orphan_future():
    from playtest import ui

    real_future = ui.Future
    exception_published = threading.Event()
    allow_exception_return = threading.Event()
    next_done = threading.Event()
    close_done = threading.Event()
    next_errors = []
    close_errors = []
    paused = False

    class PausedFuture(real_future):
        def set_exception(self, exc):
            nonlocal paused
            super().set_exception(exc)
            if not paused:
                paused = True
                exception_published.set()
                if not allow_exception_return.wait(3):
                    raise RuntimeError("test timeout")

    @ui._thread_affine
    def broken(_stream_cancel=None):
        raise RuntimeError("injected-next-failure")
        yield

    with patch.object(ui, "Future", PausedFuture):
        stream = broken()

        def consume_next():
            try:
                next(stream)
            except BaseException as exc:
                next_errors.append(exc)
            finally:
                next_done.set()

        def close_stream():
            try:
                stream.close()
            except BaseException as exc:
                close_errors.append(exc)
            finally:
                close_done.set()

        consumer = threading.Thread(target=consume_next, daemon=True)
        consumer.start()
        try:
            assert exception_published.wait(2), "next exception was not published"
            assert next_done.wait(2), "pending next did not return"
            assert not stream._done.is_set(), "worker-done race window absent"
            closer = threading.Thread(target=close_stream, daemon=True)
            closer.start()
            assert not close_done.wait(0.1), "close completed before worker exit"
            allow_exception_return.set()
            assert stream._done.wait(2), "wrapper worker did not exit"
            assert close_done.wait(1), "close future was orphaned when worker exited"
            closer.join(1)
            assert not closer.is_alive(), "close thread did not finish"
            assert not close_errors, close_errors
            assert isinstance(next_errors[0], RuntimeError), next_errors
        finally:
            allow_exception_return.set()
            consumer.join(1)
    print("PASS test_close_after_published_next_exception_does_not_orphan_future")


def test_close_completes_when_future_is_published_before_worker_notification():
    from playtest import ui

    real_future = ui.Future
    generator_close_entered = threading.Event()
    allow_generator_close = threading.Event()
    future_published = threading.Event()
    allow_future_return = threading.Event()
    close_done = threading.Event()
    close_errors = []

    class PausedFuture(real_future):
        def set_result(self, value):
            super().set_result(value)
            if value is None:
                future_published.set()
                if not allow_future_return.wait(3):
                    raise RuntimeError("test timeout")

    @ui._thread_affine
    def pending(_stream_cancel=None):
        try:
            yield "ready"
        finally:
            generator_close_entered.set()
            assert allow_generator_close.wait(3), "generator close was not released"

    with patch.object(ui, "Future", PausedFuture):
        stream = pending()
        assert next(stream) == "ready"

        def close_stream():
            try:
                stream.close()
            except BaseException as exc:
                close_errors.append(exc)
            finally:
                close_done.set()

        closer = threading.Thread(target=close_stream, daemon=True)
        closer.start()
        try:
            assert generator_close_entered.wait(1), "close did not reach the generator"
            allow_generator_close.set()
            assert future_published.wait(1), "close future was not published"
            assert close_done.wait(0.5), "close missed the published-future notification"
            assert not close_errors, close_errors
        finally:
            allow_generator_close.set()
            allow_future_return.set()
            closer.join(2)
            stream._thread.join(1)
    assert not closer.is_alive(), "close thread did not finish"
    print("PASS test_close_completes_when_future_is_published_before_worker_notification")


def test_publish_lock_survives_eviction_while_final_snapshot_is_held():
    from playtest import ui

    session_key = f"held-lock-eviction-{threading.get_ident()}"
    real_state_lock = ui._CHAT_STATE_LOCK
    refresh_exits = 0
    final_paused = threading.Event()
    resume_final = threading.Event()
    first_done = threading.Event()
    second_done = threading.Event()
    first_outputs = []
    second_outputs = []
    errors = []
    held_lock = []

    class PausedStateLock:
        def __enter__(self):
            self.inner = real_state_lock
            self.inner.acquire()
            return self

        def __exit__(self, exc_type, exc, tb):
            nonlocal refresh_exits
            caller = sys._getframe(1).f_code.co_name
            self.inner.release()
            if caller == "refresh_final_snapshot":
                refresh_exits += 1
                if refresh_exits == 2:
                    held_lock.append(ui._CHAT_PUBLISH_LOCKS.get(session_key))
                    final_paused.set()
                    if not resume_final.wait(5):
                        raise RuntimeError("test timeout")

    def fake_analyze(game, progress=None, **kwargs):
        return "A-report" if game == "2048" else "B-report"

    with patch.object(ui, "_CHAT_STATE_LOCK", PausedStateLock()), \
            patch.object(ui, "_CHAT_CANONICAL_SESSION_LIMIT", 1), \
            patch.object(ui, "do_analyze", fake_analyze):
        first = ui.stream_action("analyze", "2048", None, "", [], {}, session_key=session_key)
        second = None

        def consume_first():
            try:
                first_outputs.extend(first)
            except BaseException as exc:
                errors.append(exc)
            finally:
                first_done.set()

        def consume_second():
            try:
                second_outputs.extend(second)
            except BaseException as exc:
                errors.append(exc)
            finally:
                second_done.set()

        first_consumer = threading.Thread(target=consume_first, daemon=True)
        second_consumer = None
        first_consumer.start()
        try:
            assert final_paused.wait(3), "first final snapshot did not pause"
            assert held_lock[0] is not None and held_lock[0].locked(), held_lock
            ui._store_canonical_history(
                f"{session_key}-filler", [{"role": "assistant", "content": "filler"}])
            assert session_key not in ui._CHAT_CANONICAL_HISTORIES, "session was not evicted"
            assert ui._CHAT_PUBLISH_LOCKS.get(session_key) is held_lock[0], \
                "LRU removed a publish lock still held by the final snapshot"
            second = ui.stream_action("analyze", "maze-exit", None, "", [], {},
                                      session_key=session_key)
            second_consumer = threading.Thread(target=consume_second, daemon=True)
            second_consumer.start()
            assert not second_done.wait(0.15), "same-session final publication was not serialized"
            resume_final.set()
            assert first_done.wait(3) and second_done.wait(3), "streams did not finish"
            assert not errors, errors
            assert "A-report" in str(first_outputs[-1][0]), first_outputs[-1]
            assert "B-report" in str(second_outputs[-1][0]), second_outputs[-1]
            assert "B-report" in str(ui._CHAT_CANONICAL_HISTORIES[session_key][-1])
        finally:
            resume_final.set()
            first.close()
            if second is not None:
                second.close()
            first_consumer.join(2)
            if second_consumer is not None:
                second_consumer.join(2)
            ui._CHAT_CANONICAL_HISTORIES.pop(session_key, None)
            ui._CHAT_CANONICAL_HISTORIES.pop(f"{session_key}-filler", None)
            ui._CHAT_OUTPUT_EPOCHS.pop(session_key, None)
            ui._CHAT_PUBLISH_LOCKS.pop(session_key, None)
    assert not ui._CHAT_TASK_LOCK.locked()
    print("PASS test_publish_lock_survives_eviction_while_final_snapshot_is_held")


def test_new_progress_cannot_be_rolled_back_by_previous_final_snapshot():
    from playtest import ui

    session_key = f"final-progress-order-{threading.get_ident()}"
    real_state_lock = ui._CHAT_STATE_LOCK
    refresh_exits = 0
    final_refreshed = threading.Event()
    resume_final = threading.Event()
    second_initial_done = threading.Event()
    second_worker_started = threading.Event()
    emit_progress = threading.Event()
    progress_done = threading.Event()
    first_done = threading.Event()
    second_done = threading.Event()
    outputs = []
    errors = []
    stage_text = ui._event_message({"type": "stage"})
    stage_marker = "正在隔离环境逐步试玩"

    class PausedStateLock:
        def __enter__(self):
            self.inner = real_state_lock
            self.inner.acquire()
            return self

        def __exit__(self, exc_type, exc, tb):
            nonlocal refresh_exits
            caller = sys._getframe(1).f_code.co_name
            self.inner.release()
            if caller == "refresh_final_snapshot":
                refresh_exits += 1
                if refresh_exits == 2:
                    final_refreshed.set()
                    if not resume_final.wait(5):
                        raise RuntimeError("test timeout")

    class StartSecondOnRelease:
        def __init__(self):
            self.inner = threading.Lock()
            self.second = None
            self.hooked = False

        def acquire(self, **kwargs):
            return self.inner.acquire(**kwargs)

        def release(self):
            self.inner.release()
            if self.hooked:
                return
            self.hooked = True
            self.second = ui.stream_action("analyze", "maze-exit", None, "", [], {},
                                           session_key=session_key)

            def consume_second():
                try:
                    for index, item in enumerate(self.second):
                        outputs.append(("second", index, item))
                        if index == 0:
                            second_initial_done.set()
                        if any((stage_text in str(message.get("content")) or stage_marker in str(message.get("content"))) for message in item[0]):
                            progress_done.set()
                except BaseException as exc:
                    errors.append(exc)
                finally:
                    second_done.set()

            threading.Thread(target=consume_second, daemon=True).start()
            assert second_initial_done.wait(2), "second initial output did not complete"

        def locked(self):
            return self.inner.locked()

    def fake_analyze(game, progress=None, **kwargs):
        if game == "2048":
            return "A-report"
        second_worker_started.set()
        if not emit_progress.wait(5):
            raise RuntimeError("test timeout")
        progress({"type": "stage"})
        return "B-report"

    task_lock = StartSecondOnRelease()
    with patch.object(ui, "_CHAT_STATE_LOCK", PausedStateLock()), \
            patch.object(ui, "_CHAT_TASK_LOCK", task_lock), \
            patch.object(ui, "do_analyze", fake_analyze):
        first = ui.stream_action("analyze", "2048", None, "", [], {}, session_key=session_key)

        def consume_first():
            try:
                for index, item in enumerate(first):
                    outputs.append(("first", index, item))
            except BaseException as exc:
                errors.append(exc)
            finally:
                first_done.set()

        first_consumer = threading.Thread(target=consume_first, daemon=True)
        first_consumer.start()
        try:
            assert final_refreshed.wait(3), "first final snapshot was not refreshed"
            assert second_worker_started.wait(2), "second analysis worker did not start"
            emit_progress.set()
            assert not progress_done.wait(0.2), \
                "new progress was delivered while the previous final snapshot was pending"
            resume_final.set()
            assert first_done.wait(3) and second_done.wait(3), "streams did not finish"
            assert progress_done.is_set(), "new progress was not delivered"
            assert not errors, errors
            first_final_index = next(
                index for index, item in enumerate(outputs)
                if item[0] == "first" and "A-report" in str(item[2][0]))
            progress_index = next(
                index for index, item in enumerate(outputs)
                if item[0] == "second" and (stage_text in str(item[2][0]) or stage_marker in str(item[2][0])))
            assert first_final_index < progress_index, "previous final was delivered after new progress"
            first_final = outputs[first_final_index][2][0]
            assert stage_text not in str(first_final) and "B-report" not in str(first_final), first_final
            second_final = [item[2][0] for item in outputs
                            if item[0] == "second" and "B-report" in str(item[2][0])][-1]
            assert (stage_text in str(second_final) or stage_marker in str(second_final)), second_final
            assert (stage_text in str(ui._CHAT_CANONICAL_HISTORIES[session_key])
                    or stage_marker in str(ui._CHAT_CANONICAL_HISTORIES[session_key]))
        finally:
            emit_progress.set()
            resume_final.set()
            first.close()
            if task_lock.second is not None:
                task_lock.second.close()
            first_consumer.join(2)
            ui._CHAT_CANONICAL_HISTORIES.pop(session_key, None)
            ui._CHAT_OUTPUT_EPOCHS.pop(session_key, None)
            ui._CHAT_PUBLISH_LOCKS.pop(session_key, None)
    assert not ui._CHAT_TASK_LOCK.locked()
    print("PASS test_new_progress_cannot_be_rolled_back_by_previous_final_snapshot")


def test_normal_close_stops_wrapper_thread():
    from playtest import ui

    @ui._thread_affine
    def stream(_stream_cancel=None):
        yield "ready"

    wrapped = stream()
    try:
        assert next(wrapped) == "ready"
        wrapped.close()
        assert wrapped._done.wait(1), "normal close left the wrapper running"
        wrapped._thread.join(1)
        assert not wrapped._thread.is_alive(), "normal close leaked the wrapper thread"
    finally:
        wrapped.close()
        wrapped._thread.join(1)
    print("PASS test_normal_close_stops_wrapper_thread")


def test_publish_hold_release_cleans_evicted_session_metadata():
    from playtest import ui

    session_key = f"held-eviction-cleanup-{threading.get_ident()}"
    try:
        with patch.object(ui, "_CHAT_CANONICAL_SESSION_LIMIT", 1):
            ui._store_canonical_history(session_key, [{"role": "user", "content": "old"}])
            ui._CHAT_OUTPUT_EPOCHS[session_key] = 1
            with ui._chat_publish_lock(session_key):
                ui._store_canonical_history(
                    f"{session_key}-filler", [{"role": "user", "content": "new"}])
                assert session_key not in ui._CHAT_CANONICAL_HISTORIES
                assert session_key in ui._CHAT_PUBLISH_LOCKS
            assert session_key not in ui._CHAT_PUBLISH_LOCKS, "evicted publish lock leaked"
            assert session_key not in ui._CHAT_OUTPUT_EPOCHS, "evicted output epoch leaked"
            assert session_key not in ui._CHAT_PUBLISH_HOLDS, "publish hold leaked"
    finally:
        ui._CHAT_CANONICAL_HISTORIES.pop(session_key, None)
        ui._CHAT_CANONICAL_HISTORIES.pop(f"{session_key}-filler", None)
        ui._CHAT_OUTPUT_EPOCHS.pop(session_key, None)
        ui._CHAT_PUBLISH_LOCKS.pop(session_key, None)
        ui._CHAT_PUBLISH_HOLDS.pop(session_key, None)
    print("PASS test_publish_hold_release_cleans_evicted_session_metadata")


def test_empty_seed_falls_back_without_crashing():
    from playtest import ui

    def fake_analyze(game, progress=None, **kwargs):
        return "## AI 体检报告\n示例报告"

    with patch.object(ui, "do_analyze", fake_analyze):
        outputs = list(ui.stream_action("analyze", "2048", None, "", [], {}, seed=None))
    assert outputs and "AI 体检报告" in str(outputs[-1][0][-1]), outputs[-1]
    print("PASS test_empty_seed_falls_back_without_crashing")


def test_left_controls_reach_episode():
    from playtest import ui
    import playtest.analyze as an

    calls = []

    class Ep:
        error = False
        resources_blocked = False
        pack = None
        seed = 20261106

    def spy(uri, seed, policy, **kwargs):
        calls.append((uri, seed, policy))
        return Ep()

    with patch.object(ui, "run_episode", spy), \
            patch.object(an, "analyze_game", lambda *a, **k: {}), \
            patch.object(an, "render_report_md", lambda *a, **k: "REPORT"):
        ui._analyze_dir(ui.GAMES_DIR / "blocky-jump", arm="?maxgap=3",
                        policy="clue", seed=20261106)
    assert len(calls) == 1, calls
    uri, seed, policy = calls[0]
    assert seed == 20261106, seed
    assert uri.endswith("?maxgap=3"), uri
    assert type(policy) is type(ui.POLICIES["clue"](seed=1)), type(policy)
    print("PASS test_left_controls_reach_episode")


def test_send_wiring_includes_left_controls():
    from playtest import ui

    demo = ui.build()
    fns = [f for f in demo.fns.values() if getattr(f, "fn", None) is ui._stream_send]
    assert fns, "send wiring missing"
    for f in fns:
        labels = {getattr(c, "label", None) for c in f.inputs}
        assert {"缺陷臂", "策略", "随机种子"} <= labels, labels
        assert len(f.inputs) == 9, len(f.inputs)
    js = ui._CLEAR_CHAT_INPUT_JS
    assert js.startswith("(text, game, file, url, history, state, arm, policy, seed) =>"), js[:80]
    assert "return inputs;" in js
    print("PASS test_send_wiring_includes_left_controls")


def main() -> int:
    test_stream_action_yields_progress_then_report()
    test_critic_event_is_visible_and_persisted_as_its_own_role()
    test_stream_send_url_routes_to_upload_without_stale_file()
    test_explicit_current_game_command_ignores_stale_upload_url()
    test_stream_send_clears_input_once_without_erasing_later_draft()
    test_clear_chat_input_js_preserves_backend_inputs()
    test_agent_three_column_layout_single_selector()
    test_chatbot_disallows_raw_html_tags()
    test_wait_chat_reports_uses_one_deadline_snapshot()
    test_wait_chat_reports_deadline_without_report_still_fails()
    test_wait_chat_active_progress_ignores_previous_report_in_merged_bubble()
    test_wait_chat_active_progress_checks_deadline_snapshot()
    test_wait_chat_busy_waits_for_async_guard_message()
    test_wait_chat_busy_deadline_without_guard_still_fails()
    test_upload_trial_done_message_exposes_steps_and_win()
    test_delayed_listener_merges_canonical_history_before_analysis()
    test_other_session_busy_returns_visible_message_without_starting_analysis()
    test_aclose_during_pending_next_does_not_block_event_loop()
    test_other_session_busy_is_not_blocked_by_paused_initial_yield()
    test_throw_closing_generator_also_stops_wrapper_worker()
    test_close_after_published_next_exception_does_not_orphan_future()
    test_close_completes_when_future_is_published_before_worker_notification()
    test_normal_close_stops_wrapper_thread()
    test_publish_hold_release_cleans_evicted_session_metadata()
    test_publish_lock_survives_eviction_while_final_snapshot_is_held()
    test_new_progress_cannot_be_rolled_back_by_previous_final_snapshot()
    test_stale_finally_cannot_split_active_session_maps()
    test_concurrent_stream_is_rejected_without_overwriting_active_history()
    test_busy_message_survives_active_stream_final_output()
    test_busy_after_sentinel_is_visible_in_final_output()
    test_report_is_visible_only_after_task_lock_is_released()
    test_task_lock_release_happens_outside_state_lock()
    test_old_final_snapshot_does_not_drop_new_turn_started_after_lock_release()
    test_final_snapshot_publication_is_serialized_after_refresh()
    test_thread_start_failure_final_publication_is_serialized_after_refresh()
    test_gradio_thread_migration_does_not_leak_state_lock()
    test_session_registration_is_atomic_against_duplicate_trigger()
    test_chat_listeners_allow_duplicate_triggers_to_reach_busy_guard()
    test_concurrent_empty_states_share_request_session()
    test_closing_stream_returns_before_worker_and_releases_lock_after_exit()
    test_canonical_history_is_bounded_per_session_and_across_sessions()
    test_cancelled_report_is_not_recorded_as_succeeded()
    test_upload_defect_reaches_run_event_stream()
    test_run_usage_accumulates_policy_and_report_calls()
    test_analyze_dir_pre_cancelled_skips_episode_and_llm()
    test_analyze_dir_cancel_at_llm_started_skips_request()
    test_cancel_during_fallback_llm_skips_report()
    test_thread_start_failure_is_reported_and_releases_lock()
    test_local_episode_without_upload_metadata_uses_play_report()
    test_incomplete_upload_result_falls_back_to_source_report()
    test_upload_preparation_receives_cancel_callback()
    test_closing_stream_cancels_background_analysis()
    test_closing_stream_before_worker_starts_releases_task_lock()
    test_analyze_dir_error_fallback_emits_llm_stage()
    test_left_controls_reach_episode()
    test_send_wiring_includes_left_controls()
    test_empty_seed_falls_back_without_crashing()
    print("m13_ui_stream: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())