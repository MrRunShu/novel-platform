"""设定、派系、人物：book.db 里的对象，文字内容（设定文字、派系介绍、人物描述）是字段。

对外一律是字典，不把 ORM 对象交给上层：
  设定 {id, kind:'doc', name, category, text}
  派系 {id, kind:'faction', name, category, text, people:[{id, name, tags, body}]}；text 是"介绍 + ## 人名 小节"的整段 Markdown
  人物 {id, faction_id, name, tags, body}
模型输出的整份派系文件、人物的 "标签：…" 首行，都由本模块里的纯文本函数（split_doc、join_doc、parse_person）和结构互转。
"""

import re

from pathvalidate import ValidationError, validate_filename
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import ids, marks, novels
from novel_platform.storage.files import stamp
from novel_platform.storage.models import Doc, Faction, Person, PersonState, Resource

DOC, FACTION, PERSON = "doc", "faction", "person"
_MODELS = {DOC: Doc, FACTION: Faction, PERSON: Person}
LABELS = {DOC: "设定", FACTION: "派系", PERSON: "人物"}

UNASSIGNED = "未分配"  # 固定的派系：还没定派系的人物放这里；不能改名、不能删、没有介绍，排在派系最后
_NAME_MAX = 30
_TAG_LINE = re.compile(r"标签[：:]")
_TAG_SPLIT = re.compile(r"[、,，]")
_H2 = re.compile(r"^## ", re.MULTILINE)


def faction_category() -> str:
    """派系所在的类别，由节点模板表定。"""
    from novel_platform import templates  # templates 反过来依赖本模块，放在顶部会成环

    return templates.load_templates().faction_category()


def has_content(text: str) -> bool:
    """去掉标题行（以 # 开头）和空白后还有文字。"""
    return any(line.strip() and not line.lstrip().startswith("#") for line in text.splitlines())


def check_name(name: str) -> str:
    """设定名、派系名和类别名共用，按 Windows 文件名规则校验（名字会出现在网址和界面里，保持简单），返回原名。
    "."、".." 和点开头的名字也拒绝。"""
    if not isinstance(name, str) or not name.strip():
        raise InvalidInput("名字不能为空")
    if name.startswith("."):
        raise InvalidInput(f"名字不能以 . 开头：{name!r}")
    if "/" in name or "\\" in name:
        raise InvalidInput(f"名字不能含 / 或 \\：{name!r}")
    if len(name) > _NAME_MAX:
        raise InvalidInput(f"名字不能超过 {_NAME_MAX} 字：{name!r}")
    try:
        validate_filename(name, platform="windows")
    except ValidationError as exc:
        raise InvalidInput(f"名字不能作文件名：{name!r}（{exc.reason.description}）") from exc
    return name


# ---- 设定里的"项"：一行"名称：内容" ----

ITEMIZED = ("世界观",)  # 规划名单和写章里按项拆开引用的设定（按名字，老书同名也算）；其余设定整份引用
_ITEM_MARK = re.compile(r"^(?:[-*]\s+|\*\*)+")
_COLONS = ("：", ":")


def doc_items(text: str) -> list[dict]:
    """设定正文里的项 [{name, text}]：形如"名称：内容"的行（取第一个冒号，中英文都认），没有冒号的行不算项。
    名称去掉行首的 "- "、"* "、"**" 和空白；名称含 # 的不算（标题行）；同名只取第一个。"""
    items: dict[str, str] = {}
    for line in text.splitlines():
        positions = [i for i in (line.find(c) for c in _COLONS) if i >= 0]
        if not positions:
            continue
        head, content = line[: min(positions)], line[min(positions) + 1 :]
        name = _ITEM_MARK.sub("", head.strip()).replace("**", "").strip()
        if name and "#" not in name:
            items.setdefault(name, content.strip().removeprefix("**").strip())
    return [{"name": n, "text": t} for n, t in items.items()]


def item_exists(text: str, item: str) -> bool:
    return any(i["name"] == item for i in doc_items(text))


def parse_need(ref) -> tuple[str, str, str | None]:
    """章"需要的设定"里的一个 ref -> (种类, id, 项名)。形如 doc:<id>#<项名>（只有设定能点到项），其余同 refs 的写法。
    只给 needs 相关处用：refs.parse_ref 是读写撤销的通用入口，不认 #，免得一项的内容覆盖整份设定。
    种类、项名的形状在这里校验；id 是否存在、项是否还在由调用方按库查。"""
    kind, _, rest = ref.partition(":") if isinstance(ref, str) else ("", "", "")
    obj_id, sep, item = rest.partition("#")
    if kind not in LABELS or (sep and (kind != DOC or not item.strip())):
        raise InvalidInput(f"需要的设定只能是设定、派系或人物的引用：{ref!r}")
    return kind, obj_id, item if sep else None


# ---- 纯文本：派系的整份文本 = 前言（派系介绍）+ 若干 "## 人名" 小节 ----


def _trim_blank_lines(lines: list[str]) -> str:
    start, end = 0, len(lines)
    while start < end and not lines[start].strip():
        start += 1
    while end > start and not lines[end - 1].strip():
        end -= 1
    return "\n".join(lines[start:end])


def parse_person(name: str, lines: list[str]) -> dict:
    first = next((i for i, line in enumerate(lines) if line.strip()), None)
    tags: list[str] = []
    if first is not None and (m := _TAG_LINE.match(lines[first].strip())):
        tags = [t.strip() for t in _TAG_SPLIT.split(lines[first].strip()[m.end() :]) if t.strip()]
        lines = lines[first + 1 :]
    return {"name": name, "tags": tags, "body": _trim_blank_lines(lines)}


def split_doc(text: str) -> tuple[str, list[dict]]:
    """切成 (前言, 人物列表)。只认以 "## " 开头的行；"### " 不切。
    不处理代码块里的 "## "（YAGNI：设定文本里不会有代码块，写入时也拒绝正文里的 "## "）。"""
    intro: list[str] = []
    sections: list[tuple[str, list[str]]] = []
    for line in text.splitlines():
        if line.startswith("## "):
            sections.append((line[3:].strip(), []))
        else:
            (sections[-1][1] if sections else intro).append(line)
    return _trim_blank_lines(intro), [parse_person(n, ls) for n, ls in sections]


def join_doc(intro: str, people: list[dict]) -> str:
    """split_doc 的逆。"""
    blocks = [intro.strip("\n")] if intro.strip() else []
    for p in people:
        head = f"## {p['name']}"
        if p["tags"]:
            head += "\n标签：" + "、".join(p["tags"])
        blocks.append(head + (f"\n\n{p['body']}" if p["body"] else ""))
    return "\n\n".join(blocks) + "\n" if blocks else ""


def check_fixed_intro(name: str, intro: str) -> None:
    """固定的派系没有介绍。由 check_faction_text 查。"""
    if name == UNASSIGNED and intro.strip():
        raise InvalidInput(f"「{UNASSIGNED}」是固定的派系，没有介绍")


def check_faction_text(name: str, text: str) -> tuple[str, list[dict]]:
    """整份派系文本能不能写进名叫 name 的派系：切成 (介绍, 校验过的人物)，不合格抛 InvalidInput。
    写入口（_apply_faction_text）和开书起草的解析（flow/tasks）共用，起草时就查出来、让模型重写，不等作者存下才报错。"""
    intro, parsed = split_doc(text)
    _check_no_h2(intro, "派系介绍")
    check_fixed_intro(name, intro)
    checked = [check_person(p) for p in parsed]
    seen: set[str] = set()
    for person in checked:
        if person["name"] in seen:
            raise InvalidInput(f"派系文本里有重名的人物：{person['name']}")
        seen.add(person["name"])
    return intro, checked


def _check_no_h2(text: str, what: str) -> None:
    if _H2.search(text):
        raise InvalidInput(f'{what}里不能有以 "## " 开头的行（会被当成新的人物）')


def check_person(person: dict) -> dict:
    name = person.get("name")
    if not isinstance(name, str) or not name.strip():
        raise InvalidInput("人物名字不能为空")
    if "\n" in name or "\r" in name or "#" in name or len(name) > _NAME_MAX:
        raise InvalidInput(f"人物名字要单行、不含 #、不超过 {_NAME_MAX} 字：{name!r}")
    tags = [t.strip() for t in person.get("tags", [])]
    if any(not t or _TAG_SPLIT.search(t) or "\n" in t for t in tags):
        raise InvalidInput("标签不能为空，也不能含顿号、逗号或换行")
    body = person.get("body", "")
    _check_no_h2(body, "人物描述")
    return {"name": name.strip(), "tags": tags, "body": body.strip("\n")}


# ---- 行 <-> 字典 ----


def _person_dict(p: Person) -> dict:
    return {"id": p.id, "name": p.name, "tags": list(p.tags), "body": p.body}


def _doc_entry(d: Doc) -> dict:
    return {"id": d.id, "kind": DOC, "name": d.name, "category": d.category, "text": d.content}


def _faction_entry(f: Faction) -> dict:
    people = [_person_dict(p) for p in f.people]
    return {
        "id": f.id,
        "kind": FACTION,
        "name": f.name,
        "category": faction_category(),
        "text": join_doc(f.intro, people),
        "people": people,
        "fixed": f.name == UNASSIGNED,  # 固定的派系：前端不给改名、删除、写介绍
    }


# ---- 查找 ----


def _get(s: Session, kind: str, obj_id: str):
    ids.check_id(obj_id, LABELS[kind])
    row = s.get(_MODELS[kind], obj_id)
    if row is None:
        raise NotFound(f"找不到这个{LABELS[kind]}")
    return row


def _restored_id(s: Session, old: dict | None) -> str:
    """撤销时按旧快照还原人物行：旧 id 还空着就用它（并还原作者标记），被占用了就退化为新 id。"""
    if old is None or not ids.is_free(s, old["id"]):
        return ids.new_id(s)
    if old["marks"] is not None:
        marks.put(s, ids.make_ref(PERSON, old["id"]), old["marks"])
    return old["id"]


def _name_taken(s: Session, name: str) -> bool:
    return any(s.scalar(select(m.id).where(m.name == name)) for m in (Doc, Faction))


def _ensure_registered(s: Session, categories: dict[str, str]) -> None:
    """指导文件登记的设定和派系都要有对象（零内容）：新书、或指导文件后来加了一份，都在这里补上。"""
    existing = set(s.scalars(select(Doc.name))) | set(s.scalars(select(Faction.name)))
    for name, category in categories.items():
        if name in existing:
            continue
        if category == faction_category():
            _new_faction(s, name, "")
        else:
            _new_doc(s, category, name, "")


def _ordered(entries: list[tuple[tuple, dict]], categories: dict[str, str]) -> list[dict]:
    """先是指导文件登记的类别（按登记顺序），再是作者新建的类别（按其中最早的对象）；
    每个类别里先是指导文件登记的设定（按登记顺序），再是作者新增的（按创建先后），"未分配"派系永远排在最后。"""
    registered_cats = {c: i for i, c in enumerate(dict.fromkeys(categories.values()))}
    registered_names = {n: i for i, n in enumerate(categories)}
    earliest: dict[str, str] = {}
    for (created, _), e in entries:
        earliest[e["category"]] = min(earliest.get(e["category"], created), created)

    def key(item):
        (created, position), e = item
        cat = e["category"]
        cat_key = (0, registered_cats[cat], "") if cat in registered_cats else (1, 0, earliest[cat] + cat)
        if e["kind"] == FACTION and e["name"] == UNASSIGNED:
            name_key = (2, 0, 0)
        elif e["name"] in registered_names:
            name_key = (0, registered_names[e["name"]], 0)
        else:
            name_key = (1, created, position)
        return cat_key, name_key, e["name"]

    return [e for _, e in sorted(entries, key=key)]


def list_docs(root, novel_id: str, categories: dict[str, str]) -> list[dict]:
    """全书设定和派系（派系带 people）。categories 是指导文件登记的 {名字: 类别}，不在库里的先补上。"""
    with novels.session(root, novel_id) as s:
        _ensure_registered(s, categories)
        s.flush()
        entries = [((d.created, 0), _doc_entry(d)) for d in s.scalars(select(Doc))]
        entries += [((f.created, f.position), _faction_entry(f)) for f in s.scalars(select(Faction))]
    return _ordered(entries, categories)


def find_by_name(root, novel_id: str, name: str, categories: dict[str, str]) -> dict | None:
    """按名字找设定或派系（名字全书唯一）；没有返回 None。给只知道名字的调用方用。"""
    return next((d for d in list_docs(root, novel_id, categories) if d["name"] == name), None)


def get_doc(root, novel_id: str, doc_id: str) -> dict:
    with novels.session(root, novel_id) as s:
        return _doc_entry(_get(s, DOC, doc_id))


def get_faction(root, novel_id: str, faction_id: str) -> dict:
    with novels.session(root, novel_id) as s:
        return _faction_entry(_get(s, FACTION, faction_id))


def get_person(root, novel_id: str, person_id: str) -> dict:
    with novels.session(root, novel_id) as s:
        person = _get(s, PERSON, person_id)
        return {**_person_dict(person), "faction_id": person.faction_id}


def find_object(root, novel_id: str, obj_id: str) -> tuple[str, dict]:
    """('doc'|'faction'|'person', 对象字典)；id 形状不对 InvalidInput，哪张表都没有 NotFound。"""
    ids.check_id(obj_id, "对象")
    for kind, getter in ((DOC, get_doc), (FACTION, get_faction), (PERSON, get_person)):
        try:
            return kind, getter(root, novel_id, obj_id)
        except NotFound:
            continue
    raise NotFound("找不到这个对象")


# ---- 创建 ----


def _new_doc(s: Session, category: str, name: str, content: str) -> Doc:
    check_name(category)
    if _name_taken(s, check_name(name)):
        raise InvalidInput(f"已有同名设定：{name}")
    now = stamp()
    doc = Doc(id=ids.new_id(s), name=name, category=category, content=content, created=now, updated_at=now)
    s.add(doc)
    return doc


def _new_faction(s: Session, name: str, text: str) -> Faction:
    if _name_taken(s, check_name(name)):
        raise InvalidInput(f"已有同名设定：{name}")
    now = stamp()
    count = s.scalar(select(func.count()).select_from(Faction))
    faction = Faction(id=ids.new_id(s), position=count + 1, name=name, created=now, updated_at=now)
    s.add(faction)
    _apply_faction_text(s, faction, text)
    return faction


def create_doc(root, novel_id: str, category: str, name: str, text: str, categories: dict[str, str]) -> dict:
    """新建一份设定（类别是派系类别时建派系，text 按整份派系文本解析）。名字在整本书内唯一，
    不论类别；指导文件登记的名字也算占用。"""
    with novels.session(root, novel_id) as s:
        _ensure_registered(s, categories)
        if category == faction_category():
            return _faction_entry(_new_faction(s, name, text))
        return _doc_entry(_new_doc(s, category, name, text))


def create_faction(root, novel_id: str, name: str, categories: dict[str, str]) -> dict:
    return create_doc(root, novel_id, faction_category(), name, "", categories)


# ---- 写 ----


def _check_person_removable(s: Session, person: Person) -> None:
    """人物有状态或资源时不能被整份派系文本悄悄删掉：外键会把它们级联删光。
    这里直接查表而不用 resources：resources 依赖 lines，lines 经 chapterstore 又依赖 docs。"""
    has_sheet = any(
        s.scalar(select(model.id).where(model.person_id == person.id).limit(1)) for model in (PersonState, Resource)
    )
    if has_sheet:
        raise InvalidInput(f"人物「{person.name}」已有状态或资源，不能从派系文本里删掉")


def _apply_faction_text(s: Session, faction: Faction, text: str, restore: list[dict] | None = None) -> None:
    """整份派系文本 -> 介绍 + 人物。人物按名字匹配：同名的保留 id、更新标签和描述，新名字新建，文本里没有的删掉；
    这样模型重写整份文件时，人物 id（引用、作者标记）不会无故变化。
    restore：撤销时给的旧人物 [{id, name, marks}]。新建的人物若在其中且旧 id 没被占用，就用回旧 id 和旧作者标记，
    否则撤销"整份删人"会让人物换了 id，引用和作者标记都断。"""
    intro, checked = check_faction_text(faction.name, text)
    existing = {p.name: p for p in faction.people}
    old = {r["name"]: r for r in restore or []}
    now = stamp()
    people = []
    for position, person in enumerate(checked, 1):
        row = existing.get(person["name"])
        if row is None:
            row = Person(
                id=_restored_id(s, old.get(person["name"])),
                name=person["name"],
                position=position,
                created=now,
                updated_at=now,
            )
            faction.people.append(row)  # 先挂上：下一个新人物取 id 时 flush 才看得到它，也才有 faction_id
        elif (row.tags, row.body) != (person["tags"], person["body"]):
            # 只有内容真变了才刷：规划的"设定已变"提示按它比，重写整份文本不能让没动的人物都显得改过
            row.updated_at = now
        row.position, row.tags, row.body = position, person["tags"], person["body"]
        people.append(row)
    for name, row in existing.items():
        if row not in people:  # 人物没了，它的作者标记也跟着清（和 delete_object 一致）
            _check_person_removable(s, row)
            marks.drop(s, [ids.make_ref(PERSON, row.id)])
    if faction.intro != intro or {p.id for p in people} != {p.id for p in existing.values()}:
        faction.updated_at = now
    faction.intro = intro
    faction.people = people


def write_doc(root, novel_id: str, doc_id: str, text: str) -> None:
    with novels.session(root, novel_id) as s:
        doc = _get(s, DOC, doc_id)
        if doc.content != text:  # 内容没变不刷时间，原因同 _apply_faction_text
            doc.content, doc.updated_at = text, stamp()


def write_faction(root, novel_id: str, faction_id: str, text: str, restore: list[dict] | None = None) -> None:
    with novels.session(root, novel_id) as s:
        _apply_faction_text(s, _get(s, FACTION, faction_id), text, restore)


def people_snapshot(root, novel_id: str, faction_id: str) -> list[dict]:
    """派系现有人物的 [{id, name, marks}]，给撤销用：整份写入可能删人，撤销要能原样把人请回来。"""
    with novels.session(root, novel_id) as s:
        return [
            {"id": p.id, "name": p.name, "marks": marks.get(s, ids.make_ref(PERSON, p.id))}
            for p in _get(s, FACTION, faction_id).people
        ]


def faction_text_with_intro(root, novel_id: str, faction_id: str, intro: str) -> str:
    """现有人物原样 + 新介绍拼成整份文本；只改介绍时用，人物不会因此被动到。"""
    _check_no_h2(intro, "派系介绍")
    return join_doc(intro, get_faction(root, novel_id, faction_id)["people"])


def add_person(root, novel_id: str, faction_id: str, person: dict) -> dict:
    """给派系加一个人物（排在最后），返回含 id 的人物字典。"""
    person = check_person(person)
    with novels.session(root, novel_id) as s:
        faction = _get(s, FACTION, faction_id)
        if any(p.name == person["name"] for p in faction.people):
            raise InvalidInput(f"这个派系里已有人物：{person['name']}")
        now = stamp()
        row = Person(
            id=ids.new_id(s),
            position=len(faction.people) + 1,
            created=now,
            updated_at=now,
            **person,
        )
        faction.people.append(row)
        return _person_dict(row)


def set_person(root, novel_id: str, person_id: str, person: dict) -> None:
    """整个人物（名字、标签、描述）换成给定的。"""
    person = check_person(person)
    with novels.session(root, novel_id) as s:
        row = _get(s, PERSON, person_id)
        if any(p.name == person["name"] and p.id != person_id for p in row.faction.people):
            raise InvalidInput(f"这个派系里已有人物：{person['name']}")
        if (row.name, row.tags, row.body) != (person["name"], person["tags"], person["body"]):
            row.updated_at = stamp()
        row.name, row.tags, row.body = person["name"], person["tags"], person["body"]


def delete_object(root, novel_id: str, kind: str, obj_id: str) -> None:
    """删设定、派系（连它的人物，外键级联）或人物，作者标记在同一事务里清。只用来撤销"新建"。"""
    with novels.session(root, novel_id) as s:
        row = _get(s, kind, obj_id)
        if kind == FACTION and row.name == UNASSIGNED:
            raise InvalidInput(f"「{UNASSIGNED}」是固定的派系，不能删")
        dropped = [ids.make_ref(kind, obj_id)]
        if kind == FACTION:
            dropped += [ids.make_ref(PERSON, p.id) for p in row.people]
        marks.drop(s, dropped)
        if kind != PERSON:
            s.delete(row)
            return
        faction = row.faction
        faction.people.remove(row)  # delete-orphan 会删掉它；剩下的人物顺序接上
        for position, p in enumerate(faction.people, 1):
            p.position = position
