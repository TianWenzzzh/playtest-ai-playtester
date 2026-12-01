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
    page.get_by_role("button", name="开始分析", exact=True).wait_for(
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
    page.get_by_role("tab", name=name, exact=True).click()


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

        open_tab(page, "产物")
        pack_link = page.locator('a[href*="/gradio_api/file="][href$=".json"]').first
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
            page.get_by_role("button", name="批准补丁", exact=True).click()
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
            page.get_by_role("button", name="批准补丁", exact=True).click()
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
            page.get_by_role("button", name="批准补丁", exact=True).click()
            fix = wait_body(page, ("修复结果：", "运行出错"), timeout_s=360)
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
                        page.get_by_role("button", name="开始分析", exact=True).click()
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
                            for name in ("开始分析", "复现", "修复"))
                        and landing.get_by_role("button", name="① 开始试玩", exact=True).count() == 0,
                    )
                    check(
                        "首屏含白话引导与上传",
                        "在对话里输入" in landing_text and "上传你的游戏" in landing_text,
                    )
                    check(
                        "首屏含单一分析入口",
                        "开始分析" in landing_text and "分析的游戏" in landing_text,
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
                    mob.get_by_role("button", name="开始分析", exact=True).wait_for(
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
                    pr.get_by_role("button", name="开始分析", exact=True).wait_for(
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
                        "send:qa('button').filter(e=>(e.innerText||'').trim()==='开始分析').map(d)};}")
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
                    pr.emulate_media(media="screen")
                    pr.wait_for_timeout(300)
                    pr.get_by_role("button", name="开始分析", exact=True).focus()
                    pr.wait_for_timeout(700)
                    fm = pr.evaluate(
                        "()=>{const a=document.activeElement,s=getComputedStyle(a);"
                        "return {tag:a.tagName,outline:s.outlineWidth+' '+s.outlineStyle+' '+s.outlineColor,"
                        "scheme:getComputedStyle(document.documentElement).colorScheme};}")
                    check("键盘焦点环 2px 香槟",
                          fm["outline"] == "2px solid rgb(138, 106, 47)", json.dumps(fm))
                    check("color-scheme 为 light", "light" in (fm["scheme"] or ""), json.dumps(fm))
                    pr.close()

                    st = browser.new_page(viewport={"width": 1280, "height": 900})
                    attach_error_recorder(st, all_errors)
                    st.goto(url, wait_until="domcontentloaded", timeout=90_000)
                    st.get_by_role("button", name="开始分析", exact=True).wait_for(
                        state="visible", timeout=60_000)
                    neg = browser.new_page(viewport={"width": 1280, "height": 900})
                    neg.goto(url, wait_until="domcontentloaded", timeout=90_000)
                    neg.get_by_role("button", name="开始分析", exact=True).wait_for(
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
                            "第 1 步" in early_text or "浏览器已启动" in early_text):
                        st.wait_for_timeout(250)
                        early_text = chat_text(st)
                    check("对话流先出现过程消息",
                          "第 1 步" in early_text or "浏览器已启动" in early_text,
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
                    chat_input = st.get_by_placeholder("输入“分析当前游戏”，或粘贴游戏 URL 后回车…")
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
                            link = page.locator(f'a[href*="/gradio_api/file="][href$="{filename}"]')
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
