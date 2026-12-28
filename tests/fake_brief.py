"""假模型补「这一章写什么」：作者写的一句不动，中间加一句自己的。真假模型的回复一个样子，见 prompts/chapter_brief.md。

他的话里有「领主」，就给它起名「顾长川」；他写了四句以上，就说太满、分成两份；重来时改掉自己补的那一句。"""

import json
import re

FILLED = "天刚亮，他出了门。"
NAMED = "来的人叫顾长川。"


def part(user: str, title: str) -> str:
    return (re.findall(rf"^## {title}\n(.*?)(?=\n\n## |\Z)", user, re.DOTALL | re.MULTILINE) or [""])[-1]


def brief_reply(user: str) -> str:
    his = re.findall(r"^- (.+)$", part(user, "作者写的"), re.MULTILINE)
    before = re.findall(r"^(\d+)\. (.+?)(（作者写的）)?$", part(user, "上次写好的，作者想重来"), re.MULTILINE)
    wishes = re.findall(r"^- (.+)$", part(user, "作者的意见"), re.MULTILINE)
    names = []
    if before:
        lines = []
        for n, text, mine in before:
            changed = wishes and not mine and text.startswith(FILLED[:2])
            now = f"{text.rstrip('。').split('（')[0]}（照意见改过）。" if changed else text
            lines.append({"句": now, "原来": int(n), "照": wishes[-1] if changed else ""})
    else:
        lines = [{"句": FILLED}, *({"句": x} for x in his)]
        if "领主" in "".join(his):
            lines.append({"句": NAMED})
    text = "".join(x["句"] for x in lines)
    if "顾长川" in text:
        said = "另一个领主" if "另一个领主" in "".join(his) else ""
        names.append({"名字": "顾长川", "是什么": "东边那片地的领主", "原来的说法": said})
    reply = {"这一章": lines, "详略": "着重写最后一件事，出门一句带过。", "停在": "他站在门口", "名字": names}
    if len(lines) > 4 and not before:
        parts = [(1, 2), (3, len(lines))]
        reply["太满"] = {
            "为什么": f"要细写的事有 {len(lines)} 件",
            "分成": [
                {
                    "从": a,
                    "到": b,
                    "写什么": f"第 {a} 到 {b} 句",
                    "详略": f"着重写第 {b} 句。",
                    "停在": f"第 {b} 句的画面",
                }
                for a, b in parts
            ],
        }
    return json.dumps(reply, ensure_ascii=False)
