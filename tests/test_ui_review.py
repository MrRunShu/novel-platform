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
