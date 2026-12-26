"""放书的文件夹：启动时用哪个，现在能不能换、怎么换。

换的时候整个 Service 换成新的一份：后台活、事件流、聊天占位、开书这些都把旧位置记在自己身上，一样样改容易漏。
所以用 Service 的地方都每次从 app.state 现取。换之前先不放新请求进来，等已经进来的做完，再确认没有后台线程。
"""

import tempfile
import threading
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from pathlib import Path

from novel_platform.config import Settings
from novel_platform.errors import Conflict, InvalidInput, NotFound
from novel_platform.service import Service
from novel_platform.storage import activity, db, novels
from novel_platform.storage.app_settings import SettingsStore
from novel_platform.storage.relocate import copied

MOVING = "正在换放书的文件夹，请等它做完。"
_PATIENCE = 3.0  # 等已经进来的请求做完，最多等这么多秒
_OWN_CODE = (Path(__file__).resolve().parents[1], Path(__file__).resolve().parents[2] / "frontend")


def locate(settings: Settings, store: SettingsStore) -> tuple[Path, "BookPlace"]:
    """启动时用哪个文件夹：写了 DATA_DIR 就是它，没写用设置里存的，都没有用默认的。"""
    if settings.data_dir_fixed:
        return settings.data_dir, BookPlace(fixed=True)
    try:
        chosen = store.read().books_dir
    except InvalidInput as exc:  # 不知道他换过没有：不能拿默认的充数
        return settings.data_dir, BookPlace(problem=f"不知道书放在哪个文件夹。{exc} 弄好以后请重新打开软件。")
    return (Path(chosen), BookPlace(chosen=True)) if chosen else (settings.data_dir, BookPlace())


class BookPlace:
    def __init__(self, *, fixed: bool = False, chosen: bool = False, problem: str = "") -> None:
        self.fixed = fixed  # 启动时指定的，不能在设置里换
        self._chosen = chosen  # 在设置里换过的：不见了就是出事了；默认的那个还没有，建第一本书时才建
        self._problem = problem
        self._turn = threading.Condition()  # 护着下面两样
        self._inside = 0  # 正在碰书的请求有几个
        self._moving = False

    # ---- 现在的位置 ----

    def check(self, root: Path) -> None:
        """找不到放书的文件夹就抛 NotFound，说清是哪个。"""
        if self._problem:
            raise NotFound(self._problem)
        if self._chosen and not root.is_dir():
            raise NotFound(
                f"找不到放书的文件夹：{root}。如果它在移动硬盘上，插好后点「重试」；也可以在「设置 → 存储」里换一个。"
            )

    def view(self, root: Path) -> dict:
        """{dir, fixed: 启动时指定的, problem: 找不到时的原因}。"""
        try:
            self.check(root)
        except NotFound as exc:
            return {"dir": str(root.absolute()), "fixed": self.fixed, "problem": str(exc)}
        return {"dir": str(root.resolve()), "fixed": self.fixed, "problem": ""}

    # ---- 碰书的请求进出（见 api/storage.py 的 HoldWhileMoving）----

    def enter(self) -> bool:
        """正在换位置时不让进，返回 False。"""
        with self._turn:
            if self._moving:
                return False
            self._inside += 1
            return True

    def leave(self) -> None:
        with self._turn:
            self._inside -= 1
            self._turn.notify_all()

    # ---- 换 ----

    def ensure_movable(self, service: Service) -> None:
        if self.fixed:
            raise InvalidInput("启动时指定了位置，这里不能换。")
        for novel_id in activity.at_work():
            if (service.root / novel_id).is_dir():
                job = next((x for x in service.jobs.running() if x.novel_id == novel_id), None)
                title = novels.get_meta(service.root, novel_id)["title"] or "未命名"
                doing = job.label if job else "回话"
                raise Conflict(f"AI 正在《{title}》里{doing}。请先停止，或等它做完，再换位置。")

    def look(self, service: Service, path: str) -> dict:
        """换到 path 行不行，不行就说原因。{dir: 整理过的路径, books: 现在的位置里有几本书}。"""
        self.ensure_movable(service)
        return {"dir": str(_usable(path, service.root)), "books": len(novels.list_all(service.root))}

    def move(self, state, path: str, *, copy: bool) -> dict:
        """换到 path，当场生效并记进设置；copy 先把书复制过去。出错就还用原来的。返回 {dir, old}。
        state 是 app.state：它的 service 换成新的一份。"""
        old: Service = state.service
        self.ensure_movable(old)
        target = _usable(path, old.root)
        with self._still(old):
            with copied(old.root, target) if copy else nullcontext():
                old.models.store.set_books_dir(target)
            state.service = Service(target, old.models)
            self._chosen, self._problem = True, ""
            db.dispose_all(old.root)
        old.jobs.retire()  # 页面一听到就会来读书架，所以等放行以后再说
        return {"dir": str(target), "old": str(old.root.absolute())}

    @contextmanager
    def _still(self, service: Service) -> Iterator[None]:
        """里面没有请求、没有后台线程在碰书，也不会有新的。"""
        with self._turn:
            if self._moving:
                raise Conflict(MOVING)
            self._moving = True
        try:
            with self._turn:
                if not self._turn.wait_for(lambda: not self._inside, _PATIENCE):
                    raise Conflict("还有事没做完，请稍等一会儿再换位置。")
            self.ensure_movable(service)  # 刚做完的请求可能又开了活
            yield
        finally:
            with self._turn:
                self._moving = False


def _usable(path: str, now: Path) -> Path:
    """他选的或粘贴的路径：能放书才返回。"""
    target = Path(path.strip().strip('"'))
    if not target.is_absolute():
        raise InvalidInput("请填完整的路径，例如 D:\\我的小说。")
    target = target.resolve()
    if not target.is_dir():
        raise InvalidInput(f"找不到这个文件夹：{target}")
    if target == now.resolve():
        raise InvalidInput("书现在就放在这个文件夹里。")
    if any(target.is_relative_to(x) for x in _OWN_CODE):
        raise InvalidInput("这是软件自己的文件夹，请换一个。")
    if any((x / db.DB_FILE).is_file() for x in (target, *target.parents)):
        raise InvalidInput("这是某一本书的文件夹，请选它外面的那一层。")
    try:
        tempfile.TemporaryFile(dir=target).close()
    except OSError:
        raise InvalidInput(f"这个文件夹不让写入，请换一个：{target}") from None
    return target
