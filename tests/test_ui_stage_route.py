"""故事卡页的剧情路线图（frontend/js/route/StageRoute.js）：用无头浏览器打开 tests/ui_gallery_stageroute，
1600 和 1280 两种窗口宽各跑一遍（1280 宽时整页缩放 0.8，拿鼠标位置定位的地方算错了会在这里露出来）。

开页面、抓报错、量出框的办法和界面底座共用（ui_kit.py）。
设了环境变量 UI_GALLERY_SHOTS=<文件夹> 就把各种情况的截图存进去。
"""

import json

import pytest
import ui_kit

pytest.importorskip("playwright.sync_api")

PAGE = "/tests/ui_gallery_stageroute/"
CASES = 26  # 演示页上一共摆了几种情况
MOVE = 600  # 撑开的动画走完
TAP = 300  # 点一下以后要等一会儿，看是不是双击

show = ui_kit.show_cases(PAGE, scan=True)


def last(g) -> list:
    _, name, payload = g.log().splitlines()[-1].split(" ", 2)
    return [name, json.loads(payload)]


def middle(locator) -> float:
    box = locator.bounding_box()
    return box["x"] + box["width"] / 2


def test_every_case_renders(show):
    g, _ = show()
    assert g.page.locator("[data-case]").count() == CASES
    assert g.page.locator(".sr").count() == CASES


def test_before_the_first_stage_only_the_start_and_a_dashed_box(show):
    g, case = show("empty")
    box = case.locator(".sr-first")
    assert box.inner_text().split("\n") == ["第一张阶段卡", "还没定。点这里，在右边定"]
    box.click()
    assert last(g) == ["next", {"kind": "stage", "chapterId": ""}]

    g, case = show("draft")
    assert case.locator(".sr-first").inner_text().split("\n") == ["① 流民营地", "正在右边定，定了就画上来"]
    # 定好了：虚框没了，新的一截自己撑开，等着定第 1 章
    g.page.locator("[data-act='settle']").click()
    g.page.wait_for_timeout(MOVE)
    assert case.locator(".sr-first").count() == 0
    assert case.locator(".sr-dot--next").inner_text() == "1"
    assert case.locator(".sr-aim").inner_text().split("\n")[0] == "阶段目标"
    case.locator(".sr-dot--next").click()
    assert last(g) == ["next", {"kind": "chapter", "chapterId": ""}]


def test_a_stretch_opens_in_place_and_closes_again(show):
    g, case = show("closed3")
    assert case.locator(".sr-dot:not(.sr-dot--next)").count() == 0
    assert case.locator(".sr-turn--done").count() == 1
    case.locator(".sr-hit").nth(2).click()
    g.page.wait_for_timeout(MOVE)
    assert case.locator(".sr-dot--done").count() == 17
    case.locator(".sr-close").click()
    g.page.wait_for_timeout(MOVE)
    assert case.locator(".sr-dot--done").count() == 0

    case.get_by_text("全部撑开").click()
    g.page.wait_for_timeout(MOVE)
    assert case.locator(".sr-dot--done").count() == 25  # 26 章，转折点是大菱形
    case.get_by_text("收成大图").click()
    g.page.wait_for_timeout(MOVE)
    assert case.locator(".sr-dot--done").count() == 0


def test_a_click_shows_the_chapter_beside_and_a_double_click_opens_its_text(show):
    g, case = show("open2")
    case.locator("[data-chapter='c13']").click()
    g.page.wait_for_timeout(TAP + MOVE)
    panel = case.locator(".sr-panel")
    assert panel.locator(".sr-panel__title").inner_text() == "摸进狗头人营地"
    assert "已推进" in panel.inner_text()
    # 图让出一块地方以后，点着的那一章在图的正中间
    assert abs(middle(case.locator("[data-chapter='c13']")) - middle(case.locator(".sr-map"))) < 3
    panel.get_by_text("查看正文").click()
    assert last(g) == ["read", "c13"]

    case.locator("[data-chapter='c14']").dblclick()
    assert last(g) == ["read", "c14"]
    g.page.wait_for_timeout(TAP)
    assert panel.locator(".sr-panel__title").inner_text() == "摸进狗头人营地"  # 双击不换旁边这一块
    g.page.keyboard.press("Escape")
    assert panel.count() == 0


def test_an_aside_shows_what_is_known_and_takes_a_note(show):
    g, case = show("open2")
    case.locator(".sr-aside", has_text="欠薇薇安一份人情").click()
    g.page.wait_for_timeout(MOVE)
    panel = case.locator(".sr-panel")
    facts = panel.locator(".sr-facts")
    assert facts.locator("dt").all_inner_texts() == ["章节", "内容", "影响", "后续出现", "出场人物", "伏笔", "故事线"]
    assert "还没收" in facts.inner_text()
    note = panel.locator("textarea")
    note.press("Enter")  # 没写字，不发
    assert g.log().strip() == ""
    note.fill("人情改成三天内要还")
    note.press("Enter")
    assert last(g) == ["revise", {"chapterId": "c15", "asideId": "a7", "text": "人情改成三天内要还"}]
    assert note.input_value() == ""
    panel.get_by_text("在对话中讨论").click()
    assert last(g)[0] == "discuss"

    # 点人名：图上圈出这个人出场的章
    panel.locator(".sr-chip", has_text="薇薇安").click()
    assert case.locator(".sr-dot--mark").all_inner_texts() == ["15"]
    case.locator(".sr-chip--on").click()
    assert case.locator(".sr-dot--mark").count() == 0


def test_the_turning_point_keeps_its_card_folded_until_pointed_at(show):
    g, case = show("closed3")
    card = case.locator(".sr-card")
    assert not card.is_visible()
    case.locator(".sr-turn").first.hover()
    g.page.wait_for_timeout(250)
    assert card.is_visible()
    assert "跑回营地" in card.inner_text()
    case.locator(".sr-bar__title").hover()  # 挪开就收回去
    g.page.wait_for_timeout(250)
    assert not card.is_visible()


def test_the_end_of_a_stage_says_how_it_came_out(show):
    _, case = show("outcome")
    assert case.locator(".sr-end small").all_inner_texts() == ["没办成，却得了别的", "办成了，还多得了别的"]


def test_writing_a_chapter_from_start_to_finish(show):
    g, case = show("open3")
    g.page.locator("[data-act='start']").click()
    assert case.locator(".sr-dot--writing").inner_text() == "27"
    assert case.locator(".sr-dot--next").count() == 0
    case.locator(".sr-dot--writing").click()
    assert last(g) == ["read", "c27"]
    g.page.locator("[data-act='finish']").click()
    assert case.locator("[data-chapter='c27']").get_attribute("class").count("sr-dot--pop") == 1
    assert case.locator(".sr-dot--next").inner_text() == "28"


def test_a_wide_map_can_be_dragged_and_dragging_is_not_clicking(show):
    g, case = show("longmid")
    moved = case.locator(".sr-map__in")
    before = moved.bounding_box()["x"]
    box = case.locator("[data-chapter='c30']").bounding_box()
    page = g.page
    page.mouse.move(box["x"] + 5, box["y"] + 5)
    page.mouse.down()
    page.mouse.move(box["x"] - 100, box["y"] + 5, steps=5)
    page.mouse.up()
    # 鼠标挪多远，图就跟着挪多远（整页缩放时也一样）
    assert abs(before - 105 - moved.bounding_box()["x"]) < 2
    page.wait_for_timeout(TAP)
    assert case.locator(".sr-panel").count() == 0
    case.locator(".sr-nav--l").click()
    assert moved.bounding_box()["x"] > before - 105
    assert "sr-map--drag" not in case.locator(".sr-map").get_attribute("class")


def test_the_keyboard_walks_the_map(show):
    g, case = show("closed3")
    page = g.page
    case.locator(".sr-hit").nth(2).focus()
    page.keyboard.press("Enter")
    page.wait_for_timeout(MOVE)
    focused = "document.activeElement.dataset.chapter"
    assert page.evaluate(focused) == "c10"
    for _ in range(16):
        page.keyboard.press("ArrowRight")
    assert page.evaluate(focused) == "c26"
    # 走到框外面的，图自己挪过去
    assert ui_kit.inside(case.locator("[data-chapter='c26']").bounding_box(), case.locator(".sr-map").bounding_box())
    page.keyboard.press("Enter")
    page.wait_for_timeout(MOVE)
    assert case.locator(".sr-panel__title").inner_text() == "考核的日子"
    assert (
        case.locator("button:not([aria-label])").evaluate_all("(all) => all.filter((b) => !b.innerText.trim()).length")
        == 0
    )


def test_a_line_lights_up_and_the_full_list_can_be_searched(show):
    g, case = show("lines")
    assert case.locator(".sr-legend__line").count() == 3
    case.locator(".sr-legend__line").first.hover()
    g.page.wait_for_timeout(600)
    card = case.locator(".sr-linecard")
    assert card.locator(".sr-linecard__head").inner_text().split("\n")[0] == "精灵村"
    assert case.locator(".sr-road--dim").count() > 0

    case.locator(".sr-all").click()
    assert case.locator(".sr-lines__row").count() == 17
    case.locator(".sr-lines__q").fill("神")
    assert case.locator(".sr-lines__row").count() == 1
    case.locator(".sr-lines__q").press("Enter")
    g.page.wait_for_timeout(MOVE)
    assert case.locator(".sr-lines .ui-pop").count() == 0
    assert case.locator(".sr-dot--pulse").count() == 1


def test_three_sizes(show):
    _, case = show("low")
    assert case.locator(".sr-low__word").inner_text() == "在看第 22 章"
    case.locator(".sr-low").click()
    assert case.locator(".sr-map").count() == 1
    case.get_by_role("radio", name="收起").click()
    assert case.locator(".sr-map, .sr-low").count() == 0
    assert case.locator(".sr-bar__stats").inner_text() == "3 张阶段卡 · 1 个转折点 · 写到第 26 章"
    _, case = show("lowwrite")
    assert case.locator(".sr-low__word").inner_text() == "正在写第 27 章"


def test_asking_for_a_turning_point(show):
    g, case = show("closed3")
    case.get_by_text("＋ 转折点").click()
    assert last(g) == ["suggest-turn", "s3"]
    _, case = show("done")
    assert case.get_by_text("＋ 转折点").count() == 0


def test_nothing_moves_when_the_system_asks_for_less_motion(show):
    g, case = show("closed3")
    g.page.emulate_media(reduced_motion="reduce")
    case.locator(".sr-hit").nth(2).click()
    assert case.locator(".sr-close").count() == 1  # 不等动画，当场就撑开了
    assert case.locator(".sr-dot--next").evaluate("(e) => getComputedStyle(e).animationName") == "none"
