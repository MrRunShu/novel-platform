"""T8「先想后答」比较，也是改前改后对比：在临时数据目录新建一本「疯狂水世界」，按设计线实验里作者（模拟）的话开书，
跑满 --turns 个作者回合（发一句话、答一张卡都算一回合）。花钱：每种配置约 15 次调用。

配置（--config）：
  现状 / 改后  代码路径完全相同，只是标签不同：施工前跑一次记「现状」，按草案改完再跑一次记「改后」
  A           主模型建出来时多带 thinking_level="high"（挑技巧的模型不动）
  C           作者每说一句话，先用主模型按 THINK_POINTS 写一段分析，接在这一轮消息末尾，再交给聊天
所有配置都开 include_thoughts=True，存得下思考摘要。A、C 只在本脚本里换掉函数，不改产品代码。

作者怎么说：第 1 回合发 FIRST；之后 AI 停在问题卡就答卡（每题选第 1 个选项），停在确认卡就点主按钮，
都没停卡就依次发 TYPED 里的句子（设计线实验 对话全文.md 里作者打字说的第 5、7、8、9、11 轮）；用完就提前停。

用法（在仓库根目录跑）：
  python tests/prompt_check/run_compare.py --config 改后 --turns 5 --out <文件夹>
  python tests/prompt_check/run_compare.py --config C --dry-run      用假模型跑通流程（不联网），打出每次要发什么
结果在 <文件夹>/<配置>/：对话全文.md、调用表.md（每次调用一行 + 思考摘要全文）、调用记录.jsonl（每次调用的完整输入输出）。
"""

import argparse
import itertools
import json
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

import dump_call
import experiment
from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage, SystemMessage, ToolMessage
from langchain_core.messages.tool import tool_call_chunk
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult

from novel_platform.chat import memory
from novel_platform.chat.agent import ChatManager
from novel_platform.config import load_settings
from novel_platform.llm import client, trace
from novel_platform.llm.usage import block_tag
from novel_platform.service import Service

CONFIGS = ("现状", "改后", "A", "C")
BOOK_TITLE = "疯狂水世界"
PAGE = "world"  # 世界观页：新书在这里开书
FIRST = "想写个末世水世界的书，世界被水淹了，主角在海上求生那种。"
TYPED = (
    "行，就这个，写进去吧。",
    "可以，存吧。",
    "行，存。反派你看着来。",
    "赵霸和高凌风都行，都存上。",
    "世界观可以，存。",
)
NO_OPTION_TEXT = "按你推荐的来"  # 问题卡上某题没有选项时，作者（模拟）写的话
THINK_BLOCK = "先想后答"
THINK_POINTS = """① 作者这句话到底在说什么，有没有新的决定；
② 哪些已经定了，哪些还没定，没定的不能写成定论；
③ 这一步该给看法还是该问，要问就只问一个；
④ 这一步该用哪一两条写作技巧、怎么用；目录里有对口的、手上却没有全文，就去查；
⑤ 作者没说要往下走，就不提议跳到下一步，也不催。"""
THINK_SYSTEM = (
    "你是陪作者写网文的编辑。作者刚说了一句话，你先不回复他，只按下面几点逐条写出你的分析，每点一两句：\n"
    + THINK_POINTS
)
THINK_HEADER = "## 回复前的分析（只给你看）"


# ---- 记下每次模型调用 ----

_lock = threading.Lock()
_running: dict = {}
_finished: set = set()
CALLS: list[dict] = []


def _serialize(message) -> dict:
    row = {"type": message.type, "text": message.text}
    if getattr(message, "tool_calls", None):
        row["tool_calls"] = [{"name": c["name"], "args": c["args"]} for c in message.tool_calls]
    return row


class Capture(BaseCallbackHandler):
    """每次模型调用的完整输入输出。工具里发起的调用会同时挂着两个实例，按 run_id 只记一次。"""

    run_inline = True

    def on_chat_model_start(self, serialized, messages, *, run_id, metadata=None, **kwargs):
        with _lock:
            if run_id in _running or run_id in _finished:
                return
            tools = (kwargs.get("invocation_params") or {}).get("tools") or []
            blocks = experiment.request_blocks(messages[0], None)
            if tools:
                blocks.append((f"工具说明：{len(tools)} 个", len(json.dumps(tools, ensure_ascii=False))))
            _running[run_id] = {
                "block": (metadata or {}).get("trace_block", ""),
                "role": (metadata or {}).get("trace_role", ""),
                "model": (metadata or {}).get("ls_model_name", ""),
                "blocks": blocks,
                "input": [_serialize(m) for m in messages[0]],
                "started": time.time(),
            }

    def _finish(self, run_id, **fields):
        with _lock:
            info = _running.pop(run_id, None)
            if info is None:
                return
            _finished.add(run_id)
            info["seconds"] = round(time.time() - info.pop("started"), 1)
            CALLS.append({"no": len(CALLS) + 1, **info, **fields})
            row = CALLS[-1]
        sizes = "，".join(f"{name} {size:,}" for name, size in row["blocks"])
        print(
            f"  调用 {row['no']} {row['block']}：{sizes}" + (f"；出错 {row['error'][:200]}" if "error" in row else "")
        )

    def on_llm_end(self, response, *, run_id, **kwargs):
        message = getattr(response.generations[0][0], "message", None)
        self._finish(run_id, **experiment.outcome(message) if isinstance(message, AIMessage) else {})

    def on_llm_error(self, error, *, run_id, **kwargs):
        self._finish(run_id, error=repr(error)[:2000])


class TraceAndCapture(trace.TraceHandler):
    """项目自己的轨迹照记，另外存一份完整输入输出（聊天里要求 callbacks_for 恰好返回两个回调）。"""

    def __init__(self, inner: trace.TraceHandler):
        super().__init__(inner.root, inner.novel_id, inner.job)
        self._capture = Capture()

    def on_chat_model_start(self, serialized, messages, **kwargs):
        super().on_chat_model_start(serialized, messages, **kwargs)
        self._capture.on_chat_model_start(serialized, messages, **kwargs)

    def on_llm_end(self, response, **kwargs):
        super().on_llm_end(response, **kwargs)
        self._capture.on_llm_end(response, **kwargs)

    def on_llm_error(self, error, **kwargs):
        super().on_llm_error(error, **kwargs)
        self._capture.on_llm_error(error, **kwargs)


class CapturingService(Service):
    def callbacks_for(self, novel_id, model, job=None):
        usage, tracer = super().callbacks_for(novel_id, model, job)
        return [usage, TraceAndCapture(tracer)]


# ---- 各配置换掉的函数 ----


def patch_models(main_extra: dict) -> None:
    """建 Gemini 模型时都开 include_thoughts；主模型再多带 main_extra（挑技巧的型号不带）。
    make_model 按 PROVIDERS 里的 factory 建模型，所以连那里的引用一起换。"""
    original = client.gemini
    pick = load_settings().skill_pick_model

    def gemini(api_key: str, model: str):
        extra = main_extra if model != pick else {}
        return original(api_key, model).model_copy(update={"include_thoughts": True, **extra})

    client.gemini = gemini
    for provider in client.PROVIDERS:
        if provider["factory"] is original:
            provider["factory"] = gemini


def patch_think_first(session: dict) -> None:
    """C：作者每说一句话，先让主模型按固定要点写分析，接在这一轮消息末尾。答卡不经过这里（恢复暂停不新建消息）。
    session 是 {"id": 对话 id}，建好对话后填。"""
    original = ChatManager._human_message

    def wrapped(self, novel_id, page, text, *rest):
        message = original(self, novel_id, page, text, *rest)
        found = self._checkpoint(novel_id, self._thread_id(novel_id, session["id"]))
        talk = "\n".join(memory.recent_talk(memory.messages_of(found))) or "（无）"
        asked = [SystemMessage(THINK_SYSTEM), HumanMessage(f"## 最近的对话\n{talk}\n\n## 作者这句话\n{text.strip()}")]
        model = self._service.model_for(novel_id, THINK_BLOCK)
        analysis = client.invoke_text(model, asked, tags=[block_tag(THINK_BLOCK)], role="think_points")
        message.content = f"{message.content}\n\n{THINK_HEADER}\n{analysis}"
        return message

    ChatManager._human_message = wrapped


# ---- 假模型（--dry-run） ----

_dry_turn = itertools.count()


class DryChat(BaseChatModel):
    """不联网的假模型：绑了工具时，作者说话后轮流弹一张问题卡或回一句话，工具结果回来后回一句话；没绑工具（挑技巧、
    起名、C 的分析）时回 reply。用量按字数粗估，只为让表格有数。"""

    reply: str = "（假回复）"
    tools_bound: bool = False

    @property
    def _llm_type(self) -> str:
        return "dry"

    def bind_tools(self, tools, **kwargs):
        return self.model_copy(update={"tools_bound": True})

    def _message(self, messages) -> AIMessage:
        size = sum(len(dump_call.render(m)) for m in messages)
        usage = {
            "input_tokens": size,
            "output_tokens": 10,
            "total_tokens": size + 10,
            "input_token_details": {"cache_read": 0},
            "output_token_details": {"reasoning": 0},
        }
        last = messages[-1]
        if self.tools_bound and isinstance(last, HumanMessage) and next(_dry_turn) % 2 == 0:
            card = {"questions": [{"id": "q1", "header": "方向", "question": "选哪个？", "multi": False, "options": [
                {"label": "选项一", "description": "第一个"},
                {"label": "选项二", "description": "第二个"},
            ]}]}  # fmt: skip
            call = {
                "name": "ask_user",
                "args": {"type": "question", "card": card},
                "id": "dry_call",
                "type": "tool_call",
            }
            return AIMessage(content="", tool_calls=[call], usage_metadata=usage)
        text = "（假回复：收到卡的回答）" if isinstance(last, ToolMessage) else self.reply
        return AIMessage(content=text, usage_metadata=usage)

    def _generate(self, messages, stop=None, run_manager=None, **kwargs: Any) -> ChatResult:
        return ChatResult(generations=[ChatGeneration(message=self._message(messages))])

    def _stream(self, messages, stop=None, run_manager=None, **kwargs: Any):
        # 聊天靠流式的 AIMessageChunk 认出回复：只实现 _generate 的话会被当成空回复
        message = self._message(messages)
        chunks = [
            tool_call_chunk(name=c["name"], args=json.dumps(c["args"], ensure_ascii=False), id=c["id"], index=n)
            for n, c in enumerate(message.tool_calls)
        ]
        yield ChatGenerationChunk(
            message=AIMessageChunk(
                content=message.content, tool_call_chunks=chunks, usage_metadata=message.usage_metadata
            )
        )


# ---- 驱动对话 ----


def first_options(card: dict) -> tuple[dict, str]:
    """问题卡的回答：每题选第 1 个选项（没有选项就写 NO_OPTION_TEXT），和给对话全文看的一句话。"""
    answers, shown = {}, []
    for q in card["questions"]:
        if q.get("options"):
            answers[q["id"]] = {"choices": [q["options"][0]["label"]], "text": ""}
            shown.append(q["options"][0]["label"])
        else:
            answers[q["id"]] = {"choices": [], "text": NO_OPTION_TEXT}
            shown.append(f"（写了）{NO_OPTION_TEXT}")
    return {"answers": answers}, "；".join(shown)


def collect(events) -> list[dict]:
    """把一轮的事件流整理成 [AI 的话 / 卡 / 稿 / 动作 / 其他事件]，连着的字合成一段。"""
    items, text = [], []
    for ev in events:
        name, data = ev["event"], ev["data"]
        if name == "token":
            text.append(data["text"])
            continue
        if text:
            items.append({"type": "ai_text", "text": "".join(text)})
            text = []
        if name != "done":
            items.append({"type": name, "data": data})
    if text:
        items.append({"type": "ai_text", "text": "".join(text)})
    return items


def drive(svc: Service, novel_id: str, session_id: str, turns: int) -> list[dict]:
    typed = iter(TYPED)
    log = []
    for n in range(turns):
        pending = svc.chat.history(novel_id, session_id)["pending"] if n else None
        first_call = len(CALLS) + 1
        if n == 0:
            who, said = "作者（模拟）", FIRST
            events = svc.chat.send(novel_id, session_id, PAGE, said)
        elif pending and pending["type"] == "question":
            answer, said = first_options(pending["card"])
            who, said = "作者（模拟，回答卡）", f"（在卡上选了）{said}"
            events = svc.chat.answer(novel_id, session_id, PAGE, answer, interrupt_id=pending["interrupt_id"])
        elif pending:
            who, said = "作者（模拟，回答卡）", "（点了确认卡的主按钮：primary）"
            events = svc.chat.answer(novel_id, session_id, PAGE, "primary", interrupt_id=pending["interrupt_id"])
        else:
            said = next(typed, None)
            if said is None:
                print("作者要说的话用完了，提前停")
                break
            who = "作者（模拟）"
            events = svc.chat.send(novel_id, session_id, PAGE, said)
        print(f"第 {n + 1} 回合 {who}：{said}")
        items = collect(events)
        log.append({"who": who, "said": said, "items": items, "calls": [first_call, len(CALLS)]})
    for t in threading.enumerate():  # 等后台起名线程，它的调用也要记下
        if t is not threading.current_thread() and t.daemon and t.is_alive():
            t.join(timeout=120)
    return log


# ---- 写结果 ----


def _card_lines(data: dict) -> list[str]:
    if data.get("type") == "confirm":
        return [f"【确认卡】{data.get('text', '')}（主按钮：{data['primary']['label']}）"]
    lines = ["【问题卡】"]
    for q in data["card"]["questions"]:
        lines.append(f"- {q['question']}")
        lines += [f"  - {o['label']}：{o['description']}" for o in q.get("options", [])]
    return lines


def transcript(config: str, log: list[dict]) -> str:
    out = [f"# 对话全文（配置：{config}）", ""]
    for turn in log:
        out += [f"**{turn['who']}**：{turn['said']}", ""]
        for it in turn["items"]:
            kind, data = it["type"], it.get("data", {})
            if kind == "ai_text":
                out += [f"**AI**：{it['text']}", ""]
            elif kind == "card":
                out += [*_card_lines(data), ""]
            elif kind == "draft":
                out += [f"【稿 {data['draft_id']}：{data['title']}】", data["text"], "【稿完】", ""]
            elif kind == "working":
                out += [f"[动作] {data['tool']}", ""]
            else:
                out += [f"[{kind}] {json.dumps(data, ensure_ascii=False)}", ""]
        out += [f"（调用 {turn['calls'][0]}–{turn['calls'][1]}）", ""]
    return "\n".join(out)


def call_table(config: str) -> str:
    out = [f"# 每次模型调用（配置：{config}）", "", f"（{dump_call.USAGE_NOTE}）", ""]
    out += ["| # | 块名 | 输入 | 缓存命中 | 命中率 | 输出 | 思考 |", "|---|---|---|---|---|---|---|"]
    for c in CALLS:
        if "error" in c:
            out.append(f"| {c['no']} | {c['block']} | 出错：{c['error'][:120]} | | | | |")
            continue
        tin, cache = c.get("tokens_in", 0), c.get("tokens_cache", 0)
        out.append(
            f"| {c['no']} | {c['block']} | {tin} | {cache} | {dump_call.rate(cache, tin)} | "
            f"{c.get('tokens_out', 0)} | {c.get('tokens_think', 0)} |"
        )
    out += ["", "## 思考摘要全文"]
    for c in CALLS:
        out += ["", f"### 调用 {c['no']}（{c['block']}）", "", c.get("thinking") or "（无）"]
    return "\n".join(out) + "\n"


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", choices=CONFIGS, required=True)
    parser.add_argument("--turns", type=int, default=5)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--dry-run", action="store_true", help="用假模型跑通流程，不联网")
    args = parser.parse_args()
    root = Path(tempfile.mkdtemp(prefix="run_compare_"))
    print(f"临时数据目录：{root}")
    folder = experiment.out_dir(args) / args.config if args.out or not args.dry_run else None
    if folder is not None:
        folder.mkdir(exist_ok=True)
    if args.dry_run:
        main_model, picker = DryChat(), DryChat(reply='{"names": []}')
        get_model, get_pick_model = (lambda: main_model), (lambda: picker)
    else:
        patch_models({"reasoning_effort": "high"} if args.config == "A" else {})
        models = client.ModelSelector(load_settings(), root)
        print(f"模型：{models.describe()}")
        get_model, get_pick_model = models.get_model, models.get_pick_model
    session: dict = {}
    if args.config == "C":
        patch_think_first(session)
    svc = dump_call.make_service(root, get_model, get_pick_model, service_class=CapturingService)
    novel_id = svc.create_novel(BOOK_TITLE)
    session["id"] = svc.chat.create_session(novel_id, deduce=False, started_on=PAGE)["id"]
    log = drive(svc, novel_id, session["id"], args.turns)
    print(f"走了 {len(log)} 个回合、{len(CALLS)} 次模型调用" + ("（假模型，没发请求）" if args.dry_run else ""))
    if folder is None:
        return
    (folder / "对话全文.md").write_text(transcript(args.config, log), encoding="utf-8")
    (folder / "调用表.md").write_text(call_table(args.config), encoding="utf-8")
    experiment.write_jsonl(folder / "调用记录.jsonl", CALLS)
    print(f"结果在 {folder}")


if __name__ == "__main__":
    main()
