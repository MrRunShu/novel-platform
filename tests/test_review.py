"""并入正文的审核后端：开关、输入、解析、张力对照、记伏笔两种、补故事卡的位置和前情。"""

import json
from types import SimpleNamespace

import pytest
from conftest import make_service, plan_reply
from fastapi.testclient import TestClient

from novel_platform.app import create_app
from novel_platform.errors import AgentOutputError
from novel_platform.llm.client import load_prompt
from novel_platform.llm.parsing import parse_review
from novel_platform.storage import booktext, db, lines, plan, seeds

EMPTY = json.dumps({"问题": [], "张力": []})
NEW_CARD = {"标题": "钥匙的来历", "故事": "先交代钥匙从哪来。"}


@pytest.fixture
def env(tmp_path):
    svc, fake = make_service(tmp_path, [])
    nid = svc.create_novel("书")
    vol = plan.first_volume(tmp_path, nid)
    client = TestClient(create_app(svc))
    return SimpleNamespace(fake=fake, nid=nid, vol=vol, root=tmp_path, client=client)


def _card(env, title, *, chapters=2) -> str:
    card_id = plan.new_card_id(env.root, env.nid)
    body = f"# {title}\n\n## 核心\n{title}的核心"
    plan.add_card(env.root, env.nid, card_id, "开头", body, volume=env.vol)
    for n in range(1, chapters + 1):
        plan.add_card_chapter(env.root, env.nid, card_id, f"{title}{n}", f"{title}的正文{n}", volume=env.vol)
    return card_id


def _chapters(env, card_id) -> list[str]:
    return [c["id"] for c in plan.read_card_chapters(env.root, env.nid, card_id, volume=env.vol)]


def _set(env, card_id, chapter_id, fields) -> None:
    plan.update_chapter(env.root, env.nid, card_id, chapter_id, fields, volume=env.vol)


def _url(env, card_id, tail):
    return f"/api/novels/{env.nid}/volumes/{env.vol}/cards/{card_id}{tail}"


def _finding(category, chapter=1, **extra) -> dict:
    return {"本卡": f"第 {chapter} 章", "类别": category, "问题": f"{category}的问题", **extra}


def test_switch_off_calls_no_model(env):
    card_id = _card(env, "甲")
    _set(env, card_id, _chapters(env, card_id)[0], {"update_error": "超时"})
    switch = f"/api/novels/{env.nid}/review"
    assert env.client.get(switch).json() == {"on": True}
    assert env.client.put(switch, json={"on": "no"}).status_code == 422
    assert env.client.put(switch, json={"on": False}).json() == {"on": False}
    assert env.client.get(switch).json() == {"on": False}
    env.fake.refill(EMPTY)
    got = env.client.post(_url(env, card_id, "/merge-check")).json()
    assert env.fake.calls == []
    assert got["review_on"] is False and got["ai_error"] == ""
    assert [x["kind"] for x in got["items"]] == ["update_failed"]


def test_review_list(env):
    card_id = _card(env, "甲", chapters=3)
    first, second, _ = _chapters(env, card_id)
    _set(env, card_id, first, {"tension": 4})
    _set(env, card_id, second, {"tension": 3})
    seeds.add_seed(env.root, env.nid, "没收的旧伏笔", record_id=None, chapter_id=first)
    reply = {
        "问题": [
            _finding("冲突", 2, 对照="罗兰", 问题="罗兰已经死了。", 建议="换个人"),
            _finding("缺前提", 原句="她掏出钥匙。", 补卡=NEW_CARD),
            _finding("像伏笔", 原句="墙上有道划痕。"),
            _finding("读者视角"),
            _finding("可以更精彩", 技巧="代价先行", 补卡=NEW_CARD),
        ],
        "张力": [{"本卡": "第 1 章", "分": 2}, {"本卡": "第 2 章", "分": 4}, {"本卡": "第 3 章", "分": 5}],
    }
    env.fake.refill(json.dumps(reply, ensure_ascii=False))
    got = env.client.post(_url(env, card_id, "/merge-check")).json()
    assert got["review_on"] is True and got["ai_error"] == ""
    items = got["items"]
    # 第 1 章差 2 分出一条，第 2 章差 1 分不出，第 3 章计划没填不出
    assert [x["kind"] for x in items] == ["conflict", "premise", "foreshadow", "reader", "better", "tension"]
    assert items[0] == {
        "kind": "conflict",
        "chapter": 2,
        "chapter_id": second,
        "text": "第 2 章和「罗兰」对不上：罗兰已经死了。建议：换个人",
        "seed": "",
        "card": None,
    }
    assert items[1]["seed"] == "她掏出钥匙。"
    assert items[1]["card"] == items[4]["card"] == {"title": "钥匙的来历", "story": "先交代钥匙从哪来。"}
    assert "代价先行" in items[4]["text"]
    assert items[5]["chapter_id"] == first and "计划 4 分，读下来是 2 分" in items[5]["text"]
    system, user = env.fake.calls[-1]
    assert system == load_prompt("review")
    assert "甲的正文3" in user


def test_review_input_has_planned_and_unclosed_seeds(env):
    card_id = _card(env, "甲", chapters=0)
    chapter = plan.add_planned_chapter(env.root, env.nid, card_id, volume=env.vol, task="开场")["id"]
    seeds.update_chapter_plan(env.root, env.nid, card_id, chapter, {"plant": [{"what": "半张地图"}]}, volume=env.vol)
    plan.write_chapter_partial(env.root, env.nid, card_id, "一", "正文", chapter_id=chapter, volume=env.vol)
    plan.finish_chapter(env.root, env.nid, card_id, chapter, "一", "正文", volume=env.vol)
    seeds.add_found(env.root, env.nid, "旧划痕", chapter, planted=True)
    env.fake.refill(EMPTY)
    env.client.post(_url(env, card_id, "/merge-check"))
    user = env.fake.calls[-1][1]
    assert "第 1 章·埋：半张地图" in user
    assert "S1：旧划痕" in user


@pytest.mark.parametrize(
    "reply",
    [
        {"问题": [_finding("文笔")], "张力": []},
        {"问题": [_finding("冲突", 9)], "张力": []},
        {"问题": [], "张力": [{"本卡": "第 9 章", "分": 3}]},
        {"问题": [], "张力": [{"本卡": "第 1 章", "分": 6}]},
        {"问题": []},
    ],
    ids=["category", "chapter", "tension-chapter", "score", "missing"],
)
def test_parse_review_rejects(reply):
    with pytest.raises(AgentOutputError):
        parse_review(json.dumps(reply, ensure_ascii=False), {1, 2})


def test_bad_reply_twice_reports_and_allows_merge(env):
    card_id = _card(env, "甲")
    _set(env, card_id, _chapters(env, card_id)[0], {"update_error": "超时"})
    env.fake.refill("不是 JSON", "还不是")
    got = env.client.post(_url(env, card_id, "/merge-check")).json()
    assert len(env.fake.calls) == 2
    assert got["ai_error"] and [x["kind"] for x in got["items"]] == ["update_failed"]
    assert env.client.post(_url(env, card_id, "/merge")).status_code == 200


def test_record_seeds_both_ways(env):
    card_id = _card(env, "甲")
    second = _chapters(env, card_id)[1]
    url = _url(env, card_id, "/review/seed")
    assert env.client.post(url, json={"chapter_id": second, "what": "划痕" * 400, "planted": True}).status_code == 200
    assert env.client.post(url, json={"what": "钥匙从哪来", "planted": False}).status_code == 200
    planted, planned = sorted(seeds.list_seeds(env.root, env.nid), key=lambda x: x["status"] != "planted")
    assert (planted["status"], planted["chapter_label"]) == ("planted", "第 1 卷·甲·第 2 章")
    assert len(planted["what"]) == plan.TEXT_MAX
    assert (planned["status"], planned["what"], planned["chapter_id"]) == ("planned", "钥匙从哪来", None)
    assert env.client.post(url, json={"what": "x", "planted": True}).status_code == 400
    assert env.client.post(url, json={"what": " ", "planted": False}).status_code == 422
    other = _chapters(env, _card(env, "乙"))[0]
    assert env.client.post(url, json={"chapter_id": other, "what": "x", "planted": True}).status_code == 404


def test_insert_card_before(env):
    first = _card(env, "甲", chapters=1)
    target = _card(env, "目标卡", chapters=1)
    later = _card(env, "后面的卡", chapters=1)
    for card_id in (first, target, later):
        plan.merge_card(env.root, env.nid, card_id, volume=env.vol)
    env.fake.refill(plan_reply(2))
    res = env.client.post(_url(env, target, "/review/insert-card"), json={"title": "钥匙", "story": "先交代钥匙。"})
    assert res.status_code == 200
    made = res.json()
    assert (made["title"], made["chapters"]) == ("钥匙", 2)
    cards = plan.read_cards(env.root, env.nid, volume=env.vol)
    assert [c["id"] for c in cards] == [first, made["card_id"], target, later]
    new = cards[1]
    assert (new["pending"], new["position"], new["core"]) == (plan.PENDING_NEW, "开头", "先交代钥匙。")
    user = env.fake.calls[-1][1]
    assert "甲的核心" in user and "目标卡" not in user and "后面的卡" not in user

    def numbers():
        book = booktext.read_book(env.root, env.nid)
        return [x["number"] for v in book["volumes"] for x in v["items"]]

    assert numbers() == [1, 2, 3]  # 采纳前不占号
    plan.accept_card(env.root, env.nid, made["card_id"], volume=env.vol)
    assert numbers() == [1, 0, 4, 5]


def test_insert_card_missing_target_calls_no_model(env):
    env.fake.refill(plan_reply(2))
    res = env.client.post(_url(env, "zzzzzzzzzzzz", "/review/insert-card"), json={"title": "钥", "story": "匙"})
    assert res.status_code in (400, 404) and env.fake.calls == []


def test_parse_review_is_lenient_about_empty_values():
    nulls = {"对照": None, "建议": None, "技巧": None, "原句": None, "补卡": {"标题": "", "故事": ""}}
    reply = {"问题": [_finding("缺前提", **nulls)], "张力": [{"本卡": "第 1 章", "分": 3.0}]}
    got = parse_review(json.dumps(reply, ensure_ascii=False), {1})
    item = got["items"][0]
    assert [item[k] for k in ("against", "advice", "skill", "quote", "card")] == ["", "", "", "", None]
    assert got["tension"] == {1: 3}
    for bad in ({"张力": [{"本卡": "第 1 章", "分": 2.5}]}, {"问题": [_finding("缺前提", 补卡={"标题": "半张"})]}):
        with pytest.raises(AgentOutputError):
            parse_review(json.dumps({"问题": [], "张力": [], **bad}, ensure_ascii=False), {1})


def test_seed_and_card_only_on_their_kinds(env):
    card_id = _card(env, "甲")
    extra = {"原句": "一句原文。", "补卡": NEW_CARD}
    kinds = ["冲突", "缺前提", "像伏笔", "读者视角", "可以更精彩"]
    env.fake.refill(json.dumps({"问题": [_finding(k, **extra) for k in kinds], "张力": []}, ensure_ascii=False))
    items = env.client.post(_url(env, card_id, "/merge-check")).json()["items"]
    assert [x["kind"] for x in items if x["seed"]] == ["premise", "foreshadow"]
    assert [x["kind"] for x in items if x["card"]] == ["premise", "better"]


def test_review_input_splits_merged_cards_around_this_one(env):
    before = _card(env, "前面的卡")
    checking = _card(env, "要并的卡")
    after = _card(env, "后面的卡")
    for card_id in (before, after):
        plan.merge_card(env.root, env.nid, card_id, volume=env.vol)
    env.fake.refill(EMPTY)
    env.client.post(_url(env, checking, "/merge-check"))
    user = env.fake.calls[-1][1]
    head, tail = user.split("## 排在这张卡之后")
    head = head.split("## 排在这张卡之前")[1]
    assert "前面的卡" in head and "后面的卡" not in head
    assert "后面的卡" in tail and "前面的卡" not in tail


def test_insert_card_plan_sees_no_later_records_or_seeds(env):
    first = _card(env, "甲", chapters=1)
    target = _card(env, "目标卡", chapters=1)
    later = _card(env, "后面的卡", chapters=1)
    line = lines.create_line(env.root, env.nid, "求生", "活下去")
    for card_id, word in ((first, "早先"), (target, "当下"), (later, "日后")):
        chapter = _chapters(env, card_id)[0]
        lines.add_record(env.root, env.nid, line["id"], f"{word}的记录", chapter_id=chapter)
        seeds.add_found(env.root, env.nid, f"{word}的伏笔", chapter, planted=True)
    env.fake.refill(plan_reply(2))
    res = env.client.post(_url(env, target, "/review/insert-card"), json={"title": "钥匙", "story": "先交代钥匙。"})
    assert res.status_code == 200
    user = env.fake.calls[-1][1]
    assert "早先的记录" in user and "早先的伏笔" in user
    for word in ("当下的记录", "当下的伏笔", "日后的记录", "日后的伏笔"):
        assert word not in user


def test_suggested_card_chapter_has_no_label(env):
    card_id = plan.new_card_id(env.root, env.nid)
    plan.add_card(env.root, env.nid, card_id, "", "# 建议", pending=plan.PENDING_NEW, source="ai", volume=env.vol)
    suggested = plan.add_planned_chapter(env.root, env.nid, card_id, volume=env.vol, task="开场")["id"]
    kept = _chapters(env, _card(env, "甲", chapters=1))[0]
    with db.session(env.root, env.nid) as s:
        assert (lines.chapter_label(s, suggested), lines.chapter_label(s, kept)) == ("", "第 1 章")
