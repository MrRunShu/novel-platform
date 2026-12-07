"""排查轨迹：什么记进哪个文件。聊天对话一个文件，它让 AI 干的活放在同名文件夹下，页面按钮发起的活在 页面任务/ 下，一次活一个文件。"""

import json
from datetime import datetime
from pathlib import Path

import pytest
from conftest import GUIDE, PLAN_GUIDE, FakeToolChat, ai_message, chat_send, chat_session, fake_id, plan_reply
from fastapi.testclient import TestClient
from test_chat import EDIT, make, new_card, say
from test_chat_control import gated, wait_until
from test_flow_graph import CAST_GUIDE
from test_service_flow import ANSWER_IDEA, DOC_CAST, DOC_S1, DONE
from test_write_chapter import CHAPTER, UPDATE, _run, _setup_fake

from novel_platform.app import create_app
from novel_platform.errors import LLMError
from novel_platform.llm.client import ask, call_failed
from novel_platform.service import Service
from novel_platform.storage import novels, plan, state, undo


@pytest.fixture(autouse=True)
def _clean_undo():
    undo._store.clear()
    yield
    undo._store.clear()


def folder(root, nid):
    return root / nid / "轨迹"


def files(root, nid):
    """轨迹/ 下的全部文件（相对路径，按建立先后：同一秒里的按名字）。"""
    return sorted(p.relative_to(folder(root, nid)).as_posix() for p in folder(root, nid).rglob("*.jsonl"))


def rows(root, nid, file):
    return [json.loads(x) for x in (folder(root, nid) / file).read_text(encoding="utf-8").splitlines()]


def kinds(lines):
    return [x["kind"] for x in lines]


def what_of(file):
    """文件名里时间后面的"做什么"。"""
    return file.rsplit("/", 1)[-1].removesuffix(".jsonl").split("_", 1)[1]


def test_a_chat_turn_goes_into_the_sessions_own_file(tmp_path):
    svc, nid, _ = make(tmp_path, [ai_message("我改。", EDIT), ai_message("好了")], tokens=(7, 3))
    say(svc, nid, "改总纲")
    sid = chat_session(svc, nid, "world")
    assert files(tmp_path, nid) == [f"{sid}.jsonl"]
    first, tool, second = rows(tmp_path, nid, f"{sid}.jsonl")
    assert kinds([first, tool, second]) == ["model", "tool", "model"]
    assert first["session"] == sid and first["role"] == "chat_system"
    assert first["block"] == "聊天" and first["tokens_in"] == 7 and first["time"]
    assert "你是网文写作平台" in first["system"] and "改总纲" in first["input"][0]["text"]
    assert first["tool_calls"][0]["name"] == "edit_content" and first["reply"] == "我改。"
    assert tool["tool"] == "edit_content" and "已改" in tool["result"] and tool["args"]["new_text"] == "改后的总纲"
    assert [m["type"] for m in second["input"]] == ["tool"]  # 只记这次新带上的消息


def test_planning_started_from_chat_gets_its_own_file_under_the_session(tmp_path):
    script = [ai_message("", ("plan_card_chapters", {})), ai_message(plan_reply(2)), ai_message("规划好了")]
    svc, nid, _ = make(tmp_path, script)
    cid = new_card(tmp_path, nid)
    scope = f"card:{cid}"
    list(chat_send(svc, nid, scope, "帮我拆章"))
    sid = chat_session(svc, nid, scope)

    chat, task = f"{sid}.jsonl", next(f for f in files(tmp_path, nid) if f.startswith(f"{sid}/"))
    assert files(tmp_path, nid) == [chat, task] or files(tmp_path, nid) == [task, chat]
    assert what_of(task) == "规划卡_村长的晚宴"
    said = rows(tmp_path, nid, chat)
    assert kinds(said) == ["model", "subtask", "tool", "model"]
    assert said[1]["file"] == task and said[1]["what"] == "规划卡_村长的晚宴"
    head, call = rows(tmp_path, nid, task)
    assert head["kind"] == "task" and head["from_session"] == sid and head["what"] == "规划卡_村长的晚宴"
    # 工具里的这次调用上挂着两个轨迹回调（继承来的和模型自带的）：只记一次，记在任务文件里
    assert call["kind"] == "model" and call["role"] == "plan_chapters" and call["session"] == sid
    assert call["block"] == "故事卡"


def test_writing_a_chapter_from_the_page_puts_all_its_calls_in_one_file(tmp_path):
    reached = '{"reached": true, "note": ""}'
    svc, fake, nid = _setup_fake(tmp_path, CHAPTER, "罗兰入席。", reached, UPDATE, planned=1, check_chapter_end=True)
    _run(svc, nid)
    [file] = files(tmp_path, nid)
    assert file.startswith("页面任务/") and what_of(file) == "写章_第1章"
    head, *calls = rows(tmp_path, nid, file)
    assert head["kind"] == "task" and "from_session" not in head
    assert len(calls) == len(fake.calls) >= 3 and set(kinds(calls)) == {"model"}
    assert [c["role"] for c in calls][:2] == ["plan_chapter_draft", "chapter_summary"]

    fake.refill(CHAPTER, "又入席了。", reached, UPDATE)  # 重写是另一次活
    card = {"volume": plan.first_volume(tmp_path, nid)}
    [chapter] = plan.read_card_chapters(tmp_path, nid, fake_id("abc"), **card)
    _run(svc, nid, mode="rewrite", chapter_id=chapter["id"])
    assert sorted(map(what_of, files(tmp_path, nid))) == ["写章_第1章", "重写_第1章"]


def _service(tmp_path, replies, guide=CAST_GUIDE):
    fake = FakeToolChat(script=[ai_message(r) for r in replies])
    svc = Service(tmp_path, lambda: fake, guide, plan_guide=PLAN_GUIDE)
    return svc, svc.create_novel("书")


def test_each_worldbuild_step_is_one_file_with_its_questions_answers_and_calls(tmp_path):
    svc, nid = _service(tmp_path, [DONE, DOC_S1, DONE, DOC_CAST])
    svc.start_flow(nid, "world", ["s1", "cast"])
    svc.reply_flow(nid, "world", ANSWER_IDEA)
    svc.reply_flow(nid, "world", ANSWER_IDEA)
    first, second = sorted(files(tmp_path, nid), key=lambda f: kinds(rows(tmp_path, nid, f)).count("flow_start"))[::-1]
    titles = {s["id"]: s["title"] for s in svc.steps}
    assert [what_of(first), what_of(second)] == [f"补完_{titles['s1']}", f"补完_{titles['cast']}"]
    lines = rows(tmp_path, nid, first)
    assert kinds(lines) == ["task", "flow_start", "flow_pause", "flow_reply", "model", "model"]
    assert lines[2]["task"] == "s1" and lines[2]["card"]["questions"]
    assert lines[3]["reply"]["answers"]["idea"]["text"] == "主角入山"
    assert kinds(rows(tmp_path, nid, second)) == ["task", "flow_pause", "flow_reply", "model", "model"]

    svc.start_flow(nid, "world", ["s1"])  # 同一站再做一次：另起文件
    assert len(files(tmp_path, nid)) == 3


def test_a_question_answered_through_chat_is_recorded_under_that_session(tmp_path):
    answer = ai_message("", ("answer_pending_question", {"answer": "玄幻"}))
    svc, nid, _ = make(tmp_path, [answer, ai_message(DONE), ai_message(DOC_S1), ai_message("记下了")])
    svc.start_flow(nid, "world", ["s1"])
    say(svc, nid, "玄幻")
    sid = chat_session(svc, nid, "world")

    found = files(tmp_path, nid)
    page = next(f for f in found if f.startswith("页面任务/"))
    task = next(f for f in found if f.startswith(f"{sid}/"))
    assert kinds(rows(tmp_path, nid, page)) == ["task", "flow_start", "flow_pause"]
    lines = rows(tmp_path, nid, task)
    assert kinds(lines) == ["task", "flow_reply", "model", "model"] and lines[0]["from_session"] == sid
    assert lines[1]["reply"]["answers"]["genre"]["choices"] == ["玄幻"]
    said = rows(tmp_path, nid, f"{sid}.jsonl")
    assert kinds(said) == ["model", "subtask", "tool", "model"] and said[1]["file"] == task


def test_stop_and_page_discard_are_recorded(tmp_path):
    svc, nid, fake = gated(tmp_path, [ai_message("说到一半就停")])
    svc.start_flow(nid, "world", ["s1"])
    svc.reply_flow(nid, "world", {"action": "discard"})
    sid = chat_session(svc, nid, "world")
    events = chat_send(svc, nid, "world", "嗨")
    next(events)
    svc.chat.stop(nid, sid)
    fake.gate.set()
    list(events)
    page = next(f for f in files(tmp_path, nid) if f.startswith("页面任务/"))
    assert rows(tmp_path, nid, page)[-1]["reply"] == {"action": "discard"}
    assert next(x for x in rows(tmp_path, nid, f"{sid}.jsonl") if x["kind"] == "stop")["session"] == sid


def test_failed_calls_are_recorded_with_role_and_error(tmp_path):
    svc, nid, _ = make(tmp_path, [ai_message("书名")])
    model = svc.model_for(nid, "聊天起名")
    ask(model, "chat_title", "第一句话", str, block="聊天起名")
    with pytest.raises(Exception):
        ask(model, "chat_title", "第二句话", str, block="聊天起名")
    [file] = files(tmp_path, nid)
    _, good, bad = rows(tmp_path, nid, file)
    assert good["role"] == "chat_title" and good["block"] == "聊天起名" and good["input"][0]["text"] == "第一句话"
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
    script = [ai_message("", ("plan_card_chapters", {})), ai_message(plan_reply(2)), ai_message("一")]
    svc, nid, _ = make(tmp_path, [*script, ai_message("二"), ai_message("三")])
    cid = new_card(tmp_path, nid)
    monkeypatch.setenv("NOVEL_TRACE", "0")
    list(chat_send(svc, nid, f"card:{cid}", "拆章"))
    svc.start_flow(nid, "world", ["s1"])
    assert not folder(tmp_path, nid).exists()
    monkeypatch.delenv("NOVEL_TRACE")

    sid = chat_session(svc, nid, "world")
    say(svc, nid)
    monkeypatch.setattr(state, "TRACE_MAX_BYTES", 10)
    say(svc, nid)
    assert len(rows(tmp_path, nid, f"{sid}.jsonl")) == 1 and (folder(tmp_path, nid) / f"{sid}.1.jsonl").is_file()

    def boom(*args):
        raise OSError("盘满了")

    monkeypatch.setattr(state, "append_trace", boom)
    fresh = Service(tmp_path, lambda: FakeToolChat(script=[ai_message("照常")]), GUIDE, plan_guide=PLAN_GUIDE)
    assert [e["event"] for e in say(fresh, nid)][-1] == "done"


def test_deleting_a_session_keeps_its_trace(tmp_path):
    svc, nid, _ = make(tmp_path, [ai_message("好")])
    say(svc, nid)
    sid = chat_session(svc, nid, "world")
    svc.delete_chat_session(nid, sid)
    assert files(tmp_path, nid) == [f"{sid}.jsonl"]


def test_naming_a_chat_is_recorded_in_that_chats_folder(tmp_path):
    svc, nid, _ = make(tmp_path, [ai_message("在的"), ai_message("改总纲")])
    sid = svc.chat.create_session(nid, deduce=False, started_on="world")["id"]
    list(svc.chat.send(nid, sid, "world", "帮我改总纲"))
    wait_until(lambda: any("聊天起名" in f and len(rows(tmp_path, nid, f)) == 2 for f in files(tmp_path, nid)))
    [named] = [f for f in files(tmp_path, nid) if "聊天起名" in f]
    assert named.startswith(f"{sid}/")
    assert any(x["kind"] == "subtask" and x["file"] == named for x in rows(tmp_path, nid, f"{sid}.jsonl"))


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

    svc = Service(tmp_path, lambda: Broken(script=[]), GUIDE)
    nid = svc.create_novel("书")
    with pytest.raises(LLMError):
        ask(svc.model_for(nid, "聊天起名"), "chat_title", "第一句话", str, block="聊天起名")
    [file] = files(tmp_path, nid)
    text = (folder(tmp_path, nid) / file).read_text(encoding="utf-8")
    assert key not in text and "密钥已隐藏" in text


# ---- 页面操作 ----


def _client(tmp_path, replies=()):
    svc, nid, _ = make(tmp_path, list(replies))
    return svc, nid, TestClient(create_app(svc), raise_server_exceptions=False)


def test_page_actions_go_into_the_chat_named_by_the_header(tmp_path):
    svc, nid, client = _client(tmp_path)
    sid = chat_session(svc, nid, "world")
    head = {"X-Chat-Session": sid}
    assert client.put(f"/api/novels/{nid}", json={"title": "改过的名字"}, headers=head).status_code == 200
    assert client.get(f"/api/novels/{nid}", headers=head).status_code == 200  # 读请求不记
    failed = client.post(f"/api/novels/{nid}/undo/nothing?x=1", headers=head)
    assert failed.status_code >= 400

    assert files(tmp_path, nid) == [f"{sid}.jsonl"]
    renamed, undone = rows(tmp_path, nid, f"{sid}.jsonl")
    assert kinds([renamed, undone]) == ["action", "action"]
    assert renamed["method"] == "PUT" and renamed["path"] == f"/api/novels/{nid}" and renamed["session"] == sid
    assert json.loads(renamed["body"]) == {"title": "改过的名字"}
    assert renamed["status"] == 200 and "error" not in renamed and renamed["time"]
    assert undone["path"] == f"/api/novels/{nid}/undo/nothing?x=1" and undone["status"] == failed.status_code
    assert json.loads(undone["error"]) == failed.json()


@pytest.mark.parametrize("header", [None, "", "../../outside", "ABCDEFGHIJKL", "abc"])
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
    assert client.put(f"/api/novels/{nid}/last-position", json={"route": "/r", "label": "页"}).status_code == 200
    card = new_card(tmp_path, nid)
    volume = plan.first_volume(tmp_path, nid)
    assert client.post(f"/api/novels/{nid}/volumes/{volume}/cards/{card}/seen").status_code == 200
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
    sid = chat_session(svc, nid, "world")
    res = client.post(
        f"/api/novels/{nid}/chat/{sid}", json={"page_scope": "world", "text": "你好"}, headers={"X-Chat-Session": sid}
    )
    assert res.status_code == 200 and res.text.count("event: token") > 1 and "event: done" in res.text
    first, second = rows(tmp_path, nid, f"{sid}.jsonl")
    assert kinds([first, second]) == ["action", "model"] and json.loads(first["body"])["text"] == "你好"


# ---- 删书归档 ----


@pytest.mark.parametrize("title, shown", [('怪/谈:手*册?"', "怪_谈_手_册__"), ("", "未命名"), ("长" * 200, "长" * 40)])
def test_deleting_a_book_keeps_its_traces_in_the_archive(tmp_path, title, shown):
    svc, nid, client = _client(tmp_path, [ai_message("好")])
    say(svc, nid)
    sid = chat_session(svc, nid, "world")
    novels.rename(tmp_path, nid, title)
    assert client.delete(f"/api/novels/{nid}", headers={"X-Chat-Session": sid}).status_code == 200
    assert not (tmp_path / nid).exists()
    archived = tmp_path / "轨迹归档" / f"{shown}_{nid}"
    assert (archived / f"{sid}.jsonl").read_text(encoding="utf-8").count('"kind": "model"') == 1
    assert client.get("/api/novels").json() == []


def test_a_failing_archive_does_not_stop_the_delete(tmp_path):
    svc, nid, _ = make(tmp_path, [ai_message("好")])
    say(svc, nid)
    (tmp_path / "轨迹归档").write_text("占着名字", encoding="utf-8")  # 归档目录建不出来
    svc.delete_novel(nid)
    assert not (tmp_path / nid).exists() and novels.list_all(tmp_path) == []
    [kept] = tmp_path.rglob("*.jsonl")  # 记录留在待删目录里
    assert kept.parent.name == "轨迹" and kept.parent.parent.name.startswith(".deleting-")


def test_a_failed_delete_leaves_the_book_and_its_traces_alone(tmp_path, monkeypatch):
    svc, nid, _ = make(tmp_path, [ai_message("好")])
    say(svc, nid)

    def locked(*args):
        raise PermissionError("文件被占用")

    monkeypatch.setattr(Path, "rename", locked)
    with pytest.raises(PermissionError):
        svc.delete_novel(nid)
    assert len(files(tmp_path, nid)) == 1 and not (tmp_path / "轨迹归档").exists()
