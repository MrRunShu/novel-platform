"""T6 隐式缓存实际命中：同一份真实聊天请求连发 3 次；再把工具清单换成整卷页的、其余一字不变，连发 2 次（花钱，约 5 次）。
看每次的 cache_read：工具清单排在对话历史前面，换了它历史还命不命中（报告 4.6 第 6 条）。

用法（在仓库根目录跑）：
  python tests/prompt_check/run_cache.py --out <文件夹>     真跑，结果写 缓存命中.md 和 缓存命中.jsonl
  python tests/prompt_check/run_cache.py --dry-run          只打出要发什么（块名和字数），不发
默认请求同 run_thinking.py；模型见 experiment.real_models（思考档位、思考摘要都不改）。
"""

import argparse
import sys
from pathlib import Path

import builders
import dump_call
import experiment
from experiment import outcome, real_model

from novel_platform.errors import NotFound
from novel_platform.storage import shelf

SAME_TIMES, VOLUME_TIMES = 3, 2


def volume_scope(root: Path, novel_id: str) -> str:
    """副本里第一卷的整卷页范围；没有卷就在副本里建一卷。"""
    try:
        volume = builders.volume(root, novel_id)
    except NotFound:
        volume = shelf.create_volume(root, novel_id)
    return f"volume:{volume}"


def report(rows: list[dict]) -> str:
    lines = ["# T6 隐式缓存命中", "", "缓存数是输入数的一部分，思考数是输出数的一部分，不要相加。", ""]
    lines += ["| # | 工具清单 | 输入 | 缓存命中 | 命中率 | 输出 | 思考 |", "|---|---|---|---|---|---|---|"]
    for n, r in enumerate(rows, 1):
        if "error" in r:
            lines.append(f"| {n} | {r['tools']} | 出错：{r['error'][:200]} | | | | |")
            continue
        lines.append(
            f"| {n} | {r['tools']} | {r['tokens_in']} | {r['tokens_cache']} | "
            f"{dump_call.rate(r['tokens_cache'], r['tokens_in'])} | {r['tokens_out']} | {r['tokens_think']} |"
        )
    return "\n".join(lines) + "\n"


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    experiment.add_call_args(parser)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--dry-run", action="store_true", help="只打出要发什么，不发")
    args = parser.parse_args()
    root, novel_id, call = experiment.load_call(args)
    scope = volume_scope(root, novel_id)
    volume_tools = dump_call.rebuild_tools(dump_call.make_service(root), novel_id, call.row["session"], scope, False)
    plans = [("原页面", call.tools)] * SAME_TIMES + [(f"整卷页 {scope}", volume_tools)] * VOLUME_TIMES
    messages = call.messages()
    if args.dry_run:
        experiment.print_request(f"前 {SAME_TIMES} 次（轨迹第 {call.line} 行，原页面工具）", messages, call.tools)
        experiment.print_request(f"后 {VOLUME_TIMES} 次（消息不变，换成整卷页工具）", messages, volume_tools)
        print(f"不发请求。真跑会调 {len(plans)} 次。")
        return
    folder = experiment.out_dir(args)
    model = real_model()
    rows = []
    for label, tools in plans:
        try:
            rows.append({"tools": label, **outcome(model.bind_tools(tools).invoke(messages))})
        except Exception as exc:  # noqa: BLE001  花钱的调用一次失败也记下来，其余几次照跑
            rows.append({"tools": label, "error": repr(exc)})
        print(f"{label}：{ {k: v for k, v in rows[-1].items() if k.startswith('tokens') or k == 'error'} }")
    (folder / "缓存命中.md").write_text(report(rows), encoding="utf-8")
    experiment.write_jsonl(folder / "缓存命中.jsonl", rows)
    print(f"结果在 {folder}")


if __name__ == "__main__":
    main()
