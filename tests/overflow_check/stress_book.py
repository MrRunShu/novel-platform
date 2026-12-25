"""压力测试书：虚构小说《深海档案馆》，每个字段都填到系统允许的上限，再穿插没有空格的长串。

走系统自己的 HTTP 接口和 storage 函数录入，完全不用大模型。
任何一步失败都直接抛错：检查必须明显失败，不能悄悄少填几个字段后仍显示“通过”。
"""

import os
import tempfile
from pathlib import Path

from fastapi.testclient import TestClient

from novel_platform.app import create_app
from novel_platform.storage import cardplan, chapterstore, db

POOL = (
    "潮声在档案馆最底层的书架之间回荡，守夜人沿着铁梯一级一级往下走，手里的煤油灯把无数封存的卷宗照得忽明忽暗。"
    "没有人记得第七层是什么时候被封死的，只有墙上那道渗水的裂缝还在缓慢地扩大。"
    "馆长留下的最后一张纸条上只写了半句话，另外半句藏在一本从未被借出过的航海日志里。"
)
LATIN = "Supercalifragilisticexpialidocious0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
URLISH = (
    "https://archive.example.com/deep/sea/records/volume-seven/section-three/"
    "item-0000000000000000000000000000000000001?token=" + LATIN
)
TITLE_LENGTHS = (200, 100, 60)  # 书名上限没写在文档里，从大到小试


def cjk(n: int, salt: int = 0) -> str:
    s = POOL[salt % 17 :] + POOL
    return (s * (n // len(s) + 1))[:n]


def nosp(n: int) -> str:
    return (LATIN * (n // len(LATIN) + 1))[:n]


def uniq(i: int, n: int, kind: str = "cjk") -> str:
    """长度恰好为 n 的名字；末尾两位序号让同类名字互不相同（系统不允许重名）。"""
    return (cjk(n - 2, i) if kind == "cjk" else nosp(n - 2)) + f"{i:02d}"


def _items(depth: int, per: int, base: int) -> list[dict]:
    out = []
    for i in range(per):
        node = {"name": uniq(base + i, 30), "text": cjk(400, i)}
        if depth > 1:
            node["items"] = _items(depth - 1, per - 1 if per > 2 else per, base + i + 1)
        out.append(node)
    return out


def build(data_dir: Path) -> dict:
    """在 data_dir 里建好压力书，返回拼页面网址要用的各个 id。"""
    # create_app 从环境变量读数据、技巧库和设置的目录；技巧库指到空的临时文件夹，免得往真库里写向量缓存；
    # 设置也是空的：读不到用户的密钥，建压力书不调任何真接口
    wanted = {
        "DATA_DIR": str(data_dir),
        "SKILLS_DIR": tempfile.mkdtemp(prefix="stress_skills_"),
        "SETTINGS_DIR": tempfile.mkdtemp(prefix="stress_settings_"),
    }
    old = {key: os.environ.get(key) for key in wanted}
    os.environ.update(wanted)
    try:
        client = TestClient(create_app())
    finally:
        for key, value in old.items():
            if value is None:
                del os.environ[key]
            else:
                os.environ[key] = value

    def call(method: str, path: str, body: dict | None = None):
        r = client.request(method, "/api" + path, json=body)
        if r.status_code != 200:
            raise RuntimeError(f"{method} {path} -> {r.status_code} {r.text[:200]}")
        return r.json()

    for n in TITLE_LENGTHS:
        r = client.post("/api/novels", json={"title": cjk(n)})
        if r.status_code == 200:
            nid = r.json()["novel_id"]
            title_len = n
            break
    else:
        raise RuntimeError("建书失败：所有书名长度都被拒绝")
    N = f"/novels/{nid}"

    W = N + "/world"
    call("PUT", W + "/tags", {"tags": [cjk(30, i) for i in range(3)]})
    entries, factions = [], []
    for k in call("GET", W)["kinds"]:
        for i in range(8 if k["builtin"] == "factions" else 3):
            body = {
                "kind_id": k["id"],
                "name": uniq(i, 30, "latin" if i == 2 else "cjk"),
                "one": cjk(400, i),
                "rules": [cjk(200, i + n) for n in range(4)],
                "tags": [cjk(10, n) for n in range(5)],
                "later": URLISH,
            }
            ref = "entry:" + call("POST", W + "/entries", body)["id"]
            (factions if k["builtin"] == "factions" else entries).append(ref)
    system = {
        "name": uniq(1, 30),
        "text": cjk(500),
        "target": cjk(30),
        "layers": [{"name": uniq(i, 30), "shared": False} for i in range(3)],
        "items": _items(3, 6, 0),
    }
    call("PUT", W + "/systems", system)

    people = []
    for f, faction in enumerate(factions):
        for p in range(6):
            body = {
                "name": uniq(f * 10 + p, 30, "latin" if p == 2 else "cjk"),
                "one": cjk(300, p),
                "tags": [cjk(10, n) + str(n) for n in range(10)],
                "main_affiliation": faction.removeprefix("entry:"),
                "texts": [{"key": key, "text": cjk(800, p)} for key in ("identity", "secret", "last_resort", "stance")],
            }
            people.append(call("POST", W + "/people", body)["id"])

    volume = call("POST", N + "/volumes")["id"]  # 新书没有自带的卷
    V = f"{N}/volumes/{volume}"
    call("PUT", V, {"name": cjk(30)})
    outline = ["# " + cjk(60), "", cjk(800)]
    for i in range(8):
        outline += [f"## {cjk(30, i)}", "", cjk(600, i), ""]
    call("PUT", V + "/outline", {"body": "\n".join(outline)})

    lines = []
    for i in range(25):
        name = uniq(i, 60, "latin" if i % 4 == 0 else "cjk")
        lines.append((name, call("POST", N + "/lines", {"name": name, "role": cjk(500, i)})["id"]))
    call("PUT", V + "/console", {"idea": cjk(2000), "tone": cjk(200), "line_ids": [lid for _, lid in lines[:10]]})

    cards = []
    for i in range(12):
        body = (
            f"# {cjk(100, i)}\n\n{cjk(800, i)}\n\n## 故事介绍\n\n{cjk(1500, i)}\n\n## 为什么这样写\n\n{cjk(900, i)}\n"
        )
        # 头两张不属于任何卷，其余在卷里：书下那一列里卡和卷都有
        cards.append(call("POST", N + "/cards", {"body": body, "volume_id": volume if i >= 2 else None})["id"])

    person_refs = [f"person:{p}" for p in people[:8]]

    def line_ref(i: int, k: int) -> dict:
        return {"name": lines[i % len(lines)][0], "note": cjk(300, i + k), "closes_line": False}

    planned = cards[:4]
    for ci, cid in enumerate(planned):
        chapters = [
            {
                "task": cjk(500, ch),
                "end_state": cjk(500, ch + 1),
                "needs": person_refs[:4] + entries[:4],
                "withheld": [
                    {"name": uniq(w + ch, 30), "type": "情节", "keywords": [cjk(20, w), cjk(20, w + 1), cjk(20, w + 2)]}
                    for w in range(5)
                ],
                "unit": 1 + ch // 4,
                "lines": [line_ref(ch, 0), line_ref(ch + 1, 1), line_ref(ch + 2, 2)],
            }
            for ch in range(20)
        ]
        plot_shifts = [
            {
                "kind": "plot",
                "chapter_no": 1 + s,
                "person_id": None,
                "content": cjk(450, s),
                "before": "",
                "after": "",
                "tag": "铺垫" if s % 2 else "",
            }
            for s in range(6)
        ]
        person_shifts = [
            {
                "kind": "person",
                "chapter_no": 2 + s,
                "person_id": people[s],
                "content": "",
                "before": cjk(400, s),
                "after": cjk(400, s + 2),
                "tag": "",
            }
            for s in range(4)
        ]
        plan = {
            "endpoint": cjk(500, ci),
            "units": [
                {
                    "name": cjk(60, u),
                    "phase": ["起", "承", "转", "合", ""][u],
                    "functions": [cjk(80, u + k) for k in range(3)],
                    "secondary": [cjk(100, u), cjk(100, u + 1)],
                    "lines": [line_ref(u, 0), line_ref(u + 5, 1)],
                }
                for u in range(5)
            ],
            "chapters": chapters,
            "shifts": plot_shifts + person_shifts,
            "planned_resources": [
                {
                    "person_id": people[0],
                    "resource": uniq(s, 60),
                    "kind": ["获得", "使用", "消耗", "变化"][s % 4],
                    "chapter_no": 1 + s,
                    "note": cjk(300, s),
                }
                for s in range(6)
            ],
            "new_lines": [{"name": uniq(40 + s, 60), "role": cjk(500, s)} for s in range(3)],
            "questions": [cjk(300, s) for s in range(3)],
        }
        cardplan.replace_plan(data_dir, nid, cid, plan)
        call("POST", f"{N}/cards/{cid}/accept")

    attached = [lid for _, lid in lines[:10]]
    for cid in cards:
        call("PUT", f"{N}/cards/{cid}/console", {"idea": cjk(2000), "people": people[:10], "attached_lines": attached})

    for k, (_, lid) in enumerate(lines[:10]):
        for j in range(3):
            record = {
                "text": cjk(1500, k + j),
                "note": cjk(500, j),
                "card_id": cards[(k + j) % 12],
                "closes_line": j == 2,
            }
            call("POST", f"{N}/lines/{lid}/records", record)

    # 头一个人物：30 样资源（带数量的单位取满）、10 样状态、10 样能力，每样变过两次；和 10 个人有关系
    items = [
        {
            "column": "resource",
            "name": uniq(i, 60, "latin" if i == 2 else "cjk"),
            "value": 123456789.5,
            "unit": cjk(10, i),
        }
        for i in range(30)
    ]
    items += [{"column": column, "name": uniq(i, 60)} for column in ("state", "ability") for i in range(10)]
    call("PUT", f"{W}/people/{people[0]}", {"items": items})
    written = [chapterstore.add_card_chapter(data_dir, nid, cards[5], cjk(60, i), cjk(3000, i))["id"] for i in range(2)]
    who = f"person:{people[0]}"
    for item in next(x for x in call("GET", W)["people"] if x["id"] == people[0])["items"]:
        for n, chapter in enumerate(written):
            to = f"98765432{n}.25" if item["column"] == "resource" else cjk(60, n)
            change = {"target": who, "track": f"item:{item['id']}", "chapter_id": chapter, "to": to, "why": cjk(300)}
            call("POST", W + "/changes", change)
    for other in people[1:11]:
        call("POST", W + "/relations", {"person_id": people[0], "to": other, "now": cjk(200)})

    db.dispose(data_dir, nid)  # Windows 上连接不放掉，调用方删不掉临时目录

    return {
        "novel_id": nid,
        "title_len": title_len,
        "volume": volume,
        "cards": cards,
        "planned_cards": planned,
        "people": people,
        "lines": [lid for _, lid in lines],
    }
