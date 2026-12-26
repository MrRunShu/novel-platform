"""事后看开书各步、规划、起草、写章每次用了哪些技巧。只读：只读这本书 会话/、轨迹/ 下的文件，不写任何东西，不联网。

用法（在仓库根目录跑）：
  python tests/prompt_check/show_skills.py [--novel <书id>] [--data <数据目录，默认 data/novels>]

它们没有单独的检索记录，但每次模型调用的完整输入都记着，输入里「写作技巧」那一节的小标题就是这次给了模型的技巧。
"""

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import this_copy

this_copy.check()

_SKILL_HEADS = ("## 可用的写作技巧", "## 要照做的写作技巧", "## 写作技巧")
_TITLE = re.compile(r"^### (.+)$", re.M)


def skills_in(model_input) -> list[str]:
    """一次模型调用的完整输入（消息列表 [{text}]）里，「写作技巧」那一节给了哪些技巧（小标题）；没有这一节是空表。"""
    if not isinstance(model_input, list):
        return []
    text = "\n".join(m["text"] for m in model_input if isinstance(m, dict) and isinstance(m.get("text"), str))
    starts = [text.find(head + "\n") for head in _SKILL_HEADS if head + "\n" in text]
    if not starts:
        return []
    section = text[min(starts) :]
    end = re.search(r"^## ", section[3:], re.M)  # 下一个二级标题就是这一节的结尾（技巧自己的标题是三级以下）
    section = section[: end.start() + 3] if end else section
    return _TITLE.findall(section)


def render_tasks(lines: list[str]) -> str:
    """一个会话文件或轨迹文件里每次模型调用：时间、块、提示词名、给了哪些技巧。没带技巧的调用不列。"""
    rows = []
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    texts = {r["sha256"]: r["text"] for r in rows if (r.get("type") or r.get("kind")) == "blob"}
    out = []
    for row in rows:
        if (row.get("type") or row.get("kind")) != "request":
            continue
        sent = [json.loads(texts[d]) for d in row.get("messages", []) if d in texts]
        if found := skills_in([{"text": m["content"]} for m in sent if isinstance(m.get("content"), str)]):
            out.append(f"{str(row.get('time', ''))[11:19]} {row.get('block', '')}（{row.get('role', '')}）")
            out += [f"  {n}. {name}" for n, name in enumerate(found, 1)]
    return "\n".join(out)


def _books(data: Path, novel: str) -> list[Path]:
    return [data / novel] if novel else sorted(p for p in data.glob("*") if p.is_dir())


def task_files(data: Path, novel: str = "") -> list[Path]:
    """各本书里记着模型调用的文件：单独的活（轨迹/）和会话文件（聊天里的起草、规划调用也是模型调用）。"""
    return sorted(
        f
        for book in _books(data, novel)
        for folder in ("轨迹", "会话")
        for f in (book / folder).rglob("*.jsonl")
        if f.name != "页面操作.jsonl"
    )


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--novel", default="", help="书 id；不给就在所有书里找")
    parser.add_argument("--data", type=Path, default=Path("data/novels"), help="数据目录")
    args = parser.parse_args()
    for path in task_files(args.data, args.novel):
        if shown := render_tasks(path.read_text(encoding="utf-8", errors="replace").splitlines()):
            print(f"== {path} ==\n{shown}")


if __name__ == "__main__":
    main()
