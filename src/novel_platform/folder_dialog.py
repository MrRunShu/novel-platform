"""系统自己的「选文件夹」窗口。窗口开在单独的子进程里：tkinter 只能在主线程用，也不能让它拖住服务。

ask 给服务用；这个文件自己当程序跑（python -m novel_platform.folder_dialog <从哪个文件夹看起>）就是那个子进程，
选中的写到标准输出，取消什么都不写。
"""

import subprocess
import sys
import threading
from contextlib import suppress
from pathlib import Path

_COMMAND = [sys.executable, "-m", "novel_platform.folder_dialog"]
_lock = threading.Lock()
_open: subprocess.Popen | None = None  # 现在开着的那个窗口


def ask(start: Path) -> str | None:
    """弹窗，等他选完：选中的文件夹；取消是空串；这台电脑开不了窗口是 None。
    上一个窗口还开着（他刷新过页面，或找不到那个窗口了）就关掉，换成新的。"""
    global _open
    with _lock:
        _stop()
        mine = _open = subprocess.Popen(
            [*_COMMAND, str(start)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    chosen = mine.communicate()[0].decode("utf-8")
    with _lock:
        if _open is not mine:
            return ""
        _open = None
    return None if mine.returncode else chosen


def close() -> None:
    """软件要退出：关掉还开着的窗口。"""
    global _open
    with _lock:
        _stop()
        _open = None


def _stop() -> None:
    if _open is not None:
        _open.kill()


def _main(start: str) -> None:
    import tkinter
    from tkinter import filedialog

    with suppress(AttributeError, OSError):  # 只有 Windows 有；不说的话，放大过的屏幕上窗口是糊的
        import ctypes

        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    root = tkinter.Tk()
    root.withdraw()
    root.attributes("-topmost", True)  # 不然会被浏览器盖住
    chosen = filedialog.askdirectory(parent=root, initialdir=start, title="选择放书的文件夹", mustexist=True)
    sys.stdout.buffer.write(str(chosen or "").encode("utf-8"))


if __name__ == "__main__":
    _main(sys.argv[1])
