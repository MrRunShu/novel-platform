"""写到一章为止已经定下的事：检查和写后更新拿它对正文。看得到秘密、状态和这一章的打算，所以不能整份交给写和改。"""

from collections import Counter
from itertools import chain, count
from pathlib import Path

from novel_platform.llm.context import called
from novel_platform.planning.step_text import change_text
from novel_platform.storage import cardstore, ids, kinds, novels, route, setting_view, timeline
from novel_platform.storage import setting_fields as fields


class Facts:
    """settings 是正文提到的、这一章要用的人物和设定在这一章开始前的全文；others 是其余的名字；
    names 是名字对引用的几张表 {人物, 设定, 势力: {名字: 引用}, 各项: {人物: {哪一栏: [名字]}}}；steps 是这一章写的几步。"""

    def __init__(self, root: Path, novel_id: str, card_id: str, chapter_id: str, body: str) -> None:
        with novels.session(root, novel_id) as s:
            self.route = route.read(s, card_id)
            withheld = self.route.withheld(chapter_id)
            view = setting_view.read(s, setting_view.CHECK, timeline.before_chapter(chapter_id), hide=withheld)
        self.chapter = next(x for x in self.route.chapters if x["id"] == chapter_id)
        self.steps = [self.route.step(x) for x in self.chapter["step_ids"]]
        people = cardstore.read_card(root, novel_id, card_id)["people"]
        asked = {*self.route.needs(chapter_id), *(ids.make_ref(fields.PERSON, p) for p in people)}
        things = {x["ref"]: x for x in [*view.entries, *view.people]}
        named = _labels(list(things.values()))
        told = [ref for ref, x in things.items() if ref in asked or x["name"] in body]
        self.settings = "\n\n".join(called(named[ref], things[ref]["name"], view.text([ref])) for ref in told)
        self._told = {ref for ref, x in things.items() if x["name"] in body}
        self.others = [label for ref, label in named.items() if ref not in told]
        self.names = {
            "人物": {named[p["ref"]]: p["ref"] for p in view.people},
            "设定": {named[e["ref"]]: e["ref"] for e in view.entries},
            "势力": {named[e["ref"]]: e["ref"] for e in view.entries if e["kind_id"] == kinds.FACTION},
            "各项": {named[p["ref"]]: _items_of(p, named) for p in view.people},
        }
        secrets = [e["ref"] for e in view.entries if e["kind_id"] == kinds.SECRET]
        self.secrets = view.text(secrets)
        self.withheld = [self.route.name(ref) for ref in withheld]
        kept = [things[ref]["secret"] for ref in told if things[ref].get("secret")]
        self.hidden = [self.secrets, *kept, *self.withheld]  # 写和改不该知道的文字

    def mentions(self, ref: str) -> bool:
        """正文里提到了这个人、这样设定没有。"""
        return ref in self._told

    def planned(self) -> list[str]:
        """这一章的步打算带来的变化，一句一条。"""
        return [change_text(self.route, x) for step in self.steps for x in step["changes"]]

    def known(self) -> list[str]:
        """到这一章开始前，谁知道了什么。"""
        here = self.route.chapters.index(self.chapter)
        earlier = [i for x in self.route.chapters[:here] for i in x["step_ids"]]
        until = self.steps[0]["n"] - 1 if self.steps else max((self.route.step(i)["n"] for i in earlier), default=0)
        held = (x for x in self.route.holdings(until) if x["column"] == route.KNOWS)
        return [f"{x['who_name']}知道：{x['name']}" for x in held]


def _labels(things: list[dict]) -> dict[str, str]:
    """{引用: 材料里的叫法}：平常就是名字；重名的后面写明是哪一类、哪一方的，还一样就再编号。模型按叫法点名才不会指错。"""
    counts = Counter(x["name"] for x in things)
    out, used = {}, set(counts)
    for x in things:
        label = x["name"]
        if counts[label] > 1:
            side = x["main"]["name"] if x.get("main") else x["kind"]
            tries = (f"{x['name']}（{side}{n}）" for n in chain([""], count(2)))
            label = next(said for said in tries if said not in used)
            used.add(label)
        out[x["ref"]] = label
    return out


def _items_of(person: dict, named: dict[str, str]) -> dict[str, list[str]]:
    out = {column: [] for column in fields.ITEM_COLUMNS}
    for item in person["items"]:
        out[item["column"]].append(named[item["to"]["ref"]] if "to" in item else item["name"])
    return out
