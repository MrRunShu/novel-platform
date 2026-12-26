"""世界观页的接口：每样东西能建、能改、能删，写接口都回 change_id，撤了就回到原样。"""

import builders
import pytest
from conftest import make_service
from fastapi.testclient import TestClient

from novel_platform.app import create_app
from novel_platform.storage import abilities, changes, entries, kinds, novels, setting_changes
from novel_platform.storage import setting_fields as fields
from novel_platform.world import sheet


class World:
    def __init__(self, root):
        self.root = root
        self.client = TestClient(create_app(make_service(root, [])[0]))
        self.nid = builders.book(root)
        self.url = f"/api/novels/{self.nid}/world"

    def go(self, method, path="", body=None, status=200):
        got = self.client.request(method, self.url + path, json=body)
        assert got.status_code == status, got.text
        return got.json()

    def read(self):
        return self.go("GET")

    def undo(self, change_id):
        got = self.client.post(f"/api/novels/{self.nid}/changes/{change_id}/undo")
        assert got.status_code == 200 and got.json()["done"], got.text

    def entry(self, kind_id=kinds.PLACE, name="灰河镇", **more):
        return self.go("POST", "/entries", {"kind_id": kind_id, "name": name, **more})["id"]

    def person(self, name="岑野", **more):
        return self.go("POST", "/people", {"name": name, **more})["id"]

    def chapter(self):
        return builders.chapter(self.root, self.nid, builders.card(self.root, self.nid))

    def record(self, person, track, chapter, **more):
        return self.go(
            "POST", "/changes", {"target": f"person:{person}", "track": track, "chapter_id": chapter, **more}
        )


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


def test_a_new_book_has_nine_kinds_and_nothing_in_them(world):
    got = world.read()
    assert len(got["kinds"]) == 9 and {k["builtin"] for k in got["kinds"]} >= {"premise", "factions", "secrets"}
    assert (got["entries"], got["people"], got["systems"], got["proposals"]) == ([], [], [], [])
    assert (got["tags"], got["has_written"], got["last_chapter"]) == (["", "", ""], False, 0)
    assert world.client.get(f"/api/novels/{'0' * 32}/world").status_code == 404


def test_every_write_is_the_authors_and_can_be_undone(world):
    """新开书、融合靠改动记录认出哪些是作者写的，所以这里每一个都要记成 user。"""
    town, guild = world.entry(), world.entry(kinds.FACTION, "商会")
    who, other = world.person(), world.person("小满")
    system = world.go("PUT", "/systems", {"name": "非凡", "layers": [{"name": "序列", "shared": False}], "items": []})
    link = world.go("POST", "/relations", {"person_id": who, "to": other, "now": "不熟"})["id"]
    chapter = world.chapter()
    made = world.record(who, "new:state", chapter, to="左臂断了", good=False)["id"]
    kind = world.go("POST", "/kinds", {"name": "歌谣", "lead": "唱的"})["id"]
    for method, path, body in (
        ("PUT", "/tags", {"tags": ["悬疑", "规则", "冷"]}),
        ("PUT", f"/kinds/{kind}", {"name": "民谣", "lead": "唱的"}),
        ("DELETE", f"/kinds/{kind}", None),
        ("PUT", f"/entries/{town}", {"one": "没有路灯", "rules": ["天黑关门"], "relations": [f"entry:{guild}"]}),
        ("PUT", f"/entries/{town}/spare", {"spare": True}),
        ("DELETE", f"/entries/{guild}", None),
        ("PUT", f"/people/{who}", {"tier": "lead", "texts": [{"key": "secret", "text": "逃犯"}]}),
        ("PUT", f"/relations/{link}", {"now": "结了仇"}),
        ("DELETE", f"/relations/{link}", None),
        ("PUT", f"/changes/{made}", {"chapter_id": chapter, "to": "左臂没了"}),
        ("DELETE", f"/changes/{made}", None),
        ("DELETE", f"/people/{other}", None),
        ("PUT", "/systems", {**system, "text": "喝魔药"}),
        ("DELETE", f"/systems/{system['id']}", None),
    ):
        if body:
            body.pop("change_id", None)
        before = world.read()
        change_id = world.go(method, path, body)["change_id"]
        assert world.read() != before, path
        assert (
            changes.read_changes(world.root, world.nid)[0] | {"who": "user"}
            == (changes.read_changes(world.root, world.nid)[0])
        )
        world.undo(change_id)
        assert world.read() == before, path


def test_rules_keep_their_ids_and_moving_swaps_with_the_neighbour(world):
    first, second = world.entry(rules=["一", "二"]), world.entry(name="码头")
    shown = lambda: [e["name"] for e in world.read()["entries"]]
    rules = world.read()["entries"][0]["rules"]
    world.go("PUT", f"/entries/{first}", {"rules": [{"id": rules[1]["id"], "text": "二改"}, "三"]})
    after = world.read()["entries"][0]["rules"]
    assert [r["text"] for r in after] == ["二改", "三"] and after[0]["id"] == rules[1]["id"]
    world.go("POST", f"/entries/{second}/move", {"d": -1})
    assert shown() == ["码头", "灰河镇"]


def test_the_page_can_send_back_exactly_what_it_read(world):
    """人物页存的时候把读到的整组能力、状态、资源带回来：没改的不许被改掉。"""
    system = world.go(
        "PUT",
        "/systems",
        {
            "name": "非凡",
            "layers": [{"name": "序列", "shared": False}],
            "items": [{"name": "序列 9"}, {"name": "熟练", "range": [1, 9], "unit": "级"}],
        },
    )
    at = [f"system:{system['id']}/{i['id']}" for i in system["items"]]
    items = [
        {"column": "ability", "name": "序列 9", "ref": at[0]},
        {"column": "ability", "name": "熟练", "ref": at[1], "value": 3},
        {"column": "state", "name": "失眠", "good": False},
        {"column": "resource", "name": "金镑", "value": 3, "unit": "枚", "status": "held"},
    ]
    who = world.person(items=items)
    [person] = world.read()["people"]
    assert [(i["name"], i["ref"], i["value"]) for i in person["items"]] == [
        ("序列 9", at[0], None),
        ("熟练", at[1], 3),
        ("失眠", "", None),
        ("金镑", "", 3),
    ]
    world.record(who, "new:ability", chapter := world.chapter(), to="夜视")
    world.record(who, f"item:{person['items'][3]['id']}", chapter, to="5")
    [now] = world.read()["people"]
    world.go("PUT", f"/people/{who}", {"items": now["items"], "one": "改了名片"})
    [again] = world.read()["people"]
    assert again == {**now, "one": "改了名片"}
    assert [i["value"] for i in again["items"] if i["name"] == "金镑"] == [5]


def test_saving_the_items_leaves_relations_and_unapproved_ones_alone(world):
    who, other = world.person(), world.person("小满")
    world.go("POST", "/relations", {"person_id": who, "to": other, "now": "不熟"})
    builders.change(world.root, world.nid, who, fields.ABILITY, "读心", setting_changes.OPENING, pending=True)
    world.go("PUT", f"/people/{who}", {"items": []})
    person = next(p for p in world.read()["people"] if p["id"] == who)
    assert [r["now"] for r in person["relations"]] == ["不熟"]
    assert [(i["name"], i["pending"]) for i in person["items"]] == [("读心", True)]


def test_changes_of_every_track_are_listed_with_their_chapter(world):
    guild = world.entry(kinds.FACTION, "商会")
    who, other = world.person(texts=[{"key": "identity", "text": "新员工"}]), world.person("小满")
    chapter = world.chapter()
    tracks = [
        world.record(who, "text:identity", chapter, to="老员工", why="转正", quote="他转正了")["track"],
        world.record(who, "new:resource", chapter, to="钥匙")["track"],
        world.record(who, f"with:{other}", chapter, to="欠她一条命")["track"],
    ]
    entry_change = {"target": f"entry:{guild}", "track": "one", "chapter_id": chapter, "to": "散伙了"}
    world.go("POST", "/changes", entry_change)
    rows = world.go("GET", f"/changes?target=person:{who}")
    assert [(r["track"], r["to"]) for r in rows if r["chapter"]] == list(zip(tracks, ("老员工", "", "欠她一条命")))
    assert next(r for r in rows if r["why"] == "转正")["quote"] == "他转正了"
    [last] = [r for r in world.go("GET", f"/changes?target=entry:{guild}") if r["chapter"]]
    assert (last["to"], last["chapter"]) == ("散伙了", {"id": chapter, "number": 1, "deleted": False})
    got = world.read()
    assert got["entries"][0]["one"] == "散伙了" and got["entries"][0]["last_chapter"] == got["last_chapter"] == 1
    for body in (
        {"target": f"person:{who}", "track": "new:relation", "chapter_id": chapter, "to": "x"},
        {"target": f"entry:{guild}", "track": "new:ability", "chapter_id": chapter, "to": "x"},
    ):
        world.go("POST", "/changes", body, status=400)


def test_decide_takes_or_drops_several_at_once_or_none(world):
    town = builders.entry(world.root, world.nid, kinds.PLACE, "港口", pending=True)
    cave = builders.entry(world.root, world.nid, kinds.PLACE, "山洞", pending=True)
    with novels.session(world.root, world.nid) as s:
        op = {"op": "add", "parent": "root", "kind": "system", "data": {"name": "非凡", "text": "喝魔药"}}
        abilities.propose(s, "加一套", [op])
    [proposal] = world.read()["proposals"]
    assert (proposal["name"], proposal["summary"]) == ("非凡", "加一套") and "喝魔药" in proposal["text"]
    world.go("POST", "/decide", {"verb": "accept", "refs": [town, "entry:aaaaaaaaaaaa"]}, status=404)
    assert all(e["pending"] for e in world.read()["entries"])  # 有一样不行就都不算
    done = world.go("POST", "/decide", {"verb": "accept", "refs": [town, f"proposal:{proposal['id']}"]})
    world.go("POST", "/decide", {"verb": "reject", "refs": [cave]})
    got = world.read()
    assert [(e["name"], e["pending"]) for e in got["entries"]] == [("港口", False)]
    assert [x["name"] for x in got["systems"]] == ["非凡"] and got["proposals"] == []
    world.undo(done["change_id"])
    assert world.read()["systems"] == [] and len(world.read()["proposals"]) == 1


def test_bad_bodies_are_refused(world):
    for method, path, body, status in (
        ("POST", "/entries", {"name": "没写种类"}, 400),
        ("POST", "/entries", {"kind_id": kinds.PLACE, "name": " "}, 422),
        ("POST", "/people", {"tier": "lead"}, 400),
        ("POST", "/people", {"name": "甲", "powers": []}, 422),
        ("PUT", "/systems", {"name": "缺层"}, 400),
        ("PUT", "/tags", {"tags": ["只有一格"]}, 400),
        ("DELETE", "/entries/aaaaaaaaaaaa", None, 404),
    ):
        world.go(method, path, body, status=status)
    assert changes.read_changes(world.root, world.nid) == []


def test_whatever_ai_proposes_on_an_item_the_page_still_opens(world):
    layers = [{"name": "序列", "shared": False}]
    items = [{"name": "序列 9"}, {"name": "序列 8"}]
    system = world.go("PUT", "/systems", {"name": "非凡", "layers": layers, "items": items})
    at = f"system:{system['id']}/{system['items'][0]['id']}"
    who = world.person(
        items=[
            {"column": "ability", "name": "途径", "ref": at},
            {"column": "state", "name": "伤"},
            {"column": "resource", "name": "金镑", "value": 3},
        ]
    )
    chapter = world.chapter()
    for column, name, became, said in (
        (fields.ABILITY, "途径", {"value": "序列 8"}, "非凡 › 序列 8"),
        (fields.STATE, "伤", {"ended": True}, "没有了"),
        (fields.STATE, "伤", {"good": False}, "变了利弊"),
        (fields.RESOURCE, "金镑", {"delta": -1}, "少了 1"),
        (fields.RESOURCE, "金镑", {"status": "待卖"}, "待卖"),
    ):
        builders.change(world.root, world.nid, who, column, name, chapter, pending=True, **became)
        [person] = world.read()["people"]
        shown = "序列 9" if name == "途径" else name
        assert next(i for i in person["items"] if i["name"] == shown)["proposal"]["to"] == said


def test_a_new_word_for_a_level_moves_the_level_or_lets_go_of_it(world):
    system = world.go(
        "PUT",
        "/systems",
        {
            "name": "非凡",
            "layers": [{"name": "序列", "shared": False}],
            "items": [{"name": f"序列 {n}"} for n in (9, 8, 7)],
        },
    )
    refs = [f"system:{system['id']}/{i['id']}" for i in system["items"]]
    who = world.person(items=[{"column": "ability", "name": "途径", "ref": refs[0]}])
    item = lambda: world.read()["people"][0]["items"][0]
    made = world.record(who, f"item:{item()['id']}", chapter := world.chapter(), to="序列 8")["id"]
    assert (item()["name"], item()["ref"]) == ("序列 8", refs[1])
    world.go("PUT", f"/changes/{made}", {"chapter_id": chapter, "to": "序列 7"})
    assert (item()["name"], item()["ref"]) == ("序列 7", refs[2])
    world.go("PUT", f"/people/{who}", {"items": [{**item(), "name": "序列 9"}]})
    assert (item()["name"], item()["ref"]) == ("序列 9", refs[0])
    world.go("PUT", f"/people/{who}", {"items": [{**item(), "name": "夜视", "ref": ""}]})
    assert (item()["name"], item()["ref"]) == ("夜视", "")
    world.go("DELETE", f"/systems/{system['id']}")
    world.go("PUT", f"/people/{who}", {"items": [{**item(), "name": "夜视二段"}]})  # 体系没了照样能改


def test_every_row_of_the_history_can_be_sent_back_and_only_what_is_given_changes(world):
    one, two = world.entry(kinds.FACTION, "商会"), world.entry(kinds.FACTION, "教会", rules=["不许说话"])
    who, chapter = world.person(main_affiliation=one), world.chapter()
    [rule] = [r["id"] for e in world.read()["entries"] for r in e["rules"]]
    with novels.session(world.root, world.nid) as s:
        for field, value in (("main", f"entry:{two}"), ("tags", ["冷"]), ("identity", "会长")):
            setting_changes.add(s, f"person:{who}", field, chapter, value=value)
        setting_changes.add(s, f"rule:{rule}", "now", chapter, ended=True)
    before = world.read()
    rows = [
        r
        for ref in (f"person:{who}", f"entry:{two}")
        for r in world.go("GET", f"/changes?target={ref}")
        if r["chapter"]
    ]
    assert len(rows) == 4
    for row in rows:
        world.go(
            "PUT", f"/changes/{row['id']}", {"chapter_id": chapter, "to": row["to"], "ended": row["ended"], "why": "补"}
        )
        world.go("PUT", f"/changes/{row['id']}", {"chapter_id": chapter, "quote": "原文"})
    assert world.read() == before
    [ended] = [r for r in world.go("GET", f"/changes?target=entry:{two}") if r["chapter"]]
    assert (ended["why"], ended["quote"]) == ("补", "原文")
    world.go("PUT", f"/changes/{ended['id']}", {"chapter_id": chapter, "to": "夜里不许说话", "ended": False})
    assert [r["text"] for e in world.read()["entries"] for r in e["rules"]] == ["夜里不许说话"]


def test_correcting_an_amount_does_not_count_the_change_itself(world):
    who = world.person(items=[{"column": "resource", "name": "金镑", "value": 3}])
    amount = lambda: world.read()["people"][0]["items"][0]["value"]
    track = f"item:{world.read()['people'][0]['items'][0]['id']}"
    made = world.record(who, track, chapter := world.chapter(), to="5")["id"]
    world.go("PUT", f"/changes/{made}", {"chapter_id": chapter, "to": "9"})
    assert amount() == 9


def test_an_item_and_its_changes_are_decided_together_in_any_order(world):
    who, chapter = world.person(), world.chapter()
    for verb in ("reject", "accept"):
        got = builders.change(world.root, world.nid, who, fields.RESOURCE, "油", chapter, delta=5, pending=True)
        used = builders.change(world.root, world.nid, who, fields.RESOURCE, "油", chapter, delta=-3, pending=True)
        [item] = world.read()["people"][0]["items"]
        refs = [f"change:{used}", f"item:{item['id']}", f"change:{got}"]
        world.go("POST", "/decide", {"verb": verb, "refs": refs})
        assert [i["value"] for i in world.read()["people"][0]["items"]] == ([] if verb == "reject" else [2])


def test_saving_a_system_keeps_how_an_item_came_from_the_one_before(world):
    layers = [{"name": "序列", "shared": False}]
    system = world.go("PUT", "/systems", {"name": "非凡", "layers": layers, "items": [{"name": "九"}, {"name": "八"}]})
    with novels.session(world.root, world.nid) as s:
        [stored] = abilities.read(s)["systems"]
        stored["items"][1]["predecessor"] = {"item_id": stored["items"][0]["id"], "note": "喝药以后"}
        abilities.put_system(s, stored)
    world.go("PUT", "/systems", world.read()["systems"][0])
    with novels.session(world.root, world.nid) as s:
        assert abilities.read(s)["systems"][0]["items"][1]["predecessor"]["note"] == "喝药以后"
    assert system["items"][1]["before"] is None


def test_things_of_someone_else_and_unknown_tiers_are_refused(world):
    who, other = world.person(items=[{"column": "resource", "name": "股份"}]), world.person("小满", tier="lead")
    [item] = world.read()["people"][0]["items"]
    chapter = world.chapter()
    before = world.read()
    body = {"target": f"person:{other}", "track": f"item:{item['id']}", "chapter_id": chapter, "to": "9"}
    world.go("POST", "/changes", body, status=400)
    world.go("PUT", f"/people/{other}", {"items": [item]}, status=400)
    world.go("PUT", f"/people/{other}", {"tier": "龙套"}, status=422)
    world.go("PUT", f"/people/{who}", {"items": [{**item, "status": "丢了"}]}, status=422)
    world.go("POST", "/decide", {"verb": "accept", "refs": []}, status=422)
    assert world.read() == before
    world.go("PUT", f"/people/{other}", {"tier": ""})
    assert world.read()["people"][1]["tier"] == ""


def test_what_came_with_the_template_and_is_deleted_is_not_written_back(tmp_path):
    """用户碰到过：删掉模板带来的「主角的领地」，AI 不知道是故意的，写主角时又给了他一块。"""
    world = World(tmp_path)
    with novels.session(tmp_path, world.nid) as s:
        home = entries.create(s, kinds.FACTION, "主角的领地", source="template")
        entries.create(s, kinds.PLACE, "资源点", source="template", links=[f"entry:{home}"])
    who = world.person(main_affiliation=home)
    own = world.entry(name="我自己写的")
    before = world.read()

    gone = world.go("DELETE", f"/entries/{home}")["change_id"]
    world.go("DELETE", f"/entries/{own}")
    shown = str(world.read())
    assert "主角的领地" not in shown and home not in shown and "我自己写的" not in shown
    with novels.session(tmp_path, world.nid) as s:
        told = sheet.background(s, world.nid)
        assert "他不要的条目，别再提：主角的领地" in told and "我自己写的" not in told
        assert "主角的领地" not in sheet.Sheet(s).text()
    world.undo(gone)
    assert [x for x in world.read()["entries"] if x["id"] == home] == [x for x in before["entries"] if x["id"] == home]
    world.go("DELETE", f"/entries/{home}")
    assert world.entry(kinds.FACTION, "主角的领地") != home  # 他自己可以再写一条同名的
    assert who
