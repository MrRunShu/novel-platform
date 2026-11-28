"""规划被校验打回重问时的进度：ask 的 on_retry、Service 的进程内重问次数、状态接口。模型一律是假的。"""

import pytest
from conftest import GUIDE, PLAN_GUIDE, FakeChat, plan_reply
from fastapi.testclient import TestClient
from pydantic import Field

from novel_platform.app import create_app
from novel_platform.errors import AgentOutputError, LLMError
from novel_platform.llm.client import ask
from novel_platform.service import Service
from novel_platform.storage import plan

BAD = "这不是规划"


def _parse(reply: str) -> str:
    if reply != "好":
        raise AgentOutputError("不合格")
    return reply


def test_ask_calls_on_retry_with_the_retry_number():
    seen = []
    model = FakeChat(responses=["坏", "坏", "好"])
    assert ask(model, "plan_chapters", "u", _parse, format_retries=2, on_retry=seen.append) == "好"
    assert seen == [1, 2]


def test_ask_does_not_call_on_retry_when_the_first_reply_is_fine_or_when_giving_up():
    seen = []
    assert ask(FakeChat(responses=["好"]), "plan_chapters", "u", _parse, format_retries=2, on_retry=seen.append) == "好"
    assert seen == []
    with pytest.raises(AgentOutputError):
        ask(FakeChat(responses=["坏", "坏"]), "plan_chapters", "u", _parse, format_retries=1, on_retry=seen.append)
    assert seen == [1]  # 最后一次失败直接抛，不算又一次重问


class _Spy(FakeChat):
    """每次被问时记下 service 此刻报告的重问次数。"""

    seen: list = Field(default_factory=list)
    probe: object = None

    def _call(self, messages, stop=None, run_manager=None, **kwargs):
        self.seen.append(self.probe())
        return super()._call(messages, stop, run_manager, **kwargs)


def _book(tmp_path, responses):
    holder = {}
    model = _Spy(responses=list(responses), probe=lambda: holder["svc"].plan_retry(holder["nid"], holder["card"]))
    svc = Service(tmp_path, lambda: model, GUIDE, plan_guide=PLAN_GUIDE)
    nid = svc.create_novel("书")
    vol = plan.first_volume(tmp_path, nid)
    card = plan.new_card_id(tmp_path, nid)
    plan.add_card(tmp_path, nid, card, "开头", "# 入山\n\n主角入山拜师", volume=vol)
    holder.update(svc=svc, nid=nid, card=card)
    return svc, nid, vol, card, model


def test_status_shows_the_retry_during_the_re_ask_and_resets_after(tmp_path):
    svc, nid, vol, card, model = _book(tmp_path, [BAD, plan_reply(3)])
    assert svc.plan_card_chapters(nid, vol, card)["chapters"] == 3
    assert model.seen == [0, 1]  # 第二次问的时候已经报告"第 1 次重问"
    assert svc.plan_retry(nid, card) == 0


def test_status_resets_after_a_failed_planning(tmp_path):
    svc, nid, vol, card, model = _book(tmp_path, [BAD, BAD, BAD])
    with pytest.raises((AgentOutputError, LLMError)):
        svc.plan_card_chapters(nid, vol, card)
    assert model.seen == [0, 1, 2]
    assert svc.plan_retry(nid, card) == 0


def test_status_endpoint_shape(tmp_path):
    svc, nid, vol, card, _ = _book(tmp_path, [plan_reply(3)])
    client = TestClient(create_app(svc))
    url = f"/api/novels/{nid}/volumes/{vol}/cards/{card}/plan/status"
    assert client.get(url).json() == {"retry": 0}
    svc._plan_retries[(nid, card)] = 2
    assert client.get(url).json() == {"retry": 2}
