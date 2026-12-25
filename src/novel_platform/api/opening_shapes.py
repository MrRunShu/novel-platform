"""开书、模板库、融合给页面的样子。world/ 里的叫法（main、aux、rows……）换成页面的，只在这里换。全是纯函数。"""

from novel_platform.api.world_shapes import BUILTIN
from novel_platform.errors import InvalidInput
from novel_platform.storage import kinds
from novel_platform.world import check
from novel_platform.world.blend import DONE, READY, RUNNING
from novel_platform.world.build import POWERS
from novel_platform.world.library import Template

SYSTEMS = "systems"
PARTS = {**BUILTIN, POWERS: SYSTEMS}  # 种类 id 或 POWERS -> 页面的叫法，先后就是页面上的先后
_BY_NAME = {b.name: BUILTIN[i] for i, b in kinds.BUILTIN.items()} | {POWERS: SYSTEMS}
_NAMES = {part: name for name, part in _BY_NAME.items()}
_SHOWN = 3  # 模板的每一类给几个名字
_MAIN = "main"


def part_of(shown: str) -> str:
    """页面说的哪一类 -> 种类 id 或 POWERS。"""
    found = next((part for part, name in PARTS.items() if name == shown), None)
    if found is None:
        raise InvalidInput("没有这一类")
    return found


# ---- 模板库 ----


def shelf(groups: list[dict], templates: list[Template]) -> dict:
    return {"groups": groups, "templates": [_card(t) for t in templates]}


def _card(t: Template) -> dict:
    chosen = t.choose()
    names = {shown: [e.name for e in chosen.entries.get(name, [])] for name, shown in _BY_NAME.items()}
    names[SYSTEMS] = [x["name"] for x in t.systems]
    return {
        **t.model_dump(include={"id", "name", "one", "groups", "aliases"}),
        "initial": t.initial or t.name[0],
        "about": {k: v for k, v in t.about.model_dump().items() if v},
        "parts": {shown: {"n": len(x), "names": x[:_SHOWN]} for shown, x in names.items()},
    }


# ---- 蓝本 ----


def blueprint(now: dict, main: str, mixed: dict[str, str], templates: list[Template]) -> dict:
    """now 是 Blending.look，main 是主模板的 id，mixed 见 build.mixed。"""
    known = {t.id: t for t in templates}
    used = known.get(main)
    return {
        "main": main or None,
        "name": used.name if used else "",
        "one": used.one if used else "",
        "mix": {PARTS[part]: _named(known, template_id) for part, template_id in mixed.items()},
        "blend": _blend(now, known) if now["plan"] else None,
        "clashes": [_clash(x) for x in now["clashes"]],
    }


def _named(known: dict[str, Template], template_id: str) -> dict:
    """自己存的模板可能已经删了，那就只剩 id。"""
    return {"id": template_id, "name": known[template_id].name if template_id in known else ""}


def _blend(now: dict, known: dict[str, Template]) -> dict:
    plan, state, job = now["plan"], now["state"], now["job"]
    done = plan["done"] or {}
    return {
        "state": state,
        "main": _named(known, plan["main"]),
        "aids": [_named(known, x) for x in plan["aux"]],
        "say": plan["say"],
        "notes": plan["notes"],
        "step": job["detail"].get("stage", 0) if state == RUNNING else 0,
        "error": job["error"] if job and job["detail"].get("doing") else "",
        "kept": done.get("kept", now["kept"]),
        "wrote": done.get("entries", 0),
        "plan": _plan(plan) if state not in (RUNNING, DONE) and plan["at"] == READY else None,
    }


def _plan(plan: dict) -> dict:
    here = sorted(plan["rows"], key=lambda kind: [*_BY_NAME, kind].index(kind))
    return {
        **{k: plan[k] for k in ("world", "bone", "gives", "clashes")},
        "parts": [_row(kind, plan["rows"][kind], plan) for kind in here],
    }


def _row(kind: str, row: dict, plan: dict) -> dict:
    def shown(source: str) -> str:
        return _MAIN if source == plan["main"] else source

    return {
        "part": _BY_NAME.get(kind, kind),  # 模板带来的自建种类没有固定的叫法，用它的名字
        "name": kind,
        "from": shown(row["from"]),
        "auto": shown(row["auto"]),
        "what": row["what"],
        "gives": row["gives"],
        "items": row["items"],
        "ladder": plan["ladder"] if kind == POWERS else None,
    }


def source_of(part: str, source: str, plan: dict) -> tuple[str, str]:
    """页面改来源时说的（哪一类、从哪来）-> 方案里的（种类的名字、模板 id 或 BOTH）。"""
    return _NAMES.get(part, part), plan["main"] if source == _MAIN else source


def _clash(x: dict) -> dict:
    options = [{"key": str(n), "text": f["text"]} for n, f in enumerate(x["fixes"])]
    return {
        "id": x["id"],
        "text": x["what"],
        "options": [*options, {"key": check.KEEP, "text": check.KEPT}],
        "answer": x["answer"],
    }


def clash_of(clashes: list[dict]) -> dict[str, str]:
    """还没定的对不上，说的是哪几条 {引用: 怎么撞的}。"""
    return {ref: x["what"] for x in reversed(clashes) if not x["answer"] for ref in x["refs"]}


# ---- 我的要求 ----


def requirement(note) -> dict:
    return {"id": note.id, "text": note.rule or note.words}


# ---- 开书 ----


def opening(now: dict) -> dict:
    """Opening 每个函数的返回 -> 页面的样子。
    card 是等作者选的那一张；没有选项的问题不出卡，asking 是要问的话，由聊天说。state 是 paused 时先「接着」。"""
    form, job = now["question"], now["job"]
    question = form and form["question"]
    return {
        "started": now["step"] is not None,
        "done": now["step"] == "",
        "step": now["step"] or "",
        "state": _opening_state(now, form, job),
        "phase": job["step"] if job else "",
        "error": job["error"] if job else "",
        "asking": question["title"] if question else "",
        "card": _card_of(form) if question and question["options"] else None,
        "hand_over": now["hand_over"],
        "report": now["report"],
    }


def _opening_state(now: dict, form: dict | None, job: dict | None) -> str:
    """running 后台在做 / asking 等作者答 / paused 他停了 / failed 出错了 / stopped 停在半路 / done 都走完了 / 空串没开始。"""
    if now["step"] is None:
        return ""
    if form and form["paused"]:
        return "paused"
    if job and job["state"] == "running":
        return "running"
    if form and form["question"]:
        return "asking"
    if not now["step"]:
        return "done"
    return "failed" if job and job["state"] == "failed" else "stopped"


def _card_of(form: dict) -> dict:
    question = form["question"]
    return {
        "id": question["ask_id"],
        "type": "question",
        "title": question["title"],
        "options": [{"key": o["id"], "text": o["text"], "effect": o["effect"]} for o in question["options"]],
        "free_text": True,
        "skippable": True,
    }
