"""「世界观补完」的 LangGraph 图：详细模式一步一步问，快速模式直接起草；设定写进文件，系统只提醒、不替作者做主。

  详细：START -> question -> answer -> question ... -> draft -> step_review -> commit_step -> 下一步 question
  快速：START -> draft -> commit_step -> 下一步 draft ... -> final_review -> confirm -> END
  调模型的节点（question 追问、draft、final_review）出错 -> error_pause（等作者 retry）-> 回到出错的节点

- 节点只做一件事；读写设定走 storage.py，拼输入走 context.py，调模型走 llm.ask，解析走 parsing.py。
- 图的状态里只放纯数据：设定永远从磁盘现读，不在状态里攒副本；draft 只放当前这一步刚起草、还没写盘的新稿。
- answer、step_review、confirm、error_pause 用 interrupt() 暂停等人。恢复时节点从头重跑，所以 interrupt 之前不能有副作用；
  写盘全在 commit_step 里，它在 interrupt 之后。
- 回复的合法性由调用方（service）在 resume 之前校验，这里只管流向。
"""

import functools
from pathlib import Path
from typing import Callable, Optional, TypedDict

from langchain_core.language_models import BaseChatModel
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from novel_platform import context, storage
from novel_platform.errors import AgentOutputError, InvalidInput, LLMError
from novel_platform.llm import ask
from novel_platform.parsing import parse_docs, parse_followup, parse_issues

_SKIPPED = {'id': '', 'question': '（本步问题）', 'answer': '作者跳过'}  # 作者跳过一张卡时记的那一条


# total=False 只是让 TypedDict 允许缺字段；所有字段都由 start_input 初始化，节点里可以直接 state['x'] 读
class WorldState(TypedDict, total=False):
    novel_id: str
    mode: str  # 'detailed' / 'quick'
    idea: str  # 作者的一句话想法（快速模式用）
    step: int  # 当前第几步（下标）
    rounds: int  # 本步已追问几轮
    answers: dict  # {步骤 id: [{'id', 'question', 'answer'}]}
    card: Optional[dict]  # 等作者回答的问题卡 {'questions': [...]}
    suggestions: list  # 本步的建议（追问判断 done 时给出）
    draft: dict  # {文件名: 全文}：本步刚起草、还没写盘的新稿
    feedback: str  # 作者对上一版稿子的反对意见
    issues: list  # 通读发现的漏洞
    decision: Optional[dict]  # 作者最近一次的回复（出错暂停时记 retry 要回到的节点）
    error: Optional[dict]  # 模型出错时 {'node', 'message'}，没出错为 None


def step_index(guide: dict, step_id: str) -> int:
    """步骤 id 在指导文件 steps[] 里的下标；没有这一步抛 InvalidInput。定位步骤只在这一处写。"""
    for index, step in enumerate(guide['steps']):
        if step['id'] == step_id:
            return index
    raise InvalidInput(f'没有这个步骤: {step_id!r}')


def start_input(novel_id: str, mode: str, idea: str, step_index: int = 0) -> dict:
    """一次新运行的初始状态。同一个 thread_id 的状态通道会在两次运行之间保留（失败残留），
    所以所有运行级字段都在这里显式重置。step_index 指定从第几步开始（下标），缺省第 1 步。"""
    return {
        'novel_id': novel_id, 'mode': mode, 'idea': idea, 'step': step_index, 'rounds': 0, 'answers': {},
        'card': None, 'suggestions': [], 'draft': {}, 'feedback': '', 'issues': [],
        'decision': None, 'error': None,
    }


def step_task(guide: dict, step_id: str) -> dict:
    """本步任务：从指导文件的 steps[] 和顶层 docs[].spec 组出来，拼成文本由 context 负责。"""
    step = next(s for s in guide['steps'] if s['id'] == step_id)
    specs = {d['name']: d['spec'] for d in guide['docs']}
    return {
        'title': step['title'], 'required': step['required'],
        'docs': [{'name': name, 'spec': specs[name]} for name in step['docs']],
        'questions': step['questions'],
    }


def _answer_text(answer: dict) -> str:
    """一题的回答：选的项和自己写的拼成一段。"""
    parts = []
    if answer.get('choices'):
        parts.append('、'.join(answer['choices']))
    if answer.get('text', '').strip():
        parts.append(answer['text'].strip())
    return '；'.join(parts)


def _records(card: dict, answers: dict) -> list:
    """把作者对一张卡的回答整理成记录；没答的题不记。"""
    records = []
    for q in card['questions']:
        text = _answer_text(answers.get(q['id'], {}))
        if text:
            records.append({'id': q['id'], 'question': q['question'], 'answer': text})
    return records


def _missing(step: dict, records: list) -> list:
    """用本步 required 对比已答项，生成一句「还缺：…」；没缺返回空列表。"""
    answered = {r['id'] for r in records}
    headers = [q['header'] for q in step['questions'] if q['id'] in step['required'] and q['id'] not in answered]
    return ['还缺：' + '、'.join(headers)] if headers else []


def _catch_model_errors(node: Callable) -> Callable:
    """调模型的节点用：出错时不往外抛，把错误记进状态（转到 error_pause）；成功时清掉 error。"""

    @functools.wraps(node)
    def wrapper(state: WorldState) -> dict:
        try:
            return {**node(state), 'error': None}
        except (LLMError, AgentOutputError) as exc:
            return {'error': {'node': node.__name__, 'message': str(exc)}}

    return wrapper


def build_worldbuild_graph(guide: dict, root: Path, novel_id: str, get_model: Callable[[], BaseChatModel], checkpointer):
    """guide 是 parse_guide 校验过的指导文件；root、novel_id 定位这本小说（节点里读写设定）；
    get_model 是工厂：没配 key 也能启动，调用时才报错。"""
    steps = guide['steps']
    total = len(steps)
    doc_names = [d['name'] for d in guide['docs']]

    def where(state: WorldState) -> dict:
        """暂停内容里共有的位置信息；通读 / 出错时步骤已走完，取最后一步。"""
        index = min(state['step'], total - 1)
        return {'step': steps[index]['id'], 'index': index, 'total': total}

    @_catch_model_errors
    def question(state: WorldState) -> dict:
        step = steps[state['step']]
        records = state['answers'].get(step['id'])
        if not records:  # 固定问题还没发过：直接用指导文件里的问题，不调模型
            return {'card': {'questions': step['questions']}, 'suggestions': []}
        if state['rounds'] >= guide['max_rounds']:  # 追问上限由程序卡住，不再调模型
            return {'card': None, 'suggestions': _missing(step, records)}
        text = context.followup_input(
            step_task(guide, step['id']), records, storage.read_docs(root, novel_id, doc_names),
        )
        reply = ask(get_model(), 'worldbuild_followup', text, parse_followup, format_retries=1)
        if reply['done']:
            return {'card': None, 'suggestions': reply['suggestions']}
        return {'card': reply['card'], 'suggestions': [], 'rounds': state['rounds'] + 1}

    def after_question(state: WorldState) -> str:
        if state['error']:
            return 'error_pause'
        return 'answer' if state['card'] else 'draft'

    def answer(state: WorldState) -> dict:
        reply = interrupt({'kind': 'question', **where(state), 'card': state['card']})
        step_id = steps[state['step']]['id']
        action = reply['action']
        if action == 'answer':
            new = _records(state['card'], reply['answers'])
            if new:
                records = state['answers'].get(step_id, []) + new
                return {'decision': reply, 'answers': {**state['answers'], step_id: records}}
            reply, action = {'action': 'skip'}, 'skip'  # 全空回答当作作者跳过，不再发同一张卡
        if action == 'skip':
            records = state['answers'].get(step_id, []) + [dict(_SKIPPED)]
            return {'decision': reply, 'answers': {**state['answers'], step_id: records}, 'suggestions': []}
        if action == 'rest_auto':
            return {'decision': reply, 'mode': 'quick'}
        # back：回到上一步的审阅；已答的不清空，磁盘上的文件就是它的稿子
        return {'decision': reply, 'step': state['step'] - 1, 'rounds': 0, 'draft': {}, 'suggestions': []}

    def after_answer(state: WorldState) -> str:
        return {'answer': 'question', 'skip': 'draft', 'rest_auto': 'draft', 'back': 'step_review'}[state['decision']['action']]

    @_catch_model_errors
    def draft(state: WorldState) -> dict:
        step_id = steps[state['step']]['id']
        task = step_task(guide, step_id)
        names = [d['name'] for d in task['docs']]
        text = context.draft_input(
            task, state['answers'].get(step_id, []), state['idea'] if state['mode'] == 'quick' else '',
            storage.read_docs(root, novel_id, doc_names), state['feedback'], state['draft'],  # draft 是被反对的上一版
        )
        new = ask(get_model(), 'worldbuild_draft', text, lambda reply: parse_docs(reply, names), format_retries=1)
        return {'draft': new}

    def after_draft(state: WorldState) -> str:
        if state['error']:
            return 'error_pause'
        return 'step_review' if state['mode'] == 'detailed' else 'commit_step'

    def step_review(state: WorldState) -> dict:
        # draft 为空（从下一步 back 回来）时，本步的文件就在磁盘上
        names = [d['name'] for d in step_task(guide, steps[state['step']]['id'])['docs']]
        docs = state['draft'] or storage.read_docs(root, novel_id, names)
        reply = interrupt({'kind': 'step_review', **where(state), 'docs': docs, 'suggestions': state['suggestions']})
        if reply['action'] == 'object':
            return {'decision': reply, 'feedback': reply['feedback']}
        return {'decision': reply}

    def after_step_review(state: WorldState) -> str:
        return {'approve': 'commit_step', 'object': 'draft'}[state['decision']['action']]

    def commit_step(state: WorldState) -> dict:
        # 唯一写盘的节点；draft 为空（从下一步 back 回来后直接同意）则没有新稿可写
        if state['draft']:
            storage.write_docs(root, novel_id, state['draft'], doc_names)
        return {'draft': {}, 'step': state['step'] + 1, 'rounds': 0, 'feedback': '', 'suggestions': [], 'card': None}

    def after_commit(state: WorldState) -> str:
        if state['step'] >= total:
            return 'final_review'
        return 'draft' if state['mode'] == 'quick' else 'question'

    @_catch_model_errors
    def final_review(state: WorldState) -> dict:
        docs = storage.read_docs(root, novel_id, doc_names)
        text = context.review_input(docs)
        return {'issues': ask(get_model(), 'worldbuild_review', text, lambda reply: parse_issues(reply, docs), format_retries=1)}

    def after_final_review(state: WorldState) -> str:
        return 'error_pause' if state['error'] else 'confirm'

    def confirm(state: WorldState) -> dict:
        reply = interrupt({'kind': 'final', **where(state), 'issues': state['issues']})
        if reply['action'] == 'redo':  # 从该步的固定卡重来，其他步骤的文件原样保留
            step_id = reply['step']
            return {
                'decision': reply, 'step': step_index(guide, step_id), 'rounds': 0,
                'answers': {**state['answers'], step_id: []}, 'mode': 'detailed', 'draft': {},
                'feedback': '', 'suggestions': [], 'card': None, 'issues': [],
            }
        return {'decision': reply}

    def after_confirm(state: WorldState) -> str:
        return END if state['decision']['action'] == 'confirm' else 'question'

    def error_pause(state: WorldState) -> dict:
        error = state['error']
        reply = interrupt({'kind': 'error', **where(state), 'message': error['message']})
        return {'decision': {**reply, 'node': error['node']}, 'error': None}

    def after_error(state: WorldState) -> str:
        return state['decision']['node']

    def start_route(state: WorldState) -> str:
        return 'draft' if state['mode'] == 'quick' else 'question'

    g = StateGraph(WorldState)
    nodes = (
        question, answer, draft, step_review, commit_step, final_review, confirm, error_pause,
    )
    for fn in nodes:
        g.add_node(fn.__name__, fn)
    g.add_conditional_edges(START, start_route, ['draft', 'question'])
    g.add_conditional_edges('question', after_question, ['error_pause', 'answer', 'draft'])
    g.add_conditional_edges('answer', after_answer, ['question', 'draft', 'step_review'])
    g.add_conditional_edges('draft', after_draft, ['error_pause', 'step_review', 'commit_step'])
    g.add_conditional_edges('step_review', after_step_review, ['commit_step', 'draft'])
    g.add_conditional_edges('commit_step', after_commit, ['final_review', 'draft', 'question'])
    g.add_conditional_edges('final_review', after_final_review, ['error_pause', 'confirm'])
    g.add_conditional_edges('confirm', after_confirm, [END, 'question'])
    g.add_conditional_edges('error_pause', after_error, ['question', 'draft', 'final_review'])
    return g.compile(checkpointer=checkpointer)
