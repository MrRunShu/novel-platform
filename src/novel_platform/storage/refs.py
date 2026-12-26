"""内容引用（ref）：一处定义格式、一处解析，再按种类读、写。

  entry:<条目id>  person:<人物id>  system:<体系id>  outline:<卷id>  card:<卡id>  chapter:<章id>  line:<线id>

设定、人物、力量体系和线这里只读：设定的改动一格一格走 setting_edit 那几个模块，线由线库管。
id 全书唯一（见 ids），改名不影响引用。

这里的写是"直接写"：不开改动、不标作者，要能撤的写入走 changes.py。
"""

from pathlib import Path
from typing import NamedTuple

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import (
    cardstore,
    chapterstore,
    ids,
    lines,
    mdsections,
    novels,
    setting_fields,
    setting_view,
    timeline,
    volumestore,
)

LINE = "line"
SETTINGS = (setting_fields.ENTRY, setting_fields.PERSON, setting_fields.SYSTEM)
READ_ONLY = "这种内容不能整份改写"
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
    if kind in SETTINGS:
        return Ref(kind, (ids.check_id(rest, "设定"),))
    if kind == "outline":
        volumestore.check_volume_id(rest)
        return Ref(kind, (rest,))
    if kind == "card":
        cardstore.check_card_id(rest)
        return Ref(kind, (rest,))
    if kind == "chapter":
        chapterstore.check_chapter_id(rest)
        return Ref(kind, (rest,))
    if kind == LINE:
        return Ref(kind, (ids.check_id(rest, "线"),))
    raise InvalidInput("不认识的内容引用种类")


def _line_text(line: dict) -> str:
    told = [line["name"], f"最终要到哪里：{line['role']}" if line["role"] else ""]
    for step in line["steps"]:
        where = f"第 {step['chapters'][0]} 章" if step["chapters"] else "还没写成章"
        told.append(f"{where}：" + "；".join(filter(None, (step["event"], step["choice"], step["result"]))))
    return "\n\n".join(filter(None, [*told, "" if line["open"] else "这条线已经完结"]))


# ---- 读 ----


def read_ref(root: Path, novel_id: str, ref: str) -> str:
    """全文。设定按规划看得到的给（有秘密、有以后的打算，备用的没有），是到现在为止的样子。"""
    r = parse_ref(ref)
    if r.kind in SETTINGS:
        with novels.session(root, novel_id) as s:
            text = setting_view.read(s, setting_view.PLAN, timeline.so_far(s)).text([ref])
        if not text:
            raise NotFound("找不到这条设定")
        return text
    if r.kind == LINE:
        return _line_text(lines.read_line(root, novel_id, r.parts[0]))
    if r.kind == "outline":
        return volumestore.read_outline(root, novel_id, r.parts[0])
    if r.kind == "card":
        return cardstore.read_card(root, novel_id, r.parts[0])["body"]
    chapter = chapterstore.read_chapter(root, novel_id, r.parts[0])
    if chapter["status"] == chapterstore.PLANNED:
        raise InvalidInput(NOT_WRITTEN)
    return mdsections.chapter_text(chapter["title"], chapter["body"])


def ref_exists(root: Path, novel_id: str, ref: str) -> bool:
    r = parse_ref(ref)
    try:
        if r.kind == "outline":
            return bool(volumestore.read_outline(root, novel_id, r.parts[0]).strip())
        read_ref(root, novel_id, ref)
    except (NotFound, InvalidInput):  # 引用形状上面已经查过；这里的 InvalidInput 只会是"待写章还没有内容"
        return False
    return True


# ---- 写 ----


def write_ref(root: Path, novel_id: str, ref: str, text: str, *, by_author: bool = False) -> None:
    """直接写，不记录。只管卷纲、故事卡、章，对象必须已存在：新卡由调用方用 shelf.add_card 建（那里才有来源）。
    写章等于整章落笔（状态变成写完）。by_author：作者亲手写（卡正文里作者改过的格子 AI 不再覆盖）。"""
    r = parse_ref(ref)
    if r.kind == LINE or r.kind in SETTINGS:
        raise InvalidInput(READ_ONLY)
    if r.kind == "outline":
        volumestore.write_outline(root, novel_id, r.parts[0], text)
    elif r.kind == "card":
        cardstore.write_card(root, novel_id, r.parts[0], text, by_author=by_author)
    else:
        if chapterstore.read_chapter(root, novel_id, r.parts[0])["status"] == chapterstore.PLANNED:
            raise InvalidInput(NOT_WRITTEN)
        card_id, _ = chapterstore.find_chapter(root, novel_id, r.parts[0])
        title, body = mdsections.parse_chapter_text(text)
        chapterstore.finish_chapter(root, novel_id, card_id, r.parts[0], title, body)
