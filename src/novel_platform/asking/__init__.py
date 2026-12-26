"""向作者问清几件事：哪几格问到了、问了几次、下一步做什么，都由程序记在书里，不靠模型自觉。

用法：open_form 开一张表单；作者打字用 said，在卡上答用 answer。它们都返回同一种结果，按里面的 move 做下一件事：
ask 问 question / wait 问题还摆着，这一轮不问 / listen 让他接着说 / suggest 给 need 里的格子想候选，交给 offer / done 问完了。
一张表单同时只跑一次想候选：跑着的时候又收到 suggest，不再开第二次，等它交上 offer，再看返回的 move。
"""

from novel_platform.asking.brief import brief, changed
from novel_platform.asking.form import (
    Option,
    Slot,
    adjust,
    answer,
    change,
    changed_mind,
    choices,
    look,
    offer,
    open_form,
    picked,
    recall,
    reopen,
    said,
)
from novel_platform.asking.quote import says_nothing
from novel_platform.storage.forms import drop

__all__ = [
    "Option",
    "Slot",
    "adjust",
    "answer",
    "brief",
    "change",
    "changed",
    "changed_mind",
    "choices",
    "drop",
    "look",
    "offer",
    "open_form",
    "picked",
    "recall",
    "reopen",
    "said",
    "says_nothing",
]
