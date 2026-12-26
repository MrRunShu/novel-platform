"""三个花钱实验脚本（run_thinking / run_cache / run_compare）共用的部分：建真实模型、读一次回复的用量和思考、
打出一次请求有哪些块、写结果文件。不单独运行。"""

import argparse
import json
import os
import tempfile
from pathlib import Path

import dump_call
from fake_keys import MemoryKeys
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.tools import BaseTool
from pydantic import SecretStr

from novel_platform.config import load_settings
from novel_platform.llm.models import Models, Task
from novel_platform.storage.app_settings import SettingsStore

REPO = Path(__file__).resolve().parents[2]
# T5、T6 默认用的请求：12-08 测试书第 4 次聊天调用
DEFAULT_BOOK = REPO / "data" / "novels" / "52cd3770b7854d2f958acb9f289daeca"
DEFAULT_TRACE = DEFAULT_BOOK / "轨迹" / "cdi97mii8l96.jsonl"
DEFAULT_LINE = 21


def real_models(cls=Models) -> Models:
    """只给花钱的实验用：密钥取环境变量（或 .env）里的 GOOGLE_API_KEY，模型用 Google 那家的第一个。
    设置和密钥都是临时的，不碰用户在软件里存的那一份。"""
    load_settings()  # 顺带读进 .env
    key = os.environ.get("GOOGLE_API_KEY")
    if not key:
        raise SystemExit("真跑要设环境变量 GOOGLE_API_KEY")
    store = SettingsStore(Path(tempfile.mkdtemp(prefix="prompt_check_set_")) / "s.json", MemoryKeys())
    store.connect("google", SecretStr(key))
    return cls(store)


def real_model(**update):
    """实验用的模型，再改几个字段（如 reasoning_effort、include_thoughts）。
    只支持 Gemini：思考档位、思考摘要、缓存命中这几样是 Gemini 的。"""
    model = real_models().get(Task.CHAT)
    return model.model_copy(update=update)


def thinking_text(message: AIMessage) -> str:
    """回复里的思考摘要（include_thoughts=True 时库放进 content 的 type == "thinking" 块）。"""
    content = message.content if isinstance(message.content, list) else []
    return "\n\n".join(b.get("thinking", "") for b in content if isinstance(b, dict) and b.get("type") == "thinking")


def outcome(message: AIMessage) -> dict:
    """一次回复的用量、思考摘要、文字和工具调用。缓存数是输入数的一部分，思考数是输出数的一部分。"""
    usage = message.usage_metadata or {}
    return {
        "tokens_in": usage.get("input_tokens", 0),
        "tokens_cache": (usage.get("input_token_details") or {}).get("cache_read", 0),
        "tokens_out": usage.get("output_tokens", 0),
        "tokens_think": (usage.get("output_token_details") or {}).get("reasoning", 0),
        "thinking": thinking_text(message),
        "reply": message.text,
        "tool_calls": [{"name": c["name"], "args": c["args"]} for c in message.tool_calls],
    }


def request_blocks(messages: list[BaseMessage], tools: list[BaseTool] | None) -> list[tuple[str, int]]:
    """一次请求按块的 (块名, 字数)：系统提示、每条消息、工具说明。"""
    rows = [
        (f"{i}：{'系统提示' if m.type == 'system' else dump_call.kind_of(m)}", len(dump_call.render(m)))
        for i, m in enumerate(messages)
    ]
    if tools:
        specs = dump_call.tool_specs(tools)
        names = "、".join(s["name"] for s in specs)
        rows.append((f"工具说明：{len(specs)} 个（{names}）", len(json.dumps(specs, ensure_ascii=False))))
    return rows


def print_request(title: str, messages: list[BaseMessage], tools: list[BaseTool] | None) -> None:
    print(f"## {title}")
    for name, size in request_blocks(messages, tools):
        print(f"- {name}：{size:,} 字")


def add_call_args(parser: argparse.ArgumentParser) -> None:
    """拿哪一次真实请求做实验：默认 12-08 测试书第 4 次聊天调用。"""
    parser.add_argument("--book", type=Path, default=DEFAULT_BOOK)
    parser.add_argument("--trace", type=Path, default=DEFAULT_TRACE)
    parser.add_argument("--line", type=int, default=DEFAULT_LINE)


def load_call(args) -> tuple[Path, str, "dump_call.Call"]:
    """复制书、重建那次请求；工具没重建成就退出（实验要绑同样的工具）。"""
    root, novel_id = dump_call.temp_copy(args.book)
    call = dump_call.rebuild_call(
        root, novel_id, dump_call.trace_in_copy(args.book, args.trace, root, novel_id), args.line
    )
    if call.tools is None:
        raise SystemExit("工具说明没重建成：" + "；".join(call.notes))
    return root, novel_id, call


def out_dir(args) -> Path:
    if args.out is None:
        raise SystemExit("真跑要给 --out <文件夹>")
    args.out.mkdir(parents=True, exist_ok=True)
    return args.out


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
