"""T5 思考档位：同一份真实聊天请求，分别用思考档位 minimal / medium / high、开思考摘要，各调一次真实模型（花钱，约 3 次）。

用法（在仓库根目录跑）：
  python tests/prompt_check/run_thinking.py --out <文件夹>     真跑，结果写 思考档位.md 和 思考档位.jsonl
  python tests/prompt_check/run_thinking.py --dry-run          只打出要发什么（块名和字数），不发
默认请求是 12-08 测试书轨迹第 21 行（第 4 次聊天调用），由 dump_call.py 从书的副本重建；--book/--trace/--line 可换。
"""

import argparse
import sys
from pathlib import Path

import experiment
from experiment import outcome, real_model

LEVELS = ("minimal", "medium", "high")


def report(rows: list[dict]) -> str:
    lines = ["# T5 思考档位", "", "缓存数是输入数的一部分，思考数是输出数的一部分，不要相加。", ""]
    lines += ["| 档位 | 输入 | 缓存命中 | 输出 | 思考 |", "|---|---|---|---|---|"]
    lines += [
        f"| {r['level']} | {r.get('tokens_in', '-')} | {r.get('tokens_cache', '-')} | {r.get('tokens_out', '-')} "
        f"| {r.get('tokens_think', '-')} |"
        for r in rows
    ]
    for r in rows:
        lines += ["", f"## {r['level']}", ""]
        if "error" in r:
            lines += [f"出错：{r['error']}"]
            continue
        lines += ["### 思考摘要", "", r["thinking"] or "（无）", "", "### 回复文字", "", r["reply"] or "（无）"]
        calls = [f"- {c['name']} {c['args']}" for c in r["tool_calls"]] or ["（无）"]
        lines += ["", "### 工具调用", "", *calls]
    return "\n".join(lines) + "\n"


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    experiment.add_call_args(parser)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--dry-run", action="store_true", help="只打出要发什么，不发")
    args = parser.parse_args()
    _, _, call = experiment.load_call(args)
    messages = call.messages()
    if args.dry_run:
        experiment.print_request(f"每个档位都发这一份（轨迹第 {call.line} 行）", messages, call.tools)
        for level in LEVELS:
            config = real_model(reasoning_effort=level, include_thoughts=True)._prepare_params(stop=None)
            print(f"- 档位 {level}：{config.thinking_config}")
        print(f"不发请求。真跑会调 {len(LEVELS)} 次。")
        return
    folder = experiment.out_dir(args)
    rows = []
    for level in LEVELS:
        model = real_model(reasoning_effort=level, include_thoughts=True).bind_tools(call.tools)
        try:
            rows.append({"level": level, **outcome(model.invoke(messages))})
        except Exception as exc:  # noqa: BLE001  花钱的调用一次失败也记下来，其余几次照跑
            rows.append({"level": level, "error": repr(exc)})
        print(f"{level}：{ {k: v for k, v in rows[-1].items() if k.startswith('tokens') or k == 'error'} }")
    (folder / "思考档位.md").write_text(report(rows), encoding="utf-8")
    experiment.write_jsonl(folder / "思考档位.jsonl", rows)
    print(f"结果在 {folder}")


if __name__ == "__main__":
    main()
