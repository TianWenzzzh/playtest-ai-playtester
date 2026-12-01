import json
import os
import pathlib
import sys
import time
from datetime import datetime

from playwright.sync_api import sync_playwright

ROOT = pathlib.Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
OUT = ROOT / "out" / "task7-ui" / (datetime.now().strftime("%Y%m%d-%H%M%S") + f"-{os.getpid()}")
OUT.mkdir(parents=True, exist_ok=False)
RESULTS = []
ERRORS = []


def check(label, ok, detail=""):
    RESULTS.append({"label": label, "ok": bool(ok), "detail": str(detail)})
    print(f"{'PASS' if ok else 'FAIL'} {label} [{detail}]", flush=True)


def text(page):
    return page.locator("body").inner_text()


def wait_text(page, needles, timeout=240, forbidden=()):
    deadline = time.monotonic() + timeout
    current = ""
    previous = None
    stable_since = None
    while time.monotonic() < deadline:
        current = text(page)
        matched = (any(needle in current for needle in needles)
                   and all(value not in current for value in forbidden))
        if matched and current == previous:
            if stable_since is None:
                stable_since = time.monotonic()
            if time.monotonic() - stable_since >= 0.75:
                return current
        else:
            stable_since = None
        previous = current
        page.wait_for_timeout(250)
    raise AssertionError(f"timeout: {needles}; tail={current[-800:]}")


def wait_rendered(page):
    for frame in page.frames:
        frame.wait_for_load_state("load", timeout=30000)
    page.evaluate("""async () => {
      await Promise.all(Array.from(document.images).map(image =>
        image.complete ? Promise.resolve() : image.decode().catch(() => {})));
      await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
    }""")


def wait_canvas_content(page, timeout=10000):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for frame in page.frames:
            for index in range(frame.locator("canvas").count()):
                value = frame.locator("canvas").nth(index).evaluate("""canvas => {
                    const ctx = canvas.getContext('2d');
                    if (!ctx) return {non_black: 0, colors: 0};
                    const data = ctx.getImageData(0, 0, canvas.width, canvas.height).data;
                    const colors = new Set();
                    let nonBlack = 0;
                    for (let y = 0; y < canvas.height; y += 16) {
                        for (let x = 0; x < canvas.width; x += 16) {
                            const i = (y * canvas.width + x) * 4;
                            colors.add(`${data[i]},${data[i+1]},${data[i+2]},${data[i+3]}`);
                            if (data[i] || data[i+1] || data[i+2]) nonBlack += 1;
                        }
                    }
                    return {non_black: nonBlack, colors: colors.size};
                }""")
                if value["non_black"]:
                    return value
        page.wait_for_timeout(250)
    raise AssertionError("canvas has no non-black pixels")


def open_page(browser, url, width=1440, height=1000):
    page = browser.new_page(viewport={"width": width, "height": height})
    page.on("console", lambda msg: ERRORS.append({"type": "console", "text": msg.text}) if msg.type == "error" else None)
    page.on("pageerror", lambda exc: ERRORS.append({"type": "pageerror", "text": str(exc)}))
    page.goto(url, wait_until="domcontentloaded", timeout=90000)
    page.get_by_role("button", name="① 开始试玩", exact=True).wait_for(state="visible", timeout=60000)
    return page


def pick(page, label, value):
    select = page.locator(f'select[aria-label="{label}"]')
    if select.count():
        select.select_option(label=value)
        return
    field = page.locator(f'input[aria-label="{label}"]').first
    field.wait_for(state="visible", timeout=20000)
    field.click()
    page.get_by_role("option").filter(has_text=value).first.click()


def analyze(page, game, label=None):
    pick(page, "分析的游戏", game)
    page.get_by_role("button", name="🔍 AI 试玩分析", exact=True).click()
    result = wait_text(page, ("AI 体检报告", "运行出错"))
    wait_rendered(page)
    page.screenshot(path=str(OUT / f"analyze-{label or game}.png"), full_page=True)
    return result


def mobile_probe(page):
    baseline = page.evaluate("""() => {
      const d = document.documentElement;
      return {scrollWidth: d.scrollWidth, clientWidth: d.clientWidth};
    }""")
    positive = page.evaluate("""() => {
      const d = document.documentElement;
      const old = document.body.style.width;
      document.body.style.width = '2000px';
      const value = {scrollWidth: d.scrollWidth, clientWidth: d.clientWidth};
      document.body.style.width = old;
      return value;
    }""")
    check("390px 页面无横向溢出", baseline["scrollWidth"] <= baseline["clientWidth"], baseline)
    check("390px 量尺正对照确实开火", positive["scrollWidth"] > positive["clientWidth"], positive)
    return {"baseline": baseline, "positive_control": positive}


def main():
    summary = {"cases": RESULTS, "errors": ERRORS, "status": "failed"}
    try:
        from playtest.env import resolve_browser
        with sync_playwright() as p:
            args = {"headless": True, "args": ["--disable-gpu", "--mute-audio", "--no-sandbox", "--no-proxy-server"]}
            executable = resolve_browser()
            if executable:
                args["executable_path"] = executable
            browser = p.chromium.launch(**args)
            try:
                page = open_page(browser, "http://127.0.0.1:17867/")
                result = analyze(page, "2048", "2048-real")
                check("2048 分析完成并诚实降级", "AI 试玩了 20 步" in result and "模型端点未配置" in result and "试玩中断" not in result)
                page.close()

                page = open_page(browser, "http://127.0.0.1:17867/")
                page.locator('input[type="file"][data-testid="file-upload"]').set_input_files(str(ROOT / ".superpowers/sdd/2026-11-26-championship-sprint/task-7-tiny-clicker.html"))
                page.get_by_role("button", name="📤 上传并分析", exact=True).click()
                result = wait_text(page, ("AI 体检报告", "找不到 index.html", "上传失败"))
                check("tiny clicker 上传分析完成", "AI 体检报告" in result and "AI 试玩了" in result and "试玩中断" not in result, result[-240:])
                wait_rendered(page)
                page.screenshot(path=str(OUT / "upload-tiny-clicker.png"), full_page=True)
                page.close()

                page = open_page(browser, "http://127.0.0.1:17867/")
                pick(page, "夹具游戏", "blocky-jump")
                pick(page, "缺陷臂", "有缺陷臂 maxgap=6")
                page.get_by_role("button", name="① 开始试玩", exact=True).click()
                scan = wait_text(page, ("本局结论", "运行出错"))
                check("blocky 扫描发现 unwinnable", "本局结论：unwinnable" in scan)
                canvas = wait_canvas_content(page)
                check("blocky 画布确有绘制像素", canvas["non_black"] > 0, canvas)
                wait_rendered(page)
                page.screenshot(path=str(OUT / "scan-blocky.png"), full_page=True)
                page.get_by_role("tab", name="复现包", exact=True).click()
                link = page.locator('a[href*="/gradio_api/file="][href$=".json"]').first
                link.wait_for(state="visible", timeout=20000)
                response = page.request.get(link.evaluate("a => a.href"))
                pack = response.json()
                check("复现包可下载且 schema 正确", response.ok and pack.get("schema") == "gspp/repro/1", response.status)
                page.get_by_role("button", name="② 一键复现", exact=True).click()
                replay = wait_text(page, ("回放校验：", "运行出错"))
                check("blocky replay 通过", "回放校验：通过" in replay and "bit_reproducible" in replay)
                wait_rendered(page)
                page.screenshot(path=str(OUT / "replay-blocky.png"), full_page=True)
                page.close()

                page = open_page(browser, "http://127.0.0.1:17867/")
                page.get_by_role("tab", name="复现包", exact=True).click()
                page.get_by_placeholder('{ "schema": "gspp/repro/1", ... }').fill('{"schema":"gspp/repro/1"}')
                page.get_by_role("button", name="② 一键复现", exact=True).click()
                bad = wait_text(page, ("复现包结构不完整", "运行出错"), forbidden=("加载中",))
                check("坏包明确拒绝", "复现包结构不完整" in bad and "加载中" not in bad, bad[-180:])
                wait_rendered(page)
                page.screenshot(path=str(OUT / "bad-pack.png"), full_page=True)
                page.close()

                page = open_page(browser, "http://127.0.0.1:17868/")
                fake = analyze(page, "2048", "2048-controlled")
                check("合法证据建议可见", "重开入口可以更明显" in fake and 'this.inputManager.on("move", this.move.bind(this));' in fake)
                check("证据源码无实体转义残留", "&quot;" not in fake)
                check("非法建议整条丢弃", "UNVERIFIABLE_SHOULD_NOT_RENDER" not in fake and "MISSING_EVIDENCE_SHOULD_NOT_RENDER" not in fake)
                check("拒绝数量如实披露", "另有 2 条建议因引用无法核验已丢弃" in fake)
                page.set_viewport_size({"width": 390, "height": 844})
                summary["mobile"] = mobile_probe(page)
                page.screenshot(path=str(OUT / "mobile-390.png"), full_page=True)
                page.close()
                check("浏览器 console/pageerror 为空", not ERRORS, ERRORS)
                summary["status"] = "passed" if all(item["ok"] for item in RESULTS) else "failed"
            finally:
                browser.close()
    finally:
        (OUT / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"ARTIFACTS {OUT}", flush=True)
    return 0 if summary["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
