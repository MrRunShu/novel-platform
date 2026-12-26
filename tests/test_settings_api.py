"""设置接口、六项任务各用各的模型（B7）、密钥不外泄。服务商都是假的，不联网。"""

import json
import logging

import builders
import pytest
from conftest import NO_PROBLEMS, UPDATE, FakeChat, FakeToolChat, ai_message, outline_reply, split_reply
from fake_keys import MemoryKeys
from fastapi.testclient import TestClient
from only_local import only_local  # noqa: F401

from novel_platform import app as app_module
from novel_platform.app import create_app
from novel_platform.config import Settings
from novel_platform.llm import models as models_module
from novel_platform.llm.models import Models, Task
from novel_platform.llm.providers import Interface, ModelFacts, Provider
from novel_platform.planning import chapters
from novel_platform.service import Service
from novel_platform.storage import chapterstore, chat_sessions, novels
from novel_platform.storage.app_settings import SettingsStore
from novel_platform.storage.model_lists import Listed

KEY = "good-key-1234567890-wxyz"
BAD = "bad-key-0987654321-abcd"
URL = "/api/settings"
_ORDINARY = {
    Task.CHAT: lambda: FakeToolChat(script=[ai_message("好")]),
    Task.WORLD: lambda: FakeChat(responses=["【总纲】\n一个小故事"]),
    Task.PLOT: lambda: FakeChat(responses=[split_reply([(1, 1), (2, 2)]), outline_reply("桥断了。", "上了船。")]),
    Task.WRITING: lambda: FakeChat(responses=["# 入席\n\n第一段正文。"]),
    Task.REVIEW: lambda: FakeChat(responses=[NO_PROBLEMS], sides={}),
    Task.AFTER: lambda: FakeChat(responses=[UPDATE]),
}


def _refuse(key: str):
    raise PermissionError(f"API key not valid: {key}")


class World:
    """一个软件：数据、设置都在临时目录；一家假服务商，模型名就是任务名，每个模型只记自己被建过、调过。"""

    def __init__(self, root):
        self.root = root
        self.made = {task.value: make() for task, make in _ORDINARY.items()}
        fake = Interface("langchain-core", "langchain_core", self._make, self._list)
        names = tuple((task.value, ModelFacts(100_000, ("low", "high"))) for task in Task)
        self.table = (
            Provider("fake", "假服务商", fake, "http://127.0.0.1:1", names),
            Provider("other", "另一家", fake, "http://127.0.0.1:1", (("chat", ModelFacts(50_000)),)),
        )
        self.settings, self.keys = root / "设置" / "app_settings.json", MemoryKeys()
        self.svc = Service(root / "书", Models(SettingsStore(self.settings, self.keys), self.table))
        self.http = TestClient(create_app(self.svc), raise_server_exceptions=False)

    def _make(self, name, key, url, effort):
        return self.made[name]

    @staticmethod
    def _list(key, url):
        return _refuse(key) if key.startswith("bad") else [Listed("chat", 100_000), Listed("新出的")]

    def put(self, path: str, body: dict, status: int = 200) -> dict:
        answer = self.http.put(URL + path, json=body)
        assert answer.status_code == status, answer.text
        if status != 200:
            return answer.json()
        return answer.json() | self.http.post(URL + "/look-up").json()  # 页面也是接着就去查资料


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


# ---- B7 ----


def test_each_task_calls_only_its_own_model(world):
    world.put("/providers/fake", {"key": KEY})
    for task in Task:
        world.put(f"/tasks/{task.value}", {"provider": "fake", "model": task.value})
    root, svc = world.svc.root, world.svc
    called = set()

    def newly_called() -> set:
        now = {name for name, model in world.made.items() if model.i or getattr(model, "calls", None)}
        fresh, _ = now - called, called.update(now)
        return fresh

    nid = builders.book(svc.root, "书")
    session = svc.chat.create_session(nid, started_on="lines")["id"]
    chat_sessions.set_title(root, nid, session, "测试")
    assert "done" in [e["event"] for e in svc.chat.send(nid, session, "lines", "你好")]
    assert newly_called() == {"chat"}
    card = builders.card(root, nid)
    builders.steps(root, nid, card, "桥断了", "上了船")
    chapters.start(svc, nid, card)
    builders.finish_jobs(svc, nid)
    assert newly_called() == {"plot"}
    chapter, _ = chapterstore.read_card_chapters(root, nid, card, statuses=chapterstore.CHAPTER_STATUSES)
    written = builders.write(svc, nid, card)
    assert written.state == "done", written
    assert newly_called() == {"writing", "review", "after_chapter"}
    assert [len(world.made[t].calls) for t in ("writing", "review", "after_chapter")] == [1, 1, 1]
    assert world.made["writing"].asked("chapter_think")  # 想和写用同一个
    done = chapterstore.read_card_chapter(root, nid, card, chapter["id"])
    assert (done["summary"], done["update_error"]) == ("概述", "")


def test_a_chapter_is_not_started_when_the_reviewer_cannot_run(world):
    world.put("/providers/fake", {"key": KEY})
    world.put("/providers/other", {"key": KEY})
    world.put("/tasks/review", {"provider": "other", "model": "chat"})
    nid = builders.book(world.svc.root, "书")
    card = builders.card(world.svc.root, nid)
    builders.planned_chapter(world.svc.root, nid, card, story="开席")
    world.keys.delete("other")
    written = builders.write(world.svc, nid, card)
    assert written.state == "failed" and "审核用的模型不能用" in written.error and "另一家" in written.error
    assert world.made["writing"].calls == []


def test_the_reviewer_is_not_needed_when_there_is_nothing_to_review(world):
    world.put("/providers/fake", {"key": KEY})
    world.put("/providers/other", {"key": KEY})
    world.put("/default", {"provider": "fake", "model": "after_chapter"})
    world.put("/tasks/writing", {"provider": "fake", "model": "writing"})
    root, svc = world.svc.root, world.svc
    nid = builders.book(svc.root, "书")
    card = builders.card(root, nid)
    builders.planned_chapter(root, nid, card, story="开席")
    world.made["after_chapter"].refill("不是 JSON", "不是 JSON", "不是 JSON", UPDATE)
    written = builders.write(svc, nid, card)  # 检查做完了，更新没成
    [chapter] = chapterstore.read_card_chapters(root, nid, card)
    assert written.state == "done" and chapter["update_error"]
    world.put("/tasks/review", {"provider": "other", "model": "chat"})
    world.keys.delete("other")
    assert builders.retry_update(svc, nid, card, chapter["id"])["error"] == ""


# ---- 接口 ----


def _error(answer) -> str:
    """事件流里那条 error 的话。"""
    [data] = [part.split("data: ", 1)[1] for part in answer.text.split("\n\n") if part.startswith("event: error")]
    return json.loads(data)["message"]


def test_nothing_connected_then_connected_without_a_restart(world):
    view = world.http.get(URL).json()
    assert view["tasks"]["chat"]["using"] is None and "设置" in view["tasks"]["chat"]["problem"]
    nid = builders.book(world.svc.root, "书")
    session = world.http.post(f"/api/novels/{nid}/chat-sessions", json={"started_on": "lines"}).json()["id"]
    chat_sessions.set_title(world.svc.root, nid, session, "测试")
    say = {"page_scope": "lines", "text": "你好"}
    assert "请在「设置」的「服务商」里连接一家" in _error(
        world.http.post(f"/api/novels/{nid}/chat/{session}", json=say)
    )
    view = world.put("/providers/fake", {"key": KEY})
    assert view["verified"] is True and view["tasks"]["chat"]["using"]["model"] == "chat"
    assert "event: error" not in world.http.post(f"/api/novels/{nid}/chat/{session}", json=say).text


def test_every_setting_can_be_changed_and_undone(world):
    world.put("/providers/fake", {"key": KEY})
    refreshed = world.http.post(URL + "/providers/fake/models/refresh").json()
    assert refreshed["providers"][0]["models"][-1]["name"] == "新出的"
    view = world.put("/providers/fake/models", {"name": "org/新出的", "context": 8_000})
    [added] = [m for m in view["providers"][0]["models"] if m["name"] == "org/新出的"]
    assert (added["own"], added["context"], added["efforts"]) == (True, 8_000, [])
    view = world.put("/default", {"provider": "fake", "model": "org/新出的"})
    assert view["default"]["using"]["context"] == 8_000
    view = world.put("/default", {"provider": "fake", "model": "chat", "effort": "low"})
    assert view["default"]["chosen"]["effort"] == view["tasks"]["world"]["using"]["effort"] == "low"
    view = world.put("/default", {"provider": "fake", "model": "org/新出的"})  # 换模型不带强度，就清掉
    assert view["default"]["chosen"]["effort"] == ""
    view = world.put("/tasks/plot", {"provider": "fake", "model": "plot", "effort": "high"})
    assert (view["tasks"]["plot"]["using"]["model"], view["tasks"]["plot"]["using"]["effort"]) == ("plot", "high")
    assert view["tasks"]["chat"]["using"]["model"] == "org/新出的"
    assert world.put("/providers/fake/favorites", {"name": "chat", "on": True})["providers"][0]["favorites"] == ["chat"]
    assert world.put("/compact-at", {"value": 40})["tasks"]["plot"]["using"]["compact_at"] == 40_000
    assert world.put("/compact-at", {"value": "off"})["compact_at"] == "off"
    assert world.put("/compact-at", {"value": None})["compact_at"] is None
    view = world.http.delete(URL + "/providers/fake/models", params={"name": "org/新出的"}).json()
    assert view["default"]["chosen"] == {"provider": "", "model": "", "effort": ""}
    view = world.http.delete(URL + "/providers/fake").json()
    assert view["providers"][0]["connected"] is False and view["tasks"]["plot"]["using"] is None


@pytest.mark.parametrize(
    ("path", "body", "status"),
    [
        ("/providers/没有", {"key": KEY}, 400),
        ("/providers/fake", {}, 400),
        ("/providers/fake/models", {"name": "m"}, 400),
        ("/tasks/chat", {"provider": "fake", "model": "chat"}, 400),
        ("/tasks/没有", {}, 422),
        ("/tasks/chat", {"effort": "ultra"}, 422),
        ("/default", {"effort": "ultra"}, 422),
        ("/compact-at", {"value": 33}, 400),
    ],
)
def test_bad_requests_change_nothing(world, path, body, status):
    before = world.http.get(URL).json()
    world.put(path, body, status)
    assert world.http.get(URL).json() == before


# ---- 密钥不外泄 ----


def _files_with(folder, secret: str) -> list[str]:
    return [p.name for p in folder.rglob("*") if p.is_file() and secret.encode() in p.read_bytes()]


def test_a_refused_key_is_not_echoed_back(world, caplog):
    caplog.set_level(logging.DEBUG)
    answers = [
        world.http.put(URL + "/providers/fake", json={"key": BAD}),
        world.http.put(URL + "/providers/fake", json={"key": BAD + " 中文"}),
        world.http.put(URL + "/providers/fake", json={"key": [BAD]}),
        world.http.put(URL + "/providers/fake", json={"key": BAD, "base_url": 1}),
        world.http.put(URL + "/providers/fake", content=f'{{"key": "{BAD}"'),
        world.http.put(URL + "/default", json={"provider": {"key": BAD}, "model": "x"}),
    ]
    assert [a.status_code for a in answers] == [502, 400, 422, 422, 422, 422]
    assert "验证失败：密钥不正确或没有权限" in answers[0].json()["detail"]
    assert not any(BAD in a.text for a in answers) and BAD not in caplog.text
    assert _files_with(world.root, BAD) == []


def test_the_stored_key_is_in_no_file(world, caplog, capsys):
    """服务商的报错里带着密钥原文，也不会出现在返回、日志、调用记录、书目录里。"""
    caplog.set_level(logging.DEBUG)
    world.put("/providers/fake", {"key": KEY})

    def boom(*args, **kwargs):
        raise RuntimeError(f"401 for key {KEY}")

    for name in ("chat", "writing"):
        object.__setattr__(world.made[name], "_stream", boom)
        object.__setattr__(world.made[name], "_generate", boom)
    nid = builders.book(world.svc.root, "书")
    session = world.svc.chat.create_session(nid, started_on="lines")["id"]
    card = builders.card(world.svc.root, nid)
    builders.planned_chapter(world.svc.root, nid, card, story="开席")
    app_module.trace.redact_logs()
    try:
        said = world.http.post(f"/api/novels/{nid}/chat/{session}", json={"page_scope": "lines", "text": "你好"})
        written = builders.write(world.svc, nid, card)
    finally:
        logging.setLogRecordFactory(logging.LogRecord)
    assert "401 for key （密钥已隐藏）" in _error(said) and "密钥已隐藏" in written.error
    printed = capsys.readouterr()
    assert "401 for key （密钥已隐藏）" in caplog.text
    shown = [said.text, written.error, caplog.text, printed.out, printed.err, world.http.get(URL).text]
    assert not any(KEY in text for text in shown)
    assert _files_with(world.root, KEY) == []
    assert _files_with(novels.novel_dir(world.svc.root, nid), "密钥已隐藏")  # 调用记录确实记下了这次报错


# ---- 启动 ----


@pytest.fixture
def start(tmp_path, monkeypatch, caplog):
    caplog.set_level(logging.INFO)
    for name in ("uvicorn", "uvicorn.error"):  # 别的测试真的起过 uvicorn，它会改这两个的级别、不再往上传
        caplog.set_level(logging.INFO, logger=name)
        monkeypatch.setattr(logging.getLogger(name), "propagate", True)
    keys = MemoryKeys({"qwen": KEY})
    monkeypatch.setattr(app_module, "KeyringStore", lambda: keys)
    file = tmp_path / "设置" / "app_settings.json"
    monkeypatch.setattr(app_module, "load_settings", lambda: Settings(data_dir=tmp_path / "书", settings_file=file))
    yield lambda: TestClient(create_app())
    logging.setLogRecordFactory(logging.LogRecord)


def test_the_software_starts_without_any_key(start, caplog):
    client = start()
    assert "尚未连接模型" in caplog.text
    assert client.get("/api/novels").status_code == 200
    view = client.get(URL).json()
    assert len(view["providers"]) == 10
    assert view["skill_search"] == {"enabled": False, "problem": "技巧检索未启用：需要连接 Google Gemini。"}


def test_startup_names_the_default_model_and_not_the_key(start, caplog, tmp_path):
    keys = MemoryKeys()
    SettingsStore(tmp_path / "设置" / "app_settings.json", keys).connect("qwen", models_module.SecretStr(KEY))
    start()
    assert "默认模型：通义千问 · qwen-plus" in caplog.text and KEY not in caplog.text


def test_a_broken_settings_file_does_not_stop_the_software(start, caplog, tmp_path):
    (tmp_path / "设置").mkdir()
    (tmp_path / "设置" / "app_settings.json").write_text("{", encoding="utf-8")
    client = start()
    assert "设置文件已损坏" in caplog.text
    assert "设置文件已损坏" in client.get(URL).json()["detail"]
