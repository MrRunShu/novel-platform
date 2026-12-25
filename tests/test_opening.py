"""新开书：从「我想写……」走到「写第一张故事卡？」，模板能铺，改设定、查打架守规矩，停了、断了接得上。模型一律是假的。"""

import json
import re
import threading

import builders
import pytest
from conftest import FakeChat
from pydantic import Field

from novel_platform.errors import AgentOutputError, InvalidInput
from novel_platform.jobs import Jobs
from novel_platform.llm.client import load_prompt
from novel_platform.storage import (
    abilities,
    author_notes,
    changes,
    characters,
    entries,
    kinds,
    lines,
    novels,
    setting_edit,
    setting_view,
    timeline,
    turns,
)
from novel_platform.world import build, check, library, sheet, twist
from novel_platform.world import hero as hero_module
from novel_platform.world.opening import Opening

ROLES = (
    "read_author", "world_match", "slot_options", "world_base", "twist_ideas", "idea_review", "world_rewrite",
    "world_check", "hero", "book_titles", "blend_plan",
)  # fmt: skip
SMALL = {"name": "雷", "one": "主角只会一招雷。", "play": "把雷用在想不到的地方", "cost": "一天三次", "size": "small"}
OTHER = {"name": "欠条", "one": "主角能收欠条。", "play": "人人欠他", "cost": "不能催", "size": "small"}
BIG = {"name": "牌", "one": "胜负全看打牌。", "play": "拿牌打魔王", "cost": "输了要赔命", "size": "big"}
HERO = {
    "hero": {
        "name": "阿岚", "intro": "只会一招雷、却总被叫去修钟的冒险者", "tags": ["嘴硬"], "identity": "铜级冒险者",
        "abilities": [{"name": "修钟", "now": "城里数一数二"}], "secret": "雷是借来的", "faction": "",
    },
    "last_resorts": [{"does": "放出攒了一年的雷。", "cost": "一年用不了雷"}, {"does": "把命押给女神。", "cost": "少活十年"}],
    "others": [{"name": "沈知秋", "intro": "总替他付房钱的公会前台", "faction": ""}],
}  # fmt: skip


def numbers(text):
    """给模型看的设定里 {名字: 编号}。"""
    return {name: no for no, name in re.findall(r"^\[(e\d+)[^\]]*\] ([^（：\n]+)", text, re.MULTILINE)}


def base_reply(**more):
    names = [b.name for b in kinds.BUILTIN.values()]
    rows = {n: [{"name": f"{n}一", "intro": "一句话", "rules": ["一条规则"], "links": ["地点一"]}] for n in names}
    return {"tags": {"genre": "都市豪门"}, "entries": rows, "systems": [], **more}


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
            "twist_ideas": {"ideas": [SMALL, OTHER]},
            "idea_review": {
                "verdicts": [{"id": "i1", "ok": True}, {"id": "i2", "ok": True}],
                "best": "i1",
                "best_why": "最省事",
            },
            "world_rewrite": lambda t: {
                "size": "small",
                "ops": [edit(t, next(iter(numbers(t))), intro="改过的一句话")],
            },
            "world_check": {"clashes": []},
            "hero": HERO,
            "book_titles": {"titles": [{"title": "借来的雷", "why": "一句话说清"}, {"title": "修钟人"}]},
            **more,
        },
    )


class Run:
    def __init__(self, root, ai=None):
        self.root, self.nid, self.ai = root, builders.book(root, ""), ai or usual()
        self.boot()

    def boot(self):
        """像软件刚打开那样：后台活的登记重新来过。"""
        self.jobs = Jobs(self.root)
        self.opening = Opening(self.root, self.jobs, lambda task: self.ai)

    def do(self, action, *args, **kw):
        getattr(self.opening, action)(self.nid, *args, **kw)
        return self.settle()

    def settle(self):
        for job in self.jobs.snapshot(self.nid)["jobs"]:
            assert self.jobs.wait(job["id"], 30)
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


def said(*items):
    return {"parts": [{"kind": k, "words": w, "sure": True, **more} for k, w, more in items]}


# ---- 从头走到尾 ----


def test_usual_way_from_first_words_to_the_first_card(tmp_path):
    ai = usual(
        read_author=said(
            ("answer", "异世界勇者", {"slot": "genre", "value": "异世界勇者"}), ("no", "不要后宫", {"for_book": True})
        ),
        world_match={"choice": "t:jp", "tone": "搞笑", "why": "就是勇者打魔王的世界"},
    )
    run = Run(tmp_path, ai)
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
        asked.append(now["step"])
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
    now = run.pick(leave="this") if not now["question"]["question"]["options"] else now
    assert now["question"]["question"]["options"][0]["text"] == "differs 的答案"


def test_a_genre_without_template_is_written_not_forced(tmp_path):
    ai = usual(read_author=said(("answer", "都市豪门恩怨", {"slot": "genre", "value": "都市豪门恩怨"})))
    run = Run(tmp_path, ai)
    now = run.do("start", "都市豪门恩怨")
    assert now["step"] == "twist"
    assert "都市豪门恩怨" in ai.asked("world_base")[0]
    with run.session() as s:
        book = novels.get_book(s, run.nid)
        assert (book.world_template, book.tags["genre"]) == ("", "都市豪门")


def test_saying_a_group_out_loud_is_not_taken_as_its_only_template(tmp_path):
    """他说「全民公路」，读话的模型认成了「末日」这一类：不能因为这一类只有一份就用上。"""
    words = {"slot": "genre", "value": "末日", "choice": "g:mr"}
    run = Run(tmp_path, usual(read_author=said(("answer", "全民公路求生", words))))
    run.do("start", "全民公路求生")
    assert run.ai.asked("world_match") and run.ai.asked("world_base")


def test_group_with_several_templates_asks_which_and_one_does_not(tmp_path):
    run = Run(tmp_path)
    run.do("start")
    now = run.pick("g:xh")
    assert (now["step"], [o["id"] for o in now["question"]["question"]["options"]]) == (
        "base",
        ["t:jp", "t:lord", "scratch"],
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
    assert asked == ["genre", "base", "twist", "world_ok", "hero_ok", "title"]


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
    assert not now["question"]["paused"] and now["question"]["question"]["slot"] == "genre"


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
    run.do("answer", question["ask_id"], option="small:雷", turn=("s1", "t1"))
    assert [x["summary"] for x in changes.read_changes(tmp_path, run.nid)][:2] == [
        "把不一样的地方改进了设定",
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
    build.lay(root, nid, dict.fromkeys(template.entries, template), systems=template.systems)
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
        ({"op": "add", "kind": "地点", "name": "魔王", "intro": "x", "note": "x"}, "已经有一条"),
        ({"op": "add", "kind": "天气", "name": "雨", "intro": "x", "note": "x"}, "kind"),
        ({"op": "edit", "id": "e1", "links": ["没有的"], "note": "x"}, "指着不存在的"),
    ],
)
def test_bad_ops_are_refused_as_a_whole(tmp_path, op, why):
    run = _book_with_template(tmp_path)
    before = run.view()
    with pytest.raises(AgentOutputError, match=why):
        _apply(run, {"op": "off", "id": "e2", "note": "拿掉"}, op)
    assert run.view() == before


def test_a_big_twist_must_look_at_every_entry(tmp_path):
    run = _book_with_template(tmp_path)

    def reply(text):
        everything = list(numbers(text).values())
        asked = len(run.ai.asked("world_rewrite"))
        return {"size": "big", "ops": [edit(text, "魔王", intro="最会打牌的人")], "same": everything if asked > 2 else (
            [n for n in everything if n != numbers(text)["魔王"]][: -1 if asked == 1 else None]
        )}  # fmt: skip

    run.ai.replies["world_rewrite"] = reply
    with run.session() as s:
        now = sheet.Sheet(s)
    got = twist.rewrite(run.ai, "", now, ["胜负全看打牌"], "big")
    first, second = run.ai.asked("world_rewrite")
    assert "这几条还没看过" in second and "上次输出不合格" not in first
    assert len(got["ops"]) == 1


def test_a_twist_replaces_the_system_it_names_and_never_the_authors(tmp_path):
    run = Run(tmp_path)
    _to_twist(run)
    doc = abilities.get_abilities(tmp_path, run.nid)
    doc["systems"][0]["text"] = "作者改过的职业"
    with changes.recording(tmp_path, run.nid, who="user"):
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
    good, why = twist.think(ai, ai, "", "世界", refused=["旧的"])
    assert ([x.name for x in good], why) == (["牌", "欠条"], "新鲜")
    assert "旧的（作者不要）" in ai.asked("twist_ideas")[0] and "（太常见）" in ai.asked("twist_ideas")[1]


def test_only_small_ideas_once_the_world_is_fixed(tmp_path):
    ai = usual(twist_ideas={"ideas": [BIG]})
    with pytest.raises(AgentOutputError):
        twist.think(ai, ai, "", "世界", only_small=True)


def test_refusing_all_ideas_brings_new_ones(tmp_path):
    run = Run(tmp_path)
    _to_twist(run)
    new = [{**SMALL, "name": "风", "one": "主角只会一招风。"}, {**OTHER, "name": "账", "one": "主角管账。"}]
    run.ai.replies["twist_ideas"] = {"ideas": new}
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
    assert kept["state"] == lines.CANDIDATE and lines.pending_count(tmp_path, run.nid) == 0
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
    check.find(run.ai, "", now, changed)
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
    fresh = build.mix(tmp_path, run.nid, "lord", [kinds.PLACE, kinds.LAW])
    places = {x["name"] for x in run.view().entries if x["kind_id"] == kinds.PLACE}
    assert places == {"王都", "我的小镇", "主角的领地", "资源点", "野外", "遗迹", "最近的大城"}
    assert "勇者" not in {x["name"] for x in run.view().entries} and run.entry("魔王")
    assert [x["name"] for x in abilities.get_abilities(tmp_path, run.nid)["systems"]] == ["领地等级", "兵种"]
    with run.session() as s:
        assert kinds.row(s, kinds.PLACE).template_id == "lord" and kinds.row(s, kinds.THREAT).template_id == "jp"
        now = sheet.Sheet(s)
    check.find(run.ai, "", now, [{"ref": ref} for ref in fresh])
    assert "已经没了的条目" in run.ai.asked("world_check")[0]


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
    novels.rename(tmp_path, run.nid, "我起的")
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
    novels.rename(tmp_path, run.nid, "我在书架上起的")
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
    cast = hero_module.write(run.ai, "", now)
    with run.session() as s:
        hero_module.save(s, cast)
        sheet.accept_all(s, but_authors=False)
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
    assert "一定要有：车队要分三六九等" in text and "不要：不要后宫" in text and "太水了" not in text
