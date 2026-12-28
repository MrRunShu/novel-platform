"""历史条目的「发生在」是随便写的一句话：认出它离现在多久，排出先后，最早的在上。全是纯函数，不调模型。

只认开头就说清多久的（一句里有几小句就挨个看）：「三年前的冬天」「大约一百多年前」「前年」「很久以前」。
「主角出生三年前」「天元三年」要知道别的事才排得出来，都算认不出，不乱猜。
"""

import re
import unicodedata

_EVER = float("inf")  # 笼统的说法，都算最早的一档
_SOME = 4  # 「几」「数」：几十年前落在十年前和一百年前之间就行
_DIGITS = {c: i for i, c in enumerate("零一二三四五六七八九")} | {"〇": 0, "两": 2, "几": _SOME, "数": _SOME}
_TENS = {"十": 10, "百": 100, "千": 1000}
_BIG = {"万": 10**4, "亿": 10**8}
_DAY = 1 / 365
_YEARS = {
    "年": 1, "载": 1, "甲子": 60, "世纪": 100, "月": 1 / 12, "星期": 7 * _DAY, "礼拜": 7 * _DAY, "周": 7 * _DAY,
    "天": _DAY, "日": _DAY, "小时": _DAY / 24, "时辰": _DAY / 12,
}  # fmt: skip
_NAMED = {
    "大前年": 3, "前年": 2, "前两年": 2, "前几年": _SOME, "去年": 1, "今年": 0, "上个世纪": 100, "上世纪": 100,
    "上个月": 1 / 12, "上月": 1 / 12, "上星期": 7 * _DAY, "上周": 7 * _DAY,
    "大前天": 3 * _DAY, "前天": 2 * _DAY, "昨": _DAY, "今天": 0, "今日": 0, "现在": 0, "如今": 0,
}  # fmt: skip

_BEFORE = r"(?:以|之)?前(?![后夕])"
_VAGUE = re.compile(
    rf"(?:很久很久|很久|许久|好久|很早|老早|[很许好]?多年){_BEFORE}"
    r"|久远|从前|远古|上古|太古|古代|古时|亘古|史前|太初|洪荒|鸿蒙|混沌|创世|开天辟地|神话时代"
)
_ABOUT = re.compile(r"(?:那是|是|早在|在|距今|大约|大概|约莫|约|差不多|将近|接近|近|至少|不到|整整|上(?=[十百千万]))*")
_NUMBER = r"\d+(?:\.\d+)?|[零〇一二两三四五六七八九十百千万亿几数]"
_SPAN = re.compile(rf"(半|(?:{_NUMBER})+)([多余来]?)个?(半?)({'|'.join(_YEARS)})(半?)[零又]?")


def years_ago(text: str) -> float | None:
    """离现在多少年，越大越早；认不出是 None。"""
    text = re.sub(r"\s+|(?<=\d),(?=\d{3})", "", unicodedata.normalize("NFKC", text))
    found = (_one(part) for part in re.split(r"[,。;、:()!?—…]+", text))
    return next((x for x in found if x is not None), None)


def _one(said: str) -> float | None:
    about = _ABOUT.match(said)
    rest = said[about.end() :]
    if _VAGUE.match(rest):
        return _EVER
    for name, years in _NAMED.items():
        if rest.startswith(name):
            return years
    years = None
    while span := _SPAN.match(rest):  # 「一年零三个月前」有两截
        number, more, half, unit, and_half = span.groups()
        n = 0.5 if number == "半" else _number(number)
        n = n * 1.05 if more else n  # 一百多年前比一百年前早一点
        years = (years or 0) + (n + (0.5 if half or and_half else 0)) * _YEARS[unit]
        rest = rest[span.end() :]
    return years if "距今" in about[0] or re.match(_BEFORE, rest) else None


def _number(text: str) -> float:
    """中文、阿拉伯数字和混着写的（3千、1.2万）。「七八」是七到八，「百」是一百。"""
    whole, part, digit = 0, 0, None
    tokens = re.findall(_NUMBER, text)
    in_units = any(x in _TENS or x in _BIG for x in tokens)
    for x in tokens:
        if x in _TENS:
            part, digit = part + (1 if digit is None else digit) * _TENS[x], None
        elif x in _BIG:
            whole, part, digit = whole + (part + (digit or 0) or 1) * _BIG[x], 0, None
        else:
            now = _DIGITS[x] if x in _DIGITS else float(x)
            if digit is None or (digit == 0 and in_units):
                digit = now
            elif in_units or (len(tokens) == 2 and now == digit + 1):
                digit = (digit + now) / 2
            else:
                digit = digit * 10 + now  # 一二〇
    return whole + part + (digit or 0)


# ---- 排先后 ----


def spot(others: list[str], text: str) -> int:
    """text 该插在 others 的第几个前面（可以是最后）：早的在前，一样早的排在已有的后面，认不出的放最后。
    others 不必是顺的：作者自己挪过的，它们之间的先后不动。"""
    mine = years_ago(text)
    if mine is None:
        return len(others)
    ages = [years_ago(x) for x in others]
    known = [i for i, age in enumerate(ages) if age is not None]
    later = next((i for i in known if ages[i] < mine), None)
    return later if later is not None else known[-1] + 1 if known else 0


def in_order(texts: list[str]) -> bool:
    """认得出的几条是不是已经从早到晚。认不出的在哪都行，那是作者自己定的。"""
    ages = [age for x in texts if (age := years_ago(x)) is not None]
    return ages == sorted(ages, reverse=True)


def order(texts: list[str]) -> list[int]:
    """从早到晚该是原来的第几个；一样早的照原来的先后，认不出的放最后。"""
    ages = [years_ago(x) for x in texts]
    return sorted(range(len(texts)), key=lambda i: (ages[i] is None, -(ages[i] or 0)))
