import json
import re

import pytest
from fastapi.testclient import TestClient

from conftest import CHAPTER, PLAN_GUIDE, make_service
from novel_platform.app import create_app


def make_client(tmp_path, responses=()):
    return TestClient(create_app(make_service(tmp_path, responses)[0]))


def test_create_edit_docs_roundtrip(tmp_path):
    client = make_client(tmp_path)
    nid = client.post("/api/novels", json={"title": "书"}).json()["novel_id"]
    assert client.get(f"/api/novels/{nid}/docs").json() == {
        "总纲": "",
        "主角卡": "",
    }  # 指导文件里的顺序，没写过的是空串
    assert client.put(f"/api/novels/{nid}/docs/总纲", json={"body": "设定文本"}).json() == {"ok": True}
    assert list(client.get(f"/api/novels/{nid}/docs").json().items()) == [("总纲", "设定文本"), ("主角卡", "")]
    assert client.get(f"/api/novels/{nid}").json() == {"title": "书"}


def test_broken_novel_json_does_not_break_the_list(tmp_path):
    client = make_client(tmp_path)
    good = client.post("/api/novels", json={"title": "书"}).json()["novel_id"]
    bad = tmp_path / ("1" * 32)
    bad.mkdir()
    (bad / "novel.json").write_text("not json", encoding="utf-8")
    assert [n["novel_id"] for n in client.get("/api/novels").json()] == [good]


def test_errors_map_to_http_status(tmp_path):
    client = make_client(tmp_path)
    assert client.get("/api/novels/" + "0" * 32).status_code == 404
    assert client.get("/api/novels/NOT-VALID-ID").status_code == 400
    nid = client.post("/api/novels", json={"title": "书"}).json()["novel_id"]
    for bad in ("title", "world", "seed", "created_at"):  # 白名单只有指导文件里的 docs
        assert client.put(f"/api/novels/{nid}/docs/{bad}", json={"body": "x"}).status_code == 400
    assert client.get(f"/api/novels/{nid}/docs").json() == {"总纲": "", "主角卡": ""}  # 被拒的名字没有写进任何东西


def test_removed_routes_are_gone(tmp_path):
    client = make_client(tmp_path)
    nid = client.post("/api/novels", json={"title": "书"}).json()["novel_id"]
    for method, path in (
        ("POST", "facts"),
        ("POST", "facts/confirm"),
        ("DELETE", "facts/1"),
        ("PUT", "sections/setting"),
        ("PUT", "sections/characters"),
        ("POST", "seed/accept"),
        ("POST", "seed/questions"),
        ("POST", "goals"),
        ("PUT", "characters"),
        ("POST", "chapters/generate"),
        ("GET", "chapters/pending"),
        ("POST", "chapters/review"),
        ("GET", "chapters/1"),
    ):
        assert client.request(method, f"/api/novels/{nid}/{path}", json={}).status_code in (404, 405)


@pytest.mark.parametrize("blank", ["", "   ", "\n\t"])
def test_blank_required_text_is_422(tmp_path, blank):
    client = make_client(tmp_path)
    nid = client.post("/api/novels", json={"title": "书"}).json()["novel_id"]
    assert client.post("/api/novels", json={"title": blank}).status_code == 422


def test_docs_gbk_file_is_400_not_500(tmp_path):
    client = make_client(tmp_path)
    nid = client.post("/api/novels", json={"title": "书"}).json()["novel_id"]
    d = tmp_path / nid / "设定"
    d.mkdir()
    (d / "总纲.md").write_bytes("中文设定".encode("gbk"))
    r = client.get(f"/api/novels/{nid}/docs")
    assert r.status_code == 400
    assert "UTF-8" in r.json()["detail"]


# ---- 世界观补完（conftest 的 GUIDE：一步 s1，写总纲，问题 genre）----

DONE = json.dumps({"done": True, "card": None, "suggestions": []})
DRAFT = "【总纲】\n总纲一稿"
NO_ISSUES = json.dumps({"issues": []})
GENRE = {"action": "answer", "answers": {"genre": {"choices": ["玄幻"], "text": ""}}}


def world_urls(client):
    nid = client.post("/api/novels", json={"title": "书"}).json()["novel_id"]
    return nid, f"/api/novels/{nid}/worldbuild"


def test_worldbuild_quick_start_returns_final_pause(tmp_path):
    client = make_client(tmp_path, [DRAFT, NO_ISSUES])
    nid, base = world_urls(client)

    r = client.post(f"{base}/start", json={"mode": "quick", "idea": "少年修仙"})

    assert r.status_code == 200
    assert r.json()["pending"] and r.json()["kind"] == "final" and r.json()["issues"] == []
    assert client.get(f"/api/novels/{nid}/docs").json()["总纲"] == "总纲一稿"


def test_worldbuild_detailed_walkthrough_and_pending(tmp_path):
    client = make_client(tmp_path, [DONE, DRAFT, NO_ISSUES])
    nid, base = world_urls(client)
    assert client.get(f"{base}/pending").json() == {"pending": False}

    card = client.post(f"{base}/start", json={"mode": "detailed"}).json()
    assert card["kind"] == "question" and card["step"] == "s1" and card["index"] == 0
    assert client.get(f"{base}/pending").json() == card  # 查询返回当前暂停

    review = client.post(f"{base}/reply", json=GENRE).json()
    assert review["kind"] == "step_review" and review["docs"] == {"总纲": "总纲一稿"}
    assert client.get(f"{base}/pending").json() == review

    final = client.post(f"{base}/reply", json={"action": "approve"}).json()
    assert final["kind"] == "final"
    assert client.post(f"{base}/reply", json={"action": "confirm"}).json() == {"done": True}
    assert client.get(f"{base}/pending").json() == {"pending": False}


def test_worldbuild_start_with_bad_mode_is_400(tmp_path):
    client = make_client(tmp_path)
    nid, base = world_urls(client)
    assert client.post(f"{base}/start", json={"mode": "fast"}).status_code == 400
    assert client.post(f"{base}/start", json={"mode": "detailed", "step": "nope"}).status_code == 400
    assert client.get(f"{base}/pending").json() == {"pending": False}


def test_worldbuild_invalid_replies_are_400_and_do_not_break_pause(tmp_path):
    client = make_client(tmp_path, [DONE, DRAFT])
    nid, base = world_urls(client)
    assert client.post(f"{base}/reply", json={"action": "skip"}).status_code == 400  # 没有进行中的补完
    card = client.post(f"{base}/start", json={"mode": "detailed"}).json()

    for bad in (
        {"action": "approve"},
        {"action": "confirm"},  # 动作与当前暂停（问题卡）不匹配
        {"action": "skip", "x": 1},
        {},
        {"action": "answer", "answers": []},  # 形状不合格：不是 422，而是 400
        {"action": "back"},  # 第一步不能返回
    ):
        assert client.post(f"{base}/reply", json=bad).status_code == 400, bad
    assert client.get(f"{base}/pending").json() == card  # 坏值没有污染断点
    assert client.post(f"{base}/reply", json=GENRE).json()["kind"] == "step_review"


def test_worldbuild_on_missing_novel_is_404(tmp_path):
    client = make_client(tmp_path)
    base = f"/api/novels/{'0' * 32}/worldbuild"
    assert client.post(f"{base}/start", json={"mode": "quick"}).status_code == 404
    assert client.get(f"{base}/pending").status_code == 404
    assert client.post(f"{base}/reply", json={"action": "skip"}).status_code == 404


def test_worldbuild_goto_save_roundtrip_over_http(tmp_path):
    client = make_client(tmp_path, [DRAFT, NO_ISSUES])
    nid, base = world_urls(client)
    final = client.post(f"{base}/start", json={"mode": "quick"}).json()
    assert final["kind"] == "final"

    r = client.post(f"{base}/reply", json={"action": "goto", "step": "s1"})
    assert r.status_code == 200
    edit = r.json()
    assert edit["kind"] == "step_edit" and edit["step"] == "s1" and edit["docs"] == {"总纲": "总纲一稿"}
    assert client.get(f"{base}/pending").json() == edit

    r = client.post(f"{base}/reply", json={"action": "save", "docs": {"总纲": "手改总纲"}})
    assert r.status_code == 200 and r.json() == final  # 保存后回到跳走前的通读页，不重新通读
    assert client.get(f"/api/novels/{nid}/docs").json()["总纲"] == "手改总纲"


FOLLOWUP_DONE = '{"done": true, "card": null, "suggestions": []}'


def test_worldbuild_step_edit_object_over_http(tmp_path):
    client = make_client(tmp_path, [DRAFT, NO_ISSUES, FOLLOWUP_DONE, "【总纲】\n模型改稿"])
    nid, base = world_urls(client)
    final = client.post(f"{base}/start", json={"mode": "quick"}).json()
    client.post(f"{base}/reply", json={"action": "goto", "step": "s1"})

    bad = {"action": "object", "docs": {"总纲": "手改"}}  # 缺 feedback
    assert client.post(f"{base}/reply", json=bad).status_code == 400

    r = client.post(f"{base}/reply", json={"action": "object", "feedback": "再短一点", "docs": {"总纲": "手改"}})
    assert r.status_code == 200 and r.json()["kind"] == "step_review" and r.json()["docs"] == {"总纲": "模型改稿"}
    assert r.json()["away"] is True
    assert client.get(f"/api/novels/{nid}/docs").json()["总纲"] == "总纲一稿"  # 同意前不写盘
    for blocked in ({"action": "goto", "step": "s1"}, {"action": "back_round"}):
        assert client.post(f"{base}/reply", json=blocked).status_code == 400  # 跳回期间不能再跳走

    r = client.post(f"{base}/reply", json={"action": "approve"})
    assert r.json() == final  # 同意后回到跳走前的通读页
    assert client.get(f"/api/novels/{nid}/docs").json()["总纲"] == "模型改稿"


def test_worldbuild_step_edit_next_and_cancel_over_http(tmp_path):
    client = make_client(tmp_path, [DRAFT, NO_ISSUES])
    nid, base = world_urls(client)
    final = client.post(f"{base}/start", json={"mode": "quick"}).json()
    client.post(f"{base}/reply", json={"action": "goto", "step": "s1"})

    assert client.post(f"{base}/reply", json={"action": "next"}).json() == final  # 只有一站，下一站就是跳走前的页面
    client.post(f"{base}/reply", json={"action": "goto", "step": "s1"})
    assert client.post(f"{base}/reply", json={"action": "cancel"}).json() == final


def test_worldbuild_goto_invalid_step_is_400_and_keeps_pause(tmp_path):
    client = make_client(tmp_path)
    nid, base = world_urls(client)
    card = client.post(f"{base}/start", json={"mode": "detailed"}).json()

    for bad in (
        {"action": "goto", "step": "nope"},  # 没有这个步骤
        {"action": "goto", "step": "s1"},  # s1 还没定稿
        {"action": "goto"},  # 缺 step
    ):
        assert client.post(f"{base}/reply", json=bad).status_code == 400, bad
    assert client.get(f"{base}/pending").json() == card


# ---- 章节规划：卷纲与故事卡的读写、启动 ----


def plan_novel(client):
    nid = client.post("/api/novels", json={"title": "书"}).json()["novel_id"]
    return nid, f"/api/novels/{nid}/plan"


def test_get_plan_empty_missing_and_invalid_novel(tmp_path):
    client = make_client(tmp_path)
    nid, base = plan_novel(client)
    assert client.get(base).json() == {"outline": "", "cards": []}
    assert client.get(f"/api/novels/{'0' * 32}/plan").status_code == 404
    assert client.get("/api/novels/NOT-VALID-ID/plan").status_code == 400


def test_post_card_then_get_plan_lists_it(tmp_path):
    client = make_client(tmp_path)
    nid, base = plan_novel(client)
    r = client.post(f"{base}/cards", json={"position": "开头", "body": "# 初遇\n林风遇见陈玄"})
    assert r.status_code == 200
    card_id = r.json()["id"]
    assert set(r.json()) == {"id"} and re.fullmatch(r"[0-9a-z]{3}", card_id)
    cards = client.get(base).json()["cards"]
    assert cards == [
        {"id": card_id, "position": "开头", "title": "初遇", "body": "# 初遇\n林风遇见陈玄", "status": "施工中"}
    ]

    r = client.post(f"{base}/cards", json={"body": "\n\n## 无位置\n内容"})  # position 不填
    other = r.json()["id"]
    by_id = {c["id"]: c for c in client.get(base).json()["cards"]}
    assert by_id[other]["position"] == "" and by_id[other]["title"] == "无位置"


def test_post_card_validation(tmp_path):
    client = make_client(tmp_path)
    nid, base = plan_novel(client)
    assert client.post(f"{base}/cards", json={"position": "中间", "body": "正文"}).status_code == 400
    for blank in ("", "   ", "\n\t"):
        assert client.post(f"{base}/cards", json={"body": blank}).status_code == 422, blank
    assert client.post(f"{base}/cards", json={"position": "开头"}).status_code == 422
    assert client.get(base).json()["cards"] == []  # 被拒的都没有落盘


def test_cards_are_ordered_by_position(tmp_path):
    client = make_client(tmp_path)
    nid, base = plan_novel(client)
    for pos in ("", "卷末尾", "卷中部", "开头"):
        client.post(f"{base}/cards", json={"position": pos, "body": f"卡-{pos or '未指定'}"})
    assert [c["position"] for c in client.get(base).json()["cards"]] == ["开头", "卷中部", "卷末尾", ""]


def test_put_card_updates_text_and_position(tmp_path):
    client = make_client(tmp_path)
    nid, base = plan_novel(client)
    card_id = client.post(f"{base}/cards", json={"position": "开头", "body": "旧"}).json()["id"]

    r = client.put(f"{base}/cards/{card_id}", json={"position": "卷末尾", "body": "# 新标题\n新正文"})
    assert r.json() == {"ok": True}
    assert client.get(base).json()["cards"] == [
        {"id": card_id, "position": "卷末尾", "title": "新标题", "body": "# 新标题\n新正文", "status": "施工中"}
    ]

    assert client.put(f"{base}/cards/zzz", json={"body": "x"}).status_code == 404
    assert client.put(f"{base}/cards/{card_id}", json={"position": "中间", "body": "x"}).status_code == 400
    assert client.put(f"{base}/cards/AB", json={"body": "x"}).status_code == 400
    assert client.get(base).json()["cards"][0]["body"] == "# 新标题\n新正文"  # 被拒的没有改动


def test_put_outline_roundtrip_and_blank_is_400(tmp_path):
    client = make_client(tmp_path)
    nid, base = plan_novel(client)
    assert client.put(f"{base}/outline", json={"body": "# 卷纲\n第一卷"}).json() == {"ok": True}
    assert client.get(base).json()["outline"] == "# 卷纲\n第一卷"
    for blank in ("", "  \n"):
        assert client.put(f"{base}/outline", json={"body": blank}).status_code == 400
    assert client.put(f"{base}/outline", json={}).status_code == 422
    assert client.get(base).json()["outline"] == "# 卷纲\n第一卷"


@pytest.mark.parametrize("target", ["outline", "card"])
def test_plan_start_pauses_on_first_question_without_model(tmp_path, target):
    client = make_client(tmp_path)  # 没有预设响应：模型一调用就是 502
    nid, base = plan_novel(client)
    r = client.post(f"{base}/start", json={"target": target, "idea": "想法"})
    assert r.status_code == 200
    out = r.json()
    assert out["pending"] and out["kind"] == "question" and out["target"] == target and out["round"] == 0


def test_plan_start_validation_and_isolation(tmp_path):
    client = make_client(tmp_path)
    nid, base = plan_novel(client)
    assert client.post(f"{base}/start", json={"target": "volume"}).status_code == 422
    assert client.post(f"{base}/start", json={}).status_code == 422
    assert client.post(f"{base}/start", json={"target": "outline"}).status_code == 200
    assert client.post(f"{base}/start", json={"target": "card"}).status_code == 400  # 已有进行中

    nid2, base2 = plan_novel(client)  # 另一本小说不受影响
    assert client.post(f"{base2}/start", json={"target": "card"}).json()["target"] == "card"


# ---- 章节规划：单张故事卡读删、暂停查询、回复、完整流程 ----

OUTLINE_DRAFT = "# 第一卷\n主角入山门，最后下山"
CARD_DRAFT = "【建议位置】\n卷中部\n【故事卡】\n# 山中试炼\n主角通过试炼"
FUNCTION = {"action": "answer", "answers": {"function": {"choices": ["推动主线"], "text": ""}}}
OUTLINE_IDS = [q["id"] for q in next(t for t in PLAN_GUIDE["targets"] if t["id"] == "outline")["questions"]]
STORY = {"action": "answer", "answers": {OUTLINE_IDS[0]: {"choices": [], "text": "主角入山门"}}}


def plan_client(tmp_path, responses=()):
    svc, fake = make_service(tmp_path, responses)
    client = TestClient(create_app(svc))
    nid, base = plan_novel(client)
    return client, fake, nid, base


def card_to_review(client, base):
    """故事卡走到首个 review：start -> 答首卡 -> 追问 done -> 起草。需要预设 [DONE, CARD_DRAFT]。"""
    client.post(f"{base}/start", json={"target": "card"})
    return client.post(f"{base}/reply", json=FUNCTION).json()


def test_get_and_delete_single_card(tmp_path):
    client, _, nid, base = plan_client(tmp_path)
    card_id = client.post(f"{base}/cards", json={"position": "开头", "body": "# 初遇\n林风"}).json()["id"]

    assert client.get(f"{base}/cards/{card_id}").json() == {
        "id": card_id,
        "position": "开头",
        "title": "初遇",
        "body": "# 初遇\n林风",
        "status": "施工中",
    }
    assert client.get(f"{base}/cards/zzz").status_code == 404
    assert client.get(f"{base}/cards/AB").status_code == 400

    assert client.delete(f"{base}/cards/{card_id}").json() == {"ok": True}
    assert client.get(f"{base}/cards/{card_id}").status_code == 404
    assert card_id not in [c["id"] for c in client.get(base).json()["cards"]]
    assert client.delete(f"{base}/cards/{card_id}").status_code == 404
    assert client.delete(f"{base}/cards/AB").status_code == 400


def test_plan_pending_matches_start(tmp_path):
    client, _, nid, base = plan_client(tmp_path)
    assert client.get(f"{base}/pending").json() == {"pending": False}
    started = client.post(f"{base}/start", json={"target": "card"}).json()
    pending = client.get(f"{base}/pending").json()
    assert pending == started
    assert pending["pending"] is True and pending["kind"] == "question" and pending["target"] == "card"


def test_plan_pending_and_reply_on_missing_novel_is_404(tmp_path):
    client = make_client(tmp_path)
    base = f"/api/novels/{'0' * 32}/plan"
    assert client.get(f"{base}/pending").status_code == 404
    assert client.post(f"{base}/reply", json={"action": "skip"}).status_code == 404


def test_plan_reply_invalid_is_400_and_keeps_pause(tmp_path):
    client, _, nid, base = plan_client(tmp_path)
    assert client.post(f"{base}/reply", json={"action": "skip"}).status_code == 400  # 没有进行中的规划
    card = client.post(f"{base}/start", json={"target": "card"}).json()

    for bad in (
        {},
        {"action": "nope"},
        {"action": "skip", "x": 1},
        {"action": "answer", "answers": []},  # 形状不合格
        {"action": "approve"},
        {"action": "retry"},  # 动作不属于问题卡暂停
        {"action": "back_round"},  # 首卡没有上一轮
        {"action": "answer", "answers": {"function": {"choices": ["不存在"], "text": ""}}},  # 选项不在卡里
        {"action": "answer", "answers": {"nope": {"choices": [], "text": "x"}}},  # 问题不在卡里
    ):
        assert client.post(f"{base}/reply", json=bad).status_code == 400, bad
    assert client.get(f"{base}/pending").json() == card  # 坏值没有污染断点


def test_plan_outline_full_flow_over_http(tmp_path):
    client, _, nid, base = plan_client(tmp_path, [DONE, OUTLINE_DRAFT])
    first = client.post(f"{base}/start", json={"target": "outline"}).json()
    assert first["kind"] == "question" and [q["id"] for q in first["card"]["questions"]] == OUTLINE_IDS

    review = client.post(f"{base}/reply", json=STORY).json()
    assert review["pending"] and review["kind"] == "review" and review["target"] == "outline"
    assert review["draft"]["body"] == OUTLINE_DRAFT
    assert client.get(f"{base}/pending").json() == review
    assert client.get(base).json()["outline"] == ""  # 审阅时还没写盘

    assert client.post(f"{base}/reply", json={"action": "approve"}).json() == {"done": True, "target": "outline"}
    assert client.get(base).json()["outline"] == OUTLINE_DRAFT
    assert client.get(f"{base}/pending").json() == {"pending": False}


def test_plan_card_full_flow_with_edit_over_http(tmp_path):
    client, _, nid, base = plan_client(tmp_path, [DONE, CARD_DRAFT])
    client.put(f"{base}/outline", json={"body": "# 卷纲\n第一卷"})
    first = client.post(f"{base}/start", json={"target": "card"}).json()
    assert [q["id"] for q in first["card"]["questions"]] == ["function", "idea"]

    review = client.post(f"{base}/reply", json=FUNCTION).json()
    assert review["kind"] == "review" and review["target"] == "card"
    draft = review["draft"]
    assert set(draft) >= {"id", "position", "body"} and draft["position"] == "卷中部"

    edited = client.post(f"{base}/reply", json={"action": "edit", "body": "# 改后\n新正文"}).json()
    assert edited["kind"] == "review" and edited["draft"]["body"] == "# 改后\n新正文"
    assert edited["draft"]["id"] == draft["id"]
    assert client.get(base).json()["cards"] == []  # 编辑不写盘

    done = client.post(f"{base}/reply", json={"action": "approve"}).json()
    assert done == {"done": True, "target": "card", "id": draft["id"]}
    assert client.get(f"{base}/cards/{draft['id']}").json()["body"] == "# 改后\n新正文"
    assert [c["id"] for c in client.get(base).json()["cards"]] == [draft["id"]]


def test_plan_object_redrafts(tmp_path):
    client, fake, nid, base = plan_client(tmp_path, [DONE, OUTLINE_DRAFT, "# 第一卷\n重写版"])
    client.post(f"{base}/start", json={"target": "outline"})
    client.post(f"{base}/reply", json=STORY)

    r = client.post(f"{base}/reply", json={"action": "object", "feedback": "太平淡"}).json()
    assert r["kind"] == "review" and r["revision"] == 1 and r["draft"]["body"] == "# 第一卷\n重写版"


def test_plan_back_round_from_review_and_first_card(tmp_path):
    client, _, nid, base = plan_client(tmp_path, [DONE, CARD_DRAFT])
    review = card_to_review(client, base)
    assert review["kind"] == "review" and review["can_back"] is True

    back = client.post(f"{base}/reply", json={"action": "back_round"}).json()
    assert back["kind"] == "question" and back["round"] == 0
    assert "function" in back["answers"]  # 答案预填
    assert back["can_back"] is False
    assert client.post(f"{base}/reply", json={"action": "back_round"}).status_code == 400  # 首卡不能再退


def test_plan_discard_then_start_again(tmp_path):
    client, _, nid, base = plan_client(tmp_path)
    client.post(f"{base}/start", json={"target": "card"})
    assert client.post(f"{base}/reply", json={"action": "discard"}).json() == {"done": True, "discarded": True}
    assert client.get(f"{base}/pending").json() == {"pending": False}
    assert client.get(base).json() == {"outline": "", "cards": []}
    assert client.post(f"{base}/start", json={"target": "outline"}).json()["pending"]


def test_plan_error_pause_retry_back_and_discard(tmp_path):
    bad = "没有标签的回复"
    client, fake, nid, base = plan_client(tmp_path, [DONE, bad, bad])
    client.post(f"{base}/start", json={"target": "card"})
    err = client.post(f"{base}/reply", json=FUNCTION).json()
    assert err["pending"] and err["kind"] == "error" and err["target"] == "card" and err["message"]
    assert client.get(f"{base}/pending").json() == err

    fake.refill(CARD_DRAFT)  # 预设用完会从头循环，所以整个换掉
    review = client.post(f"{base}/reply", json={"action": "retry"}).json()
    assert review["kind"] == "review" and review["draft"]["position"] == "卷中部"
    assert client.get(base).json()["cards"] == []

    # 换一次新的规划，再出错一次，试试退回和放弃
    client.post(f"{base}/reply", json={"action": "discard"})
    fake.refill(DONE, bad, bad)
    client.post(f"{base}/start", json={"target": "card"})
    assert client.post(f"{base}/reply", json=FUNCTION).json()["kind"] == "error"
    back = client.post(f"{base}/reply", json={"action": "back_round"}).json()
    assert back["kind"] == "question" and back["round"] == 0 and back["answers"]

    fake.refill(DONE, bad, bad)
    assert client.post(f"{base}/reply", json=FUNCTION).json()["kind"] == "error"
    assert client.post(f"{base}/reply", json={"action": "discard"}).json() == {"done": True, "discarded": True}
    assert client.get(f"{base}/pending").json() == {"pending": False}
    assert client.get(base).json()["cards"] == []


def test_plan_does_not_block_worldbuild(tmp_path):
    client, _, nid, base = plan_client(tmp_path, [DRAFT, NO_ISSUES])
    assert client.post(f"{base}/start", json={"target": "card"}).json()["pending"]

    world = client.post(f"/api/novels/{nid}/worldbuild/start", json={"mode": "quick"}).json()
    assert world["kind"] == "final"
    assert client.get(f"{base}/pending").json()["kind"] == "question"  # 规划的断点还在


# ---- 改名 / 删除小说 ----


def test_rename_novel_over_http(tmp_path):
    client = make_client(tmp_path)
    nid = client.post("/api/novels", json={"title": "旧名"}).json()["novel_id"]
    created = client.get("/api/novels").json()[0]["created_at"]
    assert client.put(f"/api/novels/{nid}", json={"title": " 新名 "}).json() == {"ok": True}
    assert client.get(f"/api/novels/{nid}").json()["title"] == "新名"
    assert client.get("/api/novels").json() == [{"novel_id": nid, "title": "新名", "created_at": created}]


@pytest.mark.parametrize("blank", ["", "   ", "\n\t"])
def test_rename_blank_is_422_and_keeps_title(tmp_path, blank):
    client = make_client(tmp_path)
    nid = client.post("/api/novels", json={"title": "旧名"}).json()["novel_id"]
    assert client.put(f"/api/novels/{nid}", json={"title": blank}).status_code == 422
    assert client.put(f"/api/novels/{nid}", json={}).status_code == 422
    assert client.get(f"/api/novels/{nid}").json()["title"] == "旧名"


def test_rename_and_delete_missing_or_bad_id(tmp_path):
    client = make_client(tmp_path)
    assert client.put("/api/novels/" + "0" * 32, json={"title": "名"}).status_code == 404
    assert client.delete("/api/novels/" + "0" * 32).status_code == 404
    assert client.put("/api/novels/ABC", json={"title": "名"}).status_code == 400
    assert client.delete("/api/novels/ABC").status_code == 400


def test_delete_novel_over_http(tmp_path):
    client = make_client(tmp_path)
    a = client.post("/api/novels", json={"title": "甲"}).json()["novel_id"]
    b = client.post("/api/novels", json={"title": "乙"}).json()["novel_id"]
    client.put(f"/api/novels/{a}/docs/总纲", json={"body": "设定"})
    assert client.delete(f"/api/novels/{a}").json() == {"ok": True}

    assert [n["novel_id"] for n in client.get("/api/novels").json()] == [b]
    assert client.get(f"/api/novels/{a}").status_code == 404
    assert client.delete(f"/api/novels/{a}").status_code == 404
    assert client.get(f"/api/novels/{b}").json()["title"] == "乙"  # 另一本不受影响


def test_delete_keeps_unrelated_files_in_data_root(tmp_path):
    svc = make_service(tmp_path, [])[0]
    client = TestClient(create_app(svc))
    a = client.post("/api/novels", json={"title": "甲"}).json()["novel_id"]
    b = client.post("/api/novels", json={"title": "乙"}).json()["novel_id"]
    (svc.root / "other.txt").write_text("别动", encoding="utf-8")
    assert client.delete(f"/api/novels/{a}").status_code == 200
    assert (svc.root / "other.txt").read_text(encoding="utf-8") == "别动"
    assert (svc.root / b / "novel.json").is_file()


def test_delete_novel_with_pending_world_and_plan_flows(tmp_path):
    client = make_client(tmp_path, [DONE])
    nid, base = world_urls(client)
    assert client.post(f"{base}/start", json={"mode": "detailed"}).json()["pending"]
    assert client.post(f"/api/novels/{nid}/plan/start", json={"target": "outline"}).json()["pending"]
    assert client.get(f"/api/novels/{nid}/plan/pending").json()["pending"]

    assert client.delete(f"/api/novels/{nid}").status_code == 200
    assert client.get(f"/api/novels/{nid}").status_code == 404
    assert client.get(f"/api/novels/{nid}/worldbuild/pending").status_code == 404
    assert client.get(f"/api/novels/{nid}/plan/pending").status_code == 404


# ---- 模型选择 ----


def model_client(tmp_path, google_key="gk"):
    from novel_platform.config import Settings
    from novel_platform.llm import ModelSelector

    s = Settings(
        data_dir=tmp_path,
        deepseek_api_key="dk",
        deepseek_model="deepseek-chat",
        llm_provider="deepseek",
        google_api_key=google_key,
        google_model="gem",
    )
    service, _ = make_service(tmp_path, [])
    return TestClient(create_app(service, models=ModelSelector(s, tmp_path)))


def test_get_model_lists_current_and_options(tmp_path):
    body = model_client(tmp_path).get("/api/model").json()
    assert body["current"] == {"provider": "deepseek", "model": "deepseek-chat", "source": "环境变量"}
    assert [(o["id"], o["has_key"]) for o in body["options"]] == [("deepseek", True), ("google", True)]
    assert all(set(o) == {"id", "label", "has_key", "default_model"} for o in body["options"])


def test_put_model_changes_current(tmp_path):
    c = model_client(tmp_path)
    r = c.put("/api/model", json={"provider": "google", "model": " gem-2 "})
    assert r.status_code == 200
    assert r.json()["current"] == {"provider": "google", "model": "gem-2", "source": "页面选择"}
    assert c.get("/api/model").json()["current"]["model"] == "gem-2"


def test_put_model_errors(tmp_path):
    c = model_client(tmp_path, google_key="")
    assert c.put("/api/model", json={"provider": "google", "model": "m"}).status_code == 400
    assert c.put("/api/model", json={"provider": "openai", "model": "m"}).status_code == 400
    assert c.put("/api/model", json={"provider": "deepseek", "model": "  "}).status_code == 422
    assert c.get("/api/model").json()["current"]["source"] == "环境变量"


def test_model_routes_without_selector_are_400(tmp_path):
    c = make_client(tmp_path)
    assert c.get("/api/model").status_code == 400
    assert c.put("/api/model", json={"provider": "deepseek", "model": "m"}).status_code == 400


def test_static_files_are_revalidated_every_time(tmp_path):
    c = make_client(tmp_path)
    for path in ("/", "/js/app.js"):
        r = c.get(path)
        assert r.status_code == 200 and r.headers["Cache-Control"] == "no-cache"
    etag = r.headers["ETag"]
    r304 = c.get("/js/app.js", headers={"If-None-Match": etag})
    assert r304.status_code == 304 and r304.headers["Cache-Control"] == "no-cache"
    assert c.get("/api/novels").status_code == 200


def test_worldbuild_goto_with_issue_over_http(tmp_path):
    issue = {"doc": "总纲", "problem": "太空泛", "quote": "总纲一稿"}
    client = make_client(tmp_path, [DRAFT, json.dumps({"issues": [issue]})])
    nid, base = world_urls(client)
    assert client.post(f"{base}/start", json={"mode": "quick"}).json()["kind"] == "final"

    r = client.post(f"{base}/reply", json={"action": "goto", "step": "s1", "issue": 0})
    assert r.status_code == 200 and r.json()["issue"] == {**issue, "step": "s1"}

    client.post(f"{base}/reply", json={"action": "cancel"})
    assert client.post(f"{base}/reply", json={"action": "goto", "step": "s1", "issue": 5}).status_code == 400


# ---- 写章：start(chapter)、读章、改状态、删卡、完整流程 ----

SKIP = {"action": "skip"}
APPROVE = {"action": "approve"}


def chapter_client(tmp_path, responses=()):
    """建好小说和一张故事卡；返回 (client, fake, nid, base, 卡编号)。"""
    client, fake, nid, base = plan_client(tmp_path, responses)
    cid = client.post(f"{base}/cards", json={"position": "开头", "body": "# 初见\n卡的正文"}).json()["id"]
    return client, fake, nid, base, cid


def write_one_chapter(client, base, cid):
    client.post(f"{base}/start", json={"target": "chapter", "card_id": cid})
    client.post(f"{base}/reply", json=SKIP)
    return client.post(f"{base}/reply", json=APPROVE)


def test_plan_start_chapter_pauses_with_target_and_card_id(tmp_path):
    client, fake, nid, base, cid = chapter_client(tmp_path)
    r = client.post(f"{base}/start", json={"target": "chapter", "card_id": cid, "idea": "这章写入山"})
    assert r.status_code == 200
    out = r.json()
    assert out["pending"] and out["kind"] == "question" and out["target"] == "chapter" and out["card_id"] == cid
    assert client.get(f"{base}/pending").json() == out
    assert fake.calls == []


def test_plan_start_chapter_validation(tmp_path):
    client, _, nid, base, cid = chapter_client(tmp_path)
    assert client.post(f"{base}/start", json={"target": "chapter"}).status_code == 400  # 缺 card_id
    assert client.post(f"{base}/start", json={"target": "chapter", "card_id": "AB"}).status_code == 400
    assert client.post(f"{base}/start", json={"target": "chapter", "card_id": "zzz"}).status_code == 404
    assert client.get(f"{base}/pending").json() == {"pending": False}  # 被拒的没有留下断点


def test_plan_start_chapter_on_finished_card_is_400_until_reopened(tmp_path):
    client, _, nid, base, cid = chapter_client(tmp_path)
    assert client.put(f"{base}/cards/{cid}/status", json={"status": "已完成"}).status_code == 200
    assert client.post(f"{base}/start", json={"target": "chapter", "card_id": cid}).status_code == 400
    assert client.get(f"{base}/pending").json() == {"pending": False}

    client.put(f"{base}/cards/{cid}/status", json={"status": "施工中"})
    assert client.post(f"{base}/start", json={"target": "chapter", "card_id": cid}).status_code == 200


def test_card_chapters_missing_card_is_404_and_empty_is_list(tmp_path):
    client, _, nid, base, cid = chapter_client(tmp_path)
    assert client.get(f"{base}/cards/zzz/chapters").status_code == 404  # 不能和"还没有章"混成 200
    assert client.get(f"{base}/cards/AB/chapters").status_code == 400
    r = client.get(f"{base}/cards/{cid}/chapters")
    assert r.status_code == 200 and r.json() == []


def test_plan_chapter_full_flow_over_http(tmp_path):
    client, fake, nid, base, cid = chapter_client(tmp_path, [CHAPTER])
    client.post(f"{base}/start", json={"target": "chapter", "card_id": cid})
    review = client.post(f"{base}/reply", json=SKIP).json()
    assert review["kind"] == "review" and review["target"] == "chapter" and review["card_id"] == cid
    assert review["draft"] == {"title": "初入山门", "body": "林风走进青云山，见到了陈玄。"}
    assert client.get(f"{base}/cards/{cid}/chapters").json() == []  # 审阅时还没写盘

    done = client.post(f"{base}/reply", json=APPROVE)
    assert done.json() == {"done": True, "target": "chapter", "card_id": cid, "no": 1}
    assert client.get(f"{base}/pending").json() == {"pending": False}
    assert client.get(f"{base}/cards/{cid}/chapters").json() == [
        {"no": 1, "title": "初入山门", "body": "林风走进青云山，见到了陈玄。"}
    ]
    assert client.get(f"{base}/cards/{cid}").json()["body"] == "# 初见\n卡的正文"  # 卡本身不动


def test_plan_chapter_answer_then_second_chapter_is_numbered_2(tmp_path):
    second = "【标题】再入山门\n【正文】\n第二章正文。"
    client, _, nid, base, cid = chapter_client(tmp_path, [CHAPTER, second])
    write_one_chapter(client, base, cid)
    write_one_chapter(client, base, cid)
    assert [(c["no"], c["title"]) for c in client.get(f"{base}/cards/{cid}/chapters").json()] == [
        (1, "初入山门"),
        (2, "再入山门"),
    ]


def test_plan_chapter_discard_writes_nothing(tmp_path):
    client, _, nid, base, cid = chapter_client(tmp_path, [CHAPTER])
    client.post(f"{base}/start", json={"target": "chapter", "card_id": cid})
    client.post(f"{base}/reply", json=SKIP)
    assert client.post(f"{base}/reply", json={"action": "discard"}).json() == {"done": True, "discarded": True}
    assert client.get(f"{base}/cards/{cid}/chapters").json() == []


def test_plan_chapter_edit_is_400_and_keeps_pause(tmp_path):
    client, _, nid, base, cid = chapter_client(tmp_path, [CHAPTER])
    client.post(f"{base}/start", json={"target": "chapter", "card_id": cid})
    review = client.post(f"{base}/reply", json=SKIP).json()
    assert client.post(f"{base}/reply", json={"action": "edit", "body": "手改"}).status_code == 400
    assert client.get(f"{base}/pending").json() == review


def test_delete_card_route_discards_its_chapter_when_in_review(tmp_path):
    client, _, nid, base, cid = chapter_client(tmp_path, [CHAPTER])
    other = client.post(f"{base}/cards", json={"body": "# 别的\n正文"}).json()["id"]
    client.post(f"{base}/start", json={"target": "chapter", "card_id": cid})
    client.post(f"{base}/reply", json=SKIP)  # 停在审阅

    assert client.delete(f"{base}/cards/{cid}").json() == {"ok": True}
    assert client.get(f"{base}/pending").json() == {"pending": False}  # 写章已放弃，没有残留草稿
    assert client.get(f"{base}/cards/{cid}").status_code == 404
    assert client.get(f"{base}/cards/{cid}/chapters").status_code == 404
    assert (
        client.post(f"{base}/start", json={"target": "chapter", "card_id": other}).status_code == 200
    )  # 可以重新开始规划


def test_delete_other_card_while_chapter_in_progress(tmp_path):
    client, _, nid, base, cid = chapter_client(tmp_path)
    other = client.post(f"{base}/cards", json={"body": "# 别的\n正文"}).json()["id"]
    client.post(f"{base}/start", json={"target": "chapter", "card_id": cid})
    assert client.delete(f"{base}/cards/{other}").json() == {"ok": True}
    assert [c["id"] for c in client.get(base).json()["cards"]] == [cid]
    pending = client.get(f"{base}/pending").json()
    assert pending["pending"] is True and pending["card_id"] == cid  # 进行中的写章不受影响


def test_delete_card_with_chapters_removes_them_too(tmp_path):
    client, _, nid, base, cid = chapter_client(tmp_path, [CHAPTER])
    write_one_chapter(client, base, cid)
    assert client.delete(f"{base}/cards/{cid}").json() == {"ok": True}
    assert client.get(f"{base}/cards/{cid}/chapters").status_code == 404
    assert client.get(base).json()["cards"] == []


def test_put_card_status_roundtrip_and_reopen_allows_writing(tmp_path):
    client, _, nid, base, cid = chapter_client(tmp_path, [CHAPTER])
    assert client.get(f"{base}/cards/{cid}").json()["status"] == "施工中"

    assert client.put(f"{base}/cards/{cid}/status", json={"status": "已完成"}).json() == {"ok": True}
    assert client.get(f"{base}/cards/{cid}").json()["status"] == "已完成"
    assert client.post(f"{base}/start", json={"target": "chapter", "card_id": cid}).status_code == 400

    assert client.put(f"{base}/cards/{cid}/status", json={"status": "施工中"}).json() == {"ok": True}
    assert write_one_chapter(client, base, cid).json()["no"] == 1


def test_put_card_status_errors(tmp_path):
    client, _, nid, base, cid = chapter_client(tmp_path)
    for bad in ({"status": "进行中"}, {"status": ""}, {}):
        assert client.put(f"{base}/cards/{cid}/status", json=bad).status_code == 422, bad
    assert client.put(f"{base}/cards/zzz/status", json={"status": "已完成"}).status_code == 404
    assert client.put(f"{base}/cards/AB/status", json={"status": "已完成"}).status_code == 400
    assert client.get(f"{base}/cards/{cid}").json()["status"] == "施工中"  # 被拒的没有改动


def test_put_card_keeps_finished_status_and_chapters(tmp_path):
    client, _, nid, base, cid = chapter_client(tmp_path, [CHAPTER])
    write_one_chapter(client, base, cid)
    client.put(f"{base}/cards/{cid}/status", json={"status": "已完成"})

    client.put(f"{base}/cards/{cid}", json={"position": "卷末尾", "body": "# 改了\n新正文"})
    card = client.get(f"{base}/cards/{cid}").json()
    assert card["status"] == "已完成" and card["position"] == "卷末尾" and card["title"] == "改了"
    assert [c["status"] for c in client.get(base).json()["cards"]] == ["已完成"]
    assert len(client.get(f"{base}/cards/{cid}/chapters").json()) == 1


def test_get_plan_cards_carry_status_each(tmp_path):
    client, _, nid, base, cid = chapter_client(tmp_path)
    other = client.post(f"{base}/cards", json={"body": "# 另一张\n正文"}).json()["id"]
    client.put(f"{base}/cards/{other}/status", json={"status": "已完成"})
    status = {c["id"]: c["status"] for c in client.get(base).json()["cards"]}
    assert status == {cid: "施工中", other: "已完成"}


def test_chapter_flow_and_worldbuild_do_not_block_each_other(tmp_path):
    client, _, nid, base, cid = chapter_client(tmp_path, [DRAFT, NO_ISSUES])
    assert client.post(f"{base}/start", json={"target": "chapter", "card_id": cid}).json()["pending"]

    world = client.post(f"/api/novels/{nid}/worldbuild/start", json={"mode": "quick"}).json()
    assert world["kind"] == "final"
    pending = client.get(f"{base}/pending").json()
    assert pending["kind"] == "question" and pending["target"] == "chapter"  # 章的断点还在

    assert client.post(f"/api/novels/{nid}/worldbuild/reply", json={"action": "confirm"}).json() == {"done": True}
    assert client.get(f"{base}/pending").json() == pending  # 世界观走完也不动章的断点


# ---- 改卡：start(card_edit)、完整流程 ----

EDIT_DONE = '{"done": true, "card": null, "suggestions": []}'
EDIT_CARD = "【建议位置】\n卷末尾\n【故事卡】\n# 改后\n改后的正文"


def test_plan_start_card_edit_validation(tmp_path):
    client, fake, nid, base, cid = chapter_client(tmp_path)
    assert client.post(f"{base}/start", json={"target": "card_edit", "idea": "改"}).status_code == 400  # 缺 card_id
    assert client.post(f"{base}/start", json={"target": "card_edit", "idea": "改", "card_id": "AB"}).status_code == 400
    assert client.post(f"{base}/start", json={"target": "card_edit", "idea": "改", "card_id": "zzz"}).status_code == 404
    assert client.post(f"{base}/start", json={"target": "card_edit", "idea": "  ", "card_id": cid}).status_code == 400
    assert client.post(f"{base}/start", json={"target": "card_edit", "card_id": cid}).status_code == 400  # 没写意见
    assert client.get(f"{base}/pending").json() == {"pending": False} and fake.calls == []


def test_plan_card_edit_full_flow_over_http_keeps_status_and_chapters(tmp_path):
    client, fake, nid, base, cid = chapter_client(tmp_path, [CHAPTER, EDIT_DONE, EDIT_CARD])
    write_one_chapter(client, base, cid)
    client.put(f"{base}/cards/{cid}/status", json={"status": "已完成"})

    r = client.post(f"{base}/start", json={"target": "card_edit", "card_id": cid, "idea": "结尾改悲剧"})
    out = r.json()
    assert r.status_code == 200 and out["kind"] == "review" and out["target"] == "card_edit" and out["card_id"] == cid
    assert out["draft"] == {"position": "卷末尾", "body": "# 改后\n改后的正文"}
    assert client.get(f"{base}/pending").json() == out
    assert client.get(f"{base}/cards/{cid}").json()["body"] == "# 初见\n卡的正文"  # 审阅时旧卡原样

    done = client.post(f"{base}/reply", json=APPROVE)
    assert done.json() == {"done": True, "target": "card_edit", "card_id": cid}
    assert client.get(f"{base}/pending").json() == {"pending": False}
    assert client.get(f"{base}/cards/{cid}").json() == {
        "id": cid,
        "position": "卷末尾",
        "title": "改后",
        "body": "# 改后\n改后的正文",
        "status": "已完成",
    }
    assert [c["title"] for c in client.get(f"{base}/cards/{cid}/chapters").json()] == ["初入山门"]
    assert [c["id"] for c in client.get(base).json()["cards"]] == [cid]  # 没有多出新卡


def test_plan_card_edit_discard_keeps_old_card(tmp_path):
    client, _, nid, base, cid = chapter_client(tmp_path, [EDIT_DONE, EDIT_CARD])
    client.post(f"{base}/start", json={"target": "card_edit", "card_id": cid, "idea": "改"})
    assert client.post(f"{base}/reply", json={"action": "discard"}).json() == {"done": True, "discarded": True}
    assert client.get(f"{base}/cards/{cid}").json()["body"] == "# 初见\n卡的正文"


def test_plan_card_edit_back_round_shows_first_card_with_opinion(tmp_path):
    client, _, nid, base, cid = chapter_client(tmp_path, [EDIT_DONE, EDIT_CARD])
    client.post(f"{base}/start", json={"target": "card_edit", "card_id": cid, "idea": "结尾改悲剧"})
    v = client.post(f"{base}/reply", json={"action": "back_round"}).json()
    assert v["kind"] == "question" and v["round"] == 0 and v["card_id"] == cid
    assert v["answers"] == {"change": {"choices": [], "text": "结尾改悲剧"}}


def test_plan_card_edit_review_allows_edit_with_position(tmp_path):
    client, _, nid, base, cid = chapter_client(tmp_path, [EDIT_DONE, EDIT_CARD])
    client.post(f"{base}/start", json={"target": "card_edit", "card_id": cid, "idea": "改"})
    r = client.post(f"{base}/reply", json={"action": "edit", "body": "# 手改\n正文", "position": "开头"})
    assert r.status_code == 200 and r.json()["draft"] == {"position": "开头", "body": "# 手改\n正文"}


def test_delete_card_route_discards_its_edit_when_in_review(tmp_path):
    client, _, nid, base, cid = chapter_client(tmp_path, [EDIT_DONE, EDIT_CARD])
    client.post(f"{base}/start", json={"target": "card_edit", "card_id": cid, "idea": "改"})
    assert client.delete(f"{base}/cards/{cid}").json() == {"ok": True}
    assert client.get(f"{base}/pending").json() == {"pending": False}
    assert client.get(f"{base}/cards/{cid}").status_code == 404
