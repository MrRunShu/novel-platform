"""卡、卷、章的文字怎么读、怎么改：标题和怎么称呼、章文件的格式、卡纲卷纲按名字取节、换节、去节。全是纯函数，不碰库。"""

import re

from novel_platform.errors import InvalidInput

_PREVIEW_MAX = 120
UNNAMED_VOLUME = "未命名的卷"


def card_title(body: str) -> str:
    """正文第一个非空行去掉行首 # 和空白。标题的约定只在这一处定义，模型提示和前端列表都用它，别处不要各写一份。"""
    for line in body.split("\n"):
        line = line.strip()
        if line:
            return line.lstrip("#").lstrip()
    return ""


def has_content(text: str) -> bool:
    """去掉标题行（以 # 开头）和空白后还有文字。"""
    return any(line.strip() and not line.lstrip().startswith("#") for line in text.splitlines())


def volume_label(name: str) -> str:
    """要单独称呼一卷时怎么叫：只用名字，不写"第几卷"；没起名的叫"未命名的卷"。"""
    return name or UNNAMED_VOLUME


def one_line(title: str) -> str:
    return title.replace("\r\n", " ").replace("\n", " ").replace("\r", " ")  # 标题只占一行


def chapter_text(title: str, body: str) -> str:
    """章文件（和 ref 里章的文本）的格式："# 标题"、空行、正文。状态在库里，不在文本里。"""
    return f"# {one_line(title)}\n\n{body}"


def parse_chapter_text(text: str) -> tuple[str, str]:
    """chapter_text 的逆：(标题, 正文)。没有标题行就整篇当正文；开头的 --- 也只是正文。"""
    if not text.startswith("# "):  # 用户手改过，没有标题行：整个文件当正文
        return "", text
    first, _, rest = text.partition("\n")
    if rest.startswith("\n"):  # 标题后紧跟的那个空行不算正文
        rest = rest[1:]
    return first[2:], rest


def _squash(text: str, limit: int = _PREVIEW_MAX) -> str:
    """压成单行空白，超长截断。"""
    text = " ".join(text.split())
    return text[:limit] + "…" if len(text) > limit else text


def _split_sections(text: str) -> tuple[str, list[tuple[str, str]]]:
    """(第一个 ## 之前的文字, [(## 标题行, 这一节的正文)])。切节只在这一处，预览和取节、去节都用它。"""
    parts = re.split(r"^(## .*)$", text, flags=re.MULTILINE)
    return parts[0], list(zip(parts[1::2], parts[2::2]))


def _without_title(body: str) -> str:
    lines = body.strip().split("\n")
    if lines and lines[0].startswith("# "):
        lines = lines[1:]
    return "\n".join(lines).strip()


def _core_raw(text: str) -> str:
    """已去掉标题行的正文里"核心"的原文：第一个 ## 之前有文字就用它（没有 ## 时取第一段），
    否则用第一个 ## 小节的正文（所以卡纲的"核心"必须是第一节）。"""
    lead, sections = _split_sections(text)
    if not sections:
        return text.split("\n\n")[0]
    return lead if lead.strip() else sections[0][1]


def core_text(body: str) -> str:
    """ "核心"的完整内容压成单行、不截断（控制台显示和改写用）。"""
    return " ".join(_core_raw(_without_title(body)).split())


def core_preview(body: str) -> str:
    """故事卡和卷纲的"核心"一行（core_text 再截断）。卡列表、卡详情、卷纲接口都用它，别处不要再写一份。"""
    return _squash(_core_raw(_without_title(body)))


def with_core(body: str, new_core: str) -> str:
    """把卡纲"核心"换成 new_core，其余原样；new_core 压成单行，免得里面的空行或 ## 改变分节。"""
    if not (core := " ".join(new_core.split())):
        raise InvalidInput("核心不能为空")
    stripped = body.strip()
    title = stripped.split("\n", 1)[0] if stripped.startswith("# ") else ""
    text = _without_title(body)
    lead, sections = _split_sections(text)
    tail = "".join(h + t for h, t in sections)
    if not sections:
        rest = "\n\n".join([core, *text.split("\n\n")[1:]])
    elif lead.strip():
        rest = f"{core}\n\n{tail}"
    else:
        rest = f"{sections[0][0]}\n\n{core}\n\n" + "".join(h + t for h, t in sections[1:])
    return "\n\n".join(x for x in (title, rest.strip()) if x) + "\n"


STORY_SECTION, WHY_SECTION = "故事介绍", "为什么这样写"  # 卡纲里这两节的标题（提示词 chat_card.md 里写的同名）
_STORY_PREVIEW_MAX = 400  # 预览框最多四行，再长界面也只显示前四行


AI_SUGGESTED = "（✦ AI 建议）"  # 卷纲里 AI 自己补写的节，标题后面带这个后缀；程序按标题找节时先去掉它（前端渲染成小标）


def _heading_name(heading: str) -> str:
    """ "## 标题（✦ AI 建议）" 的标题名：去掉 ## 和 AI 建议的后缀。"""
    return heading[3:].strip().removesuffix(AI_SUGGESTED).strip()


def section_text(body: str, title: str) -> str:
    """卡纲、卷纲里名为 title 的那一节的正文（去首尾空白）；标题后带"（✦ AI 建议）"也算；没有这一节是空串。"""
    for heading, text in _split_sections(_without_title(body))[1]:
        if _heading_name(heading) == title:
            return text.strip()
    return ""


def story_preview(body: str) -> str:
    """ "故事介绍"节压成单行的预览；旧卡没有这一节是空串。"""
    return _squash(section_text(body, STORY_SECTION), _STORY_PREVIEW_MAX)


def without_section(body: str, title: str) -> str:
    """卡纲去掉名为 title 的那一节（连标题行）；没有这一节原样返回。展开页另有独立小块显示"为什么这样写"，
    正文里就不再重复它。"""
    lead, sections = _split_sections(body)
    kept = [(h, t) for h, t in sections if h[3:].strip() != title]
    if len(kept) == len(sections):
        return body
    return (lead + "".join(h + t for h, t in kept)).strip()


def with_section(body: str, title: str, text: str) -> str:
    """卡纲里名为 title 的那一节换成 text（与 without_section 对称）；没有这一节就追加在最后。"""
    lead, sections = _split_sections(body)
    text = text.strip()
    if not any(_heading_name(h) == title for h, _ in sections):
        return f"{body.rstrip()}\n\n## {title}\n\n{text}"
    swapped = ((h, f"\n\n{text}\n\n" if _heading_name(h) == title else t) for h, t in sections)
    return (lead + "".join(h + t for h, t in swapped)).strip()
