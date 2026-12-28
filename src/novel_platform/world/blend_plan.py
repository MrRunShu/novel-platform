"""想融合的方案：先定骨架和每一类从哪来，再把合写的几类写到具体几条；还有采纳时要给「写全」那一步的话。方案的形状见 blend.py。"""

from langchain_core.language_models import BaseChatModel
from pydantic import Field

from novel_platform.errors import AgentOutputError
from novel_platform.llm.client import ask
from novel_platform.llm.parsing import Reply, read_reply
from novel_platform.storage import setting_text
from novel_platform.storage.setting_fields import Name
from novel_platform.userskills.offer import Offer
from novel_platform.world import library
from novel_platform.world.build import BLOCK, POWERS
from novel_platform.world.library import Template, TemplateEntry
from novel_platform.world.sheet import without_numbers

BOTH = "both"
_BOTH_SAID = "合写"
_SHOWN = 3  # 每一类「给了什么」最多列这么多个名字


class _Row(Reply):
    source: str = Field(alias="from")
    what: str = ""


class _Plan(Reply):
    world: str = Field(min_length=1)
    bone: str = ""
    rows: dict[str, _Row]
    gives: dict[str, str] = Field({})
    clashes: list[str] = Field([])


class _Item(Reply):
    name: Name
    text: str = Field(min_length=1)


class _Ladder(Reply):
    name: Name
    steps: list[_Item] = Field(min_length=2)


class _Items(Reply):
    items: dict[str, list[_Item]] = Field({})
    ladder: _Ladder | None = None


def offering(templates: dict[str, Template], kind: str) -> list[str]:
    """哪几份模板有这一类。"""
    return [i for i, t in templates.items() if (t.systems if kind == POWERS else t.entries.get(kind))]


# ---- 想方案 ----


def think(model: BaseChatModel, background: str, templates: dict[str, Template], plan: dict, offer: Offer) -> dict:
    """定骨架：方案里的 {world, bone, gives, clashes, rows, ladder}，合写的具体几条还空着。作者改过的来源照他的。"""
    numbers = {f"t{n}": template_id for n, template_id in enumerate(templates, 1)}
    listed = {
        kind: offering(templates, kind)
        for kind in [*dict.fromkeys(k for t in templates.values() for k in t.entries), POWERS]
    }
    listed = {kind: ids for kind, ids in listed.items() if ids}
    his = {kind: row["from"] for kind, row in plan["rows"].items() if row["by"] == "author"}

    def parse(reply: str) -> dict:
        got = read_reply(_Plan, reply, "融合方案")
        if missing := [kind for kind in listed if kind not in got.rows]:
            raise AgentOutputError(f"rows 里缺这几类：{'、'.join(missing)}")
        rows = {}
        for kind, ids in listed.items():
            row = got.rows[kind]
            source = his.get(kind) or (BOTH if row.source == _BOTH_SAID else numbers.get(row.source, ""))
            if source not in {BOTH, *ids}:
                raise AgentOutputError(f"{kind} 的 from 只能写：{'、'.join([*_named(numbers, ids), _BOTH_SAID])}")
            if source == BOTH and not row.what:
                raise AgentOutputError(f"{kind} 是合写的，what 要写出大概的样子")
            rows[kind] = {
                "from": source,
                "auto": plan["rows"][kind]["auto"] if kind in his else source,
                "by": "author" if kind in his else "ai",
                "what": row.what if source == BOTH else "",
                "items": [],
                "gives": {i: _names(templates[i], kind) for i in ids},
            }
        gives = {numbers[no]: text for no, text in got.gives.items() if no in numbers and text}
        if silent := [no for no, i in numbers.items() if i in plan["aux"] and i not in gives]:
            raise AgentOutputError(f"gives 里缺：{'、'.join(silent)}")
        names = {no: f"「{templates[i].name}」" for no, i in numbers.items()}
        found = {"world": got.world, "bone": got.bone, "gives": gives, "clashes": [x for x in got.clashes if x]}
        return {**without_numbers(found, names), "rows": without_numbers(rows, names), "ladder": None}

    rows = []
    for kind, ids in listed.items():
        fixed = "" if kind not in his else f"。作者定了：{(_named(numbers, [his[kind]]) or [_BOTH_SAID])[0]}"
        rows.append(f"- {kind}：{'、'.join(_named(numbers, ids))} 里有{fixed}")
    parts = [
        background,
        _said(plan),
        *([_last_time(plan, numbers)] if plan["rows"] else []),
        "## 各类\n" + "\n".join(rows),
        *(
            f"## {no} · {'主' if i == plan['main'] else '辅'}模板「{templates[i].name}」\n{_whole(templates[i])}"
            for no, i in numbers.items()
        ),
    ]
    return ask(model, "blend_plan", "\n\n".join(parts), parse, format_retries=1, block=BLOCK, offer=offer)


def _last_time(plan: dict, numbers: dict[str, str]) -> str:
    """重来时带上上一份：不带每一类怎么来，模型会整份重想，他满意的也没了。"""
    where = {template_id: no for no, template_id in numbers.items()} | {BOTH: _BOTH_SAID}
    rows = [f"- {kind}：{where[row['from']]}{row['what'] and '，' + row['what']}" for kind, row in plan["rows"].items()]
    then = "他看完又补了话，照最后一句改，没说到的保持原样。" if plan["notes"] else "照着它再整理一遍。"
    return "\n".join(["## 上一份方案", plan["world"], *rows, then])


def spell_out(
    model: BaseChatModel, background: str, templates: dict[str, Template], plan: dict, taken: list[str], offer: Offer
) -> dict:
    """把合写的几类写到具体几条，返回补齐的 {rows, ladder}。taken 是作者自己的条目，名字不能撞。没有合写的就不调模型。"""
    both = [kind for kind, row in plan["rows"].items() if row["from"] == BOTH]
    if not both:
        return {}
    listed = [kind for kind in both if kind != POWERS]
    others = [*taken, *(e.name for k, row in plan["rows"].items() if k not in both for e in _rows(templates, row, k))]

    def parse(reply: str) -> dict:
        got = read_reply(_Items, reply, "合写的几条")
        if missing := [kind for kind in listed if not got.items.get(kind)]:
            raise AgentOutputError(f"items 里缺：{'、'.join(missing)}")
        names = [x.name for kind in listed for x in got.items[kind]]
        if clash := {n for n in names if names.count(n) > 1 or n in others}:
            raise AgentOutputError(f"这几个名字重了，换一个：{'、'.join(clash)}")
        items = {kind: [x.model_dump() for x in got.items[kind]] for kind in listed}
        rows = {kind: {**row, "items": items.get(kind, [])} for kind, row in plan["rows"].items()}
        return {"rows": rows, "ladder": got.ladder.model_dump() if got.ladder and POWERS in both else None}

    text = "\n\n".join(
        (
            background,
            _said(plan),
            f"## 融合以后的世界\n{plan['world']}",
            "## 要合写的\n" + "\n".join(f"- {k}，写成：{plan['rows'][k]['what'] or '两边合在一起'}" for k in both),
            "## 模板里原来的\n" + _originals(templates, both),
            f"## 别的条目\n{'、'.join(others) or '没有'}",
        )
    )
    return ask(model, "blend_items", text, parse, format_retries=1, block=BLOCK, offer=offer)


def _rows(templates: dict[str, Template], row: dict, kind: str) -> list[TemplateEntry]:
    return templates[row["from"]].entries.get(kind, [])


def _said(plan: dict) -> str:
    lines = [f"- {x}" for x in (plan["say"], *plan["notes"]) if x]
    return "## 他要的样子\n" + ("\n".join(lines) or "没有另外说")


def _names(template: Template, kind: str) -> str:
    """这份模板的这一类里有哪几条，给作者看一眼。"""
    if kind == POWERS:
        names = [x["name"] for x in template.systems]
    else:
        names = [e.name for e in template.entries[kind] if not e.spare]
    return "、".join(names[:_SHOWN]) + (f"等 {len(names)} 条" if len(names) > _SHOWN else "")


def _named(numbers: dict[str, str], template_ids: list[str]) -> list[str]:
    return [no for no, i in numbers.items() if i in template_ids]


# ---- 模板写成给模型看的文字 ----


def _whole(template: Template) -> str:
    return "\n\n".join([template.one, *(_section(template, kind) for kind in [*template.entries, POWERS])])


def _originals(templates: dict[str, Template], names: list[str]) -> str:
    return "\n\n".join(f"「{t.name}」：\n" + "\n".join(_section(t, n) for n in names) for t in templates.values())


def _listed(items: list[dict]) -> str:
    return "\n".join(f"- {x['name']}：{x['text']}" for x in items)


def _section(template: Template, kind: str) -> str:
    """模板里的一类。"""
    if kind == POWERS:
        rows = [setting_text.whole({"ref": "system:", **x}) for x in library.bare_systems(template.systems)]
    else:
        rows = [f"{e.name}：{e.intro}{'；'.join(e.rules)}" for e in template.entries.get(kind, [])]
    return f"【{kind}】\n" + "\n".join(rows)


def wanted(
    plan: dict, templates: dict[str, Template], names: list[str], here: dict[str, str], systems: list[dict] | None
) -> str:
    """这几类要合写成什么样。"""
    parts = [plan["world"], _said(plan)]
    for name in names:
        row, ladder = plan["rows"][name], plan["ladder"] if name == POWERS else None
        parts.append(f"「{name}」写成：{row['what'] or '两边合在一起'}")
        if row["items"]:
            parts.append("就写这几条，作者点过头，名字照抄、意思不变，把它们写全：\n" + _listed(row["items"]))
        if ladder:
            parts.append(f"里面要有「{ladder['name']}」这一路，从低到高，名字照抄：\n" + _listed(ladder["steps"]))
    parts.append(_originals(templates, names))
    parts.append("书里别的条目，照着它们写，links 可以连到它们：\n" + "\n".join(f"- {n}：{x}" for n, x in here.items()))
    if systems:
        shown = [setting_text.whole({"ref": "system:", **x}) for x in library.bare_systems(systems)]
        parts.append("这个世界的力量体系：\n" + "\n".join(shown))
    return "\n\n".join(parts)
