"""本地 UI 发布腿：真实 Gradio、两条三按钮序列、故障降级与仪器负控。"""
from __future__ import annotations

import json
import os
import pathlib
import socket
import subprocess
import sys
import time
import urllib.request
from urllib.parse import quote
from contextlib import contextmanager
from datetime import datetime
from typing import Any, Iterator

os.environ["NO_PROXY"] = "127.0.0.1,localhost"
os.environ["no_proxy"] = "127.0.0.1,localhost"

from playwright.sync_api import sync_playwright

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from benchmark.run import BENCHMARK_EPISODES  # noqa: E402  (基准局数真值，UI 三 tile 同源)
import playtest.ui as ui  # noqa: E402  (差异计数/审查计数的纯判据同源)

SANDBOX_LINE = ("Linux · seccomp · 网络隔离" if sys.platform == "linux"
                else "Windows · 回环预览 · 无隔离")
COMPOSER_PLACEHOLDER = "让 PlayTest 继续分析、复现或修复…"
OUT = ROOT / "out" / "release_ui" / (
    datetime.now().strftime("%Y%m%d-%H%M%S") + f"-{os.getpid()}"
)
KINDS = ("crash", "invariant_violation", "softlock", "unwinnable", "ui_dead_end")
RESULTS: list[dict[str, Any]] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    RESULTS.append({"label": label, "ok": bool(ok), "detail": detail})
    print(f"  {'PASS' if ok else 'FAIL'}  {label}" + (f"  [{detail}]" if detail else ""), flush=True)


def sequence_issues(name: str, data: dict[str, str]) -> list[str]:
    issues: list[str] = []
    if "AI 体检报告" not in data["scan"] or not any(k in data["scan"] for k in KINDS):
        issues.append(f"{name} scan")
    if "回放校验：通过" not in data["replay"] or "bit_reproducible" not in data["replay"]:
        issues.append(f"{name} replay")
    if "修复结果：红转绿" not in data["fix"] or "人工提供" not in data["fix"]:
        issues.append(f"{name} fix")
    if "修复结果：红转绿" in data["fix"] and (
            "本局结论" not in data.get("verdict", "")
            or "红转绿" not in (data.get("verdict", "").splitlines() or [""])[0]):
        issues.append(f"{name} verdict")
    if any("运行出错" in data[key] for key in ("scan", "replay", "fix")):
        issues.append(f"{name} runtime")
    return issues


def console_issues(errors: list[dict[str, str]]) -> list[str]:
    return ["console/pageerror"] if errors else []


def wait_http(proc: subprocess.Popen[bytes], url: str, log_path: pathlib.Path) -> None:
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            break
        try:
            with urllib.request.urlopen(url, timeout=2) as response:
                if response.status == 200:
                    return
        except OSError:
            time.sleep(0.2)
    tail = log_path.read_text(encoding="utf-8", errors="replace")[-1200:]
    raise RuntimeError(f"Gradio 未就绪，rc={proc.poll()}，日志尾：{tail}")


@contextmanager
def gradio_server(label: str, extra_env: dict[str, str]) -> Iterator[str]:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    env = os.environ.copy()
    env.update({
        "PYTHONUTF8": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        **extra_env,
    })
    for key in ("PLAYTEST_BASE_URL", "PLAYTEST_API_KEY", "MODELSCOPE_API_TOKEN"):
        env.pop(key, None)
    env["NO_PROXY"] = "127.0.0.1,localhost"
    env["no_proxy"] = "127.0.0.1,localhost"
    log_path = OUT / f"server-{label}.log"
    command = [
        sys.executable,
        "-c",
        f"from playtest.ui import launch; launch(server_name='127.0.0.1', server_port={port})",
    ]
    with log_path.open("wb") as log:
        proc = subprocess.Popen(
            command, cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT,
        )
        try:
            url = f"http://127.0.0.1:{port}/"
            wait_http(proc, url, log_path)
            yield url
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=20)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=10)


def attach_error_recorder(page: Any, errors: list[dict[str, str]]) -> None:
    def on_console(message: Any) -> None:
        if message.type == "error":
            errors.append({"type": "console", "text": message.text})

    page.on("console", on_console)
    page.on("pageerror", lambda error: errors.append({"type": "pageerror", "text": str(error)}))


def open_page(browser: Any, url: str, errors: list[dict[str, str]]) -> Any:
    page = browser.new_page(viewport={"width": 1440, "height": 1100})
    attach_error_recorder(page, errors)
    page.goto(url, wait_until="domcontentloaded", timeout=90_000)
    page.get_by_role("button", name="发送", exact=True).wait_for(
        state="visible", timeout=60_000,
    )
    page.wait_for_function(
        "() => { const e=document.querySelector('input[aria-label=\"随机种子\"]');"
        " return e && !e.disabled; }",
        timeout=15_000,
    )
    page.locator("#chat-input textarea").wait_for(state="visible", timeout=15_000)
    page.wait_for_function(
        "() => { const e=document.querySelector('#chat-input textarea');"
        " return e && !e.disabled; }",
        timeout=15_000,
    )
    return page


CHAT_LOG = '[role="log"][aria-label="chatbot conversation"]'


def body_text(page: Any) -> str:
    return page.locator("body").inner_text()


def chat_snapshot(page: Any) -> dict[str, Any]:
    return page.locator(CHAT_LOG).evaluate(
        """root => {
            const rows = [...root.querySelectorAll('.message-row')];
            return {
                text: rows.map(row => row.innerText).join('\\n'),
                reports: rows.filter(row => row.classList.contains('bot-row')
                    && row.innerText.includes('AI 体检报告')).length,
                last_text: rows.at(-1)?.innerText || '',
                last_class: rows.at(-1)?.className || '',
            };
        }"""
    )


def chat_text(page: Any) -> str:
    return chat_snapshot(page)["text"]


def chat_report_count(page: Any) -> int:
    return chat_snapshot(page)["reports"]


def wait_chat_reports(page: Any, count: int, timeout_s: int = 300) -> None:
    deadline = time.monotonic() + timeout_s
    while True:
        snapshot = chat_snapshot(page)
        if snapshot["reports"] >= count:
            return
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            snapshot = chat_snapshot(page)
            if snapshot["reports"] >= count:
                return
            raise AssertionError(f"等待 Chatbot 报告超时：{count}；当前消息：{snapshot['text'][-1200:]}")
        page.wait_for_timeout(min(250, max(1, int(remaining * 1000))))


def _chat_round_text(snapshot: dict[str, Any]) -> str:
    text = snapshot.get("text") or snapshot.get("last_text") or ""
    marker = max(("分析当前选中的游戏", "分析上传的游戏"), key=text.rfind)
    start = text.rfind(marker)
    return text[start + len(marker):].strip() if start >= 0 else text.strip()


def wait_chat_active_progress(page: Any, report_count: int, previous_text: str = "",
                              timeout_s: int = 300,
                              allow_completed: bool = False) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        snapshot = chat_snapshot(page)
        round_text = _chat_round_text(snapshot)
        if (allow_completed and snapshot["reports"] == report_count + 1
                and "AI 体检报告" in snapshot["last_text"]):
            return {**snapshot, "round_text": round_text, "completed": True}
        if (snapshot["reports"] == report_count and "bot-row" in snapshot["last_class"]
                and round_text and "AI 体检报告" not in round_text
                and (not previous_text or round_text != previous_text)):
            return {**snapshot, "round_text": round_text, "completed": False}
        page.wait_for_timeout(100)
    snapshot = chat_snapshot(page)
    round_text = _chat_round_text(snapshot)
    if (allow_completed and snapshot["reports"] == report_count + 1
            and "AI 体检报告" in snapshot["last_text"]):
        return {**snapshot, "round_text": round_text, "completed": True}
    if (snapshot["reports"] == report_count and "bot-row" in snapshot["last_class"]
            and round_text and "AI 体检报告" not in round_text
            and (not previous_text or round_text != previous_text)):
        return {**snapshot, "round_text": round_text, "completed": False}
    raise AssertionError(f"未观察到活动对话流：{snapshot}")


def busy_message_count(page: Any) -> int:
    return page.locator(".message-row").filter(has_text="上一条分析还在运行").count()


def wait_chat_busy(page: Any, baseline: int | None = None, timeout_s: int = 30) -> str:
    def appeared(text: str) -> bool:
        if "上一条分析还在运行" not in text:
            return False
        return busy_message_count(page) > baseline if baseline is not None else "分析当前选中的游戏" in text

    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        text = chat_text(page)
        if appeared(text):
            return text
        page.wait_for_timeout(100)
    text = chat_text(page)
    if appeared(text):
        return text
    label = "本次重复触发新增的 busy 消息" if baseline is not None else "重复触发保护（上一条分析还在运行）"
    raise AssertionError(f"未观察到{label}：{text[-1200:]}")


def chat_final_metrics(page: Any) -> dict[str, Any]:
    return page.locator(CHAT_LOG).evaluate(
        """root => {
            const messages = [...root.querySelectorAll('.message-row')];
            const last = messages.at(-1);
            const rootRect = root.getBoundingClientRect();
            const lastRect = last?.getBoundingClientRect();
            return {
                count: messages.length,
                last_class: last?.className || '',
                last_text: last?.innerText || '',
                distance_to_bottom: root.scrollHeight - root.clientHeight - root.scrollTop,
                last_bottom_visible: !!(lastRect && rootRect
                    && lastRect.bottom <= rootRect.bottom + 2 && lastRect.bottom >= rootRect.top),
            };
        }"""
    )


def wait_body(page: Any, needles: tuple[str, ...], timeout_s: int = 240) -> str:
    deadline = time.monotonic() + timeout_s
    text = ""
    while time.monotonic() < deadline:
        text = body_text(page)
        if any(needle in text for needle in needles):
            return text
        page.wait_for_timeout(250)
    raise AssertionError(f"等待页面结果超时：{needles}；文本尾：{text[-800:]}")


def wait_body_all(page: Any, needles: tuple[str, ...], timeout_s: int = 240) -> str:
    deadline = time.monotonic() + timeout_s
    text = ""
    while time.monotonic() < deadline:
        text = body_text(page)
        if "运行出错" in text or all(needle in text for needle in needles):
            return text
        page.wait_for_timeout(250)
    raise AssertionError(f"等待页面完整结果超时：{needles}；文本尾：{text[-800:]}")


def pick(page: Any, label: str, value: str) -> None:
    native = page.locator(f'select[aria-label="{label}"]')
    if native.count():
        native.select_option(label=value)
        return
    field = page.locator(f'input[aria-label="{label}"]').first
    field.wait_for(state="visible", timeout=20_000)
    field.click()
    option = page.get_by_role("option").filter(has_text=value).first
    option.wait_for(state="visible", timeout=20_000)
    option.click()


def open_tab(page: Any, name: str) -> None:
    # 页签 label 带真实计数徽标（如「产物 3」），故用子串匹配而非全等。
    page.get_by_role("tab", name=name, exact=False).click()


def fill_textbox(page: Any, field: Any, value: str) -> None:
    field.wait_for(state="visible", timeout=20_000)
    field.fill(value)
    field.press("ArrowRight")
    field.press("Tab")
    page.evaluate(
        "() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))"
    )


def upload_report_issues(text: str) -> list[str]:
    """P2-5：上传点击→分析必须真产出体检报告（File→str→analyze 接线回归门）。"""
    if ("AI 体检报告" not in text or "AI 试玩了" not in text or "试玩中断" in text
            or "运行出错" in text or "到达胜利结局" not in text):
        return ["upload"]
    return []


def mobile_overflow_issues(scroll_width: int, client_width: int) -> list[str]:
    """T3：窄屏页面级横向溢出（宽表应内部横滚，不撑破页面）。"""
    return ["mobile-overflow"] if scroll_width > client_width else []


def collect_workbench_static(page: Any) -> dict[str, Any]:
    return page.evaluate(
        """() => {
            const txt = document.body.innerText || '';
            const chips = [...document.querySelectorAll('.pt-composer .pt-chip')]
                .map(e => (e.innerText || '').trim());
            const metrics = [...document.querySelectorAll('.pt-metric')]
                .map(e => (e.innerText || '').replace(/\\s+/g, ' ').trim());
            const steps = [...document.querySelectorAll('.pt-steps li')];
            const pill = document.querySelector('.pt-modelpill');
            return {
                chips, metrics,
                stepCount: steps.length,
                progress: !!document.querySelector('.pt-progress'),
                agentMode: txt.includes('Agent 模式'),
                sandbox: txt.includes('本地沙箱'),
                sandboxLine: txt.includes(SANDBOX_LINE_JS),
                settings: [...document.querySelectorAll('button')]
                    .some(b => (b.innerText || '').trim() === '设置与文档'),
                pill: pill ? (pill.innerText || '').trim() : null,
                send: [...document.querySelectorAll('button')]
                    .filter(b => (b.innerText || '').trim() === '发送').length,
            };
        }""".replace("SANDBOX_LINE_JS", json.dumps(SANDBOX_LINE))
    )


def static_issues(data: dict[str, Any]) -> list[str]:
    """纯判据：原型观感齐套（composer chips / Agent 模式 / 发送 / 三 tile / 六步 / 进度 / 沙箱诚实 / 模型 pill / 设置）。"""
    issues: list[str] = []
    want_chips = ["附件", "@ 游戏包", "复现", "修复", "证据"]
    if len(data["chips"]) < 5 or not all(
            any(w in c for c in data["chips"]) for w in want_chips):
        issues.append("composer-chips")
    if not data["agentMode"] or data["send"] != 1:
        issues.append("composer-send")
    if len(data["metrics"]) != 3 or not any("基准局" in m for m in data["metrics"]) \
            or not any("缺陷" in m for m in data["metrics"]) \
            or not any("错误" in m for m in data["metrics"]):
        issues.append("metrics-3tile")
    if not any(str(BENCHMARK_EPISODES) in m for m in data["metrics"] if "基准局" in m):
        issues.append("metrics-benchmark-episodes")
    if data["stepCount"] != 6:
        issues.append("steps-six")
    if not data["progress"]:
        issues.append("progress")
    if not data["sandbox"] or not data["sandboxLine"]:
        issues.append("sandbox-honest")
    if not data["settings"]:
        issues.append("settings-docs")
    if data["pill"] is None:
        issues.append("model-pill")
    issues.extend(nav_badge_issues(data))
    return issues


def workbench_static_issues(page: Any) -> list[str]:
    return static_issues(collect_workbench_static(page))


def collect_workbench_run(page: Any) -> dict[str, Any]:
    return page.evaluate(
        """() => {
            const sess = [...document.querySelectorAll('.pt-sess')];
            const rows = [...document.querySelectorAll('.pt-artrow')];
            const links = rows.filter(r => r.querySelector('a[href*="/gradio_api/file="]'));
            const frame = document.querySelector('.pt-frame');
            const frameImg = frame ? frame.querySelector('img') : null;
            const frameTxt = frame ? (frame.innerText || '') : '';
            const tabs = [...document.querySelectorAll('[role="tab"]')]
                .map(t => (t.innerText || '').trim());
            return {
                sessCount: sess.length,
                sessMeta: sess.map(s => (s.querySelector('.pt-session-meta') || {}).innerText || ''),
                artRows: rows.length, artLinks: links.length,
                frameImg: !!frameImg,
                frameHash: /hash|sha256|[0-9a-f]{6}/i.test(frameTxt),
                tabs,
            };
        }"""
    )


def run_issues(data: dict[str, Any]) -> list[str]:
    """纯判据：会话卡状态行 / 产物行+下载 / 失败帧 img+hash / 页签计数。"""
    issues: list[str] = []
    if data["sessCount"] < 1 or not any(
            any(w in m for w in ("正在", "等待", "已完成", "失败", "已取消")) for m in data["sessMeta"]):
        issues.append("session-status-line")
    if data["artRows"] < 3 or data["artLinks"] < 3:
        issues.append("artrow-download")
    if not data["frameImg"] or not data["frameHash"]:
        issues.append("frame-img-hash")
    if not any(t.startswith("产物") and any(ch.isdigit() for ch in t) for t in data["tabs"]) \
            or not any(t.startswith("差异") and any(ch.isdigit() for ch in t) for t in data["tabs"]):
        issues.append("tab-counts")
    return issues


def workbench_run_issues(page: Any) -> list[str]:
    return run_issues(collect_workbench_run(page))


def collect_tool_cards(page: Any) -> dict[str, Any]:
    """聊天高层工具卡：五标题 / step 明细折叠 / mono 证据 chip / 缺陷卡 / 会话头。"""
    return page.locator(CHAT_LOG).evaluate(
        """root => {
            const cards = [...root.querySelectorAll('.pt-toolcard .pt-tool')];
            const folds = [...root.querySelectorAll('.pt-toolcard details.pt-fold')];
            const stepFold = root.querySelector('.pt-toolcard details.pt-fold-steps');
            const mono = [...root.querySelectorAll('.pt-toolcard .pt-tool-detail code')]
                .map(c => c.textContent || '');
            const userRow = root.querySelector('.message-row.user-row');
            const botHead = root.querySelector('.pt-toolcard .pt-msg-head');
            return {
                cardCount: cards.length,
                titles: cards.map(c => (c.querySelector('summary strong') || {}).textContent || ''),
                foldCount: folds.length,
                foldOpen: folds.some(f => f.open),
                stepsFoldText: stepFold ? (stepFold.textContent || '') : '',
                mono,
                finding: !!root.querySelector('.pt-finding'),
                intro: !!root.querySelector('.pt-session-intro'),
                introChips: [...root.querySelectorAll('.pt-session-intro .pt-chip')]
                    .map(c => (c.textContent || '').trim()),
                userRight: userRow ? getComputedStyle(userRow).justifyContent : null,
                botHead: botHead ? (botHead.textContent || '') : null,
            };
        }"""
    )


def tool_card_issues(data: dict[str, Any]) -> list[str]:
    """纯判据：五张工具卡标题齐套、step 明细默认折叠且内容真实、mono 证据 chip。"""
    issues: list[str] = []
    want = ["载入游戏包", "复现失败路径", "核验源码与行为证据", "生成最小修复补丁", "执行回归 seed"]
    if data["cardCount"] < 5 or not all(
            any(w in t for t in data["titles"]) for w in want):
        issues.append("toolcard-titles")
    if data["foldCount"] < 1 or data["foldOpen"]:
        issues.append("step-fold-collapsed")
    if "第 1 步" not in data["stepsFoldText"]:
        issues.append("step-fold-content")
    if not any("files=" in m for m in data["mono"]) \
            or not any("sha256=" in m for m in data["mono"]):
        issues.append("toolcard-mono")
    return issues


def diff_pair_expected(records: list[Any]) -> int:
    """同游戏相邻可对比运行对数（按时间排序后 game[i]==game[i-1] 的个数）。"""
    ordered = sorted(records, key=lambda r: r.started_at)
    return sum(1 for i in range(1, len(ordered))
               if ordered[i].game == ordered[i - 1].game)


def collect_nav_badges(page: Any) -> dict[str, Any]:
    return page.evaluate(
        """() => {
            const counts = [...document.querySelectorAll('.pt-navcount')]
                .map(e => (e.textContent || '').trim());
            const after = sel => {
                const el = document.querySelector(sel);
                return el ? getComputedStyle(el, '::after').content : null;
            };
            const before = sel => {
                const el = document.querySelector(sel);
                return el ? getComputedStyle(el, '::before').content : null;
            };
            return {
                counts,
                kbdNew: after('.pt-new'),
                kbdSearch: after('#pt-search'),
                navIcon: before('.pt-navbtn'),
            };
        }"""
    )


def nav_badge_issues(data: dict[str, Any]) -> list[str]:
    issues: list[str] = []
    if len(data["counts"]) < 2 or not all(
            any(ch.isdigit() for ch in c) for c in data["counts"]):
        issues.append("nav-counts")
    if "⌘N" not in (data["kbdNew"] or "") or "⌘K" not in (data["kbdSearch"] or ""):
        issues.append("nav-kbd")
    if not data["navIcon"] or data["navIcon"] in ("none", "normal", ""):
        issues.append("nav-icons")
    return issues


def approval_card_issues(page: Any) -> list[str]:
    """审批卡进对话流：三按钮 查看差异/拒绝/批准并应用。"""
    # 用 textContent（不依赖可见性），并等卡片真正展开，避免审批态传播竞态。
    page.locator(".pt-approval").wait_for(state="visible", timeout=15_000)
    names = page.evaluate(
        """() => [...document.querySelectorAll('.pt-approval button')]
                .map(b => (b.textContent || '').trim())"""
    )
    want = {"查看差异", "拒绝", "批准并应用"}
    return [] if want.issubset(set(names)) else ["approval-card-buttons"]


def run_sequence(
    browser: Any,
    url: str,
    name: str,
    policy: str,
    seed: int,
    errors: list[dict[str, str]],
    feedback_loop: bool = False,
) -> dict[str, str]:
    page = open_page(browser, url, errors)
    try:
        pick(page, "分析的游戏", "blocky-jump")
        pick(page, "缺陷臂", "有缺陷臂 maxgap=6")
        pick(page, "策略", policy)
        number = page.locator('input[aria-label="随机种子"]').first
        number.fill(str(seed))
        number.press("Tab")

        chat = page.locator("#chat-input textarea")
        chat.fill("分析当前游戏")
        chat.press("Enter")
        wait_chat_reports(page, 1)
        scan = chat_text(page)
        page.screenshot(path=str(OUT / f"{name}-1-scan.png"), full_page=True)
        cards = collect_tool_cards(page)
        card_found = tool_card_issues(cards)
        check(f"{name} 聊天工具卡五标题齐套且 step 明细默认折叠", not card_found,
              ",".join(card_found) or json.dumps(cards, ensure_ascii=False)[:300])
        if not any(r["label"] == "负控：工具卡缺标题/明细展开必判红" for r in RESULTS):
            planted_cards = dict(cards, titles=[], foldOpen=True, stepsFoldText="", mono=[])
            check("负控：工具卡缺标题/明细展开必判红",
                  {"toolcard-titles", "step-fold-collapsed", "step-fold-content",
                   "toolcard-mono"} <= set(tool_card_issues(planted_cards)),
                  repr(tool_card_issues(planted_cards)))
            check("会话头 chips 真实且用户气泡右对齐/assistant 头 PlayTest",
                  cards["intro"] and len(cards["introChips"]) >= 3
                  and cards["userRight"] == "flex-end"
                  and "PlayTest" in (cards["botHead"] or ""),
                  json.dumps({k: cards[k] for k in
                              ("intro", "introChips", "userRight", "botHead")}, ensure_ascii=False))

        open_tab(page, "产物")
        pack_link = page.locator('a[href*="/gradio_api/file="][href*="/packs/"][href$=".json"]').first
        pack_link.wait_for(state="visible", timeout=20_000)
        href = pack_link.evaluate("link => link.href")
        check(f"{name} 复现包种子与左栏一致", f"-{seed}-" in href, href)
        if not any(result["label"] == "复现包仍可下载" for result in RESULTS):
            download = page.request.get(href)
            check("复现包仍可下载", download.ok and download.json().get("schema") == "gspp/repro/1",
                  str(download.status))
        page.get_by_role("button", name="复现", exact=True).click()
        replay = wait_body(page, ("回放校验：", "运行出错"))
        page.screenshot(path=str(OUT / f"{name}-2-replay.png"), full_page=True)

        open_tab(page, "产物")
        if feedback_loop:
            old_field = page.locator('#fix-old textarea')
            new_field = page.locator('#fix-new textarea')
            original_old = old_field.input_value()
            fill_textbox(page, old_field, original_old)
            first_patch = original_old + " // first-attempt-no-fix"
            fill_textbox(page, new_field, first_patch)
            submitted_patch = new_field.input_value()
            if submitted_patch != first_patch:
                raise AssertionError(f"首次无效补丁输入未提交：{submitted_patch!r}")
            page.get_by_role("button", name="修复", exact=True).click()
            approval = wait_body(page, ("补丁待审批", "运行出错"))
            if "运行出错" in approval or "first-attempt-no-fix" not in approval:
                raise AssertionError(f"首次审批未绑定无效补丁：{approval[-800:]}")
            check("P1 审批卡在对话流且三按钮齐套", not approval_card_issues(page),
                  repr(approval_card_issues(page)))
            page.get_by_role("button", name="批准并应用", exact=True).click()
            first_fix = wait_body(page, ("修复结果：", "运行出错"), timeout_s=360)
            check("P1 首次无效补丁如实保持红转绿失败",
                  "修复结果：仍然红" in first_fix and "修复结果：红转绿" not in first_fix,
                  first_fix[-500:])
            page.screenshot(path=str(OUT / f"{name}-3-first-fix.png"), full_page=True)
            second_patch = (
                "var gap = i === 0 ? 0 : 1 + Math.floor(Math.random() * Math.min(G.maxGap, G.reach));")
            fill_textbox(page, new_field, second_patch)
            submitted_patch = new_field.input_value()
            if submitted_patch != second_patch:
                raise AssertionError(f"第二次修复补丁输入未提交：{submitted_patch!r}")
            page.get_by_role("button", name="修复", exact=True).click()
            approval = wait_body(page, ("第 2 次补丁待审批", "运行出错"))
            if "运行出错" in approval or second_patch not in approval:
                raise AssertionError(f"第二次审批未绑定修复补丁：{approval[-800:]}")
            page.get_by_role("button", name="批准并应用", exact=True).click()
            fix = wait_body_all(
                page,
                ("第 1 次执行反馈", "第 2 次修复结果",
                 "first-attempt-no-fix", "回归（其余种子）"),
                timeout_s=360,
            )
            check("P1 第二次审批保留首次执行反馈并显示本次回归",
                  "第 1 次执行反馈" in fix and "第 2 次修复结果" in fix
                  and "first-attempt-no-fix" in fix and "回归（其余种子）" in fix,
                  fix[-700:])
        else:
            page.get_by_role("button", name="修复", exact=True).click()
            wait_body(page, ("补丁待审批", "运行出错"))
            check(f"{name} 审批卡在对话流且三按钮齐套", not approval_card_issues(page),
                  repr(approval_card_issues(page)))
            page.get_by_role("button", name="批准并应用", exact=True).click()
            fix = wait_body(page, ("修复结果：", "运行出错"), timeout_s=360)
        open_tab(page, "产物")
        run_data = collect_workbench_run(page)
        run_found = run_issues(run_data)
        check(f"{name} 会话卡/产物行下载/失败帧/页签计数", not run_found,
              ",".join(run_found) or json.dumps(run_data, ensure_ascii=False)[:300])
        planted_run = dict(run_data, artRows=1, artLinks=1, frameImg=False, sessMeta=[])
        check("负控：缺产物下载/失败帧/会话状态行必判红",
              {"artrow-download", "frame-img-hash", "session-status-line"}
              <= set(run_issues(planted_run)),
              repr(run_issues(planted_run)))
        open_tab(page, "运行")
        verdict_panel = page.locator(".rail-right .panel").filter(has_text="本局结论").first
        if "修复结果：红转绿" in fix:
            verdict_panel.filter(has_text="红转绿").wait_for(state="visible", timeout=30_000)
        right_verdict = verdict_panel.inner_text()
        page.screenshot(path=str(OUT / f"{name}-3-fix.png"), full_page=True)
        return {"scan": scan, "replay": replay, "fix": fix, "verdict": right_verdict}
    finally:
        page.close()


def static_evidence_needles() -> list[str]:
    corpus = json.loads((ROOT / "evidence" / "corpus.json").read_text(encoding="utf-8"))
    game = corpus["games"][0]
    needles = [
        "封存证据",
        "不是本次实时运行",
        str(game["title"]),
        f"{len(game['defects'])} 条缺陷",
        f"{len(game['replays'])} 条复现记录",
        "作者确认：not_requested",
    ]
    # 撤回之后表里是「0 条缺陷」。不披露撤回，读者会把它读成「没测出东西」——
    # 那是用省略造成的假印象。计数与指针都从台账现取，不钉字面量。
    wd = corpus.get("withdrawal") or {}
    if wd.get("ledger"):
        needles.append(f"{wd['claims_withdrawn']} 条已公开主张全部撤回")
        needles.append(wd["ledger"])
    return needles


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=False)
    sequences: list[dict[str, str]] = []
    all_errors: list[dict[str, str]] = []
    try:
        from types import SimpleNamespace
        planted_runs = [SimpleNamespace(game=g, started_at=f"2026-01-01T00:00:{i:02d}")
                        for i, g in enumerate(["a", "a", "b", "a", "b", "b"])]
        pair_fn = getattr(ui, "_diff_pair_count", None)
        check("差异计数==同游戏相邻可对比运行对数（纯判据）",
              pair_fn is not None and pair_fn(planted_runs) == diff_pair_expected(planted_runs) == 2,
              str(pair_fn(planted_runs) if pair_fn else None))
        check("负控：C(n,2) 全组合对交错历史必判红",
              pair_fn is not None
              and pair_fn(planted_runs) != len(planted_runs) * (len(planted_runs) - 1) // 2
              and pair_fn([]) == 0 and pair_fn(planted_runs[:1]) == 0,
              str(pair_fn(planted_runs) if pair_fn else None))
        from playtest.env import resolve_browser

        with sync_playwright() as playwright:
            launch_args: dict[str, Any] = {
                "headless": True,
                "args": ["--disable-gpu", "--mute-audio", "--no-sandbox", "--no-proxy-server"],
            }
            executable = resolve_browser()
            if executable:
                launch_args["executable_path"] = executable
            browser = playwright.chromium.launch(**launch_args)
            try:
                with gradio_server("no-chromium", {"PLAYTEST_BROWSER": "disabled"}) as url:
                    disabled_browser = playwright.chromium.launch(**launch_args)
                    page = open_page(disabled_browser, url, all_errors)
                    landing_text = body_text(page)
                    missing = [n for n in static_evidence_needles() if n not in landing_text]
                    check("Chromium 故障时封存证据仍在首屏", not missing, "缺：" + repr(missing))
                    chat = page.locator("#chat-input textarea")
                    chat.fill("分析当前游戏")
                    chat.press("Enter")
                    try:
                        wait_chat_reports(page, 1, timeout_s=20)
                    except AssertionError:
                        # 冷启动的第二个浏览器偶尔丢掉第一次 keypress；用显式按钮重试一次。
                        chat.fill("分析当前游戏")
                        page.get_by_role("button", name="发送", exact=True).click()
                        wait_chat_reports(page, 1, timeout_s=120)
                    failed = body_text(page)
                    page.screenshot(path=str(OUT / "90-no-chromium.png"), full_page=True)
                    verdict_count = page.locator(".rail-right .panel").filter(
                        has_text="本局结论").count()
                    check(
                        "Chromium 故障明确报运行层且不冒充实时成功",
                        "运行出错" in failed
                        and "Chromium" in failed
                        and "PLAYTEST_BROWSER=disabled" in failed
                        and "本局结论：" not in failed,
                        failed[failed.find("运行出错"):failed.find("运行出错") + 240],
                    )
                    page.close()
                    disabled_browser.close()

                with gradio_server("normal", {}) as url:
                    landing = open_page(browser, url, all_errors)
                    landing_text = body_text(landing)
                    # 入场 pt-rise 动效最长 .6s+.32s 延迟；抢跑会截到半透明帧，
                    # 目视证据会失真。等 rail 不透明度归一再截。
                    landing.wait_for_function(
                        "() => { const el = document.querySelector('.rail');"
                        " return el && getComputedStyle(el).opacity === '1'; }",
                        timeout=15_000)
                    landing.wait_for_timeout(400)
                    landing.screenshot(path=str(OUT / "00-landing.png"), full_page=True)
                    check(
                        "首屏单一入口与结果动作",
                        all(landing.get_by_role("button", name=name, exact=True).count() == 1
                            for name in ("发送", "复现", "修复"))
                        and landing.get_by_role("button", name="① 开始试玩", exact=True).count() == 0,
                    )
                    check(
                        "首屏含白话引导与上传",
                        "在对话里输入" in landing_text and "上传你的游戏" in landing_text,
                    )
                    check(
                        "首屏含单一分析入口",
                        "发送" in landing_text and "分析的游戏" in landing_text,
                    )
                    check(
                        "agent 壳：侧栏导航/会话与顶栏动作",
                        all(landing.get_by_role("button", name=n, exact=True).count() == 1
                            for n in ("工作台", "运行历史", "游戏库", "修复审查", "新建试玩", "分享", "导出"))
                        and "最近会话" in landing_text,
                    )
                    check(
                        "右侧检查器三页签",
                        all(landing.get_by_role("tab", name=n).count() == 1
                            for n in ("运行", "产物", "差异")),
                    )
                    static_data = collect_workbench_static(landing)
                    static_data.update(collect_nav_badges(landing))
                    static_found = static_issues(static_data)
                    check("工作台原型齐套：composer/三tile/六步/进度/沙箱/模型pill/设置",
                          not static_found, ",".join(static_found))
                    planted_static = dict(static_data, chips=[], stepCount=5,
                                          sandboxLine=False, metrics=[], counts=[],
                                          kbdNew="none")
                    check("负控：缺 chips/六步/沙箱诚实文案/三tile 必判红",
                          {"composer-chips", "steps-six", "sandbox-honest",
                           "metrics-3tile", "nav-counts", "nav-kbd"} <= set(static_issues(planted_static)),
                          repr(static_issues(planted_static)))
                    landing.locator("#pt-appearance").select_option("dark")
                    landing.wait_for_timeout(500)
                    dark_state = landing.evaluate(
                        "()=>({theme:document.documentElement.dataset.ptTheme,"
                        "bg:getComputedStyle(document.documentElement).getPropertyValue('--pt-bg').trim()})")
                    check("深色外观生效（data-pt-theme 与色板变量）",
                          dark_state["theme"] == "dark" and dark_state["bg"] == "#0f1115",
                          json.dumps(dark_state))
                    landing.screenshot(path=str(OUT / "00-landing-dark.png"), full_page=False)
                    landing.locator("#pt-appearance").select_option("light")
                    landing.wait_for_timeout(400)
                    layout = landing.evaluate(
                        "()=>({game:document.querySelectorAll('[aria-label=\"分析的游戏\"]').length,"
                        "legacy:(document.body.innerText||'').includes('夹具游戏'),"
                        "rails:document.querySelectorAll('.rail-left,.rail-right').length,"
                        "chat:!!document.querySelector('#chat-input'),"
                        "rects:[...document.querySelectorAll('.rail-left,.chat-core,.rail-right')]"
                        ".map(e=>{const r=e.getBoundingClientRect();"
                        "return [Math.round(r.x),Math.round(r.y),Math.round(r.width)];})})")
                    side_by_side = (
                        len(layout["rects"]) == 3
                        and all(w > 0 for _, _, w in layout["rects"])
                        and max(y for _, y, _ in layout["rects"]) - min(y for _, y, _ in layout["rects"]) <= 4
                        and layout["rects"][0][0] < layout["rects"][1][0] < layout["rects"][2][0])
                    check("agent 三栏且单一分析对象选择器",
                          layout["game"] == 1 and not layout["legacy"]
                          and layout["rails"] == 2 and layout["chat"] and side_by_side,
                          json.dumps(layout))
                    landing.set_viewport_size({"width": 768, "height": 900})
                    landing.wait_for_timeout(300)
                    tablet = landing.evaluate(
                        "()=>({sw:document.documentElement.scrollWidth,"
                        "cw:document.documentElement.clientWidth,"
                        "input:document.querySelector('#chat-input textarea')"
                        ".getBoundingClientRect().width,"
                        "rects:[...document.querySelectorAll('.rail-left,.chat-core,.rail-right')]"
                        ".map(e=>{const r=e.getBoundingClientRect();"
                        "return [r.x,r.y,r.width,r.bottom];})})")
                    tablet_stacked = (
                        tablet["sw"] == tablet["cw"] and tablet["input"] >= 280
                        and tablet["rects"][1][1] < tablet["rects"][0][1]
                        and tablet["rects"][0][3] <= tablet["rects"][2][1] + 1)
                    landing.screenshot(path=str(OUT / "01-tablet-768.png"), full_page=True)
                    check("平板 768px 对话核心优先且纵排不重叠",
                          tablet_stacked, json.dumps(tablet))
                    landing.set_viewport_size({"width": 1024, "height": 900})
                    landing.wait_for_timeout(300)
                    desktop = landing.evaluate(
                        "()=>({rects:[...document.querySelectorAll('.rail-left,.chat-core,.rail-right')]"
                        ".map(e=>{const r=e.getBoundingClientRect();"
                        "return [Math.round(r.x),Math.round(r.y),Math.round(r.width)];})})")
                    desktop_side_by_side = (
                        len(desktop["rects"]) == 3
                        and desktop["rects"][1][2] >= 280
                        and max(y for _, y, _ in desktop["rects"]) - min(y for _, y, _ in desktop["rects"]) <= 4
                        and desktop["rects"][0][0] < desktop["rects"][1][0] < desktop["rects"][2][0])
                    landing.screenshot(path=str(OUT / "02-desktop-1024.png"), full_page=True)
                    check("桌面 1024px 三栏同排且中栏可用",
                          desktop_side_by_side, json.dumps(desktop))
                    for boundary_width in (1023, 1200, 1201):
                        landing.set_viewport_size({"width": boundary_width, "height": 900})
                        landing.wait_for_timeout(300)
                        boundary = landing.evaluate(
                            "()=>({sw:document.documentElement.scrollWidth,"
                            "cw:document.documentElement.clientWidth,"
                            "input:document.querySelector('#chat-input textarea')"
                            ".getBoundingClientRect().width,"
                            "rects:[...document.querySelectorAll('.rail-left,.chat-core,.rail-right')]"
                            ".map(e=>{const r=e.getBoundingClientRect();"
                            "return [r.x,r.y,r.width,r.bottom];})})")
                        rects = boundary["rects"]
                        same_row = (
                            len(rects) == 3 and rects[1][2] >= 280
                            and max(rect[1] for rect in rects) - min(rect[1] for rect in rects) <= 4
                            and rects[0][0] < rects[1][0] < rects[2][0])
                        stacked = (
                            boundary["sw"] == boundary["cw"] and boundary["input"] >= 280
                            and rects[1][1] < rects[0][1]
                            and rects[0][3] <= rects[2][1] + 1)
                        boundary_ok = stacked if boundary_width == 1023 else (
                            same_row and boundary["sw"] == boundary["cw"])
                        landing.screenshot(path=str(OUT / f"03-boundary-{boundary_width}.png"), full_page=True)
                        check(f"响应式边界 {boundary_width}px", boundary_ok, json.dumps(boundary))
                    check(
                        "首屏含上传你的游戏入口",
                        "上传并分析" in landing_text and "上传你的游戏" in landing_text,
                    )
                    missing = [n for n in static_evidence_needles() if n not in landing_text]
                    check("首屏展示真实封存台账且标明非实时", not missing, "缺：" + repr(missing))
                    check("禁用模型时横幅明示未配置", "推理端点未配置" in landing_text)
                    landing.close()

                    # P2-5：真实上传点击→分析 e2e（本地 normal 无模型 ⇒ 报告走降级，仍须产出）。
                    up = open_page(browser, url, all_errors)
                    try:
                        game_file = OUT / "upload-e2e-game.html"
                        game_file.write_text(
                            "<!doctype html><html><head><meta charset='utf-8'><title>t</title></head>"
                            "<body><button id='mine'>Mine</button><div id='status'>Ready</div><script>"
                            "var n=0;function render(){document.getElementById('status').textContent="
                            "n>=2?'You win':'Mined '+n;}"
                            "document.getElementById('mine').onclick=function(){if(n<2)n++;render();};"
                            "window.__GSPP__.register({meta:{id:'upload-e2e',title:'Upload E2E'},"
                            "reset:function(){n=0;render();},read:function(){return {n:n,over:n>=2,won:n>=2};},"
                            "actions:function(){return [{name:'mine'}];},"
                            "apply:function(a){if(a.name==='mine'&&n<2)n++;render();},"
                            "isOver:function(s){return s.over;},isWin:function(s){return s.won;},"
                            "key:function(s){return {n:s.n};},snapshot:function(){return {n:n};},"
                            "restore:function(s){n=s.n;render();}});render();</script></body></html>",
                            encoding="utf-8",
                        )
                        with up.expect_response(lambda response: response.url.split("?")[0].endswith("/gradio_api/upload")) as upload_response:
                            up.locator('input[type="file"]').first.set_input_files(str(game_file))
                        upload_result = upload_response.value
                        assert upload_result.ok, upload_result.status
                        upload_path = upload_result.json()[0]
                        up.locator('[aria-label="upload-e2e-game.html"]').wait_for(
                            state="visible", timeout=20_000)
                        statuses = [up.request.get(url.rstrip("/") + "/" + prefix + quote(upload_path, safe="/")).status
                                    for prefix in ("gradio_api/file=", "file=")]
                        statuses.append(up.request.get(
                            url.rstrip("/") + "/file/" + quote(upload_path, safe="/")).status)
                        check("上传原件不可下载", statuses == [403, 403, 403], str(statuses))
                        up.get_by_role("button", name="上传并分析", exact=True).click()
                        try:
                            wait_chat_reports(up, 1, timeout_s=180)
                            up_text = chat_text(up)
                            up_error = ""
                        except AssertionError as exc:
                            up_text = chat_text(up)
                            up_error = str(exc)
                        up.screenshot(path=str(OUT / "05-upload-e2e.png"), full_page=True)
                        check("上传点击→分析 e2e 在 Chatbot 产出体检报告",
                              not up_error and not upload_report_issues(up_text),
                              up_error or up_text[up_text.find("AI 体检报告"):][:160])
                        check("负控：缺报告/运行出错判红，有报告沉默",
                              upload_report_issues("没有报告") == ["upload"]
                              and upload_report_issues("运行出错") == ["upload"]
                              and upload_report_issues("AI 体检报告：试玩中断") == ["upload"]
                              and upload_report_issues("AI 体检报告：AI 试玩了 20 步") == ["upload"]
                              and upload_report_issues("AI 体检报告：AI 试玩了 20 步 到达胜利结局") == [])
                    finally:
                        up.close()

                    # T3：移动 375px 页面级横向溢出（封存证据宽表须内部横滚）。
                    mob = browser.new_page(viewport={"width": 375, "height": 700})
                    attach_error_recorder(mob, all_errors)
                    mob.goto(url, wait_until="domcontentloaded", timeout=90_000)
                    mob.get_by_role("button", name="发送", exact=True).wait_for(
                        state="visible", timeout=60_000)
                    mob.wait_for_timeout(1200)
                    mw = mob.evaluate(
                        "()=>({sw:document.documentElement.scrollWidth,"
                        "cw:document.documentElement.clientWidth})")
                    mob.screenshot(path=str(OUT / "06-mobile-375.png"), full_page=True)
                    check("移动 375px 页面无横向溢出",
                          not mobile_overflow_issues(mw["sw"], mw["cw"]), f"sw={mw['sw']} cw={mw['cw']}")
                    check("负控：超宽判红、等宽沉默",
                          mobile_overflow_issues(500, 375) == ["mobile-overflow"]
                          and mobile_overflow_issues(375, 375) == [])
                    mob.close()

                    typo = open_page(browser, url, all_errors)
                    try:
                        pick(typo, "分析的游戏", "blocky-jump")
                        pick(typo, "缺陷臂", "有缺陷臂 maxgap=6")
                        pick(typo, "策略", "curiosity")
                        tchat = typo.locator("#chat-input textarea")
                        tchat.fill("分析当前游戏")
                        tchat.press("Enter")
                        wait_chat_reports(typo, 1)

                        def scale():
                            return typo.evaluate("""() => {
                                const fs = sel => {
                                    const el = document.querySelector(sel);
                                    return el ? parseFloat(getComputedStyle(el).fontSize) : null;
                                };
                                const lh = sel => {
                                    const el = document.querySelector(sel);
                                    if (!el) return null;
                                    const cs = getComputedStyle(el);
                                    return parseFloat(cs.lineHeight) / parseFloat(cs.fontSize);
                                };
                                const heights = [...document.querySelectorAll('.step-btn')]
                                    .filter(b => b.getClientRects().length)
                                    .map(b => b.getBoundingClientRect().height);
                                let min = 99;
                                for (const el of document.querySelectorAll('body *')) {
                                    if (!el.getClientRects().length) continue;
                                    if (![...el.childNodes].some(n => n.nodeType === 3 && n.textContent.trim())) continue;
                                    const s = parseFloat(getComputedStyle(el).fontSize);
                                    if (s < min) min = s;
                                }
                                return {chat: fs('.chat-core .message-row'), body: fs('.panel .prose'),
                                        secondary: fs('.rail input'), chatLh: lh('.chat-core .message-row'),
                                        btnMin: heights.length ? Math.min(...heights) : null, minFont: min};
                            }""")

                        desk = scale()
                        typo.set_viewport_size({"width": 375, "height": 812})
                        typo.wait_for_timeout(600)
                        narrow = scale()
                        check("字阶三档随断点自适应（聊天/正文/次级）",
                              desk["chat"] == 14 and desk["body"] == 13.5 and desk["secondary"] == 12.5
                              and narrow["chat"] == 15 and narrow["body"] == 14 and narrow["secondary"] == 13,
                              json.dumps({"desktop": desk, "narrow": narrow}, ensure_ascii=False))
                        check("窄屏聊天与正文≥14px 且行高≥1.6",
                              narrow["chat"] >= 14 and narrow["body"] >= 14 and narrow["chatLh"] >= 1.6,
                              json.dumps(narrow, ensure_ascii=False))
                        check("窄屏主操作按钮触达高度≥44px",
                              narrow["btnMin"] is not None and narrow["btnMin"] >= 44,
                              str(narrow["btnMin"]))
                        check("可见文本最小字号≥11px",
                              desk["minFont"] >= 11 and narrow["minFont"] >= 11,
                              f"desk={desk['minFont']} narrow={narrow['minFont']}")
                    finally:
                        typo.close()

                    # T4：打印面与外层容器；键盘焦点环；原生控件 color-scheme。
                    pr = browser.new_page(viewport={"width": 1280, "height": 900})
                    attach_error_recorder(pr, all_errors)
                    pr.goto(url, wait_until="domcontentloaded", timeout=90_000)
                    pr.get_by_role("button", name="发送", exact=True).wait_for(
                        state="visible", timeout=60_000)
                    pr.wait_for_timeout(800)
                    pr.emulate_media(media="print")
                    pr.wait_for_timeout(500)
                    pm = pr.evaluate(
                        "()=>{const q=s=>document.querySelector(s);const qa=s=>[...document.querySelectorAll(s)];"
                        "const d=e=>e?getComputedStyle(e).display:null;"
                        "return {bg:getComputedStyle(q('.gradio-container')).backgroundColor,"
                        "rail:d(q('.rail')),tabs:d(q('.pt-inspector-tabs')),"
                        "acc:d(q('.accordion,[class*=accordion]')),composer:d(q('#chat-input')),"
                        "send:qa('button').filter(e=>(e.innerText||'').trim()==='发送').map(d)};}")
                    pr.screenshot(path=str(OUT / "07-print.png"), full_page=True)
                    check("打印面容器浅色且交互区隐藏",
                          pm["bg"] == "rgb(255, 255, 255)" and pm["rail"] == "none"
                          and pm["tabs"] == "none" and pm["acc"] == "none", json.dumps(pm))
                    check("打印面隐藏聊天输入与发送按钮",
                          pm["composer"] == "none" and pm["send"] and all(x == "none" for x in pm["send"]),
                          json.dumps(pm))
                    pe = pr.evaluate(
                        "()=>{const d=e=>e?getComputedStyle(e).display:null;"
                        "const qa=s=>[...document.querySelectorAll(s)];"
                        "const h=[...document.querySelectorAll('h2,h3')]"
                        ".find(e=>(e.innerText||'').includes('本地封存证据'));"
                        "const body=(document.body.innerText||'');"
                        "return {stage:qa('.block.stage.hide-container').map(d),"
                        "padded:qa('.stage-col .block.panel.padded').map(d),"
                        "kept:body.includes('外部作品')&&body.includes('已留档发现'),"
                        "h3:h?getComputedStyle(h).color:null,"
                        "h3_visible:!!h&&h.getBoundingClientRect().height>0};}")
                    check("打印面无空壳容器、标题深色且封存表保留",
                          pe["stage"] and all(x == "none" for x in pe["stage"])
                          and all(x == "none" for x in pe["padded"])
                          and pe["h3"] == "rgb(17, 17, 17)" and pe["kept"] and pe["h3_visible"],
                          json.dumps(pe))
                    # A：深色模式下打印必须回浅色 token（:root[data-pt-theme=dark] 重置）。
                    pr.emulate_media(media="screen")
                    pr.wait_for_timeout(200)
                    pr.locator("#pt-appearance").select_option("dark")
                    pr.wait_for_timeout(400)
                    pr.emulate_media(media="print")
                    pr.wait_for_timeout(300)
                    pd = pr.evaluate(
                        "()=>{const s=getComputedStyle(document.documentElement);"
                        "return {bg:s.getPropertyValue('--pt-bg').trim(),"
                        "text:s.getPropertyValue('--pt-text').trim(),"
                        "scheme:s.colorScheme,"
                        "container:getComputedStyle(document.querySelector('.gradio-container')).backgroundColor};}")
                    check("打印态深色 token 重置为浅色",
                          pd["bg"] == "#fff" and pd["text"] == "#111"
                          and "light" in (pd["scheme"] or "")
                          and pd["container"] == "rgb(255, 255, 255)", json.dumps(pd))
                    pr.emulate_media(media="screen")
                    pr.locator("#pt-appearance").select_option("light")
                    pr.wait_for_timeout(400)
                    pr.emulate_media(media="screen")
                    pr.wait_for_timeout(300)
                    pr.get_by_role("button", name="发送", exact=True).focus()
                    pr.wait_for_timeout(700)
                    fm = pr.evaluate(
                        "()=>{const a=document.activeElement,s=getComputedStyle(a);"
                        "return {tag:a.tagName,outline:s.outlineWidth+' '+s.outlineStyle+' '+s.outlineColor,"
                        "scheme:getComputedStyle(document.documentElement).colorScheme};}")
                    check("键盘焦点环 2px 靛蓝",
                          fm["outline"] == "2px solid rgb(91, 91, 214)", json.dumps(fm))
                    check("color-scheme 为 light", "light" in (fm["scheme"] or ""), json.dumps(fm))
                    pr.close()

                    st = browser.new_page(viewport={"width": 1280, "height": 900})
                    attach_error_recorder(st, all_errors)
                    st.goto(url, wait_until="domcontentloaded", timeout=90_000)
                    st.get_by_role("button", name="发送", exact=True).wait_for(
                        state="visible", timeout=60_000)
                    neg = browser.new_page(viewport={"width": 1280, "height": 900})
                    neg.goto(url, wait_until="domcontentloaded", timeout=90_000)
                    neg.get_by_role("button", name="发送", exact=True).wait_for(
                        state="visible", timeout=60_000)
                    neg.evaluate("""() => {
                        const planted = document.createElement('div');
                        planted.id = 'planted-static-report';
                        planted.textContent = 'AI 体检报告';
                        document.body.append(planted);
                    }""")
                    planted_text = body_text(neg)
                    check("负控：Chatbot 外静态文案不冒充对话报告",
                          planted_text.count("AI 体检报告") >= 1 and chat_report_count(neg) == 0,
                          f"body_reports={planted_text.count('AI 体检报告')} chat_reports={chat_report_count(neg)}")
                    neg.locator("#planted-static-report").evaluate("el => el.remove()")
                    neg.locator(CHAT_LOG).evaluate("""root => {
                        const row = document.createElement('div');
                        row.className = 'message-row bot-row';
                        row.textContent = 'AI 体检报告\\nAI 体检报告';
                        root.append(row);
                    }""")
                    duplicate_snapshot = chat_snapshot(neg)
                    check("负控：同一 bot 气泡重复标题只计一轮",
                          duplicate_snapshot["reports"] == 1
                          and duplicate_snapshot["text"].count("AI 体检报告") == 2,
                          f"text_reports={duplicate_snapshot['text'].count('AI 体检报告')} "
                          f"rounds={duplicate_snapshot['reports']}")
                    neg.locator(CHAT_LOG).evaluate("""root => {
                        const second = document.createElement('div');
                        second.className = 'message-row bot-row';
                        second.textContent = 'AI 体检报告';
                        root.append(second);
                    }""")
                    check("正控：两个 bot 气泡计两轮", chat_report_count(neg) == 2)
                    neg.close()
                    pick(st, "分析的游戏", "maze-exit")
                    st.locator('input[aria-label="随机种子"]').first.fill("20261105")
                    st.locator('input[aria-label="随机种子"]').first.press("Tab")
                    chat = st.locator("#chat-input textarea")
                    chat.fill("分析当前游戏")
                    chat.press("Enter")
                    busy_baseline = busy_message_count(st)
                    chat.fill("分析当前游戏")
                    chat.press("Enter")
                    busy_text = wait_chat_busy(st, baseline=busy_baseline)
                    check("重复触发被单一活动任务挡住且不覆盖历史",
                          "上一条分析还在运行" in busy_text and "分析当前选中的游戏" in busy_text,
                          busy_text[:300])
                    early_deadline = time.monotonic() + 30
                    early_text = chat_text(st)
                    while time.monotonic() < early_deadline and not (
                            "载入游戏包" in early_text or "浏览器已启动" in early_text):
                        st.wait_for_timeout(250)
                        early_text = chat_text(st)
                    check("对话流先出现过程工具卡",
                          "载入游戏包" in early_text or "浏览器已启动" in early_text,
                          early_text[:200])
                    try:
                        wait_chat_reports(st, 1)
                    except AssertionError:
                        st.screenshot(path=str(OUT / "79-chat-first-timeout.png"), full_page=False)
                        raise
                    first_metrics = chat_final_metrics(st)
                    check("首轮最终报告位于 Chatbot 且自动滚动可见",
                          "AI 体检报告" in first_metrics["last_text"]
                          and "bot-row" in first_metrics["last_class"]
                          and first_metrics["last_bottom_visible"]
                          and first_metrics["distance_to_bottom"] <= 2,
                          json.dumps(first_metrics, ensure_ascii=False))
                    st.get_by_label("或游戏 URL", exact=True).fill("https://example.com/stale.html")
                    chat_input = st.get_by_placeholder(COMPOSER_PLACEHOLDER)
                    chat_input.fill("分析当前游戏")
                    chat_input.press("Enter")
                    st.wait_for_timeout(1000)
                    check("对话发送后清空输入", chat_input.input_value() == "", chat_input.input_value())
                    chat_input.fill("这条草稿等报告完成后再发")
                    active = wait_chat_active_progress(st, 1, allow_completed=True)
                    draft_visible = chat_input.input_value() == "这条草稿等报告完成后再发"
                    if active["completed"]:
                        progressed = active
                        progressed_ok = progressed["reports"] == 2
                    else:
                        progressed = wait_chat_active_progress(
                            st, 1, previous_text=active["round_text"], allow_completed=True)
                        progressed_ok = (progressed["reports"] == 1
                                         and progressed["round_text"] != active["round_text"]) \
                            or progressed["completed"]
                    check("草稿输入时第二轮在活动流或已完整完成且草稿保留",
                          draft_visible and progressed_ok,
                          json.dumps({"active": active, "progressed": progressed,
                                      "draft": chat_input.input_value()}, ensure_ascii=False))
                    wait_chat_reports(st, 2)
                    check("分析进度与心跳不清空运行期间的新草稿",
                          chat_input.input_value() == "这条草稿等报告完成后再发",
                          chat_input.input_value())
                    dialog_text = chat_text(st)
                    dialog_reports = chat_report_count(st)
                    final_metrics = chat_final_metrics(st)
                    check("显式当前游戏指令优先于陈旧 URL 且不跳转",
                          dialog_reports == 2 and st.url == url,
                          f"rounds={dialog_reports} url={st.url}")
                    check("第二轮最终报告可见且 Chatbot 保持底部",
                          "AI 体检报告" in final_metrics["last_text"]
                          and "bot-row" in final_metrics["last_class"]
                          and final_metrics["last_bottom_visible"]
                          and final_metrics["distance_to_bottom"] <= 2,
                          json.dumps(final_metrics, ensure_ascii=False))
                    st.screenshot(path=str(OUT / "80-chat-dialog.png"), full_page=False)
                    st.close()

                    for name, policy, seed in (
                        ("A-curiosity", "curiosity", 20261105),
                        ("B-clue", "clue", 20261106),
                    ):
                        data = run_sequence(browser, url, name, policy, seed, all_errors,
                                            feedback_loop=name == "A-curiosity")
                        sequences.append(data)
                        issues = sequence_issues(name, data)
                        check(f"{name} 试玩→复现→人工补丁修复闭环", not issues, ",".join(issues))

                    page = open_page(browser, url, all_errors)
                    try:
                        pick(page, "分析的游戏", "blocky-jump")
                        pick(page, "缺陷臂", "干净臂 maxgap=3")
                        chat = page.locator("#chat-input textarea")
                        chat.fill("分析当前游戏")
                        chat.press("Enter")
                        wait_chat_reports(page, 1)
                        clean_scan = chat_text(page)
                        check("干净臂左栏选择生效：无 softlock 且如实报无缺陷",
                              "softlock" not in clean_scan and "unwinnable" not in clean_scan
                              and "未发现崩溃/报错" in clean_scan,
                              clean_scan[:200])
                    finally:
                        page.close()

                    page = open_page(browser, url, all_errors)
                    try:
                        # 页签计数由 demo.load→refresh_runs 水合，等真值到位再读。
                        page.wait_for_function(
                            "() => [...document.querySelectorAll('[role=\"tab\"]')]"
                            ".some(t => /差异\\s*\\d/.test(t.innerText || ''))",
                            timeout=30_000)
                        tab_texts = page.evaluate(
                            "()=>[...document.querySelectorAll('[role=\"tab\"]')]"
                            ".map(t=>(t.innerText||'').trim())")
                        diff_label = next((t for t in tab_texts if t.startswith("差异")), "")
                        diff_n = int("".join(ch for ch in diff_label if ch.isdigit()) or "-1")
                        expected_pairs = diff_pair_expected(ui._RUN_STORE.list(20))
                        check("差异页签计数==同游戏相邻可对比运行对数",
                              diff_n == expected_pairs,
                              f"label={diff_label} expected={expected_pairs}")
                        nav = collect_nav_badges(page)
                        runs_expected = len(ui._run_choices())
                        review_fn = getattr(ui, "_pending_review_count", None)
                        review_expected = review_fn(ui._RUN_STORE.list(20)) if review_fn else -1
                        nav_nums = [int("".join(c for c in t if c.isdigit()) or "-1")
                                    for t in nav["counts"]]
                        check("侧栏运行历史/修复审查计数==真实台账",
                              len(nav_nums) >= 2 and nav_nums[0] == runs_expected
                              and nav_nums[1] == review_expected,
                              json.dumps({"nav": nav_nums, "runs": runs_expected,
                                          "review": review_expected}, ensure_ascii=False))
                        open_tab(page, "差异")
                        select_a = page.locator('input[aria-label="对比 A"]')
                        select_b = page.locator('input[aria-label="对比 B"]')
                        select_a.wait_for(state="visible", timeout=20_000)
                        select_a.click()
                        options = page.locator('[role="option"]:visible')
                        option_count = options.count()
                        check("运行对比提供两次历史选择", option_count >= 2, str(option_count))
                        options.nth(0).click()
                        select_b.click()
                        page.locator('[role="option"]:visible').nth(1).click()
                        page.get_by_role("button", name="对比两次运行", exact=True).click()
                        table = page.locator(".comparison table")
                        table.wait_for(state="visible", timeout=20_000)
                        comparison_text = table.inner_text()
                        comparison_geometry = table.evaluate(
                            """root => [...root.querySelectorAll('thead th')].map(cell => {
                                const rect = cell.getBoundingClientRect();
                                return {text: cell.innerText, width: rect.width, top: rect.top};
                            })"""
                        )
                        check("运行对比两列并排且缺失指标不填零",
                              all(label in comparison_text for label in
                                  ("缺陷数", "状态数", "探测深度", "覆盖率", "耗时", "Token", "成本", "结论"))
                              and comparison_text.count("未采集") >= 2
                              and len(comparison_geometry) == 3
                              and all(cell["width"] > 0 for cell in comparison_geometry)
                              and max(cell["top"] for cell in comparison_geometry)
                                  - min(cell["top"] for cell in comparison_geometry) <= 1,
                              json.dumps({"text": comparison_text, "geometry": comparison_geometry}, ensure_ascii=False))
                        open_tab(page, "运行")
                        page.get_by_role("button", name="导出报告", exact=True).click()
                        report_downloads = []
                        for filename, marker in (("report.md", "# PlayTest 运行报告"),
                                                 ("report.json", "playtest/run-export/1")):
                            link = page.locator(f'a[href*="/gradio_api/file="][href$="{filename}"]').first
                            link.wait_for(state="visible", timeout=20_000)
                            response = page.request.get(link.evaluate("anchor => anchor.href"))
                            body = response.text() if response.ok else ""
                            report_downloads.append({"file": filename, "status": response.status,
                                                     "bytes": len(body.encode("utf-8")),
                                                     "has_schema": marker in body})
                        check("Markdown 与 JSON 运行报告均可真实下载",
                              all(item["status"] == 200 and item["bytes"] > 0 and item["has_schema"]
                                  for item in report_downloads),
                              json.dumps(report_downloads, ensure_ascii=False))
                        open_tab(page, "差异")
                        page.get_by_role("button", name="导出 Issue 草稿", exact=True).click()
                        issue_link = page.locator('a[href*="/gradio_api/file="][href$="issue.md"]')
                        issue_link.wait_for(state="visible", timeout=20_000)
                        issue_href = issue_link.evaluate("link => link.href")
                        issue_response = page.request.get(issue_href)
                        issue_text = issue_response.text() if issue_response.ok else ""
                        check("Issue 草稿可下载且明确未自动创建",
                              issue_response.ok and "未自动创建 Issue" in issue_text
                              and "复现包" in issue_text,
                              f"status={issue_response.status} bytes={len(issue_text.encode('utf-8'))}")
                        page.screenshot(path=str(OUT / "81-run-comparison-issue.png"), full_page=True)
                        page.set_viewport_size({"width": 375, "height": 900})
                        mobile_geometry = table.evaluate(
                            """root => ({
                                cells: [...root.querySelectorAll('thead th')].map(cell => {
                                    const rect = cell.getBoundingClientRect();
                                    return {text: cell.innerText, width: rect.width, top: rect.top};
                                }),
                                pageWidth: document.documentElement.scrollWidth,
                                viewportWidth: window.innerWidth,
                                panelWidth: root.parentElement.clientWidth,
                                panelScrollWidth: root.parentElement.scrollWidth,
                            })"""
                        )
                        check("运行对比窄屏三列可读且不撑破页面",
                              table.is_visible()
                              and len(mobile_geometry["cells"]) == 3
                              and all(cell["width"] > 0 for cell in mobile_geometry["cells"])
                              and mobile_geometry["pageWidth"] <= mobile_geometry["viewportWidth"]
                              and mobile_geometry["panelScrollWidth"] <= mobile_geometry["panelWidth"],
                              json.dumps(mobile_geometry, ensure_ascii=False))
                        page.screenshot(path=str(OUT / "82-run-comparison-issue-mobile.png"), full_page=True)
                    finally:
                        page.close()

                if sequences:
                    baseline = sequence_issues("A-curiosity", sequences[0])
                    check("仪器正向对照：真实首条序列无判红项", baseline == [], repr(baseline))
                    wrong_selector = dict(sequences[0], replay="错误选择器读到的不相关面板")
                    check(
                        "负控：错误选择器必须只判红 replay",
                        sequence_issues("A-curiosity", wrong_selector) == ["A-curiosity replay"],
                    )
                    empty_result = dict(sequences[0], fix="")
                    check(
                        "负控：空修复结果必须只判红 fix",
                        sequence_issues("A-curiosity", empty_result) == ["A-curiosity fix"],
                    )
                else:
                    check("仪器负控有真实序列作为正向对照", False)
                check(
                    "负控：console 异常必须判红且空列表不红",
                    console_issues([{"type": "console", "text": "planted"}]) == ["console/pageerror"]
                    and console_issues([]) == [],
                )

            finally:
                browser.close()

        (OUT / "console.json").write_text(
            json.dumps(all_errors, ensure_ascii=False, indent=2), encoding="utf-8",
        )
        check("真实页面零 console/pageerror", not console_issues(all_errors), repr(all_errors[:3]))
    except Exception as exc:
        check("UI 验收驱动无异常", False, f"{type(exc).__name__}: {exc}"[:800])

    (OUT / "sequences.json").write_text(
        json.dumps(sequences, ensure_ascii=False, indent=2), encoding="utf-8",
    )
    failed = [row for row in RESULTS if not row["ok"]]
    summary = {
        "ok": not failed,
        "checks": RESULTS,
        "artifacts": str(OUT),
        "visual_scope": ["桌面首屏", "两条扫描/回放/修复态", "P1 两轮审批与执行反馈", "Chromium 故障态", "上传点击e2e", "对话流与重复触发保护", "运行对比与 Issue 桌面/375px", "移动375px", "打印面"],
        "not_tested": ["公开创空间"],
    }
    (OUT / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8",
    )
    print(f"evidence={OUT}")
    print(f"release ui: {'PASS' if not failed else 'FAIL'} {len(RESULTS) - len(failed)}/{len(RESULTS)}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
