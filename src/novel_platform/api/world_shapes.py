"""世界观页的数据和存储的格子互相换：页面的叫法（one、way、relations……）只在这里认。全是纯函数。"""

from novel_platform.errors import InvalidInput
from novel_platform.storage import ids, kinds, setting_text
from novel_platform.storage import setting_fields as fields
from novel_platform.storage.setting_changes import OPENING, UNSET
from novel_platform.world.hero import OPEN
from novel_platform.world.library import TemplateEntry

BUILTIN = {
    kinds.PREMISE: "premise",
    kinds.THREAT: "threats",
    kinds.LAW: "rules",
    kinds.FACTION: "factions",
    kinds.PLACE: "places",
    kinds.THING: "things",
    kinds.DAILY: "daily",
    kinds.SECRET: "secrets",
    kinds.HISTORY: "history",
}
TIERS = dict(zip(fields.TIERS, ("tool", "minor", "main", "lead"), strict=True))
COLUMNS = {fields.ABILITY: "ability", fields.STATE: "state", fields.RESOURCE: "resource"}
STATUSES = {"持有": "held", "已用完": "used", "待卖": "selling", "已升级": "upgraded"}
TEXTS = {"identity": "身份", "secret": "秘密", "last_resort": "底牌", "stance": "立场"}
_ENTRY_CELLS = {
    "name": "name",
    "one": "intro",
    "when": "happened",
    "tags": "tags",
    "relations": "links",
    "later": "later",
}
_PERSON_CELLS = {"name": "name", "one": "intro", "way": "manner", "tags": "tags", "later": "later"}
TIER_OF, COLUMN_OF, STATUS_OF = ({shown: stored for stored, shown in x.items()} for x in (TIERS, COLUMNS, STATUSES))


# ---- 给页面 ----


def kind(k: dict) -> dict:
    return {
        "id": k["id"],
        "builtin": BUILTIN.get(k["id"], ""),
        "name": k["name"],
        "look": k["card_style"],
        "initial": k["initial"],
        "lead": k["purpose"],
    }


def entry(x: dict) -> dict:
    changed = x["changed"].get("intro", {"times": 0, "last": 0})
    return {
        **{shown: x[cell] for shown, cell in _ENTRY_CELLS.items()},
        "id": x["id"],
        "kind_id": x["kind_id"],
        "relations": [link["ref"] for link in x["links"]],
        "rules": [{"id": r["id"], "text": r["text"], "pending": "pending" in r} for r in x["rules"] if not r["ended"]],
        "spare": x["spare"],
        "pending": "pending" in x,
        "revised": x.get("revised", False),
        "changes": changed["times"],
        "last_chapter": changed["last"],
    }


def template_entry(e: TemplateEntry, kind_id: str, ids_by_name: dict[str, str]) -> dict:
    """预览时，模板里的一条照书里的样子给。id 只在这一次预览里有意义。"""
    entry_id = ids_by_name[e.name]
    return {
        "id": entry_id,
        "kind_id": kind_id,
        "name": e.name,
        "one": e.intro,
        "when": e.happened,
        "tags": [],
        "later": "",
        "relations": [f"entry:{ids_by_name[name]}" for name in e.links if name in ids_by_name],
        "rules": [{"id": f"{entry_id}r{n}", "text": text, "pending": False} for n, text in enumerate(e.rules)],
        "spare": e.spare,
        "pending": False,
        "revised": False,
        "clash": "",
        "changes": 0,
        "last_chapter": 0,
    }


def person(x: dict, lines: list[dict]) -> dict:
    def times(cell: str) -> dict:
        changed = x["changed"].get(cell, {"times": 0, "last": 0})
        return {"changes": changed["times"], "last_chapter": changed["last"]}

    items = [i for i in x["items"] if not i["ended"]]
    return {
        **{shown: x[cell] for shown, cell in _PERSON_CELLS.items()},
        "id": x["id"],
        "tier": TIERS.get(x["tier"], ""),
        "pending": "pending" in x,
        "revised": x.get("revised", False),
        "to_fill": x["tags"] == [OPEN] or OPEN in (x[cell] for cell in ("manner", *TEXTS)),  # AI 想好了、等作者来要的
        "main_affiliation": x["main"] and _id(x["main"]["ref"]),
        "other_affiliations": [_id(o["ref"]) for o in x["others"]],
        "affiliation_changes": times("main")["changes"] + times("others")["changes"],
        "texts": [{"key": key, "label": label, "text": x[key], **times(key)} for key, label in TEXTS.items()],
        "items": [_item(i) for i in items if i["column"] != fields.RELATION],
        "relations": [
            {"id": i["id"], "to": _id(i["to"]["ref"]), "to_name": i["to"]["name"], "now": i["value"], **_marks(i)}
            for i in items
            if i["column"] == fields.RELATION
        ],
        "lines": [
            {"id": x["id"], "name": x["name"], "done": not x["open"], "last_chapter": x["last_chapter"]} for x in lines
        ],
    }


def _id(ref: str) -> str:
    return ref.partition(":")[2]


def _marks(i: dict) -> dict:
    return {"changes": i["changed"]["times"], "last_chapter": i["changed"]["last"]}


def _item(i: dict) -> dict:
    ref, number = _power_ref(i["power"])
    waiting = i["proposals"][-1] if i["proposals"] else None
    now = setting_text.item_name(i["column"], i["name"], i["value"], i["grade"])
    return {
        "id": i["id"],
        "column": COLUMNS[i["column"]],
        "name": now,
        "called": i["name"] if i["name"] != now else "",  # name 写的是现在的样子时，它本来叫什么
        "ref": ref or (i["link"] or {}).get("ref", ""),
        "value": i["amount"] if i["amount"] is not None else number,
        "unit": i["unit"],
        "good": i["good"],
        "status": STATUSES.get(i["status"]),
        **_marks(i),
        "pending": "pending" in i,
        "proposal": waiting and {"id": waiting["id"], "to": waiting["text"]},
    }


def _power_ref(path: list | None) -> tuple[str, float | None]:
    """力量体系里的路径 -> ("system:体系/项/项", 末尾的数字)。"""
    if not path:
        return "", None
    number = None if isinstance(path[-1], str) else path[-1]
    return "system:" + "/".join(x for x in path if isinstance(x, str)), number


def system(x: dict) -> dict:
    return {
        "id": x["id"],
        "name": x["name"],
        "target": x["applies_to"],
        "text": x["text"],
        "layers": [
            {"name": layer["name"], "shared": layer["shared"], "items": [_node(i) for i in layer["shared_items"]]}
            for layer in x["layers"]
        ],
        "items": [_node(i) for i in x["items"]],
    }


def _node(i: dict) -> dict:
    span = i["range"]
    return {
        "id": i["id"],
        "name": i["name"],
        "text": i["text"],
        "range": span and [span["start"], span["end"]],
        "unit": span["unit"] if span else "",
        "before": i["predecessor"] and i["predecessor"]["item_id"],
        "later": i["later"],
        "items": [_node(c) for c in i["children"]],
    }


# ---- 一次变化 ----

_CELL_TRACKS = {"one": "intro", **{f"text:{key}": key for key in TEXTS}}  # 页面上能记、能改字的那几格


def change(row: dict, target: str) -> dict | None:
    """变化记录里的一行（setting_history）-> 页面的一次变化；没填章的先不给，是 None。"""
    if row["place"] == UNSET:
        return None
    now = row["now"]
    chapter = None
    if row["place"] != OPENING:
        chapter = {"id": row["chapter_id"], "number": row["chapter_no"], "deleted": row["chapter_gone"]}
    return {
        "id": row["id"],
        "target": target,
        "track": track(row["ref"], row["column"], row["field"]),
        "chapter": chapter,
        "to": row["text"],
        "ended": bool(now.get("ended")),
        "good": now.get("good"),
        "status": STATUSES.get(now.get("status")),
        "why": row["why"],
        "quote": row["quote"],
        "pending": row["pending"],
    }


def track(ref: str, column: str, field: str) -> str:
    """说的是哪一栏：ref 是变化挂着的那样东西，column 是人物的一样属于哪一栏，field 是条目、人物的格子。"""
    kind_, _, obj_id = ref.partition(":")
    if kind_ == fields.ITEM:
        return ids.make_ref("relation" if column == fields.RELATION else "item", obj_id)
    if kind_ == fields.RULE:
        return ref
    named = {cell: shown for shown, cell in _CELL_TRACKS.items()} | {"main": "affiliation", "others": "affiliation"}
    return named.get(field, field)


def read_track(shown: str) -> tuple[str, str]:
    """track 反过来，页面要记变化时说的是哪一栏：("cell", 格子)、("rule" 或 "item", 它的 id)、
    ("new", 哪一栏)：还没有的一样能力、状态、资源、("with", 对方的 id)：还没有的一条关系。"""
    what, _, rest = shown.partition(":")
    if shown in _CELL_TRACKS:
        return "cell", _CELL_TRACKS[shown]
    if what == "new" and rest in COLUMN_OF:
        return what, COLUMN_OF[rest]
    if what in ("item", "relation"):
        return "item", rest
    if what in ("rule", "with"):
        return what, rest
    raise InvalidInput("这一栏不能这样记变化")


def became(column: str, body: dict) -> dict:
    """页面说的变成什么（to、ended、good、status，没给的不算）-> 小规则（column 是空串）、人物的一样变成什么。
    资源的 to 是数字时是一共有多少，放在 amount。"""
    out = {"value": body.get("to"), **{cell: body.get(cell) for cell in ("ended", "good")}}
    if column == fields.RESOURCE:
        out["status"] = STATUS_OF.get(body.get("status"))
        try:
            out["amount"] = float(out["value"] or "")
            out["value"] = None
        except ValueError:
            pass
    return {cell: x for cell, x in out.items() if x is not None and x != ""}


def rewritten(field: str) -> bool:
    """条目、人物的这一格能不能在变化记录里改字。归属、标签、从哪一章起才有，那里只能改章、原因和原文。"""
    return field in _CELL_TRACKS.values()


# ---- 从页面来 ----


def entry_cells(body: dict) -> dict:
    return {cell: body[shown] for shown, cell in _ENTRY_CELLS.items() if shown in body}


def person_cells(body: dict) -> dict:
    cells = {cell: body[shown] for shown, cell in _PERSON_CELLS.items() if shown in body}
    cells |= {t["key"]: t["text"] for t in body.get("texts", [])}
    if "tier" in body:
        cells["tier"] = TIER_OF[body["tier"]] if body["tier"] else ""
    if "main_affiliation" in body:
        cells["main"] = f"entry:{body['main_affiliation']}" if body["main_affiliation"] else None
    if "other_affiliations" in body:
        cells["others"] = [f"entry:{x}" for x in body["other_affiliations"]]
    return cells


def item_cells(x: dict) -> dict:
    """页面上人物的一样 -> characters.save_items 收的。ref 是空串是不指着什么，没给是不管它。"""
    out = {"id": x.get("id"), "column": COLUMN_OF[x["column"]], "name": x["name"], "unit": x.get("unit") or ""}
    out |= {"good": x.get("good"), "status": STATUS_OF.get(x.get("status"))}
    ref, value = x.get("ref"), x.get("value")
    if (ref or "").startswith("system:"):
        return out | {"power": [*_id(ref).split("/"), *([] if value is None else [value])]}
    return out | {"amount": value} | ({} if ref is None else {"link": ref or None, "power": None})


def system_cells(x: dict, stored: dict | None) -> dict:
    """页面上的一套体系 -> abilities.System。页面不管层的 id，照原来的先后沿用。"""
    old = [layer["id"] for layer in stored["layers"]] if stored else []
    layers = [
        {
            "id": old[n] if n < len(old) else "",
            "name": layer["name"],
            "shared": layer["shared"],
            "shared_items": [_node_cells(i) for i in layer.get("items") or []] if layer["shared"] else [],
        }
        for n, layer in enumerate(x["layers"])
    ]
    items = [_node_cells(i) for i in x["items"]]
    if stored:  # 前身是怎么来的，页面上没有这一格，照原来的带回去
        notes = {i["id"]: i["predecessor"]["note"] for i in _nodes(stored) if i["predecessor"]}
        for node in _nodes({"layers": layers, "items": items}):
            if node["predecessor"]:
                node["predecessor"]["note"] = notes.get(node["id"], "")
    return {
        "id": x.get("id") or "",
        "name": x["name"],
        "text": x.get("text") or "",
        "applies_to": x.get("target") or "",
        "layers": layers,
        "items": items,
    }


def _node_cells(i: dict) -> dict:
    span = i.get("range")
    return {
        "id": i.get("id") or "",
        "name": i["name"],
        "text": i.get("text") or "",
        "later": i.get("later") or "",
        "range": span and {"start": span[0], "end": span[1], "unit": i.get("unit") or ""},
        "predecessor": {"item_id": i["before"]} if i.get("before") else None,
        "children": [_node_cells(c) for c in i.get("items") or []],
    }


def _nodes(system: dict) -> list[dict]:
    """一套体系里的每一项。"""
    out, todo = [], [*system["items"], *(i for layer in system["layers"] for i in layer["shared_items"])]
    while todo:
        out.append(node := todo.pop())
        todo += node["children"]
    return out
