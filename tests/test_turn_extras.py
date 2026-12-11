"""llm/context.py 的 with_turn_extras：把技巧一节插在「素材声明」那一行之后，压缩后摘要接在前面时也要插对位置。"""

from novel_platform.llm import context

MATERIAL = "## 这一页的材料\n材料正文"
SKILLS = "### 技巧甲\n\n#### 主旨\n主旨正文"


def author_message(text: str = "作者这句话") -> str:
    return context.chat_input("整卷页", "", None, None, text)


def test_without_a_summary_the_skill_section_goes_right_after_the_material_note():
    content = author_message()
    got = context.with_turn_extras(content, "", SKILLS)
    assert got == (
        f"{context.MATERIAL_NOTE}\n\n{context.PICKED_HEADER}\n{SKILLS}\n\n## 当前位置\n整卷页\n\n## 作者说的话\n作者这句话"
    )
    assert got.index(context.PICKED_HEADER) < got.index("## 当前位置") < got.index("## 作者说的话")


def test_after_compression_a_summary_before_the_first_message_does_not_confuse_the_position():
    """压缩后摘要接在第一条消息前面；最后一条作者消息恰好就是这一条时，技巧一节仍要插在素材声明之后。"""
    summary = "（前面聊过的内容摘要）\n聊过世界观。\n\n"
    plain = author_message()
    got = context.with_turn_extras(summary + plain, "", SKILLS)
    assert got.startswith(summary + context.MATERIAL_NOTE)  # 摘要原样留在最前面
    assert got == summary + context.with_turn_extras(plain, "", SKILLS)  # 和没有摘要时插进去的结果一致
    assert got.count(context.PICKED_HEADER) == 1
    assert got.index(context.MATERIAL_NOTE) < got.index(context.PICKED_HEADER) < got.index("## 当前位置")
    assert got.endswith("## 作者说的话\n作者这句话")  # 作者的话仍是最后一段，没有被切坏


def test_material_skills_and_thought_keep_their_order_with_or_without_a_summary():
    summary = "（摘要）\n\n"
    for prefix in ("", summary):
        got = context.with_turn_extras(prefix + author_message(), MATERIAL, SKILLS, "先听他说完")
        order = [MATERIAL, context.PICKED_HEADER, context.THOUGHT_HEADER, "## 当前位置", "## 作者说的话"]
        positions = [got.index(part) for part in order]
        assert positions == sorted(positions)
        assert got.startswith(prefix + context.MATERIAL_NOTE)


def test_nothing_to_add_returns_the_content_unchanged():
    content = author_message()
    assert context.with_turn_extras(content, "", "") == content
    assert context.with_turn_extras("没有素材声明的一句话", "", SKILLS) == "没有素材声明的一句话"
