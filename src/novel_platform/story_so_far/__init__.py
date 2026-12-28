"""前情：前面的剧情缩短了给模型看，越远越短，书再长也差不多长。对外只有 read。"""

from novel_platform.story_so_far.layers import RECENT, Recap, Segment, read

__all__ = ["RECENT", "Recap", "Segment", "read"]
