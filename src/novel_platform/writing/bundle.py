"""写章组件：这一章开写时要交给模型的分段。读库、算出各段原料，再交给 llm/context 的纯函数拼。
写章（write_chapter）和"看看写章组件"的接口都只调这里，所以界面看到的和模型收到的是同一份。
"""

from pathlib import Path

from novel_platform.llm import context
from novel_platform.skills import library, retrieve
from novel_platform.skills.switches import derived_switches
from novel_platform.storage import chapterstore, novels, route, seeds, setting_view, timeline


def _previous(root: Path, novel_id: str, card_id: str, chapter_id: str) -> dict | None:
    """故事里排在这一章前面、最近写完的一章：先找这张卡里的，没有就往前找别的卡的（按故事的先后，不管在不在卷里）。"""

    def last_done(card: str, before_id: str | None = None) -> dict | None:
        chapters = chapterstore.read_card_chapters(root, novel_id, card, before_id=before_id)
        return next((c for c in reversed(chapters) if c["status"] == chapterstore.DONE), None)

    if found := last_done(card_id, chapter_id):
        return found
    earlier = reversed(timeline.approved_cards_before(root, novel_id, card_id))
    return next((found for card in earlier if (found := last_done(card["id"]))), None)


def _skills(root: Path, novel_id: str, chapter: dict, is_last: bool) -> tuple[list[library.Skill], list[str]]:
    """(搜到的技巧, 程序判断出的开关名)：检索文字是章纲、停在哪、开关名和题材。"""
    tags = novels.get_meta(root, novel_id)["tags"]
    derived = derived_switches(
        book_chapter_no=timeline.chapter_place(root, novel_id, chapter["id"]).chapter_no,
        is_first=chapter["position"] == 1,
        is_last=is_last,
        tags=tags,
        seeds=seeds.seeds_of_chapter(root, novel_id, chapter["id"]),
    )
    fields = [("这章有什么戏", "、".join(derived)), ("章纲", chapter["story"]), ("停在", chapter["end_state"])]
    return retrieve.find(retrieve.make_query("写章", tags=tags, fields=fields)), derived


def assemble_bundle(root: Path, novel_id: str, card_id: str, chapter_id: str, *, guide: dict, idea: str = "") -> dict:
    """{sections, withheld, is_last, skill_names, derived_switches}：sections 是写章组件的分段 [{key, title, text}]；
    withheld 是到这一章还不该露面的设定 [{ref, name}]（不进 sections，存进快照给写完后的检查对照）；
    skill_names 是用到的技巧标题；is_last 是这一章此刻是不是这张卡的最后一章，开写时算好、之后不再变。
    guide 是 plan_guide.json 里 chapter 目标。"""
    chapter = chapterstore.read_card_chapter(root, novel_id, card_id, chapter_id)
    if not chapter["story_synced"]:  # 作者改过那段话、还没重对：旧的停在哪不作数
        chapter = {**chapter, "end_state": ""}
    with novels.session(root, novel_id) as s:
        found = route.read(s, card_id)
        needs = found.needs(chapter_id)
        settings = setting_view.read(s, setting_view.WRITE, timeline.before_chapter(chapter_id), needs).text(needs)
    is_last = found.chapters[-1]["id"] == chapter_id
    skills, derived = _skills(root, novel_id, chapter, is_last)
    sections = context.chapter_bundle_sections(
        guide,
        chapter=chapter,
        settings=settings,
        previous=_previous(root, novel_id, card_id, chapter_id),
        skill=library.render(skills),
        idea=idea,
    )
    return {
        "sections": sections,
        "withheld": [{"ref": ref, "name": found.name(ref)} for ref in found.withheld(chapter_id)],
        "is_last": is_last,
        "skill_names": [x.name for x in skills],
        "derived_switches": derived,
    }


def plan_end(bundle: dict) -> str:
    """这一章计划停在哪，给写完后的检查用；说不准就是空串。"""
    return next((s["text"] for s in bundle["sections"] if s["key"] == "end_state"), "")
