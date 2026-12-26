"""卷纲从哪来：问三件、别的由 AI 写；用之前补一次；升级为卷只问一件；推完一张卡以后的收尾。"""

import builders
import pytest
from fake_story import filled
from fastapi.testclient import TestClient
from tale import AIMS

from novel_platform import deduce
from novel_platform.app import create_app
from novel_platform.errors import InvalidInput
from novel_platform.planning import promote, volume_plan, volume_text
from novel_platform.storage import cardstore, issues, shelf, volumes, volumestore


def new_volume(t, **cells) -> str:
    volume_id = builders.volume(t.root, t.nid)
    builders.do(t.root, t.nid, volumes.write_cells, volume_id, {"premise": "他接了一趟远路", **cells}, "user")
    return volume_id


def read(t, volume_id) -> dict:
    return builders.do(t.root, t.nid, volumes.read, volume_id)


def finish(t, look: dict) -> dict:
    """等这一步的活做完，返回现在的样子。"""
    if look["job"] and look["job"]["state"] == "running":
        t.wait(look["job"])
    return volume_plan.look(t.svc, t.nid, look["job"]["owner_id"]) if look["job"] else look


def answer(t, volume_id, look, **kw) -> dict:
    return finish(t, volume_plan.answer(t.svc, t.nid, volume_id, look["question"]["ask_id"], **kw))


# ---- 直接建卷 ----


def test_three_questions_then_the_rest_is_written_and_told_to_the_author(tale):
    t = tale()
    volume_id = new_volume(t)
    look = volume_plan.begin(t.svc, t.nid, volume_id)
    asked = []
    for said in ("他把信送到坟前", "收件人是谁", "送到了，但船没了"):
        asked.append(look["question"]["title"])
        look = answer(t, volume_id, look, text=said)
    assert asked == ["这一卷写到什么算完？", "读者一路盼着看什么在变？", "到卷末，他做成了没有？"]
    assert (look["question"], look["job"]["state"]) == (None, "done")
    assert look["job"]["detail"]["told"] == "这一卷读下来大概是一路往上。"

    found = read(t, volume_id)
    assert {k: x["by"] for k, x in found["cells"].items() if x["by"]} == {
        **dict.fromkeys(("premise", "ending", "pull", "result"), "user"),
        **dict.fromkeys(("promise", "question", "choice", "shape", "turn", "pressure"), "ai"),
    }
    assert found["shape"] == "一路往上"
    assert [x["plan"] for x in found["debts"]] == ["pay", "keep"]
    assert t.teller.count("volume_fill") == 1

    t.svc.undo_change(t.nid, look["job"]["detail"]["change_id"], confirm=True)
    assert [k for k, x in read(t, volume_id)["cells"].items() if x["text"]] == ["premise"]


def test_never_asking_writes_everything_at_once(tale):
    t = tale()
    volume_id = new_volume(t)
    look = finish(t, volume_plan.begin(t.svc, t.nid, volume_id, "auto"))
    assert look["question"] is None
    assert all(x["text"] for k, x in read(t, volume_id)["cells"].items() if k != "deep")
    assert read(t, volume_id)["cells"]["ending"]["by"] == "ai"


def test_no_idea_gets_three_answers_to_pick_from_and_leaving_the_rest_to_ai_ends_the_questions(tale):
    t = tale()
    volume_id = new_volume(t)
    look = volume_plan.begin(t.svc, t.nid, volume_id)
    look = answer(t, volume_id, look, leave="this")
    options = look["question"]["options"]
    assert [x["text"] for x in options] == ["答案1之1", "答案1之2", "答案1之3"]
    look = answer(t, volume_id, look, option=options[1]["id"])
    look = answer(t, volume_id, look, leave="rest")
    assert (look["question"], look["job"]["state"]) == (None, "done")
    cells = read(t, volume_id)["cells"]
    assert (cells["ending"]["text"], cells["ending"]["by"]) == ("答案1之2", "user")
    assert (cells["pull"]["by"], cells["result"]["by"]) == ("ai", "ai")
    assert t.teller.count("volume_options") == 1


def test_a_failed_or_stopped_fill_goes_on_without_asking_again(tale):
    t = tale({("volume_fill", 0): ["不是 JSON"] * 3})
    volume_id = new_volume(t)
    look = volume_plan.begin(t.svc, t.nid, volume_id)
    for said in ("甲", "乙", "丙"):
        look = answer(t, volume_id, look, text=said)
    assert look["job"]["state"] == "failed"
    t.open()
    look = finish(t, volume_plan.resume(t.svc, t.nid, volume_id))
    assert (look["job"]["state"], look["question"]) == ("done", None)
    assert read(t, volume_id)["cells"]["ending"]["text"] == "甲"


@pytest.mark.parametrize(
    ("wrong", "reason"),
    [
        ({"卷末的选择": ""}, "「卷末的选择」没有写"),
        ({"卷末的选择": "第三张卡里他认输"}, "不要写有几张卡、几章"),
    ],
)
def test_what_a_volume_plan_may_not_say(tale, wrong, reason):
    t = tale()
    volume_id = new_volume(t)
    usual = t.teller._usual

    def once(role, n, user):
        if role == "volume_fill" and not t.teller.count("volume_fill") > 1:
            return filled(user, **wrong)
        return usual(role, n, user)

    object.__setattr__(t.teller, "_usual", once)
    volume_plan.write_missing(t.svc, t.nid, volume_id)
    assert reason in t.teller.heard("volume_fill", 0)


# ---- 用之前补一次 ----


def test_changing_the_ending_rewrites_only_what_ai_wrote_before_the_next_push(tale):
    t = tale(ends_at=2)
    volume_id = new_volume(t, ending="送到坟前", choice="他自己写的选择")
    shelf.move(t.root, t.nid, t.card, volume_id=volume_id)
    t.push()
    assert t.teller.count("volume_fill") == 1
    assert "讲什么：他接了一趟远路" in t.teller.heard("deduce_think", 1)

    t.wait(deduce.start(t.svc, t.nid, t.card, mode="auto", aims={"endpoint": "再走远点"}))
    assert t.teller.count("volume_fill") == 1  # 没有旧的就不重写

    builders.do(t.root, t.nid, volumes.write_cells, volume_id, {"ending": "他自己成了收件人"}, "user")
    usual = t.teller._usual
    object.__setattr__(
        t.teller,
        "_usual",
        lambda role, n, user: (
            filled(user, 主角能不能做到="新的问题") if role == "volume_fill" else usual(role, n, user)
        ),
    )
    volume_plan.write_missing(t.svc, t.nid, volume_id)
    asked = t.teller.heard("volume_fill", 0).split("## 要写的几格\n")[1]
    assert "主角能不能做到" in asked
    assert "卷末的选择" not in asked
    cells = read(t, volume_id)["cells"]
    assert (cells["question"]["text"], cells["choice"]["text"]) == ("新的问题", "他自己写的选择")
    assert not any(x["stale"] for x in cells.values())


# ---- 推完一张卡的收尾 ----


def test_after_a_card_the_volume_knows_how_far_it_came_and_what_was_paid(tale):
    t = tale({("volume_step", 0): {"往前": "他有了船", "兑现": [1], "接不上": "跟着他的老葛没有出现"}}, ends_at=2)
    volume_id = new_volume(t)
    shelf.move(t.root, t.nid, t.card, volume_id=volume_id)
    t.push()
    debts = read(t, volume_id)["debts"]
    assert [(x["text"], x["paid_card_id"]) for x in debts] == [("爹的下落", t.card), ("刀的来历", None)]
    assert "这一卷往前走了：他有了船；兑现了：爹的下落" in t.account["text"]
    assert issues_of(t) == []  # 它前面没有故事，没有什么接不上的
    told = builders.do(t.root, t.nid, volume_text.for_cards, volume_id)
    assert "前面的故事卡已经走到：他有了船" in told
    assert "爹的下落" not in told

    t.svc.undo_change(t.nid, t.look["run"]["id"], confirm=True)
    assert [x["paid_card_id"] for x in read(t, volume_id)["debts"]] == [None, None]


def issues_of(t) -> list[str]:
    return [x["text"] for x in builders.do(t.root, t.nid, issues.unsolved, t.card)]


def test_only_the_first_card_of_a_later_volume_is_checked_against_what_came_before(tale):
    t = tale({("volume_step", 0): [{"往前": "a", "接不上": "跟着他的老葛没有出现"}]}, ends_at=2)
    earlier = builders.card(t.root, t.nid, body="# 前传\n他认识了老葛", before_id=t.card)
    builders.steps(t.root, t.nid, earlier, "老葛入伙")
    volume_id = new_volume(t)
    shelf.move(t.root, t.nid, t.card, volume_id=volume_id)
    t.push()
    assert "## 前面留下的\n上一个故事「前传」" in t.teller.heard("volume_step", 0)
    assert issues_of(t) == ["跟着他的老葛没有出现"]


def test_a_card_outside_any_volume_costs_nothing_extra(tale):
    t = tale(ends_at=2)
    t.push()
    assert t.teller.count("volume_fill", "volume_step") == 0


# ---- 升级为卷 ----


def start(t, **kw) -> dict:
    return t.wait(promote.start(t.svc, t.nid, t.card, **kw))


def reply(t, job, key, text="") -> dict:
    return t.wait(promote.answer(t.svc, t.nid, t.card, job["detail"]["question"]["id"], key, text))


def test_promoting_asks_one_thing_and_changes_nothing_until_it_is_done(tale):
    t = tale(ends_at=2)
    t.push()
    before, steps = t.dump(), t.steps
    job = start(t, name="远路")
    question = job["detail"]["question"]
    assert (job["state"], question["title"], len(question["options"])) == ("waiting", "这一卷写到什么算完？", 3)
    assert t.dump() == before
    t.open()  # 重启以后还等着
    job = reply(t, job, "o2")
    assert (job["state"], job["error"]) == ("done", "")

    volume_id = job["detail"]["volume_id"]
    found = read(t, volume_id)
    assert (found["name"], found["can_demote"]) == ("远路", True)
    assert (found["cells"]["ending"]["text"], found["cells"]["ending"]["by"]) == ("答案1之2", "user")
    assert (found["cells"]["premise"]["by"], found["cells"]["pressure"]["by"]) == ("ai", "ai")
    assert t.steps == steps
    assert t.teller.count("volume_options", "volume_fill") == 2
    assert "## 这一卷的头一个故事\n「过江」" in t.teller.heard("volume_fill", 0)

    volumestore.set_volume_name(t.root, t.nid, volume_id, "")
    with pytest.raises(InvalidInput, match="完结条件"):
        shelf.demote(t.root, t.nid, volume_id)
    shelf.demote(t.root, t.nid, volume_id, confirm=True)
    assert t.steps == steps


def test_the_whole_promotion_can_be_undone_as_one_change(tale):
    t = tale(ends_at=2)
    t.push()
    before = t.dump()
    job = start(t, mode="auto")
    assert job["state"] == "done"
    assert read(t, job["detail"]["volume_id"])["cells"]["ending"]["by"] == "ai"
    assert t.svc.undo_change(t.nid, job["detail"]["change_id"])["done"]
    assert t.dump() == before


def test_a_failed_promotion_can_go_on_or_be_done_without_the_plan(tale):
    t = tale({("volume_fill", 0): ["不是 JSON"] * 3})
    before = t.dump()
    job = reply(t, start(t), "own", "他自己成了收件人")
    assert job["state"] == "failed"
    assert t.dump() == before
    job = t.wait(promote.resume(t.svc, t.nid, t.card, mode="plain"))
    cells = read(t, job["detail"]["volume_id"])["cells"]
    assert (cells["ending"]["text"], cells["premise"]["text"]) == ("他自己成了收件人", "他要过江")
    assert t.teller.count("volume_options") == 1
    assert not cells["pressure"]["text"]


def test_stopping_a_promotion_midway_leaves_the_card_where_it_was(tale):
    t = tale(hold_on=("volume_fill", 0))
    before = t.dump()
    job = promote.start(t.svc, t.nid, t.card, mode="auto")
    assert t.teller.reached.wait(20)
    t.svc.jobs.stop(t.nid, job["id"])
    t.teller.release.set()
    assert t.wait(job)["state"] == "stopped"
    assert t.dump() == before
    assert t.wait(promote.resume(t.svc, t.nid, t.card))["state"] == "done"


def test_a_card_that_moved_into_a_volume_meanwhile_is_not_promoted(tale):
    t = tale()
    job = start(t)
    shelf.move(t.root, t.nid, t.card, volume_id=builders.volume(t.root, t.nid))
    job = reply(t, job, "skip")
    assert (job["state"], "已经在一卷里了" in job["error"]) == ("failed", True)
    with pytest.raises(InvalidInput, match="已经在一卷里了"):
        promote.preview(t.svc, t.nid, t.card)


def test_the_ending_may_not_be_where_the_first_story_already_stops(tale):
    t = tale({("volume_fill", 0): None})
    builders.do(t.root, t.nid, lambda s: setattr(cardstore.card_row(s, t.card), "endpoint", AIMS["endpoint"]))
    usual = t.teller._usual
    object.__setattr__(
        t.teller,
        "_usual",
        lambda role, n, user: (
            filled(user, 完结条件="站在对岸。")
            if role == "volume_fill" and t.teller.count("volume_fill") == 1
            else usual(role, n, user)
        ),
    )
    assert start(t, mode="auto")["state"] == "done"
    assert "要比它走得更远" in t.teller.heard("volume_fill", 0)


def test_a_promoted_volume_without_a_name_gets_one_in_the_same_call(tale):
    t = tale()
    usual = t.teller._usual
    more = lambda role, n, user: usual(role, n, user) | ({"卷名": "一路往北"} if role == "volume_fill" else {})
    object.__setattr__(t.teller, "_usual", more)
    job = start(t, mode="auto")
    assert read(t, job["detail"]["volume_id"])["name"] == "一路往北"
    assert t.teller.count("volume_fill") == 1
    shelf.demote(t.root, t.nid, job["detail"]["volume_id"], confirm=True)
    job = start(t, name="我起的", mode="auto")
    assert read(t, job["detail"]["volume_id"])["name"] == "我起的"


def test_every_cell_of_the_plan_is_shown_and_can_be_changed(tale):
    t = tale()
    volume_id = start(t, mode="auto")["detail"]["volume_id"]
    client = TestClient(create_app(t.svc))
    url = f"/api/novels/{t.nid}/volumes/{volume_id}"
    cells = client.get(url).json()["cells"]
    assert list(cells) == list(volumes.CELLS)
    assert cells["pressure"] == {
        "title": "什么在挡、怎么越来越难",
        "text": cells["pressure"]["text"],
        "by": "ai",
        "stale": False,
    }
    assert cells["pressure"]["text"]
    done = client.put(url, json={"cells": {"pressure": "水越来越急", "deep": "他到底欠谁的"}}).json()
    now = client.get(url).json()["cells"]
    assert [(now[k]["text"], now[k]["by"]) for k in ("pressure", "deep")] == [
        ("水越来越急", "user"),
        ("他到底欠谁的", "user"),
    ]
    assert client.put(url, json={"cells": {"没有的格": "x"}}).status_code == 400
    t.svc.undo_change(t.nid, done["change_id"])
    assert client.get(url).json()["cells"]["pressure"] == cells["pressure"]
