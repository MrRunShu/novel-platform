"""线与资源的整条链路：规划 -> 逐章写 -> 写后更新提出待确认 -> 作者经 HTTP 采纳或拒绝 -> 重新规划被拒绝。
案例是设计草案第三节的《诡秘之主》第四部第一张卡（三个单元、四章）。模型是一个按真实调用顺序排好回复的假模型，
所以这里测的是各部件接在一起之后的样子；每一部件自己的细节在 test_plan_card、test_lines_update 里。"""

import json
from types import SimpleNamespace

import pytest
from conftest import GUIDE, PLAN_GUIDE, FakeChat, fake_id, plan_reply
from fastapi.testclient import TestClient
from sqlalchemy import select

from novel_platform.app import create_app
from novel_platform.llm.client import load_prompt
from novel_platform.service import Service
from novel_platform.storage import db, lines, plan, resources, units
from novel_platform.storage.models import Card, Chapter, Faction, Line, Person
from novel_platform.writing.write_chapter import write_chapter

NOTES, DEBT, RED, LINK = "盗安提哥努斯笔记", "欠信使小姐的债", "红祭司", "莎伦的联络"
NOTES_ROLE = "获得晋升信息"
RED_ROLE = "查清威廉姆斯街的红祭司仪式，和脱困恶灵的去向"
SEEDED_NOTES = "笔记落在了安提哥努斯家族手里"  # 线库里本来就有的已确认记录
SEEDED_DEBT = "欠下了信使小姐一万金币"
PREV_END = "第三部结束：克莱恩走出了灰雾"
CH4_TASK = "克莱恩查看地面的血迹，推断恶灵的去向，莎伦留下收信地址。"
ENDPOINT = "克莱恩推断恶灵很可能已脱困，莎伦留下了联络方式。"

Q1 = "粗拟计划：租房、雇仆人、常去圣赛缪尔教堂祈祷奉献"
Q2 = "托艾辛格卖股份，凑钱还债"
Q3 = "一张不该有的第二张高背椅"
Q4 = "恶灵很可能已脱困"
Q5 = "联络方式写在一张便条上"

# 每章：(写章回复, 摘要, 写后更新的回复)。摘要里不能出现各章要被记成线记录的原文：后面的章会读到摘要。
CHECK = json.dumps({"reached": True, "note": ""})
CHAPTERS = [
    (f"# 立富翁\n\n克莱恩在贝克兰德租下了房子，拟好了{Q1}。\n\n夜里他写下了第一页。", "克莱恩定下了富翁身份的安排。"),
    (
        f"# 卖股份\n\n克莱恩找到艾辛格，{Q2}。\n\n他又把项链和毒素瓶交给莎伦，请她找买家。",
        "克莱恩把手头的东西托人变现。",
    ),
    (f"# 威廉姆斯街\n\n克莱恩和莎伦走进遗迹。\n\n正中摆着{Q3}。", "两人在遗迹里发现了异常的摆设。"),
    (f"# 脱困\n\n克莱恩推断{Q4}。\n\n莎伦的{Q5}，她留给了他。", "两人离开遗迹，莎伦留下了联系方式。"),
]


def _update(records=(), changes=(), new_lines=()) -> str:
    return json.dumps(
        {"线记录": list(records), "资源变化": list(changes), "新线候选": list(new_lines)}, ensure_ascii=False
    )


def _record(line, kind, quote, note=""):
    return {"线": line, "种类": kind, "原文": quote, "说明": note}


UPDATES = [
    _update([_record(NOTES, "进展", Q1, "粗拟计划")]),
    _update(
        [_record(DEBT, "进展", Q2, "卖股份还债")],
        [
            {"人物": "克莱恩", "资源": "股份", "变化": "变化", "结果": "待卖", "说明": "托艾辛格卖"},
            {"人物": "克莱恩", "资源": "项链和毒素瓶", "变化": "变化", "结果": "待卖", "说明": "交给莎伦"},
        ],
    ),
    _update([_record(RED, "伏笔", Q3, "第二张高背椅")], new_lines=[{"名称": RED, "作用": RED_ROLE}]),
    _update(
        [_record(RED, "伏笔", Q4, "恶灵脱困"), _record(LINK, "伏笔", Q5)],
        [{"人物": "克莱恩", "资源": "莎伦的收信地址", "变化": "获得", "说明": ""}],
        # 红祭司是本卡规划时建的候选线，写后更新看得到它，直接记录即可，不必再列进新线候选
        [{"名称": LINK, "作用": "之后和莎伦的往来"}],
    ),
]
PROPOSED = [
    {"records": 1, "resources": 0, "lines": 0},
    {"records": 1, "resources": 2, "lines": 0},
    {"records": 1, "resources": 0, "lines": 0},  # 红祭司规划时已建成候选线，这里复用，不重复算
    {"records": 2, "resources": 1, "lines": 1},  # 红祭司没再列进新线候选，只新建莎伦的联络
]


def _use(name, kind, note=""):
    return {"线": name, "种类": kind, "说明": note}


def _need(*names):
    return [{"类型": "人物", "名称": n} for n in names]


def _plan_reply() -> str:
    """附录 1.3/1.5 的格式：三个单元、四章、新线候选红祭司、股份变化（待卖）发生在第 2 章、收信地址获得在第 4 章。
    第 3 章另带一条盗笔记的进展：红祭司这条线还是待确认的，写章不发它，要有一条已确认的线才能看出"涉及的线"段发什么。"""
    body = {
        "故事": "克莱恩立起富翁身份，凑钱还债，又和莎伦探遗迹。",
        "终点": ENDPOINT,
        "人物状态变化": [],
        "单元表": [
            {
                "单元": 1,
                "名称": "立富翁身份，开篇",
                "功能": ["交代世界观，开启这一卷"],
                "次要目标": [],
                "线": [_use(NOTES, "进展", "租房")],
            },
            {
                "单元": 2,
                "名称": "托艾辛格卖股份",
                "功能": ["交代资源的去向"],
                "次要目标": [],
                "线": [_use(DEBT, "进展", "还债")],
            },
            {
                "单元": 3,
                "名称": "和莎伦探遗迹",
                "功能": ["揭示世界观"],
                "次要目标": [],
                "线": [_use(RED, "伏笔", "高背椅")],
            },
        ],
        "章表": [
            {
                "章号": 1,
                "张力": 2,
                "标题": "立富翁",
                "单元": 1,
                "功能": "克莱恩租房、雇仆人，定下富翁身份。",
                "章末情形": "克莱恩写下了第一页计划。",
                "需要的设定": _need("克莱恩"),
                "不发的东西": [],
                "线": [_use(NOTES, "进展", "粗拟计划")],
            },
            {
                "章号": 2,
                "张力": 3,
                "标题": "卖股份",
                "单元": 2,
                "功能": "克莱恩托艾辛格卖股份，把项链和毒素瓶交给莎伦。",
                "章末情形": "莎伦收下了项链和毒素瓶。",
                "需要的设定": _need("克莱恩", "莎伦"),
                "不发的东西": [],
                "线": [_use(DEBT, "进展", "托人卖股份还债")],
            },
            {
                "章号": 3,
                "张力": 4,
                "标题": "威廉姆斯街",
                "单元": 3,
                "功能": "克莱恩和莎伦走进遗迹，发现里面摆着第二张高背椅。",
                "章末情形": "两人站在第二张高背椅前，还没弄清它是做什么的。",
                "需要的设定": _need("克莱恩", "莎伦"),
                "不发的东西": [{"名称": "恶灵已脱困", "类型": "情节", "关键词": ["恶灵已经脱困", "恶灵不在了"]}],
                "线": [_use(RED, "伏笔", "第二张高背椅"), _use(NOTES, "进展", "照计划去教堂")],
            },
            {
                "章号": 4,
                "张力": 5,
                "标题": "脱困",
                "单元": 3,
                "功能": CH4_TASK,
                "章末情形": ENDPOINT,
                "需要的设定": _need("克莱恩", "莎伦"),
                "不发的东西": [],
                "线": [_use(RED, "伏笔", "恶灵可能已脱困")],
            },
        ],
        "资源变化": [
            {"人物": "克莱恩", "资源": "股份", "变化": "变化", "发生在章": 2, "说明": "待卖"},
            {"人物": "克莱恩", "资源": "项链和毒素瓶", "变化": "变化", "发生在章": 2, "说明": "待卖"},
            {"人物": "克莱恩", "资源": "莎伦的收信地址", "变化": "获得", "发生在章": 4, "说明": ""},
        ],
        "新线候选": [{"名称": RED, "作用": RED_ROLE}],
        "缺信息的问题": ["红祭司这条线要不要长期留着？"],
    }
    return json.dumps(body, ensure_ascii=False)


def _replan_reply() -> str:
    """第二张卡的重新规划：两个单元、三章，另带一条新线候选。"""
    body = json.loads(plan_reply(3))
    body["单元表"] = [
        {"单元": 1, "名称": "新一", "功能": ["开头"], "次要目标": [], "线": []},
        {"单元": 2, "名称": "新二", "功能": ["收尾"], "次要目标": [], "线": [_use("达尼兹", "伏笔", "埋下")]},
    ]
    for n, chapter in enumerate(body["章表"]):
        chapter["单元"] = 1 if n == 0 else 2
        chapter["线"] = [_use("达尼兹", "伏笔", "埋下")] if n == 2 else []
    body["新线候选"] = [{"名称": "达尼兹", "作用": "之后会找上门"}]
    return json.dumps(body, ensure_ascii=False)


def _responses() -> list[str]:
    """按真实调用顺序：规划；每章 写、摘要、章末检测、写后更新。"""
    out = [_plan_reply()]
    for (text, summary), update in zip(CHAPTERS, UPDATES):
        out += [text, summary, CHECK, update]
    return out


def _call(story, chapter_no: int, step: int):
    """假模型收到的第 chapter_no 章的第 step 次调用（0 写、1 摘要、2 章末检测、3 写后更新）：(系统提示词, 用户消息)。"""
    return story.model.calls[1 + 4 * (chapter_no - 1) + step]


def _sections(user: str) -> dict[str, str]:
    """写章输入按"## 标题"切开：{标题: 内容}。"""
    return {c.partition("\n")[0]: c.partition("\n")[2] for c in ("\n\n" + user).split("\n\n## ")[1:]}


def _pending(root, nid, line_id):
    return [r for r in lines.read_line(root, nid, line_id)["records"] if r["state"] == "pending"]


@pytest.fixture
def planned(tmp_path):
    """建好书、前一卷的卡（带线库里已确认的记录）、这一卷的空卡，并已经规划过。"""
    model = FakeChat(responses=_responses())
    svc = Service(tmp_path, lambda: model, GUIDE, plan_guide=PLAN_GUIDE)
    nid = svc.create_novel("诡秘之主")
    vol1 = plan.first_volume(tmp_path, nid)
    vol2 = plan.create_volume(tmp_path, nid)
    with db.session(tmp_path, nid) as s:
        s.add(Faction(id=fake_id("fac"), position=1, name="塔罗会"))
        for n, (key, name) in enumerate((("klein", "克莱恩"), ("sharon", "莎伦")), 1):
            s.add(Person(id=fake_id(key), faction_id=fake_id("fac"), position=n, name=name, body=f"{name}，占卜家。"))
    klein, sharon = fake_id("klein"), fake_id("sharon")
    for name in ("股份", "项链和毒素瓶"):
        resources.add_resource(tmp_path, nid, klein, name)

    last = plan.new_card_id(tmp_path, nid)
    plan.add_card(tmp_path, nid, last, "开头", "# 灰雾之上\n\n第三部的收尾。", volume=vol1)
    ending = plan.add_card_chapter(tmp_path, nid, last, "收尾", "第三部最后一章。", volume=vol1)["id"]
    plan.set_card_endpoint(tmp_path, nid, last, PREV_END, volume=vol1)
    notes = lines.create_line(tmp_path, nid, NOTES, NOTES_ROLE)
    debt = lines.create_line(tmp_path, nid, DEBT, "还清欠信使小姐的一万金币")
    lines.add_record(tmp_path, nid, notes["id"], "伏笔", SEEDED_NOTES, chapter_id=ending)
    lines.add_record(tmp_path, nid, debt["id"], "伏笔", SEEDED_DEBT, chapter_id=ending)

    card = plan.new_card_id(tmp_path, nid)
    plan.add_card(tmp_path, nid, card, "开头", "# 立富翁\n\n克莱恩立起富翁身份，凑钱还债，探遗迹。", volume=vol2)
    svc.plan_card_chapters(nid, vol2, card)
    svc.accept(nid, vol2, card)
    return SimpleNamespace(
        root=tmp_path,
        svc=svc,
        model=model,
        nid=nid,
        vol=vol2,
        card=card,
        klein=klein,
        sharon=sharon,
        notes=notes["id"],
        debt=debt["id"],
    )


@pytest.fixture
def written(planned):
    """四章按顺序写完，planned.events 是每章的事件。"""
    planned.events = [
        list(write_chapter(planned.svc, planned.nid, planned.vol, planned.card, mode="new")) for _ in range(4)
    ]
    return planned


def _chapters(story, statuses=plan.CHAPTER_STATUSES):
    return plan.read_card_chapters(story.root, story.nid, story.card, statuses=statuses, volume=story.vol)


def _line_id(story, name):
    return next(x["id"] for x in lines.list_lines(story.root, story.nid) if x["name"] == name)


# ---- 规划 ----


def test_the_planning_input_carries_library_people_resources_and_the_previous_endpoint(planned):
    system, user = planned.model.calls[0]
    assert "{{" not in system
    assert f"上一张卡的终点（可为空）：{PREV_END}" in user
    assert f"- {NOTES}；作用：{NOTES_ROLE}；已有记录：" in user and f"原文「{SEEDED_NOTES}」" in user
    assert f"- {DEBT}；" in user and f"原文「{SEEDED_DEBT}」" in user
    assert "第 1 卷第 1 张卡第 1 章" in user
    assert "克莱恩：" in user and "莎伦：" in user
    assert "股份［现在：持有］" in user and "项链和毒素瓶［现在：持有］" in user


def test_units_chapters_new_line_and_planned_resources_are_stored(planned):
    chapters = _chapters(planned)
    with db.session(planned.root, planned.nid) as s:
        stored = units.card_units(s, planned.card)
        assert [(u.name, u.functions) for u in stored] == [
            ("立富翁身份，开篇", ["交代世界观，开启这一卷"]),
            ("托艾辛格卖股份", ["交代资源的去向"]),
            ("和莎伦探遗迹", ["揭示世界观"]),
        ]
        red = s.scalars(select(Line).where(Line.name == RED)).one()
        assert (red.state, red.role) == ("pending", RED_ROLE)
        card = s.get(Card, planned.card)
        assert card.candidate_lines == [red.id]
        assert card.questions == [{"q": "红祭司这条线要不要长期留着？", "a": ""}]
        assert [u.lines for u in stored][2] == [{"line_id": red.id, "kind": "伏笔", "note": "高背椅"}]
        rows = {c.position: c for c in s.scalars(select(Chapter).where(Chapter.card_id == planned.card))}
        assert [rows[n].unit_id for n in (1, 2, 3, 4)] == [stored[0].id, stored[1].id, stored[2].id, stored[2].id]
        assert [i["line_id"] for i in rows[3].lines] == [red.id, planned.notes]
        assert card.planned_resources == [
            {
                "person_id": planned.klein,
                "resource": "股份",
                "kind": "变化",
                "chapter_id": chapters[1]["id"],
                "note": "待卖",
            },
            {
                "person_id": planned.klein,
                "resource": "项链和毒素瓶",
                "kind": "变化",
                "chapter_id": chapters[1]["id"],
                "note": "待卖",
            },
            {
                "person_id": planned.klein,
                "resource": "莎伦的收信地址",
                "kind": "获得",
                "chapter_id": chapters[3]["id"],
                "note": "",
            },
        ]
    assert [c["position"] for c in chapters] == [1, 2, 3, 4]


# ---- 逐章写 ----


def test_every_chapter_makes_the_four_calls_in_order_and_ends_with_the_proposal(written):
    calls = written.model.calls
    assert len(calls) == 1 + 4 * 4  # 一次规划，之后每章四次调用
    for n, events in enumerate(written.events, 1):
        names = [e["event"] for e in events]
        assert names[-3:] == ["summary", "proposed", "done"]
        assert [_call(written, n, step)[0] for step in (0, 1, 2, 3)] == [
            load_prompt("plan_chapter_draft"),
            load_prompt("chapter_summary"),
            load_prompt("chapter_check"),
            load_prompt("line_update"),
        ]
        expected = PROPOSED[n - 1]
        assert events[-1]["data"]["proposed"] == expected
        assert events[-1]["data"]["check"]["reached"] is True
        assert events[-2]["data"] == expected
    assert sum(e["event"] == "proposed" for events in written.events for e in events) == 4
    assert [c["status"] for c in _chapters(written)] == ["done"] * 4


def test_writing_chapter_three_sends_only_earlier_confirmed_records_and_no_later_plan(written):
    user = _call(written, 3, 0)[1]
    section = _sections(user)["涉及的线"]
    assert f"### {NOTES}" in section and "本章要做：进展——照计划去教堂" in section
    assert f"「{SEEDED_NOTES}」" in section  # 此前已确认的记录
    assert Q1 not in section  # 第一章提出的记录还是待确认的，不发
    assert RED not in section  # 红祭司是待确认的候选线，整条不发
    assert NOTES_ROLE not in user and RED_ROLE not in user  # 线的作用是终点，写章不能知道
    assert CH4_TASK not in user and ENDPOINT not in user and "查看地面的血迹" not in user  # 第 4 章的计划


def test_planned_resource_changes_reach_the_writer_of_their_chapter_only(written):
    assert "- 克莱恩：股份（现在：持有）；本章计划：变化——待卖" in _sections(_call(written, 2, 0)[1])["用到的资源"]
    assert "用到的资源" not in _sections(_call(written, 3, 0)[1])
    assert "- 克莱恩：莎伦的收信地址（现在还没有）；本章计划：获得" in _sections(_call(written, 4, 0)[1])["用到的资源"]


def test_everything_the_update_proposes_is_pending_and_positions_match_the_text(written):
    ids = [c["id"] for c in _chapters(written)]
    body = {n: plan.read_chapter(written.root, written.nid, ids[n - 1])["body"] for n in (1, 2, 3, 4)}
    expected = {
        written.notes: [(1, "进展", Q1)],
        written.debt: [(2, "进展", Q2)],
        _line_id(written, RED): [(3, "伏笔", Q3), (4, "伏笔", Q4)],
        _line_id(written, LINK): [(4, "伏笔", Q5)],
    }
    for line_id, wanted in expected.items():
        got = _pending(written.root, written.nid, line_id)
        assert [(r["kind"], r["text"]) for r in got] == [(kind, text) for _, kind, text in wanted]
        for rec, (n, _, text) in zip(got, wanted):
            assert (rec["card_id"], rec["chapter_id"]) == (written.card, ids[n - 1])
            assert body[n][rec["start"] : rec["end"]] == text

    by_name = {x["name"]: x for x in lines.list_lines(written.root, written.nid)}
    assert {n: x["state"] for n, x in by_name.items()} == {NOTES: "", DEBT: "", RED: "pending", LINK: "pending"}
    assert by_name[LINK]["role"] == "之后和莎伦的往来"

    sheet = {r["name"]: r for r in resources.read_person_sheet(written.root, written.nid, written.klein)["resources"]}
    assert [(c["kind"], c["result"], c["state"]) for c in sheet["股份"]["changes"]] == [("变化", "待卖", "pending")]
    assert [(c["kind"], c["state"]) for c in sheet["项链和毒素瓶"]["changes"]] == [("变化", "pending")]
    assert sheet["股份"]["status"] == "持有"  # 待确认的变化不改资源状态
    assert (sheet["莎伦的收信地址"]["state"], [c["kind"] for c in sheet["莎伦的收信地址"]["changes"]]) == (
        "pending",
        ["获得"],
    )
    assert [c["chapter_id"] for c in sheet["股份"]["changes"]] == [ids[1]]


# ---- 作者确认 ----


def test_the_author_accepts_and_rejects_over_http(written):
    root, nid = written.root, written.nid
    client = TestClient(create_app(written.svc))
    base = f"/api/novels/{nid}"
    accept_note = _pending(root, nid, written.notes)[0]["id"]
    reject_debt = _pending(root, nid, written.debt)[0]["id"]
    sheet = resources.read_person_sheet(root, nid, written.klein)["resources"]
    stock_change = next(r for r in sheet if r["name"] == "股份")["changes"][0]["id"]

    assert client.post(f"{base}/pending/{accept_note}/accept").json() == {"ok": True}
    assert client.post(f"{base}/pending/{reject_debt}/reject").json() == {"ok": True}
    assert client.post(f"{base}/pending/{_line_id(written, RED)}/accept").json() == {"ok": True}
    assert client.post(f"{base}/pending/{stock_change}/accept").json() == {"ok": True}

    by_name = {x["name"]: x for x in client.get(f"{base}/lines").json()}
    assert by_name[NOTES]["record_count"] == 2 and by_name[NOTES]["open"] is True  # 本来的一条加采纳的一条
    assert by_name[DEBT]["record_count"] == 1 and by_name[DEBT]["open"] is True  # 被拒绝的没了
    assert reject_debt not in [r["id"] for r in client.get(f"{base}/lines/{written.debt}").json()["records"]]
    assert by_name[RED]["state"] == "" and by_name[RED]["open"] is True  # 采纳了线，它的记录还各自待确认
    assert by_name[RED]["record_count"] == 0 and len(_pending(root, nid, by_name[RED]["id"])) == 2
    assert by_name[LINK]["state"] == "pending"

    got = {r["name"]: r for r in client.get(f"{base}/people/{written.klein}/sheet").json()["resources"]}
    assert got["股份"]["status"] == "待卖" and got["股份"]["changes"][0]["state"] == ""
    assert got["项链和毒素瓶"]["status"] == "持有"  # 没确认的变化不改状态
    assert got["莎伦的收信地址"]["state"] == "pending"

    chapter = _chapters(written)[0]
    assert plan.read_chapter(root, nid, chapter["id"])["body"].count(Q1) == 1  # 拒绝和采纳都不动正文


# ---- 重新规划被拒绝 ----


def test_a_rejected_replan_leaves_no_candidate_line_and_restores_the_units(planned):
    root, nid, vol, svc = planned.root, planned.nid, planned.vol, planned.svc
    # 已经写了章的卡不能再规划，所以拿另一张卡来走"规划、采纳、重新规划、拒绝"
    other = plan.new_card_id(root, nid)
    plan.add_card(root, nid, other, "卷末尾", "# 第二张\n\n另一个故事。", volume=vol)
    planned.model.refill(plan_reply(2), _replan_reply())
    svc.plan_card_chapters(nid, vol, other)
    svc.accept(nid, vol, other)
    with db.session(root, nid) as s:
        before = [(u.id, u.name, u.functions) for u in units.card_units(s, other)]
        chapter_units = {c.position: c.unit_id for c in s.scalars(select(Chapter).where(Chapter.card_id == other))}
    names_before = {x["name"] for x in lines.list_lines(root, nid)}
    assert len(before) == 1 and set(chapter_units.values()) == {before[0][0]}

    svc.plan_card_chapters(nid, vol, other)
    with db.session(root, nid) as s:
        assert [u.name for u in units.card_units(s, other)] == ["新一", "新二"]
        assert s.get(Card, other).pending == plan.PENDING_REPLAN
        assert s.get(Card, other).candidate_lines != []
    assert "达尼兹" in {x["name"] for x in lines.list_lines(root, nid)}

    svc.reject(nid, vol, other)
    assert {x["name"] for x in lines.list_lines(root, nid)} == names_before  # 候选线没有残留
    with db.session(root, nid) as s:
        assert [(u.id, u.name, u.functions) for u in units.card_units(s, other)] == before
        assert {c.position: c.unit_id for c in s.scalars(select(Chapter).where(Chapter.card_id == other))} == (
            chapter_units
        )
        card = s.get(Card, other)
        assert card.pending == plan.NO_PENDING and card.candidate_lines == []
    assert _line_id(planned, RED)  # 第一张卡的候选线不受影响
