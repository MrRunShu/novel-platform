"""卷纲（storage/volumes.py）和查出来的问题（storage/issues.py）。"""

import builders
import pytest
from test_changes import book as everything

from novel_platform.errors import InvalidInput
from novel_platform.storage import changes, issues, lines, novels, route, shelf, volumes, volumestore

DONE = {"done": True, "lost": [], "kept": []}


@pytest.fixture
def nid(tmp_path):
    return builders.book(tmp_path)


@pytest.fixture
def vol(tmp_path, nid):
    return builders.volume(tmp_path, nid, "卷一")


def _do(root, nid, act, *args, **kw):
    with novels.session(root, nid) as s:
        return act(s, *args, **kw)


def _stale(root, nid, vol) -> list[str]:
    return [k for k, x in _do(root, nid, volumes.read, vol)["cells"].items() if x["stale"]]


# ---- 卷纲 ----


def test_all_cells_are_there_before_anything_is_written(tmp_path, nid, vol):
    found = _do(tmp_path, nid, volumes.read, vol)
    assert list(found["cells"]) == list(volumes.CELLS) and found["debts"] == []
    assert found["cells"]["ending"] == {"text": "", "by": "", "why": "", "stale": False}


def test_ai_skips_the_authors_cells_until_he_clears_them(tmp_path, nid, vol):
    _do(tmp_path, nid, volumes.write_cells, vol, {"premise": "新娘上了船"}, "user")
    given = {"premise": "AI 的", "ending": "船靠岸"}
    assert _do(tmp_path, nid, volumes.write_cells, vol, given, "ai", why={"ending": "照应开头"}) == ["ending"]
    cells = _do(tmp_path, nid, volumes.read, vol)["cells"]
    assert cells["premise"]["text"] == "新娘上了船" and cells["ending"]["why"] == "照应开头"
    _do(tmp_path, nid, volumes.write_cells, vol, {"ending": "作者改的"}, "user")
    _do(tmp_path, nid, volumes.write_cells, vol, {"ending": ""}, "user")  # 清空了就当没人写过
    assert _do(tmp_path, nid, volumes.read, vol)["cells"]["ending"]["by"] == ""
    assert _do(tmp_path, nid, volumes.write_cells, vol, given, "ai") == ["ending"]


def test_cells_built_on_a_changed_one_go_stale_down_to_the_authors_own(tmp_path, nid, vol):
    everything_ai = {k: "旧" for k in volumes.CELLS}
    _do(tmp_path, nid, volumes.write_cells, vol, everything_ai, "ai", shape="一路往上")
    _do(tmp_path, nid, volumes.set_debts, vol, [{"text": "船沉", "plan": "pay"}], "ai")
    assert _stale(tmp_path, nid, vol) == []

    _do(tmp_path, nid, volumes.write_cells, vol, {"shape": "先苦后甜"}, "user")
    assert _stale(tmp_path, nid, vol) == ["turn", "pressure"]
    assert _do(tmp_path, nid, volumes.read, vol)["shape"] == ""  # 作者重写了走势，种类要重新认

    _do(tmp_path, nid, volumes.write_cells, vol, {"turn": "新", "pressure": "新"}, "ai")
    _do(tmp_path, nid, volumes.write_cells, vol, {"ending": "新的结尾"}, "user")
    assert _stale(tmp_path, nid, vol) == ["question", "result", "choice"]  # 走势是作者写的，到它为止
    assert _do(tmp_path, nid, volumes.read, vol)["debts"][0]["stale"]

    _do(tmp_path, nid, volumes.write_cells, vol, {"ending": "旧"}, "user")  # 改回原样，都不旧了
    assert _stale(tmp_path, nid, vol) == [] and not _do(tmp_path, nid, volumes.read, vol)["debts"][0]["stale"]
    _do(tmp_path, nid, volumes.write_cells, vol, {"ending": "新的结尾"}, "user")

    _do(tmp_path, nid, volumes.write_cells, vol, {"result": "新", "question": "新", "choice": "新"}, "ai")
    assert _stale(tmp_path, nid, vol) == []
    _do(tmp_path, nid, volumes.write_cells, vol, {"ending": "新的结尾"}, "user")  # 一字没改
    assert _stale(tmp_path, nid, vol) == []


def test_a_debt_goes_stale_with_the_ending_it_was_built_on(tmp_path, nid, vol):
    _do(tmp_path, nid, volumes.write_cells, vol, {"premise": "新娘上了船"}, "user")
    _do(tmp_path, nid, volumes.write_cells, vol, {"ending": "船靠岸"}, "ai")
    _do(tmp_path, nid, volumes.set_debts, vol, [{"text": "船沉", "plan": "pay"}], "ai")
    _do(tmp_path, nid, volumes.write_cells, vol, {"premise": "新郎上了船"}, "user")
    assert _do(tmp_path, nid, volumes.read, vol)["debts"][0]["stale"]


@pytest.mark.parametrize(
    "texts, extra", [({"premise": " "}, {}), ({"nope": "x"}, {}), ({"shape": "x"}, {"shape": "乱"})]
)
def test_bad_cells_are_refused(tmp_path, nid, vol, texts, extra):
    with pytest.raises(InvalidInput):
        _do(tmp_path, nid, volumes.write_cells, vol, texts, "user", **extra)


def test_undoing_one_cell_leaves_the_authors_later_one(tmp_path, nid, vol):
    with changes.recording(tmp_path, nid, who="ai") as change:
        _do(tmp_path, nid, volumes.write_cells, vol, {"premise": "AI 的", "deep": "AI 的"}, "ai")
    _do(tmp_path, nid, volumes.write_cells, vol, {"premise": "作者的"}, "user")

    asked = changes.undo(tmp_path, nid, change.id)

    assert not asked["done"] and [x["label"] for x in asked["lost"]] == ["卷纲"]
    changes.undo(tmp_path, nid, change.id, confirm=True)
    assert _do(tmp_path, nid, volumes.read, vol)["cells"]["deep"]["text"] == ""


def test_debts_are_replaced_only_by_whoever_wrote_them_and_paid_ones_stay(tmp_path, nid, vol):
    card = builders.card(tmp_path, nid, vol)
    _do(tmp_path, nid, volumes.set_debts, vol, [{"text": "作者的", "plan": "keep"}], "user")
    _do(tmp_path, nid, volumes.set_debts, vol, [{"text": "一", "plan": "pay"}, {"text": "二", "plan": "pay"}], "ai")
    first = _do(tmp_path, nid, volumes.read, vol)["debts"][1]["id"]
    _do(tmp_path, nid, volumes.pay_debt, first, card)
    _do(tmp_path, nid, volumes.set_debts, vol, [{"text": "三", "plan": "pay"}], "ai")
    assert [x["text"] for x in _do(tmp_path, nid, volumes.read, vol)["debts"]] == ["作者的", "一", "三"]
    shelf.delete_card(tmp_path, nid, card)
    assert _do(tmp_path, nid, volumes.read, vol)["debts"][1]["paid_card_id"] is None


def test_deleting_a_volume_takes_its_outline_and_undo_brings_it_back(tmp_path, nid, vol):
    _do(tmp_path, nid, volumes.write_cells, vol, {"premise": "梗概"}, "user")
    _do(tmp_path, nid, volumes.set_debts, vol, [{"text": "船沉", "plan": "pay"}], "ai")
    before = everything(tmp_path, nid)
    with changes.recording(tmp_path, nid, who="user") as change:
        shelf.delete_volume(tmp_path, nid, vol)
    rows, _ = everything(tmp_path, nid)
    assert (rows["volume_cells"], rows["volume_debts"]) == ([], [])
    assert changes.undo(tmp_path, nid, change.id) == DONE and everything(tmp_path, nid) == before


def test_only_a_promoted_volume_can_be_demoted_and_it_says_what_the_author_loses(tmp_path, nid, vol):
    inside = builders.card(tmp_path, nid, vol)
    with pytest.raises(InvalidInput, match="不是从这张故事卡升格来的"):
        shelf.demote(tmp_path, nid, vol)
    assert not _do(tmp_path, nid, volumes.read, vol)["can_demote"]

    card = builders.card(tmp_path, nid)
    stage = _do(tmp_path, nid, route.add_stage, card, {"name": "一"}, "ai")
    made = shelf.promote(tmp_path, nid, card)
    assert _do(tmp_path, nid, volumes.read, made)["can_demote"]
    _do(tmp_path, nid, volumes.write_cells, made, {"premise": "AI 的", "pull": "AI 的"}, "ai")
    _do(tmp_path, nid, volumes.write_cells, made, {"ending": "作者的"}, "user")
    _do(tmp_path, nid, volumes.set_debts, made, [{"text": "报仇", "plan": "pay"}], "user")
    volumestore.set_volume_name(tmp_path, nid, made, "过江")
    with pytest.raises(InvalidInput, match="这一卷的卷名、完结条件、读者盼着的事，"):
        shelf.demote(tmp_path, nid, made)
    assert shelf.demote(tmp_path, nid, made, confirm=True) == card
    assert [x["id"] for x in _do(tmp_path, nid, route.read, card).stages] == [stage] and inside


# ---- 问题 ----


@pytest.fixture
def step(tmp_path, nid):
    card = builders.card(tmp_path, nid)
    with novels.session(tmp_path, nid) as s:
        return route.add_step(s, route.add_stage(s, card, {}, "ai"), {"event": "桥断了"}, "ai")


def test_an_ignored_problem_never_comes_back_even_in_other_words(tmp_path, nid, step):
    def found(text, **kw):
        return _do(tmp_path, nid, issues.add, "money", text, step_id=step, **kw)

    first = found("银币不够", about=["hold:a", "hold:b"])
    assert found("钱花多了", about=["hold:b", "hold:a"]) == first
    _do(tmp_path, nid, issues.ignore, first)
    assert found("钱又花多了", about=["hold:a", "hold:b"]) is None
    assert found("刀没了", about=["hold:c"])
    said = found("他怎么知道的？")
    assert found("他，怎么知道的") == said
    _do(tmp_path, nid, issues.solve, said)
    assert found("他怎么知道的？") not in (said, None)  # 解决过又冒出来，要再报
    with pytest.raises(InvalidInput, match="处理过"):
        _do(tmp_path, nid, issues.ignore, first)


def test_a_problem_kept_as_a_line_becomes_a_candidate_and_is_not_reported_again(tmp_path, nid, step):
    issue = _do(tmp_path, nid, issues.add, "hole", "新娘为什么没报官", step_id=step)
    line = _do(tmp_path, nid, issues.keep_as_line, nid, issue, "新娘的秘密")
    [row] = lines.list_lines(tmp_path, nid)
    assert (row["id"], row["state"], row["role"], row["open"]) == (line, "candidate", "新娘为什么没报官", False)
    assert _do(tmp_path, nid, issues.unsolved) == []
    assert _do(tmp_path, nid, issues.add, "hole", "新娘为什么没报官", step_id=step) is None


def test_problems_go_with_the_step_and_do_not_hold_it_back(tmp_path, nid, step):
    card = _do(tmp_path, nid, issues.unsolved) or None
    with changes.recording(tmp_path, nid, who="ai") as change, novels.session(tmp_path, nid) as s:
        stage = route.read(s, s.get(route.Step, step).card_id).stages[0]["id"]
        new = route.add_step(s, stage, {"event": "船沉了"}, "ai")
    _do(tmp_path, nid, issues.add, "hole", "船哪来的", step_id=new)
    assert changes.undo(tmp_path, nid, change.id) == DONE
    assert _do(tmp_path, nid, issues.unsolved) == [] and card is None
