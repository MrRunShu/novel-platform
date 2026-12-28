"""装好的 Skill 存在哪：设置旁边的一个文件夹，全软件一份，不跟着某本书走，所以不进撤销记录。

一个 Skill 一个子文件夹（SKILL.md、参考文件，和原样留着的「原件」），名字、分类、开关这些记在 清单.json。
改内容时先写好一个新的子文件夹，再把清单整个换掉，最后删旧的：断在哪一步，清单指着的都是完整的一份。
"""

import logging
import shutil
import threading
import time
import uuid
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, ValidationError

from novel_platform.errors import Conflict, InvalidInput, NotFound, NovelPlatformError
from novel_platform.storage.files import read_text, stamp, write_bytes, write_text
from novel_platform.userskills import reading, recommended, roles
from novel_platform.userskills.reading import Found
from novel_platform.world import library

FOLDER = "我的Skill"
_LIST = "清单.json"
COMMON, NO_CATEGORY = "通用", "未分类"
ALL = "全部"  # 页面上分类那一行的头一个
_CATEGORY_MAX = 20
_SORTING_MOST = 90.0  # 等 AI 归类最多等几秒，过了就算未分类
_log = logging.getLogger(__name__)


class _Row(BaseModel):
    """清单里的一行。"""

    # 多出来的格子当成坏文件报出来：悄悄忽略的话，下一次写入就把它丢了
    model_config = ConfigDict(extra="forbid")

    id: str
    name: str
    when: str
    category: str = ""  # 空是未分类
    use: str = ""  # 用在哪，取值见 roles.USES；空是没判过，当全程：宁可多带，不悄悄漏掉
    on: bool = True
    from_where: str = ""
    files: list[str] = []
    programs: list[str] = []
    license: str = ""
    kept: list[str] = []  # 原样留着的，在「原件」里的相对路径
    added: str = ""
    used: str = ""  # 最近一次用上是什么时候；名单太长时先列最近用过的
    folder: str  # 内容在哪个子文件夹；改一次内容换一个


class _Listed(BaseModel):
    model_config = ConfigDict(extra="forbid")
    skills: list[_Row] = []


def builtin_categories() -> list[str]:
    return [COMMON, *library.genres()]


def same_name(a: str, b: str) -> bool:
    return reading.one_line(a).casefold() == reading.one_line(b).casefold()


class Shelf:
    """装着的全部 Skill。清单坏了、内容不见了都抛 InvalidInput 说清是哪个文件，不当成没装。"""

    def __init__(self, root: Path) -> None:
        self._root = Path(root)
        self._lock = threading.RLock()  # 改内容会删掉旧文件夹，读的人不能正读着它
        self._sorting: dict[str, float] = {}  # 等着 AI 归类的 {id: 等到什么时候}；软件关了就不等了

    # ---- 看 ----

    def listing(self) -> list[dict]:
        """[{id, name, when, category, use 用在哪, on, from_where}]，先装的在前。没分类的 category 是「未分类」。"""
        return [_shown(x) for x in self._rows()]

    def enabled(self) -> list[dict]:
        """开着的，每项同 listing。"""
        return [x for x in self.listing() if x["on"]]

    def categories(self) -> list[str]:
        """真有 Skill 的分类：自带的照原来的先后，作者自己写的跟在后面，「未分类」最后。"""
        used = dict.fromkeys(x["category"] for x in self.listing())
        known = [x for x in builtin_categories() if x in used]
        own = [x for x in used if x not in known and x != NO_CATEGORY]
        return [*known, *own, *([NO_CATEGORY] if NO_CATEGORY in used else [])]

    def get(self, skill_id: str) -> dict:
        """listing 的一项，另有 body 全文、files 参考文件名、programs 不运行的程序名、
        license 开头写的许可（没写是空串）。"""
        with self._lock:
            row = self._row(self._rows(), skill_id)
            more = row.model_dump(include={"files", "programs", "license"})
            return {**_shown(row), "body": self._body(row), **more}

    def files(self, skill_id: str) -> list[str]:
        """它带的参考文件名。不读内容，文件坏了也答得出。"""
        return self._row(self._rows(), skill_id).files

    def text(self, skill_id: str, file: str = "") -> str:
        """一份参考文件的全文；不给 file 是正文。"""
        with self._lock:
            row = self._row(self._rows(), skill_id)
            if not file:
                return self._body(row)
            if file not in row.files:
                has = f"有的是：{'、'.join(row.files)}" if row.files else "它没有带参考文件"
                raise NotFound(f"「{row.name}」没有「{file}」这份参考文件，{has}")
            return self._read(row, file)

    def lately(self, rows: list[dict]) -> list[dict]:
        """listing 的几项，最近用过的在前，再是最近装的。"""
        when = {x.id: (x.used, x.added) for x in self._rows()}
        return sorted(rows, key=lambda x: when.get(x["id"], ("", "")), reverse=True)

    def touch(self, skill_id: str) -> None:
        """记下刚用上了它。只管名单的先后，记不成不耽误干活。"""
        with self._lock:
            try:
                rows = self._rows()
                self._row(rows, skill_id).used = stamp()
                self._save(rows)
            except NovelPlatformError:
                _log.warning("没记下用过哪个 Skill", exc_info=True)

    def pick(self, id: str, name: str = "") -> dict:
        """作者指定的这一个，返回 {id, name 现在的名字}；用不了的抛 InvalidInput，说清是停用了还是删掉了。"""
        row = next((x for x in self._rows() if x.id == id), None)
        if row is None:
            called = f"「{name}」" if name else ""
            raise InvalidInput(f"你指定的 Skill{called}已经删掉了，用不了。请换一个，或者不指定")
        if not row.on:
            raise InvalidInput(f"你指定的 Skill「{row.name}」停用着，用不了。先在「设置 → Skill」里打开它，或者不指定")
        return {"id": row.id, "name": row.name}

    def named(self, name: str) -> dict | None:
        """叫这个名字的那一个，同 listing 的一项；没有是 None。"""
        return next((x for x in self.listing() if same_name(x["name"], name)), None)

    def being_sorted(self) -> list[str]:
        """正等着 AI 归类的那几个的 id。"""
        with self._lock:
            return [i for i, until in self._sorting.items() if time.monotonic() < until]

    # ---- 改 ----

    def wait_for_sorting(self, skill_id: str) -> None:
        """这一个去请 AI 归类了：归好了调 sort_into，没归成调 stop_sorting。"""
        with self._lock:
            self._sorting[skill_id] = time.monotonic() + _SORTING_MOST

    def sort_into(self, skill_id: str, category: str, use: str = "") -> None:
        """AI 归好了，use 是它判的用在哪，空是判不出。等的时候作者自己改过分类、删掉了，或者等得太久，就不动；
        他自己定过用在哪的，也以他的为准。"""
        with self._lock:
            if skill_id in self.being_sorted():
                his = self._row(self._rows(), skill_id).use
                self.edit(skill_id, category=category, use=his or use or None)

    def stop_sorting(self, skill_id: str) -> None:
        with self._lock:
            self._sorting.pop(skill_id, None)

    def add(self, found: Found, when: str, category: str = "", from_where: str = "") -> dict:
        """装上，返回 listing 的一项。同名的换成这一份：开关留着，没给新分类的分类也留着。"""
        name, when, body = reading.checked(found.name, when, found.body)
        category = _category(category)
        with self._lock:
            rows = self._rows()
            old = next((x for x in rows if same_name(x.name, name)), None)
            new = _Row(
                id=old.id if old else uuid.uuid4().hex[:12],
                name=name,
                when=when,
                category=category or (old.category if old else "") or found.category,
                use=found.use or (old.use if old else ""),
                on=old.on if old else True,
                added=old.added if old else stamp(),
                used=old.used if old else "",
                from_where=reading.one_line(from_where),
                files=sorted(found.files),
                programs=found.programs,
                license=found.license,
                kept=sorted(found.kept),
                folder=_new_folder(),
            )
            if category:
                self._sorting.pop(new.id, None)
            self._put(rows, old, new, body, {**found.files, **{_kept(x): data for x, data in found.kept.items()}})
            return _shown(new)

    def edit(
        self,
        skill_id: str,
        *,
        name: str | None = None,
        when: str | None = None,
        body: str | None = None,
        category: str | None = None,
        use: str | None = None,
    ) -> dict:
        """改给了的几样，返回 listing 的一项。和别的重名抛 Conflict。"""
        with self._lock:
            rows = self._rows()
            old = self._row(rows, skill_id)
            text = self._body(old)
            name, when, body = reading.checked(
                old.name if name is None else name, old.when if when is None else when, text if body is None else body
            )
            if any(same_name(x.name, name) for x in rows if x is not old):
                raise Conflict(f"已经有一个叫「{name}」的 Skill 了，请换个名字")
            cells = {"name": name, "when": when}
            if category is not None:
                cells["category"] = _category(category)
                self._sorting.pop(skill_id, None)
            if use is not None:
                if use not in roles.USES:
                    raise InvalidInput(f"用在哪只能是{'、'.join(roles.USES)}")
                cells["use"] = use
            if (name, when, body) == (old.name, old.when, text):
                new = old.model_copy(update=cells)
                self._save([new if x is old else x for x in rows])
            else:
                new = old.model_copy(update={**cells, "folder": _new_folder()})
                self._put(rows, old, new, body, {x: self._bytes(old, x) for x in [*old.files, *map(_kept, old.kept)]})
            return _shown(new)

    def turn(self, skill_id: str, on: bool) -> dict:
        with self._lock:
            rows = self._rows()
            row = self._row(rows, skill_id)
            row.on = on
            self._save(rows)
            return _shown(row)

    def remove(self, skill_id: str) -> None:
        with self._lock:
            rows = self._rows()
            row = self._row(rows, skill_id)
            self._save([x for x in rows if x is not row])
            self._sorting.pop(skill_id, None)
            shutil.rmtree(self._root / row.folder, ignore_errors=True)

    # ---- 文件 ----

    def _rows(self) -> list[_Row]:
        path = self._root / _LIST
        with self._lock:
            if not path.is_file():
                return []
            try:
                rows = _Listed.model_validate_json(read_text(path)).skills
            except (ValidationError, OSError, InvalidInput) as exc:
                raise InvalidInput(
                    f"装着的 Skill 读不出来：清单坏了，或正被别的程序占着。请修正后重试：{path}"
                ) from exc
        for row in rows:
            row.use = row.use or _recommended_use(row)
        return rows

    @staticmethod
    def _row(rows: list[_Row], skill_id: str) -> _Row:
        found = next((x for x in rows if x.id == skill_id), None)
        if found is None:
            raise NotFound("找不到这个 Skill，可能已经删掉了")
        return found

    def _save(self, rows: list[_Row]) -> None:
        text = _Listed(skills=rows).model_dump_json(indent=2)
        try:
            self._root.mkdir(parents=True, exist_ok=True)
            write_text(self._root / _LIST, text + "\n", durable=True)
        except OSError as exc:
            raise InvalidInput(f"Skill 没存成，文件夹写不进去：{self._root}（{exc.strerror}）") from exc

    def _put(self, rows: list[_Row], old: _Row | None, new: _Row, body: str, files: dict[str, str | bytes]) -> None:
        """new 换掉 old（没有就排在最后）。清单换好以前出的错，旧的都还在。"""
        folder = self._root / new.folder
        head = yaml.safe_dump({"name": new.name, "description": new.when}, allow_unicode=True, sort_keys=False)
        try:
            for path, data in {reading.MAIN: f"---\n{head}---\n\n{body}\n", **files}.items():
                (folder / path).parent.mkdir(parents=True, exist_ok=True)
                write_bytes(folder / path, data.encode() if isinstance(data, str) else data)
            self._save([new if x is old else x for x in rows] if old else [*rows, new])
        except BaseException as exc:
            shutil.rmtree(folder, ignore_errors=True)
            if isinstance(exc, OSError):
                raise InvalidInput(f"Skill 没存成，文件夹写不进去：{folder}（{exc.strerror}）") from exc
            raise
        if old:
            shutil.rmtree(self._root / old.folder, ignore_errors=True)

    def _body(self, row: _Row) -> str:
        return reading.split_head(self._read(row, reading.MAIN))[1].strip()

    def _read(self, row: _Row, file: str) -> str:
        try:
            return reading.clean(read_text(self._root / row.folder / file))
        except OSError as exc:
            raise self._lost(row, file) from exc

    def _bytes(self, row: _Row, file: str) -> bytes:
        try:
            return (self._root / row.folder / file).read_bytes()
        except OSError as exc:
            raise self._lost(row, file) from exc

    def _lost(self, row: _Row, file: str) -> InvalidInput:
        path = self._root / row.folder / file
        return InvalidInput(f"Skill「{row.name}」的文件读不了，可能被删掉或挪走了：{path}")


def _shown(row: _Row) -> dict:
    cells = row.model_dump(include={"id", "name", "when", "on", "from_where"})
    return cells | {"category": row.category or NO_CATEGORY, "use": row.use or roles.EVERYWHERE}


def _recommended_use(row: _Row) -> str:
    """推荐里同名那份的用在哪，不是推荐来的是空：以前装好的推荐没有记，当成全程就每一步都带上了。"""
    if row.from_where != recommended.FROM:
        return ""
    return next((x["use"] for x in recommended.listing() if same_name(x["name"], row.name)), "")


def _kept(name: str) -> str:
    return f"{reading.KEPT}/{name}"


def _category(text: str) -> str:
    text = reading.one_line(text)
    if text == ALL:
        raise InvalidInput(f"「{ALL}」不能当分类的名字，请换一个")
    if len(text) > _CATEGORY_MAX:
        raise InvalidInput(f"分类的名字最多 {_CATEGORY_MAX} 字")
    return "" if text == NO_CATEGORY else text


def _new_folder() -> str:
    return uuid.uuid4().hex[:12]
