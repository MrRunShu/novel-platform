"""推演：在作者给的起点和终点之间，一步一步把一张故事卡的剧情推出来。

run          对外的入口，和后台活接上
next_action  推到哪了、接下来该做哪一件事（纯函数）
push         在后台一件一件往下干
answers      停下来问作者什么，答了怎么办
repush       划出要推的一段：往终点推、换掉中间几步
material     给模型看的材料
replies      推演模型的回复是什么形状
review       审核 agent
checks       程序能查的十条
ideas        建卡前的几个点子
aims         开推前替他先想好起点、终点、节奏
stages       把推好的步归成阶段、起名
by_stage     照阶段卡开的几次推演：采纳草稿、重推一个阶段、加一件事
volume_step  推完以后，它让这一卷往前走了哪一步
"""

from novel_platform.deduce.aims import draft_aims
from novel_platform.deduce.answers import Answer
from novel_platform.deduce.by_stage import add_lead_in, adopt, repush_stage
from novel_platform.deduce.ideas import card_ideas
from novel_platform.deduce.run import (
    KIND,
    answer,
    look,
    preview,
    reroute,
    resume,
    say,
    settle_issue,
    solve,
    start,
)

__all__ = [
    "KIND", "Answer", "add_lead_in", "adopt", "answer", "card_ideas", "draft_aims", "look", "preview", "repush_stage", "reroute", "resume", "say",
    "settle_issue", "solve", "start",
]  # fmt: skip
