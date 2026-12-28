"""tests/fake_app.py（浏览器验收用的假模型服务）能建出来、预置的数据在、脚本回复按角色给。"""

import json
import time

import builders
import fake_app
from fake_story import Teller
from fastapi.testclient import TestClient

from novel_platform.planning import chapters
from novel_platform.storage import (
    cardstore,
    chapterstore,
    chat_sessions,
    lines,
    novels,
    tiers,
)
from novel_platform.writing.check import HARD_LIMIT, han_count


def test_seed_makes_an_untitled_book_with_a_planned_two_chapter_card(tmp_path):
    _, made = fake_app.build(tmp_path)
    nid = made["novel_id"]
    meta = novels.get_meta(tmp_path, nid)
    assert meta["title"] == "" and meta["tags"][0] == "悬疑"
    rows = chapterstore.read_card_chapters(tmp_path, nid, made["card_id"], statuses=chapterstore.CHAPTER_STATUSES)
    assert [c["story"] for c in rows] == list(fake_app.TASKS)


def test_the_app_serves_the_seeded_book(tmp_path):
    app, made = fake_app.build(tmp_path)
    client = TestClient(app)
    assert client.get(f"/api/novels/{made['novel_id']}").json()["tags"][0] == "悬疑"


def _finish(client, url: str, answer) -> dict:
    """等一件后台活结束，返回它最后的样子。"""
    assert answer.status_code == 200, answer.text
    job = answer.json()["job"]
    for _ in range(600):
        [row] = [x for x in client.get(f"{url}/jobs").json()["jobs"] if x["id"] == job["id"]]
        if row["state"] != "running":
            assert row["state"] == "done", row
            return row
        time.sleep(0.05)
    raise AssertionError("一直没结束")


def _chapters(app, made: dict, card_id: str) -> list[dict]:
    root, every = app.state.service.root, chapterstore.CHAPTER_STATUSES
    return chapterstore.read_card_chapters(root, made["novel_id"], card_id, statuses=every)


def test_the_whole_writing_chain_runs_on_the_fake_model(tmp_path):
    """建卡、推几步、分章、写完整张卡（自己改、更新、连读）、交意见改一段、撤销，没有一个请求出错。"""
    app, made = fake_app.build(tmp_path)
    client = TestClient(app)
    book = f"/api/novels/{made['novel_id']}"
    card = f"{book}/cards/{made['route_card']}"
    _finish(client, book, client.post(f"{card}/chapter-plan", json={}))
    row = _finish(client, book, client.post(f"{card}/chapters/write", json={"rest": True}))
    chapters = _chapters(app, made, made["route_card"])
    assert row["detail"]["wrote"] == len(chapters) == 2 and all(c["status"] == "done" for c in chapters)
    work = client.get(f"{book}/chapters/{chapters[0]['id']}/material").json()["work"]
    assert work["thought"] and [x["scope"] for x in work["rounds"]] == ["chapter"]
    assert [x["wrong"] for x in work["rounds"][0]["problems"]] == [True, False] and work["rounds"][0]["skills"]
    works = [client.get(f"{book}/chapters/{c['id']}/material").json()["work"] for c in chapters]
    scopes = {x["scope"] for w in works for x in w["rounds"]}
    assert scopes == {"chapter"}  # 每章都改过，连读没再挑出毛病
    assert all(c["summary"] and not c["update_error"] for c in chapters)

    before = chapters[1]["body"].split("\n\n")[2]
    note = {"chapter_id": chapters[1]["id"], "index": 2, "before": before, "text": "再短一点"}
    done = _finish(client, book, client.post(f"{card}/rework", json={"notes": [note]}))
    [edit] = done["detail"]["result"]["edits"]
    said = {**{k: edit[k] for k in ("chapter_id", "index", "before")}, "value": edit["after"]}
    saved = client.put(f"{card}/paragraphs", json={"edits": [said]})
    assert saved.status_code == 200
    assert _chapters(app, made, made["route_card"])[1]["body"].split("\n\n")[2] == fake_app.FIXED + before
    assert client.post(f"{book}/changes/{saved.json()['change_id']}/undo", json={}).json()["done"]
    assert _chapters(app, made, made["route_card"])[1]["body"] == chapters[1]["body"]


def test_an_overlong_chapter_is_cut_and_one_of_the_two_stays_over_the_limit(tmp_path):
    app, made = fake_app.build(tmp_path)
    client = TestClient(app)
    book = f"/api/novels/{made['novel_id']}"
    card = f"{book}/cards/{made['card_id']}"
    _finish(client, book, client.post(f"{card}/chapters/write", json={"rest": True}))
    lengths = [han_count(c["body"]) for c in _chapters(app, made, made["card_id"])]
    assert lengths[0] <= HARD_LIMIT < lengths[1]


def test_role_of_recognises_the_system_prompts():
    from novel_platform.llm.client import load_prompt

    assert fake_app.role_of(load_prompt("chat_title")) == "chat_title"
    assert fake_app.role_of("不是任何提示词") == ""


# ---- 线和伏笔的预置数据（第 7 轮 ②，给线库三视图、卡页伏笔胶囊的真实页面验收用）----


def _lines_by_name(tmp_path, nid):
    return {r["name"]: r for r in lines.list_lines(tmp_path, nid)}


def test_seed_has_an_open_an_ended_and_an_absent_line_and_two_seeds(tmp_path):
    _, made = fake_app.build(tmp_path)
    got = _lines_by_name(tmp_path, made["novel_id"])
    assert (got["红衣前台"]["absent_chapters"], got["同期入职的老周"]["open"]) == (6, False)
    assert got["查清手册多出的三页"]["open"]
    first, second = builders.all_seeds(tmp_path, made["novel_id"])
    assert (first["closed_chapter_id"], second["closed_chapter_id"]) == (made["past_chapters"][4], None)
    assert second["close_chapter_id"] == made["reveal_chapters"][1]


def test_seed_has_a_suggested_card_without_chapters_and_an_empty_card(tmp_path):
    _, made = fake_app.build(tmp_path)
    nid = made["novel_id"]
    suggested = cardstore.read_card(tmp_path, nid, made["suggested_card"])
    assert (suggested["title"], suggested["pending"]) == ("天台上的手册", cardstore.PENDING_NEW)
    assert chapterstore.chapter_index(tmp_path, nid, made["suggested_card"]) == []
    assert cardstore.read_card(tmp_path, nid, made["empty_card"])["title"] == "空卡"


# ---- 聊天对话列表的预置数据（第 7 轮 ④，给对话列表、查过技巧小字的真实页面验收用）----


def test_seed_has_a_world_and_a_volume_chat_session_and_the_later_one_comes_first(tmp_path):
    app, made = fake_app.build(tmp_path)
    got = chat_sessions.list_sessions(tmp_path, made["novel_id"])
    assert [s["title"] for s in got] == ["女骑士的悲剧", "示例对话"]
    assert got[0]["started_on"] == f"volume:{made['volume']}"


def test_the_volume_session_has_a_find_skills_note_without_the_skill_text(tmp_path):
    app, made = fake_app.build(tmp_path)
    got = app.state.service.chat.history(made["novel_id"], made["volume_session"])
    notes = [m for m in got["messages"] if m["role"] == "event"]
    assert notes == [{"role": "event", "event": "skill_read", "data": {"names": made["skills"]}}]
    flat = json.dumps(got, ensure_ascii=False)
    marker = next(line for line in made["skill_text"].splitlines() if len(line.strip()) >= 12).strip()
    assert marker not in flat  # 技巧原文没有进历史


def test_chatting_in_the_fake_app_works_and_names_the_new_session(tmp_path):
    app, made = fake_app.build(tmp_path)
    client = TestClient(app)
    nid = made["novel_id"]
    new = client.post(f"/api/novels/{nid}/chat-sessions", json={"started_on": "world"}).json()
    sent = client.post(f"/api/novels/{nid}/chat/{new['id']}", json={"page_scope": "world", "text": "你好"})
    blocks = sent.text.split(chr(10) * 2)
    tokens = [json.loads(b.split("data: ", 1)[1]) for b in blocks if b.startswith("event: token")]
    assert sent.status_code == 200 and "假模型" in "".join(t["text"] for t in tokens)  # 回复来自脚本化的假模型

    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and not chat_sessions.get(tmp_path, nid, new["id"])["title"]:
        time.sleep(0.02)
    assert chat_sessions.get(tmp_path, nid, new["id"])["title"].startswith("第")


def test_the_seeded_route_can_be_split_and_split_again(tmp_path):
    app, made = fake_app.build(tmp_path)
    client = TestClient(app)
    url = f"/api/novels/{made['novel_id']}/cards/{made['route_card']}"

    def split():
        assert client.post(f"{url}/chapter-plan", json={}).status_code == 200
        builders.finish_jobs(app.state.service, made["novel_id"])

    split()
    assert [len(c["step_ids"]) for c in client.get(f"{url}/route").json()["chapters"]] == [2, 2]
    split()
    chapters.adopt(app.state.service, made["novel_id"], made["route_card"])
    assert [len(c["step_ids"]) for c in client.get(f"{url}/route").json()["chapters"]] == [1, 1, 1, 1]


# ---- 阶段卡、卷纲和升级、线和伏笔、升档，从接口走一遍 ----


class Walk:
    """一次一次发请求，一个不成就停下。"""

    def __init__(self, tmp_path) -> None:
        fake_app._teller = Teller()  # 同一个进程里，别的测试可能换过它
        self.app, self.made = fake_app.build(tmp_path)
        self.client, self.svc = TestClient(self.app), self.app.state.service
        self.nid = self.made["novel_id"]
        self.svc.jobs.on_done = self.svc.chat.report  # 完全不问的，推完不接着分章

    def __call__(self, method: str, path: str, body=None):
        r = self.client.request(method, f"/api/novels/{self.nid}{path}", json=body)
        assert r.status_code == 200, (method, path, r.text)
        builders.finish_jobs(self.svc, self.nid)
        return r.json()

    def answer(self, kind: str, body: dict) -> dict:
        """答待处理里那一类（编号冒号前面那一截）的头一件。"""
        item = next(x for x in self("GET", "/inbox") if x["id"].startswith(f"{kind}:"))
        return self("POST", f"/inbox/{item['id']}/act", body)

    def job(self, made: dict) -> dict:
        found = self.svc.jobs.read(self.nid, made["job"]["id"])
        assert found["state"] in ("done", "waiting"), found["error"]
        return found


def test_stages_volumes_lines_and_tiers_can_be_walked_through_over_http(tmp_path):
    go = Walk(tmp_path)
    card = go("POST", "/cards", {"body": "# 十三楼\n电梯停在不该停的地方"})["id"]
    on_card = f"/cards/{card}"

    # 推完，归好阶段
    aims = {"key": "yes", "mode": "auto", "origin": "电梯停了", "ending": "回到大厅", "pace": "tense"}
    go.job(go("POST", f"/inbox/push:{card}/act", aims))
    route = go("GET", on_card + "/route")
    assert [x["name"] for x in route["stages"]] == ["名称1"]
    steps = [x["id"] for x in route["steps"]]

    # 拆、调范围、合、归、改字、认下、撤
    split = go("POST", on_card + "/stages/split", {"step_id": steps[4]})
    first, second = (x["id"] for x in go("GET", on_card + "/route")["stages"])
    go("POST", f"/stages/{first}/range", {"first": 1, "last": 6})
    go("POST", on_card + "/stages/group", {"step_ids": steps[2:4]})
    go("POST", f"/stages/{second}/merge")
    go("PUT", f"/stages/{first}", {"name": "停在十三楼", "est_chapters": 3})
    go("POST", f"/stages/{first}/confirm")
    assert go("GET", on_card + "/route")["stages"][0]["name"] == "停在十三楼"
    assert split["change_id"] and split["job"]

    # 两个阶段之间写一件事；重推一个阶段
    last = go("GET", on_card + "/route")["stages"][-1]["id"]
    go("PUT", f"/stages/{last}", {"lead_in": "前台的电话响了"})
    go.job(go("POST", f"/stages/{last}/repush", {"mode": "auto", "keep_lead": False}))

    # 梗概展开、改、再展开、不要、采纳
    job = go.job(go("POST", on_card + "/stages/expand", {"premise": "他把名册带回家"}))
    premise = job["detail"]["stage_id"]
    draft = go("GET", on_card + "/route")["drafts"]
    go("PUT", f"/stages/{draft['stages'][0]['id']}", {"name": "带回家"})
    go("PUT", f"{on_card}/steps/{draft['steps'][0]['id']}", {"event": "名册在包里翻页"})
    go("DELETE", f"/stages/{premise}/draft")
    go.job(go("POST", on_card + "/stages/expand", {"stage_id": premise, "ask": "短一点"}))
    go.job(go("POST", f"/stages/{premise}/draft/accept", {"mode": "auto"}))
    assert go("GET", on_card + "/route")["drafts"] == {"stages": [], "steps": []}

    # 建卷：三问
    made = go("POST", "/volumes", {"premise": "他在公司熬过第一个月"})
    volume = f"/volumes/{made['id']}"
    for text in ("他拿到离职单", "谁在写名册", "拿到了，但不想走了"):
        go.answer("volume", {"key": "own", "text": text})
    page = go("GET", volume)
    assert (page["ending"], page["plan"]["question"]) == ({"text": "他拿到离职单", "by": "user"}, None)
    assert page["plan"]["job"]["detail"]["told"]
    go("PUT", volume, {"name": "第一个月", "ending": "他撕了离职单"})
    go("POST", "/card-ideas", {"volume_id": made["id"]})

    # 升级为卷：一问，再撤销升级
    assert go("GET", on_card + "/promote")["keeps"]
    job = go.job(go("POST", on_card + "/promote", {"name": "十三楼"}))
    job = go.job(go("POST", f"/inbox/ask:{job['detail']['question']['id']}/act", {"key": "o1"}))
    page = go("GET", f"/volumes/{job['detail']['volume_id']}")
    assert (page["name"], page["can_demote"], page["cards"][0]["id"]) == ("十三楼", True, card)
    go("POST", f"/volumes/{page['id']}/demote", {"confirm": True})

    # 线库：预置的书里线、伏笔、候选都有
    board = go("GET", "/lines")
    assert [len(board[k]) for k in ("lines", "pending", "candidates", "seeds")] == [3, 1, 1, 2]
    go("POST", f"/pending/{board['pending'][0]['id']}/accept")
    go("POST", f"/lines/{board['candidates'][0]['id']}/use", {"where": f"card:{card}"})
    line = go("POST", "/lines", {"name": "名册的主人", "step_ids": steps[:1]})["id"]
    go("PUT", f"/steps/{steps[1]}/lines", {"kind": "hit", "line_id": line})
    go("POST", f"/lines/{line}/end", {"step_id": steps[0]})
    go("POST", f"/lines/{line}/merge", {"into": board["lines"][0]["id"]})
    seed = go("POST", "/seeds", {"text": "电梯按钮少一个", "chapter_no": board["progress"]["last"]})["id"]
    go("POST", f"/seeds/{seed}/close", {"chapter_no": board["progress"]["last"], "text": "找到了那个按钮"})

    # 升档
    who = f"person:{go.made['hero']}"
    issue = builders.do(go.svc.root, go.nid, tiers.suggest, card, who, "主角", "全书都跟着他")
    go("POST", f"/inbox/issue:{issue}/act", {"key": "raise"})
    assert next(x for x in go("GET", "/world")["people"] if x["id"] == go.made["hero"])["tier"] == "lead"


# ---- 聊天的脚本 ----


def test_the_chat_script_fills_in_the_volume_plan(tmp_path):
    app, made = fake_app.build(tmp_path)
    client, svc = TestClient(app), app.state.service
    nid, volume = made["novel_id"], made["volume2"]
    scope = f"volume:{volume}"
    new = client.post(f"/api/novels/{nid}/chat-sessions", json={"started_on": scope}).json()
    chat_sessions.set_title(tmp_path, nid, new["id"], "测试")
    sent = client.post(f"/api/novels/{nid}/chat/{new['id']}", json={"page_scope": scope, "text": "补齐卷纲"})
    names = [b.split("\n", 1)[0].removeprefix("event: ") for b in sent.text.split("\n\n") if b]
    assert "started" in names and "error" not in names
    builders.finish_jobs(svc, nid)
    assert client.get(f"/api/novels/{nid}/volumes/{volume}").json()["ending"]["by"] == "ai"
    told = [x for x in svc.chat.history(nid, new["id"])["messages"] if x.get("event") == "report"]
    assert told[-1]["data"]["title"] == "卷纲写好了"


def test_the_review_cards_show_one_of_every_kind_and_every_button_works(tmp_path):
    """做审核页面用的两张卡：五类都有；停下的能接着审，意见能改，改过的能换回来，四种改图都能采纳。"""
    app, made = fake_app.build(tmp_path)
    client, book = TestClient(app), f"/api/novels/{made['novel_id']}"
    svc = app.state.service
    cards = fake_app.seed_review(svc, made["novel_id"])

    def waiting(card: str, kind: str = "") -> list[dict]:
        rows = client.get(f"{book}/inbox", params={"card": cards[card]}).json()
        return [x for x in rows if x["id"].startswith(kind)]

    def act(item: dict, key: str, **body) -> None:
        got = client.post(f"{book}/inbox/{item['id']}/act", json={"key": key, **body})
        assert got.status_code == 200, got.text
        builders.finish_jobs(svc, made["novel_id"])

    assert {x["kind"] for x in waiting("five_card")} == {"error", "decision", "issue", "new", "tip"}
    act(waiting("five_card", "job:")[0], "yes")
    assert waiting("five_card", "job:") == []

    client.post(f"{book}/stages/{cards['review_stage']}/end")
    builders.finish_jobs(svc, made["novel_id"])
    url = f"{book}/cards/{cards['review_card']}/reviews"
    [review] = client.get(url).json()
    assert (review["state"], len(review["chapters"]), len(review["fixes"])) == ("done", 4, 1)
    assert {x["op"] for x in review["ideas"]} == {"add", "drop", "merge", "turn"}
    where = {k: review["fixes"][0][k] for k in ("chapter_id", "round", "index")}
    assert client.post(f"{book}/reviews/{review['id']}/back", json=where).status_code == 200
    act(waiting("review_card", "map:")[0], "revise", text="让老周教他认钥匙")
    assert "让老周教他认钥匙" in "".join(x["body"] for x in waiting("review_card", "map:"))
    for op in ("turn", "merge", "merge"):
        act(next(x for x in waiting("review_card", "map:") if x["idea"]["op"] == op), "yes")
    left = {x["idea"]["op"]: x for x in waiting("review_card", "map:")}
    assert "add" in left and not {"drop", "merge"} & left.keys()  # 要删的那一章已经合没了；合好的是新稿，又审了一次
    act(left["add"], "yes")
    assert client.get(f"{book}/next", params={"card": cards["review_card"]}).json()["kind"] == "write"


def test_a_chapter_goes_from_the_premise_to_the_text_and_an_opinion(tmp_path):
    """建卡 → 梗概里的新内容 → 阶段卡 → 空框 → 补完给看（起了名、太满）→ 开写 → 写好了 → 提意见 → 采用。"""
    app, made = fake_app.build(tmp_path)
    client, book, svc = TestClient(app), f"/api/novels/{made['novel_id']}", app.state.service

    def call(method: str, path: str, body: dict | None = None) -> dict:
        got = client.request(method, f"{book}{path}", json=body)
        assert got.status_code == 200, got.text
        builders.finish_jobs(svc, made["novel_id"])
        return got.json()

    card = call("POST", "/cards", {"body": "# 收租\n\n## 核心\n「沈岩」替老板去「盐帮」收租"})["id"]

    def waiting(kind: str) -> dict:
        [item] = [x for x in call("GET", f"/inbox?card={card}") if x["type"] == kind]
        return item

    def act(item: dict, key: str = "yes", **body) -> dict:
        return call("POST", f"/inbox/{item['id']}/act", {"key": key, **body})

    call("POST", f"/cards/{card}/outline", {"kind": "stage"})
    item = waiting("newcomers")
    assert [(x["kind"], x["name"], x["named"]) for x in item["things"]] == [
        ("人物", "沈岩", True),
        ("势力", "盐帮", True),
        ("人物", "老板", False),
    ]
    act(item, body={"things": [{"id": item["things"][0]["id"], "do": "build"}]})
    act(waiting("stage_card"))
    assert call("GET", f"/cards/{card}/box")["own"] == ""
    own = "他去见另一个领主。两个人谈崩了。他放火烧仓。天亮前他跑了。"
    call("POST", f"/cards/{card}/outline", {"kind": "brief", "box": {"own": own}})
    item = waiting("chapter_brief")
    assert item["draft"]["body"]["split"] and item["draft"]["body"]["names"][0]["said"] == "另一个领主"
    act(item, "redo", text="开头紧一点")
    item = waiting("chapter_brief")
    assert item["draft"]["body"]["changed"][0]["wish"] == "开头紧一点"
    chapter = act(item, body={"names": [{"name": "顾长川", "to": "顾长安"}], "only_first": False})["chapter_id"]
    assert "顾长安" in call("GET", f"/cards/{card}/route")["chapters"][0]["story"]
    done = call("GET", f"/chapters/{chapter}/finished")
    assert done["checks"] and done["fixes"]
    call("POST", f"/cards/{card}/rework", {"notes": [{"chapter_id": chapter, "text": "再紧张一点"}]})
    item = next(x for x in call("GET", f"/inbox?card={card}") if x["id"].startswith("rework:"))
    assert len(item["edits"]) == 2
    assert act(item, picks=[item["edits"][0]["id"]])["change_id"]
