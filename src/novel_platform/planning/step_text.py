"""把路线图上的步写成给模型看的话。分章、写完后更新共用。"""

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
