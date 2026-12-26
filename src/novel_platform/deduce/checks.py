"""程序能查的九条。都只看图，不碰库、不调模型；每条返回它找到的 [Found]。

第二条（用到的人和设定名单里都要有）不在这里：叫错的名字在认名字时就退回了，见 material.Material.recognise。
第七条（每步恰好在一个阶段里，阶段连着）不用查：阶段只是夹在步中间的分界，存法保证了，见 storage.route_order。
第九条的后一半（没点头的不入库）也在存法里：新东西带着待确认的标记，只有 brought.accept 收下。
"""

from collections import Counter
from dataclasses import dataclass, field
from itertools import groupby

from novel_platform.storage import deduction, kinds
from novel_platform.storage.route import AI, Route
from novel_platform.storage.setting_fields import PERSON

SAME_ENDINGS = 4  # 同一种结果连着这么多步就提醒
FLAT_STEPS = 3  # 什么都没变的步连着这么多步就提醒


@dataclass(frozen=True)
class Found:
    rule: str
    text: str
    step_id: str = ""
    about: list[str] = field(default_factory=list)  # 牵涉哪几样东西（引用）
    fix: str = ""  # 可以怎么改


def _here(step: dict, rule: str, text: str, *about: str, fix: str = "") -> Found:
    return Found(rule, f"第 {step['n']} 步{text}", step["id"], list(about), fix)


def unfilled(route: Route) -> list[Found]:
    """一、该填的填了没有。变故或选择是作者自己写的，不要求有没选的路。"""
    out = []
    for step in route.steps:
        by_author = step["choice_by"] != AI or "event" in step["touched"]
        lacks = [name for name, there in (("选择", step["choice"]), ("结果", step["result"])) if not there]
        lacks += ["办成没有"] if step["done"] is None else []
        lacks += ["没选的路"] if step["event"] and not step["options"] and not by_author else []
        lacks += ["新情况是好是坏"] if step["situation"] and step["situation_good"] is None else []
        if lacks:
            out.append(_here(step, "没填全", f"还缺：{'、'.join(lacks)}"))
    return out


def _mentioned(name: str, steps: list[dict]) -> bool:
    """这几步里有没有说到它：只写了半个名字也算（「弟弟豆芽」写成「弟弟」），说不准就当说到了。"""
    text = "".join(x[k] for x in steps for k in ("event", "choice", "result", "situation"))
    return any(name[i : i + 2] in text for i in range(max(len(name) - 1, 1)))


_TELLABLE = (kinds.THING, kinds.THREAT)  # 用没用上看得出来的设定。地点、规则、势力常常只在背后起作用，不提名字


def unused(route: Route) -> list[Found]:
    """三、带出来的人、东西和威胁，后面再没提过的。刚带出来的（最后一步）不算；说不准的不说。"""
    out = []
    for step in route.steps[:-1]:
        after = route.steps[step["n"] :]
        later = {x["ref"] for other in after for x in other["uses"]}
        out += [
            _here(
                step,
                "后面没用上",
                f"带出来的「{x['name']}」后面再没用上",
                x["ref"],
                fix="让后面哪一步靠它成事、或被它拖累；用不上就换成已经有的东西",
            )
            for x in step["new"]
            if x["ref"] not in later
            and (x["ref"].startswith(f"{PERSON}:") or route.settings.get(x["ref"], {}).get("kind_id") in _TELLABLE)
            and not _mentioned(x["name"], after)
        ]
    return out


_BLANK = dict.fromkeys(("event", "choice", "result", "situation"), "")


def sudden(route: Route) -> list[Found]:
    """四、最高潮那一步（离终点最近的变故）靠的东西，是不是到了那一步才冒出来。变故里就写着的不算：那是这一步的意外，不是他靠它脱身。"""
    peak = next((x for x in reversed(route.steps) if x["event"]), None)
    if peak is None:
        return []
    fresh = {x["ref"] for x in peak["new"] if not x["ref"].startswith(f"{PERSON}:")}
    return [
        _here(
            peak,
            "前面没见过",
            f"靠的「{x['name']}」前面从没出现过",
            x["ref"],
            fix="在前面哪一步先让他见过它、或顺口提一句",
        )
        for x in peak["uses"]
        if x["ref"] in fresh
        and not _mentioned(x["name"], [*route.steps[: peak["n"] - 1], {**_BLANK, "event": peak["event"]}])
    ]


def orphaned(route: Route, first_id: str, last_id: str) -> list[Found]:
    """五、first_id 这一步改选别的、后面的到 last_id 都拿掉以后，再往后哪些步还靠着它们：手里的、新东西、伏笔。
    换的是选择：这一步的变故还在，变故里出来的人和东西也还在。"""
    first, last = route.step(first_id)["n"], route.step(last_id)["n"]
    planted = {x["id"]: x["what"] for step in route.steps[first - 1 : last] for x in step["plants"]}
    left = route.without(first_id, last_id, still=[_event_only(route.step(first_id))])
    affected = {i: why for i, why in left.affected().items() if i != first_id}
    out = [Found("靠着拿掉的", f"第 {route.step(i)['n']} 步：{'；'.join(why)}", i) for i, why in affected.items()]
    return out + [
        _here(step, "靠着拿掉的", f"收的伏笔「{x['what']}」没有埋过", f"seed:{x['id']}")
        for step in route.steps[last:]
        for x in step["closes"]
        if x["id"] in planted
    ]


def _event_only(step: dict) -> dict:
    """这一步只剩变故的样子。"""
    there = {x["ref"] for x in step["new"] if x["name"] in step["event"]}
    kept = {k: [x for x in step[k] if x["ref"] in there] for k in ("uses", "leans", "new")}
    return {**step, "choice": "", "done": None, "result": "", "situation": "", "changes": [], **kept}


def overspent(route: Route) -> list[Found]:
    """六、钱和要紧的数对不对得上：没有的花不掉，不够的不能花。"""
    out = []
    for step in route.steps:
        spent = Counter()
        for change in step["changes"]:
            spent[change["ref"]] -= change["delta"] or 0
        spent = +spent  # 只留净用掉的
        held = {x["ref"]: x for x in route.holdings(step["n"] - 1)} if spent else {}
        for ref, need in spent.items():
            name, has = route.name(ref), held.get(ref)
            if has is None:
                out.append(_here(step, "数对不上", f"用掉的「{name}」，这时手里没有", ref))
            elif has["amount"] is not None and has["amount"] < need:
                out.append(_here(step, "数对不上", f"要用掉 {need:g} 的「{name}」，这时只有 {has['amount']:g}", ref))
    return out


def mixed_units(route: Route) -> list[Found]:
    """六的另一半：同一样东西前后按同一个单位算，不然加减出来的数是错的。"""
    out = []
    for step in route.steps:
        units = {x["ref"]: x["unit"] for x in route.holdings(step["n"] - 1)}
        for change in step["changes"]:
            was = units.get(change["ref"])
            if was and change["unit"] and change["unit"] != was:
                name = route.name(change["ref"])
                out.append(
                    _here(
                        step,
                        "数对不上",
                        f"的「{name}」一直按「{was}」算，这里写成了「{change['unit']}」",
                        change["ref"],
                    )
                )
    return out


def monotonous(route: Route) -> list[Found]:
    """八、同一种结果连着太多次，什么都没变的步连着太多步。"""
    out = []
    for (done, good), same in groupby(route.steps, key=lambda x: (x["done"], x["situation_good"])):
        run = list(same)
        if len(run) >= SAME_ENDINGS:
            how = ("都办成了" if done else "都没办成") + {None: "", True: "、都有好事", False: "、都添了麻烦"}[good]
            fix = "挑一步让他没办成，或者办成了却惹上新麻烦" if done else "挑一步让他办成一件，哪怕很小"
            out.append(_here(run[0], "太像", f"到第 {run[-1]['n']} 步，连着 {len(run)} 步{how}", fix=fix))
    for flat, same in groupby(route.steps, key=lambda x: not x["situation"] and not x["changes"]):
        run = list(same)
        if flat and len(run) >= FLAT_STEPS:
            out.append(
                _here(
                    run[0],
                    "太平",
                    f"到第 {run[-1]['n']} 步，连着 {len(run)} 步什么都没变",
                    fix="挑一步让他多了什么、少了什么，或者知道了一件新的事",
                )
            )
    return out


def not_ready(aims: dict) -> list[str]:
    """九、开推前还差哪几样。aims 见 deduction.aims。"""
    return [title for key, title in deduction.AIMS.items() if not aims[key]]


def refuses(route: Route, step_id: str, *, settled: bool = False) -> list[str]:
    """这一步过不过得去：说清哪里不对；空＝没问题。settled 是字已经定好、只登记变化的：不查该填的填了没有。"""
    checks = (overspent, mixed_units) if settled else (unfilled, overspent, mixed_units)
    found = [x for check in checks for x in check(route) if x.step_id == step_id]
    return [x.text for x in found]


def reminders(route: Route) -> list[Found]:
    """整张图推完以后只提醒的几条。"""
    return [x for check in (unused, sudden, monotonous) for x in check(route)]
