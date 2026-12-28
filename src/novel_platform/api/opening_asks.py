"""开书问的那张卡上，除了问题还给他看什么：要他点头的东西是什么样、每个点子叫什么。只读库。"""

from sqlalchemy.orm import Session

from novel_platform import asking
from novel_platform.service import Service
from novel_platform.storage import kinds, novels, opening_steps, setting_view, timeline
from novel_platform.world import steps

_NAMED = 2  # 每一类说出头几条的名字


def more(svc: Service, novel_id: str, ask_id: str) -> dict:
    """这一问（编号 ask_id）另带的 {details: [{label, text}], options, why 推荐第一个的理由, skills 用了哪几个 Skill}，用得着的才有。
    读清单到这里的一会儿里，它也许已经答过、换成下一问了：那就什么都不带，页面马上会重读。"""
    now = svc.opening.look(novel_id)
    question = now["question"] and now["question"]["question"]
    if not question or question["ask_id"] != ask_id:
        return {}
    if now["step"] == "branch":
        return _template(svc.opening.template(novel_id))
    # 先让他看看主角是谁，再问底牌
    make = {"world_ok": _world, "last_resort": _hero, "hero_ok": _hero, "twist": _ideas}.get(now["step"])
    if make is None:
        return {}
    with novels.session(svc.root, novel_id) as s:
        shown = make(s, question)
        used = steps.skills_used(opening_steps.read(s), now["step"])
    return {**shown, steps.SKILLS: used} if used else shown


def _template(found: dict) -> dict:
    """这几问是模板自带的：说一声用的是哪一份，软件替他挑的说为什么。"""
    told = (("模板", found["name"]), ("为什么选它", found["why"]))
    return {"details": [{"label": k, "text": v} for k, v in told if v]}


def _world(s: Session, _) -> dict:
    view, listed = setting_view.read(s, setting_view.AUTHOR, timeline.LATEST), kinds.list_kinds(s)
    names = {k["id"]: [x["name"] for x in view.entries if x["kind_id"] == k["id"] and not x["spare"]] for k in listed}
    groups = [(k["name"], names[k["id"]], "条") for k in listed]
    groups.append(("力量体系", [x["name"] for x in view.systems], "套"))
    details = [{"label": name, "text": _count(own, unit)} for name, own, unit in groups if own]
    by_ai = _by_ai(s, view)
    return {"details": details} | ({"by_ai": by_ai} if by_ai else {})


def _by_ai(s: Session, view: setting_view.Settings) -> list[dict]:
    """他跳过了、由 AI 定的几条 [{ref, name, text}]，写现在的样子；后来删掉了的不列。"""
    now = {x["ref"]: x for x in view.entries}
    listed = opening_steps.read(s).get("rewrite", {}).get("by_ai", [])
    return [
        {"ref": x["ref"], "name": now[x["ref"]]["name"], "text": now[x["ref"]]["intro"]} if x["ref"] else x
        for x in listed
        if not x["ref"] or x["ref"] in now
    ]


def _count(names: list[str], unit: str) -> str:
    return f"{len(names)} {unit}：{'、'.join(names[:_NAMED])}{'……' if len(names) > _NAMED else ''}"


def _hero(s: Session, _) -> dict:
    rows, view = opening_steps.read(s), setting_view.read(s, setting_view.AUTHOR, timeline.LATEST)
    hero = next((x for x in view.people if x["ref"] == rows.get("hero", {}).get("hero")), None)
    if hero is None:  # 他把主角删了、撤了
        return {}
    asked = rows.get("last_resort", {}).get("form_id")  # 选好的底牌要等他点头才写到人物上
    chosen = asking.look(s, asked)["slots"][0]["value"] if asked else hero["last_resort"]
    told = [
        ("名字", hero["name"]),
        ("介绍", hero["intro"]),
        ("性格", "、".join(hero["tags"])),
        ("身份", hero["identity"]),
    ]
    told += [("办事方式", hero["manner"]), ("立场", hero["stance"]), ("秘密", hero["secret"]), ("底牌", chosen)]
    return {"details": [{"label": k, "text": v} for k, v in told if v]}


def _ideas(s: Session, question: dict) -> dict:
    """选项的编号是「大小:名字」，见 world.steps；「就用经典的」没有名字。"""
    options = [{**x, "name": x["key"].partition(":")[2]} for x in asking.choices(question)]
    return {"options": options, "why": opening_steps.read(s).get("ideas", {}).get("why", "")}
