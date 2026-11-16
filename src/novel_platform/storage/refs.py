"""内容引用（ref）：一处定义格式、一处解析，再按种类读、写、删。

  doc:<名字>  outline:<卷号>  card:<卷号>:<卡编号>  chapter:<卷号>:<卡编号>:<章号>  person:<派系名>:<人名>

这里的写是"直接写，不记录"：改动记录、作者标记、撤销在 changes.py。
"""

from pathlib import Path
from typing import NamedTuple

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import docs, plan


class Ref(NamedTuple):
    kind: str
    parts: tuple  # doc: (名字,)  outline: (卷,)  card: (卷, 卡)  chapter: (卷, 卡, 章号 int)  person: (派系, 人名)


def _fields(rest: str, n: int, ref: str) -> list[str]:
    fields = rest.split(":")
    if len(fields) != n:
        raise InvalidInput(f"非法的 ref：{ref!r}")
    return fields


def _chapter_no(text: str, ref: str) -> int:
    if not (text.isascii() and text.isdigit() and 1 <= int(text) <= 9999):
        raise InvalidInput(f"非法的章号：{ref!r}")
    return int(text)


def parse_ref(ref: str) -> Ref:
    if not isinstance(ref, str):
        raise InvalidInput(f"非法的 ref：{ref!r}")
    kind, _, rest = ref.partition(":")
    if kind == "doc":
        return Ref(kind, (docs.check_name(rest),))
    if kind == "outline":
        plan.check_volume(rest)
        return Ref(kind, (rest,))
    if kind == "card":
        volume, card_id = _fields(rest, 2, ref)
        plan.check_volume(volume)
        plan.check_card_id(card_id)
        return Ref(kind, (volume, card_id))
    if kind == "chapter":
        volume, card_id, no = _fields(rest, 3, ref)
        plan.check_volume(volume)
        plan.check_card_id(card_id)
        return Ref(kind, (volume, card_id, _chapter_no(no, ref)))
    if kind == "person":
        faction, sep, name = rest.partition(":")  # 人名里允许出现冒号，所以只切第一个
        if not sep:
            raise InvalidInput(f"非法的 ref：{ref!r}")
        return Ref(kind, (docs.check_name(faction), docs.check_person({"name": name})["name"]))
    raise InvalidInput(f"不认识的 ref 种类：{ref!r}")


# ---- 章与人物的文本形态：和文件里的格式一致，用户手改和模型改都是同一份文本 ----


def _person_text(person: dict) -> str:
    parts = []
    if person["tags"]:
        parts.append("标签：" + "、".join(person["tags"]))
    if person["body"]:
        parts.append(person["body"])
    return "\n\n".join(parts)


def _find_person(root: Path, novel_id: str, faction: str, name: str, categories: dict[str, str]) -> dict | None:
    _, people = docs.split_doc(docs.read_doc(root, novel_id, faction, categories))
    return next((p for p in people if p["name"] == name), None)


def _find_chapter(root: Path, novel_id: str, volume: str, card_id: str, no: int) -> dict:
    chapters = plan.read_card_chapters(root, novel_id, card_id, volume=volume)
    chapter = next((c for c in chapters if c["no"] == no), None)
    if chapter is None:
        raise NotFound(f"故事卡 {card_id} 的第 {no} 章")
    return chapter


# ---- 读 ----


def read_ref(root: Path, novel_id: str, ref: str, categories: dict[str, str]) -> str:
    r = parse_ref(ref)
    if r.kind == "doc":
        return docs.read_doc(root, novel_id, r.parts[0], categories)
    if r.kind == "outline":
        return plan.read_outline(root, novel_id, volume=r.parts[0])
    if r.kind == "card":
        return plan.read_card(root, novel_id, r.parts[1], volume=r.parts[0])["body"]
    if r.kind == "chapter":
        volume, card_id, no = r.parts
        chapter = _find_chapter(root, novel_id, volume, card_id, no)
        return plan.chapter_text(chapter["title"], chapter["body"], chapter["partial"])
    faction, name = r.parts
    person = _find_person(root, novel_id, faction, name, categories)
    if person is None:
        raise NotFound(f"人物{name}")
    return _person_text(person)


def ref_exists(root: Path, novel_id: str, ref: str, categories: dict[str, str]) -> bool:
    r = parse_ref(ref)
    if r.kind == "doc":
        return docs.doc_exists(root, novel_id, r.parts[0], categories)
    try:
        if r.kind == "outline":
            return plan.outline_path(root, novel_id, volume=r.parts[0]).is_file()
        if r.kind == "person":
            return _find_person(root, novel_id, *r.parts, categories) is not None
        read_ref(root, novel_id, ref, categories)
    except NotFound:
        return False
    return True


# ---- 写、删 ----


def write_ref(root: Path, novel_id: str, ref: str, text: str, categories: dict[str, str]) -> None:
    """直接写，不记录。卡必须已存在，新卡由调用方用 plan.add_card 建（那里才有来源）。"""
    r = parse_ref(ref)
    if r.kind == "doc":
        name = r.parts[0]
        # 新设定的类别只能来自 categories（调用方把新名字登记进去）；不认识的名字不能凭空建
        if not docs.doc_exists(root, novel_id, name, categories) and name not in categories:
            raise NotFound(f"设定{name}")
        docs.write_doc(root, novel_id, name, text, categories)
    elif r.kind == "outline":
        plan.write_outline(root, novel_id, text, volume=r.parts[0])
    elif r.kind == "card":
        volume, card_id = r.parts
        card = plan.read_card(root, novel_id, card_id, volume=volume)  # 不存在则 NotFound；保留原位置
        plan.write_card(root, novel_id, card_id, card["position"], text, volume=volume)
    elif r.kind == "chapter":
        volume, card_id, no = r.parts
        title, body, partial = plan.parse_chapter_text(text)
        if partial:  # 撤销要能回到"未写完"的状态，所以文本带着文件头往返
            plan.write_chapter_partial(root, novel_id, card_id, title, body, no=no, volume=volume)
        else:
            plan.finish_chapter(root, novel_id, card_id, no, title, body, volume=volume)
    else:
        faction, name = r.parts
        person = docs.check_person({"name": name, **_parse_person_text(name, text)})
        if _find_person(root, novel_id, faction, name, categories) is None:
            docs.add_person(root, novel_id, faction, person, categories)
        else:
            docs.set_person(root, novel_id, faction, name, person, categories)


def _parse_person_text(name: str, text: str) -> dict:
    person = docs.parse_person(name, text.splitlines())
    return {"tags": person["tags"], "body": person["body"]}


def delete_ref(root: Path, novel_id: str, ref: str, categories: dict[str, str]) -> None:
    """只用来撤销"创建类"改动。撤销新建的卡会连卡下的章一起删：卡与章强绑定，和 plan.delete_card 的规则一致。"""
    r = parse_ref(ref)
    if r.kind == "outline":
        plan.delete_outline(root, novel_id, volume=r.parts[0])
    elif r.kind == "card":
        volume, card_id = r.parts
        plan.delete_card(root, novel_id, card_id, volume=volume)
    elif r.kind == "chapter":
        volume, card_id, no = r.parts
        _find_chapter(root, novel_id, volume, card_id, no)  # 不存在则 NotFound
        (plan.card_chapters_dir(root, novel_id, card_id, volume) / f"{no:04d}.md").unlink()
    elif r.kind == "doc":
        path = docs.doc_path(root, novel_id, r.parts[0], categories)
        if not path.is_file():
            raise NotFound(f"设定{r.parts[0]}")
        path.unlink()
        # 作者新建的类别删空后不留空文件夹（没有空大类）
        if not any(path.parent.iterdir()) and path.parent.name not in categories.values():
            path.parent.rmdir()
    else:
        faction, name = r.parts
        if _find_person(root, novel_id, faction, name, categories) is None:
            raise NotFound(f"人物{name}")
        docs.edit_faction(
            root,
            novel_id,
            faction,
            categories,
            lambda intro, people: (intro, [p for p in people if p["name"] != name]),
        )
