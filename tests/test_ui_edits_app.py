"""左边改过的几处，接着真的后台（假模型）走一遍：三处的数、清单、撤销、定位、AI 读过没有；AI 主动接话；建好故事卡自己接着起草阶段卡。

只看页面的那一半在 test_ui_edits.py。
"""

import re

import builders
import fake_app
import pytest
import test_ui_app
import ui_kit
from conftest import FakeChat
from test_ui_first_time import landed, settle_until
from test_ui_review import hold, open_card  # noqa: F401 夹具按名字用

from novel_platform.storage import kinds

sync_api = pytest.importorskip("playwright.sync_api")
expect = sync_api.expect
start, teller = test_ui_app.start, test_ui_app.teller  # 两个夹具

CALM = 6000  # 和 app/answerBack.js 一样
WANT, NO = "主角怕水", "不要一开始就给主角靠山"


@pytest.fixture
def heard(monkeypatch) -> list[str]:
    """聊天里每次发给模型的全部内容。"""
    sent = []
    real = FakeChat._stream

    def stream(model, messages, *args, **kwargs):
        if fake_app.role_of(messages[0].content) == "chat_system":
            sent.append("\n".join(str(m.content) for m in messages))
        yield from real(model, messages, *args, **kwargs)

    monkeypatch.setattr(FakeChat, "_stream", stream)
    return sent


def world(app) -> None:
    app.go(f"/n/{app.made['novel_id']}/world")
    app.page.locator(".ui-eds__seg").get_by_text(re.compile("暂无|清单")).wait_for()  # 改过的几处读出来了
    app.page.wait_for_timeout(300)  # 事件流接上


def requirements(app) -> None:
    app.button("蓝本", exact=False).first.click()
    app.page.get_by_role("tab", name="我的要求").click()


def field(box):
    return box.locator("textarea, input, [contenteditable]").first


def require(app, side: str, text: str) -> None:
    column = app.page.locator(".wp-reqc").nth(["want", "no"].index(side))
    field(column.locator(".wp-reqadd")).fill(text)
    column.locator(".wp-reqadd .ui-b1").click()
    column.locator(".wp-reqi").filter(has_text=text).wait_for()


def three(app) -> list[int]:
    found = []
    for where in (".ui-eds__cap", ".ch-leaf .ui-mark", ".ch-in .ui-mark"):
        spot = app.page.locator(where)
        found.append(int((re.findall(r"(\d+) 处", spot.inner_text()) or [0])[0]) if spot.count() else 0)
    return found


def get(app, path: str):
    return app.page.evaluate(
        "(path) => fetch(`/api/novels/${location.hash.split('/')[2]}${path}`).then((r) => r.json())", path
    )


def ask(app, method: str, path: str, body=None) -> None:
    """照接口改一下，算他在另一个窗口的页面上改的。"""
    done = app.page.evaluate(
        """([method, path, body]) => fetch(`/api/novels/${location.hash.split("/")[2]}${path}`,
          { method, headers: { "Content-Type": "application/json" }, body: body && JSON.stringify(body) }).then((r) => r.status)""",
        [method, path, body],
    )
    assert done == 200, (path, done)


def bare(app, name: str) -> str:
    """预置数据里记的是引用（entry:…），接口路径里只要 id。"""
    return app.made[name].split(":")[-1]


def open_list(app):
    app.page.locator(".ui-eds__go").click()
    box = app.page.locator(".ui-edits")
    box.wait_for()
    return box


def typing(app, text: str = "想到一半") -> None:
    """聊天框里有字：AI 先不主动接话。"""
    app.page.locator(".ch-ta").fill(text)


def notices(app):
    return app.chat.locator("[data-kind=notice]")


def said(app) -> None:
    """AI 主动接的那句话说完了。"""
    notices(app).wait_for()
    app.button("发送").wait_for()
    app.chat.locator(".ch-dots").wait_for(state="detached")


# ---- 三处的数、清单、撤销 ----


@pytest.mark.parametrize("width", sorted(ui_kit.SIZES))
def test_an_edit_counts_the_same_in_all_three_places_and_can_be_taken_back(start, width):
    app = start(width)
    page = app.page
    world(app)
    app.leaf.wait_for()  # 预置的书里有一条等点头的新线
    typing(app)
    assert three(app) == [0, 0, 0]
    requirements(app)
    require(app, "want", WANT)
    expect(page.locator(".ui-rcpt--on")).to_contain_text(f"新增「{WANT}」")
    assert three(app) == [1, 1, 1]
    # 同一条连改两次还是一处，还是「新增」
    row = page.locator(".wp-reqi")
    for text in ("主角很怕水", "主角怕深水"):
        app.button("修改", row).click()
        field(row).fill(text)
        app.button("保存", row).click()
        app.button("修改", row.filter(has_text=text)).wait_for()
    assert three(app) == [1, 1, 1]
    # 改设定、删设定，各多一处
    place, secret = bare(app, "place"), bare(app, "secret")
    ask(app, "PUT", f"/world/entries/{place}", {"one": "夜里灯全灭的地方"})
    expect(page.locator(".ch-in .ui-mark")).to_contain_text("2 处")
    ask(app, "DELETE", f"/world/entries/{secret}")
    expect(page.locator(".ch-in .ui-mark")).to_contain_text("3 处")
    assert three(app) == [3, 3, 3]
    box = open_list(app)
    app.shot("改动_清单")
    assert [x["kind"] for x in get(app, "/edits")["items"]] == ["del", "edit", "add"]
    expect(box).to_contain_text("新增 1 · 修改 1 · 删除 1")
    expect(box.locator(".ui-place--edit")).to_contain_text("原来：新员工入职的地方")
    # 恢复、撤销、删除，真的回到原来
    app.button("恢复", box).click()
    expect(box.locator(".ui-place")).to_have_count(2)
    app.button("撤销", box).click()
    expect(box.locator(".ui-place")).to_have_count(1)
    app.button("删除", box).click()
    expect(box).to_contain_text("清单为空")
    assert three(app) == [0, 0, 0]
    expect(page.locator(".wp-reqi")).to_have_count(0)
    ones = {x["id"]: x["one"] for x in get(app, "/world")["entries"]}
    assert ones[place].startswith("新员工入职的地方") and secret in ones


def test_opening_the_book_again_calls_nothing_new(start):
    app = start()
    page = app.page
    world(app)
    ask(app, "PUT", f"/world/entries/{bare(app, 'place')}", {"one": "灯灭了"})
    expect(page.locator(".ui-rcpt--on")).to_have_count(1)
    page.reload()
    page.locator(".ch-in .ui-mark").wait_for()
    moved = page.locator(".ui-rcpt--on, .ui-dot--drop, .ui-dot--hollow")
    assert moved.count() == 0
    # 去没有聊天栏的页改一处，再回来
    app.button("总览").first.click()
    page.locator(".op-next__row").first.wait_for()
    ask(app, "PUT", f"/world/entries/{bare(app, 'secret')}", {"one": "没人知道是谁写的"})
    page.wait_for_timeout(600)
    app.button("线库").first.click()
    expect(page.locator(".ch-in .ui-mark")).to_contain_text("2 处")
    assert moved.count() == 0


def test_every_place_in_the_list_can_be_found(start):
    app = start()
    page, made = app.page, app.made
    world(app)
    app.leaf.wait_for()
    typing(app)
    requirements(app)
    require(app, "want", WANT)
    ask(app, "PUT", f"/world/entries/{bare(app, 'place')}", {"one": "灯灭了"})
    line = get(app, "/lines")["lines"][0]
    ask(app, "PUT", f"/lines/{line['id']}", {"name": "钥匙是谁的"})
    ask(app, "PUT", f"/cards/{made['route_card']}/console", {"core": "钥匙开了一扇不该开的门"})
    ask(app, "PUT", f"/volumes/{made['volume']}", {"name": "第一夜"})
    page.wait_for_timeout(500)
    found = get(app, "/edits")["items"]
    assert len(found) == 5, found
    box = open_list(app)

    def locate(x) -> None:
        box.locator(f"[data-edit='{x['id']}']").get_by_role("button", name="定位").click()

    for x in found:
        assert x["ref"], x
        locate(x)
        landed(page)
        assert box.is_visible()
        page.wait_for_function("!document.getAnimations().some((a) => a.id === 'landed')")
    [mine] = [x for x in found if x["text"] == WANT]
    locate(mine)  # 翻到「我的要求」，亮的就是那一条
    page.wait_for_function(
        "document.getAnimations().some((a) => a.id === 'landed' && a.effect.target.matches('.wp-reqi'))"
    )


def test_changing_the_words_of_a_chapter_is_done_at_once(start):
    """正文改字：列在清单里，不算没读，不出现在卡和输入框上，撤的时候不提醒。"""
    app = start()
    page, made = app.page, app.made
    app.go(f"/n/{made['novel_id']}/card/{made['written_card']}")
    app.leaf.wait_for()
    chapter = get(app, f"/cards/{made['written_card']}/route")["chapters"][0]["id"]
    body = get(app, f"/chapters/{chapter}")["body"]
    first = body.split("\n")[0]
    edit = {"chapter_id": chapter, "index": 0, "before": first, "value": "改过的头一段。"}
    ask(app, "PUT", f"/cards/{made['written_card']}/paragraphs", {"edits": [edit]})
    expect(page.locator(".ui-rcpt--on")).to_contain_text("改过的头一段")
    expect(page.locator(".ui-eds__cap")).to_have_text("改动1 处")
    assert page.locator(".ui-mark").count() == 0
    box = open_list(app)
    expect(box.locator("h5")).to_have_text(["直接改好 · 1 处"])
    box.locator(".ui-pill--away").click()
    expect(box).to_contain_text("清单为空")
    assert get(app, f"/chapters/{chapter}")["body"] == body


# ---- AI 读了没有 ----


def test_edits_are_read_with_the_next_words_and_stay_unread_when_it_fails(start, heard, monkeypatch):
    app = start()
    page = app.page
    world(app)
    app.leaf.wait_for()
    ask(app, "PUT", f"/world/entries/{bare(app, 'place')}", {"one": "灯全灭了"})
    expect(page.locator(".ch-in .ui-mark")).to_contain_text("1 处")
    real, broken = FakeChat._stream, [True]

    def stream(model, messages, *args, **kwargs):
        if broken and fake_app.role_of(messages[0].content) == "chat_system":
            raise RuntimeError("断了")
        yield from real(model, messages, *args, **kwargs)

    monkeypatch.setattr(FakeChat, "_stream", stream)
    app.say("接着说")
    page.locator(".ch-err").wait_for()
    assert three(app)[0] == 1 and not heard  # 没回成，还是没读
    broken.clear()
    app.button("重试", page.locator(".ch-err")).click()
    expect(page.locator(".ch-in .ui-mark")).to_have_count(0)
    assert "灯全灭了" in heard[-1]
    assert "已读" in page.locator(".ui-eds__cap").inner_text()
    # 读过了再撤：先提醒
    box = open_list(app)
    app.button("撤销", box).click()
    expect(box).to_contain_text("AI 已按这一处写过")
    app.button("仍要撤销", box).click()
    expect(box).to_contain_text("清单为空")


# ---- AI 主动接话 ----


def test_he_adds_two_requirements_and_the_ai_answers_once(start, heard):
    app = start()
    page = app.page
    world(app)
    app.leaf.wait_for()
    requirements(app)
    require(app, "want", WANT)
    require(app, "no", NO)
    # 要求框里还有没存的字：等着
    box = field(page.locator(".wp-reqadd").first)
    box.fill("还没想好")
    page.wait_for_timeout(CALM + 1500)
    assert notices(app).count() == 0 and three(app)[0] == 2
    box.fill("")
    said(app)
    expect(notices(app)).to_contain_text("你加了 2 条要求")
    app.shot("主动接话")
    assert len(heard) == 1 and WANT in heard[0] and NO in heard[0]
    assert app.chat.locator("[data-kind=author]", has_text="你加了").count() == 0
    expect(page.locator(".ch-in .ui-mark")).to_have_count(0)
    # 刷新不补着再回；直接改设定不主动回
    page.reload()
    notices(app).wait_for()
    ask(app, "PUT", f"/world/entries/{bare(app, 'place')}", {"one": "灯灭了"})
    page.wait_for_timeout(CALM + 2000)
    assert notices(app).count() == 1 and len(heard) == 1
    # 能退回，不往输入框里放字
    notices(app).hover()
    app.button("更多操作", notices(app)).click()
    app.button("退回到这里", notices(app)).click()
    app.button("退回", page.locator("dialog")).click()
    notices(app).wait_for(state="detached")
    assert page.locator(".ch-ta").input_value() == ""


def test_what_he_says_first_carries_the_requirement_away(start, heard):
    app = start()
    world(app)
    app.leaf.wait_for()
    requirements(app)
    require(app, "want", WANT)
    app.say("你看看这一条")
    expect(app.page.locator(".ch-in .ui-mark")).to_have_count(0)
    app.page.wait_for_timeout(CALM + 2000)
    assert notices(app).count() == 0 and len(heard) == 1 and WANT in heard[0]


def test_the_question_of_a_new_book_is_still_there_after_the_ai_answers(start):
    """开书正有一问等着他，他加了一条要求：回他，那一问还在、没有被答掉。"""
    app = start()
    page = app.page
    title = "想在哪一处和别人不一样"
    app.new_book("送货的")
    app.leaf.wait_for()
    page.get_by_text("使用", exact=True).first.click()
    settle_until(app, title)
    asked = app.leaf.locator(".ch-opt").all_inner_texts()
    requirements(app)
    require(app, "want", WANT)
    said(app)
    app.shot("主动接话_开书那一问还在")
    assert title in app.leaf.inner_text() and app.leaf.locator(".ch-opt").all_inner_texts() == asked
    assert app.chat.locator("[data-kind=done]", has_text=title).count() == 0
    card = app.leaf.element_handle()
    app.leaf.locator(".ch-opt").first.click()  # 还能照常答
    page.wait_for_function("(e) => !e.isConnected", arg=card)


def test_dropping_a_setting_the_ai_wrote_gets_an_answer(start, heard):
    app = start()
    page = app.page
    world(app)
    app.press("采纳 1 样")  # 预置的那条新线也算同一批，先收下
    for name in ("潮票亭", "夜钟楼"):
        builders.entry(app.svc.root, app.made["novel_id"], kinds.PLACE, name, intro=f"{name}的来历。", pending=True)
    page.reload()
    app.button("地点", exact=False).first.click()
    waiting = page.locator(".wp-card.wp-pend")
    expect(waiting).to_have_count(2)
    typing(app)
    app.button("删除", waiting.first).click()
    expect(waiting).to_have_count(1)
    box = open_list(app)
    expect(box).to_contain_text("删除的 AI 内容")
    app.button("恢复", box).click()  # 真的回来
    expect(waiting).to_have_count(2)
    page.keyboard.press("Escape")
    app.button("删除", waiting.first).click()
    expect(waiting).to_have_count(1)
    app.button("留下", waiting.first).click()
    expect(waiting).to_have_count(0)
    page.wait_for_timeout(CALM + 1000)
    assert notices(app).count() == 0  # 聊天框里有字
    typing(app, "")
    said(app)
    page.wait_for_timeout(CALM + 1500)
    assert notices(app).count() == 1 and len(heard) == 1


def test_the_last_decision_of_a_review_gets_an_answer(start, hold, heard):  # noqa: F811
    app = start()
    page = app.page
    app.made |= fake_app.seed_review(app.svc, app.made["novel_id"])
    open_card(app, "review_card")
    app.press("全部忽略")
    page.get_by_role("tab", name="审核").click()
    app.button("审这一段").click()
    page.locator("[data-kind=review]").last.get_by_text("2 件等你定").wait_for()
    before = notices(app).count()
    app.button("现在看").click()
    app.leaf.get_by_text("问题 · 第 1 件，共 2 件").wait_for()
    app.button("忽略", app.leaf).click()
    app.leaf.get_by_text("问题 · 第 2 件，共 2 件").wait_for()
    page.wait_for_timeout(2500)
    assert notices(app).count() == before  # 还没处理完
    app.button("留作故事线", app.leaf).click()
    review = notices(app).filter(has_text="的审核")
    review.wait_for()
    app.button("发送").wait_for()
    page.wait_for_timeout(2500)
    assert review.count() == 1
    app.shot("主动接话_审核")


# ---- 建好故事卡，自己接着起草第一张阶段卡 ----


def test_a_new_card_brings_its_first_stage_and_nothing_after_it(start):
    """阶段卡自己出来；定下以后、写完一章以后都不自己往下接，等他点。"""
    app = start()
    app.new_book("送货的")
    app.new_card("送箱子", "阿吉接了送货的活")
    app.idea("stage_card")
    app.shot("阶段卡自己出来")
    app.press("确定")
    app.next_box.get_by_text("定第 1 章", exact=True).wait_for()
    app.page.wait_for_timeout(1500)
    assert app.leaf.count() == 0 and app.chat.locator(".ch-pg").count() == 0
    app.next("定第 1 章")
    app.idea("chapter_ideas").locator("[data-idea='1'] .ch-ck").click()
    app.press("确认并写作")
    app.settle(app.next_box.get_by_text("定第 2 章", exact=True))
    app.page.wait_for_timeout(1500)
    assert app.leaf.count() == 0 and app.next_box.locator(".ui-next__go").inner_text().startswith("去做")


@pytest.mark.parametrize("running", [True, False], ids=["还在起草", "起草好了"])
def test_taking_back_a_new_card_takes_its_draft_along(start, hold, running):  # noqa: F811
    app = start()
    page = app.page
    app.new_book("送货的")
    if running:
        hold.on("stage_card")
    app.new_card("送箱子", "阿吉接了送货的活")
    if running:
        app.chat.locator(".ch-pg").get_by_text("正在起草阶段卡").wait_for()
    else:
        app.idea("stage_card")
    row = app.chat.locator("[data-kind=done]").filter(has_text="送箱子")
    app.button("撤销", row).click()
    page.wait_for_timeout(400)
    hold.off()
    if (sure := page.locator("dialog").get_by_role("button", name="撤销")).count():
        sure.click()
    page.locator(".side-row").filter(has_text="送箱子").wait_for(state="detached")
    page.wait_for_timeout(1000)
    assert app.leaf.count() == 0 and app.chat.locator(".ch-pg").count() == 0
    app.shot(f"撤销新建_{running}")
    app.problems.clear()  # 那张卡没了，正开着它的页读不到是 404


def test_opening_the_page_never_starts_a_draft(start, hold):  # noqa: F811
    app = start()
    page = app.page
    app.new_book("送货的")
    hold.on("stage_card")
    app.new_card("送箱子", "阿吉接了送货的活")
    running = app.chat.locator(".ch-pg")
    running.get_by_text("正在起草阶段卡").wait_for()
    app.button("停止", running).click()
    hold.off()
    todo = app.next_box.get_by_text("定第一张阶段卡", exact=True)
    todo.wait_for()
    page.reload()
    todo.wait_for()
    app.button("线库").first.click()
    page.locator(".side-row").filter(has_text="送箱子").locator(".side-row__go").click()
    todo.wait_for()
    page.wait_for_timeout(1500)
    assert app.leaf.count() == 0 and running.count() == 0


# ---- 他说了逐条确认 ----


def test_what_he_wants_to_confirm_one_by_one_is_never_offered_all_at_once(start):
    app = start()
    page = app.page
    app.new_book("送货的")
    app.leaf.wait_for()
    page.get_by_text("使用", exact=True).first.click()
    for title in ("整套世界观这样定", "主角这样写"):
        settle_until(app, title)
        card = app.leaf.element_handle()
        app.leaf.locator(".ch-opt", has_text="逐条确认").click()
        page.wait_for_function("(e) => !e.isConnected", arg=card)
    # 开完书：不摆那张一次全收的卡，也不挡下一步，只说还有几样
    app.settle(app.next_box.get_by_text("写第一张故事卡", exact=True))
    page.wait_for_timeout(800)
    assert app.leaf.count() == 0
    note = page.locator(".ui-next__unsure")
    said = note.inner_text()
    assert re.fullmatch(r"\d+ 样没确认", said)
    app.shot("逐条确认_顶框")
    app.button("线库").first.click()
    note.click()  # 带他去头一样没定的
    page.wait_for_url("**/world")
    landed(page)
    page.locator(".wp-open.wp-pend, .wp-pc.wp-pend").wait_for()
    app.shot("逐条确认_头一样")
    page.locator(".wp-stage").get_by_role("button", name="留下", exact=True).first.click()
    expect(note).not_to_have_text(said)
