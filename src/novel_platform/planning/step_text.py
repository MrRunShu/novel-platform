"""把路线图上的步、阶段卡写成给模型看的话。起草、分章、写完后更新、审核共用。"""

from novel_platform.storage import route
from novel_platform.storage import setting_fields as fields
from novel_platform.storage.route import Route


def step_text(step: dict) -> str:
    """一步发生了什么，一行。"""
    done = {True: "（办成了）", False: "（没办成）", None: ""}[step["done"]]
    good = {True: "（对他有利）", False: "（对他不利）", None: ""}[step["situation_good"]]
    said = (("这是", _sort(step)), ("出的事", step["event"]), ("选择", step["choice"]), (f"结果{done}", step["result"]))
    return "。".join(f"{k}：{v.rstrip('。')}" for k, v in (*said, (f"新情况{good}", step["situation"])) if v) + "。"


def _sort(step: dict) -> str:
    """转折点、插曲，和哪一种、从谁那里看；都没有是空串。"""
    what = "转折点" if step["turning"] else "插曲" if step["aside"] else ""
    about = "、".join([*step["kinds"], *([f"从{step['viewpoint']}的视角写"] if step["viewpoint"] else [])])
    return f"{what}（{about}）" if what and about else what or about


def change_text(found: Route, change: dict) -> str:
    """一步带来的一样变化，一句话。"""
    who, column, name = found.name(change["who"]), change["column"], change["name"]
    if column == route.KNOWS:
        return f"{who}知道了：{name}"
    what = f"{who}对{found.name(change['to'])}" if column == fields.RELATION else f"{who}的{column}「{name}」"
    if change["ended"]:
        return f"{what}没有了"
    if delta := change["delta"]:
        return f"{what}{'多' if delta > 0 else '少'}了 {abs(delta):g} {change['unit']}".rstrip()
    told = change["value"] if change["value"] != name else ""
    return f"{what}变成：{told}" if told else f"{what}：{change['status'] or '有了'}"


_STAGE_CELLS = {
    "name": "名字",
    "situation": "处境",
    "goal": "阶段目标",
    "pace": "节奏",
    "before": "主角开始时",
    "after": "主角写完时",
    "last_ending": "上一个阶段的结尾",
    "last_outcome": "上一个阶段的目标",
}


def stage_text(stage: dict, names: dict[str, str]) -> str:
    """一张阶段卡写给模型看，定下的、还没定的都行。names 是引用内容叫什么 {引用: 名字}。"""
    told = [f"{title}：{stage[cell]}" for cell, title in _STAGE_CELLS.items() if stage.get(cell)]
    told += ending_text(stage)
    told += [f"转折点（{'写过了' if x['chapter_id'] else '还没写'}）：{x['text']}" for x in stage["turns"]]
    if names:
        told.append(f"引用内容：{'、'.join(names.values())}")
    return "\n".join(told)


def ending_text(stage: dict) -> list[str]:
    """结尾这一格写完以后才换成真写出来的；没换以前说清只是打算，不当成已经发生。"""
    outcome = stage.get("outcome")
    title = "结尾" if outcome or stage.get("after") else "打算怎么收尾"
    told = ((title, stage["ending"]), ("目标的结果", outcome))
    return [f"{label}：{text}" for label, text in told if text]
