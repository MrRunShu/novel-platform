"""分章要问模型的三件事：步怎么归成章、每章的那段话怎么写、作者改过以后停在哪。这里只拼材料、问、查回复，不写库。"""

import re
from collections import Counter
from itertools import pairwise

from langchain_core.language_models import BaseChatModel
from pydantic import BaseModel, Field, StrictInt
from sqlalchemy.orm import Session

from novel_platform.errors import AgentOutputError
from novel_platform.llm.client import ask
from novel_platform.llm.context import joined, section
from novel_platform.llm.parsing import NonEmptyStr, read_reply
from novel_platform.planning.step_text import change_text, step_text
from novel_platform.storage import chapter_plans, chapterstore, checks, kinds, setting_text, setting_view, timeline
from novel_platform.storage import setting_fields as fields
from novel_platform.storage.models import Chapter, Seed
from novel_platform.storage.route import Route

_BLOCK = "分章"
_RETRIES = 2
_TITLE_MAX = 20
_LIST_ITEM = re.compile(r"^\s*(?:[-*•#]|\d+[.、）)])", re.MULTILINE)


# ---- 步怎么归成章 ----


class _Span(BaseModel):
    first: StrictInt = Field(alias="从")
    last: StrictInt = Field(alias="到")
    about: NonEmptyStr = Field(alias="写什么")


class _Piece(BaseModel):
    number: StrictInt = Field(alias="第几段")
    chapters: list[_Span] = Field(alias="章", min_length=1)


class _Split(BaseModel):
    pieces: list[_Piece] = Field(alias="段")


def split(model: BaseChatModel, found: Route, items: list[dict], opinion: str) -> list[dict]:
    """每一段的步归成章，返回补上 chapters 的 items；每章只有 step_ids 和 about（写什么，给下一次调用看）。"""
    wanted = _wanted(found, items)
    text = joined(
        section("要分的步", "\n\n".join(_piece_text(found, item, n, wanted) for n, item in enumerate(items, 1))),
        section("已经定下来的章", "\n".join(_fixed_line(found, x) for x in found.chapters if chapter_plans.locked(x))),
        section("作者的意见", opinion),
    )
    return ask(
        model, "chapter_split", text, lambda reply: _checked_split(reply, found, items, wanted), _RETRIES, block=_BLOCK
    )


def _wanted(found: Route, items: list[dict]) -> dict[str, tuple[int, bool]]:
    """{阶段 id: (还要分几章, 是不是作者定的)}。已经定下来的章要扣掉；扣完连每段一章都不够，就不管这个数了。"""
    fixed = Counter(x["stage_id"] for x in found.chapters if chapter_plans.locked(x))
    pieces = Counter(x["stage_id"] for x in items)
    return {
        x["id"]: (left, "est_chapters" in x["touched"])
        for x in found.stages
        if (left := (x["est_chapters"] or 0) - fixed[x["id"]]) >= max(pieces[x["id"]], 1)
    }


def _piece_text(found: Route, item: dict, n: int, wanted: dict) -> str:
    stage = next(x for x in found.stages if x["id"] == item["stage_id"])
    count, by_author = wanted.get(stage["id"], (0, False))
    head = f"### 第 {n} 段" + (f"（阶段「{stage['name']}」）" if stage["name"] else "")
    lines = [f"这个阶段还要分成 {count} 章，作者定的" if by_author else f"估计 {count} 章"] if count else []
    return "\n".join([head, *lines, *(_step_line(found, i, item["after"]) for i in item["step_ids"])])


def _step_line(found: Route, step_id: str, after: str | None) -> str:
    """第几步、发生了什么；有一截讲在定下来的章里，也说清是前面还是后面那一截。after 是要分的这一段排在哪一章后面。"""
    step = found.step(step_id)
    order = [None, *(x["id"] for x in found.chapters)]
    note = ""
    for chapter in found.chapters:
        if chapter["id"] not in step["chapter_ids"] or not chapter_plans.locked(chapter):
            continue
        said = f"在「{chapter['title']}」里讲：{chapter['story'].rstrip('。')}"
        if order.index(chapter["id"]) <= order.index(after):
            note += f"（这一步前面一截已经{said}。从那以后写起）"
        else:
            note += f"（这一步后面一截{said}。只写到它之前）"
    return f"第 {step['n']} 步　{step_text(step)}{note}"


def _fixed_line(found: Route, chapter: dict) -> str:
    where = f"第 {_range(found, chapter)} 步" if chapter["step_ids"] else "没有对应的步"
    return f"- 「{chapter['title']}」（{where}）：{chapter['story']}"


def _checked_split(reply: str, found: Route, items: list[dict], wanted: dict) -> list[dict]:
    pieces = read_reply(_Split, reply, "分章").pieces
    if [x.number for x in pieces] != list(range(1, len(items) + 1)):
        raise AgentOutputError(f"要分的是第 1 到 {len(items)} 段，每段恰好写一项，按先后")
    problems, out = [], []
    for n, (piece, item) in enumerate(zip(pieces, items, strict=True), 1):
        numbers = [found.step(x)["n"] for x in item["step_ids"]]
        problems += _gaps(f"第 {n} 段", piece.chapters, numbers)
        chapters = [
            {"step_ids": item["step_ids"][x.first - numbers[0] : x.last - numbers[0] + 1], "about": x.about}
            for x in piece.chapters
        ]
        out.append({**item, "chapters": chapters})
    made = Counter()
    for item in out:
        made[item["stage_id"]] += len(item["chapters"])
    names = {x["id"]: x["name"] for x in found.stages}
    problems += [
        f"阶段「{names[i]}」作者定了还要 {count} 章，现在是 {made[i]} 章"
        for i, (count, by_author) in wanted.items()
        if by_author and i in made and made[i] != count
    ]
    if problems:
        raise AgentOutputError("；".join(problems))
    return out


def _gaps(where: str, spans: list[_Span], numbers: list[int]) -> list[str]:
    """这一段的章有没有漏步、倒着来、越过这一段；几章写同一步时有没有说清各写哪一截。"""
    problems = []
    if spans[0].first != numbers[0] or spans[-1].last != numbers[-1]:
        problems.append(f"{where}要从第 {numbers[0]} 步分到第 {numbers[-1]} 步")
    if any(x.first > x.last for x in spans):
        problems.append(f"{where}有一章的「从」比「到」大")
    for one, two in pairwise(spans):
        if two.first not in (one.last, one.last + 1):
            problems.append(f"{where}写到第 {one.last} 步以后，下一章要从第 {one.last} 或 {one.last + 1} 步开始")
        elif two.first == one.last and one.about == two.about:
            problems.append(f"{where}有两章都写第 {one.last} 步，「写什么」要说清各写哪一截")
    return problems


# ---- 每章的那段话 ----


class _Outline(BaseModel):
    number: StrictInt = Field(alias="第几章")
    title: NonEmptyStr = Field(alias="章名", max_length=_TITLE_MAX)
    story: NonEmptyStr = Field(alias="章纲", max_length=chapterstore.STORY_MAX)
    end_state: NonEmptyStr = Field(alias="停在", max_length=checks.TEXT_MAX)


class _Outlines(BaseModel):
    chapters: list[_Outline] = Field(alias="章")


def write_outlines(
    model: BaseChatModel, material: str, found: Route, chapters: list[dict], shared: set[str]
) -> list[dict]:
    """给连着的几章写章名、那段话和停在哪；material 是 outline_material 拼好的材料，shared 是有一截讲在别的章里的步。
    返回补全的 chapters。要紧的名字漏了重问一次；再漏就收下，多半是换了个说法。"""
    asked = False

    def parse(reply: str) -> list[dict]:
        nonlocal asked
        said = read_reply(_Outlines, reply, "章纲").chapters
        if [x.number for x in said] != list(range(1, len(chapters) + 1)):
            raise AgentOutputError(f"要写的是第 1 到 {len(chapters)} 章，每章恰好写一项，按先后")
        if listed := [x.title for x in said if _LIST_ITEM.search(x.story)]:
            raise AgentOutputError(f"「{'」「'.join(listed)}」的章纲列成了条目，要写成一段连着的话")
        if not asked and (missed := _missed(found, chapters, [x.story for x in said], shared)):
            asked = True
            raise AgentOutputError("；".join(missed) + "。人和东西第一次提到时写全名，后面怎么叫都行")
        cells = ("title", "story", "end_state")
        return [{**old, **new.model_dump(include=cells)} for old, new in zip(chapters, said, strict=True)]

    return ask(model, "chapter_outline", material, parse, _RETRIES, block=_BLOCK)


def outline_material(
    s: Session, found: Route, after: str | None, chapters: list[dict], before: dict | None, opinion: str
) -> str:
    """after 是这一段排在哪一章后面；before 是紧挨着的前一章 {title, story, end_state, id?}（id 是已经在章表里的），end_state 空着就是还说不准。"""
    step_ids = list(dict.fromkeys(x for chapter in chapters for x in chapter["step_ids"]))
    last = found.step(step_ids[-1])["n"]
    moment = timeline.after_chapter(before["id"]) if before and "id" in before else timeline.before_card(found.card_id)
    settings = setting_view.read(s, setting_view.PLAN, moment)
    used = found.settings_of(step_ids)
    world = [x for x in settings.entries if x["kind_id"] in (kinds.PREMISE, kinds.LAW) and x["ref"] not in used]
    stage = next(x for x in found.stages if x["id"] == found.step(step_ids[0])["stage_id"])
    before_text = f"「{before['title']}」：{before['story']}" if before else ""
    if before and before["end_state"]:
        before_text += f"\n停在：{before['end_state']}"
    asked = [f"### 第 {n} 章：{x['about']}\n写第 {_range(found, x)} 步" for n, x in enumerate(chapters, 1)]
    return joined(
        section("这几章各写什么", "\n".join(asked)),
        section("这几步里发生的事", "\n".join(_step_whole(found, x, after) for x in step_ids)),
        section("这几步在讲", _stage_text(stage)),
        section("这个阶段一定用得上的", _refs_text(s, settings, [x for x in stage["refs"] if x not in used])),
        section("这几步里的伏笔", _seeds_text(found, step_ids)),
        section("前一章", before_text),
        section("后面接着的事", step_text(found.steps[last]) if last < len(found.steps) else ""),
        section("后面的步要靠着的东西", "\n".join(_later_line(*x) for x in found.needed_later(step_ids))),
        section("用到的人物和设定", settings.text(used)),
        section("这个世界", "\n".join(f"- {x['name']}：{setting_text.brief(x)}" for x in world)),
        section("作者的意见", opinion),
    )


def _stage_text(stage: dict) -> str:
    cells = (("lead_in", "起头的事"), ("situation", "处境"), ("goal", "阶段目标"), ("pace", "节奏"))
    return "\n".join(filter(None, [stage["intro"], *(f"{label}：{stage[k]}" for k, label in cells if stage[k])]))


def _refs_text(s: Session, settings: setting_view.Settings, refs: list[str]) -> str:
    """作者在阶段卡上点了名的：设定和人物给全文，伏笔给一句话，写过的章给摘要。已经删掉的不出现。"""
    out = [settings.text(refs)]
    for kind, _, obj_id in (x.partition(":") for x in refs):
        if kind == "seed" and (seed := s.get(Seed, obj_id)):
            out.append(f"伏笔：{seed.what}")
        elif kind == "chapter" and (chapter := s.get(Chapter, obj_id)):
            out.append(f"写过的「{chapter.title}」：{chapter.summary or chapter.story}")
    return joined(*out)


def _seeds_text(found: Route, step_ids: list[str]) -> str:
    kinds_of = (("plants", "埋下"), ("closes", "收掉"))
    return "\n".join(f"- {verb}：{x['what']}" for i in step_ids for key, verb in kinds_of for x in found.step(i)[key])


def _range(found: Route, chapter: dict) -> str:
    first, last = (found.step(chapter["step_ids"][i])["n"] for i in (0, -1))
    return f"{first}" if first == last else f"{first} 到 {last}"


def _later_line(name: str, n: int, seen: int | None) -> str:
    return f"- {name}：第 {n} 步要用，" + (f"第 {seen} 步里有" if seen else "前面的步都没提到")


def _step_whole(found: Route, step_id: str, after: str | None) -> str:
    changes = [change_text(found, x) for x in found.step(step_id)["changes"]]
    return _step_line(found, step_id, after) + (f"\n　　带来的变化：{'；'.join(changes)}" if changes else "")


def _missed(found: Route, chapters: list[dict], stories: list[str], shared: set[str]) -> list[str]:
    """步里登记过的要紧名字，哪些在该讲到它的几章里一次都没出现。"""
    problems = []
    for step_id in dict.fromkeys(x for chapter in chapters for x in chapter["step_ids"] if x not in shared):
        told = "".join(story for x, story in zip(chapters, stories, strict=True) if step_id in x["step_ids"])
        step = found.step(step_id)
        if names := [x for x in _names(step) if x not in told]:
            problems.append(f"第 {step['n']} 步里的「{'」「'.join(names)}」没有讲到")
    return problems


def _names(step: dict) -> list[str]:
    """不能漏的只有两种：出场的人、这一步才冒出来的设定。别的常常换个说法讲，查名字会逼出生硬的句子。"""
    people = [x["name"] for x in step["uses"] if x["ref"].startswith(f"{fields.PERSON}:")]
    return list(dict.fromkeys([*people, *(x["name"] for x in step["new"])]))


# ---- 作者改过以后 ----


class _Synced(BaseModel):
    end_state: NonEmptyStr = Field(alias="停在", max_length=checks.TEXT_MAX)
    dropped: list[StrictInt] = Field(alias="不讲了")


def sync(model: BaseChatModel, found: Route, chapter: dict) -> tuple[str, list[str]]:
    """作者改过那段话以后，(这一章停在哪, 原来安排在这一章、现在不讲了的事)。chapter 是 {story, end_state, step_ids}。
    几章合写的步不查：这一章没讲的，可能讲在另一章里。"""
    steps = [x for x in map(found.step, chapter["step_ids"]) if len(x["chapter_ids"]) == 1]
    planned = [y for x in steps for y in (step_text(x), *(change_text(found, c) for c in x["changes"]))]
    text = joined(
        section("改过的章纲", chapter["story"]),
        section("改之前停在哪里", chapter["end_state"]),
        section("原来安排在这一章的事", "\n".join(f"{n}. {x}" for n, x in enumerate(planned, 1))),
    )

    def parse(reply: str) -> tuple[str, list[str]]:
        said = read_reply(_Synced, reply, "重对章纲")
        if any(not 1 <= n <= len(planned) for n in said.dropped):
            raise AgentOutputError("「不讲了」只能写清单里有的编号")
        return said.end_state, [planned[n - 1] for n in dict.fromkeys(said.dropped)]

    return ask(model, "outline_sync", text, parse, _RETRIES, block=_BLOCK)
