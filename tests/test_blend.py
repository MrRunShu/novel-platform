"""融合：先出方案、采纳才写进书；只有合写的让模型写；停了、错了书不变；一类一类挑也走同一套。"""

import re

import builders
import pytest
from test_opening import Gate, Run, edit, lay_all, numbers, usual

from novel_platform.errors import InvalidInput
from novel_platform.storage import (
    abilities,
    changes,
    entries,
    kinds,
    lines,
    novels,
    setting_edit,
)
from novel_platform.world import build, library
from novel_platform.world.blend import Blending
from novel_platform.world.blend_plan import BOTH
from novel_platform.world.build import POWERS

KINDS = [b.name for b in kinds.BUILTIN.values()]


def plan_reply(rows=None, gives=("t2",), **more):
    rows = {"威胁": ("合写", "诡异每晚攻城"), "地点": ("t2", ""), **(rows or {})}
    full = {k: rows.get(k, ("t1", "")) for k in [*KINDS, POWERS]}
    return {
        "world": "车队停下来建城。",
        "bone": "照车队赶路",
        "rows": {k: {"from": source, "what": what} for k, (source, what) in full.items()},
        "gives": {no: f"{no} 给的" for no in gives},
        "clashes": ["停下会出事和建城合不来"],
        **more,
    }


def items_reply(text):
    """要合写的每一类给一条；力量体系合写就新加一路。"""
    asked = re.findall(r"^- ([^，]+)，写成：", text.split("## 要合写的")[1].split("## 模板里原来的")[0], re.MULTILINE)
    ladder = {"name": "城主", "steps": [{"name": "守夜", "text": "看门"}, {"name": "筑墙", "text": "修墙"}]}
    return {
        "items": {k: [{"name": f"新{k}", "text": f"{k}的一句话"}] for k in asked if k != POWERS},
        "ladder": ladder if POWERS in asked else None,
    }


def write_reply(text):
    """照要写的类别各写一条；要写力量体系就写一套。"""
    asked = re.findall(r"^- ([^：]+)：", text.split("## 类别")[1].split("## 力量体系")[0], re.MULTILINE)
    systems = (
        [{"name": "城级", "layers": ["级"], "items": [{"name": "守夜"}, {"name": "筑墙"}]}]
        if text.endswith("要写")
        else []
    )
    return {"entries": {k: [{"name": f"新{k}", "intro": "合写的"}] for k in asked}, "systems": systems}


class Mixer(Run):
    def __init__(self, root, template="road", **replies):
        roles = {"blend_plan": plan_reply(), "blend_items": items_reply, "world_base": write_reply}
        super().__init__(root, usual(**{**roles, **replies}))
        if template:
            lay_all(root, self.nid, library.get(root, template))

    def boot(self):
        super().boot()
        self.blend = Blending(self.root, self.jobs, lambda novel_id, task: self.ai, self.opening)

    def go(self, action, *args, **kw):
        getattr(self.blend, action)(self.nid, *args, **kw)
        self.settle()
        return self.seen

    @property
    def seen(self):
        return self.blend.look(self.nid)

    def plan(self, main="road", aux=("lord",), words="停下来建城"):
        return self.go("propose", main, list(aux), words)

    def state(self):
        """设定的样子，逐字比用。"""
        with self.session() as s:
            book = novels.get_book(s, self.nid)
            about = (book.world_template, dict(book.tags))
            origin = {k["name"]: k["template_id"] for k in kinds.list_kinds(s)}
        return self.view(), about, origin


# ---- 方案 ----


def test_a_plan_changes_nothing_in_the_book_and_survives_a_restart(tmp_path):
    run = Mixer(tmp_path)
    before = run.state()
    plan = run.plan()["plan"]
    assert run.state() == before
    assert plan["world"] == "车队停下来建城。" and plan["gives"] == {"lord": "「领主流」 给的"}
    assert plan["bone"] == "照车队赶路" and (plan["say"], plan["notes"]) == ("停下来建城", [])
    threat = plan["rows"]["威胁"]
    assert (threat["from"], threat["auto"], threat["by"], threat["what"]) == (BOTH, BOTH, "ai", "诡异每晚攻城")
    assert threat["items"] == [{"name": "新威胁", "text": "威胁的一句话"}]
    assert threat["gives"] == {"road": "诡异各有规则、敲窗客、迷路雾等 4 条", "lord": "野外的怪物、怪物潮、别的领主"}
    assert plan["rows"]["地点"]["items"] == [] and plan["ladder"] is None
    assert "诡异每晚攻城" in run.ai.asked("blend_items")[0] and run.seen["job"]["detail"]["stage"] == 2
    assert (plan["rows"]["地点"]["from"], plan["rows"][POWERS]["from"]) == ("lord", "road")
    assert set(plan["rows"]) == {*KINDS, POWERS}
    text = run.ai.asked("blend_plan")[0]
    assert "停下来建城" in text and "t1 · 主模板「末日车队」" in text and "t2 · 辅模板「领主流」" in text
    run.boot()
    assert run.seen["plan"] == plan


def test_needs_another_template_or_a_sentence_and_one_plan_at_a_time(tmp_path):
    run = Mixer(tmp_path)
    with pytest.raises(InvalidInput, match="或写一句"):
        run.plan(aux=["road"], words=" ")
    run.ai.replies["blend_plan"] = plan_reply({"地点": ("t1", "")}, gives=())
    assert run.plan(aux=[])["plan"]["rows"]["威胁"]["from"] == BOTH, "只说一句话也行"
    with pytest.raises(InvalidInput, match="已经有一份"):
        run.plan()
    dropped = run.go("drop")
    assert dropped["state"] == "draft" and dropped["plan"]["rows"] == {}, "不要了，填的三样还在"
    assert (dropped["plan"]["main"], dropped["plan"]["say"]) == ("road", "停下来建城")
    run.ai.replies["blend_plan"] = plan_reply()
    assert run.plan(words="")["plan"]["rows"], "不写话、只选辅模板也行"


def test_changing_a_source_asks_no_model_and_survives_another_try(tmp_path):
    run = Mixer(tmp_path)
    run.plan()
    calls = len(run.ai.seen)
    run.go("set_source", "威胁", "lord")
    run.go("set_source", "历史", BOTH)
    assert len(run.ai.seen) == calls
    with pytest.raises(InvalidInput, match="不能从那里来"):
        run.go("set_source", "地点", "jp")
    run.ai.replies["blend_plan"] = plan_reply({"历史": ("合写", "城的来历")}, world="新的一段。")
    plan = run.go("redo", "再阴森一点")["plan"]
    assert (plan["world"], plan["say"], plan["notes"]) == ("新的一段。", "停下来建城", ["再阴森一点"])
    threat = plan["rows"]["威胁"]
    assert (threat["from"], threat["by"], threat["auto"]) == ("lord", "author", BOTH), "还知道 AI 原来怎么安排"
    assert (plan["rows"]["历史"]["from"], plan["rows"]["历史"]["what"]) == (BOTH, "城的来历")
    text = run.ai.asked("blend_plan")[1]
    assert "- 地点：t2" in text and "照最后一句改" in text, "重来时带上上一份各类怎么来"
    assert "威胁：t1、t2 里有。作者定了：t2" in text and "作者定了：合写" in text and "车队停下来建城。" in text


@pytest.mark.parametrize(
    "bad, why",
    [
        (plan_reply({"地点": ("t9", "")}), "from 只能写"),
        (plan_reply({"威胁": ("合写", "")}), "what 要写"),
        (plan_reply(gives=()), "gives 里缺"),
        (plan_reply(rows=None) | {"rows": {}}, "rows 里缺"),
    ],
)
def test_a_plan_with_holes_is_asked_again(tmp_path, bad, why):
    replies = iter([bad, plan_reply()])
    run = Mixer(tmp_path)
    run.ai.replies["blend_plan"] = lambda t: next(replies)
    assert run.plan()["plan"]["rows"]
    assert why in run.ai.asked("blend_plan")[1]


def test_a_stopped_plan_can_be_tried_again(tmp_path):
    run = Mixer(tmp_path)
    gate = Gate(plan_reply())
    run.ai.replies["blend_plan"] = gate
    run.blend.propose(run.nid, "road", ["lord"], "停下来建城")
    assert gate.reached.wait(10)
    run.blend.stop(run.nid)
    run.settle()
    gate.release.set()
    assert (run.seen["plan"]["rows"], run.seen["state"]) == ({}, "draft")
    with pytest.raises(InvalidInput, match="没有融合方案"):
        run.blend.adopt(run.nid)
    run.ai.replies["blend_plan"] = plan_reply()
    now = run.go("redo")
    plan = now["plan"]
    assert now["state"] == "ready" and plan["rows"] and (plan["say"], plan["notes"]) == ("停下来建城", [])


def test_the_choice_he_made_in_a_template_is_the_one_blended(tmp_path):
    """末日车队他选过「没有终点」：给 AI 看的、再铺进去的都是这一种，另外两种不出现。"""
    run = Mixer(tmp_path, template=None)
    lay_all(tmp_path, run.nid, library.get(tmp_path, "road"), ["none"])
    run.ai.replies["blend_plan"] = plan_reply({"世界前提": ("合写", "照旧")})
    run.plan()
    text = run.ai.asked("blend_plan")[0]
    assert "没有终点的路" in text and "传说中的安全区" not in text and "去北边的安全区" not in text
    run.go("adopt")
    assert (
        "没有终点的路" in run.ai.asked("world_base")[0]
        and "安全区" not in run.ai.asked("world_base")[0].split("## 类别")[0]
    )


# ---- 采纳 ----


def test_adopting_writes_only_the_mixed_kinds_and_one_undo_takes_it_all_back(tmp_path):
    run = Mixer(tmp_path)
    before = run.state()
    run.plan()
    calls = len(run.ai.seen)
    now = run.go("adopt")
    assert [role for role, _ in run.ai.seen[calls:]] == ["world_base", "world_check"], "用主、用辅的不调模型"
    assert "诡异每晚攻城" in run.ai.asked("world_base")[0]
    by_kind = {k: [x for x in run.view().entries if x["kind"] == k] for k in KINDS}
    assert [x["name"] for x in by_kind["威胁"]] == ["新威胁"] and by_kind["威胁"][0]["pending"]
    lord = [e.name for e in library.get(tmp_path, "lord").choose().entries["地点"]]
    assert [x["name"] for x in by_kind["地点"]] == lord and all(x["pending"] for x in by_kind["地点"])
    same = [x for x in before[0].entries if x["kind"] not in ("威胁", "地点")]
    assert [x["intro"] for x in run.view().entries if x["kind"] not in ("威胁", "地点")] == [x["intro"] for x in same]
    assert not any(x.get("pending") for k in KINDS if k not in ("威胁", "地点") for x in by_kind[k])
    done = now["plan"]["done"]
    assert now["state"] == "done"
    assert (done["entries"], done["kept"]) == (1 + len(lord), 0)
    assert "停下会出事和建城合不来" in run.ai.asked("world_check")[0], "方案里说的对不上，查的时候带上"
    with run.session() as s:
        assert build.mixed(s, run.nid) == {kinds.THREAT: "", kinds.PLACE: "lord"}, "合写的是空串"
    assert run.blend.undo(run.nid) == {"done": True, "lost": [], "kept": []}
    assert run.state() == before and (run.seen["state"], run.seen["plan"]) == ("", None)


def test_what_the_author_wrote_changed_or_agreed_to_stays(tmp_path):
    run = Mixer(tmp_path)
    fog, guest, knock = run.ref("迷路雾"), run.ref("劫道的人"), run.ref("敲窗客")
    with run.session() as s:
        entries.create(s, kinds.THREAT, "我写的", intro="一字不动")
        setting_edit.propose(s, guest, {"intro": "AI 改过、我点了头"})
        setting_edit.propose(s, knock, {"intro": "AI 改了、没点头"})
    with run.session() as s:
        setting_edit.edit(s, fog, {"intro": "我改的雾"})
        setting_edit.accept(s, guest.partition(":")[2])
    kept = {n: run.entry(n) for n in ("我写的", "迷路雾", "劫道的人")}
    assert run.plan()["kept"] == 3
    assert run.go("adopt")["plan"]["done"]["kept"] == 3
    threats = {x["name"] for x in run.view().entries if x["kind"] == "威胁"}
    assert threats == {"我写的", "迷路雾", "劫道的人", "新威胁"}
    for name, was in kept.items():
        now = run.entry(name)
        assert {k: v for k, v in now.items() if k != "links"} == {k: v for k, v in was.items() if k != "links"}


def test_stopping_or_failing_while_adopting_leaves_book_and_plan_alone(tmp_path):
    run = Mixer(tmp_path)
    plan, before = run.plan()["plan"], run.state()
    gate = Gate({"clashes": []})
    run.ai.replies["world_check"] = gate
    run.blend.adopt(run.nid)
    assert gate.reached.wait(10)
    assert run.state() == before and run.seen["state"] == "adopting", "还在查，书没动"
    with pytest.raises(InvalidInput, match="正在照方案融合"):
        run.blend.set_source(run.nid, "威胁", "road")
    run.blend.stop(run.nid)
    run.settle()
    gate.release.set()
    assert (run.seen["job"]["state"], run.seen["plan"]) == ("stopped", plan)
    assert run.state() == before
    run.ai.replies["world_check"] = "写坏了"
    failed = run.go("adopt")
    assert (failed["job"]["state"], failed["plan"]) == ("failed", plan) and "可以重试" in failed["job"]["error"]
    assert run.state() == before
    assert changes.read_changes(tmp_path, run.nid) == []


def test_many_mixed_kinds_are_written_a_few_at_a_time_after_the_powers(tmp_path):
    run = Mixer(tmp_path)
    both = {k: ("合写", f"{k}的样子") for k in (*KINDS[:5], POWERS)}
    run.ai.replies["blend_plan"] = plan_reply(both)
    run.plan()
    run.go("adopt")
    first, second, third = run.ai.asked("world_base")
    assert first.endswith("要写") and second.endswith("不写，留空列表") and "城级" in second
    assert "新世界前提" in third, "后写的看得到先写的"
    assert [x["name"] for x in abilities.get_abilities(tmp_path, run.nid)["systems"]] == ["城级"]
    assert all(run.entry(f"新{k}") for k in KINDS[:5])


def test_the_powers_he_already_has_from_the_main_template_are_not_reset(tmp_path):
    run = Mixer(tmp_path)
    doc = abilities.get_abilities(tmp_path, run.nid)
    doc["systems"][0]["text"] = "特化时改过的"
    abilities.put_abilities(tmp_path, run.nid, doc)
    before = abilities.get_abilities(tmp_path, run.nid)
    run.plan()
    run.go("adopt")
    assert abilities.get_abilities(tmp_path, run.nid) == before


def test_clashes_are_left_for_the_author_one_by_one(tmp_path):
    def found(text):
        def way(intro):
            return {"text": intro, "ops": [edit(text, "新威胁", intro=intro)]}

        ids, line = [numbers(text)["新威胁"]], {"name": "城墙外", "role": "查清谁引来的"}
        ways = [
            {"ids": ids, "what": "撞了", "fixes": [way("改法甲"), way("改法乙")], "line": line},
            {"ids": ids, "what": "又撞了", "fixes": [way("改法丙")]},
        ]
        return {"clashes": ways}

    run = Mixer(tmp_path)
    run.ai.replies["world_check"] = found
    run.plan()
    clashes = run.go("adopt")["clashes"]
    assert [x["what"] for x in clashes] == ["撞了", "又撞了"] and run.entry("新威胁")["intro"] == "合写的"
    assert clashes[0]["refs"] == [run.ref("新威胁")], "指的是真写进书的那一条"
    assert [x["state"] for x in lines.list_lines(tmp_path, run.nid)] == [lines.CANDIDATE]
    one, two = (x["id"] for x in clashes)
    assert [x["answer"] for x in run.go("settle", one, "1")["clashes"]] == ["1", ""]
    assert run.entry("新威胁")["intro"] == "改法乙"
    assert run.go("settle", two, "keep")["clashes"][1]["answer"] == "keep"
    assert run.entry("新威胁")["intro"] == "改法乙"
    with pytest.raises(InvalidInput, match="没有这种改法"):
        run.blend.settle(run.nid, two, "3")
    assert run.go("settle", one, "")["clashes"][0]["answer"] == "" and run.entry("新威胁")["intro"] == "合写的"
    run.go("settle", one, "0")
    with run.session() as s:
        setting_edit.edit(s, run.ref("新威胁"), {"intro": "我改的"})
    with pytest.raises(InvalidInput, match="不能重选"):
        run.blend.settle(run.nid, one, "1")
    assert run.entry("新威胁")["intro"] == "我改的"


def test_undoing_the_blend_clears_its_clashes(tmp_path):
    run = Mixer(tmp_path)
    run.ai.replies["world_check"] = lambda t: {
        "clashes": [
            {
                "ids": [numbers(t)["新威胁"]],
                "what": "撞了",
                "fixes": [{"text": "改", "ops": [edit(t, "新威胁", intro="x")]}],
            }
        ]
    }
    run.plan()
    now = run.go("adopt")
    assert len(now["clashes"]) == 1
    changes.undo(tmp_path, run.nid, now["plan"]["done"]["change_id"])
    assert run.seen["clashes"] == []


# ---- 新书、锁住、接着挑 ----


def test_a_new_book_can_start_with_a_blend(tmp_path):
    run = Mixer(tmp_path, template=None)
    run.do("start")
    run.plan()
    run.go("adopt")
    assert {x["kind"] for x in run.view().entries} == set(KINDS) and all(x["pending"] for x in run.view().entries)
    assert len(abilities.get_abilities(tmp_path, run.nid)["systems"]) == 2
    with run.session() as s:
        assert novels.get_book(s, run.nid).world_template == "road"
    now = run.now
    assert (now["step"], now["question"], now["report"]["template"]) == ("ideas", None, "末日车队＋领主流")
    assert run.do("resume")["step"] == "twist", "不再问想写什么样的世界，接着走"


def test_blending_before_the_opening_even_started_counts_as_the_world(tmp_path):
    run = Mixer(tmp_path, template=None)
    run.plan()
    run.go("adopt")
    assert run.do("resume")["step"] == "twist"


def test_locked_once_writing_has_started(tmp_path):
    run = Mixer(tmp_path)
    run.plan()
    builders.chapter(tmp_path, run.nid, builders.card(tmp_path, run.nid))
    with pytest.raises(InvalidInput, match="已经开始写正文"):
        run.blend.adopt(run.nid)
    run.go("drop")
    with pytest.raises(InvalidInput, match="已经开始写正文"):
        run.plan()


def test_after_a_blend_one_more_kind_can_be_picked(tmp_path):
    run = Mixer(tmp_path)
    run.plan()
    run.go("adopt")
    others = [x for x in run.view().entries if x["kind"] != "地点"]
    run.go("pick", "jp", [kinds.PLACE])
    assert [x["name"] for x in run.view().entries if x["kind"] == "地点"] == [
        e.name for e in library.get(tmp_path, "jp").entries["地点"]
    ]
    assert [x["name"] for x in run.view().entries if x["kind"] != "地点"] == [x["name"] for x in others]
    assert len(run.ai.asked("world_check")) == 2


def test_picking_a_kind_moves_links_to_the_new_entry_of_the_same_name(tmp_path):
    """两份模板都有同名的一条：换过来以后，别处的关联指着新的那一条。"""
    run = Mixer(tmp_path, template="jp")
    fake = library.get(tmp_path, "lord").model_copy(deep=True)
    fake.entries["力量与规则"][0].name = "魔法"
    fake = fake.choose()
    linked = [
        x["name"]
        for x in run.view().entries
        if any(y["name"] == "魔法" for y in x["links"]) and x["kind"] != "力量与规则"
    ]
    build.lay(tmp_path, run.nid, {"力量与规则": fake})
    new = run.ref("魔法")
    assert linked and all(new in [y["ref"] for y in run.entry(n)["links"]] for n in linked)


def test_what_gets_written_is_what_he_nodded_to(tmp_path):
    """模型想另写一套：退回去重写，两次都不照方案就算没成，书不变。"""
    run = Mixer(tmp_path)
    run.ai.replies["blend_plan"] = plan_reply({POWERS: ("合写", "新加一路")})
    plan = run.plan()["plan"]
    assert [x["name"] for x in plan["ladder"]["steps"]] == ["守夜", "筑墙"]
    before = run.state()
    other = {"entries": {"威胁": [{"name": "另一样", "intro": "没商量过"}]}, "systems": []}
    run.ai.replies["world_base"] = lambda t: write_reply(t) if t.endswith("要写") else other
    assert run.go("adopt")["job"]["state"] == "failed" and run.state() == before
    text = run.ai.asked("world_base")
    assert "- 新威胁：威胁的一句话" in text[1] and "名字照抄：新威胁" in text[2]
    wrong = {
        "entries": {},
        "systems": [{"name": "城级", "layers": ["级"], "items": [{"name": "筑墙"}, {"name": "守夜"}]}],
    }
    run.ai.replies["world_base"] = wrong
    assert run.go("adopt")["job"]["state"] == "failed"
    assert "从低到高" in run.ai.asked("world_base")[-1]


def test_a_kind_he_turned_into_a_mix_himself_is_left_to_the_writing(tmp_path):
    run = Mixer(tmp_path)
    run.plan()
    row = run.go("set_source", "历史", BOTH)["plan"]["rows"]["历史"]
    assert (row["what"], row["items"], row["auto"]) == ("", [], "road")
    run.go("adopt")
    assert run.entry("新历史")


def test_names_in_the_plan_do_not_repeat(tmp_path):
    same = {"items": {"威胁": [{"name": "主角的领地", "text": "撞了领主流的地点"}]}}
    replies = iter([same, {"items": {"威胁": [{"name": "攻城夜", "text": "一句"}]}}])
    run = Mixer(tmp_path, blend_items=lambda t: next(replies))
    assert run.plan()["plan"]["rows"]["威胁"]["items"][0]["name"] == "攻城夜"


def test_nothing_mixed_means_no_second_call(tmp_path):
    run = Mixer(tmp_path)
    run.ai.replies["blend_plan"] = plan_reply({"威胁": ("t2", "")})
    run.plan()
    assert run.ai.asked("blend_items") == []


def test_blending_while_a_question_is_out_is_not_washed_away_by_the_answer(tmp_path):
    """选了模板、正答它自带的问题时去融合：采纳以后那个问题作废，接着走也不会再铺一遍。"""
    run = Mixer(tmp_path, template=None)
    run.do("use", "jp")
    assert run.now["step"] == "branch"
    run.plan()
    run.go("adopt")
    assert run.now["question"] is None
    before = [x["name"] for x in run.view().entries]
    assert run.do("resume")["step"] == "twist"
    assert [x["name"] for x in run.view().entries] == before


def test_a_check_that_failed_after_a_pick_can_be_run_again(tmp_path):
    run = Mixer(tmp_path)
    run.ai.replies["world_check"] = "写坏了"
    assert run.go("pick", "lord", [kinds.PLACE])["job"]["state"] == "failed"
    run.ai.replies["world_check"] = {"clashes": []}
    assert run.go("look_again")["job"]["state"] == "done"
    assert "主角的领地" in [x["name"] for x in run.view().entries]


def test_a_fix_lands_on_the_entry_it_was_about(tmp_path):
    """查打架那会儿作者自己加了一条同名的：改法仍落在说的那一条上。辅模板带来的种类里加一条也行。"""
    donor = Run(tmp_path)
    lay_all(tmp_path, donor.nid, library.get(tmp_path, "jp"))
    with donor.session() as s:
        entries.create(s, kinds.create(s, "天气", "什么天"), "黑雨", intro="雨")
    fog = library.save_own(tmp_path, donor.nid, "雾港", [])
    run = Mixer(tmp_path)
    reply = plan_reply()
    reply["rows"]["地点"] = {"from": "t3", "what": ""}
    reply["rows"]["天气"] = {"from": "t2", "what": ""}
    reply["gives"]["t3"] = "地点"
    run.ai.replies["blend_plan"] = reply

    def found(text):
        with run.session() as s:
            entries.create(s, kinds.PLACE, "主角的领地", intro="我自己加的")
        wild = numbers(text)["野外"]
        ops = [
            edit(text, "野外", intro="改了野外"),
            {"op": "add", "kind": "天气", "name": "白雾", "intro": "雾", "note": "加"},
        ]
        return {"clashes": [{"ids": [wild], "what": "撞", "fixes": [{"text": "改", "ops": ops}]}]}

    run.ai.replies["world_check"] = found
    run.plan(aux=[fog.id, "lord"])
    (one,) = run.go("adopt")["clashes"]
    run.go("settle", one["id"], "0")
    assert run.entry("野外")["intro"] == "改了野外" and run.entry("白雾")["kind"] == "天气"
    assert run.entry("主角的领地")["intro"] == "我自己加的"


def test_a_failed_or_finished_plan_lets_him_start_another(tmp_path):
    run = Mixer(tmp_path)
    run.ai.replies["blend_plan"] = "写坏了"
    run.blend.propose(run.nid, "road", ["lord"], "停下来建城")
    run.settle()
    assert run.seen["state"] == "failed" and "可以重试" in run.seen["job"]["error"]
    run.ai.replies["blend_plan"] = plan_reply()
    assert run.plan()["state"] == "ready"
    run.go("redo", "再阴森一点")
    assert run.go("adopt")["state"] == "done"
    with pytest.raises(InvalidInput, match="没有融合方案"):
        run.blend.adopt(run.nid)
    assert run.go("drop")["plan"] is None
    assert run.plan()["state"] == "ready"


# ---- 选了模板、还没写进书 ----


def test_parts_picked_before_the_template_is_laid_are_used_when_it_is(tmp_path):
    """右边的问题还没答，就先挑好几类：书先不动，答完一起写进去，对不上的照样查。"""
    run = Mixer(tmp_path, template="")
    run.do("use", "lord")
    assert run.now["step"] == "branch"
    now = run.blend.pick(run.nid, "road", [kinds.PLACE])
    run.blend.pick(run.nid, "road", [build.POWERS])
    assert now["change_id"] == "" and run.view().entries == [] and run.now["step"] == "branch", "问题接着等他答"
    assert run.opening.early_mix(run.nid) == {kinds.PLACE: "road", build.POWERS: "road"}
    with pytest.raises(InvalidInput):
        run.blend.pick(run.nid, "road", ["没有这一类"])
    run.pick(run.now["question"]["question"]["options"][0]["id"])
    road, lord = library.get(tmp_path, "road").choose(), library.get(tmp_path, "lord")
    places = {x["name"] for x in run.view().entries if x["kind"] == "地点"}
    assert {e.name for e in road.entries["地点"]} <= places
    assert {x["name"] for x in run.view().systems} == {x["name"] for x in road.systems}
    assert run.entry(lord.choose().entries["威胁"][0].name)["kind"] == "威胁"
    with run.session() as s:
        assert build.mixed(s, run.nid) == {kinds.PLACE: "road", build.POWERS: "road"}


def test_an_early_pick_can_go_back_and_does_not_follow_another_template(tmp_path):
    run = Mixer(tmp_path, template="")
    run.do("use", "lord")
    run.blend.pick(run.nid, "road", [kinds.PLACE])
    run.blend.pick(run.nid, "lord", [kinds.PLACE])
    assert run.opening.early_mix(run.nid) == {}, "换回主模板就等于没挑"
    run.blend.pick(run.nid, "road", [kinds.PLACE])
    run.do("use", "jp")
    assert run.opening.early_mix(run.nid) == {}


def test_a_template_chosen_by_mistake_can_be_taken_back(tmp_path):
    run = Mixer(tmp_path, template="")
    before = run.now
    run.do("use", "lord")
    run.blend.pick(run.nid, "road", [kinds.PLACE])
    run.do("unuse")
    assert {**run.now, "job": None} == before and before["fresh"] and run.opening.template(run.nid) is None
    with pytest.raises(InvalidInput):
        run.opening.unuse(run.nid)
    run.do("use", "jp")
    assert run.now["step"] == "branch" and run.opening.early_mix(run.nid) == {}


def test_taking_the_template_back_asks_again_when_he_began_with_words(tmp_path):
    run = Mixer(tmp_path, template="", world_match={"choice": "t:jp"})
    run.do("start", "想写勇者")
    if run.now["step"] == "base":
        run.do("use", "jp")
    run.do("unuse")
    assert run.now["step"] == "base" and run.now["question"]
