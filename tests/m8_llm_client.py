"""M8 模型客户端 HTTP 行为：默认不发魔搭/Qwen 不支持的 response_format，且失败时留住错误体。

这条是被一次真实事故教出来的：主臂创空间填了 token、横幅翻绿，但匿名实跑 do_scan(llm)
决策表 0 条有效命中、全是 HTTP 400/429 回退。根因是 complete() 默认 force_json=True
注入 response_format:{type:json_object}，而魔搭 API Inference 上的 Qwen 不支持该参数 ⇒ 400；
旧 except 又把 HTTPError 的响应体吞掉，只留 "HTTP Error 400"，诊断不到真因。

用一个本机假端点模拟魔搭：带 response_format 就回 400＋错误体，不带就回 200＋合法内容。
不碰任何真实凭据，不起浏览器。跑法：PYTHONUTF8=1 ../.venv/Scripts/python.exe tests/m8_llm_client.py
"""
from __future__ import annotations

import json
import os
import pathlib
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

# 假端点在 127.0.0.1，必须绕过环境代理，否则 urlopen 会把本机请求送进代理而失败。
os.environ["NO_PROXY"] = os.environ.get("NO_PROXY", "") + ",127.0.0.1,localhost"
os.environ["no_proxy"] = os.environ.get("no_proxy", "") + ",127.0.0.1,localhost"

from playtest.llm import LLMClient, LLMConfig

fails: list[str] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    print(("  PASS  " if ok else "  FAIL  ") + label + (f"  [{detail}]" if detail else ""))
    if not ok:
        fails.append(label)


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    state: dict


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):  # 静音，别污染判定输出
        pass

    def do_POST(self):
        st = self.server.state
        n = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(n).decode("utf-8"))
        st["bodies"].append(body)
        if st.get("reject_rf") and "response_format" in body:
            payload = json.dumps({"error": {"message": "response_format json_object is not supported by this model"}}).encode("utf-8")
            self.send_response(400)
        else:
            content = (json.dumps({"path": "index.html", "old": "gap=6", "new": "gap=3"})
                       if st.get("patch_budget") and body["max_tokens"] >= 2000
                       else "" if st.get("patch_budget") else json.dumps({"action": "jump", "reason": "ok"}, ensure_ascii=False))
            payload = json.dumps({"choices": [{"message": {"content": content}}],
                                  **({} if st.get("omit_usage") else {"usage": st.get("usage", {"prompt_tokens": 5, "completion_tokens": 7})})}).encode("utf-8")
            self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def main() -> int:
    srv = _Server(("127.0.0.1", 0), _Handler)
    srv.state = {"reject_rf": True, "bodies": []}
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    port = srv.server_address[1]
    base = f"http://127.0.0.1:{port}/v1"
    msgs = [{"role": "user", "content": "hi"}]
    try:
        print("== 1. 默认 complete() 不许发 response_format（魔搭会 400）==")
        srv.state["bodies"].clear()
        c1 = LLMClient(LLMConfig(base_url=base, api_key="test-key", model="test-model"))
        out1 = c1.complete(msgs)
        body1 = srv.state["bodies"][-1] if srv.state["bodies"] else {}
        check("默认调用拿到模型内容（未被 400 吞掉）", isinstance(out1, str) and "jump" in out1,
              f"out={out1!r} last_error={c1.stat.last_error!r}")
        check("默认请求体里没有 response_format", "response_format" not in body1,
              json.dumps(body1, ensure_ascii=False)[:160])
        captured_usage = {}
        c_usage = LLMClient(LLMConfig(base_url=base, api_key="test-key", model="test-model"))
        c_usage.complete(msgs, usage=captured_usage)
        check("单次调用捕获 API 回报的真实 token", captured_usage == {
            "prompt_tokens": 5, "completion_tokens": 7, "total_tokens": 12,
        }, f"usage={captured_usage}")
        srv.state["omit_usage"] = True
        missing_usage = {}
        c_missing = LLMClient(LLMConfig(base_url=base, api_key="test-key", model="test-model"))
        c_missing.complete(msgs, usage=missing_usage)
        check("API 未回报 usage 时不得伪造零 token", missing_usage == {}, f"usage={missing_usage}")
        srv.state.pop("omit_usage", None)
        srv.state["usage"] = {"prompt_tokens": "bad", "completion_tokens": 7}
        from playtest.llm import _REQUEST_SLOT
        c_bad_usage = LLMClient(LLMConfig(base_url=base, api_key="test-key", model="test-model"))
        c_bad_usage.complete(msgs)
        following = {}

        def next_call():
            c_next = LLMClient(LLMConfig(base_url=base, api_key="test-key", model="test-model"))
            following["out"] = c_next.complete(msgs)

        srv.state["usage"] = {"prompt_tokens": 5, "completion_tokens": 7}
        worker = threading.Thread(target=next_call, daemon=True)
        worker.start()
        worker.join(2)
        leaked = _REQUEST_SLOT.locked()
        if leaked:
            _REQUEST_SLOT.release()
        check("非法 usage 不泄漏全局请求槽，后续调用可完成",
              not leaked and not worker.is_alive() and "jump" in str(following.get("out")),
              f"leaked={leaked} alive={worker.is_alive()} out={following.get('out')!r}")
        from types import SimpleNamespace
        from playtest.policies import LLMPolicy
        run_usage = {}
        policy_client = LLMClient(LLMConfig(base_url=base, api_key="test-key", model="test-model"))
        run_policy = LLMPolicy(client=policy_client, usage=run_usage)
        snap = SimpleNamespace(data={}, hash="state")
        run_policy.choose(["jump"], snap, set(), [])
        run_policy.choose(["jump"], snap, set(), ["jump"])
        check("同一运行的多次策略调用累加真实 token", run_usage == {
            "prompt_tokens": 10, "completion_tokens": 14, "total_tokens": 24,
        }, f"usage={run_usage}")

        srv.state["usage"] = {"total_tokens": 10}
        mixed_usage = {}
        mixed_client = LLMClient(LLMConfig(base_url=base, api_key="test-key", model="test-model"))
        mixed_client.complete(msgs, usage=mixed_usage)
        srv.state["usage"] = {"prompt_tokens": 5, "completion_tokens": 7}
        mixed_client.complete(msgs, usage=mixed_usage)
        check("混合 usage 形态不覆盖先前累计的 total_tokens", mixed_usage == {
            "prompt_tokens": 5, "completion_tokens": 7, "total_tokens": 22,
        }, f"usage={mixed_usage}")

        print("== 1b. usage 形态矩阵：只累计真实分项，非法值不得污染统计 ==")
        usage_cases = [
            ("both", {"prompt_tokens": 5, "completion_tokens": 7},
             {"prompt_tokens": 5, "completion_tokens": 7, "total_tokens": 12}),
            ("total-only", {"total_tokens": 10}, {"total_tokens": 10}),
            ("prompt-only", {"prompt_tokens": 5}, {"prompt_tokens": 5}),
            ("completion-only", {"completion_tokens": 7}, {"completion_tokens": 7}),
            ("none", None, {}),
            ("illegal-bool", {"prompt_tokens": True, "completion_tokens": 7}, {"completion_tokens": 7}),
            ("illegal-negative", {"prompt_tokens": -1, "completion_tokens": 7}, {"completion_tokens": 7}),
            ("illegal-container", {"prompt_tokens": [5], "completion_tokens": {"value": 7}}, {}),
        ]
        matrix_client = LLMClient(LLMConfig(base_url=base, api_key="test-key", model="test-model"))
        for label, reported, expected in usage_cases:
            captured = {}
            srv.state["usage"] = reported
            matrix_client.complete(msgs, usage=captured)
            check(f"usage {label}", captured == expected, f"usage={captured}")
        srv.state["omit_usage"] = True
        missing_again = {}
        matrix_client.complete(msgs, usage=missing_again)
        check("usage missing", missing_again == {}, f"usage={missing_again}")
        srv.state.pop("omit_usage", None)

        preaccumulated = {"prompt_tokens": 100, "completion_tokens": 200, "total_tokens": 350}
        srv.state["usage"] = {"prompt_tokens": 5, "completion_tokens": 7}
        matrix_client.complete(msgs, usage=preaccumulated)
        check("usage preaccumulated adds each response once", preaccumulated == {
            "prompt_tokens": 105, "completion_tokens": 207, "total_tokens": 362,
        }, f"usage={preaccumulated}")

        single_fields = {}
        srv.state["usage"] = {"prompt_tokens": 5}
        matrix_client.complete(msgs, usage=single_fields)
        srv.state["usage"] = {"completion_tokens": 7}
        matrix_client.complete(msgs, usage=single_fields)
        check("usage split single fields do not invent total", single_fields == {
            "prompt_tokens": 5, "completion_tokens": 7,
        }, f"usage={single_fields}")

        both_then_total = {}
        srv.state["usage"] = {"prompt_tokens": 5, "completion_tokens": 7}
        matrix_client.complete(msgs, usage=both_then_total)
        srv.state["usage"] = {"total_tokens": 10}
        matrix_client.complete(msgs, usage=both_then_total)
        check("usage both then total keeps prior derived total", both_then_total == {
            "prompt_tokens": 5, "completion_tokens": 7, "total_tokens": 22,
        }, f"usage={both_then_total}")

        print("== 2. 显式 force_json=True 仍发 response_format（保留 SGLang/DGX 能力）==")
        srv.state["reject_rf"] = False
        srv.state["bodies"].clear()
        c2 = LLMClient(LLMConfig(base_url=base, api_key="test-key", model="test-model"))
        c2.complete(msgs, force_json=True)
        body2 = srv.state["bodies"][-1] if srv.state["bodies"] else {}
        check("force_json=True 时请求体带 response_format",
              body2.get("response_format") == {"type": "json_object"},
              json.dumps(body2.get("response_format"), ensure_ascii=False))

        print("== 3. 端点回 400 时，响应体里的真因必须进 last_error（不许只留 HTTP Error 400）==")
        srv.state["reject_rf"] = True
        srv.state["bodies"].clear()
        c3 = LLMClient(LLMConfig(base_url=base, api_key="test-key", model="test-model"))
        out3 = c3.complete(msgs, force_json=True)
        check("400 时 complete 返回 None", out3 is None, f"out={out3!r}")
        check("last_error 留住响应体真因", "not supported by this model" in c3.stat.last_error,
              c3.stat.last_error)
        check("失败计数计满", c3.stat.failures == 1 and c3.stat.calls == 1,
              f"calls={c3.stat.calls} failures={c3.stat.failures}")
        print("== 4. 补丁生成不得用 400-token 默认预算（推理会吃光正文）==")
        from playtest.fixer import LLMProposer

        srv.state["reject_rf"] = False
        srv.state["patch_budget"] = True
        srv.state["bodies"].clear()
        c_patch = LLMClient(LLMConfig(base_url=base, api_key="test-key", model="test-model"))
        pack = {"defect": {"kind": "unwinnable", "signature": "test"},
                "initial_state": {"seed": 1}}
        proposed = LLMProposer(c_patch).propose(pack, {"index.html": "gap=6"})
        check("补丁正文能产生精确替换，而非空输出后盲重试",
              proposed is not None and proposed["old"] == "gap=6" and proposed["new"] == "gap=3")
        check("补丁请求留足输出预算", bool(srv.state["bodies"]) and
              all(b["max_tokens"] >= 2000 for b in srv.state["bodies"]))

        print("== 4b. 调用前取消不得发出请求 ==")
        c_pre = LLMClient(LLMConfig(base_url=base, api_key="test-key", model="test-model"))
        request_started = []

        def unexpected_request(*args, **kwargs):
            request_started.append(True)
            raise AssertionError("调用前取消不应进入 urlopen")

        pre_error = ""
        try:
            with patch("playtest.llm.urllib.request.urlopen", unexpected_request):
                out_pre = c_pre.complete(msgs, cancelled=lambda: True)
        except Exception as exc:
            out_pre = None
            pre_error = f"{type(exc).__name__}: {exc}"
        check("调用前取消返回空且零请求", out_pre is None and not request_started
              and c_pre.stat.calls == 0 and c_pre.stat.last_error == "已取消" and not pre_error,
              f"out={out_pre!r} requests={len(request_started)} calls={c_pre.stat.calls} "
              f"last_error={c_pre.stat.last_error!r} error={pre_error}")

        print("== 4c. 调用中取消停止等待并丢弃迟到响应 ==")
        entered = threading.Event()
        second_entered = threading.Event()
        release = threading.Event()
        requests = []

        class SlowResponse:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return json.dumps({"choices": [{"message": {"content": '{"action":"jump"}'}}],
                                   "usage": {"prompt_tokens": 5, "completion_tokens": 7}}).encode("utf-8")

        def slow_request(*args, **kwargs):
            requests.append(True)
            if len(requests) == 1:
                entered.set()
            else:
                second_entered.set()
            release.wait(5)
            return SlowResponse()

        c_live = LLMClient(LLMConfig(base_url=base, api_key="test-key", model="test-model"))
        c_next = LLMClient(LLMConfig(base_url=base, api_key="test-key", model="test-model"))
        cancel = threading.Event()
        live = {}
        live_usage = {}
        following = {}
        following_done = threading.Event()

        def run_cancellable():
            try:
                live["out"] = c_live.complete(msgs, cancelled=cancel.is_set, usage=live_usage)
            except Exception as exc:
                live["error"] = f"{type(exc).__name__}: {exc}"

        def run_following():
            try:
                following["out"] = c_next.complete(msgs)
            except Exception as exc:
                following["error"] = f"{type(exc).__name__}: {exc}"
            finally:
                following_done.set()

        runner = threading.Thread(target=run_cancellable)
        next_runner = None
        following_finished = False
        try:
            with patch("playtest.llm.urllib.request.urlopen", slow_request):
                runner.start()
                reached_request = entered.wait(1)
                time.sleep(0.08)
                cancel.set()
                runner.join(1)
                stopped = not runner.is_alive()
                next_runner = threading.Thread(target=run_following)
                next_runner.start()
                serialized = not second_entered.wait(0.2)
                release.set()
                following_finished = following_done.wait(10)
        finally:
            release.set()
            runner.join(2)
            if next_runner is not None:
                next_runner.join(2)
        time.sleep(0.1)
        check("调用中取消及时返回空且不计为成功", reached_request and stopped
              and live.get("out") is None and "error" not in live
              and c_live.stat.calls == 1 and c_live.stat.failures == 1
              and c_live.stat.last_error == "已取消" and c_live.stat.total_ms > 0,
              f"entered={reached_request} stopped={stopped} live={live} calls={c_live.stat.calls} "
              f"failures={c_live.stat.failures} total_ms={c_live.stat.total_ms} "
              f"last_error={c_live.stat.last_error!r}")
        check("取消后的在途请求释放前不叠加下一次模型请求",
              serialized and following_finished and len(requests) == 2 and second_entered.is_set()
              and not next_runner.is_alive() and following.get("out") is not None
              and "error" not in following,
              f"serialized={serialized} finished={following_finished} requests={len(requests)} following={following}")
        check("迟到的成功响应仍计入真实 token，但内容不回写报告",
              c_live.stat.total_prompt_tokens == 5 and c_live.stat.total_completion_tokens == 7
              and getattr(c_live.stat, "cancelled_inflight", 0) == 1
              and c_live.stat.as_dict()["cancelled_inflight"] == 1,
              f"prompt={c_live.stat.total_prompt_tokens} completion={c_live.stat.total_completion_tokens} "
              f"cancelled_inflight={getattr(c_live.stat, 'cancelled_inflight', None)}")
        check("取消后 caller usage 保持为空", live_usage == {}, f"usage={live_usage}")
    finally:
        srv.shutdown()
        srv.server_close()

    # 名册是无鉴权 GET https://api-inference.modelscope.cn/v1/models 的原始响应（2026-11-07 实抓，
    # 浏览器 UA＋直连，零魔粒消耗）。旧默认 Qwen3-30B-A3B-Instruct-2507 已被端点下架 ⇒ 每次 complete()
    # 回 HTTP 400 "Model id"，llm_hits 恒 0、决策表全是 llm_invalid+fallback 配对。这条判据钉住
    # "默认必须是现役可用 ID"；名册会随版本变，过期时重抓夹具（不是放宽判据）。
    print("== 5. 远端断线必须计入失败并回退，不能炸掉整局 ==")
    c4 = LLMClient(LLMConfig(base_url=base, api_key="test-key", model="test-model"))
    with patch("playtest.llm.urllib.request.urlopen", side_effect=ConnectionResetError(10054, "remote closed")):
        out4 = c4.complete(msgs)
    check("连接重置时返回 None 并留下错误类别",
          out4 is None and c4.stat.failures == 1 and "ConnectionResetError" in c4.stat.last_error)
    c_local = LLMClient(LLMConfig(base_url=base, api_key="test-key", model="test-model"))
    try:
        with patch("playtest.llm.urllib.request.urlopen", side_effect=OSError(9, "bad file descriptor")):
            c_local.complete(msgs)
    except OSError as exc:
        check("本地 OSError 不伪装成模型调用失败", exc.errno == 9)
    else:
        check("本地 OSError 不伪装成模型调用失败", False)

    print("== 6. 默认模型必须是魔搭 API Inference 现役名册里的 ID ==")
    fixture = pathlib.Path(__file__).resolve().parent / "fixtures" / "modelscope_models_20261107.json"
    roster = {m["id"] for m in json.loads(fixture.read_text(encoding="utf-8"))["data"]}
    check("名册非空（防夹具被掏空后 membership 判据永真）", len(roster) >= 1, f"n={len(roster)}")
    saved = os.environ.pop("PLAYTEST_MODEL", None)
    try:
        default_model = LLMConfig.from_env().model
    finally:
        if saved is not None:
            os.environ["PLAYTEST_MODEL"] = saved
    check("默认模型在现役名册内", default_model in roster,
          f"default={default_model!r} roster_size={len(roster)}")

    # 共享端点上修复 proposer 的大 prompt 实测连续 4 次被 30s 客户端超时切断
    # （t3b run4/run5 各 2 次重试全 TimeoutError ⇒ "llm 未给出补丁/仍然红"），
    # 而玩法小 prompt ~22s 能过 ⇒ 30s 默认对 proposer 系统性偏短。
    # from_env 默认放宽到 90s，并允许 PLAYTEST_LLM_TIMEOUT 覆盖（Spark/本地可另调）。
    print("== 7. 客户端超时默认要够共享端点 proposer 用，且可 env 覆盖 ==")
    saved_to = os.environ.pop("PLAYTEST_LLM_TIMEOUT", None)
    try:
        default_to = LLMConfig.from_env().timeout_s
    finally:
        if saved_to is not None:
            os.environ["PLAYTEST_LLM_TIMEOUT"] = saved_to
    check("from_env 默认超时 >= 60s（30s 实测切断 proposer）", default_to >= 60,
          f"default_timeout_s={default_to}")
    os.environ["PLAYTEST_LLM_TIMEOUT"] = "5"
    try:
        override_to = LLMConfig.from_env().timeout_s
    finally:
        if saved_to is not None:
            os.environ["PLAYTEST_LLM_TIMEOUT"] = saved_to
        else:
            os.environ.pop("PLAYTEST_LLM_TIMEOUT", None)
    check("PLAYTEST_LLM_TIMEOUT 覆盖生效", override_to == 5.0, f"override={override_to}")

    print()
    if fails:
        print("M8 模型客户端未通过:", len(fails), "项 ->", "; ".join(fails))
        return 1
    print("M8 模型客户端全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())