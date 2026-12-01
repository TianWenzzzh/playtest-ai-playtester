import json
import pathlib
import sys
import time

from playwright.sync_api import sync_playwright

ROOT = pathlib.Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
OUT = ROOT / "out" / "task7-ui" / "postfix-canvas-probe"
OUT.mkdir(parents=True, exist_ok=True)


def pick(page, label, value):
    select = page.locator(f'select[aria-label="{label}"]')
    if select.count():
        select.select_option(label=value)
        return
    field = page.locator(f'input[aria-label="{label}"]').first
    field.click()
    page.get_by_role("option").filter(has_text=value).first.click()


def canvas_readings(page):
    values = []
    for index, frame in enumerate(page.frames):
        for canvas_index in range(frame.locator("canvas").count()):
            canvas = frame.locator("canvas").nth(canvas_index)
            try:
                value = canvas.evaluate("""canvas => {
                    const ctx = canvas.getContext('2d');
                    if (!ctx) return {error: 'no_2d_context'};
                    const w = canvas.width, h = canvas.height;
                    const data = ctx.getImageData(0, 0, w, h).data;
                    const colors = new Set();
                    let nonBlack = 0, samples = 0;
                    for (let y = 0; y < h; y += 16) {
                        for (let x = 0; x < w; x += 16) {
                            const i = (y * w + x) * 4;
                            const key = `${data[i]},${data[i+1]},${data[i+2]},${data[i+3]}`;
                            colors.add(key);
                            if (data[i] || data[i+1] || data[i+2]) nonBlack += 1;
                            samples += 1;
                        }
                    }
                    return {width: w, height: h, colors: colors.size,
                            non_black: nonBlack, samples: samples};
                }""")
            except Exception as exc:
                value = {"error": type(exc).__name__}
            values.append({"frame": index, "url": frame.url, "canvas": canvas_index, **value})
    return values


with sync_playwright() as p:
    from playtest.env import resolve_browser

    args = {"headless": True, "args": ["--disable-gpu", "--mute-audio", "--no-sandbox", "--no-proxy-server"]}
    executable = resolve_browser()
    if executable:
        args["executable_path"] = executable
    browser = p.chromium.launch(**args)
    try:
        page = browser.new_page(viewport={"width": 1440, "height": 1000})
        page.goto("http://127.0.0.1:17867/", wait_until="domcontentloaded", timeout=90000)
        page.get_by_role("button", name="① 开始试玩", exact=True).wait_for(state="visible", timeout=60000)
        pick(page, "夹具游戏", "blocky-jump")
        pick(page, "缺陷臂", "有缺陷臂 maxgap=6")
        page.get_by_role("button", name="① 开始试玩", exact=True).click()
        page.get_by_text("本局结论：unwinnable", exact=False).first.wait_for(state="visible", timeout=120000)
        readings = []
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            current = canvas_readings(page)
            readings.append({"elapsed": round(15 - (deadline - time.monotonic()), 3), "canvases": current})
            if any(item.get("non_black", 0) > 0 for item in current):
                break
            page.wait_for_timeout(500)
        page.screenshot(path=str(OUT / "scan-blocky-delayed.png"), full_page=True)
        (OUT / "readings.json").write_text(json.dumps(readings, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({"samples": len(readings), "last": readings[-1]}, ensure_ascii=True), flush=True)
    finally:
        browser.close()
