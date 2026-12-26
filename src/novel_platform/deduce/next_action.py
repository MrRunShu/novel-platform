"""推到哪了（Progress），和接下来该做哪一件事。只看图和进度，不碰库、不调模型：停下、重启、出错以后接着推，都从这里重新算。"""

from enum import Enum

from pydantic import BaseModel

from novel_platform.storage.route import Route

MAX_STEPS = 30  # 一张卡最多推这么多步，到了还没到终点就停下说明
MAX_ROUNDS = 2  # 查出的漏洞最多处理几轮


class Stretch(BaseModel):
    """正在推的一段。新的步排在 stage_id 这个阶段里、before_id 前面。"""

    stage_id: str
    before_id: str | None = None
    rejoin_id: str = ""  # 推完要接上哪一步；空＝往这张卡的终点推
    room: int  # 最多还能推几步
    limited: bool = False  # 作者说推这么几步就停，没到终点也算推完
    until: str = ""  # 作者说的：这一次推哪些事、停在哪；空＝往这张卡的终点推
    arrived: bool = False  # 接上了、到终点了，或到了 until 说的地方
    guide: str = ""  # 推这一段时要照着的：作者的话，或要解决的问题
    old: list[str] = []  # 原来的几步，给模型沿用叫法
    dropped: list[dict] = []  # 原来的几步走过的选择，新的步按先后各顶替一步
    fixing: str = ""  # 在解决哪个漏洞


class Progress(BaseModel):
    stretch: Stretch | None = None
    step_id: str = ""  # 正在推的这一步；空＝该想下一步了
    fork: bool = False  # 这一步选哪条路，后面会很不一样
    note: str = ""  # 重想、重写时要改的地方
    brought: list[str] = []  # 这一步的结果里才冒出来的新东西
    was: dict = {}  # 这一步顶替的原来那一步走过的选择，定下来时留进没选的路（形状见 route.cut）
    redone: bool = False  # 这一步已经照审核的意见重来过一次
    asking: dict | None = None  # 停下来问的是什么 {about, ref, form_id, ask_id}
    lines: list[str] = []  # 这张卡里提出来、还没点头的新线；读出来时已经去掉作者在别处处理过的（desk.progress_of）
    refused: list[str] = []  # 作者说过不要的叫什么

    unregistered: list[str] = []  # 采纳来的步里，还没登记变化的；排头的就是 step_id
    taken: bool = False  # 这几步是采纳的梗概草稿，不是推出来的
    staged: bool = False  # 归过阶段了
    named: bool = False  # 归完以后起过名了
    closed: bool = False  # 它让这一卷往前走了哪一步，记过了

    whole: bool = True  # 推的是整张卡；只改中间一段的不审整张图
    ended: str = ""  # 到了终点的那一步；空＝还没到
    endpoint: str = ""  # 那时的终点写的是什么
    changed: bool = False  # 推完了一段，还没有查过
    round: int = 0  # 查过几轮
    later: list[str] = []  # 下一轮要处理的问题
    queue: list[str] = []  # 这一轮要处理的问题
    ingested: bool = False  # 新东西收进设定了
    fresh: list[str] = []  # 收进来、还没和前面的卡对过的
    told: bool = False  # 梗概写好了

    # 写交代用的
    steps: list[str] = []  # 这次推出来的步
    picked: list[str] = []  # 替作者选了走向的步
    fixed: list[dict] = []  # 有问题重推过的 [{n, text, checked 后来有没有再审过整张图}]
    found: list[str] = []  # 这次记下的问题
    heard: int = 0  # 作者中途说的话，模型读到第几句了
    kept: list[str] = []  # 收进来的东西叫什么
    cleared: list[str] = []  # 提过、后来用不上拿掉了的
    short: str = ""  # 没推到该到的地方
    volume: list[str] = []  # 它让这一卷往前走了哪一步、兑现了哪几件事

    def next_step(self) -> None:
        """正在推的这一步放下，该想下一步了。"""
        self.step_id, self.was, self.fork, self.redone = "", {}, False, False


class Do(Enum):
    THINK = "想出了什么事、有哪几条路"
    APPROVE = "新线、拦路的规矩，问作者要不要"
    CHOOSE = "选一条路"
    RESULT = "写结果"
    REVIEW = "审这一步"
    JOIN = "这一段推完了，看后面还说得通吗"
    REGISTER = "记下采纳的这一步让什么变了"
    STAGE = "归成阶段"
    DESCRIBE = "给阶段起名、写介绍"
    ISSUE = "处理一个漏洞"
    SCAN = "查整张图"
    INGEST = "新东西收进设定"
    CLASH = "新东西和前面的卡打不打架"
    RECAP = "写梗概"
    CLOSE = "这张卡让这一卷往前走了哪一步"
    DONE = "写交代"


def next_action(route: Route, p: Progress, *, asks: bool) -> Do:
    """asks 是关键的地方要停下来问作者。"""
    if p.unregistered:
        return Do.REGISTER
    if p.stretch:
        return _in_stretch(route, p, asks)
    if p.queue:
        return Do.ISSUE
    if not p.staged:
        return Do.STAGE
    undescribed = bool(route.undescribed())
    if undescribed and not p.named:
        return Do.DESCRIBE
    if p.changed and p.round < MAX_ROUNDS:
        return Do.SCAN
    if undescribed:  # 审完又重推过几步
        return Do.DESCRIBE
    if not p.ingested:
        return Do.INGEST
    if p.fresh:
        return Do.CLASH
    if p.ended and not p.told:
        return Do.RECAP
    return Do.CLOSE if p.ended and not p.closed else Do.DONE


def _in_stretch(route: Route, p: Progress, asks: bool) -> Do:
    if not p.step_id:
        return Do.JOIN if p.stretch.arrived or p.stretch.room <= 0 else Do.THINK
    step = route.step(p.step_id)
    if not step["choice"]:
        if asks and not p.fork and to_approve(step, p):  # 有路要选的，和选路合成一问
            return Do.APPROVE
        return Do.CHOOSE if len(step["options"]) > bool(step["event"]) else Do.THINK  # 有变故的至少要有两条路可选
    return Do.RESULT if step["done"] is None else Do.REVIEW


def to_approve(step: dict, p: Progress) -> list[str]:
    """这一步带出来、要作者先点头的：会拦住主角的规矩，新线。返回引用。"""
    rules = [x["ref"] for x in step["new"] if x["pending"] and x["hinders"]]
    return rules + ([f"line:{step['line_id']}"] if step["line_id"] in p.lines else [])
