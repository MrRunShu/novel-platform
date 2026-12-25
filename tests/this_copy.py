"""拦住「跑到另一份代码上」「写到另一份的书里」：这台机器上还有用户平时用的那一份 novel_platform（这一份是它的
git worktree），全局 Python 里装的也是那一份。pytest 靠 pyproject 里的 pythonpath 用到这一份；直接起程序
（fake_app、溢出检查、prompt_check 的脚本）用错了 Python 或工作目录，就会跑到那一份，读它的 .env、动它的书。
凡是起程序的入口，在导入 novel_platform 之前调一次 check()；它顺带把真的系统钥匙串锁住。"""

import os
import sys
from pathlib import Path

from fake_keys import lock_keyring

REPO = Path(__file__).resolve().parent.parent
SRC = REPO / "src"


def _main_copy() -> Path | None:
    """这一份是 git worktree 时，主工作区（用户平时用的那一份）的目录；不是 worktree 就没有「另一份」，返回 None。
    worktree 的 .git 是个文件，里面一行 "gitdir: <主工作区>/.git/worktrees/<名字>"。"""
    marker = REPO / ".git"
    if not marker.is_file():
        return None
    gitdir = Path(marker.read_text(encoding="utf-8").strip().removeprefix("gitdir:").strip())
    return gitdir.parent.parent.parent.resolve()


def check() -> None:
    """novel_platform 不是从这一份的 src 导入的，或数据目录落在另一份代码里，就退出。"""
    lock_keyring()
    import novel_platform

    loaded = Path(novel_platform.__file__).resolve()
    if not loaded.is_relative_to(SRC):
        sys.exit(f"novel_platform 是从 {loaded.parent} 导入的，不是这一份代码。用 {REPO / '.venv'} 里的 Python 跑。")
    other = _main_copy()
    if other is None:
        return
    # 应用的数据目录：环境变量 DATA_DIR，没设就是当前目录下的 data/novels（config.load_settings）
    for data in {Path(os.environ.get("DATA_DIR") or "data/novels").resolve(), (Path.cwd() / "data/novels").resolve()}:
        if data.is_relative_to(other):
            sys.exit(
                f"数据目录 {data} 在另一份代码 {other} 里，那是用户在用的书。换个工作目录，或把 DATA_DIR 指到临时文件夹。"
            )
