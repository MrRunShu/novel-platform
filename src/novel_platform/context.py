"""把书名和设定文件整理成给模型的文本。纯函数：不读文件，不调模型。"""

from typing import Optional

_EMPTY = "（未填写）"


def writer_input(
    title: str,
    docs: dict,
    chapter_no: int,
    instruction: str = "",
    previous_tail: str = "",
    previous_draft: Optional[dict] = None,
    feedback: str = "",
) -> str:
    """写章的输入：书名 + 各份设定 + 上一章结尾 + 写作任务；

    重写时再追加用户不满意的上一版草稿和作者的修改意见。

    MVP 只有前 100 章，全塞进提示词最简单；检索等放不下时再做。
    """
    lines = [f"# 作品：{title}"]
    for name, text in docs.items():
        lines += ["", f"## {name}", text.strip() or _EMPTY]
    if previous_tail:
        lines += ["", "## 上一章结尾（用于衔接）", previous_tail]
    lines += ["", "## 写作任务", f"请写第 {chapter_no} 章。"]
    if instruction.strip():
        lines.append(f"作者的额外要求：{instruction.strip()}")
    if previous_draft:
        lines += ["", "## 上一版草稿", f"标题：{previous_draft['title']}", "", previous_draft["body"]]
        lines += ["", "## 作者的修改意见", feedback.strip()]
    return "\n".join(lines)
