"""章节规划的服务层测试：start_plan、_check_plan_reply、_plan_result。图本身的流程另有测试。"""

import pytest

from conftest import CHAPTER, GUIDE, PLAN_GUIDE, FakeChat, make_service
from novel_platform import storage
from novel_platform.errors import InvalidInput, NotFound
from novel_platform.service import Service


def new_novel(svc):
    nid = storage.create(svc.root, "测试")
    storage.write_docs(svc.root, nid, {"总纲": "总纲内容", "主角卡": "主角内容"}, svc.doc_names)
    return nid


def first_card_ids(target):
    item = next(t for t in PLAN_GUIDE["targets"] if t["id"] == target)
    return [q["id"] for q in item["questions"]]


# ---- start_plan ----


@pytest.mark.parametrize("target, count", [("outline", 3), ("card", 2)])
def test_start_plan_returns_first_card_without_model(tmp_path, target, count):
    svc, fake = make_service(tmp_path, [])
    nid = new_novel(svc)
    r = svc.start_plan(nid, target)
    assert r["pending"] is True and r["kind"] == "question" and r["target"] == target
    assert r["round"] == 0 and r["can_back"] is False
    ids = [q["id"] for q in r["card"]["questions"]]
    assert ids == first_card_ids(target) and len(ids) == count
    assert fake.calls == []


def test_start_plan_accepts_idea(tmp_path):
    svc, fake = make_service(tmp_path, [])
    nid = new_novel(svc)
    assert svc.start_plan(nid, "outline", "一个复仇的故事")["pending"] is True


def test_start_plan_rejects_when_in_progress(tmp_path):
    svc, _ = make_service(tmp_path, [])
    nid = new_novel(svc)
    svc.start_plan(nid, "outline")
    with pytest.raises(InvalidInput, match="正在进行"):
        svc.start_plan(nid, "card")


def test_start_plan_independent_between_novels(tmp_path):
    svc, _ = make_service(tmp_path, [])
    a, b = new_novel(svc), new_novel(svc)
    svc.start_plan(a, "outline")
    assert svc.start_plan(b, "outline")["pending"] is True


def test_start_plan_rejects_bad_target(tmp_path):
    svc, _ = make_service(tmp_path, [])
    nid = new_novel(svc)
    with pytest.raises(InvalidInput, match="target"):
        svc.start_plan(nid, "volume")


def test_start_plan_without_plan_guide(tmp_path):
    fake = FakeChat(responses=[])
    svc = Service(tmp_path, lambda: fake, GUIDE)
    nid = new_novel(svc)
    with pytest.raises(InvalidInput, match="规划指导文件"):
        svc.start_plan(nid, "outline")


def test_plan_checkpoint_kept_and_independent_of_other_flows(tmp_path):
    svc, fake = make_service(tmp_path, [])
    nid = new_novel(svc)
    svc.start_plan(nid, "outline")
    with storage.checkpoints(tmp_path, nid) as cp:
        count = cp.execute("SELECT COUNT(*) FROM checkpoints WHERE thread_id = ?", (f"{nid}:plan",)).fetchone()[0]
    assert count > 0
    assert svc.start_worldbuild(nid, "detailed")["pending"] is True


# ---- _check_plan_reply ----

CARD = {
    "questions": [
        {
            "id": "single",
            "header": "h",
            "question": "q",
            "multi": False,
            "options": [{"label": "A", "description": ""}, {"label": "B", "description": ""}],
        },
        {
            "id": "many",
            "header": "h",
            "question": "q",
            "multi": True,
            "options": [{"label": "X", "description": ""}, {"label": "Y", "description": ""}],
        },
    ]
}
QUESTION = {"kind": "question", "target": "outline", "card": CARD, "can_back": True}
REVIEW_CARD = {"kind": "review", "target": "card", "draft": {"position": "", "body": "x"}, "can_back": True}
REVIEW_OUTLINE = {"kind": "review", "target": "outline", "draft": {"body": "x"}, "can_back": True}
ERROR = {"kind": "error", "target": "card", "can_back": True}

REPLIES = {
    "answer": {"action": "answer", "answers": {"single": {"choices": ["A"], "text": ""}}},
    "skip": {"action": "skip"},
    "back_round": {"action": "back_round"},
    "discard": {"action": "discard"},
    "approve": {"action": "approve"},
    "object": {"action": "object", "feedback": "再改改"},
    "edit": {"action": "edit", "body": "新正文"},
    "retry": {"action": "retry"},
}
KIND_ACTIONS = {
    "question": (QUESTION, {"answer", "skip", "back_round", "discard"}),
    "review": (REVIEW_CARD, {"approve", "object", "edit", "back_round", "discard"}),
    "error": (ERROR, {"retry", "back_round", "discard"}),
}


@pytest.mark.parametrize("kind", list(KIND_ACTIONS))
def test_allowed_actions_pass_and_others_rejected(kind):
    payload, allowed = KIND_ACTIONS[kind]
    for action, reply in REPLIES.items():
        if action in allowed:
            assert Service._check_plan_reply(reply, payload)["action"] == action
        else:
            with pytest.raises(InvalidInput, match="现在只能回复"):
                Service._check_plan_reply(reply, payload)


@pytest.mark.parametrize(
    "reply",
    [
        {"action": "goto", "step": "s1"},
        {"action": "save", "docs": {}},
        {"action": "rest_auto"},
        {"action": "back"},
        {"action": "confirm"},
    ],
)
def test_world_only_actions_rejected(reply):
    for payload in (QUESTION, REVIEW_CARD, ERROR):
        with pytest.raises(InvalidInput, match="回复不合格"):
            Service._check_plan_reply(reply, payload)


def test_answer_checks_against_card():
    check = Service._check_plan_reply
    with pytest.raises(InvalidInput, match="卡片里没有这个问题"):
        check({"action": "answer", "answers": {"nope": {"choices": [], "text": "x"}}}, QUESTION)
    with pytest.raises(InvalidInput, match="选项不在卡片里"):
        check({"action": "answer", "answers": {"single": {"choices": ["Z"]}}}, QUESTION)
    with pytest.raises(InvalidInput, match="单选"):
        check({"action": "answer", "answers": {"single": {"choices": ["A", "B"]}}}, QUESTION)
    assert check({"action": "answer", "answers": {"many": {"choices": ["X", "Y"]}}}, QUESTION)["action"] == "answer"


@pytest.mark.parametrize(
    "payload",
    [
        {**QUESTION, "can_back": False},
        {**REVIEW_CARD, "can_back": False},
        {**ERROR, "can_back": False},
        {k: v for k, v in ERROR.items() if k != "can_back"},
    ],
)
def test_back_round_needs_can_back(payload):
    with pytest.raises(InvalidInput, match="上一轮"):
        Service._check_plan_reply({"action": "back_round"}, payload)


def test_edit_position():
    check = Service._check_plan_reply
    for pos in ("", "开头"):
        assert check({"action": "edit", "body": "b", "position": pos}, REVIEW_CARD)["position"] == pos
    with pytest.raises(InvalidInput, match="位置"):
        check({"action": "edit", "body": "b", "position": "中间"}, REVIEW_CARD)
    with pytest.raises(InvalidInput, match="卷纲"):
        check({"action": "edit", "body": "b", "position": "开头"}, REVIEW_OUTLINE)


def test_edit_without_position_has_no_position_key():
    for payload in (REVIEW_CARD, REVIEW_OUTLINE):
        out = Service._check_plan_reply({"action": "edit", "body": "b"}, payload)
        assert out == {"action": "edit", "body": "b"}
        assert "position" not in out


@pytest.mark.parametrize(
    "reply",
    [
        {},
        {"action": "answer"},
        {"action": "object"},
        {"action": "object", "feedback": "  "},
        {"action": "edit"},
        {"action": "edit", "body": ""},
        {"action": "skip", "extra": 1},
        {"action": "discard", "feedback": "x"},
        "approve",
    ],
)
def test_malformed_reply_rejected(reply):
    for payload in (QUESTION, REVIEW_CARD):
        with pytest.raises(InvalidInput, match="回复不合格"):
            Service._check_plan_reply(reply, payload)


# ---- _plan_result ----


def test_plan_result():
    assert Service._plan_result({"result": {"target": "card", "id": "c1"}}) == {
        "done": True,
        "target": "card",
        "id": "c1",
    }
    assert Service._plan_result({"result": {"target": "outline"}}) == {"done": True, "target": "outline"}
    assert Service._plan_result({"result": {"discarded": True}}) == {"done": True, "discarded": True}


# ---- 写章：start_plan(chapter)、delete_card（连带放弃写章）、edit 被拒 ----

SKIP = {"action": "skip"}
APPROVE = {"action": "approve"}
REVIEW_CHAPTER = {"kind": "review", "target": "chapter", "can_back": True}


def novel_with_card(svc):
    nid = new_novel(svc)
    storage.add_card(svc.root, nid, "abc", "开头", "# 初见\n卡的正文")
    return nid, "abc"


def test_start_plan_chapter_pauses_on_first_card_with_card_id(tmp_path):
    svc, fake = make_service(tmp_path, [])
    nid, cid = novel_with_card(svc)
    r = svc.start_plan(nid, "chapter", "这章写入山", cid)
    assert r["pending"] is True and r["kind"] == "question" and r["target"] == "chapter" and r["card_id"] == cid
    assert fake.calls == []


@pytest.mark.parametrize("card_id", ["", "AB"])
def test_start_plan_chapter_needs_valid_card_id(tmp_path, card_id):
    svc, _ = make_service(tmp_path, [])
    nid, _ = novel_with_card(svc)
    with pytest.raises(InvalidInput):
        svc.start_plan(nid, "chapter", "", card_id)
    assert svc.pending_plan(nid) == {"pending": False}  # 被拒的启动不留断点


def test_start_plan_chapter_missing_card_is_not_found(tmp_path):
    svc, _ = make_service(tmp_path, [])
    nid, _ = novel_with_card(svc)
    with pytest.raises(NotFound):
        svc.start_plan(nid, "chapter", "", "zzz")
    assert svc.pending_plan(nid) == {"pending": False}


def test_start_plan_chapter_rejects_finished_card_until_reopened(tmp_path):
    svc, _ = make_service(tmp_path, [])
    nid, cid = novel_with_card(svc)
    storage.set_card_status(svc.root, nid, cid, "已完成")
    with pytest.raises(InvalidInput, match="已完成"):
        svc.start_plan(nid, "chapter", "", cid)
    assert svc.pending_plan(nid) == {"pending": False}

    storage.set_card_status(svc.root, nid, cid, "施工中")
    assert svc.start_plan(nid, "chapter", "", cid)["pending"] is True


@pytest.mark.parametrize("target", ["outline", "card"])
def test_start_plan_ignores_card_id_for_other_targets(tmp_path, target):
    svc, _ = make_service(tmp_path, [])
    nid = new_novel(svc)
    r = svc.start_plan(nid, target, "", "zzz")  # 卡不存在也不该拦：只有写章才用 card_id
    assert r["pending"] is True and r["target"] == target


def test_chapter_approve_result_has_card_id_and_no(tmp_path):
    svc, _ = make_service(tmp_path, [CHAPTER])
    nid, cid = novel_with_card(svc)
    svc.start_plan(nid, "chapter", "", cid)
    assert svc.reply_plan(nid, SKIP)["kind"] == "review"
    assert svc.reply_plan(nid, APPROVE) == {"done": True, "target": "chapter", "card_id": cid, "no": 1}
    assert storage.read_card_chapters(svc.root, nid, cid)[0]["title"] == "初入山门"


def test_delete_card_discards_its_chapter_when_in_review(tmp_path):
    svc, _ = make_service(tmp_path, [CHAPTER])
    nid, cid = novel_with_card(svc)
    storage.add_card(svc.root, nid, "def", "", "# 别的卡\n正文")
    svc.start_plan(nid, "chapter", "", cid)
    svc.reply_plan(nid, SKIP)  # 停在审阅
    svc.delete_card(nid, cid)

    assert svc.pending_plan(nid) == {"pending": False}  # 写章已放弃，断点和草稿都没了
    assert [c["id"] for c in storage.read_cards(svc.root, nid)] == ["def"]
    assert not (storage._cards_dir(svc.root, nid) / cid).exists()
    assert svc.start_plan(nid, "chapter", "", "def")["pending"] is True  # 可以重新开始规划


def test_delete_card_discards_its_chapter_on_question_pause_too(tmp_path):
    svc, _ = make_service(tmp_path, [])
    nid, cid = novel_with_card(svc)
    svc.start_plan(nid, "chapter", "", cid)
    svc.delete_card(nid, cid)
    assert svc.pending_plan(nid) == {"pending": False}
    assert storage.read_cards(svc.root, nid) == []


def test_delete_card_other_card_is_not_affected_by_chapter_in_progress(tmp_path):
    svc, _ = make_service(tmp_path, [])
    nid, cid = novel_with_card(svc)
    storage.add_card(svc.root, nid, "def", "", "# 别的卡\n正文")
    svc.start_plan(nid, "chapter", "", cid)
    svc.delete_card(nid, "def")
    assert [c["id"] for c in storage.read_cards(svc.root, nid)] == [cid]
    assert svc.pending_plan(nid)["card_id"] == cid  # 进行中的写章不受影响


def test_delete_card_not_blocked_by_card_or_outline_flow(tmp_path):
    svc, _ = make_service(tmp_path, [])
    nid, cid = novel_with_card(svc)
    svc.start_plan(nid, "card")  # 卡的流程里没有 card_id，不能因此误拦
    svc.delete_card(nid, cid)
    assert storage.read_cards(svc.root, nid) == []


def test_delete_card_without_flow_removes_chapter_folder_too(tmp_path):
    svc, _ = make_service(tmp_path, [CHAPTER])
    nid, cid = novel_with_card(svc)
    svc.start_plan(nid, "chapter", "", cid)
    svc.reply_plan(nid, SKIP)
    svc.reply_plan(nid, APPROVE)
    chapter_dir = storage._cards_dir(svc.root, nid) / cid
    assert chapter_dir.is_dir()

    svc.delete_card(nid, cid)
    assert not chapter_dir.exists() and not (storage._cards_dir(svc.root, nid) / f"{cid}.md").exists()


def test_delete_card_missing_is_not_found(tmp_path):
    svc, _ = make_service(tmp_path, [])
    nid = new_novel(svc)
    with pytest.raises(NotFound):
        svc.delete_card(nid, "zzz")


def test_discarding_chapter_flow_unblocks_delete_card(tmp_path):
    svc, _ = make_service(tmp_path, [])
    nid, cid = novel_with_card(svc)
    svc.start_plan(nid, "chapter", "", cid)
    svc.reply_plan(nid, {"action": "discard"})
    svc.delete_card(nid, cid)
    assert storage.read_cards(svc.root, nid) == []


def test_edit_rejected_for_chapter_review():
    with pytest.raises(InvalidInput, match="不能直接修改"):
        Service._check_plan_reply(REPLIES["edit"], REVIEW_CHAPTER)


def test_edit_still_allowed_for_card_and_outline():
    for payload in (REVIEW_CARD, REVIEW_OUTLINE):
        assert Service._check_plan_reply(REPLIES["edit"], payload)["action"] == "edit"


def test_chapter_review_allows_other_review_actions():
    for action in ("approve", "object", "back_round", "discard"):
        assert Service._check_plan_reply(REPLIES[action], REVIEW_CHAPTER)["action"] == action


# ---- 改卡：start_plan(card_edit)、delete_card（连带放弃改卡）、位置编辑 ----

EDIT_DONE = '{"done": true, "card": null, "suggestions": []}'
EDIT_CARD = "【建议位置】\n卷末尾\n【故事卡】\n# 改后\n改后的正文"
REVIEW_CARD_EDIT = {
    "kind": "review",
    "target": "card_edit",
    "draft": {"position": "开头", "body": "x"},
    "can_back": True,
}


def test_start_plan_card_edit_goes_straight_to_review_when_opinion_is_clear(tmp_path):
    svc, fake = make_service(tmp_path, [EDIT_DONE, EDIT_CARD])
    nid, cid = novel_with_card(svc)
    r = svc.start_plan(nid, "card_edit", "结尾改悲剧", cid)
    assert r["pending"] is True and r["kind"] == "review" and r["target"] == "card_edit" and r["card_id"] == cid
    assert r["draft"] == {"position": "卷末尾", "body": "# 改后\n改后的正文"}
    assert svc.reply_plan(nid, APPROVE) == {"done": True, "target": "card_edit", "card_id": cid}
    assert storage.read_card(svc.root, nid, cid)["body"] == "# 改后\n改后的正文"


@pytest.mark.parametrize("card_id", ["", "AB"])
def test_start_plan_card_edit_needs_valid_card_id(tmp_path, card_id):
    svc, fake = make_service(tmp_path, [])
    nid, _ = novel_with_card(svc)
    with pytest.raises(InvalidInput):
        svc.start_plan(nid, "card_edit", "改一下", card_id)
    assert svc.pending_plan(nid) == {"pending": False} and fake.calls == []


def test_start_plan_card_edit_missing_card_is_not_found(tmp_path):
    svc, _ = make_service(tmp_path, [])
    nid, _ = novel_with_card(svc)
    with pytest.raises(NotFound):
        svc.start_plan(nid, "card_edit", "改一下", "zzz")
    assert svc.pending_plan(nid) == {"pending": False}


@pytest.mark.parametrize("idea", ["", "   ", "\n\t"])
def test_start_plan_card_edit_rejects_blank_opinion(tmp_path, idea):
    svc, fake = make_service(tmp_path, [])
    nid, cid = novel_with_card(svc)
    with pytest.raises(InvalidInput, match="怎么改"):
        svc.start_plan(nid, "card_edit", idea, cid)
    assert svc.pending_plan(nid) == {"pending": False} and fake.calls == []


def test_start_plan_card_edit_works_on_finished_card_and_keeps_status(tmp_path):
    svc, _ = make_service(tmp_path, [EDIT_DONE, EDIT_CARD])
    nid, cid = novel_with_card(svc)
    storage.set_card_status(svc.root, nid, cid, "已完成")
    assert svc.start_plan(nid, "card_edit", "改一下", cid)["kind"] == "review"
    svc.reply_plan(nid, APPROVE)
    assert storage.read_card(svc.root, nid, cid)["status"] == "已完成"


def test_start_plan_card_edit_rejects_when_in_progress(tmp_path):
    svc, _ = make_service(tmp_path, [])
    nid, cid = novel_with_card(svc)
    svc.start_plan(nid, "chapter", "", cid)
    with pytest.raises(InvalidInput, match="正在进行"):
        svc.start_plan(nid, "card_edit", "改一下", cid)


def test_delete_card_discards_its_edit_when_in_review(tmp_path):
    svc, _ = make_service(tmp_path, [EDIT_DONE, EDIT_CARD])
    nid, cid = novel_with_card(svc)
    storage.add_card(svc.root, nid, "def", "", "# 别的卡\n正文")
    svc.start_plan(nid, "card_edit", "改一下", cid)  # 停在审阅
    svc.delete_card(nid, cid)
    assert svc.pending_plan(nid) == {"pending": False}
    assert [c["id"] for c in storage.read_cards(svc.root, nid)] == ["def"]


def test_delete_card_discards_its_edit_on_question_pause_too(tmp_path):
    svc, _ = make_service(
        tmp_path,
        [
            '{"done": false, "card": {"questions": [{"id": "q1", "header": "h", "question": "问？", "options": [], "multi": false}]}, "suggestions": []}'
        ],
    )
    nid, cid = novel_with_card(svc)
    assert svc.start_plan(nid, "card_edit", "改一下", cid)["kind"] == "question"
    svc.delete_card(nid, cid)
    assert svc.pending_plan(nid) == {"pending": False}
    assert storage.read_cards(svc.root, nid) == []


def test_delete_card_other_card_is_not_affected_by_edit_in_progress(tmp_path):
    svc, _ = make_service(tmp_path, [EDIT_DONE, EDIT_CARD])
    nid, cid = novel_with_card(svc)
    storage.add_card(svc.root, nid, "def", "", "# 别的卡\n正文")
    svc.start_plan(nid, "card_edit", "改一下", cid)
    svc.delete_card(nid, "def")
    assert [c["id"] for c in storage.read_cards(svc.root, nid)] == [cid]
    assert svc.pending_plan(nid)["card_id"] == cid


def test_position_edit_allowed_for_card_edit_review():
    out = Service._check_plan_reply({"action": "edit", "body": "b", "position": "卷中部"}, REVIEW_CARD_EDIT)
    assert out["position"] == "卷中部"
    with pytest.raises(InvalidInput, match="位置"):
        Service._check_plan_reply({"action": "edit", "body": "b", "position": "中间"}, REVIEW_CARD_EDIT)


def test_position_edit_rejected_when_draft_has_no_position():
    with pytest.raises(InvalidInput, match="没有位置"):
        Service._check_plan_reply({"action": "edit", "body": "b", "position": "开头"}, REVIEW_OUTLINE)
