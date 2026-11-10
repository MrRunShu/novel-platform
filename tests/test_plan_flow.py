"""章节规划图的流程测试：不经 service，直接用 InMemorySaver + Command(resume=…) 驱动 plan_graph。"""

import json

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from conftest import FakeChat
from novel_platform import storage
from novel_platform.discussion import SKIPPED
from novel_platform.llm import PROMPTS_DIR
from novel_platform.parsing import parse_plan_guide
from novel_platform.plan_graph import build_plan_graph, start_input

GUIDE = parse_plan_guide((PROMPTS_DIR / 'plan_guide.json').read_text(encoding='utf-8'))
DOC_NAMES = ['总纲', '主角卡']
CFG = {'configurable': {'thread_id': 't'}}

DONE = '{"done": true, "card": null, "suggestions": []}'
OUTLINE = '# 第一卷\n主角入山，历经磨难，终成一方人物。'
OUTLINE_V2 = '# 第一卷（改）\n换一种走法。'
CARD = '【建议位置】\n卷中部\n【故事卡】\n# 初见\n正文一'
CARD_V2 = '【建议位置】\n卷末尾\n【故事卡】\n# 重逢\n正文二'
BAD_CARD = '只有一段话，没有标签'

ANSWER = {'action': 'answer', 'answers': {
    'function': {'choices': ['推动主线'], 'text': ''}, 'idea': {'choices': [], 'text': '主角入山'}}}
ANSWER_OUTLINE = {'action': 'answer', 'answers': {
    'want': {'choices': [], 'text': '主角入山'}, 'block': {'choices': [], 'text': ''}, 'end': {'choices': [], 'text': ''}}}
ANSWER_2 = {'action': 'answer', 'answers': {'q1': {'choices': ['甲'], 'text': ''}}}
SKIP = {'action': 'skip'}
BACK = {'action': 'back_round'}
DISCARD = {'action': 'discard'}
APPROVE = {'action': 'approve'}
RETRY = {'action': 'retry'}


def followup(qid='q1'):
    """追问回复：不 done，给出一张含一个问题的新卡。"""
    return json.dumps({'done': False, 'card': {'questions': [{
        'id': qid, 'header': 'h', 'question': '问？',
        'options': [{'label': '甲', 'description': 'd'}], 'multi': False}]}, 'suggestions': []}, ensure_ascii=False)


class Chat(FakeChat):
    """FakeChat + 开关：explode 为真时调用直接抛错（模拟网络失败）。

    注意：FakeListChatModel 读到最后一条后下标会绕回 0，预设用完并不会抛错，所以要出错就得用这个开关或给坏回复。"""

    explode: bool = False

    def _call(self, messages, stop=None, run_manager=None, **kwargs):
        if self.explode:
            self.calls.append((messages[0].content, messages[-1].content))
            raise RuntimeError('boom')
        return super()._call(messages, stop, run_manager, **kwargs)


class Env:
    def __init__(self, tmp_path, responses, target='card', guide=None):
        # 默认只追问一轮：下面的流程用例按"首卡一轮、追问一轮、起草"构造回复，与指导文件里的 max_rounds 无关
        self.root = tmp_path
        self.nid = storage.create(tmp_path, '测试')
        self.target = target
        self.fake = Chat(responses=list(responses))
        self.graph = build_plan_graph(guide or guide_with_rounds(1), tmp_path, self.nid, DOC_NAMES, lambda: self.fake, InMemorySaver())

    def start(self):
        return self.graph.invoke(start_input(self.nid, self.target, ''), CFG)

    def send(self, reply):
        return self.graph.invoke(Command(resume=reply), CFG)

    def values(self):
        return self.graph.get_state(CFG).values

    def plan_dir_exists(self):
        return (storage._novel_dir(self.root, self.nid) / '规划').exists()

    def to_review(self):
        """card 目标：首卡 -> 追问 -> 第二张卡 -> 起草，停在 review（需要 responses = [followup, 草稿 ...]）。"""
        self.start()
        self.send(ANSWER)
        return self.send(ANSWER_2)

    def skip_to_review(self):
        """首卡直接跳过，停在 review（responses 只需草稿）。"""
        self.start()
        return self.send(SKIP)


def pv(out):
    """暂停内容"""
    return out['__interrupt__'][0].value


def guide_with_rounds(n):
    return {**GUIDE, 'max_rounds': n}


def first_card_ids(target):
    item = next(t for t in GUIDE['targets'] if t['id'] == target)
    return [q['id'] for q in item['questions']]


# ---- 1. 首卡来自指导文件，不调模型 ----


def test_first_card_comes_from_guide_for_both_targets(tmp_path):
    for target in ('outline', 'card'):
        env = Env(tmp_path, [], target)
        v = pv(env.start())
        assert v['kind'] == 'question' and v['target'] == target
        assert v['round'] == 0 and v['can_back'] is False
        assert [q['id'] for q in v['card']['questions']] == first_card_ids(target)
        assert v['answers'] == {}
        assert env.fake.calls == []


# ---- 2/3. 完整走通 ----


def test_card_full_flow(tmp_path):
    env = Env(tmp_path, [followup('q1'), CARD])
    env.start()
    out = env.send(ANSWER)  # 追问：调模型一次，出第二张卡
    v = pv(out)
    assert v['kind'] == 'question' and v['round'] == 1 and v['can_back'] is True
    assert v['card']['questions'][0]['id'] == 'q1' and v['answers'] == {}
    assert len(env.fake.calls) == 1 and '主角入山' in env.fake.calls[0][1]

    out = env.send(ANSWER_2)  # max_rounds=1：不再追问，直接起草
    v = pv(out)
    assert len(env.fake.calls) == 2
    assert v['kind'] == 'review' and v['target'] == 'card' and v['revision'] == 0
    assert v['draft']['position'] == '卷中部' and v['draft']['body'] == '# 初见\n正文一'
    card_id = v['draft']['id']
    assert card_id
    assert not env.plan_dir_exists()  # interrupt 之前没有副作用

    out = env.send(APPROVE)
    assert '__interrupt__' not in out
    assert out['result'] == {'target': 'card', 'id': card_id}
    cards = storage.read_cards(tmp_path, env.nid)
    assert cards == [{'id': card_id, 'position': '卷中部', 'title': '初见', 'body': '# 初见\n正文一'}]


def test_outline_full_flow(tmp_path):
    env = Env(tmp_path, [followup('q1'), OUTLINE], 'outline')
    env.start()
    assert pv(env.send(ANSWER_OUTLINE))['round'] == 1
    v = pv(env.send(ANSWER_2))
    assert v['kind'] == 'review' and v['target'] == 'outline' and v['draft'] == {'body': OUTLINE}
    assert not env.plan_dir_exists()

    out = env.send(APPROVE)
    assert out['result'] == {'target': 'outline'}
    assert storage.read_outline(tmp_path, env.nid) == OUTLINE


# ---- 4. 模型直接判 done ----


def test_followup_done_goes_straight_to_draft(tmp_path):
    env = Env(tmp_path, [DONE, CARD])
    env.start()
    v = pv(env.send(ANSWER))
    assert v['kind'] == 'review' and v['can_back'] is True and v['round'] == 0
    assert len(env.fake.calls) == 2  # 追问一次 + 起草一次，没有第二张卡
    assert env.values()['cards'] == [None]


# ---- 5/6. skip ----


def test_skip_goes_to_draft_with_skipped_record(tmp_path):
    env = Env(tmp_path, [CARD])
    v = pv(env.skip_to_review())
    assert v['kind'] == 'review'
    assert len(env.fake.calls) == 1  # 只有起草，没有追问
    answers = env.values()['answers']
    assert len(answers) == 1 and answers[0]['answer'] == SKIPPED['answer'] == '作者跳过'
    assert answers[0]['round'] == 0


def test_empty_answer_counts_as_skip(tmp_path):
    env = Env(tmp_path, [CARD])
    env.start()
    out = env.send({'action': 'answer', 'answers': {}})
    assert pv(out)['kind'] == 'review'  # 没有再发同一张首卡
    answers = env.values()['answers']
    assert len(answers) == 1 and answers[0]['answer'] == '作者跳过' and answers[0]['round'] == 0
    assert len(env.fake.calls) == 1


# ---- 7. 同一轮重答不堆积 ----


def test_reanswering_same_round_replaces_old_answers(tmp_path):
    env = Env(tmp_path, [followup('q1'), CARD, CARD_V2])
    env.to_review()
    v = pv(env.send(BACK))
    assert v['kind'] == 'question' and v['round'] == 1
    new = {'action': 'answer', 'answers': {'q1': {'choices': [], 'text': '新答案'}}}
    v = pv(env.send(new))
    assert v['kind'] == 'review'
    answers = env.values()['answers']
    round1 = [a for a in answers if a['round'] == 1]
    assert len(round1) == 1 and round1[0]['answer'] == '新答案'
    assert len([a for a in answers if a['round'] == 0]) == 2  # 首卡的答案还在


# ---- 8. back_round ----


def test_back_from_second_card_to_first_card(tmp_path):
    env = Env(tmp_path, [followup('q1'), followup('q2')])
    env.start()
    env.send(ANSWER)
    v = pv(env.send(BACK))  # 在第二张卡（round 1）上退回首卡
    assert v['kind'] == 'question' and v['round'] == 0 and v['can_back'] is False
    assert v['answers'] == {'function': {'choices': ['推动主线'], 'text': ''},
                            'idea': {'choices': [], 'text': '主角入山'}}
    assert [q['id'] for q in v['card']['questions']] == first_card_ids('card')
    assert env.values()['cards'] == [None]

    v = pv(env.send(ANSWER))  # 重新答首卡：重新调模型追问，得到新卡
    assert v['round'] == 1 and v['card']['questions'][0]['id'] == 'q2'
    assert len(env.fake.calls) == 2
    assert all(a['round'] == 0 for a in env.values()['answers'])


def test_back_drops_later_cards(tmp_path):
    env = Env(tmp_path, [followup('q1'), followup('q2'), followup('q3')], guide=guide_with_rounds(2))
    env.start()
    env.send(ANSWER)
    v = pv(env.send(ANSWER_2))
    assert v['round'] == 2 and v['card']['questions'][0]['id'] == 'q2'
    v = pv(env.send(BACK))  # 第三张卡退回第二张
    assert v['round'] == 1 and v['can_back'] is True
    assert v['card']['questions'][0]['id'] == 'q1'
    assert v['answers'] == {'q1': {'choices': ['甲'], 'text': ''}}
    assert len(env.values()['cards']) == 2  # 之后的卡被丢弃
    v = pv(env.send(ANSWER_2))  # 重答后重新追问
    assert v['round'] == 2 and v['card']['questions'][0]['id'] == 'q3'


def test_back_from_review_to_last_answered_round(tmp_path):
    env = Env(tmp_path, [followup('q1'), CARD, CARD_V2])
    env.to_review()
    v = pv(env.send(BACK))
    assert v['kind'] == 'question' and v['round'] == 1 and v['can_back'] is True
    assert v['card']['questions'][0]['id'] == 'q1'
    assert v['answers'] == {'q1': {'choices': ['甲'], 'text': ''}}
    state = env.values()
    assert state['draft'] == {} and state['revision'] == 0 and len(state['cards']) == 2
    v = pv(env.send(ANSWER_2))  # 重新走到 draft
    assert v['kind'] == 'review' and v['draft']['body'] == '# 重逢\n正文二'


def test_back_from_review_keeps_cards_up_to_last_round(tmp_path):
    env = Env(tmp_path, [followup('q1'), followup('q2'), CARD], guide=guide_with_rounds(2))
    env.start()
    env.send(ANSWER)
    env.send(ANSWER_2)
    env.send({'action': 'skip'})  # 第三张卡跳过 -> 起草
    assert len(env.values()['cards']) == 3
    v = pv(env.send(BACK))
    assert v['round'] == 2 and len(env.values()['cards']) == 3  # 最后答的就是第 2 轮，卡都还在


# ---- 9. object ----


def test_object_redrafts_with_previous_and_feedback_keeping_id(tmp_path):
    env = Env(tmp_path, [DONE, CARD, CARD_V2])
    env.start()
    first = pv(env.send(ANSWER))
    v = pv(env.send({'action': 'object', 'feedback': '节奏太慢'}))
    last_input = env.fake.calls[-1][1]
    assert '## 你上一版的稿子' in last_input and '# 初见\n正文一' in last_input
    assert '## 作者的修改意见' in last_input and '节奏太慢' in last_input
    assert v['kind'] == 'review' and v['revision'] == 1
    assert v['draft']['body'] == '# 重逢\n正文二'
    assert v['draft']['id'] == first['draft']['id']
    # 第一次起草的输入里没有这两段
    assert '## 你上一版的稿子' not in env.fake.calls[1][1]


# ---- 10. edit ----


def test_edit_card_returns_to_review_without_writing(tmp_path):
    env = Env(tmp_path, [DONE, CARD])
    env.start()
    first = pv(env.send(ANSWER))
    # 带 position：更新位置
    v = pv(env.send({'action': 'edit', 'body': '# 新标题\n新正文', 'position': '卷末尾'}))
    assert v['kind'] == 'review'
    assert v['draft'] == {'id': first['draft']['id'], 'position': '卷末尾', 'body': '# 新标题\n新正文'}
    assert not env.plan_dir_exists()
    # 不带 position：保留原位置
    v = pv(env.send({'action': 'edit', 'body': '# 再改\n再改正文'}))
    assert v['draft']['position'] == '卷末尾' and v['draft']['body'] == '# 再改\n再改正文'
    assert not env.plan_dir_exists()
    assert len(env.fake.calls) == 2  # edit 不调模型

    env.send(APPROVE)
    cards = storage.read_cards(tmp_path, env.nid)
    assert len(cards) == 1
    assert cards[0]['position'] == '卷末尾' and cards[0]['body'] == '# 再改\n再改正文' and cards[0]['title'] == '再改'


def test_edit_card_keeps_original_position_when_not_given(tmp_path):
    env = Env(tmp_path, [DONE, CARD])
    env.start()
    env.send(ANSWER)
    v = pv(env.send({'action': 'edit', 'body': '# 改\n改'}))
    assert v['draft']['position'] == '卷中部'


def test_edit_outline_has_no_position_key(tmp_path):
    env = Env(tmp_path, [DONE, OUTLINE], 'outline')
    env.start()
    env.send(ANSWER_OUTLINE)
    v = pv(env.send({'action': 'edit', 'body': '# 手改的卷纲'}))
    assert v['kind'] == 'review' and v['draft'] == {'body': '# 手改的卷纲'}
    assert 'position' not in v['draft']
    assert not env.plan_dir_exists()
    env.send(APPROVE)
    assert storage.read_outline(tmp_path, env.nid) == '# 手改的卷纲'


# ---- 11. discard ----


def test_discard_in_question(tmp_path):
    env = Env(tmp_path, [])
    env.start()
    out = env.send(DISCARD)
    assert '__interrupt__' not in out and out['result'] == {'discarded': True}
    assert not env.plan_dir_exists()
    assert env.graph.get_state(CFG).next == ()


def test_discard_in_review(tmp_path):
    env = Env(tmp_path, [CARD])
    env.skip_to_review()
    out = env.send(DISCARD)
    assert '__interrupt__' not in out and out['result'] == {'discarded': True}
    assert not env.plan_dir_exists()
    assert env.graph.get_state(CFG).next == ()


def test_discard_in_error_pause(tmp_path):
    env = Env(tmp_path, [BAD_CARD, BAD_CARD])
    out = env.skip_to_review()
    assert pv(out)['kind'] == 'error'
    out = env.send(DISCARD)
    assert '__interrupt__' not in out and out['result'] == {'discarded': True}
    assert not env.plan_dir_exists()


# ---- 12. 出错暂停 ----


def test_draft_format_error_pauses_and_retry_succeeds(tmp_path):
    env = Env(tmp_path, [BAD_CARD, BAD_CARD])  # format_retries=1：两次坏回复才算失败
    v = pv(env.skip_to_review())
    assert v['kind'] == 'error' and v['message'] and v['can_back'] is True
    assert len(env.fake.calls) == 2
    env.fake.refill(CARD)
    v = pv(env.send(RETRY))
    assert v['kind'] == 'review' and v['draft']['body'] == '# 初见\n正文一'
    assert env.values()['error'] is None


def test_draft_model_exception_pauses_and_retry_succeeds(tmp_path):
    env = Env(tmp_path, [CARD])
    env.fake.explode = True
    v = pv(env.skip_to_review())
    assert v['kind'] == 'error' and v['message']
    env.fake.explode = False
    env.fake.refill(CARD)
    assert pv(env.send(RETRY))['kind'] == 'review'


def test_error_back_round_returns_to_last_answered_round(tmp_path):
    env = Env(tmp_path, [followup('q1'), BAD_CARD, BAD_CARD])
    env.start()
    env.send(ANSWER)
    v = pv(env.send(ANSWER_2))
    assert v['kind'] == 'error'
    v = pv(env.send(BACK))
    assert v['kind'] == 'question' and v['round'] == 1 and v['can_back'] is True
    assert v['card']['questions'][0]['id'] == 'q1'
    assert v['answers'] == {'q1': {'choices': ['甲'], 'text': ''}}
    assert env.values()['error'] is None


def test_question_stage_error_pauses_and_retry_returns_to_question(tmp_path):
    env = Env(tmp_path, [followup('q1')])
    env.start()
    env.fake.explode = True
    v = pv(env.send(ANSWER))
    assert v['kind'] == 'error' and v['message'] and v['can_back'] is True
    env.fake.explode = False
    env.fake.refill(followup('q9'))
    v = pv(env.send(RETRY))
    assert v['kind'] == 'question' and v['round'] == 1 and v['card']['questions'][0]['id'] == 'q9'


# ---- 13. 输入内容 ----


def test_card_input_contains_outline_and_card_list_but_not_card_body(tmp_path):
    env = Env(tmp_path, [DONE, CARD])
    storage.write_outline(tmp_path, env.nid, '卷纲正文：主角一路向北')
    storage.add_card(tmp_path, env.nid, 'abc', '开头', '# 旧卡标题\n旧卡正文秘密内容')
    env.start()
    env.send(ANSWER)
    draft_input = env.fake.calls[-1][1]
    assert '卷纲正文：主角一路向北' in draft_input
    assert '- abc（开头）旧卡标题' in draft_input
    assert '旧卡正文秘密内容' not in draft_input
    assert '主角入山' in draft_input  # 作答也进了输入


def test_outline_input_has_no_outline_or_card_sections(tmp_path):
    env = Env(tmp_path, [DONE, OUTLINE], 'outline')
    storage.add_card(tmp_path, env.nid, 'abc', '开头', '# 旧卡标题\n旧卡正文')
    env.start()
    env.send(ANSWER_OUTLINE)
    assert len(env.fake.calls) == 2
    for _, text in env.fake.calls:
        assert '## 卷纲' not in text
        assert '## 这一卷已有的故事卡' not in text
        assert '旧卡标题' not in text


# ---- 14. 重新启动重置状态 ----


def test_restart_after_finish_resets_state(tmp_path):
    env = Env(tmp_path, [DONE, CARD])
    env.start()
    env.send(ANSWER)
    out = env.send(APPROVE)
    assert out['result']['target'] == 'card'

    v = pv(env.start())
    assert v['kind'] == 'question' and v['round'] == 0 and v['answers'] == {}
    state = env.values()
    assert state['draft'] == {} and state['answers'] == [] and state['result'] is None
    assert state['revision'] == 0 and state['feedback'] == '' and state['cards'] == [None]


def test_restart_after_abandoning_midway_resets_state(tmp_path):
    env = Env(tmp_path, [CARD])
    env.skip_to_review()
    env.send({'action': 'object', 'feedback': '重来'})  # 回到 review 前先留下 feedback / revision
    v = pv(env.start())
    assert v['kind'] == 'question' and v['round'] == 0
    state = env.values()
    assert state['draft'] == {} and state['answers'] == [] and state['result'] is None
    assert state['revision'] == 0 and state['feedback'] == '' and state['error'] is None
