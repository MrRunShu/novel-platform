"""技巧库：prompts/skills/ 下每个 .md 是一条写作技巧。这里负责读文件、按环节筛目录、拼成给模型看的文本。

文件格式：开头两行 --- 之间是「键: 值」，一行一个、共 10 个键（见 FIELDS）；之后是正文。
库放在 .gitignore 里，别人克隆仓库可能没有它：目录不存在就当成空库，各环节退回不加技巧。
"""

import logging
import os
from dataclasses import dataclass
from pathlib import Path

from novel_platform.errors import InvalidInput

_log = logging.getLogger(__name__)

PROMPTS_DIR = Path(__file__).resolve().parents[1] / "prompts"
DEFAULT_SKILLS_DIR = PROMPTS_DIR / "skills"

FIELDS = ("名字", "格子", "目录说明", "开关", "层", "题材", "保底", "轴", "状态", "用法说明")
LAYERS = ("全书", "卷", "卡", "章")
STATUSES = ("用户已定", "待用户看", "设计线建议待确认")

SWITCHED_CELL = "05_写章_按开关"  # 只由程序按开关加载，不进任何目录，保底标记也不管用
# 各环节的目录里不出现的格子：08 审核本轮不做；11 作者相关只给聊天；10 资料库、09 推演与节拍表只在补完里可看
_NEVER_LISTED = (SWITCHED_CELL, "08_审核", "11_作者相关")
_BOOK_ONLY = ("09_推演与节拍表", "10_资料库")
_STAGE_LAYER = {"book": "全书", "volume": "卷", "card": "卡", "chapter": "章"}
_COMMON = "通用"  # 题材字段含这个词的保底条目才直接放全文


@dataclass(frozen=True)
class Skill:
    name: str
    cell: str
    summary: str
    switch: str
    layers: tuple[str, ...]
    genre: str
    always: bool
    axis: str
    status: str
    usage: str
    body: str


def skills_dir() -> Path:
    """每次现读环境变量：测试用 monkeypatch 指到小库，不用重新 import。"""
    return Path(os.environ.get("SKILLS_DIR") or DEFAULT_SKILLS_DIR)


def allowed_statuses() -> frozenset[str]:
    """环境变量 SKILL_STATUSES（逗号分隔）；没设置就三种状态全开。"""
    raw = [s.strip() for s in os.environ.get("SKILL_STATUSES", "").split(",") if s.strip()]
    known = [s for s in raw if s in STATUSES]
    if len(known) < len(raw):
        _log.warning(
            "SKILL_STATUSES 里有不认识的状态 %s，已忽略；可选：%s",
            [s for s in raw if s not in STATUSES],
            "、".join(STATUSES),
        )
    return frozenset(known or STATUSES)


def parse_skill_file(path: Path) -> Skill:
    """字段不全、多出不认识的字段、取值不合法都抛 InvalidInput，消息带文件路径。"""
    lines = Path(path).read_text(encoding="utf-8").split("\n")
    if lines[0].strip() != "---" or "---" not in [x.strip() for x in lines[1:]]:
        raise InvalidInput(f"技巧文件缺少 --- 包起来的字段头：{path}")
    end = [x.strip() for x in lines].index("---", 1)
    fields: dict[str, str] = {}
    for line in lines[1:end]:
        key, sep, value = line.partition(":")
        if not sep or key.strip() not in FIELDS:
            raise InvalidInput(f"技巧文件字段头里有不是「键: 值」的行 {line[:30]!r}：{path}")
        fields[key.strip()] = value.strip()
    missing = [k for k in FIELDS if k not in fields]
    if missing:
        raise InvalidInput(f"技巧文件缺字段 {missing}：{path}")
    layers = tuple(x.strip() for x in fields["层"].split("、") if x.strip())
    if not layers or any(x not in LAYERS for x in layers):
        raise InvalidInput(f"技巧文件「层」只能是 {'、'.join(LAYERS)} 里的几个：{fields['层']!r}：{path}")
    if fields["保底"] not in ("是", "否"):
        raise InvalidInput(f"技巧文件「保底」只能是 是 或 否：{fields['保底']!r}：{path}")
    if fields["状态"] not in STATUSES:
        raise InvalidInput(f"技巧文件「状态」不认识：{fields['状态']!r}：{path}")
    if not fields["名字"]:
        raise InvalidInput(f"技巧文件「名字」是空的：{path}")
    return Skill(
        name=fields["名字"],
        cell=fields["格子"],
        summary=fields["目录说明"],
        switch=fields["开关"],
        layers=layers,
        genre=fields["题材"],
        always=fields["保底"] == "是",
        axis=fields["轴"],
        status=fields["状态"],
        usage=fields["用法说明"],
        body="\n".join(lines[end + 1 :]).strip(),
    )


_cache: dict[Path, tuple[tuple, list[Skill]]] = {}


def _stamp(paths: list[Path]) -> tuple:
    """目录里文件的个数、总大小和最晚修改时间：任何一个文件增删改，这个值都会变。"""
    stats = [p.stat() for p in paths]
    return (len(stats), sum(st.st_size for st in stats), max((st.st_mtime_ns for st in stats), default=0))


def load_library(root: Path) -> list[Skill]:
    """读 root 下所有 .md。库不存在返回空；单个坏文件记日志后跳过，不拖垮整个库。

    写章、预览每次都要用库，所以按「目录 + 文件的修改情况」缓存在进程里；文件一变就重读。"""
    root = Path(root)
    if not root.is_dir():
        return []
    paths = sorted(root.rglob("*.md"))
    stamp = _stamp(paths)
    cached = _cache.get(root)
    if cached and cached[0] == stamp:
        return list(cached[1])
    skills = []
    for path in paths:
        try:
            skills.append(parse_skill_file(path))
        except InvalidInput as exc:
            _log.warning("跳过读不了的技巧文件：%s", exc)
    _cache[root] = (stamp, skills)
    return list(skills)


def get(name: str) -> Skill | None:
    """按名字直取一条（不管层、格子、状态）。"""
    return next((s for s in load_library(skills_dir()) if s.name == name), None)


def readable(cells: tuple[str, ...], *, statuses: frozenset[str] | None = None) -> list[Skill]:
    """格子在 cells 里、状态被允许的条目（聊天按需看的那一份，不管层和保底）。statuses 缺省用 allowed_statuses()。"""
    allowed = allowed_statuses() if statuses is None else statuses
    return [s for s in load_library(skills_dir()) if s.cell in cells and s.status in allowed]


def directory_for(stage: str, *, statuses: frozenset[str]) -> tuple[list[Skill], list[Skill]]:
    """返回 (要放进目录让模型挑的, 保底要直接放全文的)。stage 是 book / volume / card / chapter。

    先按层挑（条目的层含本环节），再按格子排除，再按状态筛。
    保底条目只有题材含「通用」的才放全文；其余保底条目当普通条目进目录（题材不符的由模型自己排除）。"""
    layer = _STAGE_LAYER.get(stage)
    if layer is None:
        raise InvalidInput(f"未知的技巧环节 {stage!r}，可选：{'、'.join(_STAGE_LAYER)}")
    excluded = _NEVER_LISTED if stage == "book" else _NEVER_LISTED + _BOOK_ONLY
    listed, always = [], []
    for skill in load_library(skills_dir()):
        if layer not in skill.layers or skill.cell in excluded or skill.status not in statuses:
            continue
        (always if skill.always and _COMMON in skill.genre else listed).append(skill)
    return listed, always


def render(skills: list[Skill]) -> str:
    """每条写成「### 名字」加用法说明和正文，拼成一段给模型看的文本。"""
    return "\n\n".join(f"### {s.name}\n{s.usage}\n\n{s.body}".rstrip() for s in skills)


def catalog_line(skill: Skill) -> str:
    return f"- {skill.name}：{skill.summary}（题材：{skill.genre}）"
