"""一章一章往下定：阶段卡 → 这一章写什么 →（写转折点时）怎么选 → 补成一段给他看 → 建章开写。AI 起草，作者定。

run           对外的入口，按草稿的种类分给下面四个
stage_card    阶段卡，和只提一个转折点
next_chapter  这一章写什么
turning       转折点怎么选
brief         补成一段给他看，他点了才写；passage 是那段话怎么算
make          建章、画点、开写
material      给模型看的材料，三处看同一份
drafting      起草的公用部分

外面只用这几个：
draft         起草、照一句意见重来、换一批，是一件后台活（kind 是 KIND）
box           定这一章的空框里先有什么
begin         他在空框里写好了，往下走，也是后台活
settle        作者定下一份草稿
drop          他先不定：丢掉，退回到上一步
answer        他嘴上选定的，换成 settle 要的样子
another_turn  只换、只提一个转折点，也是后台活
redo          照作者在聊天里的一句话重来，正想着的也行
resume        接着停了、出错的起草
same_skills   在卡上重来时，照样用他为这一份指定过的 Skill
shown、told   草稿摆给作者看的样子，和写给聊天 AI 看的样子
stage_text    定下的一张阶段卡写给模型看
names_of      草稿和阶段卡里的引用叫什么名字
草稿存在 storage/drafts.py，body 的形状写在 stage_card、next_chapter、turning、brief 的开头。
"""

from novel_platform.outline.drafting import KIND
from novel_platform.outline.material import names_of, stage_text
from novel_platform.outline.next_chapter import begin
from novel_platform.outline.run import answer, box, draft, drop, redo, resume, same_skills, settle, shown, told
from novel_platform.outline.stage_card import another_turn

__all__ = [
    "KIND",
    "another_turn",
    "answer",
    "begin",
    "box",
    "draft",
    "drop",
    "names_of",
    "redo",
    "resume",
    "same_skills",
    "settle",
    "shown",
    "stage_text",
    "told",
]
