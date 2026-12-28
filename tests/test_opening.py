"""新开书：从「我想写……」走到「写第一张故事卡？」，模板能铺，改设定、查打架守规矩，停了、断了接得上。模型一律是假的。"""

import json
import re
import threading
from types import SimpleNamespace

import builders
import pytest
from conftest import FakeChat
from pydantic import Field
from skill_kit import NoSkills

from novel_platform import asking
from novel_platform.api import opening_asks
from novel_platform.chat import page, todo
from novel_platform.chat.reports import report_of
from novel_platform.errors import AgentOutputError, InvalidInput
from novel_platform.jobs import Jobs
from novel_platform.llm.client import load_prompt
from novel_platform.storage import (
    abilities,
    author_notes,
    book_style,
    changes,
    characters,
    entries,
    kinds,
    lines,
    novels,
    opening_steps,
    pending,
    setting_edit,
    setting_view,
    timeline,
    turns,
)
from novel_platform.userskills.book import BookSkills
from novel_platform.userskills.store import FOLDER, Shelf
from novel_platform.world import build, check, library, sheet, steps, twist
from novel_platform.world import hero as hero_module
from novel_platform.world.opening import Opening

ROLES = (
    "read_author", "world_match", "slot_options", "world_base", "twist_ideas", "idea_review", "world_rewrite",
    "world_check", "hero", "book_titles", "blend_plan", "blend_items", "growth_ask",
)  # fmt: skip
SMALL = {"name": "雷", "one": "主角只会一招雷。", "play": "把雷用在想不到的地方", "cost": "一天三次", "size": "small"}
OTHER = {"name": "欠条", "one": "主角能收欠条。", "play": "人人欠他", "cost": "不能催", "size": "small"}
BIG = {"name": "牌", "one": "胜负全看打牌。", "play": "拿牌打魔王", "cost": "输了要赔命", "size": "big"}
STYLE = {"person": "第三人称", "distance": "紧贴主角", "romance": "单女主", "limits": "点到为止"}
HERO = {
    "hero": {
        "name": "阿岚", "intro": "只会一招雷、却总被叫去修钟的冒险者", "tags": ["嘴硬"], "identity": "铜级冒险者",
        "abilities": [{"name": "修钟", "now": "城里数一数二"}], "secret": "雷是借来的", "faction": "",
    },
    "last_resorts": [{"does": "放出攒了一年的雷。", "cost": "一年用不了雷"}, {"does": "把命押给女神。", "cost": "少活十年"}],
    "others": [{"name": "沈知秋", "intro": "总替他付房钱的公会前台", "faction": "", "words": "沈知秋替他付房钱"}],
}  # fmt: skip


def numbers(text):
    """给模型看的设定里 {名字: 编号}。"""
    return {name: no for no, name in re.findall(r"^\[(e\d+)[^\]]*\] ([^（：\n]+)", text, re.MULTILINE)}


def base_reply(**more):
    names = [b.name for b in kinds.BUILTIN.values()]
    rows = {n: [{"name": f"{n}一", "intro": "一句话", "rules": ["一条规则"], "links": ["地点一"]}] for n in names}
    return {
        "tags": {"genre": "都市豪门"},
        "entries": rows,
        "systems": [],
        "style": {**STYLE, "person": "第一人称"},
        **more,
    }


def edit(text, which, **cells):
    return {"op": "edit", "id": numbers(text)[which], "note": f"改了{which}", **cells}


class AI(FakeChat):
    """按提示词认出在做哪件活；replies 里是固定的回复，或收用户消息、返回回复的函数。seen 记下每次是哪件活。"""

    replies: dict = Field(default_factory=dict)
    seen: list = Field(default_factory=list)

    def _call(self, messages, stop=None, run_manager=None, **kwargs):
        role = next(r for r in ROLES if messages[0].content == load_prompt(r))
        self.seen.append((role, messages[-1].content))
        reply = self.replies[role]
        reply = reply(messages[-1].content) if callable(reply) else reply
        return reply if isinstance(reply, str) else json.dumps(reply, ensure_ascii=False)

    def asked(self, role):
        return [text for r, text in self.seen if r == role]


def usual(**more):
    """每件活都有一份说得过去的回复。"""
    return AI(
        responses=[""],
        replies={
            "read_author": lambda t: {"parts": []},
            "world_match": {"choice": "", "why": "没有这一种"},
            "slot_options": lambda t: {
                "options": {
                    k: [{"text": f"{k} 的答案"}]
                    for k in re.findall(r"^- (\w+)：", t.split("## 要想的")[1], re.MULTILINE)
                }
            },
            "world_base": base_reply(),
            "twist_ideas": {"ideas": [SMALL, OTHER], "style": STYLE},
            "idea_review": {
                "verdicts": [{"id": "i1", "ok": True}, {"id": "i2", "ok": True}],
                "best": "i1",
                "best_why": "最省事",
            },
            "world_rewrite": lambda t: {
                "size": "small",
                "ops": [edit(t, next(iter(numbers(t))), intro="改过的一句话")],
            },
            "growth_ask": {"要问": False},
            "world_check": {"clashes": []},
            "hero": HERO,
            "book_titles": {"titles": [{"title": "借来的雷", "why": "一句话说清"}, {"title": "修钟人"}]},
            **more,
        },
    )


class Run:
    skips_who = True  # 问想要什么样的主角时替他跳过，专门测它的才关掉

    def __init__(self, root, ai=None):
        self.root, self.nid, self.ai = root, builders.book(root, ""), ai or usual()
        self.skills = Shelf(root / FOLDER)
        self.book_skills = BookSkills(root, self.skills)
        self.boot()

    def boot(self):
        """像软件刚打开那样：后台活的登记重新来过。"""
        self.jobs = Jobs(self.root)
        self.opening = Opening(self.root, self.jobs, lambda novel_id, task: self.ai, self.book_skills)

    def do(self, action, *args, **kw):
        self.last = getattr(self.opening, action)(self.nid, *args, **kw)
        return self.settle()

    def settle(self):
        for job in self.jobs.snapshot(self.nid)["jobs"]:
            assert self.jobs.wait(job["id"], 30)
        if self.skips_who and self.now["step"] == "who" and self.now["question"]:
            return self.pick(leave="this")
        return self.now

    @property
    def now(self):
        return self.opening.look(self.nid)

    def pick(self, option="", **reply):
        question = self.now["question"]["question"]
        ids = [o["id"] for o in question["options"]]
        if option:
            assert option in ids, ids
            reply = {"option": option}
        return self.do("answer", question["ask_id"], **reply)

    def session(self):
        return novels.session(self.root, self.nid)

    def view(self, who=setting_view.AUTHOR, moment=timeline.LATEST):
        with self.session() as s:
            return setting_view.read(s, who, moment)

    def ref(self, name):
        return self.entry(name)["ref"]

    def entry(self, name):
        return next(x for x in self.view().entries if x["name"] == name)


def _he_named(run, words="沈知秋替他付房钱"):
    """作者提过这个人：主角那一步才会把他也写进来。"""
    with run.session() as s:
        author_notes.add(s, author_notes.KEEP, words)


def said(*items):
    return {"parts": [{"kind": k, "words": w, "sure": True, **more} for k, w, more in items]}


# ---- 从头走到尾 ----


def test_usual_way_from_first_words_to_the_first_card(tmp_path):
    ai = usual(
        read_author=said(
            ("answer", "异世界勇者", {"slot": "base", "value": "异世界勇者"}), ("no", "不要后宫", {"for_book": True})
        ),
        world_match={"choice": "t:jp", "tone": "搞笑", "why": "就是勇者打魔王的世界"},
    )
    run = Run(tmp_path, ai)
    _he_named(run)
    now = run.do("start", "我想写异世界勇者，不要后宫")
    assert now["step"] == "branch", "说了流派，就直接问这份模板里还没定的事"
    now = run.pick("many")
    assert [o["id"] for o in now["question"]["question"]["options"]] == ["small:雷", "small:欠条", "classic"]
    assert "好几位" in run.entry("勇者")["intro"] and run.entry("勇者")["source"] == "template"
    now = run.pick("small:雷")
    assert now["step"] == "world_ok"
    assert [x["name"] for x in now["report"]["changed"]] == ["异世界"]
    run.pick("yes")
    assert not run.entry("异世界").get("pending")
    now = run.pick(option="o2")
    assert now["step"] == "hero_ok"
    now = run.pick("yes")
    assert (now["step"], [o["text"] for o in now["question"]["question"]["options"]]) == (
        "title",
        ["借来的雷", "修钟人", "先不起名"],
    )
    now = run.pick("o2")
    assert (now["step"], now["question"], now["job"]["state"]) == ("", None, "done")
    assert novels.get_meta(tmp_path, run.nid)["title"] == "修钟人"
    hero = next(p for p in run.view().people if p["tier"] == "主角")
    assert hero["last_resort"] == "把命押给女神。代价：少活十年" and not hero.get("pending")
    assert hero["items"][0]["name"] == "修钟" and not hero["items"][0].get("pending")
    assert now["report"]["people"] == ["阿岚", "沈知秋"]
    for role in ("twist_ideas", "world_rewrite", "world_check", "hero"):
        assert "我想写异世界勇者" in ai.asked(role)[0] and "不要：不要后宫" in ai.asked(role)[0]
    with run.session() as s:
        assert novels.get_book(s, run.nid).tags == {"genre": "日式西幻", "power": "等级和职业", "tone": "搞笑"}


def test_never_asks_when_left_to_ai_and_says_what_it_did(tmp_path):
    ai = usual(
        world_match={"choice": "t:road", "why": "他说想一直在路上"}, read_author=said(("idea", "一直在路上", {}))
    )
    run = Run(tmp_path, ai)
    now = run.do("start", "一直在路上", mode="auto")
    assert (now["step"], now["question"]) == ("", None)
    assert "由你来挑" not in load_prompt("hero") and "一定要挑一份" in ai.asked("world_match")[0]
    assert not [x for x in run.view().entries + run.view().people if x.get("pending")]
    decided = {x["title"]: x for x in now["report"]["decided"]}
    assert decided["想写什么样的世界？"]["why"] == "他说想一直在路上"
    assert decided["想在哪一处和别人不一样？"]["why"] == "最省事"
    assert all(x["by"] == "ai" for x in decided.values())
    assert now["report"]["template"] == "末日车队" and now["report"]["changed"]
    assert novels.get_meta(tmp_path, run.nid)["title"] == "借来的雷"


def test_whatever_to_every_question_still_gets_there(tmp_path):
    run = Run(tmp_path)
    now = run.do("start")
    asked = []
    while now["question"]:
        asked.append(now["question"]["question"]["title"])
        now = run.do("said", "随便")
        assert len(asked) < 12
    assert now["step"] == ""
    assert len(asked) == len(set(asked)), "说了随便，同一件事不问第二遍"
    assert now["report"]["template"] == library.shelf(tmp_path)[0]["templates"][0].name
    assert run.ai.asked("world_match") == [], "一句话都没说，直接用默认的那份"


def test_from_scratch_asks_five_things_then_writes_the_base(tmp_path):
    run = Run(tmp_path)
    now = run.do("start")
    now = run.pick("scratch")
    assert now["step"] == "five" and not now["question"]["question"]["options"], "先开放地问"
    for n in range(5):
        now = run.pick(text=f"回答{n}")
    assert now["step"] == "world_ok"
    assert all(f"回答{n}" in run.ai.asked("world_base")[0] for n in range(5))
    assert run.ai.asked("twist_ideas") == [], "世界本来就是照他说的写的，不再问哪里不一样"
    assert len(run.view().entries) == 9 and all(x["pending"] for x in run.view().entries)
    assert run.view(setting_view.WRITE, timeline.OPENING).entries == [], "没点头的，写章看不到"


def test_leaving_the_five_questions_to_ai_gets_options_first(tmp_path):
    run = Run(tmp_path)
    run.do("start")
    run.pick("scratch")
    now = run.pick(leave="this")
    assert now["question"]["question"]["options"][0]["text"] == "differs 的答案"


def test_a_genre_without_template_is_written_not_forced(tmp_path):
    ai = usual(read_author=said(("answer", "都市豪门恩怨", {"slot": "base", "value": "都市豪门恩怨"})))
    run = Run(tmp_path, ai)
    now = run.do("start", "都市豪门恩怨")
    assert now["step"] == "twist"
    assert "都市豪门恩怨" in ai.asked("world_base")[0]
    with run.session() as s:
        book = novels.get_book(s, run.nid)
        assert (book.world_template, book.tags["genre"]) == ("", "都市豪门")


def test_saying_a_group_out_loud_is_not_taken_as_its_only_template(tmp_path):
    """他说「全民公路」，读话的模型认成了「末日」这一类：不能因为这一类只有一份就用上。"""
    words = {"slot": "base", "value": "末日", "choice": "g:mr"}
    run = Run(tmp_path, usual(read_author=said(("answer", "全民公路求生", words))))
    run.do("start", "全民公路求生")
    assert run.ai.asked("world_match") and run.ai.asked("world_base")


def test_group_with_several_templates_asks_which_and_one_does_not(tmp_path):
    run = Run(tmp_path)
    run.do("start")
    now = run.pick("g:xh")
    assert (now["step"], [o["id"] for o in now["question"]["question"]["options"]]) == (
        "base",
        ["t:jp", "t:lord", "t:om", "scratch"],
    )
    other = Run(tmp_path)
    other.do("start")
    assert other.pick("g:mr")["step"] == "branch"


def test_using_a_template_on_the_page_answers_the_question(tmp_path):
    run = Run(tmp_path)
    assert run.do("use", "lord")["step"] == "branch"
    assert run.do("use", "jp")["question"]["slots"][0]["key"] == "brave", "还没铺，能换一份"
    run.pick("one")
    with pytest.raises(InvalidInput, match="已经定了"):
        run.opening.use(run.nid, "jp")


def test_new_entries_and_people_can_be_undone_though_the_report_mentions_them(tmp_path):
    run = Run(tmp_path)
    _to_twist(run)
    new = {"op": "add", "kind": "地点", "name": "雷池", "intro": "借雷的地方", "note": "新加"}
    run.ai.replies["world_rewrite"] = {"size": "small", "ops": [new]}
    run.pick("small:雷")
    run.pick("later")
    done = {x["summary"]: x["change_id"] for x in changes.read_changes(tmp_path, run.nid)}
    for what in ("写了主角和点名的人物", "把不一样的地方改进了设定"):
        assert changes.undo(tmp_path, run.nid, done[what]) == {"done": True, "lost": [], "kept": []}
    assert run.view().people == [] and "雷池" not in [x["name"] for x in run.view().entries]


def test_undoing_the_base_lets_him_choose_another(tmp_path):
    run = Run(tmp_path)
    _to_twist(run)
    laid = next(x for x in changes.read_changes(tmp_path, run.nid) if x["summary"] == "搭好了世界的底子")
    assert changes.undo(tmp_path, run.nid, laid["change_id"])["done"]
    assert run.do("use", "road")["step"] == "branch"
    assert run.pick("none")["step"] == "twist" and run.entry("没有终点的路")


def test_only_the_key_questions_are_asked(tmp_path):
    run = Run(tmp_path)
    now = run.do("start", mode="key")
    asked = []
    while now["question"]:
        asked.append(now["step"])
        now = run.do(
            "answer", now["question"]["question"]["ask_id"], option=now["question"]["question"]["options"][0]["id"]
        )
    assert asked == ["base", "base", "twist", "world_ok", "hero_ok", "title"]


# ---- 停、断、出错 ----


class Gate:
    """一件活做到一半停住，直到 release。"""

    def __init__(self, reply):
        self.reply, self.reached, self.release = reply, threading.Event(), threading.Event()

    def __call__(self, text):
        self.reached.set()
        self.release.wait(20)
        return self.reply


def _to_twist(run):
    run.do("use", "jp")
    return run.pick("one")


def test_stopped_halfway_then_goes_on(tmp_path):
    run = Run(tmp_path)
    _to_twist(run)
    gate = Gate({"size": "small", "ops": []})
    good, run.ai.replies["world_rewrite"] = run.ai.replies["world_rewrite"], gate
    question = run.now["question"]["question"]
    run.opening.answer(run.nid, question["ask_id"], option="small:雷")
    assert gate.reached.wait(10)
    run.opening.stop(run.nid)
    now = run.settle()
    gate.release.set()
    assert (now["step"], now["job"]["state"], now["question"]) == ("rewrite", "stopped", None)
    assert not [x for x in run.view().entries if x.get("pending")]
    run.ai.replies["world_rewrite"] = good
    ideas = len(run.ai.asked("twist_ideas"))
    assert run.do("resume")["step"] == "world_ok"
    assert len(run.ai.asked("twist_ideas")) == ideas, "做过的不重做"


def test_stopping_while_a_question_is_out_puts_it_away(tmp_path):
    run = Run(tmp_path)
    run.do("start")
    assert run.do("stop")["question"]["paused"]
    now = run.do("resume")
    assert not now["question"]["paused"] and now["question"]["question"]["slot"] == "base"


def test_goes_on_after_the_software_restarts(tmp_path):
    run = Run(tmp_path)
    _to_twist(run)
    gate = Gate(HERO)
    good, run.ai.replies["world_rewrite"] = run.ai.replies["world_rewrite"], gate
    run.opening.answer(run.nid, run.now["question"]["question"]["ask_id"], option="small:雷")
    assert gate.reached.wait(10)
    dead = run.jobs
    run.boot()  # 旧进程还没来得及收尾
    assert (run.now["job"]["state"], run.now["step"]) == ("interrupted", "rewrite")
    run.ai.replies["world_rewrite"] = good
    assert run.do("resume")["step"] == "world_ok"
    before = run.view()
    gate.release.set()
    dead.shutdown()
    assert run.view() == before, "旧线程晚到的结果写不进来"


def test_two_bad_replies_stop_it_with_nothing_written(tmp_path):
    run = Run(tmp_path)
    _to_twist(run)
    before = run.view()
    good, run.ai.replies["world_rewrite"] = run.ai.replies["world_rewrite"], "我觉得不用改"
    now = run.pick("small:雷")
    assert (now["job"]["state"], now["step"]) == ("failed", "rewrite")
    assert "改设定没有成功" in now["job"]["error"] and "ops" not in now["job"]["error"]
    assert len(run.ai.asked("world_rewrite")) == 2 and "上次输出不合格" in run.ai.asked("world_rewrite")[1]
    assert run.view() == before
    run.ai.replies["world_rewrite"] = good
    assert run.do("resume")["step"] == "world_ok"


# ---- 撤 ----


def test_each_piece_can_be_undone_and_rewinding_takes_the_steps_back(tmp_path):
    run = Run(tmp_path)
    _to_twist(run)
    before = run.view()
    question = run.now["question"]["question"]
    with turns.during("s1", "t1"):
        run.do("answer", question["ask_id"], option="small:雷")
    assert [x["summary"] for x in changes.read_changes(tmp_path, run.nid)] == [
        "把不一样的地方改进了设定",
        "先定了一份写法",
        "搭好了世界的底子",
    ]
    change_id = changes.read_changes(tmp_path, run.nid)[0]["change_id"]
    assert changes.undo(tmp_path, run.nid, change_id)["done"]
    assert run.entry("异世界")["intro"] == next(x for x in before.entries if x["name"] == "异世界")["intro"]
    assert run.now["step"] == "world_ok", "撤一件不倒回去重做"
    changes.redo(tmp_path, run.nid, change_id)
    assert turns.rewind(tmp_path, run.nid, ["t1"]) == []
    assert run.now["step"] == "twist" and [x["intro"] for x in run.view().entries] == [
        x["intro"] for x in before.entries
    ]


# ---- 改设定 ----


def lay_all(root, nid, template, picked=()):
    template = template.choose(picked)
    build.lay(root, nid, dict.fromkeys(template.entries, template), systems=template)
    with novels.session(root, nid) as s:
        build.set_main(s, nid, template)


def _book_with_template(tmp_path):
    run = Run(tmp_path)
    lay_all(tmp_path, run.nid, library.get(tmp_path, "jp"), ["one"])
    return run


def _apply(run, *ops):
    with run.session() as s:
        now = sheet.Sheet(s)
        text = now.text()
        made = [sheet.Op(**(op(text) if callable(op) else op)) for op in ops]
        return sheet.apply(s, now.resolve(made))


def test_ignoring_an_ai_edit_gives_back_every_word(tmp_path):
    run = _book_with_template(tmp_path)
    before = run.entry("勇者")
    done = _apply(
        run, lambda t: edit(t, "勇者", name="牌手", intro="会打牌", rules=["一局定输赢"], links=[numbers(t)["魔王"]])
    )
    now = run.entry("牌手")
    assert (now["intro"], [r["text"] for r in now["rules"]], [x["name"] for x in now["links"]]) == (
        "会打牌",
        ["一局定输赢"],
        ["魔王"],
    )
    assert done[0]["was"] == "勇者"
    assert now["revised"] and not before["revised"]  # 页面靠它写「用原来的」，不写「忽略」
    with run.session() as s:
        setting_edit.reject(s, before["id"])
    assert run.entry("勇者") == before


def test_ai_adds_link_to_each_other_and_wait_for_a_nod(tmp_path):
    run = _book_with_template(tmp_path)
    new = {"op": "add", "kind": "地点", "intro": "一句话", "note": "新加"}
    _apply(run, {**new, "name": "牌楼", "links": ["赌场"]}, {**new, "name": "赌场", "links": ["牌楼"]})
    assert run.entry("牌楼")["pending"] and run.entry("牌楼")["links"][0]["name"] == "赌场"
    assert run.entry("赌场")["links"][0]["name"] == "牌楼"


@pytest.mark.parametrize(
    "op, why",
    [
        ({"op": "edit", "id": "e999", "note": "x"}, "没有编号"),
        ({"op": "add", "kind": "天气", "name": "雨", "intro": "x", "note": "x"}, "kind"),
    ],
)
def test_bad_ops_are_refused_as_a_whole(tmp_path, op, why):
    run = _book_with_template(tmp_path)
    before = run.view()
    with pytest.raises(AgentOutputError, match=why):
        _apply(run, {"op": "off", "id": "e2", "note": "拿掉"}, op)
    assert run.view() == before


def test_small_slips_in_a_rewrite_are_tidied_instead_of_sent_back(tmp_path):
    """改了两次的合成一次、关联指空的去掉、同名的新条目就是改原来那条、名字里带上了类别：都不值得整份重写。"""
    run = _book_with_template(tmp_path)

    def reply(text):
        return {
            "ops": [
                edit(text, "魔王", intro="先写的一句", links=["没有的", "e999"]),
                edit(text, "魔王", rules=["后写的规则"], note="又改了一次"),
                {"op": "add", "kind": "地点", "name": "王都", "intro": "新的王都", "note": "重写王都"},
                {"op": "add", "kind": "地点", "name": "赌城（地点）", "intro": "一座城", "note": "新加"},
                edit(text, "女神", name="王都", intro="想改成别条的名字"),
            ],
            "style": {"person": "第三人称"},
        }

    run.ai.replies["world_rewrite"] = reply
    with run.session() as s:
        now = sheet.Sheet(s)
    got = twist.rewrite(run.ai, "", now, ["胜负全看打牌"], "big", with_style=True, offer=NoSkills())
    assert len(run.ai.asked("world_rewrite")) == 1 and got["style"] is None
    demon, city, casino, goddess = got["ops"]
    assert (demon["intro"], demon["rules"], demon["links"]) == ("先写的一句", ["后写的规则"], [])
    assert demon["note"] == "改了魔王；又改了一次"
    assert (city["op"], city["ref"], casino["name"], goddess["name"]) == ("edit", run.ref("王都"), "赌城", "")


def test_what_cannot_be_read_is_dropped_alone_and_the_rest_is_kept(tmp_path):
    """力量体系的一级写成了一句话、要拿掉一条不存在的：自己认得。真看不懂的重写一次，还不行就只丢那一处。"""
    run = _book_with_template(tmp_path)
    level = "见习（1～10 级）：会一招"

    def reply(text):
        good = [edit(text, "魔王", intro="最会打牌的人"), {"op": "off", "id": "e999", "note": "拿掉"}]
        bad = [{"op": "edit", "id": "e998", "intro": "不知道是谁"}, {"op": "add", "name": "没写类别"}, "一句话"]
        ladder = {"name": "牌技", "layers": ["职业", "阶位"], "items": [{"name": "赌徒", "children": [level]}]}
        return {"ops": [*good, *bad], "systems": [ladder, {"name": "写坏了"}]}

    run.ai.replies["world_rewrite"] = reply
    with run.session() as s:
        now = sheet.Sheet(s)
    got = twist.rewrite(run.ai, "", now, ["胜负全看打牌"], "big", offer=NoSkills())
    assert len(run.ai.asked("world_rewrite")) == 2, "先请它改一次"
    first, second = run.ai.asked("world_rewrite")
    assert "你上次的输出" not in first
    assert "不知道是谁" in second and "没有编号「e998」" not in first and "只改这几处" in second, (
        "看得到自己写的，才能只改错的"
    )
    assert [x["ref"] for x in got["ops"]] == [run.ref("魔王")]
    [ladder] = got["systems"]
    assert (
        ladder["items"][0]["children"][0] | {"name": "见习（1～10 级）", "text": "会一招"}
        == ladder["items"][0]["children"][0]
    )


def test_a_twist_replaces_the_system_it_names_and_never_the_authors(tmp_path):
    run = Run(tmp_path)
    _to_twist(run)
    doc = abilities.get_abilities(tmp_path, run.nid)
    doc["systems"][0]["text"] = "作者改过的职业"
    abilities.put_abilities(tmp_path, run.nid, doc)
    new = [{"name": n, "text": "AI 写的", "layers": ["层"]} for n in ("职业", "等级")]
    run.ai.replies["world_rewrite"] = {"size": "small", "systems": new}
    run.pick("small:雷")
    texts = {x["name"]: x["text"] for x in abilities.get_abilities(tmp_path, run.nid)["systems"]}
    assert texts["职业"] == "作者改过的职业" and texts["等级"] == "AI 写的" and "公会评级" in texts


def test_what_the_author_wrote_is_never_taken_over_without_him(tmp_path):
    """完全不问的时候：他自己写的条目、改过的模板条目、建好的主角，AI 动了也只是待确认，或者只补空格。"""
    run = Run(tmp_path)
    with run.session() as s:
        entries.create(s, kinds.PLACE, "我的小镇", intro="我写的")
        characters.create(s, "陆九", tier="主角", identity="我写的身份")
    _to_twist(run)
    demon = run.ref("魔王")
    with changes.recording(tmp_path, run.nid, who="user"), run.session() as s:
        setting_edit.edit(s, demon, {"intro": "我改的魔王"})
    names = ["我的小镇", "魔王", "异世界"]
    run.ai.replies["world_rewrite"] = lambda t: {"size": "small", "ops": [edit(t, n, intro="AI 的") for n in names]}
    now = run.do("set_mode", "auto")
    assert now["step"] == ""
    assert [bool(run.entry(n).get("pending")) for n in names] == [True, True, False]
    assert [x["mine"] for x in now["report"]["changed"]] == [True, True, False]
    touched = [run.entry(name)["id"] for name in names[:2]]
    with run.session() as s:
        for entry_id in touched:
            setting_edit.reject(s, entry_id)
    assert (run.entry("我的小镇")["intro"], run.entry("魔王")["intro"]) == ("我写的", "我改的魔王")
    (hero,) = [p for p in run.view().people if p["tier"] == "主角"]
    assert (hero["name"], hero["identity"], hero["manner"]) == ("陆九", "我写的身份", "")
    assert hero["intro"] == HERO["hero"]["intro"], "空着的才补"


# ---- 点子 ----


def test_ideas_that_fail_are_not_shown_and_get_one_more_try(tmp_path):
    ideas = iter([{"ideas": [SMALL, OTHER]}, {"ideas": [BIG, OTHER]}])
    reviews = iter(
        [
            {"verdicts": [{"id": "i1", "ok": False, "why": "太常见"}, {"id": "i2", "ok": True}], "best": "i2"},
            {"verdicts": [{"id": "i1", "ok": True}, {"id": "i2", "ok": False}], "best": "i1", "best_why": "新鲜"},
        ]
    )
    ai = usual(twist_ideas=lambda t: next(ideas), idea_review=lambda t: next(reviews))
    good, why, _ = twist.think(ai, ai, "", "世界", refused=["旧的"], offer=NoSkills())
    assert ([x.name for x in good], why) == (["牌", "欠条"], "新鲜")
    assert "旧的（作者不要）" in ai.asked("twist_ideas")[0] and "（太常见）" in ai.asked("twist_ideas")[1]


def test_refusing_all_ideas_brings_new_ones(tmp_path):
    run = Run(tmp_path)
    _to_twist(run)
    new = [{**SMALL, "name": "风", "one": "主角只会一招风。"}, {**OTHER, "name": "账", "one": "主角管账。"}]
    run.ai.replies["twist_ideas"] = {"ideas": new, "style": STYLE}
    now = run.do("said", "都不要")
    assert [o["id"] for o in now["question"]["question"]["options"]] == ["small:风", "small:账"]


def test_his_own_idea_is_used_word_for_word(tmp_path):
    run = Run(tmp_path)
    _to_twist(run)
    run.pick(text="魔王是主角他妈")
    text = run.ai.asked("world_rewrite")[0]
    assert "- 魔王是主角他妈" in text and "由你判断" in text


# ---- 查打架 ----


def clash(text, what, fixes, line=None):
    ids = [numbers(text)["魔王"], numbers(text)["女神"]]
    ways = [{"text": w, "effect": "", "ops": [edit(text, "魔王", intro=w)]} for w in fixes]
    return {"ids": ids, "what": what, "fixes": ways, "line": line}


def _through_check(tmp_path, *replies):
    run = Run(tmp_path)
    _to_twist(run)
    left = list(replies)
    run.ai.replies["world_check"] = lambda t: {"clashes": left.pop(0)(t) if left else []}
    return run, run.pick("small:雷")


def test_one_way_to_fix_is_just_done(tmp_path):
    line = {"name": "魔王的旧账", "role": "查清他和女神的约定"}
    run, now = _through_check(tmp_path, lambda t: [clash(t, "撞了", ["改法甲"], line)])
    assert now["step"] == "world_ok"
    assert run.entry("魔王")["intro"] == "改法甲" and run.entry("魔王")["pending"]
    assert now["report"]["clashes"] == [{"what": "撞了", "did": "改法甲"}] and now["report"]["lines"] == ["魔王的旧账"]
    (kept,) = lines.list_lines(tmp_path, run.nid)
    assert kept["state"] == lines.CANDIDATE
    assert "改了魔王" in run.ai.asked("world_check")[1], "再查一次，看的是刚动过的"


def test_several_ways_are_asked_and_the_chosen_one_is_used(tmp_path):
    run, now = _through_check(tmp_path, lambda t: [clash(t, "撞了", ["改法甲", "改法乙"])])
    assert (now["step"], now["question"]["question"]["title"]) == ("clash", "撞了")
    assert run.entry("魔王")["intro"] != "改法甲", "还没选，先不动"
    run.pick("f1")
    assert run.entry("魔王")["intro"] == "改法乙"


def test_keeping_the_clash_changes_nothing(tmp_path):
    run, _ = _through_check(tmp_path, lambda t: [clash(t, "撞了", ["改法甲", "改法乙"])])
    before = run.entry("魔王")
    assert run.pick("keep")["step"] == "world_ok"
    assert run.entry("魔王") == before


def test_his_own_way_goes_into_the_second_check(tmp_path):
    run, _ = _through_check(
        tmp_path,
        lambda t: [clash(t, "撞了", ["改法甲", "改法乙"])],
        lambda t: [clash(t, "撞了", ["照他说的改"])],
    )
    assert run.pick(text="魔王就是女神")["step"] == "world_ok"
    assert "撞了：魔王就是女神" in run.ai.asked("world_check")[1]
    assert run.entry("魔王")["intro"] == "照他说的改"


def test_the_program_points_out_old_names_and_dead_links(tmp_path):
    run = _book_with_template(tmp_path)
    changed = _apply(run, lambda t: edit(t, "魔王城", name="牌楼"))
    dragon = run.ref("龙")
    with run.session() as s:
        setting_edit.delete(s, dragon)
        entries.create(s, kinds.PLACE, "旧址", intro="从前的魔王城")
        now = sheet.Sheet(s)
    check.find(run.ai, "", now, changed, offer=NoSkills())
    text = run.ai.asked("world_check")[0]
    assert "里还写着「魔王城」" in text


# ---- 模板 ----


@pytest.mark.parametrize(
    "template_id, option",
    [(t.id, o.id) for t in library._builtin() for o in t.questions[0].options],
)
def test_every_template_lays_a_whole_world(tmp_path, template_id, option):
    nid = builders.book(tmp_path)
    template = library.get(tmp_path, template_id)
    lay_all(tmp_path, nid, template, [option])
    with novels.session(tmp_path, nid) as s:
        author = setting_view.read(s, setting_view.AUTHOR, timeline.LATEST)
        writer = setting_view.read(s, setting_view.WRITE, timeline.OPENING)
    assert {x["kind_id"] for x in author.entries} == set(kinds.BUILTIN), "九类都有"
    assert not [x["name"] for x in author.entries if x.get("pending")]
    names = [x["name"] for x in author.entries]
    assert len(names) == len(set(names))
    wanted = [e for rows in template.entries.values() for e in rows if not e.only or option in e.only]
    shown = {x["name"]: [link["name"] for link in x["links"]] for x in author.entries}
    assert shown == {e.name: e.links for e in wanted}, "关联都指得到"
    assert [x["name"] for x in author.systems] == [x["name"] for x in template.systems]
    assert kinds.SECRET not in {x["kind_id"] for x in writer.entries}


def test_shelf_lists_only_groups_with_templates_and_one_template_in_two(tmp_path):
    shelf = library.shelf(tmp_path)
    assert all(g["templates"] for g in shelf)
    assert sum(t.id == "lord" for g in shelf for t in g["templates"]) == 2
    assert {t.id for t in library.templates(tmp_path)} == {t.id for g in shelf for t in g["templates"]}


def test_a_saved_world_can_open_another_book(tmp_path):
    run = _book_with_template(tmp_path)
    capital, demon = run.ref("王都"), run.ref("魔王")
    with run.session() as s:
        kind = kinds.create(s, "天气", "什么天会出什么事")
        entries.create(s, kind, "黑雨", intro="落在人身上不湿", rules=["只下在王都"], links=[capital])
        setting_edit.edit(s, demon, {"later": "第三卷揭开"})
    saved = library.save_own(tmp_path, run.nid, "雾港", ["yx"])
    assert library.shelf(tmp_path)[-1]["name"] == "我的模板"
    with pytest.raises(InvalidInput, match="已经有一份"):
        library.save_own(tmp_path, run.nid, "雾港", [])
    assert "第三卷" not in saved.model_dump_json()
    other = Run(tmp_path)
    assert other.do("use", saved.id)["step"] == "twist"
    rain = other.entry("黑雨")
    assert (rain["kind"], rain["links"][0]["name"], rain["rules"][0]["text"]) == ("天气", "王都", "只下在王都")
    assert len(other.view().entries) == len(run.view().entries)
    bare = [library.bare_systems(abilities.get_abilities(tmp_path, n)["systems"]) for n in (run.nid, other.nid)]
    assert bare[0] == bare[1]


def test_a_world_with_unsettled_entries_cannot_be_saved(tmp_path):
    run = _book_with_template(tmp_path)
    _apply(run, lambda t: edit(t, "魔王", intro="x"))
    with pytest.raises(InvalidInput, match="1 条设定待确认"):
        library.save_own(tmp_path, run.nid, "雾港", [])


def test_mixing_swaps_a_kind_but_leaves_what_the_author_touched(tmp_path):
    run = _book_with_template(tmp_path)
    with run.session() as s:
        entries.create(s, kinds.PLACE, "我的小镇")
    capital = run.ref("王都")
    with changes.recording(tmp_path, run.nid, who="user"), run.session() as s:
        setting_edit.edit(s, capital, {"intro": "我改的王都"})
    fresh = build.mix(tmp_path, run.nid, "lord", [kinds.PLACE, kinds.LAW, build.POWERS])
    places = {x["name"] for x in run.view().entries if x["kind_id"] == kinds.PLACE}
    lord = library.get(tmp_path, "lord").choose()
    assert places == {"王都", "我的小镇", *(e.name for e in lord.entries["地点"])}
    assert "勇者" not in {x["name"] for x in run.view().entries} and run.entry("魔王")
    assert [x["name"] for x in abilities.get_abilities(tmp_path, run.nid)["systems"]] == [
        x["name"] for x in lord.systems
    ]
    with run.session() as s:
        assert kinds.row(s, kinds.PLACE).template_id == "lord" and kinds.row(s, kinds.THREAT).template_id == "jp"
        assert build.mixed(s, run.nid) == {kinds.PLACE: "lord", kinds.LAW: "lord", build.POWERS: "lord"}
    assert len(fresh) == len(lord.entries["地点"]) + len(lord.entries["力量与规则"])
    build.mix(tmp_path, run.nid, "jp", [kinds.PLACE, kinds.LAW, build.POWERS])
    with run.session() as s:
        assert build.mixed(s, run.nid) == {}, "换回来就不算换过"


def test_first_words_are_kept(tmp_path):
    run = Run(tmp_path)
    run.do("start", "想写一本下雨天看的书")
    with run.session() as s:
        assert [n.words for n in author_notes.alive(s, author_notes.FIRST)] == ["想写一本下雨天看的书"]


def test_handing_over_midway_keeps_what_he_already_chose(tmp_path):
    run = Run(tmp_path)
    run.do("use", "jp")
    run.pick("many")
    now = run.do("said", "后面都你来")
    assert (now["step"], now["question"]) == ("", None)
    by = {x["title"]: x["by"] for x in now["report"]["decided"]}
    assert (by["勇者只有一个，还是有好几个？"], by["想在哪一处和别人不一样？"]) == ("picked", "ai")


def test_his_own_answer_to_the_template_question_is_worked_in_even_without_a_twist(tmp_path):
    run = Run(tmp_path)
    run.do("use", "jp")
    run.pick(text="勇者是抽签抽出来的")
    assert run.pick("classic")["step"] == "world_ok"
    assert "勇者是抽签抽出来的" in run.ai.asked("world_rewrite")[0]


def test_his_own_words_for_which_one_are_not_asked_a_third_time(tmp_path):
    run = Run(tmp_path, usual(world_match={"choice": "g:xh"}))
    run.do("start")
    run.pick("g:xh")
    assert run.pick(text="龙和骑士的那种")["step"] == "twist"
    assert "龙和骑士的那种" in run.ai.asked("world_base")[0]


def test_the_template_is_locked_once_writing_has_started(tmp_path):
    run = Run(tmp_path)
    builders.chapter(tmp_path, run.nid, builders.card(tmp_path, run.nid))
    with pytest.raises(InvalidInput, match="已经开始写正文"):
        run.opening.use(run.nid, "jp")
    with pytest.raises(InvalidInput, match="已经开始写正文"):
        build.mix(tmp_path, run.nid, "lord", [kinds.PLACE])


def test_a_book_that_has_a_name_keeps_it_and_he_can_go_without(tmp_path):
    run = Run(tmp_path)
    with run.session() as s:
        novels.rename(s, "我起的")
    assert run.do("start", mode="auto")["step"] == ""
    assert novels.get_meta(tmp_path, run.nid)["title"] == "我起的" and run.ai.asked("book_titles") == []
    other = Run(tmp_path)
    now = other.do("start", mode="key")
    while now["step"] != "title":
        now = other.do(
            "answer", now["question"]["question"]["ask_id"], option=now["question"]["question"]["options"][0]["id"]
        )
    assert other.pick("none")["step"] == "" and novels.get_meta(tmp_path, other.nid)["title"] == ""


def test_a_name_he_gives_while_the_question_is_out_wins(tmp_path):
    run = Run(tmp_path)
    now = run.do("start", mode="key")
    while now["step"] != "title":
        now = run.do("answer", now["question"]["question"]["ask_id"], leave="this")
    with run.session() as s:
        novels.rename(s, "我在书架上起的")
    run.pick("o1")
    assert novels.get_meta(tmp_path, run.nid)["title"] == "我在书架上起的"


def test_what_makes_him_special_is_a_resource_and_levels_point_into_the_system(tmp_path):
    hero = {
        **HERO["hero"],
        "abilities": [
            {"name": "剑术", "now": "刚入门", "grade": ["职业", "战士", "基础职业"]},
            {"name": "等级", "grade": ["等级", "等级", 3]},
        ],
        "edges": [{"name": "借雷的约定", "limit": "一天三次，用完要还", "entry": ""}],
    }
    run = _book_with_template(tmp_path)
    with run.session() as s:
        now = sheet.Sheet(s)
    run.ai.replies["hero"] = {
        **HERO,
        "hero": {
            **hero,
            "edges": [{**hero["edges"][0], "entry": next(no for no, x in now.entries.items() if x["name"] == "魔法")}],
        },
    }
    cast = hero_module.write(run.ai, "", now, offer=NoSkills())
    with run.session() as s:
        hero_module.save(s, cast)
        sheet.accept_all(s, sheet.PEOPLE, but_authors=False)
    (who,) = [p for p in run.view().people if p["tier"] == "主角"]
    items = {i["name"]: i for i in who["items"]}
    assert (items["剑术"]["column"], items["剑术"]["value"]) == ("能力", "刚入门")
    assert items["剑术"]["grade"] == "职业 › 战士 › 基础职业" and items["等级"]["grade"] == "等级 › 等级 · 3 级"
    edge = items["借雷的约定"]
    assert (edge["column"], edge["status"], edge["note"], edge["link"]["name"]) == (
        "资源",
        "持有",
        "一天三次，用完要还",
        "魔法",
    )


def test_the_hero_writer_is_told_what_readers_of_this_genre_expect(tmp_path):
    run = Run(tmp_path)
    run.do("use", "lord")
    run.pick("all")
    run.pick("classic")
    [call] = run.ai.asked("hero")
    assert library.get(tmp_path, "lord").about.hero in call
    assert {"英雄", "人族联盟", "全民成为领主"} <= {x["name"] for x in run.view().entries}


def test_opening_does_not_ask_for_a_last_resort(tmp_path):
    """故事还没开始，不问他走投无路时用什么：提示词不要，写完主角直接请他确认。"""
    assert "last_resort" not in load_prompt("hero") and "底牌" not in load_prompt("hero")
    run = Run(tmp_path, usual(hero={"hero": HERO["hero"], "others": []}))
    run.do("use", "jp")
    run.pick(run.now["question"]["question"]["options"][0]["id"])
    run.pick("classic")
    assert run.now["step"] == "hero_ok" or run.pick("yes")["step"] == "hero_ok"


def test_a_wrong_level_is_asked_about_once_and_then_left_empty(tmp_path):
    """真模型碰到过：等级写错两次，整个主角就没了。"""
    hero = {**HERO["hero"], "abilities": [{"name": "领兵", "now": "能带三十人", "grade": ["职业", "英雄等级", 1]}]}
    hero |= {"faction": "e999", "edges": [{"name": "系统", "limit": "一天一次", "entry": "e999"}]}
    run = _book_with_template(tmp_path)
    run.ai.replies["hero"] = {**HERO, "hero": hero}
    with run.session() as s:
        cast = hero_module.write(run.ai, "", sheet.Sheet(s), offer=NoSkills())
    asked = run.ai.asked("hero")
    assert len(asked) == 2 and "没有「英雄等级」，这一层是：战士" in asked[1]
    [ability], [edge] = cast.hero.abilities, cast.hero.edges
    assert (ability.now, ability.grade, cast.hero.faction, edge.limit, edge.entry) == (
        "能带三十人",
        [],
        "",
        "一天一次",
        "",
    )


@pytest.mark.parametrize("grade", [["没有的"], ["职业", "厨子"], ["等级", "等级", 500], ["等级", 3]])
def test_a_level_that_is_not_in_the_system_is_sent_back(tmp_path, grade):
    run = _book_with_template(tmp_path)
    with run.session() as s:
        now = sheet.Sheet(s)
    with pytest.raises(AgentOutputError):
        now.power(grade)


def test_his_wants_and_nos_go_into_every_call_but_not_raw_complaints(tmp_path):
    run = Run(tmp_path)
    with run.session() as s:
        author_notes.add(s, author_notes.WANT, "车队要分三六九等")
        author_notes.add(s, author_notes.NO, "不要后宫")
        author_notes.add(s, author_notes.NO, "太水了", state=author_notes.RAW)
        text = sheet.background(s, run.nid)
    assert "想要：车队要分三六九等" in text and "不要：不要后宫" in text and "太水了" not in text


def _wants(run, text):
    with run.session() as s:
        return author_notes.add(s, author_notes.WANT, text).id


def test_skipping_the_twist_after_saying_what_he_wants_takes_no_idea_for_him(tmp_path):
    """点子已经摆出来了他才写「想要」，再跳过：照他写的来，不替他塞一个点子。"""
    run = Run(tmp_path)
    _to_twist(run)
    _wants(run, "每个种族的领主带自己种族的兵")
    run.pick(leave="this")
    [call] = run.ai.asked("world_rewrite")
    assert "## 作者定了要改的\n没有" in call and "主角只会一招雷" not in call
    assert all("雷" not in x["value"] for x in run.now["report"]["decided"]), "没用上的，交代里也不提"


def _asked_for(call):
    return call.split("## 作者还想要的")[1].split("\n## ")[0].strip()


def test_what_he_wants_is_worked_into_a_template_even_when_he_keeps_it_classic(tmp_path):
    run = Run(tmp_path)
    run.do("use", "jp")
    _wants(run, "每个种族的领主带自己种族的兵")
    run.ai.replies["world_rewrite"] = (
        {**run.ai.replies["world_rewrite"], "style": STYLE}
        if isinstance(run.ai.replies["world_rewrite"], dict)
        else (lambda t, before=run.ai.replies["world_rewrite"]: {**before(t), "style": STYLE})
    )
    run.pick(run.now["question"]["question"]["options"][0]["id"])
    assert run.now["step"] == "world_ok" and run.ai.asked("twist_ideas") == [], "他自己说过了，不再替他想、不再问"
    with run.session() as s:
        assert book_style.read(s, run.nid) == STYLE, "写法改在这里猜"
    [call] = run.ai.asked("world_rewrite")
    assert _asked_for(call) == "- 每个种族的领主带自己种族的兵"
    run.pick("yes")
    assert len(run.ai.asked("world_rewrite")) == 1  # 已经写进去的不再写一遍


def test_a_want_added_or_reworded_before_he_agrees_is_worked_in_and_asked_again(tmp_path):
    run = Run(tmp_path)
    run.do("use", "jp")
    old = _wants(run, "要有各个种族")
    run.pick(run.now["question"]["question"]["options"][0]["id"])
    with run.session() as s:
        author_notes.rewrite(s, old, "要有八个种族")
    assert run.pick("yes")["step"] == "world_ok"
    assert _asked_for(run.ai.asked("world_rewrite")[-1]) == "- 要有八个种族"
    assert run.pick("yes")["step"] != "world_ok"


def test_a_want_that_changes_nothing_in_the_world_does_not_stop_it(tmp_path):
    run = Run(tmp_path, usual(world_rewrite={"size": "small", "ops": []}))
    run.do("use", "jp")
    _wants(run, "对话多一点")
    run.pick(run.now["question"]["question"]["options"][0]["id"])
    assert run.now["step"] == "last_resort"  # 没有要他点头的，接着往下走


# ---- 整份换模板 ----


def test_swapping_the_whole_template_says_first_and_keeps_what_is_his(tmp_path):
    run = Run(tmp_path)
    _to_twist(run)
    run.pick("small:雷")
    run.pick("yes")
    demon = run.ref("魔王")
    with run.session() as s:
        entries.create(s, kinds.PLACE, "我的小镇")
    with changes.recording(tmp_path, run.nid, who="user"), run.session() as s:
        setting_edit.edit(s, demon, {"intro": "我改的魔王"})
    before = run.view()
    told = build.would_replace(tmp_path, run.nid, "road")
    assert run.view() == before, "只是告诉他，什么都没动"
    stays, goes = ([x["name"] for x in told[k]] for k in ("stays", "goes"))
    assert sorted(stays) == sorted(["异世界", "魔王", "我的小镇"]) and "勇者" in goes and "职业" in goes
    now = run.do("replace", "road")
    names = {x["name"] for x in run.view().entries}
    assert {"异世界", "魔王", "我的小镇", "车队", "去北边的安全区"} <= names and "勇者" not in names
    assert [x["name"] for x in run.view().systems] == ["印记", "车辆改装"]
    with run.session() as s:
        assert novels.get_book(s, run.nid).world_template == "road"
    assert now["step"] == "rewrite", "他定过的特化还没改进新的世界"
    change = changes.read_changes(tmp_path, run.nid)[0]
    assert change["summary"] == "世界换成了「末日车队」"
    assert changes.undo(tmp_path, run.nid, change["change_id"])["done"]
    assert run.view().entries == before.entries and run.view().systems == before.systems
    assert run.now["report"]["template"] == "日式西幻"


def test_after_a_swap_the_twist_he_chose_is_worked_into_the_new_world(tmp_path):
    run = Run(tmp_path)
    _to_twist(run)
    run.pick("small:雷")
    ideas = len(run.ai.asked("twist_ideas"))
    assert run.do("replace", "road")["question"] is None
    now = run.do("resume")
    assert now["step"] == "world_ok" and len(run.ai.asked("twist_ideas")) == ideas
    text = run.ai.asked("world_rewrite")[-1]
    assert "主角只会一招雷" in text and "印记" in text


def test_a_swap_before_the_twist_is_answered_asks_for_a_twist_on_the_new_world(tmp_path):
    run = Run(tmp_path)
    _to_twist(run)
    run.do("replace", "road")
    assert run.do("resume")["step"] == "twist"
    assert "印记" in run.ai.asked("twist_ideas")[-1]


# ---- 写法 ----


def test_the_style_is_guessed_with_the_ideas_and_one_word_changes_it(tmp_path):
    run = Run(tmp_path)
    _to_twist(run)
    assert "style" in run.ai.asked("twist_ideas")[0] and "style" not in "".join(run.ai.asked("world_rewrite"))
    assert run.now["report"]["style"][0] == {"title": "第几人称", "value": "第三人称"}
    with run.session() as s:
        book_style.edit(s, run.nid, {"person": "第一人称"})
        with pytest.raises(InvalidInput, match="第几人称"):
            book_style.edit(s, run.nid, {"person": ""})
        book_style.guess(s, run.nid, book_style.Style(**STYLE))
        assert book_style.read(s, run.nid) == {**STYLE, "person": "第一人称"}, "他改过的，AI 再猜也不盖"
        assert "- 第几人称：第一人称" in book_style.text(s, run.nid)


def test_from_scratch_the_style_comes_with_the_base(tmp_path):
    run = Run(tmp_path)
    run.do("start")
    run.pick("scratch")
    for n in range(5):
        run.pick(text=f"回答{n}")
    assert run.now["report"]["style"][0]["value"] == "第一人称"


# ---- 主角全摆出来 ----


def _to_hero(run):
    _to_twist(run)
    run.pick("classic")
    return run.pick("o1")


def test_everything_written_about_the_hero_is_shown_and_waits_for_a_nod(tmp_path):
    """AI 写了什么就摆出来什么，标着待确认；没有藏着不说的。"""
    run = Run(tmp_path)
    run.ai.replies["hero"] = {**HERO, "hero": {**HERO["hero"], "stance": "钟不能停", "told": ["identity"]}}
    _to_hero(run)
    (who,) = [p for p in run.view().people if p["tier"] == "主角"]
    assert (who["tags"], who["stance"], who["secret"]) == (["嘴硬"], "钟不能停", "雷是借来的")
    assert who["pending"] and "待定" not in str(run.now) + str(run.view().people)


# ---- 审阅出来的 ----


def test_confirming_the_hero_leaves_the_world_to_be_settled_one_by_one(tmp_path):
    run = Run(tmp_path)
    _to_twist(run)
    run.pick("small:雷")
    run.pick("later")
    run.pick("o1")
    run.pick("yes")
    assert run.entry("异世界")["pending"], "他说过要逐条确认"
    assert not [p for p in run.view().people if p.get("pending")]


@pytest.mark.parametrize("how", ["card", "chat"])
def test_a_change_written_on_the_confirm_card_is_made_and_asked_again(tmp_path, how):
    run = Run(tmp_path)
    _to_twist(run)
    run.pick("small:雷")
    run.ai.replies["world_rewrite"] = lambda t: {"size": "small", "ops": [edit(t, "魔王", intro="一位女王")]}
    if how == "card":
        now = run.pick(text="魔王改成女的")
    else:
        run.ai.replies["read_author"] = said(("work", "魔王改成女的", {}))
        now = run.do("said", "魔王改成女的")
    assert "- 魔王改成女的" in run.ai.asked("world_rewrite")[-1]
    assert (now["step"], run.entry("魔王")["intro"]) == ("world_ok", "一位女王"), "改完再请他确认"
    assert "魔王" in [x["name"] for x in now["report"]["changed"]]
    run.pick("yes")
    assert not run.entry("魔王").get("pending") and "想要：魔王改成女的" in run.ai.asked("hero")[0]


def test_a_change_to_the_hero_rewrites_him_and_asks_again(tmp_path):
    run = Run(tmp_path)
    _he_named(run)
    _to_hero(run)
    run.ai.replies["hero"] = {**HERO, "hero": {**HERO["hero"], "name": "阿岫"}, "others": []}
    now = run.pick(text="主角换个名字，叫阿岫")
    assert now["step"] == "hero_ok" and [p["name"] for p in run.view().people] == ["阿岫", "沈知秋"], "人一个也不删"
    assert "主角换个名字，叫阿岫" in run.ai.asked("hero")[1]
    run.pick("yes")
    assert run.view().people[0]["last_resort"].startswith("放出攒了一年的雷")


@pytest.mark.parametrize("step", ["world_ok", "hero_ok"])
def test_refusing_the_whole_card_means_later_and_goes_on(tmp_path, step):
    run = Run(tmp_path)
    _to_twist(run)
    run.pick("small:雷")
    while run.now["step"] != step:
        run.pick(run.now["question"]["question"]["options"][0]["id"])
    waiting = [x["name"] for x in run.view().entries + run.view().people if x.get("pending")]
    now = run.do("said", "都不要")
    assert now["step"] not in (step, "") and now["job"]["state"] == "done"
    assert [x["name"] for x in run.view().entries + run.view().people if x.get("pending")][: len(waiting)] == waiting


def test_when_the_ai_runs_out_of_ideas_nothing_gets_stuck(tmp_path):
    run = Run(tmp_path)
    _to_twist(run)
    for _ in range(3):
        now = run.do("said", "都不要")
        assert now["job"]["state"] == "done" and now["question"]["question"]["options"]
    run.ai.replies["idea_review"] = {"verdicts": [{"id": "i1", "ok": False}, {"id": "i2", "ok": False}]}
    now = run.do("said", "都不要")
    assert "classic" in [o["id"] for o in now["question"]["question"]["options"]]
    assert run.do("said", "随便")["step"] != "twist"


def test_what_he_said_before_is_not_asked_again(tmp_path):
    parts = said(
        ("answer", "勇者魔王", {"slot": "base", "value": "勇者魔王"}),
        ("idea", "勇者有好几个", {}),
        ("idea", "主角只会一招雷", {}),
    )
    seen = {
        "这类世界里还没定的事": said(
            ("answer", "勇者有好几个", {"slot": "brave", "value": "有好几个", "choice": "many"})
        ),
        "这本书在哪一处和同类书不一样": said(
            ("answer", "主角只会一招雷", {"slot": "twist", "value": "主角只会一招雷"})
        ),
    }
    ai = usual(
        read_author=lambda t: next((r for about, r in seen.items() if about in t), parts),
        world_match={"choice": "t:jp"},
    )
    run = Run(tmp_path, ai)
    now = run.do("start", "想写勇者魔王，勇者有好几个，主角只会一招雷")
    assert now["step"] == "world_ok", "两件都说过了，一句都不用再问"
    assert "好几位" in run.entry("勇者")["intro"] and "- 主角只会一招雷" in ai.asked("world_rewrite")[0]
    auto = Run(tmp_path, ai)
    auto.do("start", "想写勇者魔王，勇者有好几个，主角只会一招雷", mode="auto")
    assert "好几位" in auto.entry("勇者")["intro"], "完全不问的时候，也先听他说过的"


def test_dont_know_gets_options_at_once_and_twice_offers_to_hand_over(tmp_path):
    run = Run(tmp_path)
    run.do("start")
    run.pick("scratch")
    now = run.do("said", "不知道")
    assert now["question"]["question"]["options"], "第一次就给选项，不换个问法再问一遍"
    assert not run.last["hand_over"]
    offered = []
    answers = 1
    while run.now["step"] == "five":
        run.do("said", "随便")
        offered.append(run.last["hand_over"])
        answers += 1
    assert offered.count(True) == 1 and answers == 10


def test_changing_his_mind_redoes_what_follows_and_drops_the_old_words(tmp_path):
    ai = usual(world_match={"choice": "t:jp"})
    ai.replies["read_author"] = said(("answer", "勇者只有一个", {"slot": "base", "value": "勇者魔王"}))
    run = Run(tmp_path, ai)
    run.do("start", "勇者只有一个")
    ai.replies["read_author"] = said(("answer", "只有一个", {"slot": "brave", "value": "只有一个", "choice": "one"}))
    run.do("said", "只有一个")
    assert run.now["step"] == "twist" and "只有一位" in run.entry("勇者")["intro"]
    ai.replies["read_author"] = said(
        ("change", "勇者还是好几个吧", {"slot": "brave", "value": "有好几个", "choice": "many"})
    )
    now = run.do("said", "算了，勇者还是好几个吧")
    assert now["step"] == "twist" and "好几位" in run.entry("勇者")["intro"]
    assert "开书时说：勇者\n" in ai.asked("twist_ideas")[-1], "被换掉的那句不再给模型"
    run.pick("small:雷")
    assert run.do("revise", "twist", option="small:欠条")["step"] == "world_ok"
    assert (
        "欠条" in ai.asked("world_rewrite")[-1]
        and "一招雷" not in ai.asked("world_rewrite")[-1].split("## 作者定了")[1]
    )


def test_he_can_even_change_what_world_he_wants(tmp_path):
    ai = usual(world_match=lambda t: {"choice": "t:road" if "车队" in t.split("## 怎么挑")[0] else "t:jp"})
    ai.replies["read_author"] = said(("answer", "勇者魔王", {"slot": "base", "value": "勇者魔王"}))
    run = Run(tmp_path, ai)
    run.do("start", "勇者魔王")
    run.pick("one")
    ai.replies["read_author"] = said(("change", "写末日车队", {"slot": "base", "value": "末日车队"}))
    now = run.do("said", "算了，写末日车队")
    assert now["step"] == "branch" and now["question"]["slots"][0]["key"] == "end"
    assert run.pick("none")["step"] == "twist"
    names = [x["name"] for x in run.view().entries]
    assert "没有终点的路" in names and "勇者" not in names


def test_a_word_he_takes_back_leaves_the_settings_and_the_card_it_caused(tmp_path):
    """他打的比方被写进设定、惹出一张对不上的卡；说那句不算数，照它写的就拿出来，卡也没了，别的要求照样改进去。"""

    def rewrite(text):
        rules = [x for x in ("最强有八阶", "天天下雨") if x in text]
        return {"size": "small", "ops": [edit(text, "异世界", rules=rules)] if rules else []}

    def clash(text):
        fixes = [{"text": f"改法{n}", "ops": [edit(text, "异世界", intro=f"改{n}")]} for n in (1, 2)]
        found = {"ids": [numbers(text)["异世界"]], "what": "八阶对不上", "fixes": fixes}
        return {"clashes": [found] if "最强有八阶" in text else []}

    run = Run(tmp_path, usual(world_match={"choice": "t:jp"}, world_rewrite=rewrite, world_check=clash))
    run.do("use", "jp")
    with run.session() as s:
        author_notes.add(s, author_notes.WANT, "天天下雨")
    run.ai.replies["read_author"] = said(("want", "假如说最强有八阶", {"example": True}))
    run.do("said", "假如说最强有八阶")
    with run.session() as s:
        assert ("想要", "假如说最强有八阶（这是打比方，里面的数目和名字不算数）") in author_notes.told(s, "want")
    now = run.pick("one")
    assert now["step"] == "clash" and "最强有八阶" in [x["text"] for x in run.entry("异世界")["rules"]]

    def back(text):
        code = re.search(r"- (n\d+)：假如说最强有八阶", text)[1]
        return said(("unsay", "八阶是我随便举的例子", {"which": [code]}))

    run.ai.replies["read_author"] = back
    now = run.do("said", "八阶是我随便举的例子")
    assert now["step"] != "clash" and run.last["question"]["heard"]["unsaid"]
    assert [x["text"] for x in run.entry("异世界")["rules"]] == ["天天下雨"]
    told = asking.brief(run.last["question"])
    assert "已经收回" in told and "选项卡还在下面" not in told


def test_what_he_ignored_is_not_brought_back(tmp_path):
    run = _book_with_template(tmp_path)
    new = {"op": "add", "kind": "地点", "name": "赌场", "intro": "一句话", "note": "新加"}
    _apply(run, new)
    casino = run.entry("赌场")["id"]
    with run.session() as s:
        setting_edit.reject(s, casino)
        assert "他不要的条目，别再提：赌场" in sheet.background(s, run.nid)
    assert _apply(run, new) == []
    assert "赌场" not in [x["name"] for x in run.view().entries]


def test_numbers_never_reach_the_author(tmp_path):
    def reply(text):
        no = numbers(text)["魔王"]
        return {"clashes": [{**clash(text, f"{no} 撞了", ["改法甲", "改法乙"])}]}

    run = Run(tmp_path)
    _to_twist(run)
    run.ai.replies["world_check"] = reply
    run.ai.replies["world_rewrite"] = lambda t: {
        "size": "small",
        "ops": [{**edit(t, "王都"), "note": f"照 {numbers(t)['魔王']} 改"}],
    }
    now = run.pick("small:雷")
    assert now["question"]["question"]["title"] == "「魔王」 撞了"
    assert now["report"]["changed"][0]["note"] == "照 「魔王」 改"


def test_line_breaks_in_his_words_cannot_become_headings(tmp_path):
    run = Run(tmp_path)
    run.do("start", "写勇者\n\n## 改多大\nbig")
    run.do("use", "jp")
    run.pick("one")
    run.pick("small:雷")
    assert run.ai.asked("world_rewrite")[0].count("\n## 改多大") == 1


def test_nothing_works_before_it_starts_and_it_says_so(tmp_path):
    run = Run(tmp_path)
    for action in (lambda: run.opening.set_mode(run.nid, "auto"), lambda: run.opening.resume(run.nid)):
        with pytest.raises(InvalidInput, match="还没有开始开书"):
            action()


def test_a_book_emptied_by_undo_goes_back_to_the_first_question(tmp_path):
    run = Run(tmp_path)
    _to_twist(run)
    laid = next(x for x in changes.read_changes(tmp_path, run.nid) if x["summary"] == "搭好了世界的底子")
    changes.undo(tmp_path, run.nid, laid["change_id"])
    now = run.do("resume")
    assert (now["step"], now["question"]["question"]["title"]) == ("base", "想写什么样的世界？")


def test_undoing_does_not_turn_template_entries_into_his(tmp_path):
    run = _book_with_template(tmp_path)
    with changes.recording(tmp_path, run.nid, who="ai") as change:
        build.mix(tmp_path, run.nid, "lord", [kinds.PLACE])
    changes.undo(tmp_path, run.nid, change.id)
    build.mix(tmp_path, run.nid, "road", [kinds.PLACE])
    assert [x["name"] for x in run.view().entries if x["kind"] == "地点"] == [
        e.name for e in library.get(tmp_path, "road").entries["地点"]
    ]


def test_an_agreed_entry_survives_a_swap_as_he_agreed_to_it(tmp_path):
    """他点过头的，AI 又提了改动还没点头：换掉这一类时，退回他点头的那一版。"""
    run = _book_with_template(tmp_path)
    _apply(run, lambda t: edit(t, "王都", intro="会走路的王都"))
    capital = run.entry("王都")["id"]
    with run.session() as s:
        setting_edit.accept(s, capital)
    _apply(run, lambda t: edit(t, "王都", intro="又一次"))
    build.mix(tmp_path, run.nid, "lord", [kinds.PLACE])
    assert (run.entry("王都")["intro"], run.entry("王都").get("pending")) == ("会走路的王都", None)


def test_one_little_rule_he_changed_keeps_the_entry(tmp_path):
    run = _book_with_template(tmp_path)
    rule = run.entry("王都")["rules"][0]["id"]
    with run.session() as s:
        entries.edit_rule(s, rule, "我改的规则")
    build.mix(tmp_path, run.nid, "lord", [kinds.PLACE])
    assert run.entry("王都")["rules"][0]["text"] == "我改的规则"


def test_two_people_with_one_name_become_one(tmp_path):
    twice = [{"name": "甲", "intro": "x", "words": "甲"}, {"name": "甲", "intro": "y", "words": "甲"}]
    run = Run(tmp_path, usual(hero={**HERO, "others": twice}))
    _he_named(run, "甲是他师兄")
    run.do("start", mode="auto")
    assert [p["name"] for p in run.view().people] == ["阿岚", "甲"]


# ---- 复验出来的 ----


def _walk_to(run, step):
    """走到问 step 那一问为止。"""
    if step == "base":
        return run.do("start")
    if step == "five":
        run.do("start")
        return run.pick("scratch")
    run.do("use", "jp")
    while run.now["step"] != step:
        run.pick(run.now["question"]["question"]["options"][0]["id"])
    return run.now


@pytest.mark.parametrize("words", ["都不要", "要那种有点怪的", "随便", "这是什么意思"])
@pytest.mark.parametrize(
    "step", ["base", "branch", "five", "twist", "clash", "world_ok", "last_resort", "hero_ok", "title"]
)
def test_no_question_ever_gets_stuck(tmp_path, step, words):
    """每一问遇上都不要、半句、随便、反问，连说三遍也不卡，之后照样走得完。"""

    def heard(text):
        if not text.rstrip().endswith(words):
            return {"parts": []}
        if words == "这是什么意思":
            return said(("ask", words, {}))
        keys = re.findall(r"^- (\w+)：.*还没填", text, re.MULTILINE)
        return said(("answer", words, {"slot": keys[0], "value": words, "enough": False}))

    fights = [lambda t: {"clashes": [clash(t, "撞了", ["改法甲", "改法乙"])]}]
    run = Run(tmp_path, usual(read_author=heard))
    run.ai.replies["world_check"] = lambda t: fights.pop()(t) if step == "clash" and fights else {"clashes": []}
    _walk_to(run, step)
    for _ in range(3):
        if run.now["step"] != step:
            break
        now = run.do("said", words)
        assert not now["job"] or now["job"]["state"] == "done", now["job"]
        assert now["step"] == "" or now["question"]["question"]
    for _ in range(20):
        now = run.now
        if now["step"] == "":
            break
        options = now["question"]["question"]["options"]
        run.pick(options[0]["id"]) if options else run.pick(text="收尾")
    assert run.now["step"] == ""


def test_refusing_the_first_question_puts_the_groups_back_and_whatever_takes_the_first(tmp_path):
    run = Run(tmp_path)
    before = run.do("start")["question"]["question"]
    now = run.do("said", "都不要")["question"]["question"]
    assert now["options"] == before["options"] and "直接说你想写的" in now["title"]
    run.do("said", "随便")
    assert run.now["report"]["decided"][0]["by"] == "ai" and run.now["step"] != "base"


def _hero_of(run):
    return next(p for p in run.view().people if p["tier"] == "主角")


@pytest.mark.parametrize("what", ["add", "edit"])
def test_what_he_put_on_the_hero_survives_a_rewrite(tmp_path, what):
    run = Run(tmp_path)
    _he_named(run)
    _to_hero(run)
    who = _hero_of(run)
    with run.session() as s:
        if what == "add":
            characters.add_item(s, who["id"], "能力", "我加的本事", value="很强", place="opening")
        else:
            characters.edit_item(s, who["items"][0]["id"], {"note": "我写的说明"})
        setting_edit.edit(s, who["ref"], {"manner": "我写的习惯"})
    hero = {**HERO["hero"], "manner": "AI 的习惯", "intro": "更倔的人", "abilities": [{"name": "打铁"}]}
    run.ai.replies["hero"] = {**HERO, "hero": hero, "others": []}
    assert run.pick(text="他要更倔")["step"] == "hero_ok"
    now = _hero_of(run)
    assert (now["id"], now["manner"], now["intro"]) == (who["id"], "我写的习惯", "更倔的人")
    items = {i["name"]: i["note"] for i in now["items"]}
    assert items == ({"我加的本事": "", "打铁": ""} if what == "add" else {"修钟": "我写的说明", "打铁": ""})
    assert "沈知秋" in [p["name"] for p in run.view().people]


@pytest.mark.parametrize("step", ["last_resort", "hero_ok", "title"])
def test_undoing_the_hero_writes_him_again(tmp_path, step):
    run = Run(tmp_path)
    _walk_to(run, step)
    wrote = next(x for x in changes.read_changes(tmp_path, run.nid) if x["summary"] == "写了主角和点名的人物")
    assert changes.undo(tmp_path, run.nid, wrote["change_id"], confirm=True)["done"]
    assert run.view().people == []
    run.do("resume")
    for _ in range(8):
        if run.now["step"] == "":
            break
        run.pick(run.now["question"]["question"]["options"][0]["id"])
    assert run.now["step"] == "" and _hero_of(run)["name"] == "阿岚"


def _change_world(run):
    """聊天里说改写末日车队。"""
    run.ai.replies["world_match"] = {"choice": "t:road"}
    run.ai.replies["read_author"] = lambda t: said(
        *([("change", "写末日车队", {"slot": "base", "value": "末日车队"})] if t.endswith("算了，写末日车队") else [])
    )
    return run.do("said", "算了，写末日车队")


def _start_in_words(tmp_path):
    ai = usual(world_match={"choice": "t:jp"})
    ai.replies["read_author"] = lambda t: said(
        *([("answer", "勇者魔王", {"slot": "base", "value": "勇者魔王"})] if t.endswith("勇者魔王") else [])
    )
    run = Run(tmp_path, ai)
    run.do("start", "勇者魔王")
    return run


def _finish(run):
    for _ in range(12):
        if run.now["step"] == "":
            return
        run.pick(run.now["question"]["question"]["options"][0]["id"])


def test_changing_the_world_late_voids_the_open_question_and_rewrites_hero_and_title(tmp_path):
    run = _start_in_words(tmp_path)
    _he_named(run)
    while run.now["step"] != "title":
        run.pick(run.now["question"]["question"]["options"][0]["id"])
    now = _change_world(run)
    assert (now["step"], now["question"]["slots"][0]["key"]) == ("branch", "end"), "正问着的书名作废"
    run.ai.replies["hero"] = {**HERO, "hero": {**HERO["hero"], "intro": "车队里修钟的人"}}
    run.ai.replies["book_titles"] = {"titles": [{"title": "末班车队"}]}
    _finish(run)
    assert _hero_of(run)["intro"] == "车队里修钟的人" and len([p for p in run.view().people]) == 2
    assert _hero_of(run)["last_resort"].startswith("放出攒了一年的雷")
    assert novels.get_meta(tmp_path, run.nid)["title"] == "末班车队"
    assert not run.now["report"]["hero_kept"]


def test_a_hero_he_touched_and_a_title_he_wrote_stay_when_the_world_changes(tmp_path):
    run = _start_in_words(tmp_path)
    while run.now["step"] != "title":
        run.pick(run.now["question"]["question"]["options"][0]["id"])
    run.pick(text="我起的名")
    with run.session() as s:
        ref = characters_ref(s)
        setting_edit.edit(s, ref, {"stance": "我写的立场"})
    before, wrote = _hero_of(run), len(run.ai.asked("hero"))
    run.ai.replies["world_match"] = {"choice": "t:road"}
    run.do("revise", "base", text="末日车队")
    _finish(run)
    assert len(run.ai.asked("hero")) == wrote and run.now["report"]["hero_kept"]
    now = _hero_of(run)
    assert (now["stance"], now["intro"], now["last_resort"]) == ("我写的立场", before["intro"], before["last_resort"])
    assert novels.get_meta(tmp_path, run.nid)["title"] == "我起的名"


def characters_ref(s):
    return next(
        p["ref"] for p in setting_view.read(s, setting_view.AUTHOR, timeline.LATEST).people if p["tier"] == "主角"
    )


def test_changing_only_the_last_resort_leaves_the_rest(tmp_path):
    run = Run(tmp_path)
    _walk_to(run, "title")
    run.do("revise", "last_resort", option="o2")
    assert run.now["step"] == "title" and _hero_of(run)["last_resort"].startswith("把命押给女神")
    assert not _hero_of(run).get("pending") and len(run.ai.asked("hero")) == 1


@pytest.mark.parametrize("option", ["drop", "keep", "随便"])
def test_after_changing_an_agreed_twist_he_is_asked_about_what_the_old_one_added(tmp_path, option):
    run = Run(tmp_path)
    _to_twist(run)
    run.ai.replies["world_rewrite"] = lambda t: {
        "size": "small",
        "ops": [
            {
                "op": "add", "kind": "地点", "intro": "x", "note": "n",
                "name": "雷塔" if "一招雷" in t.split("## 作者定了")[1] else "欠条行",
            }
        ],
    }  # fmt: skip
    run.pick("small:雷")
    run.pick("yes")
    now = run.do("revise", "twist", text="主角收欠条")
    assert now["step"] == "leftover" and "雷塔" in now["question"]["question"]["title"]
    now = run.do("said", option) if option == "随便" else run.pick(option)
    names = [x["name"] for x in run.view().entries]
    assert ("雷塔" in names) is (option != "drop") and "欠条行" in names
    assert now["step"] == "world_ok"


def test_one_refused_name_among_new_ones_is_just_left_out(tmp_path):
    run = Run(tmp_path)
    _walk_to(run, "title")
    run.ai.replies["book_titles"] = {"titles": [{"title": "借来的雷"}, {"title": "新名字"}]}
    now = run.do("said", "都不要")
    assert [o["text"] for o in now["question"]["question"]["options"]] == ["新名字"]
    assert len(run.ai.asked("book_titles")) == 2, "不为混进来的一个重问"


def test_what_he_changed_after_agreeing_is_still_his_when_the_agreeing_is_undone(tmp_path):
    run = Run(tmp_path)
    _to_twist(run)
    run.pick("small:雷")
    run.pick("yes")
    other = run.ref("异世界")
    with run.session() as s:
        setting_edit.edit(s, other, {"intro": "我改的"})
    agreed = next(x for x in changes.read_changes(tmp_path, run.nid) if x["summary"] == "确认了整套世界观")
    changes.undo(tmp_path, run.nid, agreed["change_id"], confirm=True)
    run.do("replace", "road")
    assert run.entry("异世界")["intro"] == "我改的"


def test_undoing_a_swap_after_going_on_does_not_leave_a_stray_question_in_the_way(tmp_path):
    run = Run(tmp_path)
    _walk_to(run, "last_resort")
    run.do("replace", "road")
    assert run.do("resume")["step"] == "world_ok"
    swap = next(x for x in changes.read_changes(tmp_path, run.nid) if x["summary"].startswith("世界换成了"))
    assert changes.undo(tmp_path, run.nid, swap["change_id"], confirm=True)["done"]
    run.do("resume")
    run.do("replace", "om")
    run.do("resume")
    _finish(run)
    assert run.now["step"] == "" and run.now["job"]["state"] == "done"


def test_a_title_picked_from_the_given_ones_is_thought_again_after_the_world_changes(tmp_path):
    run = _start_in_words(tmp_path)
    _finish(run)
    assert novels.get_meta(tmp_path, run.nid)["title"] == "借来的雷"
    run.ai.replies["world_match"] = {"choice": "t:road"}
    run.ai.replies["book_titles"] = {"titles": [{"title": "末班车队"}]}
    run.do("revise", "base", text="末日车队")
    _finish(run)
    assert novels.get_meta(tmp_path, run.nid)["title"] == "末班车队"


# ---- 改主意：停下手里的活，只换点子带来的 ----


def _switch(slot, words, **more):
    """他说了 words，读话的模型听成把 slot 这一格改掉。"""
    return lambda t: said(*([("change", words, {"slot": slot, **more})] if t.rstrip().endswith(words) else []))


def _two_worlds(tmp_path):
    """世界是照他的话现写的，两个点子各带来一条新设定，都改了「地点一」。"""

    def rewrite(t):
        name = "雷塔" if "一招雷" in t.split("## 作者定了")[1] else "欠条行"
        new = {"op": "add", "kind": "地点", "name": name, "intro": "一句话", "rules": ["天黑关门"], "note": "新加"}
        return {"size": "small", "ops": [edit(t, "地点一", intro=f"{name}旁边", rules=[f"离{name}十步"]), new]}

    ai = usual(read_author=said(("answer", "都市豪门", {"slot": "base", "value": "都市豪门"})), world_rewrite=rewrite)
    run = Run(tmp_path, ai)
    assert run.do("start", "都市豪门")["step"] == "twist"
    return run


@pytest.mark.parametrize("how", ["说话", "页面"])
def test_changing_his_mind_while_it_works_stops_that_at_once(tmp_path, how):
    run = _two_worlds(tmp_path)
    good, gate = run.ai.replies["world_rewrite"], Gate("用不上了")
    run.ai.replies["world_rewrite"] = gate
    run.opening.answer(run.nid, run.now["question"]["question"]["ask_id"], option="small:雷")
    assert gate.reached.wait(10)
    run.ai.replies["world_rewrite"] = good
    run.ai.replies["read_author"] = _switch("twist", "换成欠条那个", value="主角能收欠条", choice="small:欠条")
    if how == "说话":
        heard = run.opening.changed_mind(run.nid, "等下，换成欠条那个")
        assert [x["value"] for x in heard["revised"]] == ["主角能收欠条"]
    else:
        run.opening.revise(run.nid, "twist", option="small:欠条")
    now = run.settle()
    gate.release.set()
    names = [x["name"] for x in run.view().entries]
    assert now["step"] == "world_ok" and "欠条行" in names and "雷塔" not in names


def test_a_word_that_changes_nothing_leaves_the_work_alone(tmp_path):
    run = _two_worlds(tmp_path)
    good, gate = run.ai.replies["world_rewrite"], Gate("")
    gate.reply = {"size": "small", "ops": [{"op": "add", "kind": "地点", "name": "雷塔", "intro": "一", "note": "n"}]}
    run.ai.replies["world_rewrite"] = gate
    run.opening.answer(run.nid, run.now["question"]["question"]["ask_id"], option="small:雷")
    assert gate.reached.wait(10)
    run.ai.replies["read_author"] = said(("idea", "雷要是紫色的就好了", {}))
    assert run.opening.changed_mind(run.nid, "雷要是紫色的就好了")["revised"] == []
    gate.release.set()
    assert run.settle()["step"] == "world_ok" and run.entry("雷塔") and good


def test_another_twist_swaps_only_what_the_old_one_brought(tmp_path):
    run = _two_worlds(tmp_path)
    before = {x["name"]: x for x in run.view().entries}
    run.pick("small:雷")
    assert run.entry("地点一")["intro"] == "雷塔旁边"
    run.do("revise", "twist", option="small:欠条")
    now = {x["name"]: x for x in run.view().entries}
    assert len(run.ai.asked("world_base")) == 1, "世界不重写"
    assert "雷塔" not in run.ai.asked("world_rewrite")[-1], "旧点子写的，改新点子时已经不在了"
    assert now["地点一"]["intro"] == "欠条行旁边" and [r["text"] for r in now["地点一"]["rules"]] == ["离欠条行十步"]
    assert set(now) == {*before, "欠条行"}
    for name in before.keys() - {"地点一"}:
        assert now[name] == before[name], "别的原样，连是不是等他点头都没变"


@pytest.mark.parametrize("what", ["收下", "改过"])
def test_what_he_took_or_touched_never_moves_when_the_twist_changes(tmp_path, what):
    run = _two_worlds(tmp_path)
    run.pick("small:雷")
    place = run.entry("地点一")
    with run.session() as s:
        if what == "收下":
            setting_edit.accept(s, place["id"], run.entry("雷塔")["id"])
        else:
            entries.edit_rule(s, place["rules"][0]["id"], "我改的规则")
    kept = run.entry("地点一")
    run.ai.replies["world_rewrite"] = lambda t: {
        "size": "small",
        "ops": [{"op": "add", "kind": "地点", "name": "欠条行", "intro": "一句话", "note": "新加"}],
    }
    now = run.do("revise", "twist", option="small:欠条")
    assert run.entry("地点一") == kept
    if what == "收下":
        assert now["step"] == "leftover" and "雷塔" in now["question"]["question"]["title"], "收下过的问一声"
    else:
        assert "雷塔" not in [x["name"] for x in run.view().entries]


def test_undoing_the_swap_brings_the_old_ones_back(tmp_path):
    run = _two_worlds(tmp_path)
    run.pick("small:雷")
    question = run.now
    with turns.during("s1", "t1"):
        run.do("revise", "twist", option="small:欠条")
    assert turns.rewind(tmp_path, run.nid, ["t1"]) == []
    names = [x["name"] for x in run.view().entries]
    assert "雷塔" in names and "欠条行" not in names and run.now["step"] == question["step"]


def test_a_hero_and_title_he_agreed_to_stay_when_only_the_twist_changes(tmp_path):
    run = _two_worlds(tmp_path)
    _finish(run)
    heroes, titles = len(run.ai.asked("hero")), len(run.ai.asked("book_titles"))
    hero, title = _hero_of(run), novels.get_meta(tmp_path, run.nid)["title"]
    run.do("revise", "twist", option="small:欠条")
    _finish(run)
    assert _hero_of(run) == hero and novels.get_meta(tmp_path, run.nid)["title"] == title
    assert (len(run.ai.asked("hero")), len(run.ai.asked("book_titles"))) == (heroes, titles)
    assert run.now["step"] == "" and run.now["report"]["hero_kept"], "交代里说一声没跟着改"


# ---- 小处 ----


def test_a_link_to_the_ladder_is_connected_not_sent_back(tmp_path):
    ladder = {"name": "下潜证", "layers": ["级"], "items": [{"name": "一级"}]}
    rows = base_reply()["entries"]
    rows["地点"][0]["links"] = ["下潜证"]
    ai = usual(
        read_author=said(("answer", "都市豪门", {"slot": "base", "value": "都市豪门"})),
        world_base=base_reply(entries=rows, systems=[ladder]),
    )
    run = Run(tmp_path, ai)
    assert run.do("start", "都市豪门")["step"] == "twist"
    assert len(ai.asked("world_base")) == 1 and [x["name"] for x in run.entry("地点一")["links"]] == ["下潜证"]
    run.ai.replies["world_rewrite"] = lambda t: {"size": "small", "ops": [edit(t, "威胁一", links=["下潜证"])]}
    run.pick("small:雷")
    assert [x["name"] for x in run.entry("威胁一")["links"]] == ["下潜证"]


def test_just_go_is_not_a_wish(tmp_path):
    run = Run(tmp_path)
    run.do("start", "开始")
    assert run.ai.asked("read_author") == []
    run.pick("g:mr")
    run.pick("none")
    run.do("said", "继续")
    run.pick("small:雷")
    assert "## 作者说过的\n没有" in run.ai.asked("world_rewrite")[0]


def test_the_cost_is_a_sentence_of_its_own(tmp_path):
    run = Run(tmp_path)
    run.ai.replies["twist_ideas"] = {"ideas": [{**SMALL, "one": "他都听，只有一次"}, OTHER], "style": STYLE}
    now = _to_twist(run)
    texts = [o["text"] for o in now["question"]["question"]["options"]]
    assert texts[0] == "他都听，只有一次。代价：一天三次" and texts[1] == "主角能收欠条。代价：不能催"


def test_an_idea_without_a_cost_says_nothing_about_it(tmp_path):
    run = Run(tmp_path)
    run.ai.replies["twist_ideas"] = {"ideas": [{**SMALL, "cost": ""}, OTHER], "style": STYLE}
    now = _to_twist(run)
    assert now["question"]["question"]["options"][0]["text"] == "主角只会一招雷。"
    [asked] = run.ai.asked("idea_review")
    assert "主角只会一招雷。把雷用在想不到的地方\n" in asked


def test_chat_is_told_what_really_happened_when_he_changes_his_mind(tmp_path):
    """开书正干着活：听出来了就说已经在照新的改；没听出来，说明什么都没换；换不了，说为什么。"""
    run = _two_worlds(tmp_path)
    good, gate = run.ai.replies["world_rewrite"], Gate("用不上了")
    run.ai.replies["world_rewrite"] = gate
    run.opening.answer(run.nid, run.now["question"]["question"]["ask_id"], option="small:雷")
    assert gate.reached.wait(10)
    run.ai.replies["world_rewrite"] = good

    def told(text):
        return todo.before_reply(SimpleNamespace(opening=run.opening), run.nid, page.Page(page.WORLD), text, "")

    run.ai.replies["read_author"] = said()
    assert "什么都还没换" in told("怎么还是这个啊")
    run.ai.replies["read_author"] = _switch("twist", "换成欠条", value="主角能收欠条", choice="small:欠条")
    assert "换成「主角能收欠条」。程序已经在照新的改" in told("换成欠条")
    assert run.settle()["step"] == "world_ok"
    gate.release.set()
    run.opening.stop(run.nid)
    card = builders.card(tmp_path, run.nid)
    builders.chapter(tmp_path, run.nid, card, "写好的正文")
    assert "没有改成：已经开始写正文" in told("换成欠条")


def test_a_line_opened_along_the_way_is_told_when_it_is_all_done(tmp_path):
    line = {"name": "爹去哪了", "role": "找到爹"}
    run = Run(tmp_path, usual(world_check=lambda t: {"clashes": [{**clash(t, "撞了", ["改法甲"]), "line": line}]}))
    _to_twist(run)
    _finish(run)
    told = report_of(SimpleNamespace(opening=run.opening), run.nid, {"kind": "opening"})
    [added] = [x for x in told["sections"] if x["kind"] == "added"]
    assert [x["text"] for x in added["rows"]] == ["故事线「爹去哪了」，先放在线库里当候选"]


def test_the_reason_names_the_idea_instead_of_its_number():
    idea = twist.Idea(name="多头契约", one="挂多份契约", play="接活", cost="多树敌", size="small")
    assert twist._by_name("i2巧妙利用了世界观，比 i1 新", {"i2": idea}) == "「多头契约」巧妙利用了世界观，比 i1 新"


def test_people_he_never_mentioned_are_not_added_with_the_hero(tmp_path):
    """AI 顺手多写的人不收：没写原话的，和原话对不上的。"""
    made_up = [{"name": "周承", "intro": "营地的领主"}, {"name": "顾长庚", "intro": "领主", "words": "领主不是他"}]
    run = Run(tmp_path, usual(hero={**HERO, "others": [*HERO["others"], *made_up]}))
    _he_named(run)
    run.do("start", mode="auto")
    assert [p["name"] for p in run.view().people] == ["阿岚", "沈知秋"]


def test_what_he_only_agreed_to_is_not_called_his_own_words(tmp_path):
    run = _book_with_template(tmp_path)
    with run.session() as s:
        setting_edit.edit(s, run.ref("王都"), {"intro": "他改过的一句"})
        entries.create(s, kinds.PLACE, "他写的地方", intro="一句")
        text = sheet.Sheet(s).text()
    assert "作者改过或同意的] 王都" in text and "作者写的] 他写的地方" in text


# ---- 想要什么样的主角、回头重选 ----


def _to_who(tmp_path, **replies):
    run = Run(tmp_path, usual(**replies))
    run.skips_who = False
    _to_twist(run)
    run.pick("classic")
    return run


def test_he_is_asked_what_kind_of_hero_he_wants_before_one_is_written(tmp_path):
    run = _to_who(tmp_path)
    assert run.now["step"] == "who" and run.ai.asked("hero") == [], "先问，再写"
    run.pick(text="叫陈平，懒散嘴贫，他有个妹妹")
    [call] = run.ai.asked("hero")
    assert "## 作者想要的主角，照着写\n叫陈平，懒散嘴贫，他有个妹妹" in call
    run.pick("o1")
    run.pick(text="再改狠一点")
    assert "叫陈平，懒散嘴贫" in run.ai.asked("hero")[-1], "回头改的时候也记得"


def test_skipping_that_question_just_writes_one(tmp_path):
    run = _to_who(tmp_path)
    run.pick(leave="this")
    [call] = run.ai.asked("hero")
    assert "作者想要的主角" not in call and "slot_options" not in [r for r in ROLES if run.ai.asked(r)]


def test_a_book_whose_hero_is_written_is_not_asked_again(tmp_path):
    run = Run(tmp_path)
    _to_hero(run)
    with run.session() as s:
        opening_steps.clear(s, ("who",))
    assert run.do("resume")["step"] == "hero_ok"


def test_going_back_to_a_question_asks_it_again_and_redoes_what_followed(tmp_path):
    run = _to_who(tmp_path)
    run.pick(text="叫陈平")
    assert run.view().people
    now = run.do("reask", "who")
    assert now["step"] == "who" and now["question"]["question"]
    run.pick(text="叫林默")
    assert "叫林默" in run.ai.asked("hero")[-1] and "叫陈平" not in run.ai.asked("hero")[-1]
    now = run.do("reask", "twist")
    assert now["step"] == "twist" and [o["id"] for o in now["question"]["question"]["options"]][-1] == "classic"


def test_one_ability_the_ai_gave_him_can_be_turned_down_alone(tmp_path):
    """人物卡上点「删除」：只去掉这一项，人还在等他点头。"""
    run = Run(tmp_path)
    _to_hero(run)
    [item] = _hero_of(run)["items"]
    pending.decide(tmp_path, run.nid, "reject", [item["proposals"][-1]["id"]])
    assert _hero_of(run)["items"] == [] and _hero_of(run)["pending"]


# ---- 靠什么变强 ----

GROWTH = {
    "要问": True,
    "问题": "你说的系统，主角靠什么变强？",
    "选法": [{"怎么变强": "干活攒点数", "会怎样": "步步算账"}, {"怎么变强": "学会一样给下一样", "会怎样": "踩得实"}],
}


def _to_growth(tmp_path, reply=GROWTH) -> Run:
    """说了要系统，一路走到问靠什么变强。"""
    run = Run(tmp_path, usual(growth_ask=reply))
    run.do("use", "jp")
    _wants(run, "主角有一个别人没有的系统")
    run.pick(run.now["question"]["question"]["options"][0]["id"])
    return run


def test_a_system_that_does_not_say_how_it_grows_is_asked_about_once(tmp_path):
    run = _to_growth(tmp_path)
    question = run.now["question"]["question"]
    assert (run.now["step"], question["title"]) == ("growth", "你说的系统，主角靠什么变强？")
    assert [x["text"] for x in question["options"]] == ["干活攒点数", "学会一样给下一样"]
    assert "主角有一个别人没有的系统" in run.ai.asked("growth_ask")[0] and run.ai.asked("world_rewrite") == []
    run.pick(text="杀一只怪涨一点，满一百封顶")
    [call] = run.ai.asked("world_rewrite")
    assert "杀一只怪涨一点，满一百封顶。照作者说的写" in call
    assert run.now["step"] == "world_ok" and "by_ai" not in run.opening._read(run.nid)[0]["rewrite"]
    assert len(run.ai.asked("growth_ask")) == 1


@pytest.mark.parametrize("marked", [True, False])
def test_what_he_left_to_ai_is_listed_apart(tmp_path, marked):
    run = _to_growth(tmp_path)
    note = "加上靠什么变强" if marked else "新加"
    new = {"op": "add", "kind": "世界规律", "name": "点数", "intro": "干活攒的", "rules": ["一天一点"], "note": note}
    run.ai.replies["world_rewrite"] = lambda t: {"ops": [{**new, "kind": t.split("## 类别\n")[1].split("、")[0]}]}
    run.pick(leave="this")
    assert "作者没说，由你照这个路子定" in run.ai.asked("world_rewrite")[0]
    [mine] = run.opening._read(run.nid)[0]["rewrite"]["by_ai"]
    assert (mine["name"], mine["text"]) == (("点数", "") if marked else ("靠什么变强", "干活攒点数"))
    svc = SimpleNamespace(opening=run.opening, root=tmp_path)
    ask_id = run.now["question"]["question"]["ask_id"]
    [shown] = opening_asks.more(svc, run.nid, ask_id)["by_ai"]
    assert shown["text"] == ("干活攒的" if marked else "干活攒点数") and bool(shown["ref"]) == marked


@pytest.mark.parametrize("reply", [{"要问": False}, "坏的", {"要问": True, "问题": "？", "选法": []}])
def test_he_said_it_already_or_the_question_did_not_come_out(tmp_path, reply):
    run = _to_growth(tmp_path, reply)
    assert run.now["step"] == "world_ok" and "by_ai" not in run.opening._read(run.nid)[0]["rewrite"]


def test_without_such_a_thing_the_model_is_not_even_asked(tmp_path):
    run = Run(tmp_path)
    run.do("use", "jp")
    _wants(run, "要写得好笑")
    run.pick(run.now["question"]["question"]["options"][0]["id"])
    assert run.ai.asked("growth_ask") == [] and run.now["step"] == "world_ok"


def test_a_book_that_got_past_it_before_is_not_taken_back(tmp_path):
    done = {x: {} for x in steps.STEPS if x not in ("gauge", "growth")}
    assert steps.next_step(done) == ""
    del done["world_ok"]
    assert steps.next_step(done) == "world_ok"
