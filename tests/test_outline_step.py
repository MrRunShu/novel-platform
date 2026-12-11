"""卷页固定流程的第 2 步「卷纲」：先起草的步（没有固定问题，一进这一步就起草），接在主线后面。

都经 Service 和聊天驱动，标 @pytest.mark.volume_flow（不标时 conftest 让卷页不走固定流程）；
「卷页」是 test_mainline_flow 里的 Page，outline_done=False：卷纲一步还没做。
"""

import pytest
from conftest import talk_reply
from test_mainline_flow import (
    FOLLOW_UP,
    NEW_LINE,
    Q1,
    RESPOND_DRAFT,
    THREE,
    VOLUME_CHAT,
    Page,
    events_named,
    mainline,
    systems,
)

from novel_platform.llm.client import load_prompt
from novel_platform.service import FLOW_DB
from novel_platform.storage import changes, novels, plan

OUTLINE = "## 这一卷讲什么\n主角抱着木板漂到荒岛，最后打赢区域 boss\n\n## 主线\n- 主角在海上：抱住木板；风浪；活下来"
REVISED = OUTLINE.replace("区域 boss", "区域 boss，留下悬念")
BEATS_SECTION = "## 这一卷已确认的节拍（主线，按顺序）"
REVISIONS_SECTION = "## 作者看过上一稿后提的修改要求（按先后，后面的优先）"


def page_with_mainline_done(tmp_path, script=(), **kwargs) -> Page:
    """主线已经定过、还没有卷纲的卷（包括只有节拍或故事卡的老卷）。"""
    page = Page(tmp_path, script, outline_done=False, **kwargs)
    plan.mark_volume_step_done(page.root, page.nid, page.vol, "mainline")
    return page


def user_of(page: Page, n: int) -> str:
    """假模型第 n 次收到的用户消息。"""
    return page.chat.seen[n][-1].content


def done_steps(page: Page) -> list[str]:
    return plan.volume_steps_done(page.root, page.nid, page.vol)


def step_of(events) -> tuple:
    [step] = events_named(events, "step")
    return step["step_id"], step["index"], step["total"], step["phase"]


# ---- B1：新卷的步骤条是两步 ----


@pytest.mark.volume_flow
def test_a_new_volume_shows_two_steps_in_the_outline_and_the_step_event(tmp_path):
    page = Page(tmp_path, [FOLLOW_UP], outline_done=False)
    shown = page.outline()
    assert shown["volume_flow"] == "pending"
    assert shown["flow_opening"] == {
        "step_id": "mainline",
        "title": "主线",
        "index": 0,
        "total": 2,
        "phase": "question",
        "question": Q1,
    }
    events = page.send("掉在海中央，卷末打赢区域 boss")
    [step] = events_named(events, "step")
    assert (step["total"], step["index"]) == (2, 0)


# ---- B2、B3、B4：主线存下后直接起草卷纲，卷纲存下 ----


@pytest.mark.volume_flow
def test_saving_the_mainline_drafts_the_outline_at_once_and_saving_it_ends_the_flow(tmp_path):
    page = Page(tmp_path, [RESPOND_DRAFT, mainline(*THREE, line=NEW_LINE), OUTLINE, "好"], outline_done=False)
    page.send("掉在海中央，卷末打赢区域 boss")
    calls = len(page.chat.seen)

    # B2：按钮这次直接出卷纲稿，不再问、不调回应
    saved = page.press("save")
    assert events_named(saved, "token")[0]["text"].startswith("已存下。")
    [draft] = events_named(saved, "flow_draft")
    assert draft["docs"] == [{"name": "卷纲", "text": OUTLINE}] and "preview" not in draft
    assert step_of(saved) == ("outline", 1, 2, "review")
    assert len(page.chat.seen) == calls + 1
    assert systems(page.chat)[-1] == load_prompt("plan_outline_draft")
    assert done_steps(page) == ["mainline"]

    # B4：卷纲的起草输入带着刚存下的主线
    drafted = user_of(page, -1)
    assert BEATS_SECTION in drafted and "## 选定的方向" not in drafted
    assert all(node["目标"] in drafted for node in THREE)

    # B3：存下卷纲
    finished = page.press("save")
    assert plan.read_outline(page.root, page.nid, volume=page.vol) == OUTLINE
    assert "AI 写了卷纲" in [c["summary"] for c in changes.read_changes(page.root, page.nid)]
    assert events_named(finished, "token")[-1]["text"] == "这一卷的卷纲定好了，接着聊吧。"
    assert step_of(finished)[3] == "done"
    assert page.svc.volume_flow_state(page.nid, page.vol) == "done"
    page.send("聊聊这一卷")
    assert VOLUME_CHAT in systems(page.chat)[-1]


# ---- B5：卷纲改稿 2 次、跳过 ----


@pytest.mark.volume_flow
def test_the_outline_can_be_revised_twice(tmp_path):
    page = page_with_mainline_done(tmp_path, [OUTLINE, talk_reply("revise"), REVISED, talk_reply("revise"), REVISED])
    page.send("写吧")
    first = page.send("卷末钩子再狠一点")
    [step] = events_named(first, "step")
    assert step["can_revise"] is True
    second = page.send("再短一点")
    assert len(page.chat.seen) == 5  # 每次改稿先判断一次是不是要改，再起草一次
    revisions = user_of(page, 4).split(REVISIONS_SECTION, 1)[1]
    assert "卷末钩子再狠一点" in revisions and "再短一点" in revisions
    [step] = events_named(second, "step")
    assert step["can_revise"] is False


@pytest.mark.volume_flow
def test_skipping_the_outline_leaves_it_empty_and_marks_the_step_done(tmp_path):
    page = page_with_mainline_done(tmp_path, [OUTLINE])
    page.send("写吧")
    skipped = page.press("skip_step")
    assert plan.read_outline(page.root, page.nid, volume=page.vol) == ""
    assert "outline" in done_steps(page)
    assert events_named(skipped, "token")[-1]["text"] == "卷纲这一步先跳过，接着聊吧。"
    assert page.svc.volume_flow_state(page.nid, page.vol) == "done"


# ---- B6：跳过主线也会起草卷纲 ----


@pytest.mark.volume_flow
def test_skipping_the_mainline_still_drafts_the_outline(tmp_path):
    page = Page(tmp_path, [OUTLINE], outline_done=False)
    skipped = page.press("skip_step")
    assert systems(page.chat) == [load_prompt("plan_outline_draft")]  # 主线一步不调模型，只起草一次卷纲
    assert events_named(skipped, "token")[0]["text"].startswith("这一步先跳过。")
    assert step_of(skipped) == ("outline", 1, 2, "review")
    assert done_steps(page) == ["mainline"]


# ---- B7：已定过主线的卷，第一句话开始卷纲 ----


@pytest.mark.volume_flow
def test_a_volume_with_its_mainline_done_starts_the_outline_on_the_first_message(tmp_path):
    page = page_with_mainline_done(tmp_path, [OUTLINE])
    assert page.outline()["flow_opening"] == {
        "step_id": "outline",
        "title": "卷纲",
        "index": 1,
        "total": 2,
        "phase": "question",
        "question": None,
    }
    events = page.send("卷末要留个大悬念")
    assert systems(page.chat) == [load_prompt("plan_outline_draft")]  # 只起草一次，不当改稿要求再写一遍
    idea = user_of(page, 0).split("## 作者的一句话想法\n", 1)[1].split("\n## ", 1)[0]
    assert "卷末要留个大悬念" in idea
    assert step_of(events) == ("outline", 1, 2, "review")


# ---- B8：手动开始只做没做完的步 ----


@pytest.mark.volume_flow
def test_manual_start_only_does_the_steps_left(tmp_path):
    page = page_with_mainline_done(tmp_path, [OUTLINE], opened=False)
    url = f"{page.base}/flows/start"
    started = page.client.post(url, json={"scope": page.scope})
    assert started.status_code == 200, started.text
    got = started.json()
    assert (got["task"], got["index"], len(got["tasks"]), got["kind"]) == ("outline", 1, 2, "review")

    plan.mark_volume_step_done(page.root, page.nid, page.vol, "outline")
    flow_db = novels.novel_dir(page.root, page.nid) / FLOW_DB
    before = flow_db.stat().st_mtime_ns
    again = page.client.post(url, json={"scope": page.scope})
    assert again.status_code == 400 and "都做完了" in again.text
    assert flow_db.stat().st_mtime_ns == before  # 报错在开断点库之前
