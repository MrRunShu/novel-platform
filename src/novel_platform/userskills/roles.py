"""prompts/ 下每一份提示词带不带作者的 Skill，都在这里列清；加一份提示词就在这里加一行，没列的 ask 不让问。

一个 Skill 用在哪，由它自己记着（清单里的 use）：题材类的用在全程，手法类的只用在对应的几步。
"""

EVERYWHERE, PLOT, WORDS, CHECK = "全程", "想剧情", "改文字", "做检查"
USES = (EVERYWHERE, PLOT, WORDS, CHECK)

# 要带的 {提示词: 除了全程的，还带哪几种手法}：写内容、想剧情、审剧情的都在这里
CARRY: dict[str, tuple[str, ...]] = {
    "chat_system": (PLOT, WORDS, CHECK),  # 聊天里什么都可能谈到
    # 开书、搭世界
    "world_base": (),
    "world_rewrite": (),
    "world_check": (CHECK,),
    "twist_ideas": (),
    "idea_review": (CHECK,),
    "hero": (),
    "slot_options": (),
    "book_titles": (),
    "blend_plan": (),
    "blend_items": (),
    # 卷、故事卡、阶段
    "volume_fill": (PLOT,),
    "volume_options": (PLOT,),
    "volume_step": (PLOT,),
    "card_ideas": (PLOT,),
    "stage_card": (PLOT,),
    "stage_turn": (PLOT,),
    "stage_expand": (PLOT,),
    "turning_point": (PLOT,),
    # 推演
    "deduce_think": (PLOT,),
    "deduce_twist": (PLOT,),
    "deduce_result": (PLOT,),
    "review_step": (CHECK,),
    "review_route": (CHECK,),
    "review_rejoin": (CHECK,),
    "review_clash": (CHECK,),
    # 定章
    "chapter_ideas": (PLOT,),
    "chapter_brief": (PLOT,),
    "chapter_split": (PLOT,),
    "chapter_outline": (PLOT,),
    # 写和改
    "chapter_think": (PLOT,),
    "chapter_write": (PLOT, WORDS),
    "chapter_merge": (PLOT, WORDS),
    "chapter_revise": (WORDS,),
    # 检查和审核
    "chapter_check": (CHECK,),
    "stage_review": (CHECK,),
    "card_check": (CHECK,),
    "rework_check": (CHECK,),
    "opinion_revise": (CHECK,),
}

# 不带的 {提示词: 为什么}
PLAIN = {
    "chat_title": "给对话起名，不进书",
    "chat_summary": "压缩聊过的话",
    "read_author": "读懂作者那句话",
    "tidy_no": "归并作者不要的",
    "skill_category": "给 Skill 归类",
    "world_match": "认作者说的是哪份模板",
    "growth_ask": "只判断作者说清了没有",
    "newcomers": "从写好的故事里认名字",
    "step_register": "记账：定好的一步让什么变了",
    "chapter_update": "记账：写完的一章让什么变了",
    "outline_sync": "照作者改过的章纲重新登记",
    "deduce_recap": "把推完的剧情复述给作者",
    "stage_split": "给定好的步归组",
    "stage_describe": "照定好的步写标题和介绍",
    "opinion_places": "找作者的意见说的是哪几段",
    "story_so_far": "把写过的剧情缩短，不添新的",
    "recall_ask": "只列出要去前文里找什么",
    "recall_check": "只列出正文里哪些说法要去前文对",
    "chapter_title": "正文写完了没写章名，补一个",
}

# 不单独问，接在别的提示词后面的几段
PARTS = (
    "book_style",
    "chapter_kinds",
    "check_rules",
    "review_revise",
    "turning_write",
    "writing_style",
)


def wants(role: str, use: str) -> bool:
    """这一步带不带用在 use 的 Skill。"""
    return use == EVERYWHERE or use in CARRY[role]


def require(role: str, carried: bool) -> None:
    """问 role 以前查一次：该带 Skill 的没带，当场报错，不悄悄漏掉。这是代码写漏了，不是作者能改的，所以不用我们自己的错误类型。"""
    if role not in CARRY and role not in PLAIN:
        raise RuntimeError(f"提示词 {role} 没有列在 userskills/roles.py：先写清它带不带 Skill")
    if carried != (role in CARRY):
        raise RuntimeError(
            f"{role} 要带上这本书的 Skill，这次没有给" if role in CARRY else f"{role} 不带 Skill，却给了"
        )
