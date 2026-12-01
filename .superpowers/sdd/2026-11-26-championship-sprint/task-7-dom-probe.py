import pathlib
import sys
from playwright.sync_api import sync_playwright

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[3]))
from playtest.env import resolve_browser

with sync_playwright() as p:
    args = {"headless": True, "args": ["--disable-gpu", "--no-sandbox", "--no-proxy-server"]}
    exe = resolve_browser()
    if exe:
        args["executable_path"] = exe
    browser = p.chromium.launch(**args)
    page = browser.new_page(viewport={"width": 1440, "height": 1000})
    page.goto("http://127.0.0.1:17867/", wait_until="domcontentloaded", timeout=90000)
    page.get_by_role("button", name="\u2460 \u5f00\u59cb\u8bd5\u73a9", exact=True).wait_for(state="visible", timeout=60000)
    page.get_by_role("tab", name="\u590d\u73b0\u5305", exact=True).click()
    print(page.locator("textarea").evaluate_all("els => els.map(e => ({aria:e.getAttribute('aria-label'),placeholder:e.getAttribute('placeholder'),id:e.id,cls:e.className}))"))
    print(page.locator("input").evaluate_all("els => els.map(e => ({aria:e.getAttribute('aria-label'),placeholder:e.getAttribute('placeholder'),id:e.id,type:e.type}))"))
    browser.close()
