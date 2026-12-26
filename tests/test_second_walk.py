"""有人扮用户从新书走到写完两章时撞上的：他说过的话没记、记反，做好的东西丢了，说给他听的不对。"""

import builders
import pytest
from conftest import chat_history, chat_session, chat_tools
from fake_models import FakeModels
from fake_story import fault, new, outcome, thought
from fastapi.testclient import TestClient
from test_chapter_update import BAD, CA, PROPOSAL, _failed_chapter
from test_opening import Run, _switch, _to_twist, _two_worlds, clash, said, usual

from novel_platform import deduce, inbox
from novel_platform.api import opening_asks
from novel_platform.app import create_app
from novel_platform.chat import page, todo
from novel_platform.planning import volume_ai
from novel_platform.service import Service
from novel_platform.storage import (
    author_notes,
    chapterstore,
    characters,
    deduction,
    issues,
    route,
    setting_changes,
    volumes,
)

# ---- 他说过的话 ----


def test_an_answer_he_replaced_is_not_passed_on_as_an_idea_for_later(tmp_path):
    run = _two_worlds(tmp_path)
    run.pick("small:雷")
    volume = builders.volume(tmp_path, run.nid)
    run.ai.replies["read_author"] = _switch("twist", "换成欠条那个", choice="small:欠条")
    run.do("said", "换成欠条那个")
    with run.session() as s:
        text = volume_ai.material(s, volumes.read(s, volume), [])
        told = "\n".join(x for _, x in author_notes.told(s, author_notes.KEEP))
    assert "一招雷" not in text and "一招雷" not in told
    assert "以后用" not in text  # 没选的候选也不是他的主意


def test_what_he_does_not_want_is_kept_when_he_changes_his_mind_in_the_same_breath(tmp_path):
    run = _two_worlds(tmp_path)
    run.pick("small:雷")
    run.opening.stop(run.nid)  # 没有问题在等他
    words = "换成欠条那个吧，雷的不要了，读者要骂我"
    run.ai.replies["read_author"] = said(
        ("change", "换成欠条那个", {"slot": "twist", "choice": "small:欠条"}), ("no", "雷的不要了", {"for_book": True})
    )
    heard = run.opening.changed_mind(run.nid, words)
    run.settle()
    assert [x["slot"] for x in heard["revised"]] == ["twist"]
    with run.session() as s:
        assert [x.words for x in author_notes.alive(s, author_notes.NO)] == ["雷的不要了"]
        assert ("还说过", "读者要骂我") in author_notes.told(s, author_notes.KEEP)  # 没归到类的也不丢


def test_he_can_name_another_option_right_after_picking_and_gets_all_of_it(tmp_path):
    run = _two_worlds(tmp_path)
    run.pick("small:雷")
    run.opening.stop(run.nid)
    heard = []

    def read(text):
        heard.append(text)
        return _switch("twist", "还是欠条那个", choice="small:欠条", value="收欠条的")(text)

    run.ai.replies["read_author"] = read
    run.opening.changed_mind(run.nid, "还是欠条那个")
    run.settle()
    assert "选项 small:欠条：主角能收欠条。代价：不能催" in heard[0]
    [twist] = [x for x in run.now["report"]["decided"] if "和别人不一样" in x["title"]]
    assert twist["value"].startswith("主角能收欠条。代价：不能催")


def test_what_he_asks_for_while_the_push_waits_is_kept_on_the_card(tale):
    t = tale({("deduce_think", 1): thought("桥断了", 走向不同=True)})
    job = t.push("ask")
    words = "别写成拖油瓶，让她嘴更贱"
    reply = todo.before_reply(t.svc, t.nid, page.Page(page.CARD, t.card), words, "")
    assert "用 tell_push 记下" in reply
    tell = chat_tools(t.svc, t.nid, f"card:{t.card}", said=words)["tell_push"].func
    assert not tell(words=words)[0].startswith("失败")
    question = t.svc.jobs.read(t.nid, job["id"])["detail"]["question"]
    assert question == job["detail"]["question"]  # 没替他选
    t.answer(job, question["options"][0]["key"])
    assert words in t.teller.heard("deduce_result", 1) and words in t.teller.heard("deduce_think", 2)
    deduce.say(t.svc, t.nid, t.card, "结尾热闹一点")  # 推完了说的也算
    with t.session() as s:
        assert [x["text"] for x in deduction.wishes(s, t.card)] == [words, "结尾热闹一点"]


# ---- 查出来的毛病 ----


def test_every_fault_found_in_a_step_reaches_the_rewrite(tale):
    two = [
        fault("打不了二十六支", "一分钟打不了二十六支", 哪一问="规则"),
        fault("每个只买一支", "每个诡异只买一支", 哪一问="规则"),
    ]
    wrote = outcome("打不了二十六支，每个只买一支", 到了=True)
    t = tale({("deduce_result", 1): wrote, ("review_step", 1): [{"问题": two}, {"问题": two}]}, ends_at=1)
    t.push(steps=1)
    heard = t.teller.heard("deduce_result", 1)
    assert "一分钟打不了二十六支" in heard and "每个诡异只买一支" in heard


def test_faults_that_survive_the_rewrite_are_all_kept(tale):
    two = [fault("一车", "车装不下", 哪一问="规则"), fault("二十六支", "打不了这么多", 哪一问="规则")]
    wrote = outcome("一车卖了二十六支", 到了=True)
    t = tale({("deduce_result", 1): [wrote, wrote], ("review_step", 1): [{"问题": two}, {"问题": two}]}, ends_at=1)
    t.push("ask", steps=1)
    assert [x["text"] for x in t.issues()] == ["车装不下", "打不了这么多"]


def test_solving_one_problem_also_tells_the_others_on_the_same_step(tale):
    t = tale(ends_at=4)
    t.push()
    with t.session() as s:
        step = t.steps[1]["id"]
        first = issues.add(s, "漏洞", "桥早就断了", step_id=step)
        issues.add(s, "漏洞", "他这时没有刀", step_id=step)
    t.wait(deduce.solve(t.svc, t.nid, first, mode="auto"))
    told = "\n".join(text for role, _, text in t.teller.told if role == "deduce_think")
    assert "桥早就断了" in told and "他这时没有刀" in told
    assert t.issues() == []


# ---- 撤销 ----


def test_a_demoted_volume_can_be_brought_back_from_the_conversation(tale):
    t = tale()
    chat_session(t.svc, t.nid, "world")
    client = TestClient(create_app(t.svc))
    url = f"/api/novels/{t.nid}"
    job = client.post(f"{url}/cards/{t.card}/promote", json={"mode": "plain", "name": "渡口"}).json()["job"]
    volume = t.wait(job)["detail"]["volume_id"]
    client.put(f"{url}/volumes/{volume}", json={"ending": "他有了自己的船"})
    client.post(f"{url}/volumes/{volume}/demote", json={"confirm": True})
    assert client.get(f"{url}/volumes/{volume}").status_code == 404
    [row] = [
        x["data"] for x in chat_history(t.svc, t.nid, "world")["messages"]
        if x.get("event") == "done" and x["data"]["title"] == "撤销升级「渡口」"
    ]  # fmt: skip
    assert client.post(f"{url}/changes/{row['change_id']}/undo", json={}).json()["done"]
    back = client.get(f"{url}/volumes/{volume}").json()
    assert (back["name"], back["ending"]) == ("渡口", {"text": "他有了自己的船", "by": "user"})


# ---- 说给他听的 ----


def _service(run) -> Service:
    svc = Service(run.root, FakeModels(lambda: run.ai))
    svc.jobs, svc.opening = run.jobs, run.opening
    return svc


def _shown(run) -> dict:
    """右边那张问题卡：待处理里的那一件，加上开书另带的。"""
    svc = _service(run)
    [item] = [x for x in inbox.listing(svc, run.nid) if x["id"].startswith("open:")]
    return item | opening_asks.more(svc, run.nid, item["id"].partition(":")[2])


def test_he_is_told_which_template_was_picked_for_him_everywhere(tmp_path):
    run = Run(tmp_path, usual(world_match={"choice": "t:road", "why": "一直在路上逃命"}))
    now = run.do("start", "末日里开车逃命")
    if now["step"] == "base":  # 那句话没当成答案，就再说一遍
        run.pick(text="末日里开车逃命")
    card = _shown(run)
    assert [x["text"] for x in card["details"]] == ["末日车队", "一直在路上逃命"] and card["link"] == "template:road"
    svc = _service(run)
    url = f"/api/novels/{run.nid}/world"
    client = TestClient(create_app(svc))
    assert client.get(url).json()["blueprint"]["chosen"] == {"id": "road", "name": "末日车队"}
    told = page.material(svc, run.nid, page.Page(page.WORLD), [])["book"]
    assert "世界模板：末日车队（选好了，设定还没写进书里，选它是因为：一直在路上逃命）" in told
    while run.now["step"] == "branch":
        run.pick(leave="this")
    blueprint = client.get(url).json()["blueprint"]
    assert (blueprint["main"], blueprint["chosen"]) == ("road", None)
    assert "设定已经写进书里" in page.material(svc, run.nid, page.Page(page.WORLD), [])["book"]


def test_he_sees_the_hero_before_being_asked_for_the_last_resort(tmp_path):
    run = Run(tmp_path)
    _to_twist(run)
    run.pick("classic")
    card = _shown(run)
    assert card["title"] == "主角的底牌，选哪一个？"
    assert [x["label"] for x in card["details"]][:2] == ["名字", "介绍"] and card["details"][0]["text"] == "阿岚"
    assert card["link"].startswith("person:")


def test_every_question_of_the_opening_points_at_something_or_at_nothing(tmp_path):
    """「查看」点了要有东西看：每一问指到自己说的那样，没有可看的就不出「查看」。"""
    run = Run(tmp_path, usual(world_check=lambda t: {"clashes": [clash(t, "两条撞了", ["改法甲", "改法乙"])]}))
    now, seen = run.do("start"), {}
    while now["question"]:
        if now["step"] != "base":
            seen[now["step"]] = _shown(run).get("link", "")
        else:
            assert _shown(run)["link"] == "template:"
        first = now["question"]["question"]["options"][0]["id"]
        now = run.pick(first if now["step"] != "base" or not first.startswith("g:") else "g:xh")
    assert seen["branch"] == "template:jp" and seen["twist"] == seen["world_ok"] == "kind:"
    assert seen["clash"].startswith("entry:") and seen["title"] == ""
    assert seen["last_resort"] == seen["hero_ok"] and seen["hero_ok"].startswith("person:")


def test_an_ability_keeps_its_name_beside_how_good_he_is_at_it(tale):
    t = tale()
    with t.session() as s:
        who = t.hero.partition(":")[2]
        characters.add_item(s, who, "能力", "打冰淇淋", setting_changes.OPENING, value="一分钟八支")
        characters.add_item(s, who, "能力", "倒车", setting_changes.OPENING)
    [hero] = TestClient(create_app(t.svc)).get(f"/api/novels/{t.nid}/world").json()["people"]
    items = {x["name"]: x["called"] for x in hero["items"] if x["column"] == "ability"}
    assert items == {"一分钟八支": "打冰淇淋", "倒车": ""}


def test_changing_a_choice_leaves_what_the_event_brought(tale):
    kid = new("豆苗", intro="躲在车底的小孩")
    t = tale({
        ("deduce_think", 1): thought("车底钻出个小孩豆苗", 新东西=[kid]),
        ("deduce_result", 1): outcome("小孩上了车", 新东西=[new("纸条", kind="物品")]),
        ("deduce_result", 3): outcome("豆苗看懂了纸条", 用到=["豆苗", "纸条"]),
    }, ends_at=4)  # fmt: skip
    t.push()
    first, second, *_ = (x["id"] for x in t.steps)
    hit = " ".join(x["text"] for x in deduce.preview(t.root, t.nid, t.card, first, second)["affected"])
    assert "纸条" in hit and "豆苗" not in hit


def test_a_count_that_fell_below_zero_is_not_known_instead_of_negative(tale):
    """第 1 步得了三十支，写完的正文没提；第 2 步卖掉一支，还没写。下一张卡看到的不能是「-1 支」。"""
    t = tale()
    stock = {"who": t.hero, "column": "资源", "name": "冰淇淋", "unit": "支"}
    got, sold = ({"event": what, "changes": [stock | {"delta": n}]} for what, n in (("装了一车", 30), ("卖掉一支", -1)))
    first, _ = builders.steps(t.root, t.nid, t.card, got, sold)
    chapter = builders.chapter(t.root, t.nid, t.card)
    after = builders.card(t.root, t.nid, body="# 下一张\n接着卖")
    with t.session() as s:
        route.set_chapters(s, t.card, {chapter: [first]})
    with t.session() as s:
        [held] = [x for x in route.read(s, after).holdings(0) if x["name"] == "冰淇淋"]
    assert held["amount"] is None


def test_the_report_sends_him_to_where_the_better_ideas_are(tale):
    better = {"漏洞": [], "可以更好": [{"步": "1", **fault("第1件事", "可以更险")}]}
    t = tale({("review_route", 0): better}, ends_at=4)
    chat_session(t.svc, t.nid, "world")
    t.push()
    report = chat_history(t.svc, t.nid, "world")["messages"][-1]["data"]
    assert "在「待处理」里" in report["body"] and report["link"] == f"inbox:{t.card}"


# ---- 写完一章以后的更新没成 ----


@pytest.mark.parametrize("still_bad", [False, True])
def test_a_chapter_whose_changes_were_not_recorded_can_be_tried_again(tmp_path, still_bad):
    svc, model, nid, chapter, _, _ = _failed_chapter(tmp_path)
    body = chapterstore.read_chapter(svc.root, nid, chapter)["body"]
    [item] = [x for x in inbox.listing(svc, nid) if x["id"].startswith("update:")]
    assert item["title"] == "第 1 章的变化没记上" and item["label"] == "没做完" and item["yes"] == "重试"
    assert (item["card_id"], item["link"]) == (CA, f"chapter:{chapter}")
    model.refill(*([BAD] * 3 if still_bad else [PROPOSAL]))
    calls = len(model.calls)
    inbox.act(svc, nid, item["id"], inbox.Reply("yes"))
    builders.finish_jobs(svc, nid)
    left = [x for x in inbox.listing(svc, nid) if x["id"].startswith("update:")]
    assert bool(left) == still_bad and len(model.calls) - calls == (3 if still_bad else 1)  # 只做更新
    assert chapterstore.read_chapter(svc.root, nid, chapter)["body"] == body
