"""前情：怎么分段、缩过的怎么存、什么时候缩、接进想和写和检查以后的样子。模型都是假的。"""

import json
import re

import builders
import pytest
from conftest import UPDATE, FakeChat
from fake_models import FakeModels

from novel_platform import story_so_far
from novel_platform.llm import client, test_input
from novel_platform.outline import material
from novel_platform.service import Service
from novel_platform.stopping import Stopped
from novel_platform.storage import (
    chapterstore,
    characters,
    entries,
    ids,
    kinds,
    mdsections,
    novels,
    route,
    route_graph,
    seeds,
    setting_changes,
    setting_view,
    timeline,
)
from novel_platform.storage.models import Chapter, Character
from novel_platform.story_so_far import Recap, layers, shrink
from novel_platform.writing import write_chapter
from novel_platform.writing.bundle import Material

CHAPTER = "# 新\n\n他推开门。\n\n门外没有人。"


class Shrink(FakeChat):
    """缩前情的假模型：回一段认得出是第几次缩的话。"""

    broken: str = ""  # 叫不通时的原话
    odd: dict = {}  # {材料里有这几个字: 换成这样回，是异常就抛}
    long: int = 0

    def _call(self, messages, *args, **kwargs):
        if not messages[0].content.startswith(client.load_prompt("story_so_far")):
            return super()._call(messages, *args, **kwargs)
        self.side_calls.append(("story_so_far", messages[-1].content))
        if self.broken:
            raise RuntimeError(self.broken)
        for mark, reply in self.odd.items():
            if mark in messages[-1].content:
                if isinstance(reply, Exception):
                    raise reply
                return reply
        size = int(re.search(r"(\d+) 个字以内", messages[-1].content)[1])
        return f"缩{len(self.asked('story_so_far'))}，".ljust(self.long or size - 20, "事") + "。"

    @property
    def times(self):
        return len(self.asked("story_so_far"))


DOWN = "429 quota exceeded"


def shrinker(**kw):
    return Shrink(responses=[], **kw)


class Long:
    """一张卡，count 章写完的；第 n 章的概述里有「〔n〕」，好认。"""

    def __init__(self, root, count, summary="他走了一天的路，遇见了要找的人，说定了下一步去哪里。" * 3):
        self.root, self.said = root, summary
        self.nid = builders.book(root)
        self.card = builders.card(root, self.nid)
        self.ids = []
        self.model = shrinker()
        self.more(count)

    def more(self, count, card=None):
        """一次加很多章：一章章走存储函数太慢。"""
        card = card or self.card
        folder = novels.novel_dir(self.root, self.nid) / "chapters"
        folder.mkdir(exist_ok=True)
        with novels.session(self.root, self.nid) as s:
            at = s.query(Chapter).filter_by(card_id=card).count()
            for n in range(1, count + 1):
                no, new = len(self.ids) + 1, ids.new_id(s)
                cells = {"title": f"章{no}", "summary": f"〔{no}〕{self.said}", "touched": []}
                s.add(Chapter(id=new, card_id=card, position=at + n, status="done", **cells))
                (folder / f"{new}.md").write_text(mdsections.chapter_text(f"章{no}", f"正文{no}。"), encoding="utf-8")
                self.ids.append(new)

    def read(self, n=0, model=None, tell=None):
        """站在第 n 章往前看；0 是全写完了。"""
        moment = timeline.before_chapter(self.ids[n - 1]) if n else timeline.after_chapter(self.ids[-1])
        return story_so_far.read(self.root, self.nid, moment, model or self.model, tell)

    def summary(self, n, text):
        chapterstore.update_chapter(self.root, self.nid, self.card, self.ids[n - 1], {"summary": text})

    @property
    def cache(self):
        return novels.novel_dir(self.root, self.nid) / shrink.CACHE_NAME


def spans(recap):
    return [(x.first, x.last) for x in recap.segments]


def whole(recap, count):
    """从第 1 章到第 count 章，每一章恰好在一段里。"""
    return [n for first, last in spans(recap) for n in range(first, last + 1)] == list(range(1, count + 1))


# ---- 分段 ----


@pytest.mark.parametrize("count", [300, 600])
def test_a_long_book_fits_without_gaps_or_overlaps(tmp_path, count):
    b = Long(tmp_path, count)
    recap = b.read()
    assert whole(recap, count)
    assert [i for x in recap.segments for i in x.chapter_ids] == b.ids
    assert [x.level for x in recap.segments[-10:]] == [0] * 10 and recap.segments[0].level >= 3
    assert len(recap.text()) < layers.LIMIT * 1.2
    shorter = b.read(101)
    assert whole(shorter, 100) and len(recap.text()) < len(shorter.text()) * 1.3  # 章数三倍、六倍，长度差不多


def test_when_it_is_still_too_long_the_farthest_are_put_together(tmp_path):
    b = Long(tmp_path, 139, summary="事" * 144)  # 最近十九章都是单独讲的，概述又都写满了
    recap = b.read()
    assert whole(recap, 139) and spans(recap)[:4] == [(1, 100), (101, 110), (111, 120), (121, 121)]
    assert recap.segments[0].level == 3 and b.model.times == 15
    times = b.model.times
    assert b.read() == recap and b.model.times == times


@pytest.mark.parametrize("count", [1, 9, 10, 11, 19, 20, 21, 60, 73])
def test_every_length_of_book_is_covered(tmp_path, count):
    recap = Long(tmp_path, count).read()
    assert whole(recap, count)
    assert sum(x.level == 0 for x in recap.segments) >= min(count, 10)


def test_the_first_chapter_has_none(tmp_path):
    b = Long(tmp_path, 1)
    assert b.read(1).segments == () and b.read(1).text() == ""


def test_an_old_book_is_filled_in_at_once_and_then_costs_nothing(tmp_path):
    b, seen = Long(tmp_path, 130), []
    first = b.read(tell=lambda *at: seen.append(at))
    assert b.model.times == len(seen) and 14 <= b.model.times <= 16  # 12 小段、2 段第二层，至多再并一段
    assert [n for n, _ in seen] == sorted(n for n, _ in seen) and all(n <= total for n, total in seen)
    assert b.read() == first and b.model.times == len(seen)
    assert b.read(model=shrinker(broken=DOWN)) == first  # 换了模型，缩过的照样用


def test_nothing_from_later_chapters_even_with_a_full_cache(tmp_path):
    b = Long(tmp_path, 60)
    b.read()
    b.model.side_calls.clear()
    recap = b.read(30)
    assert whole(recap, 29)
    seen = recap.text() + "".join(b.model.asked("story_so_far"))
    assert max(int(x) for x in re.findall(r"〔(\d+)〕", seen)) == 29


def test_a_stage_is_one_piece_a_long_one_is_cut_and_cards_do_not_mix(tmp_path):
    b = Long(tmp_path, 17)
    made = builders.steps(tmp_path, b.nid, b.card, "一", "二")
    with novels.session(tmp_path, b.nid) as s:
        route.split(s, made[1])
        steps_of = {i: [made[0] if n < 4 else made[1]] for n, i in enumerate(b.ids)}
        route.set_chapters(s, b.card, steps_of)
    b.more(12, builders.card(tmp_path, b.nid))
    assert spans(b.read())[:3] == [(1, 4), (5, 14), (15, 17)]


def test_unfinished_chapters_and_cards_not_taken_are_left_out(tmp_path):
    b = Long(tmp_path, 2)
    builders.write_partial(tmp_path, b.nid, b.card, "半", "写到一半")
    waiting = builders.card(tmp_path, b.nid, pending="new")
    builders.chapter(tmp_path, b.nid, waiting, "没采纳的卡")
    here = builders.card(tmp_path, b.nid)
    text = story_so_far.read(tmp_path, b.nid, timeline.before_card(here), b.model).text()
    assert "〔2〕" in text and "写到一半" not in text and "没采纳" not in text


def test_a_chapter_without_a_summary_is_not_a_gap(tmp_path):
    b = Long(tmp_path, 25)
    b.summary(3, "")
    b.summary(24, "")
    recap = b.read()
    assert whole(recap, 25) and "第 24 章：（没有概述，开头是）正文24。" in recap.text()
    assert "### 3\n正文3。\n" in b.model.asked("story_so_far")[0]  # 缩的时候给全文


# ---- 只重缩变了的 ----


def test_one_more_chapter_shrinks_at_most_one_piece_and_the_layers_it_fills(tmp_path):
    b = Long(tmp_path, 58, summary="他走了一天的路，遇见了要找的人，说定了下一步去哪里。")
    b.read()
    costs = []
    for _ in range(12):
        b.more(1)
        before = b.model.times
        assert whole(b.read(), len(b.ids))
        costs.append(b.model.times - before)
    assert costs == [0, 2, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1]  # 第 60 章：第五小段，和它凑满的上一层；第 70 章再一小段


def test_a_changed_chapter_only_redoes_the_pieces_it_is_in(tmp_path):
    b = Long(tmp_path, 130, summary="他走了一天的路，遇见了要找的人，说定了下一步去哪里。")
    before = b.read()
    times = b.model.times
    b.summary(5, "〔5〕改成了别的事。")
    after = b.read()
    assert b.model.times - times == 2  # 第 1～10 章，和第 1～50 章
    assert after.segments[0] != before.segments[0] and after.segments[1:] == before.segments[1:]


def test_putting_a_chapter_in_front_changes_numbers_but_not_the_pieces_of_other_cards(tmp_path):
    b = Long(tmp_path, 0)
    b.more(5)
    b.more(20, builders.card(tmp_path, b.nid))
    b.read()
    times = b.model.times
    chapterstore.delete_chapter(tmp_path, b.nid, b.card, b.ids[0])
    recap = b.read()
    assert spans(recap)[:2] == [(1, 4), (5, 14)] and b.model.times - times == 1


# ---- 缩不成、停、缓存 ----


def test_when_the_model_fails_the_whole_story_is_still_there_and_it_is_tried_again(tmp_path, caplog):
    b = Long(tmp_path, 130)
    broken = shrinker(broken=DOWN)
    recap = b.read(model=broken)
    assert whole(recap, 130) and broken.times == 1  # 叫不通就不一段一段去试了
    assert not recap.segments[0].made and "没缩成" in caplog.text and not b.cache.exists()
    assert len(recap.text()) < layers.LIMIT * 1.2 and "〔1〕" in recap.text()
    assert all(x.made for x in b.read().segments)


def test_a_reply_that_is_too_long_is_asked_again_and_then_cut(tmp_path):
    b = Long(tmp_path, 20)
    b.model = shrinker(long=900)
    recap = b.read()
    assert b.model.times == 2 and recap.segments[0].made and len(recap.segments[0].text) <= 375


def test_being_stopped_goes_out_and_what_was_done_is_kept(tmp_path):
    b = Long(tmp_path, 60)

    def stop_at_third(nth, total):
        if nth == 3:
            raise Stopped

    with pytest.raises(Stopped):
        b.read(tell=stop_at_third)
    assert b.model.times == 2 and len(json.loads(b.cache.read_text(encoding="utf-8"))) == 2
    b.read()
    assert len(set(b.model.asked("story_so_far"))) == b.model.times  # 缩过的没有重缩


@pytest.mark.parametrize("junk", [b"", b"{half", b"[1, 2]", b'{"x": 3}', b"\xff\xfe"])
def test_a_broken_or_missing_cache_is_built_again(tmp_path, junk):
    b = Long(tmp_path, 25)
    b.read()
    b.cache.write_bytes(junk)
    assert all(x.made for x in b.read().segments) and b.model.times == 2
    b.cache.unlink()
    assert all(x.made for x in b.read().segments) and b.model.times == 3


# ---- 缩的时候给看什么 ----


def test_it_reads_what_changed_and_never_the_secrets_or_plans(tmp_path):
    b = Long(tmp_path, 25)
    one, two, later = b.ids[0], b.ids[1], b.ids[20]
    hero = builders.person(tmp_path, b.nid, "岑野")
    builders.change(tmp_path, b.nid, hero, "状态", "中毒", one, value="左手发黑")
    builders.change(tmp_path, b.nid, hero, "状态", "断腿", later, value="以后才断的腿")
    secret = builders.entry(tmp_path, b.nid, kinds.SECRET, "真凶", intro="真凶是镇长")
    plain = builders.entry(tmp_path, b.nid, kinds.PLACE, "渡口", intro="老渡口", later="以后要烧掉")

    def more(s):
        setting_changes.add(s, secret, "intro", one, value="真凶其实是渡口的船家")
        setting_changes.add(s, plain, "intro", two, value="渡口封了")
        setting_changes.add(s, f"person:{hero}", "secret", one, value="他是逃犯")
        waiting = setting_changes.add(s, plain, "tags", two, value=["没点头的标签"])
        s.get(setting_changes.SettingChange, waiting).state = "pending"
        noted = seeds.add(s, "井里有灯", one, noted=True, quote="井底有光")
        seeds.close(s, noted, later, "灯是信号", noted=True)
        seeds.add(s, "船家是内应", two, quote="船家避开了他的眼睛")

    builders.do(tmp_path, b.nid, more)
    b.read()
    [asked] = b.model.asked("story_so_far")
    for told in (
        "岑野，状态「中毒」：左手发黑",
        "渡口，介绍：渡口封了",
        "留下还没交代的事：井里有灯",
        "船家避开了他的眼睛",
    ):
        assert told in asked, told
    for hidden in ("镇长", "船家", "逃犯", "烧掉", "没点头", "以后才断", "灯是信号", "内应"):
        assert hidden not in asked.replace("船家避开了他的眼睛", ""), hidden
    assert "第 1 章" not in asked  # 前面插了章也不用重缩


# ---- 接进去 ----


class Job(Long):
    """能真写章的一本书。"""

    def __init__(self, root, count, **kw):
        super().__init__(root, count, **kw)
        self.model.sides.pop("story_so_far")
        self.svc = Service(root, FakeModels(lambda: self.model))
        self.next = builders.planned_chapter(root, self.nid, self.card, story="去渡口", title="新")

    def write(self, **kw):
        self.model.refill(CHAPTER, UPDATE)
        return builders.write(self.svc, self.nid, self.card, **kw)


def _section(user, title="前情"):
    return user.partition(f"## {title}\n")[2].partition("\n\n## ")[0]


def test_thinking_writing_asking_and_checking_all_get_it_and_the_last_chapter_only_once(tmp_path):
    b = Job(tmp_path, 25)
    b.model.sides["recall_ask"] = '{"问话": []}'
    done = b.write()
    assert done.state == "done"
    [thought], [checked], [asked] = (b.model.asked(x) for x in ("chapter_think", "chapter_check", "recall_ask"))
    wrote = b.model.calls[0][1]
    assert _section(thought) == _section(wrote) == _section(checked)
    assert _section(wrote).startswith("第 1～10 章：缩1，") and "第 24 章：〔24〕" in _section(wrote)
    assert "〔25〕" not in wrote and "正文25。" in _section(wrote, "上一章")
    assert "第 25 章：〔25〕" in _section(asked)
    assert "前面几章讲了什么" not in checked
    shown = chapterstore.read_bundle(tmp_path, b.nid, b.card, b.next)["sections"]
    assert [x["key"] for x in shown].index("so_far") < [x["key"] for x in shown].index("previous")


def test_the_new_piece_is_made_right_after_the_chapter(tmp_path):
    b = Job(tmp_path, 19)
    done = b.write()
    assert done.state == "done" and done.detail["so_far"] == {"nth": 1, "total": 2}  # 看得出正在缩第几段
    assert b.model.times == 1  # 写完第 20 章，头十章凑满、也不在最近十章里了
    assert b.read().segments[0].made and b.model.times == 1


def test_a_failing_model_does_not_hold_up_the_chapter(tmp_path):
    b = Job(tmp_path, 25)
    b.model.broken = DOWN
    done = b.write()
    assert done.state == "done" and done.done["error"] == ""
    assert "第 1～10 章：〔1〕" in _section(b.model.calls[0][1])


def test_stopping_while_it_shrinks_stops_the_writing(tmp_path):
    b = Job(tmp_path, 25)

    def stops(user):
        builders.stop_card(b.svc, b.nid, b.card)
        return "缩好了。"

    b.model = FakeChat(responses=[])
    b.model.sides["story_so_far"] = stops
    assert b.write().state == "stopped" and b.model.asked("chapter_think") == []


def test_rewriting_an_early_chapter_sees_only_what_is_before_it(tmp_path):
    b = Job(tmp_path, 40)
    b.read()
    assert b.write(mode="rewrite", chapter_id=b.ids[29]).state == "done"
    for user in (*b.model.asked("chapter_think"), *b.model.asked("chapter_check"), b.model.calls[0][1]):
        told = _section(user)
        assert "〔28〕" in told and not re.search(r"〔(29|3\d|40)〕", told)


def test_planning_the_next_chapter_gets_it_and_can_still_point_at_every_chapter(tmp_path):
    b = Long(tmp_path, 25)
    builders.steps(tmp_path, b.nid, b.card, "一")
    second = builders.card(tmp_path, b.nid)
    b.more(12, second)
    m = material.read(tmp_path, b.nid, second, b.model)
    told = _section(m.text)
    assert "前面的故事卡" not in m.text
    assert "第 1～10 章：缩" in told and "〔37〕" not in told and "〔26〕" not in told  # 这张卡最近的在下面，带编号
    listed = _section(m.text, "这张卡写过的章")
    assert "- Z1 第 26 章「章26」：〔26〕" in listed and "- Z12 第 37 章「章37」：〔37〕" in listed
    assert sum(ref.startswith("chapter:") for ref in m.codes.values()) == 12


# ---- 怎么变过来的 ----


@pytest.fixture
def changed(tmp_path):
    b = Long(tmp_path, 3)
    b.hero = builders.person(tmp_path, b.nid, "岑野")
    b.place = builders.entry(tmp_path, b.nid, kinds.PLACE, "渡口", intro="老渡口")
    b.quiet = builders.entry(tmp_path, b.nid, kinds.PLACE, "灯塔", intro="没变过")
    builders.change(tmp_path, b.nid, b.hero, "能力", "夜视", b.ids[0], value="看得见三步")
    builders.change(tmp_path, b.nid, b.hero, "状态", "中毒", b.ids[0], value="左手发黑")

    def more(s):
        setting_changes.add(s, b.place, "intro", b.ids[1], value="渡口封了")
        setting_changes.add(s, f"person:{b.hero}", "stance", b.ids[2], value="以后才变的立场")
        setting_changes.add(s, f"person:{b.hero}", "secret", b.ids[0], value="他是逃犯")
        old = entries.create(s, kinds.SECRET, "真凶", intro="不知道")
        setting_changes.add(s, f"entry:{old}", "intro", b.ids[0], value="真凶是镇长")

    builders.do(tmp_path, b.nid, more)
    return b


def _written(b, n):
    return Material(b.root, b.nid, b.card, b.ids[n - 1], so_far=Recap())


def test_looking_something_up_tells_how_it_got_there(changed):
    text = _written(changed, 3).look_up(["岑野", "渡口"])
    assert "怎么变过来的：\n- 第 1 章起，能力「夜视」：看得见三步\n- 第 1 章起，状态「中毒」：左手发黑" in text
    assert "- 第 2 章起，介绍：渡口封了" in text
    assert "以后才变" not in text and "逃犯" not in text


def test_later_changes_secrets_and_things_that_never_changed(changed):
    early = _written(changed, 2)
    assert "渡口封了" not in early.look_up(["渡口"]) and "怎么变过来的" not in early.look_up(["渡口", "灯塔"])
    assert _written(changed, 3).look_up(["真凶"]) == "名单上没有「真凶」。"


def test_only_what_is_asked_for_gets_it(changed):
    m = _written(changed, 3)
    m.look_up(["岑野"])
    assert "左手发黑" in m.text("settings") and "怎么变过来的" not in m.text()


def test_planning_sees_the_secret_changes_too_and_what_is_over_stays_in_the_history(changed):
    def healed(s):
        item = next(x for x in s.query(setting_changes.PersonItem) if x.name == "中毒")
        setting_changes.add(s, f"item:{item.id}", setting_changes.NOW, changed.ids[1], ended=True)

    builders.do(changed.root, changed.nid, healed)
    m = material.read(changed.root, changed.nid, changed.card, changed.model)
    text = m.look_up(["岑野"])
    assert "- 第 1 章起，秘密：他是逃犯" in text and "- 第 2 章起，状态「中毒」：没有了" in text
    assert "怎么变过来的" not in m.text


def test_only_the_last_eight_are_told(tmp_path):
    b = Long(tmp_path, 12)
    place = builders.entry(tmp_path, b.nid, kinds.PLACE, "渡口", intro="老渡口")

    def often(s):
        for n in range(11):
            setting_changes.add(s, place, "intro", b.ids[n], value=f"变了{n + 1}次" + "长" * 200)

    builders.do(tmp_path, b.nid, often)
    text = _written(b, 12).look_up(["渡口"]).partition("怎么变过来的：\n")[2]
    assert text.startswith("- （更早还变过 3 次）\n- 第 4 章起，介绍：变了4次") and text.count("章起") == 8
    assert max(map(len, text.splitlines())) < 130


def test_rules_and_ties_are_in_the_history_but_not_ties_to_someone_unseen(tmp_path):
    b = Long(tmp_path, 3)
    law = builders.entry(tmp_path, b.nid, kinds.LAW, "渡河的规矩", intro="过江要守的")
    hero = builders.person(tmp_path, b.nid, "岑野")
    seen, unseen = builders.person(tmp_path, b.nid, "柳三娘"), builders.person(tmp_path, b.nid, "黑衣人")

    def more(s):
        rule = builders.rule(s, law.partition(":")[2], "天黑不摆渡")
        setting_changes.add(s, f"rule:{rule}", setting_changes.NOW, b.ids[0], value="天黑也摆渡，要三倍价钱")
        for who, said in ((seen, "欠她一条命"), (unseen, "暗中勾结")):
            characters.record(s, hero, "关系", who, b.ids[0], value=said)

    builders.do(tmp_path, b.nid, more)
    with novels.session(tmp_path, b.nid) as s:
        moment = timeline.before_chapter(b.ids[1])
        view = setting_view.read(s, setting_view.WRITE, moment, hide=[f"person:{unseen}"])
    assert "- 第 1 章起，规矩「天黑不摆渡」：天黑也摆渡，要三倍价钱" in view.text([law], history=True)
    told = view.text([f"person:{hero}"], history=True)
    assert "- 第 1 章起，和柳三娘的关系：欠她一条命" in told and "勾结" not in told and "黑衣人" not in told


# ---- 审阅后补的 ----


def test_one_refused_piece_does_not_stop_the_others(tmp_path):
    b = Long(tmp_path, 45)
    b.model = shrinker(odd={"〔15〕": RuntimeError("blocked by content policy")})
    failed = set()
    recap = story_so_far.read(tmp_path, b.nid, timeline.after_chapter(b.ids[-1]), b.model, failed=failed)
    assert [x.made for x in recap.segments[:3]] == [True, False, True] and b.model.times == 3
    story_so_far.read(tmp_path, b.nid, timeline.after_chapter(b.ids[-1]), b.model, failed=failed)
    assert b.model.times == 3  # 同一件活里不再为它花钱
    b.read()
    assert b.model.times == 4  # 换一件活再试


def test_a_piece_that_is_not_shrunk_still_says_a_few_words_of_every_chapter(tmp_path):
    b = Long(tmp_path, 130)
    recap = b.read(model=shrinker(broken=DOWN))
    assert recap.segments[0].last == 50 and all(f"〔{n}〕" in recap.text() for n in range(1, 131))


@pytest.mark.parametrize("reply", ["好。", "抱歉，我无法处理这段内容，" + "请换一段别的材料再试一次。" * 5])
def test_a_refusal_or_a_stub_is_asked_again_and_never_kept(tmp_path, reply):
    b = Long(tmp_path, 25)
    b.model = shrinker(odd={"〔1〕": reply})
    [first, *_] = b.read().segments
    assert not first.made and b.model.times == 2 and reply not in first.text and not b.cache.exists()


def test_words_added_for_a_trial_are_neither_kept_nor_answered_from_the_cache(tmp_path, monkeypatch):
    b = Long(tmp_path, 25)
    b.read()
    before = b.cache.read_bytes()
    monkeypatch.setenv("NOVEL_TEST_INPUTS", "1")
    test_input.put("story_so_far", "写得俏皮一点")
    try:
        assert b.read().segments[0].text.startswith("缩2") and "俏皮" in b.model.asked("story_so_far")[-1]
    finally:
        test_input.remove("story_so_far")
    assert b.cache.read_bytes() == before and b.read().segments[0].text.startswith("缩1")


def test_what_is_already_short_enough_is_used_as_it_is(tmp_path):
    b = Long(tmp_path, 25, summary="他走了。")
    recap = b.read()
    assert b.model.times == 0 and recap.segments[0].made
    assert recap.segments[0].text.startswith("〔1〕他走了。〔2〕他走了。")


def test_what_another_job_has_just_made_is_used(tmp_path):
    b, other = Long(tmp_path, 60), shrinker()

    def meanwhile(nth, total):
        if nth == 1:
            b.read(model=other)

    recap = b.read(tell=meanwhile)
    assert b.model.times == 1 and all(x.made for x in recap.segments)


def test_a_full_cache_drops_what_was_not_used_this_time(tmp_path, monkeypatch):
    b = Long(tmp_path, 60)
    b.read()
    b.summary(5, "〔5〕" + "改成了别的事。" * 10)
    monkeypatch.setattr(shrink, "_KEPT", 6)
    b.read()
    times = b.model.times
    assert len(json.loads(b.cache.read_text(encoding="utf-8"))) == 6
    b.read()
    assert b.model.times == times  # 这次用到的都还在


def test_what_should_not_appear_yet_is_kept_out_and_kept_apart(tmp_path, monkeypatch):
    b = Long(tmp_path, 25)
    place = builders.entry(tmp_path, b.nid, kinds.PLACE, "暗门", intro="墙后的门")
    who = builders.person(tmp_path, b.nid, "黑衣人")
    builders.do(tmp_path, b.nid, setting_changes.add, place, "intro", b.ids[0], value="暗门开了")
    builders.do(
        tmp_path, b.nid, lambda s: setattr(s.get(Character, who), "wants", [{"text": "灭口", "chapter_id": b.ids[1]}])
    )
    open_ = b.read()
    [asked] = b.model.asked("story_so_far")
    assert "暗门，介绍：暗门开了" in asked and "黑衣人想要：灭口" in asked
    with monkeypatch.context() as m:
        m.setattr(route_graph.Route, "withheld", lambda self, chapter_id: [place, f"person:{who}"])
        hidden = b.read()
        asked = b.model.asked("story_so_far")[1]
        assert "暗门" not in asked and "黑衣人" not in asked
        assert hidden.segments[0].text != open_.segments[0].text and b.read() == hidden
    assert b.read() == open_ and b.model.times == 2


def test_stopping_it_after_the_last_chapter_loses_nothing(tmp_path, monkeypatch):
    b = Job(tmp_path, 19)
    due = []
    monkeypatch.setattr(write_chapter.polish, "polish_chapter", lambda desk, chapter_id: ["第 20 章有一处没改好"])
    monkeypatch.setattr(write_chapter.reviewing, "start_due", lambda *a, **kw: due.append(a))

    def stops(user):
        builders.stop_card(b.svc, b.nid, b.card)
        return "缩好了。"

    b.model = FakeChat(responses=[])
    b.model.sides["story_so_far"] = stops
    done = b.write()
    assert done.state == "done" and done.detail["notes"] == ["第 20 章有一处没改好"]
    assert len(done.detail["done"]) == 1 and done.detail["todo"] == [] and len(due) == 1
    assert b.model.asked("story_so_far")


def test_an_earlier_card_with_nothing_written_is_still_listed(tmp_path):
    b = Long(tmp_path, 2)
    empty = builders.card(tmp_path, b.nid, body="# 抢桥\n\n## 核心\n他们要抢下那座桥")
    builders.endpoint(tmp_path, b.nid, empty, "桥归了船帮")
    text = material.read(tmp_path, b.nid, builders.card(tmp_path, b.nid), b.model).text
    listed = _section(text, "前面的故事卡")
    assert "- 抢桥：" in listed and "他们要抢下那座桥" in listed and "桥归了船帮" in listed
    assert len(listed.splitlines()) == 1 and "第 1 章：〔1〕" in _section(text)


def test_when_there_is_no_recap_at_all_the_latest_chapters_are_still_told(tmp_path, monkeypatch):
    b = Long(tmp_path, 25)

    def breaks(*args):
        raise RuntimeError("坏了")

    monkeypatch.setattr(layers, "_read", breaks)
    text = material.read(tmp_path, b.nid, b.card, b.model).text
    listed = _section(text, "这张卡写过的章")
    assert listed.startswith("（更早的 15 章只列章名）") and "前情" not in text
    assert "第 15 章「章15」\n" in listed and "第 16 章「章16」：〔16〕" in listed


def test_writing_material_made_without_it_says_so(tmp_path):
    b = Long(tmp_path, 2)
    bare = Material(tmp_path, b.nid, b.card, b.ids[1])
    assert "正文1。" in bare.text("previous")
    for whole_of in (bare.text, bare.for_writing, bare.snapshot, bare.gist):
        with pytest.raises(RuntimeError, match="没有带前情"):
            whole_of()
