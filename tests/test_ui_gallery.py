"""界面底座（frontend/js/ui、shell、route、settings、chatbar）：用无头浏览器打开演示页 tests/ui_gallery，
检查没有报错、没有出框和重叠、几种主要的交互真的能用。1600 和 1280 两种窗口宽各跑一遍
（1280 宽时整页缩放 0.8，凡是拿鼠标位置定位的地方算错了就会在这里露出来）。

"""

import pytest
import ui_kit
from ui_kit import center, inside, settle

pytest.importorskip("playwright.sync_api")

PAGE = "/tests/ui_gallery/"
FRAME_BUDGET_MS = 50  # 拖动时平均一帧不能超过这么久
OPEN_BUDGET_MS = 600  # 200 步的图从细路摊开到画出来


@pytest.fixture(params=sorted(ui_kit.SIZES), ids=lambda w: f"{w}宽")
def gallery(request, ui_site):
    g = ui_kit.Gallery(ui_site, PAGE, request.param)
    yield g
    g.close()


def test_page_loads_every_section_without_errors(gallery):
    sections = gallery.page.locator("[data-sec]").count()
    maps = gallery.page.locator("[data-map] .rt").count()
    assert (sections, maps) == (12, 12)
    assert gallery.all_problems() == []


def test_nothing_overflows_overlaps_or_scrolls_by_default(gallery):
    assert gallery.scan() == []
    gallery.shot("侧栏", gallery.page.locator("[data-shot='sidebar']"))


def test_scan_does_report_a_broken_box(gallery):
    """量尺自己要靠得住：故意把一格挤坏，三类问题都得报出来。"""
    gallery.page.evaluate(
        """() => {
          const box = document.querySelector("[data-sec='tags'] .g-box");
          box.insertAdjacentHTML("beforeend",
            '<div class="x-small" style="width:40px;height:16px;margin-right:200px;white-space:nowrap">这一行字比盒子宽得多</div>' +
            '<div style="position:relative;width:120px;height:20px"><span class="x-a" style="position:absolute;left:0;top:0">压在一起的字</span>' +
            '<span class="x-b" style="position:absolute;left:10px;top:4px">压在一起的字</span></div>' +
            '<div class="x-scroll" style="width:40px;height:30px;overflow-y:auto"><p style="height:90px;margin:0"></p></div>');
        }"""
    )
    kinds = {(r["kind"], r["el"].split(".")[1]) for r in gallery.scan()}
    assert kinds == {("文字比自己的盒子大", "x-small"), ("文字重叠", "x-a"), ("固定的块出现滚动条", "x-scroll")}


def test_route_step_panel_selection_and_line_card(gallery):
    page = gallery.page
    area = gallery.map("r36")
    view = area.locator(".rt-view")
    gallery.shot("路线图", gallery.map("showcase"))

    # 点一步：右边出面板；再点同一步收起
    dot = area.locator(".rt-dot[data-step='r4']")
    dot.click()
    assert area.locator(".rt-panel__no").inner_text() == "第 4 步"
    assert inside(dot.bounding_box(), view.bounding_box())
    dot.click()
    assert area.locator(".rt-panel").count() == 0

    # 按住 Ctrl、Shift 点：选几步，标题行出小条；不连续时不能归成一张
    area.locator(".rt-dot[data-step='r2']").click(modifiers=["Control"])
    area.locator(".rt-dot[data-step='r4']").click(modifiers=["Control"])
    assert area.locator(".rt-picked .ui-pm").inner_text() == "已选 2 步"
    assert area.locator(".rt-picked button", has_text="归为一张阶段卡").is_disabled()
    area.locator(".rt-picked .ui-lk").click()
    area.locator(".rt-dot[data-step='r2']").click(modifiers=["Control"])
    area.locator(".rt-dot[data-step='r5']").click(modifiers=["Shift"])
    assert area.locator(".rt-picked .ui-pm").inner_text() == "已选 4 步"
    assert area.locator(".rt-picked button", has_text="归为一张阶段卡").is_enabled()
    area.locator(".rt-picked button", has_text="归入故事线").click()
    gallery.shot("选几步", area)
    area.locator(".ui-linepick__item", has_text="欠债线").click()
    area.locator(".rt-picked").wait_for(state="detached")
    assert 'assign-line {"stepIds":["r2","r3","r4","r5"],"lineId":"l2"}' in gallery.log()

    # 鼠标停在路上：线卡马上出现、整张在图的窗口里；1 秒后固定，之后鼠标再动它不跟着走；离开半秒后消失
    road = area.locator(".rt-line--named .rt-hit").first
    x, y = center(road)
    page.mouse.move(x, y)
    card = area.locator(".rt-linecard")
    card.wait_for(state="visible")
    assert "rt-linecard--pre" in card.get_attribute("class")
    assert inside(card.bounding_box(), view.bounding_box())
    page.wait_for_timeout(1150)
    assert "rt-linecard--pin" in card.get_attribute("class")
    before = card.bounding_box()
    page.mouse.move(x + 6, y)
    assert card.bounding_box() == before
    gallery.shot("线卡", area)
    page.mouse.move(*center(area.locator(".ui-kick")))
    page.wait_for_timeout(700)
    assert card.count() == 0
    assert gallery.all_problems() == []
    assert gallery.scan() == []


def test_route_divider_drag_snaps_and_reports_on_release(gallery):
    page = gallery.page
    area = gallery.map("r36")
    scale = page.evaluate("Number(getComputedStyle(document.documentElement).zoom) || 1")
    handle = area.locator(".rt-div__handle").first
    x, y = center(handle)
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x - 150 * scale, y, steps=6)
    # 拖的时候：一根竖线标落点，说明写清分在哪两步之间
    assert area.locator(".rt-cut__label b").inner_text() == "分界线：第 5 步与第 6 步之间"
    assert area.locator(".rt-cut__label span").inner_text() == "① 初到异世界 第 1–5 步 ｜ ② 组队 第 6–12 步"
    gallery.shot("拖分界线", area)
    assert "move-divider" not in gallery.log()
    page.mouse.up()
    assert 'move-divider {"stageId":"z2","from":"r7","beforeStepId":"r6"}' in gallery.log()
    assert area.locator(".rt-cut").count() == 0

    page.wait_for_timeout(200)  # 等新的分界传回来
    # 没拖动就是点击：弹出小框，可以和前一张合并
    handle = area.locator(".rt-div__handle").first
    handle.click()
    area.locator(".rt-div__menu button").click()
    assert 'merge-stage {"stageId":"z2"}' in gallery.log()
    assert gallery.all_problems() == []


def test_route_pending_step_can_be_answered_on_the_map(gallery):
    area = gallery.map("pending")
    ask = area.locator(".rt-ask")
    # 一打开图就挪到等选的那一步，小面板整个看得见
    assert inside(ask.bounding_box(), area.locator(".rt-view").bounding_box())
    assert ask.locator(".rt-ask__opt").count() == 3
    ask.locator(".rt-ask__opt").nth(1).click()
    area.locator(".rt-ask").wait_for(state="detached")
    assert 'pick-option {"stepId":"r6","index":1}' in gallery.log()
    assert gallery.all_problems() == []


def test_route_with_200_steps_stays_fast(gallery):
    page = gallery.page
    # 摊开：从点「摊开」到下一帧画完
    mini = gallery.map("mini200")
    opened = page.evaluate(
        """async () => {
          const t0 = performance.now();
          document.querySelector("[data-map='mini200'] .ui-lk").click();
          await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
          return performance.now() - t0;
        }"""
    )
    assert mini.locator(".rt-dot").count() == 200
    assert opened < OPEN_BUDGET_MS, f"200 步摊开用了 {opened:.0f} 毫秒"

    # 拖分界线：一边拖一边数每一帧隔多久
    area = gallery.map("r200")
    handle = area.locator(".rt-div__handle").first
    view = area.locator(".rt-view").bounding_box()
    for _ in range(20):  # 第一条分界线在好几屏以外：按「往后看」挪过去
        x, y = center(handle)
        if view["x"] + 400 < x < view["x"] + view["width"] - 60:
            break
        area.locator(".ui-arr").nth(1).click()
        page.wait_for_timeout(550)
    x, y = center(handle)
    page.evaluate(
        """() => {
          window.__frames = [];
          let last = performance.now();
          const tick = (now) => { window.__frames.push(now - last); last = now; window.__raf = requestAnimationFrame(tick); };
          window.__raf = requestAnimationFrame(tick);
        }"""
    )
    page.mouse.move(x, y)
    page.mouse.down()
    for i in range(40):
        page.mouse.move(x - 8 * (i + 1), y)
    page.mouse.up()
    frames = page.evaluate("cancelAnimationFrame(window.__raf), window.__frames.slice(2)")
    assert "move-divider" in gallery.log()
    assert sum(frames) / len(frames) < FRAME_BUDGET_MS, f"拖动时平均一帧 {sum(frames) / len(frames):.0f} 毫秒"
    assert gallery.all_problems() == []


def test_sidebar_rename_menu_and_collapsed_story_popup(gallery):
    page = gallery.page
    side = page.locator("[data-shot='sidebar'] .side-nav")
    row = side.locator(".side-row", has_text="欠债三亿的冒险者")
    row.hover()
    row.locator(".side-row__more").click()
    side.locator(".side-menu button", has_text="改名").click()
    box = side.locator(".side-ren input")
    box.fill("新名字")
    # 输入法选字时的回车不算保存
    box.dispatch_event("keydown", {"key": "Enter", "isComposing": True})
    assert box.is_visible()
    # 存不上：留在输入框里，原因写在下面，打的字不丢
    box.fill("写错的名字")
    box.press("Enter")
    side.locator(".ui-edit__err").wait_for()
    assert side.locator(".ui-edit__err").inner_text() == "改名失败：连不上本机服务。"
    assert box.input_value() == "写错的名字"
    # 存上了才收起
    box.fill("新名字")
    box.press("Enter")
    assert box.is_visible()  # 还在等结果
    side.locator(".side-ren").wait_for(state="detached")
    assert 'rename {"ref":"card:k1","name":"新名字"}' in gallery.log()

    # 收起的侧栏：点「故事」图标从旁边弹出同一组，整个在窗口里
    mini = page.locator(".side-nav--min").first
    mini.locator(".side-ic[aria-label='故事']").click()
    popup = mini.locator(".side-pop--story")
    assert popup.locator(".side-row").count() >= 2
    popup.locator(".side-row__go").first.click()
    assert 'go "card:k1"' in gallery.log()
    assert mini.locator(".side-pop--story").count() == 0
    assert gallery.all_problems() == []


def test_create_form_keeps_typed_text_and_ignores_ime_enter(gallery):
    page = gallery.page
    page.locator("[data-open='new-book']").click()
    dialog = page.locator("dialog[open]")
    name = dialog.locator("input")
    name.fill("领主的日常")
    assert dialog.locator(".fm-warn").inner_text() == "已存在同名的"
    name.dispatch_event("keydown", {"key": "Enter", "isComposing": True})
    assert dialog.is_visible() and "submit" not in gallery.log()
    # 打过字以后点框外面不关；Esc 任何时候都关
    page.mouse.click(8, 8)
    assert dialog.is_visible()
    assert gallery.scan() == []
    gallery.shot("新建小说")
    page.keyboard.press("Escape")
    assert page.locator("dialog[open]").count() == 0

    page.locator("[data-open='delete-fail']").click()
    dialog = page.locator("dialog[open]")
    # 故事卡和书一样，删了就没了
    assert "删除后无法恢复" in dialog.inner_text() and "可以撤销" not in dialog.inner_text()
    assert ui_kit.greys_out(dialog.locator(".ui-del"))  # 正在删：不能再点
    dialog.locator(".fm-warn").wait_for()
    assert "正在推演" in dialog.locator(".fm-warn").inner_text() and dialog.locator(".ui-del").is_enabled()
    settle(page)
    assert inside(
        dialog.bounding_box(), {"x": 0, "y": 0, "width": gallery.width, "height": ui_kit.SIZES[gallery.width]}
    )
    assert gallery.scan() == []
    gallery.shot("删除确认")
    assert gallery.all_problems() == []


@pytest.mark.parametrize("which", ["full", "plain", "one", "none"])
@pytest.mark.parametrize("tab", ["providers", "tasks", "storage"])
def test_settings_window_fits_and_has_no_overflow(gallery, which, tab):
    page = gallery.page
    page.locator(f"[data-open='settings-{which}-{tab}']").click()
    dialog = page.locator("dialog[open]")
    settle(page)
    assert inside(
        dialog.bounding_box(), {"x": 0, "y": 0, "width": gallery.width, "height": ui_kit.SIZES[gallery.width]}
    )
    assert gallery.scan() == []
    gallery.shot(f"设置_{which}_{tab}")
    assert gallery.all_problems() == []


def test_settings_actions_report_what_was_chosen(gallery):
    page = gallery.page
    page.locator("[data-open='settings-full-providers']").click()
    dialog = page.locator("dialog[open]")
    # 先是一张单子：连好的写有几个模型，不提供了的不算
    row = dialog.locator(".st-prov--row", has_text="DeepSeek")
    assert row.inner_text().split() == ["DeepSeek", "2", "个模型", "›"]
    row.click()
    back = dialog.locator(".st-back")
    assert back.inner_text() == "‹ 全部服务商" and 'refresh "deepseek"' in gallery.log()
    gone = dialog.locator(".st-model--gone")
    assert "服务商已不提供" in gone.inner_text() and gone.locator(".st-model__pick").is_disabled()
    gallery.shot("服务商_一家")
    back.click()
    # 模型很多的一家：出搜索，几个词都要对上；点一个设为默认
    dialog.locator(".st-prov", has_text="OpenRouter").click()
    gallery.shot("服务商_模型很多")
    assert dialog.locator(".st-model").count() == 60
    assert dialog.locator(".st-models__more").inner_text() == "其余 48 个，请搜索"
    dialog.locator(".st-search input").fill("meta 7")
    names = dialog.locator(".st-model__name").all_inner_texts()
    assert names and all("meta" in n and "7" in n for n in names)
    dialog.locator(".st-model__pick").first.click()
    assert f'default {{"provider":"openrouter","model":"{names[0]}"}}' in gallery.log()
    dialog.locator(".st-search input").fill("没有这个模型")
    assert dialog.locator(".st-models__add").inner_text() == "未找到，添加自定义模型「没有这个模型」"

    # 没连上的一家：填了密钥才能验证；验证失败后填的字还在
    back.click()
    dialog.locator(".st-prov", has_text="Kimi").click()
    verify = dialog.locator(".st-key .ui-b1")
    assert verify.is_disabled()
    key = dialog.locator(".st-key input")
    key.fill("demo-not-a-real-key")
    verify.click()
    dialog.locator(".st-err").wait_for()
    assert dialog.locator(".st-err").inner_text() == "验证失败：API 密钥无效，请检查后重试。"
    assert key.input_value() == "demo-not-a-real-key"
    assert "demo-not-a-real-key" not in gallery.log()
    # 这条报错是 Kimi 的：换去看别家，不能显示在别家名下
    back.click()
    dialog.locator(".st-prov", has_text="智谱").click()
    assert dialog.locator(".st-err").count() == 0
    # 连上了：输入框收起；点「更换」再打开，上次的密钥不在里面；取消也清空
    dialog.locator(".st-key input").fill("ok-demo-key-1234")
    dialog.locator(".st-key .ui-b1").click()
    dialog.locator(".st-ok").wait_for()
    assert dialog.locator(".st-key code").inner_text() == "•••• •••• 1234"
    dialog.locator(".st-key .ui-lk", has_text="更换").click()
    assert dialog.locator(".st-key input").input_value() == ""
    dialog.locator(".st-key input").fill("typed-then-cancelled")
    dialog.locator(".st-key .ui-b2", has_text="取消").click()
    dialog.locator(".st-key .ui-lk", has_text="更换").click()
    assert dialog.locator(".st-key input").input_value() == ""
    dialog.locator(".st-key .ui-b2", has_text="取消").click()
    back.click()

    # 模型分配：给「剧情推演」单独指定；下拉在窗口里开得下
    dialog.locator(".ui-seg__opt", has_text="模型分配").click()
    row = dialog.locator(".st-job", has_text="剧情推演")
    row.locator(".st-row__model .ui-sel__btn").click()
    listbox = row.locator(".ui-sel__list")
    settle(page)
    assert inside(listbox.bounding_box(), dialog.bounding_box())
    gallery.shot("设置_下拉")
    assert listbox.locator(".ui-sel__opt").nth(2).inner_text().strip() == "deepseek-reasoner"
    listbox.locator(".ui-sel__opt", has_text="deepseek-reasoner").click()
    assert 'assign {"task":"plot","provider":"deepseek","model":"deepseek-reasoner","effort":""}' in gallery.log()
    # 「对话」原来单独选了「高」：换模型时强度要清掉（新模型不一定有那一档）
    chat = dialog.locator(".st-job", has_text="对话")
    chat.locator(".st-row__model .ui-sel__btn").click()
    chat.locator(".ui-sel__opt", has_text="gemini-3.6-flash").click()
    assert 'assign {"task":"chat","provider":"google","model":"gemini-3.6-flash","effort":""}' in gallery.log()
    # 只改强度时带着已经选的家和模型
    dialog.locator(".st-job", has_text="对话").locator(".st-row__effort .ui-sel__btn").click()
    dialog.locator(".st-job", has_text="对话").locator(".ui-sel__opt", has_text="低").click()
    assert 'assign {"task":"chat","provider":"google","model":"gemini-3.6-pro","effort":"low"}' in gallery.log()
    assert gallery.all_problems() == []


def _cells(dialog) -> dict[str, list]:
    """模型分配每一行：[模型, 强度, 模型单独设过, 强度单独设过, 强度能点]。"""
    return dialog.locator(".st-row:not(.st-row--head)").evaluate_all(
        """(rows) => Object.fromEntries(rows.map((r) => {
          const [model, effort] = [".st-row__model", ".st-row__effort"].map((c) => r.querySelector(c));
          const own = (e) => e.classList.contains("ui-sel--own");
          const text = (e) => e.querySelector(".ui-sel__btn").textContent.trim();
          return [r.querySelector("b").textContent, effort && [text(model), text(effort), own(model), own(effort), !effort.querySelector("button").disabled]];
        }))"""
    )


def test_effort_shows_what_is_really_used_and_whether_it_was_set(gallery):
    page = gallery.page
    page.locator("[data-open='settings-full-tasks']").click()
    dialog = page.locator("dialog[open]")
    cells = _cells(dialog)
    assert cells["默认模型"] == ["gemini-3.6-flash", "中", False, False, True]
    assert cells["对话"] == ["gemini-3.6-pro", "高", True, True, True]
    assert cells["世界观"] == ["使用默认模型", "中", False, False, True]
    assert cells["正文写作"] == ["deepseek-chat", "不支持", True, False, False]

    def tiers(name: str) -> list[str]:
        cell = dialog.locator(".st-row", has_text=name).locator(".st-row__effort")
        cell.locator(".ui-sel__btn").click()
        found = [t.replace("✓", "").strip().split("\n")[0] for t in cell.locator(".ui-sel__opt").all_inner_texts()]
        page.keyboard.press("Escape")
        return found

    assert tiers("世界观") == ["跟随默认", "低", "中", "高"]
    assert tiers("对话") == ["自动", "低", "高"]
    # 默认模型的强度也能选，带着它是哪个模型；换默认模型时清掉
    default = dialog.locator(".st-row", has_text="未单独指定")
    default.locator(".st-row__effort .ui-sel__btn").click()
    default.locator(".ui-sel__opt", has_text="高").click()
    assert 'default {"provider":"google","model":"gemini-3.6-flash","effort":"high"}' in gallery.log()
    default.locator(".st-row__model .ui-sel__btn").click()
    default.locator(".ui-sel__opt", has_text="deepseek-chat").click()
    assert 'default {"provider":"deepseek","model":"deepseek-chat","effort":""}' in gallery.log()
    # 只改强度，不把「用默认模型」写死
    world = dialog.locator(".st-job", has_text="世界观")
    world.locator(".st-row__effort .ui-sel__btn").click()
    world.locator(".ui-sel__opt", has_text="低").click()
    assert 'assign {"task":"world","provider":"","model":"","effort":"low"}' in gallery.log()

    page.keyboard.press("Escape")
    page.locator("[data-open='settings-plain-tasks']").click()
    cells = _cells(page.locator("dialog[open]"))
    assert cells["默认模型"] == ["deepseek-reasoner", "不支持", False, False, False]
    assert cells["世界观"] == ["使用默认模型", "—", False, False, False]
    assert cells["对话"] == ["gemini-3.6-pro", "自动", True, False, True]
    assert gallery.all_problems() == []


def test_model_menu_is_grouped_by_provider_and_works_from_the_keyboard(gallery):
    page = gallery.page
    page.locator("[data-open='settings-full-tasks']").click()
    dialog = page.locator("dialog[open]")
    # 三块的模型框、两列列名都对齐
    lefts = dialog.locator(".st-row__model").evaluate_all("(e) => e.map((x) => x.getBoundingClientRect().left)")
    assert len(lefts) == 8 and max(lefts) - min(lefts) < 0.5
    assert dialog.locator(".st-row--head").inner_text().split() == ["模型", "思考强度"]

    cell = dialog.locator(".st-job", has_text="世界观").locator(".st-row__model")
    button, menu = cell.locator(".ui-sel__btn"), cell.locator(".ui-sel__list")
    button.click()
    settle(page)
    groups = menu.locator(".ui-sel__group")
    assert [g.strip().split()[-1] for g in groups.all_inner_texts()] == ["DeepSeek", "Gemini", "OpenRouter", "自定义"]
    assert "deepseek" in groups.first.locator(".pv").get_attribute("class")
    assert menu.locator("[aria-selected=true]").inner_text().split() == ["使用默认模型", "✓"]
    groups.first.click()  # 组名不能选
    assert menu.is_visible() and "assign" not in gallery.log()
    # 模型名和组名的字左边对齐
    name = menu.locator(".ui-sel__opt--in .ui-one").first.bounding_box()["x"]
    word = groups.first.evaluate(
        "(e) => { const r = document.createRange(); r.selectNodeContents(e.lastChild); return r.getBoundingClientRect().left; }"
    )
    assert abs(name - word) < 1.5
    assert menu.locator(".ui-sel__opt").count() == 1 + 2 + 2 + 12 + 2 + 1  # 每家最多 12 个
    assert menu.locator(".ui-sel__opt").last.inner_text().strip() == "更多模型 ›"
    # 单子比框高：在窗口里滚，往下按到哪里都看得见
    assert inside(menu.bounding_box(), dialog.bounding_box())
    assert menu.evaluate("(e) => e.scrollHeight > e.clientHeight")
    button.focus()
    for _ in range(14):
        page.keyboard.press("ArrowDown")
    page.wait_for_timeout(200)
    active = menu.locator(".ui-sel__opt--active")
    assert inside(active.bounding_box(), menu.bounding_box(), slack=2)
    picked = active.inner_text().strip()
    page.keyboard.press("Enter")
    assert menu.count() == 0
    assert f'assign {{"task":"world","provider":"openrouter","model":"{picked}","effort":""}}' in gallery.log()
    # 选「更多模型」不改分配，是去服务商那一页
    button.click()
    menu.locator(".ui-sel__opt").last.click()
    dialog.locator(".st-prov").first.wait_for()
    assert gallery.log().count("assign") == 1
    dialog.locator(".ui-seg__opt", has_text="模型分配").click()
    # 太长截断的，悬停看得到全名
    button.click()
    long = "my-finetune-with-a-very-long-model-name-v2"
    assert menu.locator(".ui-sel__opt", has_text=long).locator(".ui-one").get_attribute("title") == long
    assert gallery.all_problems() == []


def test_select_menu_opens_upward_when_there_is_no_room_below(gallery):
    page = gallery.page
    button = page.locator("[data-test='select-up'] .ui-sel__btn")
    button.scroll_into_view_if_needed()
    button.click()
    listbox = page.locator("[data-test='select-up'] .ui-sel__list")
    settle(page)
    assert listbox.bounding_box()["y"] + listbox.bounding_box()["height"] <= button.bounding_box()["y"]
    assert inside(listbox.bounding_box(), page.locator(".g-bottom").bounding_box())
    page.keyboard.press("Escape")
    assert listbox.count() == 0


def test_chat_status_bar_menus(gallery):
    page = gallery.page
    bar = page.locator("[data-test='chatbar'] .ctb")
    bar.scroll_into_view_if_needed()
    bar.locator(".ctb__btn").first.click()
    options = bar.locator(".ctb__pop .ctb__opt")
    assert options.count() == 2 + 2 + 12 + 2 + 1  # 每家最多 12 个，不提供了的不列，最后是「更多模型」
    on = bar.locator(".ctb__opt--on")
    assert on.inner_text().startswith("gemini-3.6-pro") and on.locator(".pv--google").count() == 1
    assert not options.first.inner_text().startswith("gemini-3.6-pro")  # 现在用的留在原位，不跳到最前
    gallery.shot("聊天下面一栏", page.locator("[data-test='chatbar']"))
    options.filter(has_text="deepseek-chat").click()
    assert 'model {"provider":"deepseek","model":"deepseek-chat"}' in gallery.log()
    bar.locator(".ctb__btn", has_text="62%").click()
    popup = bar.locator(".ctb__pop--usage")
    assert "达到 80% 时自动压缩较早的内容。" in popup.inner_text()
    popup.locator("button", has_text="压缩对话").click()
    assert "compact" in gallery.log()
    assert gallery.all_problems() == []


def test_chat_status_bar_follows_the_same_effort_rule(gallery):
    page = gallery.page
    bar = page.locator("[data-test='chatbar-follow'] .ctb")
    bar.scroll_into_view_if_needed()
    effort = bar.locator(".ctb__btn").nth(1)
    assert effort.inner_text().strip() == "思考强度：中"
    effort.click()
    options = bar.locator(".ctb__pop .ctb__opt")
    assert [o.split()[0] for o in options.all_inner_texts()] == ["跟随默认", "低", "中", "高"]
    assert options.first.get_attribute("aria-checked") == "true"
    gallery.shot("聊天下面一栏_强度", bar.locator(".ctb__pop"))
    options.nth(3).click()
    assert 'effort "high"' in gallery.log()
    # 点正在用的模型不算单独选：不然它就不再跟着默认模型
    bar.locator(".ctb__btn").first.click()
    bar.locator(".ctb__opt--on").click()
    assert bar.locator(".ctb__pop").count() == 0 and "model {" not in gallery.log()

    own = page.locator("[data-test='chatbar'] .ctb")
    own.locator(".ctb__btn").nth(1).click()
    assert [o.split()[0] for o in own.locator(".ctb__pop .ctb__opt").all_inner_texts()] == ["自动", "低", "高"]
    plain = page.locator("[data-test='chatbar-plain'] .ctb__btn")
    assert plain.count() == 2 and "思考强度" not in " ".join(
        plain.all_inner_texts()
    )  # 模型不支持就不出现，只剩模型和用量
    assert gallery.all_problems() == []


def in_view(dot, view, margin: float = 0) -> bool:
    x, _ = center(dot)
    box = view.bounding_box()
    return box["x"] + margin <= x <= box["x"] + box["width"] - margin


def pan_of(area) -> str:
    return area.locator(".rt-track").evaluate("(e) => e.style.transform")


def test_escape_closes_only_the_innermost_layer(gallery):
    page = gallery.page
    page.locator("[data-open='settings-full-tasks']").click()
    dialog = page.locator("dialog[open]")
    dialog.locator(".st-job", has_text="审核").locator(".st-row__model .ui-sel__btn").click()
    assert dialog.locator(".ui-sel__list").count() == 1
    page.keyboard.press("Escape")
    assert dialog.locator(".ui-sel__list").count() == 0
    assert dialog.is_visible()  # 只收了下拉，设置窗口还在
    page.keyboard.press("Escape")
    assert page.locator("dialog[open]").count() == 0

    # 原地改字：输入法选字时的 Esc 不算取消；真的 Esc 才取消
    edit = page.locator(".g-case", has_text="失焦不存")
    edit.locator(".ui-edit__view").click()
    box = edit.locator("input")
    assert box.evaluate("(e) => e === document.activeElement")
    box.fill("改到一半")
    box.dispatch_event("keydown", {"key": "Escape", "isComposing": True})
    assert box.is_visible() and box.input_value() == "改到一半"
    box.press("Escape")
    assert edit.locator("input").count() == 0


def test_form_popover_focuses_first_field_and_ignores_ime_escape(gallery):
    page = gallery.page
    assert page.evaluate("document.activeElement.matches('.fm-pop textarea')")
    gallery.shot("新故事卡", page.locator(".g-form").first)
    page.evaluate(
        "document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', isComposing: true, bubbles: true }))"
    )
    assert "close-form" not in gallery.log()
    page.locator(".fm-pop textarea").first.press("Escape")
    assert "close-form" in gallery.log()
    assert (
        page.locator(".fm-pop textarea").first.get_attribute("placeholder") == "例：和真拿到一大笔钱，再也不想出门冒险"
    )


def test_insert_event_says_after_which_step(gallery):
    page = gallery.page
    area = gallery.map("r36")

    def insert_on(into: str) -> None:
        x, y = center(area.locator(f".rt-road[data-into='{into}']"))
        page.mouse.move(x - 30, y)  # 先挪开一点再进来，保证触发进入
        page.mouse.move(*center(area.locator(".ui-kick")))
        page.wait_for_timeout(700)
        hit = area.locator(f".rt-road[data-into='{into}'] ~ .rt-hit")
        box = hit.bounding_box()
        page.mouse.move(box["x"] + box["width"] * 0.3, box["y"] + box["height"] / 2)
        if area.locator(".rt-linecard").count() == 0:  # 曲线的方框正中不一定压在线上，沿线找一下
            point = hit.evaluate(
                "(p) => { const q = p.getPointAtLength(p.getTotalLength() * 0.3).matrixTransform(p.getScreenCTM()); return [q.x, q.y]; }"
            )
            page.mouse.move(*point)
        card = area.locator(".rt-linecard--pin")
        card.wait_for(timeout=3000)
        card.locator(".rt-linecard__act").first.click()

    insert_on("r1")  # 第一个圆点前面那段：排在最前
    assert 'insert {"afterStepId":null}' in gallery.log()
    insert_on("r4")  # 第 3 步和第 4 步之间
    assert 'insert {"afterStepId":"r3"}' in gallery.log()
    # 步面板里也能插：插在这一步后面（键盘用得上）
    area.locator(".rt-dot[data-step='r4']").click()
    area.locator(".rt-panel button", has_text="在此插入变故").click()
    assert 'insert {"afterStepId":"r4"}' in gallery.log()
    assert gallery.all_problems() == []


def test_roads_take_colour_and_style_from_the_step_that_made_the_choice(gallery):
    area = gallery.map("showcase")
    road = lambda into: area.locator(f".rt-svg--roads .rt-road[data-into='{into}']").first
    # 进第 4 步的那段路是第 3 步的选择：第 3 步在魔王军线上（赤铜色），第 4 步不是
    assert road("r4").get_attribute("data-owner") == "r3"
    assert road("r4").evaluate("(e) => getComputedStyle(e).stroke") == "rgb(169, 113, 63)"
    assert road("r1").get_attribute("data-owner") == "r1"
    # 前 6 步写成了章：实心；第 7 步没写：它后面那段路空心（外面一条、里面一条底色的）；第 9 步是 AI 推的没确认：黄
    assert "rt-road--done" in road("r6").get_attribute("class")
    assert "rt-road--hollow" in road("r8").get_attribute("class")
    assert area.locator(".rt-road[data-into='r8'] + .rt-road--core").count() == 1
    assert area.locator(".rt-road[data-into='r6'] + .rt-road--core").count() == 0
    assert "rt-road--ai" in road("r10").get_attribute("class")
    assert road("r10").evaluate("(e) => getComputedStyle(e).stroke") == "rgb(226, 200, 88)"
    # 细路上也一样
    mini = gallery.map("mini")
    assert "rt-mini__seg--hollow" in mini.locator(".rt-mini__seg[data-into='r8']").get_attribute("class")
    assert "rt-mini__seg--done" in mini.locator(".rt-mini__seg[data-into='r6']").get_attribute("class")


def test_reduced_motion_turns_animations_off(ui_site):
    still = ui_kit.Gallery(ui_site, PAGE, 1600)
    moving = ui_kit.Gallery(ui_site, PAGE, 1600)
    try:
        still.page.emulate_media(reduced_motion="reduce")
        probe = """() => [getComputedStyle(document.querySelector(".side-st--run i")).animationName,
                         getComputedStyle(document.querySelector(".rt-track")).transitionDuration,
                         getComputedStyle(document.querySelector(".rt-think i")).animationName]"""
        assert still.page.evaluate(probe) == ["none", "0s", "none"]
        assert moving.page.evaluate(probe) == ["side-run", "0.45s", "rt-blink"]
    finally:
        still.close()
        moving.close()


def test_new_steps_are_followed_and_a_different_card_starts_over(gallery):
    page = gallery.page
    area = gallery.map("pending")
    view = area.locator(".rt-view")
    area.locator(".rt-ask__opt").first.click()
    area.locator(".rt-ask").wait_for(state="detached")
    for _ in range(4):  # 先往回看到起点，新的一步长在看不见的地方
        area.locator(".ui-arr").nth(0).click()
    page.wait_for_timeout(600)
    assert pan_of(area) == "translateX(0px)"
    page.locator("[data-act='grow']").click()
    page.locator("[data-act='grow']").click()
    new = area.locator(".rt-dot[data-step='n8']")
    assert "rt-dot--new" in new.get_attribute("class")  # 新长出来的步有生长动画
    page.wait_for_timeout(600)
    assert in_view(new, view, 60)  # 图跟着它走
    assert pan_of(area) != "translateX(0px)"
    # 换成另一张卡：从头看起，新卡的步不当成刚长出来的
    page.locator("[data-act='swap']").click()
    page.wait_for_timeout(100)
    assert area.locator(".rt-dot").count() == 9
    assert area.locator(".rt-dot--new, .rt-road--grow, .rt-label--new").count() == 0
    assert pan_of(area) == "translateX(0px)"
    assert gallery.all_problems() == []


def test_selection_from_outside_centres_but_own_clicks_do_not_move_the_map(gallery):
    page = gallery.page
    area = gallery.map("r36")
    view = area.locator(".rt-view")
    # 自己点的：图不动。挑一个在窗口中间偏右的圆点（要是会居中，它就得往左挪一大截）
    area.locator(".ui-arr").nth(1).click()
    page.wait_for_timeout(600)
    box = view.bounding_box()
    own = area.locator(".rt-dot").evaluate_all(
        "(els, [lo, hi]) => els.find((e) => { const r = e.getBoundingClientRect(); return r.x > lo && r.x < hi; }).dataset.step",
        [box["x"] + box["width"] * 0.55, box["x"] + box["width"] * 0.7],
    )
    before = pan_of(area)
    area.locator(f".rt-dot[data-step='{own}']").click()
    page.wait_for_timeout(600)
    assert area.locator(".rt-panel").count() == 1
    assert pan_of(area) == before
    # 外面选中的：挪到正中
    page.locator("[data-act='select-outside']").click()
    page.wait_for_timeout(700)
    dot = area.locator(".rt-dot[data-step='r30']")
    box = view.bounding_box()
    assert abs(center(dot)[0] - (box["x"] + box["width"] / 2)) < 40
    assert area.locator(".rt-panel__no").inner_text() == "第 30 步"
    # locate：挪过去，圆点闪几下，不改选中
    page.locator("[data-act='locate']").click()
    page.wait_for_timeout(700)
    located = area.locator(".rt-dot[data-step='r20']")
    assert "rt-dot--hit" in located.get_attribute("class")
    assert abs(center(located)[0] - (box["x"] + box["width"] / 2)) < 40
    assert area.locator(".rt-panel__no").inner_text() == "第 30 步"
    # 键盘走到窗口外的圆点：图跟过去
    area.locator(".rt-dot[data-step='r5']").evaluate("(e) => e.focus({ focusVisible: true, preventScroll: true })")
    page.wait_for_timeout(700)
    assert in_view(area.locator(".rt-dot[data-step='r5']"), view, 40)
    assert gallery.all_problems() == []


def test_clicks_and_hover_do_not_redraw_the_heavy_layer(gallery):
    page = gallery.page
    area = gallery.map("r200")
    layer = area.locator(".rt-svg--roads")
    assert layer.get_attribute("data-renders") == "0"
    area.locator(".rt-dot[data-step='r2']").click()
    area.locator(".rt-dot[data-step='r4']").click(modifiers=["Control"])
    area.locator(".rt-dot[data-step='r3']").click(modifiers=["Control"])
    page.mouse.move(*center(area.locator(".rt-line--named .rt-hit").first))
    page.wait_for_timeout(1200)
    area.locator(".ui-arr").nth(1).click()
    page.wait_for_timeout(500)
    assert area.locator(".rt-ring-mark").count() == 3  # 选中的记号画出来了
    assert layer.get_attribute("data-renders") == "0"


def test_line_menu_with_many_lines_scrolls_and_keeps_the_last_two_items(gallery):
    area = gallery.map("lines40")
    area.locator(".rt-panel__close").click()
    area.locator(".rt-dot[data-step='r1']").click(modifiers=["Control"])
    area.locator(".rt-dot[data-step='r2']").click(modifiers=["Control"])
    assert area.locator(".rt-picked__hint").first.inner_text() == "按住 Shift 或 Ctrl 多选"
    area.locator(".rt-picked button", has_text="归入故事线").click()
    settle(gallery.page)
    menu = area.locator(".rt-menu")
    assert inside(menu.bounding_box(), area.locator(".rt-card").bounding_box())
    listbox = menu.locator(".ui-linepick__list")
    assert listbox.evaluate("(e) => e.scrollHeight > e.clientHeight")
    for text in ("无故事线", "新建故事线"):
        assert inside(menu.locator(".ui-linepick__item", has_text=text).last.bounding_box(), menu.bounding_box())
    assert gallery.scan() == []


def test_step_panel_edits_keep_drafts_tone_and_refuse_empty_text(gallery):
    area = gallery.map("r36")
    area.locator(".rt-dot[data-step='r2']").click()
    panel = area.locator(".rt-panel")
    assert panel.locator(".rt-panel__zone").inner_text().endswith("›")
    assert "点击可切换" in panel.locator(".rt-field", has_text="选择").locator(".rt-field__more").inner_text()
    assert panel.locator(".rt-field", has_text="结果").locator(".rt-field__more").first.inner_text() in (
        "达成",
        "未达成",
    )
    # 变故不能存成空的
    event = panel.locator(".rt-field").first
    event.locator(".rt-field__edit").click()
    event.locator("textarea").fill("   ")
    assert event.locator(".ui-edit button", has_text="保存").is_disabled()
    # 改到一半点了别的步，再回来，打的字还在
    event.locator("textarea").fill("改到一半的变故")
    area.locator(".rt-dot[data-step='r3']").click()
    assert panel.locator("textarea").count() == 0
    area.locator(".rt-dot[data-step='r2']").click()
    assert panel.locator(".rt-field").first.locator("textarea").input_value() == "改到一半的变故"
    panel.locator(".rt-field").first.locator(".ui-edit button", has_text="保存").click()
    panel.locator("textarea").wait_for(state="detached")
    assert 'edit-step {"stepId":"r2","field":"event","value":"改到一半的变故"}' in gallery.log()

    # 改结果：新情况的好坏要跟着存；再改一次只动字，好坏不能丢
    result = panel.locator(".rt-field", has_text="结果")
    result.locator(".rt-field__edit").click()
    form = panel.locator(".rt-result-form")
    form.locator(".ui-seg__opt", has_text="未达成").click()
    form.locator("textarea").nth(0).fill("没成")
    form.locator(".ui-seg__opt", has_text="不利").click()
    form.locator("textarea").nth(1).fill("还欠了新债")
    form.locator(".ui-b1").click()
    form.wait_for(state="detached")
    assert (
        'edit-step {"stepId":"r2","field":"result","value":{"ok":false,"text":"没成","tone":"bad","extra":"还欠了新债"}}'
        in gallery.log()
    )
    result.locator(".rt-field__edit").click()
    form.locator("textarea").nth(0).fill("还是没成")
    form.locator(".ui-b1").click()
    assert (
        'edit-step {"stepId":"r2","field":"result","value":{"ok":false,"text":"还是没成","tone":"bad","extra":"还欠了新债"}}'
        in gallery.log()
    )
    assert gallery.all_problems() == []


def test_redo_span_is_dimmed_and_candidates_can_be_picked(gallery):
    area = gallery.map("redo")
    assert area.locator(".rt-redo-flag").inner_text() == "这一段重推 · 2 步"
    dimmed = area.locator(".rt-dot.rt-dim").evaluate_all("(els) => els.map((e) => e.dataset.step)")
    assert dimmed == ["r3", "r4"]
    assert area.locator(".rt-label[data-label='r5'] .rt-label__tag").inner_text() == "在这里接回"
    assert area.locator(".rt-div__handle").count() == 0  # 重推时不能拖分界线
    area.locator(".rt-dot[data-step='r1']").click()  # 不是接回点：点了没反应
    assert area.locator(".rt-panel").count() == 0 and "rejoin" not in gallery.log()
    area.locator(".rt-dot[data-step='r6']").click()
    assert 'rejoin {"stepId":"r6"}' in gallery.log()
    assert area.locator(".rt-redo-flag").inner_text() == "这一段重推 · 3 步"
    gallery.shot("调整走向", area)
    gallery.page.locator("[data-act='redo']").click()
    assert area.locator(".rt-redo, .rt-dim").count() == 0
    assert gallery.scan() == []


def test_volume_map_shows_card_step_numbers_now_line_end_and_page_buttons(gallery):
    area = gallery.map("volume")
    assert area.locator(".rt-now span").inner_text() == "当前 · 第 4 章"
    assert area.locator(".rt-head .ui-lk", has_text="查看阶段卡").count() == 1  # 标题行里页面自己的按钮
    for _ in range(2):
        area.locator(".ui-arr").nth(1).click()
    gallery.page.wait_for_timeout(600)
    area.locator(".rt-dot[data-step='r7']").click()  # 全卷第 7 步，是第 ③ 张卡里的第 2 步
    assert area.locator(".rt-panel__no").inner_text() == "第 2 步"
    assert area.locator(".rt-panel .rt-field__edit, .rt-div__handle").count() == 0  # 只看不改
    for _ in range(6):
        area.locator(".ui-arr").nth(1).click()
    gallery.page.wait_for_timeout(600)
    assert inside(area.locator(".rt-end-text").bounding_box(), area.locator(".rt-view").bounding_box())
    assert area.locator(".rt-end-text b").inner_text() == "终点"
    gallery.shot("卷纲页图", area)
    assert gallery.all_problems() == []


def test_divider_menu_closes_when_clicking_elsewhere(gallery):
    area = gallery.map("r36")
    area.locator(".rt-div__handle").first.click()
    assert area.locator(".rt-div__menu").count() == 1
    area.locator(".ui-kick").click()
    assert area.locator(".rt-div__menu").count() == 0


def test_story_tree_respects_manual_collapse_and_reveals_rows(gallery):
    page = gallery.page
    side = page.locator("[data-shot='sidebar'] .side-nav")
    child = side.locator(".side-row--in")
    assert child.count() == 3  # 当前卡所在的卷自动展开
    side.locator(".side-row__fold").first.click()
    assert child.count() == 0
    page.locator("[data-act='refresh-tree']").click()  # 树刷新了：手动收起的卷不能自己弹开
    page.wait_for_timeout(100)
    assert child.count() == 0
    side.locator(".side-row__go", has_text="同名").count()
    side.locator(".side-row", has_text="魔王军干部来了").last.locator(
        ".side-row__go"
    ).click()  # 换了一张卡：这时才再管一次
    assert child.count() == 0  # 新的当前卡不在卷里，卷还是收着

    # 很长的树：刚建好的一行在最底下，要滚到看得见
    long_side = page.locator("[data-test='long-side']")
    page.locator("[data-act='flash-long']").click()
    page.wait_for_timeout(200)
    assert inside(
        long_side.locator(".side-row--new").bounding_box(), long_side.locator(".side-list").bounding_box(), slack=2
    )
    # 第一棵树里的虚线占位也看得见
    assert gallery.all_problems() == []


def test_select_menu_keyboard_keeps_active_option_visible(gallery):
    page = gallery.page
    button = page.locator("[data-test='select-up'] .ui-sel__btn")
    button.scroll_into_view_if_needed()
    button.click()
    listbox = page.locator("[data-test='select-up'] .ui-sel__list")
    for _ in range(25):
        page.keyboard.press("ArrowDown")
    page.wait_for_timeout(200)
    active = listbox.locator(".ui-sel__opt--active")
    assert active.inner_text().strip() == "第 25 项"
    assert inside(active.bounding_box(), listbox.bounding_box(), slack=2)
    assert button.get_attribute("aria-activedescendant") == active.get_attribute("id")
    page.keyboard.press("Enter")
    assert button.inner_text().strip() == "第 25 项"


def test_provider_icons_and_broken_book_row(gallery):
    page = gallery.page
    broken = page.locator(".ui-broken")
    assert "打不开" in broken.inner_text() and "第 22 版" in broken.inner_text()
    page.locator("[data-open='settings-none-providers']").click()
    dialog = page.locator("dialog[open]")
    icons = dialog.locator(".st-prov .pv").evaluate_all(
        "(els) => els.map((e) => { const s = getComputedStyle(e); return [e.textContent, s.maskImage, s.backgroundColor, s.color]; })"
    )
    green = "rgb(47, 93, 67)"
    drawn, custom = icons[:9], icons[9]
    assert len({shape for _, shape, _, _ in drawn}) == 9  # 九家九个不同的图形
    assert all((text, shape[:9], fill) == ("", 'url("data', green) for text, shape, fill, _ in drawn)
    assert (custom[0], custom[1], custom[3]) == ("自", "none", green)


# ---- 没存的字、等结果 ----


def test_drafts_stay_with_their_own_thing_and_survive_leaving(gallery):
    page = gallery.page
    case = page.locator("[data-test='draft']")
    box = case.get_by_label("草稿")
    swap, leave = (page.locator(f"[data-act='{a}']") for a in ("swap-card", "leave"))
    assert page.evaluate("__drafts.hasDrafts('card')") is False
    case.get_by_text("改 a").click()
    box.fill("给 a 写到一半")
    assert page.evaluate("__drafts.hasDrafts('card')") is True
    swap.click()  # 换到 b：a 的字不能出现在这里
    assert box.count() == 0
    case.get_by_text("改 b").click()
    assert box.input_value() == "原来的字 b"
    box.fill("给 b 写的错字")
    case.locator(".ui-b1").click()
    case.locator(".fm-warn").wait_for()
    assert box.input_value() == "给 b 写的错字"  # 没存成：字还在
    leave.click()
    assert box.count() == 0
    leave.click()
    assert box.input_value() == "给 b 写的错字"
    swap.click()
    assert box.input_value() == "给 a 写到一半"
    # 正在存的时候切走：存的是 a 的字，存成了就清掉，b 的不动
    case.locator(".ui-b1").click()
    swap.click()
    page.wait_for_function("__demo.saved.length === 1")
    assert page.evaluate("__demo.saved") == [["a", "给 a 写到一半"]]
    assert box.input_value() == "给 b 写的错字"
    swap.click()
    assert box.count() == 0
    # 换一本书：看不到上一本的；换回来还在
    page.evaluate("__drafts.openDraftsOf('另一本')")
    leave.click()
    swap.click()
    leave.click()
    assert box.count() == 0
    page.evaluate("__drafts.openDraftsOf('')")
    leave.click()
    leave.click()
    assert box.input_value() == "给 b 写的错字"


def test_closing_the_window_warns_only_with_unsaved_text(gallery):
    page = gallery.page
    warned = """() => { const e = new Event("beforeunload", { cancelable: true }); window.dispatchEvent(e); return e.defaultPrevented; }"""
    assert page.evaluate(warned) is False
    case = page.locator("[data-test='draft']")
    case.get_by_text("改 a").click()
    assert page.evaluate(warned) is False  # 点开了但没改过
    case.get_by_label("草稿").fill("改过了")
    assert page.evaluate(warned) is True
    case.locator(".ui-b2", has_text="取消").click()
    assert page.evaluate(warned) is False


def test_failed_map_action_says_why_and_keeps_the_picked_steps(gallery):
    area = gallery.map("r36")
    area.locator(".rt-dot[data-step='r2']").click(modifiers=["Control"])
    area.locator(".rt-dot[data-step='r3']").click(modifiers=["Control"])
    gallery.page.evaluate("window.__failRoute = '这张卡正在推演，请先停止。'")
    group = area.locator(".rt-picked button", has_text="归为一张阶段卡")
    assert ui_kit.greys_out(group)  # 等结果时不能再点
    area.locator(".ui-notice").wait_for()
    assert "正在推演" in area.locator(".ui-notice").inner_text()
    assert area.locator(".rt-picked .ui-pm").inner_text() == "已选 2 步"
    assert gallery.scan() == []
    group.click()
    area.locator(".rt-picked").wait_for(state="detached")
    assert area.locator(".ui-notice").count() == 0


def test_now_line_and_end_do_not_cover_names(gallery):
    area = gallery.map("volume")
    rect = "(e) => { const r = e.getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom]; }"
    names = area.locator(".rt-zone__name").evaluate_all(f"(els) => els.map({rect})")
    for mark in (".rt-now", ".rt-now span", ".rt-end-text"):
        a = area.locator(mark).evaluate(rect)
        for b in names:
            assert a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1], (mark, a, b)
