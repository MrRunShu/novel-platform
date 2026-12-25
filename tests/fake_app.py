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

import this_copy
from conftest import FakeChat, FakeToolChat, ai_message, plan_reply, write_skill
from fake_embedder import FakeEmbedder
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from novel_platform.app import create_app
from novel_platform.config import Settings
from novel_platform.llm.client import PROMPTS_DIR, ModelSelector, load_prompt
from novel_platform.llm.parsing import parse_guide, parse_plan_guide
from novel_platform.service import Service
from novel_platform.skills import library, retrieve
from novel_platform.storage import beats, chat_sessions, docs, ids, lines, novels, plan, seeds
from novel_platform.storage.models import Beat

this_copy.check()

ROLES = ("worldbuild_respond", "worldbuild_draft", "plan_chapter_draft")
ROLES += ("chapter_compress", "chapter_summary", "line_update", "chapter_check", "plan_chapters")
ROLES += ("beats", "beats_check", "plan_outline_directions", "chat_title", "chat_system", "draft_content")
ROLES += ("chat_world", "chat_think", "mainline_respond", "mainline_draft", "plan_outline_draft", "review")
ROLES += ("review_talk",)

# 审核清单：一条能记成伏笔的、一条能补故事卡的
_REVIEW = {
    "问题": [
        {"本卡": "第 1 章", "类别": "像伏笔", "问题": "手册多出的三页没进伏笔清单", "原句": "手册又厚了一点。"},
        {
            "本卡": "第 1 章",
            "类别": "可以更精彩",
            "问题": "发现手册的过程太顺",
            "建议": "先让主角付一次代价",
            "技巧": "代价先行",
            "补卡": {"标题": "手册的代价", "故事": "主角为多看一页手册付出代价。"},
        },
    ],
    "张力": [{"本卡": "第 1 章", "分": 3}],
}

OUTLINE = (
    "预计篇幅：200 万字\n"
    "卖点一句话：规则怪谈里的新员工，拿到的手册和别人不一样\n"
    "核心定位：规则怪谈 × 职场反差\n"
    "故事内核：新员工靠一本多出三页的员工手册，在怪谈公司里活下来\n"
    "主线：查清手册为什么多出三页"
)
CARD = "# 入职第一夜\n\n## 核心\n新员工发现手册多出三页\n\n## 章节安排（建议）\n1. 入席：公司设宴\n2. 夜谈：说出真相"
ENGINE_DRAFT = "\n".join(
    f"{head}：" + "新员工每过一夜就在手册上多看懂一条规则，代价是忘掉一件自己的事。" * 3
    for head in ("爽点来源", "松紧节奏", "冲突来源", "总基调与文风", "中段燃料")
)
TASKS = ("压缩后能降到 3000 字以内的长章", "压缩后仍超过 3000 字的长章")  # 任务文字里的标记决定假模型回哪种稿
SCENES = (["打斗戏", "谈判戏"], [])  # 每章勾选的"有什么戏"

# 用到的次数：换一批、重复操作时回复要变，页面才看得出来
_calls: dict[str, int] = {}


def _nth(role: str) -> int:
    _calls[role] = _calls.get(role, 0) + 1
    return _calls[role]


def _han(n: int) -> str:
    """恰好 n 个汉字的正文，每 20 字一个句号（句号不算汉字）。"""
    sentence = "夜里的走廊很长手册上多出来的三页写着没人读过的规则"
    pure = (sentence * (n // len(sentence) + 1))[:n]
    return "。".join(pure[i : i + 20] for i in range(0, n, 20)) + "。"


def _chapter(title: str, han_count: int) -> str:
    return f"# {title}\n\n" + _han(han_count)


def _json(value) -> str:
    return json.dumps(value, ensure_ascii=False)


BAD_DRAFT = "坏稿"  # 演示开书出错暂停：见 reply_for
CAST_STEP = "角色骨架与反派"  # 指导文件里第 2 站的标题：这一站把主角放进新派系「夜班组」
CREW = "夜班组"
WORLD_DRAFTS = {
    "大纲": OUTLINE,
    "故事引擎": ENGINE_DRAFT,
    "未分配": "## 反派（名字待定）\n标签：反派\n\n（待定）",
    CREW: "公司夜里值班的小组，主角刚被分进来。\n\n## 林默\n标签：主角、新员工\n\n"
    "新员工，说话慢半拍，遇事先记在手册背面；手册比别人多出三页。（✦ AI 建议）",
}


def _world_draft(user: str) -> str:
    """开书起草：按"本步要写的文件"里列的名字，每份回一段稿。
    第 2 站另写一份新派系文件「夜班组」，主角在里面；之后改人物的站，「本步要写的文件」里会列出它（主角所在的派系）。"""
    section = user.split("本步要写的文件：")[1].split("\n## ")[0]
    names = re.findall(r"^### (.+)$", section, re.M)
    if f"步骤：{CAST_STEP}" in user and CREW not in names:
        names.append(CREW)
    return "\n".join(f"【{n}】\n{WORLD_DRAFTS.get(n, '（✦ AI 建议）' + n + '的内容')}" for n in names)


def _mainline_node(goal: str, change: str, why: str) -> dict:
    return {"谁": HERO, "地点": "公司", "目标": goal, "冲突": "（待定）", "结果": "（待定）", "主角变化": change,
            "理由": why, "备注": "", "埋下": "", "回收伏笔": ""}  # fmt: skip


def _mainline_draft(user: str, n: int) -> str:
    """卷页主线起草：开头、中间一件事、卷末三个节点；书里还没有主线时起一条新线（名字带次数，不和线库重名）。"""
    line = None if "书里已有主线" in user else {"名字": f"手册之谜{n}", "作用": "查清手册为什么多出三页"}
    mark = "（改稿）" if "修改要求" in user else ""  # 改稿时目标带记号，页面上分得出新旧稿
    nodes = [
        _mainline_node("入职第一夜活下来" + mark, "从不信规则到半信半疑", "主角的想要：先活下来"),
        _mainline_node("读懂手册多出的第一页" + mark, "开始主动查规则", "因果串起线的节点：活下来所以要查"),
        _mainline_node("找到写下三页的人" + mark, "从被动求生到主动追查", "主线串剧情逐级升：卷末升一级"),
    ]
    return _json({"线": line, "节点": nodes})


def _outline_draft(user: str) -> str:
    """卷页卷纲一步的起草：以「## 这一卷讲什么」开头的一份卷纲；改稿时带记号，页面上分得出新旧稿。"""
    mark = "（改稿）" if "修改要求" in user else ""
    return (
        f"## 这一卷讲什么\n新员工靠多出来的三页手册熬过试用期，找到写下三页的人{mark}\n\n"
        "## 想要、阻碍、卷末状态\n- **他想要的**：活过试用期\n- **拦着他的**：公司的规则和管理层\n"
        "- **卷末他处在**：知道三页是谁写的\n\n"
        "## 主线\n- 林默在公司：入职第一夜活下来；规则杀人；他照着第一页活下来\n"
        "- 林默在档案室：找到写下三页的人；管理层进门；他拍下半页记录"
    )


def _line_update(user: str) -> str:
    """写完后更新：在本章计划的第一条线上记一条记录，原文取正文第一句；计划里没有线就用线库里的第一条线
    （假规划不给章挂线，页面验收要看到节点下有记录）；线库也是空的就什么都不记。"""
    body = user.split("本章正文：\n", 1)[1].split("\n\n本章计划的线", 1)[0]
    planned = re.search(r"本章计划的线（只是计划，以正文为准）：\n- ([^\n——]+)", user)
    library = re.search(r"【线库里的线】[^\n]*\n- ([^；\n]+)；", user)
    found = planned or library
    first = re.match(r"[^。！？]*[。！？]", body.strip())
    if found is None or first is None:
        return _json({"线记录": [], "资源变化": [], "新线候选": []})
    record = {
        "线": found.group(1).strip(),
        "原文": first.group(0),
        "说明": "这一章在这条线上写了这件事",
        "收的伏笔": "",
        "收了这条线": False,
    }
    return _json({"线记录": [record], "资源变化": [], "新线候选": []})


def reply_for(role: str, user: str) -> str:
    """假模型按"谁在问"回复。role 是系统提示词对应的提示词名；认不出的角色回一句说明，页面会把它当格式错误报出来。"""
    n = _nth(role)
    if role == "worldbuild_respond":  # 开书：作者答完就起草；没问的固定问题说作者已经说清楚了
        skipped = [{"n": k, "reason": "作者已经说清楚了"} for k in (2, 3)]
        return _json({"say": "好，我记下了。", "action": "draft", "question": "", "fixed": 0, "skipped": skipped})
    if role == "worldbuild_draft":
        # 作者的回答里有「坏稿」：头两次回不合格的稿（连重问一次都不合格），流程停在出错；作者点「重试」后正常起草
        if BAD_DRAFT in user and _nth(BAD_DRAFT) <= 2:
            return "不合格的稿"
        return _world_draft(user)
    if role == "mainline_respond":  # 卷页主线：第 2 个固定问题没问过就去问它，问过了就起草
        if "2（还没问）" in user:
            question = "卷末你想让他走到哪一步？打赢谁、得到什么、变成什么样都行，说个大概"
            return _json({"say": "开头记下了。", "action": "ask", "question": question, "fixed": 2, "skipped": []})
        return _json(
            {"say": "开头和卷末都有了，我写一稿给你看。", "action": "draft", "question": "", "fixed": 0, "skipped": []}
        )
    if role == "mainline_draft":
        return _mainline_draft(user, n)
    if role == "plan_outline_draft":  # 卷页卷纲一步：刚进入就起草，不调回应
        return _outline_draft(user)
    if role == "review_talk":  # 看稿时作者说话：话里有「改」字就改稿，否则只讨论
        said = user.split("## 作者这句话", 1)[1].split("## 还能不能改稿", 1)[0]
        if "改" in said:
            return _json({"say": "好，我按这个改。", "action": "revise"})
        return _json({"say": "（假模型）我听明白了，稿先不动；要改就说「改一下」。", "action": "discuss"})
    if role == "plan_chapters":
        return plan_reply(2)
    if role == "plan_chapter_draft":
        return (
            _chapter("入席", 3300)
            if TASKS[0] in user
            else _chapter("夜谈", 3400)
            if TASKS[1] in user
            else _chapter("短章", 800)
        )
    if role == "chapter_compress":
        return _chapter("入席", 2500) if "入席" in user else _chapter("夜谈", 3200)  # 第二章压缩后仍超限
    if role == "chapter_summary":
        return "新员工在宴上发现手册多出三页。"
    if role == "line_update":
        return _line_update(user)
    if role == "review":
        return _json(_REVIEW)
    if role == "draft_content":  # 专门起草：按"这次要写"回一份稿
        what = user.split("## 这次要写\n", 1)[1].split("\n")[0]  # 前面可能有「## 要照做的写作技巧」一节，不能按行号取
        if what == "大纲":
            return OUTLINE
        if what.startswith("人物"):
            return "标签：主角、新员工\n\n新员工，说话慢半拍，遇事先记在手册背面。（✦ AI 建议）"
        if what.endswith("卷纲"):
            return VOLUME_OUTLINE
        return ENGINE_DRAFT
    if role == "chapter_check":
        return _json({"reached": True, "note": ""})
    if role == "beats":  # 聊天里"提几个节拍"：回一个不挂线的场景，每次编号不同
        return _json(
            {
                "beats": [
                    {
                        "谁": "主角",
                        "地点": "前台",
                        "目标": f"第{n}次探前台抽屉",
                        "冲突": "红衣人盯着他",
                        "结果": "抽屉里的名册少了一页",
                    }
                ]
            }
        )
    if (
        role == "beats_check"
    ):  # 按输入里的 id 逐个回：相邻交替"所以／但是"，第 2 个节拍"选择没暴露缺口"，最后一个"对手没更难"
        found = re.findall(r"id ([0-9a-z]{12})", user)
        verdicts = [
            {
                "id": i,
                "state_changed": True,
                "exposes_gap": k != 1,
                "opponent_harder": k != len(found) - 1,
                "reasons": {},
            }
            for k, i in enumerate(found)
        ]
        for k, v in enumerate(verdicts):
            if not v["exposes_gap"]:
                v["reasons"]["exposes_gap"] = "这一场主角没有做选择"
            if not v["opponent_harder"]:
                v["reasons"]["opponent_harder"] = "对手和上一次差不多难"
        return _json(
            {
                "links": [
                    {"from_id": a, "to_id": b, "link": "所以" if k % 2 == 0 else "但是"}
                    for k, (a, b) in enumerate(zip(found, found[1:]))
                ],
                "items": verdicts,
            }
        )
    if (
        role == "plan_outline_directions"
    ):  # 节拍表为空的卡页会带"节拍建议"（没有节拍表的卷才有这一项，见 prompts/plan_outline_directions.md）
        out = {"directions": [{"title": f"方向{i}", "desc": f"第{n}次提的方向{i}"} for i in (1, 2, 3)]}
        if "这一卷还没有节拍表" in user:
            out["节拍建议"] = [
                {
                    "谁": "新员工",
                    "地点": "档案室",
                    "线": "查清手册多出的三页",
                    "目标": "翻档案找第十三条",
                    "冲突": "管理层突然进门",
                    "结果": "只拍下半页",
                },
                {
                    "谁": "老周",
                    "地点": "走廊",
                    "目标": "提醒主角别回头",
                    "冲突": "身后有脚步声",
                    "结果": "两人一起跑掉",
                },
            ]
        return _json(out)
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
        if isinstance(m, ToolMessage) and m.name == "draft_content" and (found := re.match(r"稿号 (\w+)", m.content))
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


VOLUME_MARK, CARD_MARK = "## 现在在聊这一卷", "## 现在在聊故事卡"
VOLUME_OUTLINE = (
    "## 这一卷讲什么\n新员工靠多出来的三页手册熬过试用期\n\n"
    "## 想要、阻碍、卷末状态（✦ AI 建议）\n- **卷末他处在**：第三页上出现了他自己的名字\n\n"
    "## 主线\n- 公司大厅：领到比别人厚的手册\n- 档案室：翻出二十年前的入职记录；管理层突然进门\n- 天台：手册自己翻到第三页"
)
NEW_CARD = (
    f"# {LONG_TITLE}\n\n## 核心\n新员工发现下班铃响后走廊里多了一个人\n\n"
    "## 故事介绍\n他照着多出来的那一页走，别人都照着旧手册走。\n\n## 这张卡的作用\n推动主线。"
)


def call(messages: list, text: str, *calls: tuple) -> AIMessage:
    """脚本里的一条回复：tool_call 的 id 按这一轮消息数编，同一段对话里不重名。"""
    made = ai_message(text, *calls)
    for n, c in enumerate(made.tool_calls):
        c["id"] = f"planning_{len(messages)}_{n}"
    return made


def _free_beat(table: str) -> str | None:
    """节拍表文字里第一个没开写的节拍 id；没有就是 None。"""
    free = (
        m[1] for m in re.finditer(r"- 第 \d+ 个（id ([0-9a-z]+)）：(.*)", table) if "（卡已开写，不能改）" not in m[2]
    )
    return next(free, None)


def world_reply(messages: list) -> AIMessage | None:
    """世界观页、线库页（范围都是 world）的脚本：作者说的话里有「删了」时，先 read_beats 读第 1 卷，
    再删第一个没开写的节拍（不写 volume：卷由节拍 id 决定），最后回一句；别的话返回 None，走固定回复。"""
    said = next(m for m in reversed(messages) if isinstance(m, HumanMessage))
    if "删了" not in said.additional_kwargs["chat"]["text"]:
        return None
    last = messages[-1]
    done = last.name if isinstance(last, ToolMessage) else ""
    if done == "read_beats":
        beat = _free_beat(last.content)
        if beat is None:
            return call(messages, "第 1 卷没有能删的节拍。")
        ops = [{"op": "delete", "beat": beat}]
        return call(messages, "", ("edit_beats", {"ops": ops, "summary": "删掉了一个节点"}))
    if done == "edit_beats":
        return call(messages, "删好了，不对可以点撤销。")
    return call(messages, "", ("read_beats", {"volume": 1}))


def planning_reply(messages: list) -> AIMessage | None:
    """聊整卷、聊故事卡的脚本，同样按"最后收到的是什么"现算；已有卡的页面返回 None，走固定回复。
    整卷页说第一句：起草卷纲；说第二句：写进去（节拍表里出现待确认节拍）→ 弹确认卡去新故事卡页。
    整卷页说的话里有「删了」：删掉节拍表里第一个没开写的节拍（edit_beats），聊天里出现可撤销的「已改」行。
    世界观页、线库页（范围都是 world）说的话里有「删了」：先 read_beats 读第 1 卷，再删第一个没开写的节拍（见 world_reply）。
    新故事卡页说一句：建卡并拆章（页面换到新卡页）。"""
    system, last = messages[0].content, messages[-1]
    said = next(m for m in reversed(messages) if isinstance(m, HumanMessage))
    # 卷材料随作者的消息带（变了的那一轮才带），在整段历史里找
    material = "\n".join(m.content for m in messages if isinstance(m, HumanMessage))
    done = last.name if isinstance(last, ToolMessage) else ""

    if VOLUME_MARK in system:
        if not done and "删了" in said.additional_kwargs["chat"]["text"]:
            table = material.rsplit("### 本卷节拍表", 1)[-1].split("\n###", 1)[0]  # 最近一次带来的节拍表
            if beat := _free_beat(table):
                ops = [{"op": "delete", "beat": beat}]
                return call(messages, "", ("edit_beats", {"ops": ops, "summary": "删掉了一个节点"}))
        if done == "edit_beats":
            return call(messages, "删好了，不对可以点撤销。")
        if not done:
            if drafted := _draft_ids(messages):
                return call(messages, "好，写进卷纲。", ("save_draft", {"draft_id": drafted[-1]}))
            ref = re.search(r"本卷卷纲全文（(outline:[0-9a-z]+)）", material)[1]
            args = {"target": ref, "brief": "按我们聊的写这一卷"}
            return call(messages, "好，按我们聊的起草卷纲。", ("draft_content", args))
        if done == "draft_content":
            return call(messages, "稿在上面，行吗？")
        if done == "save_draft":
            card = {
                "type": "confirm",
                "text": "卷纲写好了，去开一张故事卡吗？",
                "primary_label": "开一张故事卡",
                "primary_action": "goto",
                "target": re.search(r"target 原样填它）：(#\S+)", material)[1],
            }
            return call(messages, "", ("ask_user", card))
        return call(messages, "好。")
    if CARD_MARK in system and "“新故事卡”页" in said.content:
        if not done:
            author = said.additional_kwargs["chat"]["text"]
            return call(
                messages, "就按这个建。", ("create_card", {"outline": NEW_CARD, "position": "开头", "idea": author})
            )
        return call(messages, "卡建好了，还是建议状态：看一眼，没问题点“采纳这张卡”。")
    return None


class ScriptedChat(FakeChat):
    """不按顺序用完回复，而是每次按调用角色现算，页面可以反复操作。"""

    def bind_tools(self, tools, **kwargs):
        return self  # 聊天 agent 要给模型绑工具；假模型只在开书、聊整卷、聊新卡时调用工具

    def _scripted(self, messages) -> FakeToolChat | None:
        system = messages[0].content
        role = role_of(system)
        if role == "chat_think":
            return FakeToolChat(script=[think_reply(messages)])
        if (VOLUME_MARK in system or CARD_MARK in system) and (reply := planning_reply(messages)):
            return FakeToolChat(script=[reply])
        if role == "chat_world" and (reply := world_reply(messages)):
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
PLAN_CARD = "# 揭晓\n\n## 核心\n撕掉的一页被找到\n\n## 章节安排（建议）\n1. 翻档案\n2. 对质"


def seed_lines(svc: Service, nid: str, first_volume: str, first_card: str) -> dict:
    """「线和伏笔」页面要看的数据，全部走存储函数直接写库（不靠模型回复）。
    第 2 卷：卡"前情"七章已写完，卡"揭晓"两章待写（章计划里带埋伏笔、收伏笔）；第 1 卷就是上面那张卡，所以线库阶段表有"前面的卷"这一列。
    线：主线、长线、参照线、一条停了六章没出现的线，再加一条普通线；两笔预置的伏笔：一笔已收、一笔埋下还没收，
    加上"揭晓"第 1 章计划埋的一笔（计划中），伏笔视图共三笔；"揭晓"第 2 章计划收那笔没收的。相撞、汇流各有一处。"""
    root = svc.root
    volume = plan.create_volume(root, nid)
    with novels.session(root, nid) as s:
        past, reveal = ids.new_id(s), ids.new_id(s)
    plan.add_card(root, nid, past, "开头", PAST_CARD, volume=volume)
    done = [plan.add_card_chapter(root, nid, past, f"第{n}夜", _han(200), volume=volume)["id"] for n in range(1, 8)]
    plan.add_card(root, nid, reveal, "卷末尾", PLAN_CARD, volume=volume)
    todo = [
        plan.add_planned_chapter(root, nid, reveal, volume=volume, task=t)["id"] for t in ("翻出旧档案", "当面对质")
    ]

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
    seeds.update_chapter_plan(
        root, nid, reveal, todo[0], {"plant": [{"what": "档案柜里少了一格", "plan_close": "第 2 章"}]}, volume=volume
    )
    seeds.update_chapter_plan(root, nid, reveal, todo[1], {"close": [{"seed_id": seed_b["id"]}]}, volume=volume)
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


def seed_beats(svc: Service, nid: str, volume: str, main_line: str) -> list[str]:
    """第 1 卷的节拍表：4 个节拍（挂线的、不挂线的、AI 提的待确认的、属于一张建议卡的），全部走存储函数直接写库。
    前两个是已确认、没有卡、相邻的，页面上可以勾选合成建议卡；第 2 卷没有节拍，所以那里的空卡提方向时会带节拍建议。"""
    root = svc.root
    made = [
        beats.add_beat(
            root,
            nid,
            volume,
            {
                "who": "新员工",
                "place": "公司大厅",
                "goal": "领到入职手册",
                "conflict": "前台的红衣人一直盯着他",
                "outcome": "手册比别人的多三页；安心 → 不安",
                "plant": "手册第十三条后面多出三页",
                "line_id": main_line,
            },
        ),
        beats.add_beat(
            root,
            nid,
            volume,
            {
                "who": "老周",
                "place": "茶水间",
                "goal": "探听手册的来历",
                "conflict": "老周一直岔开话题",
                "outcome": "知道别人的手册只有薄薄一本",
            },
        ),
        beats.add_beat(
            root,
            nid,
            volume,
            {
                "who": "新员工",
                "place": "档案室",
                "goal": "翻出二十年前的入职记录",
                "conflict": "管理层提前巡视",
                "outcome": "找到半页记录；好奇 → 被盯上",
            },
            state="pending",
        ),
        beats.add_beat(
            root,
            nid,
            volume,
            {
                "who": "主角",
                "place": "天台",
                "goal": "把手册带出公司",
                "conflict": "大门在午夜自己锁上",
                "outcome": "手册自己翻到第三页",
            },
        ),
    ]
    with novels.session(root, nid) as s:
        card = ids.new_id(s)
    body = plan.idea_card_body("天台上的手册", "主角把手册带到天台，午夜大门锁上")
    plan.add_card(root, nid, card, "", body, source="ai", pending=plan.PENDING_NEW, volume=volume)
    with novels.session(root, nid) as s:
        s.get(Beat, made[3]["id"]).card_id = card
    return [b["id"] for b in made]


TENSIONS = [2, 3, 5, 2, 4]  # 张力分验收用：卡"张力曲线"的五章，页面上章列表依次显示这五个分，聚焦页标题右边画成折线


def seed_tension_card(svc: Service, nid: str, volume: str) -> str:
    """一张已规划、五章都打了张力分（TENSIONS）的卡，走存储函数直接写库。"""
    with novels.session(svc.root, nid) as s:
        card = ids.new_id(s)
    plan.add_card(svc.root, nid, card, "卷中部", "# 张力曲线\n\n## 核心\n一夜里的五次起伏", volume=volume)
    for n, score in enumerate(TENSIONS, start=1):
        row = plan.add_planned_chapter(svc.root, nid, card, volume=volume, task=f"第{n}个起伏")
        plan.update_chapter(svc.root, nid, card, row["id"], {"tension": score}, volume=volume)
    return card


OLD_SKILL_NAMES = {"always": ["开头先给钩子"], "picked": ["悬疑里埋线索"], "switched": ["打斗写反馈不写招式"]}


def seed_written_chapter(svc: Service, nid: str, volume: str) -> dict:
    """一张只有一章的卡，那一章已写过，开写时的写章组件快照用旧格式（skill_names 是 {always, picked, switched}
    三类名字的字典）：聊天里的聚焦页点开「展开细节」时，要把三类名字合起来显示、不能报错。"""
    with novels.session(svc.root, nid) as s:
        card = ids.new_id(s)
    plan.add_card(svc.root, nid, card, "卷末尾", "# 已写过的卡\n\n## 核心\n一章已经写完", volume=volume)
    chapter = plan.add_card_chapter(svc.root, nid, card, "旧快照那一章", _han(300), volume=volume)
    old_bundle = {
        "sections": [{"key": "task", "title": "本章任务", "text": "这一章已经写完了"}],
        "withheld": [],
        "is_last": True,
        "skill_names": OLD_SKILL_NAMES,
        "derived_switches": [],
    }
    plan.update_chapter(svc.root, nid, card, chapter["id"], {"bundle": old_bundle}, volume=volume)
    return {"written_card": card, "written_chapter": chapter["id"]}


def seed(svc: Service) -> dict:
    """预置一本书：大纲已写、书名为空；一张已规划的两章卡，每章带"有什么戏"；再加第 2 卷的"线和伏笔"数据（seed_lines）。返回各个 id，测试和人看页面时用。
    第 1 卷记为固定流程（主线、卷纲）都已做完（卷纲页走自由聊天，能演示聊天改节拍）；第 2 卷没做完，进卷纲页走固定流程。"""
    nid = svc.create_novel("")
    volume = plan.create_volume(svc.root, nid)  # 新书不自带卷：预置书照旧要有第一卷
    for step_id in plan.VOLUME_STEPS:
        plan.mark_volume_step_done(svc.root, nid, volume, step_id)
    outline = docs.find_by_name(svc.root, nid, "大纲", svc.categories)
    docs.write_doc(svc.root, nid, outline["id"], OUTLINE)
    novels.set_genres(svc.root, nid, ["悬疑"])
    with novels.session(svc.root, nid) as s:
        card = ids.new_id(s)
    plan.add_card(svc.root, nid, card, "开头", CARD, volume=volume)
    chapters = []
    for n, (task, scenes) in enumerate(zip(TASKS, SCENES), start=1):
        row = plan.add_planned_chapter(svc.root, nid, card, volume=volume, task=task)
        plan.update_chapter(
            svc.root, nid, card, row["id"], {"end_state": f"章末{n}", "switches": scenes}, volume=volume
        )
        chapters.append(row["id"])
    plan.set_card_endpoint(svc.root, nid, card, "终点：新员工读到第十三条", volume=volume)
    made = {"novel_id": nid, "volume": volume, "card_id": card, "chapter_ids": chapters}
    made |= seed_lines(svc, nid, volume, card)
    made["beat_ids"] = seed_beats(svc, nid, volume, made["lines"]["main"])
    with novels.session(svc.root, nid) as s:
        empty = ids.new_id(s)
    plan.add_card(
        svc.root, nid, empty, "卷中部", "# 空卡", volume=made["volume2"]
    )  # 没有内容的卡：页面上提方向的按钮旁边有"会参考…"
    made["tension_card"] = seed_tension_card(svc, nid, made["volume2"])
    made |= seed_written_chapter(svc, nid, volume)
    return {**made, "empty_card": empty, **seed_chat_sessions(svc, nid, volume)}


def make_service(root: Path, model=None) -> Service:
    guide = parse_guide((PROMPTS_DIR / "worldbuild_guide.json").read_text(encoding="utf-8"))
    plan_guide = parse_plan_guide((PROMPTS_DIR / "plan_guide.json").read_text(encoding="utf-8"))
    model = model or ScriptedChat(responses=[""])
    return Service(root, lambda: model, guide, plan_guide)


PLAIN_SESSION, DEDUCE_SESSION = "示例对话", "示例推演"
DEDUCE_SKILL_QUERY = "推演悲剧：让读者先尝到甜再失去"


def seed_chat_sessions(svc: Service, nid: str, volume: str) -> dict:
    """聊天对话列表要看的数据：一个普通对话、一个推演对话（名字「示例推演」，排在最前，里面有一次查技巧）。
    聊天消息要经真正的聊天流程才会落进检查点，所以用另一个带脚本工具模型的 Service 在同一个数据文件夹里跑一遍；
    推演对话里 AI 用 find_skills 搜了一次技巧，页面上应只看到「查过：…」，看不到技巧原文。"""
    query = DEDUCE_SKILL_QUERY
    found = retrieve.find(
        query
    )  # 假向量化器、示例技巧库（build 里装好）：结果固定，和下面脚本里 find_skills 搜到的一样
    script = [
        ai_message("作者想先聊世界观。"),  # 世界观页回复前的思考
        ai_message("好的，我们先从卷纲聊起。"),
        ai_message("", ("find_skills", {"query": query})),
        ai_message("先问一个大问题：你设计这场悲剧，核心是什么？"),
    ]
    scripted = make_service(svc.root, FakeToolChat(script=script))
    made = {}
    for title, deduce, scope, text in (
        (PLAIN_SESSION, False, "world", "先聊聊世界观"),
        (DEDUCE_SESSION, True, f"volume:{volume}", "想推演女骑士这条线的悲剧"),
    ):
        session = scripted.chat.create_session(nid, deduce=deduce, started_on=scope)
        chat_sessions.set_title(svc.root, nid, session["id"], title)
        list(scripted.chat.send(nid, session["id"], scope, text))
        made["deduce_session" if deduce else "plain_session"] = session["id"]
    return {**made, "skills": [x.name for x in found], "skill_text": library.render(found)}


DEMO_SKILLS = (  # (标题, 主旨, 小标题, 适用)：新格式的示例技巧，几条够页面上看「会加载的技巧」标签
    ("三十六种戏剧模型", "悲剧里要发糖：先让读者尝到甜，再拿走它。", "先给甜再拿走", "推演悲剧、设计一条线的结局"),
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
    os.environ["SKILLS_DIR"] = str(make_demo_library(root))
    FakeEmbedder().install()
    svc = make_service(root)
    # 页面右下角的"选择模型"要读 /api/model：给一个没有密钥的选择器，页面不报 400；真正的回复仍来自 ScriptedChat
    settings = Settings(root, "", "fake", "deepseek", "", "")
    return create_app(svc, ModelSelector(settings, root)), seed(svc)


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
