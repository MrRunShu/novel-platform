"""人物升档：提出来、作者点头、升完提醒补细节。"""

import builders
import pytest

from novel_platform import deduce
from novel_platform.storage import changes, characters, issues, novels, route, setting_view, tiers, timeline


@pytest.fixture
def boatman(tmp_path):
    nid = builders.book(tmp_path)
    card = builders.card(tmp_path, nid)
    ref = builders.character(tmp_path, nid, "船家", tier="工具人")
    steps = builders.steps(tmp_path, nid, card, {"event": "过江", "uses": [ref]}, "进城")
    chapters = [builders.chapter(tmp_path, nid, card) for _ in range(2)]
    builders.do(tmp_path, nid, route.set_chapters, card, dict(zip(chapters, ([steps[0]], [steps[1]]), strict=True)))
    return tmp_path, nid, card, ref, chapters


def _tier(root, nid, ref, moment) -> str:
    with novels.session(root, nid) as s:
        return next(x["tier"] for x in setting_view.read(s, setting_view.AUTHOR, moment).people if x["ref"] == ref)


def test_a_suggested_raise_is_taken_and_reminds_the_author_to_fill_in_the_person(boatman):
    root, nid, card, ref, chapters = boatman
    issue = builders.do(root, nid, tiers.suggest, card, ref, "次要人物", "替主角引开了追兵")
    [shown] = builders.do(root, nid, issues.unsolved, card)
    assert (shown["kind"], shown["text"]) == (tiers.RAISE, "船家可以从工具人升为次要人物：替主角引开了追兵")
    assert _tier(root, nid, ref, timeline.LATEST) == "工具人"  # 他没点头就不动

    change_id = deduce.settle_issue(root, nid, issue, "raise")
    assert _tier(root, nid, ref, timeline.LATEST) == "次要人物"
    assert _tier(root, nid, ref, timeline.before_chapter(chapters[0])) == "工具人"
    [reminder] = builders.do(root, nid, issues.unsolved, card)
    assert reminder["text"].startswith("船家升为次要人物了，可以把细节补上，他在第 1 章出过场。还空着：身份和经历")

    changes.undo(root, nid, change_id, confirm=True)
    assert _tier(root, nid, ref, timeline.LATEST) == "工具人"
    assert [x["kind"] for x in builders.do(root, nid, issues.unsolved, card)] == [tiers.RAISE]


def test_only_upward_and_not_again_once_ignored(boatman):
    root, nid, card, ref, _ = boatman
    assert builders.do(root, nid, tiers.suggest, card, ref, "工具人", "没变") is None
    issue = builders.do(root, nid, tiers.suggest, card, ref, "次要人物", "有用")
    deduce.settle_issue(root, nid, issue, "ignore")
    assert builders.do(root, nid, tiers.suggest, card, ref, "次要人物", "换个说法") is None


def test_nothing_to_remind_when_the_person_is_already_filled_in(boatman):
    root, nid, card, _, _ = boatman
    cells = {"identity": "撑船的", "manner": "慢", "stance": "中立", "last_resort": "水性", "secret": "认得那把刀"}
    full = builders.do(root, nid, lambda s: f"person:{characters.create(s, '老葛', tier='工具人', **cells)}")
    issue = builders.do(root, nid, tiers.suggest, card, full, "主要人物", "跟着主角走")
    deduce.settle_issue(root, nid, issue, "raise")
    assert builders.do(root, nid, issues.unsolved, card) == []
