"""历史按「发生在」排：认得出的几种说法、认不出的不乱猜；新建、改时间放到该在的位置，作者自己挪过的不动，能撤销。"""

import builders
import pytest
from conftest import FakeChat
from fake_models import FakeModels
from fastapi.testclient import TestClient
from sqlalchemy import select

from novel_platform.app import create_app
from novel_platform.service import Service
from novel_platform.storage import changes, happened, kinds, novels, setting_edit, setting_view, timeline
from novel_platform.storage.models import Entry
from novel_platform.world import build, library


@pytest.mark.parametrize(
    ("text", "years"),
    [
        ("十年前", 10),
        ("10 年前", 10),
        ("５年以前", 5),
        ("百年前", 100),
        ("三千年前", 3000),
        ("3千年前", 3000),
        ("1,200 年前", 1200),
        ("1.2万年前", 12000),
        ("一千零五十年前", 1050),
        ("一二〇年前", 120),
        ("两个世纪前", 200),
        ("半年前", 0.5),
        ("一年半前", 1.5),
        ("一年零三个月前", 1.25),
        ("一个半月前", 0.125),
        ("三天之前", 3 / 365),
        ("昨天夜里", 1 / 365),
        ("去年冬天", 1),
        ("前年", 2),
        ("大前年", 3),
        ("三年前的冬天", 3),
        ("大约四十年前", 40),
        ("距今三千年", 3000),
        ("城建好那一天，二十年前", 20),
    ],
)
def test_a_time_said_plainly_is_told(text, years):
    assert happened.years_ago(text) == pytest.approx(years)


@pytest.mark.parametrize("text", ["很久以前", "很久很久以前", "远古", "上古时期", "古代", "许多年前", "开天辟地的时候"])
def test_what_is_only_said_to_be_long_ago_is_the_earliest(text):
    assert happened.years_ago(text) == float("inf")


@pytest.mark.parametrize(
    "text",
    ["", "主角出生那年", "主角出生三年前", "天元三年", "公元前三百年", "十年后", "三年前后", "不久前", "年前", "大战"],
)
def test_what_needs_something_else_to_place_is_not_guessed(text):
    assert happened.years_ago(text) is None


def test_rough_numbers_fall_between_the_plain_ones():
    said = ["几百年前", "一百多年前", "一百年前", "几十年前", "十几年前", "十年前", "七八年前", "七年前"]
    assert happened.order(said) == list(range(len(said)))
    assert happened.in_order(said)


def test_the_same_time_keeps_its_turn_and_the_unknown_go_last():
    said = ["天元三年", "十年前", "很久以前", "10年前", "", "远古"]
    assert [said[i] for i in happened.order(said)] == ["很久以前", "远古", "十年前", "10年前", "天元三年", ""]
    assert happened.spot(["远古", "十年前", "三年前", "天元三年"], "10年前") == 2
    assert happened.spot(["十年前", "天元三年"], "去年") == 1
    assert happened.spot(["天元三年"], "去年") == 0
    assert happened.spot(["十年前", ""], "某年") == 2
    assert happened.in_order(["天元三年", "十年前", "", "三年前"])
    assert not happened.in_order(["三年前", "十年前"])


# ---- 写进书 ----


class Page:
    def __init__(self, root) -> None:
        self.root, self.nid = root, builders.book(root, "")
        self.client = TestClient(create_app(Service(root, FakeModels(lambda: FakeChat(responses=[])))))

    def call(self, method, path, **body):
        got = self.client.request(method, f"/api/novels/{self.nid}/world{path}", json=body or None)
        assert got.status_code == 200, got.text
        return got.json()

    def add(self, name, when, kind=kinds.HISTORY):
        return self.call("POST", "/entries", kind_id=kind, name=name, one="一句话", when=when)

    def names(self, kind=kinds.HISTORY):
        return [x["name"] for x in self.call("GET", "")["entries"] if x["kind_id"] == kind]

    @property
    def out_of_order(self):
        return next(k["out_of_order"] for k in self.call("GET", "")["kinds"] if k["id"] == kinds.HISTORY)

    def session(self):
        return novels.session(self.root, self.nid)

    def undo(self, change_id):
        return changes.undo(self.root, self.nid, change_id)


@pytest.fixture
def page(tmp_path):
    return Page(tmp_path)


def test_a_new_one_goes_where_its_time_is_and_can_be_taken_back(page):
    page.add("井枯了", "十年前")
    page.add("开国", "天元元年")
    page.add("王死了", "三年前")
    made = page.add("众神", "很久以前")
    page.add("大旱", "10年前")
    assert page.names() == ["众神", "井枯了", "大旱", "王死了", "开国"]
    assert not page.out_of_order
    assert page.undo(made["change_id"])["done"]
    assert page.names() == ["井枯了", "大旱", "王死了", "开国"]
    page.add("城墙", "十年前", kind=kinds.PLACE)  # 别的类照旧排在最后
    page.add("古井", "远古", kind=kinds.PLACE)
    assert page.names(kinds.PLACE) == ["城墙", "古井"]


def test_where_he_moved_it_stays_until_he_changes_the_time(page):
    ids = {name: page.add(name, when)["id"] for name, when in (("甲", "百年前"), ("乙", "十年前"), ("丙", "去年"))}
    moved = page.call("POST", f"/entries/{ids['丙']}/move", d=-1)
    assert page.names() == ["甲", "丙", "乙"]
    assert page.out_of_order
    page.call("PUT", f"/entries/{ids['丙']}", name="丙二", when="去年", one="改了一句")  # 整张表一起存，时间没变
    assert page.names() == ["甲", "丙二", "乙"]
    later = page.call("PUT", f"/entries/{ids['甲']}", when="昨天")
    assert page.names() == ["丙二", "乙", "甲"]
    assert page.undo(later["change_id"])["done"]
    assert page.names() == ["甲", "丙二", "乙"]
    assert page.undo(moved["change_id"])["done"]
    assert page.names() == ["甲", "乙", "丙二"]


def test_an_old_book_is_put_right_only_when_he_asks(page):
    for name, when in (("1甲", "去年"), ("2乙", "某年"), ("3丙", "十年前"), ("4丁", "远古")):
        page.add(name, when)
    with page.session() as s:  # 以前的书：只按新建的先后
        for position, row in enumerate(s.scalars(select(Entry).order_by(Entry.name)), 1):
            row.position = position
    assert page.names() == ["1甲", "2乙", "3丙", "4丁"]
    assert page.out_of_order
    done = page.call("POST", f"/kinds/{kinds.HISTORY}/sort")
    assert page.names() == ["4丁", "3丙", "1甲", "2乙"]
    assert not page.out_of_order
    assert page.undo(done["change_id"])["done"]
    assert page.names() == ["1甲", "2乙", "3丙", "4丁"]
    got = page.client.post(f"/api/novels/{page.nid}/world/kinds/{kinds.PLACE}/sort")
    assert got.status_code == 400


def test_a_time_the_ai_changed_counts_only_once_he_agrees(page):
    ids = {name: page.add(name, when)["id"] for name, when in (("甲", "百年前"), ("乙", "十年前"))}
    ref = f"entry:{ids['甲']}"
    for verb, then in (("reject", ["甲", "乙"]), ("accept", ["乙", "甲"])):
        with page.session() as s:
            setting_edit.propose(s, ref, {"happened": "昨天"})
        assert page.names() == ["甲", "乙"]
        page.call("POST", "/decide", verb=verb, refs=[ref])
        assert page.names() == then


def test_what_opening_a_book_writes_is_in_order_too(tmp_path):
    nid = builders.book(tmp_path, "")
    rows = [("甲", "三年前"), ("乙", ""), ("丙", "很久以前"), ("丁", "八百年前")]
    told = [library.TemplateEntry(name=n, intro="一句话", happened=when) for n, when in rows]
    build.lay(tmp_path, nid, {"历史": library.Template(id="", name="", entries={"历史": told})})
    with novels.session(tmp_path, nid) as s:
        view = setting_view.read(s, setting_view.AUTHOR, timeline.LATEST)
    assert [x["name"] for x in view.entries] == ["丙", "丁", "甲", "乙"]
