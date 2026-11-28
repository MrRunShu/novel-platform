"""卷纲落笔后把"关键故事卡"一节的点子放成建议卡：问答流程写卷纲和"采纳 AI 的卷纲建议"共用这一处。"""

from pathlib import Path

from novel_platform.storage import changes, plan, refs


def place_idea_cards(root: Path, novel_id: str, volume: str, outline: str, source: str = "ai") -> list[str]:
    """把卷纲"关键故事卡"一节的点子各放成一张建议卡（pending=new）：卡纲只有名字和一两句话，
    不拆章、不调规划，作者采纳时才规划（Service.accept）。这一卷已经有卡就不放，免得重复；返回新卡的 id。"""
    ideas = plan.outline_idea_cards(outline)
    if not ideas or plan.read_cards(root, novel_id, volume=volume):
        return []
    made = []
    for idea in ideas:
        card = plan.add_card(
            root,
            novel_id,
            plan.new_card_id(root, novel_id),
            idea["position"],
            plan.idea_card_body(idea["title"], idea["idea"]),
            source=source,
            pending=plan.PENDING_NEW,
            volume=volume,
        )
        made.append(card["id"])
    changes.append_log(root, novel_id, refs.outline_ref(volume), "ai", f"AI 放了 {len(made)} 张故事卡点子")
    return made
