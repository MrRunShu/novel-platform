"""写章组件：这一章开写时要交给模型的分段。读库、算出各段原料，再交给 llm/context 的纯函数拼。
写章（write_chapter）和"看看写章组件"的接口都只调这里，所以界面看到的和模型收到的是同一份。
"""

from pathlib import Path

from novel_platform.errors import NotFound
from novel_platform.llm import context
from novel_platform.llm.client import load_prompt
from novel_platform.storage import cardplan, docs, plan, refs

TAIL_CHARS = 500  # 上一章末尾原文带多少字，让这一章接得上


def _needed_settings(root: Path, novel_id: str, needs: list[str], categories: dict[str, str]) -> list[dict]:
    """这一章点名要的设定（设定、派系、人物），按 needs 的顺序；已经被删掉的跳过（计划里会有警告）。"""
    found = []
    for ref in needs:
        try:
            _, entry = docs.find_object(root, novel_id, refs.parse_ref(ref).parts[0])
            found.append({"name": entry["name"], "text": refs.read_ref(root, novel_id, ref, categories)})
        except NotFound:
            continue
    return found


def _person_shifts(root: Path, novel_id: str, shifts: list[dict]) -> list[dict]:
    """人物状态变化 -> [{chapter_id, name, before, after}]；人物已被删的变化不要（没有名字没法说清是谁）。"""
    out = []
    for s in shifts:
        if s["kind"] != cardplan.PERSON or s["person_id"] is None:
            continue
        try:
            name = docs.get_person(root, novel_id, s["person_id"])["name"]
        except NotFound:
            continue
        out.append({"chapter_id": s["chapter_id"], "name": name, "before": s["before"], "after": s["after"]})
    return out


def _prior(root: Path, novel_id: str, volume: str, card_id: str, chapter_id: str) -> tuple[list[dict], str]:
    """本卡里在这一章之前、已写完的章：([{position, title, summary}], 上一章末尾原文)。
    摘要为空（旧章、摘要生成失败）时退用正文开头，不临时调模型。"""
    done = [
        c
        for c in plan.read_card_chapters(root, novel_id, card_id, before_id=chapter_id, volume=volume)
        if c["status"] == plan.DONE
    ]
    prior = [
        {
            "position": c["position"],
            "title": c["title"],
            "summary": c["summary"] or c["body"][: plan.CHAPTER_SUMMARY_MAX],
        }
        for c in done
    ]
    return prior, done[-1]["body"][-TAIL_CHARS:] if done else ""


def assemble_bundle(
    root: Path,
    novel_id: str,
    volume: str,
    card_id: str,
    chapter_id: str,
    *,
    guide: dict,
    categories: dict[str, str],
    idea: str = "",
) -> dict:
    """{sections, withheld, is_last}：sections 是写章组件的分段 [{key, title, text}]；withheld 是这一章"不发的东西"
    （不进 sections，存进快照给写完后的检查对照）；is_last 是这一章此刻是不是这张卡的最后一章，开写时算好、之后不再变。
    guide 是 plan_guide.json 里 chapter 目标。"""
    card_plan = cardplan.read_plan(root, novel_id, card_id, volume=volume)
    chapter = next((c for c in card_plan["chapters"] if c["id"] == chapter_id), None)
    if chapter is None:
        raise NotFound("找不到这一章")
    is_last = card_plan["chapters"][-1]["id"] == chapter_id
    people = _person_shifts(root, novel_id, card_plan["shifts"])
    prior, tail = _prior(root, novel_id, volume, card_id, chapter_id)
    sections = context.chapter_bundle_sections(
        guide,
        chapter=chapter,
        card_body=plan.read_card(root, novel_id, card_id, volume=volume)["body"],
        is_last=is_last,
        endpoint=card_plan["endpoint"],
        settings=_needed_settings(root, novel_id, chapter["needs"], categories),
        prior=prior,
        tail=tail,
        here_shifts=[s for s in people if s["chapter_id"] == chapter_id],
        all_shifts=people,
        skill=load_prompt("writing_skill"),
        idea=idea,
    )
    return {"sections": sections, "withheld": chapter["withheld"], "is_last": is_last}


def plan_end(bundle: dict) -> str:
    """这张卡该写到哪（终点和人物状态结果）的文字，给最后一章写完后的检查用；不是最后一章就是空串。"""
    return "\n\n".join(
        f"{s['title']}：\n{s['text']}" for s in bundle["sections"] if s["key"] in ("endpoint", "outcomes")
    )
