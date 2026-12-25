"""写章组件：这一章开写时要交给模型的分段。读库、算出各段原料，再交给 llm/context 的纯函数拼。
写章（write_chapter）和"看看写章组件"的接口都只调这里，所以界面看到的和模型收到的是同一份。
"""

from pathlib import Path

from novel_platform.errors import NotFound
from novel_platform.llm import context
from novel_platform.skills import library, retrieve
from novel_platform.skills.switches import derived_switches
from novel_platform.storage import (
    cardplan,
    cardstore,
    chapterstore,
    lines,
    novels,
    seeds,
    setting_view,
    timeline,
)

TAIL_CHARS = 500  # 上一章末尾原文带多少字，让这一章接得上


def _summary_of(c: dict) -> dict:
    """前文里的一章：摘要为空（旧章、摘要生成失败）时退用正文开头，不临时调模型。
    c 若带 from_card（别的卡的章）就原样带上，让前文写明它不是本卡的章。"""
    return {
        "position": c["position"],
        "title": c["title"],
        "summary": c["summary"] or c["body"][: chapterstore.CHAPTER_SUMMARY_MAX],
        **({"from_card": c["from_card"]} if "from_card" in c else {}),
    }


def _last_done_before_card(root: Path, novel_id: str, card_id: str) -> dict | None:
    """全书里排在这张卡前面、已认可的卡中（按故事的先后，不管在不在卷里），最近一张有写完的章的卡的最后一个写完的章，
    加上 from_card {title, is_last}（卡标题、它是不是那张卡的最后一章）；没有是 None。
    上一张卡还没写或只写了一半，就取更前面的卡或它最后一个写完的章。"""
    for card in reversed(timeline.approved_cards_before(root, novel_id, card_id)):
        done = chapterstore.read_card_chapters(root, novel_id, card["id"], statuses=(chapterstore.DONE,))
        if done:
            total = len(
                chapterstore.read_card_chapters(root, novel_id, card["id"], statuses=chapterstore.CHAPTER_STATUSES)
            )
            last = done[-1]
            return {**last, "from_card": {"title": card["title"], "is_last": last["position"] == total}}
    return None


def _prior(root: Path, novel_id: str, card_id: str, chapter_id: str) -> tuple[list[dict], str]:
    """这一章的前文：([{position, title, summary}], 上一章末尾原文)。本卡里在这一章之前有已写完的章就用它们；
    没有（每张卡的第一章）就只带上一张有写完章的卡的最后一章，不带更多历史。"""
    done = [
        c
        for c in chapterstore.read_card_chapters(root, novel_id, card_id, before_id=chapter_id)
        if c["status"] == chapterstore.DONE
    ]
    if not done and (last := _last_done_before_card(root, novel_id, card_id)):
        done = [last]
    return [_summary_of(c) for c in done], done[-1]["body"][-TAIL_CHARS:] if done else ""


def _skill_text(
    root: Path,
    novel_id: str,
    card_id: str,
    chapter: dict,
    is_last: bool,
    chapter_lines: list[dict],
) -> tuple[str, list[str], list[str]]:
    """ "写作技巧"一段的文本、用到的技巧标题，和程序判断出的开关名（都存进快照，已写的章也能看到当时用了哪些）。
    检索文字是本章任务、章末情形、勾选的和程序判断出的开关名、题材：开关名直接交给检索去决定用哪些技巧。"""
    tags = novels.get_meta(root, novel_id)["tags"]
    chapter_seeds = seeds.seeds_of_chapter(root, novel_id, chapter["id"])
    position = {
        "book_chapter_no": timeline.chapter_place(root, novel_id, chapter["id"]).chapter_no,
        "chapter_no": chapter["position"],
        "is_last": is_last,
        "tags": tags,
        # 章的伏笔在 seeds 里（这一章埋、这一章收）；收线只有章计划里写着
        "plants": bool(chapter_seeds["plant"]),
        "closes": bool(chapter_seeds["close"]),
        "closes_line": any(line["closes_line"] for line in chapter_lines),
    }
    derived = derived_switches(position)
    query = retrieve.make_query(
        "写章",
        tags=tags,
        fields=[
            ("本章任务", chapter["task"]),
            ("章末情形", chapter["end_state"]),
            ("这章有什么戏", "、".join([*chapter["switches"], *derived])),
        ],
    )
    found = retrieve.find(query)
    return library.render(found), [s.name for s in found], derived


def assemble_bundle(
    root: Path,
    novel_id: str,
    card_id: str,
    chapter_id: str,
    *,
    guide: dict,
    idea: str = "",
) -> dict:
    """{sections, withheld, is_last, skill_names, derived_switches}：sections 是写章组件的分段 [{key, title, text}]；withheld 是这一章"不发的东西"
    （不进 sections，存进快照给写完后的检查对照）；skill_names（技巧标题列表）和 derived_switches（程序判断出的开关名，前端画成灰标签）见 _skill_text；is_last 是这一章此刻是不是这张卡的最后一章，开写时算好、之后不再变。
    guide 是 plan_guide.json 里 chapter 目标。"""
    card_plan = cardplan.read_plan(root, novel_id, card_id)
    chapter = next((c for c in card_plan["chapters"] if c["id"] == chapter_id), None)
    if chapter is None:
        raise NotFound("找不到这一章")
    is_last = card_plan["chapters"][-1]["id"] == chapter_id
    chapter_lines = chapterstore.read_chapter(root, novel_id, chapter_id)["lines"]
    skill_text, skill_names, derived = _skill_text(root, novel_id, card_id, chapter, is_last, chapter_lines)
    with novels.session(root, novel_id) as s:
        view = setting_view.read(s, setting_view.WRITE, timeline.before_chapter(chapter_id), chapter["needs"])
    prior, tail = _prior(root, novel_id, card_id, chapter_id)
    sections = context.chapter_bundle_sections(
        guide,
        chapter=chapter,
        card_body=cardstore.read_card(root, novel_id, card_id)["body"],
        is_last=is_last,
        endpoint=card_plan["endpoint"],
        settings=view.text(chapter["needs"]),
        roster=[x for x in view.roster() if x["ref"] not in chapter["needs"]],
        prior=prior,
        tail=tail,
        skill=skill_text,
        idea=idea,
        lines=lines.lines_before_chapter(root, novel_id, chapter_id, chapter_lines),
    )
    return {
        "sections": sections,
        "withheld": chapter["withheld"],
        "is_last": is_last,
        "skill_names": skill_names,
        "derived_switches": derived,
    }


def plan_end(bundle: dict) -> str:
    """这一章计划停在哪（章末情形，最后一章就是卡的终点），给写完后的检查用；没写计划章末就是空串。"""
    return next((s["text"] for s in bundle["sections"] if s["key"] == "end_state"), "")
