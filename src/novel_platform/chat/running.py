"""一次正在进行的聊天回复：停止、占位和事件队列。

回复在后台线程里跑，页面只是从队列里读事件：换页面、换对话、关掉聊天栏（连接断开）不影响它跑完并记进历史。
停下来只能靠"停止"。停止有两种时机：
  - 正在等模型：当场收尾（记下停止、放掉占位，作者马上能发下一句），和服务商的连接当场断开（cancelled）；
    后台线程随后再醒来也写不进记忆（dead），也开始不了新的模型调用（model_guard）。
  - 工具正在做事（acting）：工具打断不了，只记下停止标记；这一步做完后在下一次调模型前收尾。
"""

import threading
from queue import SimpleQueue
from typing import Iterator, Optional

from langchain_core.callbacks import BaseCallbackHandler
from langgraph.checkpoint.sqlite import SqliteSaver

from novel_platform.stopping import Stopped, stop_on


class RunningReply:
    def __init__(self, leaves_mark: bool = True) -> None:
        self.leaves_mark = leaves_mark  # 停止以后在对话里记不记「作者在这里点了停止」；只是占位的（退回、手动压缩）不记
        self.cancelled = threading.Event()  # 和 dead 一起变：正在等的模型调用听它的，当场断开（见 stopping.py）
        self.finalizer = None  # 事件流没被读过就被丢掉时放占位用
        self.events: SimpleQueue = SimpleQueue()  # 事件字典；None 表示结束
        self.stopped = False
        self.dead = False  # 停止时已经当场收尾：这次运行之后的任何写入都丢弃
        self.acting = False  # 从某个工具开始做事，到它的结果交给下一次模型调用为止
        self.finished = False  # 已经开始正常收尾，再点停止不算数
        self.human = None  # 这一轮作者的话（HumanMessage）；回答卡时是 None
        self.answered = None  # 回答卡时：(卡的 id, 给模型看的回答 ToolMessage)，停止太早时补进记忆
        self._partial = ("", "")  # (模型消息 id, 已经说出来的字)
        self._lock = threading.Lock()
        self._ended = threading.Event()  # 没有后台线程在跑
        self._ended.set()

    @property
    def partial(self) -> tuple[str, str]:
        return self._partial

    def add_text(self, message_id: str, text: str) -> None:
        old_id, old = self._partial
        self._partial = (message_id, old + text if message_id == old_id else text)

    def start_tool(self) -> bool:
        """工具执行前问一句；停止了返回 False，工具不做事。"""
        with self._lock:
            if self.stopped:
                return False
            self.acting = True
            return True

    def before_model(self) -> None:
        """每次调模型前（此时之前的结果都已经记下）：停止了就到此为止。
        工具里的思考开始前也调它：思考没有副作用，从这里起点停止可以当场掐断，不用等工具做完。"""
        with self._lock:
            self.acting = False
            if self.stopped:
                raise Stopped

    def write(self, action) -> None:
        """这次运行往会话文件里记东西都走这里：当场收尾之后不再记，不会排到停止记录和之后的新消息后面。"""
        with self._lock:
            if not self.dead:
                action()

    def request_stop(self) -> str:
        """返回 'now'（调用方当场收尾）、'later'（工具做完后由运行线程收尾）或 'no'（已经结束了）。"""
        with self._lock:
            if self.finished or self.dead:
                return "no"
            self.stopped = True
            if self.acting:
                return "later"
            self.dead = True
            self.cancelled.set()
            return "now"

    def finish(self) -> bool:
        """开始正常收尾。已经被当场停掉（停止的一方发过事件了）返回 False，调用方什么都不要再发。"""
        with self._lock:
            if self.dead:
                return False
            self.finished = True
            return True

    def follow(self, work: Iterator[dict]) -> Iterator[dict]:
        """在后台线程里跑完 work，这里把它的事件交给调用方；调用方半路不读了，work 照样跑完。"""
        if self.finalizer is not None:
            self.finalizer.detach()  # 从这里起占位归运行线程管

        def pump() -> None:
            try:
                with stop_on(self.cancelled):
                    for event in work:
                        self.events.put(event)
            finally:
                # 当场收尾的那种，最后几个事件和结束标记由停止的一方放：模型线程退得快，抢先放会把它们挡在后面
                if not self.dead:
                    self.events.put(None)
                self._ended.set()

        self._ended.clear()
        threading.Thread(target=pump, daemon=True).start()
        while (event := self.events.get()) is not None:
            yield event

    def wait_ended(self, timeout: float) -> bool:
        """等后台线程退出（它退出前可能还在往书目录里写）；timeout 秒内没退出返回 False。"""
        return self._ended.wait(timeout)

    def model_guard(self) -> BaseCallbackHandler:
        """放进这次运行的回调里：当场收尾之后，模型调用不许再开始，正在吐字的就地掐断。
        停止时工具还在做事（不是 dead）则不拦：那个工具里面的模型调用要让它做完。"""
        return _ModelGuard(self)

    def saver(self, conn) -> SqliteSaver:
        """固定步骤这次运行用的流程检查点存储（flow.db）：当场收尾之后的写入全部丢弃。"""
        return _GuardedSaver(conn, self)


class _ModelGuard(BaseCallbackHandler):
    raise_error = True  # 默认回调里抛的异常只记一条日志，模型照样生成下去
    run_inline = True  # 在模型调用所在的线程里抛，才掐得断它

    def __init__(self, reply: RunningReply) -> None:
        self._reply = reply

    def _check(self) -> None:
        if self._reply.dead:
            raise Stopped("作者点了停止")

    def on_chat_model_start(self, *args, **kwargs) -> None:
        self._check()

    def on_llm_new_token(self, *args, **kwargs) -> None:
        self._check()


class _GuardedSaver(SqliteSaver):
    def __init__(self, conn, reply: RunningReply) -> None:
        super().__init__(conn)
        self._reply = reply

    def put(self, config, checkpoint, metadata, new_versions):
        with self._reply._lock:
            if not self._reply.dead:
                return super().put(config, checkpoint, metadata, new_versions)
        c = config["configurable"]
        return {
            "configurable": {
                "thread_id": c["thread_id"],
                "checkpoint_ns": c.get("checkpoint_ns", ""),
                "checkpoint_id": checkpoint["id"],
            }
        }

    def put_writes(self, config, writes, task_id, task_path: Optional[str] = ""):
        with self._reply._lock:
            if not self._reply.dead:
                super().put_writes(config, writes, task_id, task_path)
