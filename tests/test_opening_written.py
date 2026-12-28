"""开书写进书里的东西干不干净：中文里夹了英文单词的请它改一次、改不好也不卡住；主角的本事、东西各是单独一项。"""

import json

import pytest
from skill_kit import NoSkills
from test_opening import HERO, Run, _to_twist, edit

from novel_platform.errors import AgentOutputError
from novel_platform.storage import setting_edit
from novel_platform.world import build, hero, library, sheet, twist
from novel_platform.world.plain import english_in


def test_only_words_set_among_chinese_that_nobody_gave_it_count():
    reply = {
        "name": "精灵 lords 的议会",
        "ops": [{"op": "edit", "id": "e1", "intro": "他用 Excalibur 和 NPC 打牌，e12 级，Lv3，A 级"}],
        "links": ["lords"],
        "list": ["lords坐在王座上", "all in english"],
    }
    told = json.dumps(reply, ensure_ascii=False)
    assert english_in(told, "") == ["lords", "Excalibur"]
    assert english_in(told, "他说剑叫 excalibur") == ["lords"]
    assert english_in("不是 json lords", "") == []


def _rewritten(tmp_path, *intros):
    """改一次世界，模型依次写成 intros；空的是回了坏的格式。返回 (收下的那一句, 问了几次, 最后一次问的)。"""
    run = Run(tmp_path)
    build.lay(tmp_path, run.nid, {"地点": _place()})
    left = iter(intros)

    def reply(text):
        intro = next(left)
        return {"ops": [edit(text, "议会", intro=intro)]} if intro else "坏的"

    run.ai.replies["world_rewrite"] = reply
    with run.session() as s:
        got = twist.rewrite(run.ai, "作者说：剑叫 Excalibur", sheet.Sheet(s), ["换个说法"], "small", offer=NoSkills())
    asked = run.ai.asked("world_rewrite")
    return got["ops"][0]["intro"], len(asked), asked[-1]


def _place():
    entries = {"地点": [library.TemplateEntry(name="议会", intro="一句话")]}
    return library.Template(id="", name="", entries=entries)


def test_it_is_asked_once_to_put_english_into_chinese(tmp_path):
    kept, times, asked = _rewritten(tmp_path, "精灵 lords 的议会", "精灵领主的议会")
    assert (kept, times) == ("精灵领主的议会", 2) and "夹了英文单词：lords" in asked


@pytest.mark.parametrize("second", ["精灵 lords 的会", ""])
def test_still_english_or_worse_does_not_stop_the_work(tmp_path, second):
    kept, times, _ = _rewritten(tmp_path, "精灵 lords 的议会", second)
    assert (kept, times) == (second or "精灵 lords 的议会", 2)


def test_a_word_the_author_used_is_fine(tmp_path):
    assert _rewritten(tmp_path, "放着 Excalibur 的议会")[1] == 1


def test_a_bad_reply_first_and_english_after_is_taken(tmp_path):
    assert _rewritten(tmp_path, "", "精灵 lords 的议会")[:2] == ("精灵 lords 的议会", 2)


def test_two_bad_replies_still_say_so(tmp_path):
    with pytest.raises(AgentOutputError):
        _rewritten(tmp_path, "", "")


def test_a_hero_with_english_is_asked_again_too(tmp_path):
    run = Run(tmp_path)
    bad = {**HERO, "hero": {**HERO["hero"], "identity": "铜级 adventurer 冒险者"}}
    replies = iter([bad, HERO])
    run.ai.replies["hero"] = lambda t: next(replies)
    with run.session() as s:
        cast = hero.write(run.ai, "", sheet.Sheet(s), offer=NoSkills())
    assert cast.hero.identity == "铜级冒险者" and "adventurer" in run.ai.asked("hero")[1]


def test_what_he_carries_is_an_item_of_its_own_and_can_be_taken_away_alone(tmp_path):
    run = Run(tmp_path)
    things = [{"name": "旧铜剑", "note": "豁了口"}, {"name": "修钟"}]
    run.ai.replies["hero"] = {**HERO, "hero": {**HERO["hero"], "things": things}}
    _to_twist(run)
    run.pick("classic")
    [who] = [p for p in run.view().people if p["tier"] == "主角"]
    [sword] = [x for x in who["items"] if x["name"] == "旧铜剑"]
    assert (sword["column"], sword["note"], [x["name"] for x in who["items"]].count("修钟")) == ("资源", "豁了口", 1)
    with run.session() as s:
        setting_edit.reject(s, sword["id"])
    [who] = [p for p in run.view().people if p["tier"] == "主角"]
    assert "铜剑" not in json.dumps(who, ensure_ascii=False)
