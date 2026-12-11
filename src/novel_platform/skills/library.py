"""技巧库：prompts/skills/ 下每个 .md 是一条检索单位，这里只负责读文件、解析、拼成给模型看的文本。

文件格式（不拆文件、没有字段头）：
    # 标题
    ## 主旨
    一段话
    ## 技巧
    ### 小标题
    - 做法：… / - 适用：… / - 例子：…
找哪几个文件交给 retrieve（向量检索），这里不管「该用哪条」。
库放在 .gitignore 里，别人克隆仓库可能没有它：目录不存在就当成空库，各环节退回不加技巧。
"""

import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path

from novel_platform.errors import InvalidInput

_log = logging.getLogger(__name__)

PROMPTS_DIR = Path(__file__).resolve().parents[1] / "prompts"
DEFAULT_SKILLS_DIR = PROMPTS_DIR / "skills"

_HEADING = re.compile(r"^(#+) ", re.MULTILINE)


@dataclass(frozen=True)
class Skill:
    id: str  # 相对库根目录的路径，用 / 分隔（库里唯一；标题可能重名，所以不能拿标题当 id）。会存进缓存，写法必须固定
    name: str  # 第一行「# 」后的标题
    search_text: str  # 被向量化的那段话：标题＋主旨＋各条技巧的小标题＋「适用」行
    text: str  # 整个文件


def skills_dir() -> Path:
    """每次现读环境变量：测试用 monkeypatch 指到小库，不用重新 import。"""
    return Path(os.environ.get("SKILLS_DIR") or DEFAULT_SKILLS_DIR)


def _section(lines: list[str], heading: str) -> list[str]:
    """「## heading」那一行之后、下一个「## 」之前的行；没有这一节返回空列表。"""
    if heading not in lines:
        return []
    rest = lines[lines.index(heading) + 1 :]
    end = next((i for i, line in enumerate(rest) if line.startswith("## ")), len(rest))
    return rest[:end]


def parse_skill_file(path: Path, root: Path) -> Skill:
    """没有「# 标题」或没有非空的「## 主旨」就抛 InvalidInput，消息带文件路径。root 用来算 id。"""
    path, root = Path(path), Path(root)
    text = path.read_text(encoding="utf-8")
    lines = [line.rstrip() for line in text.split("\n")]
    title = next((line[2:].strip() for line in lines if line.startswith("# ")), "")
    if not title:
        raise InvalidInput(f"技巧文件没有「# 标题」：{path}")
    purpose = "\n".join(_section(lines, "## 主旨")).strip()
    if not purpose:
        raise InvalidInput(f"技巧文件没有「## 主旨」或主旨是空的：{path}")
    # 只取小标题和「适用」一行：它们最能说明「什么时候该用」；做法和例子太长，会把检索带偏到具体的故事上
    parts = [title, purpose]
    parts += [line[4:].strip() for line in lines if line.startswith("### ")]
    parts += [line for line in lines if line.startswith("- 适用：")]
    return Skill(
        id=path.relative_to(root).as_posix(),
        name=title,
        search_text="\n".join(parts),
        text=text.strip(),
    )


_cache: dict[Path, tuple[tuple, list[Skill]]] = {}


def _paths(root: Path) -> list[Path]:
    """root 下所有 .md，不含以 . 开头的文件（编辑器的临时文件等）。"""
    return sorted(p for p in root.rglob("*.md") if not p.name.startswith("."))


def _stamp_of(paths: list[Path]) -> tuple:
    stats = [p.stat() for p in paths]
    return (len(stats), sum(st.st_size for st in stats), max((st.st_mtime_ns for st in stats), default=0))


def stamp(root: Path) -> tuple:
    """目录里文件的个数、总大小和最晚修改时间：任何一个文件增删改，这个值都会变。
    公开是因为向量缓存也靠它判断「库变了没有」，两处必须用同一个算法。"""
    root = Path(root)
    return _stamp_of(_paths(root)) if root.is_dir() else (0, 0, 0)


def load_library(root: Path) -> list[Skill]:
    """读 root 下所有 .md。库不存在返回空；单个坏文件记日志后跳过，不拖垮整个库。

    写章、预览每次都要用库，所以按「目录 + 文件的修改情况」缓存在进程里；文件一变就重读。"""
    root = Path(root)
    if not root.is_dir():
        return []
    paths = _paths(root)
    current = _stamp_of(paths)
    cached = _cache.get(root)
    if cached and cached[0] == current:
        return list(cached[1])
    skills = []
    for path in paths:
        try:
            skills.append(parse_skill_file(path, root))
        except InvalidInput as exc:
            _log.warning("跳过读不了的技巧文件：%s", exc)
    _cache[root] = (current, skills)
    return list(skills)


def render(skills: list[Skill]) -> str:
    """把每个文件全文拼起来，标题各降两级（# 变 ###，## 变 ####，### 变 #####）：
    提示词里自己有 ## 小标题，不降级的话技巧文件的标题会和提示词的小标题混在同一个层级里。"""
    return "\n\n".join(_HEADING.sub(r"\1## ", s.text) for s in skills)
