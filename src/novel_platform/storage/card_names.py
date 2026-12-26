"""句子里提到一张故事卡：存进库、写进对话记录的是它的编号，读出来时才换成现在的名字。改了名、后来才起名，旧的句子跟着变。"""

import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform.storage import ids, mdsections
from novel_platform.storage.models import Card
from novel_platform.storage.timeline import Timeline

_DIGITS = ("", *"一二三四五六七八九")
_MARK = re.compile(rf"\[\[card:({ids.ID_PATTERN})\]\]")


def mark(card_id: str) -> str:
    """写在句子里代替「卡名」的记号。"""
    return f"[[{ids.make_ref('card', card_id)}]]"


def shown(s: Session, text: str) -> str:
    """给人看的句子：记号换成「现在的名字」。"""
    return _MARK.sub(lambda found: f"「{name_of(s, found[1])}」", text) if "[[card:" in text else text


def name_of(s: Session, card_id: str) -> str:
    """单独称呼这张卡时怎么叫：没起名的叫「故事一」，按故事的先后；推到终点时 AI 给它起名（deduce/push.py）。"""
    if (body := s.scalar(select(Card.body).where(Card.id == card_id))) is None:
        return "删掉的故事卡"
    if name := mdsections.card_title(body):
        return name
    order = Timeline(s).approved
    return f"故事{_in_words(order.index(card_id) + 1 if card_id in order else len(order) + 1)}"


def _in_words(n: int) -> str:
    """一、十二、二十三；上百的写数字。页面上的同一个写法在 frontend/js/labels/base.js。"""
    if n > 99:
        return f" {n}"
    tens, ones = divmod(n, 10)
    return ("" if not tens else "十" if tens == 1 else f"{_DIGITS[tens]}十") + _DIGITS[ones]
