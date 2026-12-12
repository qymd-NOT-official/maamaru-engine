"""Run after pnpm build, with Playwright and a local test Chromium installed."""
import mimetypes
import os
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright


def main():
    panel = Path(__file__).resolve().parents[1] / "panel"
    requests = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.environ.get("TEST_CHROMIUM"))
        page = browser.new_page(service_workers="block")

        def fixture(route):
            url = urlsplit(route.request.url)
            if url.hostname != "localhost" or route.request.method != "GET":
                requests.append(route.request.url)
                return route.abort()
            if url.path.startswith("/api/"):
                if "workflow" in url.path:
                    requests.append(url.path)
                if url.path in ("/api/scripts", "/api/settings"):
                    return route.fulfill(json={"scripts": {}, "params": {}})
                return route.fulfill(status=503, body="offline")
            file = panel / url.path.lstrip("/") if url.path != "/" else panel / "static/vue/index.html"
            if file.resolve().is_relative_to(panel / "static") and file.is_file():
                return route.fulfill(path=file, content_type=mimetypes.guess_type(file)[0] or "application/octet-stream")
            return route.abort()

        page.route("**/*", fixture)
        button = page.get_by_role
        def open_editor():
            button("button", name="功能", exact=True).click()
            button("button", name="流程搭建", exact=True).click()

        page.goto("http://localhost/?server=jp")
        open_editor()
        page.get_by_placeholder("给流程起个名字", exact=False).fill("夜间模拟")
        button("button", name="添加第一个步骤").click()
        for name in ["日服内番", "日服收远征", "日服收件箱体检", "日服内番"]:
            page.locator(".wf-catalog-grid button").filter(has_text=name).click()
        button("button", name="选好了").click()
        button("button", name="移除第 4 步").click()
        button("button", name="上移第 2 步").click()
        steps = page.locator(".wf-step")
        expect(steps.first).to_contain_text("日服收远征")
        steps.first.locator(".wf-step-toggle").click()
        steps.first.get_by_label("模拟结果").select_option("ok")
        steps.first.locator(".toggle-control").click()
        steps.nth(1).locator(".wf-step-toggle").click()
        steps.nth(1).get_by_label("模拟结果").select_option("fail")
        button("button", name="保存流程", exact=True).click()
        expect(page.get_by_text("流程已保存", exact=True)).to_be_visible()
        page.reload()
        open_editor()
        expect(steps).to_have_count(3)
        button("button", name="预览执行顺序").click()
        preview = page.get_by_label("执行预览")
        expect(preview.locator("li").first).to_contain_text("模拟原队再派：开")
        expect(preview.locator("li").nth(1)).to_contain_text("模拟结果：失败")
        button("button", name="开始离线模拟").click()
        expect(preview.locator("[aria-current=step]")).to_be_visible()
        log = page.get_by_role("log", name="模拟日志")
        expect(log).to_contain_text("第 2 步 · 日服内番 · 模拟失败，已停止")
        expect(log.locator("li")).to_have_count(2)
        steps.nth(1).locator(".wf-step-toggle").click()
        steps.nth(1).get_by_label("模拟结果").select_option("ok")
        button("button", name="预览执行顺序").click()
        button("button", name="开始离线模拟").click()
        expect(log).to_contain_text("第 3 步 · 日服收件箱体检 · 模拟结果未知，已停止")
        assert not requests, requests
        print("PASS: JP editor, add/remove/reorder, parameters, reload, preview, progress, fail/unknown stop; no external, mutation or workflow API requests")
        browser.close()


if __name__ == "__main__":
    main()
