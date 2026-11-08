"""「章节规划」的 LangGraph 图：先用问题卡和作者讨论，再起草卷纲或故事卡，作者审阅同意后才写盘。

  START -> question -> answer -> question ... -> draft -> review -> commit -> END
  调模型的节点（question 追问、draft）出错 -> error_pause（等作者 retry / 退回 / 放弃）-> 回到出错的节点
  answer、review、error_pause 里作者都可以放弃（END）或退回前面的问题卡

- 节点只做一件事；读写文件走 storage.py，拼输入走 context.py，调模型走 llm.ask，解析走 parsing.py。
- 图的状态里只放纯数据：卷纲和已有故事卡永远从磁盘现读，不在状态里攒副本；draft 只放当前还没写盘的稿子。
- answer、review、error_pause 用 interrupt() 暂停等人。恢复时节点从头重跑，所以 interrupt 之前不能有副作用；
  写盘只在 commit 里，它在 interrupt 之后。
- 回复的合法性由调用方（service）在 resume 之前校验，这里只管流向。

一张图服务两个目标：outline（卷纲，一卷一份整段文字）和 card（故事卡，一次一张）。
两者的区别都放在 TARGETS 配置表里，图里不出现 if target == 'card' 这类分支：
将来多一个目标只加一行配置，不用改流程。
"""

from pathlib import Path
from typing import Callable, Optional, TypedDict

from langchain_core.language_models import BaseChatModel
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from novel_platform import context, storage
from novel_platform.discussion import catch_model_errors, rounds_of, records, prefill, SKIPPED
from novel_platform.errors import InvalidInput
from novel_platform.llm import ask
from novel_platform.parsing import parse_outline, parse_taskcard, parse_followup


# total=False 只是让 TypedDict 允许缺字段；所有字段都由 start_input 初始化，节点里可以直接 state['x'] 读
class PlanState(TypedDict, total=False):
    novel_id: str
    target: str  # 'outline' / 'card'
    idea: str  # 作者的一句话想法，可空
    round: int  # 正在展示的问题卡是第几轮（0 = 指导文件里的固定首卡）
    cards: list  # 下标就是轮次：cards[0] 是 None 占位（首卡取自指导文件，不存副本），之后是模型追问出的卡
    answers: list  # 平铺的问答记录，每条 {'id', 'question', 'answer', 'round', 'choices', 'text'}，格式同 discussion.records 的输出
    card: Optional[dict]  # 等作者回答的问题卡 {'questions': [...]}；None 表示不用再问，进起草
    draft: dict  # 当前草稿：outline 是 {'body'}；card 是 {'id', 'position', 'body'}，id 在首次起草时生成，重写沿用
    feedback: str  # 作者对上一版草稿的修改意见
    revision: int  # 已重写几次
    decision: Optional[dict]  # 作者最近一次的回复（出错暂停时额外记 'node'，retry 回到它）
    error: Optional[dict]  # 模型出错时 {'node', 'message'}，没出错为 None
    result: Optional[dict]  # 走完后的结果：同意写盘后是 {'target', 'id'}（outline 没有 id 则只有 target）；放弃是 {'discarded': True}


def start_input(novel_id: str, target: str, idea: str) -> dict:
    """一次新运行的初始状态。同一个 thread_id 的状态通道会在两次运行之间保留（失败残留），
    所以所有运行级字段都在这里显式重置。"""
    return {
        'novel_id': novel_id, 'target': target, 'idea': idea,
        'round': 0, 'cards': [None], 'answers': [], 'card': None,
        'draft': {}, 'feedback': '', 'revision': 0,
        'decision': None, 'error': None, 'result': None,
    }


def plan_task(guide: dict, target: str) -> dict:
    """本次要生成什么：从规划指导文件取该目标，组成 context.plan_input 的 task 参数。"""
    for item in guide['targets']:
        if item['id'] == target:
            return {'title': item['title'], 'spec': item['spec'],
                    'required': item['required'], 'questions': item['questions']}
    raise InvalidInput(f'没有这个规划目标: {target!r}')


def _write_outline(root: Path, novel_id: str, draft: dict) -> dict:
    storage.write_outline(root, novel_id, draft['body'])
    return {}


def _write_card(root: Path, novel_id: str, draft: dict) -> dict:
    storage.add_card(root, novel_id, draft['id'], draft['position'], draft['body'])
    return {'id': draft['id']}


# 两个目标的全部差异。图的流程对它们一视同仁，只通过这张表取值。
TARGETS = {
    'outline': {
        'draft_role': 'plan_outline_draft',
        'parse': parse_outline,
        'has_id': False,
        'with_context': False,  # 卷纲是最上层，不需要参考别的规划文件
        'write': _write_outline,
    },
    'card': {
        'draft_role': 'plan_card_draft',
        'parse': parse_taskcard,
        'has_id': True,
        'with_context': True,  # 故事卡要对着卷纲和已有的故事卡写，才不会重复、脱节
        'write': _write_card,
    },
}


def build_plan_graph(plan_guide: dict, root: Path, novel_id: str, doc_names: list,
                     get_model: Callable[[], BaseChatModel], checkpointer):
    """plan_guide 是 parse_plan_guide 校验过的规划指导文件；root、novel_id 定位这本小说；
    doc_names 是起草时作为背景带上的设定文件名；get_model 是工厂：没配 key 也能启动，调用时才报错。"""
    # 追问轮数由指导文件定；question 节点要用它判断是否还能追问
    guide_max_rounds = plan_guide['max_rounds']

    def task_of(state: PlanState) -> dict:
        return plan_task(plan_guide, state['target'])

    def cfg_of(state: PlanState) -> dict:
        return TARGETS[state['target']]

    def can_back(state: PlanState) -> bool:
        return bool(state['answers'])

    def _reopen(state: PlanState, target_round: int) -> dict:
        """回到第 target_round 轮的问题卡：保留这一轮及以前的卡和问答（这一轮的答案留给前端预填），
        丢掉之后的（它们会重新生成）；清掉修改意见和旧稿，免得带进下一次起草。
        answer（退回上一轮）、review（退回最后一轮）、error_pause（出错后退回）都走这里，退回的规则只在这一处写。"""
        if target_round == 0:  # 首卡不存副本，永远取指导文件里的固定卡
            card = {'questions': task_of(state)['questions']}
        else:
            card = state['cards'][target_round]
        return {
            'round': target_round,
            'cards': state['cards'][:target_round + 1],
            'answers': [r for r in state['answers'] if r.get('round', 0) <= target_round],
            'card': card,
            'feedback': '', 'draft': {}, 'revision': 0,
        }

    def _context_args(state: PlanState) -> dict:
        """卷纲和已有故事卡是否进输入由目标配置决定；追问和起草共用。"""
        if cfg_of(state)['with_context']:
            return {'outline': storage.read_outline(root, novel_id), 'cards': storage.read_cards(root, novel_id)}
        return {'outline': None, 'cards': None}

    @catch_model_errors
    def question(state: PlanState) -> dict:
        """决定下一张问题卡，或者决定不再问。

        契约：
        - 读 state 的 target、idea、answers、cards、round；返回要更新的字段。
        - 无作答记录（rounds_of(answers) == 0 且 answers 为空）：用指导文件里该目标的固定首卡
          plan_task(plan_guide, target)['questions']，不调模型，返回 card={'questions': ...}、round=0。
        - 已追问轮数（rounds_of(answers)）>= guide_max_rounds：不再调模型，返回 card=None（进起草）。
        - 否则用 context.plan_input(...) 拼输入，再 ask(get_model(), 'plan_followup', text, parse_followup, format_retries=1)。
          plan_input 的 outline / cards 传参规则同 draft（按 cfg['with_context']，可直接用 _context_args(state)），
          previous 传 None，feedback 不传。
        - 模型判 done：返回 card=None（进起草）。
        - 否则把新卡追加进 cards，返回 card=新卡、cards=追加后的列表、round=len(cards)-1。
        - card 为 None 表示不用再问，路由会进起草；出错由 catch_model_errors 记进 error。
        """
        if state['answers'] == []:
           return{'card': {'questions': plan_task(plan_guide, state['target'])['questions']}}
        if rounds_of(state['answers'])  >= guide_max_rounds:
            return {'card': None}
        text = context.plan_input(task_of(state), storage.read_docs(root,novel_id,doc_names),state['answers'], state['idea'], storage.get_meta(root, novel_id)['title'], **_context_args(state))
        new = ask(get_model(), 'plan_followup', text, parse_followup, format_retries=1)
        cards = state['cards'] + [new['card']]
        if new['done']:
            return {'card': None}
        return {'card': new['card'], 'cards': cards, 'round': len(cards) - 1}

    def answer(state: PlanState) -> dict:
        """展示问题卡，等作者回答。

        契约：
        - interrupt({'kind': 'question', 'target': state['target'], 'card': state['card'], 'round': state['round'],
          'answers': prefill(state['answers'], state['round']), 'can_back': state['round'] > 0})。
        - 按 reply['action']：
          'answer'：用 discussion.records(state['card'], reply['answers'], state['round']) 整理后替换本轮记录
            （同一轮不重复堆积：先去掉旧的本轮记录再并入，按轮次排序）；
          'skip'：本轮记一条 discussion.SKIPPED（补上 round、choices、text）；
          'back_round'：返回 _reopen(state, state['round'] - 1)；
          'discard'：返回 {'result': {'discarded': True}}。
        - 所有分支都要返回 'decision': reply。
        - 'answer' 但整张卡一题都没答（records 为空）：当作 'skip' 处理，decision 也记成 {'action': 'skip'}。
          否则 answers 仍为空，question 会再发同一张首卡，作者永远出不去（世界观的 answer 节点同样处理）。
        - interrupt 之前不能有副作用（恢复时节点从头重跑）。
        """
        reply = interrupt({'kind': 'question', 'target': state['target'], 'card': state['card'], 'round': state['round'], 'answers': prefill(state['answers'], state['round']), 'can_back': state['round'] > 0})
        new = []
        if reply['action'] == 'answer':
            new = records(state['card'], reply['answers'], state['round'])
            if not new:  # 整张卡一题都没答，当作跳过：只改动作，下面的 skip 分支统一记「作者跳过」
                reply = {'action': 'skip'}
        if reply['action'] == 'skip':
            new = [{**SKIPPED, 'round': state['round'], 'choices': [], 'text': ''}]
        if reply['action'] == 'back_round':
            return {'decision': reply, **_reopen(state, state['round'] - 1)}
        if reply['action'] == 'discard':
            return {'decision': reply, 'result': {'discarded': True}}
        old = [a for a in state['answers'] if a['round'] != state['round']]
        merged = sorted(old + new, key=lambda r: r['round'])
        return {'decision': reply, 'answers': merged}

    @catch_model_errors
    def draft(state: PlanState) -> dict:
        cfg = cfg_of(state)
        previous = state['draft'].get('body') if state['feedback'] else None  # 不能传空串：plan_input 把空串当有上一版
        text = context.plan_input(
            task_of(state), storage.read_docs(root, novel_id, doc_names), state['answers'], state['idea'],
            storage.get_meta(root, novel_id)['title'],
            **_context_args(state), feedback=state['feedback'], previous=previous,
        )
        new = ask(get_model(), cfg['draft_role'], text, cfg['parse'], format_retries=1)
        if cfg['has_id']:  # 重写沿用第一次起草时生成的 id
            new = {**new, 'id': state['draft'].get('id') or storage.new_card_id(root, novel_id)}
        return {'draft': new}

    def review(state: PlanState) -> dict:
        """展示草稿，等作者审阅。

        契约：
        - interrupt({'kind': 'review', 'target': state['target'], 'draft': state['draft'], 'revision': state['revision'],
          'round': rounds_of(state['answers']), 'can_back': can_back(state)})。
        - 按 reply['action']：
          'approve'：只记 decision；
          'object'：feedback=reply['feedback']、revision=state['revision'] + 1；
          'edit'：draft 换成 {**state['draft'], 'body': reply['body']}，reply 里有 'position' 时再更新 'position'
            （outline 目标没有 position，不要给它加）；
          'back_round'：返回 _reopen(state, rounds_of(state['answers']))；
          'discard'：返回 {'result': {'discarded': True}}。
        - 所有分支都要返回 'decision': reply。
        - interrupt 之前不能有副作用。
        """
        reply = interrupt({'kind': 'review', 'target': state['target'], 'draft': state['draft'], 'revision': state['revision'], 'round': rounds_of(state['answers']), 'can_back': can_back(state)})
        if reply['action'] == 'object':
            return {'decision': reply, 'feedback': reply['feedback'], 'revision': state['revision'] + 1}
        if reply['action'] == 'discard':
            return {'decision': reply, 'result': {'discarded': True}}
        if reply['action'] == 'back_round':
            return {'decision': reply, **_reopen(state, rounds_of(state['answers']))}
        if reply['action'] == 'edit':
            new_draft = {**state['draft'], 'body': reply['body']}
            if 'position' in reply:
                new_draft['position'] = reply['position']
            return {'decision': reply, 'draft': new_draft}
        return {'decision' : reply}

    def commit(state: PlanState) -> dict:
        # 唯一写盘的节点
        result = {'target': state['target'], **cfg_of(state)['write'](root, novel_id, state['draft'])}
        return {'result': result}

    def error_pause(state: PlanState) -> dict:
        error = state['error']
        reply = interrupt({'kind': 'error', 'target': state['target'], 'message': error['message'],
                           'can_back': can_back(state)})
        update = {'decision': {**reply, 'node': error['node']}, 'error': None}
        if reply['action'] == 'back_round':  # 退回最后答的那一轮，答案预填
            update.update(_reopen(state, rounds_of(state['answers'])))
        elif reply['action'] == 'discard':
            update['result'] = {'discarded': True}
        return update

    def after_question(state: PlanState) -> str:
        if state['error']:
            return 'error_pause'
        return 'answer' if state['card'] else 'draft'

    def after_answer(state: PlanState) -> str:
        return {'answer': 'question', 'skip': 'draft', 'back_round': 'answer', 'discard': END}[state['decision']['action']]

    def after_draft(state: PlanState) -> str:
        return 'error_pause' if state['error'] else 'review'

    def after_review(state: PlanState) -> str:
        return {'approve': 'commit', 'object': 'draft', 'edit': 'review', 'back_round': 'answer', 'discard': END}[state['decision']['action']]

    def after_error(state: PlanState) -> str:
        return {'retry': state['decision']['node'], 'back_round': 'answer', 'discard': END}[state['decision']['action']]

    g = StateGraph(PlanState)
    for fn in (question, answer, draft, review, commit, error_pause):
        g.add_node(fn.__name__, fn)
    g.add_edge(START, 'question')
    g.add_conditional_edges('question', after_question, ['error_pause', 'answer', 'draft'])
    g.add_conditional_edges('answer', after_answer, ['question', 'draft', 'answer', END])
    g.add_conditional_edges('draft', after_draft, ['error_pause', 'review'])
    g.add_conditional_edges('review', after_review, ['commit', 'draft', 'review', 'answer', END])
    g.add_edge('commit', END)
    g.add_conditional_edges('error_pause', after_error, ['question', 'draft', 'answer', END])
    return g.compile(checkpointer=checkpointer)
