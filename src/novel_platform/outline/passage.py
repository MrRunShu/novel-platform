"""「这一章写什么」那段话怎么算：哪几句是作者的原话、他的话少了没有、改名、重来以后动了哪几句。不读库、不调模型。

一句是 {id, text, by: author | ai}，整段就是各句的 text 直接连起来。of 是另记的一份 {句子的 id: 它是第几件事}，从 0 数，
那几件事就是画在路线图上的点。对原话只看字，标点、断句不同都算照抄；但整句要自成一截，夹在别的话里的不算。
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass

from novel_platform.storage.mdsections import bare

AUTHOR, AI = "author", "ai"
_ENDS = "，,。！!？?；;：:…\n"
_AFTER = "“”‘’「」『』）)》】 \t"
# 一小截：字，加上后面的标点；接起来就是原文
_PIECE = re.compile(
    rf"[{re.escape(_ENDS)}\s]*[^{re.escape(_ENDS)}]+(?:[{re.escape(_ENDS)}][{re.escape(_ENDS + _AFTER)}]*|$)"
)
_SENTENCE = re.compile(r"[^。！!？?；;\n]+[。！!？?；;]*[”’」』）)》】]*")
_MARK = re.compile(r"^\s*(?:[-*•]\s+|\d+[.、）)]\s*)", re.MULTILINE)  # 他列成几条写的，条目的记号不算他的话
_ENDED = re.compile(rf"[。！!？?\n][{re.escape(_ENDS + _AFTER)}]*$")
_CLOSED = tuple("。！!？?…”’」』；;，,：:")


@dataclass(frozen=True)
class Said:
    """作者的一句原话。of 是第几件事，不属于哪件事是 None；line 是重来时它原来在哪一句。"""

    text: str
    of: int | None = None
    line: str = ""


def sentences(text: str) -> list[str]:
    return [x.strip() for x in _SENTENCE.findall(_MARK.sub("", text)) if bare(x)]


def closed(text: str) -> str:
    """一句话收了尾的：接上下一句读得通。"""
    text = text.strip()
    return text if not text or text.endswith(_CLOSED) else f"{text}。"


def whole(lines: Iterable[dict]) -> str:
    return "".join(x["text"] for x in lines).strip()


def _pieces(text: str) -> list[str]:
    found = _PIECE.findall(text)
    return found if "".join(found) == text else [text]


def lay_out(texts: list[str], wanted: list[Said]) -> tuple[list[dict], list[Said]]:
    """AI 写的几句，和作者的原话对。返回 (分好的 [{text, by, of, row 是 texts 的第几句}], 少了的原话)。
    一句里只有几截是他的话，就在标点那里分开。"""
    pieces = [(row, x) for row, text in enumerate(texts) for x in _pieces(closed(text))]
    owner: list[tuple[int | None] | None] = [None] * len(pieces)
    starts, ends, so_far = {}, {}, ""
    for n, (_, piece) in enumerate(pieces):
        if bare(piece):
            starts.setdefault(len(so_far), n)
            so_far += bare(piece)
            ends[len(so_far)] = n
    missing, at = [], 0
    for said in wanted:
        key = bare(said.text)
        found = _where(so_far, key, starts, ends, owner, at)
        if found is None:
            missing.append(said)
            continue
        for n in range(starts[found], ends[found + len(key)] + 1):
            owner[n] = (said.of,)
        at = found + len(key)
    out = []
    for (row, piece), mine in zip(pieces, owner):
        same = out and out[-1]["row"] == row and out[-1]["mine"] == mine and not _ENDED.search(out[-1]["text"])
        if same or (out and out[-1]["row"] == row and not bare(piece)):
            out[-1]["text"] += piece
        else:
            out.append({"text": piece, "row": row, "mine": mine})
    lines = [
        {
            "text": x["text"].strip(),
            "row": x["row"],
            "by": AUTHOR if x["mine"] else AI,
            "of": x["mine"] and x["mine"][0],
        }
        for x in out
        if x["text"].strip()
    ]
    return lines, missing


def _where(text: str, key: str, starts: dict, ends: dict, owner: list, after: int) -> int | None:
    """这句原话从哪个字起；先找排在前一句后面的，两头都要正好是一截的边。认过的不再认。"""
    places, at = [], text.find(key)
    while key and at >= 0:
        if at in starts and at + len(key) in ends and owner[starts[at]] is None:
            places.append(at)
        at = text.find(key, at + 1)
    return next((x for x in places if x >= after), places[0] if places else None)


def put_in(lines: list[dict], wanted: list[Said], missing: list[Said]) -> list[dict]:
    """问了几次还少的原话，由程序补在它前一句原话的后面。一句都不丢。"""
    lines = list(lines)
    for said in missing:
        earlier = {bare(x.text) for x in wanted[: wanted.index(said)]}
        ours = [
            n for n, x in enumerate(lines) if x["by"] == AUTHOR and any(bare(x["text"]).endswith(e) for e in earlier)
        ]
        at = ours[-1] + 1 if ours else 0
        lines.insert(at, {"text": closed(said.text), "row": None, "by": AUTHOR, "of": said.of})
    return lines


def follow(
    before: list[dict],
    now: list[dict],
    old_of: dict[str, int],
    links: dict[int, tuple[str, str]],
    gone: dict[str, str],
    wish: str,
):
    """重来以后，每一句认出是原来的哪一句，返回 (lines, of, changed)。now 是 lay_out 分好的；
    links 是 {第几行: (AI 说它是由哪一句改来的 id, 照哪句意见)}，gone 是 {去掉的 id: 照哪句意见}。changed 的形状见 brief 开头。"""
    left = {x["id"]: x for x in before}
    ids: list[str | None] = []
    for x in now:
        same = next((i for i, y in left.items() if bare(y["text"]) == bare(x["text"])), None)
        ids.append(same and left.pop(same)["id"])
    following = max([int(x["id"]) for x in before if x["id"].isdigit()], default=0) + 1
    lines, of, changed = [], {}, []
    old = {x["id"]: x for x in before}
    for x, same in zip(now, ids):
        was, why = links.get(x["row"], ("", ""))
        if same:
            line_id = same
        elif was in left:
            line_id = left.pop(was)["id"]
            changed.append(
                {"id": line_id, "what": "edit", "before": old[was]["text"], "wish": why or wish, "after": ""}
            )
        else:
            line_id, following = str(following), following + 1
            changed.append({"id": line_id, "what": "add", "before": "", "wish": why or wish, "after": ""})
        lines.append({"id": line_id, "text": x["text"], "by": x["by"]})
        point = x["of"] if x["of"] is not None else old_of.get(line_id)
        if point is not None:
            of[line_id] = point
    kept = {x["id"] for x in lines}
    for n, x in enumerate(before):
        if x["id"] in left:
            after = next((y["id"] for y in reversed(before[:n]) if y["id"] in kept), "")
            told = gone.get(x["id"], "") or wish
            changed.append({"id": x["id"], "what": "drop", "before": x["text"], "wish": told, "after": after})
    return lines, of, changed


def numbered(now: list[dict]) -> tuple[list[dict], dict[str, int]]:
    """头一次写的：编上号。返回 (lines, of)。"""
    lines = [{"id": str(n), "text": x["text"], "by": x["by"]} for n, x in enumerate(now, 1)]
    return lines, {str(n): x["of"] for n, x in enumerate(now, 1) if x["of"] is not None}


def one_by_one(lines: list[dict], of: dict[str, int]) -> list[dict]:
    """他在一句里写了几句的，拆成一句一个：重来时一句一句对。拆出来的说的还是同一件事，记进 of。"""
    out, following = [], max([int(x["id"]) for x in lines if x["id"].isdigit()], default=0) + 1
    for x in lines:
        first, *rest = sentences(x["text"]) if x["by"] == AUTHOR else [x["text"]]
        out.append({**x, "text": closed(first)})
        for text in rest:
            if x["id"] in of:
                of[str(following)] = of[x["id"]]
            out.append({"id": str(following), "text": closed(text), "by": AUTHOR})
            following += 1
    return out


# ---- 名字 ----


class Renaming:
    """names 是那段话里的新名字 [{name, what, said}]，to 是 {原来的名字: 新名字，空串是不要这个名字}。
    写着新名字的不再换：页面可能已经替他换过一遍了。"""

    def __init__(self, names: list[dict], to: dict[str, str]) -> None:
        self._gone = {x["name"]: x["said"] or x["what"] for x in names if to.get(x["name"]) == ""}
        self._to = {name: new for name, new in to.items() if new} | self._gone
        known = sorted({*self._to, *self._to.values()} - {""}, key=len, reverse=True)
        self._all = re.compile("|".join(map(re.escape, known))) if known else None

    def __call__(self, text: str) -> str:
        if not self._all:
            return text
        for name, plain in self._gone.items():
            name, said = re.escape(name), re.escape(plain)
            text = re.sub(rf"(?:名叫|叫做|叫作|叫){name}的", "", text)
            again = rf"{said}[，、]?{name}|{name}[（(]{said}[）)]|{name}[：:]\s*{said}"
            text = re.sub(again, lambda _, plain=plain: plain, text)
        return self._all.sub(lambda m: self._to.get(m[0], m[0]), text)

    def everywhere(self, value):
        """一整块数据里的字都换。"""
        if isinstance(value, str):
            return self(value)
        if isinstance(value, list):
            return [self.everywhere(x) for x in value]
        return {k: self.everywhere(x) for k, x in value.items()} if isinstance(value, dict) else value
