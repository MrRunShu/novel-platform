"""聊天里改卷纲、阶段卡、故事线的三个工具，和正有事在问他时的一句话：答到了哪里。"""

import json

import builders
import pytest
from conftest import chat_tools
from fake_models import FakeModels
from fake_story import Teller

from novel_platform import inbox
from novel_platform.chat import page, todo
from novel_platform.llm.client import load_prompt
from novel_platform.planning import volume_plan
from novel_platform.service import Service
from novel_platform.storage import lines, novels, route, turns, volumes, volumestore


class Reader(Teller):
    """作者每句话都读成在答「写到什么算完」。"""

    def _call(self, messages, stop=None, run_manager=None, **kwargs) -> str:
        if messages[0].content != load_prompt("read_author"):
            return super()._call(messages, stop, run_manager, **kwargs)
        said = {"kind": "answer", "slot": "ending", "words": "他站在对岸", "value": "他站在对岸", "enough": True}
        return json.dumps({"parts": [{**said, "sure": True}]}, ensure_ascii=False)


class Book:
    def __init__(self, root) -> None:
        self.root, self.teller = root, Teller()
        self.svc = Service(root, FakeModels(lambda: self.teller))
        self.nid = builders.book(root)

    def tool(self, tool: str, scope: str = "lines", /, **args) -> tuple[str, list[dict]]:
        said = args.pop("said", "")
        out = chat_tools(self.svc, self.nid, scope, said=said)[tool].func(**args)
        builders.finish_jobs(self.svc, self.nid)
        return out

    def cell(self, volume_id: str, key: str) -> tuple[str, str]:
        with novels.session(self.root, self.nid) as s:
            found = volumes.read(s, volume_id)["cells"][key]
        return found["text"], found["by"]

    def material(self, scope: str) -> str:
        return "\n".join(
            page.material(self.svc, self.nid, page.parse(scope), inbox.listing(self.svc, self.nid)).values()
        )

    def said(self, scope: str, text: str) -> str:
        with turns.during("s", "t"):
            out = todo.before_reply(self.svc, self.nid, page.parse(scope), text, "")
        builders.finish_jobs(self.svc, self.nid)
        return out


@pytest.fixture
def book(tmp_path):
    return Book(tmp_path)


def test_a_volume_is_made_edited_and_filled_in_without_touching_his_words(book):
    text, [made] = book.tool(
        "save_volume", volume="新", cells={"name": "渡江", "premise": "他要过江"}, summary="建了一卷"
    )
    assert "这一卷写到什么算完？" in text and made["event"] == "changed"
    volume_id = made["data"]["ref"].removeprefix("volume:")
    scope = f"volume:{volume_id}"
    book.tool("save_volume", scope, cells={"ending": "他站在对岸"}, summary="定了完结条件")
    book.tool("save_volume", scope, cells={"ending": "AI 想的", "pull": "钱越来越多"}, summary="想了想", ai_wrote=True)
    assert (book.cell(volume_id, "ending"), book.cell(volume_id, "pull")) == (
        ("他站在对岸", "user"),
        ("钱越来越多", "ai"),
    )
    refused, events = book.tool("save_volume", scope, cells={"name": "AI 起的"}, summary="换个名", ai_wrote=True)
    assert "已经有名字了" in refused and not events
    assert volumestore.list_volumes(book.root, book.nid) == [{"id": volume_id, "name": "渡江"}]
    text, [started] = book.tool("save_volume", scope, cells={}, summary="补齐", fill=True)
    assert started["event"] == "started" and "已经开始" in text
    assert book.cell(volume_id, "ending") == ("他站在对岸", "user") and book.cell(volume_id, "shape")[1] == "ai"
    told = book.material(scope)
    assert "- 完结条件（作者写的）：他站在对岸" in told and "- 读者盼着看什么在变（AI 写的）" in told
    assert book.tool("save_volume", scope, cells={"没有的格子": "x"}, summary="x")[0].startswith("失败")
    text, _ = book.tool("save_volume", volume="新", cells={"premise": "回乡", "ending": "他到了家"}, summary="又一卷")
    assert "写到什么算完" not in text and "读者一路盼着看什么在变？" in text  # 说过的不再问
    assert "要写明是哪一卷" in book.tool("save_volume", cells={"ending": "x"}, summary="x")[0]


def test_a_volume_without_a_name_can_be_named_by_ai(book):
    volume_id = builders.volume(book.root, book.nid)
    text, _ = book.tool("save_volume", f"volume:{volume_id}", cells={"name": "渡江"}, summary="起个名", ai_wrote=True)
    assert text.startswith("已改") and volumestore.list_volumes(book.root, book.nid)[0]["name"] == "渡江"


def test_a_card_is_promoted_and_his_own_words_answer_the_question(book):
    card = builders.card(book.root, book.nid, body="# 过江\n他要过江")
    book.tool("save_volume", volume=f"card:{card}", cells={"name": "渡江"}, summary="升级")
    brief = book.said(f"card:{card}", "就写到他站在对岸吧")
    assert "这一卷写到什么算完？" in brief and "tell_push" in brief
    args = {"key": "own", "words": "他站在对岸"}
    text, _ = book.tool("tell_push", f"card:{card}", said="就写到他站在对岸吧", **args)
    assert text.startswith("已经替他答上")
    [volume] = volumestore.list_volumes(book.root, book.nid)
    assert book.cell(volume["id"], "ending") == ("他站在对岸", "user")


def test_stages_are_edited_expanded_and_pushed_again(book):
    card = builders.card(book.root, book.nid, body="# 过江\n他要过江")
    scope = f"card:{card}"
    builders.steps(book.root, book.nid, card, "桥断了", "上了船")
    [stage] = builders.do(book.root, book.nid, route.read, card).stages
    ref = f"stage:{stage['id']}"
    book.tool("save_stage", scope, stage=ref, cells={"name": "找船"}, summary="改名")
    _, [made] = book.tool("save_stage", scope, cells={"premise": "他进了城"}, summary="加了一段")
    told = book.material(scope)
    assert f"### 阶段「找船」（{ref}）" in told and f"### 只写了梗概（{made['data']['ref']}）：他进了城" in told
    book.tool("save_stage", scope, stage=made["data"]["ref"], cells={}, summary="展开", expand=True, wish="短一点")
    assert "短一点" in next(x for role, _, x in book.teller.told if role == "stage_expand")
    assert builders.do(book.root, book.nid, route.read_drafts, card)["steps"]
    assert book.tool("save_stage", scope, cells={}, summary="x")[0].startswith("失败")
    before = [x["id"] for x in builders.do(book.root, book.nid, route.read, card).steps]
    assert book.tool("reroute", scope, step=ref)[0].startswith("已经开始")
    assert not {x["id"] for x in builders.do(book.root, book.nid, route.read, card).steps} & set(before)


def test_a_line_is_opened_given_steps_ended_and_a_candidate_is_used(book):
    card = builders.card(book.root, book.nid)
    a, b = builders.steps(book.root, book.nid, card, "拿到刀", "认出刀")
    refs = [f"step:{a}", f"step:{b}"]
    told = {"name": "刀的来历", "intro": "查清是谁的刀"}
    text, [event] = book.tool("save_line", **told, steps=refs, ended_at=refs[1], summary="开了一条线")
    [line] = lines.list_lines(book.root, book.nid)
    assert (line["state"], line["open"], line["end_step_id"]) == ("", False, b) and event["event"] == "changed"
    _, [event] = book.tool(
        "save_line", name="爹的下落", intro="找到爹", card=f"card:{card}", idea=True, summary="想了一条"
    )
    assert event["event"] == "proposed"
    assert [x["state"] for x in lines.list_lines(book.root, book.nid)] == ["", lines.PENDING]  # 他点头才算
    kept = builders.create_line(book.root, book.nid, "旧规矩", "漏洞", state=lines.CANDIDATE)["id"]
    assert f"- 旧规矩（line:{kept}）：漏洞；候选，还没用上" in book.material("lines")
    book.tool("save_line", line=f"line:{kept}", card=f"card:{card}", summary="用上了")
    assert lines.read_line(book.root, book.nid, kept)["used_in"] == f"card:{card}"
    assert "已经有一条" in book.tool("save_line", name="旧规矩", summary="x")[0]


def test_what_he_says_on_the_volume_page_fills_the_question_on_the_table(book):
    volume_id = volume_plan.create(book.svc, book.nid, {"premise": "他要过江"})["id"]
    book.teller = Reader()
    assert "卷纲：这一卷写到什么算完？" in book.material(f"volume:{volume_id}")  # 问他的那件写在材料里
    brief = book.said(f"volume:{volume_id}", "他站在对岸")
    assert brief.startswith("## 这一轮要做的事") and "他站在对岸" in brief
    with novels.session(book.root, book.nid) as s:
        assert [x["title"] for x in volume_plan.questions(s)] == ["读者一路盼着看什么在变？"]
    volume_plan.begin(book.svc, book.nid, volume_id, volume_plan.AUTO)
    builders.finish_jobs(book.svc, book.nid)
    assert book.said(f"volume:{volume_id}", "随便聊聊") == ""  # 没有事在等他
    assert book.cell(volume_id, "ending") == ("他站在对岸", "user")
