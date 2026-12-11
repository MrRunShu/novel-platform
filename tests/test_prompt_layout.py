"""发给模型的东西怎么排（T1、T4）：聊天的系统提示同一模式下一字不变，会变的材料、挑出的技巧随作者那一轮的消息带；
同一个对话里每一次请求都是上一次原样在后面接新内容（缓存命中靠这个）；技巧原文压缩时才换占位；
用量和轨迹记缓存命中、思考 token 和思考摘要。用 pytest -s 跑能看到每次请求按块的字数。"""

import json

import pytest
from conftest import (
    PLAN_GUIDE,
    leave_opening,
    FakeToolChat,
    UsageChat,
    ai_message,
    chat_history,
    chat_send,
    chat_session,
    usage_of,
    write_skill,
)
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage, SystemMessage, ToolMessage
from langchain_core.outputs import ChatGenerationChunk

from novel_platform.chat import compress, memory
from novel_platform.chat.agent import Page
from novel_platform.chat.tools import build_tools
from novel_platform.llm import client, context
from novel_platform.llm.client import PROMPTS_DIR, load_prompt
from novel_platform.llm.parsing import parse_guide
from novel_platform.llm.usage import UsageHandler, block_tag
from novel_platform.service import Service
from novel_platform.skills.retrieve import with_skills
from novel_platform.storage import beats, docs, novels, plan, state

GUIDE = parse_guide((PROMPTS_DIR / "worldbuild_guide.json").read_text(encoding="utf-8"))
QUESTION = {"id": "q", "header": "走向", "question": "怎么收？", "options": [], "multi": False}
ASK = ("ask_user", {"type": "question", "card": {"questions": [QUESTION]}})


@pytest.fixture
def library(tmp_path_factory, monkeypatch):
    root = tmp_path_factory.mktemp("skills")
    write_skill(root, "卷常备", purpose="常备的原文")
    write_skill(root, "卷目录条", purpose="目录条的原文")
    monkeypatch.setenv("SKILLS_DIR", str(root))


def make(tmp_path, script, **kwargs):
    fake = FakeToolChat(script=list(script), **kwargs)
    svc = Service(tmp_path, lambda: fake, GUIDE, plan_guide=PLAN_GUIDE)
    nid = svc.create_novel("")
    leave_opening(svc, nid)
    return svc, nid, fake


def write_setting(svc, nid, name, text):
    found = docs.find_by_name(svc.root, nid, name, svc.categories)
    docs.write_doc(svc.root, nid, found["id"], text)


def chat_requests(fake) -> list[list]:
    """假模型收到的聊天请求（去掉压缩时总结对话那种调用）。"""
    head = (load_prompt("chat_system")[:40], load_prompt("chat_world")[:40])
    return [r for r in fake.seen if isinstance(r[0], SystemMessage) and r[0].content.startswith(head)]


def said_of(request) -> str:
    return [m.content for m in request if isinstance(m, HumanMessage)][-1]


def _flat(request) -> list[tuple]:
    def content(m):
        return m.content if isinstance(m.content, str) else json.dumps(m.content, ensure_ascii=False)

    calls = [
        json.dumps([(c["name"], c["args"], c["id"]) for c in getattr(m, "tool_calls", None) or []]) for m in request
    ]
    return [(m.type, content(m), c) for m, c in zip(request, calls)]


def assert_continues(earlier, later) -> None:
    """上一次请求（系统提示 + 消息）正好是这一次的开头。"""
    assert _flat(later)[: len(earlier)] == _flat(earlier)


def _without_skills(content: str) -> str:
    """去掉作者那一轮消息里「按话题挑出的写作技巧」一节（和没搜到技巧时的消息一样）。"""
    start = content.find(context.PICKED_HEADER)
    end = content.find("\n\n## ", start + len(context.PICKED_HEADER))  # 技巧里的标题都降到了三级以下，不会碰上
    if start < 0 or end < 0:
        return content
    return content[:start].rstrip("\n") + content[end:]


def assert_continues_except_skills(earlier, later) -> None:
    """上一次请求正好是这一次的开头，唯一的例外：上一次最后那条作者消息里的技巧一节，到了下一轮就没有了
    （技巧只给当次调用、不存进历史）。同一轮里工具调用后的续调那条作者消息不变，也算延续。"""
    last = max(i for i, m in enumerate(earlier) if isinstance(m, HumanMessage))
    flat_earlier, flat_later = _flat(earlier), _flat(later)
    assert len(flat_later) >= len(earlier)
    assert flat_later[:last] == flat_earlier[:last]
    kind, content, calls = flat_earlier[last]
    assert flat_later[last] in ((kind, content, calls), (kind, _without_skills(content), calls))
    assert flat_later[last + 1 : len(earlier)] == flat_earlier[last + 1 :]


def show(title: str, request) -> None:
    """pytest -s 时打出这次请求按块的字数。"""
    print(f"\n--- {title} ---")
    for m in request:
        print(f"  {m.type}：{len(m.text)} 字")
    print(f"  合计：{sum(len(m.text) for m in request)} 字")


# ---- 聊天：系统提示不变，材料随消息带 ----


def test_world_chat_keeps_the_system_prompt_and_brings_no_material(tmp_path):
    svc, nid, fake = make(tmp_path, [ai_message("一"), ai_message("二"), ai_message("三")])
    sid = chat_session(svc, nid, "world")
    for text in ("第一句", "第二句", "第三句"):
        list(svc.chat.send(nid, sid, "world", text))
    first, second, third = chat_requests(fake)
    assert first[0].content == second[0].content == third[0].content
    assert all("## 开书要用的材料" not in said_of(r) for r in (first, second, third))
    assert said_of(second).endswith("## 作者说的话" + chr(10) + "第二句")
    for n, request in enumerate((first, second, third), 1):
        show(f"世界观页第 {n} 句", request)


def test_volume_chat_keeps_the_system_prompt_and_brings_material_only_when_it_changes(tmp_path):
    svc, nid, fake = make(tmp_path, [ai_message("一"), ai_message("二"), ai_message("三")])
    scope = f"volume:{plan.first_volume(svc.root, nid)}"
    sid = chat_session(svc, nid, scope)
    list(svc.chat.send(nid, sid, scope, "第一句"))
    write_setting(svc, nid, "大纲", "改过的大纲")  # 卷材料里有大纲全文
    list(svc.chat.send(nid, sid, scope, "第二句"))
    list(svc.chat.send(nid, sid, scope, "第三句"))
    first, second, third = chat_requests(fake)
    assert first[0].content == second[0].content == third[0].content
    assert "## 这一卷要用的材料" in said_of(first) and "## 这一卷要用的材料" not in first[0].content
    assert "## 这一卷要用的材料" in said_of(second) and "改过的大纲" in said_of(second)
    assert said_of(second).endswith("## 作者说的话\n第二句")
    assert "## 这一卷要用的材料" not in said_of(third)
    show("整卷三轮后的整段请求（看卷材料重带的膨胀）", third)


def test_a_page_without_material_says_so_once_after_one_with_material(tmp_path):
    svc, nid, fake = make(tmp_path, [ai_message("一"), ai_message("二"), ai_message("三")])
    volume = plan.first_volume(svc.root, nid)
    plan.write_outline(svc.root, nid, "## 这一卷讲什么\n有", volume=volume)  # 开书结束：世界观页是普通聊天
    sid = chat_session(svc, nid, f"volume:{volume}")
    list(svc.chat.send(nid, sid, f"volume:{volume}", "在整卷页"))
    list(svc.chat.send(nid, sid, "world", "换到世界观页"))
    list(svc.chat.send(nid, sid, "world", "还在世界观页"))
    _, moved, stayed = chat_requests(fake)
    assert context.NO_MATERIAL in said_of(moved)
    assert context.NO_MATERIAL not in said_of(stayed)


# ---- 每次请求都是上一次的延续 ----


def test_every_request_in_a_session_continues_the_previous_one(tmp_path, library, fake_embedder):
    """除了上一轮作者那句话里的技巧一节（技巧只给当次调用），每次请求都是上一次原样往后接。
    例外（这里不测）：重试会重搜技巧、原地替换同 id 的消息；答卡时换了页面（工具清单变，这里只比消息）；
    开书结束后模式从开书变普通聊天（系统提示变一次）；压缩的那一次。"""
    script = [
        ai_message("", ("find_skills", {"query": "卷目录条的原文"})),
        ai_message("第一轮"),
        ai_message("", ASK),
        ai_message("收到"),
        ai_message("第三轮"),
    ]
    svc, nid, fake = make(tmp_path, script)
    volume = plan.first_volume(svc.root, nid)
    scope = f"volume:{volume}"
    sid = chat_session(svc, nid, scope)
    list(svc.chat.send(nid, sid, scope, "先聊主线"))
    list(svc.chat.send(nid, sid, scope, "问我"))
    pending = svc.chat.history(nid, sid)["pending"]
    answer = {"answers": {"q": {"choices": [], "text": "决战收"}}}
    list(svc.chat.answer(nid, sid, scope, answer, interrupt_id=pending["interrupt_id"]))
    write_setting(svc, nid, "大纲", "改过的大纲")  # 材料变了也只是接在新的一条消息里
    list(svc.chat.send(nid, sid, scope, "再说"))

    requests = chat_requests(fake)
    assert len(requests) == 5
    for earlier, later in zip(requests, requests[1:]):
        assert_continues_except_skills(earlier, later)
    # 每一次请求最后那条作者消息都带这一轮的技巧；到了下一轮，上一轮那句话里的技巧一节没有了
    assert all(context.PICKED_HEADER in said_of(r) for r in requests)
    turn_two = requests[2]
    assert context.PICKED_HEADER not in [m for m in turn_two if isinstance(m, HumanMessage)][0].content
    # 工具查来的技巧全文是工具结果，没压缩就原样留着
    tool = next(m for m in turn_two if isinstance(m, ToolMessage) and m.name == "find_skills")
    assert "目录条的原文" in tool.content
    for n, request in enumerate(requests, 1):
        show(f"第 {n} 次请求", request)


def test_the_only_difference_from_the_previous_request_is_the_skill_section_of_the_previous_turns_message(
    tmp_path, library
):
    """上面那条测试的前提要成立：把上一次请求最后那条作者消息的技巧一节去掉后，它在下一轮请求里一字不差。"""
    svc, nid, fake = make(tmp_path, [ai_message("一"), ai_message("二")])
    scope = f"volume:{plan.first_volume(svc.root, nid)}"
    sid = chat_session(svc, nid, scope)
    list(svc.chat.send(nid, sid, scope, "第一句"))
    list(svc.chat.send(nid, sid, scope, "第二句"))
    first, second = chat_requests(fake)
    before = [m for m in first if isinstance(m, HumanMessage)][-1].content
    after = [m for m in second if isinstance(m, HumanMessage)][0].content
    assert context.PICKED_HEADER in before and context.PICKED_HEADER not in after
    assert after == _without_skills(before) and "卷目录条" in before and "卷目录条" not in after


def test_requests_after_a_compression_continue_each_other_and_keep_the_material(tmp_path, monkeypatch):
    monkeypatch.setattr(compress, "COMPRESS_AT", 3000)
    monkeypatch.setattr(compress, "KEEP_RECENT", 0)
    script = [
        ai_message("回一"),
        ai_message("定了：主角叫罗兰"),  # 第二句时压缩，总结用的回复
        ai_message("", ("find_skills", {"query": "任意"})),
        ai_message("回二"),
        ai_message("回三"),
    ]
    svc, nid, fake = make(tmp_path, script, strict=True)
    scope = f"volume:{plan.first_volume(svc.root, nid)}"
    sid = chat_session(svc, nid, scope)
    list(svc.chat.send(nid, sid, scope, "主角叫罗兰" + "。" * 4000))
    events = list(svc.chat.send(nid, sid, scope, "第二句"))
    assert "context_summarized" in [e["event"] for e in events]
    list(svc.chat.send(nid, sid, scope, "第三句"))
    _, compressed, follow, third = chat_requests(fake)
    first_message = compressed[1].content
    assert first_message.startswith("## 更早的对话（已压缩成摘要）\n定了：主角叫罗兰")
    assert first_message.index("## 这一卷要用的材料") < first_message.index(
        "## 作者说的话\n第二句"
    )  # 被压掉的材料接在摘要后面
    assert_continues(compressed, follow)
    assert_continues(follow, third)


# ---- 压缩：占位推迟、材料不丢 ----


def _human(n: int, text: str, **kwargs) -> HumanMessage:
    return HumanMessage(text, id=f"h{n}", additional_kwargs={"chat": {"text": f"第{n}句"}, **kwargs})


def _picked_turn(n: int) -> HumanMessage:
    content = context.with_turn_extras(context.chat_input("整卷页", "", None, None, f"第{n}句"), "", "目录条的原文")
    return _human(n, content, picked=["卷目录条"])


@pytest.mark.parametrize("tool_name", ["find_skills", "read_skill"])  # read_skill：旧对话历史里还有，压缩时仍要认
def test_skill_text_is_replaced_only_when_compressing_and_then_always_at_the_same_place(monkeypatch, tool_name):
    monkeypatch.setattr(compress, "COMPRESS_AT", 1000)
    monkeypatch.setattr(compress, "KEEP_RECENT", 900)
    call = {"name": tool_name, "args": {"query": "卷目录条"}, "id": "c1", "type": "tool_call"}
    looked = ToolMessage(
        "### 卷目录条\n目录条的原文", tool_call_id="c1", name=tool_name, id="t1", artifact=[_read("卷目录条")]
    )
    messages = [
        _human(0, "长" * 1500),
        AIMessage("回零", id="a0"),
        _picked_turn(1),
        AIMessage("", tool_calls=[call], id="a1"),
        looked,
        AIMessage("回一", id="a1b"),
        _human(2, "第二句"),
    ]
    out, cache = compress.context_for(messages[2:], None, lambda text: "摘要")
    assert cache is None  # 没有第 0 句那么长的历史：不压缩
    assert any("目录条的原文" in m.text for m in out)  # 也不换占位

    out, cache = compress.context_for(messages, None, lambda text: "摘要")
    assert cache["forget_upto"] == "a1b" and cache["upto"] == "a0"
    turn_one = next(m for m in out if m.id == "h1")
    assert "（这一轮挑过技巧「卷目录条」，原文已省略）" in turn_one.content and "目录条的原文" not in turn_one.content
    assert turn_one.content.endswith("## 作者说的话\n第1句")
    assert next(m for m in out if m.id == "t1").content == "（查过技巧「卷目录条」，原文已省略，需要时再查）"
    assert messages[2].content.count("目录条的原文") == 1  # 记忆里的原消息不变

    more = [*messages, AIMessage("", tool_calls=[{**call, "id": "c2"}], id="a2"), _looked_again(tool_name)]
    again, new = compress.context_for(more, cache, lambda text: "不该再总结")
    assert new is None
    assert _flat(again)[: len(out)] == _flat(out)  # 压缩后的下一次仍是上一次的延续
    assert "目录条的原文" in again[-1].content  # 这一轮查的原文还在


def _read(name: str) -> dict:
    return {"event": "skill_read", "data": {"names": [name]}}


def _looked_again(tool_name: str) -> ToolMessage:
    return ToolMessage(
        "### 卷目录条\n目录条的原文", tool_call_id="c2", name=tool_name, id="t2", artifact=[_read("卷目录条")]
    )


def _turns(n_from: int, n_to: int, material: str = "") -> list:
    """几轮对话，每轮一句话（200 字）加一句回复；material 给第一句带上。"""
    out = []
    for n in range(n_from, n_to):
        extra = {"material": material} if material and n == n_from else {}
        out += [_human(n, f"第{n}句" + "长" * 200, **extra), AIMessage(f"回{n}", id=f"a{n}")]
    return out


def test_compressed_material_follows_the_summary(monkeypatch):
    monkeypatch.setattr(compress, "COMPRESS_AT", 600)
    monkeypatch.setattr(compress, "KEEP_RECENT", 0)
    messages = [*_turns(0, 3, material="## 开书要用的材料\n甲"), _human(3, "当前")]
    out, cache = compress.context_for(messages, None, lambda text: "摘要一")
    assert cache["material"] == "## 开书要用的材料\n甲"
    assert out[0].content.startswith("## 更早的对话（已压缩成摘要）\n摘要一\n\n## 开书要用的材料\n甲\n\n")

    # 第二次压缩：材料已经在摘要后面，被压掉的这一段没有新材料 → 沿用
    messages = [*messages, AIMessage("回3", id="a3"), *_turns(4, 7), _human(7, "又一句")]
    out, cache = compress.context_for(messages, cache, lambda text: "摘要二")
    assert cache["material"] == "## 开书要用的材料\n甲"
    assert out[0].content.startswith("## 更早的对话（已压缩成摘要）\n摘要二\n\n## 开书要用的材料\n甲")

    # 总结失败：不出新缓存，旧缓存的材料照样接上
    messages = [*messages, AIMessage("回7", id="a7"), *_turns(8, 11), _human(11, "再一句")]

    def broken(text):
        raise RuntimeError("总结失败")

    out, new = compress.context_for(messages, cache, broken)
    assert new is None and "## 开书要用的材料\n甲" in out[0].content


def test_material_in_the_kept_turns_is_not_repeated_after_the_summary(monkeypatch):
    monkeypatch.setattr(compress, "COMPRESS_AT", 600)
    monkeypatch.setattr(compress, "KEEP_RECENT", 0)
    # 旧缓存里有材料、被压掉的这一段没有，但保留部分（这一轮）带了新材料：不再接旧的
    messages = [*_turns(0, 5), _human(5, "当前", material="新材料")]
    old = {"text": "旧摘要", "upto": "a0", "material": "旧缓存材料"}
    out, cache = compress.context_for(messages, old, lambda text: "摘要")
    assert cache["material"] == "" and "旧缓存材料" not in out[0].content


def test_a_failed_first_summary_still_sends_the_dropped_material(monkeypatch):
    """没有旧缓存时第一次压缩就总结失败：被丢掉的那一段里的材料也要接上，不然下一轮以为带过了、其实没发出去。"""
    monkeypatch.setattr(compress, "COMPRESS_AT", 600)
    monkeypatch.setattr(compress, "KEEP_RECENT", 0)
    messages = [*_turns(0, 3, material="## 开书要用的材料\n甲"), _human(3, "当前")]

    def broken(text):
        raise RuntimeError("总结失败")

    out, cache = compress.context_for(messages, None, broken)
    assert cache is None and out[0].id == "h3"
    assert out[0].content == "## 开书要用的材料\n甲\n\n当前"


def test_the_skill_directory_is_replaced_when_compressing(monkeypatch):
    monkeypatch.setattr(compress, "COMPRESS_AT", 1000)
    monkeypatch.setattr(compress, "KEEP_RECENT", 900)
    call = {"name": "list_skills", "args": {}, "id": "c1", "type": "tool_call"}
    listed = ToolMessage("- 卷目录条：目录条的说明", tool_call_id="c1", name="list_skills", id="t1")
    messages = [
        _human(0, "长" * 1500),
        AIMessage("回零", id="a0"),
        _human(1, "第一句"),
        AIMessage("", tool_calls=[call], id="a1"),
        listed,
        AIMessage("回一", id="a1b"),
        _human(2, "第二句"),
    ]
    out, cache = compress.context_for(messages, None, lambda text: "摘要")
    assert cache is not None
    assert next(m for m in out if m.id == "t1").content == "（看过技巧目录，原文已省略）"


def test_a_stop_after_the_message_was_filled_records_the_filled_message(tmp_path):
    from novel_platform.chat.running import RunningReply

    svc, nid, _ = make(tmp_path, [])
    scope = f"volume:{plan.first_volume(svc.root, nid)}"
    sid = chat_session(svc, nid, scope)
    page = Page(scope)
    message = svc.chat._human_message(nid, page, "你好", None, None, [])
    reply = RunningReply()
    reply.page, reply.human = page, message
    svc.chat._with_turn_extras(nid, page, svc.chat._check_session(nid, sid), message, [], reply)
    reply.stopped = True  # 改完消息之后作者点了停止
    svc.chat._record_stop(nid, svc.chat._thread_id(nid, sid), reply)
    with svc.chat._saver(nid) as saver:
        stored = memory.messages_of(saver.get_tuple({"configurable": {"thread_id": svc.chat._thread_id(nid, sid)}}))
    [human] = [m for m in stored if isinstance(m, HumanMessage)]
    assert "## 这一卷要用的材料" in human.content
    assert human.additional_kwargs["material"].startswith("## 这一卷要用的材料")


def test_an_old_cache_without_the_new_keys_counts_as_empty():
    messages = [_human(0, "旧"), AIMessage("回", id="a0"), _human(1, "当前")]
    out, cache = compress.context_for(messages, {"text": "摘要", "upto": "a0"}, lambda text: "")
    assert cache is None and out[0].content == "## 更早的对话（已压缩成摘要）\n摘要\n\n当前"


def test_size_counts_only_the_text_and_the_tool_arguments():
    call = {"name": "read_content", "args": {"ref": "doc:abc"}, "id": "c1", "type": "tool_call"}
    message = AIMessage(
        content=[
            {"type": "thinking", "thinking": "想" * 500},
            {"type": "text", "text": "回复", "extras": {"signature": "签" * 2000}},
        ],
        tool_calls=[call],
        additional_kwargs={"__gemini_function_call_thought_signatures__": {"c1": "签" * 3000}},
    )
    assert compress._size(message) == len("回复") + len(json.dumps([call["args"]], ensure_ascii=False))
    assert memory.last_material([message]) == ""


# ---- 用量和轨迹 ----


def _usage_model(tmp_path, model):
    nid = novels.create(tmp_path, "书")
    return model.with_config(callbacks=[UsageHandler(tmp_path, nid, "usage-fake")]), nid


def test_usage_records_the_cache_hits_and_the_thinking_tokens(tmp_path):
    model, nid = _usage_model(
        tmp_path, UsageChat(responses=["好"], tokens_in=100, tokens_out=30, tokens_cache=60, tokens_think=20)
    )
    client.ask(model, "chat_title", "写", lambda s: s, block="卷纲")
    row = state.read_usage(tmp_path, nid)[-1]
    assert (row["tokens_in"], row["tokens_out"], row["tokens_cache"], row["tokens_think"]) == (100, 30, 60, 20)


class _TwoPartUsage(UsageChat):
    """流式时用量分两块给，各带一份明细。"""

    def _stream(self, messages, stop=None, run_manager=None, **kwargs):
        text = self._next()
        yield ChatGenerationChunk(message=AIMessageChunk(content=text[:1], usage_metadata=usage_of(60, 10, 25, 5)))
        yield ChatGenerationChunk(message=AIMessageChunk(content=text[1:], usage_metadata=usage_of(40, 20, 35, 15)))


def test_streamed_usage_adds_up_the_details(tmp_path):
    model, nid = _usage_model(tmp_path, _TwoPartUsage(responses=["你好世界"]))
    assert "".join(client.stream_text(model, [HumanMessage("写")], tags=[block_tag("写章")])) == "你好世界"
    row = state.read_usage(tmp_path, nid)[-1]
    assert (row["tokens_in"], row["tokens_out"], row["tokens_cache"], row["tokens_think"]) == (100, 30, 60, 20)


def test_thinking_goes_into_the_trace_but_not_to_the_author(tmp_path):
    reply = AIMessage(content=[{"type": "thinking", "thinking": "想法X"}, {"type": "text", "text": "回复Y"}])
    svc, nid, _ = make(tmp_path, [reply], tokens=(100, 30, 60, 20))
    events = list(chat_send(svc, nid, "world", "你好"))
    assert [e["data"]["text"] for e in events if e["event"] == "token"] == ["回复Y"]
    assert [m["text"] for m in chat_history(svc, nid)["messages"] if m["role"] == "assistant"] == ["回复Y"]
    sid = chat_session(svc, nid, "world")
    rows = [json.loads(x) for x in (svc.root / nid / "轨迹" / f"{sid}.jsonl").read_text(encoding="utf-8").splitlines()]
    [model_row] = [r for r in rows if r["kind"] == "model"]
    assert model_row["thinking"] == "想法X" and model_row["reply"] == "回复Y"
    assert (model_row["tokens_cache"], model_row["tokens_think"]) == (60, 20)
    usage = state.read_usage(svc.root, nid)[-1]
    assert (usage["tokens_cache"], usage["tokens_think"]) == (60, 20)


# ---- 其余调用点：不变的技巧排在会变的材料前面 ----


def test_with_skills_puts_the_skills_before_the_task(library):
    text = with_skills("这次的任务文字", query="卷常备")
    assert text.startswith("## 可用的写作技巧\n") and text.index("常备的原文") < text.index("这次的任务文字")
    show("with_skills", [HumanMessage(text)])


def test_the_draft_call_puts_its_skills_before_the_material(tmp_path, tmp_path_factory, monkeypatch):
    from test_drafting import ENGINE, draft_call, draft_inputs, ref_of

    root = tmp_path_factory.mktemp("skills")
    for name in ("松紧循环", "中段燃料"):
        write_skill(root, name, purpose=f"《{name}》的做法正文")
    monkeypatch.setenv("SKILLS_DIR", str(root))
    svc, nid, fake = make(tmp_path, [])
    fake.script += [draft_call(ref_of(svc, nid, "故事引擎")), ai_message(ENGINE), ai_message("行吗")]
    list(chat_send(svc, nid, "world", "起草故事引擎"))
    [sent] = draft_inputs(fake)
    assert sent.startswith("## 要照做的写作技巧\n") and sent.index("《中段燃料》的做法正文") < sent.index(
        "起草故事引擎"
    )


def test_the_chapter_bundle_text_starts_with_the_skills_but_the_page_order_stays():
    from test_units import SECTION_ORDER, _sections

    sections = _sections()
    assert [s["key"] for s in sections] == SECTION_ORDER  # 页面上的段顺序不动
    text = context.chapter_bundle(sections)
    assert text.startswith("## 写作技巧\n技巧全文")


# ---- 工具清单固定 ----


def _pages(svc, nid) -> dict:
    volume = plan.first_volume(svc.root, nid)
    card = plan.add_card(svc.root, nid, plan.new_card_id(svc.root, nid), "", "# 卡\n\n## 核心\n有", volume=volume)
    return {
        "世界观页": Page("world"),
        "整卷页": Page(f"volume:{volume}"),
        "新故事卡页": Page(f"volume:{volume}", new_card=True),
        "故事卡页": Page(f"card:{card['id']}"),
    }


def _described(tools) -> list[tuple]:
    """模型看得到的工具说明：名字、说明文字、参数 schema。"""
    return [(t.name, t.description, json.dumps(t.tool_call_schema.model_json_schema(), sort_keys=True)) for t in tools]


def test_every_page_gets_the_same_tools_in_the_same_order_with_the_same_descriptions(tmp_path):
    svc, nid, _ = make(tmp_path, [])
    built = {
        name: build_tools(svc.chat._tool_context(nid, page, svc.chat._mode(nid, page, deduce)))
        for name, page in _pages(svc, nid).items()
        for deduce in (False, True)
    }
    first, *rest = (_described(tools) for tools in built.values())
    assert all(each == first for each in rest)
    described = dict((name, text) for name, text, _ in first)
    assert described["create_card"].endswith("只在新故事卡页能用。")
    assert described["set_book"].endswith("只在世界观页能用。")
    assert not described["read_content"].endswith("能用。")  # 不受限的不加


def test_a_tool_called_on_the_wrong_page_does_nothing_and_says_so(tmp_path):
    svc, nid, _ = make(tmp_path, [])
    pages = _pages(svc, nid)
    volume = plan.first_volume(svc.root, nid)
    on_world = {t.name: t for t in build_tools(svc.chat._tool_context(nid, pages["世界观页"]))}
    cards_before = plan.read_cards(svc.root, nid, volume=volume)
    text, events = on_world["create_card"].func(state={"messages": []}, outline="# 新卡\n\n## 核心\n有")
    assert text.startswith("失败，库里什么都没改：这个页面用不了 create_card：只在新故事卡页能用。")
    assert "不要再调它" in text and events == []
    assert plan.read_cards(svc.root, nid, volume=volume) == cards_before
    text, events = on_world["propose_beats"].func(answers="三段")
    assert text.startswith("失败，库里什么都没改：这个页面用不了 propose_beats") and events == []
    assert beats.list_beats(svc.root, nid, volume) == []
    on_card = {t.name: t for t in build_tools(svc.chat._tool_context(nid, pages["故事卡页"]))}
    text, _ = on_card["set_book"].func(title="不该改")
    assert text.startswith("失败，库里什么都没改：这个页面用不了 set_book")
    assert novels.get_meta(svc.root, nid)["title"] != "不该改"
