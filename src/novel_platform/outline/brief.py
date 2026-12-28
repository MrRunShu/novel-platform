"""开写前先给看：作者说的（写的、勾的、选的）补成完整的一段「这一章写什么」，他点了「开始写」才建章开写。

草稿的 body：
  lines      [{id, text, by: author | ai}]，直接连起来就是那段话
  weight     单独一行：着重写哪里、哪些一句带过；weight_by 同 by
  names      [{name, what, said 他原来的说法}] 头一次出现、书里没有的
  stop       这一章最后的画面
  ends_stage 写完这一章阶段就完了；goal 改过还没存的阶段目标，没改是空串
  split      装得太满时 {why, parts: [{lines: [id], about, weight, stop}]}，不满是 null
  changed    照意见重来的，动了哪几句 [{id, what: edit | add | drop, before, wish, after}]
另有几格不摆出去：points 是要画到路线图上的几件事（形状见 next_chapter 的 Idea，转折点的见 turning.settle），of 是哪一句说的是第几件事，
drafting.BACK 是退回上一步要的。

作者的原话少了没有，由 passage 逐字对；补他没说的只能另起一句，页面上标黄。
"""

from typing import TYPE_CHECKING, Annotated

from langchain_core.language_models import BaseChatModel
from pydantic import BeforeValidator, Field, StrictBool
from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform.errors import AgentOutputError, InvalidInput
from novel_platform.llm.context import joined, section
from novel_platform.llm.loose import Many, Number, tell
from novel_platform.llm.parsing import NonEmptyStr, Reply, read_loose
from novel_platform.outline import drafting, make, material, passage
from novel_platform.outline.drafting import Answer, opinions, read_answer
from novel_platform.outline.passage import AI, AUTHOR, Said
from novel_platform.storage import chapterstore, checks, drafts, novels
from novel_platform.storage import setting_fields as fields
from novel_platform.storage.mdsections import bare, original
from novel_platform.storage.models import Character, Entry
from novel_platform.userskills.offer import Offer

if TYPE_CHECKING:
    from novel_platform.service import Service

HIDDEN = {"points", "of"}
_TOLD = 60  # 留在对话里的那一行，最多抄这么多字


def _as_line(said):
    return {"句": said} if isinstance(said, str) else said


class _Line(Reply):
    text: NonEmptyStr = Field(alias="句")
    old: Number = Field(0, alias="原来")
    wish: str = Field("", alias="照")


class _Gone(Reply):
    old: Number = Field(alias="原来")
    wish: str = Field("", alias="照")


class _Name(Reply):
    name: fields.Name = Field(alias="名字")
    what: str = Field("", alias="是什么")
    said: str = Field("", alias="原来的说法")


class _Part(Reply):
    first: Number = Field(alias="从")
    last: Number = Field(alias="到")
    about: NonEmptyStr = Field(alias="写什么")
    weight: str = Field("", alias="详略")
    stop: str = Field("", alias="停在")


class _Full(Reply):
    why: NonEmptyStr = Field(alias="为什么")
    parts: Many[_Part] = Field(alias="分成")


class _Brief(Reply):
    lines: list[Annotated[_Line, BeforeValidator(_as_line)]] = Field(alias="这一章", min_length=1)
    gone: Many[_Gone] = Field([], alias="去掉")
    weight: str = Field("", alias="详略")
    stop: str = Field("", alias="停在")
    names: Many[_Name] = Field([], alias="名字")
    full: _Full | None = Field(None, alias="太满")


class _LineAnswer(Answer):
    id: str = ""
    text: fields.Text | None = None


class _NameAnswer(Answer):
    name: str
    to: fields.Name | None = None


def _no_name(said):
    return said | {"to": None} if isinstance(said, dict) and not str(said.get("to") or "").strip() else said


class _Answer(Answer):
    lines: list[_LineAnswer] | None = Field(None, title="留下的几句")
    weight: fields.Text | None = Field(None, title="哪里细写")
    stop: fields.Text | None = Field(None, title="停在哪")
    names: list[Annotated[_NameAnswer, BeforeValidator(_no_name)]] = Field([], title="名字")
    ends_stage: StrictBool | None = Field(None, title="写完这一章，阶段就完了")
    goal: fields.Sentence | None = Field(None, title="阶段目标")
    only_first: StrictBool = Field(False, title="只写第 1 份")


# ---- 补 ----


def draft(
    service: "Service",
    novel_id: str,
    card_id: str,
    wish: str = "",
    points: list[dict] | None = None,
    goal: str = "",
    ends_stage: bool | None = None,
    picked: dict | None = None,
    edits: dict | None = None,
) -> dict:
    """补成一段给他看，返回这件活。points 是他定下要写的几件事；picked 是他在上一步怎么写、怎么挑的，退回去时用。
    不给 points 就是照 wish 把摆着的那一份重来，edits 是他在上面改过还没提交的，形状同 settle 的 answer。"""
    with novels.session(service.root, novel_id) as s:
        stage = drafting.open_stage(s, card_id)
        old = drafts.of_card(s, card_id)
        old = old if points is None and old and old["kind"] == drafts.BRIEF else None
        if points is None and old is None:
            raise InvalidInput("先写这一章要写什么")
        outdated = material.outdated(s, old) if old else []
    his = _edited(old["body"], edits or {}) if old else None
    if his:
        his["lines"] = passage.one_by_one(his["lines"], his["of"])
    points = his["points"] if his else points
    goal = his["goal"] if his else goal
    ends_stage = his["ends_stage"] if his else ends_stage
    if ends_stage is None:
        ends_stage = any(x["ends_stage"] for x in points)
    wanted = _his_words(his) if his else [Said(x, n) for n, p in enumerate(points) for x in _words(p)]
    said = opinions(old["said"] if old else [], wish)

    def think(model: BaseChatModel, dropped: list[str], offer: Offer) -> dict:
        m = material.read(service.root, novel_id, card_id)
        with novels.session(service.root, novel_id) as s:
            uses = material.names_of(s, list(dict.fromkeys(ref for x in points for ref in x["uses"])))
            known = {
                x
                for model_ in (Character, Entry)
                for x in s.scalars(select(model_.name).where(model_.state != fields.REJECTED))
            }
        text = joined(
            m.text,
            section("阶段目标，作者刚改成", goal),
            section("作者写的", "\n".join(f"- {x.text}" for x in wanted)),
            section("这一章要用上的", "、".join(uses.values())),
            section("转折点选了以后会怎样", "\n".join(x["effect"] for x in points if x.get("turning") and x["effect"])),
            section("已经给作者看过的新名字", _names_text(his["names"] if his else _known_names(points))),
            _last_time(his) if his else "",
            section("作者去掉的，别再写回来", "\n".join(f"- {x}" for x in his["removed"]) if his else ""),
            section("上次写好以后改过的，照现在的写", "、".join(outdated)),
            section("作者的意见", "\n".join(f"- {x}" for x in said)),
        )

        def parse(reply: str, dropped: list[str] | None) -> dict:
            return _read(read_loose(_Brief, reply, "这一章写什么", dropped), wanted, his, wish, points, known, dropped)

        found = drafting.question(model, "chapter_brief", m, text, parse, dropped, offer)
        with novels.session(service.root, novel_id) as s:
            back = drafting.back_of(s, card_id, picked)
        more = {"ends_stage": ends_stage, "goal": goal, "points": points, drafting.BACK: back}
        return {**found, **more, material.MADE_FROM: m.marks}

    given = {"wish": wish, "goal": goal, "ends_stage": ends_stage, "picked": picked, "edits": edits}
    again = {"act": drafts.BRIEF, "given": given | {"points": None if his else points}}
    label = "补这一章写什么"
    return drafting.start(
        service, novel_id, card_id, drafts.BRIEF, label, think, said=said, stage_id=stage["id"], again=again
    )


def _words(point: dict) -> list[str]:
    """一件事里他写的、点过头的原话。"""
    told = [point["what"], point["choice"]] if point.get("turning") else [point["text"]]
    return [x for text in told for x in passage.sentences(text)]


def _his_words(his: dict) -> list[Said]:
    return [
        Said(text, his["of"].get(x["id"]), x["id"])
        for x in his["lines"]
        if x["by"] == AUTHOR
        for text in passage.sentences(x["text"])
    ]


def _known_names(points: list[dict]) -> list[dict]:
    """转折点那张卡上已经说清过的。"""
    return [{**x, "said": ""} for p in points for x in p.get("names", [])]


def _names_text(names: list[dict]) -> str:
    return "\n".join(f"- {x['name']}：{x['what']}" for x in names)


def _last_time(his: dict) -> str:
    rows = [f"{n}. {x['text']}{'（作者写的）' if x['by'] == AUTHOR else ''}" for n, x in enumerate(his["lines"], 1)]
    weight = his["weight"] and f"详略：{his['weight']}{'（作者写的）' if his['weight_by'] == AUTHOR else ''}"
    return section(
        "上次写好的，作者想重来", "\n".join(filter(None, [*rows, weight, his["stop"] and f"停在：{his['stop']}"]))
    )


def _read(
    x: _Brief,
    wanted: list[Said],
    his: dict | None,
    wish: str,
    points: list[dict],
    known: set[str],
    dropped: list[str] | None,
) -> dict:
    """AI 写的理成 body。原话少了、并进了别的话里，先请它重写；最后一次由程序补上，不让一句话丢掉。"""
    before = his["lines"] if his else []

    def quoted(said: str) -> str:
        return (wish and original(said, wish)) or ""

    def was(n: int) -> str:
        return before[n - 1]["id"] if 1 <= n <= len(before) else ""

    links = {row: (was(line.old), quoted(line.wish)) for row, line in enumerate(x.lines)}
    gone = {was(g.old): quoted(g.wish) for g in x.gone if was(g.old)}
    # 他说了要改哪一句，那一句才许动；照哪句意见说不出来的不算
    moved = {i for i, why in [*links.values(), *gone.items()] if i and why}
    kept = [s for s in wanted if s.line not in moved]
    lines, missing = passage.lay_out([line.text for line in x.lines], kept)
    if missing and dropped is None:
        told = "」「".join(dict.fromkeys(s.text for s in missing))
        raise AgentOutputError(f"作者写的「{told}」没有照抄进去，或和别的话并成了一句。每一句一个字不改，单独成句")
    lines = passage.put_in(lines, kept, missing)
    if his:
        out, of, changed = passage.follow(before, lines, his["of"], links, gone, wish)
    else:
        (out, of), changed = passage.numbered(lines), []
    weight, weight_by = x.weight.strip(), AI
    if his and his["weight_by"] == AUTHOR and (not wish or bare(weight) == bare(his["weight"]) or not weight):
        weight, weight_by = his["weight"], AUTHOR
    if not weight:
        if dropped is None:
            raise AgentOutputError("「详略」要写一句：着重写哪里，哪些一句带过")
        tell(dropped, "哪里细写", "", "没有写")
    rows = [line["row"] for line in lines]
    return {
        "lines": out,
        "of": of,
        "names": _names(x, his, out, wanted, points, known),
        "weight": weight,
        "weight_by": weight_by,
        "stop": x.stop.strip()[: checks.TEXT_MAX],
        "split": _split(x.full, out, rows, len(x.lines), dropped) if x.full else None,
        "changed": changed,
    }


def _names(
    x: _Brief, his: dict | None, lines: list[dict], wanted: list[Said], points: list[dict], known: set[str]
) -> list[dict]:
    """真写进那段话里、书里还没有的新名字。他自己写出来的名字不用问他。"""
    text, words = passage.whole(lines), "".join(s.text for s in wanted)
    shown = his["names"] if his else _known_names(points)
    out = {n["name"]: n for n in shown}
    for n in x.names:
        if n.name not in out and n.name not in words:
            out[n.name] = {"name": n.name, "what": n.what.strip(), "said": original(n.said, words) or ""}
    return [n for name, n in out.items() if name in text and name not in known]


def _split(
    full: _Full, lines: list[dict], rows: list[int | None], count: int, dropped: list[str] | None
) -> dict | None:
    """分成几份：一份接一份，每一句恰好在一份里。分得不对的不给看，那段话照样能写。"""
    spans = [(p.first, p.last) for p in full.parts]
    ends = [0, *(last for _, last in spans)]
    if len(spans) < 2 or ends[-1] != count or any(a != e + 1 or b < a for (a, b), e in zip(spans, ends)):
        if dropped is None:
            raise AgentOutputError(f"「太满」的「分成」要从第 1 句到第 {count} 句一份接一份，两份以上，不漏不重")
        return None
    parts, at = [[] for _ in spans], 0
    for line, row in zip(lines, rows):
        at = next(n for n, (_, last) in enumerate(spans) if row < last) if row is not None else at
        parts[at].append(line["id"])
    if not all(parts):
        return None
    told = [
        {"lines": ids, "about": p.about, "weight": p.weight.strip(), "stop": p.stop.strip()}
        for ids, p in zip(parts, full.parts)
    ]
    return {"why": full.why, "parts": told}


# ---- 他改过的 ----


def _edited(body: dict, answer: dict) -> dict:
    """body 换上他改过的：改字、去掉、加一句、改名、不要名字。另多几格 removed 去掉了哪几句（文字），moved 那段话除了名字动过没有，
    stop_said、weight_said 他自己写了没有，only_first。"""
    x = read_answer(_Answer, answer)
    if unknown := [n.name for n in x.names if n.name not in {y["name"] for y in body["names"]}]:
        raise InvalidInput(f"那段话里没有「{'」「'.join(unknown)}」这个新名字")
    rename = passage.Renaming(body["names"], {n.name: n.to or "" for n in x.names})
    old = {y["id"]: y for y in body["lines"]}
    following = max([int(i) for i in old if i.isdigit()], default=0) + 1
    lines, moved = [], False
    given = [_LineAnswer(id=i) for i in old] if x.lines is None else x.lines
    for each in given:
        was = old.get(each.id)
        if was and any(each.id == y["id"] for y in lines):
            raise InvalidInput("同一句给了两次")
        text = rename(was["text"] if was and each.text is None else each.text or "").strip()
        if not text:
            continue
        if was and bare(text) == bare(rename(was["text"])):
            lines.append({**was, "text": text})
            continue
        moved, line_id = True, was["id"] if was else str(following)
        following += not was
        lines.append({"id": line_id, "text": passage.closed(text), "by": AUTHOR})
    kept = {y["id"] for y in lines}
    removed = [y["text"] for i, y in old.items() if i not in kept]
    weight = rename(body["weight"] if x.weight is None else x.weight)
    weight_said = x.weight is not None and bare(weight) != bare(rename(body["weight"]))
    stop = rename(body["stop"] if x.stop is None else x.stop)
    dropped = {n.name for n in x.names if not n.to}
    names = [
        {**n, "name": rename(n["name"]), "what": rename(n["what"])} for n in body["names"] if n["name"] not in dropped
    ]
    return {
        **body,
        "lines": lines,
        "weight": weight,
        "weight_by": AUTHOR if weight_said else body["weight_by"],
        "weight_said": weight_said,
        "stop": stop,
        "stop_said": x.stop is not None and bare(stop) != bare(rename(body["stop"])),
        "names": [n for n in names if n["name"] in passage.whole(lines)],
        "ends_stage": body["ends_stage"] if x.ends_stage is None else x.ends_stage,
        "ends_said": x.ends_stage is not None,
        "goal": x.goal or body["goal"],
        "split": rename.everywhere(body["split"]),
        "points": rename.everywhere(body["points"]),
        "removed": removed,
        "moved": moved or bool(removed),
        "only_first": x.only_first,
    }


_WORKING = {"weight_said", "stop_said", "ends_said", "removed", "moved", "only_first"}  # 只在算的时候用，不存


# ---- 开始写 ----


def settle(service: "Service", novel_id: str, found: dict, answer: dict) -> dict:
    """他点了「开始写」。answer 的每一格都能不给：lines 是他留下的全部 [{id, text 改过才给}]，names [{name, to 新名字，空的是不要}]，
    weight、stop、goal、ends_stage 改过才给，only_first 只写第 1 份。那段话照他点头的存成章纲，一字不差；返回见 make.make_chapter。"""
    his = _edited(found["body"], answer)
    keep, left = {k: v for k, v in his.items() if k not in _WORKING}, ""
    if his["only_first"]:
        his, left = _first_part(his)
    text = passage.whole(his["lines"])
    if not text:
        raise InvalidInput("那段话是空的，先写一句这一章写什么")
    story = "\n".join(filter(None, [text, his["weight"].strip()]))
    if len(story) > chapterstore.STORY_MAX:
        raise InvalidInput(f"这段话有 {len(story)} 字，最长 {chapterstore.STORY_MAX} 字，先删短一点，或分成几章写")
    names = [n for n in his["names"] if n["name"] in story]
    points = [{**p, "ends_stage": his["ends_stage"]} for p in _points(his)]
    if turn := next((p["turn"] for p in points if p.get("turning")), ""):
        with novels.session(service.root, novel_id) as s:
            there = [t["text"] for t in drafting.open_stage(s, found["card_id"])["turns"] if not t["chapter_id"]]
        if turn not in there:
            raise InvalidInput("阶段卡上的这个转折点后来改掉了。先退回上一步，在转折点那张卡上重来一次")
    outline = make.Outline(
        story=story,
        stop=his["stop"].strip(),
        synced=his["stop_said"] or not his["moved"],
        names=[{k: n[k] for k in ("name", "what")} for n in names],
        left=left,
    )
    done = make.make_chapter(service, novel_id, found, points, outline, his=keep, goal=his["goal"] or None)
    return done | {"said": text if len(text) <= _TOLD else f"{text[:_TOLD]}……"}


def _first_part(his: dict) -> tuple[dict, str]:
    """只写第 1 份，和留给后面几章的那些话。他加的一句跟着它前面那一句走。"""
    if not his["split"]:
        raise InvalidInput("这段话没有分成几份")
    first = his["split"]["parts"][0]
    part_of = {i: n for n, p in enumerate(his["split"]["parts"]) for i in p["lines"]}
    groups, at = [[] for _ in his["split"]["parts"]], 0
    for line in his["lines"]:
        at = part_of.get(line["id"], at)
        groups[at].append(line)
    if not groups[0]:
        raise InvalidInput("第 1 份里已经没有字了，直接点「开始写」")
    out = {
        **his,
        "lines": groups[0],
        "weight": his["weight"] if his["weight_said"] else first["weight"],
        "stop": his["stop"] if his["stop_said"] else first["stop"],
        "ends_stage": his["ends_stage"] and his["ends_said"],
    }
    return out, "\n".join(passage.whole(x) for x in groups[1:] if x)


def _points(his: dict) -> list[dict]:
    """画到路线图上的几件事，照他点头的那几句：改了字的跟着改，整件去掉的不画。转折点是他选过的，只有留到后面几章才写时不画。"""
    out = []
    for n, point in enumerate(his["points"]):
        mine = [x for x in his["lines"] if his["of"].get(x["id"]) == n]
        if point.get("turning"):
            if mine or not his["only_first"]:
                out.append(point)
        elif mine:
            text, was = passage.whole(mine), "".join(_words(point))
            out.append(point if bare(text) == bare(was) else {**point, "text": text})
    blank = {"text": passage.whole(his["lines"]), "kinds": [], "viewpoint": "", "uses": [], "advance": False}
    return out or [blank]


def told(body: dict, names: dict[str, str] | None = None) -> str:
    """这份草稿写给模型看。"""
    rows = [f"{n}. {x['text']}{'' if x['by'] == AUTHOR else '（AI 补的）'}" for n, x in enumerate(body["lines"], 1)]
    rows += [f"详略：{body['weight']}"] if body["weight"] else []
    for x in body["names"]:
        rows.append(f"新名字：{x['name']}，{x['what']}" + (f"（他原来说的是「{x['said']}」）" if x["said"] else ""))
    if body["split"]:
        rows.append(f"有点满，建议分成 {len(body['split']['parts'])} 章：{body['split']['why']}")
    return "\n".join(rows)


# ---- 空框 ----


def box(s: Session, card_id: str) -> dict:
    """定这一章的空框里先有什么：{own, goal, write_turn, from}。上一回没补成的，是他那时写的；上一章拆开过的，是留下的几份。"""
    empty = {"own": "", "goal": "", "write_turn": False, "from": ""}
    if given := drafting.unfinished_words(s, card_id):
        return empty | given | {"from": "broken"}
    if left := chapterstore.left_over(s, card_id):
        return empty | {"own": left, "from": "left"}
    return empty
