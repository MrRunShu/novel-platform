"""事后看某个聊天对话里每一轮检索了哪些技巧、为什么。只读：只读这本书 轨迹/ 下的文件，不写任何东西，不联网。

用法（在仓库根目录跑）：
  python tests/prompt_check/show_skills.py <对话编号> [--novel <书id>] [--data <数据目录，默认 data/novels>]

不给 --novel 时，在数据目录下所有书的 轨迹/ 里找 <对话编号>.jsonl，找到几个就列几个。
按时间顺序打印：作者说的话（截到 80 字）、这一轮挑出的技巧（序号、标题、相似度）、拿去检索的文字（截到 200 字）。
旧记录没有 query、scores 时只打印标题；其余记录和读不懂的行都跳过。
"""

import argparse
import json
import sys
from pathlib import Path

SAID_CHARS, QUERY_SHOWN_CHARS = 80, 200


def _clip(text: str, limit: int) -> str:
    text = text.replace("\n", " ")
    return text if len(text) <= limit else f"{text[:limit]}…"


def _author_said(row: dict) -> str:
    """action 行的请求体里作者说的话；不是聊天请求（没有 text）就是空串。"""
    try:
        body = json.loads(row.get("body", ""))
    except (TypeError, ValueError):
        return ""
    text = body.get("text") if isinstance(body, dict) else None
    return text if isinstance(text, str) and text else ""


def _picked(row: dict) -> list[str]:
    names = row.get("names")
    names = names if isinstance(names, list) else []
    scores = row.get("scores")
    scores = scores if isinstance(scores, list) else []
    if not names:
        return ["这一轮没搜到技巧"]
    lines = ["技巧："]
    for n, name in enumerate(names, 1):
        score = scores[n - 1] if n <= len(scores) and isinstance(scores[n - 1], int | float) else None
        lines.append(f"  {n}. {name}" + (f"（{score:.3f}）" if score is not None else ""))
    query = row.get("query")
    if isinstance(query, str) and query:
        lines.append(f"检索文字：{_clip(query, QUERY_SHOWN_CHARS)}")
    return lines


def render(lines: list[str]) -> str:
    """把轨迹文件的各行（每行一个 JSON）整理成给人看的文字；坏行、不认识的行跳过。"""
    out = []
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if not isinstance(row, dict):
            continue
        if row.get("kind") == "action":
            if said := _author_said(row):
                out.append(f"作者说：{_clip(said, SAID_CHARS)}")
        elif row.get("kind") == "skills_picked":
            out += _picked(row)
    return "\n".join(out)


def find_files(data: Path, session: str, novel: str = "") -> list[Path]:
    """<对话编号>.jsonl 在哪些书的 轨迹/ 里。"""
    books = [data / novel] if novel else sorted(p for p in data.glob("*") if p.is_dir())
    return [book / "轨迹" / f"{session}.jsonl" for book in books if (book / "轨迹" / f"{session}.jsonl").is_file()]


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("session", help="对话编号")
    parser.add_argument("--novel", default="", help="书 id；不给就在所有书里找")
    parser.add_argument("--data", type=Path, default=Path("data/novels"), help="数据目录")
    args = parser.parse_args()
    files = find_files(args.data, args.session, args.novel)
    if not files:
        print(f"在 {args.data} 下没找到对话 {args.session} 的轨迹文件")
        return
    for path in files:
        print(f"== {path} ==")
        print(render(path.read_text(encoding="utf-8", errors="replace").splitlines()))


if __name__ == "__main__":
    main()
