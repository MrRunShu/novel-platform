"""写好了一章：查过哪几样写得出来，提的意见改好先给看，采用了才进正文。模型一律是假的。"""

import json

import builders
import pytest
from conftest import chat_history, chat_tools, update_reply
from test_outline import said
from test_story_loop import Held, Loop

from novel_platform.storage import chapterstore, paragraphs
from novel_platform.writing import unrecorded

SAMPLE = "刀柄上刻着一个字。"


@pytest.fixture
def b(tmp_path):
    loop = Loop(tmp_path)
    chat_history(loop.svc, loop.nid, f"card:{loop.card}")
    loop.begin()
    return loop


def body(b, chapter: str) -> str:
    return chapterstore.read_chapter(b.root, b.nid, chapter)["body"]


def problems(*rows: tuple) -> str:
    return said(问题=[{"类别": k, "原句": q, "毛病": why, "依据": ""} for k, q, why in rows])


def fixed(*rows: tuple[int, str]) -> str:
    return "照说的改。\n\n" + "\n\n".join(f"【第 {n} 段】\n为什么：照意见\n{text}" for n, text in rows)


def finished(b) -> str:
    return b.write_next()["chapter_id"]


# ---- 查过什么 ----


def test_nothing_wrong_is_written_out_too(b):
    chapter = finished(b)
    [report] = b.said_in_chat("report")
    told = report["written"]
    assert (told["chapter_id"], told["no"], told["title"], told["fixes"]) == (chapter, 1, "喝酒", [])
    assert [x["what"] for x in told["checks"]][:2] == ["前后对不对得上", "停的地方对不对"] and len(told["checks"]) == 6
    assert all((x["found"], x["left"], x["failed"]) == (0, 0, False) for x in told["checks"])
    assert b.call("GET", f"/chapters/{chapter}/finished") == told and report["next"]["label"] == "定第 2 章"


def test_what_was_changed_is_there_before_and_after(b):
    b.model.sides["chapter_check"] = [
        problems(("对不上", SAMPLE, "刀早丢了"), ("没交代的人", "船家倒了一碗酒。", "没说过有船家")),
        problems(("没交代的人", "船家倒了一碗酒。", "没说过有船家")),
        problems(("没交代的人", "船家倒了一碗酒。", "没说过有船家")),
    ]
    b.model.sides["chapter_revise"] = [fixed((2, "刀没了。")), "【改不了 1】剧情里就有他"]
    told = b.call("GET", f"/chapters/{finished(b)}/finished")
    checks = {x["what"]: (x["found"], x["left"]) for x in told["checks"]}
    assert checks["前后对不对得上"] == (1, 0) and checks["有没有你没见过的要紧人物"] == (1, 1)
    assert told["fixes"] == [{"index": 1, "before": SAMPLE, "after": "刀没了。", "why": "照意见"}]


def test_a_check_that_did_not_come_out_is_not_called_clean(b):
    b.model.sides["chapter_check"] = "坏的"
    told = b.call("GET", f"/chapters/{finished(b)}/finished")
    assert told["checks"] and all(x["failed"] for x in told["checks"])


def test_a_chapter_from_before_has_no_checks(b):
    old = builders.chapter(b.root, b.nid, b.card, body="以前写的。")
    assert b.call("GET", f"/chapters/{old}/finished")["checks"] == []


# ---- 提意见 ----


def opinion(b, chapter: str, text: str = "刀的事写清楚", **place) -> dict:
    note = {"chapter_id": chapter, "text": text, **place}
    job = b.call("POST", f"/cards/{b.card}/rework", {"notes": [note]})["job"]
    b.wait()
    return b.svc.jobs.read(b.nid, job["id"])


def test_an_opinion_on_the_whole_chapter_is_shown_first_and_changes_nothing_until_he_takes_it(b):
    chapter = finished(b)
    before = body(b, chapter)
    b.model.sides |= {
        "opinion_places": said(
            要改=[{"第几段": 2, "改什么": "说清刻的是什么字"}, {"第几段": 9, "改什么": "没有这一段"}]
        ),
        "chapter_revise": fixed((2, "刀柄上刻着一个「岑」字。")),
        "rework_check": '{"问题": []}',
    }
    job = opinion(b, chapter)
    assert job["detail"]["places"] == [
        {"chapter_id": chapter, "index": 1, "before": SAMPLE, "what": "说清刻的是什么字", "state": "done"}
    ]
    [item] = b.items("rework:")
    [edit] = item["edits"]
    assert (edit["no"], edit["index"], edit["before"], edit["why"]) == (1, 1, SAMPLE, "照意见")
    assert item["opinions"] == [{"chapter_id": chapter, "index": None, "text": "刀的事写清楚"}] and "stuck" not in item
    assert body(b, chapter) == before
    b.act(item, "yes", 400, picks=[])
    done = b.act(item, "yes", picks=[edit["id"]])
    assert body(b, chapter) == before.replace(SAMPLE, "刀柄上刻着一个「岑」字。")
    b.call("POST", f"/changes/{done['change_id']}/undo", {"confirm": True})
    assert body(b, chapter) == before and b.items("rework:")[0]["edits"] == [edit]


def test_only_the_ones_he_ticked_go_in_and_the_stuck_ones_say_why(b):
    chapter = finished(b)
    first, _ = paragraphs.split(body(b, chapter))
    b.model.sides |= {
        "opinion_places": said(要改=[{"第几段": 1, "改什么": "甲"}, {"第几段": 2, "改什么": "乙"}]),
        "chapter_revise": fixed((1, "船家倒了两碗酒。"), (2, "刀柄上什么也没有。")),
        "rework_check": '{"问题": []}',
    }
    b.model.sides["chapter_revise"] = fixed((1, "没人倒酒。")) + "\n\n【改不了 2】改了后面接不上"
    job = opinion(b, chapter)
    assert [x["state"] for x in job["detail"]["places"]] == ["done", "stuck"]
    [item] = b.items("rework:")
    assert [(x["no"], x["why"]) for x in item["stuck"]] == [(1, "改了后面接不上")]
    b.act(item, "no")
    b.model.sides["chapter_revise"] = fixed((1, "船家倒了两碗酒。"), (2, "刀柄上什么也没有。"))
    opinion(b, chapter)
    [item] = b.items("rework:")
    b.act(item, "yes", picks=[item["edits"][1]["id"]])
    assert paragraphs.split(body(b, chapter)) == [first, "刀柄上什么也没有。"]


def test_one_more_word_makes_it_over_and_the_old_one_stays_until_it_is_done(b):
    chapter = finished(b)
    b.model.sides |= {"chapter_revise": fixed((2, "刀柄上有字。")), "rework_check": '{"问题": []}'}
    opinion(b, chapter, index=1, before=SAMPLE)
    [old] = b.items("rework:")
    b.act(old, "redo", 400)
    b.model.sides["chapter_revise"] = "坏的"
    b.act(old, "redo", text="别说有字")
    assert b.items("rework:") == [old]
    b.model.sides["chapter_revise"] = fixed((2, "刀柄是光的。"))
    b.act(old, "redo", text="别说有字")
    [item] = b.items("rework:")
    assert item["id"] != old["id"] and item["edits"][0]["after"] == "刀柄是光的。"
    sent = b.model.asked("chapter_revise")[-1]
    assert "刀的事写清楚\n别说有字" in sent and "刀柄上有字。" in sent
    assert item["opinions"][0]["text"] == "刀的事写清楚\n别说有字" and SAMPLE in body(b, chapter)


def test_where_it_is_can_be_seen_while_it_works(b):
    chapter, quick = finished(b), b.model
    b.model = Held(responses=[], sides=quick.sides, role="opinion_places")
    b.model.sides |= {
        "opinion_places": said(要改=[{"第几段": 1, "改什么": "甲"}]),
        "chapter_revise": fixed((1, "改了。")),
    }
    b.model.sides["rework_check"] = '{"问题": []}'
    note = {"chapter_id": chapter, "text": "短一点"}
    job = b.call("POST", f"/cards/{b.card}/rework", {"notes": [note]})["job"]
    assert b.model.reached.wait(20)
    now = b.svc.jobs.read(b.nid, job["id"])
    assert (now["step"], now["detail"]["places"]) == ("finding", [])
    b.model.release.set()
    b.wait()
    assert b.items("rework:")


def test_places_that_cannot_be_named_are_left_to_the_one_who_revises(b):
    chapter = finished(b)
    b.model.sides |= {"opinion_places": "坏的", "chapter_revise": fixed((2, "改了。")), "rework_check": '{"问题": []}'}
    job = opinion(b, chapter)
    assert [x["index"] for x in job["detail"]["places"]] == [1] and b.items("rework:")


def test_an_opinion_must_say_which_paragraph_whole(b):
    chapter = finished(b)
    note = {"chapter_id": chapter, "text": "短一点", "index": 1}
    b.call("POST", f"/cards/{b.card}/rework", {"notes": [note]}, status=422)


def test_the_chat_can_take_an_opinion_on_a_whole_chapter(b):
    chapter = finished(b)
    b.model.sides |= {
        "opinion_places": said(要改=[]),
        "chapter_revise": fixed((2, "改了。")),
        "rework_check": '{"问题": []}',
    }
    tool = chat_tools(b.svc, b.nid, f"card:{b.card}", said="第一章太平了")["revise_text"]
    given = {"remarks": [{"chapter": f"chapter:{chapter}", "opinion": "太平了"}]}
    assert tool.invoke({"type": "tool_call", "id": "x", "name": "revise_text", "args": given}).content.startswith(
        "已经"
    )
    b.wait()
    assert b.items("rework:")


# ---- 没记上的，说人话 ----


def test_what_was_not_recorded_is_said_plainly():
    dropped = [
        "线「查手册」",
        "插曲「喝酒」",
        "变化「老周 · 伤」",
        "变化「老葛 · 刀」",
        "打算写的事",
        "收了的伏笔「认出来了」",
    ]
    told = unrecorded.told(dropped, 3)
    assert len(told) == 3 and told[0].startswith(
        "第 3 章人物或设定的变化「老周 · 伤」「老葛 · 刀」没记上，后面的章会照没变来写"
    )
    assert "世界观页" in told[0] and "有几件写没写到" in told[1] and "线库" in told[2]
    assert not any("查手册" in x or "对不上" in x for x in told)


def test_only_what_matters_later_reaches_the_report(b):
    lost = {
        "变化": [{"谁": "没有的人", "栏": "状态", "什么": "伤", "变成": "断了手", "原文": SAMPLE}],
        "线": [{"第几步": 9, "线": "没有的线"}],
    }
    b.model.sides["chapter_update"] = update_reply("喝了一夜。", **lost)
    finished(b)
    told = json.dumps(b.said_in_chat("report")[-1], ensure_ascii=False)
    assert "没有的人 · 伤" in told and "没有的线" not in told and "名单对不上" not in told
