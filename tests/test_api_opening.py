"""开书、模板库、融合的接口：用 fake_app 的假模型从接口走完，数据的样子照前端定的。"""

import builders
import fake_app
import pytest
from fastapi.testclient import TestClient

from novel_platform.api import opening_shapes as shapes
from novel_platform.storage import changes, kinds
from novel_platform.world import library

PARTS = ["premise", "threats", "rules", "factions", "places", "things", "daily", "secrets", "history", "systems"]


class Page:
    """一本空书和它的接口；每次请求都要成功，除非说好会失败。"""

    def __init__(self, root):
        fake_app._calls.clear()
        fake_app.fake_world._taken.clear()
        self.app, _ = fake_app.build(root)
        self.svc = self.app.state.service
        self.http = TestClient(self.app)
        self.nid = builders.book(self.svc.root, "")

    def call(self, method, path, expect=200, **body):
        url = path if path.startswith("/api") else f"/api/novels/{self.nid}/{path}"
        got = self.http.request(method, url, **({"json": body} if method != "GET" else {}))
        assert got.status_code == expect, (method, url, got.text)
        self.settle()
        return got.json()

    def settle(self):
        for job in self.svc.jobs.snapshot(self.nid)["jobs"]:
            assert self.svc.jobs.wait(job["id"], 20)

    def post(self, path, **body):
        return self.call("POST", path, **body)

    @property
    def world(self):
        return self.call("GET", "world")

    @property
    def opening(self):
        return shapes.opening(self.svc.opening.look(self.nid))

    def say(self, text):
        """他在聊天里说一句：聊天拿到这句话，先交给开书。"""
        opening = self.svc.opening
        if opening.look(self.nid)["fresh"]:
            opening.start(self.nid, text)
        else:
            opening.said(self.nid, text)
        self.settle()

    def answer(self, key, **more):
        [asked] = [x for x in self.call("GET", "inbox") if x["id"].startswith("open:")]
        return self.post(f"inbox/{asked['id']}/act", key=key, **more)

    def pick_first(self):
        return self.answer(self.opening["card"]["options"][0]["key"])


@pytest.fixture
def page(tmp_path):
    return Page(tmp_path)


def test_the_library_is_flat_and_counts_every_part(page):
    shelf = page.call("GET", "/api/templates")
    assert [set(g) for g in shelf["groups"]] == [{"id", "name", "lead"}] * len(shelf["groups"])
    known = {g["id"] for g in shelf["groups"]}
    assert len({t["id"] for t in shelf["templates"]}) == len(shelf["templates"]) >= 4
    for t in shelf["templates"]:
        assert set(t) == {"id", "name", "initial", "one", "groups", "aliases", "about", "parts"}
        assert t["initial"] and known & set(t["groups"]) and sorted(t["parts"]) == sorted(PARTS)
        assert all(p["n"] >= len(p["names"]) <= 3 for p in t["parts"].values())


def test_a_preview_looks_like_a_world_and_writes_nothing(page):
    builders.entry(page.svc.root, page.nid, kinds.PLACE)
    before = page.world
    shown = page.call("GET", "/api/templates/jp")
    assert set(shown) == set(before) and set(shown["entries"][0]) == set(before["entries"][0])
    ids = {f"entry:{x['id']}" for x in shown["entries"]}
    assert all(ref in ids for x in shown["entries"] for ref in x["relations"]) and len(shown["systems"]) == 3
    assert page.world == before
    page.call("GET", "/api/templates/nothing", expect=404)


def test_a_new_book_from_first_words_to_a_title(page):
    assert (page.opening["started"], page.opening["state"]) == (False, "")
    page.say("我想写日式西幻")
    asked = []
    while (now := page.opening)["state"] == "asking":
        assert now["card"]["type"] == "question" and now["card"]["options"], now
        asked.append(now["step"])
        page.pick_first()
    assert now["done"] and now["state"] == "done", now
    assert asked == ["branch", "twist", "clash", "world_ok", "last_resort", "hero_ok", "title"]
    world = page.world
    assert (world["blueprint"]["main"], world["blueprint"]["mix"]) == ("jp", {})
    assert not any(x["pending"] for x in world["entries"]) and world["people"][0]["name"] == "陆小满"
    assert world["title"] == "我在异界收破烂" and [x["name"] for x in world["entries"] if x["name"] == "旧货市场1"]
    filled = page.post("opening/fill-hero")
    page.post("opening/revise", slot="last_resort", key="o2")
    assert page.opening["step"] == "hero_ok", "补上的几格还没点头，再请他确认"
    page.pick_first()
    assert filled["change_id"] and page.opening["done"]


def test_saying_things_stopping_and_undoing(page):
    page.say("")
    assert page.opening["step"] == "base"
    page.say("都不要")
    assert page.opening["card"], "大类重新摆出来"
    page.say("末日车队")
    assert page.opening["step"] == "branch"
    assert page.post("opening/stop")["state"] == "paused"
    page.post("opening/resume")
    page.answer("skip")
    laid = next(x for x in changes.read_changes(page.svc.root, page.nid) if x["summary"] == "搭好了世界的底子")
    assert page.post(f"changes/{laid['change_id']}/undo", confirm=True)["done"]
    assert page.world["entries"] == []
    page.post("opening/resume")
    page.answer("own", text="领主流")
    page.call("PUT", "opening/mode", mode="auto")
    assert page.opening["state"] == "done"


def _blended(page):
    page.post("blueprint/use", id="road")
    page.pick_first()
    page.post("blueprint/blend", main="road", aids=["lord"], say="停下来建城")
    return page.world["blueprint"]["blend"]


def test_blending_plan_change_adopt_clash_undo(page):
    blend = _blended(page)
    assert set(blend) == {"state", "main", "aids", "say", "notes", "step", "error", "kept", "wrote", "plan"}
    assert (blend["state"], blend["main"], blend["aids"][0]["name"]) == (
        "ready",
        {"id": "road", "name": "末日车队"},
        "领主流",
    )
    parts = {p["part"]: p for p in blend["plan"]["parts"]}
    assert list(parts) == PARTS and (parts["threats"]["from"], parts["places"]["from"]) == ("both", "main")
    assert parts["threats"]["items"] and parts["systems"]["ladder"]["steps"] and parts["places"]["ladder"] is None
    page.call("PUT", "blueprint/blend/source", part="places", source="lord")
    page.post("blueprint/blend/redo", text="再热闹一点")
    blend = page.world["blueprint"]["blend"]
    places = next(p for p in blend["plan"]["parts"] if p["part"] == "places")
    assert (places["from"], places["auto"], blend["notes"]) == ("lord", "main", ["再热闹一点"])

    before = page.world
    page.post("blueprint/blend/adopt")
    world = page.world
    after = world["blueprint"]
    assert (after["blend"]["state"], after["blend"]["plan"], after["main"]) == ("done", None, "road")
    assert after["blend"]["wrote"] == len([x for x in world["entries"] if x["pending"]])
    by_ai = {"id": "", "name": ""}
    assert after["mix"] == {"threats": by_ai, "systems": by_ai, "places": {"id": "lord", "name": "领主流"}}
    (clash,) = after["clashes"]
    assert clash["text"] in [x["clash"] for x in world["entries"]]
    settled = page.call("PUT", f"blueprint/clashes/{clash['id']}", key="0")
    assert settled["change_id"] and settled["blueprint"]["clashes"][0]["answer"] == "0"
    assert not any(x["clash"] for x in page.world["entries"])
    assert page.call("PUT", f"blueprint/clashes/{clash['id']}", key="")["blueprint"]["clashes"][0]["answer"] == ""

    undone = page.post("blueprint/blend/undo", confirm=False)
    assert undone["done"] and undone["blueprint"]["blend"] is None
    now = page.world
    assert now["entries"] == before["entries"] and now["systems"] == before["systems"]
    assert (now["blueprint"]["mix"], now["blueprint"]["clashes"]) == ({}, [])


def test_dropping_a_plan_keeps_what_he_filled_in(page):
    _blended(page)
    dropped = page.call("DELETE", "blueprint/blend")["blueprint"]["blend"]
    assert (dropped["state"], dropped["plan"], dropped["say"]) == ("draft", None, "停下来建城")
    page.post("blueprint/blend/adopt", expect=400)


def test_swapping_one_part_and_the_whole(page):
    page.post("blueprint/use", id="jp")
    page.pick_first()
    mixed = page.post("blueprint/mix", part="systems", id="lord")
    assert mixed["change_id"] and mixed["blueprint"]["mix"] == {"systems": {"id": "lord", "name": "领主流"}}
    assert page.post("blueprint/mix", part="systems", id="jp")["blueprint"]["mix"] == {}
    page.post("blueprint/mix", part="weather", id="lord", expect=400)
    page.post("blueprint/use", id="om", expect=400)
    told = page.call("GET", "blueprint/replace?id=om")
    assert told["goes"] and told["stays"] == []
    swapped = page.post("blueprint/replace", id="om")
    assert (swapped["blueprint"]["main"], swapped["blueprint"]["mix"]) == ("om", {})
    assert page.post(f"changes/{swapped['change_id']}/undo", confirm=False)["done"]
    assert page.world["blueprint"]["main"] == "jp"


def test_saving_the_world_as_a_template(page):
    page.post("blueprint/save", name="空的", expect=400)
    page.post("blueprint/use", id="road")
    page.pick_first()
    saved = page.post("blueprint/save", name="我的车队", one="自己改过的", groups=["mr"])
    shelf = page.call("GET", "/api/templates")
    mine = next(t for t in shelf["templates"] if t["id"] == saved["id"])
    assert (mine["groups"], mine["initial"]) == (["mr", library.OWN], "我") and shelf["groups"][-1]["id"] == library.OWN
    page.post("blueprint/save", name="我的车队", expect=400)


def test_requirements_can_be_added_removed_and_undone(page):
    added = page.post("requirements", side="want", text="车队里要分三六九等")
    page.post("requirements", side="no", text="不要后宫")
    assert page.world["requirements"]["want"] == [{"id": added["id"], "text": "车队里要分三六九等"}]
    gone = page.call("DELETE", f"requirements/{added['id']}")
    assert page.world["requirements"]["want"] == [] and len(page.world["requirements"]["no"]) == 1
    assert page.post(f"changes/{gone['change_id']}/undo", confirm=False)["done"]
    assert len(page.world["requirements"]["want"]) == 1


def test_once_a_chapter_is_written_the_blueprint_is_locked(page):
    page.post("blueprint/use", id="road")
    card = builders.card(page.svc.root, page.nid)
    builders.chapter(page.svc.root, page.nid, card)
    for method, path, body in (
        ("POST", "blueprint/use", {"id": "jp"}),
        ("POST", "blueprint/replace", {"id": "jp"}),
        ("POST", "blueprint/mix", {"part": "places", "id": "jp"}),
        ("POST", "blueprint/blend", {"main": "road", "aids": ["jp"]}),
    ):
        page.call(method, path, expect=409, **body)
    assert page.world["has_written"]
