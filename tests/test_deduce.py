"""推演（deduce 包）：用会讲故事的假模型（fake_story）从头推到尾，停、答、改走向、出错、重启、撤销。"""

import time
from itertools import pairwise

import builders
import pytest
from conftest import chat_history, chat_session, chat_tools, write_skill
from fake_story import fault, new, outcome, thought
from fastapi.testclient import TestClient
from sqlalchemy import select
from tale import AIMS

from novel_platform import deduce
from novel_platform.app import create_app
from novel_platform.chat import page
from novel_platform.deduce import Answer
from novel_platform.deduce.push import Push
from novel_platform.errors import InvalidInput
from novel_platform.llm.models import Task
from novel_platform.storage import (
    author_notes,
    cardstore,
    changes,
    deduction,
    issues,
    kinds,
    lines,
    route,
    setting_edit,
    setting_view,
    timeline,
    turns,
)
from novel_platform.storage import setting_changes as sc
from novel_platform.storage.models import Card, ChangeRecord
from novel_platform.story_so_far import Recap
from novel_platform.writing.bundle import Material

# ---- 从空卡推完 ----


@pytest.mark.parametrize("mode", ["auto", "ask"])
def test_an_empty_card_is_pushed_to_its_ending(tale, mode):
    t = tale()
    job = t.push(mode)

    assert (job["state"], job["error"]) == ("done", "")
    assert [x["n"] for x in t.steps] == list(range(1, 13))
    assert all(x["choice"] and x["done"] is not None and x["registered"] for x in t.steps)
    assert t.steps[0]["options"] and not t.steps[1]["event"]  # 平常的一步没有变故，也没有灰路
    assert t.route.affected() == {}
    assert t.look["aims"]["recap"] == "岑野是个摆渡的\n\n他过了江。"
    assert t.account["steps"] == list(range(1, 13))
    assert (
        t.teller.count("deduce_think", "deduce_result", "review_step") == 25
    )  # 每步想和写两次，只有说到了的那一步再单独看一次


def test_pushing_needs_an_opening_an_ending_and_a_pace(tale):
    t = tale()
    assert t.look["missing"] == ["起点", "终点", "节奏"]
    with pytest.raises(InvalidInput, match="还差：节奏"):
        deduce.start(t.svc, t.nid, t.card, mode="auto", aims={"opening": "甲", "endpoint": "乙"})
    assert t.look["run"] is None
    assert t.look["aims"]["endpoint"] == ""  # 没开始，填的也不留半截
    assert t.svc.jobs.holder(t.nid, t.card) is None


def test_pushing_a_few_steps_stops_there_and_can_go_on(tale):
    t = tale()
    t.push(steps=3)
    assert len(t.steps) == 3
    assert t.account["short"] == ""
    assert t.look["aims"]["recap"] == ""  # 没到终点不写梗概
    t.push()
    assert len(t.steps) == 12


def test_pushing_to_something_he_named_stops_there_without_ending_the_card(tale):
    """他说推到哪件事，每一步都照着那段话想、审；到了就停，这张卡还没到终点，接着能往后推。"""
    t = tale(ends_at=3)
    t.push(until="营地被灭，他逃出去，快遇见精灵领主时停")
    assert len(t.steps) == 3 and t.account["short"] == ""
    for role in ("deduce_think", "deduce_result", "review_step"):
        assert "快遇见精灵领主时停" in t.teller.heard(role, 3)
    assert t.look["aims"]["recap"] == "" and t.look["aims"]["endpoint"] == AIMS["endpoint"]
    t.teller.ends_at = 5
    t.push()
    assert len(t.steps) == 5 and "精灵领主" not in t.teller.heard("deduce_think", 5)
    assert t.look["aims"]["recap"]


def test_changing_course_halfway_still_stops_where_he_said(tale):
    t = tale({("deduce_think", 2): thought("桥断了", 走向不同=True)}, ends_at=3)
    t.stop(t.push("ask", until="快遇见精灵领主时停"))
    t.reroute(1)
    assert len(t.steps) == 3 and "快遇见精灵领主时停" in t.teller.heard("deduce_think", 3)
    assert t.look["aims"]["recap"] == ""


def test_a_card_never_grows_past_the_limit(tale):
    t = tale(ends_at=99)
    t.push()
    assert len(t.steps) == 30
    assert "还没到终点" in t.account["text"]
    with pytest.raises(InvalidInput, match="已经有 30 步"):
        t.push()


def test_the_two_agents_use_their_own_models_and_the_reviewer_never_sees_the_reasons(tale):
    ways = [{"做法": "绕路", "会怎样": "多花两天", "为什么": "心里的盘算"}, {"做法": "硬闯"}]
    t = tale({("deduce_think", 1): thought("桥断了") | {"怎么办": ways}}, ends_at=1)
    t.push(steps=1)
    assert set(t.models.asked) == {Task.PLOT, Task.REVIEW}
    seen = t.teller.heard("review_step", 1)
    assert "绕路" in seen
    assert "心里的盘算" not in seen
    assert "多花两天" not in seen


# ---- 模型写错了 ----


def test_a_wrong_reply_is_sent_back_with_the_reason_and_leaves_nothing_behind(tale):
    broke = outcome(变化=[{"谁": "岑野", "栏": "资源", "什么": "银币", "增减": -50}], 新东西=[new("老葛")])
    fixed = outcome(变化=[{"谁": "岑野", "栏": "资源", "什么": "银币", "增减": -20}])
    t = tale({("deduce_result", 1): [broke, fixed]})
    t.push(steps=1)
    assert "这时只有 30" in t.teller.heard("deduce_result", 1)
    assert "老葛" not in t.settings()
    assert next(x["amount"] for x in t.route.holdings(1) if x["name"] == "银币") == 10


@pytest.mark.parametrize(
    ("wrong", "reason"),
    [
        (outcome(变化=[{"谁": "没登记的人", "栏": "状态", "什么": "受伤"}]), "没有「没登记的人」这个人物"),
        (outcome(用到=["宝剑"]), "用到的「宝剑」此刻手里没有。手里有：岑野的银币"),
        (outcome(收了=["F9"]), "没有「F9」这笔伏笔"),
        (outcome(新情况="天黑了"), "新情况是好是坏"),
    ],
)
def test_what_the_program_refuses(tale, wrong, reason):
    t = tale({("deduce_result", 1): [wrong, outcome()]})
    assert t.push(steps=1)["state"] == "done"
    assert reason in t.teller.heard("deduce_result", 1)


def test_a_failure_stops_both_modes_and_retrying_goes_on_from_that_step(tale):
    t = tale({("deduce_result", 3): ["不是 JSON"] * 3})
    job = t.push("auto")
    assert (job["state"], job["detail"]["n"]) == ("failed", 3)
    assert [x["result"] for x in t.steps] == ["第1步的结果", "第2步的结果", ""]
    before = t.steps[2]["id"]
    assert t.resume()["state"] == "done"
    assert t.steps[2]["id"] == before
    assert len(t.steps) == 12


# ---- 停、重启、同时 ----


def test_stopped_at_step_five_a_reopened_program_goes_on_from_six(tale):
    t = tale(hold_on=("deduce_think", 6))
    job = deduce.start(t.svc, t.nid, t.card, mode="auto", aims=AIMS)
    assert t.teller.reached.wait(10)
    assert t.stop(job)["state"] == "stopped"
    t.teller.release.set()
    first = t.steps
    assert len(first) == 5

    t.open()
    assert t.look["job"]["state"] == "stopped"
    t.resume()
    assert len(t.steps) == 12
    assert [x["id"] for x in t.steps[:5]] == [x["id"] for x in first]
    assert [x["result"] for x in t.steps[:5]] == [x["result"] for x in first]


def test_an_old_thread_waking_up_writes_nothing(tale):
    t = tale(hold_on=("deduce_result", 2))
    job = deduce.start(t.svc, t.nid, t.card, mode="auto", aims=AIMS)
    assert t.teller.reached.wait(10)
    t.stop(job)
    held = t.dump()
    t.teller.release.set()
    time.sleep(0.2)
    assert t.dump() == held
    assert (t.steps[1]["choice"] != "", t.steps[1]["done"]) == (True, None)


def test_a_program_that_was_killed_shows_interrupted_and_can_go_on(tale):
    t = tale(hold_on=("deduce_result", 4))
    deduce.start(t.svc, t.nid, t.card, mode="auto", aims=AIMS)
    assert t.teller.reached.wait(10)
    dead = t.svc  # 不叫停、不收场，直接当它没了
    t.open()
    assert t.look["job"]["state"] == "interrupted"
    t.resume()
    assert len(t.steps) == 12
    t.teller.release.set()
    builders.finish_jobs(dead, t.nid)
    assert len(t.steps) == 12


def test_stopping_after_the_choice_does_not_ask_again(tale):
    t = tale({("deduce_think", 1): thought("桥断了", 走向不同=True)}, hold_on=("deduce_result", 1))
    job = t.push("ask", steps=1)
    question = job["detail"]["question"]
    deduce.answer(t.svc, t.nid, t.card, question["id"], Answer(question["options"][1]["key"]))
    assert t.teller.reached.wait(10)
    t.stop(job)
    t.teller.release.set()
    assert t.resume()["state"] == "done"
    assert (t.steps[0]["choice"], t.steps[0]["choice_by"]) == ("硬闯", "user")
    assert t.teller.count("deduce_think") == 1


def test_answering_twice_pushes_once(tale):
    t = tale({("deduce_think", 1): thought("桥断了", 走向不同=True)})
    job = t.push("ask", steps=1)
    t.answer(job, job["detail"]["question"]["options"][0]["key"])
    with pytest.raises(InvalidInput, match="没有在等回答"):
        t.answer(job, job["detail"]["question"]["options"][0]["key"])
    assert t.teller.count("deduce_result") == 1


def test_stopped_while_waiting_the_question_is_asked_again(tale):
    t = tale({("deduce_think", 1): thought("桥断了", 走向不同=True)})
    old = t.push("ask", steps=1)
    t.stop(old)
    job = t.resume()
    assert job["state"] == "waiting"
    assert t.teller.count("deduce_think") == 1  # 不重新想，只重新问
    with pytest.raises(InvalidInput, match="已经答过"):
        deduce.answer(t.svc, t.nid, t.card, old["detail"]["question"]["id"], Answer("skip"))
    assert t.answer(job, "skip")["state"] == "done"
    assert t.steps[0]["choice_by"] == "ai"


def test_one_way_only_is_not_a_choice_to_ask_about(tale):
    """AI 只想出一条路，却说走向会不同：没什么可选的，直接往下推。"""
    t = tale({("deduce_think", 1): thought("", ways=("跟着去营地",), 走向不同=True)})
    assert t.push("ask", steps=1)["state"] == "done"
    assert t.steps[0]["choice"] == "跟着去营地"


def test_switching_to_never_asking_picks_for_the_author(tale):
    t = tale({("deduce_think", 1): thought("桥断了", 走向不同=True)})
    t.stop(t.push("ask", steps=1))
    assert t.resume(mode="auto")["state"] == "done"
    assert [x["choice"] for x in t.account["picked"]] == ["绕路"]


def test_what_the_author_says_meanwhile_reaches_the_next_step(tale):
    t = tale(hold_on=("deduce_result", 2))
    job = deduce.start(t.svc, t.nid, t.card, mode="auto", steps=3, aims=AIMS)
    assert t.teller.reached.wait(10)
    deduce.say(t.svc, t.nid, t.card, "别让他受伤")
    t.teller.release.set()
    t.wait(job)
    assert "别让他受伤" not in t.teller.heard("deduce_think", 2)
    assert "推到第 2 步时说：别让他受伤" in t.teller.heard("deduce_think", 3)
    with pytest.raises(InvalidInput, match="还没有推演过"):
        deduce.say(t.svc, t.nid, builders.card(t.root, t.nid), "再来")


def test_another_card_is_free_while_this_one_waits(tale):
    t = tale({("deduce_think", 1): thought("桥断了", 走向不同=True)})
    assert t.push("ask")["state"] == "waiting"
    t.svc.ensure_card_free(t.nid, builders.card(t.root, t.nid))
    with pytest.raises(InvalidInput, match="推演「过江」停在第 1 步，等你选"):
        t.svc.ensure_card_free(t.nid, t.card)


# ---- 两种模式 ----

STOPS = {
    ("deduce_think", 1): thought("有人打听他爹", 线="爹的下落", 新线="找到他爹", 新东西=[new("老葛")]),
    ("deduce_think", 2): thought("关口要路引", 新东西=[new("路引", "规则", "没有路引不能过关", hinders=True)]),
    ("deduce_think", 3): thought("桥断了", 走向不同=True),
}


def test_key_moments_stop_four_times(tale):
    t = tale(STOPS)
    job = t.push("ask")
    asked = []
    while job["state"] == "waiting":
        question = job["detail"]["question"]
        asked.append((question["about"], question["place"]))
        job = t.answer(job, question["options"][0]["key"])
    assert asked == [("new", "第 1 步"), ("new", "第 2 步"), ("way", "第 3 步"), ("ingest", "收尾")]
    assert job["state"] == "done"
    assert t.settings() == {"岑野": False, "老葛": False, "路引": False}
    assert [(x["name"], x["state"]) for x in lines.list_lines(t.root, t.nid)] == [("爹的下落", "")]


def test_never_asking_takes_everything_in_and_accounts_for_it(tale):
    t = tale(STOPS)
    assert t.push("auto")["state"] == "done"
    assert t.settings() == {"岑野": False, "老葛": False, "路引": False}
    assert t.account["kept"] == ["老葛", "路引", "爹的下落"]
    assert [(x["n"], x["choice"]) for x in t.account["picked"]] == [(3, "绕路")]
    assert t.account["text"] == "推好了 12 步；替你选了 1 处走向；收进设定：老葛、路引、爹的下落。"


@pytest.mark.parametrize("n", [1, 2])
def test_refusing_a_new_line_or_rule_thinks_up_another_event(tale, n):
    t = tale({("deduce_think", 1): [STOPS["deduce_think", n], thought("船漏了")]})
    job = t.push("ask", steps=1)
    job = t.answer(job, "no", text="太老套")
    assert job["state"] == "done"
    assert t.steps[0]["event"] == "船漏了"
    assert t.settings() == {"岑野": False}
    assert lines.list_lines(t.root, t.nid) == []
    assert "太老套" in t.teller.heard("deduce_think", 1)
    assert "作者不要" in t.teller.heard("deduce_think", 1)


def test_the_author_can_write_his_own_way_or_refuse_them_all(tale):
    t = tale(
        {
            ("deduce_think", 1): [
                thought("桥断了", 走向不同=True),
                thought("桥断了", ways=("飞过去", "等"), 走向不同=True),
            ]
        }
    )
    job = t.answer(t.push("ask", steps=1), "own", text="都不要")
    assert [x["text"] for x in job["detail"]["question"]["options"]] == ["飞过去", "等"]
    t.answer(job, "own", text="游过去", reason="他水性好")
    step = t.steps[0]
    assert (step["choice"], step["choice_by"], step["choice_why"]) == ("游过去", "user", "他水性好")
    assert [x["text"] for x in step["options"]] == ["飞过去", "等"]


def test_unwanted_things_become_a_problem_on_the_steps_that_use_them(tale):
    t = tale({("deduce_result", 1): outcome("老葛放行", 新东西=[new("老葛"), new("小满")])})
    job = t.push("ask", steps=2)
    items = job["detail"]["question"]["items"]
    assert [(x["name"], x["kind"], x["steps"]) for x in items] == [("老葛", "人物", [1]), ("小满", "人物", [1])]
    t.answer(job, "no", picks=[items[0]["ref"]])
    assert t.settings() == {"岑野": False, "小满": True}
    assert [x["text"] for x in t.issues()] == ["作者不要「老葛」，这一步还在用它"]


# ---- 一步怎么来的 ----


def test_a_twist_searches_for_techniques_and_plain_steps_do_not(tale, monkeypatch, tmp_path, fake_embedder):
    monkeypatch.setenv("SKILLS_DIR", str(tmp_path / "skills"))
    for n in range(5):
        write_skill(tmp_path / "skills", f"技巧{n}")
    t = tale({("deduce_think", 3): {"要意外": True}})
    t.push()
    assert len(fake_embedder.queries) == 2  # 出变故的那一步一次，整张图审精彩一次
    assert t.teller.heard("deduce_twist", 3).count("的主旨") == 3
    assert t.steps[2]["event"] == "第3件事"
    assert t.teller.count("deduce_twist") == 1


def test_without_techniques_a_twist_still_works(tale):
    t = tale({("deduce_think", 1): {"要意外": True}})
    assert t.push(steps=1)["state"] == "done"
    assert "写作技巧\n" not in t.teller.heard("deduce_twist", 1)


def test_the_model_can_ask_for_the_whole_text_of_a_setting(tale):
    t = tale({("deduce_think", 1): [{"想看": ["灰河镇"]}, thought("桥断了")]})
    builders.entry(t.root, t.nid, kinds.PLACE, "灰河镇", intro="一座小镇", rules=["夜里不许点灯"])
    t.push(steps=1)
    first, second = (text for role, _, text in t.teller.told if role == "deduce_think")
    assert "夜里不许点灯" not in first
    assert "一座小镇" in first
    assert "夜里不许点灯" in second


def test_a_foreseeable_event_is_rethought_once_or_only_marked(tale):
    natural = {"问题": [fault("第1件事", "他早料到了", 哪一问="变故")]}
    t = tale({("review_step", 1): [natural, natural]}, ends_at=1)
    t.push("auto", steps=1)
    assert t.teller.count("deduce_think") == 2
    assert "他早料到了" in t.teller.heard("deduce_think", 1)
    assert t.steps[0]["natural"] == "他早料到了"

    other = tale({("review_step", 1): natural}, ends_at=1)
    other.push("ask", steps=1)
    assert other.teller.count("deduce_think") == 1
    assert other.steps[0]["natural"] == "他早料到了"


def test_a_result_that_does_not_follow_is_rewritten_once(tale):
    wrong = {"问题": [fault("第1步的结果", "和选择没关系", 哪一问="结果")]}
    t = tale(
        {
            ("review_step", 1): [wrong],
            ("deduce_result", 1): [outcome("第1步的结果", 到了=True), outcome("船家点头", 到了=True)],
        },
        ends_at=1,
    )
    t.push(steps=1)
    assert t.steps[0]["result"] == "船家点头"
    assert "和选择没关系" in t.teller.heard("deduce_result", 1)
    assert t.issues() == []


def test_an_opinion_must_quote_the_step(tale):
    made_up = {"问题": [fault("图上没有的字", 哪一问="结果")]}
    t = tale({("review_step", 1): [made_up, made_up]}, ends_at=1)
    t.push(steps=1)
    assert t.teller.count("review_step") == 2
    assert t.teller.count("deduce_result") == 1


def test_the_ending_counts_only_when_the_reviewer_agrees(tale):
    not_yet = {"问题": [fault("第2步的结果", "人还在江这边", 哪一问="终点")]}
    t = tale({("review_step", 2): not_yet}, ends_at=2)
    t.push()
    assert len(t.steps) == 3
    assert "人还在江这边" in t.teller.heard("deduce_think", 3)


def test_seeds_are_planted_and_collected_on_steps(tale):
    t = tale({("deduce_result", 1): [outcome(埋下=["缺了口的刀"])], ("deduce_result", 3): [outcome(收了=["F1"])]})
    t.push(steps=3)
    assert [x["what"] for x in t.steps[0]["plants"]] == ["缺了口的刀"]
    assert t.steps[2]["closes"] == t.steps[0]["plants"]
    assert "F1 缺了口的刀" in t.teller.heard("deduce_think", 2)
    t.reroute(3, choice="不管它")
    assert t.steps[2]["closes"] == []
    t.reroute(1, choice="别的走法")
    assert builders.all_seeds(t.root, t.nid) == []


# ---- 改走向、接回 ----


def test_changing_step_four_and_rejoining_at_nine(tale):
    t = tale()
    t.push()
    old, before = t.steps, t.teller.count("review_rejoin", "review_route")
    seen = deduce.preview(t.root, t.nid, t.card, old[3]["id"], old[8]["id"])
    assert (seen["steps"], [x["id"] for x in seen["affected"]]) == ([4, 5, 6, 7, 8], [old[8]["id"]])

    t.teller.ends_at = 8  # 第 8 步接上
    assert t.reroute(4, back=9, choice="硬走", why="太顺了")["state"] == "done"
    now = t.steps
    keep = ("id", "event", "choice", "result", "uses", "changes")
    assert [{k: x[k] for k in keep} for x in now[8:]] == [{k: x[k] for k in keep} for x in old[8:]]
    assert [x["id"] for x in now[:4]] == [x["id"] for x in old[:4]]
    assert not {x["id"] for x in now[4:8]} & {x["id"] for x in old}
    assert t.teller.count("review_rejoin", "review_route") == before + 1
    assert t.route.affected() == {}
    assert (now[3]["choice"], now[3]["choice_by"], now[3]["choice_why"]) == ("硬走", "user", "太顺了")
    assert old[3]["choice"] in [x["text"] for x in now[3]["options"]]
    assert old[5]["choice"] in [x["text"] for x in now[5]["options"]] + [now[5]["choice"]]
    told = t.teller.heard("deduce_think", 5)
    assert "太顺了" in told
    assert "要接上后面定好的这一步：第9件事" in told
    assert t.account["steps"] == [4, 5, 6, 7, 8]


def test_a_step_that_no_longer_holds_is_fixed_or_asked_about(tale):
    bad = {"说不通": [fault("第9件事", "没有人告诉他", 步=9)]}
    t = tale({("review_rejoin", 0): [bad]})
    t.push()
    old = t.steps
    t.teller.ends_at = 8
    t.reroute(4, back=9, choice="硬走")
    assert [x["text"] for x in t.account["fixed"]] == ["没有人告诉他"]
    assert t.steps[8]["id"] != old[8]["id"]
    assert t.steps[9]["id"] == old[9]["id"]

    t.teller.odd["review_rejoin", 0] = [{"说不通": [fault("第9件事", "又对不上", 步=9)]}]
    job = t.reroute(4, back=9, choice="再换", mode="ask")
    assert job["detail"]["question"]["body"] == "又对不上"
    assert list(t.route.affected()) == [t.steps[8]["id"]]  # 说不通的标记还在，等作者定
    t.answer(job, "ignore")
    assert t.issues() == []


def test_adding_an_event_between_two_steps(tale):
    t = tale()
    t.push()
    old = t.steps
    t.teller.odd["deduce_think", 4] = thought("模型想改的", ways=("追", "算了"))
    t.teller.odd["deduce_result", 4] = outcome(到了=True)
    t.reroute(3, event="定金被人喝光了")
    now = t.steps
    assert [x["id"] for x in now if x["id"] in {y["id"] for y in old}] == [x["id"] for x in old]
    assert (now[3]["event"], now[3]["choice"], len(now)) == ("定金被人喝光了", "追", 13)
    assert "变故已经定了，照用：定金被人喝光了" in t.teller.heard("deduce_think", 4)


def test_an_unfinished_gap_is_continued_not_pushed_past(tale):
    t = tale()
    t.push()
    old = t.steps
    t.teller.hold_on = ("deduce_think", 6)
    ids = [x["id"] for x in old]
    job = deduce.reroute(t.svc, t.nid, t.card, ids[3], mode="auto", choice="硬走", rejoin_id=ids[8])
    assert t.teller.reached.wait(10)
    t.stop(job)
    t.teller.release.set()
    assert t.steps[5]["id"] == ids[8]
    assert ids[8] in t.route.affected()
    t.teller.ends_at = 7
    t.push()  # 没推完，再点开推就是接着那一次
    assert len(t.look["run"]["account"]["steps"]) == 4
    assert [x["id"] for x in t.steps][-4:] == ids[-4:]


@pytest.mark.parametrize("last", [9, 12])
def test_going_on_after_the_author_removed_the_step_to_rejoin(tale, last):
    """后面还有步就接那一步，没有了就推到终点。"""
    t = tale()
    t.push()
    ids = [x["id"] for x in t.steps]
    t.teller.hold_on = ("deduce_think", 6)
    job = deduce.reroute(t.svc, t.nid, t.card, ids[3], mode="auto", choice="硬走", rejoin_id=ids[8])
    assert t.teller.reached.wait(10)
    t.stop(job)
    t.teller.release.set()
    with changes.recording(t.root, t.nid, who="user"), t.session() as s:
        route.cut(s, ids[8], ids[last - 1])
    assert t.resume()["state"] == "done"
    now = [x["id"] for x in t.steps]
    assert now[:5] != ids[:5]
    assert now[-(12 - last) :] == ids[last:] if last < 12 else len(now) == 12
    assert t.route.affected() == {}


def test_old_names_are_handed_over_when_repushing(tale):
    knife = outcome(变化=[{"谁": "岑野", "栏": "资源", "什么": "猎刀", "变成": "一把旧猎刀"}])
    t = tale({("deduce_result", 5): [knife, knife]})
    t.push(steps=7)
    t.reroute(5, back=7)
    assert "岑野的猎刀" in t.teller.heard("deduce_think", 5)
    assert "猎刀" in [x["name"] for x in t.route.holdings(7)]


# ---- 整张图 ----

HOLE = {"漏洞": [fault("第5件事", "明明可以坐船", 步=5)], "可以更好": [fault("第7件事", "对手太弱", 步=7)]}


def test_holes_are_fixed_and_checked_again(tale):
    t = tale({("review_route", 0): [HOLE]})
    t.push()
    assert t.account["fixed"] == [{"n": 5, "text": "明明可以坐船", "checked": True}]
    assert "有问题重推了 1 处；" in t.account["text"]
    assert t.teller.count("review_route") == 2
    assert len(t.steps) == 12
    assert "明明可以坐船" in t.teller.heard("deduce_think", 5)
    assert "对手太弱" in [x["text"] for x in t.issues(weak=True)]
    assert t.issues() == []


def test_holes_are_worked_on_for_two_rounds_at_most(tale):
    t = tale({("review_route", 0): [HOLE] * 9})
    t.push()
    assert t.teller.count("review_route") == 2
    assert t.account["fixed"] == [{"n": 5, "text": "明明可以坐船", "checked": False}]  # 同一处修了两回只算一处
    assert "有问题重推了 1 处，其中 1 处改完没再审" in t.account["text"]


def test_the_author_settles_each_hole_one_of_three_ways(tale):
    holes = {"漏洞": [fault(f"第{n}件事", f"问题{n}", 步=n) for n in (3, 5, 7)], "可以更好": []}
    t = tale({("review_route", 0): [holes, holes]})
    job = t.push("ask")
    for key in ("fix", "line", "ignore"):  # 第 3 步解决，第 5 步留作故事线，第 7 步忽略
        assert job["detail"]["question"]["about"] == "issue"
        old = t.steps
        job = t.answer(job, key)
        assert (t.steps[2]["id"] != old[2]["id"]) == (key == "fix")
    # 第二轮又查出同样三个：留作线的、忽略过的不再问
    assert job["detail"]["question"]["body"] == "问题3"
    job = t.answer(job, "ignore")
    assert job["state"] == "done"
    assert [(x["name"], x["state"]) for x in lines.list_lines(t.root, t.nid)] == [("问题5", "candidate")]
    assert t.issues() == []


def test_a_problem_can_be_solved_later_too(tale):
    t = tale()
    t.push()
    old = t.steps
    with t.session() as s:
        found = issues.add(s, "漏洞", "他哪来的船", step_id=old[4]["id"], quote="第5件事")
    t.teller.ends_at = 5
    t.wait(deduce.solve(t.svc, t.nid, found, mode="ask", wish="让他借一条"))
    assert "让他借一条" in t.teller.heard("deduce_think", 5)
    assert (t.steps[4]["id"] != old[4]["id"], t.steps[5]["id"]) == (True, old[5]["id"])
    assert t.issues() == []


def test_steps_the_author_wrote_are_not_replaced_behind_his_back(tale):
    t = tale({("deduce_think", 5): thought("第5件事", 走向不同=True)})
    job = t.push("ask")
    t.teller.odd["review_route", 0] = [HOLE]
    with t.session() as s:
        deduction.runs(s, t.card)[0].mode = "auto"  # 他答完就改成完全不问
    t.answer(job, "own", text="自己写的走法")
    assert t.steps[4]["choice"] == "自己写的走法"
    assert [x["text"] for x in t.account["left"]] == ["明明可以坐船"]


# ---- 撤销 ----


def test_undoing_a_push_brings_everything_back(tale):
    t = tale(STOPS)
    t.teller.odd["review_route", 0] = [HOLE]
    before = t.dump()
    t.push("auto")
    run = t.look["run"]["id"]
    assert t.svc.undo_change(t.nid, run) == {"done": True, "lost": [], "kept": []}
    assert t.dump() == before
    assert t.look["run"]["undone"]
    assert t.svc.undo_change(t.nid, run, back=True)["done"]
    assert len(t.steps) == 12


def test_answers_and_stops_belong_to_the_same_change(tale):
    t = tale(STOPS)
    before = t.dump()
    job = t.push("ask")
    with pytest.raises(InvalidInput, match="停在第 1 步"):
        t.svc.undo_change(t.nid, t.look["run"]["id"])
    t.stop(t.answer(job, "yes"))
    job = t.resume()
    while job["state"] == "waiting":
        job = t.answer(job, job["detail"]["question"]["options"][0]["key"])
    t.svc.undo_change(t.nid, t.look["run"]["id"])
    assert t.dump() == before
    with pytest.raises(InvalidInput):
        t.resume()


def test_taking_back_a_chat_message_leaves_the_route_alone(tale):
    t = tale()
    with turns.during("talk", "said-1"):
        t.push(steps=2)
    with t.session() as s:
        rows = [(x.kind, x.turn_id) for x in s.scalars(select(ChangeRecord))]
    assert rows == [("deduce", "")]


def test_undoing_says_what_the_author_changed_since(tale):
    t = tale()
    t.push(steps=2)
    run = t.look["run"]["id"]
    with changes.recording(t.root, t.nid, who="user"), t.session() as s:
        route.edit_step(s, t.steps[1]["id"], {"result": "作者改的"}, "user")
    asked = t.svc.undo_change(t.nid, run)
    assert not asked["done"]
    assert asked["lost"]
    assert len(t.steps) == 2
    assert t.svc.undo_change(t.nid, run, confirm=True)["done"]
    assert t.steps == []


def test_two_pushes_are_undone_from_the_last(tale):
    t = tale()
    t.push(steps=3)
    first = t.look["run"]["id"]
    t.reroute(2)
    with pytest.raises(InvalidInput, match="先撤销后面那次「改走向重推「过江」，第 2～12 步」"):
        t.svc.undo_change(t.nid, first)


# ---- 前后的卡 ----


def test_what_the_last_card_gained_is_in_hand_before_it_is_written(tale):
    gain = [
        {"谁": "岑野", "栏": "资源", "什么": "银币", "增减": -10},
        {"谁": "岑野", "栏": "知道", "什么": "桥是人拆的"},
    ]
    t = tale({("deduce_result", 1): outcome(变化=gain)})
    t.push(steps=1)
    second = builders.card(t.root, t.nid, body="# 下一张\n接着走")

    def held() -> dict:
        with t.session() as s:
            return {x["name"]: x["amount"] for x in route.read(s, second).holdings(0)}

    assert held() == {"银币": 20, "桥是人拆的": None}
    chapter = builders.chapter(t.root, t.nid, t.card)
    with t.session() as s:
        route.set_chapters(s, t.card, {chapter: [t.steps[0]["id"]]})
        item = next(x for x in setting_view.read(s, setting_view.PLAN, timeline.after_chapter(chapter)).people)[
            "items"
        ][0]
        change = sc.add(s, item["ref"], sc.NOW, chapter, delta=-10, pending=True)
    assert held()["银币"] == 20  # 写成了正文，还没点头：仍照打算的算
    with t.session() as s:
        setting_edit.accept(s, change)
    assert held()["银币"] == 20  # 点过头：正文那边算过了，不重复扣


def test_new_settings_are_held_against_earlier_cards(tale):
    t = tale({("deduce_result", 1): outcome("他进了灰河镇")})
    builders.entry(t.root, t.nid, kinds.PLACE, "灰河镇", intro="一座小镇")
    t.push(steps=2)
    first, plain = t.steps
    t.card = builders.card(t.root, t.nid, body="# 第二张\n回镇上")
    curfew = new("宵禁", "规则", "灰河镇入夜不许进出")
    t.teller.odd |= {
        ("deduce_result", 1): outcome("赶上宵禁", 新东西=[curfew]),
        ("review_clash", 0): {"对不上": [fault("他进了灰河镇", "那时已经入夜", 步="A1")]},
    }
    t.push(steps=1)
    sent = t.teller.heard("review_clash", 0)
    assert "灰河镇入夜不许进出" in sent
    assert "他进了灰河镇" in sent
    assert plain["choice"] not in sent  # 没用到相关设定的步不看
    with t.session() as s:
        assert [(x["step_id"], x["text"]) for x in issues.unsolved(s) if not x["weak"]] == [
            (first["id"], "那时已经入夜")
        ]


def test_card_ideas(tale):
    t = tale()
    with t.session() as s:
        author_notes.add(s, "no", "不要恐怖片")
    ideas = deduce.card_ideas(t.svc, t.nid, wish="想要轻松点", given=["点子1"])
    two, three = {"text": "点子2", "hook": "看点2"}, {"text": "点子3", "hook": "看点3"}
    assert ideas == {"ideas": [two, three], "skills": []}
    sent = t.teller.heard("card_ideas", 0)
    assert all(x in sent for x in ("不要恐怖片", "想要轻松点", "岑野", "他要过江"))


# ---- 材料 ----


def test_the_start_of_what_is_sent_stays_the_same_step_after_step(tale):
    t = tale(STOPS)
    builders.entry(t.root, t.nid, kinds.LAW, "渡河税", intro="过江要交税", rules=["见人收三枚银币"])
    t.push()
    for role in ("deduce_think", "deduce_result", "review_step"):
        sent = [text for r, _, text in t.teller.told if r == role]
        for one, following in pairwise(sent):
            head = one[: one.index("## 到现在为止")]
            assert following.startswith(head)
        assert "见人收三枚银币" in head


def test_the_whole_way_through_the_web_interface(tale):
    """接口一整条：开推、现状、路线图、回答、撤销。开推和回答都走待处理。"""
    t = tale(STOPS)
    web = TestClient(create_app(t.svc), raise_server_exceptions=False)
    base = f"/api/novels/{t.nid}"
    push = f"{base}/cards/{t.card}/push"
    start = f"{base}/inbox/push:{t.card}/act"
    assert web.post(start, json={"key": "yes"}).status_code == 400  # 起点、终点、节奏还没有
    aims = {"key": "yes", "origin": AIMS["opening"], "ending": AIMS["endpoint"], "pace": AIMS["pace"]}
    job = web.post(start, json=aims).json()["job"]
    assert web.post(start, json=aims).status_code == 409
    for _ in range(4):
        question = t.wait(job)["detail"]["question"]
        reply = web.post(f"{base}/inbox/ask:{question['id']}/act", json={"key": question["options"][0]["key"]})
        assert reply.status_code == 200
    t.wait(job)
    look = web.get(push).json()
    assert (look["job"]["state"], look["run"]["account"]["left"]) == ("done", [])
    found = web.get(f"{base}/cards/{t.card}/route").json()
    assert (len(found["steps"]), found["affected"]) == (12, {})
    seen = web.get(f"{push}/preview", params={"step_id": found["steps"][3]["id"]}).json()
    assert seen["steps"] == list(range(4, 13))
    assert web.post(f"{base}/changes/{look['run']['id']}/undo").json()["done"]
    assert web.get(f"{base}/cards/{t.card}/route").json()["steps"] == []


# ---- 问和答：说清楚了才算 ----

BOTH = thought(
    "关口要路引",
    走向不同=True,
    线="爹的下落",
    新线="找到他爹",
    新东西=[new("路引", "规则", "没有不能过", hinders=True)],
)


def test_a_choice_that_also_brings_a_rule_and_a_line_is_one_question(tale):
    t = tale({("deduce_think", 1): BOTH})
    job = t.push("ask", steps=1)
    question = job["detail"]["question"]
    assert question["about"] == "way"
    assert [(x["kind"], x["name"], x["text"]) for x in question["adds"]] == [
        ("力量与规则", "路引", "没有不能过"),
        ("故事线", "爹的下落", "找到他爹"),
    ]
    assert [x["text"] for x in question["options"]] == ["绕路", "硬闯", "换一件事"]
    assert t.answer(job, question["options"][1]["key"])["state"] == "done"  # 选了路就是要了
    assert t.steps[0]["choice"] == "硬闯"
    assert t.settings()["路引"] is False
    assert [x["state"] for x in lines.list_lines(t.root, t.nid)] == [""]


def test_another_event_refuses_all_it_would_have_added(tale):
    t = tale({("deduce_think", 1): [BOTH, thought("船漏了")]})
    assert t.answer(t.push("ask", steps=1), "no", text="别老是查路引")["state"] == "done"
    assert (t.steps[0]["event"], t.settings(), lines.list_lines(t.root, t.nid)) == ("船漏了", {"岑野": False}, [])
    assert "别老是查路引" in t.teller.heard("deduce_think", 1)


@pytest.mark.parametrize("key", ["own", "skip"])
def test_typed_words_never_count_as_yes_or_no(tale, key):
    t = tale({("deduce_think", 1): STOPS["deduce_think", 2]})
    job = t.push("ask", steps=1)
    assert (job["detail"]["question"]["free_text"], job["detail"]["question"]["note"]) == (False, True)
    with pytest.raises(InvalidInput, match="请点一个选项"):
        t.answer(job, key, text="好的")
    assert t.svc.jobs.read(t.nid, job["id"])["state"] == "waiting"  # 问题还摆着
    assert t.settings()["路引"] is True


def test_words_added_to_a_yes_are_used(tale):
    t = tale({("deduce_think", 1): STOPS["deduce_think", 2]})
    t.answer(t.push("ask", steps=1), "yes", text="只在夜里查")
    assert "没有路引不能过关（作者补充：只在夜里查）" in t.teller.heard("deduce_result", 1)
    assert "推到第 1 步时说：只在夜里查" in t.teller.heard("deduce_result", 1)


def test_what_was_refused_is_not_brought_up_again(tale):
    again = [STOPS["deduce_think", 2], STOPS["deduce_think", 2], thought("船漏了")]
    t = tale({("deduce_think", 1): again})
    t.answer(t.push("ask", steps=1), "no")
    assert t.steps[0]["event"] == "船漏了"
    assert "作者说过不要「路引」" in t.teller.heard("deduce_think", 1)


# ---- 没推完又来一次 ----


def test_pushing_again_goes_on_with_the_unfinished_one(tale):
    t = tale({("deduce_think", 1): BOTH})
    t.stop(t.push("ask", steps=1))
    run = t.look["run"]
    assert (run["unfinished"], run["undone"]) == (True, False)
    job = t.push("ask", steps=2)
    assert (job["state"], job["detail"]["question"]["about"]) == ("waiting", "way")  # 该他选的还是问他
    assert t.look["run"]["id"] == run["id"]
    assert t.answer(job, job["detail"]["question"]["options"][0]["key"])["state"] == "done"
    assert len(t.steps) == 2


def test_changing_course_takes_over_what_the_last_one_left(tale):
    t = tale(
        {
            ("deduce_think", 1): thought("a", 线="爹的下落", 新线="找到他爹"),
            ("deduce_think", 3): thought("桥断了", 走向不同=True),
        }
    )
    t.stop(t.answer(t.push("ask"), "yes"))  # 收下新线以后，停在第 3 步选路
    t.teller.odd["deduce_think", 2] = thought("船漏了", 走向不同=True, 线="旧账", 新线="还清")
    job = t.reroute(2, mode="ask")
    assert job["detail"]["question"]["body"] == "船漏了"  # 上一次的问题收掉了，这一次照样问得出
    t.stop(job)
    t.teller.odd.clear()
    t.reroute(1, back=2, mode="auto")
    assert {x["name"]: x["state"] for x in lines.list_lines(t.root, t.nid)} == {"爹的下落": "", "旧账": ""}


def test_a_deleted_card_takes_its_unanswered_lines_along(tale):
    t = tale({("deduce_think", 1): BOTH})
    t.push("ask")
    t.svc.delete_card(t.nid, t.card)
    assert lines.list_lines(t.root, t.nid) == []


def _drop_line(root, nid, line_id):
    builders.do(root, nid, lines.remove, line_id)


@pytest.mark.parametrize("act", [lines.accept, lines.reject, _drop_line])
def test_a_line_settled_elsewhere_meanwhile_is_no_trouble(tale, act):
    t = tale({("deduce_think", 1): thought("a", 线="爹的下落", 新线="找到他爹")}, hold_on=("deduce_think", 3))
    job = deduce.start(t.svc, t.nid, t.card, mode="auto", steps=3, aims=AIMS)
    assert t.teller.reached.wait(10)
    t.stop(job)
    t.teller.release.set()
    act(t.root, t.nid, lines.list_lines(t.root, t.nid)[0]["id"])
    assert t.resume()["state"] == "done"


def test_past_the_ending_there_is_nothing_to_push(tale):
    t = tale()
    t.push()
    with pytest.raises(InvalidInput, match="已经推到终点了"):
        t.push()
    t.wait(deduce.start(t.svc, t.nid, t.card, mode="auto", aims={"endpoint": "回到老家"}))
    assert len(t.steps) == 13


# ---- 不许没完没了 ----


def test_a_choice_the_author_cleared_is_thought_up_and_asked_again(tale):
    t = tale(hold_on=("deduce_result", 1))
    job = deduce.start(t.svc, t.nid, t.card, mode="auto", steps=1, aims=AIMS)
    assert t.teller.reached.wait(10)
    t.stop(job)
    t.teller.release.set()
    with changes.recording(t.root, t.nid, who="user"), t.session() as s:
        route.edit_step(s, t.steps[0]["id"], {"choice": ""}, "user")
    assert t.resume()["state"] == "done"
    assert (t.steps[0]["event"], t.steps[0]["choice"]) == ("第1件事", "绕路")
    assert t.teller.count("deduce_think") == 2


def test_an_event_the_author_adds_to_a_plain_step_does_not_block_it(tale):
    t = tale({("deduce_think", 1): thought(ways=["照常过"])}, hold_on=("deduce_result", 1))
    job = deduce.start(t.svc, t.nid, t.card, mode="auto", steps=1, aims=AIMS)
    assert t.teller.reached.wait(10)
    t.stop(job)
    t.teller.release.set()
    with changes.recording(t.root, t.nid, who="user"), t.session() as s:
        route.edit_step(s, t.steps[0]["id"], {"event": "下雨了"}, "user")
    assert t.resume()["state"] == "done"
    assert (t.steps[0]["event"], t.steps[0]["choice"]) == ("下雨了", "照常过")


def test_going_round_in_circles_is_cut_short(tale, monkeypatch):
    monkeypatch.setattr(Push, "_choose", lambda self, now: None)  # 选了等于没选
    t = tale()
    job = t.push()
    assert job["state"] == "failed"
    assert "原地打转" in job["error"]
    assert len(t.teller.told) == 1


def test_an_event_from_the_author_needs_two_ways(tale):
    two = thought("x", ways=("追", "算了")) | {"变故": ""}  # 变故是作者写的，模型不必再抄
    t = tale({("deduce_think", 3): [thought(ways=["照常过"]), two]})
    t.push(steps=2)
    assert t.reroute(2, event="定金被人喝光了")["state"] == "done"
    assert (t.steps[2]["event"], t.steps[2]["choice"]) == ("定金被人喝光了", "追")
    assert "怎么办要写 2～3 条" in t.teller.heard("deduce_think", 3)


# ---- 看得见的和交代得清的 ----


def test_the_last_reviews_see_the_rules_this_card_made(tale):
    rule = "离了身的影子只有本人能认出来，哪怕是至亲站在跟前，伸手去摸，摸到的也只是一片凉，谁都不例外"
    t = tale({("deduce_think", 1): thought("a", 新东西=[new("认影", "规则", rule)])}, ends_at=3)
    builders.entry(t.root, t.nid, kinds.PLACE, "灰河镇", intro="一座小镇", rules=["夜里点灯会死"])
    t.teller.odd["deduce_result", 2] = outcome("他在灰河镇点了灯")
    t.push()
    t.teller.ends_at = 1
    t.reroute(1, back=2, choice="换条路")
    for role in ("review_route", "deduce_recap", "review_rejoin"):
        assert rule in t.teller.heard(role, 0), role
        assert "夜里点灯会死" in t.teller.heard(role, 0), role
    assert "刚换过的是第 1 步" in t.teller.heard("review_rejoin", 0)


def test_breaking_a_rule_rewrites_the_result(tale):
    broke = {"问题": [fault("第1步的结果", "规矩说只有本人认得", 哪一问="规则")]}
    t = tale({("review_step", 1): [broke, broke]}, ends_at=1)
    question = t.push("ask", steps=1)["detail"]["question"]
    assert t.teller.count("deduce_result") == 2  # 重写一次；还是违反，就问作者
    assert "规矩说只有本人认得" in t.teller.heard("deduce_result", 1)
    assert (question["about"], question["body"]) == ("issue", "规矩说只有本人认得")


def test_several_mistakes_are_told_at_once(tale):
    wrong = outcome(
        用到=["宝剑"],
        收了=["F9"],
        变化=[
            {"谁": "岑野", "栏": "资源", "什么": "银币", "增减": -99},
            {"谁": "灰河镇", "栏": "状态", "什么": "戒严"},
        ],
    )
    t = tale({("deduce_result", 1): [wrong, outcome()]})
    builders.entry(t.root, t.nid, kinds.PLACE, "灰河镇", intro="一座小镇")
    t.push(steps=1)
    told = t.teller.heard("deduce_result", 1)
    for part in ("「宝剑」此刻手里没有", "「F9」这笔伏笔", "这时只有 30", "「灰河镇」不是人物"):
        assert part in told


def test_the_shape_of_a_reply_is_explained(tale):
    bad = outcome(变化=[{"谁": "岑野", "栏": "情绪", "什么": "难过"}])
    t = tale({("deduce_result", 1): [bad, outcome()]})
    t.push(steps=1)
    assert "「变化」的第 1 条的「栏」只能是能力、状态、资源、关系、知道" in t.teller.heard("deduce_result", 1)


def test_looking_for_a_name_that_is_not_there_says_so(tale):
    t = tale({("deduce_think", 1): [{"想看": ["没有这个"]}, thought("桥断了")]})
    t.push(steps=1)
    assert "「没有这个」名单上没有" in t.teller.heard("deduce_think", 1)


def test_the_person_is_not_mistaken_for_the_relation(tale):
    friend = {"谁": "岑野", "栏": "关系", "对谁": "老葛", "变成": "朋友"}
    t = tale(
        {
            ("deduce_result", 1): outcome("熟了", 新东西=[new("老葛")], 变化=[friend]),
            ("deduce_result", 2): outcome("他帮忙", 用到=["老葛"]),
        }
    )
    t.push(steps=2)
    assert [x["ref"].partition(":")[0] for x in t.steps[1]["uses"]] == ["person"]


def test_what_later_steps_need_is_told_when_rejoining(tale):
    spend = {"谁": "岑野", "栏": "资源", "什么": "银币", "增减": -25}
    t = tale({("deduce_result", 3): outcome(变化=[spend])})
    t.push(steps=3)
    t.reroute(1, back=2, choice="换条路")
    assert "后面还要用到：岑野的银币 25 枚" in t.teller.heard("deduce_result", 1)


def test_money_that_is_no_longer_there_is_never_waved_through(tale):
    gain, spend = ({"谁": "岑野", "栏": "资源", "什么": "粮", "增减": x, "单位": "袋"} for x in (5, -5))
    t = tale({("deduce_result", 2): [outcome(变化=[gain])], ("deduce_result", 4): [outcome(变化=[spend])]})
    t.push(steps=5)
    t.teller.ends_at = 2
    job = t.reroute(2, back=3, choice="换条路", mode="ask")  # 审核什么都没挑
    assert job["detail"]["question"]["body"] == "第 4 步用掉的「粮」，这时手里没有"
    assert t.steps[3]["id"] in t.route.affected()
    t.answer(job, "fix")
    assert t.route.affected() == {}


def test_a_seed_a_later_step_collects_is_left_for_it(tale):
    t = tale({("deduce_result", 1): [outcome(埋下=["缺口的刀"])], ("deduce_result", 4): [outcome(收了=["F1"])]})
    t.push(steps=5)
    t.teller.ends_at = 2
    t.reroute(2, back=3, choice="换条路")
    assert "缺口的刀" not in t.teller.heard("deduce_result", 2)
    assert t.steps[3]["closes"] == t.steps[0]["plants"]


def test_the_account_hides_nothing(tale):
    holes = {"漏洞": [fault("图上没有的字", "明明可以坐船", 步=5)], "可以更好": []}
    t = tale({("review_route", 0): [holes, holes]}, hold_on=("review_step", 12))
    job = deduce.start(t.svc, t.nid, t.card, mode="ask", aims=AIMS)
    assert t.teller.reached.wait(10)
    deduce.say(t.svc, t.nid, t.card, "别让他死")
    t.teller.release.set()
    job = t.wait(job)
    question = job["detail"]["question"]
    assert (question["body"], question["quote"]) == ("明明可以坐船", "")  # 原话引错了，漏洞照样留下
    t.answer(job, "ignore")
    assert "你最后说的「别让他死」没用上" in t.account["text"]


def test_things_left_unticked_are_mentioned(tale):
    t = tale({("deduce_result", 1): outcome(新东西=[new("老葛"), new("小满")])})
    job = t.push("ask", steps=1)
    t.answer(job, "yes", picks=[job["detail"]["question"]["items"][0]["ref"]])
    assert (t.account["kept"], t.account["pending"]) == (["老葛"], ["小满"])
    assert "还等你定：小满" in t.account["text"]


def test_undoing_an_earlier_push_says_which_steps_stay(tale):
    t = tale()
    t.push(steps=3)
    first = t.look["run"]["id"]
    t.push(steps=3)
    asked = t.svc.undo_change(t.nid, first)
    assert [x["reason"] for x in asked["kept"]] == ["接着这几件写的，会留在图上"]


# ---- 第一次用的作者撞上的 ----


def _next_card(t, body="# 上岸\n他上了岸") -> str:
    """推完第一张，再建一张排在后面的。"""
    assert t.push()["state"] == "done"
    return builders.card(t.root, t.nid, body=body)


@pytest.mark.parametrize("given", [{}, {"opening": "站在对岸"}])
def test_the_start_taken_from_the_card_before_counts_as_filled(tale, given):
    """自动补的起点，原样交回来、或干脆不交，都推得动；推的 AI 也看得到它。"""
    t = tale(ends_at=2)
    second = _next_card(t)
    client = TestClient(create_app(t.svc))
    url = f"/api/novels/{t.nid}"
    assert client.get(f"{url}/cards/{second}/push").json()["missing"] == ["终点", "节奏"]
    body = {"key": "yes", "origin": given.get("opening", ""), "ending": "进了城", "pace": "轻松", "mode": "auto"}
    done = client.post(f"{url}/inbox/push:{second}/act", json=body)
    assert done.status_code == 200, done.text
    assert t.wait(done.json()["job"])["state"] == "done"
    assert "从哪里开始：站在对岸" in t.teller.heard("deduce_think", 1)
    with t.session() as s:
        assert "opening" not in s.get_one(Card, second).touched, "不是他写的，不算他定过"


def test_rejoining_the_very_next_step_keeps_it_and_says_what_goes(tale):
    t = tale(ends_at=6)
    t.push()
    ids = [x["id"] for x in t.steps]
    look = deduce.preview(t.root, t.nid, t.card, ids[2], ids[3])
    assert look["dropped"] == [] and look["steps"] == [3]
    look = deduce.preview(t.root, t.nid, t.card, ids[2], ids[4])
    assert look["dropped"] == [{"id": ids[3], "n": 4, "name": "第4天照常过"}]
    assert [x["n"] for x in deduce.preview(t.root, t.nid, t.card, ids[3])["dropped"]] == [5, 6]
    t.teller.odd["deduce_result", 3] = outcome("改了走法", 到了=True)
    assert t.reroute(3, 4, choice="硬闯", why="他胆子大")["state"] == "done"
    assert [x["id"] for x in t.steps] == ids and t.steps[2]["choice"] == "硬闯"


def test_what_he_asked_for_midway_holds_for_every_later_push_and_the_text(tale):
    t = tale(hold_on=("deduce_result", 2), ends_at=6)
    job = deduce.start(t.svc, t.nid, t.card, mode="auto", aims=AIMS)
    assert t.teller.reached.wait(10)
    deduce.say(t.svc, t.nid, t.card, "多让他俩斗嘴")
    t.teller.release.set()
    t.wait(job)
    t.reroute(3, 5, why="没劲")
    assert "- 以前说：多让他俩斗嘴" in t.teller.heard("deduce_think", 3)
    assert t.account["unread"] == []
    chapter = builders.chapter(t.root, t.nid, t.card)
    assert "- 多让他俩斗嘴" in Material(t.root, t.nid, t.card, chapter, so_far=Recap()).for_writing()

    note = chat_tools(t.svc, t.nid, f"card:{t.card}", said="斗嘴那条不要了")["note_author"].func
    assert "多让他俩斗嘴" in page.material(t.svc, t.nid, page.parse(f"card:{t.card}"), [])[f"card:{t.card}"]
    assert note(kind="不算了", words="多让他俩斗嘴")[0].startswith("去掉了")
    assert "没有对这张故事卡说过" in note(kind="不算了", words="多让他俩斗嘴")[0]
    t.reroute(3, 5, why="还是没劲")
    assert "斗嘴" not in t.teller.heard("deduce_think", 3)
    assert "斗嘴" not in Material(t.root, t.nid, t.card, chapter, so_far=Recap()).for_writing()


def test_what_he_refused_for_one_step_is_not_repeated_in_later_pushes(tale):
    odd = {("deduce_think", 2): [thought("关口要路引", 新东西=[new("路引", "规则", hinders=True)])]}
    t = tale(odd, ends_at=4)
    t.answer(t.push("ask"), "no", text="别搞这些")
    t.reroute(3, 4)
    assert "换一件事" not in t.teller.heard("deduce_think", 3)


def test_a_card_without_a_name_is_named_when_it_is_done_and_old_records_follow(tale):
    t = tale({("deduce_recap", 0): {"一句话": "过了江", "经过": "他过了江。", "卡名": "夜渡寒江"}}, ends_at=2)
    calls = t.teller.count
    card = builders.card(t.root, t.nid, body="# \n\n## 核心\n他要上岸")
    chat_session(t.svc, t.nid, f"card:{card}")
    job = deduce.start(t.svc, t.nid, card, mode="auto", steps=1, aims=AIMS)
    assert job["label"] == "推演「故事二」" and calls("deduce_recap") == 0
    assert t.wait(job)["state"] == "done"
    assert t.wait(deduce.start(t.svc, t.nid, card, mode="auto"))["label"] == "推演「夜渡寒江」"
    assert calls("deduce_recap") == 1, "和收尾那次一起写，不多问"
    card_now = cardstore.read_card(t.root, t.nid, card)
    assert (card_now["title"], card_now["core"]) == ("夜渡寒江", "他要上岸")

    def said():
        rows = chat_history(t.svc, t.nid, f"card:{card}")["messages"]
        return {x["data"]["title"] for x in rows if x.get("event") == "report"}

    assert said() == {"推演「夜渡寒江」推完了"}, "起名以前那一条也跟着变"
    cardstore.write_card(t.root, t.nid, card, "# 我起的名\n\n## 核心\n他要上岸", by_author=True)
    assert said() == {"推演「我起的名」推完了"}
    told = [x["summary"] for x in changes.read_changes(t.root, t.nid) if x["kind"] == changes.DEDUCE]
    assert told and all("「我起的名」" in x for x in told)


def test_a_name_he_gave_is_never_replaced(tale):
    t = tale({("deduce_recap", 0): {"一句话": "x", "经过": "y", "卡名": "AI 起的"}}, ends_at=1)
    t.push()
    assert cardstore.read_card(t.root, t.nid, t.card)["title"] == "过江"
    assert "卡名" not in t.teller.heard("deduce_recap", 0)


def test_a_candidate_line_is_seen_and_opened_only_when_a_step_uses_it(tale):
    t = tale({("deduce_think", 1): thought("有人打听他爹", 线="爹的下落")}, ends_at=2)
    for name in ("爹的下落", "旧规矩"):
        builders.create_line(t.root, t.nid, name, "以后再说", state=lines.CANDIDATE)
    assert t.push("ask")["state"] == "done"
    assert "- 爹的下落（候选" in t.teller.heard("deduce_think", 1)
    found = {x["name"]: (x["state"], x["used_in"]) for x in lines.list_lines(t.root, t.nid)}
    assert found == {"爹的下落": ("", f"card:{t.card}"), "旧规矩": ("candidate", "")}


def test_a_stretch_is_read_through_once_instead_of_step_by_step(tale):
    """只推一段：路上不停下来单审，推完从头审一遍，挑出来的照样要处理。"""
    hole = {"漏洞": [fault("第3件事", "狼尸不是他的", 步=3)], "可以更好": []}
    t = tale({("review_route", 0): [hole]})
    job = t.push("ask", steps=4)
    assert t.teller.count("review_step") == 0 and t.teller.count("review_route") == 1
    assert job["detail"]["question"]["body"] == "狼尸不是他的"


def test_a_step_or_two_is_too_little_to_read_through(tale):
    t = tale()
    t.push(steps=2)
    assert t.teller.count("review_route") == 0
