"""内容引用（ref）：一处定义格式、一处解析，再按种类读、写、删。

  doc:<设定id>  faction:<派系id>  person:<人物id>  outline:<卷id>  card:<卡id>  chapter:<章id>  line:<线id>

line 只读：线的内容由线库管，不接聊天的写入和撤销，只给"引用进聊天"用。

id 全书唯一（见 ids），改名不影响引用。

这里的写是"直接写，不记录"：改动记录、作者标记、撤销在 changes.py。
"""

from pathlib import Path
from typing import NamedTuple

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import docs, ids, lines, plan, resources

LINE = "line"
READ_ONLY = "线的引用是只读的"
NOT_WRITTEN = "这一章还没写"  # 待写章只有计划，没有内容可读可改；聊天工具也用这句话提示模型


class Ref(NamedTuple):
    kind: str
    parts: tuple  # 都只有一项：对象的 id


make_ref = ids.make_ref


def chapter_ref(chapter_id: str) -> str:
    return make_ref("chapter", chapter_id)


def card_ref(card_id: str) -> str:
    return make_ref("card", card_id)


def outline_ref(volume: str) -> str:
    return make_ref("outline", volume)


def parse_ref(ref: str) -> Ref:
    if not isinstance(ref, str):
        raise InvalidInput("内容引用的格式不对")
    kind, _, rest = ref.partition(":")
    if kind in (docs.DOC, docs.FACTION, docs.PERSON):
        return Ref(kind, (ids.check_id(rest, docs.LABELS[kind]),))
    if kind == "outline":
        plan.check_volume_id(rest)
        return Ref(kind, (rest,))
    if kind == "card":
        plan.check_card_id(rest)
        return Ref(kind, (rest,))
    if kind == "chapter":
        plan.check_chapter_id(rest)
        return Ref(kind, (rest,))
    if kind == LINE:
        return Ref(kind, (ids.check_id(rest, "线"),))
    raise InvalidInput("不认识的内容引用种类")


# ---- 人物的文本形态：和模型、页面编辑用的是同一份文本 ----


def person_text(person: dict) -> str:
    parts = []
    if person["tags"]:
        parts.append("标签：" + "、".join(person["tags"]))
    if person["body"]:
        parts.append(person["body"])
    return "\n\n".join(parts)


def _line_text(line: dict) -> str:
    parts = [line["name"]]
    if line["role"]:
        parts.append("作用：" + line["role"])
    for r in line["records"]:
        if r["state"] == "":
            note = lines.node_note(r)
            parts.append(r["text"] + (f"（{note}）" if note else ""))
    return "\n\n".join(parts)


# ---- 读 ----


def read_ref(root: Path, novel_id: str, ref: str, categories: dict[str, str]) -> str:
    r = parse_ref(ref)
    if r.kind == docs.DOC:
        return docs.get_doc(root, novel_id, r.parts[0])["text"]
    if r.kind == docs.FACTION:
        return docs.get_faction(root, novel_id, r.parts[0])["text"]
    if r.kind == docs.PERSON:
        return person_text(docs.get_person(root, novel_id, r.parts[0]))
    if r.kind == LINE:
        return _line_text(lines.read_line(root, novel_id, r.parts[0]))
    if r.kind == "outline":
        return plan.read_outline(root, novel_id, volume=r.parts[0])
    if r.kind == "card":
        card_id = r.parts[0]
        return plan.read_card(root, novel_id, card_id, volume=plan.card_volume(root, novel_id, card_id))["body"]
    chapter = plan.read_chapter(root, novel_id, r.parts[0])
    if chapter["status"] == plan.PLANNED:
        raise InvalidInput(NOT_WRITTEN)
    return plan.chapter_text(chapter["title"], chapter["body"])


def ref_exists(root: Path, novel_id: str, ref: str, categories: dict[str, str]) -> bool:
    r = parse_ref(ref)
    try:
        if r.kind == "outline":
            return bool(plan.read_outline(root, novel_id, volume=r.parts[0]).strip())
        read_ref(root, novel_id, ref, categories)
    except (NotFound, InvalidInput):  # 引用形状上面已经查过；这里的 InvalidInput 只会是"待写章还没有内容"
        return False
    return True


# ---- 写、删 ----


def write_ref(
    root: Path,
    novel_id: str,
    ref: str,
    text: str,
    categories: dict[str, str],
    *,
    partial: bool = False,
    restore: list[dict] | None = None,
    by_author: bool = False,
) -> None:
    """直接写，不记录。对象必须已存在：新卡由调用方用 plan.add_card 建（那里才有来源），
    新设定、派系、人物由 docs / templates 建（那里才会生成 id）。
    写章等于整章落笔（状态变成写完）：章的文本里没有状态，所以要回到半成品（撤销）时由调用方给 partial=True。
    写派系是整份文本（介绍 + 人物小节），人物按名字对上；写人物不能改名。restore 只给撤销用：派系被删掉的人物用回旧 id。
    by_author：作者亲手写（卡正文里作者改过的格子规划不再覆盖）。"""
    r = parse_ref(ref)
    if r.kind == LINE:
        raise InvalidInput(READ_ONLY)
    if r.kind == docs.DOC:
        docs.write_doc(root, novel_id, r.parts[0], text)
    elif r.kind == docs.FACTION:
        docs.write_faction(root, novel_id, r.parts[0], text, restore)
    elif r.kind == docs.PERSON:
        person = docs.get_person(root, novel_id, r.parts[0])
        parsed = docs.parse_person(person["name"], text.splitlines())
        docs.set_person(root, novel_id, r.parts[0], docs.check_person(parsed))
    elif r.kind == "outline":
        plan.write_outline(root, novel_id, text, volume=r.parts[0])
    elif r.kind == "card":
        card_id = r.parts[0]
        volume = plan.card_volume(root, novel_id, card_id)  # 不存在则 NotFound
        card = plan.read_card(root, novel_id, card_id, volume=volume)  # 保留原位置
        plan.write_card(root, novel_id, card_id, card["position"], text, volume=volume, by_author=by_author)
    else:
        if plan.read_chapter(root, novel_id, r.parts[0])["status"] == plan.PLANNED:
            raise InvalidInput(NOT_WRITTEN)
        volume, card_id, _ = plan.find_chapter(root, novel_id, r.parts[0])
        title, body = plan.parse_chapter_text(text)
        if partial:
            plan.write_chapter_partial(root, novel_id, card_id, title, body, chapter_id=r.parts[0], volume=volume)
        else:
            plan.finish_chapter(root, novel_id, card_id, r.parts[0], title, body, volume=volume)


def delete_ref(root: Path, novel_id: str, ref: str, categories: dict[str, str]) -> None:
    """只用来撤销"创建类"改动。撤销新建的卡会连卡下的章一起删：卡与章强绑定，和 plan.delete_card 的规则一致；
    撤销新建的派系同理连它的人物一起删。"""
    r = parse_ref(ref)
    if r.kind == LINE:
        raise InvalidInput(READ_ONLY)
    if r.kind == "outline":
        plan.delete_outline(root, novel_id, volume=r.parts[0])
    elif r.kind == "card":
        card_id = r.parts[0]
        plan.delete_card(root, novel_id, card_id, volume=plan.card_volume(root, novel_id, card_id))
    elif r.kind == "chapter":
        chapter = plan.read_chapter(root, novel_id, r.parts[0])  # 不存在则 NotFound
        resources.clear_chapter_proposals(root, novel_id, r.parts[0])  # 这次写出来的内容没了，它提的待确认项也没了
        if chapter["task"]:  # 有计划的章：只撤掉写出来的内容，别连作者填好的计划一起删
            plan.reset_to_planned(root, novel_id, chapter["card_id"], r.parts[0], volume=chapter["volume"])
        else:
            plan.delete_chapter(root, novel_id, chapter["volume"], chapter["card_id"], r.parts[0])
    else:
        # 人物（或派系下的人物）一删，库里的状态、资源由外键级联删掉；卡上 JSON 里指着他们的引用要在这里清。
        # 放在这一层而不是 docs：docs 在依赖链最底下，不能反过来认识卡和资源
        dropped = [r.parts[0]] if r.kind == docs.PERSON else []
        if r.kind == docs.FACTION:
            dropped = [p["id"] for p in docs.get_faction(root, novel_id, r.parts[0])["people"]]
        docs.delete_object(root, novel_id, r.kind, r.parts[0])
        resources.purge_people(root, novel_id, dropped)
