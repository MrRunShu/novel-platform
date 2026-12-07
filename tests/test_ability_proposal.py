"""AI 提的能力与规则修改：patch 合并、待确认存取、采纳（结构和概述）、撤销、拒绝，聊天工具只在世界观页注册。"""

import copy

import pytest
from conftest import make_service
from fastapi.testclient import TestClient

from novel_platform.chat.agent import Page
from novel_platform.app import create_app
from novel_platform.chat.tools import build_tools
from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import abilities, ability_proposal, changes, db, docs, novels, plan

CATEGORIES = {"能力与规则": "世界设定"}


def _item(name, **kw):
    return {"name": name, **kw}


def _doc():
    return {
        "rules": [{"name": "不可违背", "text": "守恒"}],
        "systems": [
            {
                "name": "非凡者",
                "layers": [
                    {"name": "途径"},
                    {"name": "序列"},
                    {"name": "程度", "shared": True, "shared_items": [_item("刚消化")]},
                ],
                "items": [_item("占卜家", children=[_item("序列9"), _item("序列8")])],
            }
        ],
    }


def _overview(root, nid, text="旧概述"):
    """这本书里"能力与规则"那份设定，正文设成 text。"""
    found = docs.find_by_name(root, nid, "能力与规则", CATEGORIES)
    docs.write_doc(root, nid, found["id"], text)
    return found


@pytest.fixture
def book(tmp_path):
    nid = novels.create(tmp_path, "甲")
    overview = _overview(tmp_path, nid)
    saved = abilities.put_abilities(tmp_path, nid, _doc())
    return tmp_path, nid, overview, saved


def _ids(saved):
    system = saved["systems"][0]
    path = system["items"][0]
    return {
        "rule": saved["rules"][0]["id"],
        "system": system["id"],
        "layer0": system["layers"][0]["id"],
        "layer1": system["layers"][1]["id"],
        "layer2": system["layers"][2]["id"],
        "path": path["id"],
        "kid": path["children"][0]["id"],
    }


def add(parent, kind, data):
    return {"op": "add", "parent": parent, "kind": kind, "data": data}


# ---- patch 合并 ----


def test_every_layer_has_an_id_after_put(book):
    _, _, _, saved = book
    assert all(layer["id"] for layer in saved["systems"][0]["layers"])


def test_patch_adds_sets_and_removes_by_id(book):
    root, nid, _, saved = book
    i = _ids(saved)
    patch = abilities.parse_patch(
        {
            "ops": [
                add("root", "rule", {"name": "新规则", "text": "x"}),
                add(i["path"], "item", {"name": "序列7"}),
                add(i["system"], "item", {"name": "歌者途径"}),
                add(i["layer0"], "item", {"name": "战士途径"}),
                add(i["layer2"], "item", {"name": "消化完"}),
                add(i["system"], "layer", {"name": "第四层", "shared": True}),
                {"op": "set", "id": i["kid"], "fields": {"text": "占卜家的说明", "name": "序列九"}},
                {"op": "set", "id": "root", "fields": {"supernatural": "超常"}},
                {"op": "remove", "id": i["rule"]},
            ]
        }
    )
    merged = abilities.apply_patch(saved, patch)
    system = merged["systems"][0]
    assert [r["name"] for r in merged["rules"]] == ["新规则"]
    assert [c["name"] for c in system["items"][0]["children"]] == ["序列九", "序列8", "序列7"]
    assert system["items"][0]["children"][0]["text"] == "占卜家的说明"
    assert [x["name"] for x in system["items"]] == ["占卜家", "歌者途径", "战士途径"]
    assert [x["name"] for x in system["layers"][2]["shared_items"]] == ["刚消化", "消化完"]
    assert system["layers"][3]["name"] == "第四层" and merged["supernatural"] == "超常"
    assert saved["rules"] and abilities.get_abilities(root, nid) == saved  # 不改传入的，也没存
    abilities.check_patch(root, nid, patch)


def test_patch_with_data_nesting_builds_a_whole_system(book):
    root, nid, _, saved = book
    data = {"name": "斗气", "layers": [{"name": "阶"}], "items": [_item("一阶"), _item("二阶")]}
    patch = abilities.parse_patch({"ops": [add("root", "system", data)]})
    stored = abilities.put_abilities(root, nid, abilities.apply_patch(saved, patch))
    assert [x["name"] for x in stored["systems"][1]["items"]] == ["一阶", "二阶"]
    assert all(x["id"] for x in stored["systems"][1]["items"])


@pytest.mark.parametrize(
    "ops, message",
    [
        ([{"op": "remove", "id": "nosuchid0000"}], "找不到"),
        ([{"op": "set", "id": "nosuchid0000", "fields": {"name": "x"}}], "找不到"),
        ([add("root", "item", {"name": "x"})], "root"),
        ([add("root", "rule", {"id": "abcdefghijkl", "name": "x"})], "不要带 id"),
        ([{"op": "set", "id": "root", "fields": {"rules": []}}], "不能碰"),
    ],
)
def test_bad_ops_are_rejected_when_applied(book, ops, message):
    _, _, _, saved = book
    with pytest.raises(InvalidInput, match=message):
        abilities.apply_patch(saved, abilities.parse_patch({"ops": ops}))


def test_ops_that_break_the_document_are_rejected_by_the_whole_check(book):
    root, nid, _, saved = book
    i = _ids(saved)
    bad = [
        {"op": "set", "id": i["kid"], "fields": {"colour": "红"}},  # 多余字段
        {"op": "set", "id": i["rule"], "fields": {"name": ""}},  # 名字不能空
        add(i["kid"], "item", {"name": "太深"}),  # 序列下面是共用层，序列项不能再挂 children
        add(i["layer1"], "item", {"name": "孤儿"}),  # 非第 1 层、不共用的层要挂在上一层某项下
    ]
    for op in bad:
        with pytest.raises(InvalidInput):
            abilities.check_patch(root, nid, abilities.parse_patch({"ops": [op]}))


@pytest.mark.parametrize(
    "raw", [{}, {"ops": []}, {"ops": [{"op": "move", "id": "x"}]}, {"ops": [{"op": "set", "id": "root"}]}, {"ops": "x"}]
)
def test_malformed_patch_shapes_are_rejected(raw):
    with pytest.raises(InvalidInput):
        abilities.parse_patch(raw)


def test_with_ids_fills_missing_layer_ids_on_old_books(book):
    root, nid, _, _ = book
    with db.session(root, nid) as s:
        stored = copy.deepcopy(novels.get_book(s, nid).abilities)
        for layer in stored["systems"][0]["layers"]:
            layer.pop("id")
        novels.get_book(s, nid).abilities = stored
    assert all(layer["id"] for layer in abilities.with_ids(root, nid)["systems"][0]["layers"])


# ---- 待确认修改 ----


def _propose(book, **patch):
    root, nid, _, _ = book
    patch.setdefault("ops", [])
    return ability_proposal.propose(root, nid, "补一条规则", patch, CATEGORIES)


def test_propose_stores_one_proposal_and_new_overwrites_old(book):
    root, nid, _, _ = book
    got = _propose(book, ops=[add("root", "rule", {"name": "新规则"})])
    assert got["summary"] == "补一条规则" and got["points"] == ["新增规则「新规则」"]
    assert ability_proposal.get(root, nid)["points"] == got["points"]
    _propose(book, overview="新概述")
    assert ability_proposal.get(root, nid)["points"] == ["改写概述"]


def test_points_read_in_names(book):
    _, _, _, saved = book
    i = _ids(saved)
    got = _propose(
        book,
        ops=[
            add(i["path"], "item", {"name": "序列7"}),
            {"op": "set", "id": i["kid"], "fields": {"text": "x"}},
            {"op": "remove", "id": i["rule"]},
        ],
    )
    assert got["points"] == [
        "新增条目「序列7」（在「非凡者 › 占卜家」下）",
        "修改「非凡者 › 序列9」的说明",
        "删除「不可违背」",
    ]


def test_invalid_proposal_is_refused_and_nothing_is_stored(book):
    root, nid, _, _ = book
    with pytest.raises(InvalidInput):
        _propose(book, ops=[{"op": "remove", "id": "nosuchid0000"}])
    with pytest.raises(InvalidInput, match="summary"):
        ability_proposal.propose(root, nid, " ", {"overview": "x"}, CATEGORIES)
    assert ability_proposal.get(root, nid) is None


@pytest.mark.parametrize(
    ("parent", "kind", "name", "existing"),
    [
        ("root", "rule", "不可违背", "rule"),
        ("root", "system", " 非凡者 ", "system"),
        ("system", "layer", "途径", "layer0"),
        ("system", "item", "占卜家", "path"),
        ("layer0", "item", "占卜家", "path"),  # 第 1 层的 id 和体系 id 指的是同一组条目
        ("path", "item", "序列9", "kid"),
    ],
)
def test_adding_a_name_that_already_exists_there_is_refused_with_its_id(book, parent, kind, name, existing):
    root, nid, _, saved = book
    i = _ids(saved)
    data = {"name": name, "shared": True} if kind == "layer" else {"name": name}  # 共用层下面只能再接共用层
    op = add(i.get(parent, parent), kind, data)
    with pytest.raises(InvalidInput) as refused:
        _propose(book, ops=[add("root", "rule", {"name": "无关的新规则"}), op])
    assert f"已经有同名的「{name.strip()}」（id: {i[existing]}）" in str(refused.value)
    assert "set" in str(refused.value) and "remove" in str(refused.value)
    assert ability_proposal.get(root, nid) is None


@pytest.mark.parametrize(
    "ops",
    [
        [add("root", "rule", {"name": "R"}), add("root", "rule", {"name": "R"})],
        [add("root", "system", {"name": "S", "layers": [{"name": "层"}], "items": [_item("甲"), _item("甲")]})],
    ],
)
def test_adding_the_same_name_twice_in_one_patch_is_refused(book, ops):
    with pytest.raises(InvalidInput, match="新增了两个"):
        _propose(book, ops=ops)


def test_names_may_repeat_when_freed_elsewhere_or_still_placeholders(book):
    _, _, _, saved = book
    i = _ids(saved)
    _propose(book, ops=[{"op": "remove", "id": i["rule"]}, add("root", "rule", {"name": "不可违背"})])
    _propose(book, ops=[add("root", "rule", {"name": "不可违背"}), {"op": "remove", "id": i["rule"]}])
    _propose(
        book,
        ops=[
            {"op": "set", "id": i["rule"], "fields": {"name": "守恒"}},
            add("root", "rule", {"name": "不可违背"}),
        ],
    )
    _propose(book, ops=[add("root", "system", {"name": "不可违背"})])  # 不同类
    _propose(book, ops=[add(i["system"], "item", {"name": "序列9"})])  # 不同父节点
    _propose(book, ops=[add(i["path"], "item", {"name": "（待定）"}), add(i["path"], "item", {"name": "（待定）"})])


def test_duplicates_already_in_the_book_do_not_block_other_proposals(book):
    root, nid, _, saved = book
    saved["rules"].append({"name": "不可违背"})
    abilities.put_abilities(root, nid, saved)
    assert _propose(book, ops=[add("root", "rule", {"name": "新规则"})])


def test_reject_clears_and_is_idempotent(book):
    root, nid, _, saved = book
    _propose(book, overview="新概述")
    ability_proposal.reject(root, nid)
    ability_proposal.reject(root, nid)
    assert ability_proposal.get(root, nid) is None
    assert abilities.get_abilities(root, nid) == saved


def test_accept_writes_structure_and_overview_and_both_can_be_undone(book):
    root, nid, overview, saved = book
    _propose(book, ops=[add("root", "rule", {"name": "新规则"})], overview="新概述")
    done = ability_proposal.accept(root, nid, CATEGORIES)
    assert ability_proposal.get(root, nid) is None
    assert [r["name"] for r in abilities.get_abilities(root, nid)["rules"]] == ["不可违背", "新规则"]
    assert docs.get_doc(root, nid, overview["id"])["text"] == "新概述"
    ability_proposal.undo(root, nid, done["structure"]["change_id"])
    assert abilities.get_abilities(root, nid) == saved
    changes.undo_change(root, nid, done["overview"]["change_id"], CATEGORIES)
    assert docs.get_doc(root, nid, overview["id"])["text"] == "旧概述"


def test_undo_restores_the_whole_old_document_and_refuses_after_hand_edits(book):
    root, nid, _, _ = book
    _propose(book, ops=[add("root", "rule", {"name": "新规则"})])
    done = ability_proposal.accept(root, nid, CATEGORIES)
    assert done["overview"] is None
    edited = abilities.get_abilities(root, nid)
    edited["supernatural"] = "手改"
    abilities.put_abilities(root, nid, edited)
    with pytest.raises(InvalidInput, match="不能直接撤销"):
        ability_proposal.undo(root, nid, done["structure"]["change_id"])
    with pytest.raises(NotFound):
        ability_proposal.undo(root, nid, "nosuchchange")


def test_accept_with_failing_structure_changes_nothing_and_keeps_the_proposal(book):
    root, nid, overview, saved = book
    i = _ids(saved)
    _propose(book, ops=[add(i["path"], "item", {"name": "序列7"})], overview="新概述")
    # 存的提议被改成"合并后整份不合格"（哈希仍对得上）：序列项下加 children，但这一层已经被改成共用
    stored = ability_proposal._read(root, nid)
    stored["patch"]["ops"] = [add(i["kid"], "item", {"name": "太深"})]
    ability_proposal._write(root, nid, stored)
    with pytest.raises(InvalidInput):
        ability_proposal.accept(root, nid, CATEGORIES)
    assert docs.get_doc(root, nid, overview["id"])["text"] == "旧概述"  # 概述也没改
    assert abilities.get_abilities(root, nid) == saved
    assert ability_proposal.get(root, nid) is not None


def test_accept_refuses_when_the_document_changed_after_proposing(book):
    root, nid, overview, saved = book
    _propose(book, ops=[add("root", "rule", {"name": "新规则"})])
    edited = copy.deepcopy(saved)
    edited["rules"][0]["text"] = "手改了"
    abilities.put_abilities(root, nid, edited)
    with pytest.raises(InvalidInput, match="请重新提"):
        ability_proposal.accept(root, nid, CATEGORIES)
    assert ability_proposal.get(root, nid) is not None
    abilities.put_abilities(root, nid, saved)
    ability_proposal.accept(root, nid, CATEGORIES)  # 改回来就对得上了
    _propose(book, overview="再改概述")
    docs.write_doc(root, nid, overview["id"], "手改的概述")
    with pytest.raises(InvalidInput, match="请重新提"):
        ability_proposal.accept(root, nid, CATEGORIES)


def test_accept_without_proposal_is_not_found(book):
    root, nid, _, _ = book
    with pytest.raises(NotFound):
        ability_proposal.accept(root, nid, CATEGORIES)


def test_schema_upgrade_is_idempotent(book):
    root, nid, _, _ = book
    engine = db.engine_for(root, nid)
    with engine.begin() as conn:
        db._add_abilities_proposal(conn)
        db._add_abilities_proposal(conn)


# ---- 聊天工具和接口 ----


def _tools(svc, nid, scope):
    return {t.name: t for t in build_tools(svc.chat._tool_context(nid, Page(scope, card_visible=True)))}


def test_abilities_tools_only_exist_on_the_world_page(tmp_path):
    svc, _ = make_service(tmp_path, [])
    nid = svc.create_novel("书")
    mine = {"read_abilities", "propose_abilities"}
    assert mine <= _tools(svc, nid, "world").keys()
    assert not mine & _tools(svc, nid, f"volume:{plan.first_volume(tmp_path, nid)}").keys()


def test_propose_tool_stores_without_writing_and_reports_errors_as_text(tmp_path):
    svc, _ = make_service(tmp_path, [])
    nid = svc.create_novel("书")
    tools = _tools(svc, nid, "world")
    _overview(tmp_path, nid)
    text, _ = tools["read_abilities"].func()
    assert "旧概述" in text
    ok, events = tools["propose_abilities"].func(summary="加规则", ops=[add("root", "rule", {"name": "R"})])
    assert events[0]["event"] == "proposed" and "不要说已经改了" in ok
    assert abilities.get_abilities(tmp_path, nid)["rules"] == []
    assert ability_proposal.get(tmp_path, nid) is not None
    bad, events = tools["propose_abilities"].func(summary="删", ops=[{"op": "remove", "id": "nosuchid0000"}])
    assert bad.startswith("没提成：") and events == []


def test_http_get_accept_undo_reject(tmp_path):
    svc, _ = make_service(tmp_path, [])
    client = TestClient(create_app(svc))
    nid = client.post("/api/novels", json={"title": "书"}).json()["novel_id"]
    _overview(tmp_path, nid)
    base = f"/api/novels/{nid}/abilities"
    assert client.get(f"{base}/proposal").json() is None
    assert client.post(f"{base}/proposal/accept").status_code == 404
    ability_proposal.propose(
        tmp_path, nid, "加规则", {"ops": [add("root", "rule", {"name": "R"})], "overview": "新概述"}, svc.categories
    )
    assert client.get(f"{base}/proposal").json()["points"] == ["改写概述", "新增规则「R」"]
    done = client.post(f"{base}/proposal/accept").json()
    assert client.get(base).json()["rules"][0]["name"] == "R"
    assert client.post(f"{base}/undo/{done['structure']['change_id']}").status_code == 200
    assert client.get(base).json()["rules"] == []
    assert client.post(f"/api/novels/{nid}/undo/{done['overview']['change_id']}").status_code == 200
    ability_proposal.propose(tmp_path, nid, "加规则", {"overview": "又一版"}, svc.categories)
    assert client.post(f"{base}/proposal/reject").json() == {"ok": True}
    assert client.get(f"{base}/proposal").json() is None
