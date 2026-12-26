"""把全部的书复制到另一个文件夹。先抄进那边的一个临时文件夹，核对过才放到位；原来的一个字节都不改。"""

import shutil
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path

from novel_platform.errors import Conflict, InvalidInput
from novel_platform.storage import db, novels

_STAGE = ".copying-"  # 不是书的 id，书架看不到它
_TEMPLATES = "world_templates"  # 作者自己存的世界模板，全部书共用，跟着书走
_KEPT = "原来的书没有动，还在用原来的位置。"
_MEMORY = f"{db.DB_FILE}-shm"  # 库开着时的共享内存，不是内容


@contextmanager
def copied(root: Path, target: Path) -> Iterator[None]:
    """进来时书和自己存的模板已经在 target 里了；里面再出错，这次放进去的全拿走。调之前要没有人在写这些书。
    target 里已经有同一本书就拒绝，什么都不放；同一份模板用那边的。"""
    books = novels.list_all(root)
    db.dispose_all(root)
    if same := [x for x in books if (target / x["novel_id"]).exists()]:
        raise Conflict(f"那边已经有同一本书：{_titles(same)}。没有复制，也没有换位置。")
    needed, free = sum(sum(_sizes(root / x["novel_id"]).values()) for x in books), shutil.disk_usage(target).free
    if needed > free:
        raise InvalidInput(f"那边空间不够：要 {needed >> 20} MB，只剩 {free >> 20} MB。{_KEPT}")
    stage, placed = target / f"{_STAGE}{uuid.uuid4().hex[:8]}", []
    try:
        stage.mkdir()
        for x in books:
            _copy_book(root / x["novel_id"], stage / x["novel_id"], opens="problem" not in x)
        moves = [(stage / x["novel_id"], target / x["novel_id"]) for x in books]
        if new := _copy_templates(root, target, stage):
            if not (target / _TEMPLATES).exists():
                placed.append(target / _TEMPLATES)
                placed[-1].mkdir()
            moves += new
        for made, final in moves:
            made.rename(final)
            placed.append(final)
        yield
    except BaseException as exc:
        _clear([stage, *placed])
        left = "".join(f"有没删干净的，在 {x}。" for x in [stage, *placed] if x.exists())
        if isinstance(exc, (OSError, shutil.Error, sqlite3.Error)):
            raise InvalidInput(f"没有复制成功：{_reason(exc)}。{_KEPT}{left}") from exc
        if left:
            raise InvalidInput(f"{exc}{left}") from exc
        raise
    _clear([stage])


def _titles(books: list[dict]) -> str:
    shown = "".join(f"《{x['title'] or '未命名'}》" for x in books[:3])
    return shown + (f"等 {len(books)} 本" if len(books) > 3 else "")


def _reason(exc: Exception) -> str:
    if isinstance(exc, PermissionError):
        return "有文件被别的程序占着，或不让读写"
    if isinstance(exc, shutil.Error):  # copytree 攒着的好几个 (从哪, 到哪, 原因)
        return exc.args[0][0][2]
    return getattr(exc, "strerror", None) or str(exc)


def _copy_book(source: Path, copy: Path, *, opens: bool) -> None:
    """opens 为假是现在的软件打不开的书（旧版的、坏了的）：库也当普通文件原样抄。"""
    skip = {_MEMORY, db.DB_FILE, f"{db.DB_FILE}-wal"} if opens else {_MEMORY}
    shutil.copytree(source, copy, ignore=lambda folder, _: skip if Path(folder) == source else ())
    if _sizes(copy) != {name: size for name, size in _sizes(source).items() if name not in skip}:
        raise OSError(f"{source} 抄过去的文件和原来的对不上")
    if opens:
        db.copy_to(source / db.DB_FILE, copy / db.DB_FILE)


def _sizes(folder: Path) -> dict[str, int]:
    return {x.relative_to(folder).as_posix(): x.stat().st_size for x in folder.rglob("*") if x.is_file()}


def _copy_templates(root: Path, target: Path, stage: Path) -> list[tuple[Path, Path]]:
    """那边没有的模板抄进 stage，返回 [(抄好的, 该放到哪)]。"""
    moves = []
    for file in (root / _TEMPLATES).glob("*.json"):
        final = target / _TEMPLATES / file.name
        if not final.exists():
            moves.append((Path(shutil.copy2(file, stage / file.name)), final))
    return moves


def _clear(places: list[Path]) -> None:
    for place in places:
        if place.is_dir():
            shutil.rmtree(place, ignore_errors=True)
        else:
            with suppress(OSError):
                place.unlink()
