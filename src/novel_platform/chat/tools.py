"""聊天 agent 的工具：哪一页都是同一套，说明一字不变。每个工具都返回 (给模型看的文本, UI 事件列表)：
事件放在 ToolMessage.artifact 里，聊天流和刷新页面后的历史都从那里读，不另开一条通道。

改内容的在这个文件；让 AI 在后台干活的、替作者答问题的在 work_tools。
参数错误（ref 不合法、对象不存在、内容不合格）一律变成中文文本回给模型让它自己改，不抛异常。
设定、人物、力量体系的每个写入工具都有 idea：作者说的内容直接生效、能撤，算作者改的；内容是 AI 想的存成待确认，作者点头才算。
作者点了停止之后，任何工具都不再做事（build_tools 末尾统一包一层）。
返回给模型的话不断言页面上发生了什么：工具只存数据、发事件，页面显示与否这里看不到。
ask_user 只做校验和出卡（事件 card）：聊天循环见到这个事件就停下等作者，结果留到作者回答时才有。
ask_user 要看对话：参数 state 由聊天循环传，不在给模型的参数表里。
"""

import json
from collections.abc import Callable
from functools import wraps
from typing import Annotated, Literal, Optional

from langchain_core.tools import BaseTool, InjectedToolArg, InjectedToolCallId, tool
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from novel_platform.chat.work_tools import NOT_DONE, ToolContext, event, failed, started, work_tools
from novel_platform.errors import InvalidInput, NotFound, NovelPlatformError
from novel_platform.planning import promote, stages, volume_plan
from novel_platform.skills import library, retrieve
from novel_platform.storage import (
    abilities,
    authors,
    cardstore,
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
    route,
    setting_changes,
    setting_edit,
    shelf,
    volumes,
)
from novel_platform.storage import setting_fields as fields
from novel_platform.storage.models import Character

_RESPONSE = "content_and_artifact"
_STOPPED = f"{NOT_DONE}作者点了停止，这一步没有执行。"
_ONE_CARD = f"{NOT_DONE}没弹出卡：一次只能弹一张卡。等作者答完前一张，再决定还要不要问。"
_PERSON_KIND, _NEW_KIND, _NEW_VOLUME = "人物", "种类", "新"
_MOST_OPTIONS = 6
_IDEA_SAVED = "已存成待确认的，作者点头才算数：告诉他你提了什么，不要说已经改了。"


class Choice(BaseModel):
    text: str = Field(min_length=1)
    effect: str = ""  # 选了会怎样


def question_card(args: dict) -> dict:
    """ask_user 的参数 -> 给页面的问题卡（不带 id）。出卡和刷新页面后重画都从这里来；参数不成一张卡时抛异常。"""
    options = [Choice.model_validate(x) for x in args["options"]]
    title = args["title"].strip()
    if not title or not 2 <= len(options) <= _MOST_OPTIONS:
        raise InvalidInput(f"要有 title，options 要 2 到 {_MOST_OPTIONS} 个")
    shown = [{"key": f"o{n}", **x.model_dump()} for n, x in enumerate(options, 1)]
    return {"type": "question", "title": title, "options": shown, "free_text": True, "skippable": True}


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


def build_tools(ctx: ToolContext) -> list[BaseTool]:
    service, novel_id = ctx.service, ctx.novel_id
    root = service.root

    @tool(response_format=_RESPONSE)
    def read_content(ref: str):
        """读一份内容的全文。ref 从上下文的括号里原样抄：设定 entry:…、人物 person:…、力量体系 system:…、线 line:…、
        卷纲 volume:…、故事卡 card:…、章 chapter:…。"""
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

    @tool(response_format=_RESPONSE)
    def edit_content(ref: str, new_text: str, summary: str):
        """改一张已有的故事卡或一章并立刻存下，作者可撤销。new_text 是改完后的完整全文；summary 一句话说清改了什么。
        他没提到的地方原样保留。没写完的章不能改，要接着写用 write_chapter。设定、人物用 save_setting，卷纲用 save_volume。"""
        try:
            kind, parts = refs.parse_ref(ref)
            if kind == "chapter":
                status = chapterstore.read_chapter(root, novel_id, parts[0])["status"]
                if status == chapterstore.PLANNED:
                    raise InvalidInput(f"{refs.NOT_WRITTEN}，没有内容可改；要写这一章用 write_chapter")
                if status == chapterstore.PARTIAL:
                    raise InvalidInput("这一章还没写完，请用 write_chapter 接着写")
                if not mdsections.parse_chapter_text(new_text)[1].strip():
                    raise InvalidInput("new_text 去掉标题行后正文是空的，章不能改成空")
            summary = summary.strip() or f"修改了 {ref}"
            change_id = changes.apply_write(root, novel_id, ref, new_text, "ai", summary=summary)
        except (InvalidInput, NotFound) as exc:
            return failed(f"没改成 {ref}", exc)
        return f"已改：{summary}", [event("changed", change_id=change_id, ref=ref, summary=summary)]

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
            return f"{_IDEA_SAVED}{at}", [event("proposed", points=[summary])]
        also = f"。原来等他点头的这几处也算他收下了，告诉他：{'；'.join(taken)}" if taken else ""
        return f"已改：{summary}{at}{also}", [event("changed", change_id=change.id, ref=ref, summary=summary)]

    def chapter_id(ref: str) -> str:
        parsed = refs.parse_ref(ref)
        if parsed.kind != "chapter":
            raise InvalidInput("chapter 要填章的 ref（chapter:…）")
        return parsed.parts[0]

    @tool(response_format=_RESPONSE)
    def save_setting(target: str, cells: dict, summary: str, chapter: str = "", idea: bool = False):
        """建或改一条设定、一个人物。target：要改的 ref；新建填种类的名字，人物填「人物」。cells 只写要变的格子，没写的不动。
        一条设定只说一件事。说破就没意思的真相放「秘密与留白」一类，人物的放 secret，以后才发生的放 later：写正文的 AI 看不到这几处。
        想加一类现有种类装不下的设定（例：歌谣），target 填「种类」，cells 填 name 和 purpose（一句话说它装什么）。
        设定的格子：name、intro（一句话）、rules（小规则，一组短句，整组换）、tags、links（关联的 ref）、later（以后的打算）、
        happened（发生在什么时候，历史用）、spare（备用，true 就先收起来）。
        人物的格子：name、tier（主角、主要人物、次要人物、工具人）、intro（一句话名片）、main（主要归属，势力的 ref）、others（其他归属）、
        tags（性格）、manner（办事方式）、identity（身份和经历）、stance（立场）、last_resort（底牌）、secret（秘密）、later。
        chapter：故事写到某一章才变成这样的，填那一章的 ref；本来就是这样、或原来写错了，不填。
        idea：他说了内容的不填；他让你写、内容是你想的，填 true，等他点头。"""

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
        if kind == _NEW_KIND:
            return ids.make_ref("kind", kinds.create(s, cells.get("name", ""), cells.get("purpose", "")))
        made = {**cells, "born": born, "pending": idea, "source": "ai" if idea else "self"}
        if kind == _PERSON_KIND:
            if rules:
                raise InvalidInput("人物没有小规则")
            return ids.make_ref(fields.PERSON, characters.create(s, made.pop("name", ""), **made))
        known = {k["name"]: k["id"] for k in kinds.list_kinds(s)}
        if kind not in known:
            raise InvalidInput(
                f"没有「{kind}」这个种类；现在有：{'、'.join(known)}、人物。要加新种类，target 填「种类」"
            )
        entry_id = entries.create(s, known[kind], made.pop("name", ""), rules=rules or [], **made)
        return ids.make_ref(fields.ENTRY, entry_id)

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

    # ---- 卷纲、阶段卡、故事线 ----

    def changed(change_id: str, ref: str, summary: str) -> tuple[str, list]:
        return f"已改：{summary}（{ref}）", [event("changed", change_id=change_id, ref=ref, summary=summary)]

    @tool(response_format=_RESPONSE)
    def save_volume(cells: dict, summary: str, volume: str = "", fill: bool = False, idea: bool = False):
        """改卷纲、新建一卷、把故事卡升级为卷。volume：要改的 volume:…，不填就是他现在看的这一卷；填「新」是新建一卷，cells 里要有 premise；
        填 card:… 是把那张故事卡升级为卷，cells 只收 name。cells 只写要变的格子，没写的不动：name（卷名）、premise（本卷梗概）、
        ending（写到什么算完）、pull（读者盼着看什么在变）、promise（读者冲着哪种乐趣来）、question（主角能不能做到）、result（做成了没有）、
        choice（卷末的选择）、shape（走势）、turn（转折）、pressure（什么在挡）、deep（更深的问题）。
        fill：没写的、过时的几格让 AI 在后台补上，他写过的不动；他让你起草、补齐卷纲时填 true，不用自己编。
        idea：他说了内容的不填；内容是你想的填 true，记成 AI 写的，他写过的格子不会被盖掉。"""
        mode = volume_plan.AUTO if fill else volume_plan.ASK
        by = volumes.AI if idea else volumes.USER
        try:
            if volume.startswith("card:"):
                return started(
                    promote.start(service, novel_id, ctx.card(volume), name=cells.get("name", ""), mode=mode)
                )
            if volume == _NEW_VOLUME:
                told = {k: v for k, v in cells.items() if k != "name"}
                made = volume_plan.create(service, novel_id, told, name=cells.get("name", ""), mode=mode)
                told, events = changed(made["change_id"], refs.volume_ref(made["id"]), summary)
                asked = made["question"] and f"。程序接着会问他：{made['question']['title']}你不要再问一遍。"
                return told + (asked or ""), events
            volume_id = ctx.volume(volume)
            done = ("", [])
            if cells:
                change_id = volume_plan.edit(service, novel_id, volume_id, cells, by)
                done = changed(change_id, refs.volume_ref(volume_id), summary)
            elif not fill:
                raise InvalidInput("cells 是空的，没写要改什么")
            if not fill:
                return done
            told, events = started(volume_plan.begin(service, novel_id, volume_id, mode)["job"])
            return f"{done[0]}{told}", [*done[1], *events]
        except NovelPlatformError as exc:
            return failed("没存成", exc)

    @tool(response_format=_RESPONSE)
    def save_stage(cells: dict, summary: str, stage: str = "", expand: bool = False, wish: str = "", card: str = ""):
        """改一张阶段卡，或在后面加一段剧情梗概。stage：阶段的 stage:…，不填就是加一段，cells 里要有 premise。
        cells 只写要变的：name（名称）、intro（介绍）、lead_in（前一阶段到它之间的一件事）、est_chapters（预计几章）、premise（梗概，照他说的写）。
        expand：让 AI 在后台把这段梗概展开成一步步的草稿，他看过采纳了才算进剧情；对草稿不满意要重来也用它，wish 写他这次的要求。
        card 是哪张故事卡，不填就是他现在看的这张。"""
        try:
            card_id, stage_id = ctx.card(card), ids.id_of(stage) if stage else ""
            if expand:
                premise = cells.get("premise", "")
                return started(stages.expand(service, novel_id, card_id, premise=premise, stage_id=stage_id, wish=wish))
            if stage_id:
                return changed(stages.edit(service, novel_id, stage_id, cells), stage, summary)
            made = stages.save_premise(service, novel_id, card_id, cells.get("premise", ""))
            return changed(made["change_id"], ids.make_ref("stage", made["id"]), summary)
        except NovelPlatformError as exc:
            return failed("没存成", exc)

    @tool(response_format=_RESPONSE)
    def save_line(
        summary: str,
        line: str = "",
        name: str = "",
        intro: str = "",
        steps: list[str] | None = None,
        ended_at: str = "",
        card: str = "",
        idea: bool = False,
    ):
        """开一条故事线、改它，或把剧情里的步归进去。line：要改的 line:…，不填就是新开一条，要有 name 和 intro（最终要到哪里）。
        steps：归到这条线的步（step:…）。ended_at：这条线到哪一步有了结果。card：新开的、候选的线说好用在哪张故事卡时填 card:…。
        idea：线是你想的填 true，等他点头。"""

        try:
            home = refs.card_ref(ctx.card(card)) if card else ""
        except (InvalidInput, NotFound) as exc:
            return failed("没存成", exc)

        def work(s: Session) -> str:
            if line:
                line_id = ids.id_of(line)
                lines.edit(s, line_id, name=name or None, role=intro or None)
                if home:
                    lines.use(s, line_id, home)
            else:
                state = lines.PENDING if idea else ""
                line_id = lines.new_line(s, novel_id, name, intro, state=state, used_in=home).id
            route.assign_line(s, [ids.id_of(x) for x in steps or []], line_id)
            if ended_at:
                lines.end(s, line_id, ids.id_of(ended_at))
            return ids.make_ref("line", line_id)

        return save(summary, idea and not line, work)

    # ---- 故事卡 ----

    @tool(response_format=_RESPONSE)
    def create_card(text: str, volume: str = "", idea: bool = False):
        """新建一张故事卡，排在最后。text：第一行「# 卡名」；下面「## 核心」一两句，说清这张卡讲什么、结束时什么变了；
        「## 故事介绍」一小段。只写他说过的，没说的不编，不写成一章一章的细纲。volume：放进哪一卷（volume:…），不填就不属于任何卷。idea 同 save_setting。"""
        try:
            volume_id = refs.parse_ref(volume).parts[0] if volume else None
            card_id = cardstore.new_card_id(root, novel_id)
            ref, title = refs.card_ref(card_id), mdsections.card_title(text)
            pending = cardstore.PENDING_NEW if idea else cardstore.NO_PENDING
            with changes.recording(root, novel_id, who="ai", summary=f"新建了故事卡「{title}」", target=ref) as change:
                card = shelf.add_card(root, novel_id, card_id, text, volume_id=volume_id, source="ai", pending=pending)
                authors.mark(root, novel_id, ref, card["body"], "ai")
        except (InvalidInput, NotFound) as exc:
            return failed("没建成", exc)
        if idea:
            return f"{_IDEA_SAVED}（{ref}）", [event("proposed", points=[change.summary])]
        return f"已建：故事卡「{title}」（{ref}）", [
            event("changed", change_id=change.id, ref=ref, summary=change.summary)
        ]

    @tool(response_format=_RESPONSE)
    def find_skills(query: str):
        """他问写网文的方法、习惯、资料时，按话题搜写作技巧，返回最相关的几条的全文；没问就不用。query 写成一句话，说清要问的事。
        读完用自己的话回答，不照搬原文，不提技巧的名字。"""
        found = retrieve.find(query)
        if not found:
            return "没有找到合适的技巧", []
        return library.render(found), [event("skill_read", names=[s.name for s in found])]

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
        return f"已改：{what}", [event("book_changed", verb="已改", what=what, change_id=change.id)]

    # ---- 问作者 ----

    @tool(response_format=_RESPONSE)
    def ask_user(
        state: Annotated[dict, InjectedToolArg],
        tool_call_id: Annotated[str, InjectedToolCallId],
        title: str,
        options: list[Choice],
    ):
        """要他在几个写法、几个方向里挑一个时，弹一张卡给他点；别的问题直接用文字问。title 是问什么，options 每个写
        text（选什么）和 effect（选了会怎样，一句），你推荐的排第一。他还能自己写、让你定。一次只弹一张，不和别的工具一起调。"""
        if not _first_ask(state["messages"], tool_call_id):
            return _ONE_CARD, []
        try:
            card = question_card({"title": title, "options": options})
        except InvalidInput as exc:
            return failed("没弹出卡", exc)
        return "", [{"event": "card", "data": card}]

    tools = [
        read_content,
        edit_content,
        save_setting,
        save_item,
        save_system,
        set_book,
        create_card,
        save_volume,
        save_stage,
        save_line,
        *work_tools(ctx),
        ask_user,
        find_skills,
    ]
    for each in tools:
        each.func = _stoppable(each.func, ctx.may_act)
    return tools
