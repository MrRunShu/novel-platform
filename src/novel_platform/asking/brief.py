"""把一轮的结果写成给聊天 AI 的「这一轮要做的事」，随作者这句话带进去。"""

_THEN = {
    "listen": "他正说在兴头上：告诉他你在听，还有要补的接着说。这一轮不要问问题。",
    "suggest": "程序在准备几个选项，马上出在下面。你不要问问题，也不要自己列选项。",
    "done": "这一轮不要问问题。",
}


def brief(turn: dict) -> str:
    """turn 是 said 的结果；另带 confirmed: True 就是他在确认卡上点了头。"""
    slots = {x["key"]: x for x in turn["slots"]}
    heard = turn["heard"]
    lines = _catch(slots, heard, turn.get("confirmed", False)) or ["先接他刚说的话。"]
    lines += _to_do(heard)
    lines += [
        f"「{slots[k]['title']}」由你先定成「{slots[k]['value']}」：告诉他这是 AI 写的，随时能改。"
        for k in heard["by_ai"]
    ]
    lines.append("这一轮不要问问题。" if heard["revised"] or heard["unsaid"] else _then(turn))
    return "## 这一轮要做的事（以最近一次为准）\n" + "\n".join(f"- {line}" for line in lines)


def beside(heard: dict) -> list[str]:
    """没有在问他时他说了一句（form.changed_mind 的返回）：这一轮要做的几条，没有是空的。"""
    lines = _catch({}, heard, False) + _to_do(heard)
    return [*lines, "这一轮不要问问题。"] if heard["revised"] or heard["unsaid"] else lines


def _to_do(heard: dict) -> list[str]:
    return [
        *(f"他问了：「{w}」。先用一两句答他，不确定就说不确定。" for w in heard["asks"]),
        *(f"他让你做：「{w}」。先把这件做好。" for w in heard["works"]),
    ]


def _catch(slots: dict, heard: dict, confirmed: bool) -> list[str]:
    said = [n for n in heard["notes"] if n["origin"] == "said"]
    refused = [n["words"] for n in said if n["kind"] == "no"]
    answers = [slots[k] for k in heard["filled"] if not confirmed]
    caught = [x["words"] or x["value"] for x in answers] + heard["halves"]
    caught += [n["words"] for n in said if n["kind"] != "no" and n["words"] not in caught]
    lines = ["他点头了，就按现在这样定。"] if confirmed else []
    lines += [_cleared(title) for title in heard["returned"]] + _changed(heard["revised"])
    if heard["unsaid"]:
        lines.append(
            "他说前面有句话不算数：那句已经收回，程序正在照剩下的重改设定，照那句写进去的会拿掉，跟着它问他的那件也不用他答了。"
            "告诉他这一点，不要叫他自己去点掉，也不要再问那件事。"
        )
    if refused:
        lines.append(f"他不满意、不想要的：{_quoted(refused)}。用一句话认下，不辩解，也不要把他的话再说一遍。")
    if caught:
        lines.append(f"先用一句话接住他说的：{_quoted(caught)}。")
    if refused or caught:
        lines.append("这些已经记下了，不用再存，也不用报给他听。")
    return lines


def _changed(revised: list[dict]) -> list[str]:
    """他改了以前答过的哪几格。"""
    return [
        f"他改了主意：「{x['title']}」换成「{x['value'] or x['words']}」。程序已经在照新的改，不用你动手。"
        if x["kind"] == "change"
        else _cleared(x["title"])
        for x in revised
    ]


def _cleared(title: str) -> str:
    return f"「{title}」他不要这么定，已经清空，等他自己说。认下来，不催他。"


def _quoted(words: list[str]) -> str:
    return "；".join(f"「{w}」" for w in words)


def _then(turn: dict) -> str:
    if turn["move"] in _THEN:
        return _THEN[turn["move"]]
    title, card = turn["question"]["title"], bool(turn["question"]["options"])
    if turn["move"] == "wait":
        if card:
            return "刚才那张选项卡还在下面，等他选。你不要再问，也不要替他选。"
        return f"「{title}」他还没答。这一轮不催，也不要再问。"
    if card:
        return "下一个问题和选项由程序出在下面，你不要问问题，也不要自己列选项。"
    return f"然后只问这一件，用你自己的话，贴着他刚说的，问得具体：{title}末尾告诉他想不到可以说「你来」。"
