"""推演带出来、作者还没点头的新东西：设定、人物、故事线。它们存在不同的表里，别处只认引用，怎么收、怎么不要都在这里。

作者随时可能在世界观页、线库里先处理掉其中一样，所以每次都现查；已经不等点头的，收和不要都当没有这回事。
"""

from novel_platform.deduce.desk import Desk
from novel_platform.storage import ids, kinds, lines, setting_edit
from novel_platform.storage import setting_fields as fields
from novel_platform.storage.models import Entry, Line

_LINE = "line"


def line_ref(line_id: str) -> str:
    return ids.make_ref(_LINE, line_id)


def waiting(d: Desk) -> list[dict]:
    """这张卡里还等点头的，按冒出来的先后 [{ref, kind, name, text, steps 第几步用着}]。"""
    out = []
    for step in d.route.steps:
        for ref in [x["ref"] for x in step["new"] if x["pending"]]:
            used = [x["n"] for x in d.route.steps if any(u["ref"] == ref for u in x["uses"])]
            out.append(describe(d, ref) | {"steps": used})
    for line_id in d.p.lines:
        used = [x["n"] for x in d.route.steps if x["line_id"] == line_id]
        out.append(describe(d, line_ref(line_id)) | {"steps": used})
    return out


def describe(d: Desk, ref: str) -> dict:
    kind, _, obj_id = ref.partition(":")
    if kind == _LINE:
        line = d.s.get(Line, obj_id)
        return {"ref": ref, "kind": "故事线", "name": line.name, "text": line.role}
    row = fields.target(d.s, ref)
    label = kinds.row(d.s, row.kind_id).name if isinstance(row, Entry) else "人物"
    return {"ref": ref, "kind": label, "name": row.name, "text": row.intro}


def accept(d: Desk, ref: str, note: str = "") -> None:
    """收下。note 是作者附的一句，接在它的说明后面。"""
    kind, _, obj_id = ref.partition(":")
    row = d.s.get(Line, obj_id) if kind == _LINE else fields.target(d.s, ref)
    d.p.kept.append(row.name)
    if note:
        cell = "role" if kind == _LINE else "intro"
        setattr(row, cell, f"{getattr(row, cell)}（作者补充：{note}）")
        d.s.flush()
    if kind == _LINE:
        lines.accept(d.root, d.novel_id, obj_id)
        d.p.lines.remove(obj_id)
    else:
        setting_edit.accept(d.s, obj_id)
        d.p.fresh.append(ref)


def refuse(d: Desk, ref: str) -> None:
    """不要，以后也别再提。"""
    kind, _, obj_id = ref.partition(":")
    d.p.refused.append(describe(d, ref)["name"])
    if kind == _LINE:
        lines.reject(d.root, d.novel_id, obj_id)
        d.p.lines.remove(obj_id)
    else:
        setting_edit.reject(d.s, obj_id)
