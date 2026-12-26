"""服务商的模型清单里，哪些是能聊天写字的。只去掉名字上看得明白的，拿不准的留下。

清单里直接写着用途的（谷歌的 supportedGenerationMethods、OpenRouter 的输出类型），在 providers 取清单时就按它去掉了。
"""

import re
from collections.abc import Iterable

from novel_platform.storage.model_lists import Listed

# 名字里单独成段的词：gpt-image-2 算，imagenary 不算
_OTHER_WORK = (
    *("image", "images", "imagen", "dall-e", "flux", "midjourney", "stable-diffusion"),
    *("audio", "speech", "voice", "tts", "asr", "stt", "whisper", "transcribe", "transcription"),
    *("video", "sora", "veo"),
    *("embed", "embedding", "embeddings", "bge", "rerank", "reranker"),
    *("moderation", "guard", "safeguard", "shieldgemma"),
    *("realtime", "robotics", "computer-use"),
)
_DAY = r"(?:0[1-9]|1[0-2])-?(?:0[1-9]|[12]\d|3[01])"
_DATE = re.compile(rf"[-@](?:20\d\d-?{_DAY}|{_DAY}|(?:0[1-9]|1[0-2])-20\d\d)(?=$|[-:])")


def undated(name: str) -> str:
    """去掉名字里的日期：gpt-5-2025-08-07、qwen-plus-0112、claude-haiku-4-5@20251001。没有日期就是原样。"""
    return _DATE.sub("", name)


def for_writing(listed: Iterable[Listed], also_not: tuple[str, ...] = ()) -> list[Listed]:
    """能聊天写字的那些，先后不变。also_not 是这一家另外要去掉的词。带日期的快照，有不带日期的同一个就不要。"""
    words = "|".join(re.escape(w) for w in (*_OTHER_WORK, *also_not))
    other_work = re.compile(rf"(?:^|[-_./: ])(?:{words})\d*(?=$|[-_./: ])", re.IGNORECASE)
    chat = {m.name: m for m in listed if not other_work.search(m.name)}
    return [m for name, m in chat.items() if undated(name) == name or undated(name) not in chat]
