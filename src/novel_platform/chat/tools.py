"""聊天 agent 的工具。每个工具都返回 (给模型看的文本, UI 事件列表)：事件放在 ToolMessage.artifact 里，
聊天流和刷新页面后的历史都从那里读，不另开一条通道。

参数错误（ref 不合法、对象不存在、内容不合格）一律变成中文文本回给模型让它自己改，不抛异常。
卷纲的头一版走起草（draft_outline 出稿、save_draft 原样写入）：还空着时 edit_content 在这里拒绝。
设定、人物、力量体系的每个写入工具都有 idea：作者让写的直接生效、能撤，算作者改的；AI 自己的主意存成待确认，作者点头才算。
作者点了停止之后，任何工具都不再做事（build_tools 末尾统一包一层）。
返回给模型的话不断言页面上发生了什么：工具只存数据、发事件，页面显示与否这里看不到。
ask_user 只做校验和出卡（事件 card）：聊天循环见到这个事件就停下等作者，结果留到作者回答时由 card_answer 给出。
draft_outline、save_draft、ask_user 要看对话：参数 state 由聊天循环传，不在给模型的参数表里。
"""

import json
import threading
import uuid
from dataclasses import dataclass
from functools import wraps
from pathlib import Path
from typing import Annotated, Callable, Literal, Optional

from langchain_core.tools import BaseTool, InjectedToolArg, InjectedToolCallId, tool
from sqlalchemy.orm import Session

from novel_platform.chat import memory
from novel_platform.chat.question_card import answered_lines
from novel_platform.errors import InvalidInput, NotFound, NovelPlatformError
from novel_platform.llm import context
from novel_platform.llm.parsing import Card
from novel_platform.next_step import ACTIONS, NO_PLANNED_CHAPTERS, planned_left
from novel_platform.planning import drafting
from novel_platform.skills import library, retrieve
from novel_platform.storage import (
    abilities,
    changes,
    chapterstore,
    characters,
    entries,
    ids,
    kinds,
    lines,
    mdsections,
    novels,
    refs,
    setting_changes,
    setting_edit,
    volumestore,
)
from novel_platform.storage import setting_fields as fields
from novel_platform.storage.models import Character

_RESPONSE = "content_and_artifact"
# 所有"没做成"的回话都用这个开头：模型一眼认得出失败了、库里没变，不会对作者说成已保存
_NOT_DONE = "失败，库里什么都没改："
_STOPPED = f"{_NOT_DONE}作者点了停止，这一步没有执行。"
_ONE_CARD = f"{_NOT_DONE}没弹出卡：一次只能弹一张卡。等作者答完前一张，再决定还要不要问。"
START_WRITING_HINT = (
    "下一步：章表已经存进这张卡，页面上应当有一张建议卡列着每章一行和终点（页面显示与否你看不到）；"
    "让作者看一眼，没问题就点建议卡上的“采纳”，不满意可以点“拒绝”（拒绝会还原成规划前的样子）。"
    "想细改章表时才需要进聚焦模式（卡纲右上角），这只是可选项。"
)
_DEFAULT_SECONDARY = "先看看"  # 和 next_step 的确认卡一致
_DRAFT_FIRST = "这一卷还没有卷纲，头一版要专门起草：用 draft_outline 出稿给作者看，他认可后用 save_draft 写进去。"
_PERSON_KIND = "人物"
_IDEA_SAVED = "已存成待确认的，作者点头才算数：告诉他你提了什么，不要说已经改了。"


@dataclass(frozen=True)
class ChatToolContext:
    root: Path
    novel_id: str
    plan_card: Optional[Callable[[str], dict]] = (
        None  # 卡页才有：给这张卡规划章表（参数是作者的意见原话，可为空串），返回 {chapters, summary}
    )
    propose_lines: Callable[[list, list], dict] | None = (
        None  # 卡页才有：给这张卡提线（参数是 new_lines、attach），返回 cardplan.propose_lines 的结果
    )
    outline_volume: str = ""  # 整卷页才有：这一卷的 id，set_volume_notes 写它的基调和涉及的线
    skill_tool: bool = False  # 这个对话有没有 find_skills（按话题搜写作技巧）
    draft: Callable[[str, str, list[str], str], str] | None = (
        None  # 专门起草卷纲：(卷 id, 要求, 作者原话, 上一稿) -> 稿子全文；给了才有 draft_outline、save_draft
    )
    question_cards: bool = True  # 世界观页是 False：问题用文字问，不弹问题卡
    may_act: Callable[[], bool] = lambda: True  # 每个工具执行前问一句：作者点了停止就返回 False
    think: Callable[[list, str], tuple[str, dict]] | None = (
        None  # 世界观页才有：作者答了卡之后想一次，(这之前的消息, 回答) -> (思考，没想成是空串, 给页面的事件)
    )
    emit: Callable[[dict], object] = lambda event: None  # 事情做完之前就要让页面知道的事件从这里发


# 受限的工具：(工具名, 这个页面能不能用, 在哪能用)。工具清单不管在哪个页面都一样（固定顺序、说明不变）：
# 工具说明在请求里排在对话历史前面，清单一变历史就整段缓存不上。不能用的照样给，调了只回一句"用不了"。
_RESTRICTED: tuple[tuple[str, Callable[["ChatToolContext"], bool], str], ...] = (
    ("draft_outline", lambda ctx: ctx.draft is not None, "聊天对话里"),
    ("save_draft", lambda ctx: ctx.draft is not None, "聊天对话里"),
    ("plan_card_chapters", lambda ctx: ctx.plan_card is not None, "故事卡页"),
    ("propose_lines", lambda ctx: ctx.propose_lines is not None, "故事卡页"),
    ("set_volume_notes", lambda ctx: bool(ctx.outline_volume), "整卷页"),
    ("find_skills", lambda ctx: ctx.skill_tool, "聊天对话里"),
)


def _only_in(place: str) -> str:
    return f"只在{place}能用"


def unusable_here(ctx: "ChatToolContext") -> set[str]:
    """这个页面用不了的工具名（按 _RESTRICTED 判断）。"""
    return {name for name, usable, _ in _RESTRICTED if not usable(ctx)}


def _refusing(func: Callable, name: str, place: str) -> Callable:
    @wraps(func)  # 保住签名：langchain 靠它认出要注入的参数
    def run(*args, **kwargs):
        return f"{_NOT_DONE}这个页面用不了 {name}：{_only_in(place)}。不要再调它，按现在的页面做", []

    return run


def _event(name: str, /, **data) -> dict:  # name 仅限位置参数：事件数据里自己有 name 字段
    return {"event": name, "data": data}


def _question_payload(card: Optional[Card]) -> dict:
    if card is None:
        raise InvalidInput("type 是 question 时必须给 card")
    return {"type": "question", "card": card.model_dump(), "source": "chat"}


def _check_confirm(ctx: ChatToolContext, text: str, primary_label: str, action: str, target: str) -> None:
    if not (text.strip() and primary_label.strip() and action):
        raise InvalidInput("type 是 confirm 时必须给 text、primary_label 和 primary_action")
    if action == "goto" and not target.startswith(f"#/n/{ctx.novel_id}/"):
        raise InvalidInput(f"goto 的 target 要是页面路由，形如 #/n/{ctx.novel_id}/volume/<卷id>")
    if action == "write_chapter":
        _card_ref(ctx, target)


def card_payload(args: dict) -> dict:
    """ask_user 的参数 -> 给页面的卡（不带 id）。出卡和刷新页面后重画都从这里来；参数不成一张卡时抛异常。"""
    if args["type"] == "question":
        card = args.get("card")
        return _question_payload(None if card is None else Card.model_validate(card))
    action, target = args.get("primary_action") or "", args.get("target", "")
    primary = {"label": args.get("primary_label", "").strip(), "action": action}
    if target:
        primary["target"] = target
    secondary = {"label": args.get("secondary_label", "").strip() or _DEFAULT_SECONDARY, "action": "dismiss"}
    text = args.get("text", "").strip()
    return {"type": "confirm", "text": text, "primary": primary, "secondary": secondary, "source": "chat"}


def _card_ref(ctx: ChatToolContext, card: str) -> None:
    """card 必须是已存在的故事卡的 ref。"""
    if refs.parse_ref(card).kind != "card":
        raise InvalidInput(f"需要故事卡的 ref（card:<卡id>）：{card!r}")
    if not refs.ref_exists(ctx.root, ctx.novel_id, card):
        raise NotFound("找不到这张故事卡")


def answer_text(payload: dict, answer) -> str:
    """作者对卡的回答（question：{'answers': …} 或 {'skip': True}；confirm：'primary' / 'secondary'），整理成给模型看的一段话。"""
    if payload["type"] == "question":
        lines = [f"- {line}" for line in answered_lines(payload["card"], answer.get("answers", {}))]
        if not lines:
            return "作者跳过了这张问题卡，没有回答。"
        return "作者的回答：\n" + "\n".join(lines)
    chosen = payload["primary"] if answer == "primary" else payload["secondary"]
    note = (
        "这个按钮的动作交给页面去做，做没做成你看不到；你不用再做一遍，也不要说已经完成。"
        if answer == "primary"
        else ""
    )
    return f"作者点了「{chosen['label']}」。{note}".strip()


def card_answer(ctx: ChatToolContext, messages: list, payload: dict, answer) -> tuple[str, list[dict]]:
    """作者答了卡：(ask_user 的工具返回, 事件)。messages 是到现在为止的对话。要先想后答的页面在这里想一次，
    思考接在返回里。"""
    said = answer_text(payload, answer)
    if ctx.think is None:
        return said, []
    ctx.emit(_event("thinking"))  # 想完之前页面收不到别的事件，要另外告诉它在想
    thought, shown = ctx.think(messages, said)
    return context.with_card_thought(said, thought) if thought else said, [shown]


def _first_ask(messages: list, tool_call_id: str) -> bool:
    """这个调用是不是本轮模型回复里的第一个 ask_user：只有第一个能弹卡（两张卡同时停住，页面只画得出一张）。"""
    calls = next((m.tool_calls for m in reversed(messages) if getattr(m, "tool_calls", None)), [])
    asks = [c["id"] for c in calls if c["name"] == "ask_user"]
    return not asks or asks[0] == tool_call_id


def _stoppable(func: Callable, may_act: Callable[[], bool]) -> Callable:
    @wraps(func)  # 保住签名：langchain 靠它认出要注入的参数
    def run(*args, **kwargs):
        return func(*args, **kwargs) if may_act() else (_STOPPED, [])

    return run


def build_tools(ctx: ChatToolContext) -> list[BaseTool]:
    root, novel_id = ctx.root, ctx.novel_id

    def failed(what: str, exc: Exception):
        # 重试提示只给模型：作者在界面上看不到 id，存储层的文案因此不能带它
        if isinstance(exc, ids.BadId):
            reason = f"{exc}：id 应是 {ids.ID_LEN} 位小写字母和数字；请原样复制上下文里括号内的 ref 重试"
        elif isinstance(exc, NotFound):
            reason = f"{exc}（格式对，但库里没有这个对象；请原样复制上下文里括号内的 ref 重试）"
        else:
            reason = str(exc)
        return f"{_NOT_DONE}{what}：{reason}", []

    @tool(response_format=_RESPONSE)
    def read_content(ref: str):
        """读一份内容的全文。ref 从上下文的括号里原样抄：设定 entry:…、人物 person:…、力量体系 system:…、线 line:…、
        卷纲 outline:…、故事卡 card:…、章 chapter:…。"""
        try:
            parsed = refs.parse_ref(ref)
            if parsed.kind == fields.SYSTEM:  # 改它要用里面的 id
                return json.dumps(_system(parsed.parts[0]), ensure_ascii=False, indent=1), []
            if parsed.kind == refs.LINE and lines.read_line(root, novel_id, parsed.parts[0])["state"] != "":
                raise NotFound("找不到这条线")  # 待确认的线是 AI 自己提的，作者还没认
            return refs.read_ref(root, novel_id, ref), []
        except (InvalidInput, NotFound) as exc:
            return failed(f"读不了 {ref}", exc)

    def _system(system_id: str) -> dict:
        found = [x for x in abilities.get_abilities(root, novel_id)["systems"] if x["id"] == system_id]
        if not found:
            raise NotFound("找不到这套力量体系")
        return found[0]

    def write_content(ref: str, new_text: str, summary: str):
        """改一份已有内容的写入路径：edit_content 和 save_draft 共用。"""
        try:
            kind, parts = refs.parse_ref(ref)
            if kind == "chapter":
                status = chapterstore.read_chapter(root, novel_id, parts[0])["status"]
                if status == chapterstore.PLANNED:
                    raise InvalidInput(f"{refs.NOT_WRITTEN}，没有内容可改；要写这一章用 start_write_chapter")
                if status == chapterstore.PARTIAL:
                    raise InvalidInput("这一章还没写完，请用 start_write_chapter 让作者去写章页接着写")
                if not mdsections.parse_chapter_text(new_text)[1].strip():
                    raise InvalidInput("new_text 去掉标题行后正文是空的，章不能改成空")
            summary = summary.strip() or f"修改了 {ref}"
            change_id = changes.apply_write(root, novel_id, ref, new_text, "ai", summary=summary)
        except (InvalidInput, NotFound) as exc:
            return failed(f"没改成 {ref}", exc)
        return f"已改：{summary}", [_event("changed", change_id=change_id, ref=ref, summary=summary)]

    @tool(response_format=_RESPONSE)
    def edit_content(ref: str, new_text: str, summary: str):
        """改一份已有的卷纲、故事卡或章并立刻存下，作者可撤销。new_text 是改完后的完整全文；summary 一句话说清改了什么。
        没写完的章不能改，要接着写用 start_write_chapter。设定、人物用 save_setting。"""
        try:
            kind, parts = refs.parse_ref(ref)
            empty = kind == "outline" and not mdsections.has_content(volumestore.read_outline(root, novel_id, parts[0]))
        except (InvalidInput, NotFound) as exc:
            return failed(f"没改成 {ref}", exc)
        if empty and ctx.draft is not None:
            return f"{_NOT_DONE}没改成 {ref}：{_DRAFT_FIRST}", []
        return write_content(ref, new_text, summary)

    # ---- 设定、人物、力量体系 ----

    def save(summary: str, idea: bool, work: Callable[[Session], str]):
        """work 写库并返回动的是哪样东西的引用；整件算一次能撤的改动，idea 之外的都算作者改的。"""
        try:
            with changes.editing(root, novel_id, by_author=not idea, summary=summary) as (s, change):
                before = setting_edit.waiting(s)
                change.target = ref = work(s)
                taken = [said for i, said in before.items() if i not in setting_edit.waiting(s)]
        except (InvalidInput, NotFound) as exc:
            return failed("没存成", exc)
        at = f"（{ref}）" if ref else ""
        if idea:
            return f"{_IDEA_SAVED}{at}", [_event("proposed", points=[summary])]
        also = f"。原来等他点头的这几处也算他收下了，告诉他：{'；'.join(taken)}" if taken else ""
        return f"已改：{summary}{at}{also}", [_event("changed", change_id=change.id, ref=ref, summary=summary)]

    def chapter_id(ref: str) -> str:
        parsed = refs.parse_ref(ref)
        if parsed.kind != "chapter":
            raise InvalidInput("chapter 要填章的 ref（chapter:…）")
        return parsed.parts[0]

    @tool(response_format=_RESPONSE)
    def save_setting(target: str, cells: dict, summary: str, chapter: str = "", idea: bool = False):
        """建或改一条设定、一个人物。target：要改的 ref；新建填种类的名字，人物填「人物」。cells 只写要变的格子，没写的不动。
        设定的格子：name、intro（一句话）、rules（小规则，一组短句，整组换）、tags、links（关联的 ref）、later（以后的打算）、
        happened（发生在什么时候，历史用）、spare（备用，true 就先收起来）。
        人物的格子：name、tier（主角、主要人物、次要人物、工具人）、intro（一句话名片）、main（主要归属，势力的 ref）、others（其他归属）、
        tags（性格）、manner（办事方式）、identity（身份和经历）、stance（立场）、last_resort（底牌）、secret（秘密）、later。
        chapter：故事写到某一章才变成这样的，填那一章的 ref；本来就是这样、或原来写错了，不填。
        idea：作者让你写的不填；你自己的主意填 true，等他点头。"""

        def work(s: Session) -> str:
            rules = cells.get("rules")
            rest = {cell: x for cell, x in cells.items() if cell != "rules"}
            if not cells:
                raise InvalidInput("cells 是空的，没写要改什么")
            if ":" not in target:
                return _create(s, target, rest, rules, chapter_id(chapter) if chapter else None, idea)
            if chapter:
                if rules is not None:
                    raise InvalidInput("小规则不能记成从哪一章起变的，直接改")
                for cell, value in rest.items():
                    setting_changes.add(s, target, cell, chapter_id(chapter), value=value, pending=idea)
            elif idea:
                setting_edit.propose(s, target, rest, rules=rules)
            else:
                setting_edit.edit(s, target, rest)
                if rules is not None:
                    entries.save_rules(s, ids.id_of(target), entries.matched(s, ids.id_of(target), rules))
            return target

        return save(summary, idea, work)

    def _create(s: Session, kind: str, cells: dict, rules: list | None, born: str | None, idea: bool) -> str:
        made = {**cells, "born": born, "pending": idea, "source": "ai" if idea else "self"}
        if kind == _PERSON_KIND:
            if rules:
                raise InvalidInput("人物没有小规则")
            return ids.make_ref(fields.PERSON, characters.create(s, made.pop("name", ""), **made))
        known = {k["name"]: k["id"] for k in kinds.list_kinds(s)}
        if kind not in known:
            raise InvalidInput(f"没有「{kind}」这个种类；现在有：{'、'.join(known)}、人物。要加新种类用 add_kind")
        entry_id = entries.create(s, known[kind], made.pop("name", ""), rules=rules or [], **made)
        return ids.make_ref(fields.ENTRY, entry_id)

    @tool(response_format=_RESPONSE)
    def add_kind(name: str, purpose: str):
        """作者想加一类现有种类装不下的设定时（例：歌谣）加一个种类。purpose 一句话说它装什么。"""
        return save(f"加了一个种类：{name}", False, lambda s: ids.make_ref("kind", kinds.create(s, name, purpose)))

    @tool(response_format=_RESPONSE)
    def save_item(
        person: str,
        column: Literal[fields.ABILITY, fields.STATE, fields.RESOURCE, fields.RELATION],
        name: str,
        summary: str,
        value: str = "",
        grade: str = "",
        amount: Optional[float] = None,
        unit: str = "",
        good: Optional[bool] = None,
        ended: bool = False,
        chapter: str = "",
        idea: bool = False,
    ):
        """给一个人物加、改一样能力、状态、资源或关系。person 是人物的 ref；name 是哪一样，关系填对方的 ref。
        value：现在怎么样（能力到哪一级、关系成了什么）；grade：能力是力量体系里的一项时填 体系id/项id/项id，末尾可以再接等级数字；amount、unit：资源一共有多少；good：状态有利填 true，不利填 false；
        ended：从 chapter 起没有了。chapter、idea 同 save_setting。"""

        def work(s: Session) -> str:
            who = ids.id_of(person) if isinstance(fields.target(s, person), Character) else ""
            if not who:
                raise InvalidInput("person 要填人物的 ref（person:…）")
            what = refs.parse_ref(name).parts[0] if column == fields.RELATION else name
            power = (
                [float(x) if x.isdigit() and len(x) < ids.ID_LEN else x for x in grade.split("/")] if grade else None
            )
            said = {"value": value or None, "power": power, "good": good}
            said = {cell: x for cell, x in said.items() if x is not None}
            item = characters.find_item(s, who, column, what)
            if chapter or item is None:
                place = chapter_id(chapter) if chapter else setting_changes.OPENING
                more = {"ended": True} if ended else {}
                characters.record(s, who, column, what, place, unit=unit, amount=amount, pending=idea, **said, **more)
            elif idea or ended:
                raise InvalidInput("他已经有这一样了，要写明从哪一章起变（chapter）")
            else:
                characters.overwrite(s, item, **said, **({} if amount is None else {"amount": amount}))
            return person

        return save(summary, idea, work)

    @tool(response_format=_RESPONSE)
    def save_system(ops: list[dict], summary: str, idea: bool = False):
        """建或改力量体系。改之前先用 read_content 读它，id 照抄。idea 同 save_setting。ops 按顺序执行，最多 50 条：
        {"op":"add","parent":"root","kind":"system","data":{"name","text","applies_to","layers":[{"name","shared"}],"items":[…]}}
        {"op":"add","parent":体系、层或上一层某一项的 id,"kind":"item"（或 "layer"）,"data":{"name","text","children":[…]}}
        {"op":"set","id":…,"fields":{"name","text"…}}、{"op":"remove","id":…}
        体系最多分四层（例：途径、序列）。有名字的分支、等级各建一项，低一级的在前；只有数字的等级（Lv1～Lv69）才在一项上写
        "range":{"start","end","unit"}。每一项下面都一样的那一层写 "shared":true，内容放那一层的 shared_items。"""

        def work(s: Session) -> str:
            before = {x["id"]: x for x in abilities.read(s)["systems"]}
            if idea:
                abilities.propose(s, summary, ops)
                return ""
            abilities.apply(s, ops)
            touched = [x["id"] for x in abilities.read(s)["systems"] if x != before.get(x["id"])]
            return ids.make_ref(fields.SYSTEM, touched[0]) if touched else ""

        return save(summary, idea, work)

    # ---- 卷纲 ----

    @tool(response_format=_RESPONSE)
    def draft_outline(state: Annotated[dict, InjectedToolArg], volume: str, brief: str):
        """专门起草一卷的卷纲（几十秒）：新写或大改时用。只出稿给作者看，不写进库。volume：outline:<卷id>。
        brief：这次要写成什么样，把和作者聊定的要点、他否掉的、要改哪里写清楚；作者的原话系统会另外带给起草的人。
        对同一卷再调一次就是在上一稿上改。"""
        try:
            parsed = refs.parse_ref(volume)
            if parsed.kind != "outline":
                raise InvalidInput("只有卷纲能起草（outline:<卷id>）")
            title = drafting.title_of(root, novel_id, parsed.parts[0])
            last = memory.open_draft(state["messages"])
            previous = last["text"] if last and last["ref"] == volume else ""
            text = ctx.draft(parsed.parts[0], brief, memory.author_words(state["messages"]), previous)
        except NovelPlatformError as exc:  # 起草是模型调用，它的错误也要如实告诉模型
            return failed("没起草成", exc)
        draft_id = uuid.uuid4().hex[:6]
        return (
            f"稿号 {draft_id}（{title}），还没写进库。稿子作者已经看到了，不要复述，问他行不行或改哪里；"
            "他认可了才用 save_draft。下面是稿子原文，只用来回答他的追问：\n\n" + text,
            [_event("draft", draft_id=draft_id, ref=volume, title=title, text=text)],
        )

    save_lock = threading.Lock()  # 同一条回复里并列的两次 save_draft：记忆里还看不到另一次
    saved_now: set[str] = set()

    @tool(response_format=_RESPONSE)
    def save_draft(state: Annotated[dict, InjectedToolArg], draft_id: str):
        """作者看过并认可了某一稿之后，把它原样写进对应的位置（可撤销）。draft_id 是 draft_outline 返回的稿号。
        同一稿只写一次。"""
        drafts = memory.drafts_in(state["messages"])
        found = drafts.get(draft_id)
        if found is None:
            have = "、".join(f"{i}（{d['title']}）" for i, d in drafts.items()) or "无"
            return f"{_NOT_DONE}没写：没有这个稿号：{draft_id}；这个对话里的稿：{have}", []
        if not found["replied"]:
            return (
                f"{_NOT_DONE}没写：这一稿是这一条回复里刚起草的，作者还没看过；不要对作者说已保存，先问他行不行。",
                [],
            )
        with save_lock:
            if found["saved"] or draft_id in saved_now:
                return f"{_NOT_DONE}没写：这一稿已经写进去过了（{found['title']}）；要改内容直接用 edit_content", []
            text, events = write_content(found["ref"], found["text"], f"按起草稿写了{found['title']}")
            if events:
                saved_now.add(draft_id)
                events[0]["data"]["draft_id"] = draft_id
        return text, events

    @tool(response_format=_RESPONSE)
    def ask_user(
        state: Annotated[dict, InjectedToolArg],
        tool_call_id: Annotated[str, InjectedToolCallId],
        type: Literal["question", "confirm"],
        card: Optional[Card] = None,
        text: str = "",
        primary_label: str = "",
        secondary_label: str = "",
        primary_action: Optional[Literal[ACTIONS]] = None,
        target: str = "",
    ):
        """向作者弹一张卡，作者点完才继续；一次只弹一张，不要和别的工具在同一轮里一起调。
        type=question：弹小问题卡，给 card（questions，每题带选项）。
        type=confirm：弹确认卡，给 text（一段话）、primary_label（主按钮）、可选 secondary_label（次按钮，默认“先看看”）、
        primary_action（goto 跳页面，target 填页面路由；write_chapter 去写章，target 填故事卡 ref；dismiss 只关掉）。"""
        if not _first_ask(state["messages"], tool_call_id):
            return _ONE_CARD, []
        if type == "question" and not ctx.question_cards:
            return f"{_NOT_DONE}这个页面用不了问题卡：要问作者就直接用文字问，一次问一个", []
        try:
            if type == "question":
                payload = _question_payload(card)
            else:
                _check_confirm(ctx, text, primary_label, primary_action or "", target)
                payload = card_payload(
                    {
                        "type": type,
                        "text": text,
                        "primary_label": primary_label,
                        "secondary_label": secondary_label,
                        "primary_action": primary_action,
                        "target": target,
                    },
                )
        except (InvalidInput, NotFound) as exc:
            return failed("没弹出卡", exc)
        return "", [{"event": "card", "data": payload}]

    @tool(response_format=_RESPONSE)
    def start_write_chapter(card: str, idea: str = ""):
        """让作者去写某张故事卡的下一章：只请页面打开写章页，章由写章环节写，不在聊天里写。
        card 是故事卡的 ref（card:卡id）；idea 是作者对这一章的要求，没有就留空。"""
        try:
            _card_ref(ctx, card)
        except (InvalidInput, NotFound) as exc:
            return failed("去不了写章页", exc)
        if not planned_left(ctx.root, ctx.novel_id, card):
            return _NOT_DONE + NO_PLANNED_CHAPTERS, []
        return (
            "已请页面打开这张卡的写章页；打没打开你看不到，只说接下来在写章页写，不要说已经带到或已经开始写。",
            [_event("open_write", card_ref=card, idea=idea.strip())],
        )

    @tool(response_format=_RESPONSE)
    def plan_card_chapters(opinion: str = ""):
        """让 AI 按卡纲给当前这张故事卡规划章表（每章的功能、章末情形，以及终点、人物状态变化）并存下。
        作者要求"重新规划""拆章""规划章节"时用它；只改卡纲文字不会改章表。卡上有写好或写到一半的章时会被拒绝，如实告诉作者。
        opinion：作者对这次规划提的意见，传作者的原话，原样传入，不要改写、不要自己扩写；作者没提意见就不传。"""
        try:
            done = ctx.plan_card(opinion)
        except (InvalidInput, NotFound) as exc:
            return failed("没规划成", exc)
        return (
            f"已规划：{done['summary']}。{START_WRITING_HINT}请把这句话转述给作者。",
            [_event("planned", chapters=done["chapters"])],
        )

    @tool(response_format=_RESPONSE)
    def set_volume_notes(tone: str = "", line_refs: Optional[list[str]] = None, replace_tone: bool = False):
        """写这一卷的“基调”（卷纲页最上面那句大字），把已有的线记为这一卷涉及的线。只给要改的那一项。
        tone：一句话。这一卷已经有基调时，只有作者明确要你改它，才传 replace_tone=true。
        line_refs：线目录里的 ref（只能是已确认的线）；只会加上，不会去掉原来的。"""
        try:
            console = volumestore.read_volume_console(root, novel_id, ctx.outline_volume)
            confirmed = {
                refs.make_ref(refs.LINE, x["id"]): x for x in lines.list_lines(root, novel_id) if x["state"] == ""
            }
            unknown = [r for r in line_refs or [] if r not in confirmed]
            if unknown:
                raise InvalidInput(f"线目录里没有这些已确认的线：{'、'.join(unknown)}")
            fields, done, notes = {}, [], []
            tone = tone.strip()
            if tone and tone != console["tone"]:
                if console["tone"] and not replace_tone:
                    notes.append(f"基调没改：现在写的是「{console['tone']}」，作者要你改才能传 replace_tone=true")
                else:
                    fields["tone"] = tone
                    done.append(f"本卷基调「{tone}」")
            new = [
                confirmed[r] for r in dict.fromkeys(line_refs or []) if confirmed[r]["id"] not in console["line_ids"]
            ]
            if new:
                fields["line_ids"] = [*console["line_ids"], *(x["id"] for x in new)]
                done.append(f"本卷涉及的线加上{'、'.join(x['name'] for x in new)}")
            if fields:
                volumestore.set_volume_console(root, novel_id, ctx.outline_volume, fields)
        except (InvalidInput, NotFound) as exc:
            return failed("没改成", exc)
        what = "；".join(done)
        text = "。".join([f"已改：{what}" if done else "什么都没改", *notes])
        return text, [_event("book_changed", verb="已改", what=what)] if done else []

    @tool(response_format=_RESPONSE)
    def propose_lines(summary: str, new_lines: list[dict] | None = None, attach: list[str] | None = None):
        """给当前这张故事卡提线：作者说"这一章要引入某条线""这张卡要推进某条线"时用。线库里没有的新线放 new_lines
        （每条 {"name": 线名, "role": 这条线最终要到哪里，一句话}）：它们存成待确认的新线，并挂到这张卡，
        作者在聊天卡或卡页控制台的"故事线"里点"采纳"才算数。线库里已有的线放 attach（每条是线名或线目录里的 ref）：
        直接挂到这张卡上（作者随时可摘），已经挂着的不变。重名（含待确认的）、attach 里没有这条线都会报错，改好再提；
        整个调用要么全做要么全不做。summary 一句话说清提了什么。线只在重新规划章表时才会被用上；不要说已经采纳。"""
        try:
            done = ctx.propose_lines(new_lines or [], attach or [])
        except (InvalidInput, NotFound) as exc:
            return failed("没提成", exc)
        notes = []
        if done["created"]:
            notes.append(f"新线（存成待作者确认的）：{'、'.join(done['created'])}，已挂到这张卡")
        if done["attached"]:
            notes.append("已挂到这张卡：" + "、".join(done["attached"]))
        if done["kept"]:
            notes.append("这些线本来就挂在这张卡上：" + "、".join(done["kept"]))
        replan = (
            "线要重新规划章表才会用上它们；告诉作者，由他决定要不要重新规划，不要替他重新规划。"
            if done["replannable"]
            else "这张卡已有写好或写到一半的章，不能重新规划；线只记在卡上，告诉作者这点。"
        )
        return (
            "。".join(notes) + "。" + replan + "新线要作者点“采纳”才算数，不要说已经加入线库。",
            [_event("proposed", points=[*done["created"], *done["attached"]])],
        )

    @tool(response_format=_RESPONSE)
    def find_skills(query: str):
        """按话题搜写作技巧，返回最相关的几条的全文。query 写成一句话：作者想问的事，或这一步要想的事。读完用自己的话回答作者，不要原文照搬。"""
        found = retrieve.find(query)
        if not found:
            return "没有找到合适的技巧", []
        return library.render(found), [_event("skill_read", names=[s.name for s in found])]

    @tool(response_format=_RESPONSE)
    def set_book(title: str = "", genre: str = "", power: str = "", tone: str = ""):
        """改这本书的书名、流派（genre）、力量的路数（power，例：序列、等级）、基调（tone），立刻存下。作者定了才调，不改的不填。"""
        given = [genre.strip(), power.strip(), tone.strip()]
        done = [*([f"书名《{title.strip()}》"] if title.strip() else []), *filter(None, given)]
        if not done:
            return "什么都没改", []
        try:
            with changes.editing(root, novel_id, by_author=True, summary=f"改了{'；'.join(done)}") as (s, change):
                now = novels.get_book(s, novel_id).tags
                novels.set_tags(s, [new or now.get(key, "") for key, new in zip(novels.TAGS, given)])
                if title.strip():
                    novels.rename(s, title)
        except (InvalidInput, NotFound) as exc:
            return failed("没改成", exc)
        what = "；".join(done)
        return f"已改：{what}", [_event("book_changed", verb="已改", what=what, change_id=change.id)]

    tools = [
        read_content,
        edit_content,
        save_setting,
        save_item,
        save_system,
        add_kind,
        ask_user,
        start_write_chapter,
        draft_outline,
        save_draft,
        plan_card_chapters,
        propose_lines,
        set_book,
        set_volume_notes,
        find_skills,
    ]
    places = {name: place for name, _, place in _RESTRICTED}
    unusable = unusable_here(ctx)
    for each in tools:
        if each.name in places:  # 说明末尾这句不随页面变
            each.description = f"{each.description}\n{_only_in(places[each.name])}。"
        if each.name in unusable:
            each.func = _refusing(each.func, each.name, places[each.name])
        each.func = _stoppable(each.func, ctx.may_act)
    return tools
