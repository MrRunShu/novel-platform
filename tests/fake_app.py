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

import fake_story
import this_copy
from conftest import FakeChat, FakeToolChat, ai_message, plan_reply, write_skill
from fake_embedder import FakeEmbedder
from fake_keys import MemoryKeys
from fake_models import FakeModels
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from pydantic import SecretStr

from novel_platform.app import create_app
from novel_platform.llm.client import PROMPTS_DIR, load_prompt
from novel_platform.llm.models import Models
from novel_platform.llm.parsing import parse_guide, parse_plan_guide
from novel_platform.llm.providers import Interface, ModelFacts, Provider
from novel_platform.service import Service
from novel_platform.skills import library, retrieve
from novel_platform.storage import cardstore, chapterstore, chat_sessions, docs, ids, lines, novels, seeds, shelf
from novel_platform.storage.app_settings import SettingsStore

this_copy.check()

ROLES = ("worldbuild_respond", "worldbuild_draft", "plan_chapter_draft")
ROLES += ("chapter_compress", "chapter_summary", "line_update", "chapter_check", "plan_chapters")
ROLES += fake_story.ROLES
ROLES += ("chat_title", "chat_system", "draft_content", "chat_world", "chat_think", "review_talk")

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


_teller = fake_story.Teller()


def reply_for(role: str, user: str) -> str:
    """假模型按"谁在问"回复。role 是系统提示词对应的提示词名；认不出的角色回一句说明，页面会把它当格式错误报出来。"""
    if role in fake_story.ROLES:  # 推演
        return _teller.reply(role, user)
    n = _nth(role)
    if role == "worldbuild_respond":  # 开书：作者答完就起草；没问的固定问题说作者已经说清楚了
        skipped = [{"n": k, "reason": "作者已经说清楚了"} for k in (2, 3)]
        return _json({"say": "好，我记下了。", "action": "draft", "question": "", "fixed": 0, "skipped": skipped})
    if role == "worldbuild_draft":
        # 作者的回答里有「坏稿」：头两次回不合格的稿（连重问一次都不合格），流程停在出错；作者点「重试」后正常起草
        if BAD_DRAFT in user and _nth(BAD_DRAFT) <= 2:
            return "不合格的稿"
        return _world_draft(user)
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
                "target": re.findall(r"target 原样填它）：(#\S+)", material)[-1],
            }
            return call(messages, "", ("ask_user", card))
        return call(messages, "好。")
    return None


class ScriptedChat(FakeChat):
    """不按顺序用完回复，而是每次按调用角色现算，页面可以反复操作。"""

    def bind_tools(self, tools, **kwargs):
        return self  # 聊天 agent 要给模型绑工具；假模型只在世界观页的思考、聊整卷时调用工具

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
    第 2 卷：卡"前情"七章已写完，卡"揭晓"两章待写（章计划里带埋伏笔、收伏笔）；第 1 卷就是上面那张卡，所以线库阶段表有"前面的卷"这一列。
    线：主线、长线、参照线、一条停了六章没出现的线，再加一条普通线；两笔预置的伏笔：一笔已收、一笔埋下还没收，
    加上"揭晓"第 1 章计划埋的一笔（计划中），伏笔视图共三笔；"揭晓"第 2 章计划收那笔没收的。相撞、汇流各有一处。"""
    root = svc.root
    volume = shelf.create_volume(root, nid, "旧档案")
    with novels.session(root, nid) as s:
        past, reveal = ids.new_id(s), ids.new_id(s)
    shelf.add_card(root, nid, past, PAST_CARD, volume_id=volume)
    done = [chapterstore.add_card_chapter(root, nid, past, f"第{n}夜", _han(200))["id"] for n in range(1, 8)]
    shelf.add_card(root, nid, reveal, PLAN_CARD, volume_id=volume)
    todo = [chapterstore.add_planned_chapter(root, nid, reveal, task=t)["id"] for t in ("翻出旧档案", "当面对质")]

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
        root, nid, reveal, todo[0], {"plant": [{"what": "档案柜里少了一格", "plan_close": "第 2 章"}]}
    )
    seeds.update_chapter_plan(root, nid, reveal, todo[1], {"close": [{"seed_id": seed_b["id"]}]})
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


TENSIONS = [2, 3, 5, 2, 4]  # 张力分验收用：卡"张力曲线"的五章，页面上章列表依次显示这五个分，聚焦页标题右边画成折线


def seed_tension_card(svc: Service, nid: str, before: str) -> str:
    """一张已规划、五章都打了张力分（TENSIONS）的卡，走存储函数直接写库。它不属于任何卷，排在 before（一卷）前面。"""
    with novels.session(svc.root, nid) as s:
        card = ids.new_id(s)
    shelf.add_card(svc.root, nid, card, "# 张力曲线\n\n## 核心\n一夜里的五次起伏", before_id=before)
    for n, score in enumerate(TENSIONS, start=1):
        row = chapterstore.add_planned_chapter(svc.root, nid, card, task=f"第{n}个起伏")
        chapterstore.update_chapter(svc.root, nid, card, row["id"], {"tension": score})
    return card


def seed_written_chapter(svc: Service, nid: str, before: str) -> dict:
    """一张只有一章的卡，那一章已写过，带开写时的写章组件快照：聚焦页点开「展开细节」时显示它用过的技巧名。
    它不属于任何卷，排在 before（一卷）前面。"""
    with novels.session(svc.root, nid) as s:
        card = ids.new_id(s)
    shelf.add_card(svc.root, nid, card, "# 已写过的卡\n\n## 核心\n一章已经写完", before_id=before)
    chapter = chapterstore.add_card_chapter(svc.root, nid, card, "带快照的一章", _han(300))
    bundle = {
        "sections": [{"key": "task", "title": "本章任务", "text": "这一章已经写完了"}],
        "withheld": [],
        "is_last": True,
        "skill_names": ["开头先给钩子", "悬疑里埋线索"],
        "derived_switches": [],
    }
    chapterstore.update_chapter(svc.root, nid, card, chapter["id"], {"bundle": bundle})
    return {"written_card": card, "written_chapter": chapter["id"]}


def seed(svc: Service) -> dict:
    """预置一本书：大纲已写、书名为空；一张已规划的两章卡，每章带"有什么戏"；再加第 2 卷的"线和伏笔"数据（seed_lines）。返回各个 id，测试和人看页面时用。"""
    nid = svc.create_novel("")
    volume = shelf.create_volume(svc.root, nid, "入职")  # 预置书有两卷，另有两张不属于任何卷的卡
    outline = docs.find_by_name(svc.root, nid, "大纲", svc.categories)
    docs.write_doc(svc.root, nid, outline["id"], OUTLINE)
    novels.set_genres(svc.root, nid, ["悬疑"])
    with novels.session(svc.root, nid) as s:
        card = ids.new_id(s)
    shelf.add_card(svc.root, nid, card, CARD, volume_id=volume)
    chapters = []
    for n, (task, scenes) in enumerate(zip(TASKS, SCENES), start=1):
        row = chapterstore.add_planned_chapter(svc.root, nid, card, task=task)
        chapterstore.update_chapter(svc.root, nid, card, row["id"], {"end_state": f"章末{n}", "switches": scenes})
        chapters.append(row["id"])
    cardstore.set_card_endpoint(svc.root, nid, card, "终点：新员工读到第十三条")
    made = {"novel_id": nid, "volume": volume, "card_id": card, "chapter_ids": chapters}
    made |= seed_lines(svc, nid, card)
    made["suggested_card"] = cardstore.new_card_id(svc.root, nid)
    shelf.add_card(
        svc.root, nid, made["suggested_card"], IDEA_CARD, source="ai", pending=cardstore.PENDING_NEW, volume_id=volume
    )  # 等采纳、还没有章的建议卡
    with novels.session(svc.root, nid) as s:
        empty = ids.new_id(s)
    shelf.add_card(svc.root, nid, empty, "# 空卡", volume_id=made["volume2"])  # 没有内容的卡
    # 两张不属于任何卷的卡，排在两卷前面：书下那一列里卡和卷混着排
    made["tension_card"] = seed_tension_card(svc, nid, volume)
    made |= seed_written_chapter(svc, nid, made["tension_card"])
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
    guide = parse_guide((PROMPTS_DIR / "worldbuild_guide.json").read_text(encoding="utf-8"))
    plan_guide = parse_plan_guide((PROMPTS_DIR / "plan_guide.json").read_text(encoding="utf-8"))
    return Service(root, models, guide, plan_guide)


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
