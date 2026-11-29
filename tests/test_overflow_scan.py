"""scan.js 的“框被撑大”几类检测：问题元素要报，正常元素（限行、限高滚动、正常标题、短列表项）不能报。"""

import json
from pathlib import Path

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

SCAN_JS = (Path(__file__).parent / "overflow_check" / "scan.js").read_text(encoding="utf-8")
LONG = "字" * 600
HTML = f"""
<style>
  body {{ margin: 0; font-size: 16px; line-height: 24px; }}
  .frame__card {{ width: 500px; }}
  .clamp {{ display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 3; overflow: hidden; }}
  .scroller {{ height: 150px; overflow: auto; }}
  .items__row {{ display: flex; flex-wrap: wrap; width: 400px; }}
  .toc__row {{ width: 100px; font-size: 14px; line-height: 20px; }}
  .abil-block {{ display: flex; flex-wrap: wrap; width: 800px; }}
  .abil-list {{ width: 300px; height: 40px; }}
  .abil-sum {{ flex: 1 1 0; min-width: 200px; height: 40px; }}
  .abil-block--stacked .abil-list {{ flex-basis: 100%; }}
</style>
<div class="frame__card">
  <p class="bad-tall">{LONG}</p>
  <p class="ok-clamp clamp">{LONG}</p>
  <div class="scroller"><p class="ok-scroll">{LONG}</p></div>
  <h1 class="ok-title" style="font-size: 24px; margin: 0">页面标题</h1>
  <span class="bad-font" style="font-size: 30px; line-height: 40px; display: block">大字</span>
</div>
<div class="items__row bad-row"><span>标签一</span><span style="flex-basis: 100%">标签二</span>
  <span style="flex-basis: 100%">标签三</span><span style="flex-basis: 100%">标签四</span></div>
<div class="items__row ok-row"><span>短</span></div>
<div class="toc__row bad-toc">{"目" * 40}</div>
<div class="toc__row ok-toc">短目录</div>
<div class="abil-block ok-abil"><div class="abil-list">列表</div><div class="abil-sum">详情</div></div>
<div class="abil-block abil-block--stacked bad-abil"><div class="abil-list">列表</div><div class="abil-sum">详情</div></div>
"""


def scan() -> list[dict]:
    with sync_api.sync_playwright() as pw:
        try:
            browser = pw.chromium.launch()
        except sync_api.Error as exc:
            pytest.skip(f"没有可用的 Playwright 浏览器：{exc}")
        try:
            page = browser.new_page(viewport={"width": 1000, "height": 800})
            page.set_content(HTML)
            return json.loads(page.evaluate(SCAN_JS))
        finally:
            browser.close()


def test_scan_reports_only_the_broken_elements():
    found = {(r["kind"], r["el"]): r["n"] for r in scan()}

    assert found == {
        ("文字块过高", "p.bad-tall"): 1,
        ("窄栏里字号过大", "span.bad-font"): 1,
        ("列表项过高", "div.items__row bad-row"): 1,
        ("条目行数过多", "div.toc__row bad-toc"): 1,
        ("并排被挤成上下排", "div.abil-sum"): 1,
    }
