"""推完的交代。"""

from novel_platform.deduce.desk import Desk
from novel_platform.storage import chapterstore, issues


def account(d: Desk) -> dict:
    """做完的交代：替作者选了哪几处、解决了什么、收进了什么、还剩什么。text 是给聊天说的一两句。"""
    p, steps = d.p, {x["id"]: x for x in d.route.steps}
    pushed = sorted(steps[i]["n"] for i in p.steps if i in steps)
    picked = [steps[i] for i in p.picked if i in steps]
    left = [x for x in issues.unsolved(d.s, d.route.card_id) if not x["weak"]]
    written = [x["no"] for x in d.route.chapters if x["out_of_date"] and x["status"] == chapterstore.DONE]
    out = {
        "steps": pushed,
        "picked": [{"n": x["n"], **{k: x[k] for k in ("event", "choice", "choice_why")}} for x in picked],
        "solved": p.solved,
        "kept": p.kept,
        "cleared": list(dict.fromkeys(p.cleared)),
        "left": [{"id": x["id"], "text": x["text"]} for x in left],
        "chapters": written,
        "short": p.short,
    }
    said = [f"推好了 {len(pushed)} 步" if pushed else "没有新的步"]
    said += [p.short] if p.short else []
    said += [f"替你选了 {len(picked)} 处走向"] if picked else []
    said += [f"解决了 {len(p.solved)} 个问题"] if p.solved else []
    said += [f"收进设定：{'、'.join(p.kept)}"] if p.kept else []
    said += [f"用不上、拿掉了：{'、'.join(out['cleared'])}"] if p.cleared else []
    said += [f"还有 {len(left)} 个问题等你看"] if left else []
    said += [f"第 {'、'.join(map(str, written))} 章正文没动，但它对应的步改了"] if written else []
    return out | {"text": "；".join(said) + "。"}
