"""章节规划图的流程测试：不经 service，直接用 InMemorySaver + Command(resume=…) 驱动 plan_graph。"""

import json

import pytest

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from conftest import CHAPTER, FakeChat
from novel_platform import storage
from novel_platform.errors import InvalidInput
from novel_platform.discussion import SKIPPED
from novel_platform.llm import PROMPTS_DIR
from novel_platform.parsing import parse_plan_guide
from novel_platform.plan_graph import build_plan_graph, start_input

GUIDE = parse_plan_guide((PROMPTS_DIR / "plan_guide.json").read_text(encoding="utf-8"))
DOC_NAMES = ["总纲", "主角卡"]
CFG = {"configurable": {"thread_id": "t"}}

DONE = '{"done": true, "card": null, "suggestions": []}'
OUTLINE = "# 第一卷\n主角入山，历经磨难，终成一方人物。"
OUTLINE_V2 = "# 第一卷（改）\n换一种走法。"
CARD = "【建议位置】\n卷中部\n【故事卡】\n# 初见\n正文一"
CARD_V2 = "【建议位置】\n卷末尾\n【故事卡】\n# 重逢\n正文二"
BAD_CARD = "只有一段话，没有标签"

ANSWER = {
    "action": "answer",
    "answers": {"function": {"choices": ["推动主线"], "text": ""}, "idea": {"choices": [], "text": "主角入山"}},
}
ANSWER_OUTLINE = {
    "action": "answer",
    "answers": {
        "want": {"choices": [], "text": "主角入山"},
        "block": {"choices": [], "text": ""},
        "end": {"choices": [], "text": ""},
    },
}
ANSWER_2 = {"action": "answer", "answers": {"q1": {"choices": ["甲"], "text": ""}}}
SKIP = {"action": "skip"}
BACK = {"action": "back_round"}
DISCARD = {"action": "discard"}
APPROVE = {"action": "approve"}
RETRY = {"action": "retry"}


def followup(qid="q1"):
    """追问回复：不 done，给出一张含一个问题的新卡。"""
    return json.dumps(
        {
            "done": False,
            "card": {
                "questions": [
                    {
                        "id": qid,
                        "header": "h",
                        "question": "问？",
                        "options": [{"label": "甲", "description": "d"}],
                        "multi": False,
                    }
                ]
            },
            "suggestions": [],
        },
        ensure_ascii=False,
    )


class Chat(FakeChat):
    """FakeChat + 开关：explode 为真时调用直接抛错（模拟网络失败）。

    注意：FakeListChatModel 读到最后一条后下标会绕回 0，预设用完并不会抛错，所以要出错就得用这个开关或给坏回复。"""

    explode: bool = False

    def _call(self, messages, stop=None, run_manager=None, **kwargs):
        if self.explode:
            self.calls.append((messages[0].content, messages[-1].content))
            raise RuntimeError("boom")
        return super()._call(messages, stop, run_manager, **kwargs)


class Env:
    def __init__(self, tmp_path, responses, target="card", guide=None):
        # 默认只追问一轮：下面的流程用例按"首卡一轮、追问一轮、起草"构造回复，与指导文件里的 max_rounds 无关
        self.root = tmp_path
        self.nid = storage.create(tmp_path, "测试")
        self.target = target
        self.fake = Chat(responses=list(responses))
        self.guide = guide or guide_with_rounds(1)
        self.saver = InMemorySaver()
        self.graph = self.build()

    def build(self):
        return build_plan_graph(self.guide, self.root, self.nid, DOC_NAMES, lambda: self.fake, self.saver)

    def restart_process(self):
        """模拟进程重启：丢掉内存里的图，用同一份检查点重新构图。"""
        self.graph = self.build()

    def start(self, card_id="", idea=""):
        return self.graph.invoke(start_input(self.nid, self.target, idea, card_id, self.guide), CFG)

    def send(self, reply):
        return self.graph.invoke(Command(resume=reply), CFG)

    def values(self):
        return self.graph.get_state(CFG).values

    def plan_dir_exists(self):
        return (storage._novel_dir(self.root, self.nid) / "规划").exists()

    def to_review(self):
        """card 目标：首卡 -> 追问 -> 第二张卡 -> 起草，停在 review（需要 responses = [followup, 草稿 ...]）。"""
        self.start()
        self.send(ANSWER)
        return self.send(ANSWER_2)

    def skip_to_review(self):
        """首卡直接跳过，停在 review（responses 只需草稿）。"""
        self.start()
        return self.send(SKIP)


def pv(out):
    """暂停内容"""
    return out["__interrupt__"][0].value


def guide_with_rounds(n):
    return {**GUIDE, "max_rounds": n}


def first_card_ids(target):
    item = next(t for t in GUIDE["targets"] if t["id"] == target)
    return [q["id"] for q in item["questions"]]


# ---- 1. 首卡来自指导文件，不调模型 ----


def test_first_card_comes_from_guide_for_both_targets(tmp_path):
    for target in ("outline", "card"):
        env = Env(tmp_path, [], target)
        v = pv(env.start())
        assert v["kind"] == "question" and v["target"] == target
        assert v["round"] == 0 and v["can_back"] is False
        assert [q["id"] for q in v["card"]["questions"]] == first_card_ids(target)
        assert v["answers"] == {}
        assert env.fake.calls == []


def test_start_input_seeds_stripped_answer_and_rejects_guide_without_seed_question():
    seeded = start_input("n", "card_edit", "  改得狠一点  ", "c1", GUIDE)["answers"][0]
    assert seeded["answer"] == seeded["text"] == "改得狠一点"
    broken = {
        **GUIDE,
        "targets": [
            {**t, "questions": [q for q in t["questions"] if q["id"] != "change"]} if t["id"] == "card_edit" else t
            for t in GUIDE["targets"]
        ],
    }
    with pytest.raises(InvalidInput, match="change"):
        start_input("n", "card_edit", "改", "c1", broken)


# ---- 2/3. 完整走通 ----


def test_card_full_flow(tmp_path):
    env = Env(tmp_path, [followup("q1"), CARD])
    env.start()
    out = env.send(ANSWER)  # 追问：调模型一次，出第二张卡
    v = pv(out)
    assert v["kind"] == "question" and v["round"] == 1 and v["can_back"] is True
    assert v["card"]["questions"][0]["id"] == "q1" and v["answers"] == {}
    assert len(env.fake.calls) == 1 and "主角入山" in env.fake.calls[0][1]

    out = env.send(ANSWER_2)  # max_rounds=1：不再追问，直接起草
    v = pv(out)
    assert len(env.fake.calls) == 2
    assert v["kind"] == "review" and v["target"] == "card" and v["revision"] == 0
    assert v["draft"]["position"] == "卷中部" and v["draft"]["body"] == "# 初见\n正文一"
    card_id = v["draft"]["id"]
    assert card_id
    assert not env.plan_dir_exists()  # interrupt 之前没有副作用

    out = env.send(APPROVE)
    assert "__interrupt__" not in out
    assert out["result"] == {"target": "card", "id": card_id}
    cards = storage.read_cards(tmp_path, env.nid)
    assert cards == [
        {"id": card_id, "position": "卷中部", "title": "初见", "body": "# 初见\n正文一", "status": "施工中"}
    ]


def test_outline_full_flow(tmp_path):
    env = Env(tmp_path, [followup("q1"), OUTLINE], "outline")
    env.start()
    assert pv(env.send(ANSWER_OUTLINE))["round"] == 1
    v = pv(env.send(ANSWER_2))
    assert v["kind"] == "review" and v["target"] == "outline" and v["draft"] == {"body": OUTLINE}
    assert not env.plan_dir_exists()

    out = env.send(APPROVE)
    assert out["result"] == {"target": "outline"}
    assert storage.read_outline(tmp_path, env.nid) == OUTLINE


# ---- 4. 模型直接判 done ----


def test_followup_done_goes_straight_to_draft(tmp_path):
    env = Env(tmp_path, [DONE, CARD])
    env.start()
    v = pv(env.send(ANSWER))
    assert v["kind"] == "review" and v["can_back"] is True and v["round"] == 0
    assert len(env.fake.calls) == 2  # 追问一次 + 起草一次，没有第二张卡
    assert env.values()["cards"] == [None]


# ---- 5/6. skip ----


def test_skip_goes_to_draft_with_skipped_record(tmp_path):
    env = Env(tmp_path, [CARD])
    v = pv(env.skip_to_review())
    assert v["kind"] == "review"
    assert len(env.fake.calls) == 1  # 只有起草，没有追问
    answers = env.values()["answers"]
    assert len(answers) == 1 and answers[0]["answer"] == SKIPPED["answer"] == "作者跳过"
    assert answers[0]["round"] == 0


def test_empty_answer_counts_as_skip(tmp_path):
    env = Env(tmp_path, [CARD])
    env.start()
    out = env.send({"action": "answer", "answers": {}})
    assert pv(out)["kind"] == "review"  # 没有再发同一张首卡
    answers = env.values()["answers"]
    assert len(answers) == 1 and answers[0]["answer"] == "作者跳过" and answers[0]["round"] == 0
    assert len(env.fake.calls) == 1


# ---- 7. 同一轮重答不堆积 ----


def test_reanswering_same_round_replaces_old_answers(tmp_path):
    env = Env(tmp_path, [followup("q1"), CARD, CARD_V2])
    env.to_review()
    v = pv(env.send(BACK))
    assert v["kind"] == "question" and v["round"] == 1
    new = {"action": "answer", "answers": {"q1": {"choices": [], "text": "新答案"}}}
    v = pv(env.send(new))
    assert v["kind"] == "review"
    answers = env.values()["answers"]
    round1 = [a for a in answers if a["round"] == 1]
    assert len(round1) == 1 and round1[0]["answer"] == "新答案"
    assert len([a for a in answers if a["round"] == 0]) == 2  # 首卡的答案还在


# ---- 8. back_round ----


def test_back_from_second_card_to_first_card(tmp_path):
    env = Env(tmp_path, [followup("q1"), followup("q2")])
    env.start()
    env.send(ANSWER)
    v = pv(env.send(BACK))  # 在第二张卡（round 1）上退回首卡
    assert v["kind"] == "question" and v["round"] == 0 and v["can_back"] is False
    assert v["answers"] == {
        "function": {"choices": ["推动主线"], "text": ""},
        "idea": {"choices": [], "text": "主角入山"},
    }
    assert [q["id"] for q in v["card"]["questions"]] == first_card_ids("card")
    assert env.values()["cards"] == [None]

    v = pv(env.send(ANSWER))  # 重新答首卡：重新调模型追问，得到新卡
    assert v["round"] == 1 and v["card"]["questions"][0]["id"] == "q2"
    assert len(env.fake.calls) == 2
    assert all(a["round"] == 0 for a in env.values()["answers"])


def test_back_drops_later_cards(tmp_path):
    env = Env(tmp_path, [followup("q1"), followup("q2"), followup("q3")], guide=guide_with_rounds(2))
    env.start()
    env.send(ANSWER)
    v = pv(env.send(ANSWER_2))
    assert v["round"] == 2 and v["card"]["questions"][0]["id"] == "q2"
    v = pv(env.send(BACK))  # 第三张卡退回第二张
    assert v["round"] == 1 and v["can_back"] is True
    assert v["card"]["questions"][0]["id"] == "q1"
    assert v["answers"] == {"q1": {"choices": ["甲"], "text": ""}}
    assert len(env.values()["cards"]) == 2  # 之后的卡被丢弃
    v = pv(env.send(ANSWER_2))  # 重答后重新追问
    assert v["round"] == 2 and v["card"]["questions"][0]["id"] == "q3"


def test_back_from_review_to_last_answered_round(tmp_path):
    env = Env(tmp_path, [followup("q1"), CARD, CARD_V2])
    env.to_review()
    v = pv(env.send(BACK))
    assert v["kind"] == "question" and v["round"] == 1 and v["can_back"] is True
    assert v["card"]["questions"][0]["id"] == "q1"
    assert v["answers"] == {"q1": {"choices": ["甲"], "text": ""}}
    state = env.values()
    assert state["draft"] == {} and state["revision"] == 0 and len(state["cards"]) == 2
    v = pv(env.send(ANSWER_2))  # 重新走到 draft
    assert v["kind"] == "review" and v["draft"]["body"] == "# 重逢\n正文二"


def test_back_from_review_keeps_cards_up_to_last_round(tmp_path):
    env = Env(tmp_path, [followup("q1"), followup("q2"), CARD], guide=guide_with_rounds(2))
    env.start()
    env.send(ANSWER)
    env.send(ANSWER_2)
    env.send({"action": "skip"})  # 第三张卡跳过 -> 起草
    assert len(env.values()["cards"]) == 3
    v = pv(env.send(BACK))
    assert v["round"] == 2 and len(env.values()["cards"]) == 3  # 最后答的就是第 2 轮，卡都还在


# ---- 9. object ----


def test_object_redrafts_with_previous_and_feedback_keeping_id(tmp_path):
    env = Env(tmp_path, [DONE, CARD, CARD_V2])
    env.start()
    first = pv(env.send(ANSWER))
    v = pv(env.send({"action": "object", "feedback": "节奏太慢"}))
    last_input = env.fake.calls[-1][1]
    assert "## 你上一版的稿子" in last_input and "# 初见\n正文一" in last_input
    assert "## 作者的修改意见" in last_input and "节奏太慢" in last_input
    assert v["kind"] == "review" and v["revision"] == 1
    assert v["draft"]["body"] == "# 重逢\n正文二"
    assert v["draft"]["id"] == first["draft"]["id"]
    # 第一次起草的输入里没有这两段
    assert "## 你上一版的稿子" not in env.fake.calls[1][1]


# ---- 10. edit ----


def test_edit_card_returns_to_review_without_writing(tmp_path):
    env = Env(tmp_path, [DONE, CARD])
    env.start()
    first = pv(env.send(ANSWER))
    # 带 position：更新位置
    v = pv(env.send({"action": "edit", "body": "# 新标题\n新正文", "position": "卷末尾"}))
    assert v["kind"] == "review"
    assert v["draft"] == {"id": first["draft"]["id"], "position": "卷末尾", "body": "# 新标题\n新正文"}
    assert not env.plan_dir_exists()
    # 不带 position：保留原位置
    v = pv(env.send({"action": "edit", "body": "# 再改\n再改正文"}))
    assert v["draft"]["position"] == "卷末尾" and v["draft"]["body"] == "# 再改\n再改正文"
    assert not env.plan_dir_exists()
    assert len(env.fake.calls) == 2  # edit 不调模型

    env.send(APPROVE)
    cards = storage.read_cards(tmp_path, env.nid)
    assert len(cards) == 1
    assert cards[0]["position"] == "卷末尾" and cards[0]["body"] == "# 再改\n再改正文" and cards[0]["title"] == "再改"


def test_edit_card_keeps_original_position_when_not_given(tmp_path):
    env = Env(tmp_path, [DONE, CARD])
    env.start()
    env.send(ANSWER)
    v = pv(env.send({"action": "edit", "body": "# 改\n改"}))
    assert v["draft"]["position"] == "卷中部"


def test_edit_outline_has_no_position_key(tmp_path):
    env = Env(tmp_path, [DONE, OUTLINE], "outline")
    env.start()
    env.send(ANSWER_OUTLINE)
    v = pv(env.send({"action": "edit", "body": "# 手改的卷纲"}))
    assert v["kind"] == "review" and v["draft"] == {"body": "# 手改的卷纲"}
    assert "position" not in v["draft"]
    assert not env.plan_dir_exists()
    env.send(APPROVE)
    assert storage.read_outline(tmp_path, env.nid) == "# 手改的卷纲"


# ---- 11. discard ----


def test_discard_in_question(tmp_path):
    env = Env(tmp_path, [])
    env.start()
    out = env.send(DISCARD)
    assert "__interrupt__" not in out and out["result"] == {"discarded": True}
    assert not env.plan_dir_exists()
    assert env.graph.get_state(CFG).next == ()


def test_discard_in_review(tmp_path):
    env = Env(tmp_path, [CARD])
    env.skip_to_review()
    out = env.send(DISCARD)
    assert "__interrupt__" not in out and out["result"] == {"discarded": True}
    assert not env.plan_dir_exists()
    assert env.graph.get_state(CFG).next == ()


def test_discard_in_error_pause(tmp_path):
    env = Env(tmp_path, [BAD_CARD, BAD_CARD])
    out = env.skip_to_review()
    assert pv(out)["kind"] == "error"
    out = env.send(DISCARD)
    assert "__interrupt__" not in out and out["result"] == {"discarded": True}
    assert not env.plan_dir_exists()


# ---- 12. 出错暂停 ----


def test_draft_format_error_pauses_and_retry_succeeds(tmp_path):
    env = Env(tmp_path, [BAD_CARD, BAD_CARD])  # format_retries=1：两次坏回复才算失败
    v = pv(env.skip_to_review())
    assert v["kind"] == "error" and v["message"] and v["can_back"] is True
    assert len(env.fake.calls) == 2
    env.fake.refill(CARD)
    v = pv(env.send(RETRY))
    assert v["kind"] == "review" and v["draft"]["body"] == "# 初见\n正文一"
    assert env.values()["error"] is None


def test_draft_model_exception_pauses_and_retry_succeeds(tmp_path):
    env = Env(tmp_path, [CARD])
    env.fake.explode = True
    v = pv(env.skip_to_review())
    assert v["kind"] == "error" and v["message"]
    env.fake.explode = False
    env.fake.refill(CARD)
    assert pv(env.send(RETRY))["kind"] == "review"


def test_error_back_round_returns_to_last_answered_round(tmp_path):
    env = Env(tmp_path, [followup("q1"), BAD_CARD, BAD_CARD])
    env.start()
    env.send(ANSWER)
    v = pv(env.send(ANSWER_2))
    assert v["kind"] == "error"
    v = pv(env.send(BACK))
    assert v["kind"] == "question" and v["round"] == 1 and v["can_back"] is True
    assert v["card"]["questions"][0]["id"] == "q1"
    assert v["answers"] == {"q1": {"choices": ["甲"], "text": ""}}
    assert env.values()["error"] is None


def test_question_stage_error_pauses_and_retry_returns_to_question(tmp_path):
    env = Env(tmp_path, [followup("q1")])
    env.start()
    env.fake.explode = True
    v = pv(env.send(ANSWER))
    assert v["kind"] == "error" and v["message"] and v["can_back"] is True
    env.fake.explode = False
    env.fake.refill(followup("q9"))
    v = pv(env.send(RETRY))
    assert v["kind"] == "question" and v["round"] == 1 and v["card"]["questions"][0]["id"] == "q9"


# ---- 13. 输入内容 ----


def test_card_input_contains_outline_and_card_list_but_not_card_body(tmp_path):
    env = Env(tmp_path, [DONE, CARD])
    storage.write_outline(tmp_path, env.nid, "卷纲正文：主角一路向北")
    storage.add_card(tmp_path, env.nid, "abc", "开头", "# 旧卡标题\n旧卡正文秘密内容")
    env.start()
    env.send(ANSWER)
    draft_input = env.fake.calls[-1][1]
    assert "卷纲正文：主角一路向北" in draft_input
    assert "- abc（开头）旧卡标题" in draft_input
    assert "旧卡正文秘密内容" not in draft_input
    assert "主角入山" in draft_input  # 作答也进了输入


def test_outline_input_has_no_outline_or_card_sections(tmp_path):
    env = Env(tmp_path, [DONE, OUTLINE], "outline")
    storage.add_card(tmp_path, env.nid, "abc", "开头", "# 旧卡标题\n旧卡正文")
    env.start()
    env.send(ANSWER_OUTLINE)
    assert len(env.fake.calls) == 2
    for _, text in env.fake.calls:
        assert "## 卷纲" not in text
        assert "## 这一卷已有的故事卡" not in text
        assert "旧卡标题" not in text


# ---- 14. 重新启动重置状态 ----


def test_restart_after_finish_resets_state(tmp_path):
    env = Env(tmp_path, [DONE, CARD])
    env.start()
    env.send(ANSWER)
    out = env.send(APPROVE)
    assert out["result"]["target"] == "card"

    v = pv(env.start())
    assert v["kind"] == "question" and v["round"] == 0 and v["answers"] == {}
    state = env.values()
    assert state["draft"] == {} and state["answers"] == [] and state["result"] is None
    assert state["revision"] == 0 and state["feedback"] == "" and state["cards"] == [None]


def test_restart_after_abandoning_midway_resets_state(tmp_path):
    env = Env(tmp_path, [CARD])
    env.skip_to_review()
    env.send({"action": "object", "feedback": "重来"})  # 回到 review 前先留下 feedback / revision
    v = pv(env.start())
    assert v["kind"] == "question" and v["round"] == 0
    state = env.values()
    assert state["draft"] == {} and state["answers"] == [] and state["result"] is None
    assert state["revision"] == 0 and state["feedback"] == "" and state["error"] is None


# ---- 15. chapter 目标：写章 ----

CHAPTER_V2 = """【标题】再入山门
【正文】
换一种写法的正文。
"""
ANSWER_CHAPTER = {"action": "answer", "answers": {"beat": {"choices": [], "text": "这章写入山"}}}


def chapter_env(tmp_path, responses):
    """chapter 目标，并先建好一张故事卡；返回 (env, 卡编号)。"""
    env = Env(tmp_path, responses, "chapter")
    storage.add_card(tmp_path, env.nid, "abc", "开头", "# 初见\n卡的正文")
    return env, "abc"


def chapter_file(env, card_id, no):
    return storage._novel_dir(env.root, env.nid) / "规划" / "卷01" / "故事卡" / card_id / f"{no:04d}.md"


def test_chapter_first_card_comes_from_guide_without_calling_model(tmp_path):
    env, cid = chapter_env(tmp_path, [])
    v = pv(env.start(cid))
    assert v["kind"] == "question" and v["target"] == "chapter" and v["round"] == 0
    assert [q["id"] for q in v["card"]["questions"]] == first_card_ids("chapter")
    assert env.fake.calls == []


def test_chapter_full_flow_writes_under_card_folder(tmp_path):
    env, cid = chapter_env(tmp_path, [followup("q1"), CHAPTER])
    env.start(cid)
    v = pv(env.send(ANSWER_CHAPTER))  # 追问一轮
    assert v["kind"] == "question" and v["round"] == 1
    v = pv(env.send(ANSWER_2))
    assert v["kind"] == "review" and v["target"] == "chapter"
    assert v["draft"] == {"title": "初入山门", "body": "林风走进青云山，见到了陈玄。"}
    assert not chapter_file(env, cid, 1).exists()  # 审阅前不写盘

    out = env.send(APPROVE)
    assert "__interrupt__" not in out
    assert out["result"] == {"target": "chapter", "card_id": cid, "no": 1}
    assert chapter_file(env, cid, 1).read_text(encoding="utf-8") == "# 初入山门\n\n林风走进青云山，见到了陈玄。"
    assert storage.read_card(tmp_path, env.nid, cid)["body"] == "# 初见\n卡的正文"  # 卡本身不动


def test_chapter_second_write_gets_0002_and_input_has_first_chapter(tmp_path):
    env, cid = chapter_env(tmp_path, [CHAPTER, CHAPTER_V2])
    env.start(cid)
    env.send(SKIP)
    env.send(APPROVE)

    # 同一个 thread 再开一次：状态要被重置，而不是接着上次的结果
    assert pv(env.start(cid))["kind"] == "question"
    assert pv(env.send(SKIP))["kind"] == "review"
    draft_input = env.fake.calls[-1][1]
    assert "初入山门" in draft_input and "林风走进青云山，见到了陈玄。" in draft_input

    out = env.send(APPROVE)
    assert out["result"] == {"target": "chapter", "card_id": cid, "no": 2}
    assert chapter_file(env, cid, 2).read_text(encoding="utf-8") == "# 再入山门\n\n换一种写法的正文。"
    assert chapter_file(env, cid, 1).is_file()


def test_chapter_skip_first_card_goes_straight_to_draft(tmp_path):
    env, cid = chapter_env(tmp_path, [CHAPTER])
    env.start(cid)
    v = pv(env.send(SKIP))
    assert v["kind"] == "review" and v["draft"]["title"] == "初入山门"
    assert len(env.fake.calls) == 1  # 只有起草，没有追问
    assert "作者跳过" in env.fake.calls[0][1]


def test_chapter_idea_goes_into_draft_input(tmp_path):
    env, cid = chapter_env(tmp_path, [CHAPTER])
    env.start(cid, idea="这章要写一场比武")
    env.send(SKIP)
    assert "这章要写一场比武" in env.fake.calls[0][1]


def test_chapter_input_has_card_outline_and_skill(tmp_path):
    env, cid = chapter_env(tmp_path, [CHAPTER])
    storage.write_outline(tmp_path, env.nid, "卷纲正文：主角一路向北")
    env.start(cid)
    env.send(SKIP)
    text = env.fake.calls[0][1]
    skill = (PROMPTS_DIR / "writing_skill.md").read_text(encoding="utf-8").strip()
    assert "卷纲正文：主角一路向北" in text and "卡的正文" in text
    assert skill in text


def test_chapter_object_redrafts_with_previous_title_body_and_feedback(tmp_path):
    env, cid = chapter_env(tmp_path, [CHAPTER, CHAPTER_V2])
    env.start(cid)
    env.send(SKIP)
    v = pv(env.send({"action": "object", "feedback": "节奏太慢"}))
    last = env.fake.calls[-1][1]
    assert "你上一版的稿子" in last and "初入山门" in last and "林风走进青云山，见到了陈玄。" in last
    assert "作者的修改意见" in last and "节奏太慢" in last
    assert v["kind"] == "review" and v["revision"] == 1
    assert v["draft"] == {"title": "再入山门", "body": "换一种写法的正文。"}
    assert "你上一版的稿子" not in env.fake.calls[0][1]  # 第一次起草没有
    assert not chapter_file(env, cid, 1).exists()


def test_chapter_discard_writes_nothing(tmp_path):
    env, cid = chapter_env(tmp_path, [CHAPTER])
    env.start(cid)
    env.send(SKIP)
    out = env.send(DISCARD)
    assert "__interrupt__" not in out and out["result"] == {"discarded": True}
    assert not chapter_file(env, cid, 1).parent.exists()
    assert env.graph.get_state(CFG).next == ()


def test_chapter_model_error_pauses_and_retry_succeeds(tmp_path):
    env, cid = chapter_env(tmp_path, [CHAPTER])
    env.fake.explode = True
    env.start(cid)
    v = pv(env.send(SKIP))
    assert v["kind"] == "error" and v["message"]
    assert not chapter_file(env, cid, 1).parent.exists()
    env.fake.explode = False
    env.fake.refill(CHAPTER)
    v = pv(env.send(RETRY))
    assert v["kind"] == "review" and v["draft"]["title"] == "初入山门"
    assert env.values()["error"] is None


def test_chapter_bad_format_pauses_as_error(tmp_path):
    env, cid = chapter_env(tmp_path, ["没有标签", "还是没有标签"])
    env.start(cid)
    assert pv(env.send(SKIP))["kind"] == "error"


def test_chapter_pauses_all_carry_card_id(tmp_path):
    env, cid = chapter_env(tmp_path, [CHAPTER])
    question = pv(env.start(cid))
    review = pv(env.send(SKIP))
    assert question["kind"] == "question" and question["card_id"] == cid
    assert review["kind"] == "review" and review["card_id"] == cid

    broken, cid2 = chapter_env(tmp_path / "other", [])
    broken.fake.explode = True
    broken.start(cid2)
    error = pv(broken.send(SKIP))
    assert error["kind"] == "error" and error["card_id"] == cid2


def test_non_chapter_pauses_have_empty_card_id(tmp_path):
    env = Env(tmp_path, [CARD])
    assert pv(env.start())["card_id"] == ""
    assert pv(env.send(SKIP))["card_id"] == ""


def test_chapter_question_and_review_pauses_survive_process_restart(tmp_path):
    env, cid = chapter_env(tmp_path, [followup("q1"), CHAPTER])
    env.start(cid)
    env.restart_process()  # 检查点在同一份 saver 里，新构的图要能接着走
    v = pv(env.send(ANSWER_CHAPTER))
    assert v["kind"] == "question" and v["round"] == 1 and v["card_id"] == cid
    env.restart_process()
    v = pv(env.send(ANSWER_2))
    assert v["kind"] == "review" and v["card_id"] == cid
    env.restart_process()
    out = env.send(APPROVE)
    assert out["result"] == {"target": "chapter", "card_id": cid, "no": 1}
    assert chapter_file(env, cid, 1).is_file()


def test_chapter_error_pause_survives_process_restart(tmp_path):
    env, cid = chapter_env(tmp_path, [CHAPTER])
    env.fake.explode = True
    env.start(cid)
    assert pv(env.send(SKIP))["kind"] == "error"
    env.restart_process()
    env.fake.explode = False
    env.fake.refill(CHAPTER)
    v = pv(env.send(RETRY))
    assert v["kind"] == "review" and v["card_id"] == cid


# ---- 16. card_edit 目标：让 AI 改已有的故事卡 ----

CARD_V3 = "【建议位置】\n开头\n【故事卡】\n# 三稿\n正文三"
IDEA_EDIT = "把主角改成女孩"
ANSWER_CHANGE = {"action": "answer", "answers": {"change": {"choices": [], "text": "改成悲剧结尾"}}}


def edit_env(tmp_path, responses, guide=None):
    """card_edit 目标，先建好要改的卡 abc（位置“开头”）和另一张卡 xyz；返回 (env, 卡编号)。"""
    env = Env(tmp_path, responses, "card_edit", guide)
    storage.add_card(tmp_path, env.nid, "abc", "开头", "# 旧卡标题\n旧卡正文")
    storage.add_card(tmp_path, env.nid, "xyz", "卷末尾", "# 另一张卡\n另一张正文")
    return env, "abc"


def section_of(text, heading):
    """取 heading 那一段，到下一个“## ”标题为止。"""
    rest = text.split(heading + "\n", 1)[1]
    return rest.split("\n## ", 1)[0]


def test_card_edit_seeds_answer_and_skips_first_card(tmp_path):
    env, cid = edit_env(tmp_path, [DONE, CARD_V2])
    out = env.start(cid, IDEA_EDIT)
    assert pv(out)["kind"] == "review"  # 没有展示首卡
    assert len(env.fake.calls) == 2  # 追问判断一次，起草一次
    change = next(t for t in GUIDE["targets"] if t["id"] == "card_edit")["questions"][0]
    assert env.values()["answers"] == [
        {
            "id": "change",
            "question": change["question"],
            "answer": IDEA_EDIT,
            "round": 0,
            "choices": [],
            "text": IDEA_EDIT,
        }
    ]


def test_card_edit_approve_overwrites_card_keeping_id_status_and_chapters(tmp_path):
    env, cid = edit_env(tmp_path, [DONE, CARD_V2])
    storage.add_card_chapter(tmp_path, env.nid, cid, "第一章", "章的正文")
    storage.set_card_status(tmp_path, env.nid, cid, "已完成")
    v = pv(env.start(cid, IDEA_EDIT))
    assert v["card_id"] == cid and v["target"] == "card_edit"
    assert storage.read_card(tmp_path, env.nid, cid)["body"] == "# 旧卡标题\n旧卡正文"  # 审阅前不写盘
    out = env.send(APPROVE)
    assert out["result"] == {"target": "card_edit", "card_id": cid}
    card = storage.read_card(tmp_path, env.nid, cid)
    assert (card["id"], card["position"], card["body"], card["status"]) == (cid, "卷末尾", "# 重逢\n正文二", "已完成")
    assert storage.read_card_chapters(tmp_path, env.nid, cid) == [{"no": 1, "title": "第一章", "body": "章的正文"}]
    assert sorted(c["id"] for c in storage.read_cards(tmp_path, env.nid)) == ["abc", "xyz"]  # 没有多出新卡


def test_card_edit_followup_card_then_draft(tmp_path):
    env, cid = edit_env(tmp_path, [followup("q1"), CARD_V2])
    v = pv(env.start(cid, IDEA_EDIT))
    assert v["kind"] == "question" and v["round"] == 1 and v["can_back"] is True
    assert v["card"]["questions"][0]["id"] == "q1"
    out = env.send(ANSWER_2)
    assert pv(out)["kind"] == "review"
    assert len(env.fake.calls) == 2
    assert "甲" in env.fake.calls[-1][1]


def test_card_edit_draft_input_has_old_card_position_and_opinion_without_itself_in_card_list(tmp_path):
    env, cid = edit_env(tmp_path, [DONE, CARD_V2])
    storage.write_outline(tmp_path, env.nid, "卷纲正文：主角一路向北")
    storage.add_card_chapter(tmp_path, env.nid, cid, "章标题", "章的正文秘密")
    env.start(cid, IDEA_EDIT)
    text = env.fake.calls[-1][1]
    assert "旧卡正文" in text and "【建议位置】\n开头\n【故事卡】\n# 旧卡标题" in text
    assert IDEA_EDIT in section_of(text, "## 作者的修改意见")
    assert "卷纲正文：主角一路向北" in text
    cards = section_of(text, "## 这一卷已有的故事卡")
    assert "另一张卡" in cards and "abc" not in cards and "旧卡标题" not in cards
    assert "章的正文秘密" not in text  # 改卡不看已写的章


def test_card_edit_opinion_appears_only_where_expected(tmp_path):
    env, cid = edit_env(tmp_path, [DONE, CARD_V2])
    env.start(cid, IDEA_EDIT)
    followup_text, draft_text = env.fake.calls[0][1], env.fake.calls[1][1]
    assert followup_text.count(IDEA_EDIT) == 1  # 追问时只在本轮问答里
    assert "## 作者的一句话想法" not in draft_text
    assert draft_text.count(IDEA_EDIT) == 2  # 本轮问答 + 修改意见
    assert "## 你上一版的稿子" in followup_text and "旧卡正文" in followup_text  # 追问也看得到旧卡
    assert "## 作者的修改意见" not in followup_text


def test_card_edit_object_redrafts_from_previous_draft_with_new_feedback(tmp_path):
    env, cid = edit_env(tmp_path, [DONE, CARD_V2, CARD_V3])
    env.start(cid, IDEA_EDIT)
    v = pv(env.send({"action": "object", "feedback": "再短一点"}))
    assert v["kind"] == "review" and v["draft"]["body"] == "# 三稿\n正文三" and v["revision"] == 1
    text = env.fake.calls[-1][1]
    previous = section_of(text, "## 你上一版的稿子")
    assert "正文二" in previous and "【建议位置】\n卷末尾" in previous
    assert "旧卡正文" not in text  # 上一版是草稿，不再带旧卡
    assert section_of(text, "## 作者的修改意见") == "再短一点"
    assert storage.read_card(tmp_path, env.nid, cid)["body"] == "# 旧卡标题\n旧卡正文"


def test_card_edit_discard_keeps_old_card(tmp_path):
    env, cid = edit_env(tmp_path, [DONE, CARD_V2])
    env.start(cid, IDEA_EDIT)
    out = env.send(DISCARD)
    assert out["result"] == {"discarded": True}
    assert storage.read_card(tmp_path, env.nid, cid)["body"] == "# 旧卡标题\n旧卡正文"


def test_card_edit_back_from_review_returns_to_first_card_with_opinion_prefilled(tmp_path):
    env, cid = edit_env(tmp_path, [DONE, CARD_V2])
    env.start(cid, IDEA_EDIT)
    v = pv(env.send(BACK))
    assert v["kind"] == "question" and v["round"] == 0 and v["can_back"] is False
    assert [q["id"] for q in v["card"]["questions"]] == ["change"]
    assert v["answers"] == {"change": {"choices": [], "text": IDEA_EDIT}}


def test_card_edit_back_from_followup_card_returns_to_first_card_with_opinion_prefilled(tmp_path):
    env, cid = edit_env(tmp_path, [followup("q1")])
    env.start(cid, IDEA_EDIT)
    v = pv(env.send(BACK))
    assert v["round"] == 0 and v["answers"] == {"change": {"choices": [], "text": IDEA_EDIT}}


def test_card_edit_changing_opinion_on_first_card_calls_model_again(tmp_path):
    env, cid = edit_env(tmp_path, [DONE, CARD_V2, DONE, CARD_V3])
    env.start(cid, IDEA_EDIT)
    env.send(BACK)
    v = pv(env.send(ANSWER_CHANGE))
    assert v["kind"] == "review" and v["draft"]["body"] == "# 三稿\n正文三"
    assert len(env.fake.calls) == 4
    assert "改成悲剧结尾" in env.fake.calls[-1][1] and IDEA_EDIT not in env.fake.calls[-1][1]
    assert section_of(env.fake.calls[-1][1], "## 作者的修改意见") == "改成悲剧结尾"


def test_card_edit_skipping_first_card_still_drafts_with_original_idea(tmp_path):
    env, cid = edit_env(tmp_path, [DONE, CARD_V2, CARD_V3])
    env.start(cid, IDEA_EDIT)
    env.send(BACK)
    v = pv(env.send(SKIP))
    assert v["kind"] == "review" and len(env.fake.calls) == 3  # 跳过直接起草，不再追问
    text = env.fake.calls[-1][1]
    assert "作者跳过" in text
    assert section_of(text, "## 作者的修改意见") == IDEA_EDIT


def test_card_edit_drafts_straight_after_max_rounds(tmp_path):
    env, cid = edit_env(tmp_path, [followup("q1"), followup("q2"), CARD_V2], guide_with_rounds(2))
    env.start(cid, IDEA_EDIT)
    v = pv(env.send(ANSWER_2))
    assert v["kind"] == "question" and v["round"] == 2
    v = pv(env.send({"action": "answer", "answers": {"q2": {"choices": ["甲"], "text": ""}}}))
    assert v["kind"] == "review" and len(env.fake.calls) == 3  # 轮数到了不再追问


def test_card_edit_model_error_pauses_and_retry_succeeds(tmp_path):
    env, cid = edit_env(tmp_path, [])
    env.fake.explode = True
    v = pv(env.start(cid, IDEA_EDIT))
    assert v["kind"] == "error" and v["card_id"] == cid
    env.fake.explode = False
    env.fake.refill(DONE, CARD_V2)
    v = pv(env.send(RETRY))
    assert v["kind"] == "review" and v["draft"]["body"] == "# 重逢\n正文二"
    assert storage.read_card(tmp_path, env.nid, cid)["body"] == "# 旧卡标题\n旧卡正文"


def test_card_edit_draft_format_error_pauses_and_retry_succeeds(tmp_path):
    env, cid = edit_env(tmp_path, [DONE, BAD_CARD, BAD_CARD, CARD_V2])
    assert pv(env.start(cid, IDEA_EDIT))["kind"] == "error"
    assert pv(env.send(RETRY))["kind"] == "review"
