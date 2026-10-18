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
    assert client.put(f"/api/novels/{nid}/sections/setting", json={"body": "设定文本"}).status_code == 200
    assert client.put(f"/api/novels/{nid}/sections/characters", json={"body": "人物文本"}).status_code == 200

    gen = client.post(f"/api/novels/{nid}/chapters/generate", json={}).json()
    assert gen["pending"] and gen["revision"] == 0 and len(gen["draft"]["new_facts"]) == 2
    assert client.get(f"/api/novels/{nid}").json()["chapters"] == []  # 暂停时没有存
    done = client.post(f"/api/novels/{nid}/chapters/review", json={"action": "approve", "accepted": []}).json()
    assert done["saved"] and done["chapter"]["no"] == 1

    detail = client.get(f"/api/novels/{nid}").json()
    state = detail["state"]
    assert (state["title"], state["setting"], state["characters"]) == ("书", "设定文本", "人物文本")
    assert len(state["facts"]) == 2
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
    done = client.post(f"{base}/review", json={"action": "approve", "accepted": [0]}).json()
    assert done["saved"]
    assert client.get(f"{base}/pending").json() == {"pending": False}
    facts = client.get(f"/api/novels/{nid}").json()["state"]["facts"]
    assert [f["confirmed"] for f in facts] == [True, False]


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


def test_broken_novel_db_does_not_break_the_list(tmp_path):
    client = make_client(tmp_path)
    good = client.post("/api/novels", json={"title": "书"}).json()["novel_id"]
    bad = tmp_path / ("1" * 32)
    bad.mkdir()
    (bad / "novel.db").write_bytes(b"not a sqlite file")
    assert [n["novel_id"] for n in client.get("/api/novels").json()] == [good]


def test_errors_map_to_http_status(tmp_path):
    client = make_client(tmp_path)
    assert client.get("/api/novels/" + "0" * 32).status_code == 404
    assert client.get("/api/novels/NOT-VALID-ID").status_code == 400
    nid = client.post("/api/novels", json={"title": "书"}).json()["novel_id"]
    for bad in ("title", "world", "seed", "created_at"):  # 白名单只有 setting、characters
        assert client.put(f"/api/novels/{nid}/sections/{bad}", json={"body": "x"}).status_code == 400
    assert client.post(f"/api/novels/{nid}/chapters/generate", json={}).status_code == 502  # 模型没有预设响应


def test_fact_endpoints_and_removed_routes(tmp_path):
    client = make_client(tmp_path)
    nid = client.post("/api/novels", json={"title": "书"}).json()["novel_id"]
    fact = client.post(f"/api/novels/{nid}/facts", json={"chapter_no": 1, "text": "事实"}).json()
    assert fact["confirmed"]
    assert client.delete(f"/api/novels/{nid}/facts/{fact['id']}").status_code == 200
    assert client.delete(f"/api/novels/{nid}/facts/{fact['id']}").status_code == 404
    for method, path in (("post", "seed/accept"), ("post", "seed/questions"), ("post", "goals"), ("put", "characters")):
        assert getattr(client, method)(f"/api/novels/{nid}/{path}", json={}).status_code in (404, 405)


def test_review_validation_422_vs_business_400(tmp_path):
    client = make_client(tmp_path, [CHAPTER])
    nid, base = start(client)
    url = f"{base}/review"
    assert client.post(url, json={"action": "discard"}).status_code == 400  # 没有待审阅：400 不是 500
    client.post(f"{base}/generate", json={})
    for bad in (
        {"action": "yes"}, {}, {"action": "revise"}, {"action": "revise", "feedback": "  "},
        {"action": "approve", "accepted": ["x"]}, {"action": "discard", "feedback": "x"},
    ):
        assert client.post(url, json=bad).status_code == 422, bad  # 形状不对在入口拦下
    for bad in ([True], ["1"], [1.0]):  # 不能被悄悄转成整数
        assert client.post(url, json={"action": "approve", "accepted": bad}).status_code == 422, bad
    for bad in ([9], [-1]):
        assert client.post(url, json={"action": "approve", "accepted": bad}).status_code == 400  # 越界是业务校验
    assert client.get(f"{base}/pending").json()["pending"]  # 坏值没有污染断点
    assert client.post(url, json={"action": "approve", "accepted": [0, 1]}).json()["saved"]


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
    base = f"/api/novels/{nid}"
    assert client.post("/api/novels", json={"title": blank}).status_code == 422
    assert client.post(f"{base}/facts", json={"chapter_no": 1, "text": blank}).status_code == 422
