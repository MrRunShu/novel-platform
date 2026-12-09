"""看某次模型调用实际发了什么、每次调用的缓存和思考、思考签名带没带回去。只读：先把整本书复制到临时目录再读副本。

用法（在仓库根目录跑）：
  python tests/prompt_check/dump_call.py <书目录> <轨迹文件> <行号>   打出那次调用发给模型的全文，按块标字数
  python tests/prompt_check/dump_call.py --usage <书目录>             列每次聊天调用的输入、缓存命中、输出、思考
  python tests/prompt_check/dump_call.py --signatures <书目录>        数历史里工具调用的思考签名：原样、占位、缺

<行号> 从 1 数，必须是 kind == "model" 的那一行。原书（data\\ 下）一个文件都不打开：所有读取都指向副本。
同目录的实验脚本（run_thinking.py 等）复用这里的 copy_book、make_service、rebuild_call。
"""

import argparse
import atexit
import json
import shutil
import sys
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import BaseTool
from langchain_core.utils.function_calling import convert_to_openai_tool
from langgraph.checkpoint.sqlite import SqliteSaver

from novel_platform.chat import compress
from novel_platform.chat.agent import CHAT_DB, Page
from novel_platform.chat.tools import build_tools
from novel_platform.config import load_settings
from novel_platform.llm.client import PROMPTS_DIR
from novel_platform.llm.parsing import parse_guide, parse_plan_guide
from novel_platform.service import Service
from novel_platform.storage import chat_sessions, novels, state

CHAT_ROLES = ("chat_system", "chat_world")  # 轨迹里聊天回复调用的角色（世界观页是后者）
TRACE_DIR = "轨迹"  # 书目录下的轨迹文件夹（storage/state.py 里是私有常量，不为脚本去改产品代码）
USAGE_NOTE = "缓存数是输入数的一部分，思考数是输出数的一部分，不要相加"
_TYPES = {"human": HumanMessage, "ai": AIMessage, "system": SystemMessage}


# ---- 副本和 Service ----


def copy_book(book_dir: Path) -> tuple[Path, str]:
    """把整本书的目录复制进系统临时目录下新建的根目录，返回 (根目录, 书 id)。之后只读写副本，原书不会被 sqlite 打开。"""
    book_dir = Path(book_dir).resolve()
    if not (book_dir / CHAT_DB).exists() and not (book_dir / "book.db").exists():
        sys.exit(f"不像一本书的目录：{book_dir}")
    root = Path(tempfile.mkdtemp(prefix="prompt_check_"))
    shutil.copytree(book_dir, root / book_dir.name)
    return root, book_dir.name


def temp_copy(book_dir: Path) -> tuple[Path, str]:
    """copy_book，退出时删掉副本：只查不跑的场合用。"""
    root, novel_id = copy_book(book_dir)
    atexit.register(shutil.rmtree, root, ignore_errors=True)
    return root, novel_id


def _no_model():
    raise RuntimeError("这里只重建请求，不该调模型")


def make_service(root: Path, get_model=_no_model, get_pick_model=None, service_class=Service) -> Service:
    """照 app.py 建 Service，数据根目录是 root（临时目录）。不给模型时，任何模型调用都会报错。"""
    guide = parse_guide((PROMPTS_DIR / "worldbuild_guide.json").read_text(encoding="utf-8"))
    plan_guide = parse_plan_guide((PROMPTS_DIR / "plan_guide.json").read_text(encoding="utf-8"))
    return service_class(
        root, get_model, guide, plan_guide, load_settings().check_chapter_end, get_pick_model=get_pick_model
    )


@contextmanager
def open_saver(root: Path, novel_id: str) -> Iterator[SqliteSaver]:
    with novels.checkpoints(root, novel_id, CHAT_DB) as conn:
        yield SqliteSaver(conn)


def chat_threads(saver: SqliteSaver) -> list[str]:
    """库里所有对话的 thread id，按最早的检查点先后。"""
    seen: dict[str, None] = {}
    for item in reversed(list(saver.list(None))):
        seen.setdefault(item.config["configurable"]["thread_id"], None)
    return list(seen)


def _messages(item) -> list[BaseMessage]:
    return item.checkpoint["channel_values"].get("messages", []) if item else []


def _config(thread_id: str) -> dict:
    return {"configurable": {"thread_id": thread_id}}


# ---- 一次调用的重建 ----


@dataclass
class Call:
    """一次模型调用发出去的东西。history 是更早的对话（非聊天调用为空），new 是这一次新加的消息。"""

    line: int
    row: dict
    system: str
    history: list[BaseMessage]
    new: list[BaseMessage]
    tools: list[BaseTool] | None = None  # 非聊天调用、或重建失败时是 None
    notes: list[str] = field(default_factory=list)

    def messages(self) -> list[BaseMessage]:
        return [SystemMessage(self.system), *self.history, *self.new]


def read_trace(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def trace_in_copy(book_dir: Path, trace_file: Path, root: Path, novel_id: str) -> Path:
    """原书里的轨迹文件在副本里的位置：轨迹文件必须在书目录里。"""
    try:
        rel = Path(trace_file).resolve().relative_to(Path(book_dir).resolve())
    except ValueError:
        sys.exit(f"轨迹文件不在书目录里：{trace_file}")
    return root / novel_id / rel


def _target_index(messages: list, row: dict) -> int:
    """检查点里和轨迹这一行用量相同的那条 AI 消息。"""
    for i, m in enumerate(messages):
        usage = getattr(m, "usage_metadata", None) or {}
        if isinstance(m, AIMessage) and (usage.get("input_tokens"), usage.get("output_tokens")) == (
            row.get("tokens_in"),
            row.get("tokens_out"),
        ):
            return i
    raise LookupError(f"chat.db 里找不到用量是 {row.get('tokens_in')}/{row.get('tokens_out')} 的 AI 消息")


def _summary_before(saver: SqliteSaver, thread_id: str, target_id: str, last_id: str | None) -> dict | None:
    """那次调用当时的摘要缓存：最新的、已含它之前最后一条消息但还没有它本身的检查点里的 summary。"""
    for item in saver.list(_config(thread_id)):  # 新的在前
        ids = {m.id for m in _messages(item)}
        if target_id not in ids and (last_id is None or last_id in ids):
            return item.checkpoint["channel_values"].get("summary")
    return None


def _chat_history(root: Path, novel_id: str, row: dict, notes: list[str]) -> list[BaseMessage]:
    """聊天调用当时交给模型的整段消息（不含系统提示）：按现在的压缩逻辑重建。"""
    thread_id = f"{novel_id}:chat:{row['session']}"
    with open_saver(root, novel_id) as saver:
        messages = _messages(saver.get_tuple(_config(thread_id)))
        at = _target_index(messages, row)
        earlier = messages[:at]
        cache = _summary_before(saver, thread_id, messages[at].id, earlier[-1].id if earlier else None)
    wanted = []

    def summarize(text: str) -> str:
        # 只为重建、不为总结：真要总结说明按现在的逻辑这次会压缩，当时未必
        wanted.append(len(text))
        raise RuntimeError("重建不总结")

    sent, _ = compress.context_for(earlier, cache, summarize)
    notes.append("更早的历史按现在的压缩逻辑重建：改动前的记录如果查过技巧、或压缩过，会和当时不同")
    if cache:
        notes.append(f"当时已有摘要缓存（总结到消息 {cache.get('upto')}）")
    if wanted:
        notes.append(f"按现在的逻辑这次会触发压缩（要总结 {len(wanted[0])} 字）；重建时没有总结，只带了最近几轮")
    return sent


def _page_of(rows: list[dict], line: int) -> tuple[str, bool]:
    """这一行之前最近一条页面操作的请求体里的 (page_scope, new_card_page)。"""
    for row in reversed(rows[: line - 1]):
        if row.get("kind") != "action":
            continue
        try:
            body = json.loads(row.get("body") or "")
        except json.JSONDecodeError:
            continue
        if isinstance(body, dict) and body.get("page_scope"):
            return body["page_scope"], bool(body.get("new_card_page"))
    raise LookupError("这一行之前没有带 page_scope 的页面操作")


def rebuild_tools(svc: Service, novel_id: str, session_id: str, page_scope: str, new_card: bool) -> list[BaseTool]:
    """按现在的代码和副本里书现在的状态，重建作者在这个页面时聊天拿到的工具。"""
    page = Page(page_scope, new_card)
    deduce = chat_sessions.get(svc.root, novel_id, session_id)["deduce"]
    mode = svc.chat._mode(novel_id, page, deduce)
    return build_tools(svc.chat._tool_context(novel_id, page, mode))


def rebuild_call(root: Path, novel_id: str, trace_path: Path, line: int) -> Call:
    """轨迹第 line 行（从 1 数）那次模型调用发出去的系统提示、消息和工具。"""
    rows = read_trace(trace_path)
    if not 1 <= line <= len(rows):
        raise LookupError(f"轨迹只有 {len(rows)} 行，没有第 {line} 行")
    row = rows[line - 1]
    if row.get("kind") != "model":
        raise LookupError(f"第 {line} 行是 {row.get('kind')!r}，不是模型调用（kind == 'model'）")
    if row.get("role") not in CHAT_ROLES:
        new = [_TYPES.get(m["type"], HumanMessage)(m["text"]) for m in row.get("input", [])]
        return Call(line, row, row.get("system", ""), [], new, notes=["非聊天调用：系统提示和消息都取自轨迹这一行"])
    notes: list[str] = []
    sent = _chat_history(root, novel_id, row, notes)
    count = len(row.get("input", []))
    if not 0 < count <= len(sent):
        raise LookupError(f"轨迹里这次新加了 {count} 条消息，重建出的消息只有 {len(sent)} 条，对不上")
    call = Call(line, row, row.get("system", ""), sent[:-count], sent[-count:], notes=notes)
    try:
        scope, new_card = _page_of(rows, line)
        call.tools = rebuild_tools(make_service(root), novel_id, row["session"], scope, new_card)
        call.notes.append(
            f"工具说明按现在的代码、副本里书现在的状态重建（页面 {scope}{'，新故事卡页' if new_card else ''}）"
        )
    except Exception as exc:  # noqa: BLE001  重建失败只记一行原因，全文照打
        call.notes.append(f"工具说明没重建成：{type(exc).__name__}: {exc}")
    return call


# ---- 打印 ----


def kind_of(message: BaseMessage) -> str:
    if isinstance(message, HumanMessage):
        return "人"
    if isinstance(message, ToolMessage):
        return f"工具 {message.name}"
    if isinstance(message, AIMessage):
        return "AI 调工具 " + "、".join(c["name"] for c in message.tool_calls) if message.tool_calls else "AI 文字"
    return message.type


def render(message: BaseMessage) -> str:
    """一条消息里发给模型的文字：正文，AI 的工具调用另起一行写参数。思考签名是加密串，不打。"""
    lines = [message.text]
    for c in getattr(message, "tool_calls", None) or []:
        lines.append(f"[调用工具 {c['name']}] {json.dumps(c['args'], ensure_ascii=False)}")
    return "\n".join(line for line in lines if line)


def tool_specs(tools: list[BaseTool]) -> list[dict]:
    """和 ChatGoogleGenerativeAI.bind_tools 同一个转换：每个工具的名字、说明、参数 JSON schema。"""
    return [convert_to_openai_tool(t)["function"] for t in tools]


def block(name: str, text: str) -> str:
    return f"=== {name}（{len(text):,} 字）===\n{text}"


def print_call(call: Call) -> None:
    row = call.row
    print(
        f"# 轨迹第 {call.line} 行：块名 {row.get('block')}，角色 {row.get('role')}，型号 {row.get('model')}，"
        f"输入 {row.get('tokens_in')}，输出 {row.get('tokens_out')}"
    )
    for note in call.notes:
        print(f"- {note}")
    print()
    print(block("系统提示", call.system))
    for title, group in (("历史", call.history), ("新消息", call.new)):
        for i, m in enumerate(group, 1):
            print()
            print(block(f"{title} {i}/{len(group)}：{kind_of(m)}", render(m)))
    if call.tools is not None:
        specs = tool_specs(call.tools)
        print()
        print(
            block(
                f"工具说明：{len(specs)} 个（按现在的代码重建）",
                "\n".join(json.dumps(s, ensure_ascii=False) for s in specs),  # 一个工具一行，不缩进：字数接近实发
            )
        )


def _usage_row(usage: dict) -> tuple[int, int, int, int]:
    return (
        usage.get("input_tokens") or 0,
        (usage.get("input_token_details") or {}).get("cache_read") or 0,
        usage.get("output_tokens") or 0,
        (usage.get("output_token_details") or {}).get("reasoning") or 0,
    )


def rate(part: int, whole: int) -> str:
    return f"{part / whole:.0%}" if whole else "-"


def print_usage(root: Path, novel_id: str) -> None:
    print(f"（{USAGE_NOTE}）")
    with open_saver(root, novel_id) as saver:
        for thread_id in chat_threads(saver):
            print(f"\n## 对话 {thread_id}")
            print("| # | 输入 | 缓存命中 | 命中率 | 输出 | 思考 | 调工具 |")
            print("|---|---|---|---|---|---|---|")
            calls = [m for m in _messages(saver.get_tuple(_config(thread_id))) if getattr(m, "usage_metadata", None)]
            for n, m in enumerate(calls, 1):
                tin, cache, tout, think = _usage_row(m.usage_metadata)
                tools = "、".join(c["name"] for c in m.tool_calls) or "否"
                print(f"| {n} | {tin} | {cache} | {rate(cache, tin)} | {tout} | {think} | {tools} |")
    print("\n## 用量.jsonl 里带 tokens_cache 的记录")
    records = [r for r in state.read_usage(root, novel_id) if "tokens_cache" in r]
    if not records:
        print("无")
    for r in records:
        print(
            f"- {r.get('time')} {r.get('block')} {r.get('model')}：输入 {r.get('tokens_in')}，"
            f"缓存命中 {r.get('tokens_cache')}，输出 {r.get('tokens_out')}，思考 {r.get('tokens_think')}"
        )


def _model_of(root: Path, novel_id: str, session_id: str) -> str:
    """对话当时的型号：轨迹里最后一次聊天调用的 model；取不到用 .env 的 GOOGLE_MODEL。"""
    file = novels.novel_dir(root, novel_id) / TRACE_DIR / state.chat_trace_file(session_id)
    rows = read_trace(file) if file.exists() else []
    found = [r["model"] for r in rows if r.get("kind") == "model" and r.get("role") in CHAT_ROLES and r.get("model")]
    return found[-1] if found else load_settings().google_model


def signature_counts(messages: list[BaseMessage], model: str) -> dict[str, int]:
    """把历史交给库发请求前的那一步转换，数每条带 function_call 的 model 消息上（库只看第一个调用）签名的样子。"""
    from langchain_google_genai.chat_models import (
        DUMMY_THOUGHT_SIGNATURE,
        SKIP_THOUGHT_SIGNATURE_VALIDATOR,
        _parse_chat_history,
    )

    _, contents = _parse_chat_history(messages, model=model)
    counts = {"原样": 0, "占位": 0, "缺": 0}
    for content in contents:
        calls = [p for p in content.parts or [] if p.function_call] if content.role == "model" else []
        if not calls:
            continue
        sign = calls[0].thought_signature
        if not sign:
            counts["缺"] += 1
        elif sign in (SKIP_THOUGHT_SIGNATURE_VALIDATOR, DUMMY_THOUGHT_SIGNATURE):
            counts["占位"] += 1
        else:
            counts["原样"] += 1
    return counts


def print_signatures(root: Path, novel_id: str) -> None:
    print("占位只会出现在最后一句作者的话之后那一段（库只在那里补）；更早轮次缺签名只会算进「缺」。")
    total = {"原样": 0, "占位": 0, "缺": 0}
    with open_saver(root, novel_id) as saver:
        for thread_id in chat_threads(saver):
            model = _model_of(root, novel_id, thread_id.rsplit(":", 1)[-1])
            counts = signature_counts(_messages(saver.get_tuple(_config(thread_id))), model)
            total = {k: total[k] + counts[k] for k in total}
            print(
                f"- 对话 {thread_id}（传的型号 {model}）：原样 {counts['原样']}，占位 {counts['占位']}，缺 {counts['缺']}"
            )
    print(f"合计：原样 {total['原样']}，占位 {total['占位']}，缺 {total['缺']}")


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--usage", action="store_true", help="列每次聊天调用的缓存和思考")
    parser.add_argument("--signatures", action="store_true", help="数思考签名")
    parser.add_argument("book", type=Path, help="书目录（data/novels/<书id>）")
    parser.add_argument("trace", type=Path, nargs="?", help="轨迹文件")
    parser.add_argument("line", type=int, nargs="?", help="轨迹里的第几行（从 1 数）")
    args = parser.parse_args()
    root, novel_id = temp_copy(args.book)
    if args.usage:
        print_usage(root, novel_id)
    elif args.signatures:
        print_signatures(root, novel_id)
    elif args.trace is None or args.line is None:
        parser.error("打全文要给 <轨迹文件> <行号>")
    else:
        try:
            call = rebuild_call(root, novel_id, trace_in_copy(args.book, args.trace, root, novel_id), args.line)
        except LookupError as exc:
            sys.exit(str(exc))
        print_call(call)


if __name__ == "__main__":
    main()
