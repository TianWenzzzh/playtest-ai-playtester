"""m10 · 创作者面游戏分析：结构化证据、逐条配平、降级与安全报告渲染。"""
import json
import os
import pathlib
import sys
from types import SimpleNamespace

# 强制清 NO_PROXY：环境若含 [::1] 会让 gradio import 时 httpx 解析端口崩（InvalidURL ':1]'）。
# 上传验证测试 import playtest.ui（含 gradio），须在 import 前覆盖而非 setdefault。
os.environ["NO_PROXY"] = "127.0.0.1,localhost"
os.environ["no_proxy"] = "127.0.0.1,localhost"
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from playtest.analyze import AnalysisReport, Suggestion, analyze_game, render_report_md

GAMES = pathlib.Path(__file__).resolve().parent.parent / "games" / "2048" / "original"
SOURCE_EVIDENCE = {
    "type": "source", "path": "js/game_manager.js", "line_start": 9, "line_end": 9,
    "excerpt": '  this.inputManager.on("move", this.move.bind(this));',
}
SOURCE_DISPLAY = ('js/game_manager.js:9-9\n'
                  '  this.inputManager.on("move", this.move.bind(this));')


class FakeClient:
    def __init__(self, payload, available=True):
        self._payload = payload
        self.last_max_tokens = None
        self.last_messages = None
        self.last_cancelled = None
        self.cfg = type("C", (), {
            "available": lambda self: available,
            "reason_unavailable": lambda self: "缺 base_url/api_key",
        })()

    def complete(self, messages, force_json=False, max_tokens=None, cancelled=None, usage=None):
        self.last_max_tokens = max_tokens
        self.last_messages = messages
        self.last_cancelled = cancelled
        return self._payload


def source_item(evidence=None, *, problem="重开入口可以更明显", suggestion="在游戏面板中突出重开按钮"):
    return {"category": "UX", "problem": problem, "suggestion": suggestion, "priority": "中",
            "evidence": SOURCE_EVIDENCE if evidence is None else evidence}


def payload(*suggestions):
    return json.dumps({"summary": "一个数字合并 puzzle", "suggestions": list(suggestions)},
                      ensure_ascii=False)


GOOD = payload(source_item())
REJECTION_DISCLOSURE = "另有 {n} 条建议因引用无法核验已丢弃（不会作为事实展示）。"


def fake_episode(trace):
    return SimpleNamespace(steps=len(trace), distinct_states=2, reached_over=False,
                           reached_win=False, defect=None, render_note="", action_trace=trace)


def assert_rejected(item, reason, rejected_text, *, episode=None):
    r = analyze_game(GAMES, episode, FakeClient(payload(item)))
    assert r.suggestions == []
    assert r.evidence_counts == {"submitted": 1, "accepted": 0, "rejected": 1}
    assert r.rejected_suggestions == [{"index": 0, "reason": reason}]
    md = render_report_md(r)
    assert rejected_text not in md
    assert REJECTION_DISCLOSURE.format(n=1) in md
    assert "本次未产出具体建议" in md


def test_parse_valid():
    r = analyze_game(GAMES, None, FakeClient(GOOD))
    assert r.summary == "一个数字合并 puzzle"
    assert len(r.suggestions) == 1 and not r.degraded
    accepted = r.suggestions[0]
    assert accepted.code_ref == SOURCE_DISPLAY
    assert accepted.evidence == SOURCE_EVIDENCE
    assert accepted.evidence_text == SOURCE_DISPLAY
    assert r.evidence_counts == {"submitted": 1, "accepted": 1, "rejected": 0}
    assert r.rejected_suggestions == []


def test_analysis_preserves_reported_usage():
    class UsageClient(FakeClient):
        def complete(self, messages, force_json=False, max_tokens=None, cancelled=None, usage=None):
            result = super().complete(messages, force_json, max_tokens, cancelled, usage)
            usage.update({"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18})
            return result

    report = analyze_game(GAMES, None, UsageClient(GOOD))
    assert report.usage == {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18}


def test_analysis_without_reported_usage_stays_empty():
    report = analyze_game(GAMES, None, FakeClient(GOOD))
    assert report.usage == {}


def test_analysis_accumulates_into_caller_usage():
    class UsageClient(FakeClient):
        def complete(self, messages, force_json=False, max_tokens=None, cancelled=None, usage=None):
            result = super().complete(messages, force_json, max_tokens, cancelled, usage)
            usage["prompt_tokens"] = usage.get("prompt_tokens", 0) + 11
            usage["completion_tokens"] = usage.get("completion_tokens", 0) + 7
            usage["total_tokens"] = usage.get("total_tokens", 0) + 18
            return result

    usage = {"prompt_tokens": 3, "completion_tokens": 5, "total_tokens": 8}
    report = analyze_game(GAMES, None, UsageClient(GOOD), usage=usage)
    assert usage == {"prompt_tokens": 14, "completion_tokens": 12, "total_tokens": 26}
    assert report.usage is usage


def test_dataclass_defaults_preserve_positional_compatibility():
    suggestion = Suggestion("UX", "p", "s", "中", "ref")
    assert suggestion.evidence == {} and suggestion.evidence_text == ""
    report = AnalysisReport("summary", ["issue"], [suggestion], {"steps": 1}, True, "reason", True)
    assert report.degraded and report.unconfigured
    assert report.rejected_suggestions == [] and report.evidence_counts == {}


def test_reject_wrong_source_excerpt():
    evidence = dict(SOURCE_EVIDENCE, excerpt='  this.inputManager.on("move", this.move);')
    assert_rejected(source_item(evidence, problem="被拒错误摘录问题", suggestion="被拒错误摘录建议"),
                    "source_excerpt_mismatch", "被拒错误摘录")


def test_reject_source_outside_context():
    evidence = dict(SOURCE_EVIDENCE, path="js/not_shown.js")
    assert_rejected(source_item(evidence, problem="被拒未知路径问题", suggestion="被拒未知路径建议"),
                    "source_not_in_context", "被拒未知路径")


def test_reject_behavior_without_trace():
    evidence = {"type": "behavior", "start_step": 1, "end_step": 1, "relation": "changed"}
    assert_rejected(source_item(evidence, problem="被拒无轨迹问题", suggestion="被拒无轨迹建议"),
                    "behavior_trace_unavailable", "被拒无轨迹")


def test_reject_legacy_free_text_code_ref():
    item = source_item(problem="被拒旧引用问题", suggestion="被拒旧引用建议")
    del item["evidence"]
    item["code_ref"] = "js/game_manager.js:move"
    assert_rejected(item, "missing_evidence", "被拒旧引用")


def test_reject_non_dict_suggestion():
    assert_rejected("被拒非字典建议", "missing_evidence", "被拒非字典建议")


def test_accept_behavior_evidence_from_episode_trace():
    trace = [{"i": 0, "action": "wait", "hash_before": "sha256:a", "hash_after": "sha256:a"}]
    evidence = {"type": "behavior", "start_step": 1, "end_step": 1, "relation": "unchanged"}
    item = source_item(evidence, problem="等待时画面未变化", suggestion="补充等待反馈")
    client = FakeClient(payload(item))
    r = analyze_game(GAMES, fake_episode(trace), client)
    assert r.evidence_counts == {"submitted": 1, "accepted": 1, "rejected": 0}
    assert r.rejected_suggestions == [] and len(r.suggestions) == 1
    display = "steps 1-1 (unchanged): wait; sha256:a -> sha256:a"
    assert r.suggestions[0].code_ref == display
    assert r.suggestions[0].evidence_text == display
    md = render_report_md(r)
    assert "依据已核验" in md and f"\n    {display}" in md
    prompt = client.last_messages[1]["content"]
    assert '"action_trace": [' in prompt and '"action": "wait"' in prompt
    assert '"type": "source"' in prompt and '"type": "behavior"' in prompt
    assert '"start_step": 1' in prompt and '"relation": "changed"' in prompt
    assert "不得编造" in prompt


def test_upload_worker_json_roundtrip_preserves_behavior_evidence():
    import tempfile
    from unittest.mock import patch
    from playtest import agent, env, upload

    trace = [{"i": 0, "action": "ArrowRight", "frame": 1, "hash_before": "sha256:a",
              "hash_after": "sha256:b", "over": False, "win": False,
              "errors": 0, "violations": []}]
    episode = agent.EpisodeResult(
        seed=20261105, policy="curiosity", steps=1, frames=1, distinct_states=2,
        reached_over=False, reached_win=False, action_trace=trace,
    )
    with tempfile.TemporaryDirectory() as td:
        root = pathlib.Path(td)
        (root / "index.html").write_text("<button>Mine</button>", encoding="utf-8")
        with patch.object(agent, "run_episode", return_value=episode), \
                patch.object(env, "shutdown_browser"), patch.object(upload, "_reap_children"):
            worker_payload = upload._isolated_trial(root, root / "index.html")
        restored = SimpleNamespace(**json.loads(json.dumps(worker_payload)))
        assert restored.action_trace == trace
        evidence = {"type": "behavior", "start_step": 1, "end_step": 1, "relation": "changed"}
        client = FakeClient(payload(source_item(evidence, problem="右移后状态改变",
                                                suggestion="保持右移反馈")))
        report = analyze_game(root, restored, client)
        assert report.evidence_counts == {"submitted": 1, "accepted": 1, "rejected": 0}
        assert '"action": "ArrowRight"' in client.last_messages[1]["content"]


def test_mixed_suggestions_balance_and_render_only_verified_evidence():
    wrong = source_item(dict(SOURCE_EVIDENCE, excerpt="wrong"),
                        problem="被拒混合错误摘录问题", suggestion="被拒混合错误摘录建议")
    unknown = source_item(dict(SOURCE_EVIDENCE, path="missing.js"),
                          problem="被拒混合未知路径问题", suggestion="被拒混合未知路径建议")
    no_trace = source_item({"type": "behavior", "start_step": 1, "end_step": 1,
                            "relation": "changed"},
                           problem="被拒混合无轨迹问题", suggestion="被拒混合无轨迹建议")
    legacy = source_item(problem="被拒混合旧引用问题", suggestion="被拒混合旧引用建议")
    del legacy["evidence"]
    legacy["code_ref"] = "js/game_manager.js:move"
    r = analyze_game(GAMES, None, FakeClient(payload(
        source_item(problem="已核验重开入口问题", suggestion="已核验突出重开按钮"),
        wrong, unknown, no_trace, legacy, "被拒混合非字典建议")))
    assert r.evidence_counts == {"submitted": 6, "accepted": 1, "rejected": 5}
    assert r.rejected_suggestions == [
        {"index": 1, "reason": "source_excerpt_mismatch"},
        {"index": 2, "reason": "source_not_in_context"},
        {"index": 3, "reason": "behavior_trace_unavailable"},
        {"index": 4, "reason": "missing_evidence"},
        {"index": 5, "reason": "missing_evidence"},
    ]
    assert all(set(row) == {"index", "reason"} for row in r.rejected_suggestions)
    md = render_report_md(r)
    assert "已核验重开入口问题" in md and "已核验突出重开按钮" in md
    assert "依据已核验" in md
    assert "\n    " + SOURCE_DISPLAY.replace("\n", "\n    ") in md
    assert "被拒混合" not in md
    assert REJECTION_DISCLOSURE.format(n=5) in md


def test_report_indents_untrusted_source_evidence_as_code():
    import tempfile

    with tempfile.TemporaryDirectory() as td:
        root = pathlib.Path(td)
        excerpt = '<img src=x onerror="alert(1)">'
        (root / "upload.html").write_text(excerpt + "\n", encoding="utf-8")
        evidence = {"type": "source", "path": "upload.html", "line_start": 1,
                    "line_end": 1, "excerpt": excerpt}
        r = analyze_game(root, None, FakeClient(payload(source_item(evidence))))
        md = render_report_md(r)
        assert r.evidence_counts == {"submitted": 1, "accepted": 1, "rejected": 0}
        assert f"\n    upload.html:1-1\n    {excerpt}" in md


def test_critic_gate_reports_revision_and_blocks_unverified_claims():
    passed = analyze_game(GAMES, None, FakeClient(payload(source_item())))
    # 核心契约五键精确相等；source_refs/behavior_refs 为 additive 披露键（UI mono chip 用），
    # 只约束其为非负整数，不放宽 status/counts 门。
    core = {"role": "Critic", "status": "passed", "submitted": 1, "accepted": 1, "rejected": 0}
    assert {k: passed.critic[k] for k in core} == core
    assert all(isinstance(passed.critic.get(k), int) and passed.critic[k] >= 0
               for k in ("source_refs", "behavior_refs"))
    assert "已通过：1 条建议的引用均可核验" in render_report_md(passed)

    wrong = source_item(dict(SOURCE_EVIDENCE, excerpt="wrong"),
                        problem="Critic 应拒绝的问题", suggestion="Critic 应拒绝的建议")
    mixed = analyze_game(GAMES, None, FakeClient(payload(
        source_item(problem="Critic 应保留的问题", suggestion="Critic 应保留的建议"), wrong)))
    core_m = {"role": "Critic", "status": "revised", "submitted": 2, "accepted": 1, "rejected": 1}
    assert {k: mixed.critic[k] for k in core_m} == core_m
    md = render_report_md(mixed)
    assert "### Critic 复核（证据门）" in md
    assert "已修订：采纳 1 条，丢弃 1 条无法核验的建议" in md
    assert "不证明建议本身正确" in md

    blocked = analyze_game(GAMES, None, FakeClient(payload(wrong)))
    assert blocked.critic["status"] == "blocked"
    assert blocked.critic["accepted"] == 0 and blocked.critic["rejected"] == 1
    assert "已拦截：没有可核验建议可展示" in render_report_md(blocked)

    empty = analyze_game(GAMES, None, FakeClient(payload()))
    assert empty.critic["status"] == "no_suggestions"
    assert "无建议可复核" in render_report_md(empty)


def test_critic_gate_is_not_run_when_model_is_degraded():
    report = analyze_game(GAMES, None, FakeClient(None, available=False))
    core_n = {"role": "Critic", "status": "not_run", "submitted": 0, "accepted": 0, "rejected": 0}
    assert {k: report.critic[k] for k in core_n} == core_n
    md = render_report_md(report)
    assert "未执行：模型建议不可用" in md
    assert "已通过" not in md


def test_analysis_emits_critic_event_with_evidence_counts():
    events = []
    report = analyze_game(GAMES, None, FakeClient(payload(
        source_item(), source_item(dict(SOURCE_EVIDENCE, excerpt="wrong")))), progress=events.append)
    assert events == [{"type": "critic_review", **report.critic}]


def test_degraded_when_unavailable():
    r = analyze_game(GAMES, None, FakeClient(None, available=False))
    assert r.degraded and r.suggestions == []


def test_degraded_on_complete_none():
    # 端点可用但调用失败（超时/HTTPError/解析失败 → complete 返回 None）：
    # 必须降级标注，不能静默空报告伪装实跑。
    c = FakeClient(None, available=True)
    c.cfg = type("C", (), {"available": lambda self: True,
                           "reason_unavailable": lambda self: ""})()
    r = analyze_game(GAMES, None, c)
    assert r.degraded, "complete→None 必须 degraded=True"
    assert r.suggestions == []
    assert r.degrade_reason == "模型返回无法解析"
    md = render_report_md(r)
    assert "暂不可用" in md or "失败" in md


def test_degraded_http_error_redacts_raw_body():
    marker = "SYNTHETIC_HTTP_BODY_MARKER"
    client = FakeClient(None)
    client.stat = SimpleNamespace(last_error=f"HTTPError 401: {marker}")
    report = analyze_game(GAMES, None, client)
    assert report.degrade_reason == "HTTP 401"
    assert marker not in report.degrade_reason
    assert marker not in render_report_md(report)


def test_degraded_non_http_error_redacts_exception_message():
    marker = "SYNTHETIC_EXCEPTION_MARKER"
    client = FakeClient(None)
    client.stat = SimpleNamespace(last_error=f"ConnectionError: {marker}")
    report = analyze_game(GAMES, None, client)
    assert report.degrade_reason == "LLMClient"
    assert marker not in report.degrade_reason
    assert marker not in render_report_md(report)


def test_report_md_labels_advice():
    r = analyze_game(GAMES, None, FakeClient(GOOD))
    md = render_report_md(r)
    assert "供参考" in md and "重开" in md


def test_report_md_honest_negative():
    r = analyze_game(GAMES, None, FakeClient(GOOD))
    md = render_report_md(r)
    assert "未发现崩溃/报错" in md


def test_analyze_requests_large_token_budget():
    # 报告含多条建议，400 token 会截断成无效 JSON（实测）；分析须请求更大预算。
    c = FakeClient(GOOD)
    analyze_game(GAMES, None, c)
    assert c.last_max_tokens is not None and c.last_max_tokens >= 1000


def test_analyze_forwards_cancel_callback_to_client():
    c = FakeClient(GOOD)
    cancelled = lambda: False
    analyze_game(GAMES, None, c, cancelled=cancelled)
    assert c.last_cancelled is cancelled


def test_bundled_2048_self_contained():
    # P1-1 回归门：srcdoc 内联产物不得含外部 @import 或非 data: url()（相对路径会 404）。
    # P2-B 扩面：link/script src 同样是渲染依赖，悬空图标 link 也算非自包含。
    import re
    bundled = pathlib.Path(__file__).resolve().parent.parent / "games" / "2048" / "index.html"
    text = bundled.read_text(encoding="utf-8")
    leftover = re.findall(
        r"@import[^;]+;|url\((?!['\"]?data:)[^)]+\)"
        r"|<link\b[^>]*href=\"(?!data:)[^>]*>|<script\b[^>]*src=", text)
    assert not leftover, f"bundled 2048 残留外部引用: {leftover[:5]}"
    assert "<link" not in text, "bundled 2048 仍含 link（图标/启动图资产未打包，应剥离）"


def test_bundled_2048_embeds_mit_license():
    # P2-D：独立 srcdoc 分发须含完整 MIT 许可正文，不只署名标记。
    text = (pathlib.Path(__file__).resolve().parent.parent / "games" / "2048" / "index.html").read_text(encoding="utf-8")
    assert "Permission is hereby granted" in text, "产物未内嵌 MIT 许可正文"


def test_read_sources_covers_core_logic():
    # P2-C：截断预算必须覆盖全部核心游戏逻辑，输入/存储/瓦片不能被切掉。
    from playtest.analyze import _read_sources
    src = _read_sources(GAMES)
    core = ("game_manager", "grid", "tile", "html_actuator", "keyboard_input_manager",
            "local_storage_manager", "application")
    missing = [c for c in core
               if (GAMES / "js" / (c + ".js")).read_text(encoding="utf-8") not in src]
    assert not missing, f"核心逻辑被截断预算切掉: {missing}"


def test_degraded_wording_matches_cause():
    # P2-A：available=True 但调用失败 ⇒ 措辞须说「调用失败」，不能误标「端点未配置」；
    # available=False 才说「未配置」。两者都与横幅/summary 自洽。
    c = FakeClient(None, available=True)
    md = render_report_md(analyze_game(GAMES, None, c))
    assert "未配置" not in md, "调用失败被误标为端点未配置"
    assert "调用失败" in md
    un = render_report_md(analyze_game(GAMES, None, FakeClient(None, available=False)))
    assert "未配置" in un


def test_upload_no_input():
    from playtest.ui import do_analyze_upload
    msg = do_analyze_upload(None, "")
    assert "请上传" in msg


def test_upload_bad_url_scheme():
    from playtest.ui import do_analyze_upload
    msg = do_analyze_upload(None, "file:///etc/passwd")
    assert "http" in msg and "❌" in msg


def test_upload_zip_slip_rejected():
    import tempfile
    import zipfile
    from playtest.ui import do_analyze_upload
    with tempfile.TemporaryDirectory() as td:
        zp = pathlib.Path(td) / "evil.zip"
        with zipfile.ZipFile(zp, "w") as z:
            z.writestr("../evil.html", "<html></html>")
        msg = do_analyze_upload(str(zp), "")
        assert "越界" in msg or "❌" in msg


def test_upload_ssrf_loopback_rejected():
    from playtest.ui import do_analyze_upload
    msg = do_analyze_upload(None, "http://127.0.0.1/game.html")
    assert "内网" in msg or "回环" in msg


def test_upload_ssrf_private_rejected():
    from playtest.ui import do_analyze_upload
    msg = do_analyze_upload(None, "http://192.168.1.1/game.html")
    assert "内网" in msg or "回环" in msg


def test_upload_zip_bomb_rejected():
    import tempfile
    import zipfile
    from playtest.ui import do_analyze_upload
    with tempfile.TemporaryDirectory() as td:
        zp = pathlib.Path(td) / "bomb.zip"
        with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("big.html", b"\0" * 21_000_000)  # 解压 21MB > 20MB 限
        msg = do_analyze_upload(str(zp), "")
        assert "20MB" in msg or "❌" in msg


def test_upload_staging_removed_after_report():
    import tempfile
    from unittest.mock import patch
    from playtest import ui

    with tempfile.TemporaryDirectory() as tmp:
        base = pathlib.Path(tmp)
        sample = base / "mine.html"
        sample.write_text("<button>Mine</button>", encoding="utf-8")
        staging = []

        def analyze(game_dir, **kwargs):
            staging.append(game_dir)
            assert (game_dir / "index.html").read_bytes() == sample.read_bytes()
            return "size-bounded report"

        with patch.object(ui, "WORK", base / "work"), patch.object(ui, "_analyze_dir", analyze):
            assert ui.do_analyze_upload(str(sample), "") == "size-bounded report"
        assert len(staging) == 1 and not staging[0].exists(), "上传副本在分析返回后仍留在磁盘"
        assert sample.exists(), "组件原始文件由 Gradio 管理，不能删掉正被界面使用的文件"


def test_upload_rejects_invalid_zip_with_clear_message():
    import tempfile
    from playtest.ui import do_analyze_upload

    with tempfile.TemporaryDirectory() as tmp:
        sample = pathlib.Path(tmp) / "handmade.zip"
        sample.write_bytes(b"This file is not a ZIP archive.")
        msg = do_analyze_upload(str(sample), "")
        assert "ZIP" in msg and "重新" in msg


def test_upload_uses_isolated_runner_for_file_analysis():
    import tempfile
    from unittest.mock import patch
    from playtest import ui

    with tempfile.TemporaryDirectory() as tmp:
        sample = pathlib.Path(tmp) / "mine.html"
        sample.write_text("<button>Mine</button>", encoding="utf-8")
        with patch.object(ui, "_client", FakeClient(None, available=False)), \
                patch.object(ui, "run_upload_trial",
                             return_value=SimpleNamespace(error=False, steps=3, distinct_states=2,
                                                          resources_blocked=False)), \
                patch.object(ui, "run_episode", side_effect=AssertionError("普通试玩器不应接收上传文件")):
            msg = ui.do_analyze_upload(str(sample), "")
        assert "AI 体检报告" in msg and "AI 试玩了" in msg


def test_upload_sandbox_failure_reports_platform_not_input():
    import tempfile
    from unittest.mock import patch
    from playtest import ui
    with tempfile.TemporaryDirectory() as tmp:
        sample = pathlib.Path(tmp) / "mine.html"
        sample.write_text("<button>Mine</button>", encoding="utf-8")
        with patch.object(ui, "run_upload_trial",
                          return_value=SimpleNamespace(error=True, error_kind="browser_sandbox_unavailable")), \
                patch.object(ui, "_client", FakeClient(None, available=False)):
            msg = ui.do_analyze_upload(str(sample), "")
    assert "沙箱" in msg and "非输入问题" in msg
    assert "请检查输入" not in msg


def test_upload_rejects_credentials_without_a_request():
    from playtest.ui import do_analyze_upload

    msg = do_analyze_upload(None, "https://demo-user@games.example.invalid/game.html")
    assert "凭据" in msg and "抓取 URL 失败" not in msg


def test_upload_url_direct_response_preserves_game_bytes():
    import io
    import socket
    from unittest.mock import Mock, patch
    from playtest import upload

    body = b"<!doctype html><button>Mine</button>"
    address = ("93.184.216.34", 443)
    remote = Mock()
    remote.makefile.return_value = io.BytesIO(
        b"HTTP/1.1 200 OK\r\nContent-Length: " + str(len(body)).encode() + b"\r\n\r\n" + body
    )
    tls = Mock()
    tls.wrap_socket.return_value = remote
    with patch.object(upload.socket, "getaddrinfo", return_value=[
        (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", address),
    ]), patch.object(upload.socket, "socket", return_value=remote), \
            patch.object(upload.ssl, "create_default_context", return_value=tls):
        result = upload._direct_response("https://game.example.invalid/level.html")
    assert result == body
    remote.connect.assert_called_once_with(address)
    tls.wrap_socket.assert_called_once_with(remote, server_hostname="game.example.invalid")


def test_upload_zip_preserves_relative_assets():
    import tempfile
    import zipfile
    from unittest.mock import patch
    from playtest import ui

    with tempfile.TemporaryDirectory() as tmp:
        sample = pathlib.Path(tmp) / "mine.zip"
        with zipfile.ZipFile(sample, "w") as archive:
            archive.writestr("game/index.html", '<main></main><script src="../assets/game.js"></script>')
            archive.writestr("assets/game.js", 'document.querySelector("main").innerHTML = "<button>Mine</button>";')
        with patch.object(ui, "_client", FakeClient(None, available=False)):
            msg = ui.do_analyze_upload(str(sample), "")
        assert "AI 试玩了" in msg and "试玩中断" not in msg, msg


def test_upload_post_mortem_keeps_sandbox():
    from unittest.mock import patch
    from playtest import agent, env
    from playtest.upload import ORIGIN, UploadSite

    games = GAMES.parent.parent
    site = UploadSite(games / "blocky-jump")
    calls = []

    def check_boundary(*args, **kwargs):
        calls.append(kwargs.get("sandboxed"))
        assert kwargs.get("sandboxed") is True, "终局诊断必须保持上传沙箱"
        return None

    try:
        with patch.object(agent, "diagnose", check_boundary):
            episode = agent.run_episode(
                ORIGIN + "/index.html?maxgap=6", 20261105, agent.POLICIES["curiosity"](seed=20261105),
                max_steps=40, probe_every=100, stagnation_trigger=100, offline=site, sandboxed=True,
            )
        assert calls == [True] and not episode.error, (calls, episode.error, episode.steps)
    finally:
        env.shutdown_browser()


def test_upload_rejects_uncommon_zip_compression():
    import tempfile
    import zipfile
    from playtest.ui import do_analyze_upload

    with tempfile.TemporaryDirectory() as tmp:
        sample = pathlib.Path(tmp) / "mine.zip"
        with zipfile.ZipFile(sample, "w", compression=zipfile.ZIP_BZIP2) as archive:
            archive.writestr("index.html", "<button>Mine</button>")
        msg = do_analyze_upload(str(sample), "")
        assert "ZIP" in msg and "Deflate" in msg, msg


def test_zip_unpack_timeout_cleans_staging():
    import subprocess
    import tempfile
    import zipfile
    from unittest.mock import patch
    from playtest import ui, upload

    with tempfile.TemporaryDirectory() as tmp:
        base = pathlib.Path(tmp)
        source = base / "mine.zip"
        with zipfile.ZipFile(source, "w") as archive:
            archive.writestr("index.html", "<button>Mine</button>")
        work = base / "work"
        with patch.object(ui, "WORK", work), patch.object(ui, "_client", FakeClient(None, available=False)), \
                patch.object(upload, "_run_worker", side_effect=subprocess.TimeoutExpired("upload worker", 10)):
            msg = ui.do_analyze_upload(str(source), "")
        assert "ZIP" in msg and "超时" in msg, msg
        assert not list((work / "uploads").iterdir())


def test_incomplete_trial_does_not_claim_no_crash():
    report = analyze_game(GAMES, None, FakeClient(GOOD))
    text = render_report_md(report, trial_completed=False)
    assert "无法判断是否有崩溃或报错" in text and "未发现崩溃/报错" not in text


def test_upload_reports_missing_local_asset():
    import tempfile
    from unittest.mock import patch
    from playtest import ui

    with tempfile.TemporaryDirectory() as tmp:
        sample = pathlib.Path(tmp) / "mine.html"
        sample.write_text('<button>Mine</button><script src="missing-game-script.js"></script>', encoding="utf-8")
        with patch.object(ui, "_client", FakeClient(None, available=False)):
            msg = ui.do_analyze_upload(str(sample), "")
        assert "AI 试玩了" in msg and "部分资源未加载" in msg, msg
        assert "无法判断是否有崩溃或报错" in msg and "未发现崩溃/报错" not in msg, msg


def test_gradio_creator_file_accepts_only_registered_uploads():
    import asyncio
    import tempfile
    from unittest.mock import patch
    from playtest import ui

    with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"GRADIO_TEMP_DIR": tmp}):
        demo = ui.build()
        component = next(block for block in demo.blocks.values()
                         if getattr(block, "label", None) == "游戏 HTML 或 zip")
        uploaded = pathlib.Path(tmp) / "uploaded.html"
        unregistered = pathlib.Path(tmp) / "unregistered.html"
        for sample in (uploaded, unregistered):
            sample.write_text("<button>Mine</button>", encoding="utf-8")
        demo.upload_file_set.add(uploaded)
        assert asyncio.run(component.async_move_resource_to_block_cache(str(uploaded))) == str(uploaded)
        try:
            asyncio.run(component.async_move_resource_to_block_cache(str(unregistered)))
        except ui.gr.Error as exc:
            assert "重新上传" in str(exc)
        else:
            raise AssertionError("未登记为本应用上传文件，本次不应读取")


def test_linux_upload_worker_denies_ip_sockets():
    import subprocess

    code = """import errno, socket
from playtest.upload import _deny_network
with socket.socket(socket.AF_INET):
    pass
_deny_network()
with socket.socket(socket.AF_UNIX):
    pass
for family in (socket.AF_INET, socket.AF_INET6):
    try:
        socket.socket(family)
    except OSError as exc:
        assert exc.errno == errno.EAFNOSUPPORT, exc
    else:
        raise AssertionError('worker can create an IP socket')
"""
    result = subprocess.run([sys.executable, "-B", "-c", code], capture_output=True, timeout=10)
    assert result.returncode == 0, result.stderr.decode("utf-8", errors="replace")


def test_browser_probe_survives_unreadable_paths():
    """非 root 容器里探测 /root 会抛 PermissionError，不能让浏览器定位整段崩掉。

    Linux 容器实测：playtest(uid 10001) 访问 /root/.cache/ms-playwright 时
    pathlib.Path.exists() 抛 PermissionError（Python 3.12 只吞部分 errno），
    上传试玩因此 100% 失败，报告退化成「试玩中断」。
    """
    from unittest.mock import patch
    from playtest import env

    def boom(self, *, follow_symlinks=True):
        raise PermissionError(13, "Permission denied", str(self))

    with patch.object(env.pathlib.Path, "exists", boom):
        assert env.resolve_browser() is None or isinstance(env.resolve_browser(), str)

    with patch.object(env.pathlib.Path, "glob", side_effect=PermissionError(13, "denied")):
        assert env.resolve_browser() is None or isinstance(env.resolve_browser(), str)


def test_browser_probe_finds_playwright_browsers_path():
    """容器镜像把浏览器装在 PLAYWRIGHT_BROWSERS_PATH，定位必须认它。

    实测布局：chromium-1248/chrome-linux64/chrome 与
    chromium_headless_shell-1248/chrome-headless-shell-linux64/chrome-headless-shell，
    旧的 chromium-*/chrome-linux/chrome 模式匹配不到。
    """
    import tempfile
    from unittest.mock import patch
    from playtest import env

    with tempfile.TemporaryDirectory() as td:
        base = pathlib.Path(td)
        shell = base / "chromium_headless_shell-1248" / "chrome-headless-shell-linux64"
        shell.mkdir(parents=True)
        binary = shell / "chrome-headless-shell"
        binary.write_text("#!/bin/sh\n", encoding="utf-8")
        full = base / "chromium-1248" / "chrome-linux64"
        full.mkdir(parents=True)
        chrome = full / "chrome"
        chrome.write_text("#!/bin/sh\n", encoding="utf-8")

        with patch.dict(os.environ, {"PLAYWRIGHT_BROWSERS_PATH": str(base)}):
            found = env.resolve_browser()
        assert found in {str(chrome), str(binary)}, found


def test_upload_trial_reaps_chromium_workers():
    if sys.platform != "linux":
        print("NOT_RUN test_upload_trial_reaps_chromium_workers requires Linux")
        return

    def zombie_chrome():
        found = []
        for proc in pathlib.Path("/proc").iterdir():
            if not proc.name.isdigit():
                continue
            try:
                fields = dict(line.split(":", 1) for line in (proc / "status").read_text().splitlines()
                              if ":" in line)
            except OSError:
                continue
            if "chrome" in fields.get("Name", "").lower() and fields.get("State", "").lstrip().startswith("Z"):
                found.append(int(proc.name))
        return found

    before = set(zombie_chrome())
    result = __import__("playtest.upload", fromlist=["run_upload_trial"]).run_upload_trial(
        GAMES, GAMES / "index.html")
    assert not result.error, result
    assert not (set(zombie_chrome()) - before), "上传试玩结束后遗留 Chromium zombie"


def test_upload_worker_timeout_kills_descendants():
    if sys.platform not in {"linux", "win32"}:
        print("NOT_RUN test_upload_worker_timeout_kills_descendants requires Linux or Windows")
        return
    import ctypes
    import signal
    import subprocess
    import tempfile
    import time
    from unittest.mock import patch
    from playtest import upload

    with tempfile.TemporaryDirectory() as td:
        base = pathlib.Path(td)
        package = base / "playtest"
        package.mkdir()
        (package / "__init__.py").write_text("", encoding="utf-8")
        child_pid = base / "child.pid"
        grandchild_pid = base / "grandchild.pid"
        if sys.platform == "linux":
            child_code = (
                "import pathlib,signal,subprocess,sys,time\n"
                "def term(*args):\n"
                " p=subprocess.Popen([sys.executable,'-c',"
                "'import signal,time; signal.signal(signal.SIGTERM,signal.SIG_IGN); time.sleep(30)'], "
                "start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, "
                "stderr=subprocess.DEVNULL)\n"
                f" pathlib.Path({str(grandchild_pid)!r}).write_text(str(p.pid))\n"
                " signal.signal(signal.SIGTERM,signal.SIG_IGN)\n"
                "signal.signal(signal.SIGTERM,term)\n"
                "time.sleep(30)\n"
            )
            child = [sys.executable, "-c", child_code]
        else:
            child = ["ping", "-t", "127.0.0.1"]
        fixture = package / "upload.py"
        if sys.platform == "linux":
            spawn = ("child=subprocess.Popen(child, start_new_session=True, "
                     "stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n")
        else:
            spawn = ("child=subprocess.Popen(child, creationflags="
                     "subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP, "
                     "stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n")
        fixture.write_text(
            "import pathlib,subprocess,time\n"
            f"child={child!r}\n"
            f"{spawn}"
            f"pathlib.Path({str(child_pid)!r}).write_text(str(child.pid))\n"
            "time.sleep(30)\n", encoding="utf-8")

        def child_alive(pid):
            if sys.platform == "linux":
                status = pathlib.Path(f"/proc/{pid}/status")
                if not status.exists():
                    return False
                state = next((line.split(":", 1)[1].strip() for line in status.read_text().splitlines()
                              if line.startswith("State:")), "")
                return not state.startswith("Z")
            import ctypes.wintypes
            kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel.OpenProcess.argtypes = [ctypes.wintypes.DWORD, ctypes.wintypes.BOOL, ctypes.wintypes.DWORD]
            kernel.OpenProcess.restype = ctypes.wintypes.HANDLE
            kernel.GetExitCodeProcess.argtypes = [ctypes.wintypes.HANDLE, ctypes.POINTER(ctypes.wintypes.DWORD)]
            kernel.CloseHandle.argtypes = [ctypes.wintypes.HANDLE]
            handle = kernel.OpenProcess(0x1000, False, pid)
            if not handle:
                return ctypes.get_last_error() != 87
            code = ctypes.wintypes.DWORD()
            ok = kernel.GetExitCodeProcess(handle, ctypes.byref(code))
            kernel.CloseHandle(handle)
            return not ok or code.value == 259

        try:
            with patch.object(upload, "__file__", str(fixture)):
                try:
                    upload._run_worker(["trial"], 1)
                except subprocess.TimeoutExpired:
                    pass
                else:
                    raise AssertionError("超时夹具必须触发 TimeoutExpired")
            pid = int(child_pid.read_text())
            pids = [pid]
            if sys.platform == "linux" and grandchild_pid.exists():
                pids.append(int(grandchild_pid.read_text()))
            for _ in range(30):
                if all(not child_alive(item) for item in pids):
                    break
                time.sleep(0.1)
            for item in pids:
                assert not child_alive(item), f"{sys.platform} worker 超时后仍留下存活后代进程 pid={item}"
                if sys.platform == "linux":
                    status = pathlib.Path(f"/proc/{item}/status")
                    state = next((line.split(":", 1)[1].strip() for line in status.read_text().splitlines()
                                  if line.startswith("State:")), "") if status.exists() else ""
                    assert not state.startswith("Z"), f"linux worker 超时后留下未回收 zombie 后代 pid={item}"
        finally:
            for pid_file in (child_pid, grandchild_pid):
                if not pid_file.exists():
                    continue
                pid = int(pid_file.read_text())
                if sys.platform == "linux":
                    try:
                        os.killpg(os.getpgid(pid), signal.SIGKILL)
                    except (ProcessLookupError, PermissionError):
                        pass
                else:
                    subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)


def test_windows_upload_worker_cleans_descendants_when_worker_exits():
    if sys.platform != "win32":
        print("NOT_RUN test_windows_upload_worker_cleans_descendants_when_worker_exits requires Windows")
        return
    import ctypes
    import ctypes.wintypes
    import subprocess
    import tempfile
    import time
    from unittest.mock import patch
    from playtest import upload

    with tempfile.TemporaryDirectory() as td:
        base = pathlib.Path(td)
        package = base / "playtest"
        package.mkdir()
        (package / "__init__.py").write_text("", encoding="utf-8")
        child_pid = base / "child.pid"
        fixture = package / "upload.py"
        fixture.write_text(
            "import pathlib,subprocess\n"
            "child=subprocess.Popen(['ping','-t','127.0.0.1'], creationflags="
            "subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP, "
            "stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n"
            f"pathlib.Path({str(child_pid)!r}).write_text(str(child.pid))\n", encoding="utf-8")

        def child_alive(pid):
            kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel.OpenProcess.argtypes = [ctypes.wintypes.DWORD, ctypes.wintypes.BOOL, ctypes.wintypes.DWORD]
            kernel.OpenProcess.restype = ctypes.wintypes.HANDLE
            kernel.GetExitCodeProcess.argtypes = [ctypes.wintypes.HANDLE, ctypes.POINTER(ctypes.wintypes.DWORD)]
            kernel.CloseHandle.argtypes = [ctypes.wintypes.HANDLE]
            handle = kernel.OpenProcess(0x1000, False, pid)
            if not handle:
                return ctypes.get_last_error() != 87
            code = ctypes.wintypes.DWORD()
            ok = kernel.GetExitCodeProcess(handle, ctypes.byref(code))
            kernel.CloseHandle(handle)
            return not ok or code.value == 259

        try:
            with patch.object(upload, "__file__", str(fixture)):
                upload._run_worker(["trial"], 2)
            pid = int(child_pid.read_text())
            for _ in range(30):
                if not child_alive(pid):
                    break
                time.sleep(0.1)
            assert not child_alive(pid), f"win32 worker 正常退出后仍留下存活后代进程 pid={pid}"
        finally:
            if child_pid.exists():
                subprocess.run(["taskkill", "/PID", child_pid.read_text(), "/T", "/F"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)


def test_linux_upload_worker_subreaper_failure_aborts():
    if sys.platform != "linux":
        print("NOT_RUN test_linux_upload_worker_subreaper_failure_aborts requires Linux")
        return
    import ctypes
    import errno
    from unittest.mock import patch
    from playtest import upload

    class RejectingLibc:
        def prctl(self, *args):
            ctypes.set_errno(errno.EPERM)
            return -1

    with patch.object(upload.ctypes, "CDLL", return_value=RejectingLibc()):
        try:
            upload._set_subreaper()
        except OSError as exc:
            assert exc.errno == errno.EPERM
        else:
            raise AssertionError("subreaper 设置失败必须中止，不能继续无回收保障的试玩")


def test_linux_upload_worker_filter_failure_aborts():
    if sys.platform != "linux":
        print("NOT_RUN test_linux_upload_worker_filter_failure_aborts requires Linux")
        return
    from unittest.mock import Mock, patch
    from playtest import upload

    lib = Mock()
    lib.seccomp_init.return_value = None
    with patch.object(upload.ctypes, "CDLL", return_value=lib):
        try:
            upload._deny_network()
        except OSError as exc:
            assert "initialize" in str(exc)
        else:
            raise AssertionError("网络过滤初始化失败必须中止，不能退回无隔离试玩")


def test_download_guard_rejects_gradio_slash_file_route():
    import asyncio
    import tempfile
    from playtest import ui

    with tempfile.TemporaryDirectory() as td:
        root = pathlib.Path(td)
        uploaded = root / "private-upload.html"
        uploaded.write_text("private", encoding="utf-8")
        allowed_root = root / "packs"
        allowed_root.mkdir()
        allowed = allowed_root / "pack.json"
        allowed.write_text("{}", encoding="utf-8")
        calls = []

        async def app(scope, receive, send):
            calls.append(scope["path"])
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"ok"})

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def exercise(path):
            messages = []
            scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
                     "method": "GET", "scheme": "http", "path": path, "raw_path": path.encode(),
                     "root_path": "", "query_string": b"", "headers": [], "client": ("127.0.0.1", 1),
                     "server": ("127.0.0.1", 7860)}
            async def send(message):
                messages.append(message)
            await ui._DownloadGuard(app, (allowed_root,))(scope, receive, send)
            return next(m["status"] for m in messages if m["type"] == "http.response.start")

        assert asyncio.run(exercise(f"/file/{uploaded}")) == 403
        assert not calls
        assert asyncio.run(exercise(f"/gradio_api/file={allowed}")) == 200
        assert calls == [f"/gradio_api/file={allowed}"]


def test_replay_rejects_urls_outside_bundled_games():
    import json
    import tempfile
    from unittest.mock import patch
    from playtest import ui

    pack = {"schema": "gspp/repro/1", "game": {"url": ""},
            "initial_state": {"seed": 1, "hash": "sha256:x"},
            "actions": [{"action": "click", "hash_after": "sha256:y"}],
            "defect": {"signature": "x", "kind": "deadend"}}
    with tempfile.TemporaryDirectory() as td:
        path = pathlib.Path(td) / "pack.json"
        for url in ("http://127.0.0.1:7860/internal", "file:///etc/passwd", "data:text/html,probe"):
            pack["game"]["url"] = url
            path.write_text(json.dumps(pack), encoding="utf-8")
            with patch.object(ui, "_pw", side_effect=AssertionError("危险 URL 不应进入浏览器")):
                md, note = ui.do_replay(str(path), "")
            assert "演示游戏目录" in md, md
            assert json.loads(note).get("skipped") is True


def test_replay_timeout_wording_is_cooperative_not_hard_deadline():
    import tempfile
    from unittest.mock import patch
    from playtest import ui

    pack = {"schema": "gspp/repro/1",
            "game": {"url": (ui.GAMES_DIR / "2048" / "index.html").as_uri()},
            "initial_state": {"seed": 1, "hash": "sha256:x"},
            "actions": [{"action": "click", "hash_after": "sha256:y"}],
            "defect": {"signature": "x", "kind": "deadend"}}
    verification = {"replayed": False, "timed_out": True, "timeout_seconds": 120,
                    "initial_hash_matched": True, "steps_matched": 0,
                    "steps_total": 1, "mismatch": None}
    with tempfile.TemporaryDirectory() as td:
        path = pathlib.Path(td) / "pack.json"
        path.write_text(json.dumps(pack), encoding="utf-8")
        with patch.object(ui, "_pw", return_value=verification):
            md, note = ui.do_replay(str(path), "")
    assert "回放超过 120 秒预算，动作循环已停止" in md
    assert "初始化或单步调用可能超过该预算" in md
    assert "这份记录未完成验证" in md
    assert "总回放时间" not in md and "已中止" not in md
    assert json.loads(note)["timed_out"] is True


def test_replay_total_deadline_stops_remaining_actions():
    from types import SimpleNamespace
    from unittest.mock import patch
    from playtest.trace import replay

    class ClockEnv:
        def reset(self, seed, fresh_storage=False):
            self.frame = 0
            return self.read()

        def read(self):
            return SimpleNamespace(frame=self.frame, hash="sha256:start", over=False, win=False,
                                   errors=0, violations=[])

        def step(self, action):
            self.calls.append(action)
            self.frame += 1
            return self.read()

        def _advance(self, frames):
            self.frame += frames

        calls = []

    env = ClockEnv()
    env.calls = []
    calls = env.calls
    pack = {
        "initial_state": {"seed": 1, "frame": 0, "hash": "sha256:start"},
        "actions": [
            {"action": "first", "frame": 1, "hash_after": "sha256:start"},
            {"action": "second", "frame": 2, "hash_after": "sha256:start"},
        ],
    }
    with patch("playtest.trace.time.monotonic", side_effect=[0, 0, 0, 121]):
        result = replay(env, pack)
    assert calls == ["first"]
    assert result["replayed"] is False and result["timed_out"] is True
    assert result["steps_matched"] == 0 and result["steps_total"] == 2
    claim = result["determinism_class"]["claim"]
    assert "初始化" in claim and "动作边界" in claim and "单步调用" in claim


def test_replay_step_exhausts_budget_before_frame_catch_up():
    from types import SimpleNamespace
    from unittest.mock import patch
    from playtest.trace import replay

    clock = SimpleNamespace(now=0)

    class SlowStepEnv:
        def __init__(self):
            self.frame = 0
            self.advanced = []

        def reset(self, seed, fresh_storage=False):
            return self.read()

        def read(self):
            return SimpleNamespace(frame=self.frame, hash="sha256:start")

        def step(self, action):
            clock.now = 121
            self.frame += 1
            return self.read()

        def _advance(self, frames):
            self.advanced.append(frames)
            self.frame += frames

    env = SlowStepEnv()
    pack = {
        "initial_state": {"seed": 1, "frame": 0, "hash": "sha256:start"},
        "actions": [{"action": "first", "frame": 100, "hash_after": "sha256:start"}],
    }
    with patch("playtest.trace.time.monotonic", side_effect=lambda: clock.now):
        result = replay(env, pack)

    assert env.advanced == []
    assert result["replayed"] is False and result["timed_out"] is True
    assert result["steps_matched"] == 0 and result["steps_total"] == 1


def test_replay_initialization_exhausts_budget_before_any_action():
    from types import SimpleNamespace
    from unittest.mock import patch
    from playtest.trace import replay

    clock = SimpleNamespace(now=0)

    class SlowResetEnv:
        def __init__(self):
            self.calls = []

        def reset(self, seed, fresh_storage=False):
            self.calls.append("reset")
            clock.now = 121
            return self.read()

        def read(self):
            return SimpleNamespace(frame=0, hash="sha256:start")

        def step(self, action):
            self.calls.append(action)
            return self.read()

    env = SlowResetEnv()
    pack = {"initial_state": {"seed": 1, "hash": "sha256:start"},
            "actions": [{"action": "first", "hash_after": "sha256:start"}]}
    with patch("playtest.trace.time.monotonic", side_effect=lambda: clock.now):
        result = replay(env, pack)
    assert env.calls == ["reset"]
    assert result["timed_out"] is True and result["replayed"] is False
    assert result["steps_matched"] == 0 and result["steps_total"] == 1


def test_replay_pack_limits_reject_resource_exhaustion():
    import json
    import tempfile
    from unittest.mock import patch
    from playtest import ui
    from playtest.trace import PackValidationError, validate_pack

    pack = {"schema": "gspp/repro/1", "game": {"url": (ui.GAMES_DIR / "2048" / "index.html").as_uri()},
            "initial_state": {"seed": 1, "frame": 0, "hash": "sha256:x"},
            "actions": [{"action": "click", "frame": 0, "hash_after": "sha256:y"}],
            "defect": {"signature": "x", "kind": "deadend"}}
    validate_pack(pack)
    too_many = json.loads(json.dumps(pack))
    too_many["actions"] *= 1001
    try:
        validate_pack(too_many)
    except PackValidationError as exc:
        assert "1000" in str(exc)
    else:
        raise AssertionError("超量动作必须拒绝")
    huge_frame = json.loads(json.dumps(pack))
    huge_frame["actions"][0]["frame"] = 100_001
    try:
        validate_pack(huge_frame)
    except PackValidationError as exc:
        assert "100000" in str(exc)
    else:
        raise AssertionError("超量帧推进必须拒绝")
    with tempfile.TemporaryDirectory() as td:
        path = pathlib.Path(td) / "pack.json"
        path.write_text(json.dumps(pack), encoding="utf-8")
        with patch.object(ui, "_pw", side_effect=AssertionError("超量粘贴包不应进入浏览器")):
            md, note = ui.do_replay(None, "x" * 1_000_001)
        assert "1MB" in md
        assert json.loads(note).get("skipped") is True


def test_gradio_cache_expiry_and_shutdown_delete_uploads():
    import datetime
    import tempfile
    from unittest.mock import patch
    from gradio.route_utils import delete_files_created_by_app
    from playtest import ui

    with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"GRADIO_TEMP_DIR": tmp}):
        demo = ui.build()
        sample = pathlib.Path(tmp) / "uploaded.html"
        sample.write_text("<button>Mine</button>", encoding="utf-8")
        demo.upload_file_set.add(sample)
        real_datetime = datetime.datetime

        class FutureDateTime(real_datetime):
            @classmethod
            def now(cls, tz=None):
                return real_datetime.now(tz) + datetime.timedelta(hours=2)

        with patch("gradio.route_utils.datetime", FutureDateTime):
            delete_files_created_by_app(demo, 1800)
        assert not sample.exists() and sample not in demo.upload_file_set

        closing = pathlib.Path(tmp) / "closing.html"
        closing.write_text("<button>Closing</button>", encoding="utf-8")
        demo.upload_file_set.add(closing)
        delete_files_created_by_app(demo, None)
        assert not closing.exists() and closing not in demo.upload_file_set


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if not name.startswith("test_"):
            continue
        linux_only = {
            "test_linux_upload_worker_denies_ip_sockets",
            "test_upload_trial_reaps_chromium_workers",
            "test_linux_upload_worker_subreaper_failure_aborts",
            "test_linux_upload_worker_filter_failure_aborts",
        }
        windows_only = {"test_windows_upload_worker_cleans_descendants_when_worker_exits"}
        if name in windows_only and sys.platform != "win32":
            print("NOT_RUN", name, "requires Windows")
            continue
        if name in linux_only and sys.platform != "linux":
            print("NOT_RUN", name, "requires Linux")
            continue
        if name == "test_upload_worker_timeout_kills_descendants" and sys.platform not in {"linux", "win32"}:
            print("NOT_RUN", name, "requires Linux or Windows")
            continue
        fn()
        print("PASS", name)
    print("m10_analyze: PASS")