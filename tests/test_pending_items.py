"""一章、一张卡名下等作者确认的明细（proposals.pending_items）：条数、清理和它用同一个口径；新线点头前能改。"""

import builders
import pytest
from fake_models import FakeModels
from fastapi.testclient import TestClient

from novel_platform.app import create_app
from novel_platform.errors import NotFound
from novel_platform.service import Service
from novel_platform.storage import card_proposals, lines, novels, proposals, route
from novel_platform.storage import setting_fields as fields


@pytest.fixture
def svc(tmp_path):
    return Service(tmp_path, FakeModels(lambda: None))


@pytest.fixture
def book(tmp_path, svc):
    """一张卡两章，第一章提了一样变化，第二章的步带出一条新线；另一张卡也有一条线，不该混进来。"""
    nid = builders.book(svc.root, "书")
    card, other = builders.card(tmp_path, nid), builders.card(tmp_path, nid)
    first, second = builders.chapter(tmp_path, nid, card), builders.chapter(tmp_path, nid, card)
    who = builders.person(tmp_path, nid, "罗兰")
    builders.change(tmp_path, nid, who, fields.RESOURCE, "怀表", first, pending=True)
    steps, theirs = builders.steps(tmp_path, nid, card, "一", "二"), builders.steps(tmp_path, nid, other, "别处")
    builders.do(tmp_path, nid, route.set_chapters, card, {first: steps[:1], second: steps[1:]})
    for name, step in (("新线", steps[1]), ("别卡的线", theirs[0])):
        made = builders.create_line(tmp_path, nid, name, f"{name}的作用", state=lines.PENDING)["id"]
        builders.do(tmp_path, nid, route.assign_line, [step], made)
    return nid, card, first, second


def test_each_chapter_lists_its_own(tmp_path, book):
    nid, card, first, second = book
    told = [card_proposals.chapter_pending_items(tmp_path, nid, card, x) for x in (first, second)]
    assert [[(i["kind"], i["name"], i["tag"], i["text"]) for i in x] for x in told] == [
        [("setting", "罗兰 · 怀表", "资源", "持有")],
        [("line", "新线", "", "新线的作用")],
    ]
    with pytest.raises(NotFound):
        card_proposals.chapter_pending_items(tmp_path, nid, card, "nosuchchap00")


def test_rewriting_a_chapter_drops_its_changes_but_the_line_stays_with_its_step(tmp_path, book):
    nid, card, first, second = book
    with novels.session(tmp_path, nid) as s:
        proposals.drop_proposals(s, [first, second])
        assert [x["name"] for x in proposals.pending_items(s, [], card)] == ["新线"]


def test_deleting_the_card_takes_its_line_and_leaves_the_others(tmp_path, svc, book):
    nid, card, *_ = book
    svc.delete_card(nid, card)
    assert [x["name"] for x in lines.list_lines(tmp_path, nid)] == ["别卡的线"]


def test_the_routes_agree_and_a_pending_line_can_be_edited_before_it_is_taken(tmp_path, svc, book):
    nid, card, first, _ = book
    client, base = TestClient(create_app(svc)), f"/api/novels/{nid}"
    got = client.get(f"{base}/cards/{card}/proposals").json()
    assert (got["settings"], got["lines"], len(got["items"])) == (1, 1, 2)
    assert len(client.get(f"{base}/cards/{card}/chapters/{first}/proposals").json()) == 1
    [line] = client.get(f"{base}/cards/{card}").json()["pending_lines"]
    assert client.put(f"{base}/lines/{line['id']}", json={"intro": "改后的作用"}).json()["change_id"]
    [waiting] = client.get(f"{base}/inbox", params={"card": card}).json()
    assert [(x["name"], x["text"]) for g in waiting["groups"] for x in g["items"]] == [
        ("罗兰 · 怀表", "资源：持有"),
        ("新线", "改后的作用"),
    ]
    assert client.post(f"{base}/pending/{line['id']}/accept").json()["change_id"]
    assert client.get(f"{base}/cards/{card}").json()["pending_lines"] == []
