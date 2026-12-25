"""文字溢出检查：一条命令跑完。

python tests/overflow_check/run_overflow_check.py
建压力书 -> 起应用 -> 用浏览器逐页量尺寸 -> 打印结果。
退出码：0 = 没发现溢出；1 = 发现了溢出；2 = 检查本身没跑成（应用没起来、建书失败、浏览器启动失败等）。
"""

import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

HERE = Path(__file__).parent
REPO = HERE.parent.parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import this_copy

try:
    this_copy.check()
except SystemExit as wrong_copy:  # 退出码 1 留给「发现了溢出」
    print(wrong_copy, file=sys.stderr)
    sys.exit(2)
import stress_book

SCAN_JS = (HERE / "scan.js").read_text(encoding="utf-8")
START_TIMEOUT = 30
NORMAL_VIEWPORT = {"width": 1440, "height": 900}
WIDE_VIEWPORT = {"width": 2200, "height": 1000}
PAGE_SETTLE_MS = 2000
EXPAND_SETTLE_MS = 1000
# 人物页的资源行默认收起，每次变化（.pchg__delta 等）展开后才渲染；只点行头部的展开箭头，不碰会改数据的按钮
EXPAND_JS = "document.querySelectorAll('.pres__head[aria-expanded=\"false\"]').forEach((b) => b.click())"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def tail(log: Path, n: int = 30) -> str:
    return "\n".join(log.read_text(encoding="utf-8", errors="replace").splitlines()[-n:])


def wait_until_up(base: str, server: subprocess.Popen, log: Path) -> None:
    """启动失败时把应用日志末尾带进报错，不然只知道“没起来”。"""
    deadline = time.time() + START_TIMEOUT
    while time.time() < deadline:
        if server.poll() is not None:
            raise RuntimeError(f"应用进程提前退出，退出码 {server.returncode}\n{tail(log)}")
        try:
            urllib.request.urlopen(base + "/api/novels", timeout=2)
            return
        except OSError:
            time.sleep(0.5)
    raise RuntimeError(f"应用在 {START_TIMEOUT} 秒内没有启动\n{tail(log)}")


def page_paths(book: dict) -> list[str]:
    n = f"/#/n/{book['novel_id']}"
    node = lambda ref: f"{n}/node/{urllib.parse.quote(ref, safe='')}"
    paths = ["/#/", n, f"{n}/lines", f"{n}/volume/{book['volume']}"]
    paths += [node(f"doc:{book['docs'][name]}") for name in ("大纲", "世界观", "能力与规则")]
    paths += [node(f"person:{book['people'][i]}") for i in (0, 2)]  # 0 有 30 个资源和 10 个状态；2 的名字是无空格长串
    paths += [node(f"faction:{fid}") for fid in book["factions"]]
    paths += [f"{n}/card/{book['volume']}/{cid}" for cid in book["cards"]]
    return paths


def wide_paths(book: dict) -> list[str]:
    """“能力与规则”页只有在大框里（宽 600 以上）才该并排，1440 宽的窗口里这一页的框只有 400 多，量不到，所以再用宽窗口量一次。"""
    return [f"/#/n/{book['novel_id']}/node/{urllib.parse.quote('doc:' + book['docs']['能力与规则'], safe='')}"]


def scan_page(page, url: str) -> list[dict]:
    """加载失败、控制台出现页面错误也算问题，不静默跳过。"""
    errors: list[str] = []
    on_error = lambda e: errors.append(str(e))
    page.on("pageerror", on_error)
    try:
        response = page.goto(url, wait_until="load")
        if response is None or response.status != 200:
            return [
                {"kind": "页面加载失败", "el": "-", "text": f"HTTP {response and response.status}", "over": 0, "n": 1}
            ]
        page.wait_for_timeout(PAGE_SETTLE_MS)
        page.evaluate(EXPAND_JS)
        page.wait_for_timeout(EXPAND_SETTLE_MS)
        found = json.loads(page.evaluate(SCAN_JS))
    finally:
        page.remove_listener("pageerror", on_error)
    for message in errors:
        found.append({"kind": "页面脚本报错", "el": "-", "text": message[:30], "over": 0, "n": 1})
    return found


def print_table(rows: list[tuple[str, dict]]) -> None:
    print(f"{'页面':<60} {'类别':<12} {'元素':<36} {'文字':<30} {'数值':>6} {'条数':>4}")
    for path, r in rows:
        path = re.sub(r"[0-9a-f]{32}", lambda m: m[0][:6], path)  # id 太长，只留前 6 位方便看
        print(f"{path[:60]:<60} {r['kind']:<12} {r['el']:<36} {r['text']:<30} {r['over']:>6} {r['n']:>4}")


def main() -> int:
    server = None
    # 清不掉临时目录不算检查失败，也不许盖住真正的出错原因：.venv 里的 python.exe 是个转接程序，
    # 停掉它之后真正的服务进程要晚一点才退，那一会儿日志文件还被占着
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        data_dir = Path(tmp) / "data"
        data_dir.mkdir()
        skills_dir = Path(tmp) / "skills"
        skills_dir.mkdir()
        log = Path(tmp) / "app.log"
        with log.open("w", encoding="utf-8") as log_file:
            try:
                book = stress_book.build(data_dir)
                print(f"压力书书名长度：{book['title_len']} 字")
                port = free_port()
                base = f"http://127.0.0.1:{port}"
                server = subprocess.Popen(
                    [
                        sys.executable,
                        "-m",
                        "uvicorn",
                        "--factory",
                        "novel_platform.app:create_app",
                        "--port",
                        str(port),
                    ],
                    cwd=REPO,
                    # 起的是这一份代码；技巧库指到空文件夹、密钥置空：不建向量索引，不碰真库，不调真接口
                    env={
                        **os.environ,
                        "PYTHONPATH": str(this_copy.SRC),
                        "DATA_DIR": str(data_dir),
                        "SKILLS_DIR": str(skills_dir),
                        "DEEPSEEK_API_KEY": "",
                        "GOOGLE_API_KEY": "",
                    },
                    stdout=log_file,
                    stderr=subprocess.STDOUT,
                )
                wait_until_up(base, server, log)

                rows: list[tuple[str, dict]] = []
                with sync_playwright() as pw:
                    browser = pw.chromium.launch()
                    try:
                        jobs = [(p, NORMAL_VIEWPORT) for p in page_paths(book)]
                        jobs += [(p, WIDE_VIEWPORT) for p in wide_paths(book)]
                        for path, viewport in jobs:
                            # 每页一个新标签：只有整页加载才拿得到 HTTP 状态，同页换“#”路由拿不到
                            page = browser.new_page(viewport=viewport)
                            rows += [(path, r) for r in scan_page(page, base + path)]
                            page.close()
                    finally:
                        browser.close()
            finally:
                if server is not None:
                    server.terminate()
                    try:
                        server.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        server.kill()

    if not rows:
        print("没有发现文字溢出。")
        return 0
    print_table(rows)
    print(f"\n共 {len(rows)} 条。")
    return 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # noqa: BLE001  # 检查没跑成要和“发现溢出”区分开，所以单独用退出码 2
        print(f"检查没跑成：{type(exc).__name__}: {exc}", file=sys.stderr)
        sys.exit(2)
