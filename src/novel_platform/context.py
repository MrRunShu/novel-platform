"""把书名和设定文件整理成给模型的文本。纯函数：不读文件，不调模型。"""

from typing import Optional

_EMPTY = "（未填写）"


def _or_empty(text: str) -> str:
    """去首尾空白；空的写「（未填写）」。"""
    return text.strip() or _EMPTY


def _qa_lines(answers: list) -> list:
    """本步的问答：每条一问一答，作者跳过的也写出来；还没有就写「（还没有）」。"""
    if not answers:
        return ['（还没有）']
    lines = []
    for item in answers:
        lines += [f"- 问：{item['question']}", f"  答：{item['answer']}"]
    return lines


def _docs_lines(docs: dict, heading: str = '###') -> list:
    """已有设定：每份一段（标题级别由 heading 定），空的写「（未填写）」。同名文件的现有全文就是原稿。"""
    lines = []
    for name, text in docs.items():
        lines += ['', f'{heading} {name}', _or_empty(text)]
    return lines



def followup_input(task: dict, answers: list, docs: dict, draft: Optional[dict] = None, feedback: str = '') -> str:
    """追问的输入：本步标题 + 必需项 + 本步已有问答 + 前面已定稿的设定；
    作者对稿子提了意见时（feedback 非空）再追加「作者的修改意见」和「当前稿子」（draft，{文件名: 全文}）。
    task 是 {'title', 'required', 'docs', 'questions'}（见 worldbuild_graph.step_task）。"""
    texts = {q['id']: q['question'] for q in task['questions']}
    lines = ['## 本步任务', f"步骤：{task['title']}", '必需项（作者必须答到）：']
    lines += [f'- {i}：{texts[i]}' for i in task['required']] or ['（没有）']
    lines += ['', '## 本步已有的问答'] + _qa_lines(answers)
    lines += ['', '## 前面步骤已定稿的设定'] + _docs_lines(docs)
    if feedback.strip():
        lines += ['', '## 作者的修改意见', feedback.strip(), '', '## 当前稿子'] + _docs_lines(draft or {})
    return '\n'.join(lines)


def plan_input(
    task: dict,
    docs: dict,
    answers: list,
    idea: str,
    title: str,
    outline: Optional[str] = None,
    cards: Optional[list] = None,
    feedback: str = '',
    previous: Optional[str] = None,
) -> str:
    """章节规划的输入（追问和起草共用）：本次要生成什么 + 设定 + 本轮问答 + 一句话想法 + 书名；
    生成故事卡时再带卷纲和这一卷已有的故事卡；重写时再带上一版稿子和作者的修改意见。
    task 是 plan_guide.json 里一个目标的 {'title', 'spec', 'required', 'questions'}；
    outline、cards 为 None 表示不传（生成卷纲时），对应段不出现；
    cards 是 [{'id', 'position', 'title'}]，只放编号、位置和标题；previous 是上一版稿子全文。"""
    lines = ['## 本次要生成', f"要写的东西：{task['title']}"]
    lines += ['说明：', task['spec']]
    lines += ['', '必需项（作者必须答到）：']
    if not task['required']:
        lines += ['（没有）']
    for q in task['questions']:
        if q['id'] in task['required']:
            lines += [f"- {q['id']}：{q['question']}"]
    lines += ['', '## 设定'] + _docs_lines(docs)
    lines += ['', '## 本轮问答'] + _qa_lines(answers)
    if idea.strip():
        lines += ['', '## 作者的一句话想法', idea.strip()]
    lines += ['', f"## 作品：{title}"]
    if outline is not None:
        lines += ['', '## 卷纲', _or_empty(outline)]
    if cards is not None:
        lines += ['', '## 这一卷已有的故事卡']
        if not cards:
            lines.append('（还没有）')
        for card in cards:
            lines += [f"- {card['id']}（{card['position'] or '不指定'}）{card['title']}"]
    if previous is not None:
        lines += ['', '## 你上一版的稿子', previous.strip()]
    if feedback.strip():
        lines += ['', '## 作者的修改意见', feedback.strip()]
    return '\n'.join(lines)

def chapter_input(task, docs, outline, card, chapters, rag_skill, answers, idea,
                  feedback='', previous=None) -> str:
    """写章的输入（追问和起草共用）：本次要生成什么 + 设定 + 前情提要 + 写作技巧 + 作者的意见。
    task 是 plan_guide.json 里 chapter 目标的 {'title', 'spec', 'required', 'questions'}；
    docs 是 {设定文件名: 全文}；outline 是卷纲全文；card 是这张故事卡；chapters 是本卡已写的章 [{'no', 'title', 'body'}]；
    idea 是作者启动时写的这一章的要求；重写时 previous 是上一版 {'title', 'body'}，feedback 是作者的修改意见。
    各段按槽位表依次拼，内容为空的槽位整段不输出。"""
    lines = ['## 本次要生成', f"要写的东西：{task['title']}"]
    lines += ['说明：', task['spec']]
    lines += ['','必需项（作者必须回答）：']
    if not task['required']:
        lines += ['没有必需项']
    for q in task['questions']:
        if q['id'] in task['required']:
            lines += [f" - {q['id']}: {q['question']}"]
    context = ['### 卷纲： ', _or_empty(outline)]
    context += [f"#### 故事卡: {card['id']} {card['title']}", _or_empty(card['body']) ]
    rag = [_or_empty(rag_skill)]
    for chapter in chapters:
        context += [f"##### 章节： {chapter['no']} {chapter['title']}", _or_empty(chapter['body'])]
    opinion = ['### 本轮问答'] + _qa_lines(answers)
    if idea.strip():
        opinion += ['', '### 这一章的要求', idea.strip()]
    if previous is not None:
        opinion += ['', '### 你上一版的稿子', f"标题：{previous['title']}", '', previous['body'].strip()]
    if feedback.strip():
        opinion += ['', '### 作者的修改意见', feedback.strip()]

    slots = [
        ('设定', _docs_lines(docs)),
        ('前情提要', context),
        ('伏笔系统', []),  # 占位：伏笔系统另有设计，本轮不填
        ('写作技巧', rag),
        ('预留', []),  # 占位：给以后其它输入
        ('作者的意见', opinion)
    ]
    for name, body in slots:
        if not body:
            continue
        lines += ['', f"## {name}"] + body
    return '\n'.join(lines)

def draft_input(
    task: dict,
    answers: list,
    idea: str,
    docs: dict,
    feedback: str,
    previous: Optional[dict] = None,
) -> str:
    """起草的输入：本步要写的文件及说明 + 本步回答或作者的一句话想法 + 已有设定；
    作者反对时再追加被反对的上一版稿子（previous，{文件名: 全文}）和反对意见。"""
    lines = ['## 本步任务', f"步骤：{task['title']}", '本步要写的文件：']
    for doc in task['docs']:
        lines += ['', f"### {doc['name']}", doc['spec']]
    if answers:
        lines += ['', '## 本步回答'] + _qa_lines(answers)
    if idea.strip():
        lines += ['', '## 作者的一句话想法', idea.strip()]
    if not answers and not idea.strip():
        lines += ['', '## 作者的材料', '作者没有给任何材料，请按前面的设定和类型惯例补全']
    lines += ['', '## 前面步骤已定稿的设定'] + _docs_lines(docs)
    if feedback.strip():
        if previous:
            lines += ['', '## 你上一版的稿子']
            for name, text in previous.items():
                lines += [f'【{name}】', text.strip()]
        lines += ['', '## 作者的反对意见', feedback.strip()]
    return '\n'.join(lines)


def review_input(docs: dict) -> str:
    """通读的输入：全部设定，每份以『【文件名】』开头。"""
    return '\n\n'.join(f"【{name}】\n{_or_empty(text)}" for name, text in docs.items())
