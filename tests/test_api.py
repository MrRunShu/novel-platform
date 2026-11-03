import json

import pytest
from fastapi.testclient import TestClient

from conftest import CHAPTER, make_service
from novel_platform.app import create_app


def make_client(tmp_path, responses=()):
    return TestClient(create_app(make_service(tmp_path, responses)[0]))


def start(client):
    nid = client.post("/api/novels", json={"title": "书"}).json()["novel_id"]
    return nid, f"/api/novels/{nid}/chapters"


def test_create_edit_generate_review_roundtrip(tmp_path):
    client = make_client(tmp_path, [CHAPTER])
    nid = client.post("/api/novels", json={"title": "书"}).json()["novel_id"]
    assert client.get(f"/api/novels/{nid}/docs").json() == {"总纲": "", "主角卡": ""}  # 指导文件里的顺序，没写过的是空串
    assert client.put(f"/api/novels/{nid}/docs/总纲", json={"body": "设定文本"}).json() == {"ok": True}
    assert list(client.get(f"/api/novels/{nid}/docs").json().items()) == [("总纲", "设定文本"), ("主角卡", "")]

    gen = client.post(f"/api/novels/{nid}/chapters/generate", json={}).json()
    assert gen["pending"] and gen["revision"] == 0 and gen["draft"]["title"] == "初入山门"
    assert client.get(f"/api/novels/{nid}").json()["chapters"] == []  # 暂停时没有存
    done = client.post(f"/api/novels/{nid}/chapters/review", json={"action": "approve"}).json()
    assert done["saved"] and done["chapter"]["no"] == 1

    detail = client.get(f"/api/novels/{nid}").json()
    assert set(detail) == {"title", "chapters"} and detail["title"] == "书"
    assert [c["no"] for c in detail["chapters"]] == [1]
    assert client.get(f"/api/novels/{nid}/chapters/1").json()["body"].startswith("林风")


def test_generate_pending_then_approve_over_http(tmp_path):
    client = make_client(tmp_path, [CHAPTER])
    nid, base = start(client)
    assert client.get(f"{base}/pending").json() == {"pending": False}
    gen = client.post(f"{base}/generate", json={}).json()
    pending = client.get(f"{base}/pending").json()
    assert pending == gen and pending["pending"]
    assert client.post(f"{base}/generate", json={}).status_code == 400  # 已有待审阅
    done = client.post(f"{base}/review", json={"action": "approve"}).json()
    assert done["saved"]
    assert client.get(f"{base}/pending").json() == {"pending": False}
    assert [c["no"] for c in client.get(f"/api/novels/{nid}").json()["chapters"]] == [1]


def test_revise_then_discard_over_http(tmp_path):
    client = make_client(tmp_path, [CHAPTER, CHAPTER.replace("初入山门", "再入山门")])
    nid, base = start(client)
    client.post(f"{base}/generate", json={})
    r = client.post(f"{base}/review", json={"action": "revise", "feedback": "改一下"}).json()
    assert r["pending"] and r["revision"] == 1 and r["draft"]["title"] == "再入山门"
    assert client.post(f"{base}/review", json={"action": "discard"}).json() == {"discarded": True}
    assert client.get(f"{base}/pending").json() == {"pending": False}
    assert client.get(f"/api/novels/{nid}").json()["chapters"] == []


def test_generate_on_missing_novel_is_404_even_without_model(tmp_path):
    client = make_client(tmp_path)  # 没有预设响应：若先取模型会得到 502
    assert client.post(f"/api/novels/{'0' * 32}/chapters/generate", json={}).status_code == 404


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
    assert client.post(f"/api/novels/{nid}/chapters/generate", json={}).status_code == 502  # 模型没有预设响应


def test_removed_routes_are_gone(tmp_path):
    client = make_client(tmp_path)
    nid = client.post("/api/novels", json={"title": "书"}).json()["novel_id"]
    for method, path in (
        ("POST", "facts"), ("POST", "facts/confirm"), ("DELETE", "facts/1"),
        ("PUT", "sections/setting"), ("PUT", "sections/characters"),
        ("POST", "seed/accept"), ("POST", "seed/questions"), ("POST", "goals"), ("PUT", "characters"),
    ):
        assert client.request(method, f"/api/novels/{nid}/{path}", json={}).status_code in (404, 405)


def test_review_validation_422_vs_business_400(tmp_path):
    client = make_client(tmp_path, [CHAPTER])
    nid, base = start(client)
    url = f"{base}/review"
    assert client.post(url, json={"action": "discard"}).status_code == 400  # 没有待审阅：400 不是 500
    client.post(f"{base}/generate", json={})
    for bad in (
        {"action": "yes"}, {}, {"action": "revise"}, {"action": "revise", "feedback": "  "},
        {"action": "approve", "accepted": []}, {"action": "approve", "accepted": [0]},  # 多余字段：不再有 accepted
        {"action": "discard", "feedback": "x"},
    ):
        assert client.post(url, json=bad).status_code == 422, bad  # 形状不对在入口拦下
    assert client.get(f"{base}/pending").json()["pending"]  # 坏值没有污染断点
    assert client.post(url, json={"action": "approve"}).json()["saved"]


def test_old_resume_route_and_review_flag_are_gone(tmp_path):
    client = make_client(tmp_path, [CHAPTER])
    nid, base = start(client)
    # 405 而不是 404：/chapters/{no} 是 GET 路由，路径匹配上了但方法不对
    assert client.post(f"{base}/resume", json={"accepted": []}).status_code == 405
    client.post(f"{base}/generate", json={"review": False})  # 多余字段被忽略，仍然暂停
    assert client.get(f"{base}/pending").json()["pending"]


def test_failed_generate_does_not_lock_the_novel_over_http(tmp_path):
    client = make_client(tmp_path, ["不按格式", "不按格式", CHAPTER])
    nid, base = start(client)
    assert client.post(f"{base}/generate", json={}).status_code == 502
    assert client.get(f"{base}/pending").json() == {"pending": False}
    assert client.post(f"{base}/review", json={"action": "discard"}).status_code == 400
    assert client.post(f"{base}/generate", json={}).json()["pending"]


@pytest.mark.parametrize("blank", ["", "   ", "\n\t"])
def test_blank_required_text_is_422(tmp_path, blank):
    client = make_client(tmp_path)
    nid = client.post("/api/novels", json={"title": "书"}).json()["novel_id"]
    assert client.post("/api/novels", json={"title": blank}).status_code == 422


def test_docs_gbk_file_is_400_not_500(tmp_path):
    client = make_client(tmp_path)
    nid = client.post('/api/novels', json={'title': '书'}).json()['novel_id']
    d = tmp_path / nid / '设定'
    d.mkdir()
    (d / '总纲.md').write_bytes('中文设定'.encode('gbk'))
    r = client.get(f'/api/novels/{nid}/docs')
    assert r.status_code == 400
    assert 'UTF-8' in r.json()['detail']


# ---- 世界观补完（conftest 的 GUIDE：一步 s1，写总纲，问题 genre）----

DONE = json.dumps({'done': True, 'card': None, 'suggestions': []})
DRAFT = '【总纲】\n总纲一稿'
NO_ISSUES = json.dumps({'issues': []})
GENRE = {'action': 'answer', 'answers': {'genre': {'choices': ['玄幻'], 'text': ''}}}


def world_urls(client):
    nid = client.post('/api/novels', json={'title': '书'}).json()['novel_id']
    return nid, f'/api/novels/{nid}/worldbuild'


def test_worldbuild_quick_start_returns_final_pause(tmp_path):
    client = make_client(tmp_path, [DRAFT, NO_ISSUES])
    nid, base = world_urls(client)

    r = client.post(f'{base}/start', json={'mode': 'quick', 'idea': '少年修仙'})

    assert r.status_code == 200
    assert r.json()['pending'] and r.json()['kind'] == 'final' and r.json()['issues'] == []
    assert client.get(f'/api/novels/{nid}/docs').json()['总纲'] == '总纲一稿'


def test_worldbuild_detailed_walkthrough_and_pending(tmp_path):
    client = make_client(tmp_path, [DONE, DRAFT, NO_ISSUES])
    nid, base = world_urls(client)
    assert client.get(f'{base}/pending').json() == {'pending': False}

    card = client.post(f'{base}/start', json={'mode': 'detailed'}).json()
    assert card['kind'] == 'question' and card['step'] == 's1' and card['index'] == 0
    assert client.get(f'{base}/pending').json() == card  # 查询返回当前暂停

    review = client.post(f'{base}/reply', json=GENRE).json()
    assert review['kind'] == 'step_review' and review['docs'] == {'总纲': '总纲一稿'}
    assert client.get(f'{base}/pending').json() == review

    final = client.post(f'{base}/reply', json={'action': 'approve'}).json()
    assert final['kind'] == 'final'
    assert client.post(f'{base}/reply', json={'action': 'confirm'}).json() == {'done': True}
    assert client.get(f'{base}/pending').json() == {'pending': False}


def test_worldbuild_start_with_bad_mode_is_400(tmp_path):
    client = make_client(tmp_path)
    nid, base = world_urls(client)
    assert client.post(f'{base}/start', json={'mode': 'fast'}).status_code == 400
    assert client.post(f'{base}/start', json={'mode': 'detailed', 'step': 'nope'}).status_code == 400
    assert client.get(f'{base}/pending').json() == {'pending': False}


def test_worldbuild_invalid_replies_are_400_and_do_not_break_pause(tmp_path):
    client = make_client(tmp_path, [DONE, DRAFT])
    nid, base = world_urls(client)
    assert client.post(f'{base}/reply', json={'action': 'skip'}).status_code == 400  # 没有进行中的补完
    card = client.post(f'{base}/start', json={'mode': 'detailed'}).json()

    for bad in (
        {'action': 'approve'}, {'action': 'confirm'},  # 动作与当前暂停（问题卡）不匹配
        {'action': 'skip', 'x': 1}, {}, {'action': 'answer', 'answers': []},  # 形状不合格：不是 422，而是 400
        {'action': 'back'},  # 第一步不能返回
    ):
        assert client.post(f'{base}/reply', json=bad).status_code == 400, bad
    assert client.get(f'{base}/pending').json() == card  # 坏值没有污染断点
    assert client.post(f'{base}/reply', json=GENRE).json()['kind'] == 'step_review'


def test_worldbuild_on_missing_novel_is_404(tmp_path):
    client = make_client(tmp_path)
    base = f"/api/novels/{'0' * 32}/worldbuild"
    assert client.post(f'{base}/start', json={'mode': 'quick'}).status_code == 404
    assert client.get(f'{base}/pending').status_code == 404
    assert client.post(f'{base}/reply', json={'action': 'skip'}).status_code == 404


def test_worldbuild_goto_save_roundtrip_over_http(tmp_path):
    client = make_client(tmp_path, [DRAFT, NO_ISSUES, NO_ISSUES])
    nid, base = world_urls(client)
    final = client.post(f'{base}/start', json={'mode': 'quick'}).json()
    assert final['kind'] == 'final'

    r = client.post(f'{base}/reply', json={'action': 'goto', 'step': 's1'})
    assert r.status_code == 200
    edit = r.json()
    assert edit['kind'] == 'step_edit' and edit['step'] == 's1' and edit['docs'] == {'总纲': '总纲一稿'}
    assert client.get(f'{base}/pending').json() == edit

    r = client.post(f'{base}/reply', json={'action': 'save', 'docs': {'总纲': '手改总纲'}})
    assert r.status_code == 200 and r.json()['kind'] == 'final'  # 只有一步，保存后直接重新通读
    assert client.get(f'/api/novels/{nid}/docs').json()['总纲'] == '手改总纲'


def test_worldbuild_goto_invalid_step_is_400_and_keeps_pause(tmp_path):
    client = make_client(tmp_path)
    nid, base = world_urls(client)
    card = client.post(f'{base}/start', json={'mode': 'detailed'}).json()

    for bad in (
        {'action': 'goto', 'step': 'nope'},  # 没有这个步骤
        {'action': 'goto', 'step': 's1'},  # s1 还没定稿
        {'action': 'goto'},  # 缺 step
    ):
        assert client.post(f'{base}/reply', json=bad).status_code == 400, bad
    assert client.get(f'{base}/pending').json() == card
