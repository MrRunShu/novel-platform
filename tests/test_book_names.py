import json
from datetime import date

import pytest
from conftest import GUIDE, PLAN_GUIDE, FakeChat, UsageChat, make_service
from fastapi.testclient import TestClient

from novel_platform.app import create_app
from novel_platform.errors import AgentOutputError
from novel_platform.llm import book_names
from novel_platform.llm.parsing import parse_book_names
from novel_platform.service import Service
from novel_platform.storage import docs, state

GOOD = json.dumps({"names": ["我在末世开商店", "第九道封印", "天命之外的人"]}, ensure_ascii=False)
OTHER = json.dumps({"names": ["长夜行舟", "旧王座下", "灯塔守夜人"]}, ensure_ascii=False)
OUTLINE_TEXT = "# 大纲\n一个少年在末世里经营商店，意外继承了第九道封印。"


def names_json(*names):
    return json.dumps({"names": list(names)}, ensure_ascii=False)


# 书名只认叫「大纲」的设定为主文件；conftest 的小指导文件里它还叫「总纲」，这里换个名字
BOOK_GUIDE = json.loads(json.dumps(GUIDE, ensure_ascii=False).replace("总纲", "大纲"))


def book(tmp_path, responses, text=OUTLINE_TEXT, fake=None):
    """建一本书；text 非空时写进大纲。返回 (service, novel_id, 假模型)。"""
    if fake is None:
        fake = FakeChat(responses=list(responses))
    svc = Service(tmp_path, lambda: fake, BOOK_GUIDE, plan_guide=PLAN_GUIDE)
    nid = svc.create_novel("")
    if text:
        entry = docs.find_by_name(tmp_path, nid, "大纲", svc.categories)
        docs.write_doc(tmp_path, nid, entry["id"], text)
    return svc, nid, fake


# ---- 解析校验 ----


def test_parse_accepts_three_clean_names_and_strips():
    assert parse_book_names(names_json(" 我在末世开商店 ", "第九道封印", "Lv1 开局")) == [
        "我在末世开商店",
        "第九道封印",
        "Lv1 开局",
    ]


def test_parse_accepts_json_wrapped_in_other_text():
    assert parse_book_names("好的：\n" + GOOD + "\n完") == ["我在末世开商店", "第九道封印", "天命之外的人"]


@pytest.mark.parametrize(
    "reply",
    [
        "不是 JSON",
        '{"names": "单个"}',
        '{"other": []}',
        names_json("一二三四", "五六七八"),
        names_json("一二三四", "五六七八", "九十甲乙", "丙丁戊己"),
        names_json("一二三四", "五六七八", ""),
        names_json("一二三四", "五六七八", "《九十甲乙》"),
        names_json("一二三四", "五六七八", "九十甲乙！"),
        names_json("一二三四", "五六七八", "九十，甲乙"),
        names_json("一二三四", "五六七八", "ab-cd"),
        names_json("一二三四", "五六七八", "九十　甲乙"),
        names_json("一二三四", "五六七八", "一二三四"),
        names_json("一二三四", "五六七八", " 一二三四 "),
        names_json("ABCD", "五六七八", "abcd"),
        names_json("一二三", "五六七八", "九十甲乙"),
        names_json("一二三四", "五六七八", "一" * 17),
        '{"names": ["一二三四", "五六七八", 123456]}',
    ],
)
def test_parse_rejects_bad_names(reply):
    with pytest.raises(AgentOutputError):
        parse_book_names(reply)


# ---- 挑设定 ----


def test_pick_docs_puts_outline_first_skips_empty_and_truncates():
    entries = [
        {"name": "主角卡", "text": "主角" * 2000},
        {"name": "空的", "text": "# 空的\n"},
        {"name": "大纲", "text": "大纲正文"},
    ]
    picked = book_names.pick_docs(entries)
    assert list(picked) == ["大纲", "主角卡"]
    assert picked["大纲"] == "大纲正文"
    assert len(picked["主角卡"]) == 1500


def test_pick_docs_total_is_capped():
    entries = [{"name": f"设定{i}", "text": "字" * 1500} for i in range(10)]
    assert sum(len(t) for t in book_names.pick_docs(entries).values()) == 6000


# ---- 业务：重试与降级 ----


def test_no_content_returns_empty_without_calling_model(tmp_path):
    svc, nid, fake = book(tmp_path, [GOOD], text="")
    assert svc.suggest_book_names(nid) == []
    assert fake.calls == []


def test_good_first_reply_is_returned_as_is(tmp_path):
    svc, nid, fake = book(tmp_path, [GOOD])
    assert svc.suggest_book_names(nid) == ["我在末世开商店", "第九道封印", "天命之外的人"]
    assert len(fake.calls) == 1


def test_prompt_and_input_carry_the_outline(tmp_path):
    svc, nid, fake = book(tmp_path, [GOOD])
    svc.suggest_book_names(nid)
    system, user = fake.calls[0]
    assert "书名" in system
    assert "第九道封印" in user and "### 大纲" in user


@pytest.mark.parametrize(
    "bad",
    [
        names_json("一二三四", "五六七八"),
        names_json("一二三四", "五六七八", "《九十甲乙》"),
        names_json("一二三四", "五六七八", "五六七八"),
        "抱歉，我不能这样做",
    ],
)
def test_bad_first_reply_is_retried_once(tmp_path, bad):
    svc, nid, fake = book(tmp_path, [bad, OTHER])
    assert svc.suggest_book_names(nid) == ["长夜行舟", "旧王座下", "灯塔守夜人"]
    assert len(fake.calls) == 2


def test_two_bad_replies_degrade_to_empty(tmp_path):
    svc, nid, fake = book(tmp_path, ["不是 JSON", names_json("一二三四", "五六七八")])
    assert svc.suggest_book_names(nid) == []
    assert len(fake.calls) == 2


def test_model_failure_degrades_to_empty(tmp_path):
    svc, nid, _ = book(tmp_path, [])  # 预设回复用尽：调用抛错
    assert svc.suggest_book_names(nid) == []


def test_usage_is_recorded_for_this_book_including_the_retry(tmp_path):
    fake = UsageChat(responses=["坏的", GOOD], tokens_in=10, tokens_out=5)
    svc, nid, _ = book(tmp_path, [], fake=fake)
    assert len(svc.suggest_book_names(nid)) == 3
    rows = state.read_usage(tmp_path, nid)
    assert [r["block"] for r in rows] == ["书名候选", "书名候选"]
    assert state.usage_summary(tmp_path, nid, date.today())["total"] == 30


def test_empty_book_records_no_usage(tmp_path):
    fake = UsageChat(responses=[GOOD])
    svc, nid, _ = book(tmp_path, [], text="", fake=fake)
    assert svc.suggest_book_names(nid) == []
    assert state.read_usage(tmp_path, nid) == []


# ---- 接口 ----


def client_for(tmp_path, responses):
    svc, nid, fake = book(tmp_path, responses)
    return TestClient(create_app(svc)), nid, fake


def test_api_returns_names(tmp_path):
    client, nid, _ = client_for(tmp_path, [GOOD])
    r = client.post(f"/api/novels/{nid}/name-suggestions")
    assert r.status_code == 200
    assert r.json() == {"names": ["我在末世开商店", "第九道封印", "天命之外的人"]}


def test_api_returns_empty_list_when_nothing_written_or_model_fails(tmp_path):
    svc, nid, fake = book(tmp_path, [GOOD], text="")
    client = TestClient(create_app(svc))
    assert client.post(f"/api/novels/{nid}/name-suggestions").json() == {"names": []}
    assert fake.calls == []
    client, nid, _ = client_for(tmp_path / "b", ["坏", "还是坏"])
    assert client.post(f"/api/novels/{nid}/name-suggestions").json() == {"names": []}


def test_api_missing_and_invalid_novel(tmp_path):
    client = TestClient(create_app(make_service(tmp_path, [])[0]))
    assert client.post(f"/api/novels/{'0' * 32}/name-suggestions").status_code == 404
    assert client.post("/api/novels/NOT-VALID/name-suggestions").status_code == 400
