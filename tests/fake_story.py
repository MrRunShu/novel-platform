"""会推故事的假模型：看是哪份提示词、第几步，现算一个合格的回复。测试只写和平常不一样的那几步。

    teller = Teller({("deduce_think", 3): thought("桥断了", fork=True)}, ends_at=12)

键是 (提示词名, 第几步)；值是一个回复，或按次数用的几个回复（用完了照平常的来）。没有步号的提示词步号是 0。
calls 记下每次 (提示词名, 第几步, 发出去的全文)。
"""

import json
import re
import threading
from collections import Counter

from conftest import FakeChat
from pydantic import Field

from novel_platform.llm.client import load_prompt

ROLES = (
    "deduce_think", "deduce_twist", "deduce_result", "deduce_recap", "review_step", "review_rejoin", "review_route",
    "review_clash", "card_ideas", "stage_split", "stage_describe", "stage_expand", "step_register", "volume_fill",
    "volume_options", "volume_step",
)  # fmt: skip


def thought(event="", *, ways=("绕路", "硬闯"), **more) -> dict:
    """想一步的回复。more：走向不同、线、新线、新东西……"""
    given = ways if event else ways[:1]
    return {"变故": event, "短句": event[:10], "怎么办": [{"做法": x, "会怎样": f"{x}会怎样"} for x in given], **more}


def outcome(result="过去了", *, done=True, **more) -> dict:
    return {"办成": done, "结果": result, **more}


def new(name, kind="人物", intro="一句话", hinders=False) -> dict:
    return {"类": kind, "名字": name, "一句话": intro, "拦路": hinders}


def fault(quote, why="说不通", **more) -> dict:
    return {"原话": quote, "为什么": why, "怎么改": "换个写法", **more}


def described(user: str, **more) -> dict:
    """问到哪几段就写哪几段。"""
    numbers = re.findall(r"第 (\d+) 个", user.split("## 要写的阶段\n")[-1])
    return {"阶段": [{"第几个": int(n), "名称": f"名称{n}", "介绍": f"介绍{n}", **more} for n in numbers]}


def filled(user: str, **cells) -> dict:
    """要哪几格就写哪几格。"""
    asked = re.findall(r"^- (.+?)：", user.split("## 要写的几格\n")[-1], re.MULTILINE)
    debts = [{"事": "爹的下落", "这一卷": True}, {"事": "刀的来历", "这一卷": False}]
    cells = {x: cells.get(x, f"AI 写的{x}") for x in asked}
    return {
        "格子": cells,
        "走势是哪一种": "一路往上",
        "读者盼着的事": debts,
        "讲给作者": "这一卷读下来大概是一路往上。",
    }


def expanded(*stages: list[str]) -> dict:
    """每个阶段给几句出了什么事。"""
    out = []
    for n, events in enumerate(stages, 1):
        steps = [{"变故": x, "短句": x, "怎么办": "想办法", "办成": True, "结果": f"{x}，过去了"} for x in events]
        out.append({"名称": f"草稿{n}", "介绍": f"草稿介绍{n}", "预计章数": 2, "步": steps})
    return {"阶段": out}


class Teller(FakeChat):
    odd: dict = Field(default_factory=dict)
    ends_at: int = 12
    told: list = Field(default_factory=list)
    hold_on: tuple | None = None  # 碰到 (提示词名, 第几步) 就停住，等 release
    reached: threading.Event = Field(default_factory=threading.Event)
    release: threading.Event = Field(default_factory=threading.Event)

    def __init__(self, odd=None, **kw):
        super().__init__(responses=[""], odd=dict(odd or {}), **kw)

    def _call(self, messages, stop=None, run_manager=None, **kwargs) -> str:
        system, user = messages[0].content, messages[-1].content
        role = next(x for x in ROLES if system == load_prompt(x))
        self.told.append((role, _step_no(role, user), system + user))
        return self.reply(role, user)

    def reply(self, role: str, user: str) -> str:
        n = _step_no(role, user)
        if self.hold_on == (role, n):
            self.hold_on = None
            self.reached.set()
            self.release.wait(20)
        given = self.odd.get((role, n))
        if isinstance(given, list):
            given = given.pop(0) if given else None
        reply = given if given is not None else self._usual(role, n, user)
        if role == "deduce_result" and isinstance(reply, dict) and "原来这一步的问题" in user:
            reply = {"到了": True} | reply  # 只补一步的，补完就接上了
        return reply if isinstance(reply, str) else json.dumps(reply, ensure_ascii=False)

    def _usual(self, role: str, n: int, user: str) -> dict:
        if role in ("deduce_think", "deduce_twist"):
            return thought(f"第{n}件事") if n % 2 else thought(ways=[f"第{n}天照常过"])
        if role == "deduce_result":
            arrived = {"到了": True} if n >= self.ends_at else {}
            return outcome(f"第{n}步的结果", done=n % 3 != 0, **arrived)
        if role == "stage_describe":
            return described(user)
        if role == "volume_fill":
            return filled(user)
        if role == "volume_options":
            asked = re.findall(r"^(\d+)\. ", user.split("## 要答案的问题\n")[-1], re.MULTILINE)
            return {"答案": {x: [f"答案{x}之{i}" for i in (1, 2, 3)] for x in asked}}
        return {
            "stage_split": {"接着前一个阶段": False, "新阶段从": []},
            "stage_expand": expanded(["赶到渡口", "上了船"]),
            "step_register": {},
            "volume_step": {"往前": "他过了江", "兑现": [], "接不上": ""},
            "deduce_recap": {"一句话": "岑野是个摆渡的", "经过": "他过了江。"},
            "review_step": {"问题": []},
            "review_rejoin": {"说不通": []},
            "review_route": {"漏洞": [], "可以更好": []},
            "review_clash": {"对不上": []},
            "card_ideas": {"点子": [{"讲什么": f"点子{i}", "看什么": f"看点{i}"} for i in (1, 2, 3)]},
        }[role]

    def count(self, *roles: str) -> int:
        times = Counter(role for role, _, _ in self.told)
        return sum(times[x] for x in roles)

    def heard(self, role: str, n: int) -> str:
        """第 n 步最后一次用这份提示词时发出去的全文。"""
        return [text for r, m, text in self.told if (r, m) == (role, n)][-1]


def _step_no(role: str, user: str) -> int:
    if role in ("deduce_think", "deduce_twist"):
        return int(re.findall(r"想第 (\d+) 步", user)[-1])
    if role == "review_step":
        return int(re.findall(r"## 要看的这一步\n第 (\d+) 步", user)[-1])
    if role == "deduce_result":
        so_far = user.split("## 到现在为止\n", 1)[1].split("\n\n## ", 1)[0]
        return len(re.findall(r"^第 \d+ 步｜", so_far, re.MULTILINE)) + 1
    return 0
