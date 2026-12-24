"""并入正文：作者在一张写完的故事卡上点「并入正文」，先查一遍（check_card），作者看过再并（merge_card）。
检查只提示、不拦：程序查待确认的东西和每章写完时留下的检测结果；审核开关开着时，再让 AI 通读正文给一张清单
（prompts/review.md），张力分和章表计划的对照由程序算。结果不落库，点一次查一次。
AI 审核失败只写一句，其余照常，作者仍能并入。并入只是把卡的状态设成已并入（plan.merge_card），正文一变就自动退回。
"""

from typing import TYPE_CHECKING

from novel_platform.errors import NovelPlatformError
from novel_platform.llm import context
from novel_platform.llm.client import ask
from novel_platform.llm.parsing import parse_review
from novel_platform.planning import plan_card
from novel_platform.skills.retrieve import make_query, with_skills
from novel_platform.storage import cardplan, changes, docs, novels, plan, refs, seeds

if TYPE_CHECKING:
    from novel_platform.service import Service

_BLOCK = "并入正文"
_TASK = "审核一张故事卡的正文"  # 检索技巧文字开头的任务说明
_KINDS = {"冲突": "conflict", "缺前提": "premise", "像伏笔": "foreshadow", "读者视角": "reader", "可以更精彩": "better"}
_TENSION_GAP = 2  # 读出来的张力分和计划差这么多才提示
_SEED_KINDS = ("premise", "foreshadow")  # 只有这两类能记成伏笔
_CARD_KINDS = ("premise", "better")  # 只有这两类能补故事卡


def _entry(kind: str, text: str, chapter: dict | None = None, *, seed: str = "", card: dict | None = None) -> dict:
    """清单里的一条。chapter 是 read_card_chapters 的一项，不针对某一章的是 None。"""
    return {
        "kind": kind,
        "chapter": chapter["position"] if chapter else None,
        "chapter_id": chapter["id"] if chapter else None,
        "text": text,
        "seed": seed,
        "card": card,
    }


def _program_hints(root, novel_id: str, volume: str, card_id: str, chapters: list[dict]) -> list[dict]:
    """程序能查的几样，按 pending、update_failed、end、withheld 的顺序。"""
    counts = cardplan.pending_proposals(root, novel_id, card_id, volume=volume)
    hints = []
    if counts["records"] or counts["resources"]:
        hints.append(
            _entry(
                "pending",
                f"还有 {counts['records']} 条线记录、{counts['resources']} 条资源变化等你确认，并入后它们仍然等你确认",
            )
        )
    for c in chapters:
        if c["update_error"]:
            hints.append(_entry("update_failed", f"第 {c['position']} 章写完后更新失败", c))
    for c in chapters:
        if (c["check"] or {}).get("reached") is False:
            hints.append(_entry("end", f"第 {c['position']} 章可能没写到计划的章末", c))
    for c in chapters:
        hits = (c["check"] or {}).get("withheld_hits") or []
        if hits:
            names = "、".join(h["name"] for h in hits)
            hints.append(_entry("withheld", f"第 {c['position']} 章可能写出了不该交代的：{names}", c))
    return hints


def _merged_around(root, novel_id: str, volume: str, card_id: str) -> tuple[list[dict], list[dict]]:
    """本卷和上一卷里已并入正文的卡，按这张卡分成 (排在它之前的, 排在它之后的)，各按卷、卡的顺序：
    [{volume: 第几卷, title, story}]。卡可以不按顺序写，排在后面的已并入卡不是这张卡的前文。
    只取这两卷，免得书越长输入越长；概要用规划同一种裁剪（plan_card.card_story）。"""
    volumes = plan.list_volumes(root, novel_id)
    here = next(v["position"] for v in volumes if v["id"] == volume)
    before, after = [], []
    side = before
    for v in volumes:
        if v["position"] not in (here - 1, here):
            continue
        for card in plan.read_cards(root, novel_id, volume=v["id"]):
            if card["id"] == card_id:
                side = after
            elif card["status"] == plan.MERGED:
                side.append(
                    {
                        "volume": v["position"],
                        "title": card["title"],
                        "story": plan_card.card_story(root, novel_id, v["id"], card),
                    }
                )
    return before, after


def _sentence(text: str) -> str:
    return text.strip().rstrip("。") + "。"


def _finding_text(item: dict) -> str:
    """AI 的一条意见写成给作者看的一段话。"""
    head, parts = f"第 {item['chapter']} 章", [_sentence(item["problem"])]
    if item["against"] and item["category"] == "冲突":
        head += f"和「{item['against']}」对不上"
    elif item["against"]:
        parts.append(_sentence(f"对照：{item['against']}"))
    if item["skill"]:
        parts.append(_sentence(f"用到的技巧：{item['skill']}"))
    if item["advice"].strip():
        parts.append(f"建议：{item['advice'].strip()}")
    return f"{head}：{''.join(parts)}"


def _review(service: "Service", novel_id: str, volume: str, card: dict, chapters: list[dict]) -> list[dict]:
    """调一次审核模型，返回清单里由它得出的几条：各类意见，再加张力分和计划对不上的章。"""
    root = service.root
    by_position = {c["position"]: c for c in chapters}
    position_of = {c["id"]: c["position"] for c in chapters}
    records = [
        {**r, "chapter": position_of.get(r["chapter_id"])}
        for r in cardplan.card_records(root, novel_id, card["id"], volume=volume)
    ]
    by_chapter = seeds.seeds_of_card_chapters(root, novel_id, list(position_of))
    planned = [
        {"chapter": c["position"], "kind": kind, "what": seed["what"]}
        for c in chapters
        for key, kind in (("plant", "埋"), ("close", "收"))
        for seed in by_chapter[c["id"]][key]
    ]
    people = {refs.make_ref(docs.PERSON, x) for x in card["people"]}
    roster = plan_card.roster(root, novel_id, service.categories)["people"]
    earlier, later = _merged_around(root, novel_id, volume, card["id"])
    text = context.review_input(
        story=card["story"],
        chapters=chapters,
        records=records,
        planned=planned,
        unclosed=seeds.unclosed_seeds(root, novel_id),
        earlier=earlier,
        later=later,
        people=[p for p in roster if p["ref"] in people],
    )
    query = make_query(
        _TASK,
        genres=novels.get_meta(root, novel_id)["genres"],
        fields=[("这张卡", card["story"]), ("各章摘要", "".join(c["summary"] for c in chapters))],
    )
    found = ask(
        service.model_for(novel_id, f"并入审核_{card['title'][:10]}"),
        "review",
        with_skills(text, query=query),
        lambda reply: parse_review(reply, set(by_position)),
        format_retries=1,
        block=_BLOCK,
    )
    out = []
    for x in found["items"]:
        kind = _KINDS[x["category"]]
        seed = x["quote"].strip() if kind in _SEED_KINDS else ""
        new_card = x["card"] if kind in _CARD_KINDS else None
        out.append(_entry(kind, _finding_text(x), by_position[x["chapter"]], seed=seed, card=new_card))
    for chapter in chapters:
        planned_score, read_score = chapter["tension"], found["tension"].get(chapter["position"])
        if planned_score and read_score and abs(planned_score - read_score) >= _TENSION_GAP:
            note = f"第 {chapter['position']} 章张力和计划差得远：计划 {planned_score} 分，读下来是 {read_score} 分。"
            out.append(_entry("tension", note, chapter))
    return out


def check_card(service: "Service", novel_id: str, volume: str, card_id: str) -> dict:
    """并入前的检查：{"review_on", "items": [{kind, chapter, chapter_id, text, seed, card}], "ai_error": str}。
    卡还有没写完的章直接报错（plan.check_mergeable）。items 顺序：程序查的 pending、update_failed、end、withheld，
    再是 AI 的 conflict、premise、foreshadow、reader、better（按它给的顺序），最后 tension。
    审核开关关着时不调模型。AI 调用失败不抛，ai_error 写一句原因。"""
    root = service.root
    with novels.session(root, novel_id) as s:
        plan.check_mergeable(s, plan.card_row(s, card_id, volume))
    card = plan.read_card(root, novel_id, card_id, volume=volume)
    chapters = plan.read_card_chapters(root, novel_id, card_id, volume=volume)
    items = _program_hints(root, novel_id, volume, card_id, chapters)
    review_on = novels.get_review_on(root, novel_id)
    ai_error = ""
    if review_on:
        try:
            items += _review(service, novel_id, volume, card, chapters)
        except NovelPlatformError as exc:
            ai_error = f"AI 审核没做成：{exc}，其余检查照常"
    return {"review_on": review_on, "items": items, "ai_error": ai_error}


def merge_card(service: "Service", novel_id: str, volume: str, card_id: str) -> None:
    """作者看过检查后确认并入：设状态、记一条改动。"""
    plan.merge_card(service.root, novel_id, card_id, volume=volume)
    changes.append_log(service.root, novel_id, refs.card_ref(card_id), "user", "并入正文")
