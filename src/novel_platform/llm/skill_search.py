"""技巧检索用的向量接口：跟着设置里 Google 的密钥走，没有就说明为什么没启用。写作不靠它，出什么错都不往外抛。"""

import logging
import threading

from novel_platform.llm import trace
from novel_platform.llm.providers import GOOGLE_EMBED_MODEL, google_embeddings
from novel_platform.skills import index, library
from novel_platform.storage.app_settings import Access

_log = logging.getLogger(__name__)
_NO_KEY = "技巧检索未启用：需要连接 Google Gemini。"
PROVIDER = "google"  # 现在只会用这一家的向量接口


class SkillSearch:
    def __init__(self):
        self.problem = _NO_KEY

    def install(self, access: Access | None, default_url: str) -> None:
        """按现在的密钥装上向量接口，并在后台先建好索引，免得第一次检索时卡住。access 是 None 就卸下。"""
        self.problem = self._install(access, default_url)
        if self.problem:
            index.clear_embedder()
        else:
            threading.Thread(target=_warm_up, daemon=True).start()

    def _install(self, access: Access | None, default_url: str) -> str:
        """返回没装成的原因，装好了是空串。"""
        if access is None or access.key is None:
            return _NO_KEY
        try:
            made = google_embeddings(access.key, access.base_url or default_url)
        except Exception as exc:  # noqa: BLE001 各种原因都一样：检索不可用，写作照常
            _log.warning("向量接口没建成", exc_info=True)
            return f"技巧检索未启用：{trace.redact(str(exc))}"
        index.set_embedder(made.embed_documents, made.embed_query, f"{PROVIDER}:{GOOGLE_EMBED_MODEL}")
        return ""


def _warm_up() -> None:
    root = library.skills_dir()
    try:
        index.ensure(root, library.load_library(root), wait=True)
    except Exception:  # noqa: BLE001 建不成就等第一次检索时再试，那时失败会记警告
        _log.warning("技巧索引预热没成功", exc_info=True)
