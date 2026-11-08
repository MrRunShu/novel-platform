"""章节规划的服务层测试：start_plan、_check_plan_reply、_plan_result。图本身的流程另有测试。"""

import pytest

from conftest import CHAPTER, GUIDE, PLAN_GUIDE, FakeChat, make_service
from novel_platform import storage
from novel_platform.errors import InvalidInput
from novel_platform.service import Service


def new_novel(svc):
    nid = storage.create(svc.root, '测试')
    storage.write_docs(svc.root, nid, {'总纲': '总纲内容', '主角卡': '主角内容'}, svc.doc_names)
    return nid


def first_card_ids(target):
    item = next(t for t in PLAN_GUIDE['targets'] if t['id'] == target)
    return [q['id'] for q in item['questions']]


# ---- start_plan ----


@pytest.mark.parametrize('target, count', [('outline', 1), ('card', 2)])
def test_start_plan_returns_first_card_without_model(tmp_path, target, count):
    svc, fake = make_service(tmp_path, [])
    nid = new_novel(svc)
    r = svc.start_plan(nid, target)
    assert r['pending'] is True and r['kind'] == 'question' and r['target'] == target
    assert r['round'] == 0 and r['can_back'] is False
    ids = [q['id'] for q in r['card']['questions']]
    assert ids == first_card_ids(target) and len(ids) == count
    assert fake.calls == []


def test_start_plan_accepts_idea(tmp_path):
    svc, fake = make_service(tmp_path, [])
    nid = new_novel(svc)
    assert svc.start_plan(nid, 'outline', '一个复仇的故事')['pending'] is True


def test_start_plan_rejects_when_in_progress(tmp_path):
    svc, _ = make_service(tmp_path, [])
    nid = new_novel(svc)
    svc.start_plan(nid, 'outline')
    with pytest.raises(InvalidInput, match='正在进行'):
        svc.start_plan(nid, 'card')


def test_start_plan_independent_between_novels(tmp_path):
    svc, _ = make_service(tmp_path, [])
    a, b = new_novel(svc), new_novel(svc)
    svc.start_plan(a, 'outline')
    assert svc.start_plan(b, 'outline')['pending'] is True


def test_start_plan_rejects_bad_target(tmp_path):
    svc, _ = make_service(tmp_path, [])
    nid = new_novel(svc)
    with pytest.raises(InvalidInput, match='target'):
        svc.start_plan(nid, 'chapter')


def test_start_plan_without_plan_guide(tmp_path):
    fake = FakeChat(responses=[])
    svc = Service(tmp_path, lambda: fake, GUIDE)
    nid = new_novel(svc)
    with pytest.raises(InvalidInput, match='规划指导文件'):
        svc.start_plan(nid, 'outline')


def test_plan_checkpoint_kept_and_independent_of_other_flows(tmp_path):
    svc, fake = make_service(tmp_path, [CHAPTER])
    nid = new_novel(svc)
    svc.start_plan(nid, 'outline')
    with storage.checkpoints(tmp_path, nid) as cp:
        count = cp.execute('SELECT COUNT(*) FROM checkpoints WHERE thread_id = ?', (f'{nid}:plan',)).fetchone()[0]
    assert count > 0
    assert svc.start_worldbuild(nid, 'detailed')['pending'] is True
    assert svc.generate_chapter(nid)['pending'] is True


# ---- _check_plan_reply ----

CARD = {'questions': [
    {'id': 'single', 'header': 'h', 'question': 'q', 'multi': False,
     'options': [{'label': 'A', 'description': ''}, {'label': 'B', 'description': ''}]},
    {'id': 'many', 'header': 'h', 'question': 'q', 'multi': True,
     'options': [{'label': 'X', 'description': ''}, {'label': 'Y', 'description': ''}]},
]}
QUESTION = {'kind': 'question', 'target': 'outline', 'card': CARD, 'can_back': True}
REVIEW_CARD = {'kind': 'review', 'target': 'card', 'can_back': True}
REVIEW_OUTLINE = {'kind': 'review', 'target': 'outline', 'can_back': True}
ERROR = {'kind': 'error', 'target': 'card', 'can_back': True}

REPLIES = {
    'answer': {'action': 'answer', 'answers': {'single': {'choices': ['A'], 'text': ''}}},
    'skip': {'action': 'skip'},
    'back_round': {'action': 'back_round'},
    'discard': {'action': 'discard'},
    'approve': {'action': 'approve'},
    'object': {'action': 'object', 'feedback': '再改改'},
    'edit': {'action': 'edit', 'body': '新正文'},
    'retry': {'action': 'retry'},
}
KIND_ACTIONS = {
    'question': (QUESTION, {'answer', 'skip', 'back_round', 'discard'}),
    'review': (REVIEW_CARD, {'approve', 'object', 'edit', 'back_round', 'discard'}),
    'error': (ERROR, {'retry', 'back_round', 'discard'}),
}


@pytest.mark.parametrize('kind', list(KIND_ACTIONS))
def test_allowed_actions_pass_and_others_rejected(kind):
    payload, allowed = KIND_ACTIONS[kind]
    for action, reply in REPLIES.items():
        if action in allowed:
            assert Service._check_plan_reply(reply, payload)['action'] == action
        else:
            with pytest.raises(InvalidInput, match='现在只能回复'):
                Service._check_plan_reply(reply, payload)


@pytest.mark.parametrize('reply', [
    {'action': 'goto', 'step': 's1'},
    {'action': 'save', 'docs': {}},
    {'action': 'rest_auto'},
    {'action': 'back'},
    {'action': 'confirm'},
])
def test_world_only_actions_rejected(reply):
    for payload in (QUESTION, REVIEW_CARD, ERROR):
        with pytest.raises(InvalidInput, match='回复不合格'):
            Service._check_plan_reply(reply, payload)


def test_answer_checks_against_card():
    check = Service._check_plan_reply
    with pytest.raises(InvalidInput, match='卡片里没有这个问题'):
        check({'action': 'answer', 'answers': {'nope': {'choices': [], 'text': 'x'}}}, QUESTION)
    with pytest.raises(InvalidInput, match='选项不在卡片里'):
        check({'action': 'answer', 'answers': {'single': {'choices': ['Z']}}}, QUESTION)
    with pytest.raises(InvalidInput, match='单选'):
        check({'action': 'answer', 'answers': {'single': {'choices': ['A', 'B']}}}, QUESTION)
    assert check({'action': 'answer', 'answers': {'many': {'choices': ['X', 'Y']}}}, QUESTION)['action'] == 'answer'


@pytest.mark.parametrize('payload', [
    {**QUESTION, 'can_back': False}, {**REVIEW_CARD, 'can_back': False}, {**ERROR, 'can_back': False},
    {k: v for k, v in ERROR.items() if k != 'can_back'},
])
def test_back_round_needs_can_back(payload):
    with pytest.raises(InvalidInput, match='上一轮'):
        Service._check_plan_reply({'action': 'back_round'}, payload)


def test_edit_position():
    check = Service._check_plan_reply
    for pos in ('', '开头'):
        assert check({'action': 'edit', 'body': 'b', 'position': pos}, REVIEW_CARD)['position'] == pos
    with pytest.raises(InvalidInput, match='位置'):
        check({'action': 'edit', 'body': 'b', 'position': '中间'}, REVIEW_CARD)
    with pytest.raises(InvalidInput, match='卷纲'):
        check({'action': 'edit', 'body': 'b', 'position': '开头'}, REVIEW_OUTLINE)


def test_edit_without_position_has_no_position_key():
    for payload in (REVIEW_CARD, REVIEW_OUTLINE):
        out = Service._check_plan_reply({'action': 'edit', 'body': 'b'}, payload)
        assert out == {'action': 'edit', 'body': 'b'}
        assert 'position' not in out


@pytest.mark.parametrize('reply', [
    {},
    {'action': 'answer'},
    {'action': 'object'},
    {'action': 'object', 'feedback': '  '},
    {'action': 'edit'},
    {'action': 'edit', 'body': ''},
    {'action': 'skip', 'extra': 1},
    {'action': 'discard', 'feedback': 'x'},
    'approve',
])
def test_malformed_reply_rejected(reply):
    for payload in (QUESTION, REVIEW_CARD):
        with pytest.raises(InvalidInput, match='回复不合格'):
            Service._check_plan_reply(reply, payload)


# ---- _plan_result ----


def test_plan_result():
    assert Service._plan_result({'result': {'target': 'card', 'id': 'c1'}}) == {'done': True, 'target': 'card', 'id': 'c1'}
    assert Service._plan_result({'result': {'target': 'outline'}}) == {'done': True, 'target': 'outline'}
    assert Service._plan_result({'result': {'discarded': True}}) == {'done': True, 'discarded': True}
