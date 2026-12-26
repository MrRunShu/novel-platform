"""对象 id：卷、故事卡、章、分章方案、线、伏笔，设定的种类、条目、小规则、人物、
人物的一项、变化，表单、作者说过的话，阶段、步、问题、卷纲里的大事共用一个空间，全书任何两个现存对象的 id 都不同。
这样引用 "类型:id" 里的 id 本身就能定位对象，类型只是给人和解析看的。
"""

import re
import secrets
import string

from sqlalchemy.orm import Session

from novel_platform.errors import InvalidInput

ID_LEN = 12  # 所有对象 id 的位数，全项目只在这里定义
_CHARS = string.ascii_lowercase + string.digits
ID_PATTERN = rf"[0-9a-z]{{{ID_LEN}}}"  # 给别的正则拼用
_SHAPE = re.compile(ID_PATTERN)


def new_id(s: Session) -> str:
    """三十六种字符、十二位，撞不上。先把加进来还没落库的写进去：拿到 id 就去找它们的地方不少。"""
    s.flush()
    return "".join(secrets.choice(_CHARS) for _ in range(ID_LEN))


def make_ref(kind: str, obj_id: str) -> str:
    """引用字符串 "类型:id"。放在这里是因为删除操作（shelf、chapterstore）要按它清作者标记，而 refs 依赖它们。"""
    return f"{kind}:{obj_id}"


def id_of(ref: str) -> str:
    return ref.partition(":")[2]


class BadId(InvalidInput):
    """id 形状不对。文案面向作者（不含 id）；聊天工具靠这个类型给模型补上"怎么重试"的提示。"""


def check_id(value, label: str) -> str:
    """只查形状（挡住 ../ 之类）；对象在不在由调用方查。"""
    if not isinstance(value, str) or not _SHAPE.fullmatch(value):
        raise BadId(f"格式不对的{label}")
    return value
