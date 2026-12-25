"""会话文件：一行一条、连成树；聊天接着靠的就是它；退回、分叉、搜索。"""

import json

import pytest
from conftest import FakeToolChat, ai_message, chat_history, chat_send, chat_session, leave_opening, volume_page
from langchain_core.messages import HumanMessage, ToolMessage
from test_chat import ASK_QUESTION, DOC, EDIT, doc_text, make, say

from novel_platform.chat import loop
from novel_platform.errors import InvalidInput
from novel_platform.storage import activity, transcript


def session_path(svc, nid, sid):
    return svc.root / nid / "会话" / f"{sid}.jsonl"


def lines(svc, nid, sid) -> list[dict]:
    return [json.loads(x) for x in session_path(svc, nid, sid).read_text(encoding="utf-8").splitlines()]


def tree(svc, nid, sid) -> list[dict]:
    """连成树的行（不含模型调用之类的记录）。"""
    return [x for x in lines(svc, nid, sid) if "uuid" in x]


def turn_ids(svc, nid, sid) -> list[str]:
    return [m.id for m in transcript.branch(svc.root, nid, sid).messages if isinstance(m, HumanMessage)]


def said(svc, nid, sid) -> list[str]:
    return [m["text"] for m in svc.chat.history(nid, sid)["messages"] if m["role"] != "event"]


def test_the_next_turn_is_built_from_the_file_and_there_is_no_chat_db(tmp_path):
    svc, nid, fake = make(tmp_path, [ai_message("回一"), ai_message("回二"), ai_message("回三")], strict=True)
    sid = chat_session(svc, nid)
    say(svc, nid, "一")
    say(svc, nid, "二")
    path = session_path(svc, nid, sid)
    path.write_text(path.read_text(encoding="utf-8").replace("回一", "手改过的回复"), encoding="utf-8")
    say(svc, nid, "三")
    assert [m.content for m in fake.seen[-1]].count("手改过的回复") == 1
    assert not (tmp_path / nid / "chat.db").exists()


def test_one_record_per_line_linked_into_a_tree(tmp_path):
    svc, nid, _ = make(tmp_path, [ai_message("", EDIT), ai_message("改好了"), ai_message("好")], strict=True)
    say(svc, nid)
    say(svc, nid, "再聊")
    found = tree(svc, nid, chat_session(svc, nid))
    assert [x["type"] for x in found] == ["user", "assistant", "tool_result", "assistant", "user", "assistant"]
    uuids = {x["uuid"] for x in found}
    assert len(uuids) == len(found) and found[0]["parentUuid"] is None
    assert all(x["parentUuid"] in uuids for x in found[1:])


def test_rewind_keeps_the_old_lines_and_restores_what_the_ai_wrote_after(tmp_path):
    svc, nid, fake = make(tmp_path, [ai_message("回一"), ai_message("", EDIT), ai_message("改好了")], strict=True)
    sid = chat_session(svc, nid)
    say(svc, nid, "第一句")
    say(svc, nid, "改总纲")
    before = lines(svc, nid, sid)
    second = turn_ids(svc, nid, sid)[1]
    assert doc_text(tmp_path, nid) == "改后的总纲"
    assert svc.chat.rewind(nid, sid, second) == []
    assert doc_text(tmp_path, nid) == "原来的总纲"
    assert said(svc, nid, sid) == ["第一句", "回一"]
    assert lines(svc, nid, sid)[: len(before)] == before and lines(svc, nid, sid)[-1]["type"] == "rewind"
    with pytest.raises(InvalidInput, match="没有这一句"):
        svc.chat.rewind(nid, sid, second)
    fake.script.append(ai_message("新的回复"))
    say(svc, nid, "换个说法")
    assert [m.content for m in fake.seen[-1] if isinstance(m, ToolMessage)] == []
    assert said(svc, nid, sid) == ["第一句", "回一", "换个说法", "新的回复"]


def test_rewind_is_refused_while_ai_work_is_running(tmp_path):
    svc, nid, _ = make(tmp_path, [ai_message("", EDIT), ai_message("改好了")])
    sid = chat_session(svc, nid)
    say(svc, nid)
    before = session_path(svc, nid, sid).read_bytes()
    with activity.working(nid), pytest.raises(InvalidInput, match="还在干活"):
        svc.chat.rewind(nid, sid, turn_ids(svc, nid, sid)[0])
    assert session_path(svc, nid, sid).read_bytes() == before and doc_text(tmp_path, nid) == "改后的总纲"


def test_fork_copies_what_came_before_and_rewinding_shared_turns_keeps_the_book(tmp_path):
    script = [ai_message("", EDIT), ai_message("改好了"), ai_message("回二"), ai_message("回三")]
    svc, nid, _ = make(tmp_path, script, strict=True)
    sid = chat_session(svc, nid)
    for text in ("改总纲", "第二句", "第三句"):
        say(svc, nid, text)
    original = session_path(svc, nid, sid).read_bytes()
    first, second, third = turn_ids(svc, nid, sid)
    made = svc.chat.fork(nid, sid, third)["id"]
    assert said(svc, nid, made) == ["改总纲", "改好了", "第二句", "回二"]
    assert lines(svc, nid, made)[0] == {**lines(svc, nid, made)[0], "type": "derived-from", "session": sid}
    assert session_path(svc, nid, sid).read_bytes() == original and doc_text(tmp_path, nid) == "改后的总纲"
    svc.chat.rewind(nid, made, first)  # 共有的句子：这个对话退得掉，书里不撤
    assert said(svc, nid, made) == [] and doc_text(tmp_path, nid) == "改后的总纲"


def test_fork_from_an_unknown_sentence_leaves_no_session_behind(tmp_path):
    svc, nid, _ = make(tmp_path, [ai_message("好")])
    sid = chat_session(svc, nid)
    say(svc, nid)
    with pytest.raises(InvalidInput):
        svc.chat.fork(nid, sid, "没有的")
    assert len(list((tmp_path / nid / "会话").iterdir())) == 1


def test_search_finds_the_sentence_and_not_what_was_rewound(tmp_path):
    svc, nid, _ = make(tmp_path, [ai_message("蓝鲸回复"), ai_message("好")])
    first = chat_session(svc, nid)
    second = chat_session(svc, nid, volume_page(svc, nid))
    say(svc, nid, "长颈鹿")
    list(svc.chat.send(nid, second, "world", "犀牛"))
    everyone = [first, second]
    [found] = transcript.search(tmp_path, nid, "蓝鲸", everyone)
    assert found == {"session_id": first, "uuid": found["uuid"], "role": "assistant", "text": "蓝鲸回复"}
    [found] = transcript.search(tmp_path, nid, "犀牛", everyone)
    assert (found["session_id"], found["role"], found["uuid"]) == (second, "user", turn_ids(svc, nid, second)[0])
    svc.chat.rewind(nid, first, turn_ids(svc, nid, first)[0])
    assert transcript.search(tmp_path, nid, "长颈鹿", everyone) == []


def test_long_texts_are_stored_once_by_their_digest(tmp_path):
    svc, nid, _ = make(tmp_path, [ai_message("回一"), ai_message("回二")])
    say(svc, nid, "一")
    say(svc, nid, "二")
    found = lines(svc, nid, chat_session(svc, nid))
    blobs = [x["sha256"] for x in found if x["type"] == "blob"]
    first, second = [x for x in found if x["type"] == "request"]
    assert len(blobs) == len(set(blobs))
    assert first["system"] == second["system"] and first["messages"][0] == second["messages"][0]
    assert set(first["messages"] + second["messages"] + [first["system"], first["tools"]]) == set(blobs)


def test_a_waiting_card_is_an_ask_user_call_without_a_result(tmp_path):
    svc, nid, _ = make(tmp_path, [ai_message("", ASK_QUESTION)])
    say(svc, nid, scope=volume_page(svc, nid))
    sid = chat_session(svc, nid, volume_page(svc, nid))
    assert [x["type"] for x in tree(svc, nid, sid)] == ["user", "assistant"]
    assert chat_history(svc, nid, volume_page(svc, nid))["pending"]["interrupt_id"] == tree(svc, nid, sid)[1]["uuid"]


@pytest.mark.parametrize("call, told", [(("read_content", {}), "参数不合格"), (("没有的工具", {}), "没有这个工具")])
def test_a_bad_tool_call_is_told_to_the_model(tmp_path, call, told):
    svc, nid, fake = make(tmp_path, [ai_message("", call), ai_message("好")], strict=True)
    leave_opening(svc, nid)
    assert [e["event"] for e in chat_send(svc, nid, "world", "读")][-1] == "done"
    [result] = [m for m in fake.seen[-1] if isinstance(m, ToolMessage)]
    assert told in result.content


def test_the_model_is_called_only_so_many_times(tmp_path, monkeypatch):
    monkeypatch.setattr(loop, "MAX_MODEL_CALLS", 2)
    read = ("read_content", {"ref": DOC})
    svc, nid, fake = make(tmp_path, [ai_message("", read)] * 3)
    assert "上限" in say(svc, nid)[-1]["data"]["message"]
    assert isinstance(fake, FakeToolChat) and len(fake.seen) == 2


def _damage(path, index, change):
    """把文件第 index 行换成 change(这一行)。"""
    rows = path.read_text(encoding="utf-8").splitlines()
    rows[index] = change(rows[index])
    path.write_text("\n".join(rows) + "\n", encoding="utf-8", newline="\n")


def _without(key):
    return lambda row: json.dumps({k: v for k, v in json.loads(row).items() if k != key}, ensure_ascii=False)


def _cut(row):
    return row[: len(row) // 2]


def _talk(tmp_path, count):
    """说 count 句，返回 (svc, nid, sid, 文件, 树上各行在文件里的行号)。"""
    svc, nid, _ = make(tmp_path, [ai_message(f"回{n}") for n in range(1, count + 2)])
    sid = chat_session(svc, nid)
    for n in range(1, count + 1):
        say(svc, nid, f"句{n}")
    path = session_path(svc, nid, sid)
    at = [i for i, x in enumerate(lines(svc, nid, sid)) if "uuid" in x]
    return svc, nid, sid, path, at


@pytest.mark.parametrize(
    "change",
    [_without("uuid"), _cut, _without("message"), lambda row: row.replace('"chat"', '"gone"')],
    ids=["no-uuid", "cut", "no-message", "no-chat"],
)
def test_a_damaged_line_is_skipped_and_reported(tmp_path, change):
    svc, nid, sid, path, at = _talk(tmp_path, 3)
    _damage(path, at[2], change)  # 第二句
    assert said(svc, nid, sid) == ["句1", "回1", "回2", "句3", "回3"]
    assert svc.chat.history(nid, sid)["unreadable_lines"] == 1
    assert [h["text"] for h in transcript.search(tmp_path, nid, "回", [sid])] == ["回1", "回2", "回3"]


def test_an_undamaged_session_reports_nothing(tmp_path):
    svc, nid, sid, _, _ = _talk(tmp_path, 1)
    assert "unreadable_lines" not in svc.chat.history(nid, sid)


def test_damage_does_not_bring_back_what_was_rewound(tmp_path):
    svc, nid, sid, path, at = _talk(tmp_path, 2)
    svc.chat.rewind(nid, sid, turn_ids(svc, nid, sid)[1])
    _damage(path, at[1], _cut)  # 回1：退回行指着它
    assert said(svc, nid, sid) == ["句1"]


def test_a_half_written_last_line_does_not_swallow_the_next_one(tmp_path):
    svc, nid, sid, path, _ = _talk(tmp_path, 1)
    with open(path, "a", encoding="utf-8") as f:
        f.write('{"type": "assist')
    say(svc, nid, "句2")
    assert said(svc, nid, sid) == ["句1", "回1", "句2", "回2"]


def test_an_answer_whose_call_is_unreadable_is_not_sent_to_the_model(tmp_path):
    svc, nid, fake = make(tmp_path, [ai_message("", EDIT), ai_message("改好了"), ai_message("好")], strict=True)
    sid = chat_session(svc, nid)
    say(svc, nid, "改总纲")
    at = next(i for i, x in enumerate(lines(svc, nid, sid)) if x.get("type") == "assistant")
    _damage(session_path(svc, nid, sid), at, _cut)
    say(svc, nid, "再聊")
    assert [m for m in fake.seen[-1] if isinstance(m, ToolMessage)] == []
