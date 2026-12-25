"""把一张卡的章计划（cardplan.read_plan 的 {endpoint, chapters, shifts}）变成给人看的东西：警告和文字版。
纯函数，不读库：要查库才知道的事（需要的设定删没删）由 read_plan 先算好放在 chapters[].missing_needs 里。
"""

from novel_platform.storage import chapterstore, checks


def plan_warnings(card_plan: dict) -> list[str]:
    """后端能判断的计划问题；只提示，不拦着作者。"""
    chapters, warnings = card_plan["chapters"], []
    if not chapterstore.MIN_CHAPTERS <= len(chapters) <= chapterstore.MAX_CHAPTERS:
        warnings.append(
            f"现在有 {len(chapters)} 章，一张卡的章数应在 {chapterstore.MIN_CHAPTERS}–{chapterstore.MAX_CHAPTERS} 之间"
        )
    warnings += [
        f"转折点「{s['content'] or s['after'] or '未命名'}」没有对应的章"
        for s in card_plan["shifts"]
        if not s["chapter_id"]
    ]
    warnings += [f"第 {c['position']} 章需要的设定有的已经被删掉了" for c in chapters if c["missing_needs"]]
    return warnings


def render_sections(card_plan: dict) -> str:
    """文字版纲里的"章节安排""结束时的状态"两节，由章表自动生成、只读。没有章计划（旧卡）返回空串。"""
    chapters = card_plan["chapters"]
    if not chapters:
        return ""
    lines = [f"{c['position']}. {c['task'] or '（本章任务还没填）'}" for c in chapters]
    text = "## 章节安排\n" + "\n".join(lines)
    if card_plan["endpoint"]:
        text += "\n\n## 结束时的状态\n" + card_plan["endpoint"]
    return text


def editable_cells(card_plan: dict) -> dict[tuple[str, str], int]:
    """AI 能按批注改的格子 {(格子, 字段): 字数上限}，这是"哪些能改"的唯一定义：给模型看的输入和回复校验共用。
    格子写作 card / chapter:<章id> / shift:<变化id>。待写章和写到一半的章能改任务和章末，写完的章只能改实际结尾（摘要）；
    最后一章的章末就是卡的终点，所以不单列，改终点；转折点内容不能改，只有人物状态变化的前后能改。"""
    cells = {("card", "endpoint"): checks.TEXT_MAX}
    chapters = card_plan["chapters"]
    for i, c in enumerate(chapters):
        key = f"chapter:{c['id']}"
        if c["status"] == chapterstore.DONE:
            cells[(key, "summary")] = chapterstore.CHAPTER_SUMMARY_MAX
            continue
        cells[(key, "task")] = checks.TEXT_MAX
        if i < len(chapters) - 1:
            cells[(key, "end_state")] = checks.TEXT_MAX
    for sh in card_plan["shifts"]:
        if sh["kind"] == "person":
            cells[(f"shift:{sh['id']}", "before")] = checks.TEXT_MAX
            cells[(f"shift:{sh['id']}", "after")] = checks.TEXT_MAX
    return cells
