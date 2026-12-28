"""审核要作者定的：改图的四种各自怎么落、照他一句话改一条意见、没有原句的怎么解决、五类各一件。模型一律是假的。"""

import builders
import pytest
from conftest import REVIEWED, chat_history, raised, reviewed, slip, update_reply
from review_kit import Book, revised

from novel_platform import next_step
from novel_platform.storage import issues, route
from novel_platform.storage.models import Chapter, Job, SettingChange

SING = "小满在岸上唱歌"


@pytest.fixture
def b(tmp_path):
    return Book(tmp_path)


def _three(b, *big: dict) -> list[str]:
    """一个阶段三章，写完审一次，提出 big。"""
    b.model.sides["stage_review"] = [reviewed(big=list(big)), REVIEWED]
    chapters = [b.write("甲"), b.write("乙"), b.write("丙", ends_stage=True)]
    assert len(b.reviews()) == 1
    return chapters


def _events(b) -> list[tuple[str, list[str]]]:
    return [(x["event"], x["chapter_ids"]) for x in b.do(route.look, b.card).steps]


# ---- B10：四种改图 ----


def test_adding_a_chapter_puts_it_and_its_event_in_the_middle_and_can_be_undone(b):
    idea = raised(1, "太紧", "松一口气", "加一章", 写什么="老周教他认路", 类型=["日常", "他人视角"], 影响=[2, 3])
    first, second, third = _three(b, idea)
    before = b.shape()
    [item] = b.items("map:")
    assert (item["kind"], item["title"]) == ("tip", "第 1 章后面加一章：老周教他认路")
    assert [x["no"] for x in item["affects"]] == [2, 3] and item["warn"] == "会影响第 2、3 章"
    done = b.act(item, "yes")
    chapters = [x["id"] for x in b.do(route.look, b.card).chapters]
    added = chapters[1]
    assert chapters == [first, added, second, third]
    assert _events(b) == [("甲", [first]), ("老周教他认路", [added]), ("乙", [second]), ("丙", [third])]
    assert b.do(route.look, b.card).steps[1]["kinds"] == ["日常"]
    following = next_step.look(b.svc, b.nid, b.card)
    assert (following["kind"], following["label"]) == ("write", "写第 2 章")
    assert b.items("map:") == [] and b.reviews()[0]["ideas"][0]["state"] == "taken"
    b.call("POST", f"/changes/{done['change_id']}/undo", {})
    assert b.shape() == before and len(b.items("map:")) == 1  # 撤了就又摆出来


def test_the_added_chapter_is_written_and_reviewed_on_its_own(b):
    first, *_ = _three(b, raised(1, "太紧", op="加一章", 写什么="老周教他认路"))
    b.act(b.items("map:")[0], "yes")
    added = b.do(route.look, b.card).chapters[1]["id"]
    assert builders.write(b.svc, b.nid, b.card).state == "done"
    assert b.spans()[-1] == ("stage", [added]) and first not in b.spans()[-1][1]


def test_making_a_turning_point_fills_in_the_choice_and_can_be_undone(b):
    idea = raised(2, "没有选择", op="立一个转折点", 怎么选="把船让出去", 会怎样="没船过江了")
    _, second, _ = _three(b, idea)
    before = b.shape()
    done = b.act(b.items("map:")[0], "yes")
    found = b.do(route.look, b.card)
    step = found.steps[1]
    assert (step["turning"], step["choice"], step["result"]) == (True, "把船让出去", "没船过江了")
    assert found.stages[0]["turns"] == [{"text": "乙", "chapter_id": second}]
    assert found.chapters[1]["out_of_date"]  # 正文还没跟着变，要不要重写由他
    b.call("POST", f"/changes/{done['change_id']}/undo", {})
    assert b.shape() == before


def test_deleting_a_chapter_says_it_cannot_be_undone_first(b):
    first, second, third = _three(b, raised(2, "没有新的事", op="删一章"))
    [item] = b.items("map:")
    assert item["title"] == "删掉第 2 章「过河」" and "无法恢复" in item["warn"]
    assert b.act(item, "yes") == {}
    assert _events(b) == [("甲", [first]), ("丙", [third])] and b.items("map:") == []
    assert b.do(lambda s: s.get(Chapter, second)) is None


def test_merging_chapters_shows_the_text_first_and_changes_the_book_only_when_he_agrees(b):
    b.model.sides |= {"chapter_merge": "# 过江\n\n他把两件事一起办了。\n\n天黑了。"}
    idea = raised(2, "差不多", "并成一次", "几章合成一章", 哪几章=[2, 3])
    first, second, third = _three(b, idea)
    before = b.shape()
    [item] = b.items("map:")
    assert item["title"] == "第 2、3 章合成一章" and "无法恢复" in item["warn"]
    b.act(item, "yes")
    assert b.shape() == before  # 只是合好给他看
    assert "怎么合\n差不多\n并成一次" in b.model.asked("chapter_merge")[0]
    [item] = b.items("map:")
    assert item["idea"]["merged"]["body"].startswith("他把两件事") and item["options"][0]["text"] == "换成这一章"
    b.act(item, "yes")
    assert _events(b) == [("甲", [first]), ("乙", [second]), ("丙", [second])]
    found = b.chapter(second)
    assert (found["title"], found["body"], found["update_error"]) == ("过江", "他把两件事一起办了。\n\n天黑了。", "")
    assert b.do(lambda s: s.get(Chapter, third)) is None
    assert b.do(route.look, b.card).stages[0]["ended"]  # 收尾的一章并进来了，阶段还是写完的


def test_merging_again_drops_what_the_old_chapters_had_recorded(b):
    says = update_reply(埋下=[{"一句话": "刀上的字", "原文": "刀柄上刻着一个字。"}])
    b.model.sides |= {"chapter_merge": "# 过江\n\n他办完了。", "chapter_update": [says, says, says, update_reply()]}
    _three(b, raised(1, "差不多", op="几章合成一章", 哪几章=[1, 2]))
    b.act(b.items("map:")[0], "yes")
    b.act(b.items("map:")[0], "yes")
    assert b.do(lambda s: s.query(SettingChange).count()) == 0


def test_a_merged_text_is_thrown_away_when_the_chapters_changed_since(b):
    b.model.sides |= {"chapter_merge": "# 过江\n\n他把两件事一起办了。"}
    _, second, third = _three(b, raised(2, "差不多", op="几章合成一章", 哪几章=[2, 3]))
    b.act(b.items("map:")[0], "yes")
    b.edit(third, SING, "小满不唱了")
    b.act(b.items("map:")[0], "yes", status=409)
    assert b.items("map:")[0]["idea"]["merged"] is None and b.chapter(second)["title"] == "过河"


def test_an_idea_he_ignored_is_not_raised_again(b):
    same = raised(2, "没有新的事", op="删一章")
    b.model.sides["stage_review"] = reviewed(big=[same])
    b.write("甲")
    b.write("乙", turning=True, choice="走")
    b.act(b.items("map:")[0], "ignore")
    b.write("丙", ends_stage=True)
    assert len(b.reviews()) == 2 and b.items("map:") == []


def test_only_neighbouring_chapters_can_be_merged(b):
    b.model.sides["stage_review"] = reviewed(big=[raised(1, "差不多", op="几章合成一章", 哪几章=[1, 3])])
    b.write("甲")
    b.write("乙")
    b.write("丙", ends_stage=True)
    assert b.items("map:") == [] and [x["text"] for x in b.issues()] == ["差不多"]


# ---- B11：照他一句话改一条意见 ----


def test_an_opinion_he_corrects_stays_the_same_one_and_is_not_washed_away(b):
    chat_history(b.svc, b.nid, f"card:{b.card}")
    b.model.sides["stage_review"] = reviewed(slip("书里没有"), big=[raised(1, "主角没有变化", "删掉第二段")])
    b.model.sides["opinion_revise"] = '{"怎么改": "第二段改短一点", "会动哪几章": [2], "对不上": "第 1 章说过他会唱"}'
    b.write("甲", turning=True, choice="走")
    [item] = b.items("issue:")
    second = b.write("乙")
    done = b.act(item, "revise", text="别删，改成写短一点")
    assert done["job"]["kind"] == "opinion"
    asked = b.model.asked("opinion_revise")[0]
    assert "怎么改：删掉第二段" in asked and "## 作者的想法\n别删，改成写短一点" in asked
    [now] = b.items("issue:")
    assert now["id"] == item["id"] and now["revised"] and "第二段改短一点\n会对不上的：第 1 章说过他会唱" in now["body"]
    assert "会改第 2 章" in now["options"][0]["effect"] and second
    rows = chat_history(b.svc, b.nid, f"card:{b.card}")["messages"]
    assert not [x for x in rows if x.get("event") == "done"]
    b.write("丙", ends_stage=True)  # 又审一轮，又提了原来那条
    assert [(x["id"], x["body"]) for x in b.items("issue:")] == [(now["id"], now["body"])]
    b.act(now, "revise", 400, text=" ")


def test_a_leftover_flaw_he_corrected_survives_the_next_review_too(b):
    stubborn = reviewed(slip("船家收了刀", "没有刀"))
    b.model.sides |= {"stage_review": stubborn, "chapter_revise": "【改不了 1】没办法"}
    b.model.sides["opinion_revise"] = '{"怎么改": "改成收了桨"}'
    b.write("甲", turning=True, choice="走")
    [item] = b.items("issue:")
    b.act(item, "revise", text="是桨不是刀")
    b.write("乙", ends_stage=True)
    kept = [x for x in b.items("issue:") if x["id"] == item["id"]]
    assert kept and "改成收了桨" in kept[0]["body"]


def test_a_route_idea_can_be_corrected_too(b):
    b.model.sides["opinion_revise"] = '{"怎么改": "换成学划船", "写什么": "老周教他划船", "类型": "成长"}'
    _three(b, raised(1, "太紧", "松一口气", "加一章", 写什么="老周教他认路", 类型=["日常"]))
    [item] = b.items("map:")
    b.act(item, "revise", text="不认路，学划船")
    asked = b.model.asked("opinion_revise")[0]
    assert "改图：加一章" in asked and "写什么：老周教他认路" in asked and "类型：日常" in asked
    [now] = b.items("map:")
    assert now["id"] == item["id"] and now["title"] == "第 1 章后面加一章：老周教他划船"
    b.act(now, "yes")
    assert [x["event"] for x in b.do(route.look, b.card).steps] == ["甲", "老周教他划船", "乙", "丙"]


def test_only_what_a_review_raised_can_be_corrected_this_way(b):
    chapter = b.write("甲")
    b.do(lambda s: issues.add(s, "chapter_flaw", "有个毛病", chapter_id=chapter, quote="船家收了刀"))
    b.act(b.items("issue:")[0], "revise", 400, text="改改")


# ---- B12：没有原句的，解决 ----


def test_an_opinion_about_a_whole_chapter_is_solved_by_showing_the_changes_first(b):
    b.model.sides["stage_review"] = reviewed(big=[raised(1, "主角没有变化", "让他学会收刀")])
    b.model.sides["rework_check"] = '{"问题": []}'
    chapter = b.write("甲", ends_stage=True)
    before = b.body(chapter)
    [item] = b.items("issue:")
    assert item["kind"] == "issue" and [x["key"] for x in item["options"]] == ["fix", "line", "ignore"]
    b.act(item, "fix")
    asked = b.model.asked("chapter_revise")[-1]
    assert "1. 主角没有变化\n让他学会收刀" in asked and "（不能动）" not in asked
    assert b.body(chapter) == before and b.items("issue:") == []
    [proposal] = b.items("rework:")
    assert proposal["diff"][0]["after"] == "小满在岸上发呆。" and proposal["review"] == b.reviews()[0]["id"]
    done = b.act(proposal, "yes")
    assert "发呆" in b.body(chapter) and b.issues() == [] and b.reviews()[0]["opinions"][0]["state"] == "solved"
    b.call("POST", f"/changes/{done['change_id']}/undo", {})
    assert b.body(chapter) == before and len(b.issues()) == 1


# ---- B16：五类各一件 ----


def test_one_review_can_leave_one_of_each_kind_and_tips_do_not_count(b):
    arrives = update_reply(新出场=[{"名字": "老葛", "是什么": "人物", "档位": "工具人", "一句话": "守渡口的"}])
    big = [
        raised(1, "主角没有变化"),
        raised(1, "第二段太长", "写短"),
        raised(1, "太紧", op="加一章", 写什么="歇一天"),
    ]
    b.model.sides |= {
        "stage_review": reviewed(big=big),
        "chapter_update": arrives,
        "rework_check": '{"问题": []}',
        "chapter_revise": revised((2, "小满发呆。")),
    }
    b.write("甲", ends_stage=True)
    long = next(x for x in b.items("issue:") if "太长" in x["title"])
    b.act(long, "fix")
    b.do(lambda s: setattr(s.get(Job, b.job()["id"]), "state", "interrupted"))
    kinds_of = [x["kind"] for x in b.items()]
    assert sorted(kinds_of) == ["decision", "error", "issue", "new", "tip"]
    assert kinds_of[-1] == "tip" and sum(x != "tip" for x in kinds_of) == 4
    assert {x["review"] for x in b.items() if x["kind"] != "new"} == {b.reviews()[0]["id"]}


# ---- 点了一遍以后改的 ----


def _between(b) -> list[str]:
    """同时提了「第 2 章后面加一章」和「第 2、3 章合成一章」。"""
    b.model.sides["chapter_merge"] = "# 过江\n\n他把两件事一起办了。"
    both = raised(2, "差不多", op="几章合成一章", 哪几章=[2, 3])
    return _three(b, raised(2, "太紧", op="加一章", 写什么="歇一天"), both)


def _idea(b, op: str) -> dict:
    return next(x for x in b.items("map:") if x["idea"]["op"] == op)


@pytest.mark.parametrize("merged", [False, True], ids=["还没合", "合好了"])
def test_chapters_no_longer_next_to_each_other_are_not_offered_for_merging(b, merged):
    _between(b)
    if merged:
        b.act(_idea(b, "merge"), "yes")
    item = _idea(b, "merge")
    done = b.act(_idea(b, "add"), "yes")
    assert b.items("map:") == []
    [gone] = [x for x in b.reviews()[0]["ideas"] if x["op"] == "merge"]
    assert gone["state"] == "gone" and "不挨着了" in gone["gone"]
    got = b.client.post(f"/api/novels/{b.nid}/inbox/{item['id']}/act", json={"key": "yes"})
    assert got.status_code == 409 and "不挨着了" in got.json()["detail"]
    b.call("POST", f"/changes/{done['change_id']}/undo", {})
    assert _idea(b, "merge")  # 插的那一章撤掉了，又能合


def test_a_chapter_put_in_between_while_merging_puts_the_idea_away_with_a_reason(b):
    chat_history(b.svc, b.nid, f"card:{b.card}")
    _between(b)
    b.model.role, b.model.nth = "chapter_merge", 1
    b.client.post(f"/api/novels/{b.nid}/inbox/{_idea(b, 'merge')['id']}/act", json={"key": "yes"})
    assert b.model.reached.wait(20)
    b.client.post(f"/api/novels/{b.nid}/inbox/{_idea(b, 'add')['id']}/act", json={"key": "yes"})
    b.model.release.set()
    b.wait()
    assert b.items("map:") == [] and b.items("job:") == []
    rows = chat_history(b.svc, b.nid, f"card:{b.card}")["messages"]
    assert any("不挨着了" in x["data"].get("body", "") for x in rows if x.get("event") == "report")


def test_an_ignored_idea_can_be_brought_back(b):
    _three(b, raised(1, "太紧", op="加一章", 写什么="歇一天"))
    [item] = b.items("map:")
    b.act(item, "ignore")
    url = f"/reviews/{b.reviews()[0]['id']}/ideas/{item['id'].partition(':')[2]}/restore"
    b.call("POST", url)
    assert b.items("map:") == [item]
    b.call("POST", url, status=400)
