"""开书时用上作者装的 Skill：想点子、搭世界、改世界、写主角都带着；没开着的就一字不差；用了谁在卡上看得到。
另外：主角还没写好时，设定里不写他的名字。"""

import json
from types import SimpleNamespace

from conftest import ai_message
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import Field
from skill_kit import install
from test_opening import AI, HERO, ROLES, SMALL, Run, usual

from novel_platform.api import opening_asks
from novel_platform.chat.reports import report_of
from novel_platform.llm.client import load_prompt
from novel_platform.storage import author_notes, characters
from novel_platform.userskills import chosen
from novel_platform.world import opening, sheet
from novel_platform.world.steps import SCRATCH

READ = "read_skill"
WITH = {"world_base", "twist_ideas", "idea_review", "world_rewrite", "world_check", "hero", "slot_options", "book_titles"}


class Reader(AI):
    """takes 里的角色先取这几份全文，再照常回答。sent 是每次收到的 (哪件活, 除系统提示词外的全部文字)。"""

    takes: dict = Field(default_factory=dict)  # {提示词名: [每次取谁, …]}
    sent: list = Field(default_factory=list)
    bound: list = Field(default_factory=list)

    def bind_tools(self, tools, **kwargs):
        self.bound.append(tuple(x.name for x in tools))
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        role = next(r for r in ROLES if messages[0].content == load_prompt(r))
        self.sent.append((role, "\n".join(str(m.content) for m in messages[1:])))
        if names := self.takes.get(role):
            return ChatResult(generations=[ChatGeneration(message=ai_message("", (READ, {"name": names.pop(0)})))])
        return super()._generate(messages[:2], stop, run_manager, **kwargs)

    def got(self, role) -> list[str]:
        return [text for r, text in self.sent if r == role]


def reader(takes=None, **replies) -> Reader:
    return Reader(responses=[""], replies=usual(**replies).replies, takes=takes or {})


def begin(root, ai, *skills, on=True) -> Run:
    run = Run(root, ai)
    for name in skills:
        install(SimpleNamespace(skills=run.skills), name, on=on)
    return run


def shown(run) -> dict:
    """问他的那张卡上另带的。"""
    return opening_asks.more(_service(run), run.nid, run.now["question"]["question"]["ask_id"])


def _service(run):
    return SimpleNamespace(root=run.root, opening=run.opening)


def to_twist(run):
    run.do("use", "jp")
    return run.pick("one")


def to_world_ok(run):
    to_twist(run)
    return run.pick("small:雷")


def all_the_way(root, skills, on) -> Reader:
    """照模板、从零各开一本，都交给 AI。"""
    ai = reader()
    first = begin(root / "a", ai, *skills, on=on)
    first.do("use", "jp")
    first.do("set_mode", "auto")
    second = begin(root / "b", ai, *skills, on=on)
    second.do("start")
    second.pick(SCRATCH)
    second.do("set_mode", "auto")
    assert first.now["step"] == second.now["step"] == ""
    return ai


def test_with_none_turned_on_everything_sent_is_word_for_word_the_same(tmp_path):
    bare, off = all_the_way(tmp_path / "1", [], True), all_the_way(tmp_path / "2", ["听雪"], False)
    assert bare.sent == off.sent
    assert bare.bound == off.bound == []
    on = all_the_way(tmp_path / "3", ["听雪"], True)
    assert {role for role, text in on.sent if "Skill" in text} == WITH
    assert set(on.bound) == {(READ,)}


def test_each_card_says_which_were_used_and_still_does_after_a_restart(tmp_path):
    ai = reader({"twist_ideas": ["听雪"], "world_rewrite": ["观火"]})
    run = begin(tmp_path, ai, "听雪", "观火")
    to_twist(run)
    assert shown(run)["skills"] == ["听雪"]
    assert shown(run)["options"]
    assert "听雪的全文" in ai.got("twist_ideas")[1]
    run.pick("small:雷")
    run.boot()
    assert shown(run)["skills"] == ["听雪", "观火"]
    assert shown(run)["details"]
    run.pick("yes")
    run.pick("o1")
    assert run.now["step"] == "hero_ok"
    assert shown(run)["skills"] == ["听雪", "观火"]  # 前面翻过的归这本书，写主角时两份全文都在
    [asked] = ai.got("hero")
    assert "听雪的全文" in asked and "观火的全文" in asked
    run.pick("yes")
    now = run.pick("none")
    assert now["step"] == ""
    assert report_of(_service(run), run.nid, {**now["job"], "kind": opening.KIND})["skills"] == ["听雪", "观火"]


def test_none_used_leaves_the_card_as_it_was(tmp_path):
    run = begin(tmp_path, reader(), "听雪")
    to_world_ok(run)
    assert "skills" not in shown(run)
    assert run.now["report"]["skills"] == []


def test_what_a_change_he_asked_for_used_is_told_when_asked_again(tmp_path):
    ai = reader()
    run = begin(tmp_path, ai, "听雪", "观火")
    to_world_ok(run)
    ai.takes["world_rewrite"] = ["观火"]
    run.pick(text="魔王要会下棋")
    assert run.now["step"] == "world_ok"
    assert shown(run)["skills"] == ["观火"]
    run.pick("yes")
    run.pick("o1")
    ai.takes["hero"] = ["听雪"]
    run.pick(text="主角话多一点")
    assert run.now["step"] == "hero_ok"
    assert shown(run)["skills"] == ["观火", "听雪"]


def test_a_world_made_over_forgets_what_the_old_one_used(tmp_path):
    run = begin(tmp_path, reader({"world_rewrite": ["观火"]}), "观火")
    to_world_ok(run)
    assert shown(run)["skills"] == ["观火"]
    run.book_skills.drop(run.nid, run.skills.named("观火")["id"])
    run.do("revise", "twist", option="small:欠条")
    assert run.now["step"] == "world_ok"
    assert "skills" not in shown(run)


def test_other_ideas_he_asked_for_say_so_too(tmp_path):
    ai = reader()
    run = begin(tmp_path, ai, "听雪")
    to_twist(run)
    ai.takes["twist_ideas"] = ["听雪"]
    new = [{**SMALL, "name": "风", "one": "主角只会一招风。"}, {**SMALL, "name": "账", "one": "主角管账。"}]
    ai.replies["twist_ideas"] = {"ideas": new}
    run.do("said", "都不要")
    assert run.now["step"] == "twist"
    assert shown(run)["skills"] == ["听雪"]


def test_a_badly_formed_reply_is_asked_again_with_what_was_taken(tmp_path):
    replies = iter(["不是 JSON", json.dumps(HERO, ensure_ascii=False)])
    ai = reader({"hero": ["听雪"]}, hero=lambda t: next(replies))
    run = begin(tmp_path, ai, "听雪")
    to_world_ok(run)
    run.pick("yes")
    again = ai.got("hero")[-1]
    assert all(x in again for x in ("不是 JSON", "上次取过的写作方法", "听雪的全文"))
    assert shown(run)["skills"] == ["听雪"]


def test_the_one_he_named_is_used_where_something_is_written(tmp_path):
    ai = reader()
    run = begin(tmp_path, ai, "听雪", "观火")
    to_twist(run)
    named = next(x for x in run.skills.listing() if x["name"] == "观火")
    with chosen.scope([{"id": named["id"], "name": "观火"}]):
        run.pick("small:雷")
    [asked] = ai.got("world_rewrite")
    assert "作者指定这一次用它" in asked
    assert "观火的全文" in asked
    assert {role for role, text in ai.sent if "Skill" in text} <= WITH
    assert shown(run)["skills"] == ["观火"]


# ---- 搭世界时主角的名字 ----


def test_the_world_only_says_the_hero_until_he_is_written(tmp_path):
    assert all("只叫「主角」" in load_prompt(name) for name in ("world_rewrite", "world_base"))
    ai = reader()
    run = begin(tmp_path, ai)
    with run.session() as s:
        author_notes.add(s, author_notes.WANT, "主角叫阿岚，嘴硬")
    to_twist(run)
    [asked] = ai.got("world_rewrite")
    assert "主角叫阿岚" in asked
    assert "## 主角\n" not in asked
    run.pick("yes")
    assert "主角叫阿岚" in ai.got("hero")[0]  # 写主角那一步还看得到
    with run.session() as s:
        assert sheet.Sheet(s).about_hero() == "## 主角\n已经写好了：阿岚"


def test_once_he_is_written_his_name_is_given(tmp_path):
    ai = reader()
    run = begin(tmp_path, ai)
    with run.session() as s:
        characters.create(s, "陆九", tier="主角")
    to_world_ok(run)
    assert "## 主角\n已经写好了：陆九" in ai.got("world_rewrite")[0]


def test_a_skill_that_fits_the_template_is_laid_open_not_just_listed(tmp_path):
    """分类和模板的大类对得上的，全文直接给，不等 AI 自己来取，也算用上了，从此归这本书；对不上的照旧只列名字。"""
    ai = reader(world_match={"choice": "t:jp"})
    run = begin(tmp_path, ai, "写法甲", "写法乙")
    first, second = run.skills.enabled()
    run.skills.edit(first["id"], category="西幻")
    run.do("use", "jp")
    run.pick("one")
    run.pick("small:雷")
    [sent] = ai.got("world_rewrite")
    whole = run.skills.get(first["id"])["body"].strip().splitlines()[-1]
    assert whole in sent and f"- {second['name']}：" in sent and f"{second['name']}的全文" not in sent
    assert [(x["name"], x["by"]) for x in run.book_skills.listing(run.nid)] == [(first["name"], "auto")]
    assert first["name"] in str(shown(run))
