"""把一张卡的章计划（cardplan.read_plan 的 {endpoint, chapters, shifts}）变成给人看的东西：警告和文字版。
纯函数，不读库：要查库才知道的事（需要的设定删没删）由 read_plan 先算好放在 chapters[].missing_needs 里。
"""

from novel_platform.storage import plan


def plan_warnings(card_plan: dict) -> list[str]:
    """后端能判断的计划问题；只提示，不拦着作者。"""
    chapters, warnings = card_plan["chapters"], []
    if not plan.MIN_CHAPTERS <= len(chapters) <= plan.MAX_CHAPTERS:
        warnings.append(f"现在有 {len(chapters)} 章，一张卡的章数应在 {plan.MIN_CHAPTERS}–{plan.MAX_CHAPTERS} 之间")
    if chapters and not chapters[-1]["end_state"]:
        warnings.append("最后一章还没有写章末情形")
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
