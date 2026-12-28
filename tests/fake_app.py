"""带脚本回复的假模型页面服务：给真实浏览器验收用，不调真模型、不碰真实 data/。

    python tests/fake_app.py --port 8765
    python tests/fake_app.py --port 8765 --review    多两张看审核用的卡，见 seed_review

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
from conftest import (
    NO_PROBLEMS,
    FakeChat,
    FakeToolChat,
    ai_message,
    outline_reply,
    raised,
    reviewed,
    slip,
    split_reply,
    write_skill,
)
from fake_brief import brief_reply
from fake_embedder import FakeEmbedder
from fake_keys import MemoryKeys
from fake_models import FakeModels
from langchain_core.messages import AIMessage, ToolMessage
from pydantic import SecretStr

from novel_platform import inbox
from novel_platform.app import create_app
from novel_platform.llm.client import load_prompt
from novel_platform.llm.models import Models
from novel_platform.llm.providers import Interface, ModelFacts, Provider
from novel_platform.service import Service
from novel_platform.skills import library, retrieve
from novel_platform.storage import (
    authors,
    cardstore,
    chapterstore,
    chat_sessions,
    deduction,
    ids,
    kinds,
    lines,
    novels,
    refs,
    route,
    seeds,
    setting_changes,
    shelf,
)
from novel_platform.storage import setting_fields as fields
from novel_platform.storage.app_settings import SettingsStore
from novel_platform.storage.model_lists import Listed
from novel_platform.writing import ending, reviewing

this_copy.check()

ROLES = ("chapter_think", "chapter_write", "chapter_check", "chapter_revise", "chapter_update", "chapter_title")
ROLES += (
    "stage_review",
    "opinion_revise",
    "chapter_merge",
    "card_check",
    "rework_check",
    "opinion_places",
    "chapter_split",
    "chapter_outline",
    "outline_sync",
)
ROLES += (*fake_world.REPLIES, *fake_story.ROLES)
ROLES += ("stage_card", "stage_turn", "chapter_ideas", "turning_point", "chapter_brief", "newcomers")
ROLES += ("chat_title", "chat_system", "skill_category")
ROLES += ("recall_ask", "recall_check", "story_so_far")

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
    if not named and "个汉字，要减到" not in asked:  # 说的是一整章：挑最后一段能动的
        named = [n for n, x in blocks.items() if "（不能动）" not in x][-1:]
    out = [f"【第 {n} 段】\n为什么：照说的改了\n{FIXED}{blocks[n].removeprefix(FIXED)}" for n in named]
    if "个汉字，要减到" in asked:
        spare = [n for n in blocks if n not in named][: 1 if TASKS[1] in user else 9]
        out += [f"【第 {n} 段】\n为什么：说得重复\n（删掉）" for n in spare]
    return "（假模型）先看清是哪里不对，再动手。\n\n" + "\n\n".join(out)


def _first_problem(user: str, kind: str, why: str, until: str = "\n## 出场的人") -> str:
    """连读：在最后一章里挑一处；改过的章就不再挑。"""
    last = user.split(until)[0].split("\n## ")[-1].split("\n", 1)[1]
    said = [] if FIXED in last else [{"类别": kind, "原句": last.split("\n\n")[0][:20], "毛病": why, "依据": ""}]
    return _json({"问题": said})


CUT = "审到一半断线"  # 作者对故事卡的要求里有这几个字，头一次审核就断，待处理里多一件「没做完」


def _stage_review(user: str) -> str:
    """审一段：最后一章挑一处小毛病（改过的不再挑），两条要作者定的，和改图的四种：
    加一章、立转折点总有，两章以上多一条合成，三章以上多一条删。"""
    if CUT in user and _nth(CUT) == 1:
        raise RuntimeError("假模型断线")
    parts = re.split(r"^## 第 (\d+) 章.*\n", user, flags=re.MULTILINE)[1:]
    chapters = [(int(n), body.strip()) for n, body in zip(parts[::2], parts[1::2])]
    last, body = chapters[-1]
    small = (
        []
        if FIXED in body
        else [slip(body.split("\n\n")[0][:20], "和前一章的结尾是同一个样子", "换个收尾", 哪一类="日常")]
    )
    big = [
        raised(last, "主角和开头比没有变化", "让他学会一条新规矩", 影响=[last]),
        raised(chapters[0][0], "老周说过要回来，后面再没提", "后面让他露一面"),
        raised(chapters[0][0], "节奏一直很紧", "松一口气", "加一章", 写什么="老周教他认路", 类型=["日常"]),
        raised(
            last, "这一段没有要他拿主意的事", "让他选一次", "立一个转折点", 怎么选="把手册交出去", 会怎样="没人再信他"
        ),
    ]
    if len(chapters) > 1:
        both = [n for n, _ in chapters[:2]]
        big.append(raised(both[0], "两章写的是差不多的事", "并在一起写", "几章合成一章", 哪几章=both))
    if len(chapters) > 2:
        big.append(raised(chapters[1][0], "没有新的事", "删去不影响后面", "删一章"))
    return reviewed(*small, big=big)


def _opinion(user: str) -> str:
    """照作者的话改一条意见：怎么改换成他说的，别的几格照抄。"""
    old = dict(re.findall(r"^(\S+?)：(.*)$", user.split("## 原来的意见\n")[1].split("\n\n## ")[0], re.MULTILINE))
    said = user.split("## 作者的想法\n")[1].strip()
    lists = {k: old[k].split("、") for k in ("类型", "哪几章") if k in old}
    same = {k: old[k] for k in ("写什么", "怎么选", "会怎样") if k in old}
    return _json({"怎么改": f"照你说的：{said}", "会动哪几章": [], **same, **lists})


def _chapter(title: str, han_count: int) -> str:
    return f"# {title}\n\n" + _han(han_count)


def _json(value) -> str:
    return json.dumps(value, ensure_ascii=False)


def _update(user: str) -> str:
    """写后更新：打算的事都算写到了；在「这一章打算推进的线」的第一条上记一条记录，没有就用线库里的第一条，
    没有没完的线、步都归好了就不写。这一章提到了主角，就让他多看懂一条规则。每章一条插曲，伏笔只埋一次。原文都取正文第一句。"""
    parts = dict(re.findall(r"## ([^\n]+)\n(.*?)(?=\n\n## |\Z)", user, re.DOTALL))
    quote = re.match(r"[^。！？]*[。！？]", parts["本章正文"])[0]
    planned = re.findall(r"^(\d+)\. ", parts["打算写在这一章的事"], re.MULTILINE)
    line = re.match(r"- ([^：\n]+)：", parts["没完的故事线"])
    free = re.search(r"^第 (\d+) 步（还没归哪条线）", parts["这一章写的步"], re.MULTILINE)
    change = {"谁": HERO, "栏": "能力", "什么": "看懂规则", "变成": "第二条", "为什么": "熬过一夜", "原文": quote}
    aside = {
        "类型": ["关系", "日常"],
        "谁的视角": "",
        "一句话": "和老周分一壶热水",
        "影响": "老周肯给他留门",
        "原文": quote,
    }
    seed = {"一句话": "老周夜里从不抬头", "原文": quote}
    return _json(
        {
            "概述": "新员工在宴上发现手册多出三页。",
            "影响": "他不敢再信手册前面那十三条",
            "插曲": [aside],
            "埋下": [] if seed["一句话"] in user else [seed],
            "写到的场景": [1] if re.search(r"^1\. ", parts.get("想看的场景", ""), re.MULTILINE) else [],
            "打算对照": [{"编号": int(n), "写出来了": True, "原文": quote} for n in planned],
            "变化": [change] if HERO in parts["这一章提到的人物和设定（这一章开始前的样子）"] else [],
            "新出场": [{"名字": "守夜的老周", "是什么": "人物", "档位": "工具人", "一句话": "值夜班的，从不抬头"}],
            "线": [{"第几步": int(free[1]), "线": line[1]}] if line and free else [],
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


def _stage_card(user: str, n: int) -> str:
    """阶段卡：每次起草的名字不同，看得出换过；不是第一个阶段的，写上一阶段怎么收的尾。"""
    last = {
        "上一阶段写完时": "他不再信那本手册",
        "上一阶段的结尾": "他撬开大门，手册留在了楼里",
        "上一阶段的目标": "办成了，但有代价",
    }
    last = last if "## 上一个阶段（写完了）" in user else dict.fromkeys(last, "")
    cells = {"名字": f"第{n}稿阶段", "处境": "门锁着，手册多出三页", "阶段目标": "天亮以前走出这栋楼", "节奏": "紧凑"}
    more = {"结尾": "他站在大门外", "引用": [], "转折点": f"第{n}稿：手册是他自己写的"}
    return _json({**cells, **more, **last})


def _ideas(user: str, n: int) -> str:
    """这一章写什么：要几条给几条，每一批的字都不同。最后一条写完，阶段就完了。"""
    asked = re.search(r"只补 (\d+) 条", user)
    count = int(asked[1]) if asked else 3
    kinds = ("麻烦", "关系", "日常")
    ideas = [
        {
            "写什么": f"第{n}批第{i + 1}条：{('电梯停在十三楼', '前台递来一杯水', '他把手册翻到最后一页')[i]}",
            "类型": [kinds[i]],
            "理由": "接得上刚才停下的地方",
            "用上": [],
            "走一步": i == 0,
            "阶段完了": i == count - 1,
        }
        for i in range(count)
    ]
    return _json({"建议": ideas})


TURNING = {
    "出了什么事": "他认出多出来的三页是自己的笔迹",
    "选法": [
        {"怎么选": "烧掉手册", "会怎样": "没人再拿它要挟他，也再没人知道真相"},
        {"怎么选": "照着手册做", "会怎样": "活得下去，但要替公司办事"},
    ],
    "名字": [{"名字": "老葛", "是什么": "上一任保管手册的人"}],
}


def _newcomers(user: str) -> str:
    """梗概里「」括起来的都是新名字，头一个当人物，第二个当势力，别的当地点；写到「老板」的，是一个没有名字的人。"""
    listed, text = user.split("## 要认的这一段\n")
    names = [x for x in dict.fromkeys(re.findall(r"「([^」]+)」", text)) if x not in listed]
    kinds_of = ("人物", "势力")
    rows = [
        {"是什么": kinds_of[n] if n < 2 else "地点", "名字": x, "有名字": True, "一句话": f"梗概里写到的{x}"}
        for n, x in enumerate(names)
    ]
    if "老板" in text and "老板" not in listed:
        rows.append({"是什么": "人物", "名字": "老板", "有名字": False, "一句话": "管着这一片的人", "主要归属": "商会"})
    return _json({"新的": rows})


_teller = fake_story.Teller()


def _sorts(user: str) -> str:
    """说到仙侠归仙侠，说到诗词起一个新的，别的归不出来。"""
    said = user.split("## 现有的分类")[0]
    return "仙侠" if "仙侠" in said else "诗词" if "诗词" in said else ""


def reply_for(role: str, user: str) -> str:
    """假模型按"谁在问"回复。role 是系统提示词对应的提示词名；认不出的角色回一句说明，页面会把它当格式错误报出来。"""
    if role in fake_story.ROLES:  # 推演
        return _teller.reply(role, user)
    n = _nth(role)
    if role in fake_world.REPLIES:
        return _json(fake_world.REPLIES[role](user, n))
    if role == "stage_card":
        return _stage_card(user, n)
    if role == "stage_turn":
        return _json({"转折点": f"第{n}个转折点：前台认得他", "来由": "他进门时前台没有看他的证件"})
    if role == "chapter_ideas":
        return _ideas(user, n)
    if role == "turning_point":
        return _json(TURNING)
    if role == "newcomers":
        return _newcomers(user)
    if role == "chapter_brief":
        return brief_reply(user)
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
    if role in ("recall_ask", "recall_check"):
        return _json({"问话": ["他头一回翻开手册时看见了什么"]})
    if role == "story_so_far":
        return "（假模型）他接下夜班，照着手册熬过了头几夜，发现手册一天比一天厚，前台认得他，却装作不认得。他和守夜的老周说定了互相照应，老周欠他一句实话，到现在还没有说。"
    if role == "chapter_think":
        return "（假模型）先接住上一章，再让他翻开手册，末了听见有人敲门。"
    if role == "chapter_check":
        return _check(user)
    if role == "chapter_revise":
        return _revise(user)
    if role == "chapter_update":
        return _update(user)
    if role == "stage_review":
        return _stage_review(user)
    if role == "opinion_revise":
        return _opinion(user)
    if role == "chapter_merge":
        return _chapter("合好的一章", 900)
    if role == "card_check":
        return _first_problem(user, "可以更好", "最要紧的一下写得太快")
    if role == "rework_check":
        return _first_problem(user, "对不上", "那一段改了，这里还照原来的说", "\n\n## 要改的几段")
    if role == "opinion_places":  # 挑头两段能动的
        free = re.findall(r"^［(\d+)］(?!（不能动）)", user, re.MULTILINE)[:2]
        return _json({"要改": [{"第几段": int(n), "改什么": "照意见改这一段"} for n in free]})
    if role == "chapter_title":
        return "短章"
    if role == "skill_category":
        return _json({"category": _sorts(user)})
    if role == "chat_title":  # 聊天第一句话之后起名
        return f"第{n}次聊的话题"
    if role == "chat_system":  # 聊天里作者说的话：回一句固定的，页面上看得出是假模型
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


def _asked_for(said: str, messages: list) -> tuple | None:
    """作者这句话里有哪个词，聊天就调哪个工具 (工具名, 参数)；都没有就只回一句话。"""
    if said.startswith("新故事卡："):
        name = said.removeprefix("新故事卡：")
        return "create_card", {"text": f"# {name}\n\n## 核心\n{name}"}
    if "定阶段卡" in said:
        return "plan_stage", {}
    if said.startswith("下一章写"):
        return "plan_chapter", {"own": said.removeprefix("下一章写")}
    if "定下一章" in said:
        return "plan_chapter", {}
    if said.startswith("换一份"):
        return "revise_draft", {}
    if "补齐卷纲" in said:
        return "save_volume", {"cells": {}, "summary": "补卷纲", "fill": True}
    if "写下一章" in said:
        return "write_chapter", {}
    if said.startswith("改名："):
        name = said.removeprefix("改名：")
        return "save_setting", {"target": "书", "cells": {"title": name}, "summary": f"书名改成《{name}》"}
    if said.startswith("以后都别"):
        return "note_author", {"kind": "不要", "words": said}
    if "给我几个选" in said:
        return "ask_user", {"title": "往哪边写？", "options": [{"text": "更吓人"}, {"text": "更好笑"}]}
    return None


def chat_reply(messages: list) -> AIMessage | None:
    """聊天的脚本：刚说完话就看要不要调工具，工具做完回一句。没有要调的返回 None，走固定回复。"""
    last = messages[-1]
    if isinstance(last, ToolMessage):
        return AIMessage("好了。" if not last.text.startswith("失败") else last.text)
    wanted = _asked_for(last.additional_kwargs["chat"]["text"], messages)
    if wanted is None:
        return None
    made = ai_message("", wanted)
    made.tool_calls[0]["id"] = f"call_{len(messages)}"  # 同一段对话里不重名
    return made


class ScriptedChat(FakeChat):
    """不按顺序用完回复，而是每次按调用角色现算，页面可以反复操作。"""

    def _scripted(self, messages) -> FakeToolChat | None:
        if role_of(messages[0].content) == "chat_system" and (reply := chat_reply(messages)):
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


def seed_lines(svc: Service, nid: str) -> dict:
    """线库要看的数据，直接写库（不靠模型回复）。
    第 2 卷：卡"前情"七步写成七章，卡"揭晓"两步两章待写。四条线：没完的主线、完结了的、六章没出现的、待确认的；
    两笔埋下的伏笔，一笔收了、一笔打算收在"揭晓"第 2 章；还有一条留着以后用的候选。"""
    root = svc.root
    volume = shelf.create_volume(root, nid, "旧档案")
    with novels.session(root, nid) as s:
        past, reveal = ids.new_id(s), ids.new_id(s)
    shelf.add_card(root, nid, past, PAST_CARD, volume_id=volume)
    done = [builders.add_card_chapter(root, nid, past, f"第{n}夜", _han(200))["id"] for n in range(1, 8)]
    shelf.add_card(root, nid, reveal, PLAN_CARD, volume_id=volume)
    todo = [builders.planned_chapter(root, nid, reveal, story=t) for t in ("翻出旧档案", "当面对质")]
    told = (
        "红衣人点了点头",
        "抽屉里有本名册",
        "撞见管理层",
        "老周说出他的发现",
        "第三页写着他的名字",
        "锁上有新划痕",
        "老周退出了",
    )
    steps = builders.steps(root, nid, past, *told)
    ahead = builders.steps(root, nid, reveal, "翻出旧档案", "当面对质")
    main, plain, absent = (
        builders.create_line(root, nid, name, role)["id"]
        for name, role in (
            ("查清手册多出的三页", "弄明白那三页是谁加的、为什么只有新员工看得见"),
            ("同期入职的老周", "和主角一起入职的同事"),
            ("红衣前台", "夜里总在前台的那个人"),
        )
    )
    builders.create_line(root, nid, "公司的真正主人", "整本书最后才揭开", state=lines.PENDING)
    builders.create_line(root, nid, "三十年前的规矩", "旧规矩里的漏洞，以后能写", state=lines.CANDIDATE)
    with novels.session(root, nid) as s:
        for card_id, mine, chapters in ((past, steps, done), (reveal, ahead, todo)):
            route.set_chapters(s, card_id, {c: [x] for c, x in zip(chapters, mine, strict=True)})
        for line_id, mine in ((absent, steps[:1]), (main, [*steps[1:3], *steps[4:6], *ahead]), (plain, steps[3::3])):
            route.assign_line(s, mine, line_id)
        lines.relate(s, steps[3], main, "join")
        lines.end(s, plain, steps[6])
        closed = seeds.add(s, "手册第十三条后面多出三页空白", done[0], main)
        seeds.close(s, closed, done[4], "第三页上写着主角自己的名字")
        opened = seeds.add(s, "前台抽屉里上了锁的名册", done[1], main)
        seeds.close(s, opened, todo[1])
    return {
        "volume2": volume,
        "past_card": past,
        "reveal_card": reveal,
        "past_chapters": done,
        "reveal_chapters": todo,
        "lines": {"main": main, "plain": plain, "absent": absent},
        "seeds": {"closed": closed, "open": opened},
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
    chapter = builders.add_card_chapter(svc.root, nid, card, "带快照的一章", _han(300))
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
    nid = builders.book(svc.root, "")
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
    builders.endpoint(svc.root, nid, card, "终点：新员工读到第十三条")
    made = {"novel_id": nid, "volume": volume, "card_id": card, "chapter_ids": chapters}
    made |= {**made_world, **seed_lines(svc, nid)}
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


def seed_review(svc: Service, nid: str) -> dict:
    """看审核用的两张卡，各有一个阶段、四章写好的正文。只在 --review 时加，别的验收不多出这两张。
    review_card 还没审：点「这个阶段到这里结束」就审。five_card 审过了，待处理里五类各有：报错（又审一次，断了）、
    待决定（一条意见点过「解决」，改好了）、问题、待入库、建议。"""
    ready, five = (_written_card(svc, nid, name) for name in ("守夜人的约定", "天亮以前"))
    root, card = svc.root, five["card"]
    builders.entry(
        root, nid, kinds.PLACE, "地下二层", intro="钥匙开不了的那一层", pending=True, born=five["chapters"][1]
    )
    ending.end_stage(svc, nid, five["stage"])
    builders.finish_jobs(svc, nid)
    said = [x for x in inbox.listing(svc, nid, card) if x["id"].startswith("issue:")]
    inbox.act(svc, nid, said[-1]["id"], inbox.Reply("fix"))
    builders.finish_jobs(svc, nid)
    with novels.session(root, nid) as s:
        deduction.add_wish(s, card, CUT)
    reviewing.start_asked(svc, nid, card)
    builders.finish_jobs(svc, nid)
    return {"review_card": ready["card"], "review_stage": ready["stage"], "five_card": card}


def _written_card(svc: Service, nid: str, name: str) -> dict:
    root = svc.root
    card = builders.card(root, nid, body=f"# {name}\n\n## 核心\n一个人守到天亮")
    events = ("接过钥匙", "钥匙开不了地下二层", "老周替他值了半夜", "天亮前有人敲门")
    chapters = [builders.planned_chapter(root, nid, card, story=x, title=x) for x in events]
    with novels.session(root, nid) as s:
        stage = route.add_stage(s, card, {"name": "头一夜", "goal": "守到天亮"}, route.USER)
        steps = [route.add_step(s, stage, {"event": x, "kinds": ["麻烦"]}, route.USER, changes=[]) for x in events]
        route.set_chapters(s, card, {c: [x] for c, x in zip(chapters, steps)})
    for n, (chapter, title) in enumerate(zip(chapters, events), 1):
        body = f"第{n}夜，{title}。\n\n{_han(200)}"
        chapterstore.write_chapter_partial(root, nid, card, title, body, chapter_id=chapter)
        chapterstore.finish_chapter(root, nid, card, chapter, title, body)
        authors.mark(root, nid, refs.chapter_ref(chapter), refs.read_ref(root, nid, refs.chapter_ref(chapter)), "ai")
        chapterstore.update_chapter(root, nid, card, chapter, {"summary": f"{title}。"})
    return {"card": card, "stage": stage, "chapters": chapters}


def _demo_models(key: str, url: str):
    """假服务商：密钥以 demo 开头才认；还多列一个没有内置的模型。"""
    if not key.startswith("demo"):
        raise PermissionError(f"API key not valid: {key}")
    own = Listed("备用模型") if "spare" in url else Listed("示例模型", 128_000)
    return [own, Listed("另一个模型")]


_DEMO = Interface("langchain-core", "langchain_core", lambda *_: ScriptedChat(responses=[""]), _demo_models)
# 设置页里能走一遍连接、选模型的假服务商：前一家启动时已经连上，后一家留着填密钥
PROVIDERS = (
    Provider("demo", "示例服务商", _DEMO, "https://demo.test", (("示例模型", ModelFacts(128_000)),)),
    Provider(
        "spare",
        "备用服务商",
        _DEMO,
        "https://spare.test",
        (("备用模型", ModelFacts(1_000_000, ("low", "medium", "high"))), ("另一个模型", ModelFacts(None))),
    ),
)


def make_service(root: Path, models) -> Service:
    return Service(root, models)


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
    parser.add_argument("--review", action="store_true")
    args = parser.parse_args()
    import uvicorn

    with tempfile.TemporaryDirectory(prefix="fake_app_", ignore_cleanup_errors=True) as root:
        app, made = build(Path(root))
        if args.review:
            print("看审核的卡：", seed_review(app.state.service, made["novel_id"]))
        print(f"假模型服务：http://127.0.0.1:{args.port}  预置的书 {made['novel_id']}，数据在 {root}（退出即删）")
        uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
