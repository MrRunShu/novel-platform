"""发给模型的东西怎么排：聊天全书一份系统提示词、一套工具，会变的材料一块一块随作者那一轮的消息带；
同一个对话里每一次请求都是上一次原样在后面接新内容（缓存命中靠这个）；技巧原文压缩时才换占位；
用量和轨迹记缓存命中、思考 token 和思考摘要。用 pytest -s 跑能看到每次请求按块的字数。"""

import json
from itertools import pairwise

import builders
import pytest
from conftest import (
    PLAN_GUIDE,
    FakeToolChat,
    UsageChat,
    ai_message,
    chat_history,
    chat_send,
    chat_session,
    chat_tools,
    session_rows,
    stored_memory,
    usage_of,
    write_skill,
)
from fake_models import ROOMY, FakeModels
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage, SystemMessage, ToolMessage
from langchain_core.outputs import ChatGenerationChunk
from pydantic import Field

from novel_platform.chat import compress, loop, memory
from novel_platform.chat.running import RunningReply
from novel_platform.llm import client
from novel_platform.llm.client import load_prompt
from novel_platform.llm.usage import UsageHandler, block_tag
from novel_platform.service import Service
from novel_platform.storage import changes, kinds, novels, setting_edit, state

ASK = ("ask_user", {"title": "怎么收？", "options": [{"text": "死"}, {"text": "活"}]})


@pytest.fixture
def library(tmp_path_factory, monkeypatch):
    root = tmp_path_factory.mktemp("skills")
    write_skill(root, "卷常备", purpose="常备的原文")
    write_skill(root, "卷目录条", purpose="目录条的原文")
    monkeypatch.setenv("SKILLS_DIR", str(root))


def make(tmp_path, script, **kwargs):
    fake = FakeToolChat(script=list(script), **kwargs)
    svc = Service(tmp_path, FakeModels(lambda: fake), plan_guide=PLAN_GUIDE)
    nid = svc.create_novel("")
    return svc, nid, fake


def chat_requests(fake) -> list[list]:
    """假模型收到的聊天请求（去掉压缩时总结对话那种调用）。"""
    system = load_prompt("chat_system")
    return [r for r in fake.seen if isinstance(r[0], SystemMessage) and r[0].content == system]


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


def show(title: str, request) -> None:
    """pytest -s 时打出这次请求按块的字数。"""
    print(f"\n--- {title} ---")
    for m in request:
        print(f"  {m.type}：{len(m.text)} 字")
    print(f"  合计：{sum(len(m.text) for m in request)} 字")


# ---- 聊天：系统提示词和工具不变，材料随消息带 ----


class _Bound(FakeToolChat):
    """另记下每次绑了哪些工具，原样写成 JSON。"""

    bound: list = Field(default_factory=list)

    def bind_tools(self, tools, **kwargs):
        self.bound.append(json.dumps(tools, ensure_ascii=False))
        return self


def test_switching_pages_changes_neither_the_system_prompt_nor_the_tools(tmp_path):
    """B15：同一个对话依次在四页说话，中间还开了推演。"""
    fake = _Bound(script=[ai_message("一"), ai_message("二"), ai_message("", ASK), ai_message("三"), ai_message("四")])
    svc = Service(tmp_path, FakeModels(lambda: fake), plan_guide=PLAN_GUIDE)
    nid = svc.create_novel("书")
    builders.entry(tmp_path, nid, kinds.PLACE, "灰河镇")
    volume = builders.volume(tmp_path, nid)
    card = builders.card(tmp_path, nid, volume)
    sid = chat_session(svc, nid, "world")
    for scope in ("world", f"volume:{volume}", f"card:{card}"):
        list(svc.chat.send(nid, sid, scope, f"在 {scope} 说一句"))
    pending = svc.chat.history(nid, sid)["pending"]
    list(svc.chat.answer(nid, sid, "world", card_id=pending["id"], key="o1"))
    list(svc.chat.send(nid, sid, "lines", "在线库说一句"))
    requests = chat_requests(fake)
    assert len(requests) == len(fake.seen) == 5
    assert len({r[0].content for r in requests}) == 1 and len(set(fake.bound)) == 1
    for earlier, later in pairwise(requests):
        assert_continues(earlier, later)


def test_a_block_of_material_comes_again_only_when_it_changes(tmp_path):
    svc, nid, fake = make(tmp_path, [ai_message("好")] * 5)
    card = builders.card(tmp_path, nid, body="# 过江\n\n要过江")
    sid, here = chat_session(svc, nid, "lines"), f"card:{card}"

    def says(scope: str) -> str:
        list(svc.chat.send(nid, sid, scope, "说一句"))
        return said_of(fake.seen[-1])

    first = says(here)
    assert "## 设定和人物的目录\n现在没有" in first and "## 故事卡「过江」\n# 过江" in first
    assert "目录" not in says(here) and "目录" not in says("lines")  # 没变就不再带
    builders.entry(tmp_path, nid, kinds.PLACE, "灰河镇", intro="一座小镇")
    changed = says(here)  # 换回来，也只带变了的那块
    assert "灰河镇" in changed and "## 故事卡「过江」" not in changed and "## 故事线的目录" not in changed
    assert "他在故事卡「过江」的页面" in changed


def test_a_long_directory_comes_again_only_with_the_lines_that_changed(tmp_path):
    svc, nid, fake = make(tmp_path, [ai_message("好")] * 5)
    refs = [builders.entry(tmp_path, nid, kinds.PLACE, f"第{n}处", intro="一处地方") for n in range(200)]

    def says() -> str:
        list(chat_send(svc, nid, "lines", "说一句"))
        return said_of(fake.seen[-1])

    assert says().count("一处地方") == 200
    with changes.editing(tmp_path, nid, by_author=True, summary="改") as (s, _):
        setting_edit.edit(s, refs[7], {"intro": "塌了"})
    builders.entry(tmp_path, nid, kinds.PLACE, "新来的", intro="AI 想的", pending=True)
    again = says()
    assert "（只写变了的，别的照旧）" in again and "一处地方" not in again and len(again) < 1000
    assert f"- 第7处（{refs[7]}，地点）：塌了" in again and "地点，等他点头）：AI 想的" in again
    assert "目录" not in says()
    with changes.editing(tmp_path, nid, by_author=True, summary="删") as (s, _):
        setting_edit.delete(s, refs[8])
    assert "没有了的：\n- 第8处" in says()


def test_changed_lines_kept_after_compressing_still_have_the_whole_block_before_them(monkeypatch):
    monkeypatch.setattr(compress, "KEEP_SHARE", 0)
    whole, later = "## 目录\n- 甲\n- 乙", "## 目录\n- 甲\n- 乙\n- 丙"
    now = _human(3, "## 目录（只写变了的，别的照旧）\n- 丙", material={"settings": later}, changed_only=["settings"])
    messages = [*_turns(0, 3, material={"settings": whole}), now]
    out, cache = compress.fit(messages, None, lambda *_: "摘要", compress.Budget(600, 1000))
    assert cache["material"] == {"settings": whole}
    assert out[0].content.index(whole) < out[0].content.index("只写变了的")


def test_the_tool_definitions_carry_nothing_that_explains_nothing(tmp_path):
    svc, nid, _ = make(tmp_path, [])
    shown = json.dumps(loop.defined(list(chat_tools(svc, nid).values())), ensure_ascii=False)
    assert '"default"' not in shown and '"null"' not in shown and "\\n " not in shown


def test_requests_after_a_compression_continue_each_other_and_keep_the_material(tmp_path, monkeypatch):
    monkeypatch.setattr(compress, "KEEP_SHARE", 0)
    script = [
        ai_message("回一"),
        ai_message("定了：主角叫罗兰"),  # 第二句时压缩，总结用的回复
        ai_message("", ("find_skills", {"query": "任意"})),
        ai_message("回二"),
        ai_message("回三"),
    ]
    svc, nid, fake = make(tmp_path, script, strict=True)
    scope = f"volume:{builders.volume(svc.root, nid)}"
    sid = chat_session(svc, nid, scope)
    svc.models.compact_at = 3000
    list(svc.chat.send(nid, sid, scope, "主角叫罗兰" + "。" * 4000))
    events = list(svc.chat.send(nid, sid, scope, "第二句"))
    assert "context_summarized" in [e["event"] for e in events]
    list(svc.chat.send(nid, sid, scope, "第三句"))
    _, compressed, follow, third = chat_requests(fake)
    first_message = compressed[1].content
    assert first_message.startswith("## 更早的对话（已压缩成摘要）\n定了：主角叫罗兰")
    assert first_message.index("的卷纲\n") < first_message.index("## 作者说的话\n第二句")  # 被压掉的材料接在摘要后面
    assert_continues(compressed, follow)
    assert_continues(follow, third)


# ---- 压缩：占位推迟、材料不丢 ----


def _human(n: int, text: str, **kwargs) -> HumanMessage:
    return HumanMessage(text, id=f"h{n}", additional_kwargs={"chat": {"text": f"第{n}句"}, **kwargs})


def test_skill_text_is_replaced_only_when_compressing_and_then_always_at_the_same_place():
    call = {"name": "find_skills", "args": {"query": "卷目录条"}, "id": "c1", "type": "tool_call"}
    looked = ToolMessage(
        "### 卷目录条\n目录条的原文", tool_call_id="c1", name="find_skills", id="t1", artifact=[_read("卷目录条")]
    )
    messages = [
        _human(0, "长" * 1500),
        AIMessage("回零", id="a0"),
        _human(1, "第1句"),
        AIMessage("", tool_calls=[call], id="a1"),
        looked,
        AIMessage("回一", id="a1b"),
        _human(2, "第二句"),
    ]
    out, cache = compress.fit(messages[2:], None, lambda *_: "摘要", compress.Budget(1000, ROOMY))
    assert cache is None  # 没有第 0 句那么长的历史：不压缩
    assert any("目录条的原文" in m.text for m in out)  # 也不换占位

    out, cache = compress.fit(messages, None, lambda *_: "摘要", compress.Budget(1000, ROOMY))
    assert cache["forget_upto"] == "a1b" and cache["upto"] == "a0"
    assert next(m for m in out if m.id == "t1").content == "（查过技巧「卷目录条」，原文已省略，需要时再查）"
    assert "目录条的原文" in looked.content  # 记忆里的原消息不变

    more = [*messages, AIMessage("", tool_calls=[{**call, "id": "c2"}], id="a2"), _looked_again()]
    again, new = compress.fit(more, cache, lambda *_: "不该再总结", compress.Budget(1000, ROOMY))
    assert new is None
    assert _flat(again)[: len(out)] == _flat(out)  # 压缩后的下一次仍是上一次的延续
    assert "目录条的原文" in again[-1].content  # 这一轮查的原文还在


def _read(name: str) -> dict:
    return {"event": "skill_read", "data": {"names": [name]}}


def _looked_again() -> ToolMessage:
    return ToolMessage(
        "### 卷目录条\n目录条的原文", tool_call_id="c2", name="find_skills", id="t2", artifact=[_read("卷目录条")]
    )


def _turns(n_from: int, n_to: int, material: dict | None = None) -> list:
    """几轮对话，每轮一句话（200 字）加一句回复；material 给第一句带上。"""
    out = []
    for n in range(n_from, n_to):
        extra = {"material": material} if material and n == n_from else {}
        out += [_human(n, f"第{n}句" + "长" * 200, **extra), AIMessage(f"回{n}", id=f"a{n}")]
    return out


def test_compressed_material_follows_the_summary(monkeypatch):
    monkeypatch.setattr(compress, "KEEP_SHARE", 0)
    old = {"book": "## 这本书\n甲", "lines": "## 故事线的目录\n老账"}
    messages = [*_turns(0, 3, material=old), _human(3, "当前")]
    out, cache = compress.fit(messages, None, lambda *_: "摘要一", compress.Budget(600, 1000))
    assert cache["material"] == old
    told = "\n\n".join(old.values())
    assert out[0].content.startswith(f"## 更早的对话（已压缩成摘要）\n摘要一\n\n{told}\n\n")

    # 第二次压缩：这一段里又带过的那块用新的，没带过的沿用
    fresh = {"lines": "## 故事线的目录\n老账、旧仇"}
    messages = [*messages, AIMessage("回3", id="a3"), *_turns(4, 7, material=fresh), _human(7, "又一句")]
    out, cache = compress.fit(messages, cache, lambda *_: "摘要二", compress.Budget(600, 1000))
    assert cache["material"] == old | fresh
    assert "老账、旧仇" in out[0].content and out[0].content.count("## 故事线的目录") == 1

    # 总结失败：不出新缓存，旧缓存的材料照样接上
    messages = [*messages, AIMessage("回7", id="a7"), *_turns(8, 11), _human(11, "再一句")]

    def broken(*_):
        raise RuntimeError("总结失败")

    out, new = compress.fit(messages, cache, broken, compress.Budget(600, 1000))
    assert new is None and "## 这本书\n甲" in out[0].content


def test_material_in_the_kept_turns_is_not_repeated_after_the_summary(monkeypatch):
    monkeypatch.setattr(compress, "KEEP_SHARE", 0)
    # 旧缓存里有材料、被压掉的这一段没有，但保留部分（这一轮）带了新材料：不再接旧的
    messages = [*_turns(0, 5), _human(5, "当前", material={"book": "新材料"})]
    old = {"text": "旧摘要", "upto": "a0", "material": {"book": "旧缓存材料", "lines": "别的一块"}}
    out, cache = compress.fit(messages, old, lambda *_: "摘要", compress.Budget(600, 1000))
    assert cache["material"] == {"lines": "别的一块"} and "旧缓存材料" not in out[0].content


def test_a_stop_after_the_message_was_composed_records_the_composed_message(tmp_path, monkeypatch):
    svc, nid, fake = make(tmp_path, [ai_message("好")])
    sid = chat_session(svc, nid, "lines")
    real = RunningReply.write

    def write(self, action):  # 拼好了、还没记下时作者点了停止
        monkeypatch.setattr(RunningReply, "write", real)
        svc.chat.stop(nid, sid)
        real(self, action)

    monkeypatch.setattr(RunningReply, "write", write)
    list(svc.chat.send(nid, sid, "lines", "你好"))
    [human] = [m for m in stored_memory(svc, nid, sid) if isinstance(m, HumanMessage)]
    assert "## 这本书" in human.content and "book" in human.additional_kwargs["material"]
    assert fake.seen == []


def test_an_old_cache_without_the_new_keys_counts_as_empty():
    messages = [_human(0, "旧"), AIMessage("回", id="a0"), _human(1, "当前")]
    out, cache = compress.fit(messages, {"text": "摘要", "upto": "a0"}, lambda *_: "", compress.Budget(ROOMY, ROOMY))
    assert cache is None and out[0].content == "## 更早的对话（已压缩成摘要）\n摘要\n\n当前"


def test_size_counts_only_the_text_and_the_tool_arguments():
    call = {"name": "read_content", "args": {"ref": "entry:abc"}, "id": "c1", "type": "tool_call"}
    message = AIMessage(
        content=[
            {"type": "thinking", "thinking": "想" * 500},
            {"type": "text", "text": "回复", "extras": {"signature": "签" * 2000}},
        ],
        tool_calls=[call],
        additional_kwargs={"__gemini_function_call_thought_signatures__": {"c1": "签" * 3000}},
    )
    assert compress.size(message) == 14
    assert memory.materials([message]) == {}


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
    events = list(chat_send(svc, nid, "lines", "你好"))
    assert [e["data"]["text"] for e in events if e["event"] == "token"] == ["回复Y"]
    assert [m["text"] for m in chat_history(svc, nid)["messages"] if m["role"] == "assistant"] == ["回复Y"]
    sid = chat_session(svc, nid, "lines")
    [model_row] = [r for r in session_rows(svc.root, nid, sid) if r["kind"] == "request"]
    assert model_row["thinking"] == "想法X" and model_row["reply"] == "回复Y"
    assert (model_row["tokens_cache"], model_row["tokens_think"]) == (60, 20)
    usage = state.read_usage(svc.root, nid)[-1]
    assert (usage["tokens_cache"], usage["tokens_think"]) == (60, 20)


# ---- 其余调用点：不变的技巧排在会变的材料前面 ----


def test_the_draft_call_puts_its_skills_before_the_material(tmp_path, tmp_path_factory, monkeypatch):
    from test_drafting import OUTLINE, draft_call, draft_inputs

    root = tmp_path_factory.mktemp("skills")
    for name in ("松紧循环", "中段燃料"):
        write_skill(root, name, purpose=f"《{name}》的做法正文")
    monkeypatch.setenv("SKILLS_DIR", str(root))
    svc, nid, fake = make(tmp_path, [])
    fake.script += [draft_call(f"outline:{builders.volume(svc.root, nid)}"), ai_message(OUTLINE), ai_message("行吗")]
    list(chat_send(svc, nid, "lines", "起草卷纲"))
    [sent] = draft_inputs(fake)
    assert sent.startswith("## 要照做的写作技巧\n") and sent.index("《中段燃料》的做法正文") < sent.index("起草卷纲")
