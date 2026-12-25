"""亲手改想法、核心才算采纳；改故事介绍记成作者的；报错不带英文前缀。模型一律是假的。"""

import pytest
from conftest import PLAN_GUIDE
from fake_models import FakeModels
from fastapi.testclient import TestClient
from pydantic import BaseModel, ValidationError, field_validator

from novel_platform.app import create_app
from novel_platform.errors import describe_errors
from novel_platform.service import Service
from novel_platform.storage import cardstore, changes, checks, novels, shelf
from novel_platform.storage.models import Card


@pytest.fixture
def pending_card(tmp_path):
    client = TestClient(create_app(Service(tmp_path, FakeModels(lambda: None), plan_guide=PLAN_GUIDE)))
    nid = client.post("/api/novels", json={"title": "书"}).json()["novel_id"]
    card_id = cardstore.new_card_id(tmp_path, nid)
    shelf.add_card(tmp_path, nid, card_id, "# 新卡\n\n## 核心\n\n旧核心\n\n正文", source="ai", pending="new")
    url = f"/api/novels/{nid}/cards/{card_id}"
    return client, url, tmp_path, nid, card_id


def _pending(client, url):
    return client.get(url).json()["pending"]


@pytest.mark.parametrize("fields", [{"idea": "我来定"}, {"core": "新核心"}])
def test_editing_the_idea_or_the_core_accepts_the_card(pending_card, fields):
    client, url, *_ = pending_card
    assert client.put(f"{url}/console", json=fields).status_code == 200
    assert _pending(client, url) == ""


def test_a_refused_idea_edit_does_not_accept_the_card(pending_card):
    client, url, *_ = pending_card
    assert client.put(f"{url}/console", json={"idea": "字" * (checks.IDEA_MAX + 1)}).status_code == 400
    assert _pending(client, url) == "new"


def test_only_a_real_change_to_the_story_section_marks_it_as_the_authors(pending_card):
    _, _, root, nid, card = pending_card
    body = "# 入山\n\n## 核心\n\n旧核心\n\n## 故事介绍\n\n旧介绍"
    changes.apply_write(root, nid, f"card:{card}", body, "ai")
    changes.apply_write(root, nid, f"card:{card}", body.replace("旧核心", "改了核心"), "user")
    changes.apply_write(root, nid, f"card:{card}", body.replace("旧介绍", "AI 改的介绍"), "ai")
    with novels.session(root, nid) as s:
        assert "story" not in s.get(Card, card).touched  # 没动介绍、或不是作者写的，都不算


def test_describe_errors_drops_the_english_prefix_of_value_errors():
    class M(BaseModel):
        x: int

        @field_validator("x")
        @classmethod
        def _v(cls, value):
            raise ValueError("不行")

    with pytest.raises(ValidationError) as caught:
        M(x=1)
    assert describe_errors(caught.value) == "x：不行"
