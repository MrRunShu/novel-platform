"""一章一章往下定：阶段卡 → 这一章写什么 →（写转折点时）怎么选 → 建章开写。AI 起草，作者定。

run           对外的入口，按草稿的种类分给下面三个
stage_card    阶段卡，和只提一个转折点
next_chapter  这一章写什么
turning       转折点怎么选
make          建章、画点、开写
material      给模型看的材料，三处看同一份
drafting      起草的公用部分

外面只用这几个：
draft         起草、照一句意见重来、换一批，是一件后台活（kind 是 KIND）
settle        作者定下一份草稿
another_turn  只换、只提一个转折点，也是后台活
end_stage     作者说这个阶段到这里结束。只记下写完了；结束以后的连读由调用方接着做
resume        接着停了、出错的起草
names_of      草稿和阶段卡里的引用叫什么名字
草稿存在 storage/drafts.py，body 的形状写在 stage_card、next_chapter、turning 的开头。
"""

from novel_platform.outline.drafting import KIND
from novel_platform.outline.material import names_of
from novel_platform.outline.run import draft, resume, settle
from novel_platform.outline.stage_card import another_turn
from novel_platform.outline.stage_card import end as end_stage

__all__ = ["KIND", "another_turn", "draft", "end_stage", "names_of", "resume", "settle"]
