"""作者多半是说话，不是打字。他嘴上拍板的那几个字，对不对得上他这句话，看不看得出是拍板。

口头语（嗯、呃、那个）、结巴重复的字、标点、数字写法都不算差别。对不上和没说定要分开说：前一种 AI 重抄一次就行，后一种要先问他。
"""

import re
import unicodedata

from novel_platform.errors import InvalidInput
from novel_platform.storage.mdsections import bare

_FILLER = re.compile(r"[嗯呃额唔哦噢喔啊唉哎诶欸哈呐]+|那个|这个(?=第)|就是说|怎么说呢?")
_AGAIN = re.compile(r"(.{1,6}?)\1+")
_DIGITS = {c: str(n) for n, c in enumerate("零一二三四五六七八九十")} | {"两": "2", "俩": "2"}
_NTH = re.compile(r"(?<=第)[一二两三四五六七八九十]|[一二两三四五六七八九十](?=[条种号个])")

SETTLED = re.compile(
    r"第?\d+[条种号个]|第\d+|(这样|这么|这个|它|他|她|此)(就)?(定|写|办|来|吧|行|了)|就(这样|这么|它|他|这|那样|按|照|用|选|要|写)|"
    r"[定选]([了下它他这好]|第)|(我|就|还是|那)(选|定|要|用)|按.+(写|来|办)|写转折|转折点|"
    r"可以|没问题|同意|随便|都行|都可以|听你|你.{0,3}(定|选|挑|看着办)|ok|结束|到(这|此)|完了|写完|开写|往下写|定下|行了|好了"
)
SKIPPED = re.compile(r"不用?(再)?(记|管|理)|别(记|管|理)|跳过|往下|继续|接着|算了|直接")
ENDED = re.compile(r"完|结束|到(这|此)|收尾|告一段落|收了|下一?个?阶段|打住")

USING = re.compile(r"(?<![不别没])(?<!不要)(?<!不想)(?<![别不]再)(?:用|照|按|选|换|要|来|使)")
_HEARD_LEAST = 2  # 只说了名字的开头几个字，至少这么多才算

_YES = {"好", "好的", "行", "可以", "嗯", "嗯嗯", "对", "中", "成", "ok", "定", "就它", "没问题", "是", "是的"}
_TAIL = re.compile(r"[吧啊呀呢啦了呗嘛哈]+$")
_NOT_BEFORE = re.compile(r"(不|别|没|不要|不想|先别|先不|不是|还没)(就|说|要|想)?$")
_CLAUSE = re.compile(r"[，,。；;！!？?\n]+")
# 说完又改口，隔着逗号也算；在问、只是夸一句，要是连着说的才算：「就第一条，挺好的」是定了
_TAKEN_BACK = re.compile(
    r"^[吧啊呀呢了]*(不对|不行(?!就)|不是|不要了|算了|等等|等一?下|还是算|先别|先不|再想|再看|没想好)"
)
_ASKING = re.compile(
    r"^[吧啊呀了]*([吗么嘛]|呢$|行不行|好不好|可不可以|怎么样|咋样|会不会|会怎|会咋|有什么|是不是|是什么|是啥|为什么)"
)
_PRAISE = re.compile(r"^(写?[得的])?(还|也|挺|蛮|很|真|好像|感觉)*(不错|有意思|有点意思|还行|挺好|很好|好玩|好看|一般)")


def _plain(text: str) -> str:
    """去掉口头语、标点和重复的字，数字写法统一。两边都这样过一遍再比。"""
    text = bare(_FILLER.sub("", unicodedata.normalize("NFKC", text))).lower()
    text, before = _FILLER.sub("", text), ""
    text = _NTH.sub(lambda m: _DIGITS[m[0]], text)
    while text != before:
        before, text = text, _AGAIN.sub(r"\1", text)
    return text


def check(words: str, said: str, meaning: re.Pattern, what: str) -> None:
    """words 是 AI 说他拍板的那几个字，said 是他这句话。meaning 是这件事的拍板话长什么样，what 是这件事叫什么。"""
    if _TAIL.sub("", bare(said).lower()) in _YES and bare(words) and bare(words) in bare(said):
        return
    wanted, heard = _TAIL.sub("", _plain(words)), _plain(said)
    at = heard.rfind(wanted) if wanted else -1
    if at < 0:
        raise InvalidInput(
            "words 没对上他这句话，不等于他没说定：把他拍板的那几个字照原样重抄一次，要连着的一段，别省字、别换说法"
        )
    if not meaning.search(wanted):
        raise InvalidInput(
            f"只抄「{words}」看不出他要{what}：他说了的，把说定的那几个字抄全，重抄一次；他没说，就先问他"
        )
    after = heard[at + len(wanted) :]
    around = [x.rpartition(wanted) for x in map(_plain, _CLAUSE.split(said)) if wanted in x][-1:]
    unsure = _TAKEN_BACK.search(after) or re.match(r"[吧啊呀]*(行不行|行吗|好不好|好吗|可以吗|怎么样)", after)
    if re.fullmatch(r"第?\d+[条种号个]", wanted):  # 光说「第一条」，没有「就」「选」：后面夸的、问的都算没定
        unsure = unsure or _PRAISE.search(after) or _ASKING.search(after)
    if unsure or any(_NOT_BEFORE.search(x[0]) or _ASKING.search(x[2]) or _PRAISE.search(x[2]) for x in around):
        raise InvalidInput(f"听着他还没说定要{what}：可能是在问、只是夸一句，或说完又改了口。先问他一句，不要替他定")


def named(words: str, said: str, names: list[str], what: str) -> list[str]:
    """他要用 names 里的哪一个，words 是 AI 抄的他说的那几个字；说得像好几个就都返回，一个都不像是空的。
    words 对不上他这句话、听着没说定（说不要用、在问、说的是以前），都抛 InvalidInput。
    光说一个名字也算：多半是在答「你说的是哪一个」。"""
    plain = {x: _plain(x) for x in names}
    alone = "|".join(re.escape(x) for x in plain.values() if x)
    check(words, said, re.compile(f"{USING.pattern}|^(?:{alone})$") if alone else USING, what)
    heard = _plain(words)
    after = [heard[m.end() :] for m in USING.finditer(heard)] or [heard]
    whole = _whole_names(heard, plain)
    if whole:
        found = {x: plain[x] for x in whole if any(y.startswith(plain[x]) for y in after)}
        found = found or {x: plain[x] for x in whole}
    else:
        like = {x: max((_begins_in(y, plain[x]) for y in after), key=len) for x in names}
        most = max(map(len, like.values()), default=0)
        found = {x: y for x, y in like.items() if len(y) == most} if most >= _HEARD_LEAST else {}
    if any(_unsettled(said, y) for y in found.values()):
        raise InvalidInput(
            f"听着他还没说定要{what}：可能是不要用、在问、说的是以前，或说完又改了口。先问他一句，不要替他定"
        )
    return list(found)


def asks_for(said: str, name: str) -> bool:
    """他明说了要用它：「用」「换成」「照」这类字后面紧跟着名字，至少说到名字的开头几个字。"""
    heard, plain = _plain(said), _plain(name)
    after = [re.sub(r"^(成|回|上|一下)+", "", heard[m.end() :]) for m in USING.finditer(heard)]
    return any(len(_begins_in(x, plain)) >= min(_HEARD_LEAST, len(plain)) for x in after)


def mentioned(said: str, names: list[str]) -> list[str]:
    """他这句话里完整说到的几个名字。"""
    return _whole_names(_plain(said), {x: _plain(x) for x in names})


def _whole_names(heard: str, plain: dict[str, str]) -> list[str]:
    """plain 是 {名字: 理过的名字}。「听雪剑法」里的「听雪」不另算。"""
    whole = [x for x, y in plain.items() if y and y in heard]
    return [x for x in whole if not any(plain[x] != plain[y] and plain[x] in plain[y] for y in whole)]


_HARMLESS = re.compile(
    r"不过|不错|不如|没问题|没事|特别|分别|别的|要不(?!要|用)|^(我|那|就|想)*还是(?=(就|用|照|按|选|换|要))"
)
_NOT_NOW = re.compile(
    r"不|别|没|甭|停|关掉|删|为什么|为啥|怎么|上次|上回|上一次|昨天|前天|之前|以前|刚才|刚刚|还是|除了|是否|用过|用了|假如|如果|要是"
)
_TURNED_DOWN = re.compile(
    r"^用?(着|得|起来)|不顺|别扭|(不|别|甭)(再|要|想|准|能)*用|不要了|不行|不好|停(了|掉|用)|关(了|掉)|删|用过|还是(?!用|就|来)"
)
_ASKED = re.compile(r"(吗|么|嘛|呢|好不好|行不行|怎么样|咋样|如何|会不会.*|能不能.*)$")


def _unsettled(said: str, name: str) -> bool:
    """他最后一次说到 name 的那一小句，是不是不算说定了要用它。"""
    clauses = [(_plain(x[1]), x[2]) for x in re.finditer(r"([^，,。；;！!？?\n]*)([，,。；;！!？?\n]|$)", said)]
    at = next((n for n in range(len(clauses) - 1, -1, -1) if name in clauses[n][0]), None)
    if at is None:  # 名字跨着标点说的，_plain 去掉了标点才对上
        clauses, at = [(_plain(said), "")], 0
    text, mark = clauses[at]
    before, _, after = text.rpartition(name)
    rest = after + "".join(x for x, _ in clauses[at + 1 :])
    return bool(
        mark in ("？", "?")
        or _NOT_NOW.search(_HARMLESS.sub("", before))
        or _TURNED_DOWN.search(after)
        or _ASKED.search(after)
        or _ASKING.search(rest)
        or _TAKEN_BACK.search(rest)
        or any(_TAKEN_BACK.search(x) for x, _ in clauses[at + 1 :])
    )


def _begins_in(text: str, name: str) -> str:
    """text 开头最长的、在 name 里连着的一段。"""
    return next((text[:n] for n in range(min(len(text), len(name)), 0, -1) if text[:n] in name), "")
