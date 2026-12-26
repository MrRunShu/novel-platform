"""故事线和伏笔：线上的点就是步；作者归线、合并、完结、用候选；一步碰上别的线；伏笔手加手改手收。"""

import builders
import pytest

from novel_platform.errors import InvalidInput
from novel_platform.storage import changes, chapterstore, lines, novels, refs, route, seeds, shelf
from novel_platform.storage.timeline import Timeline


class Book:
    """两张卡：前一张三步写成两章，后一张两步还没分章。"""

    def __init__(self, root) -> None:
        self.root, self.nid = root, builders.book(root)
        self.one = builders.card(root, self.nid, body="# 渡口")
        self.two = builders.card(root, self.nid, body="# 进城")
        self.steps = builders.steps(root, self.nid, self.one, "桥断了", "上了船", "刀被认出来")
        self.steps += builders.steps(root, self.nid, self.two, "进城门", "找客栈")
        self.chapters = [builders.chapter(root, self.nid, self.one) for _ in range(2)]
        spans = {self.chapters[0]: self.steps[:2], self.chapters[1]: self.steps[2:3]}
        self.do(route.set_chapters, self.one, spans)
        self.sword, self.father = (builders.line(root, self.nid, x) for x in ("刀的来历", "爹的下落"))

    def do(self, act, *args, **kw):
        return builders.do(self.root, self.nid, act, *args, **kw)

    def events(self, line_id) -> list[str]:
        return [x["event"] for x in lines.read_line(self.root, self.nid, line_id)["steps"]]

    def line(self, line_id) -> dict:
        return next(x for x in lines.list_lines(self.root, self.nid) if x["id"] == line_id)


@pytest.fixture
def b(tmp_path):
    return Book(tmp_path)


# ---- 线上的点就是步 ----


def test_a_step_put_on_a_line_is_a_point_of_it_in_story_order(b):
    b.do(route.assign_line, [b.steps[4], b.steps[0]], b.sword)
    with novels.session(b.root, b.nid) as s:
        mine = lines.points(s, Timeline(s))[b.sword]
        assert [(x.step.id, x.n, x.order, x.chapters) for x in mine] == [
            (b.steps[0], 1, 1, [1]),
            (b.steps[4], 2, 5, []),
        ]
    assert (b.line(b.sword)["last_chapter"], b.line(b.father)["last_chapter"]) == (1, 0)
    b.do(route.assign_line, [b.steps[0]], None)
    assert b.events(b.sword) == ["找客栈"]


def test_moving_a_card_moves_its_points(b):
    b.do(route.assign_line, b.steps, b.sword)
    shelf.move(b.root, b.nid, b.two, before_id=b.one)
    assert b.events(b.sword) == ["进城门", "找客栈", "桥断了", "上了船", "刀被认出来"]


def test_what_the_author_assigned_the_ai_does_not_change(b):
    b.do(route.assign_line, [b.steps[0]], b.sword)
    b.do(route.assign_line, [b.steps[1]], b.sword)
    b.do(route.assign_line, [b.steps[1]], None)  # 移出来也算他定的
    for step in b.steps[:2]:
        b.do(route.edit_step, step, {"line_id": b.father}, route.AI)
    assert b.events(b.father) == []
    assert b.events(b.sword) == ["桥断了"]


def test_a_line_not_seen_for_a_while_says_so_until_it_ends(b):
    b.do(route.assign_line, [b.steps[0]], b.sword)
    assert b.line(b.sword)["absent_chapters"] == 1
    assert b.line(b.father)["absent_chapters"] is None
    b.do(lines.end, b.sword, b.steps[0])
    assert (b.line(b.sword)["open"], b.line(b.sword)["absent_chapters"]) == (False, None)


# ---- 完结 ----


def test_a_line_ends_at_a_step_and_is_open_again_when_that_step_goes(b):
    b.do(route.assign_line, b.steps[:2], b.sword)
    with pytest.raises(InvalidInput, match="归这条线"):
        b.do(lines.end, b.sword, b.steps[4])
    b.do(lines.end, b.sword, b.steps[1])
    assert not b.line(b.sword)["open"]
    b.do(lines.reopen, b.sword)
    assert b.line(b.sword)["open"]
    b.do(lines.end, b.sword, b.steps[1])
    b.do(route.cut, b.steps[1], b.steps[1])
    assert b.line(b.sword)["open"]
    b.do(lines.end, b.sword, b.steps[0])
    b.do(route.assign_line, [b.steps[0]], b.father)
    assert b.line(b.sword)["open"]


# ---- 一步碰上别的线 ----


def test_a_step_can_meet_other_lines(b):
    b.do(route.assign_line, [b.steps[2]], b.sword)
    b.do(lines.relate, b.steps[2], b.father, "hit")
    b.do(lines.relate, b.steps[2], b.father, "join")  # 再说一次就是改
    step = b.do(route.read, b.one).step(b.steps[2])
    assert step["relations"] == [{"kind": "join", "line_id": b.father}]
    with pytest.raises(InvalidInput, match="本来就归"):
        b.do(lines.relate, b.steps[2], b.sword, "hit")
    b.do(route.assign_line, [b.steps[2]], b.father)  # 归了它，就不再是碰上它
    assert b.do(route.read, b.one).step(b.steps[2])["relations"] == []


# ---- 合并、删 ----


def test_merging_moves_steps_seeds_and_meetings_and_undo_brings_everything_back(b):
    b.do(route.assign_line, b.steps[:2], b.sword)
    b.do(route.assign_line, [b.steps[2]], b.father)
    b.do(lines.relate, b.steps[2], b.sword, "hit")  # 合并以后就是自己碰自己，要去掉
    b.do(lines.relate, b.steps[4], b.sword, "spawn")
    b.do(seeds.add, "刀柄上的字", b.chapters[0], b.sword)
    before = board(b), [x["line_id"] for x in b.do(route.read, b.one).steps], b.line(b.sword)
    with changes.recording(b.root, b.nid, who="user") as change:
        b.do(lines.merge, b.sword, b.father)
    assert [x["name"] for x in lines.list_lines(b.root, b.nid)] == ["爹的下落"]
    assert b.events(b.father) == ["桥断了", "上了船", "刀被认出来"]
    assert builders.all_seeds(b.root, b.nid)[0]["line_id"] == b.father
    assert b.do(route.read, b.one).step(b.steps[2])["relations"] == []
    assert b.do(route.read, b.two).step(b.steps[4])["relations"] == [{"kind": "spawn", "line_id": b.father}]
    assert changes.undo(b.root, b.nid, change.id)["done"]
    assert before == (board(b), [x["line_id"] for x in b.do(route.read, b.one).steps], b.line(b.sword))
    assert b.do(route.read, b.one).step(b.steps[2])["relations"] == [{"kind": "hit", "line_id": b.sword}]
    with pytest.raises(InvalidInput, match="它自己"):
        b.do(lines.merge, b.father, b.father)


def test_deleting_a_line_keeps_its_steps_and_seeds(b):
    b.do(route.assign_line, b.steps[:2], b.sword)
    b.do(seeds.add, "刀柄上的字", b.chapters[0], b.sword)
    b.do(lines.remove, b.sword)
    assert [x["line_id"] for x in b.do(route.read, b.one).steps] == [None] * 3
    assert builders.all_seeds(b.root, b.nid)[0]["line_id"] is None


def test_names_are_unique_and_colours_are_never_handed_out_twice(b):
    with pytest.raises(InvalidInput, match="已经有一条"):
        builders.create_line(b.root, b.nid, "刀的来历")
    b.do(lines.remove, b.father)
    assert builders.create_line(b.root, b.nid, "新线")["serial"] == 3


# ---- 候选 ----


def test_a_candidate_is_used_once_and_remembers_where(b):
    made = builders.create_line(b.root, b.nid, "旧规矩的漏洞", state=lines.CANDIDATE)["id"]
    b.do(lines.use, made, f"card:{b.two}")
    assert (b.line(made)["state"], b.line(made)["used_in"]) == ("", f"card:{b.two}")
    with pytest.raises(InvalidInput, match="不是候选"):
        b.do(lines.use, made, f"card:{b.two}")


def test_a_line_read_by_reference_tells_its_steps(b):
    b.do(route.assign_line, [b.steps[0], b.steps[4]], b.sword)
    text = refs.read_ref(b.root, b.nid, f"line:{b.sword}")
    assert "第 1 章：桥断了；想办法；桥断了，过去了" in text
    assert "还没写成章：找客栈" in text


# ---- 伏笔 ----


def board(b) -> list[dict]:
    with novels.session(b.root, b.nid) as s:
        return seeds.board(s, Timeline(s))


def test_a_seed_without_a_line_is_planted_planned_closed_and_opened_again(b):
    seed = b.do(seeds.add, "刀柄上的字", b.chapters[0])
    [shown] = board(b)
    assert (shown["text"], shown["line_id"], shown["planted"]["no"]) == ("刀柄上的字", None, 1)
    todo = chapterstore.add_planned_chapter(b.root, b.nid, b.two, story="以后")["id"]
    b.do(seeds.close, seed, todo, "认出刀的人死了")
    assert (board(b)[0]["planned_close"], board(b)[0]["closed"]) == ({"chapter_id": todo, "no": 3}, None)
    assert [x["what"] for x in seeds.unclosed_seeds(b.root, b.nid)] == ["刀柄上的字"]
    b.do(seeds.close, seed, b.chapters[1], "船家认了出来")
    assert (board(b)[0]["closed"]["no"], board(b)[0]["closed_text"]) == (2, "船家认了出来")
    assert seeds.unclosed_seeds(b.root, b.nid) == []
    b.do(seeds.reopen, seed)
    assert (board(b)[0]["closed"], board(b)[0]["planned_close"]) == (None, None)


def test_a_seed_cannot_be_planted_in_a_chapter_that_is_not_written(b):
    todo = chapterstore.add_planned_chapter(b.root, b.nid, b.two, story="以后")["id"]
    with pytest.raises(InvalidInput, match="还没写"):
        b.do(seeds.add, "刀柄上的字", todo)
    assert builders.all_seeds(b.root, b.nid) == []


def test_a_seed_planned_on_steps_shows_up_once_written_and_plans_its_closing_chapter(b):
    b.do(seeds.set_on_step, b.steps[0], ["刀柄上的字"], [])
    seed = builders.all_seeds(b.root, b.nid)[0]["id"]
    b.do(seeds.set_on_step, b.steps[2], [], [seed])
    assert board(b) == []
    chapter = seeds.seeds_of_chapter(b.root, b.nid, b.chapters[0])
    assert [x["what"] for x in chapter["plant"]] == ["刀柄上的字"]
    assert [x["what"] for x in seeds.seeds_of_chapter(b.root, b.nid, b.chapters[1])["close"]] == ["刀柄上的字"]
    with novels.session(b.root, b.nid) as s:
        seeds.check_off(s, b.chapters[0], {"id": seed, "closes": False}, True)
    assert (board(b)[0]["planted"]["no"], board(b)[0]["planned_close"]["no"]) == (1, 2)


def test_a_seed_keeps_its_place_when_its_chapter_is_deleted_and_opens_when_the_closing_one_is(b):
    seed = b.do(seeds.add, "刀柄上的字", b.chapters[0])
    b.do(seeds.close, seed, b.chapters[1])
    chapterstore.delete_chapter(b.root, b.nid, b.one, b.chapters[1])
    assert board(b)[0]["closed"] is None
    chapterstore.delete_chapter(b.root, b.nid, b.one, b.chapters[0])
    assert board(b)[0]["planted"] == {"chapter_id": None, "no": 0}
