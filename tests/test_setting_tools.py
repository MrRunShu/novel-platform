"""聊天里存设定的四个工具：作者让写的直接生效、能撤、算作者改的；AI 自己的主意等他点头。"""

import builders
import pytest
from conftest import chat_tools, make_service

from novel_platform.storage import abilities, book_style, changes, kinds, novels, setting_view, timeline
from novel_platform.storage import setting_fields as fields


class Chat:
    def __init__(self, root):
        self.svc, _ = make_service(root, [])
        self.root, self.nid = self.svc.root, builders.book(root)
        self.tools = {name: t.func for name, t in chat_tools(self.svc, self.nid).items()}

    def do(self, tool, /, **args):
        """调一次，返回 (事件名, 事件数据)；没做成就让测试失败。"""
        text, events = self.tools[tool](**{"summary": "照他说的改", **args})
        assert not text.startswith("失败"), text
        [event] = events
        return event["event"], event["data"]

    def fails(self, tool, /, **args):
        before = self.view()
        text, events = self.tools[tool](**{"summary": "x", **args})
        assert text.startswith("失败，库里什么都没改") and events == []
        assert self.view() == before
        return text

    def view(self, moment=timeline.LATEST):
        with novels.session(self.root, self.nid) as s:
            return setting_view.read(s, setting_view.AUTHOR, moment)

    def people(self, moment=timeline.LATEST):
        return {p["name"]: p for p in self.view(moment).people}


@pytest.fixture
def chat(tmp_path):
    return Chat(tmp_path)


def test_what_the_author_asked_for_counts_as_his_and_can_be_undone(chat):
    event, data = chat.do(
        "save_setting", target="地点", cells={"name": "灰河镇", "rules": ["天黑关门"]}, summary="加了灰河镇"
    )
    [town] = chat.view().entries
    assert event == "changed" and data["ref"] == f"entry:{town['id']}" and "pending" not in town
    [change] = changes.read_changes(chat.root, chat.nid)
    assert (change["who"], change["summary"], change["change_id"]) == ("user", "加了灰河镇", data["change_id"])
    chat.do("save_setting", target=data["ref"], cells={"intro": "没有路灯", "rules": ["天黑关门", "不许点灯"]})
    [after] = chat.view().entries
    assert after["intro"] == "没有路灯" and after["rules"][0]["id"] == town["rules"][0]["id"]  # 没改的那条还是它
    changes.undo(chat.root, chat.nid, changes.read_changes(chat.root, chat.nid)[0]["change_id"])
    assert chat.view().entries == [town]


def test_what_ai_proposed_earlier_is_not_taken_along_silently(chat):
    town = builders.entry(chat.root, chat.nid, kinds.PLACE, "灰河镇", intro="小镇")
    chat.do("save_setting", target=town, cells={"intro": "鬼镇"}, idea=True)
    text, _ = chat.tools["save_setting"](target=town, cells={"name": "黑河镇"}, summary="改名")
    [entry] = chat.view().entries
    assert "收下" not in text and "pending" in entry and entry["prev"]["name"] == "黑河镇"
    new = builders.entry(chat.root, chat.nid, kinds.PLACE, "港口", intro="AI 写的", pending=True)
    text, _ = chat.tools["save_setting"](target=new, cells={"name": "旧港"}, summary="改名")
    assert "也算他收下了，告诉他：港口" in text  # 全新的一条没法只要一半，说清楚


def test_the_book_is_his_too(chat):
    text, [event] = chat.tools["save_setting"](
        target="书", cells={"title": "夜班", "genre": "悬疑"}, summary="改了书名"
    )
    [change] = changes.read_changes(chat.root, chat.nid)
    assert (change["who"], change["change_id"]) == ("user", event["data"]["change_id"])
    changes.undo(chat.root, chat.nid, change["change_id"])
    meta = novels.get_meta(chat.root, chat.nid)
    assert meta["title"] != "夜班" and meta["tags"] == ["", "", ""]


def test_he_can_change_how_the_book_is_written(chat):
    chat.do("save_setting", target="书", cells={"person": "第一人称", "tone": "冷"}, summary="改成第一人称")
    with novels.session(chat.root, chat.nid) as s:
        assert book_style.read(s, chat.nid) == {"person": "第一人称"}
        assert novels.get_book(s, chat.nid).tags["tone"] == "冷"
    assert "第几人称" in chat.fails("save_setting", target="书", cells={"person": ""})
    assert "先说给他听" in chat.fails("save_setting", target="书", cells={"romance": "无"}, idea=True)
    [change] = changes.read_changes(chat.root, chat.nid)
    changes.undo(chat.root, chat.nid, change["change_id"])
    with novels.session(chat.root, chat.nid) as s:
        assert book_style.read(s, chat.nid) == {}


def test_the_ais_own_idea_waits_for_him(chat):
    town = builders.entry(chat.root, chat.nid, kinds.PLACE, "灰河镇", intro="小镇")
    event, data = chat.do("save_setting", target="人物", cells={"name": "掌柜"}, idea=True, summary="加个掌柜")
    assert (event, data["points"]) == ("proposed", ["加个掌柜"])
    chat.do("save_setting", target=town, cells={"intro": "鬼镇"}, idea=True)
    with novels.session(chat.root, chat.nid) as s:
        op = {"op": "add", "parent": "root", "kind": "system", "data": {"name": "非凡"}}
        assert chat.tools["save_system"](ops=[op], summary="加一套", idea=True)[1][0]["event"] == "proposed"
    assert [c["who"] for c in changes.read_changes(chat.root, chat.nid)] == ["ai"] * 3
    with novels.session(chat.root, chat.nid) as s:
        seen = setting_view.read(s, setting_view.WRITE, timeline.OPENING)
        assert seen.people == [] and seen.systems == [] and seen.entries[0]["intro"] == "小镇"
        assert len(abilities.proposals(s)) == 1


def test_a_change_from_a_chapter_on_leaves_the_earlier_chapters_alone(chat):
    card = builders.card(chat.root, chat.nid)
    chapter = builders.chapter(chat.root, chat.nid, card)
    who = builders.character(chat.root, chat.nid, "林默", identity="新员工")
    chat.do("save_setting", target=who, cells={"identity": "老员工"}, chapter=f"chapter:{chapter}")
    chat.do("save_item", person=who, column=fields.ABILITY, name="规则直觉", value="入门")
    chat.do("save_item", person=who, column=fields.ABILITY, name="规则直觉", value="熟练", chapter=f"chapter:{chapter}")
    old, new = (chat.people(x(chapter))["林默"] for x in (timeline.before_chapter, timeline.after_chapter))
    assert (old["identity"], old["items"][0]["value"]) == ("新员工", "入门")
    assert (new["identity"], new["items"][0]["value"]) == ("老员工", "熟练")


def test_items_of_every_column(chat):
    who, other = (builders.character(chat.root, chat.nid, n) for n in ("林默", "小满"))
    chat.do(
        "save_system",
        ops=[
            {
                "op": "add",
                "parent": "root",
                "kind": "system",
                "data": {"name": "非凡", "layers": [{"name": "序列"}], "items": [{"name": "序列 9"}]},
            }
        ],
    )
    [system] = chat.view().systems
    grade = f"{system['id']}/{system['items'][0]['id']}"
    chat.do("save_item", person=who, column=fields.ABILITY, name="途径", grade=grade)
    chat.do("save_item", person=who, column=fields.RESOURCE, name="金镑", amount=3, unit="枚")
    chat.do("save_item", person=who, column=fields.RESOURCE, name="金镑", amount=5)  # 原来写错了：直接改掉
    chat.do("save_item", person=who, column=fields.STATE, name="失眠", good=False)
    chat.do("save_item", person=who, column=fields.RELATION, name=other, value="不熟")
    items = {i["column"]: i for i in chat.people()["林默"]["items"]}
    assert items[fields.ABILITY]["power"] == grade.split("/") and items[fields.RESOURCE]["amount"] == 5
    assert items[fields.STATE]["good"] is False and items[fields.RELATION]["value"] == "不熟"
    assert "从哪一章起变" in chat.fails("save_item", person=who, column=fields.STATE, name="失眠", ended=True)


def test_a_kind_can_be_added_and_unknown_ones_are_listed(chat):
    assert "加新种类" in chat.fails("save_setting", target="歌谣", cells={"name": "摇篮曲"})
    chat.do("save_setting", target="种类", cells={"name": "歌谣", "purpose": "唱的"})
    chat.do("save_setting", target="歌谣", cells={"name": "摇篮曲"})
    assert [e["name"] for e in chat.view().entries] == ["摇篮曲"]


def test_bad_arguments_change_nothing(chat):
    who = builders.character(chat.root, chat.nid, "林默")
    town = builders.entry(chat.root, chat.nid, kinds.PLACE)
    chat.fails("save_setting", target="entry:aaaaaaaaaaaa", cells={"intro": "x"})
    chat.fails("save_setting", target=town, cells={"没有的格子": "x"})
    for rules in ("天黑关门", [{"text": "天黑关门"}]):  # 一句话当成一组，会拆成一个字一条
        chat.fails("save_setting", target=town, cells={"rules": rules})
    chat.fails("save_setting", target=town, cells={})
    chat.fails("save_setting", target=town, cells={"rules": ["x"]}, chapter="card:aaaaaaaaaaaa")
    chat.fails("save_item", person=town, column=fields.STATE, name="中毒")
    chat.fails("save_system", ops=[{"op": "remove", "id": "aaaaaaaaaaaa"}])
    chat.fails("save_item", person=who, column=fields.STATE, name="中毒", chapter=who)
