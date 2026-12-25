"""作者又一次说「不要」时，把同一件事的几次合成一条能照做、能检查的长期规则。"""

from pathlib import Path

from langchain_core.language_models import BaseChatModel
from pydantic import BaseModel
from sqlalchemy.orm import Session

from novel_platform.asking.quote import original
from novel_platform.errors import AgentOutputError
from novel_platform.llm.client import ask
from novel_platform.llm.parsing import extract_json, validate
from novel_platform.storage import author_notes, novels, turns
from novel_platform.storage.models import AuthorNote

_LONGEST = 80
_EMPTY_WORDS = ("写好一点", "写得更好", "更用心", "让作者满意", "犯傻", "犯蠢")  # 照这些没法检查做没做到


class _Tidied(BaseModel):
    same: list[str]
    where: str = ""
    rule: str = ""
    why: str = ""
    edge: str = ""


def tidy_no(
    root: Path, novel_id: str, note_id: str, model: BaseChatModel, passage: str = "", *, session_id: str, turn_id: str
) -> dict | None:
    """note_id 是刚记下的那条「不要」，passage 是他嫌的那一段文字；session_id、turn_id 是他说这话的那一句，退回它时规则一起退；model 取 Task.AFTER 的。
    返回 {id, rule, why, edge}；头一次说、和以前说的不是一件事、或那句话已经退回了，返回 None。要等模型，适合放在后台。"""
    with novels.session(root, novel_id) as s:
        note = s.get(AuthorNote, note_id)
        earlier = {f"n{i}": n for i, n in enumerate(_before(s, note), 1)} if note else {}
    if not earlier:
        return None
    source = passage or "\n".join([note.words, *(n.words for n in earlier.values())])
    result = ask(
        model,
        "tidy_no",
        _input(note, earlier, passage),
        lambda reply: _parse(reply, earlier, source),
        format_retries=1,
        block="整理不要",
    )
    if not result.same:
        return None
    with turns.during(session_id, turn_id), novels.session(root, novel_id) as s:
        note, *merged = (s.get(AuthorNote, i) for i in (note_id, *(earlier[key].id for key in result.same)))
        # 等模型的时候，这几条可能退回了，或已经并进别的规则
        if any(n is None or n.state == author_notes.OLD for n in (note, *merged)):
            return None
        for n in merged:
            n.state = author_notes.OLD
        note.state, note.rule, note.why, note.edge = author_notes.ON, result.rule, result.why, result.edge
        return {"id": note.id, "rule": note.rule, "why": note.why, "edge": note.edge}


def _before(s: Session, note: AuthorNote) -> list[AuthorNote]:
    return [n for n in author_notes.alive(s, author_notes.NO) if n.created < note.created]


def _parse(reply: str, earlier: dict[str, AuthorNote], source: str) -> _Tidied:
    result = validate(_Tidied, extract_json(reply), "整理「不要」的回复")
    if unknown := [key for key in result.same if key not in earlier]:
        raise AgentOutputError(f"same 里有不存在的编号：{'、'.join(unknown)}")
    if not result.same:
        return result
    if not (result.rule and result.why and result.edge):
        raise AgentOutputError("rule、why、edge 都要写")
    if len(result.rule) > _LONGEST:
        raise AgentOutputError(f"rule 不超过 {_LONGEST} 字")
    if any(w in result.rule for w in _EMPTY_WORDS):
        raise AgentOutputError("rule 太空，别人拿着它判断不了违反没违反")
    if not original(result.where, source):
        raise AgentOutputError("where 要从他嫌的那一段（没有就从他的话）里逐字照抄")
    return result


def _input(note: AuthorNote, earlier: dict[str, AuthorNote], passage: str) -> str:
    before = "\n".join(
        f"- {key}：{n.words}" + (f"（已整理成：{n.rule}；边界：{n.edge}）" if n.rule else "")
        for key, n in earlier.items()
    )
    return f"## 他刚说的\n{note.words}\n\n## 他嫌的那一段\n{passage or '没有指明'}\n\n## 他以前说过的「不要」\n{before}"
