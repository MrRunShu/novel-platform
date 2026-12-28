"""写一章的来回，接着真的后台（假模型）走：新内容、空框、补完给看、开始写、写好了提意见、一处处看、草稿过时了。

假模型怎么补见 fake_brief.py：他说的一句不动，前面加一句自己的；话里有「领主」就起名「顾长川」；四句以上说太满。
"""

import re
import threading

import builders
import fake_app
import pytest
import test_ui_app
import ui_kit

from novel_platform.storage import novels, route

sync_api = pytest.importorskip("playwright.sync_api")
expect = sync_api.expect
start, teller = test_ui_app.start, test_ui_app.teller  # 两个夹具
WIDTHS = sorted(ui_kit.SIZES)

OWN = "他去清两窝怪。路上碰见另一个领主。"
LONG = "他去清两窝怪。回来修屋顶。晚上和老周喝酒。半夜有人敲门。"


def stage(app, turns: tuple[str, ...] = ()) -> str:
    """一本新书里的一张故事卡，阶段卡定好了，还没写章；打开它。"""
    root = app.svc.root
    nid = builders.book(root, "试写")
    card = builders.card(root, nid, body="# 领地考核\n\n## 核心\n他要拿下考核")
    with novels.session(root, nid) as s:
        route.add_stage(
            s,
            card,
            {"name": "考核之前", "goal": "拿下考核", "pace": "紧凑", "turns": [{"text": x} for x in turns]},
            route.USER,
        )
    app.go(f"/n/{nid}/card/{card}")
    return card


def get(app, path: str):
    return app.page.evaluate(
        "(path) => fetch(`/api/novels/${location.hash.split('/')[2]}${path}`).then((r) => r.json())", path
    )


def own(app):
    return app.idea("chapter_ideas").get_by_label("这一章写什么")


def write(app, text: str = OWN):
    """在空框里写一句，点「下一步」，等 AI 补完。"""
    if not app.page.locator(".ch-leaf[data-card=chapter_ideas]").count():
        app.next("定第 1 章")
    own(app).fill(text)
    app.button("下一步", app.leaf).click()
    return app.idea("chapter_brief")


def said(brief) -> str:
    return "".join(brief.locator(".ch-line").all_text_contents())


def written(app):
    """写好了的那张卡。"""
    row = app.chat.locator(".ch-wrote")
    row.wait_for()
    return row


def chapter(app, card: str) -> dict:
    first = get(app, f"/cards/{card}/route")["chapters"][0]
    return get(app, f"/chapters/{first['id']}") | {"story": first["story"]}


@pytest.fixture
def asked(monkeypatch) -> list[tuple[str, str]]:
    """问过模型的每一次：谁问的、全文。"""
    calls, real = [], fake_app.reply_for
    monkeypatch.setattr(fake_app, "reply_for", lambda role, user: (calls.append((role, user)), real(role, user))[1])
    return calls


@pytest.mark.parametrize("width", WIDTHS)
def test_newcomers_come_first_then_the_stage_then_an_empty_box(start, asked, width):
    """梗概里有书里没有的：先问，一样都不替他选；答完接着起草阶段卡；定下阶段卡就摆出空框，不问模型。"""
    app = start(width)
    app.go(f"/n/{app.made['novel_id']}/world")
    app.new_card("考核", "他和「顾长川」争一块地，「黑旗领」在旁边看着，老板不管")
    card = app.idea("newcomers")
    app.shot("新内容")
    assert card.locator("[role=radio][aria-checked=true]").count() == 0
    man, side = card.locator("[data-thing]").nth(0), card.locator("[data-thing]").nth(1)
    man.get_by_role("radio", name="现在建").click()
    man.get_by_label("一句话").fill("东边的领主")
    side.get_by_role("radio", name="先记名字").click()
    app.page.reload()  # 挑到一半刷新，还在
    card = app.idea("newcomers")
    expect(man.get_by_label("一句话")).to_have_value("东边的领主")
    app.shot("新内容_选了")
    assert app.scan() == []
    app.button("就这样", card).click()
    app.idea("stage_card")
    names = [x["name"] for x in get(app, "/world")["people"]]
    assert "顾长川" in names and "老板" not in names
    before = len(asked)
    app.button("确定", app.leaf).click()
    box = app.idea("chapter_ideas")
    expect(own(app)).to_have_value("")
    assert box.locator("[data-idea]:not([data-idea=turn])").count() == 0
    assert app.button("下一步", box).is_disabled()
    assert "chapter_ideas" not in [role for role, _ in asked[before:]]
    app.shot("空框")
    assert app.scan() == []


def test_newcomers_can_wait(start):
    """先放着：接着起草阶段卡，那一件留在待处理里，还能打开答。"""
    app = start()
    app.go(f"/n/{app.made['novel_id']}/world")
    app.new_card("考核", "他和「顾长川」争一块地")
    app.idea("newcomers")
    app.button("先放着", app.leaf).click()
    app.idea("stage_card")
    app.page.get_by_role("tab", name="审核").click()
    row = app.page.locator(".cp-it").filter(has_text="书里还没有的")
    row.get_by_role("button", name="在右边定").or_(row.get_by_role("button", name="查看 ›")).first.click()
    card = app.idea("newcomers")
    assert app.button("先放着", card).count() == 0
    card.get_by_role("radio", name="先记名字").click()
    app.button("就这样", card).click()
    app.idea("stage_card")


@pytest.mark.parametrize("width", WIDTHS)
def test_shown_before_writing_then_written_word_for_word(start, asked, width):
    """他写一句，刷新还在；补完给看，他的话是黑的、AI 的标黄，正文还没写；改名、改详略；开始写以后处处都是他点头的样子。"""
    app = start(width)
    page, card = app.page, stage(app)
    app.next("定第 1 章")
    own(app).fill(OWN)
    page.reload()
    expect(own(app)).to_have_value(OWN)
    brief = write(app)
    app.shot("补完给看")
    assert app.scan() == []
    yellow = brief.locator(".ch-brief__ai .ch-line").all_text_contents()
    assert yellow == ["天刚亮，他出了门。", "来的人叫顾长川。", "着重写最后一件事，出门一句带过。"]
    assert get(app, f"/cards/{card}/route")["chapters"] == []
    assert "你写的「另一个领主」" in brief.locator(".ch-name").inner_text()

    # 改名，那段话跟着变；改一句 AI 的，那句就不黄了；改详略；去掉的能放回来
    brief.locator(".ch-name__in").fill("沈砚")
    expect(brief.locator(".ch-brief")).to_contain_text("来的人叫沈砚。")
    first = brief.locator(".ch-line").first
    first.click()
    page.keyboard.press("End")
    page.keyboard.type("天还下着雨。")
    expect(brief.locator(".ch-brief__ai")).to_have_count(2)
    weight = brief.locator("[data-line=weight] .ch-line")
    weight.fill("洞里细写。")
    page.reload()  # 改到一半刷新，都在
    brief = app.idea("chapter_brief")
    expect(brief.locator(".ch-brief")).to_contain_text("天还下着雨。")
    text = said(brief)
    assert "来的人叫沈砚。" in text and text.endswith("洞里细写。") and "顾长川" not in text
    app.shot("补完给看_改过")

    before = len(asked)
    app.button("开始写", brief).click()
    page.locator(".cp-read").wait_for()
    done = written(app)
    story = chapter(app, card)["story"]
    assert story.replace("\n", "") == text
    both = [user for role, user in asked[before:] if role in ("chapter_think", "chapter_write")]
    assert len(both) >= 2 and all("洞里细写。" in x and "沈砚" in x and "顾长川" not in x for x in both)
    page.locator(".cp-brief__line").click()
    assert page.locator("textarea.cp-brief__text").input_value() == story
    assert page.locator(".ch-leaf[data-card=chapter_ideas]").count() == 0  # 写完不自己摆出下一章的框
    app.shot("写好了")
    app.button("定第 2 章", app.report("写好了第 1 章")).click()
    expect(own(app)).to_have_value("")
    assert done.count() == 1


def test_an_opinion_redraws_it_and_going_back_keeps_his_words(start):
    """写一句意见重来，写明照哪句改了哪几处；不要名字，退回他原来的说法；退回上一步，亲手改的字也带回去。"""
    app = start()
    stage(app)
    brief = write(app)
    brief.get_by_label("修改意见").fill("出门写慢一点")
    app.button("提交，AI 据此重新起草", brief).click()
    note = app.page.locator(".ch-changed")
    note.wait_for()
    assert "照「出门写慢一点」改了 1 处" in note.inner_text()
    brief = app.idea("chapter_brief")
    expect(brief.get_by_label("修改意见")).to_have_value("")
    app.shot("提了意见")
    app.button("不要", brief.locator(".ch-name")).click()
    expect(brief.locator(".ch-brief")).to_contain_text("来的人叫另一个领主。")
    app.button("去掉这一句", brief).first.click()
    app.button("放回来", brief).click()
    mine = brief.locator(".ch-line").nth(1)
    assert mine.text_content() == "他去清两窝怪。"
    mine.fill("他去清三窝怪。")
    app.button("上一步", brief).click()
    expect(own(app)).to_have_value(OWN.replace("两窝", "三窝"))


def test_ideas_only_when_asked_and_both_sides_stay(start, asked):
    """点了「让 AI 出主意」才有三条；换到自己写再回来，两边都在；带上什么写在卡上，提交的就是写着的。"""
    app = start()
    stage(app)
    app.next("定第 1 章")
    own(app).fill("他在屋顶上晒太阳。")
    assert not [1 for role, _ in asked if role == "chapter_ideas"]
    app.button("让 AI 出主意", app.leaf).click()
    ideas = app.idea("chapter_ideas")
    ideas.locator("[data-idea='3']").wait_for()
    assert "你自己写的会一起带上：他在屋顶上晒太阳。" in ideas.inner_text()
    ideas.locator("[data-idea='2'] .ch-ck").click()
    app.shot("AI出主意")
    app.button("‹ 自己写", ideas).click()
    expect(own(app)).to_have_value("他在屋顶上晒太阳。")
    assert "勾选的 1 条主意会一起带上" in ideas.inner_text()
    app.button("让 AI 出主意", ideas).click()
    assert ideas.locator("[data-idea='2'] .ch-ck").get_attribute("aria-checked") == "true"
    app.button("下一步", ideas).click()
    text = said(app.idea("chapter_brief"))
    assert "他在屋顶上晒太阳。" in text and "前台递来一杯水" in text
    app.button("上一步", app.leaf).click()  # 退回来，勾的、写的都在
    ideas = app.idea("chapter_ideas")
    assert ideas.locator("[data-idea='2'] .ch-ck").get_attribute("aria-checked") == "true"


def test_too_much_for_one_chapter(start):
    """装得太满：提议分开，只写第 1 份；剩下的定下一章时先摆在框里。"""
    app = start()
    card = stage(app)
    brief = write(app, LONG)
    split = brief.locator(".ch-split")
    assert "建议分成 2 章" in split.inner_text()
    app.shot("装得太满")
    app.button("只写第 1 份", split).click()
    written(app)
    assert "半夜有人敲门" not in chapter(app, card)["story"]
    app.next("定第 2 章")
    expect(own(app)).to_have_value(re.compile("半夜有人敲门"))
    assert "上一章拆开时留下的" in app.leaf.inner_text()


def test_a_turning_point_also_shows_the_whole_first(start):
    """写转折点：先问怎么选，选了也到「补完给看」，不直接开写；能一步步退回来。"""
    app = start()
    card = stage(app, ("手册是他自己写的",))
    app.next("定第 1 章")
    app.leaf.locator("[data-idea=turn] .ch-ck").click()
    app.button("下一步", app.leaf).click()
    turn = app.idea("turning_point")
    turn.locator("[data-way='1'] .ch-tpo__mk").click()
    app.button("下一步", turn).click()
    app.idea("chapter_brief")
    assert get(app, f"/cards/{card}/route")["chapters"] == []
    app.button("上一步", app.leaf).click()
    turn = app.idea("turning_point")
    assert turn.locator("[data-way='1'] .ch-tpo__mk").get_attribute("aria-checked") == "true"
    app.button("上一步", turn).click()
    assert app.idea("chapter_ideas").locator("[data-idea=turn] .ch-ck").get_attribute("aria-checked") == "true"


@pytest.mark.parametrize("width", WIDTHS)
def test_an_opinion_on_a_written_chapter_is_shown_before_it_counts(start, width):
    """写好了：查过哪几样都写着；提一句意见，改好先给看，两边勾的是同一份，刷新也在；不采用一字不动，采用了只换勾着的，能整个撤销。"""
    app = start(width)
    page, card = app.page, stage(app)
    app.button("开始写", write(app)).click()
    done = written(app)
    assert done.locator(".ch-checks__row").count() >= 1
    if done.locator(".ch-checks__more").count():
        done.locator(".ch-checks__more").click()
        done.locator(".ch-ba").first.wait_for()
        app.shot("写好了_改过哪几处")
    body = chapter(app, card)["body"]
    done.get_by_label("对第 1 章的修改意见").fill("第二窝写细一点")
    app.button("提交，AI 据此修改正文", done).click()
    fix = page.locator(".ch-leaf[data-card=proposal]")
    fix.wait_for()
    diffs = page.locator(".cp-diff")
    expect(diffs).to_have_count(2)
    app.shot("改好了")
    assert app.scan() == []
    assert "第二窝写细一点" in fix.inner_text() and app.button("采用 2 处", fix).count() == 1
    app.button("这一处不要", diffs.first).click()
    expect(app.button("采用 1 处", fix)).to_be_visible()
    page.reload()
    expect(app.button("采用 1 处", fix)).to_be_visible()
    fix.locator(".ch-fix__see").first.click()  # 点一处，左边翻到那一章那一段
    expect(page.locator(".cp-diff--no")).to_have_count(1)
    assert chapter(app, card)["body"] == body
    app.button("采用 1 处", fix).click()
    fix.wait_for(state="detached")
    now = chapter(app, card)["body"]
    changed = [a != b for a, b in zip(body.split("\n\n"), now.split("\n\n"), strict=True)]
    assert changed.count(True) == 1 and not changed[0]
    app.chat.locator("[data-kind=done]").last.get_by_role("button", name="撤销").click()
    fix.wait_for()
    assert chapter(app, card)["body"] == body
    app.button("都不要", fix).click()
    fix.wait_for(state="detached")
    assert chapter(app, card)["body"] == body


def test_one_paragraph_goes_to_the_same_card(start, monkeypatch):
    """左边选一段提的意见，右边出同一张卡；改的时候两边标着改到哪了，能停，停了那句话还在。"""
    app = start()
    page = app.page
    stage(app)
    app.button("开始写", write(app)).click()
    written(app)
    gate, real = threading.Event(), fake_app.reply_for
    monkeypatch.setattr(
        fake_app, "reply_for", lambda role, user: (role == "chapter_revise" and gate.wait(20), real(role, user))[1]
    )
    para = page.locator("p.cp-para").nth(1)
    para.hover()
    app.button("修改", para).click()
    page.locator(".cp-op textarea").fill("压缩一半")
    page.wait_for_timeout(100)
    app.button("提交，AI 据此修改这一段").click()
    work = app.idea("work")
    assert "压缩一半" in work.inner_text()
    page.locator(".cp-para--wait").wait_for()
    app.shot("正在改")
    app.button("停", work).click()
    gate.set()
    work.wait_for(state="detached")
    expect(page.locator(".cp-op textarea")).to_have_value("压缩一半")
    app.button("提交，AI 据此修改这一段").click()
    fix = page.locator(".ch-leaf[data-card=proposal]")
    app.button("采用 1 处", fix).wait_for()
    fix.locator(".ch-fix__see").click()
    page.locator(".cp-diff").wait_for()


def edit_hero(app, **cells) -> None:
    """在世界观页改主角，这里直接照接口改。"""
    hero = next(x for x in get(app, "/world")["people"] if x["name"] == fake_app.HERO)
    done = app.page.evaluate(
        """([id, body]) => fetch(`/api/novels/${location.hash.split("/")[2]}/world/people/${id}`,
          { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }).then((r) => r.status)""",
        [hero["id"], cells],
    )
    assert done == 200


def test_a_stale_draft_says_so(start):
    """阶段卡摆着没定，主角改了：那张卡写一行；点「照现在的重写」，他改过的还在；没过时的不写。"""
    app = start()
    page = app.page
    app.go(f"/n/{app.made['novel_id']}/world")
    edit_hero(app, tier="lead")
    app.new_card("考核", "他要拿下考核")
    card = app.idea("stage_card")
    card.get_by_label("阶段目标").fill("三天里拿下考核")
    assert page.locator(".ch-stale").count() == 0
    edit_hero(app, one="他怕水，从小没下过河")
    line = page.locator(".ch-stale")
    line.wait_for()
    assert "主角改过了，这一份是照旧的写的" in line.inner_text()
    app.shot("过时了")
    app.button("照现在的重写", line).click()
    line.wait_for(state="detached")
    expect(app.idea("stage_card").get_by_label("阶段目标")).to_have_value("三天里拿下考核")


def test_ai_made_rules_come_first_when_asked_to_agree(start):
    """他说了系统、没说靠什么变强：问一句；跳过由 AI 定的，在「整套世界观这样定」那张卡上放最前面，写明是 AI 定的。"""
    app = start()
    page = app.page
    app.new_book("系统文")
    app.say("主角有一个别人没有的系统")
    growth = app.leaf.filter(has_text="靠什么变强")
    agree = page.locator(".ch-byme")
    for _ in range(12):
        app.leaf.first.wait_for()
        page.wait_for_timeout(400)
        if agree.count():
            break
        if growth.count():
            app.shot("靠什么变强")
            app.press("跳过")
            continue
        if app.button("不用模板，从零开始", app.leaf).count():
            app.press("不用模板，从零开始")
            continue
        card = app.leaf.element_handle()
        app.leaf.locator(".ch-opt, .ui-b1").first.click()
        page.wait_for_function("(e) => !e.isConnected", arg=card)
    assert "这几条是 AI 定的" in agree.inner_text()
    body = app.leaf.locator(".ch-leaf__body").inner_text()
    assert body.startswith("这几条是 AI 定的")
    app.shot("AI定的几条")


def test_stopping_while_it_fills_in_gives_the_box_back(start, monkeypatch):
    """正在补的时候停下：正在补的卡收走，空框回来，写过的字、写到一半的字都在。"""
    app = start()
    stage(app)
    gate, real = threading.Event(), fake_app.reply_for

    def slow(role, user):
        if role == "chapter_brief":
            gate.wait(20)
        return real(role, user)

    monkeypatch.setattr(fake_app, "reply_for", slow)
    app.next("定第 1 章")
    own(app).fill(OWN)
    app.button("下一步", app.leaf).click()
    work = app.idea("work")
    assert "正在把你写的补完整" in work.inner_text() and "他去清两窝怪" in work.inner_text()
    app.shot("正在补")
    app.button("停", work).click()
    gate.set()
    expect(own(app)).to_have_value(OWN)


def test_when_filling_in_fails_the_reason_shows_and_his_words_stay(start, monkeypatch):
    """没补成：写明原因，能从中断处继续；不用了，空框回来，字都在。"""
    app = start()
    stage(app)
    real, broken = fake_app.reply_for, [True]

    def fail(role, user):
        if role == "chapter_brief" and broken:
            raise RuntimeError("假模型断线")
        return real(role, user)

    monkeypatch.setattr(fake_app, "reply_for", fail)
    app.next("定第 1 章")
    own(app).fill(OWN)
    app.button("下一步", app.leaf).click()
    card = app.idea("error")
    assert "假模型断线" in card.inner_text()
    app.button("不用了", card).click()
    expect(own(app)).to_have_value(OWN)
    app.button("下一步", app.leaf).click()
    card = app.idea("error")
    broken.clear()
    app.button("从中断处继续", card).click()
    assert "他去清两窝怪。" in said(app.idea("chapter_brief"))
