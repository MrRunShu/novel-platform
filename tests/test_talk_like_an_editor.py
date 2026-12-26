"""作者从「想开本新的」聊到写完一章，一共 32 句（真的这样聊过一遍，毛病都出在程序带的话上）。
聊天和读话的假模型照着当时的回；只查程序的事：该带给聊天 AI 的带没带，作者没点头的动没动。"""

import re

import builders
import fake_app
import fake_world
import pytest
from conftest import ai_message
from fake_story import Teller, new, thought
from fastapi.testclient import TestClient
from langchain_core.messages import HumanMessage, ToolMessage

from novel_platform import deduce
from novel_platform.storage import author_notes, chapterstore, deduction, novels, setting_view, timeline

HEAD = "## 这一轮要做的事"
FIRST = "在吗，想开本新的，还没想好写啥，就想写那种开着破车逃命的"
NEVER_SAID = "我没说要定这个啊，先放着"
IDEA = "主角我想让他是个修车的，那种闷头干活不爱说话的"
TWIST = "就第一个，修好的车鬼碰不了那个。不过睡一整天太惨了，改成睡两个钟头"
NO_END = "安全区那个我还是觉得别有，没有终点，一直开就完了"


def _part(kind, words, **more) -> dict:
    return {"kind": kind, "words": words, "sure": True, **more}


# 读话的模型把哪一句拆成什么；没列的句子当闲话
READ = {
    FIRST: [_part("answer", FIRST, slot="base", value="开着破车逃命")],
    f"{NEVER_SAID}。话说{IDEA}": [_part("his", NEVER_SAID, slot="end"), _part("idea", IDEA)],
    "下面这几个你觉得哪个好": [_part("ask", "下面这几个你觉得哪个好")],
    f"？？你自己给我出的你看不到？行吧，{TWIST}": [
        _part("answer", TWIST, slot="twist", choice="small:旧货", value="睡两个钟头")
    ],
    f"{NO_END}。还有印记是啥，听着好玄": [
        _part("change", NO_END, slot="end", choice="none", value="没有终点，一直在路上"),
        _part("ask", "还有印记是啥"),
    ],
    "行就这样，都要": [_part("answer", "行就这样，都要", slot="world_ok", choice="yes")],
    "主角你先写一个我看看，随便": [_part("leave", "主角你先写一个我看看，随便", slot="who")],
    "底牌那个随便，你定": [_part("leave", "底牌那个随便，你定", slot="last_resort")],
    "嗯行。你说老赵那辆皮卡要不要有个名字啊，我就爱给车起名": [
        _part("answer", "嗯行", slot="hero_ok", choice="yes"),
        _part("ask", "你说老赵那辆皮卡要不要有个名字啊"),
    ],
    "老黄好！就叫老黄，加上": [_part("work", "就叫老黄，加上")],
    "哈哈哈哈行。书名就末日修车铺吧，先这么叫着": [
        _part("answer", "书名就末日修车铺吧", slot="title", value="末日修车铺")
    ],
}


def _read(user: str, n: int) -> dict:
    said = user.split("## 作者这句话\n", 1)[1].split("\n\n上次输出", 1)[0].strip()
    parts = READ.get(said, [_part("off", said)])
    return {"parts": [x for x in parts if f"\n- {x.get('slot', '')}" in user]}


def _match(user: str, n: int) -> dict:
    return {"choice": "t:road", "genre": "", "why": "开着车逃命"}


class Talk:
    """作者和聊天 AI。say 说一句，reply 是编辑照着回的话，tools 是它先调的工具；返回这一句带给 AI 的全文。"""

    def __init__(self, root, monkeypatch) -> None:
        fake_app._calls.clear()
        ways = ("先修车，手上留一颗螺丝不拧紧", "把车钥匙扔了")
        oil = new("过路油", kind="规则", intro="过路口要交一桶油", hinders=True)
        fake_app._teller = Teller(
            {
                ("deduce_think", 1): thought("光头拿枪顶着他修车", 走向不同=True, ways=ways),
                ("deduce_think", 2): thought(
                    "车厢里有小孩哭", 走向不同=True, ways=("趁停车换人，抢回老黄先跑", "跟着走")
                ),
                ("deduce_think", 3): thought("路口要收过路油", 新东西=[oil]),
            },
            ends_at=4,
            hold_on=("deduce_think", 1),
        )
        monkeypatch.setitem(fake_world.REPLIES, "read_author", _read)
        monkeypatch.setitem(fake_world.REPLIES, "world_match", _match)
        monkeypatch.setitem(fake_world.REPLIES, "tidy_no", lambda user, n: {"question": "是嫌话绕，还是嫌他装？"})
        monkeypatch.setattr(fake_app, "chat_reply", self._chat)
        app, _ = fake_app.build(root)
        self.root, self.svc, self.client = root, app.state.service, TestClient(app)
        self.nid = self._post("/api/novels", {"title": ""})["novel_id"]
        self.url, self.sid, self.page = f"/api/novels/{self.nid}", "", "world"
        self.sid = self._post(f"{self.url}/chat-sessions", {"started_on": "world"})["id"]
        self.sent: list[list] = []  # 每次发给聊天模型的全部消息
        self.count = 0

    def _post(self, url: str, body: dict) -> dict:
        got = self.client.post(url, json=body, headers={"X-Chat-Session": getattr(self, "sid", "")})
        assert got.status_code == 200, f"{url} {got.text}"
        return got.json()

    def _chat(self, messages):
        self.sent.append(list(messages))
        if self.tools and not isinstance(messages[-1], ToolMessage):
            called = ai_message("", *self.tools)
            for n, call in enumerate(called.tool_calls):
                call["id"] = f"c{len(self.sent)}_{n}"
            return called
        return ai_message(self.reply)

    def say(self, text: str, reply: str, *tools, settle: bool = True) -> str:
        self.reply, self.tools, self.count = reply, tools, self.count + 1
        got = self.client.post(f"{self.url}/chat/{self.sid}", json={"page_scope": self.page, "text": text})
        assert got.status_code == 200 and "event: error" not in got.text, got.text
        results = [m.text for m in self.sent[-1] if isinstance(m, ToolMessage)][-len(tools) :] if tools else []
        assert not [x for x in results if x.startswith("失败")], results
        if settle:
            self.settle()
        return next(m.content for m in reversed(self.sent[-1]) if isinstance(m, HumanMessage))

    def settle(self) -> None:
        builders.finish_jobs(self.svc, self.nid)

    def inbox(self, kind: str = "") -> list[dict]:
        return [x for x in self.client.get(f"{self.url}/inbox").json() if x["id"].startswith(kind)]

    def click(self, item: dict, key: str) -> None:
        self._post(f"{self.url}/inbox/{item['id']}/act", {"key": key})
        self.settle()

    def slot(self, key: str) -> dict:
        """开书里这一格现在填的；还没问到的是空的。"""
        with novels.session(self.root, self.nid) as s:
            from novel_platform.storage.models import FormSlot

            return next(({"by": x.by, "value": x.value} for x in s.query(FormSlot) if x.key == key), {})

    def wishes(self) -> list[str]:
        """会带给 AI 的「作者说过的要求」。"""
        with novels.session(self.root, self.nid) as s:
            kinds = (author_notes.WANT, author_notes.NO, author_notes.KEEP)
            return [x.words for k in kinds for x in author_notes.alive(s, k) if x.origin == "said"]

    def names(self) -> list[str]:
        with novels.session(self.root, self.nid) as s:
            seen = setting_view.read(s, setting_view.AUTHOR, timeline.LATEST)
        return [x["name"] for x in (*seen.entries, *seen.people)]


def _to_do(heard: str) -> str:
    return heard.partition(HEAD)[2]


@pytest.fixture
def talk(tmp_path, monkeypatch):
    return Talk(tmp_path, monkeypatch)


def test_thirty_three_lines_with_an_author(talk):
    _opening_the_book(talk)
    _first_card(talk)
    _pushing(talk)
    _chapters_and_text(talk)
    assert talk.count == 33
    # 从头到尾一份系统提示词，历史只往后加
    assert len({request[0].content for request in talk.sent}) == 1
    for earlier, later in zip(talk.sent, talk.sent[1:]):
        assert [m.content for m in later[: len(earlier)]] == [m.content for m in earlier]
    # 最后三句说完又退回
    turns = [
        m["uuid"] for m in talk.client.get(f"{talk.url}/chat/{talk.sid}").json()["messages"] if m["role"] == "user"
    ]
    talk._post(f"{talk.url}/chat/{talk.sid}/rewind", {"uuid": turns[-3]})
    assert "欠他的他肯定要回来" not in talk.names()


def _opening_the_book(talk):
    heard = talk.say(FIRST, "在呢。开着破车逃命这个好写。")
    [question] = talk.inbox("open:")
    assert question["title"] == "车队的终点怎么定？" and "这一轮不要问问题" in _to_do(heard)

    # 聊自己的事：不换个问法催，更不替他定终点
    for text in ("哈哈对，我上周末自驾车半路抛锚，差点没给我冻死", "对对对就这个感觉！路过的车一辆都不停，气死我了"):
        heard = talk.say(text, "这段别浪费。")
        assert talk.inbox("open:") == [question] and talk.slot("end")["by"] == "" and talk.names() == []
        assert "你不要再问，也不要替他选" in _to_do(heard)

    talk.click(question, "skip")  # 这回他自己点了「你来定」
    assert talk.slot("end")["by"] == "ai" and talk.names()
    heard = talk.say(f"{NEVER_SAID}。话说{IDEA}", "行，这事先放着。")
    assert talk.slot("end")["by"] == "", "说了不要替他定，就清空"
    assert "「车队的终点怎么定？」他不要这么定，已经清空" in _to_do(heard)
    assert IDEA in talk.wishes() and not [x for x in talk.wishes() if "没说要定" in x]
    [question] = talk.inbox("open:")
    assert [x["key"] for x in question["options"]] == ["real", "none", "doubt"]  # 重新摆出来，让他自己挑
    talk.click(question, "real")

    # 他问眼前这几个选项：AI 看得到写的什么
    heard = talk.say("下面这几个你觉得哪个好", "第一个，跟修车沾边。")
    facing = talk.inbox("open:")[0]
    assert len(facing["options"]) == 4 and all(x["text"] in heard and x["effect"] in heard for x in facing["options"])
    talk.say(f"？？你自己给我出的你看不到？行吧，{TWIST}", "两个钟头好。")
    assert talk.slot("twist")["by"] == "picked"

    heard = talk.say(f"{NO_END}。还有印记是啥，听着好玄", "好，不要安全区。印记就是活命的疤。")
    assert talk.slot("end")["value"] == "没有终点，一直在路上"
    assert "他改了主意" in _to_do(heard) and "程序已经在照新的改，不用你动手" in _to_do(heard)

    heard = talk.say("行就这样，都要", "好，世界就按这个来。")
    assert "他点头了" in _to_do(heard) and "采纳" not in _to_do(heard)
    talk.say("主角你先写一个我看看，随便", "行，我先写一版。")
    resorts = talk.inbox("open:")[0]["options"]
    heard = talk.say("底牌那个随便，你定", "那就第一个。")
    assert talk.slot("last_resort")["by"] == "ai" and resorts[0]["text"] in _to_do(heard)  # 替他定了哪个，说得出来
    heard = talk.say("嗯行。你说老赵那辆皮卡要不要有个名字啊，我就爱给车起名", "要，叫老黄。")
    assert "他问了" in _to_do(heard) and "他点头了" in _to_do(heard)
    car = {"target": "物品与资源", "cells": {"name": "老黄", "intro": "那辆破皮卡"}, "summary": "加了老黄"}
    talk.say("老黄好！就叫老黄，加上", "老黄加上了。", ("save_setting", car))
    assert "老黄" in talk.names()
    talk.titled = talk.say("哈哈哈哈行。书名就末日修车铺吧，先这么叫着", "行，先用着。")
    assert (
        novels.get_meta(talk.root, talk.nid)["title"] == "末日修车铺" and talk.svc.opening.look(talk.nid)["step"] == ""
    )


def _first_card(talk):
    card = {"text": "# 加油站的枪\n\n## 核心\n修好那一刻最危险"}
    heard = talk.say("来第一张故事卡吧，就写他在加油站被人堵了", "卡建好了。", ("create_card", card))
    told = [x for x in (talk.titled, heard) if "世界观和主角都定好了" in x]
    assert len(told) == 1, "程序刚做完的，AI 要知道，只说一次"
    [card_id] = [x["id"] for x in talk.client.get(f"{talk.url}/shelf").json()]
    talk.card, talk.page = card_id, f"card:{card_id}"
    heard = talk.say("推吧", "推到哪算完，我先说一个：他开着老黄跑掉。你觉得对，我就开始推。")
    assert "世界观和主角都定好了" not in heard  # 说过一次就不再说


def _pushing(talk):
    aims = {"opening": "枪顶上来了", "ending": "他开着老黄跑掉，丢了工具箱", "pace": "紧张"}
    talk.say("行，不过别让他跑得太轻松，丢点啥", "开始推了。", ("start_push", aims), settle=False)
    assert fake_app._teller.reached.wait(20)

    # 推着的时候闲聊，不会变成剧情要求
    heard = talk.say("哈哈我先去点个外卖，你慢慢弄", "去吧，点个热的。", settle=False)
    assert "用 tell_push 转过去" in _to_do(heard)
    assert deduce.look(talk.svc, talk.nid, talk.card)["run"]["said"] == []
    fake_app._teller.release.set()
    talk.settle()

    [fork] = talk.inbox("ask:")
    heard = talk.say("外卖到了。诶怎么还有小孩哭，哪来的小孩", "还没写死。")
    assert talk.inbox("ask:") == [fork] and all(x["text"] in heard for x in fork["options"])
    said = "那肯定得留个螺丝不给他拧紧啊，老实人也有脾气"
    key = fork["options"][0]["key"]
    talk.say(said, "螺丝那条好。", ("tell_push", {"words": "留个螺丝不给他拧紧", "key": key}))

    # 停在第 2 步时问前面的事：前面推好的都带着
    [fork] = talk.inbox("ask:")
    heard = talk.say("等会儿，前面那颗螺丝是哪个轮子来着，会不会翻车啊", "还没写是哪个。")
    assert "推好的剧情" in heard and "手上留一颗螺丝不拧紧" in heard and talk.inbox("ask:") == [fork]
    talk.say("第一个", "就这么定。")
    [rule] = talk.inbox("ask:")
    assert rule["id"] != fork["id"] and "过路油" in rule["title"]

    # 「好」后面带了别的话，不算答应
    heard = talk.say("好，先放着，我接个电话", "去接，这条先留着。")
    assert talk.inbox("ask:") == [rule] and "你不能替他答" in _to_do(heard)
    for _ in range(8):  # 他自己一件件点
        if not (waiting := talk.inbox("ask:")):
            break
        talk.click(waiting[0], waiting[0]["options"][0]["key"] if waiting[0]["type"] == "question" else "yes")
    assert deduce.look(talk.svc, talk.nid, talk.card)["run"]["account"]
    with novels.session(talk.root, talk.nid) as s:
        assert deduction.aims(s, talk.card)["endpoint"] == aims["ending"]

    heard = talk.say("我看完了，桥洞那段有点水，躲一下就过去了？没劲。你觉得咋整", "让他主动一把。")
    assert "他点了：" in heard and "推演「加油站的枪」推完了" in heard and "推好的剧情" in heard
    steps = talk.client.get(f"{talk.url}/cards/{talk.card}/route").json()["steps"]
    change = {"step": f"step:{steps[-1]['id']}", "choice": "把趴窝的车打着，推下坡引开人", "why": "没劲"}
    talk.say("可以可以，就这么改。对了那小孩后面得用上，别忘了", "这一步正在改。", ("reroute", change))
    for item in talk.inbox("ask:"):
        talk.click(item, "ignore" if item["type"] == "question" else "yes")


def _chapters_and_text(talk):
    note = ("note_author", {"kind": "以后用", "words": "那小孩后面得用上"})
    talk.say("分章分章。我说那小孩后面得用上你记住没", "开始分章了。那小孩我记着呢。", note, ("split_chapters", {}))
    heard = talk.say("写吧，先写一章我瞅瞅", "第一章开写了。", ("write_chapter", {}))
    assert "- 以后用：那小孩后面得用上" in heard and "分好章了" in heard
    index = chapterstore.chapter_index(talk.root, talk.nid, talk.card)
    assert [x["status"] for x in index].count(chapterstore.DONE) == 1
    chapter = index[0]["id"]

    def body() -> str:
        return chapterstore.read_chapter(talk.root, talk.nid, chapter)["body"]

    before = body()
    first = before.split("\n\n")[0]
    line = re.match(r"[^。]+。", first)[0]
    remark = {"chapter": f"chapter:{chapter}", "sentence": line, "opinion": "直来直去"}
    talk.say(
        "还行！就是光头那句太绕了，装啥呢。以后坏人别耍嘴皮子",
        "那句是绕，正在改。",
        ("note_author", {"kind": "写得不好", "words": "以后坏人别耍嘴皮子"}),
        ("revise_text", {"remarks": [remark]}),
    )
    [revised] = talk.inbox("rework:")
    assert body() == before, "他没点，正文就不动"
    heard = talk.say("改成啥样了？行的话就用", "改直了，你点采用就换。")
    assert revised["diff"][0]["before"] in heard and revised["diff"][0]["after"] in heard
    talk.click(revised, "yes")
    assert body() != before

    heard = talk.say("算了算了，还是原来那句吧，改回去", "好，我给你换回来。")
    assert f"他点了：{revised['title']} → 采用" in heard
    back = {"ref": f"chapter:{chapter}", "new_text": f"# 章\n\n{before}", "summary": "换回原来那句"}
    heard = talk.say("我已经点了啊大哥", "换回来了。", ("edit_content", back))
    assert "→ 采用" not in heard and body().strip() == before.strip()
    for item in talk.inbox("others:"):
        assert item["groups"], "换回去了，照改过的样子得来的就不再问"

    talk.say("嗯。话说回来，一直没有终点，读者会不会看腻啊", "会，给他一件一直没办成的事。")
    names = talk.names()
    talk.say("嗯有点意思，我再想想", "那先搁着。")
    assert talk.names() == names
    creed = {"target": "日常与社会运转", "cells": {"name": "欠他的他肯定要回来"}, "summary": "加了一条"}
    talk.say("老赵加一条，他谁的车都修，但是欠他的他肯定要回来", "改好了。", ("save_setting", creed))
    assert "欠他的他肯定要回来" in talk.names()
