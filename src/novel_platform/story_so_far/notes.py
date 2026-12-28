"""缩一段剧情时给模型看的：每章的概述，和程序那时记下的变化、伏笔、谁想要什么。

只给正文里已经写出来的：看得到什么照写章的规矩（setting_view 的 WRITE），等作者点头的、到这时还不该露面的也不给；作者打算好的伏笔只给正文里那一句。
一章的材料只说这一章自己的事，不写第几章：不然后面收了伏笔、前面插了章，早就缩好的都要重来。
"""

from collections import defaultdict
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform.storage import novels, route, setting_view
from novel_platform.storage import setting_fields as fields
from novel_platform.storage.models import Chapter, Character, Seed
from novel_platform.storage.timeline import Moment


def read(root: Path, novel_id: str, moment: Moment, chapters: list[dict]) -> dict[str, str]:
    """{章 id: 这一章的材料}。没有概述的章给全文。"""
    with novels.session(root, novel_id) as s:
        told = _told(s, moment, {x["id"] for x in chapters})
    return {
        x["id"]: "\n".join([x["summary"].strip() or x["body"].strip(), *(f"- {y}" for y in told[x["id"]])])
        for x in chapters
    }


def _told(s: Session, moment: Moment, chapter_ids: set[str]) -> dict[str, list[str]]:
    out = defaultdict(list)
    hide = []
    if moment.chapter_id:
        hide = route.look(s, s.get_one(Chapter, moment.chapter_id).card_id).withheld(moment.chapter_id)
    settings = setting_view.read(s, setting_view.WRITE, moment, hide=hide)
    named = {x["ref"]: x["name"] for x in [*settings.entries, *settings.people]}
    for ref, changes in settings.history.items():
        for x in changes:
            if x["chapter_id"] in chapter_ids and not x["pending"]:
                out[x["chapter_id"]].append(f"{named[ref]}，{x['title']}：{x['said']}")
    for seed in s.scalars(select(Seed).where(Seed.planted.is_(True)).order_by(Seed.created, Seed.id)):
        what = seed.what if seed.noted else seed.quote
        if seed.chapter_id in chapter_ids and what:
            out[seed.chapter_id].append(f"留下还没交代的事：{what}")
        if seed.closed_chapter_id in chapter_ids and (how := "：".join(filter(None, [what, seed.closed_text]))):
            out[seed.closed_chapter_id].append(f"前面留下的事有了交代：{how}")
    for person in s.scalars(select(Character).where(Character.state == "").order_by(Character.created, Character.id)):
        if fields.ref_of(person) not in named:
            continue
        for want in person.wants:
            if want["chapter_id"] in chapter_ids and want["text"]:
                out[want["chapter_id"]].append(f"{person.name}想要：{want['text']}")
    return out
