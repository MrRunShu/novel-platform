"""AI 把一张故事卡拆成故事单元和章表（章、终点、涉及的线、人物状态变化、资源变化、新线候选）。

新建卡（planning/new_card，卡还没落库）和对已有卡重新规划（Service.plan_card_chapters）共用 request_plan：
拼输入、调模型、名字对成 id 都只在这里做一遍。plan_existing_card 再加上"有写好的章就拒绝"、落库和记一条改动记录。
"""

import logging
from collections import Counter
from collections.abc import Callable
from pathlib import Path

from langchain_core.language_models import BaseChatModel

from novel_platform.errors import InvalidInput
from novel_platform.llm import context
from novel_platform.llm.client import ask, load_prompt
from novel_platform.llm.parsing import parse_card_plan
from novel_platform.skills.retrieve import make_query, with_skills
from novel_platform.skills.switches import switch_names
from novel_platform.storage import cardplan, changes, docs, ledger, lines, novels, plan, refs, resources, seeds

logger = logging.getLogger(__name__)
ENGINE_DOC = "故事引擎"  # 开书流程里生成的设定名；节奏与张力的要求写在里面，规划给每章打张力分时整份给模型看
TASK_SPLIT_CARD = "为故事卡拆章"  # 检索文字开头的任务说明；固定成常量，测试按它断言
_RECORD_TEXT_SHOWN = 60  # 线库里每条记录的原文给规划看多少字


def _people_details(root: Path, novel_id: str, person_id: str) -> dict:
    """人物的当前状态、已确认的资源（带状态）、相关的线名：规划输入里"人物名单"的后三项。"""
    sheet = resources.read_person_sheet(root, novel_id, person_id)
    return {
        "states": [{"item": x["item"], "value": x["value"]} for x in sheet["states"]],
        "resources": [
            {"name": r["name"], "status": r["status"], **{k: r[k] for k in ("amount", "unit") if k in r}}
            for r in sheet["resources"]
            if r["state"] == ""
        ],
        "lines": [x["name"] for x in sheet["lines"]],
    }


def _setting_entries(entries: list[dict]) -> list[dict]:
    """规划名单里的设定部分：派系各一项（说明取介绍，不含人物小节）；ITEMIZED 里的设定每项一条，ref 带项名；其余设定整份一条。
    项名和派系名冲突时派系优先（名单按名字找，两个同名会让校验指错），丢掉的项记日志。"""
    factions = {d["name"] for d in entries if d["kind"] == docs.FACTION}
    out = []
    for d in entries:
        ref = refs.make_ref(d["kind"], d["id"])
        if d["kind"] == docs.FACTION:
            out.append({"label": d["name"], "ref": ref, "text": docs.split_doc(d["text"])[0]})
        elif d["name"] in docs.ITEMIZED:
            for item in docs.doc_items(d["text"]):
                if item["name"] in factions:
                    logger.warning("设定「%s」里的项「%s」和派系重名，名单里只留派系", d["name"], item["name"])
                    continue
                out.append({"label": item["name"], "ref": f"{ref}#{item['name']}", "text": item["text"]})
        else:
            out.append({"label": d["name"], "ref": ref, "text": d["text"]})
    return out


def roster(root: Path, novel_id: str, categories: dict[str, str]) -> dict:
    """规划要对照的名单：{"settings": [{label, ref, text}], "people": [{label, ref, text, states, resources, lines}]}。
    设定的拆法见 _setting_entries；人物只在派系内不重名，所以全书里重名的人物 label 写成"名字（派系名）"，只在重名时。"""
    entries = docs.list_docs(root, novel_id, categories)
    settings = _setting_entries(entries)
    members = [(p, f["name"]) for f in entries if f["kind"] == docs.FACTION for p in f["people"]]
    counts = Counter(p["name"] for p, _ in members)
    people = [
        {
            "label": p["name"] if counts[p["name"]] == 1 else f"{p['name']}（{faction}）",
            "ref": refs.make_ref(docs.PERSON, p["id"]),
            "text": p["body"],
            **_people_details(root, novel_id, p["id"]),
        }
        for p, faction in members
    ]
    return {"settings": settings, "people": people}


def _record_place(rec: dict) -> str:
    if not rec["vol_no"]:
        return "（没记位置）"  # 手动加的、没挂在卡和章上的记录
    place = f"第 {rec['vol_no']} 卷第 {rec['card_no']} 张卡"
    place += f"第 {rec['chap_no']} 章" if rec["chap_no"] else ""  # 挂卡不挂章的记录章号是 0
    place += "（章已删）" if rec["chapter_gone"] else ""
    return place + (f"，原文位置 {rec['start']}–{rec['end']}" if rec["start"] is not None else "")


def line_library(root: Path, novel_id: str, *, for_update: bool = False) -> tuple[list[dict], dict[str, str]]:
    """(规划输入里的"线库里的线", {已确认的线名: id})。输入只含已确认且没完的线和它们已确认的记录；
    名单（校验用）含全部已确认的线。待确认的线、记录一概不进。
    每条线另带 is_main、is_long、is_reference、main_impact、planned_clash、people_note、absent_chapters、absent_notice（见 context._library_lines）。
    参照线的节点按真实发生的时间排，规划看整条（records 是它全部已确认的记录）。
    for_update 是写完后更新用的：参照线不写进正文，不会在正文里推进，所以名单和线库里都不放它（模型看不到它的名字，也就记不到它上面）。"""
    return _library_of(root, novel_id, lines.list_lines(root, novel_id), for_update=for_update)


def _library_of(
    root: Path,
    novel_id: str,
    all_lines: list[dict],
    *,
    for_update: bool = False,
    before: tuple[int, int, int] | None = None,
) -> tuple[list[dict], dict[str, str]]:
    """line_library 的本体：线列表（lines.list_lines 的结果）由调用方给，要同时用线列表做别的事时只查一次。
    before 给了就只留位置在它之前的记录（没记位置的照留）。"""
    confirmed = [line for line in all_lines if line["state"] == "" and not (for_update and line["is_reference"])]
    library = []
    for line in confirmed:
        if not line["open"]:
            continue
        records = [
            {
                "id": r["id"],
                "marks": lines.node_note(r),
                "where": _record_place(r),
                "text": r["text"][:_RECORD_TEXT_SHOWN],
            }
            for r in lines.read_line(root, novel_id, line["id"])["records"]
            if r["state"] == ""
            and (not before or not r["vol_no"] or lines.precedes((r["vol_no"], r["card_no"], r["chap_no"]), before))
        ]
        library.append(
            {
                "name": line["name"],
                "role": line["role"],
                "records": records,
                **{
                    k: line[k]
                    for k in (
                        "is_main",
                        "is_long",
                        "is_reference",
                        "main_impact",
                        "planned_clash",
                        "people_note",
                        "absent_chapters",
                        "absent_notice",
                    )
                },
            }
        )
    return library, {line["name"]: line["id"] for line in confirmed}


def main_line_name(all_lines: list[dict]) -> str:
    """全书已确认的主线的名字，没有是空串（已收的主线也算：全书只有一条主线）。all_lines 是 lines.list_lines 的结果。"""
    return next((x["name"] for x in all_lines if x["state"] == "" and x["is_main"]), "")


STORY_MAX = 120  # 没写章的卡，计划里的故事介绍最多这么多字，按句子边界截
STORY_ACTUAL_MAX = 300  # 写了章的卡，各章摘要合起来的上限；平分给每章，免得前几章把后面的章挤掉


def card_story(root: Path, novel_id: str, volume: str, card: dict) -> str:
    """一张卡给规划、并入检查看的概要：写完的章有摘要就让每章各占一份预算（按句子边界截）、按章序拼成实际概要，
    没写章的卡用计划里的故事介绍。"""
    summaries = plan.done_summaries(root, novel_id, card["id"], volume=volume)
    if not summaries:
        return context.clip_sentences(card["story"] or card["preview"], STORY_MAX)
    budget = STORY_ACTUAL_MAX // len(summaries)
    parts = [context.clip_sentences(s, budget) for s in summaries]
    return "".join(p if p[-1] in "。！？!?…" else p + "。" for p in parts if p)


def earlier_context(root: Path, novel_id: str, volume: str, *, card_id: str | None = None, slot: str = "") -> dict:
    """规划这张卡时它前面的内容：{prev_end, earlier_cards}。前面的卡是同卷里排在它前面的、已认可的卡，概要见 card_story；
    prev_end 是其中最近一张的终点，同卷没有就取前面各卷里最后一张已认可的卡的终点，都没有是空串。
    卡还没落库（新建卡）时不给 card_id，给它要放的位置 slot。earlier_cards 是 [{title, story, endpoint}]。"""
    before = plan.approved_cards_before(root, novel_id, volume, card_id=card_id, slot=slot)
    earlier = [
        {
            "title": c["title"],
            "story": card_story(root, novel_id, volume, c),
            "endpoint": c["endpoint"],
        }
        for c in before
    ]
    if before:
        prev_end = before[-1]["endpoint"]
    else:
        last = plan.last_approved_card_before_volume(root, novel_id, volume)
        prev_end = last["endpoint"] if last else ""
    return {"prev_end": prev_end, "earlier_cards": earlier}


_EXISTING_SECTION = "【有现有章表时】"  # plan_chapters.md 里这一段只在重新规划（有现有章表）时给模型


def _system_prompt(chapter_count: int | None, *, with_existing: bool = False) -> str:
    """规划的系统提示词：prompts/plan_chapters.md 原文，只把 {{占位符}} 换成值。
    没有现有章表时去掉"有现有章表时"那一段，给模型的就和加这一段之前完全一样。"""
    values = {
        "min_chapters": plan.MIN_CHAPTERS,
        "max_chapters": plan.MAX_CHAPTERS,
        "chapter_count": chapter_count or "（本次没有指定）",
    }
    text = load_prompt("plan_chapters")
    if not with_existing:
        text = text.partition("\n" + _EXISTING_SECTION)[0].rstrip("\n") + "\n"
    for key, value in values.items():
        text = text.replace("{{" + key + "}}", str(value))
    return text


def _existing_view(
    chapter: dict,
    labels: dict[str, str],
    line_names: dict[str, str],
    people: dict[str, str],
    knowings: list[dict] | None = None,
) -> dict:
    """现有的一章 -> 给模型看的样子：设定、人物 ref 换成名字（库里已经没有的跳过），线换成线名；
    人物状态变化、资源变化各写成一句话（chapter 的 shifts、resources 见 plan_existing_card；people 是 {人物 id: 名字}）；
    knowings 是账本里这章登记的 [{fact, who}]，账本没启用是 None。"""
    return {
        "position": chapter["position"],
        "by_author": chapter["source"] == plan.AUTHOR_SOURCE,
        "task": chapter["task"],
        "end_state": chapter["end_state"],
        "needs": [labels[n] for n in chapter["needs"] if n in labels],
        "withheld": [w["name"] for w in chapter["withheld"]],
        "switches": chapter["switches"],
        "tension": chapter["tension"],
        "lines": [line_names[x["line_id"]] for x in chapter["lines"] if x["line_id"] in line_names],
        "shifts": [
            f"{people[x['person_id']]}：{x['before']}→{x['after']}"
            for x in chapter["shifts"]
            if x["person_id"] in people
        ],
        "resources": [f"{x['person']}{x['kind']}{x['resource']}" for x in chapter["resources"]],
        "knowings": knowings or [],
    }


def _ledger_material(
    root: Path, novel_id: str, all_lines: list[dict], replaced_ids: set[str] = frozenset()
) -> dict | None:
    """规划输入里"信息账本"一段的材料 {facts, reference: [{line, nodes}]}；书里没有参照线（账本没启用）是 None。
    all_lines 是 lines.list_lines 的结果。replaced_ids 是这次规划会被换掉的待写章：它们名下的条目不列，
    否则模型照"已登记的不要重复写"就不再写，章一换条目就随章级联删掉了（它们的谁知道改由现有章表那一行带给模型）。"""
    if not ledger.enabled(root, novel_id):
        return None
    reference = [
        {
            "line": line["name"],
            "nodes": [
                r["text"][:_RECORD_TEXT_SHOWN]
                for r in lines.read_line(root, novel_id, line["id"])["records"]
                if r["state"] == ""
            ],
        }
        for line in all_lines
        if line["state"] == "" and line["is_reference"]
    ]
    return {**ledger.list_ledger(root, novel_id, exclude_chapter_ids=replaced_ids), "reference": reference}


def request_plan(
    root: Path,
    novel_id: str,
    volume: str,
    categories: dict[str, str],
    model: BaseChatModel,
    *,
    card_body: str,
    card_id: str | None = None,
    idea: str = "",
    prev_end: str = "",
    earlier_cards: list = (),
    chapter_count: int | None = None,
    direction: str = "",
    opinion: str = "",
    existing: list[dict] = (),
    on_retry: Callable[[int], None] | None = None,
    before_id: str | None = None,
) -> dict:
    """调一次规划模型，返回 parse_card_plan 的结果（名字已对成 id；不合格当格式错误重问，最多再问 2 次），
    另带 planned_inputs（这次规划看到的输入指纹，交给 replace_plan 存）。不写盘。
    卡纲上看得到的就是输入：card_id 给了（已有的卡）就连卡上的想法、对应的人物、挂的线、已回答的问题一起带上；
    idea 是调用方另有的（新建卡时作者在聊天里说的原话），有就代替卡上的。
    prev_end、earlier_cards 由调用方用 earlier_context 算。direction 是作者选定的方向（"标题：说明"），和 idea 分开传；opinion 是作者对这次规划的意见（原话，不经改写，不存进卡）。
    existing 是重新规划时这张卡现有的待写章（plan.read_card_chapters 的结果，每章再加 source、shifts、resources，见 plan_existing_card）：给了就让模型看到它们，由模型决定沿用、改写还是重排
    （结果里的章见 parse_card_plan）；不给（新建卡）就和以前一样整体规划。on_retry 见 llm.client.ask。
    before_id 是新卡要插在它前面的卡：它和它之后的线记录、伏笔不给模型看。"""
    book = roster(root, novel_id, categories)
    all_lines = lines.list_lines(root, novel_id)
    before = lines.card_start(root, novel_id, before_id) if before_id else None
    library, confirmed = _library_of(root, novel_id, all_lines, before=before)
    main_line = main_line_name(all_lines)
    unclosed = seeds.unclosed_seeds(root, novel_id, before=before)
    ledger_material = _ledger_material(root, novel_id, all_lines, {c["id"] for c in existing})
    engine = docs.find_by_name(root, novel_id, ENGINE_DOC, categories)
    stored = plan.read_planning_inputs(root, novel_id, volume, card_id)
    names = {
        "设定": {e["label"]: e["ref"] for e in book["settings"]},
        "人物": {e["label"]: e["ref"] for e in book["people"]},
        "线": confirmed,
        "资源": {e["label"]: [r["name"] for r in e["resources"]] for e in book["people"]},
        "主线": main_line,
        "伏笔": {x["code"]: x["id"] for x in unclosed},
        "账本": ledger_material is not None,
    }
    by_id = {e["ref"].partition(":")[2]: e["label"] for e in book["people"]}
    line_names = {line_id: name for name, line_id in confirmed.items()}
    effective_idea = idea or stored["idea"]
    labels = {e["ref"]: e["label"] for e in [*book["settings"], *book["people"]]}
    text = context.plan_chapters_input(
        card_body=card_body,
        idea=effective_idea,
        answers=[{"question": q["q"], "answer": q["a"]} for q in stored["questions"] if q["a"].strip()],
        outline=plan.read_outline(root, novel_id, volume=volume),
        tone=stored["tone"],
        chosen_people=[by_id[p] for p in stored["people"] if p in by_id],
        settings=book["settings"],
        people=book["people"],
        library=library,
        to_advance=[line_names[line_id] for line_id in stored["attached_lines"] if line_id in line_names],
        prev_end=prev_end,
        earlier_cards=list(earlier_cards),
        chapter_count=chapter_count,
        direction=direction,
        opinion=opinion,
        rejected_lines=stored["rejected_lines"],
        existing_chapters=[
            _existing_view(c, labels, line_names, by_id, ledger.planned_for_chapter(root, novel_id, c["id"]))
            for c in existing
        ],
        switches=switch_names(),
        seeds=unclosed,
        main_line=main_line,
        engine_text=engine["text"] if engine else "",
        ledger=ledger_material,
    )
    query = make_query(
        TASK_SPLIT_CARD,
        genres=novels.get_meta(root, novel_id)["genres"],
        fields=[("这张卡", card_body), ("作者的想法", effective_idea), ("方向", direction), ("作者的意见", opinion)],
    )
    text = with_skills(text, query=query)
    result = ask(
        model,
        "plan_chapters",
        text,
        lambda reply: parse_card_plan(reply, names, {c["position"] for c in existing}),
        format_retries=2,
        block="故事卡",
        system=_system_prompt(chapter_count, with_existing=bool(existing)),
        on_retry=on_retry,
    )
    # 指纹只算存在卡上的输入（别处带进来的话不在卡上，算进去落库后就永远"对不上"）
    result["planned_inputs"] = plan.planning_fingerprint(
        body=card_body,
        idea=effective_idea,
        questions=stored["questions"],
        attached_lines=stored["attached_lines"],
        people=stored["people"],
    )
    return result


def questions_note(questions: list[str]) -> str:
    """规划时没法定的事不单独存：写进改动记录，聊天的"已改"行里作者看得到、可以直接回答。没有问题就是空串。"""
    if not questions:
        return ""
    return f"AI 规划时有 {len(questions)} 个问题没法定：" + "；".join(f"{n}. {q}" for n, q in enumerate(questions, 1))


def _plan_summary(chapters: list[dict], *, had_existing: bool) -> str:
    """建议卡的概述：没有现有章表是"AI 规划了 N 章"；有现有章表时说清哪几章保留、改写、新增（章号是新章表里的），一章都没沿用是整个重排。"""
    if not had_existing:
        return f"AI 规划了 {len(chapters)} 章"

    def numbers(pick) -> str:
        return "、".join(str(n) for n, c in enumerate(chapters, 1) if pick(c))

    kept = numbers(lambda c: "reuse" in c)
    if not kept:
        return f"重新排了 {len(chapters)} 章"
    parts = [f"保留第 {kept} 章"]
    if rewritten := numbers(lambda c: "replaces" in c):
        parts.append(f"改写了第 {rewritten} 章")
    if added := numbers(lambda c: "reuse" not in c and "replaces" not in c):
        parts.append(f"新增第 {added} 章")
    return "，".join(parts)


def plan_existing_card(
    root: Path,
    novel_id: str,
    volume: str,
    card_id: str,
    categories: dict[str, str],
    model: BaseChatModel,
    direction: str = "",
    opinion: str = "",
    on_retry: Callable[[int], None] | None = None,
) -> dict:
    """给一张已有的、没有写好或写到一半的章的卡规划（重新规划）章表并落库，返回 {chapters: 章数, summary: 一段给人看的话}。
    卡上只有待写章时旧的待写章、终点、转折点被换掉，规划前的样子存在卡的 snapshot 里，作者拒绝就还原（cardplan.replace_plan）；
    有写好或写到一半的章就拒绝：不盖掉作者的东西。调用方先查"这张卡不在写章"（Service.ensure_not_writing）。
    改动记录只记不进撤销仓库：反悔走建议卡的拒绝。"""
    card = plan.read_card(root, novel_id, card_id, volume=volume)
    sources = plan.chapter_sources(root, novel_id, card_id, volume=volume)
    card_plan = cardplan.read_plan(root, novel_id, card_id, volume=volume)
    existing = [
        {
            **c,
            "source": sources[c["id"]],
            "shifts": [s for s in card_plan["shifts"] if s["kind"] == cardplan.PERSON and s["chapter_id"] == c["id"]],
            "resources": [r for r in card_plan["planned_resources"] if r["chapter_id"] == c["id"]],
        }
        for c in plan.read_card_chapters(root, novel_id, card_id, statuses=plan.CHAPTER_STATUSES, volume=volume)
    ]
    if any(c["status"] != plan.PLANNED for c in existing):
        raise InvalidInput(cardplan.HAS_WRITTEN)  # 先于调模型：别白花一次调用
    result = request_plan(
        root,
        novel_id,
        volume,
        categories,
        model,
        card_body=card["body"],
        card_id=card_id,
        direction=direction,
        opinion=opinion,
        existing=existing,
        on_retry=on_retry,
        **earlier_context(root, novel_id, volume, card_id=card_id),
    )
    # 模型调用要几十秒，作者可能在期间改了章表；沿用、改写按位置号取章，落库时靠这份"位置号→章 id"核对没错位
    cardplan.replace_plan(
        root,
        novel_id,
        card_id,
        result,
        volume=volume,
        update_story=True,
        expected_chapters={c["position"]: c["id"] for c in existing},
    )
    summary = _plan_summary(result["chapters"], had_existing=bool(existing))
    if note := questions_note(result["questions"]):
        summary += "。" + note
    changes.append_log(root, novel_id, refs.card_ref(card_id), "ai", summary)
    return {"chapters": len(result["chapters"]), "summary": summary}
