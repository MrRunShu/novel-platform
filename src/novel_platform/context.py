"""把故事状态（storage.snapshot 的结果）整理成给模型的文本。纯函数：不碰数据库，不调模型。"""

from typing import Optional

_EMPTY = "（未填写）"


def confirmed_facts(snap: dict) -> list[dict]:
    # 不按章号过滤：用户手动加的背景事实可以挂在任意章号，过滤会让它们悄悄失效。
    return [f for f in snap["facts"] if f["confirmed"]]


def writer_input(
    snap: dict,
    chapter_no: int,
    instruction: str = "",
    previous_tail: str = "",
    previous_draft: Optional[dict] = None,
    feedback: str = "",
) -> str:
    """写章的输入：书名 + 设定 + 主要人物 + 已确认事实 + 上一章结尾 + 写作任务；
    重写时再追加用户不满意的上一版草稿和作者的修改意见。

    只放"已确认"的事实：未确认的是 Agent 自己提的候选，错的一旦进上下文会被后面的章节当真。
    MVP 只有前 100 章，全塞进提示词最简单；检索等放不下时再做。
    """
    lines = [
        f"# 作品：{snap['title']}",
        "",
        "## 设定",
        snap["setting"].strip() or _EMPTY,
        "",
        "## 主要人物",
        snap["characters"].strip() or _EMPTY,
        "",
        "## 已确立的剧情事实（必须遵守，不得矛盾）",
    ]
    lines += [f"- [第{f['chapter_no']}章] {f['text']}" for f in confirmed_facts(snap)] or ["（暂无）"]
    if previous_tail:
        lines += ["", "## 上一章结尾（用于衔接）", previous_tail]
    lines += ["", "## 写作任务", f"请写第 {chapter_no} 章。"]
    if instruction.strip():
        lines.append(f"作者的额外要求：{instruction.strip()}")
    if previous_draft:
        lines += ["", "## 上一版草稿", f"标题：{previous_draft['title']}", "", previous_draft["body"]]
        lines += ["", "## 作者的修改意见", feedback.strip()]
    return "\n".join(lines)


def check_input(facts: list[dict], chapter_body: str) -> str:
    listing = "\n".join(f"[{f['id']}] {f['text']}" for f in facts)
    return f"## 事实清单\n{listing}\n\n## 待审章节\n{chapter_body}"
