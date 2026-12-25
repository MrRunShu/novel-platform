"""演示页用的本机静态服务器：只听 127.0.0.1，把整个仓库当网站根目录（演示页要引用 frontend/ 下的文件）。

python tests/ui_gallery/serve.py [端口]
然后打开 http://127.0.0.1:端口/tests/ui_gallery/

不用 python -m http.server：Windows 上它按注册表猜类型，有的机器会把 .js 当成 text/plain，浏览器就不肯当模块加载。
"""

import sys
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import ClassVar

REPO = Path(__file__).resolve().parent.parent.parent
PAGE = "/tests/ui_gallery/"
TYPES = {".js": "text/javascript", ".mjs": "text/javascript", ".css": "text/css", ".html": "text/html"}


class Handler(SimpleHTTPRequestHandler):
    # 一条连接接着用：每个文件各开一条的话，整套检查跑下来会把本机的临时端口用光
    protocol_version = "HTTP/1.1"
    extensions_map: ClassVar[dict[str, str]] = {**SimpleHTTPRequestHandler.extensions_map, **TYPES}

    def end_headers(self) -> None:
        self.send_header("Cache-Control", "no-store")  # 改了文件刷新就能看到
        super().end_headers()

    def log_message(self, *args) -> None:
        pass


def make_server(port: int = 0) -> ThreadingHTTPServer:
    """port=0 让系统挑一个空的端口；实际端口在返回值的 server_address[1]。"""
    return ThreadingHTTPServer(("127.0.0.1", port), partial(Handler, directory=str(REPO)))


if __name__ == "__main__":
    server = make_server(int(sys.argv[1]) if len(sys.argv) > 1 else 8777)
    print(f"http://127.0.0.1:{server.server_address[1]}{PAGE}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
