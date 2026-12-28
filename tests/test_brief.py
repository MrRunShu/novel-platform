"""开写前先给看：他写的、勾的、选的补成一段，他点了「开始写」才写。从页面接口走通，模型一律是假的。"""

import json

import builders
import pytest
from conftest import FakeToolChat, ai_message, chat_history, chat_tools, update_reply
from fake_brief import FILLED, NAMED
from test_outline import said
from test_story_loop import TEXT, Held, Loop

from novel_platform.outline import passage
from novel_platform.outline.passage import Said
from novel_platform.storage import chapterstore, drafts, novels, route, setting_edit
from novel_platform.storage.models import Chapter, Character

HIS = "他去找船，跟船家喝酒。"


@pytest.fixture
def b(tmp_path):
    loop = Loop(tmp_path)
    loop.begin()
    return loop


def write_box(b, status: int = 200, **box) -> dict:
    """在空框里写好，点下一步，返回待处理里那一件。"""
    done = b.call("POST", f"/cards/{b.card}/outline", {"kind": "brief", "box": box}, status)
    b.wait()
    return b.idea() if status == 200 else done


def brief(*lines, **more) -> str:
    """AI 的回复。"""
    return said(**{"这一章": [x if isinstance(x, dict) else {"句": x} for x in lines], "详略": "着重写喝酒。", **more})


def text_of(item: dict) -> str:
    return "".join(x["text"] for x in item["draft"]["body"]["lines"])


def marked(item: dict) -> list[tuple[str, str]]:
    return [(x["text"], x["by"]) for x in item["draft"]["body"]["lines"]]


def people(b) -> dict[str, str]:
    with novels.session(b.root, b.nid) as s:
        return {x.name: x.state for x in s.query(Character)}


# ---- 空框 ----


def test_the_box_is_ready_without_asking_the_model(b):
    before = len(b.model.side_calls)
    box = b.call("GET", f"/cards/{b.card}/box")
    assert (box["no"], box["stage"]["goal"], box["own"], box["from"], box["turn"]) == (1, "把货送到对岸", "", "", "")
    assert b.next()["kind"] == "chapter" and b.items() == []
    assert len(b.model.side_calls) == before and b.model.calls == []


def test_an_empty_box_goes_nowhere_and_before_a_stage_there_is_no_box(b, tmp_path_factory):
    assert "先挑一条，或者自己写一句" in write_box(b, 400, own=" ")["detail"]
    other = Loop(tmp_path_factory.mktemp("other"))
    assert "先定阶段卡" in other.call("GET", f"/cards/{other.card}/box", status=400)["detail"]


# ---- 补完给看 ----


def test_his_words_are_black_the_rest_is_yellow_and_nothing_is_written_yet(b):
    item = write_box(b, own=HIS)
    assert (item["type"], item["title"], item["yes"]) == ("chapter_brief", "第 1 章这样写，行吗？", "开始写")
    assert marked(item) == [(FILLED, "ai"), (HIS, "author")]
    assert b.route()["chapters"] == [] and b.model.asked("chapter_write") == [] and b.next()["kind"] == "answer"
    assert not {"points", "of", "back", "made_from"} & item["draft"]["body"].keys()


def test_what_he_nods_to_is_the_outline_to_the_letter_and_both_calls_get_it(b):
    item = write_box(b, own=HIS)
    weight = "着重写喝酒那一场，找船一句带过。"
    done = b.act(item, "yes", body={"weight": weight})
    [chapter] = b.route()["chapters"]
    assert chapter["story"] == f"{FILLED}{HIS}\n{weight}" and chapter["status"] == "done"
    assert b.model.asked("chapter_outline") == [] and b.model.asked("outline_sync") == []  # 不再另写、另对一遍
    for role in ("chapter_think", "chapter_write"):
        assert weight in b.model.asked(role)[-1] and "他站在门口" in b.model.asked(role)[-1]
    assert done["job"]["kind"] == "write" and [x["event"] for x in b.route()["steps"]] == [HIS]


def test_a_new_name_goes_with_everything_and_only_what_he_kept_goes_on_the_list(b):
    item = write_box(b, own="另一个领主来讨债。")
    assert item["draft"]["body"]["names"] == [{"name": "顾长川", "what": "东边那片地的领主", "said": "另一个领主"}]
    arrived = [
        {"名字": x, "是什么": "人物", "档位": "次要人物", "一句话": "来讨债的", "原文": ""}
        for x in ("顾长安", "孙瘸子")
    ]
    b.model.sides["chapter_update"] = update_reply("讨债。", 新出场=arrived)
    b.act(item, "yes", body={"names": [{"name": "顾长川", "to": "顾长安"}]})
    story = b.route()["chapters"][0]["story"]
    assert "来的人叫顾长安。" in story and "顾长川" not in story
    for role in ("chapter_think", "chapter_write", "chapter_update"):
        assert "顾长川" not in b.model.asked(role)[-1]
    assert "- 顾长安：东边那片地的领主" in b.model.asked("chapter_write")[-1]
    assert people(b) == {"顾长安": "", "孙瘸子": "pending"}  # 他没见过的等他点头


def test_not_wanting_a_name_goes_back_to_what_he_called_him(b):
    b.model.sides["chapter_brief"] = brief(
        "另一个领主来讨债。",
        "领主顾长川带着一个叫老葛的管家。",
        名字=[{"名字": "顾长川", "是什么": "领主", "原来的说法": "另一个领主"}, {"名字": "老葛", "是什么": "管家"}],
    )
    item = write_box(b, own="另一个领主来讨债")
    b.act(item, "yes", body={"names": [{"name": "顾长川", "to": ""}, {"name": "老葛", "to": ""}]})
    story = b.route()["chapters"][0]["story"].splitlines()[0]
    assert story == "另一个领主来讨债。领主另一个领主带着一个管家。"


def test_the_page_may_have_changed_the_name_already(b):
    item = write_box(b, own="另一个领主来讨债。")
    lines = [{"id": x["id"], "text": x["text"].replace("顾长川", "顾长川河")} for x in item["draft"]["body"]["lines"]]
    b.act(item, "yes", body={"lines": lines, "names": [{"name": "顾长川", "to": "顾长川河"}]})
    assert b.route()["chapters"][0]["story"].count("顾长川河") == 1
    assert "顾长川河河" not in b.route()["chapters"][0]["story"]


def test_a_line_he_takes_out_or_changes_is_what_gets_written(b):
    item = b.draft("chapter")
    b.act(item, "yes", body={"picked": [{"n": 1}, {"n": 2}], "goal": "先过江"})
    item = b.idea()
    assert marked(item) == [(FILLED, "ai"), ("去找船。", "author"), ("和船家喝酒。", "author")]
    assert b.route()["stages"][0]["goal"] == "把货送到对岸"  # 还没点头
    b.model.sides["outline_sync"] = said(停在="他上了船", 不讲了=[])
    b.act(item, "yes", body={"lines": [{"id": "2", "text": "去偷船"}, {"id": "", "text": "天黑了"}]})
    [chapter] = b.route()["chapters"]
    assert chapter["story"].splitlines()[0] == "去偷船。天黑了。" and b.route()["stages"][0]["goal"] == "先过江"
    assert [x["event"] for x in b.route()["steps"]] == ["去偷船。"]  # 去掉的那件事不画
    assert "他上了船" in b.model.asked("chapter_write")[-1]  # 他改过那段话，停在哪重对


def test_an_answer_that_does_not_fit_changes_nothing(b):
    item = write_box(b, own=HIS)
    wrong = (
        {"lines": []},
        {"lines": [{"id": "1"}, {"id": "1"}]},
        {"names": [{"name": "没有的", "to": "甲"}]},
        {"only_first": True},
        {"points": []},
        {"lines": [{"id": "", "text": "长" * 2001}]},
    )
    for body in wrong:
        b.act(item, "yes", 400, body=body)
    assert b.idea() == item and b.route()["chapters"] == []


# ---- 原话 ----


def test_when_his_words_are_changed_it_is_asked_again_and_never_lost(b):
    bad = brief("他去找马，跟船家喝酒。", "天黑了。")
    b.model.sides["chapter_brief"] = [bad, brief("他去找船，跟船家喝酒。")]
    assert marked(write_box(b, own=HIS)) == [(HIS, "author")]
    assert "没有照抄进去" in b.model.asked("chapter_brief")[-1]
    b.act(b.idea(), "no")
    b.model.sides["chapter_brief"] = bad  # 怎么说都不照抄：程序补进去
    item = b.act(b.idea(), "yes", body={"own": HIS}) and b.idea()
    assert marked(item) == [(HIS, "author"), ("他去找马，跟船家喝酒。", "ai"), ("天黑了。", "ai")]


@pytest.mark.parametrize(
    ("wrote", "his", "want"),
    [
        (
            ["天亮了，他去找船，船家不肯。"],
            ["他去找船"],
            [("天亮了，", "ai"), ("他去找船，", "author"), ("船家不肯。", "ai")],
        ),
        (["他去找船，然后喝酒"], ["他去找船然后喝酒"], [("他去找船，然后喝酒。", "author")]),
        (["要是他去找船就好了。"], ["他去找船"], None),
        (["他没去找船。"], ["去找船"], None),
        (["他来了。他走了。"], ["他走了"], [("他来了。", "ai"), ("他走了。", "author")]),
        (["“走。”他说。"], ["“走。”他说"], [("“走。”", "author"), ("他说。", "author")]),
    ],
)
def test_only_words_copied_whole_count_as_his(wrote, his, want):
    lines, missing = passage.lay_out(wrote, [Said(x, 0) for x in his])
    if want is None:
        assert missing and all(x["by"] == "ai" for x in lines)
    else:
        assert not missing and [(x["text"], x["by"]) for x in lines] == want


def test_numbered_lists_are_his_words_without_the_numbers():
    assert passage.sentences("1. 找船\n2、喝酒！然后睡觉\n- 过江") == ["找船", "喝酒！", "然后睡觉", "过江"]


# ---- 意见、重来、退回去 ----


def test_an_opinion_says_which_lines_it_moved_and_leaves_his_alone(b):
    item = write_box(b, own=HIS)
    old = brief(
        {"句": "天黑了他才出门。", "原来": 1, "照": "晚上"},
        {"句": HIS, "原来": 2},
        {"句": "船家的女儿也在。", "原来": 0, "照": "加上他女儿"},
    )
    b.model.sides["chapter_brief"] = old
    b.act(item, "redo", text="改成晚上，再加上他女儿")
    body = b.idea()["draft"]["body"]
    assert [(x["id"], x["by"]) for x in body["lines"]] == [("1", "ai"), ("2", "author"), ("3", "ai")]
    assert body["changed"] == [
        {"id": "1", "what": "edit", "before": FILLED, "wish": "晚上", "after": ""},
        {"id": "3", "what": "add", "before": "", "wish": "加上他女儿", "after": ""},
    ]
    b.model.sides["chapter_brief"] = brief(
        {"句": HIS, "原来": 2}, 去掉=[{"原来": 1, "照": "不要天黑"}, {"原来": 3, "照": ""}]
    )
    b.act(b.idea(), "redo", text="不要天黑那句")
    changed = b.idea()["draft"]["body"]["changed"]
    assert [(x["id"], x["what"], x["after"]) for x in changed] == [("1", "drop", ""), ("3", "drop", "2")]
    assert changed[0]["before"] == "天黑了他才出门。" and changed[0]["wish"] == "不要天黑"


def test_his_own_line_moves_only_when_his_opinion_says_so(b):
    item = write_box(b, own=HIS)
    b.model.sides["chapter_brief"] = brief({"句": "他去找马。", "原来": 2, "照": "没说过的"})
    b.act(item, "redo", text="轻松点")
    assert (HIS, "author") in marked(b.idea())  # 说不出照哪句意见改的，原话还在
    at = [x for x, _ in marked(b.idea())].index(HIS) + 1
    b.model.sides["chapter_brief"] = brief({"句": "他去找马。", "原来": at, "照": "船换成马"})
    b.act(b.idea(), "redo", text="把船换成马")
    assert HIS not in text_of(b.idea()) and ("他去找马。", "ai") in marked(b.idea())


def test_what_he_changed_goes_into_the_new_one(b):
    item = write_box(b, own="另一个领主来讨债。")
    his = {
        "lines": [{"id": "2"}, {"id": "3"}, {"id": "", "text": "他躲进米缸。没人找到他。"}],
        "weight": "着重写米缸。",
        "names": [{"name": "顾长川", "to": "顾长安"}],
        "ends_stage": True,
    }
    b.act(item, "redo", text="快一点", body=his)
    body = b.idea()["draft"]["body"]
    sent = b.model.asked("chapter_brief")[-1]
    assert "## 作者去掉的，别再写回来\n- 天刚亮" in sent and "顾长川" not in sent.split("## 上次写好的")[1]
    assert [x["text"] for x in body["lines"] if x["by"] == "author"] == [
        "另一个领主来讨债。",
        "他躲进米缸。",
        "没人找到他。",
    ]
    assert (body["names"][0]["name"], body["ends_stage"]) == ("顾长安", True)
    assert b.idea()["draft"]["said"] == ["快一点"]


def test_a_redo_that_fails_or_is_stopped_loses_nothing(b):
    item = write_box(b, own=HIS)
    good = b.model.sides["chapter_brief"]
    b.model.sides["chapter_brief"] = "坏的"
    b.act(item, "redo", text="轻松点", body={"weight": "着重写酒。"})
    assert b.idea() == item
    [broken] = b.items("job:")
    b.model.sides["chapter_brief"] = good
    b.act(broken, "yes")
    body = b.idea()["draft"]["body"]
    assert (b.idea()["draft"]["said"], text_of(b.idea())) == (["轻松点"], f"{FILLED.rstrip('。')}（照意见改过）。{HIS}")
    assert body["weight"] and b.items("job:") == []


@pytest.mark.parametrize("how", ["failed", "stopped"])
def test_the_first_one_that_does_not_come_out_leaves_his_words_in_the_box(b, how):
    quick = b.model
    if how == "failed":
        b.model.sides["chapter_brief"] = "坏的"
        b.call("POST", f"/cards/{b.card}/outline", {"kind": "brief", "box": {"own": HIS, "goal": "先过江"}})
        b.wait()
        [item] = b.items("job:")
        assert item["title"] == "补这一章写什么" and item["body"]
    else:
        b.model = Held(responses=[], sides=quick.sides, role="chapter_brief")
        job = b.call("POST", f"/cards/{b.card}/outline", {"kind": "brief", "box": {"own": HIS, "goal": "先过江"}})[
            "job"
        ]
        assert b.model.reached.wait(20)
        b.call("POST", f"/jobs/{job['id']}/stop")
        b.model.release.set()
        b.wait()
        b.model = quick
    b.open()
    box = b.call("GET", f"/cards/{b.card}/box")
    assert (box["own"], box["goal"], box["from"]) == (HIS, "先过江", "broken")


def test_dropping_it_goes_back_to_the_box_or_to_the_ideas_with_his_words(b):
    b.act(write_box(b, own=HIS, goal="先过江"), "no")
    item = b.idea()
    body = item["draft"]["body"]
    assert (item["type"], body["ideas"], body["own"], body["goal"]) == ("chapter_ideas", [], HIS, "先过江")
    b.act(item, "redo", body={"own": f"{HIS}天黑了。"})  # 改主意了，让 AI 出主意
    assert len(b.idea()["draft"]["body"]["ideas"]) == 3 and b.idea()["draft"]["body"]["own"] == f"{HIS}天黑了。"
    b.act(b.idea(), "yes", body={"picked": [{"n": 2, "text": "和船家打赌"}]})
    b.act(b.idea(), "no")
    body = b.idea()["draft"]["body"]
    assert body["picked"] == [{"n": 2, "text": "和船家打赌"}] and len(body["ideas"]) == 3


def test_ideas_asked_for_from_the_box_keep_what_he_had_typed(b):
    b.call("POST", f"/cards/{b.card}/outline", {"kind": "chapter", "box": {"own": HIS}})
    b.wait()
    assert b.idea()["draft"]["body"]["own"] == HIS and "自己写了一条" in b.model.asked("chapter_ideas")[-1]


# ---- 转折点 ----


def test_a_turning_point_is_asked_first_and_then_shown_whole(tmp_path):
    b = Loop(tmp_path)
    b.begin(turns=[{"text": "货是假的"}])
    assert b.call("GET", f"/cards/{b.card}/box")["turn"] == "货是假的"
    item = write_box(b, own="顺手救了条狗", turn=True)
    assert item["type"] == "turning_point"
    b.act(item, "yes", body={"pick": {"n": 1}})
    item = b.idea()
    assert [x for x, by in marked(item) if by == "author"] == ["开箱一看，货是石头。", "照送。", "顺手救了条狗。"]
    assert b.route()["chapters"] == [] and "保住名声" in b.model.asked("chapter_brief")[-1]
    b.act(item, "no")
    assert (b.idea()["type"], b.idea()["draft"]["body"]["pick"]) == ("turning_point", 1)
    b.act(b.idea(), "no")
    body = b.idea()["draft"]["body"]
    assert (b.idea()["type"], body["own"], body["write_turn"]) == ("chapter_ideas", "顺手救了条狗", True)


# ---- 装得太满 ----


def test_too_much_for_one_chapter_is_split_and_the_rest_waits_in_the_box(b):
    own = "他去找船。船家不肯。两个人喝酒。他赢了船。"
    item = write_box(b, own=own)
    split = item["draft"]["body"]["split"]
    assert [x["lines"] for x in split["parts"]] == [["1", "2"], ["3", "4", "5"]] and split["why"]
    b.act(item, "yes", body={"only_first": True})
    [chapter] = b.route()["chapters"]
    assert chapter["story"] == f"{FILLED}他去找船。\n着重写第 2 句。"
    assert "第 2 句的画面" in b.model.asked("chapter_write")[-1]
    box = b.call("GET", f"/cards/{b.card}/box")
    assert (box["own"], box["from"], box["no"]) == ("船家不肯。两个人喝酒。他赢了船。", "left", 2)
    b.act(write_box(b, own=box["own"]), "yes")
    assert b.call("GET", f"/cards/{b.card}/box")["own"] == ""


def test_a_turning_point_left_for_later_stays_unwritten(tmp_path):
    b = Loop(tmp_path)
    b.begin(turns=[{"text": "货是假的"}])
    b.act(b.draft("chapter"), "yes", body={"turn": True, "picked": [{"n": 1}, {"n": 2}]})
    b.act(b.idea(), "yes", body={"own": "掉头回去。先喝一口酒"})
    body = b.idea()["draft"]["body"]
    lines = {x["text"]: x["id"] for x in body["lines"]}
    assert body["split"] and lines["开箱一看，货是石头。"] in body["split"]["parts"][0]["lines"]
    b.act(b.idea(), "yes", body={"only_first": True})
    assert b.route()["stages"][0]["turns"][0]["chapter_id"]
    assert "去找船" in b.call("GET", f"/cards/{b.card}/box")["own"]


def test_it_can_be_written_whole_all_the_same(b):
    item = write_box(b, own="他去找船。船家不肯。两个人喝酒。他赢了船。")
    b.act(item, "yes")
    assert "他赢了船。" in b.route()["chapters"][0]["story"]
    assert b.call("GET", f"/cards/{b.card}/box")["own"] == ""


# ---- 撤销、断了 ----


def test_undo_before_a_word_is_written_brings_the_passage_back(b):
    item, quick = write_box(b, own=HIS), b.model
    b.model = Held(responses=[], sides=quick.sides, role="chapter_think")
    done = b.call("POST", f"/inbox/{item['id']}/act", {"key": "yes", "body": {"weight": "着重写酒。"}})
    assert b.model.reached.wait(20)
    b.call("POST", f"/jobs/{done['job']['id']}/stop")
    b.model.release.set()
    b.wait()
    b.model = quick
    b.call("POST", f"/changes/{done['change_id']}/undo", {"confirm": True})
    assert (b.idea()["id"], b.idea()["draft"]["body"]["weight"]) == (item["id"], "着重写酒。")
    b.act(b.idea(), "yes")
    assert b.route()["chapters"][0]["story"].endswith("\n着重写酒。")


def test_writing_that_breaks_goes_on_from_the_passage_he_nodded_to(b):
    item = write_box(b, own="另一个领主来讨债。")
    b.model.sides["chapter_write"] = ""
    b.act(item, "yes")
    story = b.route()["chapters"][0]["story"]
    b.open()
    b.model.sides["chapter_write"] = TEXT
    b.act(b.items("job:")[0], "yes")
    assert b.route()["chapters"][0]["story"] == story and "顾长川：东边" in b.model.asked("chapter_write")[-1]


def test_an_old_turning_card_from_before_still_works(b):
    """以前存的转折点草稿：退回去的那一份没有 kind，也没有 goal。"""
    stage = b.route()["stages"][0]["id"]
    b.do(route.edit_stage, stage, {"turns": [{"text": "货是假的"}]}, route.USER)
    ideas = {"ideas": [], "turn": "", "given": [], "picked": [], "own": "", "own_ends_stage": False, "goal": ""}
    body = {
        "what": "货是假的",
        "options": [{"text": "照送", "effect": "保住名声"}],
        "names": [],
        "turn": "货是假的",
        "points": [],
        "ends_stage": False,
        "pick": None,
        "own": "",
        "back": {"body": ideas, "said": ["轻松点"]},
    }
    b.do(drafts.put, b.card, drafts.TURN, body, stage_id=stage)
    assert "stale" not in b.idea()
    b.act(b.idea(), "yes", body={"pick": {"n": 1}})
    assert b.idea()["type"] == "chapter_brief"
    b.act(b.idea(), "no")
    b.act(b.idea(), "no")
    assert (b.idea()["type"], b.idea()["draft"]["said"]) == ("chapter_ideas", ["轻松点"])


# ---- 草稿过时了 ----


def test_a_draft_says_when_the_hero_it_was_written_by_has_changed(b):
    hero = builders.character(b.root, b.nid, "岑野", tier="主角", identity="摆渡的")
    aunt = builders.character(b.root, b.nid, "柳三娘", intro="开客栈的")
    b.do(setting_edit.edit, hero, {"identity": "摆渡的"})
    for start in (lambda: write_box(b, own=HIS), lambda: b.act(b.idea(), "no") or b.act(b.idea(), "redo") and b.idea()):
        item = start()
        assert "stale" not in item
        b.do(setting_edit.edit, aunt, {"intro": f"{item['type']}，卖布的"})  # 只在名单上，草稿里没写到她
        assert "stale" not in b.idea()
        b.do(setting_edit.edit, hero, {"identity": f"{item['type']}的贼"})
        assert b.idea()["stale"] == {"what": ["主角"], "text": "主角改过了，这一份是照旧的写的"}
    b.act(b.idea(), "yes", body={"own": HIS})
    b.do(setting_edit.edit, hero, {"identity": "读书人"})
    b.act(b.idea(), "redo", body={"lines": [{"id": "2", "text": "他去偷船。"}]})
    assert "stale" not in b.idea() and ("他去偷船。", "author") in marked(b.idea())
    sent = b.model.asked("chapter_brief")[-1]
    assert "读书人" in sent and "## 上次写好以后改过的，照现在的写\n主角" in sent


def test_a_stage_card_and_a_turning_point_say_so_too(tmp_path):
    b = Loop(tmp_path)
    hero = builders.character(b.root, b.nid, "岑野", tier="主角", identity="摆渡的")
    assert "stale" not in b.draft("stage")
    b.do(setting_edit.edit, hero, {"identity": "贼"})
    assert b.idea()["stale"]["what"] == ["主角"]
    b.act(b.idea(), "redo")
    assert "stale" not in b.idea()
    b.act(b.idea(), "yes")
    assert write_box(b, turn=True)["type"] == "turning_point"
    b.call("PUT", f"/cards/{b.card}", {"body": "# 过江\n\n两个人过江"})
    assert b.idea()["stale"]["what"] == ["卡纲"]


# ---- 聊天 ----


def test_saying_what_the_next_chapter_is_goes_to_the_same_passage(b):
    chat_history(b.svc, b.nid, f"card:{b.card}")
    plan = chat_tools(b.svc, b.nid, f"card:{b.card}", said="下一章写他去找船，跟船家喝酒吧")["plan_chapter"].func
    assert "照抄" in plan(own="他去找马")[0] and b.items() == []
    assert plan(own="他去找船，跟船家喝酒")[0].startswith("已经开始")
    b.wait()
    assert b.idea()["type"] == "chapter_brief" and ("他去找船，跟船家喝酒。", "author") in marked(b.idea())


def test_he_can_change_a_line_and_a_name_out_loud_and_start(b):
    write_box(b, own="另一个领主来讨债。")
    settle = chat_tools(b.svc, b.nid, f"card:{b.card}", said="第一句改成天黑了，领主叫顾长安，就这样写")["settle_draft"]
    given = {
        "words": "就这样写",
        "changed": "都填了",
        "picked": [{"n": 1, "text": "天黑了。"}],
        "cells": {"顾长川": "顾长安"},
    }
    done = settle.invoke({"type": "tool_call", "id": "x", "name": "settle_draft", "args": given})
    assert done.content.startswith("替他定下了"), done.content
    b.model.sides["outline_sync"] = json.dumps({"停在": "门口", "不讲了": []}, ensure_ascii=False)
    b.wait()
    assert b.route()["chapters"][0]["story"].startswith("天黑了。另一个领主来讨债。来的人叫顾长安。")


def test_the_model_may_look_things_up_while_filling_in(b):
    builders.character(b.root, b.nid, "柳三娘", identity="丢过一个孩子")
    quick = b.model
    b.model = FakeToolChat(script=[ai_message("", ("look_up", {"names": ["柳三娘"]})), ai_message(brief(HIS))])
    b.call("POST", f"/cards/{b.card}/outline", {"kind": "brief", "box": {"own": HIS}})
    b.wait()
    assert "丢过一个孩子" in b.model.seen[1][-1].content
    b.model = quick
    assert marked(b.idea()) == [(HIS, "author")] and NAMED not in text_of(b.idea())


def test_the_names_and_the_rest_survive_a_rewrite(b):
    item = write_box(b, own="另一个领主来讨债。")
    chapter = b.act(item, "yes")["chapter_id"]
    builders.write(b.svc, b.nid, b.card, mode="rewrite", chapter_id=chapter)
    assert chapterstore.read_work(b.root, b.nid, b.card, chapter)["names"][0]["name"] == "顾长川"
    with novels.session(b.root, b.nid) as s:
        assert "story" in s.get(Chapter, chapter).touched
