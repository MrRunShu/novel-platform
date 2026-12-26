"""推完的交代。完全不问的时候，作者只看得到它，所以没做到的、没再审的都要说；一样东西只说一句。"""

from novel_platform.deduce import brought
from novel_platform.deduce.desk import Desk
from novel_platform.storage import chapterstore, issues


def account(d: Desk) -> dict:
    """替作者选了哪几处、重推了哪几处、收进了什么、还剩什么。text 是给聊天说的一两句。"""
    p, steps = d.p, {x["id"]: x for x in d.route.steps}
    pushed = [steps[i] for i in p.steps if i in steps]
    picked = [steps[i] for i in p.picked if i in steps]
    open_now = issues.unsolved(d.s)
    here = [x for x in open_now if x["card_id"] == d.route.card_id and not x["weak"]]
    elsewhere = [x for x in open_now if x["card_id"] != d.route.card_id and x["id"] in p.found]
    better, natural = sum(x["weak"] and x["id"] in p.found for x in open_now), sum(bool(x["natural"]) for x in pushed)
    unread = [x["text"] for x in d.words[p.heard :]]
    unchecked = sum(not x["checked"] for x in p.fixed) if p.whole else 0
    out = {
        "steps": sorted(x["n"] for x in pushed),
        "picked": [{"n": x["n"], **{k: x[k] for k in ("event", "choice", "choice_why")}} for x in picked],
        "fixed": p.fixed,
        "kept": p.kept,
        "pending": [x["name"] for x in brought.waiting(d)],
        "cleared": list(dict.fromkeys(p.cleared)),
        "left": [{"id": x["id"], "text": x["text"]} for x in here],
        "elsewhere": [{"id": x["id"], "text": x["text"], "card_id": x["card_id"]} for x in elsewhere],
        "better": better + natural,
        "to_see": better + len(here),  # 摆在待处理里的几件
        "chapters": [x["no"] for x in d.route.chapters if x["out_of_date"] and x["status"] == chapterstore.DONE],
        "unread": unread,
        "short": p.short,
        "volume": p.volume,
    }
    said = [
        f"{'采纳' if p.taken else '推好'}了 {len(pushed)} 步" if pushed else "没有新的步",
        p.short,
        picked and f"替你选了 {len(picked)} 处走向",
        p.fixed and f"有问题重推了 {len(p.fixed)} 处" + (f"，其中 {unchecked} 处改完没再审" if unchecked else ""),
        p.kept and f"收进设定：{'、'.join(p.kept)}",
        *p.volume,
        out["pending"] and f"还等你定：{'、'.join(out['pending'])}",
        out["cleared"] and f"用不上、拿掉了：{'、'.join(out['cleared'])}",
        here and f"还有 {len(here)} 个问题等你看",
        elsewhere and f"前面的故事卡有 {len(elsewhere)} 处和新设定对不上",
        out["chapters"] and f"第 {'、'.join(map(str, out['chapters']))} 章正文没动，但它对应的步改了",
        unread and f"你最后说的「{unread[-1]}」没用上",
        better and f"另有 {better} 条可以更好的，在「待处理」里",
        natural and f"有 {natural} 处变故读者可能猜得到，图上标出来了",
    ]
    return out | {"text": "；".join(x for x in said if x) + "。"}
