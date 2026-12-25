"""能力与规则的"待确认修改"：聊天里的 AI 提出一份 patch，存在书里（books.abilities_proposal，一份，新的盖旧的），
作者采纳了才落库：结构（规则、体系、层、条目）经 put_abilities 校验，概述是那份设定的正文；两部分算一次改动，一起撤。

放在 abilities 之外：采纳要用 changes（它经 refs 依赖 abilities），反过来依赖会成环。
"""

from pathlib import Path

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import abilities, changes, docs, novels, refs
from novel_platform.storage.files import file_lock, now

STALE = "文档在这之后被改过，请重新提"
_KIND = {"rule": "规则", "system": "体系", "layer": "层", "item": "条目"}
_FIELD = {
    "name": "名字", "text": "说明", "later": "以后的打算", "applies_to": "适用对象", "range": "数字范围", "predecessor": "前身",
    "shared": "是否共用", "realistic": "现实向", "supernatural": "超常设定",
}  # fmt: skip


def overview_doc(root: Path, novel_id: str, categories: dict[str, str]) -> dict:
    """概述所在的那份设定。"""
    found = docs.find_by_name(root, novel_id, abilities.DOC_NAME, categories)
    if found is None:
        raise NotFound(f"找不到“{abilities.DOC_NAME}”这份设定")
    return found


def _current_hash(root: Path, novel_id: str, categories: dict[str, str]) -> str:
    return abilities.doc_hash(abilities.get_abilities(root, novel_id), overview_doc(root, novel_id, categories)["text"])


def _read(root: Path, novel_id: str) -> dict | None:
    with novels.session(root, novel_id) as s:
        return novels.get_book(s, novel_id).abilities_proposal


def _write(root: Path, novel_id: str, value: dict | None) -> None:
    with novels.session(root, novel_id) as s:
        novels.get_book(s, novel_id).abilities_proposal = value


def _trail(doc: dict, obj_id: str) -> str:
    """从体系到这个对象的名字，用 › 连起来。"""
    path = []
    node, _, _, system = abilities.find(doc, obj_id)
    if system is not None and system is not node:
        path.append(system["name"])
    path.append(node["name"])
    return " › ".join(path)


def _point(doc: dict, op: dict) -> str:
    if op["op"] == "add":
        where = "" if op["parent"] == abilities.ROOT else f"（在「{_trail(doc, op['parent'])}」下）"
        return f"新增{_KIND[op['kind']]}「{op['data'].get('name', '')}」{where}"
    if op["op"] == "remove":
        return f"删除「{_trail(doc, op['id'])}」"
    target = "能力与规则" if op["id"] == abilities.ROOT else _trail(doc, op["id"])
    return f"修改「{target}」的{'、'.join(_FIELD.get(k, k) for k in op['fields'])}"


def points(root: Path, novel_id: str, patch: dict) -> list[str]:
    """给作者看的修改要点，按顺序一条一条套着算（后面的操作可能指向前面刚改的对象）。"""
    work = abilities.get_abilities(root, novel_id)
    out = [] if patch["overview"] is None else ["改写概述"]
    for op in patch["ops"]:
        try:
            out.append(_point(work, op))
            abilities.apply_op(work, op)
        except InvalidInput:
            out.append("（这一条现在对不上当前内容，采纳会失败）")
    return out


def pending(root: Path, novel_id: str) -> dict | None:
    """还没采纳的那份修改的原样内容 {summary, patch: {ops, overview}}；没有是 None。给模型读，作者看的要点见 get。"""
    stored = _read(root, novel_id)
    return None if stored is None else {"summary": stored["summary"], "patch": stored["patch"]}


def get(root: Path, novel_id: str) -> dict | None:
    stored = _read(root, novel_id)
    if stored is None:
        return None
    return {
        "summary": stored["summary"],
        "created": stored["created"],
        "points": points(root, novel_id, stored["patch"]),
    }


def propose(root: Path, novel_id: str, summary: str, raw_patch, categories: dict[str, str]) -> dict:
    """存一份待确认修改。先把它套到当前文档上试一遍整份校验，不合格当场报错，不存。"""
    summary = summary.strip()
    if not summary:
        raise InvalidInput("summary 要用一句话说清这次想改什么")
    patch = abilities.parse_patch(raw_patch)
    with file_lock:
        abilities.check_patch(root, novel_id, patch)
        stored = {
            "patch": patch,
            "summary": summary,
            "created": now(),
            "base_hash": _current_hash(root, novel_id, categories),
        }
        _write(root, novel_id, stored)
    return get(root, novel_id)


def reject(root: Path, novel_id: str) -> None:
    _write(root, novel_id, None)


def accept(root: Path, novel_id: str, categories: dict[str, str]) -> dict:
    """采纳。先全部校验（提议之后文档被改过、合并后的整份不合格、概述所在设定不在）才开始写：任何一步不过都不改，提议留着。
    返回 {change_id, summary}。"""
    with file_lock:
        stored = _read(root, novel_id)
        if stored is None:
            raise NotFound("没有等你确认的修改")
        if stored["base_hash"] != _current_hash(root, novel_id, categories):
            raise InvalidInput(STALE)
        patch, summary = stored["patch"], stored["summary"]
        overview = overview_doc(root, novel_id, categories)
        ref = refs.make_ref(docs.DOC, overview["id"])
        with changes.recording(root, novel_id, who="ai", summary=summary, target=ref) as change:
            if patch["ops"]:
                old = abilities.get_abilities(root, novel_id)
                abilities.put_abilities(root, novel_id, abilities.apply_patch(old, patch))
            if patch["overview"] is not None:
                changes.apply_write(root, novel_id, ref, patch["overview"], "ai", categories)
        # 不算在这次改动里：撤销只撤书的内容，不把已经处理过的提议再摆出来
        _write(root, novel_id, None)
        return {"change_id": change.id, "summary": summary}
