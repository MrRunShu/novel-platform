"""把推好的步归成阶段，给阶段起名、写介绍。推演推完时用，作者调过分界以后也用（planning/stages.py）。

归：只看还没归过的尾巴（最后几个没名字的阶段），AI 只说从第几步起换一段，别的由程序补齐，所以不会漏步、不会重。
写：只写步变过的那几张（describe_dirty），作者改过的格子不写。
"""

from langchain_core.language_models import BaseChatModel
from pydantic import Field
from sqlalchemy.orm import Session

from novel_platform.deduce import replies
from novel_platform.deduce.material import numbered
from novel_platform.errors import AgentOutputError
from novel_platform.llm.client import ask
from novel_platform.planning.world_text import joined, section
from novel_platform.storage import route
from novel_platform.storage.route import AI, Route

_BLOCK = "归阶段"
_RETRIES = 2
_WRITTEN = ("name", "intro", "lead_in")  # AI 写的几格


# ---- 归 ----


class _Split(replies.Reply):
    joins: bool = Field(False, alias="接着前面一段")
    starts: list[int] = Field([], alias="新的一段从")


def tail(found: Route) -> list[dict]:
    """还没归过的那几步：图最后，连着几个没名字的阶段里的。"""
    out = []
    for stage in reversed(found.stages):
        mine = found.steps_in(stage["id"])
        if stage["name"] and mine:
            break
        out = mine + out
    return out


def split(model: BaseChatModel, found: Route, steps: list[dict]) -> tuple[bool, list[int]]:
    """(开头几步是不是还属于前面那个阶段, 后面每一段从第几步起)。"""
    first, last = steps[0]["n"], steps[-1]["n"]
    before = found.steps[first - 2] if first > 1 else None
    if before is None and len(steps) == 1:
        return False, []
    stage = next((x for x in found.stages if before and x["id"] == before["stage_id"]), None)
    told = stage and f"「{stage['name']}」{stage['intro']}\n它的最后一步：{numbered(before)}"
    user = joined(section("前面一段", told or ""), section("要分的步", "\n".join(map(numbered, steps))))

    def read(reply: str) -> tuple[bool, list[int]]:
        x = replies.parse(_Split, reply)
        if x.starts != sorted(set(x.starts)) or any(not first < n <= last for n in x.starts):
            raise AgentOutputError(f"「新的一段从」要从小到大，只能是第 {first + 1} 到 {last} 步里的")
        return x.joins and stage is not None, x.starts

    return ask(model, "stage_split", user, read, _RETRIES, block=_BLOCK)


def regroup(s: Session, steps: list[dict], joins: bool, starts: list[int]) -> None:
    """照 split 说的分好。尾巴原来分成几个没名字的阶段，先并成一个再分。"""
    home = route.group(s, steps[0]["id"], steps[-1]["id"])
    for step in steps:
        if step["n"] in starts:
            route.split(s, step["id"])
    if joins:
        route.merge(s, home)


# ---- 起名、写介绍 ----


class _Told(replies.Reply):
    n: int = Field(alias="第几段")
    name: replies.Name = Field(alias="名称", max_length=20)
    intro: replies.Said = Field(alias="介绍")
    lead_in: replies.Maybe = Field("", alias="中间的事")
    step: int = Field(0, alias="对应第几步")


class _Described(replies.Reply):
    stages: list[_Told] = Field(alias="段")


def describe(model: BaseChatModel, found: Route) -> dict[str, dict]:
    """{阶段 id: 它的 name、intro、lead_in、lead_in_step_id}，只有步变过的；三样都是作者写的就不用问，是空的。"""
    asked = {x["n"]: x for x in found.undescribed()}
    wanted = {n: x for n, x in asked.items() if not set(_WRITTEN) <= set(x["touched"])}
    out = {x["id"]: {} for x in asked.values()}
    if not wanted:
        return out
    user = joined(
        section("整个故事", "\n\n".join(_stage_text(found, x) for x in found.stages if found.steps_in(x["id"]))),
        section("要写的几段", "、".join(f"第 {n} 段" for n in wanted)),
    )

    def read(reply: str) -> dict[str, dict]:
        said = {x.n: x for x in replies.parse(_Described, reply).stages}
        if missing := wanted.keys() - said.keys():
            raise AgentOutputError(f"还没有写第 {'、'.join(map(str, sorted(missing)))} 段")
        cells = {}
        for n, stage in wanted.items():
            x = said[n]
            lead_in = x.lead_in if found.steps_in(stage["id"])[0]["n"] > 1 else ""  # 头一段前面没有东西
            at = found.steps[x.step - 1]["id"] if lead_in and 0 < x.step <= len(found.steps) else ""
            cells[stage["id"]] = {"name": x.name, "intro": x.intro, "lead_in": lead_in, "lead_in_step_id": at}
        return out | cells

    return ask(model, "stage_describe", user, read, _RETRIES, block=_BLOCK)


def _stage_text(found: Route, stage: dict) -> str:
    mine = [(label, stage[k]) for k, label in zip(_WRITTEN, ("名称", "介绍", "中间的事")) if k in stage["touched"]]
    lines = [f"### 第 {stage['n']} 段", *(f"作者写的{label}：{text or '（他清空了）'}" for label, text in mine)]
    return "\n".join([*lines, *map(numbered, found.steps_in(stage["id"]))])


def write(s: Session, seen: Route, told: dict[str, dict], *, confirmed: bool) -> None:
    """存进去。seen 是写的时候看到的图：问模型的这一会儿里步又变过的那几张不存，留着再写一次。
    以前空着的直接填上；换掉原来的字，confirmed 为假时等作者认。"""
    now = route.read(s, seen.card_id)
    for stage in now.stages:
        old = next((x for x in seen.stages if x["id"] == stage["id"]), None)
        cells = told.get(stage["id"])
        if cells is None or old is None or now.steps_in(stage["id"]) != seen.steps_in(old["id"]):
            continue
        if "lead_in" in stage["touched"]:  # 那件事是作者写的，连着它对应哪一步也不动
            cells = {k: v for k, v in cells.items() if not k.startswith("lead_in")}
        quiet = {k: v for k, v in cells.items() if not stage[k] or k not in _WRITTEN}
        route.edit_stage(s, stage["id"], quiet, AI, confirmed=True)
        route.edit_stage(s, stage["id"], {k: v for k, v in cells.items() if k not in quiet}, AI, confirmed=confirmed)
