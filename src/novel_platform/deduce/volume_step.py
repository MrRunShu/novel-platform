"""一张卷里的卡推完以后的收尾：它让这一卷往前走了哪一步，读者盼着的事兑现了哪几件。
它是一卷的头一张、前面还有故事时，顺带看一眼接不接得上，接不上只轻提示一句。一次小调用。"""

from collections.abc import Callable

from pydantic import Field
from sqlalchemy.orm import Session

from novel_platform.deduce import replies
from novel_platform.deduce.material import numbered
from novel_platform.errors import AgentOutputError
from novel_platform.planning import volume_text
from novel_platform.planning.world_text import joined, section
from novel_platform.storage import cardstore, deduction, ids, issues, volumes
from novel_platform.storage.models import VolumeDebt
from novel_platform.storage.route import Route
from novel_platform.storage.timeline import Timeline

LOOSE_START = "可能接不上"  # issues 里问题的种类


class _Told(replies.Reply):
    forward: replies.Said = Field(alias="往前")
    paid: list[int] = Field([], alias="兑现")
    loose: replies.Maybe = Field("", alias="接不上")


def ask_for(s: Session, found: Route) -> tuple[str, Callable | None]:
    """(发给模型的话, 怎么读回复)；卡不在卷里是空的，不用问。读出来是给 keep 的 {forward, paid 大事的 id, loose}。"""
    volume_id = cardstore.card_row(s, found.card_id).volume_id
    if volume_id is None:
        return "", None
    debts = _mine(volumes.read(s, volume_id), found.card_id)
    order = Timeline(s).approved
    before = volume_text.cards_before(s, volume_id, order)
    first = order.index(found.card_id) == len(before) if found.card_id in order else False
    carried = volume_text.carried(s, before) if first else ""
    aims = deduction.aims(s, found.card_id)
    user = joined(
        section("这一卷", volume_text.for_cards(s, volume_id)),
        section("读者盼着的事", "\n".join(f"{n}. {x['text']}" for n, x in enumerate(debts, 1))),
        section("前面留下的", carried),
        section(f"刚推完的故事「{aims['name']}」", "\n".join(map(numbered, found.steps))),
    )

    def read(reply: str) -> dict:
        x = replies.parse(_Told, reply)
        if any(not 1 <= n <= len(debts) for n in x.paid):
            raise AgentOutputError("「兑现」只能写清单里有的编号")
        return {"forward": x.forward, "paid": [debts[n - 1]["id"] for n in x.paid], "loose": carried and x.loose}

    return user, read


def _mine(volume: dict, card_id: str) -> list[dict]:
    """还没兑现的，加上以前说是在这张卡兑现的：重推以后要重新看。"""
    return [x for x in volume["debts"] if x["plan"] == volumes.PAY and x["paid_card_id"] in (None, card_id)]


def keep(s: Session, card_id: str, told: dict) -> list[str]:
    """存下来，返回写进交代的话。"""
    card = cardstore.card_row(s, card_id)
    card.forward = told["forward"]
    for x in _mine(volumes.read(s, card.volume_id), card_id):
        volumes.pay_debt(s, x["id"], card_id if x["id"] in told["paid"] else None)
    if told["loose"]:
        about = [ids.make_ref("volume", card.volume_id)]
        issues.add(s, LOOSE_START, told["loose"], card_id=card_id, about=about, weak=True)
    paid = [s.get(VolumeDebt, x).text for x in told["paid"]]
    return [f"这一卷往前走了：{told['forward']}", *([f"兑现了：{'、'.join(paid)}"] if paid else [])]
