"""专门起草卷纲：用一次干净上下文的模型调用来写。调用方只说作者要什么；材料怎么拼、检索哪些技巧、回复合不合格都在这里。
这里只出稿，不写库。"""

from pathlib import Path

from langchain_core.language_models import BaseChatModel

from novel_platform.errors import AgentOutputError
from novel_platform.llm import context
from novel_platform.llm.client import ask
from novel_platform.llm.parsing import parse_outline_draft
from novel_platform.skills import retrieve
from novel_platform.storage import mdsections, novels, setting_view, timeline, volumestore

_BLOCK = "起草"
_SCENE_LINES = "节名用二级标题（##）。“主线”一节每一步单独一行，用“- ”开头。"


def title_of(root: Path, novel_id: str, volume_id: str) -> str:
    """这份稿给作者看的叫法。"""
    return f"卷「{mdsections.volume_label(volumestore.read_volume(root, novel_id, volume_id)['name'])}」的卷纲"


def draft(
    root: Path,
    novel_id: str,
    volume_id: str,
    model: BaseChatModel,
    spec: str,
    *,
    brief: str,
    said: list[str],
    previous: str = "",
) -> str:
    """出一份卷纲稿。spec 是卷纲各节的写法说明；previous 是还没写进库的上一稿，没有就拿库里现在的内容当现稿。
    回复格式不合格重问一次。"""
    meta = novels.get_meta(root, novel_id)
    with novels.session(root, novel_id) as s:
        view = setting_view.read(s, setting_view.PLAN, timeline.so_far(s))
    material = context.draft_input(
        what=title_of(root, novel_id, volume_id),
        spec=f"{spec}\n{_SCENE_LINES}",
        brief=brief,
        said=said,
        book=context.book_line(meta),
        settings=view.text([x["ref"] for x in view.roster()]),
        current=previous or volumestore.read_outline(root, novel_id, volume_id),
    )
    # 检索文字用作者的要求和话，不用 material 的开头：那里是固定的写法说明，检索会对这本书不敏感
    query = retrieve.make_query("起草卷纲", tags=meta["tags"], fields=[("要求", brief), ("作者的话", "\n".join(said))])
    if skills := retrieve.skills_text(query):
        material = f"## 要照做的写作技巧\n{skills}\n\n{material}"  # 技巧在前：和别处一致，会变的任务文字放后面

    def parse(reply: str) -> str:
        text = reply.strip()
        if text.startswith("```") and text.endswith("```"):  # 模型偶尔把整份包进代码块
            text = text[3:-3].partition("\n")[2].strip()
        if not text:
            raise AgentOutputError("正文是空的")
        return parse_outline_draft(text)

    return ask(model, "draft_outline", material, parse, format_retries=1, block=_BLOCK)
