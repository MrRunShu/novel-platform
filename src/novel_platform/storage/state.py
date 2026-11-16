"""小说目录里的两份运行记录：state.json（进度、上次位置、已看章数）和 用量.jsonl（token 用量）。

不是作品内容；坏了或缺了都按缺省处理，不影响写作。
"""

import json
from datetime import date, datetime
from pathlib import Path

from novel_platform.errors import InvalidInput
from novel_platform.storage.files import append_jsonl, file_lock, now, read_jsonl, write_text
from novel_platform.storage.novels import novel_dir
from novel_platform.storage.plan import check_card_id, check_volume

_STATE_FILE = "state.json"
_USAGE_FILE = "用量.jsonl"


# ---- state.json ----


def _default_state() -> dict:
    return {"world_done": [], "last_position": None, "seen_chapters": {}}


def read_state(root: Path, novel_id: str) -> dict:
    path = novel_dir(root, novel_id) / _STATE_FILE
    state = _default_state()
    try:
        with file_lock:  # 写入是整文件替换；Windows 上读到正被替换的文件会 PermissionError
            data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return state
    if not isinstance(data, dict):
        return state
    for key, kind in (("world_done", list), ("seen_chapters", dict)):
        if isinstance(data.get(key), kind):
            state[key] = data[key]
    if isinstance(data.get("last_position"), dict):
        state["last_position"] = data["last_position"]
    return state


def write_state(root: Path, novel_id: str, state: dict) -> None:
    with file_lock:
        write_text(novel_dir(root, novel_id) / _STATE_FILE, json.dumps(state, ensure_ascii=False, indent=2))


def _update_state(root: Path, novel_id: str, edit) -> None:
    with file_lock:
        state = read_state(root, novel_id)
        edit(state)
        write_state(root, novel_id, state)


def mark_world_done(root: Path, novel_id: str, step_id: str) -> None:
    if not isinstance(step_id, str) or not step_id:
        raise InvalidInput(f"非法的步骤 id：{step_id!r}")

    def edit(state):
        if step_id not in state["world_done"]:
            state["world_done"].append(step_id)

    _update_state(root, novel_id, edit)


def world_done(root: Path, novel_id: str) -> list[str]:
    return read_state(root, novel_id)["world_done"]


def set_last_position(root: Path, novel_id: str, route: str, label: str) -> None:
    if not (isinstance(route, str) and route and isinstance(label, str)):
        raise InvalidInput("上次位置需要路由和标签")
    position = {"route": route, "label": label, "time": now()}
    _update_state(root, novel_id, lambda state: state.update(last_position=position))


def get_last_position(root: Path, novel_id: str) -> dict | None:
    return read_state(root, novel_id)["last_position"]


def _seen_key(volume: str, card_id: str) -> str:
    check_volume(volume)
    check_card_id(card_id)
    return f"{volume}/{card_id}"


def set_seen(root: Path, novel_id: str, volume: str, card_id: str, n: int) -> None:
    key = _seen_key(volume, card_id)
    if not isinstance(n, int) or isinstance(n, bool) or n < 0:
        raise InvalidInput(f"非法的章数：{n!r}")
    _update_state(root, novel_id, lambda state: state["seen_chapters"].update({key: n}))


def forget_seen(root: Path, novel_id: str, volume: str, card_id: str) -> None:
    """删卡时清掉它的已看章数；没有记录不算错。"""
    key = _seen_key(volume, card_id)
    _update_state(root, novel_id, lambda state: state["seen_chapters"].pop(key, None))


def get_seen(root: Path, novel_id: str, volume: str, card_id: str) -> int:
    n = read_state(root, novel_id)["seen_chapters"].get(_seen_key(volume, card_id), 0)
    return n if isinstance(n, int) and not isinstance(n, bool) else 0


# ---- 用量.jsonl ----


def append_usage(root: Path, novel_id: str, block: str, model: str, tokens_in: int, tokens_out: int) -> None:
    for n in (tokens_in, tokens_out):
        if not isinstance(n, int) or isinstance(n, bool) or n < 0:
            raise InvalidInput(f"非法的 token 数：{n!r}")
    # 本地时间：总览的"今日"按用户所在时区算，UTC 会在半夜前后错一天
    stamp = datetime.now().astimezone().isoformat(timespec="seconds")
    record = {"time": stamp, "block": block, "model": model, "tokens_in": tokens_in, "tokens_out": tokens_out}
    append_jsonl(novel_dir(root, novel_id) / _USAGE_FILE, record)


def read_usage(root: Path, novel_id: str) -> list[dict]:
    return read_jsonl(novel_dir(root, novel_id) / _USAGE_FILE)


def usage_summary(root: Path, novel_id: str, today: date) -> dict:
    """token 数＝输入＋输出；"今日"按记录里本地时间的日期部分比较。"""
    total, today_total, by_block = 0, 0, {}
    for r in read_usage(root, novel_id):
        tin, tout = r.get("tokens_in"), r.get("tokens_out")
        if not (isinstance(tin, int) and isinstance(tout, int)):
            continue
        n = tin + tout
        total += n
        if str(r.get("time", ""))[:10] == today.isoformat():
            today_total += n
        block = str(r.get("block", ""))
        by_block[block] = by_block.get(block, 0) + n
    return {"today": today_total, "total": total, "by_block": by_block}
