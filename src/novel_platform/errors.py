class NovelPlatformError(Exception):
    """本项目所有自定义异常的基类。"""


class NotFound(NovelPlatformError):
    """要找的小说、故事卡不存在（章挂在故事卡下，没有单独的“章不存在”，卡不存在才报这个）。消息里写清是哪一种。"""


class InvalidInput(NovelPlatformError):
    """调用方给的值不合法：novel_id 的形状不对、设定文件名不认识。"""


class BookVersionError(NovelPlatformError):
    """这本书的库和现在的软件对不上：版本太旧、太新，或升级没做成。消息里写清是哪一种、书有没有被改动。"""


# ---- LLM / Agent ----
class LLMError(NovelPlatformError):
    """调用模型失败（网络、鉴权、空响应）。"""


class AgentOutputError(NovelPlatformError):
    """模型返回的内容不符合约定格式，无法解析。"""
