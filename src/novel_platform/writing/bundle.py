"""写章组件：这一章开写时要交给模型的分段。读库、算出各段原料，再交给 llm/context 的纯函数拼。
写章（write_chapter）和"看看写章组件"的接口都只调这里，所以界面看到的和模型收到的是同一份。
"""

from pathlib import Path

from langchain_core.language_models import BaseChatModel

from novel_platform.errors import NotFound
from novel_platform.llm import context
from novel_platform.skills import library
from novel_platform.skills.pick import choose_skills
from novel_platform.skills.switches import derived_switches, switched_skills
from novel_platform.storage import abilities, cardplan, docs, lines, novels, plan, refs, resources, seeds

TAIL_CHARS = 500  # 上一章末尾原文带多少字，让这一章接得上


def _with_states(root: Path, novel_id: str, person_id: str, text: str, chapter_id: str) -> str:
    """人物的设定后面接上他在这一章之前的各项状态（等级、身份……）：状态是人物的属性，不单列一段；重写前面的章时
    不带后面章才发生的状态。没有状态就原样。"""
    states = resources.current_states(root, novel_id, person_id, before_chapter=chapter_id)
    if not states:
        return text
    rows = [f"- {s['item']}：{s['value']}" + (f"（{s['label']}）" if s["label"] else "") for s in states]
    return "\n\n".join([text, "当前状态：\n" + "\n".join(rows)])


def _needed_settings(
    root: Path, novel_id: str, needs: list[str], categories: dict[str, str], chapter_id: str
) -> list[dict]:
    """这一章点名要的设定（设定或设定里的一项、派系、人物），按 needs 的顺序；已经被删掉的跳过（计划里会有警告）。人物带上这一章之前的状态。"""
    found = []
    for ref in needs:
        try:
            kind, obj_id, item = docs.parse_need(ref)
            _, entry = docs.find_object(root, novel_id, obj_id)
            if item is not None:  # 点到设定里的一项：只拼这一项，不把整份设定都带上
                content = next((i["text"] for i in docs.doc_items(entry["text"]) if i["name"] == item), None)
                if content is not None:
                    found.append({"name": item, "text": content})
                continue
            text = refs.read_ref(root, novel_id, ref, categories)
            if kind == docs.PERSON:
                text = _with_states(root, novel_id, obj_id, text, chapter_id)
            found.append({"name": entry["name"], "text": text})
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


def _summary_of(c: dict) -> dict:
    """前文里的一章：摘要为空（旧章、摘要生成失败）时退用正文开头，不临时调模型。
    c 若带 from_card（别的卡的章）就原样带上，让前文写明它不是本卡的章。"""
    return {
        "position": c["position"],
        "title": c["title"],
        "summary": c["summary"] or c["body"][: plan.CHAPTER_SUMMARY_MAX],
        **({"from_card": c["from_card"]} if "from_card" in c else {}),
    }


def _last_done_before_card(root: Path, novel_id: str, volume: str, card_id: str) -> dict | None:
    """同一卷里排在这张卡前面、已认可的卡中，最近一张有写完的章的卡的最后一个写完的章，
    加上 from_card {title, is_last}（卡标题、它是不是那张卡的最后一章）；没有是 None。
    不跨卷：卷首卡没有前文（规划取上一张卡终点才跨卷，两处有意不同）。上一张卡还没写或只写了一半，就取更前面的卡或它最后一个写完的章。"""
    for card in reversed(plan.approved_cards_before(root, novel_id, volume, card_id=card_id)):
        done = plan.read_card_chapters(root, novel_id, card["id"], statuses=(plan.DONE,), volume=volume)
        if done:
            total = len(
                plan.read_card_chapters(root, novel_id, card["id"], statuses=plan.CHAPTER_STATUSES, volume=volume)
            )
            last = done[-1]
            return {**last, "from_card": {"title": card["title"], "is_last": last["position"] == total}}
    return None


def _prior(root: Path, novel_id: str, volume: str, card_id: str, chapter_id: str) -> tuple[list[dict], str]:
    """这一章的前文：([{position, title, summary}], 上一章末尾原文)。本卡里在这一章之前有已写完的章就用它们；
    没有（每张卡的第一章）就只带上一张有写完章的卡的最后一章，不带更多历史。"""
    done = [
        c
        for c in plan.read_card_chapters(root, novel_id, card_id, before_id=chapter_id, volume=volume)
        if c["status"] == plan.DONE
    ]
    if not done and (last := _last_done_before_card(root, novel_id, volume, card_id)):
        done = [last]
    return [_summary_of(c) for c in done], done[-1]["body"][-TAIL_CHARS:] if done else ""


def _confirmed_card_ids(root: Path, novel_id: str, volume: str, card_id: str) -> list[str]:
    """本卷的卡序号只数已确认的卡：AI 新建、作者还没认可的建议卡不占号，否则它排在前面会让正式第 1 张卡被判成第 2 张。"""
    cards = plan.read_cards(root, novel_id, volume=volume)
    return [c["id"] for c in cards if c["pending"] != plan.PENDING_NEW or c["id"] == card_id]


def _skill_text(
    root: Path,
    novel_id: str,
    volume: str,
    card_id: str,
    chapter: dict,
    is_last: bool,
    chapter_lines: list[dict],
    model: BaseChatModel | None,
) -> tuple[str, dict, list[str]]:
    """ "写作技巧"一段的文本，{always, picked, switched} 三类条目的名字，和程序判断出的开关名（存进快照，已写的章也能看到当时用了哪些）。
    保底和模型挑的来自技巧库的"章"层，按开关加载的来自勾选的开关和程序按章的位置判断出的开关。"""
    genres = novels.get_meta(root, novel_id)["genres"]
    chapter_seeds = seeds.seeds_of_chapter(root, novel_id, chapter["id"])
    position = {
        "volume_no": plan.read_volume(root, novel_id, volume)["position"],
        "card_no": _confirmed_card_ids(root, novel_id, volume, card_id).index(card_id) + 1,
        "chapter_no": chapter["position"],
        "is_last": is_last,
        "genres": genres,
        # 章的伏笔在 seeds 里（这一章埋、这一章收）；收线只有章计划里写着
        "plants": bool(chapter_seeds["plant"]),
        "closes": bool(chapter_seeds["close"]),
        "closes_line": any(line.get("closes_line", False) for line in chapter_lines),
    }
    task_text = f"本章任务：{chapter['task']}\n章末情形：{chapter['end_state']}"
    always, picked = choose_skills(model, "chapter", task_text, block="写章", genres=genres)
    derived = derived_switches(position)
    switched = switched_skills(library.skills_dir(), chapter["switches"], derived)
    names = {
        "always": [s.name for s in always],
        "picked": [s.name for s in picked],
        "switched": [s.name for s in switched],
    }
    return library.render(always + picked + switched), names, derived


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
    model: BaseChatModel | None = None,
) -> dict:
    """{sections, withheld, is_last, skill_names, derived_switches}：sections 是写章组件的分段 [{key, title, text}]；withheld 是这一章"不发的东西"
    （不进 sections，存进快照给写完后的检查对照）；skill_names 和 derived_switches（程序判断出的开关名，前端画成灰标签）见 _skill_text；is_last 是这一章此刻是不是这张卡的最后一章，开写时算好、之后不再变。
    guide 是 plan_guide.json 里 chapter 目标。model 用来从技巧目录里挑条目；是 None（预览）就不调模型，只给保底和按开关加载的。"""
    card_plan = cardplan.read_plan(root, novel_id, card_id, volume=volume)
    chapter = next((c for c in card_plan["chapters"] if c["id"] == chapter_id), None)
    if chapter is None:
        raise NotFound("找不到这一章")
    is_last = card_plan["chapters"][-1]["id"] == chapter_id
    chapter_lines = plan.read_chapter(root, novel_id, chapter_id)["lines"]
    skill_text, skill_names, derived = _skill_text(
        root, novel_id, volume, card_id, chapter, is_last, chapter_lines, model
    )
    people = _person_shifts(root, novel_id, card_plan["shifts"])
    prior, tail = _prior(root, novel_id, volume, card_id, chapter_id)
    sections = context.chapter_bundle_sections(
        guide,
        chapter=chapter,
        card_body=plan.read_card(root, novel_id, card_id, volume=volume)["body"],
        is_last=is_last,
        endpoint=card_plan["endpoint"],
        settings=_needed_settings(root, novel_id, chapter["needs"], categories, chapter_id),
        prior=prior,
        tail=tail,
        here_shifts=[s for s in people if s["chapter_id"] == chapter_id],
        all_shifts=people,
        skill=skill_text,
        idea=idea,
        lines=lines.lines_before_chapter(root, novel_id, chapter_id, chapter_lines),
        resources=resources.chapter_resources(
            root, novel_id, cardplan.planned_resources_of(root, novel_id, card_id, chapter_id, volume=volume)
        ),
        rules=abilities.get_abilities(root, novel_id)["rules"],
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
