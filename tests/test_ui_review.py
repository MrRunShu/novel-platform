"""审核在真页面、真后台（假模型）上走一遍：一边审一边写，停、接着审，审完的结果卡，一件一件定，两个窗口，删一章先问。

怎么开软件、抓报错和 test_ui_app.py 共用；两张看审核用的卡见 fake_app.seed_review。
"""

import re
import threading

import fake_app
import pytest
import ui_kit
from test_ui_app import App, start, teller  # noqa: F401 两个夹具按名字用

pytest.importorskip("playwright.sync_api")


class Hold:
    """名单里的角色轮到时停住，放行了才回。"""

    def __init__(self, monkeypatch):
        self.free = threading.Event()
        self.roles: set[str] = set()
        real = fake_app.reply_for

        def reply(role, user):
            if role in self.roles:
                self.free.wait(30)
            return real(role, user)

        monkeypatch.setattr(fake_app, "reply_for", reply)

    def on(self, *roles: str) -> None:
        self.free.clear()
        self.roles = set(roles)

    def off(self) -> None:
        self.roles = set()
        self.free.set()


@pytest.fixture
def hold(monkeypatch):
    made = Hold(monkeypatch)
    yield made
    made.off()


@pytest.fixture(params=sorted(ui_kit.SIZES), ids=lambda w: f"{w}宽")
def app(request, start) -> App:  # noqa: F811
    made = start(request.param)
    made.made |= fake_app.seed_review(made.svc, made.made["novel_id"])
    return made


def open_card(app: App, card: str, page=None):
    page = app.go(f"/n/{app.made['novel_id']}/card/{app.made[card]}", page)
    page.locator(".cp-tabs").wait_for()
    return page


def tab(page, name: str) -> None:
    page.get_by_role("tab", name=name).click()


def numbers(page) -> list[str]:
    """同一张卡等他定几件，四处写的：侧栏、页头、页签、全部阶段。"""
    side = page.locator("*:has(> .side-row__go[aria-current]) .side-n").first.inner_text()
    head = re.search(r"\d+", page.locator(".cp-head__todo").inner_text())[0]
    return [
        side,
        head,
        page.locator(".cp-tabs .cp-badge").inner_text(),
        page.locator(".rv-stage--all .cp-badge").inner_text(),
    ]


def test_one_card_has_one_number_and_every_item_can_be_found(app):
    page = open_card(app, "five_card")
    tab(page, "审核")
    page.locator(".rv-stage--all").wait_for()
    assert len(set(numbers(page))) == 1, numbers(page)
    page.locator(".rv-stage--all").click()
    right = page.locator(".cp-low .cp-inbox")
    assert "不归哪一段的 1 件" in right.inner_text()  # 待入库是整张卡一件
    whole = right.locator(".rv-group").last.inner_text()
    assert "整本书的 1 件" in whole and "不算进这张卡" in whole
    assert {x.get_attribute("data-kind") for x in right.locator(".cp-it").all()} == {
        "error",
        "decision",
        "issue",
        "new",
        "tip",
    }
    assert "留作故事线" in right.locator("[data-kind=issue]").inner_text()
    assert app.scan() == []

    # 删一章：提醒一直看得见，点了再问一次；取消就什么都没动，删了另一个窗口也跟着
    there = open_card(app, "five_card", app.tab())
    tab(there, "审核")
    drop = page.locator(".cp-low [data-kind=tip]").filter(has_text="删掉第")
    assert "删除后无法恢复" in drop.locator(".rv-warn").inner_text()
    app.button("采纳", drop).click()
    dialog = page.locator("dialog")
    app.button("取消", dialog).click()
    dialog.wait_for(state="detached")
    assert drop.locator("[role=alert]").count() == 0
    app.button("采纳", drop).click()
    app.button("删除这一章", dialog).click()
    drop.wait_for(state="detached")
    there.locator(".cp-low [data-kind=tip]").filter(has_text="删掉第").wait_for(state="detached")


def test_writing_goes_on_while_a_review_runs_and_its_result_waits_its_turn(app, hold):
    page = open_card(app, "review_card")
    if app.leaf.count():  # 整本书的那一件，先放一边
        app.press("全部忽略")
    tab(page, "审核")
    hold.on("stage_review")
    app.button("审这一段").click()
    live = page.locator("[data-state=running]")
    live.wait_for()
    assert re.search(r"正在通读第 \d+～\d+ 章", live.inner_text())
    assert "不耽误往下写" in page.locator(".rv-now").inner_text()

    # 停：停着的还能接着审，不催他
    app.button("停", live).click()
    page.locator("[data-state=stopped]").wait_for()
    page.locator(".rv-now").wait_for(state="detached")
    app.button("接着审完").click()
    live.wait_for()

    # 审着的时候定下一章，正填着时审完了：填着的卡还在，结果卡只占一行；定完了它才摊开
    app.next("定第 17 章")
    ideas = app.idea("chapter_ideas")
    hold.off()
    done = page.locator("[data-kind=review]").last
    done.get_by_text("2 件等你定").wait_for()
    assert ideas.count() == 1
    assert app.button("现在看").count() == 0
    app.shot("审核_填着卡时审完")
    ideas.get_by_role("checkbox").first.click()
    app.button("确认并写作", ideas).click()
    app.next_box.get_by_text("定第 18 章", exact=True).wait_for()

    # 现在看：一件一件定，写着第几件、共几件；写一句让 AI 改，改完还是这一件
    app.button("现在看").click()
    app.leaf.get_by_text("问题 · 第 1 件，共 2 件").wait_for()
    app.shot("审核_第一件")
    assert app.scan() == []
    app.leaf.locator("textarea").fill("让他学得慢一点")
    app.leaf.locator(".ui-say__go").click()
    app.leaf.get_by_text("照你说的：让他学得慢一点").wait_for()
    app.button("忽略", app.leaf).click()
    app.leaf.get_by_text("问题 · 第 2 件，共 2 件").wait_for()
    app.button("留作故事线", app.leaf).click()
    app.leaf.wait_for(state="detached")
    assert "还有 4 条建议" in done.inner_text()
    page.reload()
    done.get_by_text("还有 4 条建议").wait_for()


def test_merging_chapters_shows_the_new_one_before_it_replaces_them(app, hold):
    page = open_card(app, "five_card")
    tab(page, "审核")
    merge = page.locator(".cp-low [data-kind=tip]").filter(has_text="合成一章")
    hold.on("chapter_merge")
    app.button("采纳", merge).click()
    merge.get_by_text("正在合成一章").wait_for()
    assert merge.get_by_role("button", name="采纳").count() == 0
    hold.off()
    merge.locator(".rv-merged").wait_for()
    assert "合好的一章" in merge.locator(".rv-merged__text").inner_text()
    before = page.locator(".cp-tab__n").inner_text()
    app.button("换成这一章", merge).click()
    dialog = page.locator("dialog")  # 原来那两章会没，先问
    assert re.search(r"原来的第 \d+、\d+ 章", dialog.inner_text())
    app.button("换成这一章", dialog).click()
    merge.wait_for(state="detached")
    assert int(page.locator(".cp-tab__n").inner_text()) == int(before) - 1

    # AI 改过的一处换回来，再撤销
    page.locator(".rv-fold--fix").first.click()
    app.button("换回来").first.click()
    page.locator("[data-fix=back]").wait_for()
    app.button("撤销").last.click()
    page.locator("[data-fix=now]").wait_for()


def test_the_map_shows_where_a_review_is_and_joins_in_wherever_he_left_it(app, hold):
    page = open_card(app, "review_card")
    app.press("全部忽略")  # 整本书的那一件，先放一边
    bar, lit = page.locator(".sr-audit"), page.locator(".sr-dot--lit")
    hold.on("stage_review", "chapter_revise")
    tab(page, "审核")
    app.button("现在审一次").click()
    lit.nth(3).wait_for()
    assert "正在通读第 13～16 章" in bar.inner_text()
    app.shot("路线图_通读")
    hold.off()
    hold.on("chapter_revise")
    bar.get_by_text("正在改第 16 章").wait_for()
    assert lit.all_inner_texts() == ["16"]
    app.shot("路线图_改字")

    # 刷新、去别的页再回来：从现在的地方接，不从通读重头放
    seen = "() => { window.__said = new Set(); new MutationObserver(() => document.querySelector('.sr-audit') && window.__said.add(document.querySelector('.sr-audit').innerText)).observe(document.body, { subtree: true, childList: true, characterData: true }); }"
    page.reload()
    bar.get_by_text("正在改第 16 章").wait_for()
    page.evaluate(seen)
    page.evaluate("location.hash = location.hash.replace(/card.*/, 'world')")
    bar.wait_for(state="detached")
    page.go_back()
    bar.get_by_text("正在改第 16 章").wait_for()
    page.wait_for_timeout(600)
    assert not [x for x in page.evaluate("[...window.__said]") if "通读" in x]
    assert lit.all_inner_texts() == ["16"]

    # 压矮：不撑开，看得出正在审
    page.get_by_role("radio", name="压矮").click()
    assert page.locator(".sr-low__only").count() == 1 and "正在审" in bar.inner_text()
    page.get_by_role("radio", name="大图").click()

    # 断了线再连上：审完的结果都在
    page.context.set_offline(True)
    try:
        app.svc.jobs.close_streams()
        page.locator(".app-lost").wait_for()
        app.svc.jobs.feed(app.made["novel_id"])._closed = False  # 只断这一下，后台还在接着干
        assert lit.all_inner_texts() == ["16"]
        hold.off()
        page.wait_for_timeout(500)
    finally:
        page.context.set_offline(False)
    page.locator(".app-lost").wait_for(state="detached")
    bar.wait_for(state="detached")
    app.problems = [p for p in app.problems if "ERR_" not in p]  # 断线那一下控制台必然报错
    page.wait_for_timeout(700)
    assert page.locator(".sr-close").count() == 0  # 合回原来的样子
    assert page.locator(".sr-seal").count() == 1
    marks = page.locator("[data-proposal]")
    assert sorted(marks.all_inner_texts()) == sorted(["加", "转", "合", "删"])
    app.shot("路线图_审完")

    # 点一条提议：审核页签翻到那一条，聊天也摆出来；采纳了图才变
    tab(page, "章节")
    marks.filter(has_text="加").click()
    row = page.locator(".cp-low [data-kind=tip]").filter(has_text="采纳").filter(has_text="老周教他认路")
    row.wait_for()
    app.leaf.get_by_text("老周教他认路").first.wait_for()
    app.shot("路线图_点提议")
    assert marks.count() == 4
    app.button("采纳", row).click()
    row.wait_for(state="detached")
    assert "加" not in marks.all_inner_texts()
    drop = page.locator(".cp-low [data-kind=tip]").filter(has_text="删掉第")
    app.button("忽略", drop).click()
    drop.wait_for(state="detached")
    assert "删" not in marks.all_inner_texts()
    # 点审过的记号，翻到那一次
    tab(page, "章节")
    page.locator(".sr-seal").click()
    page.locator(".cp-low [data-review]").wait_for()
    assert app.scan() == []


def test_the_map_goes_where_he_writes_while_a_review_runs(app, hold):
    page = open_card(app, "review_card")
    app.press("全部忽略")  # 整本书的那一件，先放一边
    lit = page.locator(".sr-dot--lit")
    hold.on("stage_review")
    tab(page, "审核")
    app.button("现在审一次").click()
    lit.nth(3).wait_for()
    app.next("定第 17 章")
    ideas = app.idea("chapter_ideas")
    ideas.get_by_role("checkbox").first.click()
    app.button("确认并写作", ideas).click()
    page.locator(".sr-low").wait_for()  # 看着它写：图压矮，还看得出正在审
    page.locator(".sr-low__lit").wait_for(state="attached")
    app.shot("路线图_审着写")
    app.next_box.get_by_text("定第 18 章", exact=True).wait_for()
    page.get_by_role("radio", name="大图").click()
    app.button("停", page.locator(".sr-audit")).click()
    page.locator(".sr-audit").wait_for(state="detached")
    assert lit.count() == 0
    assert page.locator(".sr-seal").count() == 0  # 停下的不算审过
