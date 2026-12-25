"""前端里不碰页面的纯函数（tests/js/*.test.mjs）：用 node 自带的测试跑，这里只负责让 pytest 带着它们。

单独跑：node --test tests/js/route_layout.test.mjs
"""

import shutil
import subprocess
from pathlib import Path

import pytest

SUITES = sorted((Path(__file__).parent / "js").glob("*.test.mjs"))

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="没有装 node")


def test_there_are_suites_to_run():
    assert SUITES


@pytest.mark.parametrize("suite", SUITES, ids=lambda p: p.name)
def test_node_suite_passes(suite):
    done = subprocess.run(["node", "--test", str(suite)], capture_output=True, text=True, encoding="utf-8", check=False)
    assert done.returncode == 0, done.stdout[-4000:] + done.stderr[-2000:]
