"""建卡以前给作者几个点子。只给他挑，不写库；挑中的由他改过再建卡。"""

from typing import TYPE_CHECKING

from pydantic import Field

from novel_platform.deduce import replies
from novel_platform.errors import AgentOutputError
from novel_platform.llm.client import ask
from novel_platform.llm.context import joined, section
from novel_platform.llm.models import Task
from novel_platform.planning import volume_plan, volume_text
from novel_platform.planning.world_text import open_lines, tips, world
from novel_platform.storage import lines, novels, timeline
from novel_platform.storage.timeline import OPENING, Timeline

if TYPE_CHECKING:
    from novel_platform.service import Service

_FEWEST, _MOST = 2, 3


class _Ideas(replies.Reply):
    ideas: list[replies.Idea] = Field(alias="点子")


def card_ideas(
    service: "Service",
    novel_id: str,
    *,
    volume_id: str | None = None,
    before_id: str | None = None,
    wish: str = "",
    given: list[str] = (),
) -> dict:
    """两三个互不相同的故事卡点子 {ideas: [{text 讲什么, hook 读者看什么}], skills 用上了作者装的哪几个 Skill 的名字}。before_id 是新卡要排在哪张卡前面，不给就是最后；
    wish 是作者说过的话，given 是已经给过的点子。"""
    root = service.root
    if volume_id:
        volume_plan.write_missing(service, novel_id, volume_id)
    with novels.session(root, novel_id) as s:
        order = Timeline(s)
        if before_id:
            moment, before = timeline.before_card(before_id), order.approved_before(before_id)
        else:
            last = order.chapters[-1][1] if order.chapters else None
            moment, before = timeline.after_chapter(last) if last else OPENING, order.approved
        base = world(s, moment, before=before).text
        volume = volume_text.for_cards(s, volume_id)
    found = tips(novel_id, root, "想一张新故事卡的点子，要有新鲜的看点", ("作者想要", wish), ("这一卷", volume))
    user = joined(
        base,
        open_lines(lines.list_lines(root, novel_id)),
        section("这一卷", volume),
        section("给过的点子", "\n".join(f"- {x}" for x in given)),
        section("可以参考的写作技巧", found),
        section("作者说", wish),
    )

    def read(reply: str) -> list[dict]:
        ideas = {x.text: x for x in replies.parse(_Ideas, reply).ideas if x.text not in given}
        if len(ideas) < _FEWEST:
            raise AgentOutputError(f"要 {_MOST} 个没给过的、互不相同的点子")
        return [{"text": x.text, "hook": x.hook} for x in ideas.values()][:_MOST]

    # 另一个 AI 审不审这几个点子还没定；要审就加在这里
    model = service.model_for(novel_id, Task.PLOT, "想故事卡点子")
    offer = service.book_skills.offer(novel_id)
    ideas = ask(model, "card_ideas", user, read, format_retries=2, block="想点子", offer=offer)
    return {"ideas": ideas, "skills": offer.used}
