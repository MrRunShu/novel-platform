"""世界观补完流程的测试：只按契约写（Service.start_worldbuild / pending_worldbuild / reply_worldbuild），
模型用 conftest 的 FakeChat 按顺序给回复，fake.calls 记录每次调用的 (系统提示词, 用户消息)。

测试用指导文件：两份文件（总纲、主角卡），三步：
  s1 写 总纲（问题 genre，两个单选项）
  s2 写 主角卡（问题 hero，自由回答）
  s3 写 总纲 和 主角卡（问题 cost，自由回答）；max_rounds = 2。
"""

import json

import pytest

from conftest import FakeChat
from novel_platform import storage
from novel_platform.errors import InvalidInput
from novel_platform.parsing import parse_guide
from novel_platform.service import Service
from novel_platform.worldbuild_graph import start_input


def _q(qid, header, options=()):
    return {
        "id": qid,
        "header": header,
        "question": f"{header}是什么？",
        "multi": False,
        "options": [{"label": label, "description": f"{label}的说明"} for label in options],
    }


WORLD_GUIDE = parse_guide(
    json.dumps(
        {
            "docs": [{"name": "总纲", "spec": "全书的方向"}, {"name": "主角卡", "spec": "主角的样子"}],
            "steps": [
                {
                    "id": "s1",
                    "title": "故事核",
                    "docs": ["总纲"],
                    "questions": [_q("genre", "题材", ["玄幻", "仙侠"])],
                    "required": [],
                },
                {
                    "id": "s2",
                    "title": "主角",
                    "docs": ["主角卡"],
                    "questions": [_q("hero", "主角")],
                    "required": ["hero"],
                },
                {
                    "id": "s3",
                    "title": "收束",
                    "docs": ["总纲", "主角卡"],
                    "questions": [_q("cost", "代价")],
                    "required": [],
                },
            ],
            "max_rounds": 2,
        },
        ensure_ascii=False,
    )
)
NAMES = ["总纲", "主角卡"]


# ---- 模型回复的小辅助 ----


def followup_done():
    return json.dumps({"done": True, "card": None, "suggestions": []}, ensure_ascii=False)


def followup_card(qid="more"):
    return json.dumps({"done": False, "card": {"questions": [_q(qid, "追问")]}, "suggestions": []}, ensure_ascii=False)


def draft_reply(**docs):
    return "\n".join(f"【{name}】\n{text}" for name, text in docs.items())


def review_reply(issues=()):
    return json.dumps({"issues": list(issues)}, ensure_ascii=False)


D1 = draft_reply(总纲="总纲一稿")
D2 = draft_reply(主角卡="主角一稿")
D3 = draft_reply(总纲="总纲终稿", 主角卡="主角终稿")
BAD = "这不是约定的格式"


# ---- 回复和环境的辅助 ----


def ans(qid, text="随便写点"):
    return {"action": "answer", "answers": {qid: {"choices": [], "text": text}}}


ANSWER = {
    "s1": {"action": "answer", "answers": {"genre": {"choices": ["玄幻"], "text": "偏黑暗"}}},
    "s2": ans("hero"),
    "s3": ans("cost"),
}
APPROVE = {"action": "approve"}
CONFIRM = {"action": "confirm"}
RETRY = {"action": "retry"}


def make_world_service(tmp_path, responses, guide=None):
    fake = FakeChat(responses=list(responses))
    return Service(tmp_path, lambda: fake, guide or WORLD_GUIDE), fake


def new_novel(svc, **docs):
    nid = storage.create(svc.root, "测试")
    if docs:
        storage.write_docs(svc.root, nid, docs, svc.doc_names)
    return nid


def disk(tmp_path, nid):
    return storage.read_docs(tmp_path, nid, NAMES)


def checkpoint_rows(tmp_path, nid, thread):
    with storage.checkpoints(tmp_path, nid) as cp:
        return cp.execute("SELECT COUNT(*) FROM checkpoints WHERE thread_id=?", (thread,)).fetchone()[0]


def run_detailed_step(svc, nid, step, r_question):
    """一步走完：对固定卡作答 -> 追问判断完成 -> 起草 -> 返回 step_review 暂停。"""
    assert r_question["kind"] == "question" and r_question["step"] == step
    return svc.reply_worldbuild(nid, ANSWER[step])


# ---- 快速模式 ----


def test_quick_mode_writes_every_step_and_stops_at_final(tmp_path):
    svc, fake = make_world_service(tmp_path, [D1, D2, D3, review_reply()])
    nid = new_novel(svc)

    r = svc.start_worldbuild(nid, "quick", "一个少年修仙的故事")

    assert r["pending"] and r["kind"] == "final" and r["issues"] == []
    assert len(fake.calls) == 4  # 三步各起草一次 + 通读一次，不发问题卡、不追问
    assert disk(tmp_path, nid) == {"总纲": "总纲终稿", "主角卡": "主角终稿"}  # 后一步覆盖前一步
    assert "一个少年修仙的故事" in fake.calls[0][1]
    assert "总纲一稿" in fake.calls[1][1]  # 第二步起草时，第一步已写盘的内容进了模型输入
    assert svc.pending_worldbuild(nid)["kind"] == "final"


def test_quick_mode_with_empty_idea(tmp_path):
    svc, fake = make_world_service(tmp_path, [D1, D2, D3, review_reply()])
    nid = new_novel(svc)
    r = svc.start_worldbuild(nid, "quick", "")
    assert r["kind"] == "final" and len(fake.calls) == 4
    assert disk(tmp_path, nid)["主角卡"] == "主角终稿"


def test_quick_mode_default_idea_argument(tmp_path):
    svc, _ = make_world_service(tmp_path, [D1, D2, D3, review_reply()])
    assert svc.start_worldbuild(new_novel(svc), "quick")["kind"] == "final"


# ---- 详细模式：完整流程 ----


def test_detailed_full_flow(tmp_path):
    svc, fake = make_world_service(
        tmp_path,
        [
            followup_done(),
            D1,
            followup_done(),
            D2,
            followup_done(),
            D3,
            review_reply(),
        ],
    )
    nid = new_novel(svc)

    r = svc.start_worldbuild(nid, "detailed")
    assert r["pending"] and r["kind"] == "question" and r["step"] == "s1" and r["index"] == 0 and r["total"] == 3
    assert [q["id"] for q in r["card"]["questions"]] == ["genre"]  # 固定卡来自指导文件
    assert fake.calls == []  # 固定问题卡不调模型

    r = svc.reply_worldbuild(nid, ANSWER["s1"])
    assert r["kind"] == "step_review" and r["step"] == "s1"
    assert r["docs"] == {"总纲": "总纲一稿"} and isinstance(r["suggestions"], list)
    assert len(fake.calls) == 2  # followup + 起草
    assert disk(tmp_path, nid) == {"总纲": "", "主角卡": ""}  # 审阅前磁盘上没有新稿

    r = svc.reply_worldbuild(nid, APPROVE)
    assert disk(tmp_path, nid)["总纲"] == "总纲一稿"  # 同意后才写盘
    assert r["kind"] == "question" and r["step"] == "s2" and r["index"] == 1
    assert len(fake.calls) == 2  # 下一步先发固定卡，不调模型

    r = run_detailed_step(svc, nid, "s2", r)
    assert r["kind"] == "step_review" and r["docs"] == {"主角卡": "主角一稿"}
    r = svc.reply_worldbuild(nid, APPROVE)
    r = run_detailed_step(svc, nid, "s3", r)
    assert r["kind"] == "step_review" and r["docs"] == {"总纲": "总纲终稿", "主角卡": "主角终稿"}
    assert disk(tmp_path, nid)["总纲"] == "总纲一稿"  # 第三步没同意之前，还是第一步的稿

    r = svc.reply_worldbuild(nid, APPROVE)  # 最后一步写盘后通读
    assert r["pending"] and r["kind"] == "final" and r["issues"] == []
    assert disk(tmp_path, nid) == {"总纲": "总纲终稿", "主角卡": "主角终稿"}
    assert len(fake.calls) == 7

    assert svc.reply_worldbuild(nid, CONFIRM) == {"done": True}
    assert svc.pending_worldbuild(nid) == {"pending": False}


def test_final_payload_carries_issues(tmp_path):
    issue = {"doc": "总纲", "problem": "和主角卡矛盾", "quote": "总纲终稿"}
    svc, _ = make_world_service(tmp_path, [D1, D2, D3, review_reply([issue])])
    r = svc.start_worldbuild(new_novel(svc), "quick", "")
    assert r["issues"] == [{**issue, "step": "s1"}]  # 通读问题带上「该回哪一站改」，总纲第一个属于 s1


# ---- 追问 ----


def test_followup_card_pauses_again_and_answer_leads_to_draft(tmp_path):
    svc, fake = make_world_service(tmp_path, [followup_card("more"), followup_done(), D1])
    nid = new_novel(svc)
    svc.start_worldbuild(nid, "detailed")

    r = svc.reply_worldbuild(nid, ANSWER["s1"])
    assert r["kind"] == "question" and r["step"] == "s1"
    assert [q["id"] for q in r["card"]["questions"]] == ["more"]  # 追问卡来自模型
    assert len(fake.calls) == 1

    r = svc.reply_worldbuild(nid, ans("more"))
    assert r["kind"] == "step_review" and r["docs"] == {"总纲": "总纲一稿"}
    assert len(fake.calls) == 3


def test_followup_stops_when_rounds_reach_max(tmp_path):
    # max_rounds=2：两张追问卡之后不再调 followup，直接起草
    svc, fake = make_world_service(tmp_path, [followup_card("a"), followup_card("b"), D1])
    nid = new_novel(svc)
    svc.start_worldbuild(nid, "detailed")
    assert svc.reply_worldbuild(nid, ANSWER["s1"])["card"]["questions"][0]["id"] == "a"
    assert svc.reply_worldbuild(nid, ans("a"))["card"]["questions"][0]["id"] == "b"

    r = svc.reply_worldbuild(nid, ans("b"))

    assert r["kind"] == "step_review" and r["docs"] == {"总纲": "总纲一稿"}
    assert len(fake.calls) == 3  # 两次追问 + 一次起草，没有第三次追问


def test_followup_cap_with_missing_required_adds_missing_suggestion(tmp_path):
    # 一步三道题，必需 hero 和 cost；max_rounds=1：追问一轮后到上限，程序自己生成「还缺：…」
    guide = parse_guide(
        json.dumps(
            {
                "docs": [{"name": "总纲", "spec": "全书的方向"}],
                "steps": [
                    {
                        "id": "s1",
                        "title": "故事核",
                        "docs": ["总纲"],
                        "required": ["hero", "cost"],
                        "questions": [_q("genre", "题材", ["玄幻"]), _q("hero", "主角"), _q("cost", "代价")],
                    }
                ],
                "max_rounds": 1,
            },
            ensure_ascii=False,
        )
    )
    svc, fake = make_world_service(tmp_path, [followup_card("a"), D1], guide)
    nid = new_novel(svc)
    svc.start_worldbuild(nid, "detailed")
    r = svc.reply_worldbuild(nid, ANSWER["s1"])
    assert r["kind"] == "question" and r["card"]["questions"][0]["id"] == "a"

    r = svc.reply_worldbuild(nid, ans("a"))

    assert r["kind"] == "step_review" and r["docs"] == {"总纲": "总纲一稿"}
    assert r["suggestions"] == ["还缺：主角、代价"]
    assert len(fake.calls) == 2  # 一次追问 + 一次起草，到上限后没有再追问


def test_rounds_reset_for_next_step(tmp_path):
    svc, fake = make_world_service(tmp_path, [followup_card("a"), followup_card("b"), D1, followup_done(), D2])
    nid = new_novel(svc)
    svc.start_worldbuild(nid, "detailed")
    svc.reply_worldbuild(nid, ANSWER["s1"])
    svc.reply_worldbuild(nid, ans("a"))
    svc.reply_worldbuild(nid, ans("b"))
    svc.reply_worldbuild(nid, APPROVE)

    r = svc.reply_worldbuild(nid, ANSWER["s2"])

    assert r["kind"] == "step_review" and r["step"] == "s2"
    assert len(fake.calls) == 5  # 新的一步又可以先调 followup


# ---- skip / rest_auto / back ----


@pytest.mark.parametrize(
    "empty",
    [
        {"action": "answer", "answers": {}},
        {"action": "answer", "answers": {"genre": {"choices": [], "text": ""}}},
        {"action": "answer", "answers": {"genre": {"text": "  \n"}}},
    ],
    ids=["empty-dict", "empty-fields", "blank-text"],
)
def test_empty_answer_is_treated_as_skip(tmp_path, empty):
    svc, fake = make_world_service(tmp_path, [D1])
    nid = new_novel(svc)
    svc.start_worldbuild(nid, "detailed")

    r = svc.reply_worldbuild(nid, empty)

    assert r["kind"] == "step_review" and r["docs"] == {"总纲": "总纲一稿"}  # 没有再发同一张固定卡
    assert len(fake.calls) == 1  # 只起草，不追问
    assert "作者跳过" in fake.calls[0][1]


def test_skip_drafts_without_followup(tmp_path):
    svc, fake = make_world_service(tmp_path, [D1])
    nid = new_novel(svc)
    svc.start_worldbuild(nid, "detailed")

    r = svc.reply_worldbuild(nid, {"action": "skip"})

    assert r["kind"] == "step_review" and r["docs"] == {"总纲": "总纲一稿"}
    assert len(fake.calls) == 1


def test_rest_auto_drafts_everything_and_stops_at_final(tmp_path):
    svc, fake = make_world_service(tmp_path, [D1, D2, D3, review_reply()])
    nid = new_novel(svc)
    svc.start_worldbuild(nid, "detailed")

    r = svc.reply_worldbuild(nid, {"action": "rest_auto"})

    assert r["kind"] == "final" and len(fake.calls) == 4
    assert disk(tmp_path, nid) == {"总纲": "总纲终稿", "主角卡": "主角终稿"}


def test_rest_auto_after_first_step(tmp_path):
    svc, fake = make_world_service(tmp_path, [followup_done(), D1, D2, D3, review_reply()])
    nid = new_novel(svc)
    svc.start_worldbuild(nid, "detailed")
    svc.reply_worldbuild(nid, ANSWER["s1"])
    svc.reply_worldbuild(nid, APPROVE)  # s1 已经人工审过

    r = svc.reply_worldbuild(nid, {"action": "rest_auto"})  # s2 起

    assert r["kind"] == "final" and len(fake.calls) == 5
    assert disk(tmp_path, nid)["总纲"] == "总纲终稿"


def test_back_returns_to_previous_step_review_with_disk_content(tmp_path):
    svc, fake = make_world_service(tmp_path, [followup_done(), D1])
    nid = new_novel(svc)
    svc.start_worldbuild(nid, "detailed")
    svc.reply_worldbuild(nid, ANSWER["s1"])
    r = svc.reply_worldbuild(nid, APPROVE)
    assert r["step"] == "s2"
    calls_before = len(fake.calls)

    r = svc.reply_worldbuild(nid, {"action": "back"})

    assert r["kind"] == "step_review" and r["step"] == "s1" and r["index"] == 0
    assert r["docs"] == {"总纲": "总纲一稿"}  # 来自磁盘上上一步的文件
    assert len(fake.calls) == calls_before
    r = svc.reply_worldbuild(nid, APPROVE)  # 再同意，回到 s2 的固定卡
    assert r["kind"] == "question" and r["step"] == "s2"


def test_back_at_index_zero_is_rejected(tmp_path):
    svc, _ = make_world_service(tmp_path, [D1])
    nid = new_novel(svc)
    svc.start_worldbuild(nid, "detailed")
    with pytest.raises(InvalidInput):
        svc.reply_worldbuild(nid, {"action": "back"})
    assert svc.pending_worldbuild(nid)["kind"] == "question"
    assert svc.reply_worldbuild(nid, {"action": "skip"})["kind"] == "step_review"


# ---- 不同意：带意见重写 ----


def test_object_asks_followup_then_redrafts_with_feedback_and_previous_draft(tmp_path):
    svc, fake = make_world_service(
        tmp_path, [D1, followup_done(), draft_reply(总纲="总纲二稿"), followup_done(), draft_reply(总纲="总纲三稿")]
    )
    nid = new_novel(svc)
    svc.start_worldbuild(nid, "detailed")
    svc.reply_worldbuild(nid, {"action": "skip"})

    r = svc.reply_worldbuild(nid, {"action": "object", "feedback": "不要写成黑暗风格"})

    assert r["kind"] == "step_review" and r["docs"] == {"总纲": "总纲二稿"}
    ask_in = fake.calls[1][1]  # 先调追问模型：输入含意见和当前稿子
    assert "## 作者的修改意见\n不要写成黑暗风格" in ask_in and "## 当前稿子" in ask_in and "总纲一稿" in ask_in
    msg = fake.calls[2][1]
    assert "不要写成黑暗风格" in msg and "总纲一稿" in msg
    assert disk(tmp_path, nid)["总纲"] == ""  # 重写不写盘

    r = svc.reply_worldbuild(nid, {"action": "object", "feedback": "再短一点"})  # 可以反复
    assert r["docs"] == {"总纲": "总纲三稿"}
    msg = fake.calls[4][1]
    assert "再短一点" in msg and "总纲二稿" in msg
    assert disk(tmp_path, nid)["总纲"] == ""


def test_followup_input_without_feedback_has_no_opinion_sections(tmp_path):
    svc, fake = make_world_service(tmp_path, [followup_done(), D1])
    nid = new_novel(svc)
    svc.start_worldbuild(nid, "detailed")
    svc.reply_worldbuild(nid, ANSWER["s1"])
    assert "作者的修改意见" not in fake.calls[0][1] and "当前稿子" not in fake.calls[0][1]


def test_object_with_card_asks_author_then_redrafts_with_the_answers(tmp_path):
    svc, fake = make_world_service(tmp_path, [followup_done(), D1, followup_card("tone"), draft_reply(总纲="总纲二稿")])
    nid = new_novel(svc)
    svc.start_worldbuild(nid, "detailed")
    svc.reply_worldbuild(nid, ANSWER["s1"])

    r = svc.reply_worldbuild(nid, {"action": "object", "feedback": "太黑暗了"})

    assert r["kind"] == "question" and r["opinion"] is True and r["card"]["questions"][0]["id"] == "tone"
    assert r["round"] == 1
    assert len(fake.calls) == 3 and disk(tmp_path, nid)["总纲"] == ""
    r = svc.reply_worldbuild(nid, ans("tone", "轻松一点"))  # 答完直接重写，不再追问
    assert r["kind"] == "step_review" and r["docs"] == {"总纲": "总纲二稿"}
    draft_in = fake.calls[-1][1]
    assert "轻松一点" in draft_in and "太黑暗了" in draft_in and "总纲一稿" in draft_in
    assert len(fake.calls) == 4
    svc.reply_worldbuild(nid, APPROVE)
    assert disk(tmp_path, nid)["总纲"] == "总纲二稿"


def test_object_ignores_followup_round_cap(tmp_path):
    svc, fake = make_world_service(
        tmp_path, [followup_card("a"), followup_card("b"), D1, followup_card("c"), draft_reply(总纲="总纲二稿")]
    )
    nid = new_novel(svc)
    svc.start_worldbuild(nid, "detailed")
    svc.reply_worldbuild(nid, ANSWER["s1"])
    svc.reply_worldbuild(nid, ans("a"))
    r = svc.reply_worldbuild(nid, ans("b"))  # 追问已满 2 轮
    assert r["kind"] == "step_review"

    r = svc.reply_worldbuild(nid, {"action": "object", "feedback": "改"})

    assert r["kind"] == "question" and r["card"]["questions"][0]["id"] == "c" and r["round"] == 3


def test_object_error_pauses_and_retry_goes_back_to_the_followup(tmp_path):
    svc, fake = make_world_service(
        tmp_path, [followup_done(), D1, BAD, BAD, followup_done(), draft_reply(总纲="总纲二稿")]
    )
    nid = new_novel(svc)
    svc.start_worldbuild(nid, "detailed")
    svc.reply_worldbuild(nid, ANSWER["s1"])

    assert svc.reply_worldbuild(nid, {"action": "object", "feedback": "改"})["kind"] == "error"
    r = svc.reply_worldbuild(nid, RETRY)

    assert r["kind"] == "step_review" and r["docs"] == {"总纲": "总纲二稿"}
    assert "改" in fake.calls[-1][1] and "总纲一稿" in fake.calls[-1][1]


# ---- final：确认 / 重做某一步 ----


def quick_to_final(tmp_path, extra=()):
    svc, fake = make_world_service(tmp_path, [D1, D2, D3, review_reply(), *extra])
    nid = new_novel(svc)
    svc.start_worldbuild(nid, "quick", "")
    return svc, fake, nid


def test_confirm_finishes_and_clears_checkpoint(tmp_path):
    svc, _, nid = quick_to_final(tmp_path)
    thread = f"{nid}:worldbuild"
    assert checkpoint_rows(tmp_path, nid, thread) > 0  # 暂停中：断点在

    assert svc.reply_worldbuild(nid, CONFIRM) == {"done": True}

    assert checkpoint_rows(tmp_path, nid, thread) == 0
    assert svc.pending_worldbuild(nid) == {"pending": False}
    with pytest.raises(InvalidInput):  # 已经结束
        svc.reply_worldbuild(nid, CONFIRM)


def test_redo_goes_back_to_fixed_card_and_keeps_files(tmp_path):
    svc, fake, nid = quick_to_final(tmp_path, extra=[followup_done(), draft_reply(主角卡="主角重做稿")])
    before = disk(tmp_path, nid)

    r = svc.reply_worldbuild(nid, {"action": "redo", "step": "s2"})

    assert r["kind"] == "question" and r["step"] == "s2" and r["index"] == 1
    assert [q["id"] for q in r["card"]["questions"]] == ["hero"]  # 回到固定问题卡
    assert disk(tmp_path, nid) == before  # 其他已写的文件保留
    r = svc.reply_worldbuild(nid, ANSWER["s2"])
    assert r["kind"] == "step_review" and r["step"] == "s2" and r["docs"] == {"主角卡": "主角重做稿"}
    assert disk(tmp_path, nid) == before  # 没同意之前不动磁盘


def test_redo_then_continue_to_confirm(tmp_path):
    # redo s2 之后是详细模式：s2 -> s3 逐步问答审阅，走完再通读、确认
    svc, fake, nid = quick_to_final(
        tmp_path,
        extra=[
            followup_done(),
            draft_reply(主角卡="主角重做稿"),
            followup_done(),
            D3,
            review_reply(),
        ],
    )
    svc.reply_worldbuild(nid, {"action": "redo", "step": "s2"})

    r = svc.reply_worldbuild(nid, ANSWER["s2"])
    assert r["kind"] == "step_review" and r["step"] == "s2"
    r = svc.reply_worldbuild(nid, APPROVE)
    assert disk(tmp_path, nid)["主角卡"] == "主角重做稿"
    assert r["kind"] == "question" and r["step"] == "s3"  # 重做之后接着走后面的步骤
    r = svc.reply_worldbuild(nid, ANSWER["s3"])
    assert r["kind"] == "step_review" and r["step"] == "s3"
    r = svc.reply_worldbuild(nid, APPROVE)
    assert r["kind"] == "final"

    assert svc.reply_worldbuild(nid, CONFIRM) == {"done": True}
    assert svc.pending_worldbuild(nid) == {"pending": False}
    assert disk(tmp_path, nid) == {"总纲": "总纲终稿", "主角卡": "主角终稿"}  # s3 重写了两份


# ---- 出错暂停与重试 ----


def test_followup_error_pauses_and_retry_calls_model_again(tmp_path):
    svc, fake = make_world_service(tmp_path, [])  # 预设回复用完 -> RuntimeError
    nid = new_novel(svc)
    svc.start_worldbuild(nid, "detailed")

    r = svc.reply_worldbuild(nid, ANSWER["s1"])

    assert r["pending"] and r["kind"] == "error" and isinstance(r["message"], str) and r["message"]
    assert svc.pending_worldbuild(nid)["kind"] == "error"
    fake.refill(followup_done(), D1)
    r = svc.reply_worldbuild(nid, RETRY)
    assert r["kind"] == "step_review" and r["docs"] == {"总纲": "总纲一稿"}
    assert "偏黑暗" in fake.calls[-2][1]  # 重试的追问输入里，已有的回答没丢
    assert "偏黑暗" in fake.calls[-1][1]  # 起草输入里也有


def test_followup_malformed_twice_is_error(tmp_path):
    svc, fake = make_world_service(tmp_path, [BAD, BAD])
    nid = new_novel(svc)
    svc.start_worldbuild(nid, "detailed")
    r = svc.reply_worldbuild(nid, ANSWER["s1"])
    # 追问调模型时 format_retries=1：第一次格式错，重试一次仍错才算失败，所以恰好 1 + 1 = 2 次调用
    assert r["kind"] == "error" and len(fake.calls) == 2


def test_draft_error_pauses_keeps_written_files_and_retry_redrafts(tmp_path):
    svc, fake = make_world_service(tmp_path, [followup_done(), D1, followup_done(), BAD, BAD])
    nid = new_novel(svc)
    svc.start_worldbuild(nid, "detailed")
    svc.reply_worldbuild(nid, ANSWER["s1"])
    svc.reply_worldbuild(nid, APPROVE)

    r = svc.reply_worldbuild(nid, ANSWER["s2"])

    assert r["kind"] == "error" and r["message"]
    assert disk(tmp_path, nid)["总纲"] == "总纲一稿"  # 已写盘的文件还在
    fake.refill(D2)
    r = svc.reply_worldbuild(nid, RETRY)
    assert r["kind"] == "step_review" and r["step"] == "s2" and r["docs"] == {"主角卡": "主角一稿"}


def test_review_error_pauses_after_files_written_and_retry_reaches_final(tmp_path):
    svc, fake = make_world_service(tmp_path, [D1, D2, D3, BAD, BAD])
    nid = new_novel(svc)

    r = svc.start_worldbuild(nid, "quick", "")

    assert r["kind"] == "error" and r["message"]
    assert disk(tmp_path, nid) == {"总纲": "总纲终稿", "主角卡": "主角终稿"}
    fake.refill(review_reply())
    r = svc.reply_worldbuild(nid, RETRY)
    assert r["kind"] == "final"
    assert len(fake.calls) == 6  # 重试只重新通读，没有重新起草


def test_error_survives_restart(tmp_path):
    svc1, _ = make_world_service(tmp_path, [])
    nid = new_novel(svc1)
    svc1.start_worldbuild(nid, "detailed")
    svc1.reply_worldbuild(nid, ANSWER["s1"])
    svc2, _ = make_world_service(tmp_path, [followup_done(), D1])
    assert svc2.pending_worldbuild(nid)["kind"] == "error"
    assert svc2.reply_worldbuild(nid, RETRY)["kind"] == "step_review"


# ---- 回复校验：InvalidInput，且不污染断点 ----

Q_BAD = [
    "answer",
    None,
    ["answer"],
    5,
    {},
    {"action": None},
    {"action": 5},
    {"action": ["answer"]},
    {"action": "bogus"},
    {"action": "approve"},
    {"action": "object", "feedback": "x"},
    {"action": "confirm"},
    {"action": "retry"},
    {"action": "redo", "step": "s1"},
    {"action": "back"},  # index 0 不能回退
    {"action": "skip", "answers": {}},
    {"action": "rest_auto", "x": 1},
    {"action": "answer", "answers": {"genre": {"choices": [], "text": ""}}, "x": 1},
    {"action": "answer", "answers": {"nope": {"choices": [], "text": "x"}}},
    {"action": "answer", "answers": {"genre": {"choices": ["科幻"], "text": ""}}},
    {"action": "answer", "answers": {"genre": {"choices": ["玄幻", "仙侠"], "text": ""}}},  # 单选给了多个
    {"action": "answer", "answers": []},
    {"action": "answer"},
    {"action": "answer", "answers": "x"},
    {"text": "x"},  # 形状：缺字段、answers 不是字典、缺 action
    {"action": "answer", "answers": {"genre": "x"}},
    {"action": "answer", "answers": {"genre": {"choices": "玄幻"}}},
    {"action": "answer", "answers": {"genre": {"choices": [1]}}},
    {"action": "answer", "answers": {"genre": {"text": 5}}},
]
R_BAD = [
    "approve",
    None,
    {},
    {"action": None},
    {"action": 5},
    {"action": "answer", "answers": {}},
    {"action": "skip"},
    {"action": "back"},
    {"action": "confirm"},
    {"action": "object"},
    {"action": "object", "feedback": ""},
    {"action": "object", "feedback": " \n\t"},
    {"action": "object", "feedback": 5},
    {"action": "object", "feedback": "x", "extra": 1},
    {"action": "approve", "feedback": "x"},
    {"action": "approve", "step": "s1"},
]
F_BAD = [
    "confirm",
    None,
    {},
    {"action": None},
    {"action": ["confirm"]},
    {"action": "approve"},
    {"action": "answer", "answers": {}},
    {"action": "retry"},
    {"action": "confirm", "step": "s1"},
    {"action": "confirm", "x": 1},
    {"action": "redo"},
    {"action": "redo", "step": "nope"},
    {"action": "redo", "step": 5},
    {"action": "redo", "step": "s1", "x": 1},
]
E_BAD = [
    "retry",
    None,
    {},
    {"action": None},
    {"action": "approve"},
    {"action": "confirm"},
    {"action": "answer", "answers": {}},
    {"action": "retry", "x": 1},
]


def state_question(tmp_path):
    svc, fake = make_world_service(tmp_path, [D1])
    nid = new_novel(svc)
    svc.start_worldbuild(nid, "detailed")
    return svc, fake, nid, {"action": "skip"}, "step_review"


def state_review(tmp_path):
    svc, fake = make_world_service(tmp_path, [D1])
    nid = new_novel(svc)
    svc.start_worldbuild(nid, "detailed")
    svc.reply_worldbuild(nid, {"action": "skip"})
    return svc, fake, nid, APPROVE, "question"


def state_final(tmp_path):
    svc, fake, nid = quick_to_final(tmp_path)
    return svc, fake, nid, CONFIRM, None


def state_error(tmp_path):
    svc, fake = make_world_service(tmp_path, [])
    nid = new_novel(svc)
    svc.start_worldbuild(nid, "detailed")
    svc.reply_worldbuild(nid, ANSWER["s1"])
    fake.refill(followup_done(), D1)
    return svc, fake, nid, RETRY, "step_review"


CASES = [
    (state_question, "question", Q_BAD),
    (state_review, "step_review", R_BAD),
    (state_final, "final", F_BAD),
    (state_error, "error", E_BAD),
]


@pytest.mark.parametrize("state,kind,bads", CASES, ids=[c[1] for c in CASES])
def test_invalid_replies_rejected_and_valid_one_still_works(tmp_path, state, kind, bads):
    svc, fake, nid, valid, expect = state(tmp_path)
    before = svc.pending_worldbuild(nid)
    assert before["kind"] == kind
    n_calls = len(fake.calls)
    files = disk(tmp_path, nid)

    for bad in bads:
        with pytest.raises(InvalidInput):
            svc.reply_worldbuild(nid, bad)
        assert svc.pending_worldbuild(nid) == before  # 坏值没有污染断点
    assert len(fake.calls) == n_calls and disk(tmp_path, nid) == files  # 没调模型、没写盘

    r = svc.reply_worldbuild(nid, valid)
    if expect is None:
        assert r == {"done": True}
    else:
        assert r["pending"] and r["kind"] == expect


@pytest.mark.parametrize(
    "bad",
    [
        {"answers": {}},
        {},
        {"action": "skip", "x": 1},
        {"action": "answer", "answers": []},
        {"action": "answer", "answers": "x"},
        {"action": "answer", "answers": {"genre": {"choices": 5}}},
    ],
    ids=["no-action", "empty", "extra-field", "answers-list", "answers-str", "choices-int"],
)
def test_malformed_reply_shape_is_rejected_without_touching_checkpoint(tmp_path, bad):
    svc, fake, nid, valid, _ = state_question(tmp_path)
    before = svc.pending_worldbuild(nid)

    with pytest.raises(InvalidInput, match="回复不合格"):
        svc.reply_worldbuild(nid, bad)

    assert svc.pending_worldbuild(nid) == before and fake.calls == []
    assert svc.reply_worldbuild(nid, valid)["kind"] == "step_review"


def test_reply_without_running_worldbuild_is_rejected(tmp_path):
    svc, fake = make_world_service(tmp_path, [])
    nid = new_novel(svc)
    assert svc.pending_worldbuild(nid) == {"pending": False}
    for reply in (APPROVE, CONFIRM, RETRY, {"action": "skip"}, ans("genre")):
        with pytest.raises(InvalidInput):
            svc.reply_worldbuild(nid, reply)
    assert fake.calls == []


# ---- start 的参数 ----


@pytest.mark.parametrize(
    "kwargs",
    [
        {"mode": "fast"},
        {"mode": ""},
        {"mode": None},
        {"mode": "Quick"},
        {"mode": "detailed", "step_id": "nope"},
        {"mode": "detailed", "step_id": ""},
    ],
)
def test_start_with_bad_arguments_is_rejected_and_leaves_nothing(tmp_path, kwargs):
    svc, fake = make_world_service(tmp_path, [D1, D2, D3, review_reply()])
    nid = new_novel(svc)
    with pytest.raises(InvalidInput):
        svc.start_worldbuild(nid, **kwargs)
    assert svc.pending_worldbuild(nid) == {"pending": False}
    assert fake.calls == []
    assert svc.start_worldbuild(nid, "quick", "")["kind"] == "final"  # 之后合法的 start 仍然可用


def test_start_at_given_step(tmp_path):
    svc, _ = make_world_service(tmp_path, [])
    nid = new_novel(svc)
    r = svc.start_worldbuild(nid, "detailed", step_id="s2")
    assert r["kind"] == "question" and r["step"] == "s2" and r["index"] == 1 and r["total"] == 3
    assert [q["id"] for q in r["card"]["questions"]] == ["hero"]


def test_second_start_while_pending_is_rejected(tmp_path):
    svc, fake = make_world_service(tmp_path, [D1])
    nid = new_novel(svc)
    first = svc.start_worldbuild(nid, "detailed")
    for mode in ("detailed", "quick"):
        with pytest.raises(InvalidInput):
            svc.start_worldbuild(nid, mode, "想法")
    assert fake.calls == [] and svc.pending_worldbuild(nid) == first
    assert svc.reply_worldbuild(nid, {"action": "skip"})["kind"] == "step_review"  # 断点没被动过


def test_can_start_again_after_done(tmp_path):
    svc, _, nid = quick_to_final(tmp_path, extra=[D1, D2, D3, review_reply()])
    svc.reply_worldbuild(nid, CONFIRM)
    assert svc.start_worldbuild(nid, "quick", "")["kind"] == "final"


# ---- 重启恢复 ----


def test_pending_survives_process_restart(tmp_path):
    svc1, _ = make_world_service(tmp_path, [followup_done(), D1])
    nid = new_novel(svc1)
    svc1.start_worldbuild(nid, "detailed")
    first = svc1.reply_worldbuild(nid, ANSWER["s1"])
    assert first["kind"] == "step_review"

    svc2, fake2 = make_world_service(tmp_path, [])  # 全新的 Service 和模型，只共享磁盘
    again = svc2.pending_worldbuild(nid)
    assert again["pending"] and again["kind"] == "step_review" and again["docs"] == first["docs"]
    assert fake2.calls == []  # 查询不调用模型
    r = svc2.reply_worldbuild(nid, APPROVE)
    assert r["kind"] == "question" and r["step"] == "s2" and fake2.calls == []
    assert disk(tmp_path, nid)["总纲"] == "总纲一稿"


def test_question_with_followup_card_survives_restart(tmp_path):
    svc1, _ = make_world_service(tmp_path, [followup_card("more")])
    nid = new_novel(svc1)
    svc1.start_worldbuild(nid, "detailed")
    svc1.reply_worldbuild(nid, ANSWER["s1"])
    svc2, _ = make_world_service(tmp_path, [followup_done(), D1])
    r = svc2.pending_worldbuild(nid)
    assert r["kind"] == "question" and r["card"]["questions"][0]["id"] == "more"
    assert svc2.reply_worldbuild(nid, ans("more"))["kind"] == "step_review"


# ---- 设定是活文档 ----


def test_user_edit_during_pause_shows_up_in_next_draft(tmp_path):
    svc, fake = make_world_service(tmp_path, [followup_done(), D1, followup_done(), D2])
    nid = new_novel(svc)
    svc.start_worldbuild(nid, "detailed")
    svc.reply_worldbuild(nid, ANSWER["s1"])
    svc.reply_worldbuild(nid, APPROVE)  # 暂停在 s2 的固定卡

    storage.write_docs(tmp_path, nid, {"总纲": "作者亲手改过的总纲：灵气复苏"}, NAMES)
    svc.reply_worldbuild(nid, ANSWER["s2"])

    assert "作者亲手改过的总纲：灵气复苏" in fake.calls[-1][1]  # 起草读的是磁盘上的最新内容


def test_existing_docs_are_in_the_draft_input(tmp_path):
    svc, fake = make_world_service(tmp_path, [D1])
    nid = new_novel(svc, 总纲="青云山修仙界", 主角卡="林风：少年")
    svc.start_worldbuild(nid, "detailed")
    svc.reply_worldbuild(nid, {"action": "skip"})
    assert "青云山修仙界" in fake.calls[0][1] and "林风：少年" in fake.calls[0][1]


def test_existing_docs_are_in_quick_draft_input(tmp_path):
    svc, fake = make_world_service(tmp_path, [D1, D2, D3, review_reply()])
    nid = new_novel(svc, 总纲="青云山修仙界")
    svc.start_worldbuild(nid, "quick", "")
    assert "青云山修仙界" in fake.calls[0][1]


# ---- Service._check_world_reply：依赖暂停状态的校验，直接用手造的 payload ----


def payload(kind, **over):
    base = {"kind": kind, "index": 1, "current": 2, "round": 1, "docs": {"总纲": "a", "主角卡": "b"}, "card": None}
    base.update(over)
    return base


@pytest.fixture
def check(tmp_path):
    return make_world_service(tmp_path, [])[0]._check_world_reply


def test_check_goto_unknown_step_rejected(check):
    with pytest.raises(InvalidInput):
        check({"action": "goto", "step": "nope"}, payload("step_review"))


@pytest.mark.parametrize("step", ["s3", "s2"])
def test_check_goto_not_before_current_rejected(check, step):
    with pytest.raises(InvalidInput):
        check({"action": "goto", "step": step}, payload("step_review", current=1))  # 当前在 s2


def test_check_goto_earlier_step_passes(check):
    assert check({"action": "goto", "step": "s1"}, payload("step_review", current=1)) == {
        "action": "goto",
        "step": "s1",
    }


def test_check_goto_old_payload_without_current_rejected(check):
    old = payload("step_review")
    del old["current"]
    with pytest.raises(InvalidInput):
        check({"action": "goto", "step": "s1"}, old)


def test_check_goto_in_error_pause_rejected(check):
    with pytest.raises(InvalidInput):
        check({"action": "goto", "step": "s1"}, payload("error"))


def test_check_back_round_at_round_zero(check):
    with pytest.raises(InvalidInput):
        check({"action": "back_round"}, payload("question", round=0))
    assert check({"action": "back_round"}, payload("step_review", round=0)) == {"action": "back_round"}


def test_check_back_round_old_payload_without_round_rejected(check):
    old = payload("step_review")
    del old["round"]
    with pytest.raises(InvalidInput):
        check({"action": "back_round"}, old)


@pytest.mark.parametrize("docs", [{"总纲": "x"}, {"总纲": "x", "主角卡": "y", "世界观": "z"}])
def test_check_save_docs_keys_must_match(check, docs):
    with pytest.raises(InvalidInput):
        check({"action": "save", "docs": docs}, payload("step_edit"))


def test_check_save_matching_docs_passes(check):
    docs = {"总纲": "x", "主角卡": "y"}
    assert check({"action": "save", "docs": docs}, payload("step_edit")) == {"action": "save", "docs": docs}


# ---- 设定回退（第 2 轮）：暂停内容的位置信息 ----

STEPS = [{"id": "s1", "title": "故事核"}, {"id": "s2", "title": "主角"}, {"id": "s3", "title": "收束"}]
TITLES = {"s1": "故事核", "s2": "主角", "s3": "收束"}
GOTO_S1 = {"action": "goto", "step": "s1"}
CANCEL = {"action": "cancel"}
NEXT = {"action": "next"}


def save(**docs):
    return {"action": "save", "docs": docs}


def at_question(tmp_path, step, extra=()):
    """详细模式走到 step 的固定卡：之前的步骤都答完并同意。返回 (svc, fake, nid, 当前暂停)。"""
    before = {"s1": [], "s2": [followup_done(), D1], "s3": [followup_done(), D1, followup_done(), D2]}[step]
    svc, fake = make_world_service(tmp_path, [*before, *extra])
    nid = new_novel(svc)
    r = svc.start_worldbuild(nid, "detailed")
    for sid in ("s1", "s2", "s3"):
        if sid == step:
            break
        svc.reply_worldbuild(nid, ANSWER[sid])
        r = svc.reply_worldbuild(nid, APPROVE)
    return svc, fake, nid, r


def assert_position(r, step, current):
    assert r["step"] == step and r["title"] == TITLES[step] and r["current"] == current
    assert r["steps"] == STEPS


def test_every_pause_kind_carries_title_current_and_steps(tmp_path):
    svc, _, nid, r = at_question(tmp_path / "q", "s2", extra=[followup_done(), D2])
    assert_position(r, "s2", 1)
    r = svc.reply_worldbuild(nid, ANSWER["s2"])
    assert r["kind"] == "step_review"
    assert_position(r, "s2", 1)

    svc, _, nid = quick_to_final(tmp_path / "f")
    r = svc.pending_worldbuild(nid)
    assert r["kind"] == "final"
    assert_position(r, "s3", 3)  # 通读时 current 等于总步数，step 取最后一步

    svc, _ = make_world_service(tmp_path / "e", [])
    nid = new_novel(svc)
    svc.start_worldbuild(nid, "detailed")
    r = svc.reply_worldbuild(nid, ANSWER["s1"])
    assert r["kind"] == "error"
    assert_position(r, "s1", 0)


def test_step_edit_current_is_progress_before_jump_not_target(tmp_path):
    svc, _, nid, _ = at_question(tmp_path / "q", "s3")
    r = svc.reply_worldbuild(nid, GOTO_S1)
    assert r["kind"] == "step_edit" and r["index"] == 0
    assert_position(r, "s1", 2)

    svc, _, nid = quick_to_final(tmp_path / "f")
    r = svc.reply_worldbuild(nid, {"action": "goto", "step": "s2"})
    assert r["kind"] == "step_edit" and r["index"] == 1
    assert_position(r, "s2", 3)


# ---- 通读问题带 step ----


def test_final_issues_carry_first_owner_step(tmp_path):
    # 总纲挂在 s1 和 s3，主角卡挂在 s2 和 s3：都取第一个拥有它的步骤
    issues = [
        {"doc": "总纲", "problem": "矛盾甲", "quote": "总纲终稿"},
        {"doc": "主角卡", "problem": "矛盾乙", "quote": "主角终稿"},
    ]
    svc, _ = make_world_service(tmp_path, [D1, D2, D3, review_reply(issues)])
    r = svc.start_worldbuild(new_novel(svc), "quick", "")
    assert [(i["doc"], i["step"]) for i in r["issues"]] == [("总纲", "s1"), ("主角卡", "s2")]


# ---- back_round ----


def test_back_round_from_second_round_prefills_and_does_not_duplicate_records(tmp_path):
    svc, fake, nid, _ = at_question(tmp_path, "s1", extra=[followup_card("a"), followup_card("b"), followup_done(), D1])
    svc.reply_worldbuild(nid, ANSWER["s1"])
    r = svc.reply_worldbuild(nid, ans("a", "甲"))
    assert r["kind"] == "question" and r["round"] == 2 and r["card"]["questions"][0]["id"] == "b"

    r = svc.reply_worldbuild(nid, {"action": "back_round"})

    assert r["kind"] == "question" and r["round"] == 1 and r["card"]["questions"][0]["id"] == "a"
    assert r["answers"] == {"a": {"choices": [], "text": "甲"}}
    assert len(fake.calls) == 2  # 退回不调模型，卡片是存下来的
    assert svc.pending_worldbuild(nid) == r

    r = svc.reply_worldbuild(nid, ans("a", "乙"))  # 改答案后重新往下走
    assert r["kind"] == "step_review"
    draft_in = fake.calls[-1][1]
    assert "乙" in draft_in and "甲" not in draft_in
    assert draft_in.count("追问是什么？") == 1 and draft_in.count("题材是什么？") == 1


def test_back_round_from_review_returns_to_last_answered_round(tmp_path):
    svc, fake, nid, _ = at_question(tmp_path, "s1", extra=[followup_card("a"), followup_done(), D1])
    svc.reply_worldbuild(nid, ANSWER["s1"])
    r = svc.reply_worldbuild(nid, ans("a", "甲"))
    assert r["kind"] == "step_review" and r["round"] == 1

    r = svc.reply_worldbuild(nid, {"action": "back_round"})

    assert r["kind"] == "question" and r["round"] == 1  # 最后答的那一轮，不是更早的第 0 轮
    assert r["card"]["questions"][0]["id"] == "a"
    assert r["answers"] == {"a": {"choices": [], "text": "甲"}}
    r = svc.reply_worldbuild(nid, {"action": "back_round"})  # 在问题卡上再退一轮：第 0 轮，答案预填
    assert r["round"] == 0 and r["card"]["questions"][0]["id"] == "genre"
    assert r["answers"] == {"genre": {"choices": ["玄幻"], "text": "偏黑暗"}}


def test_back_round_from_review_works_for_round_zero(tmp_path):
    svc, _, nid, _ = at_question(tmp_path, "s1", extra=[followup_done(), D1])
    assert svc.reply_worldbuild(nid, ANSWER["s1"])["round"] == 0
    r = svc.reply_worldbuild(nid, {"action": "back_round"})
    assert r["kind"] == "question" and r["round"] == 0
    assert r["answers"] == {"genre": {"choices": ["玄幻"], "text": "偏黑暗"}}


def test_back_round_at_round_zero_on_question_is_rejected(tmp_path):
    svc, fake, nid, r = at_question(tmp_path, "s1")
    with pytest.raises(InvalidInput):
        svc.reply_worldbuild(nid, {"action": "back_round"})
    assert svc.pending_worldbuild(nid) == r and fake.calls == []


def test_back_round_after_object_does_not_carry_old_feedback_or_draft(tmp_path):
    svc, fake, nid, _ = at_question(
        tmp_path,
        "s1",
        extra=[
            followup_done(),
            D1,
            followup_done(),
            draft_reply(总纲="总纲二稿"),
            followup_done(),
            draft_reply(总纲="总纲三稿"),
        ],
    )
    svc.reply_worldbuild(nid, ANSWER["s1"])
    svc.reply_worldbuild(nid, {"action": "object", "feedback": "不要写成黑暗风格"})
    svc.reply_worldbuild(nid, {"action": "back_round"})

    r = svc.reply_worldbuild(nid, ans("genre", "清新"))

    assert r["kind"] == "step_review" and r["docs"] == {"总纲": "总纲三稿"}
    draft_in = fake.calls[-1][1]
    assert "不要写成黑暗风格" not in draft_in and "你上一版的稿子" not in draft_in
    assert "总纲一稿" not in draft_in and "总纲二稿" not in draft_in


# ---- goto ----


def test_goto_from_question_reads_disk(tmp_path):
    svc, fake, nid, _ = at_question(tmp_path, "s3")
    storage.write_docs(tmp_path, nid, {"总纲": "作者手改的总纲"}, NAMES)
    calls = len(fake.calls)

    r = svc.reply_worldbuild(nid, GOTO_S1)

    assert r["kind"] == "step_edit" and r["step"] == "s1"
    assert r["docs"] == {"总纲": "作者手改的总纲"}
    assert len(fake.calls) == calls


def test_goto_from_review_reads_disk_not_unsaved_draft(tmp_path):
    svc, _, nid, _ = at_question(tmp_path, "s2", extra=[followup_done(), D2])
    r = svc.reply_worldbuild(nid, ANSWER["s2"])
    assert r["kind"] == "step_review"

    r = svc.reply_worldbuild(nid, GOTO_S1)

    assert r["kind"] == "step_edit" and r["docs"] == {"总纲": "总纲一稿"}
    assert disk(tmp_path, nid)["主角卡"] == ""  # 未同意的稿没写盘


def test_goto_from_final_reads_disk(tmp_path):
    svc, _, nid = quick_to_final(tmp_path)
    r = svc.reply_worldbuild(nid, {"action": "goto", "step": "s2"})
    assert r["kind"] == "step_edit" and r["docs"] == {"主角卡": "主角终稿"}


# ---- 跳回页的出口：都回到跳走前的页面，不清空、不重问 ----


def test_save_from_final_writes_and_returns_to_final_without_model_calls(tmp_path):
    svc, fake, nid = quick_to_final(tmp_path)
    before = svc.pending_worldbuild(nid)
    svc.reply_worldbuild(nid, GOTO_S1)

    r = svc.reply_worldbuild(nid, save(总纲="改后总纲"))

    assert r == before and disk(tmp_path, nid)["总纲"] == "改后总纲"
    assert len(fake.calls) == 4  # 不重新通读，中间的站也不再审阅
    assert svc.reply_worldbuild(nid, CONFIRM) == {"done": True}


def question_with_second_round(tmp_path, extra=()):
    """s3 的第 2 轮追问卡（已答过第 1 轮）：跳走前的进行状态里有 answers / cards / card / round。"""
    svc, fake, nid, _ = at_question(tmp_path, "s3", extra=[followup_card("more"), followup_card("again"), *extra])
    svc.reply_worldbuild(nid, ans("cost", "旧答案"))
    r = svc.reply_worldbuild(nid, ans("more", "第一轮追问的答案"))
    assert r["kind"] == "question" and r["round"] == 2
    return svc, fake, nid, r


def state_of(svc, nid):
    with svc._flow(nid, svc._world_thread(nid), svc._world_build(nid)) as (graph, _, cfg):
        return graph.get_state(cfg).values


PARKED_KEYS = ("answers", "cards", "card", "round", "rounds", "draft", "feedback", "suggestions", "step")


@pytest.mark.parametrize("exit_action", ["save", "cancel", "next-next"])
def test_every_exit_from_step_edit_returns_to_the_second_round_card_untouched(tmp_path, exit_action):
    svc, fake, nid, before = question_with_second_round(tmp_path)
    parked = {k: state_of(svc, nid)[k] for k in PARKED_KEYS}
    calls = len(fake.calls)
    assert svc.reply_worldbuild(nid, GOTO_S1)["kind"] == "step_edit"

    if exit_action == "save":
        r = svc.reply_worldbuild(nid, save(总纲="改后总纲"))
        assert disk(tmp_path, nid)["总纲"] == "改后总纲"
    elif exit_action == "cancel":
        r = svc.reply_worldbuild(nid, CANCEL)
    else:  # 看下一站（s2）再看下一站（就是跳走前的 s3）
        r = svc.reply_worldbuild(nid, NEXT)
        assert r["kind"] == "step_edit" and r["step"] == "s2"
        r = svc.reply_worldbuild(nid, NEXT)

    assert r == before and r["round"] == 2
    assert {k: state_of(svc, nid)[k] for k in PARKED_KEYS} == parked
    assert state_of(svc, nid)["parked"] is None
    assert len(fake.calls) == calls  # 不重问、不调模型


def test_next_flips_through_stations_and_keeps_edits_per_station(tmp_path):
    svc, _, nid, before = question_with_second_round(tmp_path)
    svc.reply_worldbuild(nid, GOTO_S1)
    r = svc.reply_worldbuild(nid, NEXT)
    assert r["kind"] == "step_edit" and r["step"] == "s2" and r["index"] == 1 and r["current"] == 2
    assert r["docs"] == {"主角卡": "主角一稿"} and r["away"] is True

    r = svc.reply_worldbuild(nid, save(主角卡="改后主角"))

    assert r == before and disk(tmp_path, nid)["主角卡"] == "改后主角"


def test_object_on_step_edit_then_approve_returns_to_origin_with_state_intact(tmp_path):
    svc, fake, nid, before = question_with_second_round(tmp_path, extra=[followup_done(), draft_reply(总纲="模型改稿")])
    parked = {k: state_of(svc, nid)[k] for k in PARKED_KEYS}
    svc.reply_worldbuild(nid, GOTO_S1)
    calls = len(fake.calls)

    r = svc.reply_worldbuild(
        nid, {"action": "object", "feedback": "节奏再快一点", "docs": {"总纲": "作者编辑后的总纲"}}
    )

    assert r["kind"] == "step_review" and r["step"] == "s1" and r["docs"] == {"总纲": "模型改稿"}
    assert r["away"] is True and r["current"] == 2
    assert len(fake.calls) == calls + 2  # 追问 + 重写
    ask_in, draft_in = fake.calls[-2][1], fake.calls[-1][1]
    assert "节奏再快一点" in ask_in and "作者编辑后的总纲" in ask_in
    assert "你上一版的稿子" in draft_in and "【总纲】\n作者编辑后的总纲" in draft_in and "节奏再快一点" in draft_in
    assert disk(tmp_path, nid)["总纲"] == "总纲一稿"  # 同意之前磁盘不变

    r = svc.reply_worldbuild(nid, APPROVE)

    assert disk(tmp_path, nid)["总纲"] == "模型改稿"
    assert r == before  # 回到跳走前的第 2 轮问题卡
    assert {k: state_of(svc, nid)[k] for k in PARKED_KEYS} == parked
    assert len(fake.calls) == calls + 2


def test_step_edit_object_with_card_answers_then_returns_home(tmp_path):
    svc, fake, nid, before = question_with_second_round(
        tmp_path, extra=[followup_card("tone"), draft_reply(总纲="模型改稿")]
    )
    parked = {k: state_of(svc, nid)[k] for k in PARKED_KEYS}
    svc.reply_worldbuild(nid, GOTO_S1)

    r = svc.reply_worldbuild(nid, {"action": "object", "feedback": "换个调子", "docs": {"总纲": "总纲一稿"}})
    assert r["kind"] == "question" and r["step"] == "s1" and r["opinion"] and r["away"]
    r = svc.reply_worldbuild(nid, ans("tone", "幽默"))
    assert r["kind"] == "step_review" and r["docs"] == {"总纲": "模型改稿"}
    assert "幽默" in fake.calls[-1][1]
    r = svc.reply_worldbuild(nid, APPROVE)

    now = state_of(svc, nid)
    assert r == before
    assert {k: now[k] for k in PARKED_KEYS if k not in ("answers", "cards")} == {
        k: v for k, v in parked.items() if k not in ("answers", "cards")
    }
    assert (
        now["answers"]["s3"] == parked["answers"]["s3"] and now["cards"]["s3"] == parked["cards"]["s3"]
    )  # 跳走前那一站的问答不动
    assert now["answers"]["s1"][-1]["answer"] == "幽默"  # 意见卡的问答留在被改的那一站


def test_step_edit_object_in_quick_mode_still_reviews_before_writing(tmp_path):
    svc, fake, nid = quick_to_final(tmp_path, extra=[followup_done(), draft_reply(主角卡="主角改稿")])
    svc.reply_worldbuild(nid, {"action": "goto", "step": "s2"})

    r = svc.reply_worldbuild(nid, {"action": "object", "feedback": "换个性格", "docs": {"主角卡": "主角终稿"}})

    assert r["kind"] == "step_review" and r["docs"] == {"主角卡": "主角改稿"}
    assert disk(tmp_path, nid)["主角卡"] == "主角终稿"
    assert svc.reply_worldbuild(nid, APPROVE)["kind"] == "final"
    assert disk(tmp_path, nid)["主角卡"] == "主角改稿"


def test_return_from_step_edit_to_review_keeps_unsaved_draft(tmp_path):
    svc, _, nid, _ = at_question(tmp_path, "s2", extra=[followup_done(), D2])
    before = svc.reply_worldbuild(nid, ANSWER["s2"])
    svc.reply_worldbuild(nid, GOTO_S1)
    svc.reply_worldbuild(nid, save(总纲="改后总纲"))

    r = svc.pending_worldbuild(nid)

    assert r == before and r["docs"] == {"主角卡": "主角一稿"}
    assert disk(tmp_path, nid)["主角卡"] == ""  # 跳走前那一站的稿子仍未写盘
    assert svc.reply_worldbuild(nid, APPROVE)["step"] == "s3"


def test_review_object_with_feedback_survives_goto_and_return(tmp_path):
    svc, fake, nid, _ = at_question(tmp_path, "s2", extra=[followup_done(), D2, followup_card("tone")])
    svc.reply_worldbuild(nid, ANSWER["s2"])
    before = svc.reply_worldbuild(nid, {"action": "object", "feedback": "反派脸谱化"})
    assert before["kind"] == "question" and before["opinion"]
    svc.reply_worldbuild(nid, GOTO_S1)

    r = svc.reply_worldbuild(nid, CANCEL)

    assert r == before  # 走到一半的意见卡原样回来
    assert state_of(svc, nid)["feedback"] == "反派脸谱化"


@pytest.mark.parametrize(
    "action",
    [
        {"action": "goto", "step": "s1"},
        {"action": "back"},
        {"action": "back_round"},
        {"action": "rest_auto"},
    ],
)
def test_blocked_replies_while_away_are_rejected(tmp_path, action):
    svc, _, nid, _ = question_with_second_round(tmp_path, extra=[followup_card("tone")])
    svc.reply_worldbuild(nid, GOTO_S1)
    r = svc.reply_worldbuild(nid, {"action": "object", "feedback": "改", "docs": {"总纲": "总纲一稿"}})
    assert r["kind"] == "question" and r["away"]

    with pytest.raises(InvalidInput):
        svc.reply_worldbuild(nid, action)
    assert svc.pending_worldbuild(nid) == r


def test_step_edit_object_docs_keys_must_match(check):
    with pytest.raises(InvalidInput):
        check({"action": "object", "feedback": "改", "docs": {"总纲": "x"}}, payload("step_edit"))
    docs = {"总纲": "x", "主角卡": "y"}
    assert check({"action": "object", "feedback": "改", "docs": docs}, payload("step_edit"))["docs"] == docs


def test_next_is_only_for_step_edit(check):
    assert check({"action": "next"}, payload("step_edit")) == {"action": "next"}
    with pytest.raises(InvalidInput):
        check({"action": "next"}, payload("step_review"))


def test_step_edit_object_needs_feedback_and_docs(check):
    for bad in (
        {"action": "object", "docs": {"总纲": "x", "主角卡": "y"}},
        {"action": "object", "feedback": "改"},
        {"action": "object", "feedback": " ", "docs": {"总纲": "x", "主角卡": "y"}},
    ):
        with pytest.raises(InvalidInput):
            check(bad, payload("step_edit"))


# ---- cancel ----


def test_cancel_from_question_returns_to_same_card_and_keeps_answers(tmp_path):
    svc, fake, nid, _ = at_question(tmp_path, "s3", extra=[followup_card("more"), followup_done(), D3])
    before = svc.reply_worldbuild(nid, ans("cost", "已答的话"))
    files, calls = disk(tmp_path, nid), len(fake.calls)
    assert svc.reply_worldbuild(nid, GOTO_S1)["kind"] == "step_edit"

    r = svc.reply_worldbuild(nid, CANCEL)

    assert r == before and r["kind"] == "question" and r["step"] == "s3" and r["round"] == 1
    assert disk(tmp_path, nid) == files and len(fake.calls) == calls
    svc.reply_worldbuild(nid, ans("more"))
    assert "已答的话" in fake.calls[-1][1]  # 已答的不丢


def test_cancel_from_review_returns_to_same_review(tmp_path):
    svc, _, nid, _ = at_question(tmp_path, "s2", extra=[followup_done(), D2])
    before = svc.reply_worldbuild(nid, ANSWER["s2"])
    files = disk(tmp_path, nid)
    svc.reply_worldbuild(nid, GOTO_S1)

    r = svc.reply_worldbuild(nid, CANCEL)

    assert r == before and r["docs"] == {"主角卡": "主角一稿"}
    assert disk(tmp_path, nid) == files


def test_cancel_from_final_returns_to_final(tmp_path):
    issue = {"doc": "总纲", "problem": "矛盾", "quote": "总纲终稿"}
    svc, fake = make_world_service(tmp_path, [D1, D2, D3, review_reply([issue])])
    nid = new_novel(svc)
    before = svc.start_worldbuild(nid, "quick", "")
    files = disk(tmp_path, nid)
    svc.reply_worldbuild(nid, GOTO_S1)

    r = svc.reply_worldbuild(nid, CANCEL)

    assert r == before and disk(tmp_path, nid) == files and len(fake.calls) == 4
    assert svc.reply_worldbuild(nid, CONFIRM) == {"done": True}


# ---- 跳回改完以后，redo / 新一轮都和没跳过一样 ----


def test_redo_after_goto_and_save_runs_like_a_fresh_pass(tmp_path):
    svc, fake, nid = quick_to_final(tmp_path, extra=[followup_done(), draft_reply(总纲="总纲重做稿")])
    svc.reply_worldbuild(nid, GOTO_S1)
    svc.reply_worldbuild(nid, save(总纲="改后总纲"))

    r = svc.reply_worldbuild(nid, {"action": "redo", "step": "s1"})
    assert r["kind"] == "question" and r["step"] == "s1"
    r = svc.reply_worldbuild(nid, ANSWER["s1"])
    assert r["kind"] == "step_review" and r["docs"] == {"总纲": "总纲重做稿"}
    r = svc.reply_worldbuild(nid, APPROVE)

    assert r["kind"] == "question" and r["step"] == "s2"  # 接着走后面的站是详细模式的问答


def test_new_worldbuild_after_goto_and_confirm_runs_like_a_fresh_pass(tmp_path):
    svc, fake, nid = quick_to_final(tmp_path, extra=[followup_done(), D1, followup_done(), D2])
    svc.reply_worldbuild(nid, GOTO_S1)
    svc.reply_worldbuild(nid, save(总纲="改后总纲"))
    assert svc.reply_worldbuild(nid, CONFIRM) == {"done": True}

    r = svc.start_worldbuild(nid, "detailed")
    assert r["kind"] == "question" and r["step"] == "s1"
    svc.reply_worldbuild(nid, ANSWER["s1"])
    r = svc.reply_worldbuild(nid, APPROVE)
    assert r["kind"] == "question" and r["step"] == "s2"


# ---- 老断点：状态里没有第 2 轮新增的字段 ----

NEW_FIELDS = {"round", "cards", "return_node", "return_step", "parked"}


def start_legacy(svc, nid):
    """直接用缺新字段的初始状态启动，模拟升级前创建、还没走完的补完。"""
    old = {k: v for k, v in start_input(nid, "detailed", "").items() if k not in NEW_FIELDS}
    with svc._flow(nid, svc._world_thread(nid), svc._world_build(nid)) as (graph, _, cfg):
        graph.invoke(old, cfg)


def test_legacy_state_answer_and_approve_still_work(tmp_path):
    svc, _ = make_world_service(tmp_path, [followup_done(), D1])
    nid = new_novel(svc)
    start_legacy(svc, nid)
    assert svc.pending_worldbuild(nid)["kind"] == "question"

    r = svc.reply_worldbuild(nid, ANSWER["s1"])
    assert r["kind"] == "step_review" and r["docs"] == {"总纲": "总纲一稿"}
    r = svc.reply_worldbuild(nid, APPROVE)
    assert r["kind"] == "question" and r["step"] == "s2"


def test_legacy_state_followup_card_does_not_crash(tmp_path):
    # 追问卡路径要读 cards / round：旧状态里没有，节点必须兜底
    svc, _ = make_world_service(tmp_path, [followup_card("more"), followup_done(), D1])
    nid = new_novel(svc)
    start_legacy(svc, nid)

    r = svc.reply_worldbuild(nid, ANSWER["s1"])
    assert r["kind"] == "question" and r["card"]["questions"][0]["id"] == "more"
    assert svc.reply_worldbuild(nid, ans("more"))["kind"] == "step_review"


# ---- 通读问题跳回：focus_issue ----


def test_goto_from_final_with_issue_shows_it_in_step_edit(tmp_path):
    issue = {"doc": "总纲", "problem": "和主角卡矛盾", "quote": "总纲终稿"}
    svc, _ = make_world_service(tmp_path, [D1, D2, D3, review_reply([issue])])
    nid = new_novel(svc)
    svc.start_worldbuild(nid, "quick", "")

    r = svc.reply_worldbuild(nid, {"action": "goto", "step": "s1", "issue": 0})

    assert r["kind"] == "step_edit" and r["issue"] == {**issue, "step": "s1"}


def test_goto_without_issue_has_no_issue_in_step_edit(tmp_path):
    svc, _, nid = quick_to_final(tmp_path)
    assert svc.reply_worldbuild(nid, {"action": "goto", "step": "s2"})["issue"] is None


def test_check_goto_issue_must_exist_on_final(check):
    final = payload("final", current=3, issues=[{"doc": "总纲", "step": "s1"}])
    assert check({"action": "goto", "step": "s1", "issue": 0}, final)["issue"] == 0
    for bad_reply, bad_payload in [
        ({"action": "goto", "step": "s1", "issue": 1}, final),
        ({"action": "goto", "step": "s1", "issue": -1}, final),
        ({"action": "goto", "step": "s2", "issue": 0}, final),  # 问题属于 s1，不能拿去跳 s2
        ({"action": "goto", "step": "s1", "issue": 0}, payload("step_review", current=1)),
    ]:
        with pytest.raises(InvalidInput):
            check(bad_reply, bad_payload)


def test_issue_does_not_stick_after_cancel_and_later_goto(tmp_path):
    issue = {"doc": "总纲", "problem": "矛盾", "quote": "总纲终稿"}
    svc, _ = make_world_service(tmp_path, [D1, D2, D3, review_reply([issue])])
    nid = new_novel(svc)
    svc.start_worldbuild(nid, "quick", "")
    assert svc.reply_worldbuild(nid, {"action": "goto", "step": "s1", "issue": 0})["issue"] is not None
    assert svc.reply_worldbuild(nid, {"action": "cancel"})["kind"] == "final"

    assert svc.reply_worldbuild(nid, {"action": "goto", "step": "s2"})["issue"] is None


# ---- 意见流程：不许 rest_auto；跳回期间可放弃修改 ----


def test_rest_auto_on_opinion_card_is_rejected(tmp_path):
    svc, _, nid, _ = at_question(tmp_path, "s2", extra=[followup_done(), D2, followup_card("tone")])
    svc.reply_worldbuild(nid, ANSWER["s2"])
    r = svc.reply_worldbuild(nid, {"action": "object", "feedback": "反派脸谱化"})
    assert r["kind"] == "question" and r["opinion"] and not r["away"]

    with pytest.raises(InvalidInput):
        svc.reply_worldbuild(nid, {"action": "rest_auto"})
    assert svc.pending_worldbuild(nid) == r


def test_cancel_outside_away_is_rejected(check):
    with pytest.raises(InvalidInput):
        check(CANCEL, payload("step_review", away=False))


FLOW_KEYS = PARKED_KEYS + ("mode", "decision")


def abandon_from(tmp_path, kind):
    """s3 第 2 轮卡跳去 s1 改，走到 kind（step_review 或意见卡 question）后放弃：回到原卡，状态和磁盘逐字段不变。"""
    extra = (
        [followup_card("tone"), draft_reply(总纲="模型改稿")]
        if kind == "question"
        else [followup_done(), draft_reply(总纲="模型改稿")]
    )
    svc, fake, nid, before = question_with_second_round(tmp_path, extra=extra)
    state = {k: state_of(svc, nid)[k] for k in PARKED_KEYS}
    files = disk(tmp_path, nid)
    svc.reply_worldbuild(nid, GOTO_S1)
    r = svc.reply_worldbuild(nid, {"action": "object", "feedback": "节奏再快一点", "docs": {"总纲": "总纲一稿"}})
    assert r["kind"] == kind and r["away"]
    calls = len(fake.calls)

    assert svc.reply_worldbuild(nid, CANCEL) == before

    now = state_of(svc, nid)
    assert {k: now[k] for k in PARKED_KEYS} == state
    assert now["parked"] is None and disk(tmp_path, nid) == files
    assert len(fake.calls) == calls


def test_abandon_from_away_review_restores_everything(tmp_path):
    abandon_from(tmp_path, "step_review")


def test_abandon_from_away_opinion_card_restores_everything(tmp_path):
    abandon_from(tmp_path, "question")


def test_abandon_drops_answers_and_cards_added_by_the_opinion_round(tmp_path):
    svc, _, nid, before = question_with_second_round(
        tmp_path, extra=[followup_card("tone"), draft_reply(总纲="模型改稿")]
    )
    svc.reply_worldbuild(nid, GOTO_S1)
    svc.reply_worldbuild(nid, {"action": "object", "feedback": "换个调子", "docs": {"总纲": "总纲一稿"}})
    r = svc.reply_worldbuild(nid, ans("tone", "幽默"))
    assert r["kind"] == "step_review"
    assert state_of(svc, nid)["answers"]["s1"][-1]["answer"] == "幽默"

    assert svc.reply_worldbuild(nid, CANCEL) == before

    assert not any(rec.get("answer") == "幽默" for rec in state_of(svc, nid)["answers"].get("s1", []))
    assert len(state_of(svc, nid)["cards"].get("s1", [])) <= 1


def test_come_home_without_parked_does_not_crash(tmp_path):
    svc, _, nid, before = question_with_second_round(tmp_path)
    svc.reply_worldbuild(nid, GOTO_S1)
    with svc._flow(nid, svc._world_thread(nid), svc._world_build(nid)) as (graph, _, cfg):
        # 模拟旧版 step_edit 的断点：没有 parked，已决定放弃
        graph.update_state(cfg, {"parked": None, "decision": CANCEL}, as_node="step_edit")
        graph.invoke(None, cfg)

    r = svc.pending_worldbuild(nid)

    assert r["kind"] == "question" and r["step"] == before["step"]
