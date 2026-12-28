"""写完一段，AI 回头审一次：什么时候审、不耽误往下写、改几轮、审着时他又动了、坏回复、换回来。模型一律是假的。"""

import builders
import pytest
from conftest import REVIEWED, chat_history, chat_tools, raised, reviewed, slip, update_reply
from review_kit import BODY, Book, Held, revised
from test_outline import ideas_reply

from novel_platform import inbox, next_step, outline
from novel_platform.errors import Conflict, InvalidInput, LLMError, NotFound
from novel_platform.llm.models import Task
from novel_platform.storage import chat_sessions, reviews, route, stage_end, turns
from novel_platform.storage import jobs as store
from novel_platform.storage.models import Chapter, Job, SettingChange, Stage
from novel_platform.writing import ending, reviewing, write_chapter

SING = "小满在岸上唱歌"
FIX = reviewed(slip(SING, "两章都唱"))


@pytest.fixture
def b(tmp_path):
    return Book(tmp_path)


def _held(tmp_path, role="stage_review", nth=1, **sides) -> Book:
    return Book(tmp_path, model=Held(responses=[], role=role, nth=nth), **sides)


# ---- B1：该审的时候审 ----


def test_a_turning_point_is_reviewed_once_with_the_chapters_before_it(b):
    first = b.write("一")
    assert b.spans() == []
    turn = b.write("二", turning=True, choice="留下")
    assert b.spans() == [("turn", [first, turn])]
    b.write("三")
    assert len(b.spans()) == 1
    asked = b.model.asked("stage_review")[0]
    assert "第 2 章：这是：转折点。出的事：二" in asked and "阶段目标：把货送过河" in asked


def test_a_finished_stage_is_reviewed_even_if_it_has_one_chapter(b):
    only = b.write("一", ends_stage=True)
    assert b.spans() == [("stage", [only])]


def test_a_turning_point_that_also_ends_the_stage_is_reviewed_once(b):
    chapters = [b.write("一"), b.write("二", turning=True, choice="留下", ends_stage=True)]
    assert b.spans() == [("stage", chapters)]


def test_a_long_run_without_a_review_is_reviewed_once_in_the_middle(b):
    chapters = b.done(reviews.UNREVIEWED_MOST - 2)
    chapters.append(b.write("第九件事"))
    assert len(chapters) == 9 and b.spans() == []
    chapters.append(b.write("第十件事"))
    assert b.spans() == [("long", chapters)]
    b.write("第十一件事")
    assert len(b.spans()) == 1


def test_what_is_finished_while_a_review_runs_is_reviewed_right_after(tmp_path):
    b = _held(tmp_path)
    turn = b.write("一", turning=True, choice="留下", wait=False)
    assert b.model.reached.wait(20)
    last = b.write("二", ends_stage=True, wait=False)
    assert b.spans() == [("turn", [turn])]
    b.model.release.set()
    b.wait()
    assert b.spans() == [("turn", [turn]), ("stage", [turn, last])]


def test_the_whole_card_is_reviewed_when_he_finishes_it(b):
    first = b.write("一", ends_stage=True)
    done = ending.end_card(b.svc, b.nid, b.card)
    b.wait()
    assert done["job"]["kind"] == "review"
    assert b.spans() == [("stage", [first]), ("card", [first])] and len(b.model.asked("card_check")) == 1
    assert ending.end_card(b.svc, b.nid, b.card)["job"] is None  # 一章没变，不再审


@pytest.mark.parametrize("how", ["retry", "skip", "end"])
def test_every_way_a_stretch_gets_finished_asks_for_a_review(b, how):
    """重试记变化、不记了接着往下、作者说阶段到这里结束，都会问。"""
    if how == "end":
        chapter = b.write("一")
        assert ending.end_stage(b.svc, b.nid, b.stage)["job"]["kind"] == "review"
    else:
        b.model.sides["chapter_update"] = "不是 JSON"
        chapter = b.write("一", ends_stage=True)
        assert b.chapter(chapter)["update_error"] and b.spans() == []
        b.model.sides["chapter_update"] = update_reply()
        if how == "retry":
            b.svc.retry_chapter_update(b.nid, b.card, chapter)
        else:
            write_chapter.skip_update(b.svc, b.nid, b.card, chapter)
    b.wait()
    assert b.spans() == [("stage", [chapter])]


# ---- B2：不耽误往下写 ----


def test_the_next_chapter_can_be_settled_and_written_while_a_quoted_sentence_is_recorded_again(tmp_path):
    """审核改掉了「记下的变化」引过的那句，正在重新记：不借「变化没记上」，不挡定下一章。"""

    def noting(quote):
        return update_reply(变化=[{"谁": "船家", "栏": "状态", "什么": quote[:4], "有利": False, "原文": quote}])

    b = _held(tmp_path, "chapter_update", 2, stage_review=[FIX, REVIEWED])
    b.model.sides |= {
        "chapter_update": [noting("小满在岸上唱歌。"), update_reply(), noting("小满在岸上发呆。")],
        "chapter_ideas": ideas_reply("甲", "乙", "丙"),
    }
    builders.character(tmp_path, b.nid, "船家")
    turn = b.write("一", turning=True, choice="留下", wait=False)
    assert b.model.reached.wait(20)
    assert b.job()["step"] == "updating" and b.job()["detail"]["at"] == turn
    assert b.paragraph(turn, 1) == "小满在岸上发呆。" and b.chapter(turn)["update_error"] == ""
    assert b.items("update:") == []
    assert next_step.look(b.svc, b.nid, b.card)["kind"] == "chapter"
    job = outline.draft(b.svc, b.nid, b.card, "chapter")
    assert b.svc.jobs.wait(job["id"], 20)
    [idea] = b.items("idea:")
    job = b.call("POST", f"/inbox/{idea['id']}/act", {"key": "yes", "body": {"picked": [{"n": 1}]}})["job"]
    assert b.svc.jobs.wait(job["id"], 20)
    done = b.call("POST", f"/inbox/{b.items('idea:')[0]['id']}/act", {"key": "yes"})
    assert b.svc.jobs.wait(done["job"]["id"], 20)
    assert b.chapter(done["chapter_id"])["status"] == "done" and b.job()["state"] == "running"
    b.model.release.set()
    b.wait()
    assert b.job()["state"] == "done"
    assert b.do(lambda s: [x.quote for x in s.query(SettingChange) if x.quote]) == ["小满在岸上发呆。"]


def test_when_recording_again_fails_the_chapter_says_so(b):
    says = update_reply(埋下=[{"一句话": "唱的什么歌", "原文": "小满在岸上唱歌。"}])
    b.model.sides |= {"stage_review": [FIX, REVIEWED], "chapter_update": [says, "不是 JSON"]}
    chapter = b.write("一", ends_stage=True)
    assert b.job()["state"] == "done" and b.chapter(chapter)["update_error"]
    [item] = b.items("update:")
    b.model.sides["chapter_update"] = update_reply()
    b.act(item, "yes")
    assert b.chapter(chapter)["update_error"] == ""


# ---- B3：起不成不连累别人 ----


class _NoReviewer:
    """写章用的连着，审核用的那家后来没连上。"""

    def __init__(self, real) -> None:
        self.real, self.off = real, False

    def get(self, task):
        if self.off and task is Task.REVIEW:
            raise LLMError("还没连上模型")
        return self.real.get(task)

    def info(self, task):
        return self.real.info(task)


def test_a_review_that_cannot_start_leaves_the_stage_ended_without_an_error(b):
    b.write("一")
    b.svc.models = _NoReviewer(b.svc.models)
    b.svc.models.off = True
    assert ending.end_stage(b.svc, b.nid, b.stage)["job"] is None
    assert b.do(lambda s: s.get(Stage, b.stage).ended) and b.spans() == []
    b.svc.models.off = False
    assert reviewing.start_due(b.svc, b.nid, b.card)


def test_a_chapter_written_while_a_review_runs_is_not_an_error(tmp_path):
    b = _held(tmp_path)
    b.write("一", turning=True, choice="留下", wait=False)
    assert b.model.reached.wait(20)
    b.write("二", turning=True, choice="走", wait=False)  # 里面查了写章那件活是 done
    assert ending.end_stage(b.svc, b.nid, b.stage)["job"] is None
    with pytest.raises(Conflict):
        reviewing.start_asked(b.svc, b.nid, b.card)
    b.model.release.set()
    b.wait()


# ---- B4：改几轮 ----


def test_it_stops_after_three_rounds_and_leaves_the_rest_to_him(b):
    b.model.sides |= {
        "stage_review": [reviewed(slip("船家收了刀", f"第{n}处")) for n in range(4)],
        "chapter_revise": [revised((1, f"船家收了刀，第{n}回。")) for n in range(1, 5)],
    }
    chapter = b.write("一", ends_stage=True)
    assert [x["scope"] for x in b.rounds(chapter)] == ["stage"] * 3
    [item] = b.items("issue:")
    assert "第3处" in item["title"] and item["review"] == b.reviews()[0]["id"]
    assert len(b.model.asked("stage_review")) == 4


def test_each_chapters_own_check_still_stops_after_two(b):
    flaw = '{"问题": [{"类别": "对不上", "原句": "船家收了刀", "毛病": "没有刀", "依据": ""}]}'
    b.model.sides |= {"chapter_check": flaw, "chapter_revise": [revised((1, f"船家收了刀，{n}。")) for n in "甲乙丙"]}
    assert len(b.rounds(b.write("一"))) == 2


# ---- B5、B6：审着时他又动了 ----


def test_a_paragraph_he_changed_while_it_was_thinking_is_left_alone(tmp_path):
    b = _held(tmp_path, stage_review=[FIX, REVIEWED])
    chapter = b.write("一", ends_stage=True, wait=False)
    assert b.model.reached.wait(20)
    b.edit(chapter, "小满在岸上唱歌。", "小满在岸上唱歌，没人听。")
    b.model.release.set()
    b.wait()
    assert b.paragraph(chapter, 1) == "小满在岸上唱歌，没人听。"
    assert all(not x["edits"] for x in b.rounds(chapter))


def test_a_chapter_deleted_while_being_reviewed_is_skipped(tmp_path):
    big = [raised(1, "没有变化"), raised(2, "也没有变化")]
    b = _held(tmp_path, stage_review=[reviewed(slip(SING, "两章都唱"), big=big), REVIEWED])
    first = b.write("一")
    second = b.write("二", ends_stage=True, wait=False)
    assert b.model.reached.wait(20)
    b.call("DELETE", f"/cards/{b.card}/chapters/{second}")
    b.model.release.set()
    b.wait()
    assert b.job()["state"] == "done" and [x["text"] for x in b.issues()] == ["没有变化"]
    assert b.rounds(first) == []  # 挑出来的那句在删掉的那一章
    b.call("DELETE", f"/cards/{b.card}/chapters/{first}")
    assert [x["chapters"] for x in b.reviews()] == [[]]


def test_a_chapter_rewritten_while_being_reviewed_gets_no_round(tmp_path):
    b = _held(tmp_path, stage_review=[FIX, REVIEWED])
    chapter = b.write("一", ends_stage=True, wait=False)
    assert b.model.reached.wait(20)
    b.model.sides["chapter_write"] = f"# 过河\n\n{BODY}\n\n重写的。"
    job = builders.start_write(b.svc, b.nid, b.card, mode="rewrite", chapter_id=chapter)
    assert b.svc.jobs.wait(job["id"], 20)
    b.model.release.set()
    b.wait()
    assert b.rounds(chapter) == [] and SING in b.body(chapter) and b.job()["state"] == "done"


def test_undoing_a_chapter_being_reviewed_goes_on_with_the_rest(tmp_path):
    b = _held(tmp_path)
    b.write("一")
    chapter = b.write("二", ends_stage=True, wait=False)
    assert b.model.reached.wait(20)
    b.call("POST", f"/changes/{b.last_change('AI 写了第 2 章')}/undo", {})
    assert b.chapter(chapter)["status"] == "planned"
    b.model.release.set()
    b.wait()
    assert b.job()["state"] == "done" and len(b.reviews()) == 1  # 还剩第 1 章，撤完自己接着审


def test_deleting_a_card_being_reviewed_leaves_nothing_running(tmp_path):
    b = _held(tmp_path)
    b.write("一", ends_stage=True, wait=False)
    assert b.model.reached.wait(20)
    b.call("DELETE", f"/cards/{b.card}")
    assert b.svc.jobs.snapshot(b.nid)["jobs"] == [] and b.do(reviews.listing) == []


def test_a_sentence_can_be_taken_back_while_its_chapter_is_being_reviewed(tmp_path):
    b = _held(tmp_path)
    chat_history(b.svc, b.nid, f"card:{b.card}")
    session, turn = chat_sessions.list_sessions(tmp_path, b.nid)[0]["id"], "t" * 32
    chapter = b.plan("一", ends_stage=True)
    with turns.during(session, turn):
        job = builders.start_write(b.svc, b.nid, b.card)
    assert b.svc.jobs.wait(job["id"], 20) and b.model.reached.wait(20)
    with pytest.raises(Conflict):  # 直接退是退不了的
        turns.rewind(tmp_path, b.nid, [turn])
    with b.svc.chat._reviews_paused(b.nid):
        turns.rewind(tmp_path, b.nid, [turn])
    b.wait()
    assert b.chapter(chapter)["status"] == "planned" and b.reviews() == []  # 审的那一章退没了，这一次也不留


# ---- B7：断了接着审 ----


@pytest.mark.parametrize("how", ["停止", "关掉软件"])
def test_a_review_cut_halfway_goes_on_with_the_remaining_rounds(tmp_path, how):
    again = [reviewed(slip("船家收了刀", f"第{n}处"), big=[raised(1, "没有变化")]) for n in range(6)]
    b = _held(tmp_path, nth=3, stage_review=again)
    b.model.sides["chapter_revise"] = [revised((1, f"船家收了刀，第{n}回。")) for n in range(1, 6)]
    chapter = b.write("一", ends_stage=True, wait=False)
    assert b.model.reached.wait(20) and b.job()["detail"]["round"] == 2
    if how == "停止":
        b.call("POST", f"/jobs/{b.job()['id']}/stop")
        b.model.release.set()
        b.wait()
        assert b.items("job:") == []  # 他自己按的停，不算出错
    else:
        b.svc.jobs.shutdown()
        b.model.release.set()
        b.open()
        [item] = b.items("job:")
        assert item["title"] == "审核第 1 章" and item["review"] == b.reviews()[0]["id"]
    assert b.reviews()[0]["state"] == ("stopped" if how == "停止" else "interrupted")
    assert [x["text"] for x in b.issues()] == ["没有变化"]  # 看出来的已经存下了
    b.call("POST", f"/reviews/{b.reviews()[0]['id']}/go-on")
    b.wait()
    [review] = b.reviews()
    assert review["state"] == "done" and len(review["fixes"]) == 3 and len(b.rounds(chapter)) == 3
    assert len([x for x in b.issues() if x["text"] == "没有变化"]) == 1 and b.items("job:") == []
    b.call("POST", f"/reviews/{review['id']}/go-on", status=400)


@pytest.mark.parametrize("then", ["接着审", "不用了"])
def test_a_chapter_changed_before_the_break_is_recorded_again_or_marked(tmp_path, then):
    """改掉了引过的那句就断了：接着审会补记；不接的，章上标着没记，不能悄悄少记。"""
    says = update_reply(埋下=[{"一句话": "唱的什么歌", "原文": "小满在岸上唱歌。"}])
    b = _held(tmp_path, nth=2, stage_review=[FIX, REVIEWED])
    b.model.sides["chapter_update"] = [says, update_reply("重新记的。")]
    chapter = b.write("一", ends_stage=True, wait=False)
    assert b.model.reached.wait(20)
    job = b.job()
    b.call("POST", f"/jobs/{job['id']}/stop")
    b.model.release.set()
    b.wait()
    assert b.chapter(chapter)["update_error"]  # 停下的时候就标上了
    if then == "接着审":
        b.call("POST", f"/reviews/{b.reviews()[0]['id']}/go-on")
        b.wait()
        found = b.chapter(chapter)
        assert (found["update_error"], found["summary"]) == ("", "重新记的。")
    else:  # 装成软件突然关掉：没来得及标
        b.do(lambda s: setattr(s.get(Job, job["id"]), "state", store.INTERRUPTED))
        write_chapter.skip_update(b.svc, b.nid, b.card, chapter)
        b.act(b.items("job:")[0], "no")
        assert b.items("job:") == []


def test_an_old_write_job_cut_during_its_read_through_becomes_a_review(b):
    """旧版把连读排在写章后面：升级时还断在那里的，接着做就是审一次。"""
    b.done(2)
    detail = {"todo": [{"mode": "stage", "stage_id": b.stage}], "rest": False, "auto": False, "done": [], "notes": []}

    def cut(job):
        raise InvalidInput("断了")

    b.svc.jobs.start(b.nid, b.card, "write", "检查写完的章", cut, detail)
    b.wait()
    b.act(b.items("job:")[0], "yes")
    assert len(b.model.asked("stage_review")) == 1 and b.items("job:") == []


# ---- B8：坏回复 ----


def test_bad_items_are_dropped_and_the_good_ones_kept(b):
    small = [slip(SING, "两章都唱"), {"第几章": 1, "毛病": "没写是哪一句"}, slip("书里没有这句", "x")]
    big = [raised(1, "没有变化"), raised(99, "没有这一章"), raised(1, "可以加一章", op="加一章")]
    b.model.sides["stage_review"] = reviewed(*small, big=big)
    chapter = b.write("一", ends_stage=True)
    assert b.paragraph(chapter, 1) == "小满在岸上发呆。"
    assert sorted(x["text"] for x in b.issues()) == ["可以加一章", "没有变化"]  # 改图的没写全，意见照留
    assert b.reviews()[0]["dropped"] == 3
    chat_history(b.svc, b.nid, f"card:{b.card}")
    asked = b.model.asked("stage_review")
    assert "上次输出不合格" in asked[1] and "没有这一章" in asked[1]


def test_a_reply_that_cannot_be_read_at_all_can_be_tried_again(b):
    b.model.sides["stage_review"] = "我觉得都挺好"
    b.write("一", ends_stage=True)
    assert "读不出来" in b.job()["error"]
    b.model.sides["stage_review"] = REVIEWED
    b.act(b.items("job:")[0], "yes")
    assert b.reviews()[0]["state"] == "done" and len(b.reviews()) == 1


# ---- B9：换回来 ----


@pytest.mark.parametrize("after", ["小满在岸上发呆。", "小满在岸上发呆。\n\n她不唱了。", "（删掉）"])
def test_a_change_can_be_put_back_and_that_can_be_undone(b, after):
    b.model.sides |= {"stage_review": [FIX, REVIEWED], "chapter_revise": revised((2, after))}
    chapter = b.write("一", ends_stage=True)
    fixed = b.body(chapter)
    [review] = b.call("GET", f"/cards/{b.card}/reviews")
    [fix] = review["fixes"]
    assert (fix["before"], fix["no"], fix["state"]) == ("小满在岸上唱歌。", 1, "now")
    where = {k: fix[k] for k in ("chapter_id", "round", "index")}
    done = b.call("POST", f"/reviews/{review['id']}/back", where)
    assert b.body(chapter) == "船家收了刀。\n\n小满在岸上唱歌。\n\n刀柄上刻着一个字。"
    assert b.reviews()[0]["fixes"][0]["state"] == "back"
    b.call("POST", f"/reviews/{review['id']}/back", where, 409)
    b.call("POST", f"/changes/{done['change_id']}/undo", {})
    assert b.body(chapter) == fixed


# ---- B14：审过以后照样能撤 ----


def test_after_a_review_its_edits_and_the_chapter_can_both_be_undone(b):
    b.model.sides["stage_review"] = [reviewed(slip(SING, "两章都唱"), big=[raised(1, "没有变化")]), REVIEWED]
    chapter = b.write("一", ends_stage=True)
    assert b.svc.undo_change(b.nid, b.last_change("AI 审了第 1 章"))["done"]
    assert SING in b.body(chapter) and b.rounds(chapter) == []
    assert b.svc.undo_change(b.nid, b.last_change("AI 写了第 1 章"))["done"]
    assert b.chapter(chapter)["status"] == "planned" and len(b.reviews()) == 1


def test_a_settled_chapter_can_be_undone_after_its_review(b):
    b.model.sides["chapter_ideas"] = ideas_reply("甲", "乙", "丙")
    outline.draft(b.svc, b.nid, b.card, "chapter")
    b.wait()
    b.act(b.items("idea:")[0], "yes", body={"picked": [{"n": 1, "ends_stage": True}]})
    b.wait()
    done = b.act(b.items("idea:")[0], "yes")
    assert b.spans() == [("stage", [done["chapter_id"]])]
    b.svc.undo_change(b.nid, b.last_change("AI 写了第 1 章"))
    assert b.svc.undo_change(b.nid, done["change_id"])["done"]
    assert b.shape()["chapters"] == [] and len(b.do(reviews.listing, b.card)) == 1


# ---- 材料、交代、聊天 ----


def test_a_long_stretch_is_read_by_summaries(b, monkeypatch):
    from novel_platform.writing import review

    monkeypatch.setattr(review, "_WHOLE_MAX", 10)
    b.write("一", ends_stage=True)
    asked = b.model.asked("stage_review")[0]
    assert "（概述）\n概述" in asked and SING not in asked


def test_the_reviewer_is_told_what_he_asked_for_and_what_was_said_before(b):
    b.do(lambda s: reviews.cardstore.card_row(s, b.card).__setattr__("wishes", ["少写打架"]))
    b.model.sides["stage_review"] = reviewed(big=[raised(1, "没有变化")])
    b.write("一", turning=True, choice="留下")
    b.write("二", ends_stage=True)
    asked = b.model.asked("stage_review")[-1]
    assert "- 少写打架" in asked and "## 已经提过的意见\n- 没有变化" in asked
    assert len(b.issues()) == 1  # 它还是又提了：不多出一条


def test_the_kind_of_content_reaches_the_reviser_only_in_a_review(b):
    flaw = '{"问题": [{"类别": "对不上", "原句": "船家收了刀", "毛病": "没有刀", "依据": ""}]}'
    b.model.sides |= {
        "chapter_check": [flaw, '{"问题": []}'],
        "stage_review": [reviewed(slip(SING, "两章都唱", "换一件事", 哪一类="日常")), REVIEWED],
        "chapter_revise": [revised((1, "船家收了桨。")), revised((2, "小满在岸上发呆。"))],
    }
    systems = []
    real = b.model._side
    object.__setattr__(b.model, "_side", lambda messages: systems.append(messages[0].content) or real(messages))
    b.write("一", ends_stage=True)
    first, second = b.model.asked("chapter_revise")
    assert "（日常）两章都唱。换一件事" in second and "（日常）" not in first
    own, ours = [x for x in systems if x.startswith("你是这本网文的作者。这一章写好了")]
    assert "照那一类来改" in ours and "照那一类来改" not in own


def test_he_is_told_what_was_fixed_and_what_waits_for_him(b):
    chat_history(b.svc, b.nid, f"card:{b.card}")
    big = [raised(1, "没有变化"), raised(1, "太紧", op="加一章", 写什么="歇一天")]
    b.model.sides["stage_review"] = [reviewed(slip(SING, "两章都唱"), big=big), REVIEWED]
    b.write("一", ends_stage=True)
    rows = chat_history(b.svc, b.nid, f"card:{b.card}")["messages"]
    said = next(x["data"] for x in rows if x.get("event") == "report" and x["data"]["kind"] == "review")
    assert said["title"] == "第 1 章审完了" and "改好了 1 处" in said["body"] and "1 件等你定" in said["body"]
    counts = {k: said["review"][k] for k in ("fixed", "waiting", "tips")}
    assert counts == {"fixed": 1, "waiting": 1, "tips": 1} and said["link"] == f"inbox:{b.card}"


def test_he_can_ask_for_a_review_in_the_chat_and_on_the_page(b):
    tool = chat_tools(b.svc, b.nid, f"card:{b.card}", said="审一下")["review_now"]
    call = {"name": "review_now", "args": {}, "id": "1", "type": "tool_call"}
    assert "还没有写完的章" in tool.invoke(call).content
    chapter = b.write("一")
    assert tool.invoke(call).content.startswith("已经开始在后台审核第 1 章")
    b.wait()
    assert b.spans() == [("asked", [chapter])]
    b.call("POST", f"/cards/{b.card}/reviews")  # 都审过了：再审最后这个阶段
    b.wait()
    assert b.spans() == [("asked", [chapter])] * 2


def test_stage_end_is_still_the_only_thing_that_ends_a_stage(b):
    b.write("一", turning=True, choice="留下")
    assert not b.do(lambda s: s.get(Stage, b.stage).ended) and b.do(stage_end.unfinished)


# ---- 点了一遍以后改的 ----


def test_undoing_something_else_leaves_the_review_running(tmp_path):
    b = _held(tmp_path)
    b.write("一", ends_stage=True, wait=False)
    assert b.model.reached.wait(20)
    done = b.call("PUT", f"/cards/{b.card}", {"body": "# 过江\n\n改了卡纲"})
    b.call("POST", f"/changes/{done['change_id']}/undo", {})
    assert b.job()["state"] == "running"
    b.model.release.set()
    b.wait()
    assert b.reviews()[0]["state"] == "done"


def test_an_undo_that_has_to_ask_first_stops_the_review_only_when_he_agrees(tmp_path):
    b = _held(tmp_path)
    b.write("一")
    chapter = b.write("二", ends_stage=True, wait=False)
    assert b.model.reached.wait(20)
    b.edit(chapter, SING, "小满不唱了")
    write = b.last_change("AI 写了第 2 章")
    running = b.job()["id"]
    assert not b.call("POST", f"/changes/{write}/undo", {})["done"]
    assert (b.job()["id"], b.job()["state"]) == (running, "running")
    assert b.call("POST", f"/changes/{write}/undo", {"confirm": True})["done"]
    b.model.release.set()
    b.wait()
    assert b.job()["id"] != running and b.reviews()[0]["state"] == "done"


def test_undoing_the_reviews_own_edits_does_not_start_it_again(tmp_path):
    b = _held(tmp_path, nth=2, stage_review=[FIX, REVIEWED])
    chapter = b.write("一", ends_stage=True, wait=False)
    assert b.model.reached.wait(20)
    b.call("POST", f"/jobs/{b.job()['id']}/stop")
    b.model.release.set()
    b.wait()
    own = b.last_change("AI 审了")
    b.call("POST", f"/changes/{own}/undo", {})
    b.wait()
    assert SING in b.body(chapter) and b.reviews()[0]["state"] == "stopped"


def test_a_chosen_stage_is_reviewed_again_even_if_it_was_before(b):
    first = b.write("一", ends_stage=True)
    later = b.do(route.add_stage, b.card, {"name": "进城"}, route.USER)
    b.write("二", stage=later)
    b.call("POST", f"/cards/{b.card}/reviews", {"stage_id": b.stage})
    b.wait()
    assert b.spans() == [("stage", [first]), ("asked", [first])]
    empty = b.do(route.add_stage, b.card, {"name": "空的"}, route.USER)
    b.call("POST", f"/cards/{b.card}/reviews", {"stage_id": empty}, 400)


def test_a_chapter_rewritten_after_its_review_is_reviewed_again_alone(b):
    first = b.write("一")
    second = b.write("二", ends_stage=True)
    b.model.sides["chapter_write"] = f"# 过河\n\n{BODY}\n\n重写的。"
    assert builders.write(b.svc, b.nid, b.card, mode="rewrite", chapter_id=first).state == "done"
    assert b.spans() == [("stage", [first, second]), ("stage", [first])]
    assert reviewing.start_due(b.svc, b.nid, b.card) is None


def test_what_was_rewritten_meanwhile_is_told_and_reviewed_afterwards(tmp_path):
    b = _held(tmp_path)
    chat_history(b.svc, b.nid, f"card:{b.card}")
    first, gone = b.write("一"), b.write("二")
    last = b.write("三", ends_stage=True, wait=False)
    assert b.model.reached.wait(20)
    b.call("DELETE", f"/cards/{b.card}/chapters/{gone}")
    b.model.sides["chapter_write"] = f"# 过河\n\n{BODY}\n\n重写的。"
    job = builders.start_write(b.svc, b.nid, b.card, mode="rewrite", chapter_id=last)
    assert b.svc.jobs.wait(job["id"], 20)
    b.model.release.set()
    b.wait()
    review, again = b.reviews()
    assert [(x["chapter_id"], x["no"]) for x in review["skipped"]] == [(last, 2)] and again["skipped"] == []
    assert b.spans()[1] == ("stage", [last])
    rows = chat_history(b.svc, b.nid, f"card:{b.card}")["messages"]
    said = next(x["data"] for x in rows if x.get("event") == "report" and x["data"]["kind"] == "review")
    assert said["title"] == "第 1 章审完了" and "重写过" not in said["body"]
    assert said["review"]["skipped"] == review["skipped"] and first


def test_chapters_apart_are_named_apart(b):
    chapters = b.done(5)
    assert reviewing._told(b.svc, b.nid, b.card, [chapters[0], *chapters[2:]]) == "第 1、3～5 章"


def test_a_solution_that_did_not_work_is_told_on_the_opinion_itself(b):
    b.model.sides |= {"stage_review": reviewed(big=[raised(1, "没有变化")]), "chapter_revise": "想了想。"}
    b.write("一", ends_stage=True)
    b.act(b.items("issue:")[0], "fix")
    [item] = b.items("issue:")
    assert item["failed"] == "AI 试了两次没改出来，可以写一句想怎么改"
    b.model.sides |= {"chapter_revise": "【改不了 1】这一章没有他的戏", "rework_check": '{"问题": []}'}
    b.act(item, "fix")
    assert b.items("issue:")[0]["failed"] == "这一章没有他的戏"
    b.model.sides["chapter_revise"] = revised((2, "小满发呆。"))
    b.act(b.items("issue:")[0], "fix")
    b.act(b.items("rework:")[0], "no")
    assert "failed" not in b.items("issue:")[0]


def test_a_broken_review_is_put_away_when_the_same_chapters_are_reviewed_again(b):
    """断的时候改掉了引过的那句，收掉以后也要补记。"""
    says = update_reply(埋下=[{"一句话": "唱的什么歌", "原文": "小满在岸上唱歌。"}])
    b.model.sides |= {"stage_review": [FIX, REVIEWED], "chapter_update": [says, update_reply("重新记的。")]}
    b.model.role, b.model.nth = "stage_review", 2
    chapter = b.write("一", ends_stage=True, wait=False)
    assert b.model.reached.wait(20)
    job = b.job()
    b.svc.jobs.stop(b.nid, job["id"])
    b.model.release.set()
    b.wait()

    def crash(s):  # 装成软件突然关掉：没来得及标
        s.get(Job, job["id"]).state = store.INTERRUPTED
        s.get(Chapter, chapter).update_error = ""

    b.do(crash)
    assert len(b.items("job:")) == 1
    b.call("POST", f"/cards/{b.card}/reviews")
    b.wait()
    assert b.items("job:") == [] and b.chapter(chapter)["summary"] == "重新记的。"
    assert [x["state"] for x in b.reviews()] == ["stopped", "done"]  # 没审完的那次不说成审完


def test_what_a_broken_review_covered_still_counts_as_not_reviewed_when_he_asks(b):
    b.model.sides["stage_review"] = "读不出来"
    first = b.write("一", turning=True, choice="走")
    b.act(b.items("job:")[0], "no")
    b.model.sides["stage_review"] = REVIEWED
    second = b.write("二")
    reviewing.start_asked(b.svc, b.nid, b.card)
    b.wait()
    assert b.spans()[-1] == ("asked", [first, second])


def test_the_skills_used_are_told_on_the_review(b, monkeypatch):
    from novel_platform.writing import polish

    class Offer(polish.Offer):
        used = property(lambda self: ["收尾检查"], lambda self, value: None)

    monkeypatch.setattr(polish, "Offer", Offer)
    chat_history(b.svc, b.nid, f"card:{b.card}")
    b.write("一", ends_stage=True)
    assert b.reviews()[0]["skills"] == ["收尾检查"]
    rows = chat_history(b.svc, b.nid, f"card:{b.card}")["messages"]
    said = next(x["data"] for x in rows if x.get("event") == "report" and x["data"]["kind"] == "review")
    assert said["review"]["skills"] == ["收尾检查"]


def test_the_title_of_a_problem_is_the_problem_itself(b):
    long = "他拿了刀却没有说从哪里来，" * 5
    b.model.sides["stage_review"] = reviewed(big=[raised(1, "没有变化", "学会收刀"), raised(1, long)])
    b.write("一", ends_stage=True)
    short, cut = b.items("issue:")
    assert (short["title"], short["body"]) == ("第 1 章：没有变化", "学会收刀")
    assert cut["title"].endswith("……") and len(cut["title"]) < 50 and cut["body"] == long


def test_the_inbox_survives_a_chapter_deleted_while_it_is_being_listed(b, monkeypatch):
    b.model.sides |= {"stage_review": reviewed(big=[raised(1, "没有变化")]), "rework_check": '{"问题": []}'}
    b.write("一", ends_stage=True)
    b.act(b.items("issue:")[0], "fix")
    assert b.items("rework:")

    def gone(*args):
        raise NotFound("找不到这一章")

    monkeypatch.setattr(inbox.chapterstore, "read_chapter", gone)
    assert b.items("rework:") == []


def test_recording_a_chapter_again_is_not_rewriting_it(b):
    """作者自己写的一章，审过以后补记变化：正文没动，不重审。"""
    [chapter] = b.done(1)
    ending.end_stage(b.svc, b.nid, b.stage)
    b.wait()
    b.do(lambda s: setattr(s.get(Chapter, chapter), "update_error", "上次失败"))
    b.svc.retry_chapter_update(b.nid, b.card, chapter)
    b.wait()
    assert b.chapter(chapter)["update_error"] == "" and len(b.spans()) == 1
