"""搜前文：搜得到什么、搜不到什么、向量存在哪、出错怎么办，和接进想、写、检查以后的样子。模型和向量接口都是假的。"""

import json
import threading

import builders
import numpy as np
import pytest
from conftest import NO_PROBLEMS, UPDATE, FakeChat, ai_message, write_skill
from fastapi.testclient import TestClient
from test_polish import CHAPTER, Book, ToolThinker, flaw, found

from novel_platform import recall, stopping
from novel_platform.app import create_app
from novel_platform.recall import chunks, vectors
from novel_platform.skills import index
from novel_platform.stopping import Stopped
from novel_platform.storage import changes, chapterstore, kinds, novels, shelf, state
from novel_platform.storage import jobs as store
from novel_platform.writing.bundle import Material, previous
from novel_platform.writing.write_chapter import KIND, resume_writing

SCAR = "柳三娘左眉上有一道刀疤，是十年前在灰河渡留下的。"
LAMP = "岑野把铜灯藏进了井底，井口压着青石板。"
TITLE = "## 前文里相关的原文"


class Story:
    """一张卡，bodies 是依次写完的几章。"""

    def __init__(self, root, *bodies):
        self.root, self.nid = root, builders.book(root)
        self.card = builders.card(root, self.nid)
        self.ids = [builders.chapter(root, self.nid, self.card, x, f"章{n}") for n, x in enumerate(bodies, 1)]

    @property
    def cache(self):
        return novels.novel_dir(self.root, self.nid) / vectors.CACHE_NAME

    def find(self, n, *queries):
        """站在第 n 章往前搜。"""
        return recall.find(self.root, self.nid, self.ids[n - 1], list(queries))

    def texts(self, n, *queries):
        return [x["text"] for x in self.find(n, *queries)]

    def edit(self, n, body):
        chapterstore.finish_chapter(self.root, self.nid, self.card, self.ids[n - 1], f"章{n}", body)


# ---- 搜哪些 ----


def test_only_chapters_before_it_are_searched_and_not_the_one_just_before(tmp_path):
    b = Story(tmp_path, *(f"铜灯在第{n}处亮着。" for n in "一二三四五"))
    assert b.texts(3, "铜灯") == ["铜灯在第一处亮着。"]  # 第二章是上一章，本来就给全文；后面的绝不能出现
    assert b.texts(5, "铜灯") == ["铜灯在第一处亮着。", "铜灯在第二处亮着。", "铜灯在第三处亮着。"]
    assert b.texts(1, "铜灯") == b.texts(2, "铜灯") == []


def test_a_passage_says_where_it_is_from(tmp_path):
    b = Story(tmp_path, SCAR, "二。", "三。")
    assert b.find(3, "柳三娘的刀疤") == [
        {"chapter_id": b.ids[0], "chapter_no": 1, "title": "章1", "nth": 0, "text": SCAR}
    ]
    assert recall.render(b.find(3, "刀疤")) == f"### 第 1 章 章1\n{SCAR}"


def test_nothing_to_ask_finds_nothing_and_costs_nothing(tmp_path, fake_embedder):
    b = Story(tmp_path, SCAR, "二。", "三。")
    assert b.find(3) == b.find(3, "", " \n") == []
    assert fake_embedder.queries == [] and fake_embedder.document_calls == 0


def test_order_follows_the_story_across_cards(tmp_path):
    """卡挪到前面去了，搜的就跟着变。没采纳的卡不算。"""
    b = Story(tmp_path, "铜灯，甲。", "铜灯，乙。")
    second = builders.card(tmp_path, b.nid)
    waiting = builders.card(tmp_path, b.nid, pending="new")
    builders.chapter(tmp_path, b.nid, waiting, "铜灯，没采纳。")
    here = builders.chapter(tmp_path, b.nid, second, "这里。")
    got = recall.find(tmp_path, b.nid, here, ["铜灯"])
    assert [(x["chapter_no"], x["text"]) for x in got] == [(1, "铜灯，甲。")]
    assert previous(tmp_path, b.nid, here)["body"].strip() == "铜灯，乙。"


def test_unfinished_chapters_are_not_searched(tmp_path):
    b = Story(tmp_path, SCAR)
    builders.write_partial(tmp_path, b.nid, b.card, "半", "刀疤，写到一半。")
    b.ids += [builders.chapter(tmp_path, b.nid, b.card, x) for x in ("上一章。", "这一章。")]
    assert b.texts(3, "刀疤") == [SCAR]


def test_an_unfinished_chapter_of_an_earlier_card_is_not_searched(tmp_path):
    b = Story(tmp_path, SCAR)
    builders.write_partial(tmp_path, b.nid, b.card, "半", "刀疤，写到一半。")
    after = builders.card(tmp_path, b.nid)
    b.ids += [builders.chapter(tmp_path, b.nid, after, x) for x in ("上一章。", "这一章。")]
    assert b.texts(3, "刀疤") == [SCAR]
    assert previous(tmp_path, b.nid, b.ids[1])["body"].strip() == SCAR  # 上一章也跳过它


def test_an_edited_chapter_is_found_as_it_is_now(tmp_path):
    b = Story(tmp_path, SCAR, "二。", "三。")
    b.find(3, "刀疤")
    b.edit(1, "柳三娘右手上有一道刀疤。")
    assert b.texts(3, "刀疤") == ["柳三娘右手上有一道刀疤。"]


def test_at_most_eight_and_two_from_one_chapter(tmp_path):
    long = "\n\n".join(f"铜灯{n}。" + "风" * 380 for n in range(4))
    got = Story(tmp_path, *(long + x for x in "甲乙丙丁戊"), "上一章。", "这里。").find(7, "铜灯")
    numbers = [x["chapter_no"] for x in got]
    assert len(got) == 8 and max(map(numbers.count, numbers)) == 2
    assert got == sorted(got, key=recall.place)


@pytest.mark.parametrize("connected", [True, False])
def test_every_question_gets_its_turn(tmp_path, connected):
    """一件事前文里提了很多次，也不能把另一句问的挤掉。"""
    if not connected:
        index.clear_embedder()
    b = Story(tmp_path, *(f"铜灯在第{n}处亮着。" for n in "一二三四五六七八九十"), SCAR, "上一章。", "这里。")
    got = b.texts(13, "铜灯在哪处亮着", "柳三娘左眉上的刀疤")
    assert len(got) == 8 and got[-1] == SCAR


def test_when_the_best_is_taken_the_question_gets_its_next_one(tmp_path):
    b = Story(tmp_path, "铜灯亮着。", "铜灯灭了，亮着的是灯笼。", "上一章。", "这里。")
    assert b.texts(4, "铜灯亮着", "铜灯亮着") == ["铜灯亮着。", "铜灯灭了，亮着的是灯笼。"]


def test_words_do_not_count_while_the_vector_service_works(tmp_path):
    """字面一模一样，意思那一路说不像，就不给。"""
    index.set_embedder(
        lambda texts: [[1.0, 0.0] if x == LAMP else [0.0, 1.0] for x in texts], lambda text: [1.0, 0.0], "只认铜灯"
    )
    b = Story(tmp_path, LAMP, SCAR, "二。", "三。")
    assert b.texts(4, SCAR) == [LAMP]


def test_one_chapter_can_be_opened_by_its_number(tmp_path):
    """只翻一章时不受同一章两块的限制，最多四块。"""
    long = "\n\n".join(f"铜灯{n}。" + "风" * 380 for n in range(6))
    b = Story(tmp_path, "铜灯，一。", long, "铜灯，三。", "上一章。", "这里。")
    got = recall.find(tmp_path, b.nid, b.ids[4], ["铜灯"], only=2)
    assert [x["chapter_no"] for x in got] == [2, 2, 2, 2]
    assert [x["chapter_no"] for x in b.find(5, "铜灯")] == [1, 2, 2, 3]  # 不说哪一章，和原来一样


def test_only_earlier_finished_chapters_can_be_opened(tmp_path):
    b = Story(tmp_path, *(f"铜灯，{n}。" for n in "一二三四五"))
    for no in (2, 3, 4, 5, 9):  # 上一章、自己、后面的、没有的
        assert recall.find(tmp_path, b.nid, b.ids[2], ["铜灯"], only=no) == []
        assert not recall.searchable(tmp_path, b.nid, b.ids[2], only=no)
    assert recall.searchable(tmp_path, b.nid, b.ids[2], only=1) and recall.searchable(tmp_path, b.nid, b.ids[2])


# ---- 切块 ----


def test_paragraphs_are_joined_but_never_cut():
    blocks = ["甲" * 150, "乙" * 150, "丙" * 150]
    assert chunks.split("\n\n".join(blocks)) == [f"{blocks[0]}\n\n{blocks[1]}", blocks[2]]
    assert chunks.split("") == chunks.split(" \n\n ") == []


def test_only_a_paragraph_too_long_by_itself_is_cut_at_sentences():
    said = "“" + "话" * 118 + "。”"
    got = chunks.split(said * 5)
    assert got == [said * 3, said * 2] and "".join(got) == said * 5


# ---- 向量：存、补、坏了 ----


def test_words_alone_are_enough_without_the_vector_service(tmp_path):
    index.clear_embedder()
    b = Story(tmp_path, LAMP, SCAR, "二。", "三。")
    assert b.texts(4, "那道刀疤") == [SCAR]
    assert b.texts(4, "毫不相干") == [] and not b.cache.exists()


def test_only_new_and_changed_pieces_are_sent(tmp_path, fake_embedder):
    b = Story(tmp_path, SCAR, LAMP, "三。", "四。")
    b.find(4, "刀疤")
    assert fake_embedder.texts_embedded == 2
    b.find(4, "铜灯")
    assert fake_embedder.texts_embedded == 2
    b.ids.append(builders.chapter(tmp_path, b.nid, b.card, "五。"))
    b.find(5, "刀疤")
    assert fake_embedder.texts_embedded == 3  # 多出来的只有第三章
    b.edit(1, "改过的第一章。")
    b.find(5, "刀疤")
    assert fake_embedder.texts_embedded == 4


def test_going_back_to_an_early_chapter_keeps_the_later_ones_and_drops_only_what_is_gone(tmp_path, fake_embedder):
    b = Story(tmp_path, SCAR, LAMP, "三。", "四。", "五。")
    b.find(5, "刀疤")
    b.edit(1, "改过的第一章。")
    b.find(3, "刀疤")  # 只搜得到第一章，存的时候后面的不能丢
    assert fake_embedder.texts_embedded == 4
    with np.load(b.cache) as saved:
        assert len(saved["keys"]) == 3  # 改掉的那一块清了
    b.find(5, "刀疤")
    assert fake_embedder.texts_embedded == 4


def test_another_vector_model_starts_over(tmp_path, fake_embedder):
    b = Story(tmp_path, SCAR, "二。", "三。")
    b.find(3, "刀疤")
    index.set_embedder(fake_embedder.embed_documents, fake_embedder.embed_query, "另一个")
    assert b.texts(3, "刀疤") == [SCAR] and fake_embedder.texts_embedded == 2


@pytest.mark.parametrize("junk", [b"", b"PK\x03\x04 half", b"not a file at all"])
def test_a_broken_cache_is_built_again(tmp_path, fake_embedder, junk):
    b = Story(tmp_path, SCAR, "二。", "三。")
    b.find(3, "刀疤")
    b.cache.write_bytes(junk)
    assert b.texts(3, "刀疤") == [SCAR] and fake_embedder.texts_embedded == 2
    b.find(3, "刀疤")
    assert fake_embedder.texts_embedded == 2


def test_a_cache_that_cannot_be_written_does_not_matter(tmp_path, caplog):
    b = Story(tmp_path, SCAR, "二。", "三。")
    b.cache.mkdir()
    assert b.texts(3, "刀疤") == [SCAR] and "没有存下来" in caplog.text
    assert not list(b.cache.parent.glob("*.tmp"))


@pytest.mark.parametrize(
    "documents",
    [
        lambda texts: [[1.0, 0.0]],  # 个数不对
        lambda texts: [[1.0]] * len(texts),  # 和问的那句维数不一样
        lambda texts: [[None, None]] * len(texts),
        lambda texts: None,
    ],
)
def test_strange_vectors_fall_back_to_words_and_are_not_kept(tmp_path, documents):
    index.set_embedder(documents, lambda text: [1.0, 0.0], "坏的")
    b = Story(tmp_path, LAMP, SCAR, "二。", "三。")
    assert b.texts(4, "那道刀疤") == [SCAR] and not b.cache.exists()


def test_after_a_failure_the_service_is_left_alone_for_a_while(tmp_path, fake_embedder, caplog):
    b = Story(tmp_path, LAMP, SCAR, "二。", "三。")
    fake_embedder.fail = True
    assert b.texts(4, "刀疤") == b.texts(4, "刀疤") == [SCAR]
    assert len(fake_embedder.queries) == 1 and "按原词搜" in caplog.text
    fake_embedder.fail = False
    assert index.embed_query("技巧").size  # 技巧检索不跟着等
    b.find(4, "刀疤")
    assert fake_embedder.queries == ["刀疤", "技巧"]


def test_a_failed_skill_search_does_not_hold_up_this_one(tmp_path, fake_embedder):
    b = Story(tmp_path, SCAR, "二。", "三。")
    fake_embedder.fail = True
    with pytest.raises(index.IndexUnavailable):
        index.embed_query("技巧")
    fake_embedder.fail = False
    b.find(3, "刀疤")
    assert fake_embedder.texts_embedded == 1


def test_what_was_sent_before_a_break_is_not_sent_again(tmp_path, fake_embedder, monkeypatch):
    monkeypatch.setattr(vectors, "_BATCH", 1)
    b = Story(tmp_path, SCAR, LAMP, "三。", "四。")
    real, sent = fake_embedder.embed_documents, []

    def breaks_on_second(texts):
        sent.append(texts)
        if len(sent) == 2:
            raise RuntimeError("断了")
        return real(texts)

    index.set_embedder(breaks_on_second, fake_embedder.embed_query, "fake")
    assert b.texts(4, "刀疤") == [SCAR]
    index.set_embedder(breaks_on_second, fake_embedder.embed_query, "fake")
    b.find(4, "刀疤")
    assert sent == [[SCAR], [LAMP], [LAMP]]


def test_the_cache_keeps_the_model_name_when_the_service_goes_away_halfway(tmp_path, fake_embedder, monkeypatch):
    monkeypatch.setattr(vectors, "_BATCH", 1)
    b = Story(tmp_path, SCAR, LAMP, "三。", "四。")

    def goes_away(texts):
        index.clear_embedder()
        return fake_embedder.embed_documents(texts)

    index.set_embedder(goes_away, fake_embedder.embed_query, "fake")
    assert b.texts(4, "刀疤") == [SCAR]
    with np.load(b.cache) as saved:
        assert str(saved["identity"]) == "fake" and len(saved["keys"]) == 1
    fake_embedder.install()
    b.find(4, "刀疤")
    assert fake_embedder.texts_embedded == 2  # 送过的那一块没有重送


def test_a_stop_is_heard_between_two_questions(tmp_path, fake_embedder):
    b = Story(tmp_path, SCAR, "二。", "三。")
    signal = threading.Event()

    def stopped_meanwhile(text):
        signal.set()
        return fake_embedder.embed_query(text)

    index.set_embedder(fake_embedder.embed_documents, stopped_meanwhile, "fake")
    with stopping.stop_on(signal), pytest.raises(Stopped):
        b.find(3, "刀疤", "铜灯", "青石板")
    assert fake_embedder.queries == ["刀疤"]


def test_being_stopped_is_not_swallowed(tmp_path, fake_embedder):
    b = Story(tmp_path, SCAR, "二。", "三。")
    signal = threading.Event()

    def stopped_meanwhile(text):
        signal.set()
        return fake_embedder.embed_query(text)

    index.set_embedder(fake_embedder.embed_documents, stopped_meanwhile, "fake")
    with stopping.stop_on(signal), pytest.raises(Stopped):
        b.find(3, "刀疤")
    assert fake_embedder.document_calls == 0

    def stops(text):
        raise Stopped

    index.set_embedder(fake_embedder.embed_documents, stops, "fake")
    with pytest.raises(Stopped):
        b.find(3, "刀疤")


def test_a_surprise_finds_nothing_instead_of_failing(tmp_path, caplog):
    b = Story(tmp_path, SCAR)
    assert recall.find(tmp_path, b.nid, "zzzzzzzz", ["刀疤"]) == [] and "搜前文时出了意外" in caplog.text


# ---- 接进写章 ----


def asks(*questions):
    return json.dumps({"问话": questions}, ensure_ascii=False)


def _part(title):
    """把材料里的这一段原样拿去问。"""
    return lambda user: asks(user.partition(f"## {title}\n")[2].partition("\n\n## ")[0])


def _book(tmp_path, *earlier, model=None, story="柳三娘露出刀疤", **sides):
    """earlier 几章写完了，后面一章要写。不另说的话，要写的、写好的正文就是问话。"""
    sides = {"recall_ask": _part("这一章要写的"), "recall_check": _part("要看的正文"), **sides}
    b = Book(tmp_path, planned=0, model=model, **sides)
    b.ids = [builders.chapter(tmp_path, b.nid, b.card, x, f"旧{n}") for n, x in enumerate(earlier, 1)]
    b.ids.append(builders.planned_chapter(tmp_path, b.nid, b.card, story=story, title="新"))
    return b


def _section(user):
    """这一段的字；没有是空串。"""
    return user.partition(f"{TITLE}\n")[2].partition("\n\n## ")[0]


def test_the_thinker_the_writer_and_the_checker_all_get_the_passages(tmp_path):
    b = _book(tmp_path, SCAR, "上一章。")
    assert b.write().state == "done"
    [thought], [checked], wrote = b.model.asked("chapter_think"), b.model.asked("chapter_check"), b.model.calls[0][1]
    assert _section(thought) == _section(wrote) == f"### 第 1 章 旧1\n{SCAR}"
    assert thought.index(TITLE) < thought.index("## 上一章")
    work = chapterstore.read_work(*b.at, b.ids[-1])
    assert [x["text"] for x in work["recalled"]] == [SCAR]
    # 检查拿刚写好的正文去搜；假向量总会找到最近的一块
    assert checked.index(TITLE) < checked.index("## 上一章")
    shown = b.client().get(f"/api/novels/{b.nid}/chapters/{b.ids[-1]}/material").json()["materials"]
    assert {"label": "前文里相关的原文", "text": f"### 第 1 章 旧1\n{SCAR}"} in shown


def test_the_check_searches_with_what_was_just_written(tmp_path):
    index.clear_embedder()
    b = _book(tmp_path, LAMP, SCAR, "上一章。", story="去渡口")
    b.write("# 新\n\n他掀开井口的青石板。", UPDATE)
    assert _section(b.model.asked("chapter_think")[0]) == ""
    assert _section(b.model.asked("chapter_check")[0]) == f"### 第 1 章 旧1\n{LAMP}"


def test_the_check_searches_once_however_many_rounds(tmp_path, fake_embedder):
    b = _book(tmp_path, SCAR, "上一章。", chapter_check=[found(flaw()), NO_PROBLEMS])
    b.write()
    first, second = b.model.asked("chapter_check")
    assert _section(first) == _section(second) != ""
    assert len(fake_embedder.queries) == 2  # 想之前一次，检查一次；改稿的材料不搜
    assert TITLE not in b.model.asked("chapter_revise")[0]


def test_rewriting_an_old_chapter_never_sees_later_ones(tmp_path):
    later = "以后才有的事：柳三娘的刀疤是假的。"
    b = _book(tmp_path, SCAR, "第二章。", "旧的第三章，刀疤。", later, later + "又一次。")
    builders.do(tmp_path, b.nid, chapterstore.set_story, b.ids[2], "柳三娘露出刀疤", "")
    done = b.write("# 三\n\n柳三娘的刀疤疼了。", UPDATE, mode="rewrite", chapter_id=b.ids[2])
    assert done.state == "done"
    for user in (*b.model.asked("chapter_think"), *b.model.asked("chapter_check"), b.model.calls[0][1]):
        assert _section(user) == f"### 第 1 章 旧1\n{SCAR}" and "以后才有的事" not in user


def test_the_model_searches_in_its_own_words_and_the_writer_gets_that_too(tmp_path):
    index.clear_embedder()
    look = ("look_back", {"words": ["铜灯藏在哪"]})
    nothing = ("look_back", {"words": ["没写过"]})
    script = [ai_message("", look, nothing), ai_message("去井边。")]
    b = _book(tmp_path, LAMP, SCAR, "上一章。", model=ToolThinker(responses=[], script=script))
    b.write()
    first, then = b.model.asked("chapter_think")
    assert LAMP not in _section(first) and SCAR in _section(first)
    assert LAMP in then and "前文里没有搜到。" in then
    assert _section(b.model.calls[0][1]) == f"### 第 1 章 旧1\n{LAMP}\n\n### 第 2 章 旧2\n{SCAR}"


# ---- 先问再搜 ----


def test_it_asks_first_and_searches_with_the_questions(tmp_path, fake_embedder):
    """给它看的是大概：前面的剧情只有大概，上一章也是，设定每样一句话。"""
    b = _book(
        tmp_path, LAMP, SCAR, "上一章的正文。", recall_ask=asks("铜灯藏在哪里"), recall_check=asks("刀疤哪来的", "灯呢")
    )
    chapterstore.update_chapter(*b.at, b.ids[2], {"summary": "他们到了渡口"})
    builders.entry(tmp_path, b.nid, kinds.PLACE, "灰河渡", intro="两岸只有这一个渡口。", rules=["天黑不摆渡"])
    b.write()
    [before], [after] = b.model.asked("recall_ask"), b.model.asked("recall_check")
    assert "## 这一章要写的\n柳三娘露出刀疤" in before and "\n第 3 章：他们到了渡口" in before
    assert "- 灰河渡（" in before and "天黑不摆渡" not in before and "上一章的正文" not in before
    assert "左手接住了刀。" in after and "要看的正文" not in before
    assert fake_embedder.queries == ["铜灯藏在哪里", "刀疤哪来的", "灯呢"]
    assert LAMP in _section(b.model.asked("chapter_think")[0])
    assert SCAR in _section(b.model.asked("chapter_check")[0])


def test_at_most_four_questions(tmp_path, fake_embedder):
    b = _book(tmp_path, SCAR, "上一章。", recall_ask=asks(*"甲乙丙丁戊"), recall_check=asks())
    b.write()
    assert fake_embedder.queries == list("甲乙丙丁")


def test_nothing_to_ask_means_no_search(tmp_path, fake_embedder):
    b = _book(tmp_path, SCAR, "上一章。", recall_ask=asks(), recall_check=asks())
    assert b.write().state == "done"
    assert fake_embedder.queries == []
    assert _section(b.model.calls[0][1]) == _section(b.model.asked("chapter_check")[0]) == ""


@pytest.mark.parametrize("earlier", [(), ("上一章。",)])
def test_with_nothing_to_search_it_does_not_even_ask(tmp_path, earlier):
    b = _book(tmp_path, *earlier)
    assert b.write().state == "done"
    assert b.model.asked("recall_ask") == b.model.asked("recall_check") == []


def _broken_model(user):
    raise RuntimeError("额度用完了")


@pytest.mark.parametrize(("reply", "times"), [("想不出来", 2), ('{"问话": "一句"}', 2), (_broken_model, 1)])
def test_when_asking_fails_the_whole_text_is_searched(tmp_path, fake_embedder, reply, times):
    b = _book(tmp_path, SCAR, "上一章。", recall_ask=reply, recall_check=reply)
    assert b.write().state == "done"
    assert len(b.model.asked("recall_ask")) == len(b.model.asked("recall_check")) == times
    assert fake_embedder.queries == ["柳三娘露出刀疤", b.body(-1)]
    assert SCAR in _section(b.model.calls[0][1])


@pytest.mark.parametrize("role", ["recall_ask", "recall_check"])
def test_being_stopped_while_asking_stops_the_work(tmp_path, fake_embedder, role):
    b = _book(tmp_path, SCAR, "上一章。")

    def stopped_meanwhile(user):
        builders.stop_card(b.svc, b.nid, b.card)
        return asks("刀疤")

    b.model.sides[role] = stopped_meanwhile
    assert b.write().state == "stopped"
    assert b.model.asked("chapter_think" if role == "recall_ask" else "chapter_check") == []
    assert "刀疤" not in fake_embedder.queries


def test_the_questions_and_what_they_found_are_in_the_trace(tmp_path):
    b = _book(tmp_path, SCAR, "上一章。", recall_ask=asks("刀疤哪来的"), recall_check=asks())
    b.write()
    [file] = state.task_trace_files(tmp_path, b.nid)
    calls = {
        x["role"]: json.dumps(x, ensure_ascii=False) for x in state.read_trace(tmp_path, b.nid, file) if "role" in x
    }
    assert "刀疤哪来的" in calls["recall_ask"] and "recall_check" in calls
    text = json.dumps(state.read_trace(tmp_path, b.nid, file), ensure_ascii=False)
    assert "### 第 1 章 旧1" in text


@pytest.mark.parametrize("how", ["没接", "报错", "缓存坏了"])
def test_writing_goes_on_whatever_happens_to_the_search(tmp_path, fake_embedder, how):
    b = _book(tmp_path, SCAR, "上一章。")
    if how == "没接":
        index.clear_embedder()
    elif how == "报错":
        fake_embedder.fail = True
    else:
        (novels.novel_dir(tmp_path, b.nid) / vectors.CACHE_NAME).write_bytes(b"junk")
    done = b.write()
    assert done.state == "done" and done.done["error"] == ""
    assert SCAR in _section(b.model.calls[0][1])


class Cut(FakeChat):
    """写正文时出到第 cut_at 块断掉；-1 是不断。"""

    cut_at: int = -1

    def _stream(self, messages, stop=None, run_manager=None, **kwargs):
        for n, chunk in enumerate(super()._stream(messages, stop, run_manager, **kwargs)):
            if n == self.cut_at:
                raise RuntimeError("网断了")
            yield chunk


@pytest.mark.parametrize("cut_at", [0, 3])  # 一个字没出、写了一半
def test_going_on_after_a_break_uses_what_was_found_before(tmp_path, fake_embedder, cut_at):
    b = _book(tmp_path, SCAR, "上一章。", model=Cut(responses=[], cut_at=cut_at))
    b.model.refill(CHAPTER, "接着写。", UPDATE)
    broken = builders.write(b.svc, b.nid, b.card)
    assert broken.state == "failed" and len(fake_embedder.queries) == 1
    chapterstore.finish_chapter(*b.at, b.ids[0], "旧1", "改过了，再搜就是这一句。")
    b.model.cut_at = -1
    b.model.refill(CHAPTER if cut_at == 0 else "接着写。", UPDATE)
    done = _resume(b)
    assert done["state"] == "done", done
    assert _section(b.model.calls[-2][1]) == f"### 第 1 章 旧1\n{SCAR}"
    assert len(b.model.asked("chapter_think")) == 1 and len(fake_embedder.queries) == 2  # 多的一次是检查


def test_going_on_leaves_out_what_no_longer_comes_before(tmp_path, fake_embedder):
    """停下的时候删了一章，又把一章所在的卡挪到了后面。"""
    b = _book(tmp_path, LAMP, SCAR, "上一章。", model=Cut(responses=[], cut_at=0), story="柳三娘的刀疤和铜灯")
    moved = builders.card(tmp_path, b.nid)
    away = builders.chapter(tmp_path, b.nid, moved, "刀疤和铜灯都在挪走的这张卡里。", "挪走")
    shelf.move(tmp_path, b.nid, moved, before_id=b.card)
    b.model.refill(CHAPTER)
    assert builders.write(b.svc, b.nid, b.card).state == "failed"
    before = b.svc.jobs.read(b.nid, _broken(b)["id"])["detail"]["recalled"]
    assert [(x["chapter_no"], x["chapter_id"]) for x in before] == [(1, away), (2, b.ids[0]), (3, b.ids[1])]
    chapterstore.delete_chapter(*b.at, b.ids[0])
    shelf.move(tmp_path, b.nid, moved)
    b.model.cut_at = -1
    b.model.refill(CHAPTER, UPDATE)
    assert _resume(b)["state"] == "done"
    assert _section(b.model.calls[-2][1]) == f"### 第 1 章 旧2\n{SCAR}"


def test_passages_pile_up_to_fourteen_and_the_first_ones_stay(tmp_path):
    index.clear_embedder()
    names = "甲乙丙丁戊己庚辛壬癸子丑寅卯辰巳"
    bodies = [f"{x}号铜灯。" for x in names]
    b = _book(tmp_path, *bodies, "上一章。", story="去渡口")
    material = Material(*b.at, b.ids[-1])
    first = material.look_back([f"{x}号" for x in names[9:14]])
    kept = [x["text"] for x in material.recalled]
    assert kept == bodies[9:14] and "已经够了" not in first
    material.look_back([f"{x}号" for x in names[:3]])
    now = [x["text"] for x in material.recalled]
    assert set(kept) < set(now) and len(now) <= 14
    while len(material.recalled) < 14:
        last = material.look_back([f"{x}号" for x in names if f"{x}号铜灯。" not in _found(material)][:5])
    assert len(material.recalled) == 14 and set(kept) < set(_found(material))
    assert material.look_back(["甲号"]) == "前文已经够了，不再给你搜。照手上有的想。"
    assert last and len(material.recalled) == 14


def test_opening_a_chapter_by_number_says_why_when_it_cannot(tmp_path):
    b = _book(tmp_path, LAMP, SCAR, "上一章。", story="去渡口")
    material = Material(*b.at, b.ids[-1])
    assert material.look_back(["铜灯"], 1) == f"### 第 1 章 旧1\n{LAMP}"
    assert material.look_back(["铜灯"], 3) == "第 3 章就是上一章，材料里有全文。"
    for no in (4, 7, -1):
        assert material.look_back(["铜灯"], no) == f"没有第 {no} 章，或者还没写到。"
    assert [x["chapter_no"] for x in material.recalled] == [1]


def test_the_model_opens_a_chapter_by_number(tmp_path):
    index.clear_embedder()
    script = [ai_message("", ("look_back", {"words": ["铜灯"], "chapter": 1})), ai_message("去井边。")]
    script[0].tool_calls.append(
        {"name": "look_back", "args": {"words": ["铜灯"], "chapter": "哪一章"}, "id": "x", "type": "tool_call"}
    )
    b = _book(tmp_path, LAMP, "铜灯又亮了。", "上一章。", model=ToolThinker(responses=[], script=script))
    assert b.write().state == "done"
    assert _section(b.model.calls[0][1]) == f"### 第 1 章 旧1\n{LAMP}"


def test_when_only_some_fit_the_model_is_told_and_sees_only_those(tmp_path):
    index.clear_embedder()
    b = _book(tmp_path, *(f"{x}号铜灯。" for x in "甲乙丙"), "上一章。", story="去渡口")
    old = [{"chapter_id": b.ids[0], "chapter_no": 1, "title": "旧1", "nth": n, "text": f"以前的{n}"} for n in range(13)]
    material = Material(*b.at, b.ids[-1], recalled=old)
    said = material.look_back(["乙号", "丙号"])
    assert len(material.recalled) == 14 and said.count("### ") == 1 and "前文已经够了" in said


def test_pieces_of_one_chapter_stay_in_the_order_they_were_written(tmp_path):
    index.clear_embedder()
    b = _book(tmp_path, f"{LAMP}{'风' * 380}\n\n{SCAR}{'雨' * 380}", "上一章。", story="去渡口")
    material = Material(*b.at, b.ids[-1])
    material.look_back(["柳三娘左眉"])
    material.look_back(["井底"])
    assert [(x["nth"], x["text"][:3]) for x in material.recalled] == [(0, "岑野把"), (1, "柳三娘")]


def _found(material):
    return [x["text"] for x in material.recalled]


def test_a_failed_search_does_not_take_the_skills_away(tmp_path, tmp_path_factory, fake_embedder, monkeypatch):
    lib = tmp_path_factory.mktemp("lib")
    monkeypatch.setenv("SKILLS_DIR", str(lib))
    write_skill(lib, "刀疤怎么写", purpose="写伤疤")
    b = _book(tmp_path, SCAR, "上一章。")

    def only_skills(texts):
        if SCAR in texts:
            raise RuntimeError("断了")
        return fake_embedder.embed_documents(texts)

    index.set_embedder(only_skills, fake_embedder.embed_query, "fake")
    assert b.write().state == "done"
    [thought] = b.model.asked("chapter_think")
    assert "## 写作技巧" in thought and "刀疤怎么写" in thought and _section(thought)


def test_what_the_writer_read_in_the_passages_is_not_hushed_as_a_secret(tmp_path):
    told = flaw("左手接住了刀", text="灰河沉船淹死三十六人，数目写错了")
    b = _book(
        tmp_path, "他说，灰河沉船淹死三十六人。", "上一章。", story="又到灰河", chapter_check=[found(told), NO_PROBLEMS]
    )
    builders.entry(tmp_path, b.nid, kinds.SECRET, "沉船", intro="灰河沉船淹死三十六人")
    b.write()
    [asked] = b.model.asked("chapter_revise")
    assert "灰河沉船淹死三十六人，数目写错了" in asked and "只写看得见的动作" not in asked


def _broken(b):
    with novels.session(b.root, b.nid) as s:
        return store.broken(s, b.card, KIND)


def _resume(b):
    made = resume_writing(b.svc, b.nid, _broken(b)["id"])
    assert b.svc.jobs.wait(made["id"], 20)
    return b.svc.jobs.read(b.nid, made["id"])


def test_a_half_written_chapter_from_before_has_no_passages(tmp_path):
    b = _book(tmp_path, SCAR, "上一章。")
    chapterstore.write_chapter_partial(*b.at, "新", "写了一半。", chapter_id=b.ids[-1])
    chapterstore.update_chapter(*b.at, b.ids[-1], {"work": {"thought": "老打算", "looked": []}})
    assert b.write("接着写。", UPDATE, mode="continue", chapter_id=b.ids[-1]).state == "done"
    assert _section(b.model.calls[0][1]) == ""


def test_the_cache_is_not_part_of_the_book(tmp_path):
    b = _book(tmp_path, SCAR, "上一章。")
    done = b.write()
    cache = novels.novel_dir(tmp_path, b.nid) / vectors.CACHE_NAME
    assert cache.is_file() and [x["novel_id"] for x in novels.list_all(tmp_path)] == [b.nid]
    assert changes.undo(tmp_path, b.nid, done.done["change_id"])["done"]
    assert cache.is_file()
    cache.unlink()
    assert TestClient(create_app(b.svc)).get(f"/api/novels/{b.nid}").status_code == 200
