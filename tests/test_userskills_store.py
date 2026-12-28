"""装好的 Skill 存得住：装、改、关、同名替换、重开，写到一半断了，清单坏了。"""

import json

import pytest

from novel_platform.errors import Conflict, InvalidInput, NotFound
from novel_platform.userskills import recommended, store
from novel_platform.userskills.reading import Found
from novel_platform.userskills.store import Shelf


@pytest.fixture
def root(tmp_path):
    return tmp_path / "我的Skill"


@pytest.fixture
def shelf(root):
    return Shelf(root)


def put(shelf, name="听雪", body="旧的", category="", **kw):
    return shelf.add(Found(name, "写打斗", body, **kw), "写打斗", category, "听雪.zip")


def test_nothing_is_written_until_something_is_added(shelf, root):
    assert (shelf.listing(), shelf.categories(), root.exists()) == ([], [], False)


def test_what_is_added_is_there_after_reopening(shelf, root):
    made = put(shelf, files={"references/刀法.md": "快"}, programs=["run.py"], category="玄幻")
    assert made == {
        "id": made["id"],
        "name": "听雪",
        "when": "写打斗",
        "category": "玄幻",
        "use": "全程",
        "on": True,
        "from_where": "听雪.zip",
    }
    again = Shelf(root)
    assert again.listing() == [made]
    more = {"body": "旧的", "files": ["references/刀法.md"], "programs": ["run.py"], "license": ""}
    assert again.get(made["id"]) == {**made, **more}
    assert again.text(made["id"], "references/刀法.md") == "快"
    with pytest.raises(NotFound, match="有的是：references/刀法.md"):
        again.text(made["id"], "../清单.json")


def test_editing_turning_off_and_removing(shelf, root):
    made = put(shelf, files={"例.md": "例"})
    shelf.edit(made["id"], name="观火", when="写群像", body="---\n改过的", category="  我的 ")
    shelf.turn(made["id"], False)
    found = Shelf(root).get(made["id"])
    assert (found["name"], found["when"], found["body"]) == ("观火", "写群像", "---\n改过的")
    assert (found["category"], found["on"], found["files"]) == ("我的", False, ["例.md"])
    assert shelf.text(made["id"], "例.md") == "例" and shelf.enabled() == []
    assert len([x for x in root.iterdir() if x.is_dir()]) == 1  # 旧的那一份没有留着占地方
    shelf.edit(made["id"], category="")
    assert shelf.categories() == ["未分类"]
    shelf.remove(made["id"])
    assert shelf.listing() == [] and [x.name for x in root.iterdir()] == ["清单.json"]
    with pytest.raises(NotFound):
        shelf.get(made["id"])


def test_the_same_name_replaces_and_keeps_the_switch_and_category(shelf):
    old = put(shelf, category="玄幻")
    put(shelf, "观火")
    shelf.turn(old["id"], False)
    new = put(shelf, body="新的")
    assert (new["id"], new["on"], new["category"]) == (old["id"], False, "玄幻")
    assert [x["name"] for x in shelf.listing()] == ["听雪", "观火"] and shelf.get(old["id"])["body"] == "新的"
    with pytest.raises(Conflict, match="已经有一个叫「观火」"):
        shelf.edit(old["id"], name="观火")


def test_what_is_missing_or_too_long_is_refused(shelf, root):
    with pytest.raises(InvalidInput, match="还没写什么时候用"):
        shelf.add(Found("听雪", "", "正文"), " ")
    with pytest.raises(InvalidInput, match="最多 120 字"):
        shelf.add(Found("听雪", "", "正文"), "长" * 121)
    assert not root.exists()
    made = put(shelf)
    with pytest.raises(InvalidInput, match="没有内容"):
        shelf.edit(made["id"], body=" ")


def test_a_write_that_breaks_halfway_leaves_the_old_one(shelf, root, monkeypatch):
    made = put(shelf)
    real, seen = store.write_text, []

    def broken(path, text, **kw):
        seen.append(path.name)
        if path.name == "清单.json":
            raise OSError(28, "磁盘满了")
        real(path, text, **kw)

    monkeypatch.setattr(store, "write_text", broken)
    with pytest.raises(InvalidInput, match="没存成"):
        put(shelf, body="新的")
    assert seen == ["清单.json"]  # 内容都写好了，断在换清单这一步
    assert Shelf(root).get(made["id"])["body"] == "旧的"
    assert len([x for x in root.iterdir() if x.is_dir()]) == 1


@pytest.mark.parametrize("text", ["{坏的", '{"skills": [{"name": "听雪"}]}', '{"多的": 1}'])
def test_a_broken_list_is_said_and_never_wiped(shelf, root, text):
    made = put(shelf)
    (root / "清单.json").write_text(text, encoding="utf-8")
    for act in (shelf.listing, shelf.categories, lambda: put(shelf, "观火"), lambda: shelf.turn(made["id"], False)):
        with pytest.raises(InvalidInput, match="清单坏了.*清单.json"):
            act()
    assert (root / "清单.json").read_text(encoding="utf-8") == text


def test_a_missing_file_is_said(shelf, root):
    made = put(shelf)
    next(root.rglob("SKILL.md")).unlink()
    with pytest.raises(InvalidInput, match="「听雪」的文件读不了"):
        shelf.get(made["id"])


def test_categories_are_the_ones_in_use_in_a_fixed_order(shelf):
    for name, category in (("一", "我的"), ("二", ""), ("三", "仙侠"), ("四", "通用")):
        put(shelf, name, category=category)
    assert shelf.categories() == ["通用", "仙侠", "我的", "未分类"]
    assert store.builtin_categories()[0] == "通用" and "我的模板" not in store.builtin_categories()


def test_picking_one_that_cannot_be_used_says_why(shelf):
    made = put(shelf)
    shelf.edit(made["id"], name="观火")
    assert shelf.pick(made["id"], "听雪") == {"id": made["id"], "name": "观火"}
    shelf.turn(made["id"], False)
    with pytest.raises(InvalidInput, match="「观火」停用着"):
        shelf.pick(made["id"])
    shelf.remove(made["id"])
    with pytest.raises(InvalidInput, match="「观火」已经删掉了"):
        shelf.pick(made["id"], "观火")


def test_the_original_stays_through_edits_and_goes_when_it_is_replaced(shelf, root):
    made = put(shelf, kept={"SKILL.md": b"raw\r\n", "外面第1层/LICENSE": b"MIT"}, license="MIT", files={"例.md": "例"})
    shelf.edit(made["id"], body="改过的")
    [kept] = root.rglob("原件")
    assert (kept / "SKILL.md").read_bytes() == b"raw\r\n" and (kept / "外面第1层/LICENSE").read_bytes() == b"MIT"
    found = shelf.get(made["id"])
    assert (found["body"], found["license"], found["files"]) == ("改过的", "MIT", ["例.md"])
    put(shelf, body="新的")
    assert list(root.rglob("原件")) == [] and shelf.get(made["id"])["license"] == ""


def test_the_word_for_every_category_cannot_be_one(shelf):
    made = put(shelf)
    with pytest.raises(InvalidInput, match="不能当分类的名字"):
        shelf.edit(made["id"], category=" 全部 ")
    assert shelf.edit(made["id"], category="未分类")["category"] == "未分类"


def test_where_it_is_used_is_kept_and_an_old_list_without_it_counts_as_everywhere(shelf, root):
    made = put(shelf)
    assert shelf.edit(made["id"], use="改文字")["use"] == "改文字"
    assert put(shelf, body="新的")["use"] == "改文字"  # 换了一份，他定过的留着
    with pytest.raises(InvalidInput, match="用在哪只能是"):
        shelf.edit(made["id"], use="随便")
    path = root / "清单.json"
    path.write_text(path.read_text(encoding="utf-8").replace('"use": "改文字",', ""), encoding="utf-8")
    assert Shelf(root).get(made["id"])["use"] == "全程"


@pytest.fixture
def before(shelf, root):
    """像以前的软件那样装上一个：清单里没有「用在哪」。返回重开以后读到的那一项。"""

    def add(name, from_where=recommended.FROM):
        made = shelf.add(Found(name, "写的时候", "正文"), "写的时候", "通用", from_where)
        path = root / "清单.json"
        rows = json.loads(path.read_text(encoding="utf-8"))
        for row in rows["skills"]:
            if row["id"] == made["id"]:
                del row["use"]
        path.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
        return Shelf(root).get(made["id"])

    return add


def test_a_recommended_one_added_before_takes_where_it_is_used_from_the_one_we_ship(before):
    for x in recommended.listing():
        assert before(x["name"])["use"] == x["use"], x["name"]


def test_only_a_recommended_one_with_the_same_name_does(before):
    assert before("去AI味", "去AI味.zip")["use"] == "全程"
    assert before("我改过名的")["use"] == "全程"


def test_where_he_put_a_recommended_one_stands(before, root):
    made = before("去AI味")
    Shelf(root).edit(made["id"], use="全程")
    assert Shelf(root).get(made["id"])["use"] == "全程"


def test_what_was_filled_in_is_kept_by_the_next_change(before, root):
    made = before("去AI味")
    Shelf(root).edit(made["id"], name="去腔")
    assert Shelf(root).get(made["id"])["use"] == "改文字"
