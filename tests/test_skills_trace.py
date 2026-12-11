"""技巧检索的排查轨迹：find_scored 带分数、聊天每一轮写一行 skills_picked（含 query、scores）、show_skills 脚本的整理输出。"""

import importlib.util
import json
from pathlib import Path

import pytest
from conftest import PLAN_GUIDE, FakeToolChat, ai_message, chat_send, chat_session, write_skill

from novel_platform.llm.client import PROMPTS_DIR
from novel_platform.llm.parsing import parse_guide
from novel_platform.service import Service
from novel_platform.skills import retrieve
from novel_platform.storage import plan

GUIDE = parse_guide((PROMPTS_DIR / "worldbuild_guide.json").read_text(encoding="utf-8"))
TITLES = [f"技巧{n}" for n in range(8)]


def load_script():
    path = Path(__file__).parent / "prompt_check" / "show_skills.py"
    spec = importlib.util.spec_from_file_location("show_skills", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def library(tmp_path_factory, monkeypatch):
    root = tmp_path_factory.mktemp("skills")
    for title in TITLES:
        write_skill(root, title, purpose=f"{title}的原文")
    monkeypatch.setenv("SKILLS_DIR", str(root))


def chat_rows(tmp_path, said="聊聊技巧3"):
    chat = FakeToolChat(script=[ai_message("好")])
    svc = Service(tmp_path, lambda: chat, GUIDE, plan_guide=PLAN_GUIDE)
    nid = svc.create_novel("")
    scope = f"volume:{plan.first_volume(tmp_path, nid)}"
    list(chat_send(svc, nid, scope, said))
    path = svc.root / nid / "轨迹" / f"{chat_session(svc, nid, scope)}.jsonl"
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    return [r for r in rows if r["kind"] == "skills_picked"]


def test_find_scored_agrees_with_find(library, fake_embedder):
    for query in ("技巧3", "聊聊技巧5的写法", "完全无关的话"):
        scored = retrieve.find_scored(query)
        assert [s.id for s, _ in scored] == [s.id for s in retrieve.find(query)]
        assert all(isinstance(score, float) and -1.0001 <= score <= 1.0001 for _, score in scored)
        assert [score for _, score in scored] == sorted((score for _, score in scored), reverse=True)


def test_a_chat_turn_records_names_query_and_matching_scores(tmp_path, library, fake_embedder):
    (row,) = chat_rows(tmp_path)
    assert 3 <= len(row["names"]) <= 5 and len(row["scores"]) == len(row["names"])
    assert row["query"].startswith("## 作者这句话\n聊聊技巧3") and len(row["query"]) <= retrieve.QUERY_CHARS
    assert all(score == round(score, 3) for score in row["scores"])


def test_a_turn_that_finds_nothing_still_writes_a_row(tmp_path, fake_embedder):  # 默认技巧库是空的
    (row,) = chat_rows(tmp_path)
    assert row.get("names", []) == [] and row.get("scores", []) == [] and row["query"]


JSONL = [
    {"kind": "model", "role": "chat"},
    {"kind": "action", "body": json.dumps({"text": "聊聊" + "很长" * 60})},
    {"kind": "action", "body": json.dumps({"other": 1})},
    {"kind": "skills_picked", "names": ["甲", "乙"], "scores": [0.8123, 0.7], "query": "检索" + "字" * 300},
    "{坏的json",
    {"kind": "action", "body": json.dumps({"text": "旧格式"})},
    {"kind": "skills_picked", "names": ["丙"]},
    {"kind": "skills_picked"},
    {"kind": "tool", "name": "x"},
]


def test_show_skills_renders_new_old_and_broken_lines():
    lines = [row if isinstance(row, str) else json.dumps(row, ensure_ascii=False) for row in JSONL]
    out = load_script().render(lines).splitlines()
    assert out[0] == "作者说：聊聊" + "很长" * 39 + "…" and len(out[0]) == len("作者说：") + 80 + 1
    assert out[1:4] == ["技巧：", "  1. 甲（0.812）", "  2. 乙（0.700）"]
    assert out[4].startswith("检索文字：检索") and out[4].endswith("…") and len(out[4]) == len("检索文字：") + 200 + 1
    assert out[5:8] == ["作者说：旧格式", "技巧：", "  1. 丙"]
    assert out[8:] == ["这一轮没搜到技巧"]
