"""写完一章以后 AI 自己查、自己改；写完阶段、整张卡连起来看；作者提意见改几段。模型一律是假的。"""

import json

import builders
import pytest
from conftest import NO_PROBLEMS, UPDATE, FakeChat, ai_message, update_reply, write_skill
from fake_models import FakeModels
from fastapi.testclient import TestClient
from langchain_core.outputs import ChatGeneration, ChatResult
from sqlalchemy import select

from novel_platform.app import create_app
from novel_platform.chat.reports import report_of
from novel_platform.errors import Conflict
from novel_platform.llm.client import load_prompt
from novel_platform.service import Service
from novel_platform.stopping import Stopped
from novel_platform.storage import (
    authors,
    cardstore,
    changes,
    chapterstore,
    issues,
    kinds,
    mdsections,
    novels,
    paragraphs,
    pending,
    refs,
    route,
    seeds,
    setting_view,
    timeline,
)
from novel_platform.storage import jobs as store
from novel_platform.storage.models import Card, Chapter, SettingChange
from novel_platform.writing import polish, write_chapter
from novel_platform.writing.check import HARD_LIMIT, _hushed, counted, han_count

BODY = "他推开门。\n\n左手接住了刀。\n\n他站在那里，想了很久。"
CHAPTER = f"# 入席\n\n{BODY}"


def flaw(quote="左手接住了刀", kind="对不上", text="左手上一章断了，换成右手", against=""):
    return {"类别": kind, "原句": quote, "毛病": text, "依据": against}


def found(*flaws, **more) -> str:
    return json.dumps({"问题": list(flaws), **more}, ensure_ascii=False)


def fixed(*paragraphs: tuple[int, str], cannot: tuple[int, str] | None = None) -> str:
    out = "先换手。\n" + "\n".join(f"【第 {n} 段】\n为什么：顺过来\n{text}\n" for n, text in paragraphs)
    return out + (f"【改不了 {cannot[0]}】{cannot[1]}\n" if cannot else "")


class Book:
    """一张卡，planned 个待写章；假模型的检查、改稿按 sides 给。"""

    def __init__(self, root, planned=1, model=None, **sides):
        self.root = root
        self.model = model or FakeChat(responses=[])
        self.model.sides |= {"chapter_revise": fixed((2, "他用右手接住了刀。")), **sides}
        self.svc = Service(root, FakeModels(lambda: self.model))
        self.nid = builders.book(root)
        self.card = builders.card(root, self.nid)
        self.ids = [
            builders.planned_chapter(root, self.nid, self.card, story=f"第{n + 1}件事", title=f"章{n + 1}")
            for n in range(planned)
        ]
        self.at = root, self.nid, self.card

    def write(self, *replies, **kw):
        self.model.refill(*(replies or (CHAPTER, UPDATE)))
        return builders.write(self.svc, self.nid, self.card, **kw)

    def body(self, n=0):
        return chapterstore.read_card_chapter(*self.at, self.ids[n])["body"]

    def rounds(self, n=0):
        return chapterstore.read_work(*self.at, self.ids[n])["rounds"]

    def issues(self):
        with novels.session(self.root, self.nid) as s:
            return issues.unsolved(s, self.card)

    def authors(self, n=0):
        chapter = chapterstore.read_card_chapter(*self.at, self.ids[n])
        text = mdsections.chapter_text(chapter["title"], chapter["body"])
        return [
            x["author"] for x in authors.paragraph_authors(self.root, self.nid, refs.chapter_ref(self.ids[n]), text)
        ]

    def ends(self, *chapters, card=False):
        """作者定的：写完这几章（下标），它们的阶段就完了；card 是整张卡写到这里结束。"""
        with novels.session(self.root, self.nid) as s:
            for n in chapters:
                s.get(Chapter, self.ids[n]).ends_stage = True
            s.get(Card, self.card).finished = card
        return self

    def client(self):
        return TestClient(create_app(self.svc))

    def steps(self, *events, chapters):
        """路线图上的几步，chapters 是每一步写在哪几章（章的下标）。"""
        made = builders.steps(self.root, self.nid, self.card, *events)
        with novels.session(self.root, self.nid) as s:
            by_chapter = {i: [x for x, where in zip(made, chapters) if n in where] for n, i in enumerate(self.ids)}
            route.set_chapters(s, self.card, by_chapter)
        return made


# ---- 查和改 ----


def test_a_flaw_is_fixed_in_its_own_paragraph_checked_again_and_kept_on_record(tmp_path):
    b = Book(tmp_path, chapter_check=[found(flaw()), NO_PROBLEMS])
    done = b.write()
    assert done.state == "done"
    assert b.body() == "他推开门。\n\n他用右手接住了刀。\n\n他站在那里，想了很久。"
    assert done.steps[:6] == ["preparing", "thinking", "writing", "checking", "revising", "checking"]
    [one] = b.rounds()
    assert one["scope"] == "chapter" and one["thought"] == "先换手。"
    assert one["edits"] == [{"index": 1, "before": "左手接住了刀。", "after": "他用右手接住了刀。", "why": "顺过来"}]
    assert one["problems"][0]["quote"] == "左手接住了刀"
    asked = b.model.asked("chapter_revise")[0]
    assert "［2］左手接住了刀。" in asked and "1. 第 2 段「左手接住了刀」：左手上一章断了" in asked
    assert "他用右手接住了刀。" in b.model.asked("chapter_check")[1]  # 改完再查的是改过的
    assert "他用右手接住了刀。" in b.model.calls[1][1]  # 更新看的也是改过的
    assert b.issues() == []
    [record, *_] = changes.read_changes(tmp_path, b.nid)
    assert record["summary"].startswith("AI 写了第 1 章")  # 改的过程不进撤销列表
    assert b.client().get(f"/api/novels/{b.nid}/chapters/{b.ids[0]}/material").json()["work"]["rounds"] == [one]


def test_a_smooth_chapter_takes_four_calls(tmp_path):
    b = Book(tmp_path, planned=2)
    b.write()
    assert [x for x, _ in b.model.side_calls] == ["chapter_think", "chapter_check"] and len(b.model.calls) == 2


def test_it_stops_after_two_rounds_and_leaves_the_rest_to_the_author(tmp_path):
    """B13"""
    b = Book(tmp_path, chapter_check=found(flaw("刀", text="这把刀不在他手上", against="第 1 章丢了")))
    b.model.sides["chapter_revise"] = [fixed((2, "他接住了刀。")), fixed((2, "刀到了他手里。"))]
    done = b.write()
    assert (done.state, len(b.rounds()), len(b.model.asked("chapter_check"))) == ("done", 2, 3)
    [issue] = b.issues()
    assert (issue["chapter_id"], issue["quote"], issue["weak"]) == (b.ids[0], "刀", False)
    assert issue["text"] == "这把刀不在他手上 第 1 章丢了"
    b.model.sides["chapter_check"] = NO_PROBLEMS
    b.write(mode="rewrite", chapter_id=b.ids[0])
    assert b.issues() == []  # 重写以后查不出来了，原来那条就了结


def _revised(b, *replies) -> str:
    """改稿这样回，改完是什么样（段落之间用 / 隔开）。"""
    b.model.sides |= {"chapter_check": [found(flaw()), NO_PROBLEMS], "chapter_revise": list(replies)}
    b.write()
    return b.body().replace("\n\n", "/")


@pytest.mark.parametrize("said", ["(删掉)", "（删掉）。", "删掉", "［2］（删掉）"])
def test_a_paragraph_is_dropped_however_the_mark_is_written(tmp_path, said):
    assert _revised(Book(tmp_path), fixed((2, said))) == "他推开门。/他站在那里，想了很久。"


def test_the_number_of_a_paragraph_never_gets_into_the_text(tmp_path):
    assert _revised(Book(tmp_path), fixed((2, "［2］他换了右手。\n\n[3] 刀很沉。"))).split("/")[1:3] == [
        "他换了右手。",
        "刀很沉。",
    ]


@pytest.mark.parametrize(
    "bad",
    [
        "换只手就行。",  # 没有标题
        fixed((2, "他换了右手。\n说到这里【第 3 段】他走了。")),
        fixed((1, "（删掉）"), (2, "（删掉）"), (3, "（删掉）")),
        "先换手。\n【第 2 段】他抬起右手，抓住了刀。\n照意见换了手，免得和上一章对不上。",  # 正文和理由写反了行
    ],
)
def test_an_unusable_revision_is_asked_once_more_and_then_left_alone(tmp_path, bad):
    b = Book(tmp_path)
    assert _revised(b, bad, fixed((2, "他换了右手。"))).split("/")[1] == "他换了右手。"
    b.model.side_calls.clear()
    b.model.sides |= {"chapter_check": found(flaw()), "chapter_revise": bad}
    b.write(mode="rewrite", chapter_id=b.ids[0])
    assert b.body() == BODY and len(b.model.asked("chapter_revise")) == 2
    assert "改了两次都不能用" in b.rounds()[0]["stuck"][0]["why"] and len(b.issues()) == 1


def test_rewriting_the_whole_chapter_for_one_flaw_is_sent_back(tmp_path):
    b = Book(tmp_path)
    many = "\n\n".join(["左手接住了刀。", *(f"第{n}句。" for n in range(8))])
    b.model.sides |= {
        "chapter_check": [found(flaw()), NO_PROBLEMS],
        "chapter_revise": [fixed(*((n, f"新的{n}。") for n in range(1, 10))), fixed((1, "他换了右手。"))],
    }
    b.write(f"# 入席\n\n{many}", UPDATE)
    assert b.body() == many.replace("左手接住了刀。", "他换了右手。")


def test_what_cannot_be_fixed_without_changing_the_story_goes_straight_to_the_author(tmp_path):
    b = Book(tmp_path, chapter_check=found(flaw()), chapter_revise=fixed(cannot=(1, "他没拿到刀后面就进不了门")))
    b.write()
    assert len(b.model.asked("chapter_revise")) == 1 and len(b.issues()) == 1
    assert b.rounds()[0]["stuck"] == [{"quote": "左手接住了刀", "why": "他没拿到刀后面就进不了门"}]


def test_without_asking_nothing_waits_and_the_account_says_what_was_left(tmp_path):
    b = Book(tmp_path, chapter_check=found(flaw()), chapter_revise=fixed(cannot=(1, "动剧情")))
    done = b.write(auto=True)
    assert b.issues() == []
    assert done.detail["notes"] == ["第 1 章「左手接住了刀」：左手上一章断了，换成右手没有改好，先照现在这样留着。"]


def test_the_authors_own_paragraph_is_never_touched(tmp_path):
    b = Book(tmp_path, chapter_check=NO_PROBLEMS)
    b.write()
    text = mdsections.chapter_text("章1", b.body().replace("左手接住了刀。", "左手，接住了刀！"))
    changes.apply_write(tmp_path, b.nid, refs.chapter_ref(b.ids[0]), text, "user")
    chapterstore.update_chapter(*b.at, b.ids[0], {"update_error": "再来", "work": chapterstore.NEW_WORK})
    b.model.sides["chapter_check"] = found(flaw("左手，接住了刀"), flaw("他推开门", text="门是开着的"))
    b.model.sides["chapter_revise"] = [
        fixed((1, "门开着，他进去了。"), (2, "他用右手接住了刀。")),  # 越界：打回重问
        fixed((1, "门开着，他进去了。"), (2, "他用右手接住了刀。")),  # 还越界：只要没越界的那一处
        fixed((2, "再来一次。")),
    ]
    b.model.refill(UPDATE)
    assert builders.retry_update(b.svc, b.nid, b.card, b.ids[0])["error"] == ""
    assert b.body() == "门开着，他进去了。\n\n左手，接住了刀！\n\n他站在那里，想了很久。"
    assert "［2］（不能动）左手，接住了刀！" in b.model.asked("chapter_revise")[0]
    assert "第 2 段不能动" in b.model.asked("chapter_revise")[1]
    assert b.authors() == ["ai", "user", "ai"]


def test_an_edit_the_author_makes_while_the_model_is_thinking_wins(tmp_path):
    b = Book(tmp_path, chapter_check=[found(flaw()), NO_PROBLEMS])
    real = polish.revise

    def slow(*args, **kwargs):
        out = real(*args, **kwargs)
        text = mdsections.chapter_text("章1", b.body().replace("左手接住了刀。", "他侧身，刀落了空。"))
        changes.apply_write(tmp_path, b.nid, refs.chapter_ref(b.ids[0]), text, "user")
        return out

    polish.revise = slow
    try:
        b.write()
    finally:
        polish.revise = real
    assert "他侧身，刀落了空。" in b.body() and b.rounds()[0]["edits"] == []


# ---- 引原句、藏秘密 ----


def test_a_quote_that_is_not_in_the_text_is_asked_once_more_and_then_dropped(tmp_path):
    made_up = found(flaw("这句正文里没有"), flaw())
    b = Book(tmp_path, chapter_check=[made_up, made_up, NO_PROBLEMS])
    b.write()
    first, again, _ = b.model.asked("chapter_check")
    assert "正文里没有「这句正文里没有」" in again and again.startswith(first)
    assert [x["quote"] for x in b.rounds()[0]["problems"]] == ["左手接住了刀"]


def test_a_check_that_never_answers_properly_does_not_hold_up_the_chapter(tmp_path):
    b = Book(tmp_path, chapter_check="没有问题！")
    done = b.write()
    assert done.state == "done" and done.done["error"] == "" and b.rounds() == []


def _with_secrets(b):
    builders.entry(b.root, b.nid, kinds.SECRET, "镇长的来历", intro="镇长就是当年放火的人")
    builders.character(b.root, b.nid, "罗兰", identity="商人", secret="他是逃犯")


def test_the_checker_sees_the_secrets_and_the_reviser_never_does(tmp_path):
    told = flaw("他推开门", text="镇长就是当年放火的人，他不会不认得", against="镇长放的火")
    b = Book(tmp_path, chapter_check=[found(told, flaw()), NO_PROBLEMS])
    _with_secrets(b)
    b.write("# 入席\n\n罗兰来了。\n\n他推开门。\n\n左手接住了刀。", UPDATE)
    checked = b.model.asked("chapter_check")[0]
    assert "镇长就是当年放火的人" in checked and "秘密：他是逃犯" in checked
    revised = b.model.asked("chapter_revise")[0]
    assert "放火" not in revised and "逃犯" not in revised and "左手上一章断了" in revised
    assert "只写看得见的动作" in revised
    assert "放火" in b.rounds()[0]["problems"][0]["against"]  # 作者翻记录时看得到
    for role in ("chapter_think",):
        assert "放火" not in b.model.asked(role)[0] and "逃犯" not in b.model.asked(role)[0]
    assert "放火" not in b.model.calls[0][1] and "逃犯" not in b.model.calls[0][1]


ROAD_SECRET = "诡异从哪来：书里的人各有各的说法。\n- 每种说法都解释得了一部分，也都有对不上的地方"


@pytest.mark.parametrize(
    "text",
    [
        "写成十五个，和后面的数对不上，改成十来个",
        "前后有对不上的地方，统一成三天",
        "他不会这样说话",
        "镇长这时在城外，不该出现",
    ],
)
def test_ordinary_words_are_not_taken_for_a_secret(text):
    """「末日车队」的秘密里就有「对不上」三个字：碰巧用了一样的平常话，毛病要原样交给改稿的。"""
    problem = {"kind": "对不上", "text": text, "against": "他其实是失踪的二皇子"}
    assert _hushed(problem, [ROAD_SECRET, "失踪的二皇子", "镇长就是当年放火的人"], "他推开门。") == problem


def test_only_the_words_that_give_a_secret_away_are_taken_out():
    hidden = ["失踪的二皇子", "镇长就是当年放火的人", "他是逃犯"]
    problem = {"kind": "对不上", "text": "镇长就是放火的人，左手上一章断了，换成右手", "against": ""}
    told = _hushed(problem, hidden, "他推开门。")
    assert "放火" not in told["text"] and "左手上一章断了，换成右手" in told["text"] and "放火" in told["against"]
    for text in ("失踪的二皇子不会来", "他其实是逃犯"):
        told = _hushed({**problem, "text": text}, hidden, "他推开门。")["text"]
        assert "皇子" not in told and "逃犯" not in told and "毛病是「对不上」" in told
    known = {**problem, "text": "失踪的二皇子不会来"}
    assert _hushed(known, hidden, "他是失踪的二皇子。") == known


def test_what_the_checker_is_given(tmp_path):
    b = Book(tmp_path, planned=2)
    hero = builders.character(tmp_path, b.nid, "罗兰", identity="商人")
    knows = {"who": hero, "column": "知道", "name": "船家认得这把刀"}
    hurt = {"who": hero, "column": "状态", "name": "中毒"}
    b.steps({"event": "过河", "changes": [knows]}, {"event": "上岸", "changes": [hurt]}, chapters=[[0], [1]])
    b.write()
    said = json.dumps({"概述": "他上了岸。", "打算对照": [{"编号": 1, "写出来了": False}]}, ensure_ascii=False)
    b.write("# 二\n\n罗兰上了岸。", said)
    first, second = b.model.asked("chapter_check")
    assert "船家认得这把刀" in first.split("## 这一章里会发生的变化")[1] and "## 谁知道什么" not in first
    assert "## 谁知道什么\n- 罗兰知道：船家认得这把刀" in second
    assert "## 前面几章讲了什么\n- 概述" in second and "## 上一章\n章1\n\n他推开门。" in second
    assert "罗兰的状态「中毒」" in second and "身份和经历：商人" in second


# ---- 程序数的 ----


def test_overused_stock_phrases_are_counted_and_only_the_extra_ones_are_a_problem():
    few = "他仿佛睡着了。\n\n风仿佛停了。"
    assert counted("c", few, []) == []
    many = "\n\n".join(["他仿佛睡着了。"] * 5)
    [x] = counted("c", many, [])
    assert (x["index"], x["wrong"]) == (3, True) and "用了 5 次" in x["text"]


def test_an_overlong_chapter_is_cut_by_revising_and_what_is_still_too_long_is_reported(tmp_path):
    long = "\n\n".join(f"第{n}段{'字' * 1000}" for n in "一二三四")
    cuts = [fixed((3, "（删掉）")), fixed((1, "字" * 1000))]
    b = Book(tmp_path, chapter_revise=cuts)
    done = b.write(f"# 长\n\n{long}", UPDATE)
    assert "［3］" in b.model.asked("chapter_revise")[0] and "减到 2800 以内" in b.model.asked("chapter_revise")[0]
    assert han_count(b.body()) > HARD_LIMIT and done.done["over_limit"] is True and len(b.rounds()) == 2
    assert [x["text"][:6] for x in b.issues()] == ["这一章有 3"]


def test_a_revision_that_would_pass_the_limit_is_refused(tmp_path):
    b = Book(tmp_path, chapter_check=found(flaw()), chapter_revise=fixed((2, "字" * 3100)))
    b.write()
    assert "不能超过 3000" in b.model.asked("chapter_revise")[1]
    assert b.body() == BODY and b.issues()


def test_a_name_that_must_not_appear_yet_is_a_problem():
    [x] = counted("c", "黑衣人推门进来。", ["黑衣人", "玉佩"])
    assert (x["index"], x["quote"]) == (0, "黑衣人")


# ---- 搜技巧 ----


def test_only_a_weak_passage_sends_us_looking_for_techniques(tmp_path, tmp_path_factory, monkeypatch, fake_embedder):
    """B14、B25：写章前搜一次；写错了的不搜；写得不够好的拿那个毛病搜一次。"""
    lib = tmp_path_factory.mktemp("lib")
    monkeypatch.setenv("SKILLS_DIR", str(lib))
    write_skill(lib, "删掉没用的段落", purpose="水的段落怎么办")
    b = Book(tmp_path, planned=2, chapter_check=[found(flaw()), NO_PROBLEMS])
    b.write()
    assert len(fake_embedder.queries) == 1 and "可以参考的写法" not in b.model.asked("chapter_revise")[0]
    weak = flaw("他站在那里，想了很久", "水", "这一段什么都没变")
    b.model.sides["chapter_check"] = [found(weak, flaw()), NO_PROBLEMS]
    b.write()
    assert len(fake_embedder.queries) == 3  # 第二章写章前一次，加这一次
    assert "这一段什么都没变" in fake_embedder.queries[-1] and "左手" not in fake_embedder.queries[-1]
    assert "### 删掉没用的段落" in b.model.asked("chapter_revise")[1]
    assert b.rounds(1)[0]["skills"] == ["删掉没用的段落"]


# ---- 想：能查设定全文 ----


class ToolThinker(FakeChat):
    """动笔前想的那一次按脚本来：先查设定，再写打算。"""

    script: list = []

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        if messages[0].content == load_prompt("chapter_think") and self.script:
            self.side_calls.append(("chapter_think", "\n".join(str(m.content) for m in messages[1:])))
            return ChatResult(generations=[ChatGeneration(message=self.script.pop(0))])
        return super()._generate(messages, stop, run_manager, **kwargs)


def test_thinking_may_look_settings_up_and_the_writer_gets_them_in_full(tmp_path):
    model = ToolThinker(
        responses=[],
        script=[ai_message("", ("look_up", {"names": ["灰河渡", "镇长的来历"]})), ai_message("在渡口打起来。")],
    )
    b = Book(tmp_path, model=model)
    _with_secrets(b)
    builders.entry(tmp_path, b.nid, kinds.PLACE, "灰河渡", intro="两岸只有这一个渡口。", rules=["天黑不摆渡"])
    b.write()
    seen = b.model.asked("chapter_think")
    assert "天黑不摆渡" not in seen[0] and "天黑不摆渡" in seen[1]
    assert "名单上没有「镇长的来历」" in seen[1] and "放火" not in seen[1]
    wrote = b.model.calls[0][1]
    assert "天黑不摆渡" in wrote and "## 你的打算\n在渡口打起来。" in wrote
    work = chapterstore.read_work(*b.at, b.ids[0])
    assert (work["thought"], [x["name"] for x in work["looked"]]) == ("在渡口打起来。", ["灰河渡"])


def test_a_model_that_keeps_looking_things_up_is_stopped(tmp_path):
    model = ToolThinker(responses=[], script=[ai_message("", ("look_up", {"names": ["甲"]})) for _ in range(20)])
    b = Book(tmp_path, model=model)
    done = b.write()
    assert done.state == "failed" and "一直在查资料" in done.error
    assert len(model.script) == 14  # 查四回、告诉它够了、再不写就停


# ---- 写完一个阶段、写完整张卡 ----


def _staged(tmp_path, **sides):
    """三章两个阶段：前两章一个，第三章一个。写完最后一章，那个阶段就完了。"""
    b = Book(tmp_path, planned=3, **sides)
    made = b.steps("一", "二", "三", chapters=[[0], [1], [2]])
    with novels.session(tmp_path, b.nid) as s:
        route.split(s, made[2])
    return b.ends(1, 2)


def test_a_finished_stage_and_a_finished_card_are_each_read_once_in_full(tmp_path):
    """B26"""
    b = _staged(tmp_path).ends(card=True)
    texts = [f"# x\n\n第{n}章的正文。" for n in "一二三"]
    done = b.write(texts[0], UPDATE, texts[1], UPDATE, texts[2], UPDATE, rest=True)
    assert done.state == "done" and done.detail["wrote"] == 3
    [stage], [card] = b.model.asked("stage_check"), b.model.asked("card_check")  # 只有一章的阶段不用连读
    assert "第一章的正文" in stage and "第二章的正文" in stage and "第三章的正文" not in stage
    assert all(f"第{n}章的正文" in card for n in "一二三")
    order = [x for x, _ in b.model.side_calls if x != "chapter_think"]
    assert order == ["chapter_check", "chapter_check", "stage_check", "chapter_check", "card_check"]


def test_a_card_is_not_finished_until_he_says_so(tmp_path):
    b = Book(tmp_path)
    b.steps("一", chapters=[[0]])
    b.write()
    assert b.model.asked("card_check") == []


def test_reading_a_stage_fixes_the_chapter_that_has_the_flaw_as_a_change_of_its_own(tmp_path):
    repeat = flaw("他又愣了一下", "重复", "两章都这样收尾")
    b = _staged(tmp_path, stage_check=[found(repeat), NO_PROBLEMS], chapter_revise=fixed((1, "他转身就走。")))
    b.write("# x\n\n他愣了一下。", UPDATE, "# x\n\n他又愣了一下。", UPDATE, items=[{"mode": "new"}])
    b.write("# x\n\n他又愣了一下。", UPDATE)
    assert (b.body(0), b.body(1)) == ("他愣了一下。", "他转身就走。")
    assert [x["scope"] for x in b.rounds(1)] == ["stage"] and b.rounds(0) == []
    newest = changes.read_changes(tmp_path, b.nid)[0]
    assert newest["summary"] == "AI 连起来读了一遍写完的阶段"
    assert b.svc.undo_change(b.nid, newest["change_id"])["done"] and b.body(1) == "他又愣了一下。"


def _state(quote: str) -> str:
    """写后更新记下船家的一样状态，引的是这一句。"""
    return update_reply(变化=[{"谁": "船家", "栏": "状态", "什么": quote[:4], "有利": False, "原文": quote}])


def _recorded(b) -> list[tuple[str, str]]:
    """正文里记下的变化 [(id, 原文)]。"""
    with novels.session(b.root, b.nid) as s:
        return [(x.id, x.quote) for x in s.scalars(select(SettingChange).where(SettingChange.quote != ""))]


@pytest.mark.parametrize(("author_agreed", "auto"), [(False, False), (True, False), (False, True)])
def test_a_chapter_changed_by_a_stage_read_is_updated_again_only_if_its_quotes_are_gone(tmp_path, author_agreed, auto):
    says = _state("他又愣了一下。")
    says_now = _state("他转身就走。")
    read = found(flaw("他又愣了一下", "重复", "两章都这样收尾"))
    b = _staged(tmp_path, stage_check=[read, NO_PROBLEMS], chapter_revise=fixed((1, "他转身就走。")))
    builders.character(tmp_path, b.nid, "船家")
    b.write("# x\n\n他愣了一下。", UPDATE, auto=auto)
    if author_agreed:  # 连读开始以前他就点了头
        look = polish.polish_stage

        def agreed(*args):
            [(change_id, _)] = _recorded(b)
            pending.accept(tmp_path, b.nid, change_id)
            return look(*args)

        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(polish, "polish_stage", agreed)
            b.write("# x\n\n他又愣了一下。\n\n天黑了。", says, says_now)
    else:
        b.write("# x\n\n他又愣了一下。\n\n天黑了。", says, says_now, auto=auto)
    assert b.body(1) == "他转身就走。\n\n天黑了。"
    assert sorted(quote for _, quote in _recorded(b)) == sorted(
        (["他又愣了一下。"] if author_agreed else []) + ["他转身就走。"]
    )
    assert [x["quote"] for x in b.issues()] == (["他又愣了一下。"] if author_agreed else [])
    assert chapterstore.read_card_chapter(*b.at, b.ids[1])["update_error"] == ""
    assert len(b.model.calls) == 5  # 两章各写一次、更新一次，第二章又更新一次


def test_a_stage_read_that_leaves_every_quote_in_place_does_not_update_again(tmp_path):
    says = _state("天黑了。")
    read = found(flaw("他又愣了一下", "重复", "两章都这样收尾"))
    b = _staged(tmp_path, stage_check=[read, NO_PROBLEMS], chapter_revise=fixed((1, "他转身就走。")))
    builders.character(tmp_path, b.nid, "船家")
    b.write("# x\n\n他愣了一下。", UPDATE)
    b.write("# x\n\n他又愣了一下。\n\n天黑了。", says)
    assert b.body(1) == "他转身就走。\n\n天黑了。" and len(b.model.calls) == 4


def test_a_long_card_is_read_by_summaries_and_chapters_can_be_opened(tmp_path, monkeypatch):
    from novel_platform.writing import review

    monkeypatch.setattr(review, "_WHOLE_MAX", 10)
    b = Book(tmp_path).ends(card=True)
    b.write()
    [asked] = b.model.asked("card_check")
    assert "（概述）\n概述" in asked and "左手接住了刀" not in asked


def test_the_wrap_up_of_a_card_reports_open_seeds_and_people_worth_more(tmp_path):
    rise = [
        {"谁": "船家", "升到": "次要人物", "为什么": "替他引开了追兵"},
        {"谁": "路人", "升到": "工具人", "为什么": "没往上升的不要"},
        {"谁": "没这个人", "升到": "主角", "为什么": "x"},
    ]
    b = Book(tmp_path, card_check=found(该升档=rise)).ends(card=True)
    boatman = builders.character(tmp_path, b.nid, "船家", tier="工具人")
    builders.character(tmp_path, b.nid, "路人", tier="次要人物")
    [step] = b.steps("过河", chapters=[[0]])
    with novels.session(tmp_path, b.nid) as s:
        gun = seeds.new_seed(s, "墙上的猎枪").id
        seeds.set_on_step(s, step, [], [gun])
    text = "# x\n\n船家和路人都看着他。"
    update = json.dumps({"概述": "概述", "打算对照": [{"编号": 1, "写出来了": False}]}, ensure_ascii=False)
    b.write(text, update)
    assert "- 船家（工具人）：出现在第 1 章" in b.model.asked("card_check")[0]
    said = {x["kind"]: (x["text"], x["about"]) for x in b.issues()}
    assert said == {
        "该升档": ("船家可以从工具人升为次要人物：替他引开了追兵", [boatman]),
        "伏笔没收": ("打算在这张卡收的伏笔还没有收：墙上的猎枪", [f"seed:{gun}"]),
    }


def test_without_asking_people_move_up_at_once(tmp_path):
    rise = [{"谁": "船家", "升到": "次要人物", "为什么": "替他引开了追兵"}]
    b = Book(tmp_path, card_check=found(该升档=rise)).ends(card=True)
    builders.character(tmp_path, b.nid, "船家", tier="工具人")
    done = b.write("# x\n\n船家看着他。", UPDATE, auto=True)
    assert done.detail["notes"] == ["船家升为次要人物：替他引开了追兵。"]
    assert [x["kind"] for x in b.issues()] == ["补细节"]  # 不用他答，只提醒一句
    with novels.session(tmp_path, b.nid) as s:
        [man] = setting_view.read(s, setting_view.PLAN, timeline.so_far(s)).people
    assert man["tier"] == "次要人物"


# ---- 断在每一步 ----


class Cut(FakeChat):
    """轮到 role 第 nth 次时断线；给了 stop 就是作者点停止。那一次的回复没人收到，留着下次用。"""

    role: str = ""
    nth: int = 1
    stop: object = None

    def _call(self, messages, stop=None, run_manager=None, **kwargs):
        if messages[0].content.startswith(load_prompt(self.role)):
            self.nth -= 1
            if self.nth == 0:
                if self.stop:
                    self.stop()
                raise RuntimeError("断线")
        return super()._call(messages, stop, run_manager, **kwargs)


CUTS = [
    ("chapter_think", 1),
    ("chapter_write", 1),
    ("chapter_check", 1),
    ("chapter_revise", 1),
    ("chapter_check", 2),
    ("chapter_revise", 2),
    ("chapter_check", 3),
    ("chapter_update", 1),
    ("card_check", 1),
]


@pytest.mark.parametrize("role, nth", CUTS)
@pytest.mark.parametrize("stopped", [True, False], ids=["停止", "断线"])
def test_cut_at_any_step_it_goes_on_from_there_and_undoes_completely(tmp_path, role, nth, stopped):
    """B6：不管断在哪，接着来都能做完，做完和没断过一样；撤回来就和没写之前一样。"""
    model = Cut(responses=[], role=role, nth=nth)
    checks = [found(flaw()), found(flaw("右手接住了刀")), NO_PROBLEMS]
    fixes = [fixed((2, "他用右手接住了刀。")), fixed((2, "刀到了他右手里。"))]
    if role == "chapter_revise":  # 改到一半断了，接着来先重新查一遍
        checks.insert(nth - 1, checks[nth - 1])
    b = Book(tmp_path, model=model, chapter_check=checks, chapter_revise=fixes).ends(card=True)
    model.stop = (lambda: builders.stop_card(b.svc, b.nid, b.card)) if stopped else None
    cut = b.write(CHAPTER, UPDATE)
    b.svc = Service(tmp_path, FakeModels(lambda: model))  # 软件重开
    if role not in ("chapter_think", "chapter_write"):  # 正文落了笔就是写完的，也一定撤得掉
        assert chapterstore.read_card_chapter(*b.at, b.ids[0])["status"] == "done"
        assert changes.last_done(tmp_path, b.nid, changes.WRITE, refs.chapter_ref(b.ids[0]))
    if cut.state == "done":  # 落笔以后断线：不算写章失败，章上标着，点重试补齐
        assert not stopped and "断线" in cut.done["error"]
        assert builders.retry_update(b.svc, b.nid, b.card, b.ids[0])["error"] == ""
    else:
        assert cut.state == ("stopped" if stopped else "failed")
        row = write_chapter.resume_writing(b.svc, b.nid, cut.job["id"])
        assert b.svc.jobs.wait(row["id"], 20)
        assert store.read(tmp_path, b.nid, row["id"])["state"] == "done"

    chapter = chapterstore.read_card_chapter(*b.at, b.ids[0])
    assert chapter["body"] == "他推开门。\n\n刀到了他右手里。\n\n他站在那里，想了很久。"
    assert (chapter["summary"], chapter["update_error"], len(b.rounds())) == ("概述", "", 2)
    for record in changes.read_changes(tmp_path, b.nid):
        assert b.svc.undo_change(b.nid, record["change_id"])["done"]
    [chapter] = chapterstore.read_card_chapters(*b.at, statuses=chapterstore.CHAPTER_STATUSES)
    assert (chapter["status"], chapter["body"], chapter["update_error"], b.rounds()) == ("planned", "", "", [])


def test_a_stage_read_cut_halfway_goes_on_with_the_remaining_round(tmp_path):
    repeat = flaw("他又愣了一下", "重复", "两章都这样收尾")
    model = Cut(responses=[], role="stage_check", nth=2)
    b = Book(tmp_path, planned=2, model=model, stage_check=found(repeat), chapter_revise=fixed((1, "他又愣了一下下。")))
    b.steps("一", "二", chapters=[[0], [1]])
    b.ends(1, card=True)
    b.write("# x\n\n甲。", UPDATE)
    failed = b.write("# x\n\n他又愣了一下。", UPDATE)
    assert (failed.state, failed.detail["round"]) == ("failed", 1)
    row = write_chapter.resume_writing(b.svc, b.nid, failed.job["id"])
    assert row["label"] == "检查写完的章" and b.svc.jobs.wait(row["id"], 20)
    assert store.read(tmp_path, b.nid, row["id"])["state"] == "done"
    assert len(b.rounds(1)) == 2 and len(b.issues()) == 1  # 一共还是两轮
    assert len(b.model.asked("card_check")) == 1  # 后面排着的整张卡照样看了


def test_a_card_read_that_never_began_still_has_both_rounds_after_a_stop(tmp_path, monkeypatch):
    b = Book(tmp_path, chapter_check=[found(flaw()), NO_PROBLEMS]).ends(card=True)
    real = write_chapter.review.due

    def stop_now(*args):
        builders.stop_card(b.svc, b.nid, b.card)
        return real(*args)

    monkeypatch.setattr(write_chapter.review, "due", stop_now)
    stopped = b.write()
    assert stopped.state == "stopped" and [x["mode"] for x in stopped.detail["todo"]] == ["card"]
    assert (stopped.detail["wrote"], stopped.detail["round"]) == (1, 0)  # 那一章改过一轮，不算在整张卡头上
    row = write_chapter.resume_writing(b.svc, b.nid, stopped.job["id"])
    assert b.svc.jobs.wait(row["id"], 20) and len(b.model.asked("card_check")) == 1


def test_going_on_after_a_break_counts_the_chapters_written_before_it(tmp_path):
    b = Book(tmp_path, planned=3, model=Cut(responses=[], role="chapter_write", nth=2))
    cut = b.write(CHAPTER, UPDATE, rest=True)  # 写第二章时断线
    assert (cut.state, cut.detail["wrote"], cut.detail["total"]) == ("failed", 1, 3)
    b.model.refill(CHAPTER, UPDATE, CHAPTER, UPDATE)
    row = write_chapter.resume_writing(b.svc, b.nid, cut.job["id"])
    assert (row["detail"]["wrote"], row["detail"]["total"]) == (1, 3)
    assert b.svc.jobs.wait(row["id"], 20)
    job = b.svc.jobs.read(b.nid, row["id"])
    assert (job["state"], job["detail"]["wrote"], job["detail"]["total"]) == ("done", 3, 3)
    assert [x["chapter_id"] for x in job["detail"]["done"]] == b.ids
    assert report_of(b.svc, b.nid, job)["title"] == "写好了 3 章"


# ---- 作者交意见、只改一段 ----


def _written(tmp_path, **sides):
    b = Book(tmp_path, planned=2, **sides)
    b.write(CHAPTER, UPDATE, "# 二\n\n他摸了摸腰间的刀。", UPDATE, rest=True)
    b.model.side_calls.clear()
    return b


def _rework(b, *notes):
    url = f"/api/novels/{b.nid}/cards/{b.card}"
    answer = b.client().post(f"{url}/rework", json={"notes": list(notes)})
    if answer.status_code == 200:
        builders.finish_jobs(b.svc, b.nid)
        return next(x for x in b.svc.jobs.snapshot(b.nid)["jobs"] if x["id"] == answer.json()["job"]["id"])
    return answer


def _note(b, n, index, before, text="改成刀掉进河里"):
    return {"chapter_id": b.ids[n], "index": index, "before": before, "text": text}


def test_an_opinion_changes_only_the_named_paragraph_and_waits_for_the_author(tmp_path):
    b = _written(
        tmp_path,
        chapter_revise=fixed((2, "刀掉进了河里。")),
        rework_check=found(flaw("他摸了摸腰间的刀", text="刀已经掉进河里了"), flaw("刀掉", text="说的是改的那一段")),
    )
    job = _rework(b, _note(b, 0, 1, "左手接住了刀。"))
    assert (job["state"], job["label"]) == ("done", "按意见改正文")
    assert job["detail"]["result"]["edits"] == [
        {"chapter_id": b.ids[0], "index": 1, "before": "左手接住了刀。", "after": "刀掉进了河里。", "why": "顺过来"}
    ]
    assert job["detail"]["result"]["others"] == [
        {"chapter_id": b.ids[1], "index": 0, "before": "他摸了摸腰间的刀。", "text": "刀已经掉进河里了"}
    ]
    assert b.body() == BODY  # 作者没点头，一个字没动
    asked = b.model.asked("chapter_revise")[0]
    assert "［1］（不能动）他推开门。" in asked and "改成刀掉进河里" in asked
    assert "原来：左手接住了刀。\n改成：刀掉进了河里。" in b.model.asked("rework_check")[0]

    url = f"/api/novels/{b.nid}/cards/{b.card}/paragraphs"
    edits = [
        {k: x[k] for k in ("chapter_id", "index", "before")} | {"value": x["after"]}
        for x in job["detail"]["result"]["edits"]
    ]
    saved = b.client().put(url, json={"edits": edits})
    assert saved.status_code == 200 and b.body() == BODY.replace("左手接住了刀。", "刀掉进了河里。")
    assert b.authors() == ["ai", "user", "ai"]  # 他点过头的，AI 以后不再动
    again = b.client().put(url, json={"edits": edits})
    assert again.status_code == 409 and "又改过" in again.json()["detail"]
    assert b.svc.undo_change(b.nid, saved.json()["change_id"])["done"] and b.body() == BODY


def test_an_opinion_may_touch_the_authors_own_paragraph_when_he_names_it(tmp_path):
    b = _written(tmp_path, chapter_revise=fixed((2, "刀掉进了河里。")), rework_check=NO_PROBLEMS)
    edit = {"chapter_id": b.ids[0], "index": 1, "before": "左手接住了刀。", "value": "左手，接住了刀！"}
    b.client().put(f"/api/novels/{b.nid}/cards/{b.card}/paragraphs", json={"edits": [edit]})
    job = _rework(b, _note(b, 0, 1, "左手，接住了刀！"))
    assert [x["after"] for x in job["detail"]["result"]["edits"]] == ["刀掉进了河里。"]


def test_an_opinion_finds_its_paragraph_after_others_moved_it(tmp_path):
    b = _written(tmp_path)
    url = f"/api/novels/{b.nid}/cards/{b.card}/paragraphs"
    edits = [{"chapter_id": b.ids[0], "index": 0, "before": "他推开门。", "value": "他推开门。\n\n屋里没人。"}]
    b.client().put(url, json={"edits": edits})
    edits = [{"chapter_id": b.ids[0], "index": 1, "before": "左手接住了刀。", "value": "刀掉了。"}]
    assert b.client().put(url, json={"edits": edits}).status_code == 200
    assert b.body() == "他推开门。\n\n屋里没人。\n\n刀掉了。\n\n他站在那里，想了很久。"
    with pytest.raises(Conflict):  # 有两段一模一样，说不准是哪一段
        paragraphs.swap("甲\n\n乙\n\n甲", [{"index": 1, "before": "甲", "after": "丙"}])


def test_an_opinion_on_a_chapter_already_too_long_is_still_taken_and_a_failure_says_why(tmp_path):
    b = _written(tmp_path, rework_check=NO_PROBLEMS)
    text = "字" * (HARD_LIMIT + 50)
    edit = {"chapter_id": b.ids[0], "index": 2, "before": "他站在那里，想了很久。", "value": text}
    b.client().put(f"/api/novels/{b.nid}/cards/{b.card}/paragraphs", json={"edits": [edit]})
    b.model.sides["chapter_revise"] = fixed((2, "右手接住了刀。"))  # 一样长
    note = _note(b, 0, 1, "左手接住了刀。", "换成右手")
    assert [x["after"] for x in _rework(b, note)["detail"]["result"]["edits"]] == ["右手接住了刀。"]
    b.model.sides["chapter_revise"] = fixed((2, "右手接住了又长又沉的刀。"))
    result = _rework(b, note)["detail"]["result"]
    assert result["edits"] == [] and str(HARD_LIMIT) in result["stuck"][0]["why"]


def test_a_stale_or_busy_request_is_refused_and_changes_nothing(tmp_path):
    b = _written(tmp_path)
    assert _rework(b, _note(b, 0, 1, "早就改掉的一句")).status_code == 409
    both = [
        {"chapter_id": b.ids[1], "index": 0, "before": "他摸了摸腰间的刀。", "value": "甲"},
        {"chapter_id": b.ids[0], "index": 1, "before": "早就改掉的一句", "value": "乙"},
    ]
    url = f"/api/novels/{b.nid}/cards/{b.card}/paragraphs"
    records = len(changes.read_changes(tmp_path, b.nid))
    assert b.client().put(url, json={"edits": both}).status_code == 409
    assert b.body(1) == "他摸了摸腰间的刀。" and len(changes.read_changes(tmp_path, b.nid)) == records
    with builders.busy_card(b.svc, b.nid, b.card):
        busy = b.client().put(url, json={"edits": both[:1]})
        assert busy.status_code == 409 and "正在写第 1 章" in busy.json()["detail"]


def test_a_stopped_rework_can_be_started_again(tmp_path, monkeypatch):
    b = _written(tmp_path, chapter_revise=fixed((2, "刀掉进了河里。")), rework_check=NO_PROBLEMS)
    from novel_platform.writing import rework

    with monkeypatch.context() as patch:
        patch.setattr(rework, "revise", lambda *a, **k: (_ for _ in ()).throw(Stopped))
        job = _rework(b, _note(b, 0, 1, "左手接住了刀。"))
    assert job["state"] == "stopped"
    b.svc.resume_job(b.nid, job["id"])
    builders.finish_jobs(b.svc, b.nid)
    [row] = [x for x in b.svc.jobs.snapshot(b.nid)["jobs"] if x["kind"] == "rework"]
    assert row["state"] == "done" and row["detail"]["result"]["edits"]


def test_deleting_a_paragraph_leaves_the_others_exactly_as_they_were(tmp_path):
    b = _written(tmp_path)
    text = mdsections.chapter_text("章1", "　　缩进的一段。\n\n\n\n中间多空了行。\n\n最后。")
    changes.apply_write(tmp_path, b.nid, refs.chapter_ref(b.ids[0]), text, "user")
    edit = {"chapter_id": b.ids[0], "index": 1, "before": "中间多空了行。", "value": ""}
    assert b.client().put(f"/api/novels/{b.nid}/cards/{b.card}/paragraphs", json={"edits": [edit]}).status_code == 200
    assert b.body() == "　　缩进的一段。\n\n\n\n最后。"
    assert cardstore.read_card(*b.at)["id"] == b.card


def test_one_paragraph_is_not_reported_twice_by_two_readings(tmp_path):
    """单独查第二章时留过的，连起来读又说同一段：只留后一回说的那件。"""
    b = _staged(
        tmp_path,
        stage_check=found(flaw("他又愣了一下", "对不上", "狼的数目和前一章不一样")),
        chapter_revise="【改不了 1】没办法",
    )
    b.model.sides["chapter_check"] = [NO_PROBLEMS, found(flaw("他又愣了", "对不上", "狼的数目不对"))]
    b.write("# x\n\n他愣了一下。", UPDATE, "# x\n\n他又愣了一下。", UPDATE, items=[{"mode": "new"}])
    b.write("# x\n\n他又愣了一下。", UPDATE)
    assert [x["text"] for x in b.issues()] == ["狼的数目和前一章不一样"]
