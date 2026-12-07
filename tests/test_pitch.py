"""卖点候选（suggest_pitches）和选定后写回大纲（apply_pitch）。模型是假的。"""

import json

import pytest
from conftest import write_skill
from fastapi.testclient import TestClient
from test_book_names import BOOK_GUIDE, OUTLINE_TEXT, book  # noqa: F401  book() 用大纲当主文件的小指导文件

from novel_platform.app import create_app
from novel_platform.errors import AgentOutputError
from novel_platform.llm import book_names, pitch
from novel_platform.llm.parsing import parse_pitches
from novel_platform.storage import changes, docs, novels, state


def pitch_item(n=1, **override):
    return {"point": f"卖点{n}", "positioning": f"定位{n}", "ask": f"追问{n}", **override}


def reply(items=None):
    return json.dumps({"pitches": items or [pitch_item(1), pitch_item(2), pitch_item(3)]}, ensure_ascii=False)


GOOD = reply()
OUTLINE_WITH_LINES = f"# 大纲\n预计篇幅：200 万字\n{pitch.PITCH_LINE}旧卖点\n{pitch.POSITIONING_LINE}旧定位\n主线：待定"


# ---- 解析 ----


def test_parse_accepts_three_pitches():
    assert parse_pitches(GOOD) == [pitch_item(1), pitch_item(2), pitch_item(3)]


@pytest.mark.parametrize(
    "bad",
    [
        reply([pitch_item(1), pitch_item(2)]),
        reply([pitch_item(1), pitch_item(2), pitch_item(2)]),
        reply([pitch_item(1), pitch_item(2), pitch_item(3, point="长" * 41)]),
        reply([pitch_item(1), pitch_item(2), pitch_item(3, positioning="长" * 31)]),
        reply([pitch_item(1), pitch_item(2), pitch_item(3, ask="")]),
        '{"pitches": "不是列表"}',
        "没有 JSON",
    ],
)
def test_parse_rejects_bad_replies(bad):
    with pytest.raises(AgentOutputError):
        parse_pitches(bad)


def test_the_fixed_line_prefixes_match_the_outline_spec_in_the_real_guide():
    from test_service_flow import REAL_GUIDE

    spec = next(d["spec"] for d in REAL_GUIDE["docs"] if d["name"] == "大纲")
    assert pitch.PITCH_LINE == "卖点一句话：" and pitch.POSITIONING_LINE == "核心定位："
    assert pitch.PITCH_LINE in spec and pitch.POSITIONING_LINE in spec


# ---- 写回大纲的两行 ----


def test_replace_lines_replaces_both_lines_in_place():
    out = pitch.replace_lines(OUTLINE_WITH_LINES, " 新卖点 ", "新定位")
    assert out == f"# 大纲\n预计篇幅：200 万字\n{pitch.PITCH_LINE}新卖点\n{pitch.POSITIONING_LINE}新定位\n主线：待定"


def test_replace_lines_appends_the_missing_ones_at_the_end():
    out = pitch.replace_lines("# 大纲\n主线：待定", "新卖点", "新定位")
    assert out == f"# 大纲\n主线：待定\n\n{pitch.PITCH_LINE}新卖点\n{pitch.POSITIONING_LINE}新定位"
    only_point = pitch.replace_lines(f"主线：待定\n{pitch.POSITIONING_LINE}旧定位", "新卖点", "新定位")
    assert only_point == f"主线：待定\n{pitch.POSITIONING_LINE}新定位\n\n{pitch.PITCH_LINE}新卖点"


# ---- suggest_pitches ----


def test_no_outline_content_returns_empty_without_calling_the_model(tmp_path):
    svc, nid, fake = book(tmp_path, [GOOD], text="")
    assert svc.suggest_pitches(nid) == []
    assert fake.calls == []


def test_other_docs_without_an_outline_do_not_count(tmp_path):
    svc, nid, fake = book(tmp_path, [GOOD], text="")
    docs.write_doc(tmp_path, nid, docs.find_by_name(tmp_path, nid, "主角卡", svc.categories)["id"], "# 主角卡\n罗兰")
    assert svc.suggest_pitches(nid) == [] and fake.calls == []


def test_good_reply_is_returned_and_input_carries_the_outline(tmp_path):
    svc, nid, fake = book(tmp_path, [GOOD])
    assert svc.suggest_pitches(nid) == [pitch_item(1), pitch_item(2), pitch_item(3)]
    system, user = fake.calls[0]
    assert "卖点" in system and "第九道封印" in user and "### 大纲" in user


def test_bad_first_reply_is_retried_once(tmp_path):
    svc, nid, fake = book(tmp_path, ["不是 JSON", GOOD])
    assert len(svc.suggest_pitches(nid)) == 3 and len(fake.calls) == 2


@pytest.mark.parametrize("responses", [["坏", "还是坏"], []])
def test_failures_degrade_to_empty(tmp_path, responses):
    svc, nid, _ = book(tmp_path, responses)
    assert svc.suggest_pitches(nid) == []


def test_input_includes_the_named_skill_directly_without_a_pick_call(tmp_path, monkeypatch):
    monkeypatch.setenv("SKILLS_DIR", str(tmp_path / "lib"))
    write_skill(tmp_path / "lib", "书名推几个方向挑", cell="09_推演与节拍表", 层="全书", 正文="从三个角度推")
    write_skill(tmp_path / "lib", "别的技巧", 层="全书", 正文="别的正文")
    svc, nid, fake = book(tmp_path / "b", [GOOD])
    svc.suggest_pitches(nid)
    assert len(fake.calls) == 1  # 没有选条目的调用
    user = fake.calls[0][1]
    assert "## 可用的写作技巧" in user and "从三个角度推" in user and "别的正文" not in user


def test_book_names_input_also_includes_the_named_skill(tmp_path, monkeypatch):
    monkeypatch.setenv("SKILLS_DIR", str(tmp_path / "lib"))
    write_skill(tmp_path / "lib", "书名推几个方向挑", cell="09_推演与节拍表", 层="全书", 正文="从三个角度推")
    svc, nid, fake = book(
        tmp_path / "b", [json.dumps({"names": ["我在末世开商店", "第九道封印", "天命之外的人"]}, ensure_ascii=False)]
    )
    assert len(svc.suggest_book_names(nid)) == 3
    assert len(fake.calls) == 1 and "从三个角度推" in fake.calls[0][1]
    assert book_names.MAIN_DOC == "大纲"


# ---- apply_pitch ----


def outline_text(svc, nid):
    return docs.find_by_name(svc.root, nid, "大纲", svc.categories)["text"]


def test_apply_pitch_replaces_the_two_lines_renames_the_book_and_is_undoable(tmp_path):
    svc, nid, _ = book(tmp_path, [], text=OUTLINE_WITH_LINES)
    got = svc.apply_pitch(nid, "新卖点", "新定位", "我在末世开商店")
    assert got["title"] == "我在末世开商店" and novels.get_meta(tmp_path, nid)["title"] == "我在末世开商店"
    assert f"{pitch.PITCH_LINE}新卖点" in outline_text(svc, nid) and "旧卖点" not in outline_text(svc, nid)
    changes.undo_change(tmp_path, nid, got["change_id"], svc.categories)
    assert f"{pitch.PITCH_LINE}旧卖点" in outline_text(svc, nid)


def test_apply_pitch_without_a_title_keeps_the_name_and_appends_missing_lines(tmp_path):
    svc, nid, _ = book(tmp_path, [], text=OUTLINE_TEXT)
    novels.rename(tmp_path, nid, "旧名字")
    got = svc.apply_pitch(nid, "新卖点", "新定位", "  ")
    assert got["title"] == "旧名字"
    text = outline_text(svc, nid)
    assert text.endswith(f"{pitch.PITCH_LINE}新卖点\n{pitch.POSITIONING_LINE}新定位") and "第九道封印" in text


# ---- 接口 ----


def client_for(tmp_path, responses, **kwargs):
    svc, nid, fake = book(tmp_path, responses, **kwargs)
    return TestClient(create_app(svc)), nid, fake, svc


def test_api_pitches_returns_the_candidates(tmp_path):
    client, nid, _, _ = client_for(tmp_path, [GOOD])
    r = client.post(f"/api/novels/{nid}/pitches")
    assert r.status_code == 200 and r.json() == {"pitches": [pitch_item(1), pitch_item(2), pitch_item(3)]}


def test_api_pitches_is_empty_and_silent_when_the_outline_is_empty(tmp_path):
    client, nid, fake, _ = client_for(tmp_path, [GOOD], text="")
    assert client.post(f"/api/novels/{nid}/pitches").json() == {"pitches": []}
    assert fake.calls == []


def test_api_pitch_apply_writes_renames_and_returns_a_change_id(tmp_path):
    client, nid, _, svc = client_for(tmp_path, [], text=OUTLINE_WITH_LINES)
    r = client.post(
        f"/api/novels/{nid}/pitch-apply", json={"point": "新卖点", "positioning": "新定位", "title": "新书名"}
    )
    assert r.status_code == 200 and r.json()["title"] == "新书名" and r.json()["change_id"]
    assert client.get(f"/api/novels/{nid}").json()["title"] == "新书名"
    assert f"{pitch.PITCH_LINE}新卖点" in outline_text(svc, nid)
    assert client.post(f"/api/novels/{nid}/undo/{r.json()['change_id']}").status_code == 200
    assert f"{pitch.PITCH_LINE}旧卖点" in outline_text(svc, nid)


@pytest.mark.parametrize("body", [{"point": "", "positioning": "定位"}, {"point": " ", "positioning": ""}, {}])
def test_api_pitch_apply_rejects_blank_fields(tmp_path, body):
    client, nid, _, _ = client_for(tmp_path, [], text=OUTLINE_WITH_LINES)
    assert client.post(f"/api/novels/{nid}/pitch-apply", json=body).status_code == 422


def test_replace_lines_with_empty_positioning_keeps_the_old_line():
    out = pitch.replace_lines(OUTLINE_WITH_LINES, "新卖点", " ")
    assert f"{pitch.PITCH_LINE}新卖点" in out
    assert f"{pitch.POSITIONING_LINE}旧定位" in out
    assert pitch.replace_lines("# 大纲", "新卖点", "") == f"# 大纲\n\n{pitch.PITCH_LINE}新卖点"  # 缺的定位行也不追加


def test_api_pitch_apply_accepts_an_empty_positioning_and_leaves_that_line(tmp_path):
    client, nid, _, svc = client_for(tmp_path, [], text=OUTLINE_WITH_LINES)
    r = client.post(f"/api/novels/{nid}/pitch-apply", json={"point": "新卖点", "positioning": ""})
    assert r.status_code == 200
    text = outline_text(svc, nid)
    assert f"{pitch.PITCH_LINE}新卖点" in text and f"{pitch.POSITIONING_LINE}旧定位" in text


@pytest.mark.parametrize(
    "body",
    [
        {"point": "甲\n乙", "positioning": "定位"},
        {"point": "卖点", "positioning": "定\r位"},
        {"point": "卖点", "positioning": "定位", "title": "书\n名"},
        {"point": "字" * 201, "positioning": "定位"},
        {"point": "卖点", "positioning": "字" * 201},
        {"point": "卖点", "positioning": "定位", "title": "字" * 61},
    ],
)
def test_api_pitch_apply_rejects_multiline_and_too_long_fields(tmp_path, body):
    client, nid, _, _ = client_for(tmp_path, [], text=OUTLINE_WITH_LINES)
    assert client.post(f"/api/novels/{nid}/pitch-apply", json=body).status_code == 422


def test_api_pitch_apply_accepts_the_limit_lengths(tmp_path):
    client, nid, _, _ = client_for(tmp_path, [], text=OUTLINE_WITH_LINES)
    body = {"point": "字" * 200, "positioning": "字" * 200, "title": "字" * 60}
    assert client.post(f"/api/novels/{nid}/pitch-apply", json=body).status_code == 200


def test_api_missing_and_invalid_novel(tmp_path):
    client, *_ = client_for(tmp_path, [])
    assert client.post(f"/api/novels/{'0' * 32}/pitches").status_code == 404
    assert client.post("/api/novels/NOT-VALID/pitches").status_code == 400
    body = {"point": "卖点", "positioning": "定位"}
    assert client.post(f"/api/novels/{'0' * 32}/pitch-apply", json=body).status_code == 404


# ---- 还欠着哪一步挑选（pitch_step）：离开页面后靠它找回候选卡 ----


def pitch_step(client, nid):
    return client.get(f"/api/novels/{nid}/pitch-step").json()["step"]


def test_pitch_step_walks_from_point_to_title_to_nothing(tmp_path):
    client, nid, _, svc = client_for(tmp_path, [], text=OUTLINE_WITH_LINES)
    assert pitch_step(client, nid) == ""  # 没走过第 1 站的书不欠
    state.set_pitch_step(svc.root, nid, "point")
    client.post(f"/api/novels/{nid}/pitch-apply", json={"point": "新卖点", "positioning": ""})
    assert pitch_step(client, nid) == "title"
    assert f"{pitch.PITCH_LINE}新卖点" in outline_text(svc, nid)  # 只挑了卖点也已经写进大纲
    assert client.put(f"/api/novels/{nid}", json={"title": "新书名"}).status_code == 200
    assert pitch_step(client, nid) == ""


def test_pitch_apply_with_a_title_leaves_nothing_owed(tmp_path):
    client, nid, _, svc = client_for(tmp_path, [], text=OUTLINE_WITH_LINES)
    state.set_pitch_step(svc.root, nid, "point")
    client.post(f"/api/novels/{nid}/pitch-apply", json={"point": "新卖点", "positioning": "", "title": "新书名"})
    assert pitch_step(client, nid) == ""


def test_pitch_skip_drops_only_the_current_step(tmp_path):
    client, nid, _, svc = client_for(tmp_path, [], text=OUTLINE_WITH_LINES)
    client.put(f"/api/novels/{nid}", json={"title": ""})
    state.set_pitch_step(svc.root, nid, "point")
    assert client.post(f"/api/novels/{nid}/pitch-skip").status_code == 200
    assert pitch_step(client, nid) == "title"  # 跳过卖点，书名还要问
    client.post(f"/api/novels/{nid}/pitch-skip")
    assert pitch_step(client, nid) == ""


def test_pitch_skip_on_a_named_book_leaves_nothing_owed(tmp_path):
    client, nid, _, svc = client_for(tmp_path, [], text=OUTLINE_WITH_LINES)
    client.put(f"/api/novels/{nid}", json={"title": "有名字了"})
    state.set_pitch_step(svc.root, nid, "point")
    client.post(f"/api/novels/{nid}/pitch-skip")
    assert pitch_step(client, nid) == ""


@pytest.mark.parametrize("skip", [False, True])
def test_a_titled_book_is_not_asked_for_a_name_after_the_pitch_step(tmp_path, skip):
    client, nid, _, svc = client_for(tmp_path, [], text=OUTLINE_WITH_LINES)
    for title, next_step in (("已有书名", ""), ("", "title")):
        novels.rename(tmp_path, nid, title)
        state.set_pitch_step(tmp_path, nid, "point")
        if skip:
            assert client.post(f"/api/novels/{nid}/pitch-skip").status_code == 200
        else:
            svc.apply_pitch(nid, "新卖点", "", "")
        assert state.pitch_step(tmp_path, nid) == next_step
