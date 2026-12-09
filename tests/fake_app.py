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

from conftest import FakeChat, FakeToolChat, ai_message, plan_reply, write_skill
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from novel_platform.app import create_app
from novel_platform.config import Settings
from novel_platform.llm.client import PROMPTS_DIR, ModelSelector, load_prompt
from novel_platform.llm.parsing import parse_guide, parse_plan_guide
from novel_platform.chat.agent import DEDUCE_SKILL_CELLS
from novel_platform.service import Service
from novel_platform.skills import library
from novel_platform.storage import beats, chat_sessions, docs, ids, lines, novels, plan, seeds
from novel_platform.storage.models import Beat

ROLES = ("skill_pick", "worldbuild_followup", "worldbuild_draft", "plan_chapter_draft")
ROLES += ("chapter_compress", "chapter_summary", "line_update", "chapter_check", "plan_chapters")
ROLES += ("beats", "beats_check", "plan_outline_directions", "chat_title", "chat_system", "draft_content")
ROLES += ("chat_world", "chat_think")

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


def reply_for(role: str, user: str) -> str:
    """假模型按"谁在问"回复。role 是系统提示词对应的提示词名；认不出的角色回一句说明，页面会把它当格式错误报出来。"""
    n = _nth(role)
    if role == "skill_pick":
        return _json({"names": []})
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
        return _json({"线记录": [], "资源变化": [], "新线候选": []})
    if role == "draft_content":  # 专门起草：按"这次要写"回一份稿
        what = user.split("\n")[1]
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
                    "种类": "进展",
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


OPENING_MARK = "## 开书要用的材料"  # 开书时随作者的消息带
HERO = "林默"
LONG_TITLE = "下班以后千万别回头因为员工手册第十三条后面多出来的那三页只有新员工看得见"


def _draft_ids(messages: list) -> list[str]:
    return [
        found[1]
        for m in messages
        if isinstance(m, ToolMessage) and m.name == "draft_content" and (found := re.match(r"稿号 (\w+)", m.content))
    ]


def opening_reply(messages: list) -> AIMessage:
    """开书对话的脚本，按"最后收到的是什么"现算。新建一本书进世界观页，依次发四句话就走得完：
    第 1 句：弹问题卡（答完记一句）；第 2 句：起草大纲、主角、故事引擎（长稿）、改书名题材；
    第 3 句：把几份稿写进去，再提资源和状态、记两站；第 4 句：记完剩下的站，弹进整卷的确认卡。"""
    said = [m for m in messages if isinstance(m, HumanMessage)]
    turn, last = len(said), messages[-1]
    context = said[-1].content

    def call(text: str, *calls: tuple) -> AIMessage:
        made = ai_message(text, *calls)
        for n, c in enumerate(made.tool_calls):
            c["id"] = f"opening_{len(messages)}_{n}"
        return made

    def ref(name: str) -> str:
        return re.search(rf"- {name}（((?:doc|faction):[0-9a-z]+)", context)[1]

    result = last.content if isinstance(last, ToolMessage) else ""
    if turn == 1:
        if result:
            return call("记下了。想好了就说「写进去」，我先把定了的写进设定。")
        options = [
            {"label": "规则生存", "description": "靠读懂规则活下来，节奏紧，每章都有一条新规则要破解，容错很低"},
            {"label": "怪谈经营", "description": "主角反过来管理这家公司"},
        ]
        question = {"id": "route", "header": "走法", "question": "规则怪谈常见两路，你偏哪个？", "options": options}
        return call(
            "同类书大多是这两种走法。",
            ("ask_user", {"type": "question", "card": {"questions": [question | {"multi": True}]}}),
        )
    if turn == 2:
        if not result:
            return call(
                "好，我起草一版。",
                ("draft_content", {"target": ref("大纲"), "brief": "按聊定的写大纲"}),
                ("draft_content", {"target": ref("未分配"), "brief": "主角是新员工", "name": HERO}),
                ("draft_content", {"target": ref("故事引擎"), "brief": "按聊过的爽点和节奏"}),
                ("set_book", {"title": LONG_TITLE, "genres": ["规则怪谈", "悬疑", "办公室"]}),
            )
        return call("几份稿在上面，行吗？认可了我写进去。")
    if turn == 3:
        if not result:
            return call("好。", *(("save_draft", {"draft_id": i}) for i in _draft_ids(messages)))
        if "已存成待确认" not in result and "记下了" not in result:
            return call(
                "",
                (
                    "propose_holdings",
                    {
                        "resources": [{"人物": HERO, "名称": "多出的三页", "说明": "只有他看得见"}],
                        "states": [{"人物": HERO, "项": "等级", "值": "试用期"}],
                    },
                ),
                ("finish_station", {"step_ids": ["core", "cast"]}),
            )
        return call("大纲、主角、书名题材写好了；金手指的资源和等级在人物页等你采纳。")
    if not result:
        return call("", ("finish_station", {"step_ids": ["power", "world", "engine"]}))
    if target := re.search(r"target=(#\S+)", result):
        card = {
            "type": "confirm",
            "text": "世界观补完了，进入正文创作吗？",
            "primary_label": "进入正文创作",
            "primary_action": "goto",
        }
        return call("各站都记下了。", ("ask_user", card | {"target": target[1]}))
    return call("好。")


def think_reply(messages: list) -> AIMessage:
    """回复前的思考：先读目录里的第一条技巧（目录空就不读），再写下思考。"""
    found = re.search(r"## 技巧目录\n- (.+?)：", messages[0].content)
    if found and not isinstance(messages[-1], ToolMessage):
        return ai_message("", ("read_skill", {"name": found[1]}))
    return AIMessage(
        content=[
            {"type": "thinking", "thinking": "（假模型）内部思考摘要：先看作者这句话要什么。"},
            {"type": "text", "text": "## 作者现在要什么\n（假模型）他想接着聊设定。\n\n## 结论\n- 先听他说完。"},
        ]
    )


VOLUME_MARK, CARD_MARK = "## 现在在聊这一卷", "## 现在在聊故事卡"
VOLUME_OUTLINE = (
    "## 这一卷讲什么\n新员工靠多出来的三页手册熬过试用期\n\n"
    "## 卷末钩子（✦ AI 建议）\n第三页上出现了他自己的名字\n\n"
    "## 关键场景\n- 公司大厅：领到比别人厚的手册\n- 档案室：翻出二十年前的入职记录；管理层突然进门\n- 天台：手册自己翻到第三页"
)
NEW_CARD = (
    f"# {LONG_TITLE}\n\n## 核心\n新员工发现下班铃响后走廊里多了一个人\n\n"
    "## 故事介绍\n他照着多出来的那一页走，别人都照着旧手册走。\n\n## 这张卡的作用\n推动主线。"
)


def planning_reply(messages: list) -> AIMessage | None:
    """聊整卷、聊故事卡的脚本，同样按"最后收到的是什么"现算；已有卡的页面返回 None，走固定回复。
    整卷页说第一句：起草卷纲；说第二句：写进去（节拍表里出现待确认节拍）→ 弹确认卡去新故事卡页。
    新故事卡页说一句：建卡并拆章（页面换到新卡页）。"""
    system, last = messages[0].content, messages[-1]
    said = next(m for m in reversed(messages) if isinstance(m, HumanMessage))
    # 卷材料随作者的消息带（变了的那一轮才带），在整段历史里找
    material = "\n".join(m.content for m in messages if isinstance(m, HumanMessage))
    done = last.name if isinstance(last, ToolMessage) else ""

    def call(text: str, *calls: tuple) -> AIMessage:
        made = ai_message(text, *calls)
        for n, c in enumerate(made.tool_calls):
            c["id"] = f"planning_{len(messages)}_{n}"
        return made

    if VOLUME_MARK in system:
        if not done:
            if drafted := _draft_ids(messages):
                return call("好，写进卷纲。", ("save_draft", {"draft_id": drafted[-1]}))
            ref = re.search(r"本卷卷纲全文（(outline:[0-9a-z]+)）", material)[1]
            args = {"target": ref, "brief": "按我们聊的写这一卷"}
            return call("好，按我们聊的起草卷纲。", ("draft_content", args))
        if done == "draft_content":
            return call("稿在上面，行吗？")
        if done == "save_draft":
            card = {
                "type": "confirm",
                "text": "卷纲写好了，去开一张故事卡吗？",
                "primary_label": "开一张故事卡",
                "primary_action": "goto",
                "target": re.search(r"target 原样填它）：(#\S+)", material)[1],
            }
            return call("", ("ask_user", card))
        return call("好。")
    if CARD_MARK in system and "“新故事卡”页" in said.content:
        if not done:
            author = said.additional_kwargs["chat"]["text"]
            return call("就按这个建。", ("create_card", {"outline": NEW_CARD, "position": "开头", "idea": author}))
        return call("卡建好了，还是建议状态：看一眼，没问题点“采纳这张卡”。")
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
        if role == "chat_world" and any(isinstance(m, HumanMessage) and OPENING_MARK in m.content for m in messages):
            return FakeToolChat(script=[opening_reply(messages)])
        if (VOLUME_MARK in system or CARD_MARK in system) and (reply := planning_reply(messages)):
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

    def record(target: dict, kind: str, text: str, **where) -> dict:
        return lines.add_record(root, nid, target["id"], kind, text, **where)

    main = line("查清手册多出的三页", "弄明白那三页是谁加的、为什么只有新员工看得见", is_main=True)
    long_ = line("公司的真正主人", "整本书最后才揭开", is_long=True)
    reference = line("二十年前的旧员工", "按真实发生的时间排，只给规划看", is_reference=True)
    absent = line("红衣前台", "夜里总在前台的那个人")
    plain = line("同期入职的老周", "和主角一起入职的同事")

    # 第 1 卷只有计划章：记录挂在卡上，没有章号
    sow_a = record(main, "伏笔", "手册第十三条后面多出三页空白", card_id=first_card)
    record(reference, "进展", "二十年前，第一个拿到多页手册的人失踪", card_id=first_card)
    seed_a = seeds.add_seed(root, nid, "手册第十三条后面多出的三页空白", line_id=main["id"], record_id=sow_a["id"])
    record(reference, "进展", "旧员工留下的工牌编号和主角只差一位", chapter_id=done[0])
    record(absent, "进展", "前台的红衣人对主角点了点头", chapter_id=done[0])  # 之后又写完 6 章，她没再出现
    sow_b = record(long_, "伏笔", "前台抽屉里上了锁的名册", chapter_id=done[1])
    seed_b = seeds.add_seed(root, nid, "前台抽屉里上了锁的名册", line_id=long_["id"], record_id=sow_b["id"])
    clash = record(main, "进展", "主角在档案室门口撞见管理层", chapter_id=done[2])
    lines.set_entries(root, nid, clash["id"], [(main["id"], "进展"), (long_["id"], "进展", "clash")])
    flow = record(plain, "进展", "老周把自己的发现告诉了主角", chapter_id=done[3])
    lines.set_entries(root, nid, flow["id"], [(plain["id"], "进展"), (main["id"], "进展", "merge")])
    record(
        main, "收束", "第三页上写着主角自己的名字", chapter_id=done[4], closes_seed_id=seed_a["id"]
    )  # 收伏笔，线还没完
    record(long_, "进展", "名册的锁上有新鲜的划痕", chapter_id=done[5])
    record(plain, "进展", "老周请了病假", chapter_id=done[6])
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
                "kind": "进展",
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


def seed(svc: Service) -> dict:
    """预置一本书：大纲已写、书名为空；一张已规划的两章卡，每章带"有什么戏"；再加第 2 卷的"线和伏笔"数据（seed_lines）。返回各个 id，测试和人看页面时用。"""
    nid = svc.create_novel("")
    outline = docs.find_by_name(svc.root, nid, "大纲", svc.categories)
    docs.write_doc(svc.root, nid, outline["id"], OUTLINE)
    novels.set_genres(svc.root, nid, ["悬疑"])
    volume = plan.first_volume(svc.root, nid)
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
    return {**made, "empty_card": empty, **seed_chat_sessions(svc, nid, volume)}


def make_service(root: Path, model=None) -> Service:
    guide = parse_guide((PROMPTS_DIR / "worldbuild_guide.json").read_text(encoding="utf-8"))
    plan_guide = parse_plan_guide((PROMPTS_DIR / "plan_guide.json").read_text(encoding="utf-8"))
    model = model or ScriptedChat(responses=[""])
    return Service(root, lambda: model, guide, plan_guide)


PLAIN_SESSION, DEDUCE_SESSION = "示例对话", "示例推演"


def seed_chat_sessions(svc: Service, nid: str, volume: str) -> dict:
    """聊天对话列表要看的数据：一个普通对话、一个推演对话（名字「示例推演」，排在最前，里面有一次查技巧）。
    聊天消息要经真正的聊天流程才会落进检查点，所以用另一个带脚本工具模型的 Service 在同一个数据文件夹里跑一遍；
    查的是推演对话才读得到的技巧（09 格），页面上应只看到「查过：…」，看不到它的原文。"""
    found = [s for s in library.readable(DEDUCE_SKILL_CELLS) if s.cell.startswith("09_")]
    if not found:  # 没有真技巧库（空库）：在数据文件夹里放一条演示技巧，页面上仍能看到「查过：」小字
        demo = svc.root / "skills_demo"
        write_skill(demo, "三十六种戏剧模型", cell="09_推演与节拍表", 正文="悲剧里要发糖：先让读者尝到甜，再拿走它。")
        os.environ["SKILLS_DIR"] = str(demo)
        found = library.readable(DEDUCE_SKILL_CELLS)
    skill = found[0]
    script = [
        ai_message("作者想先聊世界观。"),  # 世界观页回复前的思考
        ai_message("好的，我们先从卷纲聊起。"),
        ai_message("", ("read_skill", {"name": skill.name})),
        ai_message("先问一个大问题：你设计这场悲剧，核心是什么？"),
    ]
    scripted = make_service(svc.root, FakeToolChat(script=script))
    picker = ScriptedChat(responses=[""])
    scripted.get_pick_model = lambda: picker  # 开书对话每轮先挑技巧，不能吃掉上面按顺序放的回复
    made = {}
    for title, deduce, scope, text in (
        (PLAIN_SESSION, False, "world", "先聊聊世界观"),
        (DEDUCE_SESSION, True, f"volume:{volume}", "想推演女骑士这条线的悲剧"),
    ):
        session = scripted.chat.create_session(nid, deduce=deduce, started_on=scope)
        chat_sessions.set_title(svc.root, nid, session["id"], title)
        list(scripted.chat.send(nid, session["id"], scope, text))
        made["deduce_session" if deduce else "plain_session"] = session["id"]
    return {**made, "skill": skill.name, "skill_text": skill.body}


def build(root: Path):
    """(应用, 预置数据的 id)：测试和命令行共用。"""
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
