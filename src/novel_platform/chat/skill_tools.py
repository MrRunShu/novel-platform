"""聊天里用 Skill 的两样工具。AI 自己取来看，和作者嘴上指定，是两回事：看一眼不等于作者要用它。

一个开着的都没有，就没有这两样，给模型的工具和没装时一样。作者已经打「/」指定了的，只剩取它的参考文件这一样。
"""

from langchain_core.tools import BaseTool

from novel_platform import outline
from novel_platform.chat import spoken
from novel_platform.chat.work_tools import ToolContext, event
from novel_platform.errors import InvalidInput
from novel_platform.userskills import chosen
from novel_platform.userskills.store import Shelf, same_name
from novel_platform.writing import rework
from novel_platform.writing.write_chapter import KIND as WRITE

_USES = (outline.KIND, WRITE, rework.KIND)  # 会用到 Skill 的几种活


def off_note(shelf: Shelf, said: str) -> str:
    """他这句话里提到了停用着的 Skill，说给聊天 AI 听的一行；没提到是空串。"""
    off = [x["name"] for x in shelf.listing() if not x["on"]]
    if not (named := spoken.mentioned(said, off)):
        return ""
    return (
        f"他这句话里提到的 Skill「{'」「'.join(named)}」停用着，这次用不了。"
        "他要是想用它，告诉他先在「设置 → Skill」里打开，不要说已经用上了。"
    )


def skill_tools(ctx: ToolContext) -> list[BaseTool]:
    offer = ctx.offer
    if offer is None or not offer.can_read:
        return []
    shelf = ctx.service.skills

    @ctx.tool("没取到")
    def read_skill(name: str, file: str = ""):
        """取一份写作方法的全文，你自己回话时参考。name 照抄名单上、或作者指定的那个名字；file 不填是正文，要看它带的参考文件才填文件名。
        作者说了要用哪一个的，不用这个，用 choose_skill。"""
        text = offer.read(name, file)
        return text, [event("skill_used", names=[shelf.named(name)["name"]])]

    @ctx.tool("没用上")
    def choose_skill(name: str, words: str):
        """作者嘴上说了要用哪一个 Skill（「用听雪那个」）时用，这一轮后面起草、写正文、改正文都照它；先用它，再用别的工具开始干活。
        说了好几个的，一个一个来。他没说要用，不要用这个；听不准是哪一个，先问他。name 照抄名单上的名字；words：他这句话里说要用它的那几个字，照抄。"""
        every = shelf.listing()
        heard = spoken.named(words, ctx.said, [x["name"] for x in every], "用哪个 Skill")
        if not heard:
            on = "、".join(x["name"] for x in every if x["on"])
            raise InvalidInput(f"他说的「{words}」对不上装着的哪一个，先问他。现在开着的有：{on}")
        if len(heard) > 1:
            raise InvalidInput(f"他说的「{words}」像好几个：{'、'.join(heard)}。先问他要哪一个")
        found = next(x for x in every if x["name"] == heard[0])
        if not same_name(name, found["name"]):
            raise InvalidInput(f"他说的是「{found['name']}」，不是「{name}」")
        skill = shelf.pick(found["id"])
        late = "、".join(f"「{label}」" for kind, label in chosen.without(skill["id"]) if kind in _USES)
        chosen.choose(skill)
        shelf.touch(skill["id"])
        told = f"这一轮照「{skill['name']}」来，后面起草、写、改都会带上它；它的全文已经给你了。"
        if late:
            told += f"刚才已经开始的{late}没有带上它：照实跟他说，要带上就得重来，问他要不要。"
        return told, [event("skill_used", names=[skill["name"]], chosen=skill)]

    return [read_skill, choose_skill] if offer.has_roster else [read_skill]
