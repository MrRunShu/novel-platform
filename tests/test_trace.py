"""记录什么记进哪个文件。聊天对话记在会话文件里，它让 AI 干的活放在 轨迹/<对话id>/ 下，页面按钮发起、认不出对话的活在
轨迹/页面任务/ 下，一次活一个文件。"""

import json
from datetime import datetime
from pathlib import Path

import builders
import pytest
from conftest import (
    FakeToolChat,
    ai_message,
    chat_send,
    chat_session,
    fake_id,
    session_rows,
)
from fake_models import FakeModels
from fake_story import filled
from fastapi.testclient import TestClient
from test_chat import EDIT, make, say
from test_chat_control import gated, wait_until
from test_write_chapter import CHAPTER, UPDATE, _run, _setup_fake

from novel_platform.app import create_app
from novel_platform.errors import LLMError
from novel_platform.llm.client import ask, call_failed, load_prompt
from novel_platform.llm.models import Task
from novel_platform.service import Service
from novel_platform.storage import chapterstore, novels, requests, stage_end, state, transcript


def folder(root, nid):
    return root / nid / "轨迹"


def files(root, nid):
    """轨迹/ 下的全部文件（相对路径，按建立先后：同一秒里的按名字）。"""
    return sorted(p.relative_to(folder(root, nid)).as_posix() for p in folder(root, nid).rglob("*.jsonl"))


def all_rows(root, nid, file):
    return [json.loads(x) for x in (folder(root, nid) / file).read_text(encoding="utf-8").splitlines()]


def rows(root, nid, file):
    """一个轨迹文件里除长文字（blob）以外的行。"""
    return [x for x in all_rows(root, nid, file) if x["kind"] != "blob"]


def session_file(root, nid, sid):
    return root / nid / "会话" / f"{sid}.jsonl"


def kinds(lines):
    return [x["kind"] for x in lines]


def what_of(file):
    """文件名里时间后面的"做什么"。"""
    return file.rsplit("/", 1)[-1].removesuffix(".jsonl").split("_", 1)[1]


def test_a_chat_turn_goes_into_the_sessions_own_file(tmp_path):
    svc, nid, _ = make(tmp_path, [ai_message("我改。", EDIT), ai_message("好了")], tokens=(7, 3))
    say(svc, nid, "改总纲")
    sid = chat_session(svc, nid, "lines")
    assert files(tmp_path, nid) == []
    first, tool, second = session_rows(tmp_path, nid, sid)
    assert kinds([first, tool, second]) == ["request", "tool", "request"]
    assert first["session"] == sid and first["role"] == "chat_system"
    assert first["block"] == "聊天" and first["tokens_in"] == 7 and first["time"]
    assert first["tool_calls"][0]["name"] == "edit_content" and first["reply"] == "我改。"
    assert tool["tool"] == "edit_content" and "已改" in tool["result"] and tool["args"]["new_text"] == "改后的总纲"
    sent = requests.detail(tmp_path, nid, first["id"])
    assert sent["system"] == load_prompt("chat_system") and "改总纲" in sent["messages"][0]["content"]
    assert [m["type"] for m in requests.detail(tmp_path, nid, second["id"])["messages"]] == ["human", "ai", "tool"]


class Filling(FakeToolChat):
    """聊天照脚本回；它在后台让人写卷纲时，另外答。"""

    def _next(self, messages):
        if messages[0].content == load_prompt("volume_fill"):
            return ai_message(json.dumps(filled(messages[-1].content), ensure_ascii=False))
        return super()._next(messages)


def fill_from_chat(svc, nid, *more) -> str:
    """作者在卷纲页说补齐卷纲，等后台写完；返回在哪一页。"""
    call = ("save_volume", {"cells": {}, "summary": "补卷纲", "fill": True})
    model = Filling(script=[ai_message("", call), ai_message("开始了"), *more])
    svc.models = FakeModels(lambda: model)
    scope = f"volume:{builders.volume(svc.root, nid)}"
    list(chat_send(svc, nid, scope, "补齐卷纲"))
    builders.finish_jobs(svc, nid)
    return scope


def test_work_started_from_chat_gets_its_own_file_under_the_session(tmp_path):
    svc, nid, _ = make(tmp_path, [])
    sid = chat_session(svc, nid, fill_from_chat(svc, nid))
    [task] = files(tmp_path, nid)
    assert task.startswith(f"{sid}/") and what_of(task) == "写卷纲"
    said = session_rows(tmp_path, nid, sid)
    assert sorted(kinds(said)) == ["record", "request", "request", "subtask", "tool"]  # record 是做完的交代
    assert next(x for x in said if x["kind"] == "subtask")["file"] == task
    head, call = rows(tmp_path, nid, task)
    assert head["kind"] == "task" and head["from_session"] == sid and head["what"] == "写卷纲"
    assert call["kind"] == "request" and call["role"] == "volume_fill" and call["session"] == sid


def test_writing_a_chapter_from_the_page_puts_all_its_calls_in_one_file(tmp_path):
    svc, fake, nid = _setup_fake(tmp_path, CHAPTER, UPDATE, planned=1)
    builders.do(tmp_path, nid, stage_end.end_card, fake_id("abc"))  # 他说这张卡写到这里结束
    _run(svc, nid)
    [file, whole, last] = sorted(files(tmp_path, nid), key=lambda x: ("写审看".index(what_of(x)[0]), x))
    assert what_of(last).startswith("看第 1 章")  # 审完认一遍有没有书里没有的
    assert file.startswith("页面任务/") and (what_of(file), what_of(whole)) == ("写_第1章", "审核_第1章")
    head, *calls = rows(tmp_path, nid, file)
    assert head["kind"] == "task" and "from_session" not in head
    assert len(calls) == 4 and set(kinds(calls)) == {"request"}
    assert [c["role"] for c in calls] == ["chapter_think", "chapter_write", "chapter_check", "chapter_update"]

    fake.refill(CHAPTER, UPDATE)  # 重写是另一次活
    [chapter] = chapterstore.read_card_chapters(tmp_path, nid, fake_id("abc"))
    _run(svc, nid, mode="rewrite", chapter_id=chapter["id"])
    ours = [x for x in map(what_of, files(tmp_path, nid)) if not x.startswith("看")]
    assert sorted(ours) == ["写_第1章", "审核_第1章", "重写_第1章"]


def test_stop_is_recorded(tmp_path):
    svc, nid, fake = gated(tmp_path, [ai_message("说到一半就停")])
    sid = chat_session(svc, nid, "lines")
    events = chat_send(svc, nid, "lines", "嗨")
    next(events)
    svc.chat.stop(nid, sid)
    fake.gate.set()
    list(events)
    assert next(x for x in session_rows(tmp_path, nid, sid) if x["kind"] == "stop")["session"] == sid


def test_failed_calls_are_recorded_with_role_and_error(tmp_path):
    svc, nid, _ = make(tmp_path, [ai_message("书名")])
    model = svc.model_for(nid, Task.CHAT, "聊天起名")
    ask(model, "chat_title", "第一句话", str, block="聊天起名")
    with pytest.raises(Exception):
        ask(model, "chat_title", "第二句话", str, block="聊天起名")
    [file] = files(tmp_path, nid)
    _, good, bad = rows(tmp_path, nid, file)
    assert good["role"] == "chat_title" and good["block"] == "聊天起名"
    assert requests.detail(tmp_path, nid, good["id"])["messages"] == [{"type": "human", "content": "第一句话"}]
    assert "预设响应已用完" in bad["error"] and "session" not in good


def test_illegal_characters_are_dropped_and_same_names_get_a_number(tmp_path, monkeypatch):
    svc, nid, _ = make(tmp_path, [])

    class Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 1, 2, 3, 4, 5)

    monkeypatch.setattr(state, "datetime", Frozen)
    made = [state.new_task_trace_file(tmp_path, nid, "", '规划卡_a<b>:"/\\|?*\n结尾. ') for _ in range(3)]
    base = "页面任务/20260102-030405_规划卡_ab结尾"
    assert made == [f"{base}.jsonl", f"{base}_2.jsonl", f"{base}_3.jsonl"]


def test_trace_can_be_turned_off_rotates_and_never_breaks_the_chat(tmp_path, monkeypatch):
    svc, nid, _ = make(tmp_path, [])
    monkeypatch.setenv("NOVEL_TRACE", "0")
    scope = fill_from_chat(svc, nid, ai_message("二"))
    # 发给模型什么一直记（页面要看），只给排查的不记
    said = session_rows(tmp_path, nid, chat_session(svc, nid, scope))
    assert sorted(kinds(said)) == ["record", "request", "request", "subtask", "tool"]  # record 是做完的交代
    [task] = files(tmp_path, nid)
    assert kinds(rows(tmp_path, nid, task)) == ["task", "request"]
    monkeypatch.delenv("NOVEL_TRACE")

    monkeypatch.setattr(state, "TRACE_MAX_BYTES", 10)
    state.append_trace(tmp_path, nid, "页面任务/a.jsonl", {"kind": "一"})
    state.append_trace(tmp_path, nid, "页面任务/a.jsonl", {"kind": "二"})
    assert (folder(tmp_path, nid) / "页面任务" / "a.1.jsonl").is_file()
    assert kinds(state.read_trace(tmp_path, nid, "页面任务/a.jsonl")) == ["一", "二"]

    def boom(*args):
        raise OSError("盘满了")

    monkeypatch.setattr(state, "append_trace", boom)
    monkeypatch.setattr(transcript, "note", boom)
    fresh = Service(tmp_path, FakeModels(lambda: FakeToolChat(script=[ai_message("照常")])))
    assert [e["event"] for e in say(fresh, nid)][-1] == "done"


def test_deleting_a_session_keeps_its_trace(tmp_path):
    svc, nid, _ = make(tmp_path, [ai_message("好")])
    say(svc, nid)
    sid = chat_session(svc, nid, "lines")
    svc.delete_chat_session(nid, sid)
    assert session_file(tmp_path, nid, sid).is_file()


def test_naming_a_chat_is_recorded_in_that_chats_folder(tmp_path):
    svc, nid, _ = make(tmp_path, [ai_message("在的"), ai_message("改总纲")])
    sid = svc.chat.create_session(nid, started_on="lines")["id"]
    list(svc.chat.send(nid, sid, "lines", "帮我改总纲"))
    wait_until(lambda: any("聊天起名" in f and len(rows(tmp_path, nid, f)) == 2 for f in files(tmp_path, nid)))
    [named] = [f for f in files(tmp_path, nid) if "聊天起名" in f]
    assert named.startswith(f"{sid}/")
    wait_until(lambda: any(x["kind"] == "subtask" and x["file"] == named for x in session_rows(tmp_path, nid, sid)))


@pytest.mark.parametrize(
    "key",
    ["sk-proj-abcDEF1234567890", "AIzaSyD-abcdefghijklmnop_1234", "sk-ab12****wxyz", "****wxyz"],
)
def test_key_like_strings_are_hidden_from_error_text(tmp_path, key):
    exc = RuntimeError(f"密钥{key}无效 risk-assessment-pipeline")
    shown = str(call_failed(exc))
    assert key not in shown and "密钥已隐藏" in shown and "无效 risk-assessment-pipeline" in shown

    class Broken(FakeToolChat):
        def _next(self, messages):
            raise exc

    svc = Service(tmp_path, FakeModels(lambda: Broken(script=[])))
    nid = builders.book(svc.root, "书")
    with pytest.raises(LLMError):
        ask(svc.model_for(nid, Task.CHAT, "聊天起名"), "chat_title", "第一句话", str, block="聊天起名")
    [file] = files(tmp_path, nid)
    text = (folder(tmp_path, nid) / file).read_text(encoding="utf-8")
    assert key not in text and "密钥已隐藏" in text


# ---- 页面操作 ----


def _client(tmp_path, replies=()):
    svc, nid, _ = make(tmp_path, list(replies))
    return svc, nid, TestClient(create_app(svc), raise_server_exceptions=False)


def test_page_actions_go_into_the_chat_named_by_the_header(tmp_path):
    svc, nid, client = _client(tmp_path)
    sid = chat_session(svc, nid, "lines")
    head = {"X-Chat-Session": sid}
    assert client.put(f"/api/novels/{nid}", json={"title": "改过的名字"}, headers=head).status_code == 200
    assert client.get(f"/api/novels/{nid}", headers=head).status_code == 200  # 读请求不记
    failed = client.post(f"/api/novels/{nid}/changes/nothing/undo?x=1", headers=head)
    assert failed.status_code >= 400

    assert files(tmp_path, nid) == []
    renamed, undone = session_rows(tmp_path, nid, sid)
    assert kinds([renamed, undone]) == ["page", "page"]
    assert renamed["method"] == "PUT" and renamed["path"] == f"/api/novels/{nid}"
    assert json.loads(renamed["body"]) == {"title": "改过的名字"}
    assert renamed["status"] == 200 and "error" not in renamed and renamed["time"]
    assert undone["path"] == f"/api/novels/{nid}/changes/nothing/undo?x=1" and undone["status"] == failed.status_code
    assert json.loads(undone["error"]) == failed.json()


@pytest.mark.parametrize("header", [None, "", "../../outside", "ABCDEFGHIJKL", "abc", "abcdefghjkmn"])
def test_actions_without_a_legal_session_go_into_the_page_file(tmp_path, header):
    _, nid, client = _client(tmp_path)
    head = {} if header is None else {"X-Chat-Session": header}
    client.put(f"/api/novels/{nid}", json={"title": "新名"}, headers=head)
    assert files(tmp_path, nid) == ["页面操作.jsonl"]
    [row] = rows(tmp_path, nid, "页面操作.jsonl")
    assert row["kind"] == "action" and "session" not in row
    assert not list(tmp_path.rglob("outside*"))


def test_action_bodies_are_clipped_and_keys_hidden(tmp_path):
    _, nid, client = _client(tmp_path)
    client.put(f"/api/novels/{nid}", json={"title": "sk-proj-abcDEF1234567890" + "长" * 30000})
    [row] = rows(tmp_path, nid, "页面操作.jsonl")
    assert "sk-proj" not in row["body"] and "密钥已隐藏" in row["body"]
    assert "已截断" in row["body"] and len(row["body"]) < 20100


def test_automatic_requests_and_missing_books_leave_nothing(tmp_path, monkeypatch):
    _, nid, client = _client(tmp_path)
    assert client.post(f"/api/novels/{nid}/opened").status_code == 200
    gone = "0" * 32
    assert client.put(f"/api/novels/{gone}", json={"title": "x"}).status_code == 404
    assert not (tmp_path / gone).exists()
    monkeypatch.setenv("NOVEL_TRACE", "0")
    client.put(f"/api/novels/{nid}", json={"title": "x"})
    assert not folder(tmp_path, nid).exists()


def test_a_failing_action_log_does_not_break_the_request(tmp_path, monkeypatch):
    _, nid, client = _client(tmp_path)

    def boom(*args):
        raise OSError("盘满了")

    monkeypatch.setattr(state, "append_trace", boom)
    assert client.put(f"/api/novels/{nid}", json={"title": "x"}).status_code == 200


def test_a_streamed_reply_still_streams_and_its_request_is_recorded(tmp_path):
    svc, nid, client = _client(tmp_path, [ai_message("流式回复的内容很长很长")])
    sid = chat_session(svc, nid, "lines")
    res = client.post(
        f"/api/novels/{nid}/chat/{sid}", json={"page_scope": "lines", "text": "你好"}, headers={"X-Chat-Session": sid}
    )
    assert res.status_code == 200 and res.text.count("event: token") > 1 and "event: done" in res.text
    first, second = session_rows(tmp_path, nid, sid)
    assert kinds([first, second]) == ["page", "request"] and json.loads(first["body"])["text"] == "你好"


# ---- 删书归档 ----


@pytest.mark.parametrize("title, shown", [('怪/谈:手*册?"', "怪_谈_手_册__"), ("", "未命名"), ("长" * 200, "长" * 40)])
def test_deleting_a_book_keeps_its_traces_in_the_archive(tmp_path, title, shown):
    svc, nid, client = _client(tmp_path, [ai_message("好")])
    say(svc, nid)
    sid = chat_session(svc, nid, "lines")
    with novels.session(tmp_path, nid) as s:
        novels.rename(s, title)
    assert client.delete(f"/api/novels/{nid}", headers={"X-Chat-Session": sid}).status_code == 200
    assert not (tmp_path / nid).exists()
    archived = tmp_path / "轨迹归档" / f"{shown}_{nid}"
    assert (archived / "会话" / f"{sid}.jsonl").read_text(encoding="utf-8").count('"type": "request"') == 1
    assert client.get("/api/novels").json() == []


def test_a_failing_archive_does_not_stop_the_delete(tmp_path):
    svc, nid, _ = make(tmp_path, [ai_message("好")])
    say(svc, nid)
    (tmp_path / "轨迹归档").write_text("占着名字", encoding="utf-8")  # 归档目录建不出来
    svc.delete_novel(nid)
    assert not (tmp_path / nid).exists() and novels.list_all(tmp_path) == []
    kept = list(tmp_path.rglob("*.jsonl"))  # 记录留在待删目录里
    assert [f.parent.name for f in kept] == ["会话"]
    assert kept[0].parent.parent.name.startswith(".deleting-")


def test_a_failed_delete_leaves_the_book_and_its_traces_alone(tmp_path, monkeypatch):
    svc, nid, _ = make(tmp_path, [ai_message("好")])
    say(svc, nid)

    def locked(*args):
        raise PermissionError("文件被占用")

    monkeypatch.setattr(Path, "rename", locked)
    with pytest.raises(PermissionError):
        svc.delete_novel(nid)
    assert session_file(tmp_path, nid, chat_session(svc, nid, "lines")).is_file()
    assert not (tmp_path / "轨迹归档").exists()
