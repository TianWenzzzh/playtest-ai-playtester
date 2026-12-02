"""创空间 Web 界面。

设计约束（不是审美选择，是平台限制逼出来的）：
  · 创空间免费档 2 vCPU / 16 GB ⇒ 同时只允许一个浏览器实例，用信号量挡；
  · 页面闲置会休眠 ⇒ 首屏不做任何重活，只列夹具；
  · 评委只有几分钟 ⇒ 主路径就是三个按钮：试玩 → 复现 → 修复。

🔴 一条诚实规矩：界面上任何"修复"都必须写明补丁来自模型还是人工。
"""
from __future__ import annotations

import hashlib
import html
import inspect
import json
import pathlib
import queue
import sys
import threading
import time
import uuid
from collections import OrderedDict
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager
from typing import Any
from urllib.parse import urlsplit

import gradio as gr

from . import __version__
from .agent import POLICIES, episode_from_snapshot, episode_snapshot, run_episode, verify_pack
from .approvals import (
    ApprovalToken,
    consume_approval,
    evaluate_risk,
    issue_approval,
    verify_approval,
)
from .export import write_export
from .fixer import LLMProposer, ManualProposer, PatchRejected, fix, stage_sources
from .issues import render_issue, write_issue
from .llm import LLMClient
from .memory import EvidenceMemory, TraceLog
from .runs import RunEvent, RunStore
from .runtime import AgentRuntime, DigestDrift, NodeSpec, RuntimeStore, TaskGraph, ToolRegistry
from .trace import PackValidationError, pack_id, save_pack, validate_pack
from .upload import (ZIP_LIMIT, UploadError, WorkerCancelled, browser_failure_kind, entry_point,
                     fetch_public_html, run_upload_trial, stage_upload)
from benchmark.run import BENCHMARK_EPISODES
from tools.certify import source_digest

ROOT = pathlib.Path(__file__).resolve().parent.parent
GAMES_DIR = ROOT / "games"
WORK = ROOT / "out" / "ui"
_RUN_STORE = RunStore(WORK / "runs.sqlite3")
_RUNTIME_STORE = RuntimeStore(WORK / "runtime.sqlite3")
_MEMORY = EvidenceMemory(WORK / "memory.sqlite3")
_TRACE = TraceLog(WORK / "trace.sqlite3")

# 2 vCPU 上同时开两个 Chromium 会互相拖慢甚至超时；宁可排队。
_BROWSER_SLOT = threading.Semaphore(1)
_CHAT_TASK_LOCK = threading.Lock()
_CHAT_STATE_LOCK = threading.RLock()
_CHAT_PUBLISH_LOCKS: dict[str, threading.Lock] = {}
_CHAT_PUBLISH_HOLDS: dict[str, int] = {}
_CHAT_ACTIVE_HISTORIES: dict[str, list] = {}
_CHAT_ACTIVE_EVENTS: dict[str, queue.Queue] = {}
_CHAT_CANONICAL_HISTORIES: OrderedDict[str, list] = OrderedDict()
_CHAT_OUTPUT_EPOCHS: dict[str, int] = {}
_CHAT_CANONICAL_SESSION_LIMIT = 128
_CHAT_CANONICAL_MESSAGE_LIMIT = 400
_CHAT_HEARTBEAT_SECONDS = 10
_LAST_PACK_PATH: str | None = None
_CHAT_TASK_OWNER: str | None = None
_CHAT_TASK_WORKER: threading.Thread | None = None
_CHAT_CANCEL_EVENTS: dict[str, threading.Event] = {}


def cancel_chat(request: gr.Request | None = None) -> None:
    # 优先只取消当前 session；若 Gradio 没注入 Request，才退化为取消全部。
    session = getattr(request, "session_hash", None)
    with _CHAT_STATE_LOCK:
        events = ([_CHAT_CANCEL_EVENTS[session]] if session in _CHAT_CANCEL_EVENTS
                  else list(_CHAT_CANCEL_EVENTS.values()))
    for event in events:
        event.set()


def _store_canonical_history(chat_id: str, history: list) -> None:
    with _CHAT_STATE_LOCK:
        _CHAT_CANONICAL_HISTORIES[chat_id] = list(history[-_CHAT_CANONICAL_MESSAGE_LIMIT:])
        _CHAT_CANONICAL_HISTORIES.move_to_end(chat_id)
        while len(_CHAT_CANONICAL_HISTORIES) > _CHAT_CANONICAL_SESSION_LIMIT:
            evicted, _ = _CHAT_CANONICAL_HISTORIES.popitem(last=False)
            if evicted not in _CHAT_ACTIVE_HISTORIES and not _CHAT_PUBLISH_HOLDS.get(evicted):
                _CHAT_OUTPUT_EPOCHS.pop(evicted, None)
                _CHAT_PUBLISH_LOCKS.pop(evicted, None)


@contextmanager
def _chat_publish_lock(chat_id: str):
    with _CHAT_STATE_LOCK:
        lock = _CHAT_PUBLISH_LOCKS.get(chat_id)
        if lock is None:
            lock = threading.Lock()
            _CHAT_PUBLISH_LOCKS[chat_id] = lock
        _CHAT_PUBLISH_HOLDS[chat_id] = _CHAT_PUBLISH_HOLDS.get(chat_id, 0) + 1
    try:
        with lock:
            yield
    finally:
        with _CHAT_STATE_LOCK:
            remaining = _CHAT_PUBLISH_HOLDS[chat_id] - 1
            if remaining:
                _CHAT_PUBLISH_HOLDS[chat_id] = remaining
            else:
                _CHAT_PUBLISH_HOLDS.pop(chat_id, None)
                if chat_id not in _CHAT_CANONICAL_HISTORIES and chat_id not in _CHAT_ACTIVE_HISTORIES:
                    _CHAT_OUTPUT_EPOCHS.pop(chat_id, None)
                    _CHAT_PUBLISH_LOCKS.pop(chat_id, None)


_CHAT_STREAM_THREAD = threading.Thread
_CHAT_JOB_QUEUE = queue.Queue


class _ThreadAffineIterator:
    def __init__(self, generator, cancel_event):
        self._generator = generator
        self._cancel_event = cancel_event
        self._jobs = _CHAT_JOB_QUEUE()
        self._done = threading.Event()
        self._stopped = threading.Condition()
        self._call_lock = threading.Lock()
        self._close_lock = threading.Lock()
        self._closed = False
        self._thread = _CHAT_STREAM_THREAD(target=self._run, daemon=True, name="chat-stream")
        self._thread.start()

    def _run(self):
        try:
            while True:
                method, future, args = self._jobs.get()
                if method is None:
                    return
                try:
                    future.set_result(getattr(self._generator, method)(*args))
                    with self._stopped:
                        self._stopped.notify_all()
                    if method == "close":
                        return
                except BaseException as exc:
                    future.set_exception(exc)
                    with self._stopped:
                        self._stopped.notify_all()
                    if method == "__next__":
                        return
                    if method == "throw" and inspect.getgeneratorstate(self._generator) == inspect.GEN_CLOSED:
                        return
                    if method == "close":
                        return
        finally:
            self._done.set()
            with self._stopped:
                self._stopped.notify_all()

    def _call(self, method):
        future = Future()
        self._jobs.put((method, future, ()))
        return future.result()

    def __iter__(self):
        return self

    def __next__(self):
        with self._call_lock:
            if self._closed or self._done.is_set():
                raise StopIteration
            try:
                result = self._call("__next__")
            except StopIteration:
                self._closed = True
                raise
            if self._closed:
                raise StopIteration
            return result

    def close(self):
        with self._close_lock:
            if self._closed:
                return
            self._closed = True
            self._cancel_event.set()
            if self._done.is_set():
                return
            future = Future()
            self._jobs.put(("close", future, ()))
            if self._call_lock.acquire(blocking=False):
                try:
                    with self._stopped:
                        while not future.done() and not self._done.is_set():
                            self._stopped.wait(timeout=0.1)
                        if future.done():
                            future.result()
                finally:
                    self._call_lock.release()

    def throw(self, typ, val=None, tb=None):
        with self._call_lock:
            if self._closed or self._done.is_set():
                raise typ(val)
            future = Future()
            self._jobs.put(("throw", future, (typ, val, tb)))
            return future.result()


def _thread_affine(generator_fn):
    def build(*args, **kwargs):
        cancel_event = threading.Event()
        generator = generator_fn(*args, **kwargs, _stream_cancel=cancel_event)
        return _ThreadAffineIterator(generator, cancel_event)
    return build


_CLEAR_CHAT_INPUT_JS = """(text, game, file, url, history, state, arm, policy, seed) => {
    const inputs = [text, game, file, url, history, state, arm, policy, seed];
    const root = document.querySelector('#chat-input');
    const field = root && root.querySelector('textarea, input');
    if (!field) return inputs;
    const proto = field.tagName === 'TEXTAREA'
        ? window.HTMLTextAreaElement.prototype : window.HTMLInputElement.prototype;
    const setter = Object.getOwnPropertyDescriptor(proto, 'value').set;
    setter.call(field, '');
    field.dispatchEvent(new Event('input', {bubbles: true}));
    field.dispatchEvent(new Event('change', {bubbles: true}));
    return inputs;
}"""

# 🔴 Playwright 同步对象绑线程（实测：换线程复用直接 greenlet "Cannot switch to a different thread"），
# 而 Gradio 每个事件都丢给一个新的 anyio worker 线程 —— 于是"第二次点击就崩"。
# 所有碰浏览器的活都固定跑在这一条线程上，信号量继续管并发，这条线程管亲和。
_PW_THREAD = ThreadPoolExecutor(max_workers=1, thread_name_prefix="pw")


def _pw(fn, /, *args, **kwargs):
    return _PW_THREAD.submit(fn, *args, **kwargs).result()

# 每个夹具的缺陷开关臂（与 benchmark/run.py 的 SUITE 保持同源）
ARMS: dict[str, list[tuple[str, str]]] = {
    "blocky-jump": [("有缺陷臂 maxgap=6", "?maxgap=6"), ("干净臂 maxgap=3", "?maxgap=3")],
    "maze-exit": [("有缺陷臂 keywall", "?plant=keywall"), ("干净臂 none", "?plant=none")],
    "clicker-quest": [("有缺陷臂 deadend", "?plant=deadend"), ("干净臂 none", "?plant=none")],
    "vault-run": [("分辨力臂 sealed", "?plant=sealed"), ("干净臂 none", "?plant=none")],
}

_client = LLMClient()

# 白话缺陷释义：把六类判据术语翻译成人话（界面结果区与「基准与判据」共用同一份）。
_KIND_PLAIN: dict[str, str] = {
    "crash": "游戏直接崩溃或报错弹出来了——就像 App 闪退。",
    "invariant_violation": "游戏违反了它自己声明的规则（比如血量不该为负，却变成了负数）。",
    "softlock": "卡死了：玩家既赢不了也死不掉，像走进一条永远出不去的死胡同。",
    "unwinnable": "怎么都赢不了：能到达的结局全是失败，再努力也没用。",
    "ui_dead_end": "有个按钮看着能点、点了却毫无反应——功能根本没接上。",
    "balance_break": "数值失衡：某个策略强得离谱或弱得没法玩，破坏了平衡。",
}

# 一键演示预设（借鉴研伴 EXAMPLE_CHIPS）：点一下选好场景，再点 ① 即可看 AI 找 bug。
# (chip 文案, 游戏, 臂 value, 策略, 种子, 选好后提示)
_PRESETS: list[tuple[str, str, str, str, int, str]] = [
    ("🎮 跳跃游戏 · 藏了个过不去的坎", "blocky-jump", "?maxgap=6", "curiosity", 20261105,
     "已选好「跳跃游戏」的有缺陷版本。点 **① 开始试玩**，看 AI 自己玩、自己发现那个跳不过去的坎。"),
    ("🧩 迷宫 · 有堵拿不到钥匙的墙", "maze-exit", "?plant=keywall", "curiosity", 20261105,
     "已选好「迷宫」的有缺陷版本。点 **① 开始试玩**，看 AI 怎么撞上那堵需要钥匙却拿不到的墙。"),
    ("🖱️ 点击游戏 · 有个点了没反应的按钮", "clicker-quest", "?plant=deadend", "curiosity", 20261105,
     "已选好「点击游戏」。点 **① 开始试玩**，看 AI 找出那个看着能点、实际没接功能的按钮。"),
]


def _apply_preset(game: str, arm: str, policy: str, seed: int, hint: str):
    return (gr.update(value=game), gr.update(value=arm), gr.update(value=policy),
            gr.update(value=seed), hint)


def game_names() -> list[str]:
    return sorted(p.parent.name for p in GAMES_DIR.glob("*/index.html"))


def url_for(game: str, arm: str) -> str:
    return (GAMES_DIR / game / "index.html").resolve().as_uri() + arm


def web_url_for(game: str, arm: str) -> str:
    abs_path = str((GAMES_DIR / game / "index.html").resolve())
    return f"/gradio_api/file={abs_path}{arm}"


def _arm_dict(arm: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for part in arm.lstrip("?").split("&"):
        if "=" in part:
            k, v = part.split("=", 1)
            out[k] = v
    return out


def embed(game: str, arm: str) -> str:
    """把夹具内联进 iframe，而不是让它去请求一个文件 URL。

    🔴 实测原因：`launch(allowed_paths=...)` 并没能放行 /gradio_api/file=，
    浏览器拿到 403 ⇒ 演示页只剩一个空壳，而服务本身看起来完全正常。
    这种"服务活着、内容全 403"的失败在本地点一下就能看见，在部署后才看见就晚了。

    臂的开关改成随 HTML 一起注入（window.__GSPP_ARM__），
    因为内联文档没有 query string 可用。
    """
    import html as _html

    path = GAMES_DIR / game / "index.html"
    raw = path.read_text(encoding="utf-8", errors="replace")
    inject = (f"<script>window.__GSPP_ARM__={json.dumps(_arm_dict(arm))};"
              # 🔴 预览这份内联副本时没有探针，游戏自己会喊
              # "Cannot read properties of undefined (reading 'register')"（实测进了评委的控制台）。
              # 给一个空实现把预览和检测隔开：预览只负责给人看，注册由服务端那个实例做。
              "window.__GSPP__=window.__GSPP__||{register:function(){return {};}};</script>")
    if "<head>" in raw:
        raw = raw.replace("<head>", "<head>" + inject, 1)
    else:
        raw = inject + raw
    return (f'<iframe srcdoc="{_html.escape(raw, quote=True)}" width="100%" height="380" '
            f'style="border:1px solid #cbd5e1;border-radius:8px;background:#fff"></iframe>')


def _state_table(data: Any) -> str:
    if not isinstance(data, dict):
        return "```\n" + str(data)[:600] + "\n```"
    rows = "\n".join(f"| `{k}` | `{json.dumps(v, ensure_ascii=False)[:80]}` |" for k, v in data.items())
    return "| 字段 | 值 |\n|---|---|\n" + rows


def _decision_table(trace: dict[str, Any]) -> str:
    ds = trace.get("decisions") or []
    if not ds:
        return "_（本次策略不产出决策理由，见下方统计）_"
    body = "\n".join(
        f"| {d.get('i')} | `{d.get('action')}` | {d.get('source')} | {str(d.get('reason'))[:70]} |"
        for d in ds[-20:]
    )
    return "| # | 动作 | 来源 | 理由 |\n|---|---|---|---|\n" + body


def _llm_banner() -> str:
    if _client.cfg.available():
        return f"✅ 推理端点可用 · 模型 `{_client.cfg.model}`"
    return ("⚠️ **推理端点未配置** —— 当前 `llm` / `llm_memory` 两列实际等价于 `curiosity`。"
            f"原因：{_client.cfg.reason_unavailable()}。"
            "配上 `PLAYTEST_BASE_URL` / `PLAYTEST_API_KEY`（DGX Spark 上的 SGLang 或魔搭 API Inference）即为真 LLM 臂。")


def _static_evidence() -> str:
    path = ROOT / "evidence" / "corpus.json"
    try:
        corpus = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return ("### 本地封存证据（不是本次实时运行）\n\n"
                f"⚠️ 封存台账不可读：`{type(exc).__name__}`。这里不伪造缺陷或复现读数。")
    rows = []
    for game in corpus.get("games") or []:
        confirmation = (game.get("author_confirmation") or {}).get("status") or "not_requested"
        levels = "、".join(sorted({r.get("level", "未分级") for r in game.get("replays") or []})) or "无"
        rows.append(
            f"| {game.get('title') or game.get('id')} | {len(game.get('defects') or [])} 条缺陷 | "
            f"{len(game.get('replays') or [])} 条复现记录 | `{levels}` | 作者确认：`{confirmation}` |"
        )
    body = ("\n".join(rows) if rows else "| 暂无 | 0 条缺陷 | 0 条复现记录 | — | — |")
    # 撤回之后表里是「0 条缺陷」。不披露撤回，读者会把它读成「没测出东西」——
    # 那是用省略造成的假印象。计数与指针都从台账现取，台账没有撤回块就不多说一句。
    wd = corpus.get("withdrawal") or {}
    disclosure = ""
    if wd.get("ledger"):
        disclosure = (
            f"\n\n🔴 {wd.get('claims_withdrawn', 0)} 条已公开主张全部撤回"
            "（复核判定为仪器假阳性，不是游戏缺陷）；逐枚成因、证据形态与仪器修复见 "
            f"`{wd['ledger']}`。表内计数是撤回后的现读。"
        )
    return (
        "### 本地封存证据（不是本次实时运行）\n\n"
        "以下来自 `evidence/corpus.json` 的封存台账；它证明对应留档，不代表公开验收或作者确认。\n\n"
        "| 外部作品 | 已留档发现 | 已留档回放 | 复现等级 | 证据边界 |\n|---|---:|---:|---|---|\n"
        + body
        + disclosure
    )


def do_scan(game: str, arm: str, policy: str, seed: float, progress=None) -> tuple[str, str, str, str, str | None]:
    if not _BROWSER_SLOT.acquire(timeout=90):
        return ("⏳ 前面还有任务在跑（2 vCPU 只允许一个浏览器），请稍后重试。", "", "", "", None)
    try:
        url = url_for(game, arm)
        cls = POLICIES[policy]
        kw: dict[str, Any] = {"seed": int(seed)}
        if policy in ("llm", "llm_memory"):
            kw.update({"client": _client, "memory": policy == "llm_memory"})
        res = _pw(run_episode, url, int(seed), cls(**kw), max_steps=40, progress=progress)

        if res.error:
            return f"❌ 运行出错：`{res.error}`", "", "", "", None

        frame_html = embed(game, arm)

        if not res.defect:
            verdict = ("## 本局结论：**未开火** ✅\n\n"
                       "> 💡 **人话版**：这一局 AI 没发现 bug。"
                       + ("这是**干净臂**（正常游戏），没报错就是正确行为。" if arm.endswith("none") or "maxgap=3" in arm
                          else "这一局没找到缺陷 —— 换个种子或换种策略再试。"))
            return frame_html, verdict, _state_table(res.pack["initial_state"]["snapshot"] if res.pack else {}), \
                f"步数 {res.steps} · 见到状态 {res.distinct_states} · 探测 {res.probes} 次 · {res.wall_ms} ms", None

        d = res.defect
        verdict = (
            f"## 本局结论：**{d['kind']}** 🔴\n\n"
            f"> 💡 **人话版**：{_KIND_PLAIN.get(d['kind'], 'AI 发现了一个问题。')}\n\n"
            f"- 签名：`{d['signature']}`\n"
            f"- 首次出现帧：`{d.get('first_seen_step')}`\n"
            f"- 走到那里的动作数：`{len(res.pack['actions'])}`\n\n"
            f"**判据说明**：{d.get('detail', {}).get('note', '')}\n\n"
            "下一步点 **② 一键复现** —— 会**新开一个浏览器实例**，"
            "用下面这份初始状态 + 种子 + 动作序列重跑，逐帧比状态哈希，证明这个 bug 谁都能重现。"
        )
        stream = (f"步数 {res.steps} · 状态 {res.distinct_states} · 探测 {res.probes} 次 · "
                  f"{res.wall_ms} ms\n\n" + _decision_table(res.policy_trace or {}))
        if res.render_note:
            stream = f"{res.render_note}\n\n{stream}"

        WORK.mkdir(parents=True, exist_ok=True)
        path = save_pack(res.pack, WORK / "packs" / f"{game}-{int(seed)}-{pack_id(res.pack)}.json")
        return frame_html, verdict, _state_table(d.get("detail", {}).get("state", {})), stream, str(path)
    finally:
        _BROWSER_SLOT.release()


def _note_json(reason: str, **fields) -> str:
    """🔴 gr.JSON 拿到空串会自己抛 "Invalid JSON string"（实测：评委不按顺序点就看见一屏红）。
    所有"这一步没做"的分支都要回一份能渲染的 JSON。"""
    payload = {"skipped": True, "reason": reason, **fields}
    return json.dumps(payload, ensure_ascii=False, indent=2)


def do_replay(pack_path: str | None, pasted: str) -> tuple[str, str]:
    src = pack_path if pack_path and pathlib.Path(pack_path).exists() else None
    if not src and pasted.strip():
        if len(pasted.encode("utf-8")) > 1_000_000:
            return ("粘贴的复现包 JSON 超过 1MB，已拒绝。", _note_json("复现包 JSON 超过 1MB"))
        WORK.mkdir(parents=True, exist_ok=True)
        src = str(WORK / "pasted.json")
        pathlib.Path(src).write_text(pasted, encoding="utf-8")
    if not src:
        return ("先跑一次试玩，或把复现包 JSON 贴进来。", _note_json("还没有复现包"))
    try:
        pack = json.loads(pathlib.Path(src).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return (f"复现包读不出来：`{exc}`", _note_json(f"复现包读不出来：{exc}"))
    try:
        validate_pack(pack)
    except PackValidationError as exc:
        return (f"复现包结构不完整：`{exc}`", _note_json(f"复现包结构不完整：{exc}"))

    from urllib.parse import urlsplit
    from urllib.request import url2pathname

    try:
        parsed = urlsplit(pack["game"]["url"])
        if parsed.scheme != "file" or parsed.netloc not in {"", "localhost"}:
            raise ValueError
        target = pathlib.Path(url2pathname(parsed.path)).resolve()
        if not target.is_relative_to(GAMES_DIR.resolve()) or not target.is_file():
            raise ValueError
    except (OSError, RuntimeError, ValueError):
        return ("复现包 URL 不在演示游戏目录中，已拒绝；公开页面只回放随应用发布的游戏。",
                _note_json("复现包 URL 不在演示游戏目录中"))

    if not _BROWSER_SLOT.acquire(timeout=90):
        return ("⏳ 浏览器槽位被占用，请稍后重试。", _note_json("浏览器槽位被占用"))
    try:
        v = _pw(verify_pack, pack["game"]["url"], pack)
    finally:
        _BROWSER_SLOT.release()

    ok = v["replayed"]
    if v.get("timed_out"):
        head = (f"## 回放校验：**超时** ⏳\n\n"
                f"回放超过 {v.get('timeout_seconds')} 秒预算，动作循环已停止；"
                "初始化或单步调用可能超过该预算，这份记录未完成验证。\n\n")
    elif ok:
        head = "## 回放校验：**通过** ✅\n\n"
    else:
        head = "## 回放校验：**不一致** 🔴\n\n"
    plain = ("> 💡 **人话版**：新开一个浏览器重跑，游戏逐帧走出一模一样的过程——"
             "这个 bug 铁证如山，拿这份记录谁都能重现。\n\n" if ok else
             "> 💡 **人话版**：这次重跑和原来对不上，这份记录不能当证据。\n\n")
    detail = (
        plain
        + f"- 初始状态哈希一致：`{v['initial_hash_matched']}`\n"
        f"- 动作帧哈希一致：`{v['steps_matched']}/{v['steps_total']}`\n"
        f"- mismatch：`{json.dumps(v.get('mismatch'), ensure_ascii=False)[:200]}`\n\n"
        + ("**含义**：任何人拿这份包（初始状态 + 种子 + 动作序列）重跑，"
           "都会逐帧得到同一个状态序列。这就是赛题 C 要的『可复现』。\n\n"
           "也可以把它丢进 CI：`playtest replay pack.json` 在不可复现时退出码为 1。"
           if ok else "**含义**：这份包不能保证复现，不要把它当证据。")
    )
    return (head + detail, json.dumps(v, ensure_ascii=False, indent=2))


def _pack_belongs_to_game(game: str, pack: dict) -> bool:
    expected = urlsplit(url_for(game, ""))
    try:
        actual = urlsplit(pack["game"]["url"])
    except ValueError:
        return False
    return (actual.scheme, actual.netloc, actual.path) == \
        (expected.scheme, expected.netloc, expected.path)


def _read_fix_pack(pack_path: str, game: str | None = None) -> tuple[dict | None, bytes, str | None]:
    try:
        raw = pathlib.Path(pack_path).read_bytes()
        pack = json.loads(raw)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return None, b"", f"复现包读不出来：`{exc}`"
    try:
        validate_pack(pack)
    except PackValidationError as exc:
        return None, raw, f"复现包结构不完整：`{exc}`"
    if game is not None and not _pack_belongs_to_game(game, pack):
        return None, raw, "复现包不属于当前选择的游戏，请重新分析后再修复。"
    return pack, raw, None


def _fix_approval_context(game: str, pack: dict, pack_bytes: bytes) -> dict[str, str]:
    return {
        "pack_id": pack_id(pack),
        "pack_sha256": hashlib.sha256(pack_bytes).hexdigest(),
        "source_digest": source_digest(GAMES_DIR / game),
    }


def _fix_payload(value: str | dict | None) -> dict | None:
    if not value:
        return None
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            return None
    if not isinstance(value, dict):
        return None
    if value.get("skipped") and not value.get("counts_as_attempt"):
        return None
    return value


def _matching_fix_payload(value: str | dict | None, context: dict[str, str]) -> dict | None:
    payload = _fix_payload(value)
    if payload is None or any(payload.get(key) != expected for key, expected in context.items()):
        return None
    return payload


def _fix_history(payload: dict | None) -> list[dict]:
    if payload is None:
        return []
    history = payload.get("history")
    current = {key: value for key, value in payload.items() if key != "history"}
    if isinstance(history, list):
        return [item for item in history if isinstance(item, dict)] + [current]
    return [current]


def _fix_feedback(payload: dict | None) -> dict | None:
    if payload is None or payload.get("ok"):
        return None
    if payload.get("skipped") and not payload.get("counts_as_attempt"):
        return None
    patch = payload.get("patch") or {}
    return {
        "attempt": len(_fix_history(payload)),
        "skipped": bool(payload.get("skipped")),
        "counts_as_attempt": bool(payload.get("counts_as_attempt")),
        "retryable": bool(payload.get("retryable")),
        "error_code": payload.get("error_code") or (
            payload.get("reason") if payload.get("skipped") else None),
        "defect_after": payload.get("defect_after"),
        "regression": payload.get("regression") or {},
        "patch": {key: patch.get(key) for key in ("path", "old", "new", "explanation")},
        "cost": payload.get("cost") or {},
        "attempts": payload.get("attempts") or [],
        "notes": payload.get("notes") or [],
    }


def _render_fix_history(history: list[dict]) -> str:
    blocks: list[str] = []
    for number, item in enumerate(history, 1):
        patch = item.get("patch") or {}
        skipped = bool(item.get("skipped"))
        if skipped:
            after = item.get("error_code") or item.get("reason") or "未验证"
            result = "执行失败（已计次）" if item.get("counts_as_attempt") else "跳过（不计次）"
        elif item.get("defect_check") == "inconclusive":
            after = f"不可判定：{item.get('defect_check_reason') or '原因未记录'}"
            result = "未通过"
        else:
            after = ((item.get("defect_after") or {}).get("kind")
                     or ("不再开火" if item.get("defect_check") == "clear" else "未验证"))
            result = "红转绿" if item.get("ok") else "未通过"
        blocks.append(
            f"## 第 {number} 次执行反馈\n\n"
            f"- 结果：{result}\n"
            f"- 修复后判据：`{after}`\n"
            f"- 回归：`{json.dumps(item.get('regression') or {}, ensure_ascii=False)}`\n"
            f"- 备注：{'；'.join(item.get('notes') or []) or '无'}"
        )
        if patch.get("old") is not None and patch.get("new") is not None:
            blocks.append(
                f"\n```diff\n- {str(patch.get('old'))[:400]}"
                f"\n+ {str(patch.get('new'))[:400]}\n```"
            )
    return "\n\n".join(blocks)


def _do_fix(game: str, pack_path: str | None, approval: ApprovalToken | None) -> tuple[str, str]:
    started = time.monotonic()
    if not pack_path or not pathlib.Path(pack_path).exists():
        return ("先跑一次试玩拿到复现包。", _note_json(
            "还没有复现包", counts_as_attempt=False, retryable=True))

    _, _, error = _read_fix_pack(pack_path, game)
    if error:
        return (error, _note_json(error, counts_as_attempt=False, retryable=True))
    if not isinstance(approval, ApprovalToken):
        return ("❌ 没有已批准的补丁令牌。", _note_json(
            "补丁尚未审批", counts_as_attempt=False, retryable=True))
    if not _BROWSER_SLOT.acquire(timeout=120):
        return ("⏳ 浏览器槽位被占用。", _note_json(
            "浏览器槽位被占用", counts_as_attempt=False, retryable=True))
    try:
        pack, pack_bytes, error = _read_fix_pack(pack_path, game)
        if error:
            return (error, _note_json(error, counts_as_attempt=False, retryable=True))
        context = _fix_approval_context(game, pack, pack_bytes)
        approved_patch = {"path": approval.path, "old": approval.old, "new": approval.new}
        if context["source_digest"] != approval.source_digest:
            return (
                "❌ 源码在修复执行前发生变化，本次结果作废。",
                _note_json(
                    "源码在修复执行前发生变化", counts_as_attempt=True,
                    retryable=False, error_code="source_digest_drift",
                    patch=approved_patch,
                    notes=["源码在修复执行前发生变化"], **context),
            )
        if not verify_approval(
            approval,
            path=approval.path,
            old=approval.old,
            new=approval.new,
            proposer=approval.proposer,
            risk=approval.risk,
            **context,
        ):
            return (
                "❌ 审批令牌与当前复现包、源码或补丁内容不一致，未执行补丁。",
                _note_json("审批上下文已变化或令牌无效", counts_as_attempt=False,
                           retryable=True, **context),
            )

        proposer = ManualProposer({
            "path": approval.path,
            "old": approval.old,
            "new": approval.new,
            "proposer": approval.proposer,
        })
        run_id = _run_id_for_pack(pack_path)

        def reg_progress(ev: dict) -> None:
            _emit_run_event(run_id, str(ev.get("type", "regression")), _event_message(ev), ev)

        try:
            res = _pw(fix, GAMES_DIR / game, pack, proposer, WORK / "fix",
                      expected_source_digest=approval.source_digest,
                      progress=reg_progress)
        except PatchRejected as exc:
            patch = {**approved_patch, **{
                key: value for key, value in exc.patch.items()
                if key in ("path", "old", "new", "explanation")
            }}
            return (
                f"❌ 补丁执行前校验失败：`{exc.code}`。",
                _note_json(
                    exc.code, counts_as_attempt=True, retryable=False,
                    error_code=exc.code, patch=patch,
                    attempts=[attempt.to_json() for attempt in exc.attempts],
                    notes=[f"补丁执行前校验失败：{exc.code}"], **context),
            )
        except Exception as exc:
            return (
                "❌ 修复执行异常，本次结果作废；原始异常未写入证据。",
                _note_json(
                    "修复执行异常", counts_as_attempt=True, retryable=False,
                    error_code="execution_error", patch=approved_patch,
                    attempts=[attempt.to_json() for attempt in getattr(exc, "attempts", [])],
                    notes=["修复执行异常，未产生可采信结论"], **context),
            )
        if source_digest(GAMES_DIR / game) != approval.source_digest:
            return (
                "❌ 源码在修复验证期间发生变化，本次结果作废。",
                _note_json(
                    "源码在修复验证期间发生变化", counts_as_attempt=True,
                    retryable=False, error_code="source_digest_drift",
                    patch=approved_patch,
                    attempts=[attempt.to_json() for attempt in res.attempts],
                    notes=["源码在修复验证期间发生变化"], **context),
            )
    finally:
        _BROWSER_SLOT.release()

    origin = {
        "llm": "模型生成",
        "memory": "证据记忆（上次同缺陷补丁，本次重新复验）",
    }.get(approval.proposer,
          "**人工提供**（本次只验证闭环机器，不代表模型的修复能力）")
    after_kind = (res.defect_after or {}).get("kind")
    if res.ok:
        title = "红转绿 ✅"
        plain = ("> 💡 **人话版**：补丁打上去后，原来那个 bug 消失了（红转绿），"
                 "而且换别的玩法重测也没把别处改坏。\n\n")
    elif res.defect_check == "inconclusive":
        title = "不可判定"
        plain = "> 💡 **人话版**：这次没有测得可靠结论，不能把「没测到」当成「修好了」。\n\n"
    elif res.defect_check == "clear" and not after_kind:
        title = "回归破坏 🔴"
        plain = ("> 💡 **人话版**：原来那个 bug 已经不再出现，但其余种子跑出了新缺陷或崩溃，"
                 "所以不能算修好了。\n\n")
    else:
        title = "仍然红 🔴"
        plain = "> 💡 **人话版**：补丁打上去后 bug 还在（仍然红），需要再想办法。\n\n"
    if res.defect_check == "inconclusive":
        after = f"不可判定：{res.defect_check_reason or '原因未记录'}"
    else:
        after = after_kind or "不再开火"
    md = [
        f"## 修复结果：{title}",
        plain,
        f"- 补丁来源：{origin}",
        f"- 修复前判据：`{(res.defect_before or {}).get('kind')}`",
        f"- 修复后判据：`{after}`",
        f"- 回归（其余种子）：`{json.dumps(res.regression, ensure_ascii=False)}`",
    ]
    if res.patch:
        md.append("\n**diff**\n```diff\n- " + str(res.patch.get("old", ""))[:400] +
                  "\n+ " + str(res.patch.get("new", ""))[:400] + "\n```")
    md.append("\n" + "\n".join(f"- 备注：{n}" for n in res.notes))
    payload = res.to_json()
    payload.update(context)
    cost = res.attempts[-1].cost if res.attempts else {}
    _MEMORY.record(
        source_digest=context["source_digest"], pack_id=context["pack_id"],
        defect_signature=str((pack.get("defect") or {}).get("signature") or ""),
        tool_version=__version__,
        patch={key: res.patch.get(key) for key in ("path", "old", "new", "explanation")},
        ok=bool(res.ok), defect_check=res.defect_check, regression=res.regression,
        notes=list(res.notes), cost=cost)
    return ("\n".join(md), json.dumps(payload, ensure_ascii=False, indent=2))


def do_fix(game: str, pack_path: str | None, approval: ApprovalToken | None) -> tuple[str, str]:
    started = time.monotonic()
    md, payload = _do_fix(game, pack_path, approval)
    data = json.loads(payload)
    if data.get("pack_id"):
        run_id = str(data["pack_id"])
    elif not pack_path or not pathlib.Path(pack_path).exists():
        run_id = "fix:missing-pack"
    else:
        run_id = "fix:" + hashlib.sha256(str(pack_path).encode("utf-8")).hexdigest()[:16]
    attempts = data.get("attempts") or []
    cost = attempts[-1].get("cost") or {} if attempts else {}
    _TRACE.record(
        run_id=run_id,
        tool="fix",
        inputs={"game": game, "path": getattr(approval, "path", None),
                "proposer": getattr(approval, "proposer", None)},
        output={"reason": data.get("reason"), "ok": data.get("ok"),
                "counts_as_attempt": data.get("counts_as_attempt"),
                "retryable": data.get("retryable"), "error_code": data.get("error_code"),
                "defect_check": data.get("defect_check"), "regression": data.get("regression")},
        cost=cost,
        wall_ms=int((time.monotonic() - started) * 1000),
    )
    return md, payload


def propose_fix(game: str, pack_path: str | None, old_text: str, new_text: str,
                previous_fix: str | dict | None = None,
                request: gr.Request | None = None):
    slot = _fix_slot_key(pack_path)
    session = getattr(request, "session_hash", None)
    generation = _fix_generation(slot, session)

    def is_stale() -> bool:
        return _fix_generation(slot, session) != generation

    def commit(result):
        with _FIX_OUTPUT_LOCK:
            return (gr.skip(),) * 4 if is_stale() else result

    if not pack_path or not pathlib.Path(pack_path).exists():
        return commit(("请先完成一次分析并生成复现包。", None,
                        gr.update(interactive=False), gr.update(interactive=False)))
    pack, pack_bytes, error = _read_fix_pack(pack_path, game)
    if error:
        return commit((error, None, gr.update(interactive=False), gr.update(interactive=False)))
    context = _fix_approval_context(game, pack, pack_bytes)
    previous = _matching_fix_payload(previous_fix, context)
    history = _fix_history(previous)
    server_attempts = _fix_attempt_count(_fix_attempt_key(context, session))
    if max(len(history), server_attempts) >= 3:
        return commit(("本轮修复已达到 3 次尝试上限；请开始新的分析后再修复。", None,
                        gr.update(interactive=False), gr.update(interactive=False)))
    feedback = _fix_feedback(previous)
    llm_fallback = False
    explicit_manual = bool(old_text and new_text) and not _client.cfg.available()
    remembered = None if explicit_manual else _MEMORY.lookup(
        source_digest=context["source_digest"], pack_id=context["pack_id"],
        defect_signature=str((pack.get("defect") or {}).get("signature") or ""),
        tool_version=__version__)

    if remembered is not None:
        patch = {key: remembered["patch"].get(key) for key in ("path", "old", "new")}
        proposer = "memory"
        _TRACE.record(run_id=context["pack_id"], tool="memory_hit",
                      inputs={"key": remembered["key"]},
                      output={"patch": patch}, cost={}, wall_ms=0)
    elif _client.cfg.available():
        sources = stage_sources(GAMES_DIR / game, WORK / "propose")
        try:
            patch = LLMProposer(_client).propose(pack, sources, feedback=feedback)
        except Exception as exc:  # 模型层任何异常都不得断掉审批闭环
            _TRACE.record(run_id=context["pack_id"], tool="llm_propose_error",
                          inputs={"error": type(exc).__name__},
                          output={"fallback": "manual"}, cost={}, wall_ms=0)
            patch = None
        if not patch or not all(isinstance(patch.get(k), str) and patch[k]
                                for k in ("path", "old", "new")):
            _TRACE.record(run_id=context["pack_id"], tool="llm_propose_failed",
                          inputs={"feedback": bool(feedback)},
                          output={"fallback": "manual"}, cost={}, wall_ms=0)
            if old_text and new_text:
                patch = {"path": "index.html", "old": old_text, "new": new_text}
                proposer = "manual"
                llm_fallback = True
            else:
                return commit(("模型未给出可审批的精确补丁；未生成审批令牌。", None,
                                gr.update(interactive=False), gr.update(interactive=False)))
        else:
            proposer = "llm"
    else:
        if not old_text or not new_text:
            return commit(("补丁的 old / new 都不能为空 —— 空补丁永远不会改变判据。", None,
                            gr.update(interactive=False), gr.update(interactive=False)))
        patch = {"path": "index.html", "old": old_text, "new": new_text}
        proposer = "manual"

    if is_stale():
        return commit((gr.skip(),) * 4)
    approval = issue_approval(
        **context,
        path=patch["path"],
        old=patch["old"],
        new=patch["new"],
        proposer=proposer,
        risk=evaluate_risk(patch["old"], patch["new"]),
    )
    run_id = _run_id_for_pack(pack_path)
    _emit_run_event(run_id, "fix_started", _event_message({"type": "fix_started"}), {})
    if run_id:
        directory = WORK / "exports" / run_id
        directory.mkdir(parents=True, exist_ok=True)
        diff_lines = [f"--- a/{approval.path}", f"+++ b/{approval.path}"]
        diff_lines += [f"-{l}" for l in approval.old.splitlines()]
        diff_lines += [f"+{l}" for l in approval.new.splitlines()]
        (directory / "patch.diff").write_text("\n".join(diff_lines) + "\n", encoding="utf-8")
    _emit_run_event(run_id, "fix_proposed",
                    _event_message({"type": "fix_proposed", "proposer": proposer,
                                    "risk": approval.risk}),
                    {"proposer": proposer, "risk": approval.risk, "path": approval.path,
                     "adds": len(approval.new.splitlines()),
                     "dels": len(approval.old.splitlines())})
    attempt = max(len(history), server_attempts) + 1
    origin_label = {"llm": "模型生成", "memory": "证据记忆", "manual": "人工提供"}.get(proposer, proposer)
    md = (
        f"### 第 {attempt} 次补丁待审批\n\n"
        f"- 来源：**{origin_label}**\n"
        f"- 风险：**{approval.risk}**\n"
        f"- 文件：`{approval.path}`\n"
        f"- 复现包：`{approval.pack_id}`\n\n"
        f"```diff\n- {approval.old}\n+ {approval.new}\n```"
    )
    if proposer == "memory":
        md += ("\n\n> 🧠 记忆命中：同源码摘要 + 同复现包 + 同缺陷签名 + 同工具版本。"
               "记忆只是提示，不是结论 —— 本次仍会重新执行并复验。")
    if llm_fallback:
        md += ("\n\n> ⚠️ 模型未给出可审批的精确补丁（调用失败或输出不合约），"
               "已回退到人工锚点补丁；来源如实标注为人工提供，审批与复验照常。")
    if history:
        md = _render_fix_history(history) + "\n\n" + md
    if patch.get("explanation"):
        md += f"\n\n模型说明：{patch['explanation']}"
    return commit((md, approval, gr.update(interactive=True), gr.update(interactive=True)))


_FIX_STATE_LOCK = threading.Lock()
_FIX_OUTPUT_LOCK = threading.RLock()
_FIX_GENERATIONS: dict[tuple[str | None, str | None], int] = {}
_FIX_SESSION_PACKS: dict[str, str] = {}
_FIX_ATTEMPTS: dict[tuple[str, str, str, str], int] = {}


def _fix_slot_key(pack_path: str | None) -> str | None:
    return str(pathlib.Path(pack_path).resolve()) if pack_path else None


def _fix_generation(slot: str | None, session: str | None = None) -> int:
    with _FIX_STATE_LOCK:
        return _FIX_GENERATIONS.setdefault((session, slot), 0)


def _fix_attempt_key(context: dict, session: str | None = None) -> tuple[str, str, str, str]:
    return session or "", context["pack_id"], context["pack_sha256"], context["source_digest"]


def _fix_attempt_count(key: tuple[str, str, str, str]) -> int:
    with _FIX_STATE_LOCK:
        return _FIX_ATTEMPTS.get(key, 0)


def _reserve_fix_attempt(key: tuple[str, str, str, str]) -> int | None:
    with _FIX_STATE_LOCK:
        count = _FIX_ATTEMPTS.get(key, 0)
        if count >= 3:
            return None
        _FIX_ATTEMPTS[key] = count + 1
        return count + 1


def _rollback_fix_attempt(key: tuple[str, str, str, str], reserved: int) -> None:
    with _FIX_STATE_LOCK:
        if _FIX_ATTEMPTS.get(key) != reserved:
            return
        if reserved <= 1:
            _FIX_ATTEMPTS.pop(key, None)
        else:
            _FIX_ATTEMPTS[key] = reserved - 1


def _reset_fix_outputs(pack_path: str | None = None,
                       request: gr.Request | None = None) -> tuple[str, str, str, None, Any, Any, str]:
    incoming = _fix_slot_key(pack_path)
    session = getattr(request, "session_hash", None)
    with _FIX_OUTPUT_LOCK:
        with _FIX_STATE_LOCK:
            if session:
                previous = _FIX_SESSION_PACKS.get(session)
                affected = previous if previous is not None else incoming
                if affected is not None:
                    key = (session, affected)
                    _FIX_GENERATIONS[key] = _FIX_GENERATIONS.get(key, 0) + 1
                if incoming:
                    _FIX_SESSION_PACKS[session] = incoming
                else:
                    _FIX_SESSION_PACKS.pop(session, None)
            elif incoming is None:
                for key in _FIX_GENERATIONS:
                    _FIX_GENERATIONS[key] += 1
            else:
                key = (None, incoming)
                _FIX_GENERATIONS[key] = _FIX_GENERATIONS.get(key, 0) + 1
    return ("{\"skipped\": true, \"reason\": \"no_pack\"}", "", "", None,
            gr.update(interactive=False), gr.update(interactive=False), "")


def apply_fix(game: str, pack_path: str | None, approval: ApprovalToken | None,
              previous_fix: str | dict | None = None, current_verdict: str = "",
              request: gr.Request | None = None):
    slot = _fix_slot_key(pack_path)
    session = getattr(request, "session_hash", None)
    generation = _fix_generation(slot, session)

    def stale_result():
        return (gr.skip(),) * 7

    def is_stale() -> bool:
        return _fix_generation(slot, session) != generation

    def commit(result):
        with _FIX_OUTPUT_LOCK:
            return stale_result() if is_stale() else result

    previous = _fix_payload(previous_fix)
    if previous is not None and pack_path:
        pack, pack_bytes, error = _read_fix_pack(pack_path, game)
        if not error:
            previous = _matching_fix_payload(previous, _fix_approval_context(game, pack, pack_bytes))
        else:
            previous = None
    preserved = json.dumps(previous, ensure_ascii=False, indent=2) if previous is not None else "{}"
    if is_stale():
        return commit(stale_result())
    if not isinstance(approval, ApprovalToken):
        return commit(("❌ 没有待审批补丁。", preserved, "",
                       gr.update(interactive=False), gr.update(interactive=False), None, current_verdict))
    history = _fix_history(previous)
    try:
        approved = consume_approval(approval, "approve")
    except ValueError:
        return commit(("❌ 补丁令牌状态不允许审批。", preserved, "",
                       gr.update(interactive=False), gr.update(interactive=False), approval, current_verdict))
    with _FIX_OUTPUT_LOCK:
        if is_stale():
            return commit(stale_result())
        reserved = _reserve_fix_attempt(_fix_attempt_key({
            "pack_id": approved.pack_id,
            "pack_sha256": approved.pack_sha256,
            "source_digest": approved.source_digest,
        }, session))
    if reserved is None:
        return commit(("本轮修复已达到 3 次尝试上限；请开始新的分析后再修复。", preserved,
                       "### 审批未执行", gr.update(interactive=False), gr.update(interactive=False),
                       approved, current_verdict))
    fixed, payload = do_fix(game, pack_path, approved)
    data = json.loads(payload)
    data.update({
        "pack_id": approved.pack_id,
        "pack_sha256": approved.pack_sha256,
        "source_digest": approved.source_digest,
    })
    _emit_run_event(_run_id_for_pack(pack_path), "fix_applied",
                    _event_message({"type": "fix_applied", "ok": bool(data.get("ok"))}),
                    {"ok": bool(data.get("ok"))})
    skipped = bool(data.get("skipped"))
    counts_as_attempt = skipped and bool(data.get("counts_as_attempt"))
    if skipped and not counts_as_attempt:
        _rollback_fix_attempt(_fix_attempt_key(data, session), reserved)
    with _FIX_OUTPUT_LOCK:
        if is_stale():
            return commit(stale_result())
        attempt = max(len(history) + 1, reserved)
        if skipped:
            if counts_as_attempt:
                data["attempt"] = attempt
                if history:
                    data["history"] = history
                    fixed = _render_fix_history(history) + "\n\n" + fixed
                fixed = f"## 第 {attempt} 次执行失败\n\n" + fixed
                status = f"第 {attempt} 次补丁执行失败（已计次）"
                verdict = _verdict_after_fix(fixed, data, current_verdict)
                payload = json.dumps(data, ensure_ascii=False, indent=2)
            else:
                payload = preserved
                status = "本次未执行，未消耗尝试次数"
                verdict = current_verdict
        else:
            if history:
                fixed = _render_fix_history(history) + "\n\n" + fixed.replace(
                    "## 修复结果", f"## 第 {attempt} 次修复结果", 1)
                data["history"] = history
                data["attempt"] = attempt
            status = f"第 {attempt} 次补丁已批准并执行"
            verdict = _verdict_after_fix(fixed, data, current_verdict)
            payload = json.dumps(data, ensure_ascii=False, indent=2)
        if is_stale():
            return commit(stale_result())
        return (fixed, payload, f"### {status}", gr.update(interactive=False),
                gr.update(interactive=False), approved, verdict)


def reject_fix(approval: ApprovalToken | None, pack_path: str | None = None,
               request: gr.Request | None = None):
    slot = _fix_slot_key(pack_path)
    session = getattr(request, "session_hash", None)
    generation = _fix_generation(slot, session)

    def commit(result):
        with _FIX_OUTPUT_LOCK:
            return (gr.skip(),) * 4 if _fix_generation(slot, session) != generation else result

    if not isinstance(approval, ApprovalToken):
        return commit(("### 补丁已拒绝", None,
                        gr.update(interactive=False), gr.update(interactive=False)))
    try:
        rejected = consume_approval(approval, "reject")
    except ValueError:
        return commit(("### 补丁令牌状态不允许拒绝", approval,
                        gr.update(interactive=False), gr.update(interactive=False)))
    _emit_run_event(_run_id_for_pack(pack_path), "fix_rejected",
                    _event_message({"type": "fix_rejected"}), {})
    return commit(("### 补丁已拒绝", rejected,
                    gr.update(interactive=False), gr.update(interactive=False)))


def _verdict_after_fix(fix_md: str, fix_json: str | dict, current_verdict: str) -> str:
    data = json.loads(fix_json) if isinstance(fix_json, str) else fix_json
    if not data or (data.get("skipped") and not data.get("counts_as_attempt")):
        return current_verdict
    before = (data.get("defect_before") or {}).get("kind")
    after = (data.get("defect_after") or {}).get("kind")
    regression = data.get("regression") or {}
    if data.get("ok"):
        return (
            "## 本局结论：**红转绿** ✅\n\n"
            "> 💡 **人话版**：补丁已通过原判据与回归种子复核，右栏结论同步转为通过。\n\n"
            f"- 修复前判据：`{before}`\n"
            f"- 修复后判据：`{after or '不再开火'}`\n"
            f"- 回归种子：`{regression.get('seeds', '未知')}`\n\n"
            "完整 diff 与逐项回归读数见「修复补丁」页。"
        )
    if data.get("skipped"):
        reason = data.get("error_code") or data.get("reason") or "未执行"
        after_text = f"执行失败：{reason}"
    elif data.get("defect_check") == "inconclusive":
        after_text = f"不可判定：{data.get('defect_check_reason') or '原因未记录'}"
    elif data.get("defect_check") == "clear" and not after:
        after_text = "原缺陷不再开火，但回归未通过"
    else:
        after_text = after or ("未产生有效补丁" if not data.get("patch") else "不再开火")
    return (
        "## 本局结论：**修复未通过** 🔴\n\n"
        "> 💡 **人话版**：这次补丁没有同时通过原判据与回归复核，不能把结论改成成功。\n\n"
        f"- 修复前判据：`{before}`\n"
        f"- 修复后判据：`{after_text}`\n\n"
        "请查看「修复补丁」页的失败原因后再试。"
    )


# ── 视觉系统：深色智能体控制台（借鉴 Claude / Qoder / DeepSeek 的控制台语言）──
# 色板取自"深夜调试终端"：深海军蓝底 + 电蓝主色 + 紫罗兰次色 + 琥珀警示 + 绿成功 + 红危险。
_CSS = """
:root{
  --pt-bg:#0b0e14; --pt-surface:#12161f; --pt-surface2:#171c28; --pt-border:#242c3d;
  --pt-text:#e7eaf2; --pt-muted:#8f97ab; --pt-accent:#818cf8; --pt-accent2:#a78bfa;
  --pt-ok:#4ade80; --pt-warn:#fbbf24; --pt-danger:#f87171; --pt-cyan:#818cf8;
  color-scheme:dark; accent-color:var(--pt-accent);
}
.gradio-container{max-width:1480px!important;margin:0 auto!important;padding:20px 26px 40px!important;
  background:var(--pt-bg)!important;font-family:system-ui,-apple-system,'Segoe UI',sans-serif!important;color:var(--pt-text)!important;}
.gradio-container::before{content:"";position:fixed;inset:0;pointer-events:none;z-index:0;
  background:radial-gradient(900px 420px at 12% -8%,rgba(79,140,255,.14),transparent 60%),
             radial-gradient(800px 400px at 88% -10%,rgba(139,123,255,.12),transparent 60%),
             radial-gradient(700px 500px at 50% 110%,rgba(34,211,238,.06),transparent 60%);}
.gradio-container>*{position:relative;z-index:1;}
footer{display:none!important;}
/* header */
.pt-header{display:flex;align-items:center;gap:16px;padding:18px 22px;margin-bottom:14px;
  background:linear-gradient(120deg,#141a29,#10141d 55%,#131a2b);border:1px solid var(--pt-border);
  border-radius:16px;box-shadow:0 8px 30px rgba(0,0,0,.35);}
.pt-logo{width:46px;height:46px;flex:0 0 auto;border-radius:12px;display:grid;place-items:center;
  background:linear-gradient(135deg,var(--pt-accent),var(--pt-accent2));box-shadow:0 0 22px rgba(79,140,255,.45);}
.pt-name{font-size:22px;font-weight:800;letter-spacing:.2px;color:#fff;}
.pt-name em{font-style:normal;color:var(--pt-cyan);}
.pt-tag{font-size:12.5px;color:var(--pt-muted);margin-top:2px;}
.pt-badges{margin-left:auto;display:flex;gap:8px;}
.pt-badge{font:600 11px/1 ui-monospace,'Cascadia Code',Consolas,monospace;color:var(--pt-cyan);border:1px solid rgba(34,211,238,.35);
  background:rgba(34,211,238,.08);padding:6px 10px;border-radius:999px;}
.pt-badge.v{color:var(--pt-accent2);border-color:rgba(139,123,255,.35);background:rgba(139,123,255,.08);}
/* status banner */
.status-banner{border:1px solid var(--pt-border);border-left:3px solid var(--pt-ok);border-radius:12px;
  background:var(--pt-surface)!important;padding:10px 16px!important;margin-bottom:14px!important;}
.status-banner.warn{border-left-color:var(--pt-warn);}
.status-banner .prose,.status-banner p{font-size:13px!important;color:var(--pt-muted)!important;}
/* layout */
.console{gap:16px!important;align-items:stretch!important;}
/* agent 三栏：左输入/场景、中对话核心、右工具/产出 */
.agent-console{align-items:stretch!important;flex-wrap:nowrap!important;}
.rail-left{flex:0 0 280px!important;min-width:0!important;max-width:300px!important;}
.rail-right{flex:0 0 340px!important;min-width:0!important;max-width:360px!important;}
.chat-core{flex:1 1 0!important;min-width:0!important;}
.rail-right .stage{padding:10px!important;}
.rail-right .stage iframe{width:100%!important;height:240px!important;}
.rail-right .status-banner{margin-bottom:10px!important;}
.rail{background:var(--pt-surface)!important;border:1px solid var(--pt-border)!important;border-radius:16px!important;
  padding:18px!important;gap:12px!important;box-shadow:0 8px 26px rgba(0,0,0,.3);}
.rail-title{font:700 11px/1 ui-monospace,'Cascadia Code',Consolas,monospace;letter-spacing:.18em;color:var(--pt-muted);
  text-transform:uppercase;margin-bottom:4px;display:flex;align-items:center;gap:8px;}
.rail-title::after{content:"";flex:1;height:1px;background:var(--pt-border);}
.rail .block{background:transparent!important;border:none!important;box-shadow:none!important;padding:0!important;}
.rail label span,.rail .label{color:var(--pt-muted)!important;font-size:12px!important;font-weight:600!important;}
.rail input,.rail select,.rail .wrap-inner{background:var(--pt-surface2)!important;border:1px solid var(--pt-border)!important;
  color:var(--pt-text)!important;border-radius:10px!important;}
.rail input:focus,.rail select:focus{border-color:var(--pt-accent)!important;box-shadow:0 0 0 3px rgba(79,140,255,.18)!important;}
/* step buttons */
.step-btn{border-radius:12px!important;font-weight:700!important;font-size:14px!important;padding:12px 16px!important;
  border:1px solid var(--pt-border)!important;background:var(--pt-surface2)!important;color:var(--pt-text)!important;
  transition:transform .12s ease,box-shadow .12s ease,border-color .12s ease!important;text-align:left!important;}
.step-btn:hover{transform:translateY(-1px);border-color:var(--pt-accent)!important;box-shadow:0 6px 18px rgba(79,140,255,.25)!important;}
.step-1{background:linear-gradient(120deg,var(--pt-accent),#3b6fe0)!important;border:none!important;color:#fff!important;
  box-shadow:0 6px 20px rgba(79,140,255,.35)!important;}
.step-2{border-color:rgba(34,211,238,.4)!important;color:var(--pt-cyan)!important;}
.step-3{border-color:rgba(139,123,255,.4)!important;color:var(--pt-accent2)!important;}
/* stage + panels */
.stage-col{gap:14px!important;}
.stage{background:var(--pt-surface)!important;border:1px solid var(--pt-border)!important;border-radius:16px!important;
  padding:14px!important;box-shadow:0 8px 26px rgba(0,0,0,.3);}
.stage iframe{border:1px solid var(--pt-border)!important;border-radius:12px!important;background:#0d1119!important;}
.panel{background:var(--pt-surface)!important;border:1px solid var(--pt-border)!important;border-radius:14px!important;
  padding:14px 18px!important;box-shadow:0 6px 20px rgba(0,0,0,.25);}
.panel .prose h2{font-size:16px!important;color:#fff!important;border-bottom:1px solid var(--pt-border);padding-bottom:8px;}
.panel .prose,.panel p,.panel li{color:var(--pt-text)!important;font-size:13.5px!important;}
.panel code,.prose code{font-family:ui-monospace,'Cascadia Code',Consolas,monospace!important;background:var(--pt-surface2)!important;
  color:var(--pt-cyan)!important;border:1px solid var(--pt-border);border-radius:6px;padding:1px 6px;font-size:12px!important;}
.prose table{border-collapse:collapse!important;width:100%;}
.prose th{background:var(--pt-surface2)!important;color:var(--pt-muted)!important;font:600 12px ui-monospace,'Cascadia Code',Consolas,monospace!important;
  border:1px solid var(--pt-border)!important;padding:7px 10px!important;text-align:left;}
.prose td{border:1px solid var(--pt-border)!important;padding:7px 10px!important;color:var(--pt-text)!important;font-size:12.5px!important;}
.prose pre{background:var(--pt-surface2)!important;border:1px solid var(--pt-border)!important;border-radius:10px!important;}
.prose pre code{color:var(--pt-text)!important;border:none;background:transparent!important;}
/* tabs */
.console-tabs .tab-nav{border-bottom:1px solid var(--pt-border)!important;gap:4px!important;margin-bottom:14px!important;}
.console-tabs .tab-nav button{background:transparent!important;border:none!important;border-bottom:2px solid transparent!important;
  color:var(--pt-muted)!important;font-weight:600!important;font-size:13.5px!important;padding:10px 16px!important;border-radius:0!important;}
.console-tabs .tab-nav button.selected{color:var(--pt-cyan)!important;border-bottom-color:var(--pt-cyan)!important;
  background:linear-gradient(180deg,transparent,rgba(34,211,238,.07))!important;}
.tabitem{background:transparent!important;border:none!important;padding:0!important;}
/* textareas / json */
textarea,.code-json{background:var(--pt-surface2)!important;border:1px solid var(--pt-border)!important;color:var(--pt-text)!important;
  border-radius:10px!important;font-family:ui-monospace,'Cascadia Code',Consolas,monospace!important;font-size:12.5px!important;}
/* scrollbars */
*::-webkit-scrollbar{width:10px;height:10px;}
*::-webkit-scrollbar-track{background:var(--pt-bg);}
*::-webkit-scrollbar-thumb{background:var(--pt-border);border-radius:8px;border:2px solid var(--pt-bg);}
*::-webkit-scrollbar-thumb:hover{background:var(--pt-accent);}
.evidence{margin-top:16px!important;}
/* 窄屏封存证据宽表在 prose 容器内横滚（表格保持 table 布局），不撑破页面。 */
.evidence .prose{overflow-x:auto;}
/* 窄屏：约束容器/列的 min-content，宽内容内部横滚或纵排，页面不横向溢出。 */
@media (min-width:1024px) and (max-width:1200px){
  .agent-console{gap:12px!important;}
  .rail-left{flex-basis:240px!important;}
  .rail-right{flex-basis:300px!important;}
  .rail{padding:14px!important;}
}
@media (max-width:1023px){
  .wrap,.contain,.column,.rail,.stage-col,.block,.form{min-width:0!important;}
  /* 滚动容器切断 min-content 向上传播，外壳（fit-content）才肯缩到视口宽。 */
  .prose{overflow-x:auto!important;}
  /* 宽表在面板内自适应换行，不横向裁切末列 */
  .evidence table{width:100%!important;min-width:0!important;table-layout:fixed!important;}
  .evidence td,.evidence th{word-break:normal!important;overflow-wrap:anywhere!important;white-space:normal!important;}
  .console{flex-direction:column!important;}
  .rail,.stage-col{width:100%!important;flex:0 0 auto!important;}
  .chat-core{width:100%!important;flex:0 0 auto!important;order:-1;}
  .rail-left,.rail-right{max-width:100%!important;min-width:0!important;}
  .pt-header{flex-wrap:wrap!important;gap:10px!important;}
  .pt-badges{margin-left:0!important;flex-wrap:wrap!important;}
  .pt-hero{flex-wrap:wrap!important;}
  .pt-guide-steps{flex-direction:column!important;}
  .pt-gstep{min-width:0!important;width:100%!important;}
  .rail input,.rail select,.rail .wrap-inner{min-width:0!important;max-width:100%!important;}
  .console-tabs .tab-nav{flex-wrap:wrap!important;}
}
.pt-footer{margin-top:22px;text-align:center;color:var(--pt-muted);font:500 12px ui-monospace,'Cascadia Code',Consolas,monospace;}
/* 强制深色：Gradio 残留浅色的标签 pill / 文件组件 / 上传区 */
.label,label>span,.block-label,.file-preview label,.upload-container .label{background:transparent!important;color:var(--pt-muted)!important;border:none!important;}
[class*="label"]{background:transparent!important;background-color:transparent!important;background-image:none!important;color:var(--pt-muted)!important;border:none!important;box-shadow:none!important;}
[class*="label"] *{color:var(--pt-muted)!important;background:transparent!important;}
.block-label,.gradio-container label>span,span[data-testid="block-label"],.form .label{
  background:transparent!important;background-color:transparent!important;background-image:none!important;
  color:var(--pt-muted)!important;border:none!important;box-shadow:none!important;padding:0!important;}
.file-preview,.file-preview table,.file-preview td,.file-preview tr,.file-preview tbody,.upload-container,.file-upload{background:var(--pt-surface2)!important;color:var(--pt-text)!important;border-color:var(--pt-border)!important;}
.file-preview a,.file-name,.file-preview .file-name{color:var(--pt-cyan)!important;}
.file-preview .file-size,.file-preview td{color:var(--pt-muted)!important;}
.file-preview svg,.upload-container svg{fill:var(--pt-muted)!important;color:var(--pt-muted)!important;}
.selected,.tab-nav button.selected{color:var(--pt-cyan)!important;}
/* empty-state pipeline */
.pt-empty{padding:26px 22px;display:flex;flex-direction:column;gap:18px;min-height:340px;justify-content:center;}
.pt-empty-title{font-size:18px;font-weight:800;color:#fff;text-align:center;}
.pt-steps{display:grid;grid-template-columns:repeat(3,1fr);gap:8px;}
.pt-step{min-width:0;background:var(--pt-surface2);border:1px solid var(--pt-border);border-radius:12px;
  padding:12px 12px;display:flex;flex-direction:column;gap:5px;transition:border-color .15s,transform .15s;}
.pt-step:hover{border-color:var(--pt-accent);transform:translateY(-2px);}
.pt-step-n{font:700 11px ui-monospace,monospace;color:var(--pt-cyan);border:1px solid rgba(34,211,238,.35);
  width:20px;height:20px;border-radius:6px;display:grid;place-items:center;}
.pt-step-t{font-weight:700;color:var(--pt-text);font-size:14px;}
.pt-step-d{color:var(--pt-muted);font-size:11.5px;}
.pt-step-arrow{display:none;}
@media (max-width:640px){.pt-steps{grid-template-columns:repeat(2,1fr);}}
.pt-empty-hint{color:var(--pt-muted);font-size:13px;}
.pt-empty-hint b{color:var(--pt-accent);}
/* hero：利益先行的白话开场（借鉴研伴 Hero） */
.pt-hero{display:flex;gap:20px;align-items:center;padding:22px 24px;margin-bottom:14px;
  background:linear-gradient(120deg,rgba(79,140,255,.13),rgba(139,123,255,.09) 58%,rgba(34,211,238,.06));
  border:1px solid var(--pt-border);border-radius:18px;box-shadow:0 8px 30px rgba(0,0,0,.3);}
.pt-mascot{flex:0 0 auto;width:88px;height:88px;display:grid;place-items:center;
  background:radial-gradient(circle at 50% 38%,rgba(79,140,255,.28),rgba(18,22,31,.55));
  border:1px solid var(--pt-border);border-radius:22px;}
.pt-hero-body{min-width:0;}
.pt-hero-title{font-size:25px;font-weight:800;line-height:1.32;color:#fff;}
.pt-hero-title em{font-style:normal;color:var(--pt-cyan);}
.pt-hero-sub{margin-top:8px;font-size:14px;line-height:1.75;color:var(--pt-muted);max-width:820px;}
.pt-hero-sub b{color:var(--pt-cyan);font-weight:700;}
.pt-hero-chips{display:flex;flex-wrap:wrap;gap:8px;margin-top:13px;}
.pt-chip{font-size:12.5px;color:var(--pt-text);background:var(--pt-surface2);border:1px solid var(--pt-border);
  padding:6px 12px;border-radius:999px;}
/* 三步上手引导 */
.pt-guide{margin-bottom:14px;padding:16px 20px;background:var(--pt-surface)!important;border:1px solid var(--pt-border);border-radius:16px;}
.pt-guide-title{font:700 12px ui-monospace,'Cascadia Code',Consolas,monospace;letter-spacing:.16em;color:var(--pt-cyan);
  text-transform:uppercase;margin-bottom:12px;}
.pt-guide-steps{display:flex;gap:12px;flex-wrap:wrap;}
.pt-gstep{flex:1;min-width:230px;display:flex;gap:12px;align-items:flex-start;background:var(--pt-surface2);
  border:1px solid var(--pt-border);border-radius:12px;padding:12px 14px;transition:border-color .15s,transform .15s;}
.pt-gstep:hover{border-color:var(--pt-accent);transform:translateY(-2px);}
.pt-gn{flex:0 0 auto;width:26px;height:26px;border-radius:8px;display:grid;place-items:center;font-weight:800;font-size:13px;color:#fff;
  background:linear-gradient(135deg,var(--pt-accent),var(--pt-accent2));}
.pt-gstep b{display:block;color:var(--pt-text);font-size:13.5px;margin-bottom:3px;}
.pt-gstep span{color:var(--pt-muted);font-size:12px;line-height:1.55;}
/* 一键演示预设 */
.preset-btn{border-radius:10px!important;font-size:12.5px!important;font-weight:600!important;text-align:left!important;
  padding:9px 12px!important;border:1px dashed rgba(34,211,238,.4)!important;background:rgba(34,211,238,.06)!important;
  color:var(--pt-text)!important;transition:border-color .12s,background .12s,transform .12s!important;}
.preset-btn:hover{border-color:var(--pt-cyan)!important;background:rgba(34,211,238,.14)!important;transform:translateY(-1px);}
.preset-hint,.preset-hint p{font-size:12px!important;color:var(--pt-muted)!important;line-height:1.6!important;}
.preset-hint b{color:var(--pt-cyan)!important;}
.rail .info{color:var(--pt-muted)!important;font-size:11px!important;line-height:1.5!important;opacity:.9;}
/* 空态吉祥物 + 引导语 */
.pt-empty-mascot{display:flex;justify-content:center;margin-bottom:2px;}
.pt-empty-lead{color:var(--pt-text);font-size:14px;line-height:1.75;text-align:center;max-width:660px;margin:0 auto;}
/* motion */
@keyframes pt-rise{from{opacity:0;transform:translateY(14px)}to{opacity:1;transform:none}}
@keyframes pt-drift{0%{transform:translate3d(0,0,0) scale(1)}50%{transform:translate3d(2%,1%,0) scale(1.05)}100%{transform:translate3d(0,0,0) scale(1)}}
@keyframes pt-pulse{0%,100%{box-shadow:0 0 18px rgba(79,140,255,.40)}50%{box-shadow:0 0 30px rgba(34,211,238,.65)}}
@keyframes pt-blink{0%,100%{opacity:1}50%{opacity:.35}}
.gradio-container::before{animation:pt-drift 26s ease-in-out infinite;}
.pt-header{animation:pt-rise .5s ease both;}
.pt-hero{animation:pt-rise .5s .05s ease both;}
.pt-guide{animation:pt-rise .5s .1s ease both;}
.status-banner{animation:pt-rise .5s .08s ease both;}
.rail{animation:pt-rise .55s .14s ease both;}
.stage-col{animation:pt-rise .55s .2s ease both;}
.console-tabs{animation:pt-rise .55s .26s ease both;}
.evidence{animation:pt-rise .6s .32s ease both;}
.pt-logo{animation:pt-pulse 3.2s ease-in-out infinite;}
.pt-badge::before{content:"";display:inline-block;width:6px;height:6px;border-radius:50%;background:var(--pt-ok);
  margin-right:6px;animation:pt-blink 2s ease-in-out infinite;}
.step-btn:active{transform:translateY(0) scale(.985);}
.panel{transition:border-color .15s ease,box-shadow .15s ease;}
.panel:hover{border-color:#33405a!important;box-shadow:0 8px 26px rgba(0,0,0,.4)!important;}
@media (prefers-reduced-motion: reduce){
  .gradio-container::before,.pt-logo,.pt-badge::before{animation:none!important;}
  .pt-header,.pt-hero,.pt-guide,.status-banner,.rail,.stage-col,.console-tabs,.evidence{animation:none!important;}
}
/* 键盘焦点环：交互舒适度与可访问性 */
button:focus-visible,.step-btn:focus-visible,.preset-btn:focus-visible,.console-tabs .tab-nav button:focus-visible,
a:focus-visible,input:focus-visible,select:focus-visible,textarea:focus-visible,[role="button"]:focus-visible{
  outline:2px solid var(--pt-cyan)!important;outline-offset:2px!important;}
::selection{background:rgba(79,140,255,.35);color:#fff;}
/* 打印面：浅色可读报告，隐藏交互 chrome，去动画/阴影 */
@media print{
  :root{--pt-bg:#fff!important;--pt-surface:#fff!important;--pt-surface2:#f5f5f5!important;--pt-border:#bbb!important;--pt-text:#111!important;--pt-muted:#444!important;}
  html,body{background:#fff!important;}
  .gradio-container::before{display:none!important;}
  .rail,.console-tabs,.step-btn,.preset-btn,.pt-badges,.pt-hero-chips,iframe,footer,.pt-empty,.pt-guide,.preset-hint,textarea,.code-json,#chat-input,.chat-send{display:none!important;}
  .pt-header,.pt-hero,.status-banner,.stage,.panel{animation:none!important;box-shadow:none!important;}
  .pt-name,.pt-hero-title,.pt-empty-title,.panel .prose h2{color:#111!important;}
  .panel code,.prose code{background:#f2f2f2!important;color:#000!important;border-color:#ccc!important;}
  .prose th{background:#eee!important;color:#333!important;}
  *{animation:none!important;transition:none!important;}
}
"""

_WORKBENCH_CSS = """
:root{color-scheme:light!important;--pt-bg:#f7f7f8;--pt-surface:#ffffff;--pt-surface2:#f9fafb;
  --pt-border:#e5e7eb;--pt-text:#18181b;--pt-muted:#6b7280;--pt-accent:#5b5bd6;
  --pt-ok:#16a34a;--pt-warn:#d97706;--pt-danger:#dc2626;--pt-cyan:#5b5bd6;}
:root[data-pt-theme="dark"]{color-scheme:dark!important;--pt-bg:#0f1115;--pt-surface:#15181d;
  --pt-surface2:#191d23;--pt-border:#23272e;--pt-text:#e6e8eb;--pt-muted:#8a9099;
  --pt-accent:#818cf8;--pt-ok:#4ade80;--pt-warn:#fbbf24;--pt-danger:#f87171;--pt-cyan:#818cf8;}
.gradio-container{max-width:1440px!important;padding:12px!important;background:var(--pt-bg)!important;
  color:var(--pt-text)!important;font-family:system-ui,-apple-system,"Segoe UI","Microsoft YaHei",sans-serif!important;}
.gradio-container::before{display:none!important;}
footer{display:none!important;}
.pt-topbar{display:flex;align-items:center;gap:10px;padding:8px 12px;margin-bottom:10px;
  width:100%!important;box-sizing:border-box!important;
  background:var(--pt-surface);border:1px solid var(--pt-border);border-radius:8px;}
.pt-mark{width:22px;height:22px;border-radius:6px;display:grid;place-items:center;background:var(--pt-accent);color:#fff;}
.pt-name{font-size:14px;font-weight:650;color:var(--pt-text);}
.pt-sub{font-size:var(--fs-caption);color:var(--pt-muted);border-left:1px solid var(--pt-border);padding-left:12px;}
.pt-spacer{flex:1;}
.pt-status{font-size:var(--fs-caption);color:var(--pt-muted);white-space:nowrap;}
.pt-appearance{font-size:var(--fs-caption);color:var(--pt-muted);display:inline-flex;gap:6px;align-items:center;white-space:nowrap;}
.pt-appearance select{appearance:auto;background:var(--pt-surface2);color:var(--pt-text);border:1px solid var(--pt-border);border-radius:6px;padding:4px 7px;font-size:var(--fs-caption);}
.agent-console{align-items:flex-start!important;flex-wrap:nowrap!important;gap:10px!important;}
.rail-left{flex:0 0 264px!important;max-width:264px!important;}
.rail-right{flex:0 0 336px!important;max-width:336px!important;}
.chat-core{flex:1 1 0!important;min-width:0!important;}
.rail{background:var(--pt-surface)!important;border:1px solid var(--pt-border)!important;border-radius:8px!important;
  padding:0!important;box-shadow:none!important;gap:0!important;overflow:hidden!important;}
.rail-title{font-size:var(--fs-caption)!important;letter-spacing:.08em!important;color:var(--pt-muted)!important;padding:12px 14px 8px!important;
  text-transform:uppercase!important;display:block!important;margin:0!important;}
.rail-title::after{display:none!important;}
.rail .block,.rail .form{background:transparent!important;border:0!important;box-shadow:none!important;padding:0 14px 10px!important;}
.rail label span,.rail .label{color:var(--pt-muted)!important;font-size:var(--fs-caption)!important;font-weight:500!important;}
.rail input,.rail select,.rail textarea,.rail .wrap-inner{background:var(--pt-surface2)!important;border:1px solid var(--pt-border)!important;
  color:var(--pt-text)!important;border-radius:6px!important;font-size:var(--fs-secondary)!important;box-shadow:none!important;}
.rail input:focus,.rail select:focus,.rail textarea:focus{border-color:var(--pt-accent)!important;box-shadow:0 0 0 2px rgba(91,91,214,.18)!important;}
.step-btn{border-radius:6px!important;font-weight:600!important;font-size:var(--fs-control)!important;padding:8px 12px!important;
  border:1px solid var(--pt-border)!important;background:var(--pt-surface2)!important;color:var(--pt-text)!important;text-align:left!important;box-shadow:none!important;}
.step-btn:hover{transform:none!important;border-color:var(--pt-accent)!important;box-shadow:none!important;}
.step-1{background:var(--pt-accent)!important;color:#fff!important;border-color:var(--pt-accent)!important;}
.step-2,.step-3{background:transparent!important;color:var(--pt-text)!important;border-color:var(--pt-border)!important;}
.step-btn:disabled{opacity:.45!important;cursor:not-allowed!important;}
.stage-col{gap:10px!important;}
.chat-core .panel{background:var(--pt-surface)!important;border:1px solid var(--pt-border)!important;border-radius:8px!important;
  padding:0!important;box-shadow:none!important;}
.chat-core [role="log"]{background:var(--pt-surface)!important;}
.chat-core .message-row{font-size:var(--fs-chat)!important;line-height:var(--lh-body)!important;}
.chat-core .bubble{background:var(--pt-surface2)!important;border-color:var(--pt-border)!important;color:var(--pt-text)!important;}
#chat-input textarea{background:var(--pt-surface2)!important;border:1px solid var(--pt-border)!important;color:var(--pt-text)!important;
  border-radius:8px!important;font-size:var(--fs-chat)!important;}
.chat-send{background:var(--pt-accent)!important;color:#fff!important;border-radius:6px!important;font-weight:600!important;}
.stage{background:var(--pt-surface)!important;border:1px solid var(--pt-border)!important;border-radius:8px!important;padding:10px!important;box-shadow:none!important;}
.stage iframe{border:1px solid var(--pt-border)!important;border-radius:6px!important;background:var(--pt-surface2)!important;}
.panel{background:var(--pt-surface)!important;border:1px solid var(--pt-border)!important;border-radius:8px!important;padding:12px 14px!important;box-shadow:none!important;}
.panel .prose h2,.panel .prose h3{font-size:var(--fs-title)!important;color:var(--pt-text)!important;border-color:var(--pt-border)!important;}
.panel .prose,.panel p,.panel li{color:var(--pt-text)!important;font-size:var(--fs-body)!important;line-height:var(--lh-body)!important;}
.panel code,.prose code{background:var(--pt-surface2)!important;color:var(--pt-text)!important;border-color:var(--pt-border)!important;font-size:var(--fs-code)!important;}
.prose th{background:var(--pt-surface2)!important;color:var(--pt-muted)!important;border-color:var(--pt-border)!important;}
.prose td{border-color:var(--pt-border)!important;color:var(--pt-text)!important;}
.comparison{overflow-x:auto!important;}
.comparison table{width:100%;table-layout:fixed;border-collapse:collapse;font-size:var(--fs-table);}
.comparison th,.comparison td{padding:7px 6px;border-bottom:1px solid var(--pt-border);text-align:left;vertical-align:top;overflow-wrap:anywhere;}
.comparison th{color:var(--pt-muted);font-weight:600;}
.comparison td{color:var(--pt-text);}
.console-tabs .tab-nav{border-bottom:1px solid var(--pt-border)!important;gap:4px!important;margin-bottom:8px!important;}
.console-tabs .tab-nav button{color:var(--pt-muted)!important;border:none!important;border-bottom:2px solid transparent!important;
  background:transparent!important;font-size:var(--fs-tab)!important;padding:8px 12px!important;}
.console-tabs .tab-nav button.selected{color:var(--pt-text)!important;border-bottom-color:var(--pt-accent)!important;}
.tabitem{background:transparent!important;border:none!important;padding:0!important;}
.evidence{margin-top:10px!important;}
.evidence .prose{overflow-x:auto;}
.pt-footer{margin-top:10px!important;color:var(--pt-muted)!important;text-align:center!important;font-size:var(--fs-caption)!important;}
.pt-empty{padding:20px 14px!important;min-height:0!important;gap:10px!important;}
.pt-empty-title{font-size:var(--fs-title)!important;color:var(--pt-text)!important;text-align:left!important;}
.pt-empty-lead{color:var(--pt-muted)!important;font-size:var(--fs-secondary)!important;text-align:left!important;max-width:none!important;}
.pt-empty-mascot{display:none!important;}
.pt-step,.pt-step-arrow,.pt-empty-hint{display:none!important;}
.preset-btn{border-radius:6px!important;font-size:var(--fs-secondary)!important;font-weight:500!important;text-align:left!important;
  padding:6px 8px!important;border:1px solid var(--pt-border)!important;background:var(--pt-surface2)!important;color:var(--pt-text)!important;}
.preset-btn:hover{border-color:var(--pt-accent)!important;background:var(--pt-surface)!important;transform:none!important;}
.preset-hint,.preset-hint p{font-size:var(--fs-caption)!important;color:var(--pt-muted)!important;line-height:1.5!important;}
.rail .info{color:var(--pt-muted)!important;font-size:var(--fs-caption)!important;line-height:1.5!important;}
[class*="label"]{background:transparent!important;color:var(--pt-muted)!important;border:0!important;box-shadow:none!important;}
.file-preview,.file-preview table,.file-preview td,.file-preview tr,.file-preview tbody,.upload-container,.file-upload{
  background:var(--pt-surface2)!important;color:var(--pt-text)!important;border-color:var(--pt-border)!important;}
.file-preview a,.file-name,.file-preview .file-name{color:var(--pt-text)!important;}
.file-preview .file-size,.file-preview td{color:var(--pt-muted)!important;}
.file-preview svg,.upload-container svg{fill:var(--pt-muted)!important;color:var(--pt-muted)!important;}
textarea,.code-json{background:var(--pt-surface2)!important;border:1px solid var(--pt-border)!important;color:var(--pt-text)!important;border-radius:6px!important;}
*::-webkit-scrollbar-track{background:var(--pt-bg)!important;}
*::-webkit-scrollbar-thumb{background:var(--pt-border)!important;border-color:var(--pt-bg)!important;}
*::-webkit-scrollbar-thumb:hover{background:var(--pt-accent)!important;}
button:focus-visible,.step-btn:focus-visible,.preset-btn:focus-visible,.console-tabs .tab-nav button:focus-visible,
a:focus-visible,input:focus-visible,select:focus-visible,textarea:focus-visible,[role="button"]:focus-visible{
  outline:2px solid var(--pt-accent)!important;outline-offset:2px!important;}
@media (max-width:1023px){
  .agent-console{flex-direction:column!important;}
  .rail,.rail-left,.rail-right,.chat-core,.stage-col{width:100%!important;max-width:none!important;flex:0 0 auto!important;}
  .chat-core{order:-1;}
}
@media (max-width:640px){
  .step-btn{padding:12px 14px!important;}
  .preset-btn{padding:10px 10px!important;}
  .console-tabs .tab-nav button{padding:10px 12px!important;}
  .rail input,.rail select,.rail textarea{padding:10px 10px!important;}
}
@media print{
  html,body,.gradio-container{background:#fff!important;color:#111!important;}
  .pt-topbar,.rail,.console-tabs,.step-btn,.preset-btn,.pt-empty,textarea,.code-json,#chat-input,.chat-send,
  .pt-inspector-tabs,.pt-topactions,.pt-nav,.pt-sessions,.pt-new,
  .pt-composer,.pt-approval,.pt-progress,.pt-steps,.pt-artlist,.pt-frame,.pt-envwrap,.pt-settings,
  iframe,.file-preview,.upload-container{display:none!important;}
  .panel,.stage,.evidence{background:#fff!important;color:#111!important;border-color:#bbb!important;box-shadow:none!important;}
  .panel .prose,.panel p,.panel li,.prose td,.prose code{color:#111!important;}
  .panel .prose h2,.panel .prose h3{color:#111!important;}
  .panel code,.prose code{background:#f2f2f2!important;color:#000!important;}
  .prose th{background:#eee!important;color:#333!important;}
}
.pt-topactions{position:absolute!important;float:none!important;margin:0!important;
  top:16px!important;right:20px!important;width:max-content!important;
  align-self:flex-end!important;
  display:flex!important;flex-direction:row!important;align-items:center;gap:8px;z-index:5;}
.pt-topactions > *{width:auto!important;flex:0 0 auto!important;}
.pt-topactions .block{width:auto!important;margin:0!important;}
button.pt-topbtn{padding:7px 16px!important;font-size:13px!important;border-radius:8px!important;width:auto!important;min-width:0!important;flex:0 0 auto!important;height:34px!important;line-height:1!important;}
.pt-topbar{padding-right:210px!important;}
.pt-sidebar{background:var(--pt-surface2)!important;border-right:1px solid var(--pt-border)!important;}
.pt-new{width:100%!important;margin-bottom:8px!important;}
.pt-new button{width:100%!important;}
.pt-nav{display:flex;flex-direction:column;gap:2px;margin-bottom:8px;}
.pt-navbtn button{justify-content:flex-start!important;text-align:left!important;background:transparent!important;
  border:0!important;color:var(--pt-muted)!important;font-size:12.5px!important;padding:6px 8px!important;border-radius:6px!important;
  box-shadow:none!important;}
.pt-navbtn button:hover{background:var(--pt-surface)!important;color:var(--pt-text)!important;}
/* 目标观感：当前视图（工作台）导航选中浅靛蓝底+靛蓝字；最近会话首卡浅靛蓝高亮。 */
.pt-navrow:nth-child(1) .pt-navbtn button{background:color-mix(in srgb, var(--pt-accent) 10%, var(--pt-surface))!important;
  color:var(--pt-accent)!important;font-weight:600!important;}
.pt-sessions .pt-session:first-child{border-color:color-mix(in srgb, var(--pt-accent) 35%, var(--pt-border))!important;
  background:color-mix(in srgb, var(--pt-accent) 6%, var(--pt-surface))!important;}
.pt-sessions{display:flex;flex-direction:column;gap:6px;margin-bottom:10px;}
.pt-session{display:flex;gap:8px;align-items:flex-start;padding:6px 8px;border-radius:7px;
  background:var(--pt-surface)!important;border:1px solid var(--pt-border)!important;}
.pt-dot{width:7px;height:7px;border-radius:50%;background:var(--pt-accent)!important;margin-top:5px;flex:0 0 auto;}
.pt-session-name{font-size:12.5px;color:var(--pt-text)!important;font-weight:600;}
.pt-session-meta{font-size:11px;color:var(--pt-muted)!important;}
.pt-inspector-tabs .tab-nav{border-bottom:1px solid var(--pt-border)!important;}
.pt-inspector-tabs .tab-nav button{font-size:12.5px!important;color:var(--pt-muted)!important;}
.pt-inspector-tabs .tab-nav button.selected{color:var(--pt-text)!important;border-bottom:2px solid var(--pt-accent)!important;}
.chat-core .message-row.bot-row .message{background:var(--pt-surface)!important;
  border:1px solid var(--pt-border)!important;border-radius:10px!important;}
.pt-topbtn button:focus-visible,.pt-navbtn button:focus-visible,.pt-new button:focus-visible{
  outline:2px solid var(--pt-accent)!important;outline-offset:2px!important;}
.gradio-container .pt-topbtn button:focus-visible,.gradio-container .pt-navbtn button:focus-visible,
.gradio-container .pt-new button:focus-visible,.gradio-container .step-btn button:focus-visible{
  outline:2px solid var(--pt-accent)!important;outline-offset:2px!important;}
.gradio-container button:focus-visible,.gradio-container .chat-send:focus-visible,
.gradio-container .chat-send button:focus-visible,.gradio-container button.primary:focus-visible{
  outline:2px solid var(--pt-accent)!important;outline-offset:2px!important;}
@media (max-width:1023px){
  .pt-topbar{padding-right:0!important;}
  .pt-topbar .pt-sub,.pt-topbar .pt-status{display:none!important;}
  .pt-topactions{position:static!important;width:100%!important;justify-content:flex-end!important;
    margin:0 0 8px 0!important;}
}
/* 原型级卡片 / 指标瓦片 / LIVE 事件流 / 步骤条 / 产物列表 */
.chat-core .message-row.bot-row .message{background:var(--pt-surface)!important;
  border:1px solid var(--pt-border)!important;border-radius:10px!important;
  box-shadow:0 2px 8px rgba(20,22,30,.06)!important;padding:12px 14px!important;}
.chat-core .message-row.bot-row .message code{background:var(--pt-surface2)!important;
  border:1px solid var(--pt-border)!important;border-radius:5px!important;padding:1px 6px!important;
  font-family:ui-monospace,'Cascadia Code',Consolas,monospace!important;font-size:12px!important;
  word-break:break-all!important;overflow-wrap:anywhere!important;}
.chat-core .message-row.bot-row .message pre{background:var(--pt-surface2)!important;
  border:1px solid var(--pt-border)!important;border-radius:7px!important;padding:8px 10px!important;
  overflow-x:auto!important;max-width:100%!important;}
.evidence code,.evidence .prose code{word-break:break-all!important;overflow-wrap:anywhere!important;}
.evidence .prose td{max-width:none!important;}
.evidence table{width:100%!important;min-width:0!important;table-layout:fixed!important;}
.evidence td,.evidence th{word-break:normal!important;overflow-wrap:anywhere!important;white-space:normal!important;}
.pt-metrics{display:flex;gap:8px;margin:0 0 10px 0;}
.pt-metric{flex:1;background:var(--pt-surface)!important;border:1px solid var(--pt-border)!important;
  border-radius:8px!important;padding:8px 10px!important;text-align:left!important;}
.pt-metric b{display:block;font-size:18px!important;color:var(--pt-text)!important;line-height:1.2!important;}
.pt-metric span{font-size:var(--fs-caption)!important;color:var(--pt-muted)!important;}
.pt-live{background:var(--pt-surface)!important;border:1px solid var(--pt-border)!important;
  border-radius:8px!important;padding:8px 10px!important;margin-top:10px!important;}
.pt-live h4{margin:0 0 6px 0!important;font-size:12px!important;color:var(--pt-text)!important;}
.pt-live-badge{background:var(--pt-red,#b42318)!important;color:#fff!important;border-radius:4px!important;
  font-size:var(--fs-caption)!important;padding:1px 5px!important;margin-left:6px!important;}
.pt-live-row{display:flex;gap:8px;font-family:ui-monospace,'Cascadia Code',Consolas,monospace!important;
  font-size:var(--fs-caption)!important;color:var(--pt-muted)!important;padding:2px 0!important;}
.pt-live-t{color:var(--pt-faint,#9a9daa)!important;flex:0 0 auto;}
.pt-live-l{flex:0 0 34px;font-weight:700!important;}
.pt-live-info{color:var(--pt-blue,#175cd3)!important;}
.pt-live-pass{color:var(--pt-green,#16794a)!important;}
.pt-live-warn{color:var(--pt-amber,#9a5b00)!important;}
.pt-sessions .pt-session{cursor:default;}
#pt-search{margin-bottom:8px!important;}
#pt-search textarea,.pt-sidebar input{background:var(--pt-surface)!important;
  border:1px solid var(--pt-border)!important;border-radius:7px!important;font-size:var(--fs-secondary)!important;}
.pt-inspector .file-preview{border:1px solid var(--pt-border)!important;border-radius:8px!important;
  background:var(--pt-surface)!important;margin-bottom:6px!important;}
.pt-inspector .panel:has(.pt-approval-pending){border-color:var(--pt-amber,#9a5b00)!important;}
/* ── 原型齐套：模型 pill / 沙箱 footer / composer / 审批卡 / 进度 / 步骤 / 产物 / 失败帧 ── */
.pt-modelpill{display:inline-flex;align-items:center;gap:6px;padding:4px 9px;border:1px solid var(--pt-border);
  border-radius:7px;background:var(--pt-surface);color:var(--pt-text);font-size:var(--fs-caption);
  font-family:ui-monospace,'Cascadia Code',Consolas,monospace;white-space:nowrap;max-width:220px;overflow:hidden;text-overflow:ellipsis;}
@media screen{.pt-sidebar{display:flex!important;flex-direction:column!important;flex-wrap:nowrap!important;}}
.pt-envwrap{margin-top:auto!important;padding:10px 14px 4px!important;border-top:1px solid var(--pt-border);}
.pt-env{display:flex;align-items:flex-start;gap:8px;color:var(--pt-text);font-size:var(--fs-secondary);}
.pt-env small{display:block;color:var(--pt-muted);font-size:var(--fs-caption);
  white-space:nowrap;overflow:hidden;text-overflow:ellipsis;}
.pt-env .pt-dot{margin-top:4px;}
.pt-settings{width:100%!important;margin:0 14px 12px!important;width:calc(100% - 28px)!important;}
.pt-advanced{border:0!important;border-top:1px solid var(--pt-border)!important;border-radius:0!important;background:transparent!important;}
.pt-advanced .label-wrap,.pt-advanced .accordion-label{color:var(--pt-muted)!important;font-size:var(--fs-caption)!important;}
/* 首屏左栏干净：侧栏限高内滚，设置与高级组保持文档流（仍内滚可达）。 */
@media (min-width:1024px){
  .pt-sidebar{position:relative!important;min-height:0!important;overflow-y:auto!important;}
  .pt-advanced{position:static!important;}
}
.pt-dot.running{background:var(--pt-accent)!important;box-shadow:0 0 0 3px rgba(91,91,214,.15);}
.pt-dot.review{background:var(--pt-warn)!important;}
.pt-dot.done{background:var(--pt-ok)!important;}
.pt-dot.failed{background:var(--pt-danger)!important;}
.pt-dot.idle{background:var(--pt-muted)!important;}
/* composer 卡 */
.pt-composer{background:var(--pt-surface)!important;border:1px solid var(--pt-border)!important;
  border-radius:12px!important;padding:8px 10px!important;gap:6px!important;box-shadow:0 2px 8px rgba(20,22,30,.06)!important;}
.pt-composer:focus-within{border-color:var(--pt-accent)!important;}
.pt-composer #chat-input textarea{border:0!important;background:transparent!important;box-shadow:none!important;
  font-size:var(--fs-chat)!important;padding:4px 4px 0!important;min-height:44px!important;}
.pt-composer-bar{align-items:center!important;gap:8px!important;flex-wrap:nowrap!important;}
.pt-composer-chips{flex:0 1 auto!important;min-width:0!important;display:flex!important;gap:4px!important;
  overflow-x:auto!important;flex-wrap:nowrap!important;scrollbar-width:none;}
.pt-composer-chips::-webkit-scrollbar{display:none;}
.pt-composer-chips > .pt-chip{flex:0 0 auto!important;width:auto!important;min-width:0!important;}
.pt-composer-bar{position:relative!important;}
.pt-composer-chips{flex:0 0 auto!important;width:max-content!important;max-width:calc(100% - 250px)!important;}
.pt-composer-chips > *{flex:0 0 auto!important;width:max-content!important;min-width:0!important;}
.pt-modelabel{position:static!important;transform:none!important;margin:0!important;}
.pt-composer-bar > .block:has(.pt-modelabel){margin-left:auto!important;flex:0 0 auto!important;width:auto!important;}
.pt-composer .chat-send{margin-left:auto!important;}
.pt-chip{flex:0 0 auto!important;}
.pt-chip button{border:1px solid transparent!important;background:transparent!important;color:var(--pt-muted)!important;
  font-size:var(--fs-caption)!important;font-weight:500!important;padding:4px 8px!important;border-radius:6px!important;
  min-width:0!important;width:auto!important;box-shadow:none!important;white-space:nowrap!important;}
.pt-chip button:hover{border-color:var(--pt-border)!important;background:var(--pt-surface2)!important;color:var(--pt-text)!important;}
.pt-modelabel{color:var(--pt-muted);font-size:var(--fs-caption);white-space:nowrap;flex:0 0 auto;margin-left:auto!important;}
.pt-composer .chat-send{flex:0 0 auto!important;margin-left:0!important;}
.pt-composer .chat-send button{min-width:0!important;width:auto!important;padding:6px 26px 6px 14px!important;border-radius:7px!important;
  background:var(--pt-accent)!important;color:#fff!important;border-color:var(--pt-accent)!important;}
/* 审批卡（对话流） */
.pt-restore{flex:0 0 auto!important;align-self:flex-start!important;margin:0 0 8px!important;}
.pt-approval{background:var(--pt-surface)!important;border:1px solid var(--pt-border)!important;
  border-radius:10px!important;padding:12px 14px!important;gap:8px!important;box-shadow:0 2px 8px rgba(20,22,30,.06)!important;}
.pt-approval-summary,.pt-approval-summary p{font-size:var(--fs-secondary)!important;color:var(--pt-text)!important;}
.pt-approval-actions{justify-content:flex-end!important;gap:7px!important;flex-wrap:wrap!important;}
.pt-approval-actions > *{flex:0 0 auto!important;width:auto!important;}
.pt-approval-actions .step-btn{padding:6px 12px!important;font-size:var(--fs-control)!important;}
.pt-approval-actions button.primary{background:var(--pt-accent)!important;color:#fff!important;border-color:var(--pt-accent)!important;}
.pt-approval-view button{border:1px solid var(--pt-border)!important;background:var(--pt-surface)!important;
  color:var(--pt-text)!important;padding:6px 12px!important;border-radius:6px!important;font-size:var(--fs-control)!important;}
/* 进度头 */
.pt-progress{background:var(--pt-surface)!important;border:1px solid var(--pt-border)!important;
  border-radius:8px!important;padding:10px 12px!important;margin-bottom:8px!important;}
.pt-progress-head{display:flex;align-items:center;gap:8px;font-size:var(--fs-secondary);}
.pt-progress-head strong{color:var(--pt-text);font-weight:650;}
.pt-progress-head span:last-child{margin-left:auto;color:var(--pt-muted);font-size:var(--fs-caption);}
.pt-progress-bar{height:5px;margin-top:9px;border-radius:5px;background:var(--pt-surface2);overflow:hidden;}
.pt-progress-bar span{display:block;height:100%;border-radius:inherit;background:var(--pt-accent);transition:width .3s;}
/* 步骤清单（纵排，覆盖旧 empty-state 网格） */
.pt-steps{display:flex!important;flex-direction:column!important;gap:0!important;grid-template-columns:none!important;
  list-style:none;margin:0!important;padding:0!important;}
.pt-steps li{position:relative;display:flex;gap:10px;min-height:44px;padding:2px 0;}
.pt-steps li:not(:last-child)::before{content:"";position:absolute;top:24px;bottom:-2px;left:10px;width:1px;background:var(--pt-border);}
.pt-step-icon{width:21px;height:21px;flex:0 0 auto;display:grid;place-items:center;border:1px solid var(--pt-border);
  border-radius:50%;background:var(--pt-surface);color:var(--pt-muted);}
.pt-steps li.done .pt-step-icon{border-color:var(--pt-ok);background:var(--pt-surface2);color:var(--pt-ok);}
.pt-steps li.running .pt-step-icon{border-color:var(--pt-accent);color:var(--pt-accent);}
.pt-steps li strong{display:block;font-size:var(--fs-secondary);font-weight:620;color:var(--pt-text);}
.pt-steps li small{display:block;color:var(--pt-muted);font-size:var(--fs-caption);}
.pt-ic{width:13px;height:13px;fill:none;stroke:currentColor;stroke-width:2;stroke-linecap:round;stroke-linejoin:round;}
.pt-spin{animation:pt-rot 1.4s linear infinite;}
@keyframes pt-rot{to{transform:rotate(360deg)}}
/* 产物行 + 失败帧 */
.pt-artlist{display:flex;flex-direction:column;gap:5px;margin-bottom:8px;}
.pt-artrow{display:flex;align-items:center;gap:9px;padding:7px 9px;border:1px solid var(--pt-border);
  border-radius:8px;background:var(--pt-surface);min-width:0;}
.pt-articon{width:30px;height:34px;flex:0 0 auto;display:grid;place-items:center;border:1px solid var(--pt-border);
  border-radius:6px;background:var(--pt-surface2);color:var(--pt-accent);}
.pt-artmeta{min-width:0;flex:1;}
.pt-artmeta strong{display:block;font-size:var(--fs-secondary);font-weight:650;color:var(--pt-text);
  overflow:hidden;text-overflow:ellipsis;white-space:nowrap;}
.pt-artmeta small{display:block;color:var(--pt-muted);font-size:var(--fs-caption);}
.pt-artrow a{flex:0 0 auto;color:var(--pt-accent);font-size:var(--fs-caption);text-decoration:none;}
.pt-artrow a:hover{text-decoration:underline;}
.pt-frame{border:1px solid var(--pt-border);border-radius:9px;background:var(--pt-surface);overflow:hidden;margin-top:8px;}
.pt-frame-bar{padding:7px 10px;border-bottom:1px solid var(--pt-border);color:var(--pt-text);font-size:var(--fs-caption);}
.pt-frame img{display:block;width:100%;height:auto;background:var(--pt-surface2);}
.pt-frame-meta{display:flex;justify-content:space-between;gap:8px;padding:7px 10px;color:var(--pt-muted);
  font-size:var(--fs-caption);font-family:ui-monospace,'Cascadia Code',Consolas,monospace;}
/* 补丁差异视图 */
.pt-diffview .diff-view{margin:8px 0 0;padding:8px 0;overflow-x:auto;background:var(--pt-surface2);
  border:1px solid var(--pt-border);border-radius:7px;font-size:var(--fs-code);line-height:1.7;}
.diff-line{display:block;padding:0 10px;white-space:pre;}
.diff-line.add{color:var(--pt-ok);background:rgba(22,163,74,.10);}
.diff-line.del{color:var(--pt-danger);background:rgba(220,38,38,.10);}
.diff-line.meta{color:var(--pt-accent);}
@media (max-width:640px){
  .pt-composer-bar{flex-wrap:wrap!important;}
  .pt-composer-chips{order:2;width:100%!important;}
  .pt-modelabel{order:1;position:static!important;transform:none!important;}
  .pt-composer .chat-send{order:1;margin-left:auto!important;}
  .pt-approval-actions .step-btn,.pt-approval-view{flex:1!important;}
  .pt-modelpill{max-width:120px;}
}
@media (prefers-reduced-motion: reduce){.pt-spin{animation:none!important;}}
/* ── 聊天高层工具卡 / 会话头 / 用户气泡（观感基准：preview-agent-workbench-v2）── */
.chat-core .message-row.user-row{justify-content:flex-end!important;}
.chat-core .message-row.user-row .message{background:var(--pt-surface2)!important;
  border:1px solid var(--pt-border)!important;border-radius:12px 12px 3px 12px!important;
  max-width:78%!important;box-shadow:none!important;}
.pt-session-intro{padding:2px 0 12px;border-bottom:1px solid var(--pt-border);margin-bottom:10px;}
.pt-eyebrow{font:700 11px ui-monospace,'Cascadia Code',Consolas,monospace;letter-spacing:.12em;
  color:var(--pt-accent);margin-bottom:6px;}
.chat-core .panel .prose .pt-session-intro h2{font-size:19px!important;font-weight:720;
  color:var(--pt-text)!important;border:none!important;padding:0!important;margin:0 0 6px 0!important;}
.chat-core .panel .prose .pt-session-intro p{color:var(--pt-muted)!important;
  font-size:var(--fs-secondary)!important;margin:0!important;}
.pt-intro-chips{display:flex;flex-wrap:wrap;gap:6px;margin-top:10px;}
.pt-intro-chips .pt-chip{font-size:var(--fs-caption)!important;padding:3px 8px!important;
  border:1px solid var(--pt-border)!important;border-radius:6px!important;
  background:var(--pt-surface2)!important;color:var(--pt-muted)!important;}
.pt-msg-head{display:flex;align-items:center;gap:8px;margin:2px 0 8px;}
.pt-avatar{width:26px;height:26px;border-radius:8px;display:grid;place-items:center;
  background:var(--pt-accent);color:#fff;font-weight:750;font-size:13px;}
.pt-msg-head strong{font-size:12px;color:var(--pt-text);}
.pt-msg-head time{color:var(--pt-muted);font-size:var(--fs-caption);}
.pt-toolcard{display:flex;flex-direction:column;gap:7px;margin:10px 0;}
.pt-tool{border:1px solid var(--pt-border);border-radius:9px;background:var(--pt-surface);overflow:hidden;}
.pt-tool[open]{border-color:var(--pt-muted);}
.pt-tool summary{min-height:46px;display:flex;align-items:center;gap:10px;padding:7px 10px;
  list-style:none;cursor:pointer;}
.pt-tool summary::-webkit-details-marker{display:none;}
.pt-tool summary:hover{background:var(--pt-surface2);}
.pt-tool-ic{width:28px;height:28px;flex:0 0 auto;display:grid;place-items:center;border-radius:7px;
  background:var(--pt-surface2);border:1px solid var(--pt-border);color:var(--pt-accent);font-size:14px;}
.pt-tool-label{min-width:0;flex:1;}
.pt-tool-label strong{display:block;font-size:12.5px;font-weight:640;color:var(--pt-text);}
.pt-tool-label small{display:block;color:var(--pt-muted);font-size:var(--fs-caption);}
.pt-tool-state{margin-left:auto;display:inline-flex;align-items:center;gap:4px;font-size:11px;
  white-space:nowrap;color:var(--pt-ok);}
.pt-tool-state.running{color:var(--pt-accent);}
.pt-tool-state.pending{color:var(--pt-muted);}
.pt-tool-state.review{color:var(--pt-warn);}
.pt-tool-state.rejected{color:var(--pt-danger);}
.pt-duration{min-width:40px;text-align:right;color:var(--pt-muted);font-size:11px;
  font-family:ui-monospace,'Cascadia Code',Consolas,monospace;}
.pt-tool-detail{padding:0 12px 11px 48px;color:var(--pt-muted);font-size:12px;}
.chat-core .message-row.bot-row .message .pt-tool-detail code{display:block;margin-top:6px;
  padding:8px 10px!important;border-radius:6px!important;background:var(--pt-surface2)!important;
  border:1px solid var(--pt-border)!important;color:var(--pt-text)!important;
  font-family:ui-monospace,'Cascadia Code',Consolas,monospace!important;font-size:12px!important;
  overflow-wrap:anywhere!important;}
.pt-fold{margin-top:6px;}
.pt-fold summary{cursor:pointer;color:var(--pt-accent);font-size:11.5px;font-weight:600;}
.pt-fold-body{margin-top:4px;max-height:220px;overflow-y:auto;border:1px solid var(--pt-border);
  border-radius:6px;background:var(--pt-surface2);padding:6px 8px;}
.pt-fold-row{font-family:ui-monospace,'Cascadia Code',Consolas,monospace;font-size:11.5px;
  color:var(--pt-muted);padding:2px 0;}
.pt-finding{margin:10px 0;padding:12px 13px;border-radius:9px;
  border:1px solid color-mix(in srgb, var(--pt-warn) 35%, var(--pt-border));
  background:color-mix(in srgb, var(--pt-warn) 12%, var(--pt-surface));}
.pt-finding-head{display:flex;align-items:center;gap:8px;flex-wrap:wrap;}
.pt-sev{display:inline-flex;align-items:center;justify-content:center;min-width:25px;height:20px;
  padding:0 5px;border-radius:5px;background:color-mix(in srgb, var(--pt-warn) 22%, var(--pt-surface));
  color:var(--pt-warn);font-size:11px;font-weight:750;}
.pt-finding-head strong{font-size:12.5px;color:var(--pt-text);}
.pt-evidence-badge{margin-left:auto;display:inline-flex;gap:4px;color:var(--pt-ok);
  font-size:11px;white-space:nowrap;}
.chat-core .panel .prose .pt-finding p{margin:7px 0 0;color:var(--pt-text)!important;font-size:12px!important;}
.pt-code-ref{margin-top:9px;}
.chat-core .message-row.bot-row .message .pt-code-ref code{padding:3px 6px!important;border-radius:5px!important;
  background:var(--pt-surface)!important;border:1px solid var(--pt-border)!important;
  color:var(--pt-text)!important;font-size:11px!important;}
/* 侧栏导航计数 / 小图标 / kbd 提示（不引外部资源） */
.pt-navrow{align-items:center!important;gap:0!important;flex-wrap:nowrap!important;}
.pt-navrow .pt-navbtn{flex:1 1 auto!important;min-width:0!important;}
.pt-navcount-wrap{flex:0 0 auto!important;width:auto!important;padding:0 8px 0 0!important;}
.pt-navcount{font:600 11px ui-monospace,'Cascadia Code',Consolas,monospace;color:var(--pt-muted);}
.pt-navcount.alert{background:color-mix(in srgb, var(--pt-warn) 18%, var(--pt-surface));
  color:var(--pt-warn);border-radius:9px;padding:1px 6px;}
.pt-navrow:nth-child(1) .pt-navbtn::before{content:"▣";margin-right:7px;opacity:.85;}
.pt-navrow:nth-child(2) .pt-navbtn::before{content:"↺";margin-right:7px;opacity:.85;}
.pt-navrow:nth-child(3) .pt-navbtn::before{content:"▥";margin-right:7px;opacity:.85;}
.pt-navrow:nth-child(4) .pt-navbtn::before{content:"⌗";margin-right:7px;opacity:.85;}
.pt-settings::before{content:"⚙";margin-right:7px;opacity:.85;}
.pt-new{display:flex!important;align-items:center!important;}
.pt-new::after{content:"⌘N";margin-left:auto;
  font:600 11px ui-monospace,'Cascadia Code',Consolas,monospace;color:var(--pt-muted);
  border:1px solid var(--pt-border);border-radius:4px;padding:1px 5px;}
#pt-search{position:relative;}
#pt-search::after{content:"⌘K";position:absolute;right:8px;top:50%;transform:translateY(-50%);
  font:600 11px ui-monospace,'Cascadia Code',Consolas,monospace;color:var(--pt-muted);
  border:1px solid var(--pt-border);border-radius:4px;padding:1px 5px;pointer-events:none;}
#pt-search textarea{padding-right:44px!important;}
/* ── Agent 工作台视觉升级：侧栏紧凑导航 / 搜索前置 / 运行页签紧凑提示 ── */
.pt-new{margin:12px 12px 8px!important;width:calc(100% - 24px)!important;justify-content:flex-start!important;
  background:var(--pt-surface2)!important;border:1px solid var(--pt-border)!important;border-radius:8px!important;
  padding:8px 10px!important;font-size:13px!important;font-weight:600!important;color:var(--pt-text)!important;}
.pt-new::before{content:"+";margin-right:8px;font-size:15px;line-height:1;color:var(--pt-accent);}
#pt-search{margin:0 12px 8px!important;width:calc(100% - 24px)!important;}
.pt-nav{padding:0 8px!important;gap:2px!important;flex-wrap:nowrap!important;}
.pt-nav .block,.pt-nav .form{padding:0!important;}
.pt-navrow{margin:0!important;}
.pt-navbtn{justify-content:flex-start!important;text-align:left!important;padding:7px 10px!important;
  border-radius:7px!important;border:1px solid transparent!important;background:transparent!important;
  color:var(--pt-muted)!important;font-size:13px!important;font-weight:550!important;}
.pt-navbtn:hover{background-color:var(--pt-surface2)!important;color:var(--pt-text)!important;}
.pt-navbtn.pt-active{background-color:color-mix(in srgb, var(--pt-accent) 14%, var(--pt-surface))!important;
  color:var(--pt-accent)!important;}
.pt-navcount-wrap{padding-right:10px!important;}
.pt-sessions{padding:0 8px!important;}
.pt-session{padding:7px 9px!important;border-radius:8px!important;border:1px solid transparent!important;}
.pt-session:hover{background:var(--pt-surface2)!important;}
.pt-run-banner{display:-webkit-box!important;-webkit-line-clamp:2;-webkit-box-orient:vertical;
  overflow:hidden!important;padding:6px 9px!important;margin:0 0 8px!important;border-radius:7px!important;
  border-left-width:2px!important;font-size:11px!important;}
.pt-run-banner .prose,.pt-run-banner p{font-size:11px!important;line-height:1.45!important;margin:0!important;}
.pt-topbtn{display:inline-flex!important;align-items:center!important;gap:6px!important;}
/* 运行步骤节头 + 展开全部 */
.pt-section-title{display:flex;align-items:center;gap:8px;margin:2px 0 8px;color:var(--pt-muted);
  font-size:11px;font-weight:700;letter-spacing:.04em;}
.pt-textbtn{margin-left:auto;color:var(--pt-accent);font-size:11px;font-weight:620;text-decoration:none;}
.pt-textbtn:hover{text-decoration:underline;}
@media (max-width:640px){
  .pt-tool-detail{padding-left:12px;}
  .pt-duration{display:none;}
  .pt-evidence-badge{margin-left:0;}
}
/* ── 密度与排版 overhaul：单行横幅/搜索、行内计数、紧凑卡片、消除空占位 ── */
.pt-inspector .block{padding:0 10px 8px!important;}
.pt-inspector .panel{padding:8px 10px!important;}
.pt-run-banner{display:block!important;-webkit-line-clamp:unset!important;white-space:nowrap!important;
  overflow:hidden!important;text-overflow:ellipsis!important;padding:5px 9px!important;margin:0 0 6px!important;}
.pt-run-banner .prose,.pt-run-banner p{white-space:nowrap!important;overflow:hidden!important;text-overflow:ellipsis!important;}
#pt-search textarea{height:34px!important;min-height:34px!important;padding:8px 34px 8px 10px!important;
  font-size:12px!important;line-height:18px!important;overflow:hidden!important;resize:none!important;}
#pt-search::after{right:6px!important;font-size:10px!important;padding:0 4px!important;}
.pt-navrow,.pt-navrow>.block{background:transparent!important;border:0!important;box-shadow:none!important;}
.pt-navcount-wrap{padding:0 10px 0 0!important;background:transparent!important;border:0!important;
  box-shadow:none!important;display:flex!important;align-items:center!important;}
.pt-navcount-wrap .prose{padding:0!important;background:transparent!important;border:0!important;}
.pt-navcount{font-size:11px!important;}
.pt-progress{padding:8px 10px!important;margin-bottom:6px!important;}
.pt-progress-bar{height:4px!important;margin-top:6px!important;}
.pt-metric{padding:8px 10px!important;}
.pt-metric b{font-size:16px!important;}
.pt-steps li{min-height:36px!important;padding:1px 0!important;}
.pt-steps li strong{font-size:12.5px!important;}
.pt-steps li small{font-size:11px!important;}
.pt-live{padding:6px 9px!important;margin-top:6px!important;}
.pt-live-row{font-size:11px!important;}
.pt-inspector .stage{padding:8px!important;}
.pt-empty{padding:12px 10px!important;}
.pt-hidden-empty{display:none!important;}
/* ── 参考图 parity：图标体系 / 会话空态居中 / composer 提示行 / 检查器底栏 ── */
.rail-left{flex:0 0 240px!important;max-width:240px!important;}
@media screen{.pt-footer{display:none!important;}}
.pt-menuicon{width:16px;height:16px;flex:0 0 auto;opacity:.7;background-repeat:no-repeat;background-size:16px;
  background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%236b7280' stroke-width='2' stroke-linecap='round'%3E%3Cpath d='M3 6h18M3 12h18M3 18h18'/%3E%3C/svg%3E");}
.pt-modelpill{background-repeat:no-repeat;background-position:right 8px center;background-size:12px;padding-right:24px!important;
  background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%236b7280' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='m6 9 6 6 6-6'/%3E%3C/svg%3E");}
.pt-topactions .pt-topbtn:first-child{background-repeat:no-repeat;background-position:8px center;background-size:13px;padding-left:26px!important;
  background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%236b7280' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M12 15V3m0 0L8 7m4-4 4 4'/><path d='M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2'/%3E%3C/svg%3E");}
.pt-topactions .pt-topbtn:last-child{background-repeat:no-repeat;background-position:8px center;background-size:13px;padding-left:26px!important;
  background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%23ffffff' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M12 3v12m0 0 4-4m-4 4-4-4'/><path d='M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2'/%3E%3C/svg%3E");}
.pt-composer .chat-send button{background-repeat:no-repeat;background-position:right 10px center;background-size:12px;padding-right:28px!important;
  background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%23ffffff' stroke-width='2.4' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M12 19V5m0 0-6 6m6-6 6 6'/%3E%3C/svg%3E");}
#pt-search textarea{background-repeat:no-repeat;background-position:10px center;background-size:13px;padding-left:30px!important;
  background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%236b7280' stroke-width='2' stroke-linecap='round'%3E%3Ccircle cx='11' cy='11' r='8'/%3E%3Cpath d='m21 21-4.35-4.35'/%3E%3C/svg%3E");}
.pt-navrow .pt-navbtn::before{content:none!important;}
.pt-navbtn{background-repeat:no-repeat;background-position:10px center;background-size:14px;padding-left:32px!important;}
.pt-navrow:nth-child(1) .pt-navbtn{background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%236b7280' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Crect x='3' y='3' width='18' height='18' rx='2'/%3E%3Cpath d='M3 9h18M9 21V9'/%3E%3C/svg%3E");}
.pt-navrow:nth-child(2) .pt-navbtn{background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%236b7280' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M1 4v6h6'/%3E%3Cpath d='M3.51 15a9 9 0 1 0 2.13-9.36L1 10'/%3E%3C/svg%3E");}
.pt-navrow:nth-child(3) .pt-navbtn{background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%236b7280' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Crect x='3' y='3' width='7' height='7'/%3E%3Crect x='14' y='3' width='7' height='7'/%3E%3Crect x='3' y='14' width='7' height='7'/%3E%3Crect x='14' y='14' width='7' height='7'/%3E%3C/svg%3E");}
.pt-navrow:nth-child(4) .pt-navbtn{background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%236b7280' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z'/%3E%3C/svg%3E");}
.pt-settings::before{content:none!important;}
.pt-settings{background-repeat:no-repeat;background-position:10px center;background-size:14px;padding-left:32px!important;
  background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%236b7280' stroke-width='2' stroke-linecap='round'%3E%3Cpath d='M4 21v-7M4 10V3M12 21v-9M12 8V3M20 21v-5M20 12V3M1 14h6M9 8h6M17 16h6'/%3E%3C/svg%3E");}
.pt-composer-chips > .pt-chip button{background-repeat:no-repeat;background-position:6px center;background-size:12px;padding-left:24px!important;}
.pt-composer-chips > .pt-chip:nth-child(1) button{background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%236b7280' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='m21.44 11.05-9.19 9.19a6 6 0 0 1-8.49-8.49l9.19-9.19a4 4 0 0 1 5.66 5.66l-9.2 9.19a2 2 0 0 1-2.83-2.83l8.49-8.48'/%3E%3C/svg%3E");}
.pt-composer-chips > .pt-chip:nth-child(2) button{background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%236b7280' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M21 16V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16z'/%3E%3C/svg%3E");}
.pt-composer-chips > .pt-chip:nth-child(3) button{background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%236b7280' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M1 4v6h6'/%3E%3Cpath d='M3.51 15a9 9 0 1 0 2.13-9.36L1 10'/%3E%3C/svg%3E");}
.pt-composer-chips > .pt-chip:nth-child(4) button{background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%236b7280' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.77-3.77a6 6 0 0 1-7.94 7.94l-6.91 6.91a2.12 2.12 0 0 1-3-3l6.91-6.91a6 6 0 0 1 7.94-7.94l-3.76 3.76z'/%3E%3C/svg%3E");}
.pt-composer-chips > .pt-chip:nth-child(5) button{background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%236b7280' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z'/%3E%3Cpath d='M14 2v8h6'/%3E%3C/svg%3E");}
.rail-title{display:flex!important;align-items:center!important;}
.rail-title:has(+ .pt-sessions)::after{content:"+";margin-left:auto;color:var(--pt-muted);font-size:13px;}
.pt-sessions .pt-session:first-child{background:color-mix(in srgb, var(--pt-accent) 8%, var(--pt-surface))!important;
  border-color:color-mix(in srgb, var(--pt-accent) 35%, var(--pt-border))!important;}
.pt-composer-hint{display:flex!important;justify-content:space-between!important;gap:8px!important;
  padding:2px 4px 0!important;color:var(--pt-muted)!important;font-size:11px!important;}
.pt-inspector-footer{display:flex!important;justify-content:space-between!important;align-items:center!important;
  padding:8px 2px 2px!important;margin-top:6px!important;border-top:1px solid var(--pt-border)!important;
  color:var(--pt-muted)!important;font-size:11px!important;}
.chat-core [role="log"]:has(> :only-child){justify-content:center!important;}
.chat-core [role="log"]:has(> :only-child) > *{max-width:560px!important;margin:0 auto!important;width:100%!important;}
.pt-approval{border-color:color-mix(in srgb, var(--pt-ok) 40%, var(--pt-border))!important;}
.pt-artrow a{background-repeat:no-repeat;background-position:left center;background-size:12px;padding-left:18px!important;
  background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%23818cf8' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M12 3v12m0 0 4-4m-4 4-4-4'/><path d='M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2'/%3E%3C/svg%3E");}
/* 图标图层必须压过 background 简写 important（否则被重置为 none） */
.pt-navrow:nth-child(1) .pt-navbtn{background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%236b7280' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Crect x='3' y='3' width='18' height='18' rx='2'/%3E%3Cpath d='M3 9h18M9 21V9'/%3E%3C/svg%3E")!important;}
.pt-navrow:nth-child(2) .pt-navbtn{background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%236b7280' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M1 4v6h6'/%3E%3Cpath d='M3.51 15a9 9 0 1 0 2.13-9.36L1 10'/%3E%3C/svg%3E")!important;}
.pt-navrow:nth-child(3) .pt-navbtn{background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%236b7280' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Crect x='3' y='3' width='7' height='7'/%3E%3Crect x='14' y='3' width='7' height='7'/%3E%3Crect x='3' y='14' width='7' height='7'/%3E%3Crect x='14' y='14' width='7' height='7'/%3E%3C/svg%3E")!important;}
.pt-navrow:nth-child(4) .pt-navbtn{background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%236b7280' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z'/%3E%3C/svg%3E")!important;}
.pt-navbtn.pt-settings{background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%236b7280' stroke-width='2' stroke-linecap='round'%3E%3Cpath d='M4 21v-7M4 10V3M12 21v-9M12 8V3M20 21v-5M20 12V3M1 14h6M9 8h6M17 16h6'/%3E%3C/svg%3E")!important;}
#pt-search textarea{background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%236b7280' stroke-width='2' stroke-linecap='round'%3E%3Ccircle cx='11' cy='11' r='8'/%3E%3Cpath d='m21 21-4.35-4.35'/%3E%3C/svg%3E")!important;}
.pt-composer-chips > .pt-chip:nth-child(1) button{background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%236b7280' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='m21.44 11.05-9.19 9.19a6 6 0 0 1-8.49-8.49l9.19-9.19a4 4 0 0 1 5.66 5.66l-9.2 9.19a2 2 0 0 1-2.83-2.83l8.49-8.48'/%3E%3C/svg%3E")!important;}
.pt-composer-chips > .pt-chip:nth-child(2) button{background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%236b7280' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M21 16V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16z'/%3E%3C/svg%3E")!important;}
.pt-composer-chips > .pt-chip:nth-child(3) button{background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%236b7280' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M1 4v6h6'/%3E%3Cpath d='M3.51 15a9 9 0 1 0 2.13-9.36L1 10'/%3E%3C/svg%3E")!important;}
.pt-composer-chips > .pt-chip:nth-child(4) button{background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%236b7280' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.77-3.77a6 6 0 0 1-7.94 7.94l-6.91 6.91a2.12 2.12 0 0 1-3-3l6.91-6.91a6 6 0 0 1 7.94-7.94l-3.76 3.76z'/%3E%3C/svg%3E")!important;}
.pt-composer-chips > .pt-chip:nth-child(5) button{background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%236b7280' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z'/%3E%3Cpath d='M14 2v8h6'/%3E%3C/svg%3E")!important;}
.pt-composer .chat-send button{background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%23ffffff' stroke-width='2.4' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M12 19V5m0 0-6 6m6-6 6 6'/%3E%3C/svg%3E")!important;}
.pt-topactions .pt-topbtn:first-child{background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%236b7280' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M12 15V3m0 0L8 7m4-4 4 4'/><path d='M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2'/%3E%3C/svg%3E")!important;}
.pt-topactions .pt-topbtn:last-child{background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%23ffffff' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M12 3v12m0 0 4-4m-4 4-4-4'/><path d='M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2'/%3E%3C/svg%3E")!important;}
.pt-modelpill{background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%236b7280' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='m6 9 6 6 6-6'/%3E%3C/svg%3E")!important;}
.pt-artrow a{background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%23818cf8' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M12 3v12m0 0 4-4m-4 4-4-4'/><path d='M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2'/%3E%3C/svg%3E")!important;}
.pt-navbtn,.pt-settings,#pt-search textarea,.pt-composer-chips > .pt-chip button,
.pt-composer .chat-send button,.pt-topactions .pt-topbtn,.pt-modelpill,.pt-artrow a{background-repeat:no-repeat!important;}
.pt-navbtn,.pt-settings{background-position:10px center!important;background-size:14px!important;}
#pt-search textarea{background-position:10px center!important;background-size:13px!important;}
.pt-composer-chips > .pt-chip button{background-position:6px center!important;background-size:12px!important;}
.pt-composer .chat-send button{background-position:right 10px center!important;background-size:12px!important;}
.pt-topactions .pt-topbtn{background-position:8px center!important;background-size:13px!important;}
.pt-modelpill{background-position:right 8px center!important;background-size:12px!important;}
.pt-artrow a{background-position:left center!important;background-size:12px!important;}
/* 宽/高视口防拉伸：检查器内容不分配剩余高度，空实时事件不占位，空态居中 */
.pt-inspector-tabs [role="tabpanel"]{justify-content:flex-start!important;}
.pt-inspector-tabs [role="tabpanel"] > .column{flex:0 0 auto!important;justify-content:flex-start!important;}
.pt-inspector-tabs [role="tabpanel"] .block,.pt-inspector-tabs [role="tabpanel"] .form{flex:0 0 auto!important;}
.pt-navbtn{box-shadow:none!important;}
.pt-navrow{min-height:36px!important;}
.chat-core [role="log"].pt-log-empty{display:flex!important;flex-direction:column!important;justify-content:center!important;}
.chat-core [role="log"].pt-log-empty > *{max-width:560px!important;margin:0 auto!important;width:100%!important;}
.pt-sessions .pt-session{border-color:transparent!important;background:transparent!important;}
.pt-session-meta{white-space:nowrap!important;overflow:hidden!important;text-overflow:ellipsis!important;}
/* 导航行单面化：计数嵌入行内右侧，避免按钮外第二截空盒 */
.pt-navrow{position:relative!important;}
.pt-navrow .pt-navbtn{width:100%!important;padding-right:34px!important;}
.pt-navcount-wrap{position:absolute!important;right:10px!important;top:50%!important;
  transform:translateY(-50%)!important;padding:0!important;margin:0!important;}
#pt-search{margin:0 10px 8px!important;width:calc(100% - 20px)!important;}
#pt-search textarea{padding-right:30px!important;}
#pt-search::after{right:8px!important;}
/* ── Trae 式右缘工具块图标条：自建 rail 按钮开单面板，原生页签头隐藏 ── */
.pt-inspector-tabs>.tab-wrapper{display:none!important;}
.pt-toolrail{flex:0 0 48px!important;width:48px!important;min-width:48px!important;max-width:48px!important;
  display:flex!important;flex-direction:column!important;
  align-items:center!important;gap:6px!important;padding:8px 4px!important;align-self:flex-start!important;
  background:var(--pt-surface)!important;border:1px solid var(--pt-border)!important;border-radius:12px!important;}
.pt-railbtn{width:36px!important;height:36px!important;padding:0!important;font-size:0!important;
  border-radius:9px!important;border:1px solid transparent!important;background-color:transparent!important;
  background-repeat:no-repeat!important;background-position:center!important;background-size:16px!important;
  position:relative!important;min-width:0!important;}
.pt-railbtn:hover{background-color:var(--pt-surface2)!important;}
.pt-railbtn.pt-active{background-color:color-mix(in srgb, var(--pt-accent) 14%, var(--pt-surface))!important;}
.pt-railbtn::after{content:attr(data-count);position:absolute;top:1px;right:2px;font-size:9px!important;
  font-weight:700;color:var(--pt-muted);background:var(--pt-surface2);border-radius:7px;padding:0 4px;line-height:1.4;}
.pt-railbtn[data-count=""]::after{content:none!important;}
.pt-railtoggle{margin-top:10px!important;}
#rail-run{background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%236b7280' stroke-width='2' stroke-linecap='round'%3E%3Cpath d='M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01'/%3E%3C/svg%3E")!important;}
#rail-artifacts{background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%236b7280' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z'/%3E%3C/svg%3E")!important;}
#rail-diff{background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%236b7280' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M12 3v18M3 8l4-4 4 4M13 16l4 4 4-4'/%3E%3C/svg%3E")!important;}
#rail-docs{background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%236b7280' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Ccircle cx='12' cy='12' r='10'/%3E%3Cpath d='M2 12h20M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z'/%3E%3C/svg%3E")!important;}
#rail-toggle{background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%236b7280' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Crect x='3' y='3' width='18' height='18' rx='2'/%3E%3Cpath d='M15 3v18'/%3E%3C/svg%3E")!important;}
.agent-console.pt-collapsed .pt-inspector{display:none!important;}
@media (max-width:1023px){
  .pt-toolrail{flex-direction:row!important;align-self:stretch!important;max-width:none!important;width:100%!important;}
  .pt-railtoggle{margin-top:0!important;margin-left:auto!important;}
}
"""

_MOBILE_HEAD = """<style>
/* light-dom 外壳不受 Blocks(css=) 的 shadow 作用域管辖，窄屏宽度须在这里约束。 */
/* 字阶变量也必须放这里：Blocks(css=) 内 @media 的 :root 会被 Gradio 6.31 加前缀成
   匹配空的选择器（t123-reviewG P1-1 实证），窄屏放大将成死代码。
   桌面紧凑、窄屏放大正文与触达（参照 Qoder / DeepSeek 的阅读节奏）；
   任何可见文本不低于 11px，窄屏正文/聊天不低于 14px。 */
/* 色板变量同理必须放 light-dom：Blocks(css=) 的 :root / :root[data-pt-theme] 被作用域
   前缀后匹配不到 documentElement，浅/深色都会退化成 Gradio 默认浅色（实测深色失效）。
   自定义属性可继承，故在此定义后 Blocks(css=) 内的 var(--pt-*) 全部生效。 */
:root{--pt-bg:#f7f7f8;--pt-surface:#ffffff;--pt-surface2:#f9fafb;--pt-border:#e5e7eb;
  --pt-text:#18181b;--pt-muted:#6b7280;--pt-accent:#5b5bd6;--pt-ok:#16a34a;--pt-warn:#d97706;
  --pt-danger:#dc2626;--pt-cyan:#5b5bd6;color-scheme:light;}
/* 浅色须全套覆盖 Gradio Soft 令牌（不只 primary）：否则 secondary/body/block/input 沿用
   Soft 默认随系统偏好，系统深色时导航/分享变深而外壳仍浅⇒混色（部署 iframe 实证）。 */
:root:not([data-pt-theme="dark"]){
  --body-background-fill:#f7f7f8!important;--body-text-color:#18181b!important;--body-text-color-subdued:#6b7280!important;
  --block-background-fill:#ffffff!important;--block-border-color:#e5e7eb!important;--block-label-text-color:#6b7280!important;
  --block-title-text-color:#18181b!important;--block-label-background-fill:transparent!important;--block-label-border-color:transparent!important;
  --border-color-primary:#e5e7eb!important;--border-color-accent:#5b5bd6!important;
  --button-primary-background-fill:#5b5bd6!important;--button-primary-text-color:#ffffff!important;
  --button-secondary-background-fill:#f9fafb!important;--button-secondary-text-color:#18181b!important;
  --input-background-fill:#ffffff!important;--input-border-color:#e5e7eb!important;--input-placeholder-color:#6b7280!important;
  --background-fill-primary:#f7f7f8!important;--background-fill-secondary:#ffffff!important;--color-accent-soft:#eef2ff!important;
  --table-odd-background-fill:#ffffff!important;--table-even-background-fill:#f9fafb!important;--table-border-color:#e5e7eb!important;
  --code-background-fill:#f9fafb!important;--chatbot-code-background-fill:#f9fafb!important;}
:root[data-pt-theme="dark"]{--pt-bg:#0f1115;--pt-surface:#15181d;--pt-surface2:#191d23;
  --pt-border:#23272e;--pt-text:#e6e8eb;--pt-muted:#8a9099;--pt-accent:#818cf8;--pt-ok:#4ade80;
  --pt-warn:#fbbf24;--pt-danger:#f87171;--pt-cyan:#818cf8;color-scheme:dark;}
/* 深色下同步覆盖 Gradio Soft 主题令牌，否则原生按钮/输入框/表格仍按浅色主题渲染。 */
:root[data-pt-theme="dark"]{
  --body-background-fill:#0f1115;--body-text-color:#e6e8eb;--body-text-color-subdued:#8a9099;
  --block-background-fill:#15181d;--block-border-color:#23272e;--block-label-text-color:#8a9099;
  --block-title-text-color:#e6e8eb;--block-label-background-fill:transparent;--block-label-border-color:transparent;
  --border-color-primary:#23272e;--border-color-accent:#6366f1;
  --button-primary-background-fill:#6366f1;--button-primary-text-color:#ffffff;
  --button-secondary-background-fill:#191d23;--button-secondary-text-color:#e6e8eb;
  --input-background-fill:#191d23;--input-border-color:#23272e;--input-placeholder-color:#8a9099;
  --background-fill-primary:#0f1115;--background-fill-secondary:#15181d;--color-accent-soft:#191d23;
  --table-odd-background-fill:#15181d;--table-even-background-fill:#191d23;--table-border-color:#23272e;
  --code-background-fill:#191d23;--chatbot-code-background-fill:#191d23;}
html,body{width:100%;height:100%;min-height:100%;margin:0;overflow:hidden;background:var(--pt-bg);}
gradio-app{width:100%;height:100%;min-height:0;overflow:hidden;}
/* 固定桌面窗口：页面永不滚动，只有对话、侧栏和检查器内部滚动。 */
.gradio-container{position:relative;width:100%!important;max-width:none!important;height:100vh;height:100dvh;
  min-height:0!important;margin:0!important;padding:12px!important;box-sizing:border-box!important;
  display:flex!important;flex-direction:column!important;overflow:hidden!important;}
.gradio-container>.main.fillable{width:100%!important;max-width:none!important;padding:0!important;flex:1 1 auto!important;min-height:0!important;height:auto!important;
  display:flex!important;flex-direction:column!important;overflow:hidden!important;}
.gradio-container>.main.fillable>.wrap{flex:1 1 auto!important;min-height:0!important;height:auto!important;
  display:flex!important;flex-direction:column!important;overflow:hidden!important;}
.gradio-container>.main.fillable>.wrap>.contain{flex:1 1 auto!important;min-height:0!important;height:auto!important;
  display:flex!important;flex-direction:column!important;overflow:hidden!important;}
.contain>.column{flex:1 1 auto!important;min-height:0!important;height:auto!important;
  display:flex!important;flex-direction:column!important;overflow:hidden!important;}
.contain>.column>.block:first-child,.contain>.column>.block:last-child{flex:0 0 auto!important;}
.contain>.column>.agent-console{flex:1 1 auto!important;min-height:0!important;height:auto!important;overflow:hidden!important;}
.agent-console>.rail,.agent-console>.chat-core{height:100%!important;min-height:0!important;}
.pt-sidebar{height:100%!important;overflow-y:auto!important;}
.pt-sidebar>*{flex:0 0 auto!important;}
.pt-advanced{position:static!important;}
.chat-core{display:flex!important;flex-direction:column!important;flex-wrap:nowrap!important;overflow:hidden!important;}
.chat-core>.block.panel{flex:1 1 auto!important;height:auto!important;min-height:0!important;overflow:hidden!important;}
.chat-core .chatbot{height:100%!important;min-height:0!important;}
.chat-core [role="log"]{height:100%!important;min-height:0!important;overflow-y:auto!important;}
.chat-core>.pt-approval,.chat-core>.pt-composer,.chat-core>.pt-restore{flex:0 0 auto!important;}
.rail-right{display:flex!important;flex-direction:column!important;overflow:hidden!important;}
.pt-inspector-tabs{flex:1 1 auto!important;min-height:0!important;height:auto!important;display:flex!important;
  flex-direction:column!important;overflow:hidden!important;}
.pt-inspector-tabs>.tab-nav{flex:0 0 auto!important;}
.pt-inspector-tabs>[role="tabpanel"]{flex:1 1 auto!important;min-height:0!important;height:auto!important;overflow-y:auto!important;}
.pt-evidence-print{display:none!important;}
@media (max-width:1023px){
  .gradio-container>.main.fillable>.wrap{overflow-y:auto!important;}
  .gradio-container>.main.fillable>.wrap>.contain,.contain>.column{flex:0 0 auto!important;overflow:visible!important;}
  .contain>.column>.agent-console{flex:0 0 auto!important;overflow:visible!important;}
  .agent-console>.rail,.agent-console>.chat-core{height:auto!important;}
  .pt-sidebar{overflow:visible!important;}
  .chat-core{overflow:visible!important;}
  .chat-core>.block.panel{height:600px!important;flex:0 0 auto!important;}
  .rail-right{overflow:visible!important;}
  .pt-inspector-tabs,.pt-inspector-tabs>[role="tabpanel"]{height:auto!important;overflow:visible!important;}
}
/* 顶栏动作必须放 light-dom：Blocks(css=) 的 shadow 作用域管不到外壳 gr.Row。 */
.gradio-container{position:relative;}
.pt-topactions{display:flex!important;flex-direction:row!important;flex-wrap:nowrap!important;
  align-items:center!important;gap:8px!important;width:max-content!important;
  position:absolute!important;top:16px!important;right:20px!important;margin:0!important;z-index:6;}
.pt-topactions > *{width:auto!important;flex:0 0 auto!important;}
.pt-topactions .block{width:auto!important;margin:0!important;}
@media (max-width:1023px){
  .pt-topactions{position:static!important;width:100%!important;justify-content:flex-end!important;margin:0 0 8px 0!important;}
}
/* 顶栏干净化：Agent 徽标 + 月亮/太阳图标切换（select 隐形载体，图标随主题切换）。 */
.pt-agentbadge{font-size:11px;font-weight:600;color:var(--pt-accent);
  background:color-mix(in srgb, var(--pt-accent) 12%, var(--pt-surface));
  border:1px solid color-mix(in srgb, var(--pt-accent) 30%, var(--pt-border));
  border-radius:5px;padding:1px 6px;white-space:nowrap;}
.pt-crumb{display:inline-flex;align-items:center;gap:6px;font-size:13px;color:var(--pt-muted);white-space:nowrap;margin-left:4px;}
.pt-crumb-sep{color:var(--pt-border);}
.pt-crumb-game{font-weight:650;color:var(--pt-text);}
.pt-crumb-status{display:none;align-items:center;gap:5px;font-size:11.5px;font-weight:600;color:var(--pt-accent);
  background:color-mix(in srgb, var(--pt-accent) 12%, var(--pt-surface));border-radius:5px;padding:2px 8px;margin-left:4px;}
.pt-crumb-status::before{content:"";width:6px;height:6px;border-radius:50%;background:currentColor;}
.pt-crumb-status.on{display:inline-flex;}
@media (max-width:1023px){.pt-crumb{display:none;}}
.pt-themebtn{position:relative;width:32px;height:32px;flex:0 0 auto;display:inline-grid;place-items:center;
  border:1px solid var(--pt-border);border-radius:8px;background:var(--pt-surface);}
.pt-themebtn select{position:absolute;inset:0;width:100%;height:100%;margin:0;opacity:0;
  appearance:none;-webkit-appearance:none;border:0;background:transparent;color:transparent;font-size:0;cursor:pointer;}
.pt-themebtn svg{width:16px;height:16px;pointer-events:none;color:var(--pt-text);}
.pt-themebtn .pt-ic-sun{display:none;}
:root[data-pt-theme="dark"] .pt-themebtn .pt-ic-moon{display:none;}
:root[data-pt-theme="dark"] .pt-themebtn .pt-ic-sun{display:block;}
:root[data-pt-theme="dark"] .pt-themebtn{border-color:transparent;background:transparent;}
:root{--fs-chat:14px;--fs-body:13.5px;--fs-secondary:12.5px;--fs-caption:11.5px;
  --fs-title:16px;--fs-code:12.5px;--fs-control:13px;--fs-tab:12.5px;--fs-table:12px;--lh-body:1.6;}
@media (max-width:1023px){:root{--fs-title:15.5px;}}
@media (max-width:640px){:root{--fs-chat:15px;--fs-body:14px;--fs-secondary:13px;--fs-caption:12px;
  --fs-title:15px;--fs-control:14px;--fs-tab:13px;--fs-table:12.5px;--lh-body:1.65;}}
@media (max-width:640px){
  .gradio-container{width:100vw!important;max-width:100vw!important;min-width:0!important;}
  .main.fillable{width:100%!important;max-width:100%!important;min-width:0!important;}
}
/* 打印：外壳与报告面板一起转浅色，隐藏装饰头和开发者交互区 */
@media print{
  html,body,gradio-app{height:auto!important;min-height:0!important;overflow:visible!important;background:#fff!important;}
  .gradio-container,.gradio-container>.main.fillable,.gradio-container>.main.fillable>.wrap,
  .gradio-container>.main.fillable>.wrap>.contain,.contain>.column{
    height:auto!important;min-height:0!important;overflow:visible!important;display:block!important;}
  .agent-console{display:none!important;}
  .pt-evidence-print{display:block!important;}
  .evidence table{min-width:0!important;width:100%!important;table-layout:fixed!important;}
  .evidence td,.evidence th{white-space:normal!important;word-break:break-word!important;}
  .evidence .prose{overflow-x:visible!important;}
  /* 打印面即使当前选深色，也强制回浅色主题令牌，保证纸面可读。 */
  :root{--body-background-fill:#fff!important;--body-text-color:#111!important;
    --block-background-fill:#fff!important;--block-border-color:#bbb!important;
    --button-secondary-background-fill:#f5f5f5!important;--button-secondary-text-color:#111!important;
    --input-background-fill:#f5f5f5!important;--background-fill-primary:#fff!important;
    --background-fill-secondary:#fff!important;--table-odd-background-fill:#fff!important;
    --table-even-background-fill:#f5f5f5!important;--table-border-color:#999!important;}
  /* 深色选择器特异性高于 :root，打印态必须同名同特异性重置，否则纸面仍深色。 */
  html:root[data-pt-theme="dark"]{
    --pt-bg:#fff!important;--pt-surface:#fff!important;--pt-surface2:#f5f5f5!important;
    --pt-border:#bbb!important;--pt-text:#111!important;--pt-muted:#444!important;
    --pt-accent:#5b5bd6!important;--pt-ok:#16a34a!important;--pt-warn:#d97706!important;
    --pt-danger:#dc2626!important;--pt-cyan:#5b5bd6!important;color-scheme:light!important;
    --body-background-fill:#fff!important;--body-text-color:#111!important;
    --body-text-color-subdued:#444!important;--block-background-fill:#fff!important;
    --block-border-color:#bbb!important;--block-label-text-color:#444!important;
    --block-title-text-color:#111!important;--border-color-primary:#bbb!important;
    --border-color-accent:#5b5bd6!important;--button-primary-background-fill:#5b5bd6!important;
    --button-primary-text-color:#fff!important;--button-secondary-background-fill:#f5f5f5!important;
    --button-secondary-text-color:#111!important;--input-background-fill:#f5f5f5!important;
    --input-border-color:#bbb!important;--input-placeholder-color:#666!important;
    --background-fill-primary:#fff!important;--background-fill-secondary:#fff!important;
    --color-accent-soft:#f5f5f5!important;--table-odd-background-fill:#fff!important;
    --table-even-background-fill:#f5f5f5!important;--table-border-color:#999!important;
    --code-background-fill:#f2f2f2!important;--chatbot-code-background-fill:#f2f2f2!important;}
  html body div.gradio-container{
    --pt-bg:#fff!important;--pt-surface:#fff!important;--pt-surface2:#f5f5f5!important;
    --pt-text:#111!important;--pt-muted:#444!important;--pt-border:#bbb!important;
    background:#fff!important;background-color:#fff!important;color:#111!important;}
  .pt-header,.pt-hero,.status-banner,.pt-guide,.rail-title,.pt-badges,.pt-hero-chips,
  .accordion,[class*="accordion"],.console-tabs,.pt-inspector-tabs,.pt-topactions,.pt-topbtn,.pt-nav,.pt-sessions,.pt-new,.chatbot,
  .rail,.step-btn,.preset-btn,.pt-empty,
  .pt-composer,.pt-approval,.pt-progress,.pt-steps,.pt-artlist,.pt-frame,.pt-envwrap,.pt-settings,
  .stage-col .block.panel.padded,.block.stage.hide-container,
  textarea,.code-json,iframe,.file-preview,.upload-container,#chat-input,.chat-send{display:none!important;}
  .panel,.stage,.evidence{background:#fff!important;background-color:#fff!important;color:#111!important;
    border-color:#bbb!important;box-shadow:none!important;}
  .panel .prose,.panel p,.panel li,.prose td,.prose code{color:#111!important;}
  .panel .prose h2,.panel .prose h3{color:#111!important;border-color:#bbb!important;}
  .panel code,.prose code{background:#f2f2f2!important;color:#000!important;border-color:#ccc!important;}
  .prose th{background:#eee!important;color:#333!important;border-color:#999!important;}
  .prose td{border-color:#999!important;}
  .pt-footer{color:#444!important;}
  @page{margin:12mm;}
}
</style>
<script>
(() => {
  const key = 'playtest:appearance';
  const scheme = matchMedia('(prefers-color-scheme: dark)');
  let choice = 'dark';
  try {
    const saved = localStorage.getItem(key);
    if (['light', 'dark', 'system'].includes(saved)) choice = saved;
  } catch (e) {}
  const apply = () => {
    const t = choice === 'system' ? (scheme.matches ? 'dark' : 'light') : choice;
    document.documentElement.dataset.ptTheme = t;
    // 平台 iframe 会以 __theme=dark 给 Gradio 容器加 .dark 与容器级深色变量，赢过 :root 覆盖⇒混色。
    // 这里把容器同步到所选主题：toggle .dark 并把关键令牌直接写到容器（覆盖 Gradio 容器级变量）。
    const dark = t === 'dark';
    const tok = dark
      ? {'--body-background-fill':'#0f1115','--body-text-color':'#e6e8eb','--block-background-fill':'#15181d','--block-border-color':'#23272e','--button-secondary-background-fill':'#191d23','--button-secondary-text-color':'#e6e8eb','--button-primary-background-fill':'#6366f1','--button-primary-text-color':'#ffffff','--input-background-fill':'#191d23','--input-border-color':'#23272e','--background-fill-primary':'#0f1115','--background-fill-secondary':'#15181d','--border-color-primary':'#23272e','--color-accent-soft':'#191d23'}
      : {'--body-background-fill':'#f7f7f8','--body-text-color':'#18181b','--block-background-fill':'#ffffff','--block-border-color':'#e5e7eb','--button-secondary-background-fill':'#f9fafb','--button-secondary-text-color':'#18181b','--button-primary-background-fill':'#5b5bd6','--button-primary-text-color':'#ffffff','--input-background-fill':'#ffffff','--input-border-color':'#e5e7eb','--background-fill-primary':'#f7f7f8','--background-fill-secondary':'#ffffff','--border-color-primary':'#e5e7eb','--color-accent-soft':'#eef2ff'};
    for (const el of [document.body, document.querySelector('.gradio-container')]) {
      if (!el) continue;
      el.classList.toggle('dark', dark);
      el.style.colorScheme = t;
      for (const k in tok) el.style.setProperty(k, tok[k], 'important');
    }
  };
  apply();
  setTimeout(apply, 300); setTimeout(apply, 1200); setTimeout(apply, 3000);
  new MutationObserver(() => apply()).observe(document.body, {childList:true, subtree:true, attributes:true, attributeFilter:['class']});
  scheme.addEventListener('change', () => { if (choice === 'system') apply(); });
  // 顶栏 select 由 Gradio 客户端水合后才出现，DOMContentLoaded 时可能还不存在；
  // 用事件委托监听 change，避免把监听器绑到水合前的旧节点上（实测深色失效根因）。
  const syncSelect = () => {
    const select = document.getElementById('pt-appearance');
    if (select) select.value = choice;
  };
  document.addEventListener('DOMContentLoaded', syncSelect);
  setTimeout(syncSelect, 500);
  setTimeout(syncSelect, 1500);
  // ⌘N/导航图标伪元素会计入可访问名，用 aria-label 保持按钮语义名为纯文本。
  const fixNewLabel = () => {
    const want = ['新建试玩', '工作台', '运行历史', '游戏库', '修复审查'];
    for (const b of document.querySelectorAll('button')) {
      const t = (b.innerText || '').trim();
      if (want.includes(t) && b.getAttribute('aria-label') !== t) b.setAttribute('aria-label', t);
    }
  };
  setTimeout(fixNewLabel, 500);
  setTimeout(fixNewLabel, 1500);
  new MutationObserver(fixNewLabel).observe(document.body, {childList: true, subtree: true});
  // 侧栏导航高亮跟随当前检查器页签（Qoder/Trae 式 active 态）。
  const syncNav = () => {
    const tab = [...document.querySelectorAll('.pt-inspector-tabs [role="tab"][aria-selected="true"]')]
      .map(t => (t.innerText || '').trim())[0] || '';
    const want = tab.startsWith('产物') ? 'run'
      : tab.startsWith('差异') ? 'diff'
      : tab.startsWith('文档') ? 'docs' : 'run';
    for (const b of document.querySelectorAll('.pt-navbtn, .pt-settings')) {
      const t = (b.innerText || '').trim();
      const key = t.startsWith('修复审查') ? 'diff'
        : t.startsWith('游戏库') || t.startsWith('设置与文档') ? 'docs'
        : t.startsWith('运行历史') ? 'runs' : 'run';
      b.classList.toggle('pt-active', key === want);
    }
  };
  // 空占位收纳：空结论/分享/修复卡片与无文件的导出占位不占垂直空间。
  const syncEmpty = () => {
    for (const el of document.querySelectorAll('.pt-inspector .block.panel')) {
      el.classList.toggle('pt-hidden-empty', (el.innerText || '').trim() === '');
    }
    for (const fp of document.querySelectorAll('.pt-inspector .file-preview')) {
      const has = !!fp.querySelector('a[href]') || (fp.innerText || '').trim() !== '';
      const wrap = fp.closest('.block');
      if (wrap) wrap.classList.toggle('pt-hidden-empty', !has);
    }
    for (const fo of document.querySelectorAll('.pt-inspector .pt-file-out')) {
      const wrap = fo.closest('.block') || fo;
      wrap.classList.toggle('pt-hidden-empty', !fo.querySelector('a[href]'));
    }
    for (const lw of document.querySelectorAll('.pt-inspector .pt-live-wrap')) {
      lw.classList.toggle('pt-hidden-empty', !lw.querySelector('.pt-live-row'));
    }
    const log = document.querySelector('.chat-core [role="log"]');
    if (log) log.classList.toggle('pt-log-empty', log.children.length <= 2);
  };
  // 顶栏面包屑：从聊天头 h2「{game} 试玩会话」取游戏名，从右栏进度文案派生运行状态。
  const syncCrumb = () => {
    const g = document.getElementById('pt-crumb-game');
    const s = document.getElementById('pt-crumb-status');
    if (!g || !s) return;
    let game = '';
    for (const h of document.querySelectorAll('h2')) {
      const t = (h.textContent || '').trim();
      if (t.endsWith('试玩会话')) { game = t.slice(0, -4).trim(); break; }
    }
    if (game && g.textContent !== game) g.textContent = game;
    const prog = document.querySelector('.pt-progress-wrap');
    const pt = prog ? (prog.textContent || '') : '';
    let label = '', on = false;
    if (/正在|运行中|执行中|执行回归/.test(pt)) { label = '运行中'; on = true; }
    else if (/已生成|已完成|报告已/.test(pt)) { label = '已完成'; on = true; }
    s.textContent = label;
    s.classList.toggle('on', on && !!game);
    syncNav();
    syncEmpty();
    const railMap = [['rail-run', '运行'], ['rail-artifacts', '产物'],
                     ['rail-diff', '差异'], ['rail-docs', '文档']];
    const tabBtns = [...document.querySelectorAll('.pt-inspector-tabs button')];
    for (const [id, name] of railMap) {
      const rail = document.getElementById(id);
      if (!rail) continue;
      rail.setAttribute('aria-label', name);
      const tb = tabBtns.find(b => (b.innerText || '').trim().startsWith(name)
        && /\\d/.test(b.innerText || ''))
        || tabBtns.find(b => (b.innerText || '').trim().startsWith(name));
      const m = tb ? (tb.innerText || '').match(/(\\d+)\\s*$/) : null;
      rail.setAttribute('data-count', m ? m[1] : '');
      rail.classList.toggle('pt-active', !!tb && (tb.classList.contains('selected')
        || tb.getAttribute('aria-selected') === 'true'));
    }
    const tg = document.getElementById('rail-toggle');
    if (tg && !tg.getAttribute('aria-label')) tg.setAttribute('aria-label', '收起面板');
    const upd = document.getElementById('pt-inspector-updated');
    const times = [...document.querySelectorAll('.pt-live-t')];
    if (upd && times.length) upd.textContent = (times[times.length - 1].innerText || '').trim();
  };
  setTimeout(syncCrumb, 600);
  let crumbT = null;
  new MutationObserver(() => { clearTimeout(crumbT); crumbT = setTimeout(syncCrumb, 120); })
    .observe(document.body, {childList: true, subtree: true, characterData: true});
  document.addEventListener('change', (e) => {
    const t = e.target;
    if (!t || t.id !== 'pt-appearance') return;
    choice = t.value;
    apply();
    try { localStorage.setItem(key, choice); } catch (err) {}
  });
  // 顶栏外观已改为月亮/太阳图标切换：select 仅作隐形载体（保留 #pt-appearance 供
  // 键盘/自动化 select_option），mousedown 拦截原生下拉，点击直接在 light/dark 间切换。
  const toggleTheme = () => {
    choice = document.documentElement.dataset.ptTheme === 'dark' ? 'light' : 'dark';
    apply();
    try { localStorage.setItem(key, choice); } catch (err) {}
    syncSelect();
  };
  document.addEventListener('mousedown', (e) => {
    const t = e.target;
    if (!t || t.id !== 'pt-appearance') return;
    e.preventDefault();
    toggleTheme();
  }, true);
  document.addEventListener('click', (e) => {
    const t = e.target;
    if (t && t.id === 'pt-appearance') e.preventDefault();
  }, true);
  let kbModality = false;
  document.addEventListener('keydown', () => { kbModality = true; }, true);
  document.addEventListener('mousedown', () => { kbModality = false; }, true);
  document.addEventListener('pointerdown', () => { kbModality = false; }, true);
  const clearRing = (t) => {
    if (t && t.style) { t.style.removeProperty('outline'); t.style.removeProperty('outline-offset'); }
  };
  document.addEventListener('focusin', (e) => {
    const t = e.target;
    if (!t || t.tagName !== 'BUTTON') return;
    setTimeout(() => {
      if (document.activeElement !== t) { clearRing(t); return; }
      if (!kbModality && !t.matches(':focus-visible')) { clearRing(t); return; }
      const accent = document.documentElement.dataset.ptTheme === 'dark' ? '#818cf8' : '#5b5bd6';
      t.style.setProperty('outline', '2px solid ' + accent, 'important');
      t.style.setProperty('outline-offset', '2px', 'important');
    }, 30);
  });
  document.addEventListener('focusout', (e) => clearRing(e.target));
})();
</script>"""

_HEADER = """
<div class="pt-topbar">
  <div class="pt-mark"><svg width="12" height="12" viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="M6 4l12 8-12 8V4z" fill="currentColor"/></svg></div>
  <div class="pt-name">PlayTest</div>
  <span class="pt-agentbadge">Agent</span>
  <span class="pt-menuicon" aria-hidden="true"></span>
  <div class="pt-crumb">工作台 <span class="pt-crumb-sep">/</span> <span id="pt-crumb-game" class="pt-crumb-game"></span><span id="pt-crumb-status" class="pt-crumb-status"></span></div>
  <div class="pt-spacer"></div>
  <span class="pt-modelpill">__MODEL_PILL__</span>
  <span class="pt-themebtn">
    <select id="pt-appearance" aria-label="外观">
      <option value="light">浅色</option>
      <option value="dark">深色</option>
      <option value="system">跟随系统</option>
    </select>
    <svg class="pt-ic-moon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z"/></svg>
    <svg class="pt-ic-sun" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>
  </span>
</div>
"""


def _mascot(size: int) -> str:
    """友好的试玩员机器人（借鉴研伴 Owl 吉祥物：让冷工具有一张脸）。"""
    return (
        f'<svg width="{size}" height="{size}" viewBox="0 0 64 64" fill="none" aria-hidden="true">'
        '<line x1="32" y1="20" x2="32" y2="12" stroke="#8b7bff" stroke-width="2.5"/>'
        '<circle cx="32" cy="10" r="3" fill="#8b7bff"/>'
        '<rect x="9" y="30" width="5" height="12" rx="2.5" fill="#4f8cff"/>'
        '<rect x="50" y="30" width="5" height="12" rx="2.5" fill="#4f8cff"/>'
        '<rect x="14" y="20" width="36" height="30" rx="9" fill="#1b2333" stroke="#4f8cff" stroke-width="2"/>'
        '<circle cx="25" cy="33" r="4.5" fill="#22d3ee"/><circle cx="39" cy="33" r="4.5" fill="#22d3ee"/>'
        '<circle cx="26.5" cy="31.5" r="1.5" fill="#fff"/><circle cx="40.5" cy="31.5" r="1.5" fill="#fff"/>'
        '<path d="M25 42 q7 5 14 0" stroke="#34d399" stroke-width="2.5" fill="none" stroke-linecap="round"/></svg>'
    )


_CREATOR_HERO = """
<div class="pt-hero">
  <div class="pt-mascot">""" + _mascot(64) + """</div>
  <div class="pt-hero-body">
    <div class="pt-hero-title">上传你的游戏，<em>AI 帮你体检＋出优化方案</em></div>
    <div class="pt-hero-sub">AI 会自己玩一遍你的游戏、读懂它的代码，给一份<b>人话体检报告</b>：
      哪里有报错崩溃（可复现修复）、哪里能改进（玩法/平衡/UX/代码）。先拿下面的精品演示试试。</div>
    <div class="pt-hero-chips">
      <span class="pt-chip">🎮 真实精品演示 · 2048</span>
      <span class="pt-chip">📋 人话体检报告</span>
      <span class="pt-chip">💡 优化建议 · 引用代码</span>
      <span class="pt-chip">🔧 报错可复现修复</span>
    </div>
  </div>
</div>
"""

_CHAT_EMPTY_GUIDE = (
    "### 开始一次 AI 试玩\n\n"
    "在对话里输入「分析当前游戏」即可开始；也可以先在左侧选好场景，然后直接发送。\n\n"
    "分析过程会实时出现在本对话流；游戏画面、结论、复现包与运行状态在右栏结果区。"
)

_EMPTY_STATE = """
<div class="pt-empty">
  <div class="pt-empty-title">本局结果会出现在这里</div>
  <div class="pt-empty-lead">发送「分析当前游戏」后，右栏显示游戏画面、结论和可复现证据。</div>
</div>
"""


def _theme() -> gr.themes.Base:
    # 用内置 Soft() 作基底（其字体为安全的内置 Font 对象，避免自定义字符串 font
    # 触发 Gradio6 launch() is_custom_theme 比较崩溃，也不引外部 Google Fonts）。
    return gr.themes.Soft().set(
        body_background_fill="#f7f7f8", body_text_color="#18181b",
        block_background_fill="#ffffff", block_border_color="#e5e7eb", block_label_text_color="#6b7280",
        block_label_background_fill="transparent", block_label_border_color="transparent",
        block_label_shadow="none", block_title_text_color="#18181b", border_color_primary="#e5e7eb", border_color_accent="#5b5bd6",
        button_primary_background_fill="#5b5bd6", button_primary_text_color="#ffffff",
        button_secondary_background_fill="#f9fafb", button_secondary_text_color="#18181b",
        input_background_fill="#f9fafb", input_border_color="#e5e7eb", input_placeholder_color="#9ca3af",
        background_fill_primary="#f7f7f8", background_fill_secondary="#ffffff",
        color_accent_soft="#eef2ff", shadow_spread="0px",
    )


def _trial_episode(gdir: pathlib.Path, index: pathlib.Path, *,
                   uploaded_entry: pathlib.Path | None, arm: str | None,
                   policy: str, seed: int, progress=None, cancelled=None,
                   usage: dict[str, int] | None = None) -> tuple[Any, str | None]:
    """跑一局试玩：返回 (episode, None)；提示语非空表示没跑成。"""
    if usage is None:
        usage = {}
    if progress is not None:
        progress({"type": "waiting_browser"})
    deadline = time.monotonic() + 90
    while not _BROWSER_SLOT.acquire(timeout=0.2):
        if cancelled is not None and cancelled():
            return None, "已取消"
        if time.monotonic() >= deadline:
            return None, "⏳ 前面还有任务在跑，请稍后重试。"
    try:
        if uploaded_entry is not None:
            ep = run_upload_trial(gdir, index, progress=progress, cancelled=cancelled)
        else:
            uri = index.resolve().as_uri()
            if arm:
                uri += arm
            policy_options = {"seed": seed}
            if policy in ("llm", "llm_memory"):
                policy_options.update(client=_client, usage=usage, memory=policy == "llm_memory")
            ep = _pw(run_episode, uri, seed,
                     POLICIES[policy](**policy_options), max_steps=20,
                     progress=progress, cancelled=cancelled,
                     frame_dir=WORK / "frames")
    finally:
        _BROWSER_SLOT.release()
    if cancelled is not None and cancelled():
        return None, "已取消"
    incomplete = uploaded_entry is not None and getattr(ep, "resources_blocked", False)
    if uploaded_entry is not None and not incomplete:
        defect = getattr(ep, "defect", None)
        if defect:
            detail = defect.get("detail", {})
            if progress is not None:
                progress({"type": "defect", "kind": defect["kind"],
                          "step": int(detail.get("found_by_step", 0)) + 1,
                          "signature": defect.get("signature"),
                          "witness": detail.get("witness_prefix")})
    return ep, None


def _analyze_episode_impl(src: pathlib.Path, gdir: pathlib.Path, ep: Any, *,
                          uploaded_entry: pathlib.Path | None = None, progress=None,
                          cancelled=None, usage: dict[str, int] | None = None,
                          pack_box: dict | None = None) -> str:
    """把一局试玩变成报告文本；复现包在这里落盘。"""
    from .analyze import analyze_game, render_report_md

    global _LAST_PACK_PATH
    if usage is None:
        usage = {}

    def is_cancelled() -> bool:
        return cancelled is not None and cancelled()

    incomplete = uploaded_entry is not None and getattr(ep, "resources_blocked", False)
    if getattr(ep, "error", True) or (
        uploaded_entry is not None and not hasattr(ep, "resources_blocked")
    ):
        if uploaded_entry is not None:
            kind = getattr(ep, "error_kind", "") or browser_failure_kind(getattr(ep, "error", ""))
            if kind == "browser_sandbox_unavailable":
                detail = "运行环境未提供浏览器沙箱前提，Chromium 无法启动（非输入问题）"
            else:
                detail = "未能在隔离环境完成试玩，请检查输入和所需素材"
        else:
            detail = f"`{ep.error}`"
        if progress is not None:
            progress({"type": "read_sources"})
            progress({"type": "llm_started"})
        if is_cancelled():
            return "已取消"
        report = analyze_game(src, None, _client, cancelled=cancelled, usage=usage, progress=progress)
        usage = getattr(report, "usage", {})
        if progress is not None and "total_tokens" in usage:
            progress({"type": "metric", "tokens": usage["total_tokens"], **usage})
        if is_cancelled():
            return "已取消"
        return (f"{render_report_md(report, trial_completed=False)}\n\n"
                f"> ⚠️ 运行出错（试玩中断，{detail}），以上建议基于代码阅读。")
    if progress is not None:
        progress({"type": "read_sources"})
    if is_cancelled():
        return "已取消"
    if progress is not None:
        progress({"type": "llm_started"})
    if is_cancelled():
        return "已取消"
    analysis = analyze_game(src, ep, _client, cancelled=cancelled, usage=usage, progress=progress)
    usage = getattr(analysis, "usage", {})
    if progress is not None and "total_tokens" in usage:
        progress({"type": "metric", "tokens": usage["total_tokens"], **usage})
    report = render_report_md(analysis, trial_completed=not incomplete)
    if getattr(ep, "pack", None):
        (WORK / "packs").mkdir(parents=True, exist_ok=True)
        _LAST_PACK_PATH = str(save_pack(
            ep.pack,
            WORK / "packs" / f"{gdir.name}-{ep.seed}-{pack_id(ep.pack)}.json",
        ))
        if pack_box is not None:
            pack_box["pack_path"] = _LAST_PACK_PATH
    if is_cancelled():
        return "已取消"
    if progress is not None:
        progress({"type": "report_done"})
    if incomplete:
        report += "\n\n> 部分资源未加载。请在 ZIP 中包含游戏所需的本地文件后重试。"
    return report


def _analyze_episode(src: pathlib.Path, gdir: pathlib.Path, ep: Any, *,
                     uploaded_entry: pathlib.Path | None = None, progress=None,
                     cancelled=None, usage: dict[str, int] | None = None,
                     pack_box: dict | None = None) -> str:
    started = time.monotonic()
    run_id = f"analysis:{gdir.name}:{getattr(ep, 'seed', 0)}"
    try:
        report = _analyze_episode_impl(
            src, gdir, ep, uploaded_entry=uploaded_entry, progress=progress,
            cancelled=cancelled, usage=usage, pack_box=pack_box)
    except Exception as exc:
        _TRACE.record(
            run_id=run_id, tool="analyze",
            inputs={"game": gdir.name, "seed": getattr(ep, "seed", 0)},
            output={"error": getattr(ep, "error", None), "exception": type(exc).__name__,
                    "policy_trace": getattr(ep, "policy_trace", {}) or {},
                    "action_trace": getattr(ep, "action_trace", []) or []},
            cost=usage or {}, wall_ms=int((time.monotonic() - started) * 1000))
        raise
    _TRACE.record(
        run_id=run_id, tool="analyze",
        inputs={"game": gdir.name, "seed": getattr(ep, "seed", 0)},
        output={"error": getattr(ep, "error", None),
                "policy_trace": getattr(ep, "policy_trace", {}) or {},
                "action_trace": getattr(ep, "action_trace", []) or [],
                "pack_id": pack_id(ep.pack) if getattr(ep, "pack", None) else None},
        cost=usage or {}, wall_ms=int((time.monotonic() - started) * 1000))
    return report


def _analysis_paths(gdir: pathlib.Path, uploaded_entry: pathlib.Path | None) -> tuple[pathlib.Path, pathlib.Path]:
    src = gdir
    if uploaded_entry is None and (gdir / "original").is_dir():
        src = gdir / "original"
    index = uploaded_entry or gdir / "index.html"
    return src, index


def _analyze_dir(gdir: pathlib.Path, *, uploaded_entry: pathlib.Path | None = None,
                 progress=None, cancelled=None, pack_box: dict | None = None,
                 arm: str | None = None, policy: str = "curiosity",
                 seed: int = 20261105) -> str:
    usage: dict[str, int] = {}

    def is_cancelled() -> bool:
        return cancelled is not None and cancelled()

    if is_cancelled():
        return "已取消"
    src, index = _analysis_paths(gdir, uploaded_entry)
    if not index.is_file():
        return "❌ 找不到 index.html，请确认上传的是网页游戏（含 index.html）。"
    ep, problem = _trial_episode(gdir, index, uploaded_entry=uploaded_entry, arm=arm,
                                 policy=policy, seed=seed, progress=progress,
                                 cancelled=cancelled, usage=usage)
    if problem:
        return problem
    return _analyze_episode(src, gdir, ep, uploaded_entry=uploaded_entry, progress=progress,
                            cancelled=cancelled, usage=usage, pack_box=pack_box)


def _analyze_dir_durable(game: str, *, runtime: AgentRuntime, progress=None, cancelled=None,
                         arm: str | None = None, policy: str = "curiosity",
                         seed: int = 20261105, resume_run_id: str | None = None):
    """把一次分析变成显式任务图：试玩节点落盘后可跨进程续跑。"""
    from .analyze import AnalysisOutcome

    gdir = GAMES_DIR / game
    usage: dict[str, int] = {}
    box: dict = {}
    src, index = _analysis_paths(gdir, None)
    if cancelled is not None and cancelled():
        return AnalysisOutcome("已取消", None)
    if not index.is_file():
        return AnalysisOutcome("❌ 找不到 index.html，请确认上传的是网页游戏（含 index.html）。", None)

    registry = ToolRegistry()

    def trial_node(ctx):
        ep, problem = _trial_episode(gdir, index, uploaded_entry=None, arm=arm,
                                     policy=policy, seed=seed, progress=progress,
                                     cancelled=cancelled, usage=usage)
        if problem:
            return {"problem": problem}
        return {"episode": episode_snapshot(ep), "usage": dict(usage)}

    def analyze_node(ctx):
        trial = ctx.deps.get("trial") or {}
        if trial.get("problem"):
            return {"report": trial["problem"], "pack_path": None}
        usage.update(dict(trial.get("usage") or {}))
        ep = episode_from_snapshot(trial.get("episode") or {})
        report = _analyze_episode(src, gdir, ep, progress=progress, cancelled=cancelled,
                                  usage=usage, pack_box=box)
        return {"report": report, "pack_path": box.get("pack_path")}

    registry.register("trial", trial_node, capabilities=("browser",))
    registry.register("analyze", analyze_node, capabilities=("llm",))
    # 每次调用都换一个带闭包的 registry，但共享同一个状态库与授权范围
    runner = AgentRuntime(runtime.store, registry, capabilities=tuple(runtime.capabilities),
                          owner=runtime.owner, lease_ttl=runtime.lease_ttl)
    graph = TaskGraph(nodes=(
        NodeSpec("trial", "trial", inputs={"game": game, "policy": policy, "seed": seed}),
        NodeSpec("analyze", "analyze", inputs={"game": game}, deps=("trial",)),
    ))
    inputs = {"game": game, "policy": policy, "seed": seed, "arm": arm or ""}
    try:
        if resume_run_id:
            runner.resume(resume_run_id, graph=graph, inputs=inputs)
            run_id = resume_run_id
        else:
            run_id = runner.start(graph, inputs)
        outcome = runner.run(run_id, cancel=cancelled)
    except DigestDrift as exc:
        return AnalysisOutcome(f"续跑被拒：{exc}", None)
    if outcome.status == "cancelled":
        return AnalysisOutcome("已取消", None)
    analyze = outcome.outputs.get("analyze") or {}
    return AnalysisOutcome(str(analyze.get("report") or ""), analyze.get("pack_path"))


def _analysis_runtime() -> AgentRuntime:
    """产品侧运行时：授权浏览器与模型两项能力，状态落在 out/ui/runtime.sqlite3。"""
    return AgentRuntime(_RUNTIME_STORE, ToolRegistry(), capabilities=("browser", "llm"))


def do_analyze_outcome(game: str, progress=None, cancelled=None, arm: str | None = None,
                       policy: str = "curiosity", seed: int = 20261105,
                       runtime: AgentRuntime | None = None,
                       resume_run_id: str | None = None) -> "AnalysisOutcome":
    from .analyze import AnalysisOutcome
    if runtime is not None:
        return _analyze_dir_durable(game, runtime=runtime, progress=progress,
                                    cancelled=cancelled, arm=arm, policy=policy, seed=seed,
                                    resume_run_id=resume_run_id)
    box: dict = {}
    report = _analyze_dir(GAMES_DIR / game, progress=progress, cancelled=cancelled, pack_box=box,
                          arm=arm, policy=policy, seed=seed)
    return AnalysisOutcome(report, box.get("pack_path"))


def do_analyze(game: str, progress=None, cancelled=None, arm: str | None = None,
               policy: str = "curiosity", seed: int = 20261105,
               runtime: AgentRuntime | None = None,
               resume_run_id: str | None = None) -> str:
    return do_analyze_outcome(game, progress=progress, cancelled=cancelled,
                              arm=arm, policy=policy, seed=seed,
                              runtime=runtime, resume_run_id=resume_run_id).report


def do_analyze_upload_outcome(file: str | None, url: str | None, progress=None,
                              cancelled=None, policy: str = "curiosity",
                              seed: int = 20261105) -> "AnalysisOutcome":
    from .analyze import AnalysisOutcome
    box: dict = {}
    report = _analyze_dir_upload(file, url, progress=progress, cancelled=cancelled, pack_box=box,
                                 policy=policy, seed=seed)
    return AnalysisOutcome(report, box.get("pack_path"))


def _analyze_dir_upload(file: str | None, url: str | None, progress=None,
                        cancelled=None, pack_box: dict | None = None,
                        policy: str = "curiosity", seed: int = 20261105) -> str:
    import tempfile

    if cancelled is not None and cancelled():
        return "已取消"
    url = (url or "").strip()
    if file is None and not url:
        return "请上传游戏 HTML/zip，或填写游戏 URL。"
    staging = WORK / "uploads"
    staging.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=staging) as directory:
        up = pathlib.Path(directory)
        try:
            if file is not None:
                stage_upload(pathlib.Path(file), up, cancelled=cancelled)
            else:
                (up / "index.html").write_bytes(fetch_public_html(url, cancelled=cancelled))
            index = entry_point(up)
        except WorkerCancelled:
            return "已取消"
        except UploadError as exc:
            return f"❌ {exc}"
        except OSError:
            return "❌ 游戏文件无法读取，请重新上传。"
        return _analyze_dir(up, uploaded_entry=index, progress=progress,
                            cancelled=cancelled, pack_box=pack_box,
                            policy=policy, seed=seed)


def do_analyze_upload(file: str | None, url: str | None, progress=None, cancelled=None,
                      policy: str = "curiosity", seed: int = 20261105) -> str:
    return do_analyze_upload_outcome(file, url, progress=progress, cancelled=cancelled,
                                     policy=policy, seed=seed).report


def _run_choices() -> list[tuple[str, str]]:
    return [
        (f"{record.started_at[11:19]} · {record.game} · {record.status}", record.run_id)
        for record in _RUN_STORE.list(20)
    ]


def _diff_pair_count(records) -> int:
    """同游戏相邻可对比运行对数：按时间排序后 game[i]==game[i-1] 的个数。

    全组合 C(n,2) 会把不同游戏的运行也算成"可对比"，读数无意义；这里只数
    时间轴上相邻且同游戏的运行对（真实可对比的分母）。"""
    ordered = sorted(records, key=lambda r: r.started_at)
    return sum(1 for i in range(1, len(ordered))
               if ordered[i].game == ordered[i - 1].game)


def _pending_review_count(records) -> int:
    """等待补丁审批的运行数：fix_proposed 晚于最近一次 applied/rejected。"""
    total = 0
    for record in records:
        pend = [e.seq for e in record.events if e.kind == "fix_proposed"]
        resolved = [e.seq for e in record.events
                    if e.kind in ("fix_applied", "fix_rejected")]
        if pend and (not resolved or max(pend) > max(resolved)):
            total += 1
    return total


def _record_events(run_id: str | None) -> list[dict]:
    """运行记录事件 → 渲染用 dict（type + detail 展平 + 真实时间戳）。"""
    record = _RUN_STORE.get(run_id) if run_id else None
    if record is None:
        return []
    return [{"type": e.kind, **e.detail, "_at": e.at} for e in record.events]


def _game_file_count(game: str) -> int:
    try:
        return sum(1 for p in (GAMES_DIR / game).rglob("*") if p.is_file())
    except OSError:
        return 0


def _timeline_html(record) -> str:
    if record is None:
        return "<div class='panel'><p>暂无运行记录；发送一次分析后在这里查看。</p></div>"
    rows = "".join(
        f"<li><b>{html.escape(event.title.replace('`', ''))}</b>"
        f"<span class='muted'> · {html.escape(event.kind)}</span></li>"
        for event in record.events
    )
    summary = (record.summary or "无摘要").splitlines()[0].lstrip("# ").strip()
    return (
        "<div class='panel'><h3>运行时间线</h3>"
        f"<p class='muted'>{html.escape(record.game)} · {html.escape(record.status)}"
        f" · {html.escape(summary)}</p>"
        f"<ul>{rows or '<li>暂无事件</li>'}</ul>"
        f"<p class='muted'>复现包：{html.escape(record.pack_path or '未生成')}</p></div>"
    )


def _metrics_html(record) -> str:
    # 三 tile：基准局（套件常量同源）/ 缺陷（本局）/ 错误（本局）。
    base = BENCHMARK_EPISODES
    if record is None:
        defects = errors = "—"
    else:
        defects = sum(1 for e in record.events if e.kind == "defect")
        errors = sum(1 for e in record.events if e.kind == "error")
    return (
        "<div class='pt-metrics'>"
        f"<div class='pt-metric'><b>{base}</b><span>基准局</span></div>"
        f"<div class='pt-metric'><b>{defects}</b><span>缺陷（本局）</span></div>"
        f"<div class='pt-metric'><b>{errors}</b><span>错误（本局）</span></div></div>"
    )


def _model_pill() -> str:
    if _client.cfg.available():
        return html.escape(_client.cfg.model)
    return "模型未配置"


def _header_html() -> str:
    return _HEADER.replace("__MODEL_PILL__", _model_pill())


def _sandbox_html() -> str:
    # 诚实：只有 Linux 才有 seccomp/网络隔离；Windows 回环预览不冒充沙箱。
    line = ("Linux · seccomp · 网络隔离" if sys.platform == "linux"
            else "Windows · 回环预览 · 无隔离")
    return (f"<div class='pt-env'><span class='pt-dot done'></span>"
            f"<div>本地沙箱<small>{html.escape(line)}</small></div></div>")


def _regression_events(record):
    return [e for e in record.events if e.kind == "regression"] if record else []


def _progress_html(record) -> str:
    if record is None:
        status, right, pct, tone = "等待运行", "", 0, "idle"
    else:
        reg = _regression_events(record)
        kinds = [e.kind for e in record.events]
        steps = next((e.detail.get("step", 0) for e in reversed(record.events)
                      if e.kind == "step"), 0)
        if reg:
            k = int(reg[-1].detail.get("done", 0))
            n = int(reg[-1].detail.get("total", 0))
            status = "正在执行回归" if k < n else "回归完成"
            right = f"{k} / {n}"
            pct = int(100 * k / n) if n else 0
            tone = "running" if k < n else "done"
        elif "report_done" in kinds:
            status, right, pct, tone = "报告已生成", f"{steps} 步", 100, "done"
        elif "critic_review" in kinds:
            status, right, pct, tone = "Critic 复核", f"{steps} 步", 90, "running"
        elif "llm_started" in kinds:
            status, right, pct, tone = "AI 分析中", f"{steps} 步", 80, "running"
        elif "read_sources" in kinds:
            status, right, pct, tone = "读取源码", f"{steps} 步", 70, "running"
        elif "defect" in kinds:
            status, right, pct, tone = "发现缺陷", f"{steps} 步", 60, "review"
        elif "step" in kinds:
            status, right, pct, tone = "试玩中", f"{steps} 步", min(60, 15 + steps * 2), "running"
        elif "browser_started" in kinds:
            status, right, pct, tone = "浏览器已启动", "", 15, "running"
        elif "waiting_browser" in kinds:
            status, right, pct, tone = "等待浏览器", "", 5, "running"
        else:
            status, right, pct, tone = record.status, "", 0, "idle"
    return (
        "<div class='pt-progress'>"
        f"<div class='pt-progress-head'><span class='pt-dot {tone}'></span>"
        f"<strong>{html.escape(str(status))}</strong><span>{html.escape(str(right))}</span></div>"
        f"<div class='pt-progress-bar'><span style='width:{pct}%'></span></div></div>"
    )


_STEP_ICON = {
    "done": "<svg viewBox='0 0 24 24' class='pt-ic'><path d='m5 12 4 4L19 6'/></svg>",
    "running": "<svg viewBox='0 0 24 24' class='pt-ic pt-spin'><path d='M12 3a9 9 0 1 1-9 9'/></svg>",
    "pending": "",
}


def _steps_html(record) -> str:
    ev = record.events if record else []
    kinds = [e.kind for e in ev]

    def has(*k):
        return any(x in kinds for x in k)

    reg = _regression_events(record)
    critic = next((e.detail for e in reversed(ev) if e.kind == "critic_review"), {})
    proposed = next((e.detail for e in reversed(ev) if e.kind == "fix_proposed"), {})
    steps = next((e.detail.get("step", 0) for e in reversed(ev) if e.kind == "step"), 0)
    epdone = next((e.detail for e in reversed(ev)
                   if e.kind in ("episode_done", "trial_done")), {})
    wall = int(epdone["wall_ms"]) / 1000 if epdone.get("wall_ms") else 0

    s1 = "done" if has("browser_started", "trial_started", "stage") else (
        "running" if has("waiting_browser") else "pending")
    s2 = "done" if has("episode_done", "trial_done") else ("running" if has("step") else "pending")
    s3 = "done" if has("critic_review") else ("running" if has("read_sources", "llm_started") else "pending")
    s4 = "done" if has("fix_proposed", "fix_applied") else ("running" if has("fix_started") else "pending")
    if reg:
        k = int(reg[-1].detail.get("done", 0))
        n = int(reg[-1].detail.get("total", 0))
        s5 = "done" if n and k >= n else "running"
        label5, sub5 = f"回归 seed {k}/{n}", ("正在执行" if s5 == "running" else "回归完成")
    else:
        s5, label5, sub5 = "pending", "回归 seed", "等待补丁批准"
    s6 = "done" if has("report_done") else ("running" if has("critic_review") else "pending")

    rows = [
        (s1, "载入游戏", (f"{_game_file_count(record.game)} files" if record
                          else "等待选择游戏")),
        (s2, "复现失败路径", (f"{steps} steps · {wall:.1f}s" if wall else
                              (f"{steps} 步" if steps else "等待试玩"))),
        (s3, "核验证据", (f"采纳 {critic.get('accepted', 0)} · 丢弃 {critic.get('rejected', 0)}"
                          if critic else "等待源码核验")),
        (s4, "生成补丁", (f"{proposed.get('proposer', '')} · {proposed.get('risk', '')} · 1 file changed"
                          if proposed else "等待修复请求")),
        (s5, label5, sub5),
        (s6, "生成最终报告", "已生成" if s6 == "done" else "等待分析完成"),
    ]
    items = "".join(
        f"<li class='{state}'><span class='pt-step-icon'>{_STEP_ICON[state]}</span>"
        f"<div><strong>{html.escape(title)}</strong><small>{html.escape(str(sub))}</small></div></li>"
        for state, title, sub in rows
    )
    return f"<ol class='pt-steps'>{items}</ol>"


def _session_status(record) -> tuple[str, str]:
    reg = _regression_events(record)
    if record.status == "running":
        if reg and int(reg[-1].detail.get("done", 0)) < int(reg[-1].detail.get("total", 0)):
            return "正在回归", "running"
        return "正在分析", "running"
    pend = [e.seq for e in record.events if e.kind == "fix_proposed"]
    resolved = [e.seq for e in record.events if e.kind in ("fix_applied", "fix_rejected")]
    if pend and (not resolved or max(pend) > max(resolved)):
        return "等待补丁审批", "review"
    return {"succeeded": ("已完成", "done"), "failed": ("失败", "failed"),
            "cancelled": ("已取消", "done")}.get(record.status, (record.status, ""))


def _session_when(record) -> str:
    from datetime import datetime, timezone
    stamp = record.finished_at or record.started_at
    try:
        dt = datetime.fromisoformat(stamp)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        delta = datetime.now(timezone.utc) - dt
        minutes = int(delta.total_seconds() // 60)
        if minutes < 1:
            return "刚刚"
        if minutes < 60:
            return f"{minutes} 分钟前"
        if minutes < 60 * 24:
            return f"{minutes // 60} 小时前"
        return f"{dt.month} 月 {dt.day} 日"
    except (ValueError, TypeError):
        return record.started_at[11:19]


def _png_size(data: bytes) -> tuple[int, int]:
    if data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) >= 24:
        import struct
        w, h = struct.unpack(">II", data[16:24])
        return int(w), int(h)
    return 0, 0


def _frame_html(record) -> str:
    if record is None:
        return ""
    frame = next((e.detail.get("frame") for e in record.events
                  if e.kind == "defect" and e.detail.get("frame")), None)
    if not frame:
        return ""
    path = pathlib.Path(frame)
    if not path.is_file():
        return ""
    data = path.read_bytes()
    w, h = _png_size(data)
    sha = hashlib.sha256(data).hexdigest()
    return (
        "<div class='pt-frame'>"
        f"<div class='pt-frame-bar'><strong>{html.escape(record.game)} · 失败帧</strong></div>"
        f"<img src='/gradio_api/file={html.escape(path.as_posix(), quote=True)}' alt='缺陷失败帧截图'>"
        f"<div class='pt-frame-meta'><span>png · {w} × {h}</span>"
        f"<span>hash {sha[:6]}…{sha[-4:]}</span></div></div>"
    )


def _artifact_paths(record) -> list[tuple[str, str, pathlib.Path]]:
    if record is None:
        return []
    md, payload = write_export(record, WORK)
    directory = md.parent
    trace = directory / "trace.jsonl"
    trace.write_text("".join(json.dumps(vars(e), ensure_ascii=False) + "\n"
                             for e in record.events), encoding="utf-8")
    rows = [("Markdown 报告", "运行报告 · Markdown", md),
            ("JSON 报告", "运行报告 · JSON", payload)]
    if record.pack_path and pathlib.Path(record.pack_path).is_file():
        rows.append(("复现包", "可回放证据 · JSON", pathlib.Path(record.pack_path)))
    patch = directory / "patch.diff"
    if patch.is_file():
        rows.append(("补丁文件", "审批补丁 · diff", patch))
    rows.append(("trace.jsonl", "运行轨迹 · JSONL", trace))
    return rows


def _artifacts_html(record) -> str:
    rows = _artifact_paths(record)
    if not rows:
        return "<div class='panel'><p>暂无产物；发送一次分析后在这里下载。</p></div>"
    items = []
    for name, subtitle, path in rows:
        size = path.stat().st_size
        href = f"/gradio_api/file={html.escape(path.as_posix(), quote=True)}"
        items.append(
            "<div class='pt-artrow'><span class='pt-articon'>"
            "<svg viewBox='0 0 24 24' class='pt-ic'><path d='M6 3h8l4 4v14H6z'/><path d='M13 3v5h5'/></svg>"
            f"</span><div class='pt-artmeta'><strong>{html.escape(name)}</strong>"
            f"<small>{html.escape(subtitle)} · {size / 1024:.1f} KB</small></div>"
            f"<a href='{href}' download>下载</a></div>"
        )
    return "<div class='pt-artlist'>" + "".join(items) + "</div>" + _frame_html(record)


def _approval_summary_md(token) -> str:
    if token is None or getattr(token, "status", None) != "pending":
        return ""
    adds = len(token.new.splitlines())
    dels = len(token.old.splitlines())
    origin = {"llm": "模型生成", "memory": "证据记忆", "manual": "人工提供"}.get(
        token.proposer, token.proposer)
    return (f"**修复补丁已生成**\n\n来源 {origin} · 风险 {token.risk} · 文件 `{token.path}`\n\n"
            f"+{adds} −{dels}\n\n等待你的批准后应用；审批前不会改动游戏包。")


def _patch_diff_html(token) -> str:
    if token is None:
        return "<div class='panel'><p>暂无待审批补丁。</p></div>"
    lines = [f"<span class='diff-line meta'>--- {html.escape(token.path)} (old)</span>"]
    lines += [f"<span class='diff-line del'>- {html.escape(l)}</span>"
              for l in token.old.splitlines()]
    lines += [f"<span class='diff-line add'>+ {html.escape(l)}</span>"
              for l in token.new.splitlines()]
    return ("<div class='panel pt-diffview'><strong>补丁差异</strong>"
            "<pre class='diff-view'>" + "".join(lines) + "</pre></div>")


def _run_id_for_pack(pack_path: str | None) -> str | None:
    if not pack_path:
        return None
    target = pathlib.Path(pack_path).resolve()
    for rec in _RUN_STORE.list(50):
        if rec.pack_path and pathlib.Path(rec.pack_path).resolve() == target:
            return rec.run_id
    return None


def _emit_run_event(run_id: str | None, kind: str, title: str, detail: dict) -> None:
    if not run_id:
        return
    rec = _RUN_STORE.get(run_id)
    if rec is None:
        return
    _RUN_STORE.append(run_id, RunEvent(len(rec.events), time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                                       kind, title, detail, None))


def _live_log_html(record) -> str:
    if record is None:
        return "<div class='pt-live'><h4>实时事件 <span class='pt-live-badge'>LIVE</span></h4>" \
               "<p class='muted'>暂无事件。</p></div>"
    rows = []
    for event in record.events[-8:]:
        level = {"defect": "WARN", "error": "WARN"}.get(event.kind, "INFO")
        if event.kind in ("episode_done", "report_done"):
            level = "PASS"
        rows.append(
            f"<div class='pt-live-row'><span class='pt-live-t'>{html.escape(event.at[11:19])}</span>"
            f"<span class='pt-live-l pt-live-{level.lower()}'>{level}</span>"
            f"<span>{html.escape(event.title.replace('`', ''))}</span></div>"
        )
    return ("<div class='pt-live'><h4>实时事件 <span class='pt-live-badge'>LIVE</span></h4>"
            + "".join(rows) + "</div>")


def _comparison_html(a, b) -> str:
    if a is None or b is None:
        return "<div class='panel'><p>请选择两次已完成的运行进行对比。</p></div>"
    delta = RunStore.compare_records(a, b)

    def value(raw, suffix: str = "", percent: bool = False) -> str:
        if raw is None:
            return "未采集"
        return f"{raw:.1%}" if percent else f"{raw}{suffix}"

    rows = [
        ("缺陷数", value(delta["defects_a"]), value(delta["defects_b"])),
        ("状态数", value(delta["states_a"]), value(delta["states_b"])),
        ("探测深度", value(delta["horizon_a"]), value(delta["horizon_b"])),
        ("覆盖率", value(delta["coverage_a"], percent=True), value(delta["coverage_b"], percent=True)),
        ("耗时", value(delta["wall_ms_a"], " ms"), value(delta["wall_ms_b"], " ms")),
        ("Token", value(delta["tokens_a"]), value(delta["tokens_b"])),
        ("成本", value(delta["cost_a"]), value(delta["cost_b"])),
        ("结论", delta["summary_a"] or "未采集", delta["summary_b"] or "未采集"),
    ]
    body = "".join(
        f"<tr><th>{html.escape(label)}</th><td>{html.escape(str(left))}</td>"
        f"<td>{html.escape(str(right))}</td></tr>"
        for label, left, right in rows
    )
    conclusion = "结论一致" if delta["summary_a"] == delta["summary_b"] else "结论有变化"
    return (
        "<div class='panel comparison'><table><thead><tr><th>指标</th>"
        f"<th>运行 A · {html.escape(a.game)} · seed={a.seed}</th>"
        f"<th>运行 B · {html.escape(b.game)} · seed={b.seed}</th>"
        f"</tr></thead><tbody>{body}</tbody></table>"
        f"<p class='muted'>缺陷变化 {delta['defects']:+d} · {conclusion}</p></div>"
    )


def _event_message(event: dict) -> str:
    kind = event.get("type")
    if kind == "browser_started":
        return "🌐 浏览器已启动，开始试玩。"
    if kind == "waiting_browser":
        return "正在等待浏览器资源…"
    if kind == "step":
        return (f"第 {event['step']} 步：`{event['action']}` · "
                f"状态 `{event['hash'][:12]}…` · {'新状态' if event['new'] else '状态未变'}")
    if kind == "probe":
        return f"🔎 第 {event['step']} 步触发可达性探测。"
    if kind == "defect":
        return f"🔴 第 {event['step']} 步发现 `{event['kind']}`。"
    if kind == "stage":
        return "📦 已暂存上传内容，准备隔离试玩。"
    if kind == "trial_started":
        return "🧪 正在隔离环境试玩…"
    if kind == "read_sources":
        return "📖 正在读取源码与结构…"
    if kind == "llm_started":
        return "AI 正在生成体检建议与优化方案…"
    if kind == "critic_review":
        status = event.get("status")
        accepted, rejected = event.get("accepted", 0), event.get("rejected", 0)
        if status == "passed":
            return f"Critic 已复核：{accepted} 条建议的引用均可核验。"
        if status == "revised":
            return f"Critic 已复核：采纳 {accepted} 条，丢弃 {rejected} 条无法核验的建议。"
        if status == "blocked":
            return "Critic 已复核：没有可核验建议可展示。"
        if status == "no_suggestions":
            return "Critic 已复核：本次无建议可复核。"
        return "Critic 未执行：模型建议不可用。"
    if kind == "episode_done":
        return (f"🏁 试玩结束：{event.get('steps')} 步 / "
                f"{event.get('distinct_states')} 状态 / {event.get('wall_ms')} ms")
    if kind == "trial_done":
        outcome = "到达胜利结局" if event.get("reached_win") else "未到达胜利结局"
        return (f"🧪 隔离试玩结束：{event.get('steps', 0)} 步 / "
                f"{event.get('distinct_states', 0)} 状态 / {outcome}，开始整理结果。")
    if kind == "report_done":
        return "✅ 报告已生成。"
    if kind == "regression":
        done, total = event.get("done", 0), event.get("total", 0)
        seed = event.get("seed")
        if event.get("defect"):
            return f"🔴 回归 seed {seed}：{done}/{total} · 新缺陷 `{event['defect']}`。"
        if event.get("error"):
            return f"⚠️ 回归 seed {seed}：{done}/{total} · 运行出错。"
        return f"🧪 回归 seed {seed}：{done}/{total} 完成。"
    if kind == "fix_started":
        return "🔧 正在生成修复补丁…"
    if kind == "fix_proposed":
        return f"📝 补丁已生成待审批（{event.get('proposer')} · 风险 {event.get('risk')}）。"
    if kind == "fix_applied":
        return "✅ 补丁已批准并应用。" if event.get("ok") else "🔴 补丁已应用但未通过复验。"
    if kind == "fix_rejected":
        return "🚫 补丁已拒绝，游戏包未改动。"
    if kind == "busy":
        return "上一条分析还在运行，请等它完成后再发送。"
    return f"… {kind}"


_TOOL_CARDS = (
    ("载入游戏包", "▣"),
    ("复现失败路径", "▶"),
    ("核验源码与行为证据", "≡"),
    ("生成最小修复补丁", "✎"),
    ("执行回归 seed", "↻"),
)
_STATE_TEXT = {"done": ("✓", "完成"), "running": ("↻", "运行中"),
               "pending": ("·", "待执行"), "review": ("!", "待审批"),
               "rejected": ("✕", "已拒绝")}


def _timeline_meta(kind: str, game: str, file: str | None, seed: int, policy: str) -> dict:
    """工具卡 1 的真实绑定：文件数与入口 sha256 现读现算，不抄原型假数据。"""
    import zipfile

    files, entry_sha = 0, ""
    try:
        if kind == "analyze":
            gdir = GAMES_DIR / game
            files = _game_file_count(game)
            index = gdir / "index.html"
            if (gdir / "original").is_dir():
                index = gdir / "original" / "index.html"
            if index.is_file():
                entry_sha = hashlib.sha256(index.read_bytes()).hexdigest()
        elif file:
            path = pathlib.Path(file)
            entry_sha = hashlib.sha256(path.read_bytes()).hexdigest()
            if path.suffix.lower() == ".zip":
                with zipfile.ZipFile(path) as zf:
                    files = len(zf.namelist())
            else:
                files = 1
    except (OSError, ValueError, zipfile.BadZipFile):
        pass
    return {"game": game if kind == "analyze" else "上传内容", "seed": seed,
            "policy": policy, "files": files, "entry_sha": entry_sha, "pack_sha": "",
            "sandbox": ("Linux · seccomp · 网络隔离" if sys.platform == "linux"
                        else "Windows · 回环预览 · 无隔离")}


def _card_dur(events: list[dict], start_kind: str, end_kind: str) -> str:
    """卡片耗时＝首尾真实事件时间戳之差（秒级实测，未测量显示 —）。"""
    from datetime import datetime

    def stamp(kind):
        ev = next((e for e in events if e.get("type") == kind and e.get("_at")), None)
        if ev is None:
            return None
        try:
            return datetime.fromisoformat(ev["_at"])
        except ValueError:
            return None

    a, b = stamp(start_kind), stamp(end_kind)
    if a is None or b is None or b < a:
        return "—"
    return f"{(b - a).total_seconds():.1f}s"


def _tool_card(title: str, icon: str, sub: str, state: str, dur: str,
               desc: str, mono: str, fold: str = "", open_card: bool = True) -> str:
    glyph, text = _STATE_TEXT[state]
    return (
        f"<details class='pt-tool{' open' if open_card else ''}'>"
        f"<summary><span class='pt-tool-ic'>{icon}</span>"
        f"<span class='pt-tool-label'><strong>{html.escape(title)}</strong>"
        f"<small>{html.escape(sub)}</small></span>"
        f"<span class='pt-tool-state {state}'>{glyph} {text}</span>"
        f"<span class='pt-duration'>{html.escape(dur)}</span></summary>"
        f"<div class='pt-tool-detail'>{html.escape(desc)}<code>{html.escape(mono)}</code>"
        f"{fold}</div></details>"
    )


def _fold(cls: str, label: str, rows: list[str]) -> str:
    if not rows:
        return ""
    body = "".join(f"<div class='pt-fold-row'>{html.escape(r)}</div>" for r in rows)
    return (f"<details class='pt-fold {cls}'><summary>{html.escape(label)}</summary>"
            f"<div class='pt-fold-body'>{body}</div></details>")


def _tool_timeline_html(events: list[dict], meta: dict) -> str:
    """聊天高层工具卡序列：五卡＋缺陷卡，全部读数来自真实事件/产物/哈希。"""
    kinds = [e.get("type") for e in events]

    def has(*k):
        return any(x in kinds for x in k)

    def last(k):
        return next((e for e in reversed(events) if e.get("type") == k), None)

    steps = [e for e in events if e.get("type") == "step"]
    probes = [e for e in events if e.get("type") == "probe"]
    defect = last("defect")
    epdone = last("episode_done") or last("trial_done")
    critic = last("critic_review") or {}
    fixp, fixa = last("fix_proposed"), last("fix_applied")
    fixr, fixs = last("fix_rejected"), last("fix_started")
    regs = [e for e in events if e.get("type") == "regression"]
    files = meta.get("files", 0)
    pack_sha = meta.get("pack_sha") or ""
    entry_sha = meta.get("entry_sha") or ""
    sha_chip = (f"pack_sha256={pack_sha[:12]}…" if pack_sha
                else (f"entry_sha256={entry_sha[:12]}…" if entry_sha else "sha256=待绑定"))

    s1 = "done" if has("browser_started", "trial_started", "stage") else (
        "running" if has("waiting_browser") else "pending")
    c1 = _tool_card(
        _TOOL_CARDS[0][0], _TOOL_CARDS[0][1],
        f"{meta.get('game', '')} · {files} files · sha256 已绑定" if entry_sha or pack_sha
        else f"{meta.get('game', '')} · 等待载入",
        s1, _card_dur(events, "waiting_browser", "browser_started"),
        f"游戏包通过路径、体积与静态资源检查；运行环境：{meta.get('sandbox', '')}。",
        f"{sha_chip} · files={files}", open_card=s1 != "pending")

    nsteps = int(epdone.get("steps", len(steps))) if epdone else len(steps)
    witness = defect.get("kind") if defect else "none"
    replay = ("pack_saved" if pack_sha else ("待校验" if epdone else "运行中"))
    outcome = ""
    if epdone and "reached_win" in epdone:
        outcome = " · 到达胜利结局" if epdone.get("reached_win") else " · 未到达胜利结局"
    s2 = "done" if epdone else ("running" if has("step", "browser_started", "trial_started")
                               else "pending")
    step_rows = [f"第 {e.get('step')} 步 · {e.get('action')} · {str(e.get('hash', ''))[:12]}… · "
                 f"{'新状态' if e.get('new') else '状态未变'}" for e in steps]
    step_rows += [f"第 {e.get('step')} 步 · 可达性探测" for e in probes]
    c2 = _tool_card(
        _TOOL_CARDS[1][0], _TOOL_CARDS[1][1],
        f"seed {meta.get('seed')} · {nsteps} 步 · witness={witness}{outcome}",
        s2, (f"{int(epdone.get('wall_ms', 0)) / 1000:.1f}s" if epdone
             else _card_dur(events, "browser_started", "step")),
        "同一初始状态与动作序列可稳定复现；逐 step 明细收在下方折叠区。"
        if epdone else "正在隔离环境逐步试玩并记录状态指纹。",
        f"witness={witness} · steps={nsteps} · replay={replay}",
        fold=_fold("pt-fold-steps", f"逐 step 明细（{len(step_rows)}）", step_rows),
        open_card=s2 != "pending")

    accepted = int(critic.get("accepted", 0))
    rejected = int(critic.get("rejected", 0))
    s3 = "done" if has("critic_review") else (
        "running" if has("read_sources", "llm_started") else "pending")
    c3 = _tool_card(
        _TOOL_CARDS[2][0], _TOOL_CARDS[2][1],
        f"Critic 复核 · {accepted} 条建议保留 · {rejected} 条拒绝" if has("critic_review")
        else "等待源码与行为轨迹核验",
        s3, _card_dur(events, "read_sources", "critic_review"),
        "只允许引用本次上下文中的真实源码与真实动作轨迹；被拒建议不会进入报告。",
        f"source_refs={int(critic.get('source_refs', 0))} · "
        f"behavior_refs={int(critic.get('behavior_refs', 0))} · rejected={rejected}",
        open_card=s3 != "pending")

    if fixa:
        s4 = "done" if fixa.get("ok") else "rejected"
    elif fixr:
        s4 = "rejected"
    elif fixp:
        s4 = "review"
    elif fixs:
        s4 = "running"
    else:
        s4 = "pending"
    adds = int(fixp.get("adds", 0)) if fixp else 0
    dels = int(fixp.get("dels", 0)) if fixp else 0
    patch_path = str(fixp.get("path", "")) if fixp else ""
    c4 = _tool_card(
        _TOOL_CARDS[3][0], _TOOL_CARDS[3][1],
        (f"+{adds} -{dels} · {pathlib.Path(patch_path).name} · 等待审批后应用"
         if fixp else "等待修复请求"),
        s4, _card_dur(events, "fix_started", "fix_proposed"),
        ("补丁已批准并应用，复验读数见运行记录。" if fixa else
         "补丁已拒绝，游戏包未改动。" if fixr else
         "补丁只改最小必要行；审批前不会改动游戏包。" if fixp else
         "复现包就绪后可在对话流发起修复请求。"),
        (f"+{adds} -{dels} · {pathlib.Path(patch_path).name}" if fixp
         else "files_changed=0"),
        open_card=s4 != "pending")

    if regs:
        k = int(regs[-1].get("done", 0))
        n = int(regs[-1].get("total", 0))
        s5 = "done" if n and k >= n else "running"
        sub5 = f"{k} / {n} 完成 · 当前 seed {regs[-1].get('seed')}"
        mono5 = f"done={k}/{n} · errors={sum(1 for e in regs if e.get('error'))}"
        reg_rows = [f"seed={e.get('seed')} · "
                    + (f"新缺陷 {e.get('defect')}" if e.get("defect")
                       else "运行出错" if e.get("error") else "通过")
                    for e in regs]
        dur5 = _card_dur(regs, "regression", "regression") if len(regs) > 1 else "—"
        fold5 = _fold("pt-fold-reg", f"逐 seed 结果（{len(regs)}）", reg_rows)
    else:
        s5, sub5, mono5, dur5, fold5 = "pending", "等待补丁批准", "done=0/0", "—", ""
    c5 = _tool_card(
        _TOOL_CARDS[4][0], _TOOL_CARDS[4][1], sub5, s5, dur5,
        "每个回归 seed 重跑同一缺陷路径；新增缺陷或崩溃都保留为失败分母。",
        mono5, fold=fold5, open_card=s5 != "pending")

    finding = ""
    if defect:
        kind = str(defect.get("kind", ""))
        badge = "复现包已生成" if pack_sha else "检测器判定"
        sig = str(defect.get("signature") or "")
        finding = (
            "<div class='pt-finding'><div class='pt-finding-head'>"
            f"<span class='pt-sev'>{html.escape(kind)}</span>"
            f"<strong>{html.escape(kind)} · 第 {defect.get('step')} 步</strong>"
            f"<span class='pt-evidence-badge'>✓ {badge}</span></div>"
            f"<p>{html.escape(sig) if sig else '失败路径由确定性检测器在本步判定开火。'}</p>"
            f"<div class='pt-code-ref'><code>witness={html.escape(kind)} · "
            f"step={defect.get('step')}</code></div></div>"
        )

    now = time.strftime("%H:%M")
    chips = "".join(
        f"<span class='pt-chip'>{html.escape(c)}</span>"
        for c in (f"游戏包 {meta.get('game', '')}", str(meta.get("policy", "")),
                  f"seed {meta.get('seed')}", "证据约束已开启"))
    return (
        "<div class='pt-session-intro'><div class='pt-eyebrow'>HTML5 QA / FIX AGENT</div>"
        f"<h2>{html.escape(str(meta.get('game', '')))} 试玩会话</h2>"
        "<p>过程与证据实时写入本对话流；结论、产物与运行状态在右栏检查器。</p>"
        f"<div class='pt-intro-chips'>{chips}</div></div>"
        f"<div class='pt-toolcard'><div class='pt-msg-head'><span class='pt-avatar'>P</span>"
        f"<strong>PlayTest</strong><time>{now}</time></div>"
        f"{c1}{c2}{c3}{c4}{c5}{finding}</div>"
    )


def _refresh_timeline_chat(state, request: gr.Request | None = None):
    """修复/审批动作后，用运行记录重渲染该会话最后一张工具卡消息。"""
    chat_id = getattr(request, "session_hash", None)
    run_id = (state or {}).get("_run_id")
    meta = (state or {}).get("_tl_meta")
    if not chat_id or not run_id or not meta:
        return gr.skip()
    with _CHAT_STATE_LOCK:
        canonical = _CHAT_CANONICAL_HISTORIES.get(chat_id)
        history = list(canonical) if canonical is not None else None
    if history is None:
        return gr.skip()
    idx = next((i for i in range(len(history) - 1, -1, -1)
                if isinstance(history[i].get("content"), str)
                and history[i]["content"].startswith("<div class='pt-session-intro'>")), None)
    if idx is None:
        return gr.skip()
    history[idx]["content"] = _tool_timeline_html(_record_events(run_id), meta)
    _store_canonical_history(chat_id, history)
    return history


@_thread_affine
def stream_action(kind: str, game: str, file: str | None, url: str | None,
                  history: list | None, state: dict | None, session_key: str | None = None,
                  _stream_cancel: threading.Event | None = None,
                  arm: str | None = None, policy: str = "curiosity",
                  seed: int = 20261105):
    seed = 20261105 if seed is None else int(seed)
    history = list(history or [])
    state = dict(state or {})
    state.pop("_pack_path", None)
    chat_id = session_key or state.setdefault("_chat_id", uuid.uuid4().hex)
    events: queue.Queue = queue.Queue()
    label = "分析当前选中的游戏" if kind == "analyze" else "分析上传的游戏"
    global _CHAT_TASK_OWNER, _CHAT_TASK_WORKER
    with _CHAT_STATE_LOCK:
        canonical = _CHAT_CANONICAL_HISTORIES.get(chat_id)
        if canonical is not None:
            history = list(canonical)
        acquired = _CHAT_TASK_LOCK.acquire(blocking=False)
        if not acquired:
            # 页面关闭后旧生成器可能来不及走 finally：worker 已结束却没有释放
            # 全局锁。此时静默 return 会让新会话永远看不到任何输出。
            owner, worker = _CHAT_TASK_OWNER, _CHAT_TASK_WORKER
            if (owner is not None and owner != chat_id
                    and worker is not None and not worker.is_alive()):
                try:
                    _CHAT_TASK_LOCK.release()
                except RuntimeError:
                    pass
                _CHAT_TASK_OWNER = _CHAT_TASK_WORKER = None
                acquired = _CHAT_TASK_LOCK.acquire(blocking=False)
        if not acquired:
            active_events = _CHAT_ACTIVE_EVENTS.get(chat_id)
            if active_events is not None:
                active_events.put({"type": "busy"})
            else:
                history.append({"role": "assistant", "content": "上一条分析还在运行，请等它完成后再发送。"})
                _store_canonical_history(chat_id, history)
                yield history, state
            return
        _CHAT_TASK_OWNER = chat_id
        _CHAT_OUTPUT_EPOCHS[chat_id] = _CHAT_OUTPUT_EPOCHS.get(chat_id, 0) + 1
        _CHAT_ACTIVE_HISTORIES[chat_id] = history
        _CHAT_ACTIVE_EVENTS[chat_id] = events
    if not acquired:
        with _chat_publish_lock(chat_id):
            history.append({"role": "user", "content": label})
            history.append({"role": "assistant", "content": "上一条分析还在运行，请等它完成后再发送。"})
            _store_canonical_history(chat_id, history)
            yield history, state
        return
    turn_start = len(history)
    meta = _timeline_meta(kind, game, file, seed, policy)
    state["_tl_meta"] = meta
    timeline_idx: int | None = None
    result_box: dict[str, Any] = {}
    cancel_event = _stream_cancel or threading.Event()
    with _CHAT_STATE_LOCK:
        _CHAT_CANCEL_EVENTS[chat_id] = cancel_event
    thread = None
    started = False
    released = False
    release_guard = threading.Lock()
    busy_seen = False

    run_record = None
    run_seq = 0

    def emit(event: dict) -> None:
        nonlocal run_seq
        if not cancel_event.is_set():
            if event.get("type") != "metric":
                events.put(event)
            if run_record is not None:
                _RUN_STORE.append(run_record.run_id, RunEvent(
                    run_seq, time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                    str(event.get("type", "event")), _event_message(event),
                    event, None,
                ))
                run_seq += 1

    def release_lock() -> None:
        nonlocal released
        with release_guard:
            if released:
                return
            released = True
        global _CHAT_TASK_OWNER, _CHAT_TASK_WORKER
        try:
            _CHAT_TASK_LOCK.release()
        except RuntimeError:
            pass
        _CHAT_TASK_OWNER = _CHAT_TASK_WORKER = None

    def release_after_worker() -> None:
        thread.join()
        release_lock()

    def publish() -> None:
        _store_canonical_history(chat_id, history)

    def refresh_from_canonical() -> None:
        with _CHAT_STATE_LOCK:
            canonical = _CHAT_CANONICAL_HISTORIES.get(chat_id)
            if canonical is not None:
                history[:] = canonical

    def refresh_final_snapshot() -> None:
        while True:
            with _CHAT_STATE_LOCK:
                before = _CHAT_OUTPUT_EPOCHS.get(chat_id, 0)
            refresh_from_canonical()
            with _CHAT_STATE_LOCK:
                if _CHAT_OUTPUT_EPOCHS.get(chat_id, 0) == before:
                    return

    def finish() -> None:
        nonlocal busy_seen
        with _CHAT_STATE_LOCK:
            while not busy_seen:
                try:
                    event = events.get_nowait()
                except queue.Empty:
                    break
                if isinstance(event, dict) and event.get("type") == "busy":
                    busy_seen = True
            current_turn_has_busy = any(
                message.get("content") == _event_message({"type": "busy"})
                for message in history[turn_start:]
            )
            if busy_seen and not current_turn_has_busy:
                history.append({"role": "assistant", "content": _event_message({"type": "busy"})})
            publish()
            if _CHAT_ACTIVE_HISTORIES.get(chat_id) is history:
                _CHAT_ACTIVE_HISTORIES.pop(chat_id, None)
            if _CHAT_ACTIVE_EVENTS.get(chat_id) is events:
                _CHAT_ACTIVE_EVENTS.pop(chat_id, None)
        release_lock()

    def job() -> None:
        nonlocal run_record
        global _LAST_PACK_PATH
        _LAST_PACK_PATH = None
        run_record = _RUN_STORE.create(game if kind == "analyze" else "upload", seed)
        state["_run_id"] = run_record.run_id
        try:
            if kind == "analyze":
                report = do_analyze(game, progress=emit, cancelled=cancel_event.is_set,
                                    arm=arm, policy=policy, seed=seed,
                                    runtime=_analysis_runtime())
            else:
                report = do_analyze_upload(file, url, progress=emit, cancelled=cancel_event.is_set,
                                           policy=policy, seed=seed)
            from .analyze import AnalysisOutcome
            result_box["outcome"] = AnalysisOutcome(report, _LAST_PACK_PATH)
            status = "cancelled" if cancel_event.is_set() or report == "已取消" else "succeeded"
            _RUN_STORE.finish(run_record.run_id, status, report[:400], _LAST_PACK_PATH)
        except Exception as exc:  # noqa: BLE001 - 事件流不能把后台异常吞成空白
            result_box["error"] = f"{type(exc).__name__}: {exc}"[:200]
            if run_record is not None:
                _RUN_STORE.finish(run_record.run_id, "failed", result_box["error"])
        finally:
            events.put(None)
            if cancel_event.is_set():
                release_lock()

    try:
        with _chat_publish_lock(chat_id):
            history.append({"role": "user", "content": label})
            publish()
            yield history, state
        thread = threading.Thread(target=job, daemon=True)
        _CHAT_TASK_WORKER = thread
        try:
            thread.start()
            started = True
        except Exception as exc:  # noqa: BLE001 - 启动失败也要在对话里明确反馈
            history.append({"role": "assistant", "content": f"❌ 无法启动分析任务：{exc}"})
            finish()
            with _chat_publish_lock(chat_id):
                refresh_final_snapshot()
                yield history, state
            return
        last_update = time.monotonic()
        while True:
            try:
                event = events.get(timeout=0.2)
            except queue.Empty:
                if not thread.is_alive():
                    break
                if time.monotonic() - last_update >= _CHAT_HEARTBEAT_SECONDS:
                    with _chat_publish_lock(chat_id):
                        history.append({"role": "assistant", "content": "AI 仍在分析，请稍候…"})
                        last_update = time.monotonic()
                        publish()
                        yield history, state
                continue
            if event is None:
                break
            if event.get("type") == "busy":
                busy_seen = True
                with _chat_publish_lock(chat_id):
                    history.append({"role": "assistant", "content": _event_message(event)})
                    last_update = time.monotonic()
                    publish()
                    yield history, state
                continue
            with _chat_publish_lock(chat_id):
                # 高层工具卡：同一条消息随真实事件更新，不再逐 step 平铺 flooding。
                content = _tool_timeline_html(
                    _record_events(run_record.run_id if run_record else None), meta)
                if timeline_idx is None:
                    history.append({"role": "assistant", "content": content})
                    timeline_idx = len(history) - 1
                else:
                    history[timeline_idx]["content"] = content
                last_update = time.monotonic()
                publish()
                yield history, state
        if started:
            thread.join()
        if "error" in result_box:
            history.append({"role": "assistant", "content": f"❌ {result_box['error']}"})
        else:
            outcome = result_box["outcome"]
            if outcome.pack_path:
                try:
                    meta["pack_sha"] = hashlib.sha256(
                        pathlib.Path(outcome.pack_path).read_bytes()).hexdigest()
                except OSError:
                    pass
            if timeline_idx is not None:
                history[timeline_idx]["content"] = _tool_timeline_html(
                    _record_events(run_record.run_id if run_record else None), meta)
            history.append({"role": "assistant", "content": outcome.report})
            state["_pack_path"] = outcome.pack_path
        finish()
        with _chat_publish_lock(chat_id):
            refresh_final_snapshot()
            yield history, state
    finally:
        cancel_event.set()
        if started and thread.is_alive():
            try:
                threading.Thread(target=release_after_worker, daemon=True).start()
            except Exception:
                pass
        else:
            release_lock()
        with _CHAT_STATE_LOCK:
            if _CHAT_ACTIVE_HISTORIES.get(chat_id) is history:
                _CHAT_ACTIVE_HISTORIES.pop(chat_id, None)
            if _CHAT_ACTIVE_EVENTS.get(chat_id) is events:
                _CHAT_ACTIVE_EVENTS.pop(chat_id, None)
            if _CHAT_CANCEL_EVENTS.get(chat_id) is cancel_event:
                _CHAT_CANCEL_EVENTS.pop(chat_id, None)


def stream_action_with_pack(kind: str, game: str, file: str | None, url: str | None,
                            history: list | None, state: dict | None,
                            session_key: str | None = None, arm: str | None = None,
                            policy: str = "curiosity", seed: int = 20261105):
    for next_history, next_state in stream_action(
            kind, game, file, url, history, state, session_key=session_key,
            arm=arm, policy=policy, seed=seed):
        yield next_history, next_state, next_state.get("_pack_path")


def _stream_analyze(game, file, url, history, state, arm=None, policy="curiosity",
                    seed=20261105, request: gr.Request | None = None):
    yield from stream_action_with_pack("analyze", game, file, url, history, state,
                                       session_key=request.session_hash if request else None,
                                       arm=arm, policy=policy, seed=seed)


def _stream_upload(game, file, url, history, state, arm=None, policy="curiosity",
                   seed=20261105, request: gr.Request | None = None):
    yield from stream_action_with_pack("upload", game, file, url, history, state,
                                       session_key=request.session_hash if request else None,
                                       arm=arm, policy=policy, seed=seed)


def _stream_send(text, game, file, url, history, state, arm=None, policy="curiosity",
                 seed=20261105, request: gr.Request | None = None):
    text = (text or "").strip()
    session_key = request.session_hash if request else None

    if text == "分析当前游戏":
        yield from stream_action_with_pack("analyze", game, file, url, history, state,
                                           session_key=session_key, arm=arm, policy=policy,
                                           seed=seed)
    elif text.startswith(("http://", "https://")):
        yield from stream_action_with_pack("upload", game, None, text, history, state,
                                           session_key=session_key, arm=arm, policy=policy,
                                           seed=seed)
    elif file is not None or (url or "").strip():
        yield from stream_action_with_pack("upload", game, file, url, history, state,
                                           session_key=session_key, arm=arm, policy=policy,
                                           seed=seed)
    else:
        yield from stream_action_with_pack("analyze", game, file, url, history, state,
                                           session_key=session_key, arm=arm, policy=policy,
                                           seed=seed)


_BENCH_DOC = (
    "## 用大白话讲，AI 能找出这 5 类问题\n\n"
    "| 问题 | 通俗解释 | 专业代号 |\n|---|---|---|\n"
    "| 崩溃 | 游戏直接报错 / 闪退 | `crash` |\n"
    "| 违反规则 | 违反了游戏自己声明的规则（如血量变负） | `invariant_violation` |\n"
    "| 卡死 | 赢不了也死不掉，像走进死胡同 | `softlock` |\n"
    "| 赢不了 | 能到的结局全是失败，努力也没用 | `unwinnable` |\n"
    "| 按钮没反应 | 看着能点、点了没反应，功能没接上 | `ui_dead_end` |\n\n"
    "下面是给开发者看的精确判据（普通用户可跳过）。\n\n"
    "## 缺陷分类\n\n"
    "| kind | 判据 | 需要声明 |\n|---|---|---|\n"
    "| `crash` | 未捕获异常 / 页面错误上升 | — |\n"
    "| `invariant_violation` | 作者声明的不变量被违反 | `invariants()` |\n"
    "| `softlock` | horizon 内到不了任何终局：赢不了也死不掉 | `snapshot/restore` + `key` |\n"
    "| `unwinnable` | 可达终局全为失败 | 同上 |\n"
    "| `ui_dead_end` | 控件可见可点，派发后指纹不变（含 40 帧二次确认），且整条 click 链上量不到监听器 | 兜底模式 |\n\n"
    "🔴 探测被 horizon 或预算截断时**只报『该深度内未找到』，不断言『不存在赢的路径』**。\n\n"
    "## 完整跑法\n"
    "```bash\npython -m playtest.cli scan games/maze-exit --seeds 20261105\n"
    "python -m playtest.cli replay out/scan/<pack>.json   # 不可复现则退出码 1，可进 CI\n"
    "python -m benchmark.run                              # 两臂对照的基准表\n```"
)

_INTEGRATE_DOC = (
    "## 接入：两种模式\n\n"
    "**注册模式（实测中位数 29 行）** —— 高保真：\n"
    "```js\nwindow.__GSPP__.register({\n"
    "  meta: { id: 'my-game', ticksPerAction: 6 },\n"
    "  reset: () => newGame(),\n"
    "  read:  () => ({ level: G.level, score: G.score, hp: G.hp }),\n"
    "  actions: () => [{ name: 'jump' }, { name: 'wait' }],\n"
    "  apply: (a) => a.name === 'jump' && tryJump(),\n"
    "  isOver: (s) => s.hp <= 0 || s.won, isWin: (s) => !!s.won,\n"
    "  key: (s) => ({ level: s.level, hp: s.hp }),   // 状态等价投影\n"
    "  snapshot: () => G.serialize(), restore: (st) => G.loadFrom(st)\n});\n```\n\n"
    "注册块行数**已实测**：11–48 行（中位数 29），非空非注释 11–44 行；"
    "现读 `python tools/adapter_linecount.py`（限定词不算测量，旧稿那句「约 20」已撤）。\n\n"
    "**兜底模式（0 行）** —— 什么都没写的游戏自动降级："
    "从可见文本、按钮 disabled 集合、输入框值、canvas 降采样像素指纹推断状态；"
    "从可交互元素 + 常用键集推断动作。本仓库 `games/clicker-quest/` 一行协议都没接，"
    "工具照样能发现那个没有 handler 的按钮并产出可回放复现包。\n\n"
    "## 已知限制（诚实清单）\n"
    "1. 虚拟时钟把时间量化到帧栅格 ⇒ 依赖真实墙钟做手感的（节拍、连招窗口）保真度下降。\n"
    "2. `crypto.getRandomValues` 不受种子控制 ⇒ 用它随机的游戏**不可复现**，工具会明说。\n"
    "3. WebGL canvas 像素指纹跨 GPU 未必逐位一致 ⇒ 兜底模式跨机复现强度弱于注册模式。\n"
    "4. 可达性探测受 horizon/预算限制；截断时不下强结论。\n"
    "5. 状态里带单调计数器又没声明 `key` 的游戏，探测会截断而非误判 —— 宁可不报也不乱报。\n"
    "6. iframe 内游戏需把 URL 指向内层 frame；跨域 iframe 不支持。"
)


def _sessions_html(query: str = "") -> str:
    rows = []
    q = (query or "").strip().lower()
    for record in _RUN_STORE.list(12):
        label = f"{record.game} {record.status}"
        if q and q not in label.lower():
            continue
        status_line, tone = _session_status(record)
        when = _session_when(record)
        rows.append(
            f"<div class='pt-sess pt-session'><span class='pt-dot {tone}'></span>"
            f"<div><div class='pt-session-name'>{html.escape(record.game)}</div>"
            f"<div class='pt-session-meta'>{html.escape(status_line)} · "
            f"{html.escape(when)}</div></div></div>"
        )
        if len(rows) >= 4:
            break
    return "".join(rows) or "<div class='pt-session-meta'>暂无匹配会话；发送一次分析后在这里查看。</div>"


def _share_run(run_id: str | None) -> str:
    if not run_id:
        return "先完成一次分析，再分享该运行的报告与复现包。"
    return (f"运行 `{run_id}` 的报告 / 复现包 / Issue 草稿可在「产物」「差异」页签导出；"
            "公开分享链接以部署后的创空间地址为准，本地预览不冒充公开链接。")


def _new_session():
    return ([{"role": "assistant", "content": _CHAT_EMPTY_GUIDE}], None, None, "")


def build() -> gr.Blocks:
    names = game_names()
    arms = [(lbl, val) for lst in ARMS.values() for (lbl, val) in lst]

    with gr.Blocks(title="PlayTest · AI 试玩员", delete_cache=(300, 1800)) as demo:
        gr.HTML(_header_html())
        with gr.Row(elem_classes=["pt-topactions"]):
            share_btn = gr.Button("分享", elem_classes=["pt-topbtn"])
            top_export_btn = gr.Button("导出", variant="primary", elem_classes=["pt-topbtn"])
        with gr.Row(elem_classes=["console", "agent-console"]):
            with gr.Column(scale=1, elem_classes=["rail", "rail-left", "pt-sidebar"]):
                new_session_btn = gr.Button("新建试玩", elem_classes=["pt-new"],
                                            elem_id="pt-new-btn")
                session_search = gr.Textbox(placeholder="搜索会话", show_label=False,
                                            elem_id="pt-search")
                with gr.Column(elem_classes=["pt-nav"]):
                    with gr.Row(elem_classes=["pt-navrow"]):
                        nav_work = gr.Button("工作台", elem_classes=["pt-navbtn"])
                    with gr.Row(elem_classes=["pt-navrow"]):
                        nav_runs = gr.Button("运行历史", elem_classes=["pt-navbtn"])
                        nav_runs_count = gr.HTML(
                            f"<span class='pt-navcount'>{len(_run_choices())}</span>",
                            elem_classes=["pt-navcount-wrap"])
                    with gr.Row(elem_classes=["pt-navrow"]):
                        nav_games = gr.Button("游戏库", elem_classes=["pt-navbtn"])
                    with gr.Row(elem_classes=["pt-navrow"]):
                        nav_fix = gr.Button("修复审查", elem_classes=["pt-navbtn"])
                        nav_fix_count = gr.HTML(
                            f"<span class='pt-navcount alert'>"
                            f"{_pending_review_count(_RUN_STORE.list(20))}</span>",
                            elem_classes=["pt-navcount-wrap"])
                gr.HTML("<div class='rail-title'>最近会话</div>")
                sessions = gr.HTML(_sessions_html(), elem_classes=["pt-sessions"])
                gr.HTML(_sandbox_html(), elem_classes=["pt-envwrap"])
                settings_btn = gr.Button("设置与文档", elem_classes=["pt-navbtn", "pt-settings"])
                # 收纳：旧控制面板移到首屏折叠线以下（沙箱脚注＋设置之后），包进可折叠 Accordion。
                # 默认展开而非闭合：闭合会把控件移出 innerText 与命中测试，破坏 release_ui 的
                # 首屏文案门与上传点击 e2e（断言不可改）；展开但置于折叠线以下同样得到干净首屏。
                with gr.Accordion("高级设置", open=True, elem_classes=["pt-advanced"]):
                    gr.HTML("<div class='rail-title'>分析上下文</div>")
                    analysis_game = gr.Dropdown(["2048"] + [g for g in names if g != "2048"],
                                                value="2048", label="分析的游戏", interactive=True,
                                                info="选一个游戏让 AI 试玩＋读码分析。2048 是 MIT 精品演示，零接入即可分析。")
                    gr.HTML("<div class='rail-title'>高级选项 · 臂/策略/种子</div>")
                    arm = gr.Dropdown(arms, value="?maxgap=6", label="缺陷臂", interactive=True,
                                      info="要不要故意埋个 bug 来演示？「有缺陷臂」=已埋 bug，看 AI 能否找出；「干净臂」=正常游戏，AI 应报告没问题。")
                    policy = gr.Dropdown(sorted(POLICIES), value="curiosity", label="策略", interactive=True,
                                         info="AI 用什么思路玩：curiosity 好奇探索（推荐）· clue 按线索 · random 随机 · llm 靠大模型（需配置端点）。")
                    seed = gr.Number(value=20261105, precision=0, label="随机种子", interactive=True,
                                     info="重玩编号：同一数字=同一种玩法可精确重放；换个数字=换种玩法再找。")
                    gr.HTML("<div class='rail-title'>上传你的游戏</div>")
                    upload_file = gr.File(label="游戏 HTML 或 zip", file_types=[".html", ".zip"],
                                          file_count="single", elem_id="pt-upload")
                    upload_url = gr.Textbox(label="或游戏 URL", placeholder="https://你的游戏地址")
                    upload_btn = gr.Button("上传并分析", elem_classes=["step-btn", "step-2"])
                    gr.HTML("<div class='rail-title'>演示场景</div>")
                    preset_hint = gr.Markdown("点下面任一演示，再在对话里输入「分析当前游戏」。",
                                              elem_classes=["preset-hint"])
                    preset_btns = []
                    for label, g, a, p, s, hint in _PRESETS:
                        preset_btns.append((gr.Button(label, elem_classes=["preset-btn"]), (g, a, p, s, hint)))
            with gr.Column(scale=4, elem_classes=["stage-col", "chat-core"]):
                chat_state = gr.State({})
                pack_state = gr.State(None)
                chatbot = gr.Chatbot(
                    [{"role": "assistant", "content": _CHAT_EMPTY_GUIDE}],
                    label="AI 试玩对话", height=600, elem_classes=["panel"],
                    sanitize_html=True, allow_tags=False)
                restore_btn = gr.Button("恢复上次会话", elem_classes=["pt-restore"], visible=False)
                with gr.Column(visible=False, elem_classes=["pt-approval"]) as approval_card:
                    approval_summary = gr.Markdown("", elem_classes=["pt-approval-summary"])
                    with gr.Row(elem_classes=["pt-approval-actions"]):
                        view_diff_btn = gr.Button("查看差异", elem_classes=["pt-approval-view"])
                        reject_btn = gr.Button("拒绝", elem_classes=["step-btn", "step-2"],
                                               interactive=False)
                        approve_btn = gr.Button("批准并应用", variant="primary",
                                                elem_classes=["step-btn", "step-3"],
                                                interactive=False)
                with gr.Column(elem_classes=["pt-composer"]):
                    chat_input = gr.Textbox(placeholder="让 PlayTest 继续分析、复现或修复…",
                                            show_label=False, elem_id="chat-input")
                    with gr.Row(elem_classes=["pt-composer-bar"]):
                        with gr.Row(elem_classes=["pt-composer-chips"]):
                            chip_attach = gr.Button("附件", elem_classes=["pt-chip"])
                            chip_game = gr.Button("@ 游戏包", elem_classes=["pt-chip"])
                            chip_replay = gr.Button("复现", elem_classes=["pt-chip"], interactive=False)
                            chip_fix = gr.Button("修复", elem_classes=["pt-chip"], interactive=False)
                            chip_evidence = gr.Button("证据", elem_classes=["pt-chip"])
                        gr.HTML("<span class='pt-modelabel'>Agent 模式</span>")
                        send_btn = gr.Button("发送", variant="primary", elem_classes=["chat-send"])
                    gr.HTML("<div class='pt-composer-hint'><span>Enter 发送 · Shift+Enter 换行</span>"
                            "<span>本地沙箱 · 真实试玩</span></div>")
            with gr.Column(scale=1, elem_classes=["rail", "rail-right", "pt-inspector"]):
                with gr.Tabs(elem_classes=["pt-inspector-tabs"]) as inspector:
                    with gr.Tab("运行", id="run") as tab_run:
                        llm_banner = gr.Markdown(_llm_banner(), elem_classes=["status-banner", "pt-run-banner"])
                        progress = gr.HTML(_progress_html(None), elem_classes=["pt-progress-wrap"])
                        metrics = gr.HTML(_metrics_html(None), elem_classes=["pt-metrics-wrap"])
                        gr.HTML("<div class='pt-section-title'>运行步骤"
                                "<a class='pt-textbtn' href='#pt-timeline'>展开全部</a></div>")
                        steps = gr.HTML(_steps_html(None), elem_classes=["pt-steps-wrap"])
                        live_log = gr.HTML(_live_log_html(None), elem_classes=["pt-live-wrap"])
                        embed = gr.HTML(_EMPTY_STATE, label="游戏画面", elem_classes=["stage"])
                        verdict = gr.Markdown("", elem_classes=["panel"])
                        run_history = gr.Dropdown(_run_choices(), label="最近运行", interactive=True)
                        timeline = gr.HTML(_timeline_html(None), elem_classes=["panel"],
                                           elem_id="pt-timeline")
                        export_btn = gr.Button("导出报告", elem_classes=["step-btn", "step-2"])
                        export_md = gr.File(label="Markdown 报告", interactive=False,
                                            elem_classes=["pt-file-out"])
                        export_json = gr.File(label="JSON 报告", interactive=False,
                                              elem_classes=["pt-file-out"])
                        export_md.GRADIO_CACHE = str(WORK / "exports")
                        export_json.GRADIO_CACHE = str(WORK / "exports")
                        share_md = gr.Markdown("", elem_classes=["panel"])
                        with gr.Accordion("开发者细节（原始状态 / 决策流 / 技术披露）", open=False):
                            state_tbl = gr.Markdown("", elem_classes=["panel"])
                            stream = gr.Markdown("", elem_classes=["panel"])
                        gr.HTML("<div class='pt-inspector-footer'><span>最后更新 "
                                "<span id='pt-inspector-updated'>—</span></span>"
                                "<a class='pt-textbtn' href='#pt-timeline'>完整日志</a></div>")
                        gr.Markdown(_static_evidence(), elem_classes=["panel", "evidence"])
                    with gr.Tab("产物", id="artifacts") as tab_art:
                        artifacts = gr.HTML(_artifacts_html(None), elem_classes=["pt-artwrap"])
                        pack_out = gr.File(label="下载的复现包", interactive=False,
                                           elem_classes=["pt-file-out"])
                        pack_out.GRADIO_CACHE = str(WORK / "packs")
                        paste = gr.Textbox(label="或粘贴一份复现包 JSON", lines=6,
                                           placeholder='{ "schema": "gspp/repro/1", ... }')
                        replay_md = gr.Markdown("", elem_classes=["panel"])
                        replay_json = gr.JSON(label="verification")
                        gr.Markdown(
                            "配了推理端点时补丁由模型生成；**没配时由这里人工提供**，"
                            "此时界面会明确标注『补丁来自人工』，不会把人的成绩记到模型头上。",
                            elem_classes=["panel"])
                        old = gr.Textbox(label="old（必须逐字来自源码且全文只出现一次）", lines=3,
                                         elem_id="fix-old",
                                         value="var gap = i === 0 ? 0 : 1 + Math.floor(Math.random() * G.maxGap);")
                        new = gr.Textbox(label="new", lines=3, elem_id="fix-new",
                                         value="var gap = i === 0 ? 0 : 1 + Math.floor(Math.random() * Math.min(G.maxGap, G.reach));")
                        approval_md = gr.Markdown("", elem_classes=["panel"])
                        approval_state = gr.State(None)
                        fix_md = gr.Markdown("", elem_classes=["panel"])
                        fix_json = gr.JSON(label="fix result")
                    with gr.Tab("差异", id="diff") as tab_diff:
                        patch_diff = gr.HTML(_patch_diff_html(None), elem_classes=["pt-diffwrap"])
                        compare_a = gr.Dropdown(_run_choices(), label="对比 A", interactive=True)
                        compare_b = gr.Dropdown(_run_choices(), label="对比 B", interactive=True)
                        compare_btn = gr.Button("对比两次运行", elem_classes=["step-btn", "step-2"])
                        comparison = gr.HTML(_comparison_html(None, None), elem_classes=["panel"])
                        issue_btn = gr.Button("导出 Issue 草稿", elem_classes=["step-btn", "step-2"])
                        issue_md = gr.Markdown("", elem_classes=["panel"])
                        issue_file = gr.File(label="GitHub Issue 草稿", interactive=False,
                                             elem_classes=["pt-file-out"])
                        issue_file.GRADIO_CACHE = str(WORK / "exports")
                    with gr.Tab("文档", id="docs") as tab_docs:
                        gr.Markdown(_BENCH_DOC, elem_classes=["panel"])
                        gr.Markdown(_INTEGRATE_DOC, elem_classes=["panel"])
                        gr.Markdown(_llm_banner(), elem_classes=["status-banner"])
                        gr.Markdown(_static_evidence(), elem_classes=["panel", "evidence"],
                                    elem_id="pt-evidence")

            with gr.Column(scale=0, elem_classes=["pt-toolrail"]):
                rail_run = gr.Button("", elem_classes=["pt-railbtn"], elem_id="rail-run")
                rail_art = gr.Button("", elem_classes=["pt-railbtn"], elem_id="rail-artifacts")
                rail_diff = gr.Button("", elem_classes=["pt-railbtn"], elem_id="rail-diff")
                rail_docs = gr.Button("", elem_classes=["pt-railbtn"], elem_id="rail-docs")
                rail_toggle = gr.Button("", elem_classes=["pt-railbtn", "pt-railtoggle"],
                                        elem_id="rail-toggle")
        gr.Markdown(_static_evidence(), elem_classes=["panel", "evidence", "pt-evidence-print"])
        gr.HTML("<div class='pt-footer'>PlayTest · 录屏不是证据，可复现才是 · MIT · evidence/corpus.json 现读</div>")

        def checked_upload_path(value: str | pathlib.Path) -> str:
            root = pathlib.Path(upload_file.GRADIO_CACHE).resolve()
            path = pathlib.Path(value)
            if path.is_absolute() and path.is_relative_to(root) and ".." not in path.parts:
                if str(path) in demo.upload_file_set or path in demo.upload_file_set:
                    resolved = path.resolve()
                    if resolved.is_relative_to(root) and resolved.is_file():
                        return str(resolved)
            raise gr.Error("文件不在本次应用的上传缓存中，请重新上传。")

        # Gradio moves FileData into its cache before it invokes the event function.
        async def intake(value: str | pathlib.Path | None) -> str | None:
            return None if value is None else checked_upload_path(value)

        upload_file.async_move_resource_to_block_cache = intake

        def _tab_counts(record):
            n_art = len(_artifact_paths(record))
            pairs = _diff_pair_count(_RUN_STORE.list(20))
            return gr.update(label=f"产物 {n_art}"), gr.update(label=f"差异 {pairs}")

        def refresh_runs():
            choices = _run_choices()
            latest = choices[0][1] if choices else None
            record = _RUN_STORE.get(latest) if latest else None
            art_label, diff_label = _tab_counts(record)
            records = _RUN_STORE.list(20)
            return (
                gr.update(choices=choices, value=latest),
                _timeline_html(record),
                gr.update(choices=choices),
                gr.update(choices=choices),
                _metrics_html(record),
                _live_log_html(record),
                _progress_html(record),
                _steps_html(record),
                _artifacts_html(record),
                _sessions_html(),
                art_label,
                diff_label,
                f"<span class='pt-navcount'>{len(choices)}</span>",
                f"<span class='pt-navcount alert'>{_pending_review_count(records)}</span>",
            )

        refresh_out = [run_history, timeline, compare_a, compare_b, metrics, live_log,
                       progress, steps, artifacts, sessions, tab_art, tab_diff,
                       nav_runs_count, nav_fix_count]

        def show_run(run_id):
            record = _RUN_STORE.get(run_id) if run_id else None
            art_label, diff_label = _tab_counts(record)
            return (_timeline_html(record), _metrics_html(record), _live_log_html(record),
                    _progress_html(record), _steps_html(record), _artifacts_html(record),
                    art_label, diff_label)

        show_out = [timeline, metrics, live_log, progress, steps, artifacts, tab_art, tab_diff]

        def _latest_record():
            choices = _run_choices()
            ids = [cid for _, cid in choices]
            pick = next((cid for cid in ids
                         if (r := _RUN_STORE.get(cid)) is not None
                         and r.status == "succeeded" and r.pack_path), None)
            pick = pick or next((cid for cid in ids
                                 if (r := _RUN_STORE.get(cid)) is not None
                                 and r.status != "running"), None)
            return pick, (_RUN_STORE.get(pick) if pick else None)

        def hydrate_chat():
            latest, record = _latest_record()
            if record is None:
                return gr.skip(), gr.skip(), gr.skip(), gr.update(visible=False)
            meta = {"game": record.game, "seed": record.seed,
                    "policy": next((e.detail.get("policy") for e in record.events
                                    if e.detail.get("policy")), "未记录")}
            history = [{"role": "user", "content": "分析当前选中的游戏"},
                       {"role": "assistant",
                        "content": _tool_timeline_html(_record_events(record.run_id), meta)}]
            if record.summary:
                history.append({"role": "assistant", "content": record.summary})
            return (history, {"_run_id": record.run_id, "_tl_meta": meta},
                    record.pack_path, gr.update(visible=False))

        def compare_runs(run_a, run_b):
            return _comparison_html(_RUN_STORE.get(run_a), _RUN_STORE.get(run_b))

        def export_run(run_id):
            record = _RUN_STORE.get(run_id) if run_id else None
            if record is None:
                records = _RUN_STORE.list(1)
                record = records[0] if records else None
            if record is None:
                return None, None
            markdown, payload = write_export(record, WORK)
            return str(markdown), str(payload)

        def export_issue(run_id):
            record = _RUN_STORE.get(run_id) if run_id else None
            if record is None:
                records = _RUN_STORE.list(1)
                record = records[0] if records else None
            if record is None:
                return "请选择一次运行。", None
            pack = None
            if record.pack_path:
                try:
                    pack = json.loads(pathlib.Path(record.pack_path).read_text(encoding="utf-8"))
                    validate_pack(pack)
                except (OSError, ValueError, PackValidationError):
                    pack = None
            path = write_issue(record, pack, WORK)
            return render_issue(record, pack), str(path)

        chat_event = {"trigger_mode": "multiple", "concurrency_limit": None}
        chat_outputs = [chatbot, chat_state, pack_state]
        upload_btn.click(_stream_upload, [analysis_game, upload_file, upload_url, chatbot, chat_state,
                                          arm, policy, seed],
                         chat_outputs, **chat_event) \
            .then(lambda p: p if p else gr.skip(), pack_state, pack_out) \
            .then(refresh_runs, None, refresh_out)
        send_btn.click(_stream_send, [chat_input, analysis_game, upload_file, upload_url, chatbot, chat_state,
                                      arm, policy, seed],
                       chat_outputs, js=_CLEAR_CHAT_INPUT_JS, **chat_event) \
            .then(lambda p: p if p else gr.skip(), pack_state, pack_out) \
            .then(refresh_runs, None, refresh_out)
        chat_input.submit(_stream_send, [chat_input, analysis_game, upload_file, upload_url, chatbot, chat_state,
                                         arm, policy, seed],
                          chat_outputs, js=_CLEAR_CHAT_INPUT_JS, **chat_event) \
            .then(lambda p: p if p else gr.skip(), pack_state, pack_out) \
            .then(refresh_runs, None, refresh_out)
        run_history.change(show_run, [run_history], show_out)
        run_history.change(lambda: _sessions_html(), None, [sessions])
        session_search.change(lambda q: _sessions_html(q), [session_search], [sessions])
        export_btn.click(export_run, [run_history], [export_md, export_json])
        top_export_btn.click(export_run, [run_history], [export_md, export_json])
        share_btn.click(_share_run, [run_history], [share_md])
        new_session_btn.click(_new_session, None, [chatbot, pack_state, approval_state, verdict])
        nav_work.click(lambda: gr.Tabs(selected="run"), None, [inspector])
        nav_runs.click(lambda: gr.Tabs(selected="run"), None, [inspector])
        nav_games.click(lambda: gr.Tabs(selected="docs"), None, [inspector])
        nav_fix.click(lambda: gr.Tabs(selected="diff"), None, [inspector])
        settings_btn.click(lambda: gr.Tabs(selected="docs"), None, [inspector])
        _RAIL_EXPAND_JS = """() => {
            const shell = document.querySelector('.agent-console');
            if (shell) shell.classList.remove('pt-collapsed');
        }"""
        rail_run.click(lambda: gr.Tabs(selected="run"), None, [inspector]).then(
            None, None, None, js=_RAIL_EXPAND_JS)
        rail_art.click(lambda: gr.Tabs(selected="artifacts"), None, [inspector]).then(
            None, None, None, js=_RAIL_EXPAND_JS)
        rail_diff.click(lambda: gr.Tabs(selected="diff"), None, [inspector]).then(
            None, None, None, js=_RAIL_EXPAND_JS)
        rail_docs.click(lambda: gr.Tabs(selected="docs"), None, [inspector]).then(
            None, None, None, js=_RAIL_EXPAND_JS)
        rail_toggle.click(None, None, None, js="""() => {
            const shell = document.querySelector('.agent-console');
            const btn = document.getElementById('rail-toggle');
            if (!shell) return;
            const collapsed = shell.classList.toggle('pt-collapsed');
            if (btn) btn.setAttribute('aria-label', collapsed ? '展开面板' : '收起面板');
        }""")
        compare_btn.click(compare_runs, [compare_a, compare_b], [comparison])
        issue_btn.click(export_issue, [run_history], [issue_md, issue_file])
        # composer chips：附件/@游戏包 聚焦既有输入；复现/修复/证据 接既有动作。
        chip_attach.click(None, None, None, js="""() => {
            const root = document.getElementById('pt-upload');
            const scope = root || document.querySelector('.rail-left');
            if (scope) scope.scrollIntoView({block: 'center'});
            const input = scope && scope.querySelector('input[type="file"]');
            if (input) input.click();
        }""")
        chip_game.click(None, None, None, js="""() => {
            const field = document.querySelector('input[aria-label="分析的游戏"]');
            if (field) { field.scrollIntoView({block: 'center'}); field.focus(); field.click(); }
        }""")
        chip_replay.click(do_replay, [pack_state, paste], [replay_md, replay_json]) \
            .then(lambda: gr.Tabs(selected="artifacts"), None, [inspector])
        chip_fix.click(lambda: gr.Tabs(selected="artifacts"), None, [inspector]) \
            .then(propose_fix, [analysis_game, pack_state, old, new, fix_json],
                  [approval_md, approval_state, approve_btn, reject_btn],
                  concurrency_id="fix-output", concurrency_limit=1) \
            .then(refresh_runs, None, refresh_out) \
            .then(_refresh_timeline_chat, [chat_state], [chatbot])
        chip_evidence.click(lambda: gr.Tabs(selected="docs"), None, [inspector]) \
            .then(None, None, None, js="""() => {
                requestAnimationFrame(() => {
                    const evidence = document.getElementById('pt-evidence');
                    if (evidence) evidence.scrollIntoView({block: 'start'});
                });
            }""")
        approve_btn.click(apply_fix, [analysis_game, pack_state, approval_state, fix_json, verdict],
                          [fix_md, fix_json, approval_md, approve_btn, reject_btn, approval_state, verdict],
                          concurrency_id="fix-output", concurrency_limit=1) \
            .then(refresh_runs, None, refresh_out) \
            .then(_refresh_timeline_chat, [chat_state], [chatbot]) \
            .then(lambda: gr.Tabs(selected="artifacts"), None, [inspector])
        pack_state.change(
            _reset_fix_outputs, [pack_state],
            [fix_json, fix_md, approval_md, approval_state, approve_btn, reject_btn, verdict],
            concurrency_id="fix-output", concurrency_limit=1,
        )
        pack_state.change(lambda p: (gr.update(interactive=bool(p)),
                                     gr.update(interactive=bool(p))),
                          [pack_state], [chip_fix, chip_replay])
        reject_btn.click(reject_fix, [approval_state, pack_state],
                         [approval_md, approval_state, approve_btn, reject_btn],
                         concurrency_id="fix-output", concurrency_limit=1) \
            .then(refresh_runs, None, refresh_out) \
            .then(_refresh_timeline_chat, [chat_state], [chatbot])
        approval_state.change(
            lambda tok: (gr.update(visible=bool(tok and getattr(tok, "status", None) == "pending")),
                         _approval_summary_md(tok)),
            [approval_state], [approval_card, approval_summary])
        view_diff_btn.click(lambda tok: (gr.Tabs(selected="diff"), _patch_diff_html(tok)),
                            [approval_state], [inspector, patch_diff])
        for btn, (g, a, p, s, hint) in preset_btns:
            btn.click(lambda g=g, a=a, p=p, s=s, hint=hint: _apply_preset(g, a, p, s, hint),
                      None, [analysis_game, arm, policy, seed, preset_hint])
        # 下拉与时间线在建服时只是快照；新页面加载必须重读 RunStore，
        # 否则对比选择会停在服务启动那一刻的历史（容器里只有 1 条）。
        demo.load(refresh_runs, None, refresh_out)
        restore_btn.click(hydrate_chat, None, [chatbot, chat_state, pack_state, restore_btn]) \
            .then(None, None, None, js="""() => {
                const log = document.querySelector('.chat-core [role="log"]');
                if (log) log.scrollTop = 0;
            }""")
    return demo


class _DownloadGuard:
    def __init__(self, app, roots):
        self.app = app
        self.roots = tuple(p.resolve() for p in roots)

    async def __call__(self, scope, receive, send):
        from starlette._utils import get_route_path
        from starlette.responses import PlainTextResponse

        if scope["type"] == "http":
            path = get_route_path(scope)
            prefix = next((p for p in ("/gradio_api/file=", "/gradio_api/file/", "/file=", "/file/")
                           if path.startswith(p)), None)
            if prefix:
                candidate = pathlib.Path(path[len(prefix):])
                try:
                    allowed = (candidate.is_absolute() and ".." not in candidate.parts
                               and any(candidate.is_relative_to(root) and candidate.resolve().is_relative_to(root)
                                       for root in self.roots))
                except (OSError, RuntimeError, ValueError):
                    allowed = False
                if not allowed:
                    await PlainTextResponse("File not available", status_code=403)(scope, receive, send)
                    return
        await self.app(scope, receive, send)


def launch(server_name: str | None = None, server_port: int = 7860) -> None:
    import uvicorn

    from app import create_app, resolve_server_name

    uvicorn.run(
        create_app(server_name=server_name, server_port=server_port),
        host=resolve_server_name(server_name),
        port=server_port,
    )
