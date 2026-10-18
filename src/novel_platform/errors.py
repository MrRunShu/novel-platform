class NovelPlatformError(Exception):
    """本项目所有自定义异常的基类。"""


class NotFound(NovelPlatformError):
    """要找的小说、事实、章节不存在。消息里写清是哪一种。"""


class InvalidInput(NovelPlatformError):
    """调用方给的值不合法：novel_id 的形状不对、段落名不认识。"""


# ---- LLM / Agent ----
class LLMError(NovelPlatformError):
    """调用模型失败（网络、鉴权、空响应）。"""


class AgentOutputError(NovelPlatformError):
    """模型返回的内容不符合约定格式，无法解析。"""
