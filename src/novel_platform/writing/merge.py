"""并入正文：作者在一张写完的故事卡上点「并入正文」，先查一遍（check_card），作者看过再并（merge_card）。
检查只提示、不拦：程序查待确认的东西和每章写完时留下的检测结果，再让 AI 对照已并入正文的卡和人物现状找冲突；
AI 检查失败只写一句，其余照常，作者仍能并入。并入只是把卡的状态设成已并入（plan.merge_card），正文一变就自动退回。
"""

from typing import TYPE_CHECKING

from novel_platform.errors import NovelPlatformError
from novel_platform.llm import context
from novel_platform.llm.client import ask
from novel_platform.llm.parsing import parse_merge_check
from novel_platform.planning import plan_card
from novel_platform.storage import cardplan, changes, docs, novels, plan, refs

if TYPE_CHECKING:
    from novel_platform.service import Service

_BLOCK = "并入正文"


def _program_hints(root, novel_id: str, volume: str, card_id: str, chapters: list[dict]) -> list[dict]:
    """程序能查的几样，按 pending、update_failed、end、withheld 的顺序。"""
    counts = cardplan.pending_proposals(root, novel_id, card_id, volume=volume)
    hints = []
    if counts["records"] or counts["resources"]:
        hints.append(
            {
                "kind": "pending",
                "text": f"还有 {counts['records']} 条线记录、{counts['resources']} 条资源变化等你确认，并入后它们仍然等你确认",
            }
        )
    for c in chapters:
        if c["update_error"]:
            hints.append({"kind": "update_failed", "text": f"第 {c['position']} 章写完后更新失败"})
    for c in chapters:
        if (c["check"] or {}).get("reached") is False:
            hints.append({"kind": "end", "text": f"第 {c['position']} 章可能没写到计划的章末"})
    for c in chapters:
        hits = (c["check"] or {}).get("withheld_hits") or []
        if hits:
            names = "、".join(h["name"] for h in hits)
            hints.append({"kind": "withheld", "text": f"第 {c['position']} 章可能写出了不该交代的：{names}"})
    return hints


def _merged_before(root, novel_id: str, volume: str, card_id: str) -> list[dict]:
    """本卷和上一卷里已并入正文的卡（不含这张），按卷、卡的顺序：[{volume: 第几卷, title, story}]。
    只取这两卷，免得书越长输入越长；概要用规划同一种裁剪（plan_card.card_story）。"""
    volumes = plan.list_volumes(root, novel_id)
    here = next(v["position"] for v in volumes if v["id"] == volume)
    out = []
    for v in volumes:
        if v["position"] not in (here - 1, here):
            continue
        for card in plan.read_cards(root, novel_id, volume=v["id"]):
            if card["status"] == plan.MERGED and card["id"] != card_id:
                out.append(
                    {
                        "volume": v["position"],
                        "title": card["title"],
                        "story": plan_card.card_story(root, novel_id, v["id"], card),
                    }
                )
    return out


def _conflicts(service: "Service", novel_id: str, volume: str, card: dict, chapters: list[dict]) -> list[dict]:
    root = service.root
    position_of = {c["id"]: c["position"] for c in chapters}
    records = [
        {**r, "chapter": position_of.get(r["chapter_id"])}
        for r in cardplan.card_records(root, novel_id, card["id"], volume=volume)
    ]
    people = set(card["people"])
    roster = plan_card.roster(root, novel_id, service.categories)["people"]
    text = context.merge_check_input(
        story=card["story"],
        chapters=chapters,
        records=records,
        earlier=_merged_before(root, novel_id, volume, card["id"]),
        people=[p for p in roster if p["ref"] in {refs.make_ref(docs.PERSON, x) for x in people}],
    )
    model = service.model_for(novel_id, f"并入检查_{card['title'][:10]}")
    known = {c["position"] for c in chapters}
    return ask(
        model, "merge_check", text, lambda reply: parse_merge_check(reply, known), format_retries=1, block=_BLOCK
    )


def check_card(service: "Service", novel_id: str, volume: str, card_id: str) -> dict:
    """并入前的检查：{"hints": [{kind, text}], "ai_error": str}。卡还有没写完的章直接报错（plan.check_mergeable）。
    hints 顺序：pending、update_failed、end、withheld、conflict（AI 找到的）。AI 调用失败不抛，ai_error 写一句原因。"""
    root = service.root
    with novels.session(root, novel_id) as s:
        plan.check_mergeable(s, plan.card_row(s, card_id, volume))
    card = plan.read_card(root, novel_id, card_id, volume=volume)
    chapters = plan.read_card_chapters(root, novel_id, card_id, volume=volume)
    hints = _program_hints(root, novel_id, volume, card_id, chapters)
    ai_error = ""
    try:
        found = _conflicts(service, novel_id, volume, card, chapters)
    except NovelPlatformError as exc:
        ai_error = f"AI 冲突检查没做成：{exc}，其余检查照常"
    else:
        hints += [
            {
                "kind": "conflict",
                "text": f"第 {x['chapter']} 章和「{x['against']}」对不上：{x['problem'].rstrip('。')}。"
                + (f"建议：{x['advice']}" if x["advice"] else ""),
            }
            for x in found
        ]
    return {"hints": hints, "ai_error": ai_error}


def merge_card(service: "Service", novel_id: str, volume: str, card_id: str) -> None:
    """作者看过检查后确认并入：设状态、记一条改动。"""
    plan.merge_card(service.root, novel_id, card_id, volume=volume)
    changes.append_log(service.root, novel_id, refs.card_ref(card_id), "user", "并入正文")
