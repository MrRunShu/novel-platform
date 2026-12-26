"""带脚本回复的假模型页面服务：给真实浏览器验收用，不调真模型、不碰真实 data/。

    python tests/fake_app.py --port 8765

数据放在一个临时文件夹里，进程退出就没了。预置数据是 seed(svc)，模型的回复是 reply_for(role, user)；
以后几段要验收别的页面时，往这两个函数里加东西。"""

import argparse
import json
import os
import re
import tempfile
from pathlib import Path

import builders
import fake_story
import fake_world
import this_copy
from conftest import NO_PROBLEMS, FakeChat, FakeToolChat, ai_message, outline_reply, split_reply, write_skill
from fake_embedder import FakeEmbedder
from fake_keys import MemoryKeys
from fake_models import FakeModels
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from pydantic import SecretStr

from novel_platform.app import create_app
from novel_platform.llm.client import PROMPTS_DIR, load_prompt
from novel_platform.llm.models import Models
from novel_platform.llm.parsing import parse_plan_guide
from novel_platform.llm.providers import Interface, ModelFacts, Provider
from novel_platform.service import Service
from novel_platform.skills import library, retrieve
from novel_platform.storage import (
    cardstore,
    chapterstore,
    chat_sessions,
    ids,
    kinds,
    lines,
    novels,
    seeds,
    setting_changes,
    shelf,
)
from novel_platform.storage import setting_fields as fields
from novel_platform.storage.app_settings import SettingsStore

this_copy.check()

ROLES = ("chapter_think", "chapter_write", "chapter_check", "chapter_revise", "chapter_update", "chapter_title")
ROLES += ("stage_check", "card_check", "rework_check", "chapter_split", "chapter_outline", "outline_sync")
ROLES += (*fake_world.REPLIES, *fake_story.ROLES)
ROLES += ("chat_title", "chat_system", "draft_outline", "chat_world", "chat_think")

CARD = "# 入职第一夜\n\n## 核心\n新员工发现手册多出三页\n\n## 章节安排（建议）\n1. 入席：公司设宴\n2. 夜谈：说出真相"
TASKS = ("改完能降到 3000 字以内的长章", "改完仍超过 3000 字的长章")  # 章纲里的标记决定假模型回哪种稿

# 用到的次数：换一批、重复操作时回复要变，页面才看得出来
_calls: dict[str, int] = {}


def _nth(role: str) -> int:
    _calls[role] = _calls.get(role, 0) + 1
    return _calls[role]


def _han(n: int) -> str:
    """恰好 n 个汉字的正文，每 20 字一个句号（句号不算汉字），每 100 字一段。"""
    sentence = "夜里的走廊很长手册上多出来的三页写着没人读过的规则"
    pure = (sentence * (n // len(sentence) + 1))[:n]
    lines = [pure[i : i + 20] + "。" for i in range(0, n, 20)]
    return "\n\n".join("".join(lines[i : i + 5]) for i in range(0, len(lines), 5))


FIXED = "（改过）"
WRONG, WEAK = "手册不在他手上，写成放在桌上", "这一段什么都没变"


def _check(user: str) -> str:
    """每章自查：没改过的正文挑两处，一处写错了、一处写得不够好；改过的就没有毛病了。"""
    body = user.split("## 要看的正文\n")[1].split("\n\n")
    if FIXED in "".join(body) or len(body) < 3:
        return NO_PROBLEMS
    said = (("对不上", body[0], WRONG), ("水", body[-1], WEAK))
    return _json({"问题": [{"类别": kind, "原句": x[:20], "毛病": why, "依据": ""} for kind, x, why in said]})


def _revise(user: str) -> str:
    """改稿：点了名的段落前面加上「（改过）」；太长的章删掉中间几段，第二种长章只删一段，改完仍超。"""
    blocks = dict(re.findall(r"［(\d+)］(.+)", user.split("## 正文\n")[1]))
    asked = user.split("## 要改的地方\n")[1]
    named = [n for n in dict.fromkeys(re.findall(r"第 (\d+) 段「", asked)) if "（不能动）" not in blocks[n]]
    out = [f"【第 {n} 段】照说的改了\n{FIXED}{blocks[n].removeprefix(FIXED)}" for n in named]
    if "个汉字，要减到" in asked:
        spare = [n for n in blocks if n not in named][: 1 if TASKS[1] in user else 9]
        out += [f"【第 {n} 段】说得重复\n（删掉）" for n in spare]
    return "（假模型）先看清是哪里不对，再动手。\n\n" + "\n\n".join(out)


def _first_problem(user: str, kind: str, why: str, until: str = "\n## 出场的人") -> str:
    """连读：在最后一章里挑一处；改过的章就不再挑。"""
    last = user.split(until)[0].split("\n## ")[-1].split("\n", 1)[1]
    said = [] if FIXED in last else [{"类别": kind, "原句": last[:20], "毛病": why, "依据": ""}]
    return _json({"问题": said})


def _chapter(title: str, han_count: int) -> str:
    return f"# {title}\n\n" + _han(han_count)


def _json(value) -> str:
    return json.dumps(value, ensure_ascii=False)


def _update(user: str) -> str:
    """写后更新：打算的事都算写到了；在「这一章打算推进的线」的第一条上记一条记录，没有就用线库里的第一条，
    线库也是空的就不记。这一章提到了主角，就让他多看懂一条规则。原文都取正文第一句。"""
    parts = dict(re.findall(r"## ([^\n]+)\n(.*?)(?=\n\n## |\Z)", user, re.DOTALL))
    quote = re.match(r"[^。！？]*[。！？]", parts["本章正文"])[0]
    planned = re.findall(r"^(\d+)\. ", parts["打算写在这一章的事"], re.MULTILINE)
    found = re.match(r"- (.+?)——", parts["这一章打算推进的线"]) or re.match(r"- ([^；\n]+)；", parts["线库里没完的线"])
    record = found and {"线": found[1], "原文": quote, "说明": "这一章在这条线上写了这件事"}
    change = {"谁": HERO, "哪一栏": "能力", "名称": "看懂规则", "变成": "第二条", "为什么": "熬过一夜", "原文": quote}
    return _json(
        {
            "概述": "新员工在宴上发现手册多出三页。",
            "打算对照": [{"编号": int(n), "写出来了": True, "原文": quote} for n in planned],
            "变化": [change] if HERO in parts["这一章提到的人物和设定（这一章开始前的样子）"] else [],
            "新出场": [{"名字": "守夜的老周", "是什么": "人物", "档位": "工具人", "一句话": "值夜班的，从不抬头"}],
            "线记录": [record] if record else [],
        }
    )


def _split(user: str) -> str:
    """分章：每段的步两步一章，第二次起一步一章，看得出换过。"""
    size = 2 if _calls["chapter_split"] == 1 else 1
    pieces = []
    for part in user.split("### 第 ")[1:]:
        numbers = [int(x) for x in re.findall(r"^第 (\d+) 步", part.split("\n## ")[0], re.MULTILINE)]
        pieces.append([(x[0], x[-1]) for x in (numbers[i : i + size] for i in range(0, len(numbers), size))])
    return split_reply(*pieces)


def _outlines(user: str) -> str:
    """章纲：每章讲清写第几步，要紧的名字照抄进去，不会被打回。"""
    asked = re.findall(r"^### 第 \d+ 章：.*\n写第 (.+) 步", user, re.MULTILINE)
    events = dict(re.findall(r"^第 (\d+) 步　出的事：([^。]+)", user, re.MULTILINE))
    names = "、".join(
        dict.fromkeys(re.findall(r"「([^」]+)」", user.split("## 这几步里发生的事")[1].split("\n## ")[0]))
    )
    told = [f"这一章要把第 {x} 步写完。{events.get(x.split(' ')[0], '')}。{names}" for x in asked]
    return outline_reply(*told, first=_calls["chapter_outline"])


_teller = fake_story.Teller()


def reply_for(role: str, user: str) -> str:
    """假模型按"谁在问"回复。role 是系统提示词对应的提示词名；认不出的角色回一句说明，页面会把它当格式错误报出来。"""
    if role in fake_story.ROLES:  # 推演
        return _teller.reply(role, user)
    n = _nth(role)
    if role in fake_world.REPLIES:
        return _json(fake_world.REPLIES[role](user, n))
    if role == "chapter_split":
        return _split(user)
    if role == "chapter_outline":
        return _outlines(user)
    if role == "outline_sync":
        return _json({"停在": "照改过的章纲停下", "不讲了": []})
    if role == "chapter_write":
        return (
            _chapter("入席", 3300)
            if TASKS[0] in user
            else _chapter("夜谈", 3400)
            if TASKS[1] in user
            else _chapter("短章", 800)
        )
    if role == "chapter_think":
        return "（假模型）先接住上一章，再让他翻开手册，末了听见有人敲门。"
    if role == "chapter_check":
        return _check(user)
    if role == "chapter_revise":
        return _revise(user)
    if role == "chapter_update":
        return _update(user)
    if role == "stage_check":
        return _first_problem(user, "重复", "和前一章的结尾是同一个样子")
    if role == "card_check":
        return _first_problem(user, "可以更好", "最要紧的一下写得太快")
    if role == "rework_check":
        return _first_problem(user, "对不上", "那一段改了，这里还照原来的说", "\n\n## 要改的几段")
    if role == "chapter_title":
        return "短章"
    if role == "draft_outline":  # 专门起草卷纲
        return VOLUME_OUTLINE
    if role == "chat_title":  # 聊天第一句话之后起名
        return f"第{n}次聊的话题"
    if role in ("chat_system", "chat_world"):  # 聊天里作者说的话：回一句固定的，页面上看得出是假模型
        return f"（假模型）第{n}次收到，我听着。"
    return f"假模型不认识这个角色：{role}"


def role_of(system: str) -> str:
    """系统提示词属于哪个角色：按提示词文件开头几十个字认。"""
    for name in ROLES:
        if system.startswith(load_prompt(name)[:40]):
            return name
    return ""


HERO = "林默"
LONG_TITLE = "下班以后千万别回头因为员工手册第十三条后面多出来的那三页只有新员工看得见"


def _draft_ids(messages: list) -> list[str]:
    return [
        found[1]
        for m in messages
        if isinstance(m, ToolMessage) and m.name == "draft_outline" and (found := re.match(r"稿号 (\w+)", m.content))
    ]


def think_reply(messages: list) -> AIMessage:
    """回复前的思考：先用 find_skills 搜一次技巧（库是空的就不搜），再写下思考。"""
    if library.load_library(library.skills_dir()) and not isinstance(messages[-1], ToolMessage):
        return ai_message("", ("find_skills", {"query": "作者想接着聊设定"}))
    return AIMessage(
        content=[
            {"type": "thinking", "thinking": "（假模型）内部思考摘要：先看作者这句话要什么。"},
            {"type": "text", "text": "## 作者现在要什么\n（假模型）他想接着聊设定。\n\n## 结论\n- 先听他说完。"},
        ]
    )


VOLUME_MARK = "## 现在在聊这一卷"
VOLUME_OUTLINE = (
    "## 这一卷讲什么\n新员工靠多出来的三页手册熬过试用期\n\n"
    "## 想要、阻碍、卷末状态（✦ AI 建议）\n- **卷末他处在**：第三页上出现了他自己的名字\n\n"
    "## 主线\n- 公司大厅：领到比别人厚的手册\n- 档案室：翻出二十年前的入职记录；管理层突然进门\n- 天台：手册自己翻到第三页"
)


def call(messages: list, text: str, *calls: tuple) -> AIMessage:
    """脚本里的一条回复：tool_call 的 id 按这一轮消息数编，同一段对话里不重名。"""
    made = ai_message(text, *calls)
    for n, c in enumerate(made.tool_calls):
        c["id"] = f"planning_{len(messages)}_{n}"
    return made


def planning_reply(messages: list) -> AIMessage | None:
    """聊整卷的脚本，按"最后收到的是什么"现算；别的页面返回 None，走固定回复。
    说第一句：起草卷纲；说第二句：写进去，再弹确认卡去新故事卡页。"""
    system, last = messages[0].content, messages[-1]
    # 卷材料随作者的消息带（变了的那一轮才带），在整段历史里找
    material = "\n".join(m.content for m in messages if isinstance(m, HumanMessage))
    done = last.name if isinstance(last, ToolMessage) else ""

    if VOLUME_MARK in system:
        if not done:
            if drafted := _draft_ids(messages):
                return call(messages, "好，写进卷纲。", ("save_draft", {"draft_id": drafted[-1]}))
            ref = re.findall(r"本卷卷纲全文（(outline:[0-9a-z]+)）", material)[-1]  # 对话跨页面：现在这一卷的材料在最后
            args = {"volume": ref, "brief": "按我们聊的写这一卷"}
            return call(messages, "好，按我们聊的起草卷纲。", ("draft_outline", args))
        if done == "draft_outline":
            return call(messages, "稿在上面，行吗？")
        if done == "save_draft":
            card = {
                "type": "confirm",
                "text": "卷纲写好了，去开一张故事卡吗？",
                "primary_label": "开一张故事卡",
                "primary_action": "goto",
                "target": re.findall(r"target 原样填它）：(#\S+)", material)[-1],
            }
            return call(messages, "", ("ask_user", card))
        return call(messages, "好。")
    return None


class ScriptedChat(FakeChat):
    """不按顺序用完回复，而是每次按调用角色现算，页面可以反复操作。"""

    def _scripted(self, messages) -> FakeToolChat | None:
        system = messages[0].content
        role = role_of(system)
        if role == "chat_think":
            return FakeToolChat(script=[think_reply(messages)])
        if VOLUME_MARK in system and (reply := planning_reply(messages)):
            return FakeToolChat(script=[reply])
        return None

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        if scripted := self._scripted(messages):
            return scripted._generate(messages)
        return super()._generate(messages, stop, run_manager, **kwargs)

    def _stream(self, messages, stop=None, run_manager=None, **kwargs):
        if scripted := self._scripted(messages):
            yield from scripted._stream(messages)
        else:
            yield from super()._stream(messages, stop, run_manager, **kwargs)

    def _call(self, messages, stop=None, run_manager=None, **kwargs) -> str:
        system, user = messages[0].content, messages[-1].content
        self.calls.append((system, user))
        return reply_for(role_of(system), user)


PAST_CARD = "# 前情\n\n## 核心\n新员工度过前七夜\n\n## 章节安排（建议）\n1. 到岗\n2. 夜巡"
IDEA_CARD = "# 天台上的手册\n\n## 核心\n\n主角把手册带到天台，午夜大门锁上"
PLAN_CARD = "# 揭晓\n\n## 核心\n撕掉的一页被找到\n\n## 章节安排（建议）\n1. 翻档案\n2. 对质"


def seed_lines(svc: Service, nid: str, first_card: str) -> dict:
    """「线和伏笔」页面要看的数据，全部走存储函数直接写库（不靠模型回复）。
    第 2 卷：卡"前情"七章已写完，卡"揭晓"两章待写（打算埋一笔、收一笔伏笔）；第 1 卷就是上面那张卡，所以线库阶段表有"前面的卷"这一列。
    线：主线、长线、参照线、一条停了六章没出现的线，再加一条普通线；两笔预置的伏笔：一笔已收、一笔埋下还没收，
    加上"揭晓"第 1 章计划埋的一笔（计划中），伏笔视图共三笔；"揭晓"第 2 章计划收那笔没收的。相撞、汇流各有一处。"""
    root = svc.root
    volume = shelf.create_volume(root, nid, "旧档案")
    with novels.session(root, nid) as s:
        past, reveal = ids.new_id(s), ids.new_id(s)
    shelf.add_card(root, nid, past, PAST_CARD, volume_id=volume)
    done = [chapterstore.add_card_chapter(root, nid, past, f"第{n}夜", _han(200))["id"] for n in range(1, 8)]
    shelf.add_card(root, nid, reveal, PLAN_CARD, volume_id=volume)
    todo = [builders.planned_chapter(root, nid, reveal, story=t) for t in ("翻出旧档案", "当面对质")]

    def line(name: str, role: str, **marks) -> dict:
        return lines.create_line(root, nid, name, role, **marks)

    def record(target: dict, text: str, **where) -> dict:
        return lines.add_record(root, nid, target["id"], text, **where)

    main = line("查清手册多出的三页", "弄明白那三页是谁加的、为什么只有新员工看得见", is_main=True)
    long_ = line("公司的真正主人", "整本书最后才揭开", is_long=True)
    reference = line("二十年前的旧员工", "按真实发生的时间排，只给规划看", is_reference=True)
    absent = line("红衣前台", "夜里总在前台的那个人")
    plain = line("同期入职的老周", "和主角一起入职的同事")

    # 第 1 卷只有计划章：记录挂在卡上，没有章号
    sow_a = record(main, "手册第十三条后面多出三页空白", card_id=first_card, plants=["手册第十三条后面多出三页空白"])
    seed_a = sow_a["plants"][0]
    record(reference, "二十年前，第一个拿到多页手册的人失踪", card_id=first_card)
    record(reference, "旧员工留下的工牌编号和主角只差一位", chapter_id=done[0])
    record(absent, "前台的红衣人对主角点了点头", chapter_id=done[0])  # 之后又写完 6 章，她没再出现
    sow_b = record(long_, "前台抽屉里上了锁的名册", chapter_id=done[1], plants=["前台抽屉里上了锁的名册"])
    seed_b = sow_b["plants"][0]
    clash = record(main, "主角在档案室门口撞见管理层", chapter_id=done[2])
    lines.set_entries(root, nid, clash["id"], [(main["id"],), (long_["id"], "clash")])
    flow = record(plain, "老周把自己的发现告诉了主角", chapter_id=done[3])
    lines.set_entries(root, nid, flow["id"], [(plain["id"],), (main["id"], "merge")])
    record(main, "第三页上写着主角自己的名字", chapter_id=done[4], closes_seed_id=seed_a["id"])  # 收伏笔，线还没完
    record(long_, "名册的锁上有新鲜的划痕", chapter_id=done[5])
    record(plain, "老周请了病假", chapter_id=done[6])
    record(
        plain, "老周把调查笔记交给主角，退出了这件事", chapter_id=done[6], closes_line=True
    )  # 线库「已收」里有一条线
    seeds.add_seed(root, nid, "档案柜里少了一格", plan_close="第 2 章", chapter_id=todo[0])
    seeds.edit_seed(root, nid, seed_b["id"], close_chapter_id=todo[1])
    return {
        "volume2": volume,
        "past_card": past,
        "reveal_card": reveal,
        "past_chapters": done,
        "reveal_chapters": todo,
        "lines": {
            "main": main["id"],
            "long": long_["id"],
            "reference": reference["id"],
            "absent": absent["id"],
            "plain": plain["id"],
        },
        "seeds": {"closed": seed_a["id"], "open": seed_b["id"]},
    }


def seed_route_card(svc: Service, nid: str, before: str) -> str:
    """一张推好了四步、还没分章的卡。它不属于任何卷，排在 before（一卷）前面。"""
    with novels.session(svc.root, nid) as s:
        card = ids.new_id(s)
    shelf.add_card(svc.root, nid, card, "# 第一夜的值班\n\n## 核心\n一个人守到天亮", before_id=before)
    builders.steps(svc.root, nid, card, "电梯停在十三楼", "前台没有人", "名册自己翻开", "天亮之前有人敲门")
    return card


def seed_written_chapter(svc: Service, nid: str, before: str) -> dict:
    """一张只有一章的卡，那一章已写过，带开写时的写章组件快照：聚焦页点开「展开细节」时显示它用过的技巧名。
    它不属于任何卷，排在 before（一卷）前面。"""
    with novels.session(svc.root, nid) as s:
        card = ids.new_id(s)
    shelf.add_card(svc.root, nid, card, "# 已写过的卡\n\n## 核心\n一章已经写完", before_id=before)
    chapter = chapterstore.add_card_chapter(svc.root, nid, card, "带快照的一章", _han(300))
    bundle = {
        "sections": [{"key": "story", "title": "这一章要写的", "text": "这一章已经写完了"}],
        "withheld": [],
        "is_last": True,
        "skill_names": ["开头先给钩子", "悬疑里埋线索"],
        "derived_switches": [],
    }
    chapterstore.update_chapter(svc.root, nid, card, chapter["id"], {"bundle": bundle})
    return {"written_card": card, "written_chapter": chapter["id"]}


def seed_world(svc: Service, nid: str) -> dict:
    """几条设定、一个势力、主角和他的一样能力、一条「秘密与留白」。"""
    root = svc.root
    place = builders.entry(root, nid, kinds.PLACE, "公司大厅", intro="新员工入职的地方，夜里灯不灭。")
    builders.entry(root, nid, kinds.LAW, "手册上的规则", intro="写在员工手册里的规则，违反了就会被带走。")
    secret = builders.entry(root, nid, kinds.SECRET, "多出来的三页", intro="是二十年前失踪的员工自己加的。")
    hero = builders.person(root, nid, HERO, faction="夜班组", body="新员工，说话慢半拍，遇事先记在手册背面。")
    builders.change(root, nid, hero, fields.ABILITY, "看懂规则", setting_changes.OPENING, value="第一条")
    return {"place": place, "secret": secret, "hero": hero}


def seed(svc: Service) -> dict:
    """预置一本书：有几条设定和主角、书名为空；一张分好两章的卡；再加第 2 卷的"线和伏笔"数据（seed_lines）。返回各个 id，测试和人看页面时用。"""
    nid = svc.create_novel("")
    volume = shelf.create_volume(svc.root, nid, "入职")  # 预置书有两卷，另有两张不属于任何卷的卡
    with novels.session(svc.root, nid) as s:
        novels.set_tags(s, ["悬疑", "", ""])
    made_world = seed_world(svc, nid)
    with novels.session(svc.root, nid) as s:
        card = ids.new_id(s)
    shelf.add_card(svc.root, nid, card, CARD, volume_id=volume)
    chapters = []
    for n, story in enumerate(TASKS, start=1):
        chapters.append(builders.planned_chapter(svc.root, nid, card, story=story, end_state=f"章末{n}"))
    cardstore.set_card_endpoint(svc.root, nid, card, "终点：新员工读到第十三条")
    made = {"novel_id": nid, "volume": volume, "card_id": card, "chapter_ids": chapters}
    made |= {**made_world, **seed_lines(svc, nid, card)}
    made["suggested_card"] = cardstore.new_card_id(svc.root, nid)
    shelf.add_card(
        svc.root, nid, made["suggested_card"], IDEA_CARD, source="ai", pending=cardstore.PENDING_NEW, volume_id=volume
    )  # 等采纳、还没有章的建议卡
    with novels.session(svc.root, nid) as s:
        empty = ids.new_id(s)
    shelf.add_card(svc.root, nid, empty, "# 空卡", volume_id=made["volume2"])  # 没有内容的卡
    # 两张不属于任何卷的卡，排在两卷前面：书下那一列里卡和卷混着排
    made["route_card"] = seed_route_card(svc, nid, volume)
    made |= seed_written_chapter(svc, nid, made["route_card"])
    return {**made, "empty_card": empty, **seed_chat_sessions(svc, nid, volume)}


def _demo_models(key: str, url: str):
    """假服务商：密钥以 demo 开头才认；还多列一个没有内置的模型。"""
    if not key.startswith("demo"):
        raise PermissionError(f"API key not valid: {key}")
    return [("示例模型", 128_000), ("另一个模型", None)]


_DEMO = Interface("langchain-core", "langchain_core", lambda *_: ScriptedChat(responses=[""]), _demo_models)
# 设置页里能走一遍连接、选模型的假服务商：前一家启动时已经连上，后一家留着填密钥
PROVIDERS = (
    Provider("demo", "示例服务商", _DEMO, "https://demo.test", (("示例模型", ModelFacts(128_000)),)),
    Provider("spare", "备用服务商", _DEMO, "https://spare.test", (("备用模型", ModelFacts(1_000_000)),)),
)


def make_service(root: Path, models) -> Service:
    plan_guide = parse_plan_guide((PROMPTS_DIR / "plan_guide.json").read_text(encoding="utf-8"))
    return Service(root, models, plan_guide)


WORLD_SESSION, VOLUME_SESSION = "示例对话", "女骑士的悲剧"
SKILL_QUERY = "写悲剧：让读者先尝到甜再失去"


def seed_chat_sessions(svc: Service, nid: str, volume: str) -> dict:
    """聊天对话列表要看的数据：世界观页的一个对话、整卷页的一个对话（排在最前，里面有一次查技巧）。
    聊天消息要经真正的聊天流程才会记下来，所以用另一个带脚本工具模型的 Service 在同一个数据文件夹里跑一遍；
    整卷页那个对话里 AI 用 find_skills 搜了一次技巧，页面上应只看到「查过：…」，看不到技巧原文。"""
    query = SKILL_QUERY
    found = retrieve.find(
        query
    )  # 假向量化器、示例技巧库（build 里装好）：结果固定，和下面脚本里 find_skills 搜到的一样
    script = [
        ai_message("作者想先聊世界观。"),  # 世界观页回复前的思考
        ai_message("好的，我们先从卷纲聊起。"),
        ai_message("", ("find_skills", {"query": query})),
        ai_message("先问一个大问题：你设计这场悲剧，核心是什么？"),
    ]
    scripted_chat = FakeToolChat(script=script)
    scripted = make_service(svc.root, FakeModels(lambda: scripted_chat))
    made = {}
    for key, title, scope, text in (
        ("world_session", WORLD_SESSION, "world", "先聊聊世界观"),
        ("volume_session", VOLUME_SESSION, f"volume:{volume}", "想聊女骑士这条线的悲剧"),
    ):
        session = scripted.chat.create_session(nid, started_on=scope)
        chat_sessions.set_title(svc.root, nid, session["id"], title)
        list(scripted.chat.send(nid, session["id"], scope, text))
        made[key] = session["id"]
    return {**made, "skills": [x.name for x in found], "skill_text": library.render(found)}


DEMO_SKILLS = (  # (标题, 主旨, 小标题, 适用)：新格式的示例技巧，几条够页面上看「会加载的技巧」标签
    ("三十六种戏剧模型", "悲剧里要发糖：先让读者尝到甜，再拿走它。", "先给甜再拿走", "悲剧、设计一条线的结局"),
    ("开头先给钩子", "第一章开头先抛一个读者想知道答案的问题。", "开头用问题抓人", "写开头、第一章"),
    ("悬疑里埋线索", "悬疑要把线索摆在明处，让读者看过却没当回事。", "线索藏在日常里", "悬疑、埋伏笔"),
    ("打斗写反馈不写招式", "打斗戏写对手的反应和代价，不堆招式名。", "用反馈写打斗", "打斗戏、谈判戏"),
    ("章末留一个小悬念", "每章最后一段留一个没答的问题，读者才会翻下一章。", "章末悬念", "章末、写章"),
)


def make_demo_library(root: Path) -> Path:
    """在数据文件夹里放一个新格式的示例技巧库（不碰真库 prompts/skills）。"""
    demo = root / "skills_demo"
    for title, purpose, heading, fit in DEMO_SKILLS:
        write_skill(demo, title, purpose=purpose, tips=[(heading, f"{title}：照主旨做。", fit)])
    return demo


def build(root: Path):
    """(应用, 预置数据的 id)：测试和命令行共用。技巧库指向数据文件夹里的示例库、向量化用假的（不联网、不调真接口）。"""
    _calls.clear()
    os.environ["SKILLS_DIR"] = str(make_demo_library(root))
    FakeEmbedder().install()
    models = Models(SettingsStore(root / "settings" / "app_settings.json", MemoryKeys()), PROVIDERS)
    models.connect("demo", SecretStr("demo-key-1234567890"))
    svc = make_service(root, models)
    return create_app(svc), seed(svc)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    import uvicorn

    with tempfile.TemporaryDirectory(prefix="fake_app_", ignore_cleanup_errors=True) as root:
        app, made = build(Path(root))
        print(f"假模型服务：http://127.0.0.1:{args.port}  预置的书 {made['novel_id']}，数据在 {root}（退出即删）")
        uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
