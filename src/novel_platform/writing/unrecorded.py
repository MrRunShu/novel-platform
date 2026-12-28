"""写后更新里有几条没记上，讲给作者听：是什么没记上、后面会怎样、去哪里补。后面用不着的（归哪条线、插曲……）不说，日志里有。"""

from collections import defaultdict

# 回复里的哪一类 -> 怎么讲；{} 是哪几样
_CHANGE = "人物或设定的变化{}没记上，后面的章会照没变来写。要紧的，到世界观页点开那个人、那条设定补上"
_ARRIVED = "新出场的{}没记进设定，后面写到时 AI 不认得。要留着的，到世界观页新建"
_PLANTED = "埋下的伏笔{}没记上，后面不会想着收。要收的，到线库的「伏笔」里加上"
_CLOSED = "有伏笔在这一章收了，没记上{}，后面还当它没收。到线库的「伏笔」里标成收了"
_PLANNED = "打算写在这一章的事里，{}写没写到没认出来，后面当作还没发生。到路线图上点开这一章看看"
_SCENE = "想看的场景里，{}写没写过没认出来，后面可能再写一遍。写过的，到卡纲里去掉"
_SAYS = {
    "变化": _CHANGE,
    "新出场": _ARRIVED,
    "埋下": _PLANTED,
    "埋下的伏笔": _PLANTED,
    "收了": _CLOSED,
    "收了的伏笔": _CLOSED,
    "打算对照": _PLANNED,
    "打算写的事": _PLANNED,
    "写到的场景": _SCENE,
}


def told(dropped: list[str], no: int) -> list[str]:
    """dropped 是没留下的几条，每条是「类别「哪一条」」（见 llm/loose.tell）；no 是第几章。一类一句。"""
    found = defaultdict(list)
    for x in dropped:
        label, mark, rest = x.partition("「")
        if says := _SAYS.get(label):
            found[says] += [f"「{rest}"] if mark else []
    names = {
        says: "".join(dict.fromkeys(x)) or ("有几件" if says in (_PLANNED, _SCENE) else "") for says, x in found.items()
    }
    return [f"第 {no} 章{says.format(names[says])}。" for says in found]
