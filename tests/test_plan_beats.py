"""planning/plan_beats.py：提节拍（输入、技巧库、线名和伏笔编号对照、重问、落库全是待确认）和检验节拍（解析、不存结果）。模型一律是假的。"""

import json
from itertools import pairwise

import pytest
from conftest import GUIDE, PLAN_GUIDE, FakeChat, write_skill

from novel_platform.errors import AgentOutputError, InvalidInput
from novel_platform.llm.parsing import parse_beats, parse_beats_check
from novel_platform.planning import plan_beats
from novel_platform.service import Service
from novel_platform.storage import beats, changes, db, lines, novels, plan, seeds
from novel_platform.storage.models import Beat, Seed


def reply(*items) -> str:
    return json.dumps({"beats": list(items)}, ensure_ascii=False)


def item(goal="拜入山门", **fields) -> dict:
    return {"谁": "主角", "地点": "山门前", "目标": goal, "冲突": "守门弟子刁难", "结果": "被留下", **fields}


@pytest.fixture
def env(tmp_path):
    """一本书：卷纲有一句话；线「盗笔记」；一笔已埋、没收的伏笔（编号 S1）；已有一个节拍「已有的场景」。"""
    fake = FakeChat(responses=[])
    svc = Service(tmp_path, lambda: fake, GUIDE, plan_guide=PLAN_GUIDE)
    nid = svc.create_novel("书")
    vol = plan.first_volume(tmp_path, nid)
    changes.apply_write(tmp_path, nid, f"outline:{vol}", "## 这一卷讲什么\n主角入山拜师。", "user", svc.categories)
    line = lines.create_line(tmp_path, nid, "盗笔记", "找到真相")
    seed = seeds.add_seed(tmp_path, nid, "猎枪")
    with db.session(tmp_path, nid) as s:
        s.get(Seed, seed["id"]).planted = True
    beats.add_beat(tmp_path, nid, vol, {"goal": "已有的场景"})
    return {"root": tmp_path, "nid": nid, "vol": vol, "fake": fake, "line": line, "seed": seed}


def ask_beats(env, *replies, **kwargs):
    env["fake"].refill(*replies)
    return plan_beats.request_beats(env["root"], env["nid"], env["vol"], env["fake"], **kwargs)


# ---- 提节拍 ----


def test_request_beats_input_has_the_outline_library_open_seeds_existing_beats_and_the_answers(env):
    found = ask_beats(env, reply(item()), answers="核心冲突是师门内斗")
    [(system, user)] = env["fake"].calls
    assert "节拍表" in system and "场景" in system
    assert "## 卷纲\n## 这一卷讲什么\n主角入山拜师。" in user
    assert "## 作者在聊天里回答的话\n核心冲突是师门内斗" in user
    assert "盗笔记" in user and "找到真相" in user  # 线库
    assert "S1：猎枪" in user  # 没收的伏笔带编号
    assert "第 1 个：目标：已有的场景" in user  # 已有节拍，免得重复
    assert [b["goal"] for b in found] == ["拜入山门"] and found[0]["line_id"] is None


def test_request_beats_turns_line_names_and_seed_codes_into_ids(env):
    found = ask_beats(env, reply(item(线="盗笔记", 种类="收束", 回收伏笔="S1", 埋下="一道暗门")))
    assert found[0]["line_id"] == env["line"]["id"] and found[0]["kind"] == "收束"
    assert found[0]["close_seed_id"] == env["seed"]["id"] and found[0]["plant"] == "一道暗门"


def test_request_beats_asks_again_when_a_line_name_or_seed_code_does_not_exist(env):
    env["fake"].refill(
        reply(item(线="不存在的线", 种类="进展")),
        reply(item(回收伏笔="S9")),
        reply(item(线="盗笔记", 种类="进展")),
    )
    found = plan_beats.request_beats(env["root"], env["nid"], env["vol"], env["fake"])
    assert found[0]["line_id"] == env["line"]["id"] and len(env["fake"].calls) == 3
    assert "线名不在线库里：不存在的线" in env["fake"].calls[1][1]
    assert "伏笔编号不在清单里：S9" in env["fake"].calls[2][1]


def test_request_beats_gives_up_after_two_bad_replies_and_drops_extra_beats_over_n(env):
    env["fake"].refill("不是 JSON", reply(), reply(item("甲"), item("乙"), item("丙")))
    found = plan_beats.request_beats(env["root"], env["nid"], env["vol"], env["fake"], n=2)
    assert [b["goal"] for b in found] == ["甲", "乙"]
    env["fake"].refill("坏", "坏", "坏")
    with pytest.raises(AgentOutputError):
        plan_beats.request_beats(env["root"], env["nid"], env["vol"], env["fake"])


def test_request_beats_appends_the_skills_of_the_volume_layer(env, monkeypatch, tmp_path_factory):
    lib = tmp_path_factory.mktemp("skills")
    monkeypatch.setenv("SKILLS_DIR", str(lib))
    write_skill(lib, "技巧甲", 层="卷", 正文="甲的标志文字")
    write_skill(lib, "技巧乙", 层="章", 正文="乙的标志文字")
    ask_beats(env, '{"names": ["技巧甲"]}', reply(item()))
    pick, user = env["fake"].calls
    assert "技巧甲" in pick[1] and "技巧乙" not in pick[1]  # 第一次调用选条目，只看得到卷层目录
    assert "## 可用的写作技巧" in user[1] and "甲的标志文字" in user[1] and "乙的标志文字" not in user[1]


def test_request_beats_tells_the_skill_picker_the_book_genres(env, monkeypatch, tmp_path_factory):
    lib = tmp_path_factory.mktemp("skills")
    monkeypatch.setenv("SKILLS_DIR", str(lib))
    write_skill(lib, "技巧甲", 层="卷", 正文="甲的标志文字")
    novels.set_genres(env["root"], env["nid"], ["悬疑"])
    ask_beats(env, '{"names": []}', reply(item()))
    assert "这本书的题材：悬疑" in env["fake"].calls[0][1]  # 第一次调用是选条目的模型


def test_propose_beats_saves_every_candidate_as_pending_after_the_existing_ones(env):
    env["fake"].refill(reply(item("甲"), item("乙")))
    made = plan_beats.propose_beats(env["root"], env["nid"], env["vol"], env["fake"], "回答")
    assert [(b["goal"], b["state"], b["position"]) for b in made] == [("甲", "pending", 2), ("乙", "pending", 3)]
    assert [b["state"] for b in beats.list_beats(env["root"], env["nid"], env["vol"])] == ["", "pending", "pending"]


# ---- 检验 ----


def check_reply(ids, **override) -> str:
    body = {
        "links": [{"from_id": a, "to_id": b, "link": "所以"} for a, b in pairwise(ids)],
        "items": [
            {"id": i, "state_changed": True, "exposes_gap": True, "opponent_harder": True, "reasons": {}} for i in ids
        ],
    }
    return json.dumps({**body, **override}, ensure_ascii=False)


def test_check_beats_returns_links_and_items_and_stores_nothing(env):
    second = beats.add_beat(env["root"], env["nid"], env["vol"], {"goal": "第二个"})["id"]
    first = beats.list_beats(env["root"], env["nid"], env["vol"])[0]["id"]
    with db.session(env["root"], env["nid"]) as s:
        before = [(b.id, b.goal, b.state, b.position) for b in s.query(Beat).order_by(Beat.position)]
    verdict = json.loads(check_reply([first, second]))
    verdict["items"][0]["exposes_gap"] = False
    verdict["items"][0]["reasons"] = {"exposes_gap": "选择没有暴露弱点"}
    verdict["links"][0]["link"] = "但是"
    env["fake"].refill(json.dumps(verdict, ensure_ascii=False))
    got = plan_beats.check_beats(env["root"], env["nid"], env["vol"], env["fake"])
    assert got["links"] == [{"from_id": first, "to_id": second, "link": "但是"}]
    assert got["items"][0]["exposes_gap"] is False and got["items"][0]["reasons"] == {"exposes_gap": "选择没有暴露弱点"}
    [(system, user)] = env["fake"].calls
    assert "挑错" in system and f"id {first}" in user and f"id {second}" in user
    with db.session(env["root"], env["nid"]) as s:
        assert [(b.id, b.goal, b.state, b.position) for b in s.query(Beat).order_by(Beat.position)] == before


def test_check_beats_asks_again_for_ids_outside_the_volume_and_refuses_an_empty_table(env):
    first = beats.list_beats(env["root"], env["nid"], env["vol"])[0]["id"]
    env["fake"].refill(check_reply(["abcdefabcdef", first]), check_reply([first]))
    got = plan_beats.check_beats(env["root"], env["nid"], env["vol"], env["fake"])
    assert got["links"] == [] and len(env["fake"].calls) == 2
    assert "不在这一卷的节拍编号：abcdefabcdef" in env["fake"].calls[1][1]
    other = plan.create_volume(env["root"], env["nid"])
    with pytest.raises(InvalidInput, match="还没有节拍"):
        plan_beats.check_beats(env["root"], env["nid"], other, env["fake"])


# ---- 解析 ----


def test_parse_beats_rules():
    assert parse_beats(reply(item()), {}, {})[0] == {
        "who": "主角",
        "place": "山门前",
        "line_id": None,
        "kind": "",
        "goal": "拜入山门",
        "conflict": "守门弟子刁难",
        "outcome": "被留下",
        "plant": "",
        "why": "",
        "change": "",
        "note": "",
        "close_seed_id": None,
    }
    for bad in ("没有 JSON", reply(), '{"beats": "x"}', reply({"谁": "只有名字"}), reply(item("长" * 201))):
        with pytest.raises(AgentOutputError):
            parse_beats(bad, {}, {})
    assert parse_beats(reply(item(线=None, 埋下=None)), {}, {})[0]["plant"] == ""  # 模型写 null 当作没写


def test_parse_beats_check_rules():
    ids = {"aaaaaaaaaaaa", "bbbbbbbbbbbb"}
    parse_beats_check(check_reply(sorted(ids)), ids)
    with pytest.raises(AgentOutputError):
        parse_beats_check(
            check_reply(sorted(ids), links=[{"from_id": "aaaaaaaaaaaa", "to_id": "bbbbbbbbbbbb", "link": "随便"}]), ids
        )
    with pytest.raises(AgentOutputError):
        parse_beats_check('{"links": []}', ids)
