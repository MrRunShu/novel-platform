"""世界观页的数据和存储的格子互相换：页面的叫法（one、way、relations……）只在这里认。全是纯函数。"""

from novel_platform.storage import kinds
from novel_platform.storage import setting_fields as fields
from novel_platform.storage.setting_changes import OPENING, UNSET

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
TIERS = {"主角": "lead", "主要人物": "main", "次要人物": "minor", "工具人": "tool"}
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
        "changes": changed["times"],
        "last_chapter": changed["last"],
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
    return {
        "id": i["id"],
        "column": COLUMNS[i["column"]],
        "name": _shown_name(i),
        "ref": ref or (i["link"] or {}).get("ref", ""),
        "value": i["amount"] if i["amount"] is not None else number,
        "unit": i["unit"],
        "good": i["good"],
        "status": STATUSES.get(i["status"]),
        **_marks(i),
        "pending": "pending" in i,
        "proposal": waiting
        and {"id": waiting["id"], "to": waiting["value"] or waiting["status"] or f"{waiting['delta']:+g}"},
    }


def _shown_name(i: dict) -> str:
    """能力、状态显示现在的样子（升到了哪一级、伤成什么样），资源显示它自己的名字。"""
    if i["column"] == fields.RESOURCE:
        return i["name"]
    return i["value"] or i["grade"].split(" › ")[-1].split(" · ")[0] or i["name"]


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


def change(row: dict, target: str) -> dict | None:
    """变化记录里的一行（setting_history）-> 页面的一次变化；没填章的先不给，是 None。"""
    if row["place"] == UNSET:
        return None
    kind_, item_id = row["ref"].split(":")
    now = row["now"]
    if kind_ == fields.ITEM:
        track = f"{'relation' if row['column'] == fields.RELATION else 'item'}:{item_id}"
    else:
        track = _track(kind_, item_id, row["field"])
    chapter = None
    if row["place"] != OPENING:
        chapter = {"id": row["chapter_id"], "number": row["chapter_no"], "deleted": row["chapter_gone"]}
    return {
        "id": row["id"],
        "target": target,
        "track": track,
        "chapter": chapter,
        "to": row["text"],
        "ended": bool(now.get("ended")),
        "good": now.get("good"),
        "status": STATUSES.get(now.get("status")),
        "why": row["why"],
        "quote": row["quote"],
        "pending": row["pending"],
    }


def _track(kind_: str, obj_id: str, field: str) -> str:
    if kind_ == fields.RULE:
        return f"rule:{obj_id}"
    if field in TEXTS:
        return f"text:{field}"
    return {"intro": "one", "main": "affiliation", "others": "affiliation"}.get(field, field)


# ---- 从页面来 ----


def entry_cells(body: dict) -> dict:
    return {cell: body[shown] for shown, cell in _ENTRY_CELLS.items() if shown in body}


def person_cells(body: dict) -> dict:
    cells = {cell: body[shown] for shown, cell in _PERSON_CELLS.items() if shown in body}
    cells |= {t["key"]: t["text"] for t in body.get("texts", [])}
    if "tier" in body:
        cells["tier"] = TIER_OF.get(body["tier"], "")
    if "main_affiliation" in body:
        cells["main"] = f"entry:{body['main_affiliation']}" if body["main_affiliation"] else None
    if "other_affiliations" in body:
        cells["others"] = [f"entry:{x}" for x in body["other_affiliations"]]
    return cells


def item_cells(x: dict) -> dict:
    """页面上人物的一样 -> characters.save_items 收的。"""
    out = {"id": x.get("id"), "column": COLUMN_OF[x["column"]], "name": x["name"], "unit": x.get("unit") or ""}
    out |= {"good": x.get("good"), "status": STATUS_OF.get(x.get("status"))}
    ref, value = x.get("ref") or "", x.get("value")
    if ref.startswith("system:"):
        out["power"] = [*_id(ref).split("/"), *([] if value is None else [value])]
    else:
        out |= {"link": ref or None, "amount": value}
    return out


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
