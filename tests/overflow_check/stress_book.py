"""压力测试书：虚构小说《深海档案馆》，每个字段都填到系统允许的上限，再穿插没有空格的长串。

走系统自己的 HTTP 接口和 storage 函数录入，完全不用大模型。
任何一步失败都直接抛错：检查必须明显失败，不能悄悄少填几个字段后仍显示“通过”。
"""

import os
import tempfile
from pathlib import Path

from fastapi.testclient import TestClient

from novel_platform.app import create_app
from novel_platform.storage import cardplan, db, state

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
            node["children"] = _items(depth - 1, per - 1 if per > 2 else per, base + i + 1)
        out.append(node)
    return out


def _titled(titles: list[str], width: int) -> str:
    return "\n".join(f"{t}：{cjk(width, i)}" for i, t in enumerate(titles))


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

    docs = {d["name"]: d["id"] for d in call("GET", N + "/docs")}
    core_titles = ["预计篇幅", "卖点一句话", "核心定位", "故事内核", "主线", "重心"]
    call("PUT", f"{N}/docs/{docs['大纲']}", {"body": _titled(core_titles, 300)})
    engine_titles = ["爽点来源", "基调与文风", "叙事视角", "节奏与张力"]
    call("PUT", f"{N}/docs/{docs['故事引擎']}", {"body": _titled(engine_titles, 300)})
    item_names = [uniq(i, 30) if i % 3 else uniq(i, 30, "latin") for i in range(30)]
    world_body = "\n".join(f"{nm}：{cjk(220, i)}" for i, nm in enumerate(item_names))
    call("PUT", f"{N}/docs/{docs['世界观']}", {"body": world_body})
    call("PUT", f"{N}/docs/{docs['能力与规则']}", {"body": _titled(["力量来源", "主要代价或限制", "主角的起点"], 300)})
    call(
        "PUT",
        N + "/abilities",
        {
            "realistic": False,
            "rules": [{"name": uniq(i, 30), "text": cjk(400, i)} for i in range(8)],
            "systems": [
                {
                    "name": uniq(1, 30),
                    "text": cjk(500),
                    "applies_to": cjk(30),
                    "layers": [{"name": uniq(i, 30)} for i in range(3)],
                    "items": _items(3, 6, 0),
                }
            ],
        },
    )

    factions, people = [], []
    for f in range(8):
        fname = uniq(f, 30, "latin" if f == 3 else "cjk")
        fid = call("POST", N + "/factions", {"name": fname, "intro": cjk(600, f)})["id"]
        factions.append(fid)
        for p in range(6):
            tags = "、".join(cjk(10, t) + str(t) for t in range(10))
            body = f"标签：{tags}\n\n{cjk(800, p)}\n\n{cjk(500, p + 3)}\n\n{URLISH}"
            name = uniq(f * 10 + p, 30, "latin" if p == 2 else "cjk")
            people.append(call("POST", f"{N}/docs/{fid}/people", {"name": name, "body": body})["id"])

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
    doc_refs = [f"doc:{docs['世界观']}#{n}" for n in item_names[:6]]

    def line_ref(i: int, k: int) -> dict:
        return {"name": lines[i % len(lines)][0], "note": cjk(300, i + k), "closes_line": False}

    planned = cards[:4]
    for ci, cid in enumerate(planned):
        chapters = [
            {
                "task": cjk(500, ch),
                "end_state": cjk(500, ch + 1),
                "needs": person_refs[:4] + doc_refs[:4],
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

    who = people[0]
    for s in range(10):
        call("POST", f"{N}/people/{who}/states", {"item": cjk(30, s), "value": cjk(200, s), "label": cjk(30, s)})
    for r in range(30):
        rid = call("POST", f"{N}/people/{who}/resources", {"name": uniq(r, 60), "note": cjk(500, r)})["id"]
        for kind in ("获得", "使用", "变化"):
            change = {"kind": kind, "result": cjk(30), "note": cjk(300), "card_id": cards[0], "label": cjk(30)}
            call("POST", f"{N}/resources/{rid}/changes", change)

    # 带数量的资源：单位取允许的最大长度，数量很大，名字 60 字；先获得再使用，累计不会小于 0
    counted = [
        (uniq(39, 60), cjk(10, 1), [("获得", 123456789.123456), ("使用", -3456789.5)]),
        (uniq(40, 60), cjk(10, 2), [("获得", 987654321.987654), ("使用", -123456789.123456)]),
        (uniq(41, 60, "latin"), nosp(10), [("获得", 999999999999.0), ("使用", -1.5), ("获得", 0.000123)]),
    ]
    for name, unit, changes in counted:
        rid = call("POST", f"{N}/people/{who}/resources", {"name": name, "note": cjk(500), "unit": unit})["id"]
        for kind, delta in changes:
            change = {"kind": kind, "delta": delta, "result": cjk(30), "note": cjk(300), "label": cjk(30)}
            call("POST", f"{N}/resources/{rid}/changes", {**change, "card_id": cards[0]})

    for step in ("core", "cast", "power", "world", "engine"):
        state.mark_world_done(data_dir, nid, step)

    db.dispose(data_dir, nid)  # Windows 上连接不放掉，调用方删不掉临时目录

    return {
        "novel_id": nid,
        "title_len": title_len,
        "volume": volume,
        "cards": cards,
        "planned_cards": planned,
        "docs": docs,
        "factions": factions,
        "people": people,
        "lines": [lid for _, lid in lines],
    }
