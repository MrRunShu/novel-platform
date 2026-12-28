"""一件后台活做完以后留在对话里的交代：做了什么、替作者定了什么、能不能整次撤。写了什么由程序算，不靠模型自己说。"""

from contextlib import suppress
from typing import TYPE_CHECKING

from novel_platform import deduce, outline
from novel_platform.errors import NotFound
from novel_platform.planning import chapters, promote, volume_plan
from novel_platform.storage import card_names, novels, refs, reviews
from novel_platform.world import blend, opening
from novel_platform.writing import finished, review_record, reviewing, rework, write_chapter

if TYPE_CHECKING:
    from novel_platform.service import Service


def report_of(service: "Service", novel_id: str, job: dict) -> dict | None:
    """{title, body, link, change_id 能整次撤才有, sections: [{kind, rows: [{text, link?, change_id?}]}]}；
    没有要说的（还等着作者定、只是中间一步）是 None。"""
    make = {
        deduce.KIND: _push,
        outline.KIND: _outline,
        chapters.KIND: _plan,
        write_chapter.KIND: _write,
        write_chapter.UPDATE: _update,
        opening.KIND: _opening,
        blend.KIND: _blend,
        rework.KIND: _rework,
        volume_plan.KIND: _volume,
        promote.KIND: _promote,
        reviewing.KIND: _review,
    }.get(job["kind"])
    found = make and make(service, novel_id, job)
    return found and {k: v for k, v in found.items() if v}


def _section(kind: str, rows: list[dict]) -> list[dict]:
    return [{"kind": kind, "rows": rows}] if rows else []


def _push(service: "Service", novel_id: str, job: dict) -> dict:
    run = deduce.look(service, novel_id, job["owner_id"])["run"]
    account = run["account"]
    picked = [{"text": f"第 {x['n']} 步，{x['event']}：{x['choice']}"} for x in account["picked"]]
    fixed = [{"text": f"第 {x['n']} 步：{x['text']}"} for x in account["fixed"]]
    return {
        "title": f"推演{card_names.mark(job['owner_id'])}推完了",
        "body": account["text"],
        # 说了「在待处理里」，点「查看」就去那里
        "link": f"inbox:{job['owner_id']}" if account["to_see"] else refs.card_ref(job["owner_id"]),
        "change_id": run["id"],
        "sections": [
            *_section("picked", picked),
            *_section("solved", fixed),
            *_section("added", [{"text": x} for x in account["kept"]]),
        ],
    }


def _outline(service: "Service", novel_id: str, job: dict) -> dict | None:
    """起草好的在待处理里摆着；有几样没留下才在这里说一声。"""
    if not (dropped := job["detail"].get("dropped")):
        return None
    body = f"AI 起草时有几样写得不对，问了几次都没改好，没有留下：{'、'.join(dropped)}。别的都在卡上，想要就让它重来。"
    return {"title": f"{job['label']}，少了几样", "body": body, "link": refs.card_ref(job["owner_id"])}


def _plan(service: "Service", novel_id: str, job: dict) -> dict | None:
    detail = job["detail"]
    if "change_id" not in detail:  # 分好了，等作者采用
        return None
    body = "\n".join([detail["summary"], *detail.get("notes", [])])
    link = refs.card_ref(job["owner_id"])
    return {"title": "分好章了", "body": body, "link": link, "change_id": detail["change_id"]}


def chapter_row(done: dict) -> dict:
    """写完的一章占一行。"""
    text = f"第 {done['position']} 章「{done['title']}」，{done['chars']} 字"
    return {"text": text, "link": f"read:{done['chapter_id']}", "change_id": done["change_id"]}


def written(service: "Service", novel_id: str, done: list[dict]) -> dict:
    """写好的几章各一张卡：一章是 {written}，几章是 {chapters}。刚写完就删了的不在内。"""
    cards = []
    for x in done:
        with suppress(NotFound):
            cards.append(finished.card(service.root, novel_id, x["chapter_id"]))
    return {"written": cards[0]} if len(cards) == 1 else {"chapters": cards}


def _write(service: "Service", novel_id: str, job: dict) -> dict | None:
    done = job["detail"]["done"]
    if not done:
        return None
    if job["detail"].get("relay"):  # 每一章写完时都说过了
        body = "\n".join(job["detail"]["notes"])
        return {"title": f"写完了，一共 {len(done)} 章", "body": body, "link": refs.card_ref(job["owner_id"])}
    rows = [chapter_row(x) for x in done]
    title = f"写好了{rows[0]['text']}" if len(rows) == 1 else f"写好了 {len(rows)} 章"
    body = "\n".join(filter(None, [done[-1]["summary"], *job["detail"]["notes"]]))
    return {"title": title, "body": body, "sections": _section("changed", rows), **written(service, novel_id, done)}


def _update(service: "Service", novel_id: str, job: dict) -> dict | None:
    """补更新。又没成的还在待处理里，那里写着原因。"""
    done = job["detail"]["result"]
    if done["error"]:
        return None
    return {
        "title": f"第 {done['position']} 章的变化记上了",
        "body": "\n".join([done["summary"], *done["notes"]]),
        "link": refs.chapter_ref(done["chapter_id"]),
    }


def _opening(service: "Service", novel_id: str, job: dict) -> dict | None:
    now = service.opening.look(novel_id)
    if now["step"] != "":
        return None
    by_ai = [{"text": f"{x['title']}{x['value']}"} for x in now["report"]["decided"] if x["by"] == "ai"]
    opened = [{"text": f"故事线「{name}」，先放在线库里当候选"} for name in now["report"]["lines"]]
    kept = "你点过头、改过的主角没有跟着世界重写，有对不上的请直接改。" if now["report"]["hero_kept"] else ""
    sections = [*_section("picked", by_ai), *_section("added", opened)]
    used = now["report"]["skills"]  # 他说都交给 AI 时没有确认卡，只有这里看得到
    return {"title": "世界观和主角都定好了", "body": kept, "link": "page:world", "sections": sections, "skills": used}


def _blend(service: "Service", novel_id: str, job: dict) -> dict | None:
    done = (service.blending.look(novel_id)["plan"] or {}).get("done")
    if not done or job["detail"]["doing"] != blend.ADOPTING:
        return None
    body = f"写进 {done['entries']} 条设定，都等你点头" + (
        f"；你写的、改过的 {done['kept']} 条没动" if done["kept"] else ""
    )
    return {"title": "融合好了", "body": f"{body}。", "link": "page:world", "change_id": done["change_id"]}


def _rework(service: "Service", novel_id: str, job: dict) -> dict | None:
    """改好了的在待处理里等他点头；一段都没改成才在这里说一声。"""
    result = job["detail"]["result"]
    if result["edits"]:
        return None
    return {"title": "这几段没有改", "body": "\n".join(x["why"] for x in result["stuck"])}


def _review(service: "Service", novel_id: str, job: dict) -> dict:
    """审完一段：改好几处，几件等他定。review 是页面画审核结果卡用的数。"""
    detail = job["detail"]
    found = review_record.one(service, novel_id, detail["review_id"], done=True)
    with novels.session(service.root, novel_id) as s:
        review = reviews.read(s, found["id"])
    seen = reviewing.looked_at(service, novel_id, review)
    counts = {"id": found["id"], "skipped": found["skipped"], "skills": found["skills"]}
    if not seen:  # 审着时一章章都重写、删掉了
        body = "" if found["skipped"] else "要审的几章已经没有了。"  # 重写过、没看的由页面照 skipped 写
        link = f"inbox:{detail['card_id']}"
        return {"title": "这次没有审成", "body": body, "link": link, "review": counts}
    waiting = sum(x["state"] == "open" for x in found["opinions"])
    tips, fixed = sum(x["state"] == "open" for x in found["ideas"]), len(found["fixes"])
    told = [
        f"改好了 {fixed} 处小毛病。" if fixed else "没有要改的小毛病。",
        f"{waiting} 件等你定，可以先放着。" if waiting else "没有要你定的事。",
        f"另有 {tips} 条改图的建议，不急。" if tips else "",
        f"还有 {detail['dropped']} 条写得不对，没有留下。" if detail["dropped"] else "",
        *detail["notes"],
    ]
    return {
        "title": f"{seen}审完了",
        "body": "\n".join(filter(None, told)),
        "link": f"inbox:{detail['card_id']}",
        "review": {**counts, "fixed": fixed, "waiting": waiting, "tips": tips},
    }


def _volume(service: "Service", novel_id: str, job: dict) -> dict | None:
    detail = job["detail"]
    if "change_id" not in detail:  # 只是想好了几个选项，等他选
        return None
    link = refs.volume_ref(job["owner_id"])
    return {"title": "卷纲写好了", "body": detail["told"], "link": link, "change_id": detail["change_id"]}


def _promote(service: "Service", novel_id: str, job: dict) -> dict | None:
    detail = job["detail"]
    if "change_id" not in detail:
        return None
    link = refs.volume_ref(detail["volume_id"])
    return {"title": "升级为卷了", "body": detail["told"], "link": link, "change_id": detail["change_id"]}
