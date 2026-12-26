"""剧情路线图（storage/route.py）：读一张卡的图、改步、换掉一段接回来、调阶段、步和章的对应；每种写法都撤得回去。"""

import random
import sqlite3

import builders
import pytest
from test_changes import book as everything

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import (
    changes,
    characters,
    entries,
    issues,
    kinds,
    novels,
    route,
    setting_edit,
    setting_view,
    shelf,
    timeline,
    turns,
)
from novel_platform.storage import setting_changes as sc

DONE = {"done": True, "lost": [], "kept": []}


class Story:
    """一本有一张卡的书。主角开场有 30 枚银币；步按 S1、S2……起名，读写都开一个事务。"""

    def __init__(self, root) -> None:
        self.root, self.nid = root, builders.book(root)
        self.card = builders.card(root, self.nid)
        self.hero = builders.character(root, self.nid, "岑野")
        with self.session() as s:
            characters.add_item(s, self.hero.partition(":")[2], "资源", "银币", sc.OPENING, unit="枚", delta=30)
        self.coins = route.hold_ref(self.hero, "资源", "银币")

    def session(self):
        return novels.session(self.root, self.nid)

    def do(self, act, *args, **kw):
        with self.session() as s:
            return act(s, *args, **kw)

    def read(self) -> route.Route:
        return self.do(route.read, self.card)

    def stage(self, name="", steps=0, **cells) -> str:
        stage_id = self.do(route.add_stage, self.card, {"name": name, **cells}, "ai")
        for _ in range(steps):
            self.step(stage_id)
        return stage_id

    def step(self, stage_id, said="", *, before=None, changes=(), uses=()) -> str:
        said = said or f"S{len(self.read().steps) + 1}"
        cells = {
            "event": f"{said}出事",
            "choice": f"{said}选",
            "choice_by": "ai",
            "done": True,
            "result": f"{said}成了",
        }
        with self.session() as s:
            return route.add_step(s, stage_id, cells, "ai", before_id=before, changes=list(changes), uses=list(uses))

    def ids(self) -> list[str]:
        return [x["id"] for x in self.read().steps]

    def layout(self) -> list[tuple[str, list[int]]]:
        """[(阶段名, 它有第几步)]"""
        found = self.read()
        return [(x["name"], [y["n"] for y in found.steps if y["stage_id"] == x["id"]]) for x in found.stages]

    def rows(self, step_ids) -> list:
        """这几步在库里的整行，连变化和用到的东西。"""
        conn = sqlite3.connect(self.root / self.nid / "book.db")
        try:
            return [
                conn.execute(f"SELECT * FROM {table} WHERE {key} = ? ORDER BY 2", (i,)).fetchall()
                for i in step_ids
                for table, key in (("steps", "id"), ("step_changes", "step_id"), ("step_uses", "step_id"))
            ]
        finally:
            conn.close()

    def gain(self, name, who=None, **content) -> dict:
        return {"who": who or self.hero, "column": "资源", "name": name, **content}

    def amount(self, n) -> int | None:
        return next((x["amount"] for x in self.read().holdings(n) if x["ref"] == self.coins), None)


@pytest.fixture
def story(tmp_path):
    return Story(tmp_path)


# ---- 读 ----


def test_a_card_reads_at_every_stage_of_being_filled_in(story):
    empty = story.read()
    assert (empty.stages, empty.steps, empty.chapters, empty.affected()) == ([], [], [], {})
    assert [x["name"] for x in empty.holdings(0)] == ["银币"]

    story.stage("只有梗概", premise="他要过江")
    stage = story.stage()
    with story.session() as s:
        route.add_step(s, stage, {"choice": "接着走", "done": True, "result": "到了"}, "ai", changes=[])
        route.add_step(
            s, stage, {"event": "桥断了", "options": [{"text": "绕路", "effect": "多花两天"}]}, "ai", changes=[]
        )

    found = story.read()
    assert [(x["n"], x["name"], x["premise"]) for x in found.stages] == [(1, "只有梗概", "他要过江"), (2, "", "")]
    assert [(x["n"], x["event"], x["choice"], x["done"]) for x in found.steps] == [
        (1, "", "接着走", True),
        (2, "桥断了", "", None),
    ]
    assert found.steps[1]["options"] == [{"text": "绕路", "effect": "多花两天", "why": "", "by": "ai"}]
    assert found.affected() == {}


def test_what_everyone_holds_and_knows_after_each_step(story):
    friend = builders.character(story.root, story.nid, "周砚")
    stage = story.stage()
    story.step(stage, changes=[story.gain("银币", delta=-25), story.gain("猎刀", value="一把旧猎刀")])
    story.step(
        stage,
        changes=[
            {"who": story.hero, "column": "关系", "to": friend, "value": "欠他一条命"},
            {"who": "读者", "column": "知道", "name": "周砚是内鬼"},
            {"who": story.hero, "column": "资源", "name": "猎刀", "ended": True},
        ],
    )

    found = story.read()

    def held(n):
        return {(x["who_name"], x["name"]): (x["since"], x["value"], x["amount"]) for x in found.holdings(n)}

    assert [x["unit"] for x in found.holdings(1) if x["ref"] == story.coins] == ["枚"]
    assert held(0) == {("岑野", "银币"): (0, "", 30)}
    assert held(1) == {("岑野", "银币"): (1, "", 5), ("岑野", "猎刀"): (1, "一把旧猎刀", None)}
    assert held(2) == {
        ("岑野", "银币"): (1, "", 5),
        ("岑野", ""): (2, "欠他一条命", None),
        ("读者", "周砚是内鬼"): (2, "", None),
    }


def test_the_start_is_what_the_settings_say_where_this_card_begins(story):
    """前一张卡写完的章里花掉的算，自己这张卡写完的章里花掉的不算；卡里还没有章也读得出。"""
    first = builders.chapter(story.root, story.nid, story.card)
    second = builders.card(story.root, story.nid)
    item = story.do(setting_view.read, setting_view.AUTHOR, timeline.LATEST).people[0]["items"][0]["ref"]
    story.do(sc.add, item, sc.NOW, first, delta=-10)

    assert story.amount(0) == 30
    story.card = second
    assert story.amount(0) == 20
    own = builders.chapter(story.root, story.nid, second)
    story.do(sc.add, item, sc.NOW, own, delta=-5)
    assert story.amount(0) == 20


def test_drafts_are_only_seen_when_asked_for(story):
    wish = story.stage(premise="他要过江")
    draft = story.do(route.add_stage, story.card, {"name": "渡口"}, "ai", draft_of=wish)
    with story.session() as s:
        route.add_step(s, draft, {"event": "船没了"}, "ai")
        with pytest.raises(InvalidInput, match="采纳以后"):
            route.add_step(s, draft, {"event": "船没了"}, "ai", changes=[])
    kept = story.stage("后来", steps=1)

    found = story.read()
    assert [x["id"] for x in found.stages] == [wish, kept]
    assert [x["event"] for x in found.steps] == ["S1出事"]
    drafts = story.do(route.read_drafts, story.card)
    assert [(x["name"], x["draft_of"]) for x in drafts["stages"]] == [("渡口", wish)]
    assert drafts["steps"][0]["event"] == "船没了"
    volume = shelf.promote(story.root, story.nid, story.card)
    assert [len(x["steps"]) for x in story.do(route.volume_routes, volume)] == [1]


# ---- 改掉一步，后面谁受影响 ----


def _knife_road(story) -> list[str]:
    """六步：第 2 步花 10 枚银币得猎刀，第 4 步用刀，第 5 步再花 15 枚，第 6 步和前面都没关系。"""
    stage = story.stage("一")
    knife = route.hold_ref(story.hero, "资源", "猎刀")
    story.step(stage)
    story.step(stage, changes=[story.gain("银币", delta=-10), story.gain("猎刀")])
    story.step(stage)
    story.step(stage, uses=[knife])
    story.step(stage, changes=[story.gain("银币", delta=-15)])
    story.step(stage)
    return story.ids()


def test_changing_a_step_names_the_steps_it_reaches_and_why(story):
    ids = _knife_road(story)
    assert story.read().affected() == {}

    story.do(route.edit_step, ids[1], {"result": "只买到一把钝刀"}, "user")
    assert story.read().affected() == {ids[2]: ["前一步（第 2 步）和写它时不一样了"]}
    assert not story.read().steps[1]["registered"]

    story.do(route.register, ids[1], [story.gain("银币", delta=-20)])
    assert story.read().affected() == {
        ids[2]: ["前一步（第 2 步）和写它时不一样了"],
        ids[3]: ["岑野的「猎刀」没有了"],
        ids[4]: ["岑野的「银币」不够：要 15，只有 10"],
    }

    story.do(route.register, ids[1], [story.gain("银币", delta=-10), story.gain("猎刀")])
    story.do(route.settle, [ids[2]])
    assert story.read().affected() == {}


def test_a_quick_look_shows_the_same_steps_and_refuses_to_say_what_is_in_hand(story):
    ids = _knife_road(story)
    seen, full = story.do(route.look, story.card), story.read()
    assert (seen.stages, seen.steps, seen.chapters) == (full.stages, full.steps, full.chapters)
    assert seen.settings == full.settings and full.holdings(0) and full.affected() == {}
    for ask in (lambda: seen.holdings(0), seen.affected, lambda: seen.footing(ids[0])):
        with pytest.raises(AttributeError):
            ask()
    assert story.do(route.step_numbers, [story.card]) == {x["id"]: x["n"] for x in full.steps}


def test_only_what_a_step_leans_on_counts_as_used(story):
    stage = story.stage()
    step = story.step(stage, changes=[story.gain("猎刀"), story.gain("银币", delta=5)])
    assert [x["ref"] for x in story.read().step(step)["uses"]] == [story.hero]
    step = story.step(stage, changes=[story.gain("猎刀", ended=True), story.gain("银币", delta=-5)])
    assert {x["name"] for x in story.read().step(step)["uses"]} == {"岑野", "猎刀", "银币"}


def test_looking_ahead_says_the_same_as_doing_it(story):
    ids = _knife_road(story)
    ahead = story.read().without(ids[1], ids[2]).affected()
    before = everything(story.root, story.nid)
    assert story.do(route.read, story.card).affected() == {} and everything(story.root, story.nid) == before

    story.do(route.cut, ids[1], ids[2])

    assert story.read().affected() == ahead
    assert ahead == {
        ids[3]: ["前一步（第 1 步）和写它时不一样了", "岑野的「猎刀」没有了"],
    }


def test_twelve_steps_with_four_to_eight_replaced_and_joined_back_to_nine(story):
    one, two = story.stage("一"), story.stage("二")
    knife = route.hold_ref(story.hero, "资源", "猎刀")
    for n in range(1, 13):
        gains = {5: [story.gain("猎刀")], 6: [story.gain("船票")]}.get(n, [])
        uses = {10: [knife], 11: [route.hold_ref(story.hero, "资源", "船票")]}.get(n, [])
        story.step(one if n <= 7 else two, changes=gains, uses=uses)
    ids = story.ids()
    before, tail = everything(story.root, story.nid), story.rows(ids[8:])

    with changes.recording(story.root, story.nid, who="ai", kind=changes.DEDUCE) as change:
        spot = story.do(route.cut, ids[3], ids[7])
        assert (spot["stage_id"], spot["before_id"]) == (one, None)  # 接回的第 9 步在下一个阶段
        gap = story.read().affected()  # 停在半路：缺口后面的步看得出接不上
        assert set(gap) == {ids[8], ids[9], ids[10]}
        story.step(spot["stage_id"], "新四", before=spot["before_id"])
        story.step(spot["stage_id"], "新五", before=spot["before_id"], changes=[story.gain("猎刀")])

    assert [x["event"][:-2] for x in story.read().steps] == [
        "S1",
        "S2",
        "S3",
        "新四",
        "新五",
        "S9",
        "S10",
        "S11",
        "S12",
    ]
    assert story.rows(ids[8:]) == tail  # 9～12 步连位置、变化、用到的东西都一格没动
    assert story.read().affected() == {
        ids[8]: ["前一步（第 5 步）和写它时不一样了"],
        ids[10]: ["岑野的「船票」没有了"],  # 猎刀在新的第 5 步又得到了，第 10 步没事
    }
    after = everything(story.root, story.nid)
    assert changes.undo(story.root, story.nid, change.id) == DONE
    assert everything(story.root, story.nid) == before
    assert changes.redo(story.root, story.nid, change.id) == DONE
    assert everything(story.root, story.nid) == after

    story.do(route.settle, [ids[8], ids[10]])
    assert story.read().affected() == {}


def test_replacing_inside_one_stage_says_where_to_put_the_new_steps(story):
    stage = story.stage(steps=5)
    ids = story.ids()
    spot = story.do(route.cut, ids[1], ids[2])
    assert (spot["stage_id"], spot["before_id"]) == (stage, ids[3])
    assert spot["dropped"][0] == {
        "event": "S2出事",
        "choice": "S2选",
        "choice_by": "ai",
        "options": [{"text": "S2选", "effect": "S2成了", "why": "", "by": "ai"}],
    }
    new = [story.step(stage, before=spot["before_id"]) for _ in range(2)]
    assert story.ids() == [ids[0], *new, ids[3], ids[4]]


def test_an_inserted_step_makes_the_next_one_doubtful(story):
    stage = story.stage(steps=3)
    ids = story.ids()
    new = story.step(stage, "插的", before=ids[1])
    assert story.ids() == [ids[0], new, ids[1], ids[2]]
    assert list(story.read().affected()) == [ids[1]]


def test_order_survives_any_number_of_inserts_in_one_spot(story):
    stage = story.stage(steps=2)
    first, last = story.ids()
    with story.session() as s:
        made = [route.add_step(s, stage, {"event": str(n)}, "ai", before_id=last) for n in range(70)]
    assert story.ids() == [first, *made, last]


def _undo(story, change, **kw):
    return changes.undo(story.root, story.nid, change.id, **kw)


def _recorded(story, act, *args, **kw):
    with changes.recording(story.root, story.nid, who="user") as change:
        story.do(act, *args, **kw)
    return change


def test_undoing_the_first_of_two_splits_only_takes_away_its_border(story):
    story.stage("甲", steps=5)
    ids = story.ids()
    first = _recorded(story, route.split, ids[4])
    _recorded(story, route.split, ids[2])
    assert _undo(story, first) == DONE
    assert story.ids() == ids and [n for _, n in story.layout()] == [[1, 2], [3, 4, 5]]


def test_a_stage_that_is_the_only_home_of_later_steps_cannot_be_undone(story):
    with changes.recording(story.root, story.nid, who="ai") as change:
        stage = story.stage("甲")
    step = story.step(stage)
    assert [x["reason"] for x in _undo(story, change)["kept"]] == ["第 1 步是接着这几步推的，会留在图上"]
    assert story.ids() == [step]


def test_undoing_an_older_border_move_never_swaps_two_stages(story):
    story.stage("一", 3)
    two, three = story.stage("二", 2), story.stage("三", 2)
    ids = story.ids()
    first = _recorded(story, route.set_range, two, ids[1], ids[4])
    _recorded(story, route.set_range, three, ids[3], ids[6])
    now = story.layout()

    asked = _undo(story, first)
    assert not asked["done"] and [(x["label"], x["name"], x["column"], x["reason"]) for x in asked["kept"]] == [
        ("阶段", "二", "position", "前后的分界后来又调过，保留现在的")
    ]
    assert _undo(story, first, confirm=True)["done"] and story.layout() == now == [
        ("一", [1]),
        ("二", [2, 3]),
        ("三", [4, 5, 6, 7]),
    ]


def test_a_merged_stage_returns_where_it_belongs_when_the_next_border_moved_past_it(story):
    story.stage("一", 3)
    two, three = story.stage("二", 2), story.stage("三", 2)
    ids = story.ids()
    merged = _recorded(story, route.merge, two)
    story.do(route.set_range, three, ids[2], ids[6])
    out = _undo(story, merged, confirm=True)
    assert [x["name"] for x in out["kept"]] == ["二"]
    assert story.layout() == [("一", [1, 2]), ("二", []), ("三", [3, 4, 5, 6, 7])]


def _five_steps_by_ai(story) -> tuple:
    with changes.recording(story.root, story.nid, who="ai", kind=changes.DEDUCE, summary="第一次推演") as change:
        stage = story.stage()
        for _ in range(5):
            story.step(stage, changes=[story.gain("银币", delta=-1)])
    return change, stage


def test_registering_or_renaming_afterwards_does_not_keep_a_deduction_from_being_undone(story):
    before = everything(story.root, story.nid)[0]["steps"]
    place = builders.entry(story.root, story.nid, kinds.PLACE, "老码头")
    change, _ = _five_steps_by_ai(story)
    ids = story.ids()
    story.do(route.register, ids[1], [story.gain("银币", delta=-2), story.gain("猎刀")], [place])
    _rename(story, "银币", "银元")
    assert _undo(story, change) == DONE
    rows = everything(story.root, story.nid)[0]
    assert rows["steps"] == before == [] and not (rows["stages"] or rows["step_uses"] or rows["step_changes"])


def test_only_the_steps_own_parts_go_with_it(story):
    """步的附表不拦撤步，可还拦着撤「建这个人」；步还在的时候，后来那次登记也不会不声不响没了。"""
    with changes.recording(story.root, story.nid, who="user") as born:
        friend = builders.character(story.root, story.nid, "周砚")
    story.stage(steps=1)
    [step] = story.ids()
    first = _recorded(story, route.register, step, [{"who": friend, "column": "状态", "name": "受伤"}])
    story.do(route.register, step, [{"who": friend, "column": "状态", "name": "痊愈"}])

    assert [(x["label"], x["reason"]) for x in _undo(story, born)["kept"]] == [("人物", "还在别处用着")]
    asked = _undo(story, first)
    assert not asked["done"] and asked["lost"]
    assert [x["name"] for x in story.read().steps[0]["changes"]] == ["痊愈"]


def test_steps_a_later_change_took_away_are_undone_last_in_first_out(story):
    first, stage = _five_steps_by_ai(story)
    ids = story.ids()
    made = everything(story.root, story.nid)
    with changes.recording(story.root, story.nid, who="ai", kind=changes.DEDUCE, summary="第二次推演") as second:
        spot = story.do(route.cut, ids[1], ids[2])
        story.step(stage, "新", before=spot["before_id"])
    both = everything(story.root, story.nid)
    with pytest.raises(InvalidInput, match="先撤销后面那次「第二次推演」"):
        _undo(story, first)
    assert _undo(story, second) == DONE and everything(story.root, story.nid) == made
    assert _undo(story, first) == DONE and story.ids() == []

    with pytest.raises(InvalidInput, match="先恢复前面那次「第一次推演」"):
        changes.redo(story.root, story.nid, second.id)
    assert changes.redo(story.root, story.nid, first.id) == DONE
    assert changes.redo(story.root, story.nid, second.id) == DONE and everything(story.root, story.nid) == both


class _Shuffle:
    """随机地拆、并、调分界、归并、插、删、换段，再随便撤、恢复其中哪一次。两步只要同时在图上出现过，谁前谁后就永远不变；
    阶段也一样。拿掉的一段撤回来，不和它不在时插进同一处的步穿插。"""

    def __init__(self, story, seed) -> None:
        self.story, self.random = story, random.Random(seed)
        story.stage("一", 4), story.stage("二", 4), story.do(route.add_stage, story.card, {"premise": "想"}, "user")
        self.before: set[tuple] = set()  # (前, 后)
        self.done, self.undone, self.gaps, self.born = [], [], {}, {}
        self.clock = 0
        self.look()

    def look(self) -> list[str]:
        found = self.story.read()
        ids, stages = [x["id"] for x in found.steps], [x["id"] for x in found.stages]
        for row, what in ((ids, "步"), (stages, "阶段")):
            for i, a in enumerate(row):
                for b in row[i + 1 :]:
                    assert (b, a) not in self.before, f"{what}的先后倒了"
                    self.before.add((a, b))
        return ids

    def write(self) -> None:
        r, found = self.random, self.story.read()
        ids, stage = [x["id"] for x in found.steps], r.choice(found.stages)["id"]
        i, j = sorted(r.choices(range(len(ids)), k=2))
        inside = [x["id"] for x in found.steps if x["stage_id"] == stage]
        op = r.choice(["add", "add", "add", "cut", "swap", "range", "split", "merge", "group"])
        change = None
        try:
            with changes.recording(self.story.root, self.story.nid, who="user") as change, self.story.session() as s:
                if op == "add":
                    self.add(s, stage, r.choice([None, *inside]))
                elif op in ("cut", "swap"):
                    j = min(j, i + 2)
                    spot = route.cut(s, ids[i], ids[j])
                    for _ in range(r.randrange(1, 4) if op == "swap" else 0):
                        self.add(s, spot["stage_id"], spot["before_id"])
                elif op == "range":
                    route.set_range(s, stage, ids[i], ids[j])
                elif op == "group":
                    route.group(s, ids[i], ids[j])
                else:
                    getattr(route, op)(s, ids[i] if op == "split" else stage)
        except InvalidInput:
            return
        self.done.append(change.id)
        if op in ("cut", "swap"):
            self.gaps[change.id] = (ids[i : j + 1], self.clock)

    def add(self, s, stage, before) -> None:
        self.clock += 1
        new = route.add_step(s, stage, {"event": "新"}, "user", before_id=before)
        steps = route.read(s, self.story.card).steps
        at = next(i for i, x in enumerate(steps) if x["id"] == new)
        # 插在一个阶段的最前面，是跟着那条分界走的；拿掉的那一段要是跨过这条分界，撤回来自然一半在它前、一半在它后
        if at and steps[at - 1]["stage_id"] == steps[at]["stage_id"]:
            self.born[new] = (self.clock, steps[at - 1]["id"])

    def undo(self) -> None:
        change = self.random.choice(self.done)
        try:
            out = changes.undo(self.story.root, self.story.nid, change, confirm=True)
        except (InvalidInput, NotFound):
            return
        self.done.remove(change)
        self.undone.append(change)
        block, since = self.gaps.get(change, ([], 0))
        ids = self.story.ids()
        if out["done"] and all(x in ids for x in block) and block:
            within = ids[ids.index(block[0]) : ids.index(block[-1]) + 1]
            for clock, previous in (self.born[x] for x in within if x in self.born):
                assert clock <= since or (previous, block[0]) not in self.before, "新旧两段穿插了"

    def redo(self) -> None:
        change = self.random.choice(self.undone)
        try:
            changes.redo(self.story.root, self.story.nid, change, confirm=True)
        except InvalidInput:  # 要先恢复前面那次
            return
        self.undone.remove(change)
        self.done.append(change)
        if change in self.gaps:
            self.gaps[change] = (self.gaps[change][0], self.clock)


@pytest.mark.parametrize("seed", range(4))
def test_no_order_of_undoing_ever_moves_the_steps_that_remain(story, seed):
    shuffle = _Shuffle(story, seed)
    for _ in range(30):
        if not shuffle.look():
            break
        act = shuffle.random.choice(["write", "write", "write", "undo", "redo"])
        if act == "write" or not (shuffle.done if act == "undo" else shuffle.undone):
            shuffle.write()
        else:
            getattr(shuffle, act)()
        found = story.read()
        assert all(x["stage_id"] in {y["id"] for y in found.stages} for x in found.steps)
        found.affected()


def test_a_long_run_put_into_a_gap_stays_in_one_piece_when_the_old_steps_return(story):
    stage = story.stage(steps=8)
    ids = story.ids()
    change = _recorded(story, route.cut, ids[1], ids[5])
    with story.session() as s:
        new = [route.add_step(s, stage, {"event": str(n)}, "ai", before_id=ids[6]) for n in range(60)]
    assert _undo(story, change) == DONE
    assert story.ids() == [ids[0], *new, *ids[1:]]


def test_steps_put_one_by_one_in_front_return_behind_the_newer_ones(story):
    """拿掉的两步都是紧跟着第一步插的，后插的在前；空位里再插的更新，排在它们前面。"""
    stage = story.stage(steps=2)
    a, z = story.ids()
    second = story.step(stage, before=z)
    first = story.step(stage, before=second)
    change = _recorded(story, route.cut, first, second)
    new = story.step(stage, before=z)
    assert _undo(story, change) == DONE
    assert story.ids() == [a, new, first, second, z]


def test_a_border_moves_together_with_the_empty_stages_in_front_of_it(story):
    story.stage("一", 3), story.stage("还没推", premise="过江")
    two = story.stage("二", 2)
    ids = story.ids()
    story.do(route.set_range, two, ids[2], ids[4])
    assert story.layout() == [("一", [1, 2]), ("还没推", []), ("二", [3, 4, 5])]
    story.do(route.set_range, two, ids[4], ids[4])
    assert story.layout() == [("一", [1, 2, 3, 4]), ("还没推", []), ("二", [5])]


# ---- 受影响的标记怎么来、怎么没 ----


def test_filling_in_the_register_later_does_not_wipe_a_doubt(story):
    ids = _knife_road(story)
    knife = route.hold_ref(story.hero, "资源", "猎刀")
    story.do(route.choose, ids[1], "不买刀", "user")
    doubt = ["岑野的「猎刀」没有了"]
    assert story.read().affected()[ids[3]] == doubt

    story.do(route.edit_step, ids[3], {"result": "作者改了个说法"}, "user")
    story.do(route.register, ids[3], [], [knife])
    assert story.read().affected()[ids[3]] == doubt
    story.do(route.register, ids[3], [])  # 这次没写要用刀，也不算过去了
    assert story.read().affected()[ids[3]] == doubt
    story.do(route.settle, [ids[3]])
    assert ids[3] not in story.read().affected()


def test_saying_it_is_fine_still_holds_after_the_deduction_is_undone(story):
    ids = _knife_road(story)
    before = story.read().steps
    with changes.recording(story.root, story.nid, who="ai") as change:
        story.do(route.edit_step, ids[1], {"result": "空手回来"}, "ai")
        story.do(route.register, ids[1], [story.gain("银币", delta=-20)])
    assert set(story.read().affected()) == {ids[2], ids[3], ids[4]}
    story.do(route.settle, list(story.read().affected()))
    assert story.read().affected() == {}
    assert _undo(story, change) == DONE
    assert [x["changes"] for x in story.read().steps] == [x["changes"] for x in before]
    assert story.read().affected() == {}


def test_money_is_only_doubted_when_it_runs_short(story):
    stage = story.stage()
    first = story.step(stage, changes=[story.gain("银币", delta=20)])
    spend = story.step(stage, changes=[story.gain("银币", delta=-10)])
    rich = story.step(stage, uses=[story.coins])

    story.do(route.register, first, [story.gain("银币", delta=25)])
    assert story.read().affected() == {rich: ["岑野的「银币」从 40 变成 45"]}  # 明写在用到的里面才比数目
    story.do(route.register, first, [story.gain("银币", delta=-25)])
    assert story.read().affected()[spend] == ["岑野的「银币」不够：要 10，只有 5"]
    story.do(route.settle, [spend])
    story.do(route.register, first, [])  # 又够了
    assert spend not in story.read().affected()

    broke = story.step(stage, changes=[story.gain("银币", delta=-90)])  # 写的时候就不够
    story.do(route.register, first, [story.gain("银币", delta=100)])
    assert broke not in story.read().affected()


def test_choosing_again_answers_the_doubt_about_the_step_before(story):
    story.stage(steps=2)
    a, b = story.ids()
    story.do(route.edit_step, a, {"result": "没成"}, "user")
    assert list(story.read().affected()) == [b]
    story.do(route.choose, b, "另想办法", "user")
    assert story.read().affected() == {}


def test_fixing_a_typo_doubts_nothing(full):
    a, b, c = full.ids[:3]
    full.do(route.edit_step, a, {"result": "S1，成了！"}, "user")
    full.do(route.edit_step, b, {"result": "S2城了"}, "user", wording_only=True)
    found = full.read()
    assert found.affected() == {} and all(x["registered"] for x in found.steps[:3])
    assert not any(x["out_of_date"] for x in found.chapters)
    full.do(route.edit_step, b, {"result": "没成"}, "user")
    assert list(full.read().affected()) == [c]
    full.do(route.edit_step, b, {"result": "没成。"}, "user", wording_only=True)  # 已经有的标记不会被改错字带掉
    assert list(full.read().affected()) == [c]


def test_learning_or_getting_something_twice_is_pointed_out(story):
    stage = story.stage(steps=1)
    secret = {"who": story.hero, "column": "知道", "name": "周砚是内鬼"}
    step = story.step(stage, changes=[secret, story.gain("猎刀")])
    assert [x["name"] for x in story.read().step(step)["uses"]] == ["岑野"]
    story.do(route.register, story.ids()[0], [secret, story.gain("猎刀")])
    assert story.read().affected()[step] == ["岑野知道的「周砚是内鬼」前面已经有了", "岑野的「猎刀」前面已经有了"]


def test_a_use_must_name_something_really_in_hand(story):
    stage = story.stage(steps=1)
    for bad in ("hold:银币", route.hold_ref(story.hero, "资源", "猎刀"), "seed:" + "a" * 12):
        with pytest.raises(InvalidInput) as refused:
            story.step(stage, uses=[bad])
        assert not bad.startswith("hold:") or story.coins in str(refused.value)
    assert len(story.ids()) == 1


def _rename(story, old, new):
    items = [x for p in story.do(setting_view.read, setting_view.AUTHOR, timeline.LATEST).people for x in p["items"]]
    item = next(x["id"] for x in items if x["name"] == old)
    return _recorded(story, characters.edit_item, item, {"name": new})


def test_a_name_the_route_already_uses_for_something_else_is_refused(story):
    stage = story.stage()
    story.step(stage, changes=[story.gain("金币", delta=5)])
    story.step(stage, changes=[story.gain("银币", delta=-5), story.gain("金币", delta=-1)])
    before = everything(story.root, story.nid)
    with pytest.raises(InvalidInput, match="已经有一样叫「金币」的资源"):
        _rename(story, "银币", "金币")
    assert everything(story.root, story.nid) == before


def test_steps_that_come_back_use_the_name_of_today(story):
    stage = story.stage()
    first = story.step(stage, changes=[story.gain("银币", delta=-5)])
    story.step(stage)
    gone = _recorded(story, route.cut, first, first)
    renamed = _rename(story, "银币", "银元")
    assert _undo(story, gone) == DONE
    assert story.read().affected() == {} and [x["amount"] for x in story.read().holdings(2)] == [25]

    story.step(stage, changes=[story.gain("银元", delta=-5)])  # 改名以后才写的，撤掉改名也跟着回去
    assert _undo(story, renamed)["done"]
    assert [(x["name"], x["amount"]) for x in story.read().holdings(3)] == [("银币", 20)]


def test_renaming_a_thing_in_the_settings_renames_it_on_the_route(story):
    _knife_road(story)
    story.do(issues.add, "money", "钱不对", step_id=story.ids()[1], about=[story.coins])
    before = everything(story.root, story.nid)
    change = _rename(story, "银币", "银元")
    assert story.do(issues.unsolved)[0]["about"] == [route.hold_ref(story.hero, "资源", "银元")]
    found = story.read()
    assert found.affected() == {} and [x["amount"] for x in found.holdings(6) if x["name"] == "银元"] == [5]
    assert "银币" not in str(found.steps)
    assert _undo(story, change) == DONE and everything(story.root, story.nid) == before


# ---- 换选择、谁改的 ----


def test_taking_the_other_road_keeps_the_old_one_and_clears_what_followed(story):
    stage = story.stage()
    with story.session() as s:
        cells = {"event": "桥断了", "choice": "游过去", "choice_by": "ai", "choice_why": "赶时间", "done": True}
        options = [{"text": "绕路", "effect": "多花两天", "why": "稳妥"}, {"text": "等船"}]
        step = route.add_step(
            s, stage, {**cells, "result": "上了岸", "options": options}, "ai", changes=[story.gain("猎刀")]
        )

    story.do(route.choose, step, "绕路", "user")

    now = story.read().steps[0]
    assert (now["choice"], now["choice_by"], now["choice_why"]) == ("绕路", "user", "稳妥")
    assert (now["done"], now["result"], now["changes"], now["registered"]) == (None, "", [], False)
    assert [(x["text"], x["effect"], x["why"]) for x in now["options"]] == [
        ("等船", "", ""),
        ("游过去", "上了岸", "赶时间"),
    ]

    story.do(route.choose, step, "砍树搭桥", "user", why="有斧头")
    assert [x["text"] for x in story.read().steps[0]["options"]] == ["等船", "游过去", "绕路"]
    assert story.do(route.edit_step, step, {"choice": "等船", "result": "搭好了"}, "ai") == ["result"]
    other = story.step(stage)
    story.do(route.edit_step, other, {"choice": "作者改的选择"}, "user")
    assert story.read().steps[1]["choice_by"] == "user"


def test_who_chose_is_remembered_and_ai_cannot_replace_the_authors_choice(story):
    stage = story.stage()
    step = story.do(route.add_step, stage, {"event": "桥断了", "choice": "游过去"}, "user")
    assert story.read().steps[0]["choice_by"] == "user"
    with pytest.raises(InvalidInput, match="作者定的"):
        story.do(route.choose, step, "绕路", "ai")
    story.do(route.choose, step, "绕路", "user")
    assert [(x["text"], x["by"]) for x in story.read().steps[0]["options"]] == [("游过去", "user")]


def test_ai_never_overwrites_what_the_author_wrote(story):
    stage = story.stage("旧名", intro="旧介绍")
    assert story.do(route.edit_stage, stage, {"name": "作者起的"}, "user") == ["name"]

    assert story.do(route.edit_stage, stage, {"name": "AI 起的", "intro": "AI 写的"}, "ai") == ["intro"]

    now = story.read().stages[0]
    assert (now["name"], now["intro"], now["unconfirmed"], now["touched"]) == (
        "作者起的",
        "AI 写的",
        ["intro"],
        ["name"],
    )
    story.do(route.edit_stage, stage, {"intro": "作者接着改的"}, "user")
    assert story.read().stages[0]["unconfirmed"] == []
    story.do(route.edit_stage, stage, {"lead_in": "AI 写的"}, "ai")
    story.do(route.confirm_stage, stage)
    assert story.read().stages[0]["unconfirmed"] == []


# ---- 阶段 ----


def test_moving_borders_splitting_merging_and_grouping_never_reorder_the_steps(story):
    one, two, three = story.stage("一", 3), story.stage("二", 3), story.stage("三", 2)
    ids = story.ids()

    story.do(route.set_range, two, ids[2], ids[4])
    assert story.layout() == [("一", [1, 2]), ("二", [3, 4, 5]), ("三", [6, 7, 8])]
    new = story.do(route.split, ids[7])
    assert story.layout() == [("一", [1, 2]), ("二", [3, 4, 5]), ("三", [6, 7]), ("", [8])]
    assert story.do(route.merge, new) == three
    assert story.do(route.merge, two) == one  # 并进去的步多，名字留它的
    assert story.layout() == [("二", [1, 2, 3, 4, 5]), ("三", [6, 7, 8])]
    story.do(route.group, ids[3], ids[6])
    assert story.layout() == [("二", [1, 2, 3]), ("", [4, 5, 6, 7]), ("三", [8])] or story.ids() == ids
    assert [n for _, n in story.layout()] == [[1, 2, 3], [4, 5, 6, 7], [8]]
    assert story.ids() == ids and story.read().affected() == {}
    assert all(x["describe_dirty"] for x in story.read().stages)


def test_a_border_cannot_swallow_a_neighbour_or_leave_steps_homeless(story):
    one, two = story.stage("一", 2), story.stage("二", 2)
    ids = story.ids()
    before = everything(story.root, story.nid)
    for act, args, why in (
        (route.set_range, (two, ids[0], ids[3]), "整个拿走"),
        (route.set_range, (one, ids[1], ids[1]), "没有相邻的阶段"),
        (route.set_range, (one, ids[2], ids[3]), "重合"),
        (route.split, (ids[2],), "第一步"),
        (route.merge, (one,), "前面没有阶段"),
        (route.delete_stage, (one,), "还有步"),
    ):
        with pytest.raises(InvalidInput, match=why):
            story.do(act, *args)
    assert everything(story.root, story.nid) == before


def test_merging_never_loses_what_the_author_wrote(story):
    one = story.stage("甲", 3, intro="AI 的介绍")
    story.do(route.edit_stage, one, {"est_chapters": 2}, "ai")
    cells = {"name": "作者名", "intro": "作者介绍", "lead_in": "桥断了", "premise": "作者梗概", "est_chapters": 3}
    two = story.do(route.add_stage, story.card, cells, "user")
    story.step(two)
    story.do(route.merge, two)
    now = story.read().stages[0]
    assert (now["name"], now["intro"], now["premise"]) == ("作者名", "桥断了\n作者介绍", "作者梗概")
    assert story.do(route.edit_stage, one, {"name": "x", "intro": "x", "premise": "x", "est_chapters": 9}, "ai") == []
    assert now["est_chapters"] == 5

    three = story.do(route.add_stage, story.card, {"name": "作者又一个"}, "user")
    story.do(route.merge, three)
    assert story.read().stages[0]["name"] == "作者名、作者又一个"


def test_a_premise_with_drafts_waits_for_them_before_merging(story):
    story.stage("甲", 1)
    wish = story.stage(premise="过江")
    draft = story.do(route.add_stage, story.card, {"name": "渡口"}, "ai", draft_of=wish)
    with pytest.raises(InvalidInput, match="草稿"):
        story.do(route.merge, wish)
    story.do(route.delete_stage, draft)
    story.do(route.merge, wish)


def test_merging_keeps_both_premises(story):
    one, two = story.stage("一", 1, premise="过江"), story.stage("二", premise="进城")
    assert story.do(route.merge, two) == one
    assert [x["premise"] for x in story.read().stages] == ["过江\n进城"]


def test_a_cut_leaves_an_emptied_stage_the_author_named(story):
    story.stage("一", 1), story.stage("二", 1), story.stage("三", 1)
    ids = story.ids()
    story.do(route.edit_stage, story.read().stages[1]["id"], {"name": "作者起的"}, "user")
    story.do(route.cut, ids[0], ids[2])
    assert story.layout() == [("一", []), ("作者起的", [])]


def test_a_stage_emptied_by_a_cut_goes_unless_it_holds_the_authors_premise(story):
    story.stage("一", 1), story.stage("二", 1), story.stage("三", 1, premise="作者写的"), story.stage("四", 1)
    ids = story.ids()
    story.do(route.cut, ids[0], ids[2])
    assert story.layout() == [("一", []), ("三", []), ("四", [1])]


# ---- 每一种写法都撤得回去 ----

_WRITES = {
    "加一步": lambda s, b: route.add_step(
        s, b.two, {"event": "新"}, "ai", changes=[b.gain("船票")], before_id=b.ids[4]
    ),
    "改一步": lambda s, b: route.edit_step(s, b.ids[1], {"result": "没成", "done": False}, "user"),
    "换选择": lambda s, b: route.choose(s, b.ids[1], "别的路", "user"),
    "重新登记": lambda s, b: route.register(s, b.ids[1], [b.gain("船票")], [b.coins]),
    "对过了": lambda s, b: (route.edit_step(s, b.ids[1], {"result": "x"}, "ai"), route.settle(s, b.ids)),
    "拿掉一段": lambda s, b: route.cut(s, b.ids[1], b.ids[3]),
    "加阶段": lambda s, b: route.add_stage(s, b.card, {"premise": "以后"}, "user"),
    "改阶段": lambda s, b: route.edit_stage(s, b.two, {"name": "改名", "intro": "介绍"}, "ai"),
    "认了": lambda s, b: (route.edit_stage(s, b.one, {"name": "改"}, "ai"), route.confirm_stage(s, b.one)),
    "删阶段": lambda s, b: route.delete_stage(s, b.blank),
    "调分界": lambda s, b: route.set_range(s, b.two, b.ids[2], b.ids[5]),
    "拆分": lambda s, b: route.split(s, b.ids[1]),
    "合并": lambda s, b: route.merge(s, b.two),
    "归为一张": lambda s, b: route.group(s, b.ids[1], b.ids[4]),
    "步和章": lambda s, b: route.set_chapters(s, b.card, {b.chapters[0]: b.ids[:3], b.chapters[1]: b.ids[3:]}),
}


@pytest.fixture
def full(story):
    story.one, story.two = story.stage("一", 3), story.stage("二", 3)
    story.blank = story.stage(premise="还没推")
    story.ids = story.ids()
    story.chapters = [builders.chapter(story.root, story.nid, story.card) for _ in range(2)]
    story.do(route.set_chapters, story.card, {story.chapters[0]: story.ids[:2], story.chapters[1]: story.ids[2:3]})
    return story


@pytest.mark.parametrize("write", _WRITES.values(), ids=_WRITES.keys())
def test_every_write_is_undone_redone_and_rewound_exactly(full, write):
    before = everything(full.root, full.nid)
    with changes.recording(full.root, full.nid, who="user") as change, full.session() as s:
        write(s, full)
    after = everything(full.root, full.nid)
    assert after != before

    assert changes.undo(full.root, full.nid, change.id) == DONE
    assert everything(full.root, full.nid) == before
    assert changes.redo(full.root, full.nid, change.id) == DONE
    assert everything(full.root, full.nid) == after
    changes.undo(full.root, full.nid, change.id)

    with turns.during("s1", "t1"), full.session() as s:
        write(s, full)
    assert turns.rewind(full.root, full.nid, ["t1"]) == []
    assert everything(full.root, full.nid) == before


def test_undoing_keeps_what_the_author_changed_afterwards_and_the_order(story):
    """换掉 2～3 步以后，作者在新的一段里又插了一步、改了后面一步：撤掉那次替换，这两处都留着，先后不乱。"""
    stage = story.stage(steps=5)
    ids = story.ids()
    with changes.recording(story.root, story.nid, who="ai", kind=changes.DEDUCE) as change:
        spot = story.do(route.cut, ids[1], ids[2])
        new = story.step(stage, "新", before=spot["before_id"])
    mine = story.do(route.add_step, stage, {"event": "作者插的"}, "user", before_id=new)
    story.do(route.edit_step, ids[4], {"result": "作者改的"}, "user")

    assert changes.undo(story.root, story.nid, change.id) == DONE

    now = story.ids()
    assert [x for x in now if x != mine] == ids and now.index(ids[0]) < now.index(mine) < now.index(ids[3])
    assert story.read().steps[-1]["result"] == "作者改的"


def test_undoing_asks_before_covering_a_later_edit_of_the_same_cell(story):
    story.stage(steps=2)
    step = story.ids()[0]
    with changes.recording(story.root, story.nid, who="ai", target=f"step:{step}") as change:
        story.do(route.edit_step, step, {"result": "AI 写的"}, "ai")
    story.do(route.edit_step, step, {"result": "作者改的"}, "user")

    asked = changes.undo(story.root, story.nid, change.id)

    assert not asked["done"] and [(x["label"], x["name"], x["column"]) for x in asked["lost"]] == [
        ("剧情路线图的一步", "S1出事", "result")
    ]
    assert story.read().steps[0]["result"] == "作者改的"


def test_marks_the_program_keeps_for_itself_neither_block_an_undo_nor_ask_the_author(full):
    """撤掉推出来的一步：后来审过它（settle）、章重写过（out_of_date 清掉）都不算作者改过。"""
    with changes.recording(full.root, full.nid, who="ai") as change:
        new = full.step(full.one, before=full.ids[0], uses=[full.coins])
        full.do(route.edit_step, full.ids[0], {"result": "跟着改"}, "ai")
        made = builders.planned_chapter(full.root, full.nid, full.card)
    with full.session() as s:
        s.get(route.Chapter, full.chapters[0]).out_of_date = False
        s.scalar(route.select(route.StepUse).where(route.StepUse.step_id == new)).seen = ["别的"]
        s.get(route.Step, new).follows = ["别的"]
        s.get(route.Chapter, made).out_of_date = True

    assert changes.undo(full.root, full.nid, change.id) == DONE
    assert full.read().steps[0]["id"] == full.ids[0] and full.read().steps[0]["result"] == "S1成了"


# ---- 步和章 ----


def test_one_chapter_over_steps_and_one_step_over_chapters_but_never_backwards(story):
    one, two = story.stage("一", 2), story.stage("二", 2)
    a, b, c, d = story.ids()
    ch = [builders.planned_chapter(story.root, story.nid, story.card) for _ in range(4)]

    story.do(route.set_chapters, story.card, {ch[0]: [a, b], ch[1]: [c], ch[2]: [c, d]})

    found = story.read()
    assert [x["chapter_ids"] for x in found.steps] == [[ch[0]], [ch[0]], [ch[1], ch[2]], [ch[2]]]
    assert [(x["stage_id"], x["no"], x["step_ids"]) for x in found.chapters] == [
        (one, 1, [a, b]),
        (two, 2, [c]),
        (two, 3, [c, d]),
        (two, 4, []),  # 没有步的章跟着前一章
    ]
    before = everything(story.root, story.nid)
    with pytest.raises(InvalidInput, match="前面的步"):
        story.do(route.set_chapters, story.card, {ch[3]: [b]})
    with pytest.raises(NotFound):
        story.do(route.set_chapters, story.card, {ch[3]: ["a" * 12]})
    assert everything(story.root, story.nid) == before


def test_chapters_written_ahead_have_no_number_until_the_gap_is_filled(story):
    story.stage("一", 1), story.stage("二", 1)
    first, second = story.ids()
    ahead = builders.planned_chapter(story.root, story.nid, story.card)
    story.do(route.set_chapters, story.card, {ahead: [second]})
    assert [x["no"] for x in story.read().chapters] == [0]
    later = builders.planned_chapter(story.root, story.nid, story.card)
    story.do(route.set_chapters, story.card, {ahead: [first], later: [second]})
    assert [x["no"] for x in story.read().chapters] == [1, 2]


@pytest.mark.parametrize(
    "act",
    [
        lambda s, b: route.edit_step(s, b.ids[2], {"result": "没成"}, "user"),
        lambda s, b: route.choose(s, b.ids[2], "别的", "user"),
        lambda s, b: route.cut(s, b.ids[2], b.ids[3]),
    ],
    ids=["edit", "choose", "cut"],
)
def test_changing_a_step_marks_only_its_own_chapters(full, act):
    full.do(route.edit_step, full.ids[2], {"line_id": None, "choice_why": "换个说法"}, "user")
    assert [x["out_of_date"] for x in full.read().chapters] == [False, False]
    full.do(act, full)
    assert [x["out_of_date"] for x in full.read().chapters] == [False, True]


def test_a_step_put_inside_a_chapter_belongs_to_it(full):
    new = full.step(full.one, before=full.ids[1])
    border = full.step(full.one, before=full.ids[2])  # 两章之间的，不知道算哪一章
    chapters = full.read().chapters
    assert (chapters[0]["step_ids"], chapters[0]["out_of_date"]) == ([full.ids[0], new, full.ids[1]], True)
    assert not full.read().step(border)["chapter_ids"] and not chapters[1]["out_of_date"]


def test_written_chapters_keep_their_book_number_across_a_gap(story):
    story.stage("一", 1), story.stage("二", 1), story.stage("三", 1)
    ids = story.ids()
    ch = [builders.chapter(story.root, story.nid, story.card) for _ in range(3)]
    story.do(route.set_chapters, story.card, {c: [x] for c, x in zip(ch, ids)})
    story.do(route.cut, ids[1], ids[1])
    assert [x["no"] for x in story.read().chapters] == [1, 2, 3]


# ---- 推出来的新设定 ----


def _emerged(story, step_id, name="灰河镇", **cells) -> str:
    return "entry:" + story.do(entries.create, kinds.PLACE, name, from_step=step_id, pending=True, source="ai", **cells)


def test_what_a_step_brought_up_stays_hidden_from_writing_until_accepted(story):
    stage = story.stage(steps=1)
    step = story.ids()[0]
    town = _emerged(story, step, hinders=True)
    story.do(route.register, step, [], [town])
    chapter = builders.planned_chapter(story.root, story.nid, story.card)

    def seen(who):
        view = story.do(setting_view.read, who, timeline.before_chapter(chapter))
        return town in [x["ref"] for x in view.roster()]

    assert (seen(setting_view.WRITE), seen(setting_view.PLAN)) == (False, True)
    assert story.read().steps[0]["new"] == [{"ref": town, "name": "灰河镇", "pending": True, "hinders": True}]
    story.do(setting_edit.accept, town.removeprefix("entry:"))
    assert seen(setting_view.WRITE) and not story.read().steps[0]["uses"][0]["pending"]
    assert story.step(stage)


def test_new_settings_go_with_their_step_unless_a_later_step_still_uses_them(story):
    stage = story.stage(steps=3)
    a, b, c = story.ids()
    lonely, wanted = _emerged(story, a, "没人用的"), _emerged(story, a, "后面要用的")
    story.do(route.register, a, [], [lonely, wanted])
    story.do(route.register, c, [], [wanted])

    story.do(route.cut, a, a)

    names = [
        x["name"] for x in story.do(setting_view.read, setting_view.PLAN, timeline.before_card(story.card)).entries
    ]
    assert names == ["后面要用的"]
    assert story.read().affected()[c] == ["「后面要用的」没有了"]
    again = story.step(stage, before=b, uses=[wanted])  # 新的一步又把它带了出来
    assert [x["ref"] for x in story.read().steps[0]["new"]] == [wanted] and c not in story.read().affected()
    assert again and lonely


def test_taking_another_road_drops_who_was_met_on_the_old_one(story):
    story.stage(steps=3)
    a, b, c = story.ids()
    lonely, wanted = _emerged(story, a, "没人用的"), _emerged(story, a, "后面要用的")
    story.do(route.register, a, [], [lonely, wanted])
    story.do(route.register, c, [], [wanted])
    story.do(route.choose, a, "别的路", "user")
    assert [x["name"] for x in story.read().steps[0]["new"]] == ["后面要用的"]
    assert story.read().affected() == {b: ["前一步（第 1 步）和写它时不一样了"], c: ["「后面要用的」没有了"]}
    story.do(route.register, b, [], [wanted])  # 换到第 2 步遇见他
    assert list(story.read().affected()) == [b] and story.read().steps[1]["new"]


def _names(story) -> set[str]:
    view = story.do(setting_view.read, setting_view.AUTHOR, timeline.LATEST)
    return {x["name"] for x in [*view.entries, *view.people]}


def test_a_new_setting_goes_when_the_last_step_that_used_it_goes(story):
    story.stage(steps=3)
    a, b, c = story.ids()
    town = _emerged(story, a)
    story.do(route.register, a, [], [town])
    story.do(route.register, c, [], [town])
    story.do(route.cut, a, a)
    assert "灰河镇" in _names(story)
    change = _recorded(story, route.cut, c, c)
    assert "灰河镇" not in _names(story)
    assert _undo(story, change) == DONE and "灰河镇" in _names(story)

    inn = _emerged(story, b, "客栈")
    story.do(route.register, b, [], [inn])
    assert story.do(route.register, b, [], []) == [{"ref": inn, "name": "客栈"}]  # 重新登记，不再提它
    assert "客栈" not in _names(story)

    kept = _emerged(story, b, "驿站")
    story.do(route.register, b, [], [kept])
    story.do(setting_edit.accept, kept.partition(":")[2])
    assert [x["name"] for x in story.read().step(b)["new"]] == ["驿站"]
    story.do(route.register, b, [], [])  # 作者点过头的留在设定里，只是不再算这一步带出来的
    assert "驿站" in _names(story) and story.read().step(b)["new"] == []


@pytest.mark.parametrize("touch", ["item", "relation", "link", "change"])
def test_what_the_author_built_on_is_kept_and_counts_as_accepted(story, touch):
    story.stage(steps=1)
    [step] = story.ids()
    who = story.do(characters.create, "阿宁", from_step=step, pending=True, source="ai")
    lonely = story.do(characters.create, "路人", from_step=step, pending=True, source="ai")
    story.do(route.register, step, [], [f"person:{who}", f"person:{lonely}"])
    hero = story.hero.partition(":")[2]
    if touch == "item":
        story.do(characters.add_item, who, "能力", "会水", sc.OPENING)
    elif touch == "relation":
        story.do(characters.add_relation, hero, who, "青梅竹马", sc.OPENING)
    elif touch == "link":
        builders.entry(story.root, story.nid, kinds.PLACE, "渡口", links=[f"person:{who}"])
    else:
        chapter = builders.chapter(story.root, story.nid, story.card)
        story.do(sc.add, f"person:{who}", "intro", chapter, value="船家的女儿")
    lonely_ref = f"person:{lonely}"
    story.do(
        entries.create, kinds.PLACE, "AI 又想的", pending=True, source="ai", links=[lonely_ref]
    )  # 没点头的指着不算
    before = everything(story.root, story.nid)

    change = _recorded(story, route.cut, step, step)

    view = story.do(setting_view.read, setting_view.AUTHOR, timeline.LATEST)
    assert [(x["name"], x.get("pending", False)) for x in view.people] == [("岑野", False), ("阿宁", False)]
    assert _undo(story, change) == DONE and everything(story.root, story.nid) == before


def test_rejecting_a_new_setting_says_which_steps_lean_on_it_even_in_later_cards(story):
    story.stage(steps=2)
    a, b = story.ids()
    town = _emerged(story, a)
    story.do(route.register, a, [], [town])
    story.do(route.register, b, [], [town])
    first, story.card = story.card, builders.card(story.root, story.nid)
    later = story.step(story.stage(), uses=[town])
    assert story.read().affected() == {}

    story.do(setting_edit.reject, town.removeprefix("entry:"))

    assert story.read().affected() == {later: ["「灰河镇」没有了"]}
    story.card = first
    assert story.read().affected() == {a: ["「灰河镇」没有了"], b: ["「灰河镇」没有了"]}


def test_an_item_nobody_accepted_is_not_in_hand_at_the_start(story):
    hero = story.hero.partition(":")[2]
    story.do(characters.add_item, hero, "能力", "过目不忘", sc.OPENING, pending=True)
    assert [x["name"] for x in story.read().holdings(0)] == ["银币"]


def test_what_led_into_a_stage_forgets_the_step_once_it_is_gone(story):
    story.stage(steps=2)
    a, b = story.ids()
    stage = story.do(route.add_stage, story.card, {"lead_in": "桥断了", "lead_in_step_id": a}, "ai")
    assert story.read().stages[1]["lead_in_step_id"] == a
    story.do(route.cut, a, a)
    assert [(x["lead_in"], x["lead_in_step_id"]) for x in story.read().stages if x["id"] == stage] == [
        ("桥断了", "")
    ] and b


def test_what_an_unregistered_step_brought_up_waits_for_its_own_register(story):
    story.stage(steps=2)
    a, b = story.ids()
    story.do(route.edit_step, a, {"result": "还在推"}, "ai")
    _emerged(story, a)
    story.do(route.register, b, [])
    assert "灰河镇" in _names(story)


def test_which_settings_a_chapter_needs_and_which_it_must_not_mention(story):
    friend = builders.character(story.root, story.nid, "周砚")
    named = builders.entry(story.root, story.nid, kinds.PLACE, "老码头")
    stage = story.stage(steps=1)
    story.step(stage, changes=[{"who": friend, "column": "状态", "name": "受伤", "value": "腿断了"}])
    a, b = story.ids()
    town = _emerged(story, b)
    story.do(route.register, b, [{"who": friend, "column": "状态", "name": "受伤", "value": "腿断了"}], [town])
    refused = _emerged(story, b, "黑风寨")
    story.do(setting_edit.reject, refused.partition(":")[2])
    ch = [builders.planned_chapter(story.root, story.nid, story.card) for _ in range(2)]
    story.do(route.set_chapters, story.card, {ch[0]: [a], ch[1]: [b]})
    with story.session() as s:
        s.get(route.Chapter, ch[0]).story = "他走到老码头等船，不去黑风寨。"

    found = story.read()

    assert (found.needs(ch[0]), found.withheld(ch[0])) == ([named], [town])
    assert (set(found.needs(ch[1])), found.withheld(ch[1])) == ({town, friend}, [])

    with story.session() as s:
        s.get(route.Chapter, ch[0]).story = "他走到老码头，等船去灰河镇。"  # 章纲写了名字，就是这一章该露面
    found = story.read()
    assert (set(found.needs(ch[0])), found.withheld(ch[0])) == ({named, town}, [])


def test_what_a_later_card_brings_up_must_not_be_mentioned_before_it(story):
    first = story.card
    story.stage(steps=1)
    [a] = story.ids()
    chapter = builders.planned_chapter(story.root, story.nid, first)
    story.do(route.set_chapters, first, {chapter: [a]})
    later = builders.card(story.root, story.nid)
    [step] = builders.steps(story.root, story.nid, later, "二")
    town = _emerged(story, step)
    following = builders.planned_chapter(story.root, story.nid, later)
    with story.session() as s:
        assert route.read(s, first).withheld(chapter) == [town]
        route.set_chapters(s, later, {following: [step]})
        assert route.read(s, later).withheld(following) == []


@pytest.mark.parametrize(
    "bad",
    [
        {"who": "", "column": "资源", "name": "刀", "status": "持有"},
        {"who": "person:" + "a" * 12, "column": "资源", "name": "刀", "status": "持有"},
        {"who": "读者", "column": "心情", "name": "刀"},
        {"who": "读者", "column": "资源", "name": "", "status": "持有"},
        {"who": "读者", "column": "状态", "name": "伤", "delta": 3},
        {"who": "读者", "column": "知道", "name": "真相", "value": "x"},
        {"who": "读者", "column": "关系", "value": "恨他"},
    ],
)
def test_a_change_that_does_not_say_who_or_what_is_refused_whole(story, bad):
    stage = story.stage()
    with pytest.raises((InvalidInput, NotFound)):
        story.step(stage, changes=[story.gain("猎刀"), bad])
    assert story.read().steps == []


# ---- 删卡 ----


def test_deleting_the_card_takes_the_whole_route_and_comes_back_whole(full):
    town = _emerged(full, full.ids[1])
    before = everything(full.root, full.nid)
    with changes.recording(full.root, full.nid, who="user") as change:
        shelf.delete_card(full.root, full.nid, full.card)

    rows, _ = everything(full.root, full.nid)
    assert not any(rows[t] for t in ("stages", "steps", "step_changes", "step_uses", "step_chapters", "entries")), town

    assert changes.undo(full.root, full.nid, change.id) == DONE
    assert everything(full.root, full.nid) == before
