"""阶段卡：推完归阶段、起名，调分界以后重写，梗概展开成草稿再采纳，重推一个阶段，两个阶段之间写了一件事。"""

import builders
import pytest
from fake_keys import MemoryKeys
from fake_story import expanded, outcome, thought

from novel_platform import deduce
from novel_platform.errors import InvalidInput
from novel_platform.llm.models import Models
from novel_platform.planning import stages
from novel_platform.storage import lines, route
from novel_platform.storage.app_settings import SettingsStore

NAMES = "stage_describe"


def names(t) -> list[str]:
    return [x["name"] for x in t.route.stages]


def spans(t) -> list[list[int]]:
    found = t.route
    return [[x["n"] for x in found.steps_in(stage["id"])] for stage in found.stages]


def told(*numbers, **more) -> dict:
    return {"阶段": [{"第几个": n, "名称": f"新名{n}", "介绍": f"新介绍{n}", **more} for n in numbers]}


def push_in_two(tale, **kw):
    """推完一张六步的卡，分成两段。"""
    t = tale({("stage_split", 0): {"新阶段从": [4]}}, ends_at=6, **kw)
    t.push()
    return t


def adjust(t, act, *args) -> dict:
    out = stages.adjust(t.svc, t.nid, t.card, "调了分界", lambda s: act(s, *args))
    if out["job"]:
        t.wait(out["job"])
    return out


# ---- 推完归阶段 ----


def test_a_finished_push_is_split_and_named_before_the_whole_is_reviewed(tale):
    t = push_in_two(tale)
    assert spans(t) == [[1, 2, 3], [4, 5, 6]]
    assert names(t) == ["名称1", "名称2"]
    assert all(not x["unconfirmed"] and not x["describe_dirty"] for x in t.route.stages)
    order = [role for role, _, _ in t.teller.told if role in ("stage_split", NAMES, "review_route")]
    assert order == ["stage_split", NAMES, "review_route"]


def test_only_the_steps_not_yet_grouped_are_shown_to_the_model_and_the_first_can_join_the_stage_before(tale):
    t = push_in_two(tale)
    with t.session() as s:
        route.edit_stage(s, t.route.stages[0]["id"], {"name": "我起的名"}, "user")
    before = t.route.stages[0]
    t.teller.ends_at = 9
    t.teller.odd[("stage_split", 0)] = {"接着前一个阶段": True, "新阶段从": [8]}
    t.wait(deduce.start(t.svc, t.nid, t.card, mode="ask", aims={"endpoint": "回到老家"}))
    asked = t.teller.heard("stage_split", 0).split("## 要分的步\n")[1]
    assert [x.split("｜")[0] for x in asked.splitlines()] == ["第 7 步", "第 8 步", "第 9 步"]
    assert spans(t) == [[1, 2, 3], [4, 5, 6, 7], [8, 9]]
    assert t.route.stages[0] == before
    assert t.route.stages[1]["unconfirmed"] == []  # 名称还是「名称2」，没有换字
    assert "第 1 个" not in t.teller.heard(NAMES, 0).split("## 要写的阶段\n")[1]


def test_a_push_stopped_while_naming_goes_on_from_there(tale):
    t = tale({("stage_split", 0): {"新阶段从": [4]}}, ends_at=6, hold_on=(NAMES, 0))
    job = deduce.start(t.svc, t.nid, t.card, mode="auto", aims={"opening": "a", "endpoint": "b", "pace": "轻松"})
    assert t.teller.reached.wait(20)
    t.svc.jobs.stop(t.nid, job["id"])
    t.teller.release.set()
    assert t.wait(job)["state"] == "stopped"
    t.open()
    assert t.resume()["state"] == "done"
    assert names(t) == ["名称1", "名称2"]
    assert t.teller.count("stage_split") == 1


def test_a_wrong_split_is_sent_back(tale):
    t = tale({("stage_split", 0): [{"新阶段从": [9]}, {"新阶段从": [3]}]}, ends_at=4)
    t.push()
    assert spans(t) == [[1, 2], [3, 4]]
    assert "第 2 到 4 步" in t.teller.heard("stage_split", 0)


def test_undoing_the_push_takes_the_stages_back_too(tale):
    t = tale({("stage_split", 0): {"新阶段从": [4]}}, ends_at=6)
    before = t.dump()
    t.push()
    assert t.svc.undo_change(t.nid, t.look["run"]["id"], confirm=True)["done"]
    after = {k: v for k, v in t.dump()}
    assert {k: v for k, v in before if k != "cards"} == {k: v for k, v in after.items() if k != "cards"}


# ---- 调分界 ----


def test_moving_a_border_rewrites_only_the_stages_that_changed_and_waits_for_the_authors_nod(tale):
    t = tale({("stage_split", 0): {"新阶段从": [3, 5]}}, ends_at=6)
    t.push()
    ids, untouched = [x["id"] for x in t.route.steps], t.route.stages[2]
    t.teller.odd[(NAMES, 0)] = told(1, 2)
    out = adjust(t, route.set_range, t.route.stages[0]["id"], ids[0], ids[2])
    assert spans(t) == [[1, 2, 3], [4], [5, 6]]
    first, second, third = t.route.stages
    assert [first["name"], second["name"]] == ["新名1", "新名2"]
    assert first["unconfirmed"] == ["name", "intro"]
    assert third == untouched

    assert t.svc.undo_change(t.nid, out["change_id"])["done"]  # 分界和 AI 重写一次撤
    assert spans(t) == [[1, 2], [3, 4], [5, 6]]
    assert names(t) == ["名称1", "名称2", "名称3"]


def test_what_the_author_wrote_is_never_rewritten(tale):
    t = push_in_two(tale)
    stage_id = t.route.stages[1]["id"]
    with t.session() as s:
        route.edit_stage(s, stage_id, {"lead_in": "AI 以前写的"}, "ai")
    stages.edit(t.svc, t.nid, stage_id, {"name": "我起的名", "lead_in": ""})
    t.teller.odd[(NAMES, 0)] = told(1, 2, 中间的事="AI 编的")
    adjust(t, route.set_range, stage_id, t.route.steps[2]["id"], t.route.steps[5]["id"])
    stage = t.route.stages[1]
    assert (stage["name"], stage["intro"], stage["lead_in"]) == ("我起的名", "新介绍2", "")
    assert "作者写的名称：我起的名" in t.teller.heard(NAMES, 0)


def test_dragging_again_while_the_model_is_writing_keeps_only_the_last(tale):
    t = push_in_two(tale)
    ids, stage_id = [x["id"] for x in t.route.steps], t.route.stages[0]["id"]
    t.teller.hold_on = (NAMES, 0)
    stages.adjust(t.svc, t.nid, t.card, "拖一次", lambda s: route.set_range(s, stage_id, ids[0], ids[1]))
    assert t.teller.reached.wait(20)
    t.teller.release.set()
    adjust(t, route.set_range, stage_id, ids[0], ids[3])
    assert spans(t) == [[1, 2, 3, 4], [5, 6]]
    assert not t.route.undescribed()


def test_without_a_model_the_border_still_moves(tale):
    t = push_in_two(tale)

    t.svc.models = Models(SettingsStore(t.root / "settings.json", MemoryKeys()))  # 真的模型层，一家服务商都没连
    second = t.route.stages[1]["id"]
    out = stages.adjust(t.svc, t.nid, t.card, "合并", lambda s: route.merge(s, second))
    assert out["job"] is None
    assert spans(t) == [[1, 2, 3, 4, 5, 6]]


# ---- 一段梗概展开成草稿 ----


def expand(t, premise="他过了江，遇见老葛", **kw) -> dict:
    return t.wait(stages.expand(t.svc, t.nid, t.card, premise=premise, **kw))


def drafts(t) -> dict:
    with t.session() as s:
        return route.read_drafts(s, t.card)


def test_a_premise_is_expanded_edited_adopted_and_registered(tale):
    gain = {"变化": [{"谁": "岑野", "栏": "资源", "什么": "银币", "增减": -10}]}
    t = tale({("stage_expand", 0): expanded(["赶到渡口", "上了船"], ["进城"]), ("step_register", 0): [gain]})
    job = expand(t)
    premise_id = job["detail"]["stage_id"]
    assert [x["premise"] for x in t.route.stages] == ["他过了江，遇见老葛"]
    assert t.steps == []  # 草稿不算数
    found = drafts(t)
    assert [x["name"] for x in found["stages"]] == ["草稿1", "草稿2"]
    with t.session() as s:
        route.edit_step(s, found["steps"][0]["id"], {"event": "桥断了"}, "user")

    before = t.dump()
    assert t.wait(deduce.adopt(t.svc, t.nid, premise_id, mode="auto"))["error"] == ""
    assert [x["event"] for x in t.steps] == ["桥断了", "上了船", "进城"]
    assert all(x["registered"] for x in t.steps)
    assert next(x["amount"] for x in t.route.holdings(1) if x["name"] == "银币") == 20
    assert [(x["name"], x["premise"]) for x in t.route.stages] == [("草稿1", "他过了江，遇见老葛"), ("草稿2", "")]
    assert drafts(t) == {"stages": [], "steps": []}
    assert t.account["text"].startswith("采纳了 3 步")
    assert t.route.affected() == {}

    assert t.svc.undo_change(t.nid, t.look["run"]["id"])["done"]
    assert t.dump() == before


def test_expanding_again_replaces_the_draft_and_shows_what_the_author_changed(tale):
    t = tale()
    stage_id = expand(t)["detail"]["stage_id"]
    with t.session() as s:
        route.edit_step(s, drafts(t)["steps"][0]["id"], {"event": "桥断了"}, "user")
    t.teller.odd[("stage_expand", 0)] = expanded(["换了一版"])
    expand(t, premise="", stage_id=stage_id, wish="别过江")
    asked = t.teller.heard("stage_expand", 0)
    assert "（作者改过）第 1 步｜变故：桥断了" in asked
    assert "## 作者这次的要求\n别过江" in asked
    assert [x["event"] for x in drafts(t)["steps"]] == ["换了一版"]
    assert len(t.route.stages) == 1


def test_a_failed_or_stopped_expansion_leaves_the_book_as_it_was(tale):
    t = tale({("stage_expand", 0): ["不是 JSON"] * 3})
    before = t.dump()
    job = expand(t)
    assert (job["state"], job["detail"]["premise"]) == ("failed", "他过了江，遇见老葛")
    assert t.dump() == before
    t.teller.hold_on = ("stage_expand", 0)
    job = stages.expand(t.svc, t.nid, t.card, premise="再来")
    assert t.teller.reached.wait(20)
    t.svc.jobs.stop(t.nid, job["id"])
    t.teller.release.set()
    assert t.wait(job)["state"] == "stopped"
    assert t.dump() == before


def test_a_draft_can_be_dropped_and_the_premise_stays(tale):
    t = tale()
    stage_id = expand(t)["detail"]["stage_id"]
    stages.drop_draft(t.svc, t.nid, stage_id)
    assert drafts(t)["steps"] == []
    assert [x["premise"] for x in t.route.stages] == ["他过了江，遇见老葛"]
    with pytest.raises(InvalidInput, match="还没有展开"):
        deduce.adopt(t.svc, t.nid, stage_id, mode="auto")


def test_adopting_in_front_of_later_steps_checks_that_they_still_follow(tale):
    t = push_in_two(tale)
    second = t.route.stages[1]["id"]
    with t.session() as s:
        premise = route.add_stage(s, t.card, {"premise": "中间多一段"}, "user")
        last = s.get(route.Stage, second)
        route.column_of(s, last).put(s.get(route.Stage, premise), last)
    t.teller.odd[("stage_expand", 0)] = expanded(["借船"])
    expand(t, premise="", stage_id=premise)
    seen = t.teller.count("review_rejoin")
    t.wait(deduce.adopt(t.svc, t.nid, premise, mode="auto"))
    assert [x["event"] for x in t.steps][3] == "借船"
    assert spans(t) == [[1, 2, 3], [4], [5, 6, 7]]
    assert t.teller.count("review_rejoin") == seen + 1


def test_a_premise_without_steps_guides_the_next_push(tale):
    t = tale(ends_at=2)
    stages.save_premise(t.svc, t.nid, t.card, "他要先借到船")
    t.push()
    assert "作者想让这一段讲：他要先借到船" in t.teller.heard("deduce_think", 1)
    assert spans(t) == [[1, 2]]


# ---- 重推一个阶段、两个阶段之间 ----


def test_repushing_one_stage_keeps_the_others_and_starts_from_what_lies_between(tale):
    t = tale({("stage_split", 0): {"新阶段从": [3, 5]}}, ends_at=6)
    t.push()
    old, middle = t.steps, t.route.stages[1]
    stages.edit(t.svc, t.nid, middle["id"], {"intro": "他得装成船夫"})
    with t.session() as s:
        route.edit_stage(s, middle["id"], {"lead_in": "干部找上门"}, "user")
    t.teller.ends_at = 0
    t.teller.odd[("deduce_result", 3)] = outcome("应付过去了", 到了=True)
    t.wait(deduce.repush_stage(t.svc, t.nid, middle["id"], mode="auto"))
    now = t.steps
    assert [x["id"] for x in now[:2]] == [x["id"] for x in old[:2]]
    assert [x["id"] for x in now[-2:]] == [x["id"] for x in old[-2:]]
    assert now[2]["event"] == "干部找上门"
    assert "作者要这个阶段是这样：他得装成船夫" in t.teller.heard("deduce_think", 3)
    assert t.route.stages[1]["lead_in_step_id"] == now[2]["id"]
    assert t.route.stages[1]["intro"] == "他得装成船夫"


def test_a_new_event_between_stages_is_asked_about_once_and_only_when_no_step_tells_it(tale):
    t = push_in_two(tale)
    stage = t.route.stages[1]
    event = t.steps[2]["event"]
    stages.edit(t.svc, t.nid, stage["id"], {"lead_in": event})
    with t.session() as s:
        assert stages.questions(s) == []
    assert t.route.stages[1]["lead_in_step_id"] == t.steps[2]["id"]

    stages.edit(t.svc, t.nid, stage["id"], {"lead_in": "官兵封了江"})
    with t.session() as s:
        [asked] = stages.questions(s)
    assert (asked["body"], [x["key"] for x in asked["options"]]) == ("官兵封了江", ["step", "repush", "note"])

    stages.settle(t.svc, t.nid, stage["id"], "note", mode="auto")
    with t.session() as s:
        assert stages.questions(s) == []
    assert t.route.stages[1]["lead_in"] == "官兵封了江"
    assert len(t.steps) == 6


def test_that_event_can_become_the_first_step_of_the_stage(tale):
    t = push_in_two(tale)
    stage, old = t.route.stages[1], [x["id"] for x in t.steps]
    stages.edit(t.svc, t.nid, stage["id"], {"lead_in": "官兵封了江"})
    t.teller.odd[("deduce_think", 4)] = thought("官兵封了江")
    assert t.wait(stages.settle(t.svc, t.nid, stage["id"], "step", mode="auto")["job"])["error"] == ""
    assert [x["id"] for x in t.steps if x["event"] != "官兵封了江"] == old
    assert (t.steps[3]["event"], t.steps[3]["choice"]) == ("官兵封了江", "绕路")
    assert spans(t) == [[1, 2, 3], [4, 5, 6, 7]]
    with t.session() as s:
        assert stages.questions(s) == []


def test_a_step_can_end_its_line(tale):
    t = tale(
        {
            ("deduce_think", 1): thought("a", 线="爹的下落", 新线="找到他爹"),
            ("deduce_result", 1): [outcome("找到了", 收了=["这条线"])],
        }
    )
    t.push(steps=1)
    [line] = lines.list_lines(t.root, t.nid)
    assert (line["open"], line["end_step_id"]) == (False, t.steps[0]["id"])
    assert t.reroute(1, choice="硬闯")["error"] == ""
    assert lines.list_lines(t.root, t.nid)[0]["open"]


def test_deleting_the_card_takes_the_naming_job_along(tale):
    t = push_in_two(tale)
    adjust(t, route.merge, t.route.stages[1]["id"])
    t.svc.delete_card(t.nid, t.card)
    assert t.svc.jobs.snapshot(t.nid)["jobs"] == []
    assert builders.all_seeds(t.root, t.nid) == []
