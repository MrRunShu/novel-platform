"""能力与规则的"待确认修改"：聊天里的 AI 提出一份 patch，存在书里（books.abilities_proposal，一份，新的盖旧的），
作者采纳了才落库。落库分两部分：结构（规则、体系、层、条目）经 put_abilities 校验并存"改前、改后整份"快照供撤销；
概述是那份设定的正文，走 changes.apply_write，是另一条改动记录、用通用的撤销。

放在 abilities 之外：采纳要用 changes（它经 refs 依赖 abilities），反过来依赖会成环。
"""

from pathlib import Path

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import abilities, changes, docs, novels, plan_undo, refs
from novel_platform.storage.files import file_lock, now

STALE = "文档在这之后被改过，请重新提"
REFUSED = "这几处在改动之后又被改过，不能直接撤销"
_KIND = {"rule": "规则", "system": "体系", "layer": "层", "item": "条目"}
_FIELD = {
    "name": "名字", "text": "说明", "later": "以后的打算", "applies_to": "适用对象", "range": "数字范围", "predecessor": "前身",
    "shared": "是否共用", "realistic": "现实向", "supernatural": "超常设定",
}  # fmt: skip


def overview_doc(root: Path, novel_id: str, categories: dict[str, str]) -> dict:
    """概述所在的那份设定。"""
    for name in abilities.DOC_NAMES:
        found = docs.find_by_name(root, novel_id, name, categories)
        if found is not None:
            return found
    raise NotFound("找不到“能力与规则”这份设定")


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
        abilities.with_ids(root, novel_id)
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
    返回 {structure: {change_id, summary} | None, overview: {change_id} | None}。"""
    with file_lock:
        stored = _read(root, novel_id)
        if stored is None:
            raise NotFound("没有等你确认的修改")
        if stored["base_hash"] != _current_hash(root, novel_id, categories):
            raise InvalidInput(STALE)
        patch, summary = stored["patch"], stored["summary"]
        overview = overview_doc(root, novel_id, categories)
        old = abilities.get_abilities(root, novel_id)
        ref = refs.make_ref(docs.DOC, overview["id"])
        result = {"structure": None, "overview": None}
        if patch["ops"]:
            saved = abilities.put_abilities(root, novel_id, abilities.apply_patch(old, patch))
            change_id = changes.append_log(root, novel_id, ref, "ai", summary)
            plan_undo.add(novel_id, change_id, [{"ref": ref, "old": old, "new": saved}])
            result["structure"] = {"change_id": change_id, "summary": summary}
        if patch["overview"] is not None:
            change_id = changes.apply_write(
                root, novel_id, ref, patch["overview"], "ai", categories, summary=f"{summary}（概述）"
            )
            result["overview"] = {"change_id": change_id}
        _write(root, novel_id, None)
        return result


def undo(root: Path, novel_id: str, change_id: str) -> None:
    """撤销一次结构改动：还原整份旧文档。现在的整份不再等于当时写入的就拒绝，免得盖掉作者之后的手改。"""
    with file_lock:
        entries = plan_undo.get(novel_id, change_id)
        if entries is None:
            raise NotFound("找不到这次改动，只有这次启动之后改的才能撤销")
        before, after = entries[0]["old"], entries[0]["new"]
        if abilities.get_abilities(root, novel_id) != after:
            raise InvalidInput(REFUSED)
        abilities.put_abilities(root, novel_id, before)
        plan_undo.remove(novel_id, change_id)
        changes.append_log(root, novel_id, entries[0]["ref"], "user", "撤销了对能力与规则的改动")
