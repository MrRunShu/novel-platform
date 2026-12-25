"""对象 id：卷、故事卡、章、变化（Shift）、设定、派系、人物、单元、线、线记录、伏笔、人物状态、资源、资源变化、关键事实、知情条目，
新存法里的设定种类、条目、小规则、人物、人物的一项、变化，表单、作者说过的话，阶段、步、问题、卷纲里的大事共用一个空间，全书任何两个现存对象的 id 都不同。
这样引用 "类型:id" 里的 id 本身就能定位对象，类型只是给人和解析看的。
"""

import re
import secrets
import string

from sqlalchemy.orm import Session

from novel_platform.errors import InvalidInput
from novel_platform.storage.models import (
    AuthorNote,
    Card,
    Chapter,
    Character,
    ChatSession,
    Doc,
    Entry,
    EntryRule,
    Fact,
    Faction,
    Form,
    Issue,
    Kind,
    Knowing,
    Line,
    LineRecord,
    Person,
    PersonItem,
    PersonState,
    Resource,
    ResourceChange,
    Seed,
    SettingChange,
    Shift,
    Stage,
    Step,
    Unit,
    Volume,
    VolumeDebt,
)

ID_LEN = 12  # 所有对象 id 的位数，全项目只在这里定义
_CHARS = string.ascii_lowercase + string.digits
ID_PATTERN = rf"[0-9a-z]{{{ID_LEN}}}"  # 给别的正则拼用
_SHAPE = re.compile(ID_PATTERN)
_MODELS = (
    Volume,
    Card,
    Chapter,
    Shift,
    Doc,
    Faction,
    Person,
    Unit,
    Line,
    LineRecord,
    PersonState,
    Resource,
    ResourceChange,
    Seed,
    ChatSession,
    Fact,
    Knowing,
    Kind,
    Entry,
    EntryRule,
    Character,
    PersonItem,
    SettingChange,
    Form,
    AuthorNote,
    Stage,
    Step,
    Issue,
    VolumeDebt,
)


def is_free(s: Session, obj_id: str) -> bool:
    """只查现存的行：删掉的对象的 id 可能再被用到，无所谓。先 flush，同一事务里刚加还没落库的对象也算占用。"""
    s.flush()
    return not any(s.get(model, obj_id) for model in _MODELS)


def new_id(s: Session) -> str:
    while True:
        new = "".join(secrets.choice(_CHARS) for _ in range(ID_LEN))
        if is_free(s, new):
            return new


def make_ref(kind: str, obj_id: str) -> str:
    """引用字符串 "类型:id"。放在这里是因为删除操作（shelf、chapterstore、docs）要按它清作者标记，而 refs 依赖它们。"""
    return f"{kind}:{obj_id}"


class BadId(InvalidInput):
    """id 形状不对。文案面向作者（不含 id）；聊天工具靠这个类型给模型补上"怎么重试"的提示。"""


def check_id(value, label: str) -> str:
    """只查形状（挡住 ../ 之类）；对象在不在由调用方查。"""
    if not isinstance(value, str) or not _SHAPE.fullmatch(value):
        raise BadId(f"格式不对的{label}")
    return value
