'''解析：parse_card（问题卡，模型输出/手写，坏了抛 AgentOutputError）和 parse_guide（指导文件，坏了抛 InvalidInput）。

只测 parsing.py 这两个函数，不依赖别的模块：
  python -m pytest tests/test_parsing.py -q
坏输入都用「改一处」的办法从合法样例生成，保证每个反例只坏一个地方。
'''

import copy
import json
from pathlib import Path

import pytest

from novel_platform.errors import AgentOutputError, InvalidInput
from novel_platform.parsing import parse_card, parse_guide

GUIDE_PATH = Path(__file__).resolve().parents[1] / 'src' / 'novel_platform' / 'prompts' / 'worldbuild_guide.json'


# ---- 构造函数 ----


def make_question(qid='q1', **over):
    q = {
        'id': qid,
        'header': '题材',
        'question': '你想写什么题材？',
        'options': [{'label': '玄幻', 'description': '修炼体系'}],
        'multi': False,
    }
    q.update(over)
    return q


def make_card(**over):
    card = {'questions': [make_question('q1'), make_question('q2')]}
    card.update(over)
    return card


def make_guide():
    return {
        'docs': [
            {'name': '总纲', 'spec': '故事主线'},
            {'name': '主角卡', 'spec': '主角设定'},
        ],
        'steps': [
            {
                'id': 's1',
                'title': '基础',
                'docs': ['总纲'],
                'questions': [make_question('a1'), make_question('a2')],
                'required': ['a1'],
            },
            {
                'id': 's2',
                'title': '主角',
                'docs': ['总纲', '主角卡'],
                'questions': [make_question('b1')],
                'required': [],
            },
        ],
    }


def guide_text(mutate=None):
    g = make_guide()
    if mutate:
        mutate(g)
    return json.dumps(g, ensure_ascii=False)


def set_doc(i, **kv):
    def f(g):
        g['docs'][i].update(kv)
    return f


def set_top(**kv):
    def f(g):
        g.update(kv)
    return f


def del_top(key):
    def f(g):
        del g[key]
    return f


def set_step(i, **kv):
    def f(g):
        g['steps'][i].update(kv)
    return f


def del_step(i, key):
    def f(g):
        del g['steps'][i][key]
    return f


# ---- parse_card ----


def test_card_valid_returns_questions():
    card = make_card()
    assert parse_card(card) == {'questions': card['questions']}


def test_card_options_may_be_omitted():
    q = make_question()
    del q['options']
    # 校验后补成统一的形状：缺省的 options 变成空列表，使用方（前端、追问节点）不用再判断有没有这个键
    assert parse_card({'questions': [q]})['questions'][0]['options'] == []


def test_card_four_questions_and_four_options_pass():
    q = make_question('q1', options=[{'label': str(i), 'description': 'd'} for i in range(4)])
    card = {'questions': [make_question(f'x{i}') for i in range(3)] + [q]}
    assert len(parse_card(card)['questions']) == 4


def test_card_header_exactly_12_chars_passes():
    assert parse_card({'questions': [make_question(header='一' * 12)]})


def bad_card(mutate):
    card = make_card()
    mutate(card)
    return card


def set_q(i, **kv):
    def f(card):
        card['questions'][i].update(kv)
    return f


def del_q(i, key):
    def f(card):
        del card['questions'][i][key]
    return f


BAD_CARDS = {
    'not_dict_list': [],
    'not_dict_str': 'x',
    'not_dict_none': None,
    'missing_questions': {},
    'questions_not_list': {'questions': 'x'},
    'zero_questions': {'questions': []},
    'five_questions': {'questions': [make_question(f'q{i}') for i in range(5)]},
    'question_not_dict': {'questions': ['x']},
    'header_13_chars': bad_card(set_q(0, header='一' * 13)),
    'header_empty': bad_card(set_q(0, header='')),
    'header_missing': bad_card(del_q(0, 'header')),
    'id_empty': bad_card(set_q(0, id='')),
    'id_missing': bad_card(del_q(0, 'id')),
    'question_blank': bad_card(set_q(0, question='  ')),
    'duplicate_id': bad_card(set_q(1, id='q1')),
    'five_options': bad_card(set_q(0, options=[{'label': str(i), 'description': 'd'} for i in range(5)])),
    'options_not_list': bad_card(set_q(0, options='x')),
    'option_missing_description': bad_card(set_q(0, options=[{'label': 'a'}])),
    'option_missing_label': bad_card(set_q(0, options=[{'description': 'a'}])),
    'option_not_dict': bad_card(set_q(0, options=['a'])),
    'multi_string': bad_card(set_q(0, multi='true')),
    'multi_int': bad_card(set_q(0, multi=1)),
    'multi_missing': bad_card(del_q(0, 'multi')),
}


@pytest.mark.parametrize('data', list(BAD_CARDS.values()), ids=list(BAD_CARDS))
def test_card_invalid_raises_agent_output_error(data):
    with pytest.raises(AgentOutputError):
        parse_card(copy.deepcopy(data))


# ---- parse_guide：合法 ----


def test_guide_real_file_passes():
    g = parse_guide(GUIDE_PATH.read_text(encoding='utf-8'))
    assert len(g['docs']) == 6
    assert len(g['steps']) == 5
    assert g['max_rounds'] == 2
    assert '主要角色' in next(s for s in g['steps'] if s['id'] == 'cast')['docs']
    assert '卷' not in next(d for d in g['docs'] if d['name'] == '总纲')['spec']


def test_guide_minimal_gets_default_max_rounds():
    g = parse_guide(guide_text())
    assert g['max_rounds'] == 2
    assert [d['name'] for d in g['docs']] == ['总纲', '主角卡']
    assert [s['id'] for s in g['steps']] == ['s1', 's2']


def test_guide_explicit_max_rounds_kept():
    assert parse_guide(guide_text(set_top(max_rounds=3)))['max_rounds'] == 3


def test_guide_innocent_names_pass():
    # 看起来像保留名但不是：con 后面还有字符、带点的中间位置、LPT10、以点开头
    for name in ('console', 'a.b', 'LPT10', '.总纲'):
        parse_guide(guide_text(set_doc(0, name=name)).replace('"总纲"', json.dumps(name)))


# ---- parse_guide：反例（每个都应抛 InvalidInput）----


def renamed_doc(name):
    # 改第 0 份文件的名字，同时让引用它的步骤跟着改，避免因「引用不存在」而误报
    def f(g):
        g['docs'][0]['name'] = name
        for s in g['steps']:
            s['docs'] = [name if d == '总纲' else d for d in s['docs']]
    return f


BAD_TEXTS = {
    'empty_string': '',
    'not_json': 'not json {',
    'top_level_array': '[]',
    'top_level_string': '"x"',
    'missing_docs': guide_text(del_top('docs')),
    'docs_empty': guide_text(set_top(docs=[])),
    'docs_not_list': guide_text(set_top(docs='x')),
    'missing_steps': guide_text(del_top('steps')),
    'steps_empty': guide_text(set_top(steps=[])),
    'doc_item_not_dict': guide_text(set_top(docs=['总纲'])),
    'name_empty': guide_text(set_doc(0, name='')),
    'name_missing': guide_text(lambda g: g['docs'][0].pop('name')),
    'name_not_string': guide_text(set_doc(0, name=1)),
    'name_duplicate': guide_text(set_doc(1, name='总纲')),
    'name_colon': guide_text(renamed_doc('总纲:一')),
    'name_slash': guide_text(renamed_doc('总纲/一')),
    'name_backslash': guide_text(renamed_doc('总纲\\一')),
    'name_star': guide_text(renamed_doc('总*纲')),
    'name_question': guide_text(renamed_doc('总纲?')),
    'name_quote': guide_text(renamed_doc('总"纲')),
    'name_angle': guide_text(renamed_doc('总<纲>')),
    'name_pipe': guide_text(renamed_doc('总|纲')),
    'name_control_char': guide_text(renamed_doc('总\x07纲')),
    'name_newline': guide_text(renamed_doc('总\n纲')),
    'name_trailing_dot': guide_text(renamed_doc('总纲.')),
    'name_trailing_space': guide_text(renamed_doc('总纲 ')),
    'name_reserved_lower': guide_text(renamed_doc('con')),
    'name_reserved_upper': guide_text(renamed_doc('CON')),
    'name_reserved_mixed': guide_text(renamed_doc('Com1')),
    'name_reserved_lpt9': guide_text(renamed_doc('lpt9')),
    'name_reserved_nul': guide_text(renamed_doc('Nul')),
    'name_com0': guide_text(renamed_doc('COM0')),
    'name_too_long': guide_text(renamed_doc('总' * 300)),
    'spec_empty': guide_text(set_doc(0, spec='')),
    'spec_missing': guide_text(lambda g: g['docs'][0].pop('spec')),
    'step_not_dict': guide_text(set_top(steps=['x'])),
    'step_id_empty': guide_text(set_step(0, id='')),
    'step_id_missing': guide_text(del_step(0, 'id')),
    'step_id_duplicate': guide_text(set_step(1, id='s1')),
    'step_title_empty': guide_text(set_step(0, title='')),
    'step_title_missing': guide_text(del_step(0, 'title')),
    'step_docs_empty': guide_text(set_step(0, docs=[])),
    'step_docs_missing': guide_text(del_step(0, 'docs')),
    'step_docs_unknown_name': guide_text(set_step(0, docs=['不存在'])),
    'step_docs_item_not_string': guide_text(set_step(0, docs=[1])),
    'step_questions_missing': guide_text(del_step(0, 'questions')),
    'step_questions_empty': guide_text(set_step(0, questions=[])),
    'step_card_header_too_long': guide_text(set_step(0, questions=[make_question('a1', header='一' * 13)])),
    'step_card_multi_not_bool': guide_text(set_step(0, questions=[make_question('a1', multi='true')])),
    'step_card_five_questions': guide_text(set_step(0, questions=[make_question(f'a{i}') for i in range(5)])),
    'required_unknown_id': guide_text(set_step(0, required=['nope'])),
    'required_id_from_other_step': guide_text(set_step(0, required=['b1'])),
    'required_not_list': guide_text(set_step(0, required='a1')),
    'required_item_not_string': guide_text(set_step(0, required=[1])),
    'required_missing': guide_text(del_step(0, 'required')),
    'max_rounds_true': guide_text(set_top(max_rounds=True)),
    'max_rounds_zero': guide_text(set_top(max_rounds=0)),
    'max_rounds_negative': guide_text(set_top(max_rounds=-1)),
    'max_rounds_string': guide_text(set_top(max_rounds='2')),
    'max_rounds_float': guide_text(set_top(max_rounds=2.5)),
}


@pytest.mark.parametrize('text', list(BAD_TEXTS.values()), ids=list(BAD_TEXTS))
def test_guide_invalid_raises_invalid_input(text):
    with pytest.raises(InvalidInput):
        parse_guide(text)


def test_guide_bad_card_is_invalid_input_not_agent_output_error():
    text = guide_text(set_step(0, questions=[make_question('a1', header='一' * 13)]))
    with pytest.raises(InvalidInput) as info:
        parse_guide(text)
    assert not isinstance(info.value, AgentOutputError)
