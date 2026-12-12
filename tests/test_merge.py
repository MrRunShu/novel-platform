"""writing/merge.py 和并入正文的路由：检查只提示不拦、AI 冲突检查（失败照样能并）、输入只看本卷和上一卷、
正文一变就退回、旧的改状态路由没了、老书「已完成」升级成已并入、线详情里节点的三种状态。"""

from types import SimpleNamespace

import pytest
from conftest import make_service, unarmed_engine
from fastapi.testclient import TestClient
from sqlalchemy import text

from novel_platform.app import create_app
from novel_platform.errors import InvalidInput
from novel_platform.storage import beats, db, lines, plan
from novel_platform.writing import merge

CLEAN = '{"冲突": []}'


@pytest.fixture
def env(tmp_path):
    svc, fake = make_service(tmp_path, [])
    nid = svc.create_novel("书")
    vol = plan.first_volume(tmp_path, nid)
    client = TestClient(create_app(svc))
    return SimpleNamespace(svc=svc, fake=fake, nid=nid, vol=vol, root=tmp_path, client=client)


def _card(root, nid, vol, title="夜奔", *, chapters=2) -> str:
    card_id = plan.new_card_id(root, nid)
    plan.add_card(root, nid, card_id, "", f"# {title}\n正文", volume=vol)
    for n in range(1, chapters + 1):
        plan.add_card_chapter(root, nid, card_id, f"第{n}章", f"正文{n}", volume=vol)
    return card_id


def _chapters(root, nid, vol, card_id) -> list[str]:
    return [c["id"] for c in plan.read_card_chapters(root, nid, card_id, volume=vol)]


def _url(env, card_id, tail=""):
    return f"/api/novels/{env.nid}/volumes/{env.vol}/cards/{card_id}{tail}"


def test_merge_requires_all_done(env):
    card_id = _card(env.root, env.nid, env.vol, chapters=1)
    plan.add_planned_chapter(env.root, env.nid, card_id, volume=env.vol, task="还没写")
    with pytest.raises(InvalidInput, match="没写完"):
        plan.merge_card(env.root, env.nid, card_id, volume=env.vol)
    assert env.client.post(_url(env, card_id, "/merge-check")).status_code == 400
    assert env.client.post(_url(env, card_id, "/merge")).status_code == 400
    empty = _card(env.root, env.nid, env.vol, "空卡", chapters=0)
    assert env.client.post(_url(env, empty, "/merge")).status_code == 400  # 没有章也不能并
    assert plan.read_card(env.root, env.nid, card_id, volume=env.vol)["status"] == plan.WORKING


def test_merge_check_hints(env):
    card_id = _card(env.root, env.nid, env.vol, chapters=3)
    first, second, third = _chapters(env.root, env.nid, env.vol, card_id)
    line = lines.create_line(env.root, env.nid, "线", "作用")
    lines.add_record(env.root, env.nid, line["id"], "她推门", chapter_id=first, state="pending")
    plan.update_chapter(env.root, env.nid, card_id, second, {"update_error": "超时"}, volume=env.vol)
    check = {"words": 3, "withheld_hits": [], "reached": False, "note": "停早了"}
    plan.update_chapter(env.root, env.nid, card_id, third, {"check": check}, volume=env.vol)
    env.fake.refill(CLEAN)
    got = env.client.post(_url(env, card_id, "/merge-check")).json()
    assert [h["kind"] for h in got["hints"]] == ["pending", "update_failed", "end"]
    assert got["hints"][0]["text"] == "还有 1 条线记录、0 条资源变化等你确认，并入后它们仍然等你确认"
    assert got["hints"][1]["text"] == "第 2 章写完后更新失败"
    assert got["hints"][2]["text"] == "第 3 章可能没写到计划的章末"
    assert got["ai_error"] == ""
    assert plan.read_card(env.root, env.nid, card_id, volume=env.vol)["status"] == plan.WORKING  # 检查不改状态


def test_merge_check_ai_conflict(env):
    card_id = _card(env.root, env.nid, env.vol)
    env.fake.refill(
        '{"冲突": [{"本卡": "第 5 章", "对照": "罗兰", "问题": "x", "建议": "y"}]}',  # 章号不在这张卡里：重问
        '{"冲突": [{"本卡": "第 2 章", "对照": "罗兰", "问题": "罗兰已经死了", "建议": "换个人"}]}',
    )
    got = merge.check_card(env.svc, env.nid, env.vol, card_id)
    assert got == {
        "hints": [{"kind": "conflict", "text": "第 2 章和「罗兰」对不上：罗兰已经死了。建议：换个人"}],
        "ai_error": "",
    }
    assert env.fake.calls[-1][0].startswith("你是一名长篇网文的审稿编辑")


def test_merge_check_ai_failure_still_ok(env):
    card_id = _card(env.root, env.nid, env.vol)
    env.fake.refill()  # 预设回复是空的：调用失败
    got = env.client.post(_url(env, card_id, "/merge-check")).json()
    assert got["hints"] == [] and got["ai_error"].startswith("AI 冲突检查没做成：")
    assert env.client.post(_url(env, card_id, "/merge")).json() == {"ok": True}
    assert plan.read_card(env.root, env.nid, card_id, volume=env.vol)["status"] == plan.MERGED


def test_merge_check_input_only_this_and_previous_volume(env):
    second = plan.create_volume(env.root, env.nid)
    third = plan.create_volume(env.root, env.nid)
    for vol, title in ((env.vol, "第一卷的卡"), (second, "第二卷的卡"), (third, "第三卷的卡")):
        plan.merge_card(env.root, env.nid, _card(env.root, env.nid, vol, title), volume=vol)
    checking = _card(env.root, env.nid, third, "要并的卡")
    env.fake.refill(CLEAN)
    merge.check_card(env.svc, env.nid, third, checking)
    user = env.fake.calls[-1][1]
    assert "第二卷的卡" in user and "第三卷的卡" in user and "第一卷的卡" not in user


def test_merge_then_rewrite_unmerges(env):
    card_id = _card(env.root, env.nid, env.vol)
    first = _chapters(env.root, env.nid, env.vol, card_id)[0]
    assert env.client.post(_url(env, card_id, "/merge")).json() == {"ok": True}
    assert plan.read_card(env.root, env.nid, card_id, volume=env.vol)["status"] == plan.MERGED
    plan.finish_chapter(env.root, env.nid, card_id, first, "第1章", "改过的正文", volume=env.vol)
    assert plan.read_card(env.root, env.nid, card_id, volume=env.vol)["status"] == plan.WORKING


def test_merge_then_delete_chapter_unmerges(env):
    card_id = _card(env.root, env.nid, env.vol)
    plan.merge_card(env.root, env.nid, card_id, volume=env.vol)
    plan.delete_chapter(env.root, env.nid, env.vol, card_id, _chapters(env.root, env.nid, env.vol, card_id)[1])
    assert plan.read_card(env.root, env.nid, card_id, volume=env.vol)["status"] == plan.WORKING


def test_status_route_gone(env):
    card_id = _card(env.root, env.nid, env.vol)
    assert env.client.put(_url(env, card_id, "/status"), json={"status": plan.MERGED}).status_code in (404, 405)
    assert plan.read_card(env.root, env.nid, card_id, volume=env.vol)["status"] == plan.WORKING


def test_upgrade_renames_done_status(env):
    old = _card(env.root, env.nid, env.vol, "老卡")
    working = _card(env.root, env.nid, env.vol, "在写")
    engine = unarmed_engine(env.root, env.nid)
    with engine.begin() as conn:  # 退回到改名之前的版本，放一张点过「已完成」的卡
        conn.execute(text("UPDATE cards SET status = '已完成' WHERE id = :id"), {"id": old})
        conn.execute(
            text("UPDATE schema_info SET version = :v"), {"v": db._UPGRADES.index(db._rename_merged_status) + 1}
        )
    db.ensure_schema(engine)
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT version FROM schema_info")) == len(db._UPGRADES) + 1
    assert plan.read_card(env.root, env.nid, old, volume=env.vol)["status"] == plan.MERGED
    assert plan.read_card(env.root, env.nid, working, volume=env.vol)["status"] == plan.WORKING


def test_line_detail_nodes(env):
    line = lines.create_line(env.root, env.nid, "求生", "活下去")
    first = beats.add_beat(env.root, env.nid, env.vol, {"goal": "漂流", "line_id": line["id"]})["id"]
    beats.add_beat(env.root, env.nid, env.vol, {"goal": "上岛", "line_id": line["id"]})
    card_id = beats.compose_card(env.root, env.nid, env.vol, [first])
    plan.accept_card(env.root, env.nid, card_id, volume=env.vol)
    plan.add_card_chapter(env.root, env.nid, card_id, "第1章", "她推门", volume=env.vol)
    lines.add_record(env.root, env.nid, line["id"], "她推门", card_id=card_id)  # 写完后更新提的记录（待确认也算）
    got = env.client.get(f"/api/novels/{env.nid}/lines/{line['id']}").json()
    assert "planned" not in got
    assert [n["node"] for n in got["nodes"]] == ["written", "plan"]
    assert env.client.post(_url(env, card_id, "/merge")).json() == {"ok": True}
    got = env.client.get(f"/api/novels/{env.nid}/lines/{line['id']}").json()
    assert [n["node"] for n in got["nodes"]] == ["merged", "plan"]
