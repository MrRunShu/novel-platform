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
