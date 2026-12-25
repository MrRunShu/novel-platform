"""推演、审核的模型看到的材料。不变的排在前面，每推一步只往后接，会变的放最后：连着调用时前面一大截逐字相同，服务商能用缓存。

开头（fixed）：不要的、这一卷、前面的卡、世界的规矩、主要人物、名单、线、这张卡。
接着是步，一步一行，写了就不变。最后（now）是这时候才有的：冒出来的新东西、各人手里的、没收的伏笔、作者中途的话。
"""

from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.orm import Session

from novel_platform.deduce.next_action import Progress, Stretch
from novel_platform.skills import library, retrieve
from novel_platform.storage import (
    author_notes,
    cardstore,
    deduction,
    kinds,
    lines,
    novels,
    route,
    seeds,
    setting_edit,
    setting_view,
    timeline,
    volumes,
)
from novel_platform.storage import setting_fields as fields
from novel_platform.storage.setting_view import Settings
from novel_platform.storage.timeline import Moment, Timeline

READER = "读者"
_WHOLE_KINDS = (kinds.PREMISE, kinds.LAW)  # 这两类每次都给全文，别的只给名单
_IN_HAND = (fields.ABILITY, fields.STATE, fields.RESOURCE)
_MAIN_TIERS = ("主角", "主要人物")
_RECENT = 2  # 最近几步用到的设定给全文
_TIPS = 3  # 每次最多带几份写作技巧
_CARDS_TOLD = 12  # 前面的卡最多讲这么多张
_VOLUME_SAYS = {
    "premise": "讲什么", "ending": "写到什么算完", "pull": "读者盼着看什么在变", "pressure": "什么在挡、怎么越来越难",
    "shape": "走势",
}  # fmt: skip


def section(title: str, body: str) -> str:
    return f"## {title}\n{body}" if body else ""


def joined(*parts: str) -> str:
    return "\n\n".join(filter(None, parts))


def step_text(step: dict) -> str:
    """一步写成一行。不写当时为什么这么选：审核不该看到推演的理由，推演自己也只该接着事实往下想。"""
    said = [f"变故：{step['event']}" if step["event"] else ""]
    said.append(f"他：{step['choice']}" if step["choice"] else "")
    if step["done"] is not None:
        said.append(f"结果（{'办成了' if step['done'] else '没办成'}）：{step['result']}")
    if step["situation"]:
        said.append(f"新情况（{'有利' if step['situation_good'] else '不利'}）：{step['situation']}")
    return "｜".join(filter(None, said))


def numbered(step: dict) -> str:
    return f"第 {step['n']} 步｜{step_text(step)}"


@dataclass(frozen=True)
class World:
    """一本书到某个时候为止、写成文字的底子。"""

    settings: Settings
    text: str


def open_lines(listed: list[dict], proposed: list[str] = ()) -> str:
    """还没完的故事线。listed 是 lines.list_lines 的结果，proposed 是这次提出来、还没点头的。"""
    found = [x for x in listed if (x["state"] == "" and x["open"]) or x["id"] in proposed]
    return section("还没完的故事线", "\n".join(f"- {x['name']}：{x['role']}" for x in found))


def world(s: Session, moment: Moment, *, before: list[str], born: set[str] = frozenset()) -> World:
    """before 是排在前面的卡；born 是这张卡自己带出来的设定，不放进这里：它们一步步冒出来，放进来开头就不是每次都一样了。"""
    settings = setting_view.read(s, setting_view.PLAN, moment)
    whole = [x["ref"] for x in settings.entries if x["kind_id"] in _WHOLE_KINDS] + [x["ref"] for x in settings.systems]
    people = [x["ref"] for x in settings.people if x["tier"] in _MAIN_TIERS]
    shown = {*whole, *people, *born}
    roster = [f"- {x['name']}（{x['kind']}）：{x['line']}" for x in settings.roster() if x["ref"] not in shown]
    cards = deduction.earlier_cards(s, before[-_CARDS_TOLD:])
    text = joined(
        section("作者不想要的", "\n".join(f"- {x.rule or x.words}" for x in author_notes.alive(s, author_notes.NO))),
        section("世界的规矩", settings.text([x for x in whole if x not in born])),
        section("主要人物（故事卡开头时的样子）", settings.text([x for x in people if x not in born])),
        section("别的人和设定，只列名单", "\n".join(roster)),
        section("前面的故事卡", "\n".join(f"- {c['name']}：{c['story']} 停在：{c['endpoint']}" for c in cards)),
    )
    return World(settings, text)


def volume_text(s: Session, volume_id: str | None) -> str:
    if volume_id is None:
        return ""
    cells = volumes.read(s, volume_id)["cells"]
    return "\n".join(f"{title}：{cells[key]['text']}" for key, title in _VOLUME_SAYS.items() if cells[key]["text"])


_PACE_MEANS = {
    "轻松": "麻烦来得缓，多半靠巧劲或闹笑话过去，输了也不伤筋动骨",
    "紧张": "一件逼着一件，不给他喘气，每过一关都要付出点什么",
}


def tips(novel_id: str, root: Path, task: str, *said: tuple[str, str]) -> str:
    """搜写作技巧。没启用、没搜到是空串，照常往下干。"""
    genres = novels.get_meta(root, novel_id)["genres"]
    return library.render(retrieve.find(retrieve.make_query(task, genres=genres, fields=list(said)))[:_TIPS])


class Material:
    """一张卡此刻的材料。读出来就不再碰库。said 是作者中途说的话，listed 是 lines.list_lines 的结果。"""

    def __init__(self, s: Session, card_id: str, p: Progress, said: list[dict], listed: list[dict]) -> None:
        self.route = found = route.read(s, card_id)
        own = {x["id"] for x in found.steps}
        born = {ref for ref, x in found.settings.items() if x["from_step"] in own}
        before = Timeline(s).approved_before(card_id)
        self._world = world(s, timeline.before_card(card_id), before=before, born=born)
        self.aims = deduction.aims(s, card_id)
        volume = volume_text(s, cardstore.card_row(s, card_id).volume_id)
        self.fixed = joined(self._world.text, section("这一卷", volume), section("这张故事卡", self._card()))
        self.lines = {x["name"]: x["id"] for x in listed if x["state"] in ("", lines.PENDING)}
        self.names = self._name_things()
        self._born, self._said, self._stretch = born, said, p.stretch
        self.told = len(said)  # 作者中途的话，这份材料里有几句
        self.refused = list(dict.fromkeys([*(x["name"] for x in setting_edit.rejected(s)), *p.refused]))
        self._open_lines = open_lines(listed, p.lines)
        self.n = self._at(p)  # 正在推第几步
        so_far = [x["id"] for x in found.steps[: self.n - 1]]
        self.seeds = {f"F{n}": x for n, x in enumerate(seeds.open_for(s, card_id, so_far), 1)}

    def _at(self, p: Progress) -> int:
        if p.step_id:
            return self.route.step(p.step_id)["n"]
        if p.stretch is None:
            return len(self.route.steps) + 1
        if p.stretch.before_id:
            return self.route.step(p.stretch.before_id)["n"]
        order = [x["id"] for x in self.route.stages]
        until = order.index(p.stretch.stage_id)
        return 1 + sum(order.index(x["stage_id"]) <= until for x in self.route.steps)

    def _card(self) -> str:
        a = self.aims
        told = (
            ("讲什么", a["outline"]),
            ("从哪里开始", a["opening"]),
            ("到哪里结束", a["endpoint"]),
            ("节奏", a["pace"] and f"{a['pace']}。{_PACE_MEANS[a['pace']]}"),
        )
        return "\n".join([f"「{a['name']}」", *(f"{title}：{text}" for title, text in told if text)])

    # ---- 名字和引用 ----

    def _name_things(self) -> dict[str, str]:
        """{给模型看的名字: 引用}。重名的后一个带上是哪一类。"""
        out = {}
        for x in [*self._world.settings.entries, *self._world.settings.people]:
            name = x["name"] if x["name"] not in out else f"{x['name']}（{x['kind']}）"
            out.setdefault(name, x["ref"])
        return out

    def recognise(self, called: list[str], names: dict[str, str]) -> tuple[list[str], list[str]]:
        """「用到」里写的叫法是哪几样：([引用], [认不出的叫法])。手里的东西只有一个人有时能只写名字，也都能写成「谁的什么」。"""
        held = self._held()
        times = Counter(x["name"] for x in held)
        refs = {x["name"]: x["ref"] for x in held if times[x["name"]] == 1} | {_whose(x): x["ref"] for x in held}
        found = {x: refs.get(x) or names.get(x) for x in called}
        return [ref for ref in found.values() if ref], [x for x, ref in found.items() if not ref]

    def in_hand(self) -> str:
        """这时手里有什么，说给叫错名字的模型听。"""
        return "、".join(map(_whose, self._held())) or "什么都没有"

    def _held(self) -> list[dict]:
        """这一步之前各人手里的。谁知道什么、和谁什么关系不算手里的。"""
        return [h for h in self.route.holdings(self.n - 1) if h["column"] in _IN_HAND]

    # ---- 给模型看的 ----

    def look(self, refs: list[str]) -> str:
        """这几样的全文，开头已经给过全文的不重复。"""
        wanted = [x for x in refs if not self._in_full(x)]
        return section("要用到的人和设定，全文", self._world.settings.text(wanted))

    def look_near(self, step: dict) -> str:
        """写这一步的结果、审这一步时要看全文的：它自己提到的，和最近几步用到的。"""
        return self.look(list(dict.fromkeys([*mentioned(step, self.names), *self.recent()])))

    def whole(self) -> str:
        """推完以后的整张图：审整张图、审接回、写梗概都看它。"""
        everything = [ref for step in self.route.steps for ref in mentioned(step, self.names)]
        last = len(self.route.steps)
        return joined(self.story(upto=last), self.now(after=last), self.look(list(dict.fromkeys(everything))))

    def recent(self) -> list[str]:
        """最近几步用到的设定。"""
        near = self.route.steps[max(0, self.n - 1 - _RECENT) : self.n]
        return [x["ref"] for step in near for x in [*step["uses"], *step["new"]]]

    def related(self, refs: list[str]) -> tuple[str, set[str]]:
        """这几样的全文，和它们提到的别的人和设定。"""
        text = self._world.settings.text(refs)
        return text, {ref for name, ref in self.names.items() if len(name) > 1 and name in text and ref not in refs}

    def _in_full(self, ref: str) -> bool:
        if ref in self._born:
            return False
        found = self._world.settings.full([ref])
        return bool(found) and (found[0].get("tier") in _MAIN_TIERS or found[0].get("kind_id") in _WHOLE_KINDS)

    def story(self, *, upto: int | None = None) -> str:
        """开头，加上到第 upto 步为止的步（不给就是正在推的这一步之前）。要接回去的，后面定好的步也给。"""
        upto = self.n - 1 if upto is None else upto
        after = self.route.steps[self.route.step(self._stretch.rejoin_id)["n"] - 1 :] if self._rejoins() else []
        return joined(
            self.fixed,
            section("后面已经定好的步", "\n".join(step_text(x) for x in after)),
            section("到现在为止", "\n".join(numbered(x) for x in self.route.steps[:upto]) or "还没有开始。"),
        )

    def _rejoins(self) -> bool:
        return bool(self._stretch and self._stretch.rejoin_id)

    def now(self, *, after: int | None = None) -> str:
        """第 after 步以后（不给就是正在推的这一步之前）的此刻。"""
        after = self.n - 1 if after is None else after
        new = [x for x in self._world.settings.roster() if x["ref"] in self._born]
        rules = [x["ref"] for x in self._world.settings.entries if x["kind_id"] in _WHOLE_KINDS]
        told = [f"- {x['name']}（{x['kind']}）：{x['line']}" for x in new if x["ref"] not in rules]
        return joined(
            self._open_lines,
            section("这张卡里新立的规矩", self._world.settings.text([x for x in rules if x in self._born])),
            section("这张卡里新冒出来的", "\n".join(told)),
            section("此刻各人手里有什么、知道什么", _holdings(self.route.holdings(after), self.route)),
        )

    def guidance(self) -> str:
        """只给推演的：没收的伏笔、作者中途的话、为什么推这一段。"""
        s = self._stretch or Stretch(stage_id="", room=0)
        return joined(
            section("还没收的伏笔", "\n".join(f"- {code} {x['what']}" for code, x in self.seeds.items())),
            section("作者不要的东西，别再提", "、".join(self.refused)),
            section("作者中途说的话，照着做", "\n".join(f"- 推到第 {x['n']} 步时说：{x['text']}" for x in self._said)),
            section("为什么重推这一段", s.guide),
            section(
                "这一段原来是这样，已经不要了；还是同一个人、同一样东西、同一件事的，沿用原来的叫法", "\n".join(s.old)
            ),
        )

    def goal(self) -> str:
        """这一段推到哪算到了。"""
        if self._rejoins():
            step = self.route.step(self._stretch.rejoin_id)
            needed = _needed(self.route, step["n"])
            needs = f"后面还要用到：{'、'.join(needed)}，别弄没了。" if needed else ""
            return f"要接上后面定好的这一步：{step['event'] or step['choice']}。它的前提都有了，就算到了。{needs}"
        return f"要走到：{self.aims['endpoint']}"


def mentioned(step: dict, names: dict[str, str]) -> list[str]:
    """这一步的文字里提到的人和设定：模型不用另外报，漏不掉。一个字的名字太容易误中，不认。"""
    text = "".join(step[k] for k in ("event", "choice", "result", "situation"))
    return [ref for name, ref in names.items() if len(name) > 1 and name in text]


def _whose(held: dict) -> str:
    return f"{held['who_name']}的{held['name']}"


def _needed(found: route.Route, first: int) -> list[str]:
    """第 first 步起的那几步，要靠那之前手里就有的哪些东西，各要多少。"""
    need, balance, gained = {}, Counter(), set()
    for step in found.steps[first - 1 :]:
        for ref in (x["ref"] for x in step["uses"]):
            if ref.startswith(route.HOLD) and ref not in gained:
                need.setdefault(ref, 0)
        for change in step["changes"]:
            ref = change["ref"]
            balance[ref] += change["delta"] or 0
            if ref in need:
                need[ref] = max(need[ref], -balance[ref])
            else:
                gained.add(ref)
    units = {c["ref"]: c["unit"] for step in found.steps for c in step["changes"]}
    units |= {h["ref"]: h["unit"] for h in found.holdings(first - 1)}
    out = []
    for ref, amount in need.items():
        who, column, _ = ref.removeprefix(route.HOLD).split("/", 2)
        if column in _IN_HAND:
            out.append(
                f"{found.name(who)}的{found.name(ref)}"
                + (f" {amount:g} {units.get(ref, '')}".rstrip() if amount else "")
            )
    return out


def _holdings(held: list[dict], found: route.Route) -> str:
    told, knows = defaultdict(list), defaultdict(list)
    for h in held:
        if h["column"] == route.KNOWS:
            knows[h["who_name"]].append(h["name"])
            continue
        name = found.name(h["ref"])
        about = [h["value"] if h["value"] != name else "", h["status"] if h["status"] != fields.HELD else ""]
        if h["amount"] is not None:
            about.insert(0, f"{h['amount']:g} {h['unit']}".strip())
        text = "，".join(filter(None, about))
        if h["column"] == fields.RELATION:
            told[h["who_name"]].append(f"和{name}：{text}")
        else:
            told[h["who_name"]].append(name + (f"（{text}）" if text else ""))
    whos = dict.fromkeys([*told, *knows])
    return "\n".join(
        f"- {who}：" + "；".join([*told[who], *([f"知道{'、'.join(knows[who])}"] if knows[who] else [])])
        for who in whos
    )
