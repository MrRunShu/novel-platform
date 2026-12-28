"""聊天里用 Skill 的两样工具。AI 自己取来看，和作者嘴上指定，都算这本书加载了它；作者指定的，这一轮另外强调要用上。

一个开着的都没有，就没有这两样，给模型的工具和没装时一样。作者已经打「/」指定了的，read_skill 只取它们的参考文件；
他又嘴上说了别的，照样用 choose_skill 指定上，两种都算。
"""

from langchain_core.tools import BaseTool

from novel_platform import outline
from novel_platform.chat import spoken
from novel_platform.chat.work_tools import ToolContext, event
from novel_platform.errors import InvalidInput
from novel_platform.userskills import chosen
from novel_platform.userskills.book import AUTHOR
from novel_platform.userskills.offer import Offer, tamed
from novel_platform.userskills.store import Shelf, same_name
from novel_platform.world import opening
from novel_platform.writing import rework
from novel_platform.writing.write_chapter import KIND as WRITE

CHAT_ROLE = "chat_system"  # 聊天的提示词名
_ALSO_MOST = 40
_USES = (opening.KIND, outline.KIND, WRITE, rework.KIND)  # 会用到 Skill 的几种活


def off_note(shelf: Shelf, said: str) -> str:
    """他这句话里提到了停用着的 Skill，说给聊天 AI 听的一行；没提到是空串。"""
    off = [x["name"] for x in shelf.listing() if not x["on"]]
    if not (named := spoken.mentioned(said, off)):
        return ""
    return (
        f"他这句话里提到的 Skill「{'」「'.join(named)}」停用着，这次用不了。"
        "他要是想用它，告诉他先在「设置 → Skill」里打开，不要说已经用上了。"
    )


def also_note(offer: Offer, shelf: Shelf) -> str:
    """跟在 Skill 那一段后面，只有聊天要的两句：这本书一直带着的，他说不用了该怎么办；已经指定了的时候，另外还有哪几个可以指定：
    他打「/」指定一个、嘴上又说一个时，AI 要认得出说的是谁。没有是空串。"""
    picked, loaded = {x["id"] for x in chosen.current()}, offer.loaded()
    told = []
    if loaded:
        names = "、".join(tamed(x["name"]) for x in loaded)
        told.append(
            f"这本书一直带着的 Skill：{names}。他说以后不用哪一个了，你去不掉：请他在「设置 → Skill」的「这本书在用」里去掉。"
        )
    rest = [x for x in shelf.enabled() if x["id"] not in picked and all(x["id"] != y["id"] for y in loaded)]
    if picked and rest:
        names = "、".join(tamed(x["name"]) for x in shelf.lately(rest)[:_ALSO_MOST])
        told.append(
            f"另外还开着的 Skill：{names}。他这句话里嘴上说了还要用哪一个，先用 choose_skill 指定上；没说就不用管。"
            "没指定上的，照实告诉他没有用上。"
        )
    return "\n".join(told)


def skill_tools(ctx: ToolContext) -> list[BaseTool]:
    offer = ctx.offer
    if offer is None:
        return []
    shelf = ctx.service.skills
    picked = {x["id"] for x in chosen.current()}

    @ctx.tool("没取到", looks=True)
    def read_skill(name: str, file: str = ""):
        """取一份写作方法的全文，你自己回话时参考。name 照抄名单上、或作者指定的那个名字；file 不填是正文，要看它带的参考文件才填文件名。
        作者说了要用哪一个的，不用这个，用 choose_skill。"""
        text = offer.read(CHAT_ROLE, name, file)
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
        rows = {x["id"]: x for x in ctx.service.book_skills.rows(ctx.novel_id)}
        had = rows.get(found["id"])
        if had and had["dropped"] and not spoken.asks_for(ctx.said, found["name"]):
            raise InvalidInput(
                f"「{found['name']}」他从这本书去掉过，这句话里没有明说要用回它。先问他一句，不要替他加回来"
            )
        skill, now = shelf.pick(found["id"]), {x["id"] for x in chosen.current()}
        if len(now | {skill["id"]}) > chosen.MOST:
            raise InvalidInput(f"一句话最多指定 {chosen.MOST} 个，「{skill['name']}」没有用上，照实跟他说")
        late = "、".join(f"「{label}」" for kind, label in chosen.without(skill["id"]) if kind in _USES)
        chosen.choose(skill)
        ctx.service.book_skills.load(ctx.novel_id, skill["id"], AUTHOR)
        told = f"这一轮照「{skill['name']}」来，后面起草、写、改都会带上它，以后这本书也一直带着；它的全文已经给你了。"
        if late and not (had and not had["dropped"]):
            told += (
                f"刚才已经开始的{late}，正在做的这一步没有带上它，后面用得上的步骤会带上。照实跟他说；"
                "这一步也要照它来就得重来，问他要不要。"
            )
        return told, [event("skill_used", names=[skill["name"]], chosen=skill)]

    more = any(x["id"] not in picked for x in shelf.enabled())
    return [*([read_skill] if offer.can_read(CHAT_ROLE) else []), *([choose_skill] if more else [])]
