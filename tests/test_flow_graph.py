"""开书流程图（flow_graph）：不经 service，直接用 InMemorySaver + Command(resume=…) 驱动。

世界观每一步是图上的一个任务，差异在 flow/tasks 的配置里。
测试用几份世界观指导文件：GUIDE（一步 s1，只有总纲）、CAST_GUIDE（s1 + 写派系的 cast 步）、
MULTI_GUIDE（s1 有三个固定问题、s2 有两个）、chain_guide(n)（n 步，每步两个固定问题）。
"""

import json

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from pydantic import ValidationError

from conftest import FakeChat, write_skill
from novel_platform.storage import changes, docs, novels, refs, state, undo
from novel_platform.flow.discussion import SKIPPED
from novel_platform.errors import InvalidInput
from novel_platform.flow.graph import build_flow_graph, start_input
from novel_platform.flow.tasks import world_tasks
from novel_platform.llm.client import load_prompt
from novel_platform.llm.parsing import parse_guide
from novel_platform.flow.world_replies import FLOW_REPLY

CFG = {"configurable": {"thread_id": "t"}}


def _question(qid, header, text=None):
    return {"id": qid, "header": header, "question": text or f"{header}是什么？", "options": [], "multi": False}


def _guide(docs_spec, steps):
    return parse_guide(json.dumps({"docs": docs_spec, "steps": steps}, ensure_ascii=False))


GUIDE = _guide(
    [
        {"name": "总纲", "spec": "全书的方向", "category": "故事基础"},
        {"name": "主角卡", "spec": "主角的样子", "category": "故事基础"},
    ],
    [
        {
            "id": "s1",
            "title": "故事核",
            "intro": "这本书讲什么",
            "docs": ["总纲"],
            "questions": [_question("genre", "题材", "这本书是什么题材？")],
            "required": [],
        }
    ],
)

CAST_GUIDE = _guide(
    [
        {"name": "总纲", "spec": "全书的方向", "category": "故事基础"},
        {"name": "主角派系", "spec": "主角这一边", "category": "角色设计"},
        {"name": "敌对派系", "spec": "反派那一边", "category": "角色设计"},
    ],
    [
        {
            "id": "s1",
            "title": "故事核",
            "intro": "这本书讲什么",
            "docs": ["总纲"],
            "questions": [_question("idea", "想法")],
            "required": [],
        },
        {
            "id": "cast",
            "title": "角色",
            "intro": "主角和对手是谁",
            "docs": ["主角派系", "敌对派系"],
            "questions": [_question("idea", "角色")],
            "required": ["idea"],
        },
    ],
)

MULTI_GUIDE = _guide(
    [
        {"name": "总纲", "spec": "全书的方向", "category": "故事基础"},
        {"name": "主角卡", "spec": "主角的样子", "category": "故事基础"},
    ],
    [
        {
            "id": "s1",
            "title": "故事核",
            "intro": "这本书讲什么",
            "docs": ["总纲"],
            "questions": [
                _question("a", "甲", "第一题？"),
                _question("b", "乙", "第二题？"),
                _question("c", "丙", "第三题？"),
            ],
        },
        {
            "id": "s2",
            "title": "主角",
            "intro": "主角是谁",
            "docs": ["主角卡"],
            "questions": [_question("d", "丁", "第四题？"), _question("e", "戊", "第五题？")],
        },
    ],
)


def chain_guide(n, **step_fields):
    """n 步，每步两个固定问题、写一份叫「文i」的设定。"""
    return _guide(
        [{"name": f"文{i}", "spec": f"第{i}份", "category": "故事基础"} for i in range(1, n + 1)],
        [
            {
                "id": f"t{i}",
                "title": f"第{i}步",
                "intro": f"说明{i}",
                "docs": [f"文{i}"],
                "questions": [_question("x", "甲", f"{i}-1？"), _question("y", "乙", f"{i}-2？")],
                **step_fields,
            }
            for i in range(1, n + 1)
        ],
    )


def reply(action="draft", say="", question="", fixed=0, skipped=(), **extra):
    """模型的回应 JSON。"""
    body = {"say": say, "action": action, "question": question, "fixed": fixed, "skipped": list(skipped), **extra}
    return json.dumps(body, ensure_ascii=False)


DRAFT = reply()
DRAFT_SKIP_2 = reply(skipped=[{"n": 2, "reason": "作者说过了"}])  # chain_guide 每步两个问题：第 2 个跳过，直接起草
ENTRY = reply("ask", fixed=1)  # 进入一步时模型的判断：照样问第 1 题
FOLLOW = reply("ask", question="主角叫什么？")
SKIP = {"action": "skip"}
BACK = {"action": "back_round"}
DISCARD = {"action": "discard"}
REST = {"action": "rest_auto"}
RETRY = {"action": "retry"}
SAVE = {"action": "save"}
SKIP_STEP = {"action": "skip_step"}
REVISE = {"action": "revise", "text": "再强一点"}


def answer(qid, text):
    return {"action": "answer", "answers": {qid: {"text": text}}}


ANSWER_GENRE = answer("genre", "玄幻")
ANSWER_IDEA = answer("idea", "主角入山")
ANSWER_FOLLOW = answer("followup", "叫林风")

DOC_S1 = "【总纲】\n总纲全文"
DOC_CAST = "【主角派系】\n主角这一边\n【敌对派系】\n反派那一边"


class Chat(FakeChat):
    """FakeChat + 开关：explode 为真时调用直接抛错（模拟网络失败）。"""

    explode: bool = False

    def _call(self, messages, stop=None, run_manager=None, **kwargs):
        if self.explode:
            self.calls.append((messages[0].content, messages[-1].content))
            raise RuntimeError("boom")
        return super()._call(messages, stop, run_manager, **kwargs)


class Env:
    def __init__(self, tmp_path, responses, queue, guide=GUIDE, **start):
        tmp_path.mkdir(parents=True, exist_ok=True)
        self.root = tmp_path
        self.nid = novels.create(tmp_path, "测试")
        self.categories = {d["name"]: d["category"] for d in guide["docs"]}
        self.fake = Chat(responses=list(responses))
        self.tasks = world_tasks(guide)
        self.queue = queue
        self.start_args = start
        self.saver = InMemorySaver()
        self.graph = self.build()

    def build(self):
        ctx = {
            "root": self.root,
            "novel_id": self.nid,
            "categories": self.categories,
            "source": "ai",
        }
        return build_flow_graph(self.tasks, ctx, lambda task_id: self.fake, self.saver)

    def start(self, idea=""):
        return self.graph.invoke(start_input(self.nid, self.queue, idea, **self.start_args), CFG)

    def send(self, reply):
        return self.graph.invoke(Command(resume=reply), CFG)

    def values(self):
        return self.graph.get_state(CFG).values

    def doc(self, name):
        return docs.find_by_name(self.root, self.nid, name, self.categories)

    def ref(self, name):
        found = self.doc(name)
        return refs.make_ref(found["kind"], found["id"])

    def changes(self):
        return changes.read_changes(self.root, self.nid)


def pv(out):
    """暂停内容"""
    return out["__interrupt__"][0].value


@pytest.fixture(autouse=True)
def _clean_undo_store():
    undo._store.clear()
    yield
    undo._store.clear()


# ---- 世界观单步 ----


def test_world_single_step_first_question_answer_draft_review_save(tmp_path):
    env = Env(tmp_path, [DRAFT, DOC_S1], ["s1"])
    v = pv(env.start())
    assert v["kind"] == "question" and v["scope"] == "world"
    assert (v["task"], v["title"], v["index"]) == ("s1", "故事核", 0)
    assert v["tasks"] == [{"id": "s1", "title": "故事核"}]
    assert (v["asked"], v["followups"], v["total"]) == (1, 0, 1)
    assert v["can_back"] is False and v["say"] == "" and v["skipped"] == []
    assert (v["question"], v["question_id"]) == ("这本书是什么题材？", "genre")
    assert env.fake.calls == []  # 第一步的第 1 题不调模型

    r = pv(env.send(ANSWER_GENRE))
    assert r["kind"] == "review" and len(env.fake.calls) == 2  # 一次回应、一次起草
    assert [d["name"] for d in r["docs"]] == ["总纲"] and "总纲全文" in r["docs"][0]["text"]

    out = env.send(SAVE)
    assert "__interrupt__" not in out and out["discarded"] is False
    assert env.doc("总纲")["text"] == "总纲全文"
    assert state.world_done(tmp_path, env.nid) == ["s1"]
    log = env.changes()
    assert len(log) == 1 and log[0]["ref"] == env.ref("总纲") and log[0]["who"] == "ai"
    assert out["results"] == [{"ref": env.ref("总纲"), "change_id": log[0]["change_id"]}]
    changes.undo_change(tmp_path, env.nid, log[0]["change_id"], env.categories)  # 可撤销


def test_review_save_writes_only_after_save_and_revise_goes_back_to_drafting(tmp_path):
    env = Env(tmp_path, [DRAFT, DOC_S1, DOC_S1 + "\n加一句"], ["s1"])
    env.start()
    assert pv(env.send(ANSWER_GENRE))["kind"] == "review"
    assert (
        env.doc("总纲")["text"] == "" and state.world_done(tmp_path, env.nid) == [] and env.changes() == []
    )  # 不回复就不写

    r = pv(env.send(REVISE))
    assert r["kind"] == "review" and "加一句" in r["docs"][0]["text"]
    assert "再强一点" in env.fake.calls[-1][1]  # 作者的话进了起草输入
    assert env.doc("总纲")["text"] == "" and state.world_done(tmp_path, env.nid) == []

    env.send(SAVE)
    assert "加一句" in env.doc("总纲")["text"] and state.world_done(tmp_path, env.nid) == ["s1"]


def test_review_revise_is_limited_by_max_rounds(tmp_path):
    env = Env(tmp_path, [DRAFT, DOC_S1, DOC_S1, DOC_S1], ["s1"])
    env.start()
    assert pv(env.send(ANSWER_GENRE))["can_revise"] is True
    assert pv(env.send(REVISE))["can_revise"] is True  # 改过 1 次，上限 2
    assert pv(env.send(REVISE))["can_revise"] is False


def test_followup_then_draft(tmp_path):
    env = Env(tmp_path, [FOLLOW, DRAFT, DOC_S1], ["s1"])
    env.start()
    v = pv(env.send(ANSWER_GENRE))
    assert v["kind"] == "question" and v["can_back"] is True
    assert (v["question"], v["question_id"], v["asked"], v["followups"]) == ("主角叫什么？", "followup", 1, 1)
    assert "玄幻" in env.fake.calls[0][1]  # 回应的输入带着作者的回答
    assert pv(env.send(ANSWER_FOLLOW))["kind"] == "review" and len(env.fake.calls) == 3
    assert [r["answer"] for r in env.values()["answers"]["s1"]] == ["玄幻", "叫林风"]


def test_respond_limit_turns_the_third_followup_into_drafting(tmp_path):
    # 每步的 max_rounds 缺省是 2：模型一直要追问，第三次程序改成起草
    env = Env(tmp_path, [FOLLOW, FOLLOW, FOLLOW, DOC_S1, FOLLOW], ["s1"])
    env.start()
    assert pv(env.send(ANSWER_GENRE))["followups"] == 1
    assert pv(env.send(ANSWER_FOLLOW))["followups"] == 2
    r = pv(env.send(ANSWER_FOLLOW))
    assert r["kind"] == "review"  # 第三次要求追问被程序改成了起草
    assert len(env.fake.calls) == 4  # 三次回应 + 一次起草


def test_strip_question_removes_question_sentences_from_say(tmp_path):
    env = Env(tmp_path, [reply("ask", say="好的。主角开什么车？", question="主角叫什么？")], ["s1"])
    env.start()
    v = pv(env.send(ANSWER_GENRE))
    assert v["say"] == "好的。" and v["question"] == "主角叫什么？"


def test_empty_say_is_allowed(tmp_path):
    env = Env(tmp_path, [reply("ask", say="", question="主角叫什么？")], ["s1"])
    env.start()
    assert pv(env.send(ANSWER_GENRE))["say"] == ""


def test_no_choices_anywhere_in_a_full_round_of_questions(tmp_path):
    env = Env(tmp_path, [FOLLOW, DRAFT, DOC_S1], ["s1"])
    pauses = [pv(env.start())]
    pauses.append(pv(env.send(ANSWER_GENRE)))
    pauses.append(pv(env.send(ANSWER_FOLLOW)))

    def keys(value):
        if isinstance(value, dict):
            return set(value) | set().union(*(keys(v) for v in value.values()))
        if isinstance(value, list):
            return set().union(*(keys(v) for v in value))
        return set()

    assert [p["kind"] for p in pauses] == ["question", "question", "review"]
    for p in pauses:
        assert not keys(p) & {"options", "choices", "card", "cards"}


def test_start_with_skip_questions_drafts_without_asking_or_following_up(tmp_path):
    env = Env(tmp_path, [DOC_S1], ["s1"], skip_questions=True)
    r = pv(env.start("我想写一个入山的故事"))
    assert r["kind"] == "review"
    assert len(env.fake.calls) == 1  # 只起草：没有回应
    assert "我想写一个入山的故事" in env.fake.calls[0][1]  # 作者启动时说的话进了起草输入
    env.send(SAVE)
    assert env.doc("总纲")["text"] == "总纲全文"


def test_skip_then_respond_records_skipped_and_lets_the_respond_rules_decide(tmp_path):
    env = Env(tmp_path, [DRAFT, DOC_S1], ["s1"])
    env.start()
    assert pv(env.send(SKIP))["kind"] == "review" and len(env.fake.calls) == 2  # 回应一次、起草一次
    (record,) = env.values()["answers"]["s1"]
    assert (record["answer"], record["asked"]) == (SKIPPED["answer"], 1)
    assert "作者跳过" in env.fake.calls[0][1]  # 回应看得到这一题被跳过


def test_skip_then_respond_cannot_draft_past_unasked_fixed_questions_without_reasons(tmp_path):
    env = Env(
        tmp_path,
        [DRAFT, reply(skipped=[{"n": 2, "reason": "作者不想答"}, {"n": 3, "reason": "同上"}]), DOC_S1],
        ["s1"],
        guide=MULTI_GUIDE,
    )
    env.start()
    v = pv(env.send(SKIP))  # 跳过第 1 题，模型想直接起草又没给原因：改问第 2 题原文
    assert v["kind"] == "question" and (v["question"], v["asked"]) == ("第二题？", 2)
    r = pv(env.send(SKIP))  # 再跳过，这回模型给了 2、3 题的原因（2 已问过，只要 3）
    assert r["kind"] == "review" and [s["n"] for s in r["skipped"]] == [3]


def test_empty_answer_counts_as_skip(tmp_path):
    env = Env(tmp_path, [DRAFT, DOC_S1], ["s1"])
    env.start()
    out = env.send(answer("genre", "  "))
    assert pv(out)["kind"] == "review"  # 不会把同一个问题再发一遍
    assert env.values()["answers"]["s1"][0]["answer"] == SKIPPED["answer"]


def test_back_round_returns_to_previous_question(tmp_path):
    env = Env(tmp_path, [FOLLOW], ["s1"])
    env.start()
    env.send(ANSWER_GENRE)
    v = pv(env.send(BACK))
    assert (v["question"], v["asked"], v["followups"], v["can_back"]) == ("这本书是什么题材？", 1, 0, False)
    assert env.values()["answers"]["s1"] == []


def test_back_round_to_a_followup_restores_asked_and_followups(tmp_path):
    env = Env(tmp_path, [FOLLOW, reply("ask", question="他几岁？"), DOC_S1], ["s1"])
    env.start()
    env.send(ANSWER_GENRE)
    assert pv(env.send(ANSWER_FOLLOW))["followups"] == 2
    v = pv(env.send(BACK))
    assert (v["question"], v["question_id"], v["asked"], v["followups"]) == ("主角叫什么？", "followup", 1, 1)
    assert v["can_back"] is True and len(env.values()["answers"]["s1"]) == 1


def test_back_round_restores_the_say_and_skipped_list_of_that_question(tmp_path):
    reason = [{"n": 2, "reason": "作者说过了"}]
    rewrite = reply("ask", say="明白。", question="第三题改写？", fixed=3, skipped=reason)
    env = Env(tmp_path, [rewrite, reply("ask", question="追问？")], ["s1"], guide=MULTI_GUIDE)
    env.start()
    env.send(answer("a", "甲"))  # 问到第 3 题（改写）
    assert pv(env.send(answer("c", "丙")))["question"] == "追问？"
    back = pv(env.send(BACK))
    assert (back["asked"], back["say"], back["skipped"]) == (3, "明白。", reason)
    assert (back["question"], back["question_id"]) == ("第三题改写？", "c")


def test_discard_returns_what_was_already_written(tmp_path):
    env = Env(tmp_path, [DRAFT, DOC_S1], ["s1"])
    env.start()
    out = env.send(DISCARD)
    assert out["discarded"] is True and out["results"] == []
    assert env.changes() == [] and state.world_done(tmp_path, env.nid) == []


# ---- 固定问题：改写、跳过要给原因 ----


def test_fixed_skip_reason_without_reason_asks_the_next_original(tmp_path):
    env = Env(tmp_path, [DRAFT], ["s1"], guide=MULTI_GUIDE)
    env.start()
    v = pv(env.send(answer("a", "甲")))
    assert v["kind"] == "question" and (v["question"], v["asked"]) == ("第二题？", 2)  # 还有没问的题又没给原因


def test_fixed_skip_reason_with_reasons_drafts_and_carries_them(tmp_path):
    skipped = [{"n": 2, "reason": "作者在第一题里说了"}, {"n": 3, "reason": "同上"}]
    env = Env(tmp_path, [reply(skipped=skipped), DOC_S1], ["s1"], guide=MULTI_GUIDE)
    env.start()
    r = pv(env.send(answer("a", "甲")))
    assert r["kind"] == "review" and r["skipped"] == skipped


def test_fixed_skip_reason_missing_for_one_of_two_asks_the_next_original(tmp_path):
    env = Env(tmp_path, [reply(skipped=[{"n": 3, "reason": "说过了"}])], ["s1"], guide=MULTI_GUIDE)
    env.start()
    assert pv(env.send(answer("a", "甲")))["question"] == "第二题？"


def test_fixed_rewrite_after_an_answer_asks_the_rewritten_text(tmp_path):
    env = Env(tmp_path, [reply("ask", question="第二题，贴着你说的改写？", fixed=2)], ["s1"], guide=MULTI_GUIDE)
    env.start()
    v = pv(env.send(answer("a", "甲")))
    assert (v["question"], v["question_id"], v["asked"], v["skipped"]) == ("第二题，贴着你说的改写？", "b", 2, [])


def test_fixed_rewrite_skipping_a_question_needs_its_reason(tmp_path):
    ask3 = reply("ask", question="改写的第三题？", fixed=3, skipped=[{"n": 2, "reason": "说过了"}])
    env = Env(tmp_path, [ask3], ["s1"], guide=MULTI_GUIDE)
    env.start()
    v = pv(env.send(answer("a", "甲")))
    assert (v["question"], v["asked"], v["skipped"]) == ("改写的第三题？", 3, [{"n": 2, "reason": "说过了"}])
    env2 = Env(tmp_path / "b", [reply("ask", question="改写的第三题？", fixed=3)], ["s1"], guide=MULTI_GUIDE)
    env2.start()
    assert pv(env2.send(answer("a", "甲")))["question"] == "第二题？"  # 跳过没给原因：改问下一题原文


def test_fixed_rewrite_at_entry_marks_the_first_question_skipped_with_reason(tmp_path):
    to_draft = reply(skipped=[{"n": 2, "reason": "说过了"}, {"n": 3, "reason": "说过了"}])
    rewrite = reply("ask", question="第五题，接着主角问？", fixed=2, skipped=[{"n": 1, "reason": "上一步已经定了"}])
    env = Env(tmp_path, [to_draft, DOC_S1, rewrite], ["s1", "s2"], guide=MULTI_GUIDE)
    env.start()
    env.send(answer("a", "甲"))
    v = pv(env.send(SAVE))
    assert v["task"] == "s2" and (v["question"], v["question_id"], v["asked"]) == ("第五题，接着主角问？", "e", 2)
    assert v["skipped"] == [{"n": 1, "reason": "上一步已经定了"}]


def test_ask_beyond_the_last_fixed_question_becomes_drafting(tmp_path):
    env = Env(tmp_path, [reply("ask", question="再来？", fixed=2), DOC_S1], ["s1"])
    env.start()
    assert pv(env.send(ANSWER_GENRE))["kind"] == "review"  # 固定问题已经问完，不能再要固定问题


# ---- 技巧：由程序找，不靠模型 ----


def _skills(tmp_path, monkeypatch, n):
    library = tmp_path / "skills"
    for i in range(n):
        write_skill(library, f"技{i}", 正文=f"《技{i}》的正文")
    monkeypatch.setenv("SKILLS_DIR", str(library))
    return [f"技{i}" for i in range(n)]


def test_forced_skills_five_listed_picking_fails_gives_the_first_three(tmp_path, monkeypatch):
    names = _skills(tmp_path, monkeypatch, 5)
    env = Env(tmp_path, ["坏", "坏", DRAFT], ["t1"], guide=chain_guide(1, skills=names))
    env.start()
    env.send(answer("x", "玄幻"))
    assert "玄幻" in env.fake.calls[0][1]  # 挑技巧按作者这次的回答挑
    sent = env.fake.calls[2][1]  # 挑了两次都不合格：退回名单前 3 条，回应照常调
    assert all(f"《技{i}》的正文" in sent for i in range(3)) and "《技3》的正文" not in sent


def test_forced_skills_five_listed_gives_the_three_picked(tmp_path, monkeypatch):
    names = _skills(tmp_path, monkeypatch, 5)
    pick = json.dumps({"names": ["技4", "技2", "技3", "技0"]})
    env = Env(tmp_path, [pick, DRAFT], ["t1"], guide=chain_guide(1, skills=names))
    env.start()
    env.send(answer("x", "玄幻"))
    sent = env.fake.calls[1][1]
    assert [f"《技{i}》的正文" in sent for i in range(5)] == [False, False, True, True, True]


def test_forced_skills_three_or_fewer_are_all_given_without_picking(tmp_path, monkeypatch):
    names = _skills(tmp_path, monkeypatch, 3) + ["不存在的技巧"]
    env = Env(tmp_path, [DRAFT], ["t1"], guide=chain_guide(1, skills=names))
    env.start()
    env.send(answer("x", "玄幻"))
    assert len(env.fake.calls) == 1  # 没有挑选调用
    assert all(f"《技{i}》的正文" in env.fake.calls[0][1] for i in range(3))


def test_respond_input_has_the_task_the_fixed_questions_and_the_skills(tmp_path, monkeypatch):
    names = _skills(tmp_path, monkeypatch, 2)
    env = Env(tmp_path, [DRAFT], ["t1"], guide=chain_guide(1, skills=names))
    env.start()
    env.send(answer("x", "玄幻"))
    system, sent = env.fake.calls[0]
    assert system == load_prompt("worldbuild_respond")
    assert (
        "1（已问）：1-1？" in sent and "2（还没问）：1-2？" in sent and "答：玄幻" in sent and "《技1》的正文" in sent
    )


def test_draft_step_skills_come_from_the_steps_own_list_not_the_whole_catalog(tmp_path, monkeypatch):
    names = _skills(tmp_path, monkeypatch, 5)
    write_skill(tmp_path / "skills", "全书条目", 层="全书", 正文="《全书条目》的正文")  # 旧做法会从目录里挑到它
    env = Env(tmp_path, ["坏", "坏", DRAFT_SKIP_2, "【文1】\n全文1"], ["t1"], guide=chain_guide(1, skills=names))
    env.start()
    env.send(answer("x", "玄幻"))
    sent = env.fake.calls[-1][1]  # 起草的输入：挑技巧失败，退回名单前 3 条
    assert sent.startswith("## 可用的写作技巧")
    assert all(f"《技{i}》的正文" in sent for i in range(3)) and "《技3》的正文" not in sent
    assert "全书条目" not in sent
    assert load_prompt("worldbuild_draft") == env.fake.calls[-1][0]


def test_draft_step_skills_empty_list_adds_nothing(tmp_path):
    env = Env(tmp_path, [DRAFT, DOC_S1], ["s1"])
    env.start()
    env.send(ANSWER_GENRE)
    assert "可用的写作技巧" not in env.fake.calls[-1][1]


# ---- 跳过整步：只有按钮，不调模型 ----


def test_skip_step_ignores_a_model_reply_that_asks_for_it_and_the_button_does_not_call_the_model(tmp_path):
    sneaky = reply(**{"跳过整步": True, "skip_step": True})
    env = Env(tmp_path, [sneaky, DOC_S1], ["s1", "cast"], guide=CAST_GUIDE)
    env.start()
    assert pv(env.send(answer("idea", "x")))["kind"] == "review"  # 模型的话被忽略，照常起草
    assert state.world_done(tmp_path, env.nid) == []

    env2 = Env(tmp_path / "b", [], ["s1", "cast"], guide=CAST_GUIDE)
    env2.start()
    v = pv(env2.send(SKIP_STEP))
    assert env2.fake.calls == []  # 模型调用计数没增
    assert state.world_done(tmp_path / "b", env2.nid) == ["s1"]
    assert (v["task"], v["index"], v["question"], v["asked"]) == ("cast", 1, "角色是什么？", 1)
    assert env2.doc("总纲")["text"] == "" and env2.changes() == []  # 不写盘


def test_skip_step_from_review_drops_the_draft(tmp_path):
    env = Env(tmp_path, [DRAFT, DOC_S1], ["s1", "cast"], guide=CAST_GUIDE)
    env.start()
    env.send(answer("idea", "x"))
    calls = len(env.fake.calls)
    v = pv(env.send(SKIP_STEP))
    assert len(env.fake.calls) == calls and v["task"] == "cast" and v["question"] == "角色是什么？"
    assert state.world_done(tmp_path, env.nid) == ["s1"] and env.doc("总纲")["text"] == ""
    assert env.values()["draft"] == {} and env.values()["results"] == []


def test_skip_step_from_error_pause_and_on_the_last_step_ends_the_run(tmp_path):
    env = Env(tmp_path, [DRAFT, "坏", "坏"], ["s1"])
    env.start()
    assert pv(env.send(ANSWER_GENRE))["kind"] == "error"
    calls = len(env.fake.calls)
    out = env.send(SKIP_STEP)
    assert "__interrupt__" not in out and len(env.fake.calls) == calls
    assert state.world_done(tmp_path, env.nid) == ["s1"] and out["results"] == []


# ---- 进入一步：上一步存稿进来时让模型判断第 1 题 ----


def test_entry_adapt_calls_the_model_once_after_a_save_and_falls_back_on_failure(tmp_path):
    env = Env(tmp_path, [DRAFT, DOC_S1, ENTRY], ["s1", "cast"], guide=CAST_GUIDE)
    env.start()
    env.send(answer("idea", "x"))
    v = pv(env.send(SAVE))
    assert len(env.fake.calls) == 3  # 进入 cast 时多调了一次
    assert "前面步骤已定稿的设定" in env.fake.calls[2][1] and "（已问）" not in env.fake.calls[2][1]
    assert (v["task"], v["question"], v["asked"]) == ("cast", "角色是什么？", 1)

    env2 = Env(tmp_path / "b", [DRAFT, DOC_S1], ["s1", "cast"], guide=CAST_GUIDE)
    env2.start()
    env2.send(answer("idea", "x"))
    env2.fake.explode = True
    v = pv(env2.send(SAVE))
    assert v["kind"] == "question"  # 模型失败不进出错暂停
    assert (v["task"], v["question"], v["asked"], v["skipped"]) == ("cast", "角色是什么？", 1, [])
    assert env2.values()["error"] is None


def test_entry_draft_is_not_allowed_and_asks_the_first_original(tmp_path):
    all_skipped = reply(skipped=[{"n": 1, "reason": "全跳"}])
    env = Env(tmp_path, [DRAFT, DOC_S1, all_skipped], ["s1", "cast"], guide=CAST_GUIDE)
    env.start()
    env.send(answer("idea", "x"))
    assert pv(env.send(SAVE))["question"] == "角色是什么？"


def test_entry_respond_input_marks_every_fixed_question_not_asked(tmp_path):
    to_draft = reply(skipped=[{"n": 2, "reason": "说过了"}, {"n": 3, "reason": "说过了"}])
    env = Env(tmp_path, [to_draft, DOC_S1, ENTRY], ["s1", "s2"], guide=MULTI_GUIDE)
    env.start()
    env.send(answer("a", "x"))
    env.send(SAVE)
    sent = env.fake.calls[-1][1]
    assert "1（还没问）：第四题？" in sent and "2（还没问）：第五题？" in sent


# ---- 出错暂停 ----


def test_model_error_in_respond_pauses_and_retry_succeeds(tmp_path):
    env = Env(tmp_path, [], ["s1"])
    env.start()
    env.fake.explode = True
    v = pv(env.send(ANSWER_GENRE))
    assert v["kind"] == "error" and "boom" in v["message"]
    assert (v["task"], v["index"], v["scope"]) == ("s1", 0, "world")
    assert v["can_back"] is True and v["question"] is None
    env.fake.explode = False
    env.fake.refill(DRAFT, DOC_S1)
    assert pv(env.send(RETRY))["kind"] == "review"
    out = env.send(SAVE)
    assert out["error"] is None and state.world_done(tmp_path, env.nid) == ["s1"]


def test_bad_draft_format_pauses_then_retry_succeeds(tmp_path):
    env = Env(tmp_path, [DRAFT, "没有标签", "还是没有标签"], ["s1"])  # 格式错误会自动再问一次，两次都错才暂停
    env.start()
    v = pv(env.send(ANSWER_GENRE))
    assert v["kind"] == "error" and "缺少文件" in v["message"]
    env.fake.refill(DOC_S1)
    assert pv(env.send(RETRY))["kind"] == "review"


def test_error_back_round_reopens_last_answered_question(tmp_path):
    env = Env(tmp_path, [DRAFT, "坏", "坏"], ["s1"])
    env.start()
    assert pv(env.send(ANSWER_GENRE))["kind"] == "error"
    v = pv(env.send(BACK))
    assert v["kind"] == "question" and (v["question"], v["asked"], v["followups"]) == ("这本书是什么题材？", 1, 0)


def test_error_discard(tmp_path):
    env = Env(tmp_path, [DRAFT, "坏", "坏"], ["s1"])
    env.start()
    env.send(ANSWER_GENRE)
    out = env.send(DISCARD)
    assert out["discarded"] is True and out["error"] is None


# ---- 队列与 rest_auto ----


def test_two_step_queue_clears_current_step_fields_after_save(tmp_path):
    env = Env(tmp_path, [DRAFT, DOC_S1, ENTRY, DRAFT, DOC_CAST], ["s1", "cast"], guide=CAST_GUIDE)
    v = pv(env.start())
    assert v["tasks"] == [{"id": "s1", "title": "故事核"}, {"id": "cast", "title": "角色"}]
    env.send(ANSWER_IDEA)
    v = pv(env.send(SAVE))  # s1 写完，进入 cast 的第 1 题
    assert (v["task"], v["index"], v["asked"], v["followups"], v["can_back"]) == ("cast", 1, 1, 0, False)
    values = env.values()
    assert values["draft"] == {} and values["revisions"] == [] and values["decision"]["action"] == "save"
    assert [r["ref"] for r in values["results"]] == [env.ref("总纲")]
    assert set(values["answers"]) == {"s1"}  # 只保留已走完任务的问答

    assert pv(env.send(ANSWER_IDEA))["kind"] == "review"
    out = env.send(SAVE)
    assert "__interrupt__" not in out
    assert [r["ref"] for r in out["results"]] == [env.ref("总纲"), env.ref("主角派系"), env.ref("敌对派系")]
    assert state.world_done(tmp_path, env.nid) == ["s1", "cast"]
    assert len(env.changes()) == 3


def test_discard_in_second_task_keeps_first_results(tmp_path):
    env = Env(tmp_path, [DRAFT, DOC_S1, ENTRY], ["s1", "cast"], guide=CAST_GUIDE)
    env.start()
    env.send(ANSWER_IDEA)
    env.send(SAVE)
    out = env.send(DISCARD)
    assert out["discarded"] is True
    assert [r["ref"] for r in out["results"]] == [env.ref("总纲")]


def test_rest_auto_with_two_plain_tasks_never_asks_again(tmp_path):
    env = Env(tmp_path, [DOC_S1, DOC_CAST], ["s1", "cast"], guide=CAST_GUIDE)
    env.start()
    assert pv(env.send(REST))["kind"] == "review"
    assert pv(env.send(SAVE))["kind"] == "review"  # 第二步也直接起草
    out = env.send(SAVE)
    assert "__interrupt__" not in out
    assert [r["ref"] for r in out["results"]] == [env.ref("总纲"), env.ref("主角派系"), env.ref("敌对派系")]
    assert len(env.fake.calls) == 2  # 没有任何回应


def test_back_round_after_rest_auto_restores_questions(tmp_path):
    env = Env(tmp_path, [FOLLOW, "坏", "坏"], ["s1"])
    env.start()
    env.send(ANSWER_GENRE)
    assert pv(env.send(REST))["kind"] == "error"  # 剩下的交给 AI 后起草失败
    assert env.values()["skip_questions"] is True
    assert pv(env.send(BACK))["kind"] == "question"
    assert env.values()["skip_questions"] is False


def test_skip_only_skips_one_question_not_later_tasks(tmp_path):
    env = Env(tmp_path, [DRAFT, DOC_S1, ENTRY], ["s1", "cast"], guide=CAST_GUIDE)
    env.start()
    env.send(SKIP)
    v = pv(env.send(SAVE))
    assert v["task"] == "cast" and v["kind"] == "question"  # skip 不置 skip_questions，下一步照常问
    assert env.values()["skip_questions"] is False


# ---- 世界观新派系 ----


def test_cast_step_creates_new_faction_file_from_draft(tmp_path):
    env = Env(tmp_path, [DRAFT, DOC_CAST + "\n【食人村】\n村子里的人吃人。"], ["cast"], guide=CAST_GUIDE)
    env.start()
    env.send(ANSWER_IDEA)
    out = env.send(SAVE)
    assert "__interrupt__" not in out
    assert env.doc("食人村")["text"] == "村子里的人吃人。\n"
    assert env.doc("食人村")["kind"] == "faction"
    assert [r["ref"] for r in out["results"]] == [env.ref("主角派系"), env.ref("敌对派系"), env.ref("食人村")]
    assert {c["ref"] for c in env.changes()} == {env.ref("主角派系"), env.ref("敌对派系"), env.ref("食人村")}
    assert "食人村" in {d["name"] for d in docs.list_docs(tmp_path, env.nid, env.categories)}
    new_change = next(r for r in out["results"] if r["ref"] == env.ref("食人村"))["change_id"]
    changes.undo_change(tmp_path, env.nid, new_change, env.categories)  # 新建的派系撤销＝删除
    assert env.doc("食人村") is None


def test_existing_doc_outside_the_step_is_dropped_not_a_name_clash(tmp_path):
    clash = DOC_CAST + "\n【总纲】\n冒名的总纲"  # 总纲不是 cast 步的文件，却是已有设定名
    env = Env(tmp_path, [DRAFT, clash], ["cast"], guide=CAST_GUIDE)
    env.start()
    r = pv(env.send(ANSWER_IDEA))
    assert r["kind"] == "review"
    assert [d["name"] for d in r["docs"]] == ["主角派系", "敌对派系"]
    assert "冒名" not in r["docs"][1]["text"]  # 丢掉的段不并进上一份文件
    env.send(SAVE)
    assert env.doc("总纲")["text"] == ""
    assert {c["ref"] for c in env.changes()} == {env.ref("主角派系"), env.ref("敌对派系")}


def test_author_added_faction_outside_the_step_is_left_as_it_is(tmp_path):
    env = Env(tmp_path, [DRAFT, DOC_CAST + "\n【黑市】\n新的"], ["cast"], guide=CAST_GUIDE)
    docs.create_doc(tmp_path, env.nid, "角色设计", "黑市", "作者写的黑市", env.categories)
    env.start()
    assert pv(env.send(ANSWER_IDEA))["kind"] == "review"
    env.send(SAVE)
    assert env.doc("黑市")["text"] == "作者写的黑市\n"


def test_step_without_faction_docs_ignores_extra_labels(tmp_path):
    # s1 只写总纲，不允许新文件：多出来的【食人村】不当文件
    env = Env(tmp_path, [DRAFT, DOC_S1 + "\n【食人村】\n尾巴"], ["s1"], guide=CAST_GUIDE)
    env.start()
    env.send(ANSWER_IDEA)
    env.send(SAVE)
    assert env.doc("食人村") is None


# ---- 任务配置与启动输入 ----


def test_task_tables_come_from_guides():
    world = world_tasks(CAST_GUIDE)
    assert list(world) == ["s1", "cast"]
    assert {t.max_rounds for t in world.values()} == {2}
    assert {t.block for t in world.values()} == {"世界观补完"}
    assert {t.respond_role for t in world.values()} == {"worldbuild_respond"}


def test_step_max_rounds_and_skills_come_from_its_own_step():
    raw = json.loads(json.dumps(CAST_GUIDE))
    raw["steps"][1]["max_rounds"] = 5
    raw["steps"][1]["skills"] = ["甲", "乙"]
    tasks = world_tasks(parse_guide(json.dumps(raw)))
    assert [tasks["s1"].max_rounds, tasks["cast"].max_rounds] == [2, 5]
    assert [tasks["s1"].skills, tasks["cast"].skills] == [(), ("甲", "乙")]


@pytest.mark.parametrize("count", [4, 6])
def test_steps_config_runs_any_number_of_steps_to_the_end(tmp_path, count):
    ids = [f"t{i}" for i in range(1, count + 1)]
    responses = [DRAFT_SKIP_2, "【文1】\n全文1"]
    for i in range(2, count + 1):
        responses += [ENTRY, DRAFT_SKIP_2, f"【文{i}】\n全文{i}"]
    env = Env(tmp_path, responses, ids, guide=chain_guide(count))
    v = pv(env.start())
    for i in range(1, count + 1):
        assert (v["task"], v["index"], len(v["tasks"])) == (f"t{i}", i - 1, count)
        assert v["question"] == f"{i}-1？"
        assert pv(env.send(answer("x", "回答")))["kind"] == "review"
        out = env.send(SAVE)
        if i < count:
            v = pv(out)
    assert "__interrupt__" not in out and out["discarded"] is False
    assert state.world_done(tmp_path, env.nid) == ids
    assert len(out["results"]) == count


def test_start_input_resets_run_fields_and_rejects_empty_queue():
    s = start_input("n", ["a", "b"], "想法", True)
    assert (s["queue"], s["index"], s["idea"], s["skip_questions"]) == (["a", "b"], 0, "想法", True)
    assert (s["answers"], s["results"], s["draft"], s["question"], s["error"]) == ({}, [], {}, None, None)
    assert (s["asked"], s["followups"], s["revisions"], s["adapt_entry"]) == (1, 0, [], False)
    assert s["discarded"] is False
    with pytest.raises(InvalidInput):
        start_input("n", [])


def test_flow_reply_shapes():
    for reply_ in (ANSWER_GENRE, SKIP, REST, BACK, DISCARD, RETRY, SAVE, SKIP_STEP, REVISE):
        assert FLOW_REPLY.validate_python(reply_).action == reply_["action"]
    for bad in (
        {"action": "approve"},
        {"action": "goto", "step": "s1"},
        {"action": "answer"},
        {"action": "skip", "x": 1},
        {"action": "revise"},
        {"action": "revise", "text": "  "},
        {"action": "answer", "answers": {"genre": {"choices": ["玄幻"], "text": ""}}},  # 没有选项了
    ):
        with pytest.raises(ValidationError):
            FLOW_REPLY.validate_python(bad)


# ---- 主角已移到派系文件后，改人物的步骤能改到它 ----

POWER_GUIDE = _guide(
    [
        {"name": "总纲", "spec": "全书的方向", "category": "故事基础"},
        {"name": "未分配", "spec": "还没定派系的人物", "category": "角色设计"},
    ],
    [
        {
            "id": "power",
            "title": "金手指",
            "intro": "主角的金手指",
            "docs": ["未分配"],
            "questions": [_question("idea", "金手指")],
            "required": ["idea"],
        },
    ],
)
_CARAVAN = "主角所属的车队。\n\n## 陈平\n标签：主角\n\n车队成员。"


def test_power_step_can_rewrite_the_faction_file_the_protagonist_lives_in(tmp_path):
    rewritten = "【永火车队】\n主角所属的车队。\n\n## 陈平\n标签：主角\n\n车队成员，有杀戮系统。\n【未分配】\n## 反派\n标签：反派"
    env = Env(tmp_path, [DRAFT, rewritten], ["power"], guide=POWER_GUIDE)
    docs.create_doc(tmp_path, env.nid, "角色设计", "永火车队", _CARAVAN, env.categories)
    env.start()
    r = pv(env.send(answer("idea", "杀戮系统")))
    assert r["kind"] == "review"
    assert "### 永火车队" in env.fake.calls[-1][1].split("## 前面步骤已定稿的设定")[0]  # 列进本步要写的文件
    out = env.send(SAVE)
    assert "__interrupt__" not in out
    assert "杀戮系统" in env.doc("永火车队")["text"]
    assert [p["name"] for p in env.doc("永火车队")["people"]] == ["陈平"]
    assert {r["ref"] for r in out["results"]} == {env.ref("永火车队"), env.ref("未分配")}


def test_two_people_with_the_same_name_in_one_draft_file_are_rewritten_before_review(tmp_path):
    dup = "【未分配】\n## （待定）\n标签：主角\n\n## （待定）\n标签：反派"  # 存下时会被判重名，起草时就要让模型重写
    good = "【未分配】\n## 主角（名字待定）\n标签：主角\n\n## 反派（名字待定）\n标签：反派"
    env = Env(tmp_path, [DRAFT, dup, good], ["power"], guide=POWER_GUIDE)
    env.start()
    r = pv(env.send(answer("idea", "杀戮系统")))
    assert r["kind"] == "review" and "重名的人物：（待定）" in env.fake.calls[-1][1]
    assert "__interrupt__" not in env.send(SAVE)
    assert [p["name"] for p in env.doc("未分配")["people"]] == ["主角（名字待定）", "反派（名字待定）"]
