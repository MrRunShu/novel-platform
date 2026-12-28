"""装写作 Skill 的接口：先看后装，三种来法加链接，改、删、开关；临时编号十分钟过期。"""

import os
from pathlib import Path

import pytest
from conftest import FakeChat
from fake_models import FakeModels
from fastapi.testclient import TestClient
from skill_kit import main, pack

from novel_platform.api import skills as api_skills
from novel_platform.app import create_app
from novel_platform.errors import InvalidInput
from novel_platform.service import Service
from novel_platform.userskills import links, reading


class Page:
    def __init__(self, root) -> None:
        self.root = root
        self.svc = Service(root, FakeModels(lambda: FakeChat(responses=[])))
        self.client = TestClient(create_app(self.svc))

    def call(self, method: str, path: str = "", status: int = 200, **kw):
        got = self.client.request(method, f"/api/skills{path}", **kw)
        assert got.status_code == status, got.text
        return got.json()

    def look(self, *files: tuple[str, bytes], status: int = 200, paths=(), **cells) -> dict:
        """像页面一样，不管有没有文件都用能带文件的那种表单。"""
        parts = [("files", x) for x in files]
        parts += [("paths", (None, x)) for x in paths]
        parts += [(k, (None, v)) for k, v in cells.items()]
        return self.call("POST", "/look", status, files=parts or None)

    def add(self, seen: dict, status: int = 200, **more) -> dict:
        return self.call("POST", "", status, json={"token": seen["token"], **more})


@pytest.fixture
def page(tmp_path):
    return Page(tmp_path)


def test_a_file_is_looked_at_first_and_added_only_when_he_says_so(page):
    seen = page.look(("听雪.md", main().encode()))
    assert seen["from_where"] == "听雪.md"
    assert seen["found"] == [
        {
            "n": 1,
            "name": "听雪",
            "when": "写打斗的时候",
            "body": "# 听雪\n\n一招一式都要有声音。",
            "files": [],
            "programs": [],
            "license": "",
            "from_file": "听雪.md",
            "notes": [],
        }
    ]
    assert page.call("GET")["skills"] == [] and not (page.root / "我的Skill").exists()
    made = page.add(seen, when="写刀的时候", category="玄幻")
    listed = page.call("GET")
    assert listed["skills"] == [made] and listed["categories"] == ["玄幻"]
    assert seen["bad"] == [] and seen["origin"] is None
    assert listed["builtin_categories"][:3] == ["通用", "西幻", "玄幻"]
    assert (made["when"], made["on"], made["from_where"]) == ("写刀的时候", True, "听雪.md")


def test_several_in_one_zip_are_added_one_by_one(page):
    data = pack({"r/a/SKILL.md": main("听雪"), "r/a/run.py": "x", "r/b/SKILL.md": main("观火"), "r/b/例.md": "例"})
    seen = page.look(("包.zip", data))
    assert [(x["n"], x["name"], x["programs"], x["files"]) for x in seen["found"]] == [
        (1, "听雪", ["run.py"], []),
        (2, "观火", [], ["例.md"]),
    ]
    assert page.call("GET", f"/look/{seen['token']}/2/file?path=例.md") == {"text": "例"}
    assert "没有" in page.call("GET", f"/look/{seen['token']}/1/file?path=例.md", 404)["detail"]
    made = page.add(seen, n=2)
    assert page.call("GET", f"/{made['id']}/file?path=例.md") == {"text": "例"}
    assert "没有" in page.call("GET", f"/{made['id']}/file?path=run.py", 404)["detail"]
    assert page.call("GET", f"/{made['id']}")["files"] == ["例.md"]
    page.add(seen)
    assert [x["name"] for x in page.call("GET")["skills"]] == ["观火", "听雪"]
    assert "没有这一个" in page.add(seen, 400, n=3)["detail"]


def test_a_folder_comes_with_the_path_of_each_file(page):
    files = [("SKILL.md", main().encode()), ("例.md", "例".encode())]
    seen = page.look(*files, paths=["听雪/SKILL.md", "听雪/refs/例.md"])
    assert seen["from_where"] == "听雪" and seen["found"][0]["files"] == ["refs/例.md"]
    assert "对不上" in page.look(*files, paths=["听雪/SKILL.md"], status=400)["detail"]


def test_his_own_and_one_without_a_when(page):
    seen = page.look(name="听雪", when="", body="慢慢写")
    assert seen["from_where"] == "自己写的" and seen["found"][0]["when"] == ""
    assert "什么时候用" in page.add(seen, 400)["detail"]
    assert page.add(seen, when="写慢戏")["name"] == "听雪"
    assert "只能用一种" in page.look(status=400)["detail"]
    assert "只能用一种" in page.look(status=400, url="https://a.com/a.md", name="听雪")["detail"]
    assert "没有这几格：别的" in page.look(status=400, 别的="x")["detail"]


def test_a_link_goes_through_the_same_door(page, monkeypatch):
    data = pack({"r-main/a/SKILL.md": main("听雪"), "r-main/b/SKILL.md": main("观火")})
    monkeypatch.setattr(links, "fetch", lambda url: links.Fetched("main.zip", data, "b"))
    seen = page.look(url="https://github.com/o/r/tree/main/b?token=secret")
    assert [x["name"] for x in seen["found"]] == ["观火"]
    assert page.add(seen)["from_where"] == "https://github.com/o/r/tree/main/b"


def test_a_link_to_this_computer_is_refused(page):
    assert "内网" in page.look(status=400, url="https://127.0.0.1/a.md")["detail"]


def test_the_same_name_replaces_and_stays_off(page):
    made = page.add(page.look(name="听雪", when="写打斗", body="旧的"))
    page.call("PUT", f"/{made['id']}/on", json={"on": False})
    seen = page.look(name="听雪", when="写打斗", body="新的")
    assert page.add(seen) == {**made, "on": False}
    assert page.call("GET", f"/{made['id']}")["body"] == "新的"


def test_changing_switching_and_deleting(page):
    made = page.add(page.look(name="听雪", when="写打斗", body="旧的"))
    page.add(page.look(name="观火", when="写群像", body="火"))
    url = f"/{made['id']}"
    assert page.call("PUT", url, json={"category": "我的", "body": "新的"})["category"] == "我的"
    assert page.call("GET", url)["body"] == "新的"
    page.call("PUT", url, 400, json={"when": " "})
    page.call("PUT", url, 422, json={"多的": 1})
    assert "已经有一个叫「观火」" in page.call("PUT", url, 409, json={"name": "观火"})["detail"]
    assert page.call("PUT", f"{url}/on", json={"on": False})["on"] is False
    assert page.call("DELETE", url) == {"ok": True}
    page.call("GET", url, 404)
    page.call("DELETE", url, 404)


def test_too_much_is_cut_off_while_it_comes_in(page, monkeypatch):
    monkeypatch.setattr(reading, "SIZE_MAX", 1000)
    monkeypatch.setattr(api_skills, "_WRAPPING", 1000)
    assert "上传的文件太大" in page.look(("a.md", b"x" * 5000), status=400)["detail"]
    assert "这些文件太大" in page.look(("a.md", b"x" * 1100), status=400)["detail"]
    monkeypatch.setattr(reading, "COUNT_MAX", 2)
    assert "最多 2 份" in page.look(*[("a.md", b"x")] * 3, status=400)["detail"]
    assert not (page.root / "我的Skill").exists()


def test_what_was_looked_at_is_kept_ten_minutes_and_only_a_few():
    now = [0.0]
    kept = api_skills.Looked(lambda: now[0])
    found = [reading.written("听雪", "写打斗", "正文")]
    first = kept.keep(found, "a")
    assert kept.take(first, 1) == (found[0], "a")
    now[0] = 601.0
    with pytest.raises(InvalidInput, match="过期"):
        kept.take(first, 1)
    tokens = [kept.keep(found, "a") for _ in range(9)]
    with pytest.raises(InvalidInput, match="过期"):
        kept.take(tokens[0], 1)
    assert kept.take(tokens[1], 1)


def test_a_broken_list_says_which_file(page):
    page.add(page.look(name="听雪", when="写打斗", body="旧的"))
    (page.root / "我的Skill" / "清单.json").write_text("坏的", encoding="utf-8")
    assert "清单.json" in page.call("GET", status=400)["detail"]


def test_the_running_app_keeps_them_beside_the_settings_and_across_a_move(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "书"))
    (tmp_path / "书").mkdir()
    (tmp_path / "新").mkdir()
    client = TestClient(create_app())
    cells = {"name": (None, "听雪"), "when": (None, "写打斗"), "body": (None, "正文")}
    seen = client.post("/api/skills/look", files=cells).json()
    client.post("/api/skills", json={"token": seen["token"]})
    assert (Path(os.environ["SETTINGS_DIR"]) / "我的Skill" / "清单.json").is_file()
    moved = client.post("/api/storage/move", json={"dir": str(tmp_path / "新"), "copy_books": True})
    assert moved.status_code == 200, moved.text
    assert [x["name"] for x in client.get("/api/skills").json()["skills"]] == ["听雪"]


def test_the_license_is_shown_before_and_after(page):
    text = main().replace("---\n# ", "license: MIT\n---\n# ")
    seen = page.look(("听雪.md", text.encode()))
    assert seen["found"][0]["license"] == "MIT"
    assert page.call("GET", f"/{page.add(seen)['id']}")["license"] == "MIT"


def test_what_is_wrong_in_a_pack_is_listed_beside_the_good_ones(page):
    seen = page.look(("r.zip", pack({"r/a/SKILL.md": main("听雪"), "r/b/SKILL.md": "---\nname: 空\n---\n"})))
    assert [x["name"] for x in seen["found"]] == ["听雪"]
    assert [x["name"] for x in seen["bad"]] == ["b"] and "没有内容" in seen["bad"][0]["why"]


def test_half_characters_from_the_page_do_not_blow_up(page):
    made = page.add(page.look(name="听雪", when="写打斗", body="旧的"))
    text = '{"when": "写\\ud800刀", "body": "新\\udfff的"}'
    got = page.client.put(f"/api/skills/{made['id']}", content=text, headers={"content-type": "application/json"})
    assert got.status_code in (200, 422), got.text


def test_with_none_turned_on_it_costs_nothing(page):
    made = page.add(page.look(name="听雪", when="写打斗", body="旧的"))
    page.call("PUT", f"/{made['id']}/on", json={"on": False})


# ---- 推荐 ----


def test_recommended_ones_are_listed_read_whole_and_added_with_where_they_came_from(page):
    listed = page.call("GET")
    assert listed["skills"] == [] and len(listed["recommended"]) >= 14
    assert {x["category"] for x in listed["recommended"]} <= set(listed["builtin_categories"])
    assert not any(x["added"] for x in listed["recommended"])
    for one in listed["recommended"]:
        seen = page.look(recommended=one["id"])
        [found] = seen["found"]
        assert (found["name"], found["when"]) == (one["name"], one["when"])
        assert found["notes"] == found["files"] == found["programs"] == [] and found["from_file"] == ""
        assert seen["from_where"] == "推荐" and seen["origin"]["author"] and len(found["when"]) <= 120
        made = page.add(seen)
        assert (made["category"], made["from_where"], made["on"]) == (one["category"], "推荐", True)
    assert all(x["added"] for x in page.call("GET")["recommended"])
    kept = {str(x.relative_to(page.root)).replace("\\", "/").split("/", 2)[2] for x in page.root.rglob("原件/*")}
    assert kept == {"原件/SKILL.md", "原件/LICENSE", "原件/来源.json"}
    assert "没有这一份推荐" in page.look(recommended="没有的", status=404)["detail"]


def test_the_one_put_together_here_has_no_link(page):
    mine = page.look(recommended="lord-hero")
    assert mine["origin"] == {"author": "自己整理", "license": "自己整理", "url": ""}


def test_recommended_ones_are_packed_with_the_software():
    config = Path(__file__).parent.parent / "pyproject.toml"
    assert "userskills/recommended/*/*" in config.read_text(encoding="utf-8")


def test_the_name_can_be_changed_before_it_is_added(page):
    seen = page.look(("a.md", "---\nname: 听雪\ndescription: 用在: 打斗\n---\n正文".encode()))
    assert page.add(seen, name="听雨", when="写雨")["name"] == "听雨"
