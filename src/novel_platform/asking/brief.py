"""把一轮的结果写成给聊天 AI 的「这一轮要做的事」，随作者这句话带进去。"""

_THEN = {
    "listen": "他正说在兴头上：告诉他你在听，还有要补的接着说。这一轮不要问问题。",
    "suggest": "程序在准备几个选项，马上出在下面。你不要问问题，也不要自己列选项。",
    "done": "要问的都有了，不要再问。",
}


def brief(turn: dict) -> str:
    slots = {x["key"]: x for x in turn["slots"]}
    heard = turn["heard"]
    lines = _catch(slots, heard)
    lines += [f"他问了：「{w}」。先用一两句答他，不确定就说不确定。" for w in heard["asks"]]
    lines += [f"他让你做：「{w}」。先把这件做好。" for w in heard["works"]]
    lines += [
        f"「{slots[k]['title']}」由你先定成「{slots[k]['value']}」：告诉他这是 AI 写的，随时能改。"
        for k in heard["by_ai"]
    ]
    lines.append(_then(turn))
    return "## 这一轮要做的事（以最近一次为准）\n" + "\n".join(f"- {line}" for line in lines)


def _catch(slots: dict, heard: dict) -> list[str]:
    said = [n for n in heard["notes"] if n["origin"] in ("said", "unsorted")]
    refused = [n["words"] for n in said if n["kind"] == "no"]
    caught = [slots[k]["value"] for k in heard["filled"]] + heard["halves"]
    caught += [n["words"] for n in said if n["kind"] != "no" and n["words"] not in caught]
    lines = []
    if refused:
        lines.append(f"他不满意、不想要的：{_quoted(refused)}。用一句话认下，不辩解，也不要把他的话再说一遍。")
    if caught:
        lines.append(f"先用一句话接住他说的：{_quoted(caught)}。")
    if refused or caught:
        lines.append("这些已经记下了，不用再存，也不用报给他听。")
    return lines or ["先接他刚说的话。"]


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
