"""合并后的流程图（flow_graph）：不经 service，直接用 InMemorySaver + Command(resume=…) 驱动。

世界观站、卷纲、故事卡都是同一张图上的任务，差异在 flow/tasks 的配置里。
测试用两份世界观指导文件：conftest 的 GUIDE（一站 s1，只有总纲），和这里的 CAST_GUIDE（s1 + 写派系的 cast 站）。
"""

import json

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from pydantic import ValidationError

from conftest import GUIDE, PLAN_GUIDE, FakeChat, fake_id, plan_reply
from novel_platform.storage import changes, docs, novels, plan, refs, state, undo
from novel_platform.flow.discussion import SKIPPED
from novel_platform.errors import InvalidInput
from novel_platform.flow.graph import build_flow_graph, start_input
from novel_platform.flow.tasks import plan_tasks, world_tasks
from novel_platform.llm.parsing import parse_guide
from novel_platform.flow.world_replies import FLOW_REPLY

CFG = {"configurable": {"thread_id": "t"}}


def _question(qid, header):
    return {"id": qid, "header": header, "question": f"{header}是什么？", "options": [], "multi": False}


CAST_GUIDE = parse_guide(
    json.dumps(
        {
            "docs": [
                {"name": "总纲", "spec": "全书的方向", "category": "故事基础"},
                {"name": "主角派系", "spec": "主角这一边", "category": "角色设计"},
                {"name": "敌对派系", "spec": "反派那一边", "category": "角色设计"},
            ],
            "steps": [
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
            "max_rounds": 2,
        },
        ensure_ascii=False,
    )
)

DONE = '{"done": true, "card": null, "suggestions": []}'
SKIP = {"action": "skip"}
BACK = {"action": "back_round"}
DISCARD = {"action": "discard"}
REST = {"action": "rest_auto"}
RETRY = {"action": "retry"}
ANSWER_GENRE = {"action": "answer", "answers": {"genre": {"choices": ["玄幻"], "text": ""}}}
ANSWER_IDEA = {"action": "answer", "answers": {"idea": {"choices": [], "text": "主角入山"}}}
ANSWER_Q1 = {"action": "answer", "answers": {"q1": {"choices": ["甲"], "text": ""}}}
ANSWER_Q2 = {"action": "answer", "answers": {"q2": {"choices": ["甲"], "text": ""}}}
ANSWER_OUTLINE = {"action": "answer", "answers": {"want": {"choices": [], "text": "活下来"}}}
ANSWER_CARD = {"action": "answer", "answers": {"function": {"choices": ["推动主线"], "text": ""}}}

DOC_S1 = "【总纲】\n总纲全文"
DOC_CAST = "【主角派系】\n主角这一边\n【敌对派系】\n反派那一边"
OUTLINE = "这一卷讲主角入山。\n\n之后的方向。"
CARD = "【建议位置】\n卷中部\n【故事卡】\n# 初见\n\n正文一"
PLAN = plan_reply()


def followup(qid="q1"):
    """追问回复：不 done，给出一张含一个问题的新卡。"""
    card = {"questions": [{**_question(qid, "h"), "options": [{"label": "甲", "description": "d"}]}]}
    return json.dumps({"done": False, "card": card, "suggestions": []}, ensure_ascii=False)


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
        self.root = tmp_path
        self.nid = novels.create(tmp_path, "测试")
        self.vol = plan.create_volume(tmp_path, self.nid)
        self.categories = {d["name"]: d["category"] for d in guide["docs"]}
        self.fake = Chat(responses=list(responses))
        self.tasks = {**world_tasks(guide), **plan_tasks(PLAN_GUIDE)}
        self.queue = queue
        self.start_args = start
        self.saver = InMemorySaver()
        self.graph = self.build()

    def build(self):
        ctx = {
            "root": self.root,
            "novel_id": self.nid,
            "volume": self.vol,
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


# ---- 世界观单站 ----


def test_world_single_step_first_card_answer_draft_commit(tmp_path):
    env = Env(tmp_path, [DONE, DOC_S1], ["s1"])
    v = pv(env.start())
    assert v["kind"] == "question" and v["scope"] == "world"
    assert (v["task"], v["title"], v["index"]) == ("s1", "故事核", 0)
    assert v["tasks"] == [{"id": "s1", "title": "故事核"}]
    assert v["round"] == 0 and v["can_back"] is False and v["must_ask"] is False and v["answers"] == {}
    assert [q["id"] for q in v["card"]["questions"]] == ["genre"]
    assert env.fake.calls == []  # 固定首卡不调模型

    out = env.send(ANSWER_GENRE)
    assert "__interrupt__" not in out
    assert out["discarded"] is False
    assert len(env.fake.calls) == 2  # 一次追问（done）、一次起草

    assert env.doc("总纲")["text"] == "总纲全文"
    assert state.world_done(tmp_path, env.nid) == ["s1"]
    log = env.changes()
    assert len(log) == 1 and log[0]["ref"] == env.ref("总纲") and log[0]["who"] == "ai"
    assert out["results"] == [{"ref": env.ref("总纲"), "change_id": log[0]["change_id"]}]
    changes.undo_change(tmp_path, env.nid, log[0]["change_id"], env.categories)  # 可撤销


def test_nothing_is_written_before_commit(tmp_path):
    env = Env(tmp_path, [DONE, DOC_S1], ["s1"])
    env.start()
    assert env.changes() == [] and state.world_done(tmp_path, env.nid) == []
    assert env.doc("总纲")["text"] == ""  # 放弃了，没写进去


def test_followup_round_then_draft(tmp_path):
    env = Env(tmp_path, [followup("q1"), DONE, DOC_S1], ["s1"])
    env.start()
    v = pv(env.send(ANSWER_GENRE))
    assert v["round"] == 1 and v["can_back"] is True
    assert v["card"]["questions"][0]["id"] == "q1" and v["answers"] == {}
    assert "玄幻" in env.fake.calls[0][1]  # 追问的输入带着已有回答
    out = env.send(ANSWER_Q1)
    assert "__interrupt__" not in out and len(env.fake.calls) == 3
    assert "q1" not in out["results"][0]["ref"]
    assert [r["round"] for r in env.values()["answers"]["s1"]] == [0, 1]


def test_followup_stops_at_max_rounds(tmp_path):
    # GUIDE 的 max_rounds 是 2：追问两轮后不再调模型，直接起草
    env = Env(tmp_path, [followup("q1"), followup("q2"), DOC_S1], ["s1"])
    env.start()
    assert pv(env.send(ANSWER_GENRE))["round"] == 1
    assert pv(env.send(ANSWER_Q1))["round"] == 2
    out = env.send(ANSWER_Q2)
    assert "__interrupt__" not in out
    assert len(env.fake.calls) == 3  # 两次追问 + 一次起草；第三次追问被程序卡住


def test_skip_records_skipped_and_drafts_directly(tmp_path):
    env = Env(tmp_path, [DOC_S1], ["s1"])
    env.start()
    out = env.send(SKIP)
    assert "__interrupt__" not in out and len(env.fake.calls) == 1
    (record,) = env.values()["answers"]["s1"]
    assert (record["answer"], record["round"]) == (SKIPPED["answer"], 0)


def test_empty_answer_counts_as_skip(tmp_path):
    env = Env(tmp_path, [DOC_S1], ["s1"])
    env.start()
    out = env.send({"action": "answer", "answers": {"genre": {"choices": [], "text": "  "}}})
    assert "__interrupt__" not in out  # 不会把同一张首卡再发一遍
    assert env.values()["answers"]["s1"][0]["answer"] == SKIPPED["answer"]


def test_back_round_returns_to_previous_card_with_prefill(tmp_path):
    env = Env(tmp_path, [followup("q1"), DONE, DOC_S1], ["s1"])
    env.start()
    env.send(ANSWER_GENRE)
    v = pv(env.send(BACK))
    assert v["round"] == 0 and v["can_back"] is False
    assert v["answers"] == {"genre": {"choices": ["玄幻"], "text": ""}}  # 上一轮的答案预填
    assert [q["id"] for q in v["card"]["questions"]] == ["genre"]
    assert [r["round"] for r in env.values()["answers"]["s1"]] == [0]
    assert env.values()["cards"]["s1"] == [None]  # 之后的卡会重新生成


def test_back_round_to_a_followup_card_keeps_that_card(tmp_path):
    env = Env(tmp_path, [followup("q1"), followup("q2"), DOC_S1], ["s1"])
    env.start()
    env.send(ANSWER_GENRE)
    env.send(ANSWER_Q1)
    v = pv(env.send(BACK))
    assert v["round"] == 1 and v["card"]["questions"][0]["id"] == "q1"
    assert v["answers"] == {"q1": {"choices": ["甲"], "text": ""}}


def test_discard_returns_what_was_already_written(tmp_path):
    env = Env(tmp_path, [DONE, DOC_S1], ["s1"])
    env.start()
    out = env.send(DISCARD)
    assert out["discarded"] is True and out["results"] == []
    assert env.changes() == [] and state.world_done(tmp_path, env.nid) == []


# ---- 出错暂停 ----


def test_model_error_in_followup_pauses_and_retry_succeeds(tmp_path):
    env = Env(tmp_path, [], ["s1"])
    env.start()
    env.fake.explode = True
    v = pv(env.send(ANSWER_GENRE))
    assert v["kind"] == "error" and "boom" in v["message"]
    assert (v["task"], v["index"], v["scope"]) == ("s1", 0, "world")
    assert v["can_back"] is True and v["card"] is None
    env.fake.explode = False
    env.fake.refill(DONE, DOC_S1)
    out = env.send(RETRY)
    assert "__interrupt__" not in out and out["error"] is None
    assert state.world_done(tmp_path, env.nid) == ["s1"]


def test_bad_draft_format_pauses_then_retry_succeeds(tmp_path):
    env = Env(tmp_path, [DONE, "没有标签", "还是没有标签"], ["s1"])  # 格式错误会自动再问一次，两次都错才暂停
    env.start()
    v = pv(env.send(ANSWER_GENRE))
    assert v["kind"] == "error" and "缺少文件" in v["message"]
    env.fake.refill(DOC_S1)
    assert "__interrupt__" not in env.send(RETRY)
    assert state.world_done(tmp_path, env.nid) == ["s1"]


def test_error_back_round_reopens_last_answered_card(tmp_path):
    env = Env(tmp_path, [DONE, "坏", "坏"], ["s1"])
    env.start()
    assert pv(env.send(ANSWER_GENRE))["kind"] == "error"
    v = pv(env.send(BACK))
    assert v["kind"] == "question" and v["round"] == 0
    assert v["answers"] == {"genre": {"choices": ["玄幻"], "text": ""}}


def test_error_discard(tmp_path):
    env = Env(tmp_path, [DONE, "坏", "坏"], ["s1"])
    env.start()
    env.send(ANSWER_GENRE)
    out = env.send(DISCARD)
    assert out["discarded"] is True and out["error"] is None


# ---- 队列与 rest_auto ----


def test_two_step_queue_clears_current_task_fields_after_commit(tmp_path):
    env = Env(tmp_path, [DONE, DOC_S1, DONE, DOC_CAST], ["s1", "cast"], guide=CAST_GUIDE)
    v = pv(env.start())
    assert v["tasks"] == [{"id": "s1", "title": "故事核"}, {"id": "cast", "title": "角色"}]
    v = pv(env.send(ANSWER_IDEA))  # s1 写完，进入 cast 的首卡
    assert (v["task"], v["index"], v["round"], v["answers"]) == ("cast", 1, 0, {})
    assert v["can_back"] is False  # 退不回上一个任务
    values = env.values()
    assert values["draft"] == {} and values["round"] == 0 and values["decision"]["action"] == "answer"
    assert [r["ref"] for r in values["results"]] == [env.ref("总纲")]
    assert set(values["answers"]) == {"s1"}  # 只保留已走完任务的问答

    out = env.send(ANSWER_IDEA)
    assert "__interrupt__" not in out
    assert [r["ref"] for r in out["results"]] == [env.ref("总纲"), env.ref("主角派系"), env.ref("敌对派系")]
    assert state.world_done(tmp_path, env.nid) == ["s1", "cast"]
    assert len(env.changes()) == 3


def test_discard_in_second_task_keeps_first_results(tmp_path):
    env = Env(tmp_path, [DONE, DOC_S1], ["s1", "cast"], guide=CAST_GUIDE)
    env.start()
    env.send(ANSWER_IDEA)
    out = env.send(DISCARD)
    assert out["discarded"] is True
    assert [r["ref"] for r in out["results"]] == [env.ref("总纲")]


def test_rest_auto_skips_later_questions_but_must_ask_task_still_asks(tmp_path):
    # s1 -> 故事卡：s1 点"剩下的你来定"，后面不再问，但故事卡必须问
    env = Env(tmp_path, [DOC_S1, DONE, CARD, PLAN], ["s1", "card"])
    env.start()
    v = pv(env.send(REST))
    assert env.values()["skip_questions"] is True
    assert (v["task"], v["index"], v["must_ask"], v["scope"]) == ("card", 1, True, f"volume:{env.vol}")
    assert v["round"] == 0 and [q["id"] for q in v["card"]["questions"]][0] == "function"
    assert state.world_done(tmp_path, env.nid) == ["s1"]  # s1 没有问就起草写盘了
    out = env.send(ANSWER_CARD)  # 故事卡自己的追问仍然会问（这里模型说够了）
    assert "__interrupt__" not in out
    assert len(env.fake.calls) == 4  # s1 起草、故事卡追问、故事卡起草、故事卡拆章


def test_rest_auto_with_two_plain_tasks_never_pauses_again(tmp_path):
    env = Env(tmp_path, [DOC_S1, DOC_CAST], ["s1", "cast"], guide=CAST_GUIDE)
    env.start()
    out = env.send(REST)
    assert "__interrupt__" not in out
    assert [r["ref"] for r in out["results"]] == [env.ref("总纲"), env.ref("主角派系"), env.ref("敌对派系")]
    assert len(env.fake.calls) == 2  # 没有任何追问


def test_start_with_skip_questions_does_not_ask_plain_tasks_but_asks_must_ask(tmp_path):
    env = Env(tmp_path, [DOC_S1, CARD, PLAN], ["s1", "card"], skip_questions=True)
    v = pv(env.start("我想写一个入山的故事"))
    assert v["task"] == "card"
    assert "我想写一个入山的故事" in env.fake.calls[0][1]  # 作者启动时说的话进了起草输入


def test_back_round_after_rest_auto_restores_questions(tmp_path):
    env = Env(tmp_path, [followup("q1"), "坏", "坏"], ["s1"])
    env.start()
    env.send(ANSWER_GENRE)
    assert pv(env.send(REST))["kind"] == "error"  # 剩下的交给 AI 后起草失败
    assert env.values()["skip_questions"] is True
    assert pv(env.send(BACK))["kind"] == "question"
    assert env.values()["skip_questions"] is False


def test_skip_only_skips_one_card_not_later_tasks(tmp_path):
    env = Env(tmp_path, [DOC_S1, DONE, DOC_CAST], ["s1", "cast"], guide=CAST_GUIDE)
    env.start()
    v = pv(env.send(SKIP))
    assert v["task"] == "cast"  # skip 不置 skip_questions，下一个任务照常问
    assert env.values()["skip_questions"] is False


# ---- 规划任务 ----


def test_outline_task(tmp_path):
    env = Env(tmp_path, [DONE, OUTLINE], ["outline"])
    v = pv(env.start())
    assert (v["task"], v["scope"], v["must_ask"]) == ("outline", f"volume:{env.vol}", False)
    out = env.send(ANSWER_OUTLINE)
    assert "__interrupt__" not in out
    assert plan.read_outline(tmp_path, env.nid, volume=env.vol) == OUTLINE
    (entry,) = out["results"]
    assert entry["ref"] == f"outline:{env.vol}"
    assert env.changes()[0]["change_id"] == entry["change_id"]
    changes.undo_change(tmp_path, env.nid, entry["change_id"], env.categories)  # 第一次创建的卷纲撤销＝删除
    assert plan.read_outline(tmp_path, env.nid, volume=env.vol) == ""


def test_card_task_creates_new_card_with_ai_source(tmp_path):
    env = Env(tmp_path, [DONE, CARD, PLAN], ["card"])
    v = pv(env.start())
    assert v["must_ask"] is True
    env.send(ANSWER_CARD)
    out = env.values()
    (entry,) = out["results"]
    card = plan.read_card(tmp_path, env.nid, entry["card_id"], volume=env.vol)
    assert (card["source"], card["position"], card["title"], card["status"]) == ("ai", "卷中部", "初见", "施工中")
    assert entry["ref"] == f"card:{entry['card_id']}"
    assert env.changes()[0]["change_id"] == entry["change_id"]
    changes.undo_change(tmp_path, env.nid, entry["change_id"], env.categories)
    assert plan.read_cards(tmp_path, env.nid, volume=env.vol) == []


def test_card_input_has_outline_and_existing_cards_but_outline_input_does_not(tmp_path):
    env = Env(tmp_path, [DONE, CARD, PLAN], ["card"])
    plan.write_outline(tmp_path, env.nid, "已有的卷纲", volume=env.vol)
    plan.add_card(tmp_path, env.nid, fake_id("old"), "开头", "# 旧卡\n\n内容", volume=env.vol)
    env.start()
    env.send(ANSWER_CARD)
    followup_input, draft_input = env.fake.calls[0][1], env.fake.calls[1][1]
    assert "已有的卷纲" in draft_input and "旧卡" in draft_input
    assert followup_input == draft_input  # 追问和起草看同一份材料

    env2 = Env(tmp_path / "b", [DONE, OUTLINE], ["outline"])
    plan.add_card(tmp_path / "b", env2.nid, fake_id("old"), "开头", "# 旧卡\n\n内容", volume=env2.vol)
    env2.start()
    env2.send(ANSWER_OUTLINE)
    assert "旧卡" not in env2.fake.calls[1][1]


def test_title_is_read_fresh_each_time(tmp_path):
    env = Env(tmp_path, [DONE, CARD, PLAN], ["card"])
    env.start()
    novels.rename(tmp_path, env.nid, "改过的书名")
    env.send(ANSWER_CARD)
    assert "改过的书名" in env.fake.calls[1][1]


# ---- 世界观新派系 ----


def test_cast_step_creates_new_faction_file_from_draft(tmp_path):
    env = Env(tmp_path, [DONE, DOC_CAST + "\n【食人村】\n村子里的人吃人。"], ["cast"], guide=CAST_GUIDE)
    env.start()
    out = env.send(ANSWER_IDEA)
    assert "__interrupt__" not in out
    assert env.doc("食人村")["text"] == "村子里的人吃人。\n"
    assert env.doc("食人村")["kind"] == "faction"
    assert [r["ref"] for r in out["results"]] == [env.ref("主角派系"), env.ref("敌对派系"), env.ref("食人村")]
    assert {c["ref"] for c in env.changes()} == {env.ref("主角派系"), env.ref("敌对派系"), env.ref("食人村")}
    assert "食人村" in {d["name"] for d in docs.list_docs(tmp_path, env.nid, env.categories)}
    new_change = next(r for r in out["results"] if r["ref"] == env.ref("食人村"))["change_id"]
    changes.undo_change(tmp_path, env.nid, new_change, env.categories)  # 新建的派系撤销＝删除
    assert env.doc("食人村") is None


def test_new_faction_clashing_with_existing_doc_goes_to_error_pause(tmp_path):
    clash = DOC_CAST + "\n【总纲】\n冒名的总纲"  # 总纲不是 cast 站的文件，却是已有设定名
    env = Env(tmp_path, [DONE, clash, clash], ["cast"], guide=CAST_GUIDE)
    env.start()
    v = pv(env.send(ANSWER_IDEA))
    assert v["kind"] == "error" and "总纲" in v["message"]
    assert env.changes() == []
    env.fake.refill(DOC_CAST)
    assert "__interrupt__" not in env.send(RETRY)


def test_new_faction_clashing_with_author_added_faction_is_rejected(tmp_path):
    env = Env(
        tmp_path, [DONE, DOC_CAST + "\n【黑市】\n新的", DOC_CAST + "\n【黑市】\n新的"], ["cast"], guide=CAST_GUIDE
    )
    docs.create_faction(tmp_path, env.nid, "黑市", env.categories)  # 作者之前手动加的派系也算已有名字
    env.start()
    v = pv(env.send(ANSWER_IDEA))
    assert v["kind"] == "error" and "黑市" in v["message"]


def test_step_without_faction_docs_ignores_extra_labels(tmp_path):
    # s1 只写总纲，不允许新文件：多出来的【食人村】不当文件
    env = Env(tmp_path, [DONE, DOC_S1 + "\n【食人村】\n尾巴"], ["s1"], guide=CAST_GUIDE)
    env.start()
    env.send(ANSWER_IDEA)
    assert env.doc("食人村") is None


# ---- 任务配置与启动输入 ----


def test_task_tables_come_from_guides():
    world, plan = world_tasks(CAST_GUIDE), plan_tasks(PLAN_GUIDE)
    assert list(world) == ["s1", "cast"] and list(plan) == ["outline", "card"]  # 章不走这张图
    assert {t.max_rounds for t in world.values()} == {CAST_GUIDE["max_rounds"]}
    assert {t.max_rounds for t in plan.values()} == {PLAN_GUIDE["max_rounds"]}
    assert {t.block for t in world.values()} == {"世界观补完"}
    assert (plan["outline"].block, plan["card"].block) == ("卷纲", "故事卡")
    assert [t.must_ask for t in plan.values()] == [False, True] and not any(t.must_ask for t in world.values())
    assert {t.scope_kind for t in world.values()} == {"world"} and {t.scope_kind for t in plan.values()} == {"volume"}
    assert {t.question_role for t in plan.values()} == {"plan_followup"}


def test_start_input_resets_run_fields_and_rejects_empty_queue():
    s = start_input("n", ["a", "b"], "想法", True)
    assert (s["queue"], s["index"], s["idea"], s["skip_questions"]) == (["a", "b"], 0, "想法", True)
    assert (s["answers"], s["cards"], s["results"], s["draft"], s["card"], s["error"]) == ({}, {}, [], {}, None, None)
    assert s["discarded"] is False
    with pytest.raises(InvalidInput):
        start_input("n", [])


def test_flow_reply_shapes():
    for reply in (ANSWER_GENRE, SKIP, REST, BACK, DISCARD, RETRY):
        assert FLOW_REPLY.validate_python(reply).action == reply["action"]
    for bad in (
        {"action": "approve"},
        {"action": "goto", "step": "s1"},
        {"action": "answer"},
        {"action": "skip", "x": 1},
    ):
        with pytest.raises(ValidationError):
            FLOW_REPLY.validate_python(bad)
