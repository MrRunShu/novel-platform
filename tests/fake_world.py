"""假模型在新开书、融合里的回复，给 fake_app 用。照收到的输入现算，所以换哪份模板、合写哪几类都走得完。"""

import re

from novel_platform.world.build import POWERS

_taken: set[str] = set()  # 已经当成回答收下的话：开新的一问时软件会拿旧话再读一遍，不能又当成这一问的答案
_STYLE = {"person": "第三人称", "distance": "紧贴主角", "romance": "单女主，慢热", "limits": "打斗见血，亲密点到为止"}
_IDEAS = (
    ("旧货", "主角捡到的破烂都能按原价退钱。", "专挑别人扔掉的贵东西", "一天只能退三件"),
    ("抽奖", "主角每打倒一只怪就能抽一次奖。", "打最弱的怪攒次数", "抽到的东西当天不用就没了"),
    ("学徒", "主角教会别人一样本事，自己就涨一级。", "收的徒弟越多越强", "徒弟闯了祸，算在他头上"),
)
_TITLES = ("我在异界收破烂", "从退钱开始变强", "捡来的都是宝贝", "一天只退三件")


def _section(user: str, title: str) -> str:
    return user.split(f"## {title}\n", 1)[1].split("\n\n## ", 1)[0]


def _numbers(user: str) -> dict[str, str]:
    """设定里 {名字: 编号}。"""
    return {name: no for no, name in re.findall(r"^\[(e\d+)[^\]]*\] ([^（：\n]+)", user, re.MULTILINE)}


def _heard(user: str, n: int) -> dict:
    words = _section(user, "作者这句话").strip()
    keys = re.findall(r"^- (\w+)：.*还没填", user, re.MULTILINE)
    if any(told in words for told in _taken):
        return {"parts": []}
    if words.startswith("不要"):
        return {"parts": [{"kind": "no", "words": words, "for_book": True, "sure": True}]}
    if not keys:
        return {"parts": [{"kind": "idea", "words": words, "sure": True}]}
    _taken.add(words)
    if keys[0] in ("world_ok", "hero_ok"):
        return {"parts": [{"kind": "work", "words": words, "sure": True}]}
    return {"parts": [{"kind": "answer", "slot": keys[0], "words": words, "value": words, "sure": True}]}


def _match(user: str, n: int) -> dict:
    """说到模板的名字就是它；让它挑就挑第一份；别的另写。"""
    said = _section(user, "作者的话")
    listed = re.findall(r"模板 (t:\w+)：([^。]+)。", user)
    found = next((no for no, name in listed if name in said), "")
    return {"choice": found or (listed[0][0] if "由你来挑" in user else ""), "genre": "", "why": "和你说的最像"}


def _options(user: str, n: int) -> dict:
    keys = re.findall(r"^- (\w+)：", _section(user, "要想的"), re.MULTILINE)
    return {
        "options": {k: [{"text": f"第{n}批的第{i}个答案", "effect": "故事会往这边走"} for i in (1, 2)] for k in keys}
    }


def _base(user: str, n: int) -> dict:
    """每类两条；作者点过头的几条、新加的那一路照抄。"""
    entries = {}
    for kind in re.findall(r"^- ([^：\n]+)：", _section(user, "类别"), re.MULTILINE):
        agreed = re.findall(rf"^- (新{kind}\d+)：", user, re.MULTILINE)
        names = list(dict.fromkeys(agreed)) or [f"{kind}·{n}甲", f"{kind}·{n}乙"]
        entries[kind] = [{"name": x, "intro": f"{x}的一句话", "rules": ["天黑以后不开门"]} for x in names]
    steps = list(dict.fromkeys(re.findall(r"^- (第\w级)：", user, re.MULTILINE))) or ["第一级", "第二级"]
    systems = [{"name": "营地", "layers": ["级"], "items": [{"name": x, "text": "更结实"} for x in steps]}]
    wanted = not _section(user, "力量体系").startswith("不写")
    return {"tags": {}, "entries": entries, "systems": systems if wanted else [], "style": _STYLE}


def _ideas(user: str, n: int) -> dict:
    keys = ("name", "one", "play", "cost")
    again = "" if n == 1 else f"（第{n}批）"
    ideas = [{**dict(zip(keys, x)), "one": x[1] + again, "size": "small"} for x in _IDEAS]
    return {"ideas": ideas, "style": _STYLE}


def _review(user: str, n: int) -> dict:
    ids = re.findall(r"^- (i\d+)", user, re.MULTILINE)
    return {"verdicts": [{"id": i, "ok": True, "why": "一听就懂"} for i in ids], "best": ids[0], "best_why": "改动最小"}


def _rewrite(user: str, n: int) -> dict:
    """改头一条，加一条新的；别的都不用改。"""
    first, *rest = _numbers(user).items()
    ops = [
        {"op": "edit", "id": first[1], "intro": f"第{n}次改过的一句话", "note": f"照你说的改了「{first[0]}」"},
        {"op": "add", "kind": "地点", "name": f"旧货市场{n}", "intro": "什么破烂都有人收", "note": "主角常去的地方"},
    ]
    return {"size": "small", "ops": ops, "same": [no for _, no in rest]}


def _check(user: str, n: int) -> dict:
    """头一次报一处要作者定的，之后都没有。"""
    names = _numbers(user)
    if n > 1 or not names:
        return {"clashes": []}
    name, no = next(iter(names.items()))
    fixes = [
        {"text": text, "effect": "", "ops": [{"op": "edit", "id": no, "intro": text, "note": f"改了「{name}」"}]}
        for text in ("只在夜里才这样", "只在城外才这样")
    ]
    return {"clashes": [{"ids": [no], "what": f"「{name}」和刚改的合不来", "fixes": fixes, "line": None}]}


def _hero(user: str, n: int) -> dict:
    hero = {
        "name": "陆小满",
        "intro": "什么都捡、从不吃亏的旧货贩子",
        "tags": ["抠门", "讲信用"],
        "manner": "先问价钱，再问别的",
        "identity": "刚进城的外地人，欠着三天房钱",
        "stance": "欠的钱一定还",
        "abilities": [{"name": "看货", "now": "一眼认出值不值钱"}],
        "edges": [{"name": "退款", "limit": "一天三件"}],
        "secret": "",
        "faction": "",
        "told": [],
    }
    resorts = [{"does": "把全部家当一次退掉。", "cost": "从头攒起"}, {"does": "叫齐欠他人情的人。", "cost": "人情用光"}]
    return {"hero": hero, "last_resorts": resorts, "others": []}


def _titles(user: str, n: int) -> dict:
    again = "" if n == 1 else f"{n}"
    return {"titles": [{"title": t + again, "why": "一眼看出讲什么"} for t in _TITLES]}


def _plan(user: str, n: int) -> dict:
    """每一类：作者定了的照他的，威胁和力量体系合写，别的用主的，主的没有就用头一份有的。"""
    rows = {}
    for kind, listed, his in re.findall(r"^- ([^：\n]+)：([t\d、]+) 里有(?:。作者定了：(\S+))?", user, re.MULTILINE):
        source = his or ("合写" if kind in ("威胁", POWERS) else listed.split("、")[0])
        rows[kind] = {"from": source, "what": f"{kind}两边各取一半" if source == "合写" else ""}
    aids = re.findall(r"^## (t\d+) · 辅模板「([^」]+)」", user, re.MULTILINE)
    return {
        "world": f"第{n}版：两边的人挤在一座城里，白天做买卖，夜里守城墙。",
        "bone": "怎么开局、靠什么变强，都照主模板",
        "rows": rows,
        "gives": {no: f"「{name}」里最有意思的东西" for no, name in aids},
        "clashes": ["一边不能停下，另一边要建城"],
    }


def _items(user: str, n: int) -> dict:
    asked = re.findall(r"^- ([^，\n]+)，写成：", _section(user, "要合写的"), re.MULTILINE)
    items = {k: [{"name": f"新{k}{i}", "text": f"{k}的第{i}条"} for i in (1, 2)] for k in asked if k != POWERS}
    steps = [{"name": f"第{x}级", "text": "又多一道墙"} for x in "一二三"]
    return {"items": items, "ladder": {"name": "筑城", "steps": steps} if POWERS in asked else None}


def _growth(user: str, n: int) -> dict:
    """说到系统、又没说怎么花的，问一句。"""
    said = _section(user, "他的话")
    if "系统" not in said or "花" in said:
        return {"要问": False}
    ways = [
        {"怎么变强": "干活攒点数，点数换本事", "会怎样": "每一步都要算账"},
        {"怎么变强": "学会一样才给下一样", "会怎样": "升得慢，踩得实"},
    ]
    return {"要问": True, "问题": "你说的那个系统，主角靠什么变强？", "选法": ways}


REPLIES = {
    "read_author": _heard,
    "world_match": _match,
    "slot_options": _options,
    "world_base": _base,
    "twist_ideas": _ideas,
    "idea_review": _review,
    "world_rewrite": _rewrite,
    "growth_ask": _growth,
    "world_check": _check,
    "hero": _hero,
    "book_titles": _titles,
    "blend_plan": _plan,
    "blend_items": _items,
    "tidy_no": lambda user, n: {"question": "是哪一处让你不舒服？"},
}
