"""作者从头走一遍碰到的：撤销定下来的、自己按停、写完一张卡的交代、想看的场景、续写又写了章名。模型一律是假的。"""

import builders
import pytest
from conftest import UPDATE, chat_history
from test_outline import LAST, stage_reply
from test_story_loop import Held, Loop
from test_write_by_chapter import Book

from novel_platform.storage import chapterstore, chat_sessions, seeds, turns
from novel_platform.storage.models import Card
from novel_platform.writing import draft


@pytest.fixture
def b(tmp_path):
    return Loop(tmp_path)


def _undo(b, change_id: str, status: int = 200, how: str = "undo") -> dict:
    return b.call("POST", f"/changes/{change_id}/{how}", {"confirm": True}, status)


def _reports(b) -> list[str]:
    return [x["title"] for x in b.said_in_chat("report")]


# ---- 撤销「定下来」，那份建议回来 ----


def test_undoing_a_settled_stage_card_puts_it_back_with_his_words(b):
    item = b.draft("stage")
    his = {"goal": "把人送到对岸", "turns": [{"text": "船家是他爹"}]}
    done = b.act(item, "yes", body=his)
    _undo(b, done["change_id"])
    back = b.idea()
    assert back["id"] == item["id"] and b.route()["stages"] == []
    body = back["draft"]["body"]
    assert (body["goal"], body["situation"]) == ("把人送到对岸", "桥断了")
    assert body["turns"] == [{"text": "船家是他爹", "chapter_id": None}]
    _undo(b, done["change_id"], how="redo")
    assert b.items() == [] and b.route()["stages"][0]["goal"] == "把人送到对岸"
    _undo(b, done["change_id"])
    b.act(b.idea(), "yes")
    assert b.route()["stages"][0]["goal"] == "把人送到对岸"


def _held_while_writing(b, answer) -> str:
    """定下来，还没写出字就停了，返回那次改动。"""
    quick = b.model
    b.model = Held(responses=[], sides=quick.sides, role="chapter_think")
    done = answer()
    assert b.model.reached.wait(20)
    b.call("POST", f"/jobs/{done['job']['id']}/stop")
    b.model.release.set()
    b.wait()
    b.model = quick
    return done["change_id"]


def test_undoing_a_settled_chapter_before_a_word_is_written_puts_the_ideas_back(b):
    b.begin()
    item = b.draft("chapter", wish="轻松点")
    picked = [{"n": 2, "text": "和船家打赌", "ends_stage": True}]
    his = {"picked": picked, "own": "顺手救了条狗", "goal": "先过江"}
    b.act(item, "yes", body=his)
    url, his_line = f"/inbox/{b.idea()['id']}/act", {"id": "1", "text": "天没亮他就走了。"}
    given = {"lines": [his_line, *({"id": x["id"]} for x in b.idea()["draft"]["body"]["lines"][1:])]}
    change = _held_while_writing(b, lambda: b.call("POST", url, {"key": "yes", "body": given}))
    _undo(b, change)
    back = b.idea()
    assert back["type"] == "chapter_brief" and back["draft"]["body"]["lines"][0]["text"] == "天没亮他就走了。"
    b.act(back, "no")
    back = b.idea()["draft"]
    assert back["body"]["ideas"] == item["draft"]["body"]["ideas"]
    assert back["said"] == ["轻松点"]
    assert {k: back["body"][k] for k in his} == his and b.route()["chapters"] == []
    assert b.route()["stages"][0]["goal"] == "把货送到对岸"


def test_the_turning_point_comes_back_with_the_way_he_took(b):
    b.begin(turns=[{"text": "货是假的"}])
    b.act(b.draft("chapter"), "yes", body={"turn": True})
    his = {"what": "箱子里是石头", "pick": {"n": 2, "text": "掉头回去"}}
    assert (b.idea()["draft"]["body"]["pick"], b.idea()["draft"]["body"]["own"]) == (None, "")
    b.act(b.idea(), "yes", body=his)
    url = f"/inbox/{b.idea()['id']}/act"
    change = _held_while_writing(b, lambda: b.call("POST", url, {"key": "yes"}))
    _undo(b, change)
    b.act(b.idea(), "no")
    body = b.idea()["draft"]["body"]
    assert (body["what"], body["pick"], body["options"][1]["text"]) == ("箱子里是石头", 2, "掉头回去")
    b.act(b.idea(), "no")
    assert b.idea()["type"] == "chapter_ideas"


def test_ideas_already_written_out_do_not_come_back(b):
    b.begin()
    _undo(b, b.write_next()["change_id"])
    assert b.items() == [] and b.route()["chapters"] == []


def test_another_draft_on_the_card_stays_and_he_is_told(b):
    chat_history(b.svc, b.nid, f"card:{b.card}")
    stage = b.begin()
    b.call("POST", f"/stages/{stage}/turn", {})
    b.wait()
    done = b.act(b.idea(), "yes")
    newer = b.draft("chapter")
    assert "draft_left" not in _undo(b, done["change_id"])
    assert b.idea()["id"] == newer["id"] and b.route()["stages"][0]["turns"] == []
    assert _reports(b) == ["撤销了"] and "没有放回来" in b.said_in_chat("report")[0]["body"]


def test_taking_back_the_whole_sentence_puts_the_draft_back_too(b):
    chat_history(b.svc, b.nid, f"card:{b.card}")
    session = chat_sessions.list_sessions(b.root, b.nid)[0]["id"]
    item = b.draft("stage")
    with turns.during(session, "t" * 32):
        b.act(item, "yes", body={"goal": "把人送到对岸"})
    assert turns.rewind(b.root, b.nid, ["t" * 32]) == []
    assert b.idea()["draft"]["body"]["goal"] == "把人送到对岸" and b.route()["stages"] == []


# ---- 早先的阶段卡不能抽掉 ----


def test_a_stage_card_with_something_built_on_it_is_not_undone(b):
    first = b.act(b.draft("stage"), "yes")["change_id"]
    chapter = b.write_next(picked=[{"n": 1, "ends_stage": True}])
    before = b.route()
    for confirm in ({}, {"confirm": True}):
        said = b.call("POST", f"/changes/{first}/undo", confirm, status=400)["detail"]
        assert "「过江」后面已经定了章或下一个阶段，先撤后面的" in said
    assert b.route() == before

    b.model.sides["stage_card"] = stage_reply(名字="上岸", **LAST)
    second = b.act(b.draft("stage"), "yes")["change_id"]
    assert "先撤后面的" in b.call("POST", f"/changes/{first}/undo", {}, status=400)["detail"]
    _undo(b, second)
    b.act(b.idea(), "no")
    _undo(b, chapter["change_id"])
    _undo(b, first)
    assert b.route()["stages"] == [] and b.idea()["type"] == "stage_card"


# ---- 清单里的叫法 ----


def test_the_list_says_the_route_and_the_number_in_the_whole_book(b):
    earlier = b.card
    for _ in range(2):
        builders.chapter(b.root, b.nid, earlier, body="前面的正文。")
    b.card = builders.card(b.root, b.nid, body="# 上岸\n\n他上了岸")
    b.begin()
    done = b.write_next()
    step = b.route()["steps"][0]["id"]
    b.call("PUT", f"/cards/{b.card}/steps/{step}", {"event": "改过的事"})
    asked = b.call("POST", f"/changes/{done['change_id']}/undo", {})
    named = [f"{x['label']}「{x['name']}」" for x in asked["lost"]]
    assert "路线图上的「改过的事」" in named and any(x.startswith("章「第 3 章") for x in named)


# ---- 自己按了停 ----


def _stop_while_recording(b, **pick) -> None:
    b.begin()
    b.act(b.draft("chapter"), "yes", body={"picked": [{"n": 1, **pick}]})
    item, quick = b.idea(), b.model
    b.model = Held(responses=[], sides=quick.sides, role="chapter_update")
    done = b.call("POST", f"/inbox/{item['id']}/act", {"key": "yes"})
    assert b.model.reached.wait(20)
    b.call("POST", f"/jobs/{done['job']['id']}/stop")
    b.model.release.set()
    b.wait()
    b.model = quick


def test_stopping_it_himself_is_no_error_and_goes_on_where_it_was(b):
    b.begin(name="前一段")
    b.write_next()
    _stop_while_recording(b, ends_stage=True)
    [item] = b.items()
    assert (item["type"], item["kind"], item["label"]) == ("confirm", "decision", "停下了")
    assert (item["title"], item["yes"], item["no"]) == ("第 2 章停下了，还差记变化", "接着做", "不记了，接着往下")
    assert "没做完" not in item["body"] and item["body"].count("后面的章") == 1
    said = b.call("POST", f"/cards/{b.card}/outline", {"kind": "chapter"}, status=400)["detail"]
    assert "「接着做」" in said
    b.act(item, "yes")
    assert b.items() == [] and b.route()["chapters"][1]["status"] == "done" and b.next()["kind"] == "stage"


def test_a_real_failure_still_says_why_and_only_once(b):
    b.begin()
    b.model.sides["chapter_update"] = "坏的"
    b.write_next()
    [item] = b.items()
    assert (item["type"], item["yes"]) == ("error", "重试") and item["body"].count("后面的章") == 1


# ---- 写完一张卡 ----


def test_the_end_of_a_card_is_told_with_what_is_left_open(b):
    chat_history(b.svc, b.nid, f"card:{b.card}")
    b.begin(turns=[{"text": "货是假的"}])
    b.act(b.draft("chapter"), "yes", body={"turn": True})
    b.go(b.idea(), {"pick": {"n": 1}, "ends_stage": True})
    first = b.route()["chapters"][0]["id"]
    for n in range(10):
        b.do(seeds.add, f"伏笔{n}", first)
    b.model.sides["stage_card"] = stage_reply(**LAST)
    b.act(b.draft("stage"), "yes", body={"finish": True})
    told = next(x for x in b.said_in_chat("report") if x["title"] == "「过江」写完了")
    assert told["body"].startswith("1 张阶段卡，1 章，1 个转折点。\n还没收的伏笔 10 个：「伏笔2」")
    assert told["body"].endswith("「伏笔9」，另有 2 个，会带到下一张故事卡。") and told["link"] == f"card:{b.card}"


# ---- 故事卡 ----


def test_a_card_without_a_name_is_called_the_same_everywhere(b):
    chat_history(b.svc, b.nid, f"card:{b.card}")
    b.call("POST", "/cards", {"body": "#\n\n还没想好叫什么"})
    assert b.said_in_chat("done")[-1]["answer"] == "建好了「故事二」"


def test_scenes_are_added_changed_and_removed_until_they_are_written(b):
    url = f"/cards/{b.card}"
    done = b.call("PUT", url, {"scenes": ["雪夜对饮", " 江上看灯 ", "雪夜对饮"]})
    assert [x["text"] for x in b.call("GET", url)["scenes"]] == ["雪夜对饮", "江上看灯"]
    b.do(lambda s: setattr(s.get(Card, b.card), "scenes", [{"text": "雪夜对饮", "used_in": "a" * 12}]))
    for texts in ([], ["雪夜对坐"]):
        assert "已经写进正文" in b.call("PUT", url, {"scenes": texts}, status=400)["detail"]
    both = b.call("PUT", url, {"scenes": ["桥头分别", "雪夜对饮"], "body": "# 夜渡"})
    card = b.call("GET", url)
    assert [x["used_in"] for x in card["scenes"]] == [None, "a" * 12] and card["title"] == "夜渡"
    _undo(b, both["change_id"])
    assert b.call("GET", url)["title"] == "过江" and len(b.call("GET", url)["scenes"]) == 1
    assert done["change_id"] and b.call("PUT", url, {}, status=422)


# ---- 续写又写了章名 ----


@pytest.mark.parametrize(
    ("written", "reply", "joined"),
    [
        ("他过了河。", "# 过河\n\n天亮了。", "他过了河。\n\n天亮了。"),
        ("他过了河，", "\n## 第一章 过河\n天亮了。", "他过了河，天亮了。"),
        ("他过了河，", "天亮了。\n\n#号是他画的。", "他过了河，天亮了。\n\n#号是他画的。"),
        ("他过了河。", "# 过河", "他过了河。"),
    ],
)
def test_a_title_written_again_is_not_part_of_the_text(written, reply, joined):
    assert written + draft._went_on(written, reply) == joined


def test_going_on_with_a_title_leaves_no_title_in_the_text_or_on_the_screen(tmp_path):
    b = Book(tmp_path)
    chapter = b.plan("过河")
    b.do(chapterstore.set_story, chapter, "他过河。", "到了对岸")
    chapterstore.write_chapter_partial(*b.at, "过河", "他上了船。", chapter_id=chapter)
    done = b.write("# 过河\n\n船到了对岸。", UPDATE, mode="continue", chapter_id=chapter)
    assert done.state == "done"
    assert chapterstore.read_chapter(b.root, b.nid, chapter)["body"] == "他上了船。\n\n船到了对岸。"
    shown = "".join(data["text"] for name, data in done.events if name == "token")
    assert shown == "\n\n船到了对岸。"
