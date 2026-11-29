"""The read-back planner (issue #172, PR 1 of 2): a question the offline path refuses is read into one semantic query, a clarifying
question or a refusal; code checks it, the store computes every number, and the address replays it with no model call.

Nothing here calls a model. `ScriptedTestDouble` is a test double standing in for the provider adapter's one call: it returns the
replies each test writes, in order, and keeps the prompts it was given. No reply here was made by a model, and nothing is written
under evals/fixtures/.
"""
import json

import pytest

from investigator import agent, examples, readback, semantic
from investigator.agent import Agent, Context
from investigator.openai_provider import ProviderError
from investigator.record_store import default_store
from investigator.urls import resolve_url

PAGE = Context('2026-09-14', 2, scope='shift', period='day')   # the golden page: Monday 14 Sep 2026, shift 2, Window on Day
REFUSED = 'top operator downtime ytd'                            # refused offline: "A ranking needs what it ranks"
NO_WINDOW = 'where do the operators lose the most time'          # refused offline, and names no window


class ScriptedTestDouble:
    """A test double for the model: returns the scripted replies in order and records each (system, user) it was given. It is
    not a model and not a recording of one."""

    def __init__(self, *replies):
        self.replies, self.prompts = list(replies), []

    def __call__(self, system, user):
        self.prompts.append((system, user))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply if isinstance(reply, str) else json.dumps(reply)


def query(**fields):
    return {'query': {'measure': 'downtime_minutes', 'group_by': ['reason'], 'filters': {'kind': 'Operator'}, 'window': 'ytd',
                      'order': 'value', 'limit': 5, 'shift': None, **fields}}


@pytest.fixture(scope='module')
def store():
    return default_store()


def answer(store, url):
    """The answer at an address, offline, as the server answers it."""
    resolved = resolve_url(url, store)
    resolved['context'].history = resolved['history']
    analysis = store.day_analysis(resolved['day'], corrupt=resolved['corrupt'])
    try:
        return Agent(analysis).ask(resolved['text'], resolved['context'], request=resolved['request'])
    finally:
        analysis.close()


def test_the_questions_this_file_asks_are_refused_offline(store):
    for question in (REFUSED, NO_WINDOW):
        with pytest.raises(ValueError):
            agent.route(question, PAGE, store.production_days, store)


def test_the_offline_path_answers_first_and_the_model_is_never_asked(store):
    double = ScriptedTestDouble()
    reading = readback.ReadBack(store, client=double).read('top 5 maintenance downtime reasons this week', PAGE)
    assert reading['kind'] == 'offline' and reading['calls'] == 0 and double.prompts == []


def test_a_refused_question_is_read_into_one_query_whose_address_replays_it_offline(store):
    double = ScriptedTestDouble(query())
    reading = readback.ReadBack(store, client=double).read(REFUSED, PAGE)
    assert reading['kind'] == 'query' and reading['calls'] == 1 and reading['defaults'] == []
    assert reading['url'] == '/corr/1/day/2026-09-14?measure=semantic&m=downtime_minutes&window=ytd&by=reason&rank=most&top=5&kind=Operator'
    result = answer(store, reading['url'])   # no model: the address is the query
    data = result['trace'][0]['data']
    want = semantic.run({**query()['query'], 'window': {'period': 'ytd', 'anchor': '2026-09-14'}}, store)
    assert [(r['label'], r['value']) for r in data['rows']] == [(r['label'], r['value']) for r in want['rows']]
    assert result['sections'][0].startswith('Read as: downtime in min, stop kind Operator by stop reason, Year to date')


def test_the_no_window_default_is_the_previous_week_all_shifts_each_shift_beside_the_total(store):
    """The owner's ruling of 2026-11-28: no window named reads the previous Monday-to-Friday week, all shifts, each shift beside
    the total, and the Read as line says so. The page is on Day, which carries no window of its own."""
    reply = query(group_by=['place'], window=None)
    reading = readback.ReadBack(store, client=ScriptedTestDouble(reply)).read(NO_WINDOW, PAGE)
    assert reading['kind'] == 'query' and reading['defaults'] == ['window']
    assert reading['url'].startswith('/corr/1/week/2026-09-07?measure=semantic') and 'each=shift' in reading['url'] \
        and reading['url'].endswith('default=window'), reading['url']
    result = answer(store, reading['url'])
    data = result['trace'][0]['data']
    assert (data['window']['start'], data['window']['end'], data['shift']) == ('2026-09-07', '2026-09-11', None)
    assert [r['shift'] for r in data['by_shift']] == [1, 2, 3]
    assert sum(r['value'] for r in data['by_shift']) == pytest.approx(data['value'], abs=1e-9), 'each shift adds up to the total'
    assert result['sections'][0].startswith('Read as: ') and 'the question names no window: the week before, the plant\'s default' \
        in result['sections'][0] and 'each shift beside the total' in result['sections'][0]
    assert any(s.startswith('Each shift, beside the total: Shift 1 ') for s in result['sections'])
    assert len(result['trace'][0]['data']['trace']['parameters']) == 3, 'the rows, the total and the shifts beside it, each a statement'


def test_a_window_on_the_page_or_in_the_question_wins_over_the_default(store):
    week = Context('2026-09-14', 2, scope='shift', period='week')
    reading = readback.ReadBack(store, client=ScriptedTestDouble(query(group_by=['place'], window=None))).read(NO_WINDOW, week)
    assert reading['defaults'] == [] and 'each=shift' not in reading['url'] and 'default=' not in reading['url']
    assert reading['url'].startswith('/corr/1/week/2026-09-14?'), reading['url']
    named = readback.ReadBack(store, client=ScriptedTestDouble(query(group_by=['place'], window='this_month'))).read(NO_WINDOW + ' this month', PAGE)
    assert named['defaults'] == [] and named['url'].startswith('/corr/1/day/2026-09-14?') and 'window=month' in named['url'], named.get('url')


def test_a_shift_the_question_does_not_name_is_sent_back_once_with_the_reason(store):
    double = ScriptedTestDouble(query(shift=2), query())
    reading = readback.ReadBack(store, client=double).read(REFUSED, PAGE)
    assert reading['kind'] == 'query' and reading['calls'] == 2 and 'shift=' not in reading['url'] and '/shift/' not in reading['url']
    assert double.prompts[1][1]['your_previous_reply_was_refused_because'] == 'the question names no shift, so it reads all shifts: shift is null'
    named = readback.ReadBack(store, client=ScriptedTestDouble(query(shift=1))).read(REFUSED + ' on shift 1', PAGE)
    assert named['kind'] == 'query' and named['calls'] == 1 and '/shift/1?' in named['url'], named.get('url')


def test_two_replies_the_code_refuses_are_the_visitors_refusal_with_the_reason(store):
    double = ScriptedTestDouble(query(measure='downtime_hours'), query(measure='downtime_hours'))
    reading = readback.ReadBack(store, client=double).read(REFUSED, PAGE)
    assert reading['kind'] == 'refused' and reading['calls'] == 2 == readback.MAX_CALLS and double.replies == []
    assert reading['reason'].startswith('The planner could not read the question into the semantic model: ') and 'downtime_hours' in reading['reason']


@pytest.mark.parametrize('reply, reason', [
    ({'query': {'measure': 'downtime_minutes', 'filters': {'kind': "Operator' OR 1=1; DROP TABLE stops"}}}, 'SQL'),
    ('SELECT reason, sum(seconds) / 60 FROM stops GROUP BY reason', 'one JSON object'),
    ({'refuse': 'The records hold 12 carriers, none named.'}, 'holds a digit'),
    ({'query': query()['query'], 'refuse': 'or not'}, 'exactly one of'),
    ({'query': {**query()['query'], 'sql': 'select 1'}}, 'only these fields'),
    ({'clarify': {'question': 'By minutes or by stops?', 'readings': [query()['query']]}}, 'two or three'),
])
def test_sql_a_figure_or_a_malformed_reply_never_reaches_the_store(store, reply, reason):
    reading = readback.ReadBack(store, client=ScriptedTestDouble(reply, reply)).read(REFUSED, PAGE)
    assert reading['kind'] == 'refused' and reason in reading['reason'] and 'request' not in reading


def test_a_refusal_is_the_models_words_and_a_clarifying_question_shows_no_number(store):
    said = readback.ReadBack(store, client=ScriptedTestDouble({'refuse': 'The records hold no carriers.'})).read(REFUSED, PAGE)
    assert said['kind'] == 'refused' and said['reason'].startswith('The records hold no carriers.')
    readings = [query()['query'], {**query()['query'], 'measure': 'stops'}]
    asked = readback.ReadBack(store, client=ScriptedTestDouble({'clarify': {'question': 'By minutes or by stops?', 'readings': readings}})).read(REFUSED, PAGE)
    assert asked['kind'] == 'clarify' and asked['question'] == 'By minutes or by stops?' and 'request' not in asked
    assert [r['url'] for r in asked['readings']] == [
        '/corr/1/day/2026-09-14?measure=semantic&m=downtime_minutes&window=ytd&by=reason&rank=most&top=5&kind=Operator',
        '/corr/1/day/2026-09-14?measure=semantic&m=stops&window=ytd&by=reason&rank=most&top=5&kind=Operator']
    assert all(r['read_as'] and resolve_url(r['url'], store) for r in asked['readings'])


def test_a_reading_is_cached_by_question_page_model_and_examples(store):
    double = ScriptedTestDouble(query(), query())
    planner = readback.ReadBack(store, client=double, model_name='test-double')
    first = planner.read(REFUSED, PAGE)
    again = planner.read('  Top operator downtime YTD? ', PAGE)
    assert first['calls'] == 1 and again['cached'] and again['calls'] == 0 and again['url'] == first['url'] and len(double.prompts) == 1
    other = planner.read(REFUSED, Context('2026-09-15', 2, scope='shift', period='day'))
    assert other['calls'] == 1 and len(double.prompts) == 2, 'another page is another key'
    assert readback.examples_hash(planner.examples) != readback.examples_hash([{**planner.examples[0], 'reviewed_by': 'owner'}, *planner.examples[1:]])


def test_a_confirmed_example_answers_with_no_call(store):
    mdl = semantic.model()
    listed = examples.load(mdl=mdl)
    first = next(e for e in listed if e['id'] == 'top-maintenance-downtimes')

    def refused(text):
        try:
            agent.route(text, PAGE, store.production_days, store)
            return False
        except ValueError:
            return True
    # a wording the offline path refuses ("What are our top maintenance downtimes this year?" today), confirmed here by the owner
    wording = next(w for w in first['rewordings'] if refused(w['text']))
    confirmed = [{**e, 'rewordings': [{**w, 'reviewed_by': 'owner'} if w is wording else w for w in e['rewordings']]} if e is first else e for e in listed]
    double = ScriptedTestDouble()
    planner = readback.ReadBack(store, client=double, examples=confirmed)
    reading = planner.read(wording['text'], PAGE)
    assert reading['kind'] == 'example' and reading['example'] == first['id'] and reading['calls'] == 0 and double.prompts == []
    assert 'window=ytd' in reading['url'] and 'kind=Maintenance' in reading['url']
    unconfirmed = readback.ReadBack(store, client=None, examples=listed).read(wording['text'], PAGE)
    assert unconfirmed['kind'] == 'refused', 'an owner-pending wording is not a confirmed reading'


def test_with_no_model_or_the_model_down_the_offline_refusal_stands_and_is_not_cached(store):
    with pytest.raises(ValueError) as offline:
        agent.route(REFUSED, PAGE, store.production_days, store)
    none = readback.ReadBack(store, client=None).read(REFUSED, PAGE)
    assert none == {'kind': 'refused', 'reason': str(offline.value), 'calls': 0, 'cached': False}
    double = ScriptedTestDouble(ProviderError('The model is busy; retry in a minute'), query())
    planner = readback.ReadBack(store, client=double)
    down = planner.read(REFUSED, PAGE)
    assert down['kind'] == 'refused' and down['reason'] == str(offline.value) and down['calls'] == 1
    assert planner.read(REFUSED, PAGE)['kind'] == 'query', 'a provider failure is never cached'


def test_the_prompt_holds_the_model_its_rulings_the_nearest_examples_and_the_page(store):
    double = ScriptedTestDouble(query())
    readback.ReadBack(store, client=double).read(REFUSED, PAGE)
    system, user = double.prompts[0]
    assert 'Never write SQL' in system and '"no_window_planner"' in system and '"ruled_by":"owner"' in system and '"Operator"' in system
    assert user['question'] == REFUSED and user['page']['production_day'] == '2026-09-14' and user['page']['window_control'] == 'Day'
    assert 1 <= len(user['examples']) <= readback.EXAMPLES_SHOWN and all('query' in e for e in user['examples'])
    assert len((system + json.dumps(user)).encode()) <= readback.MAX_PROMPT_BYTES


def test_the_adapter_call_is_bounded_at_temperature_zero_with_the_servers_budget(tmp_path):
    """AnthropicAnalyst.read_question through a transport test double: one streamed call, temperature 0, thinking off, no tools,
    the planner's token cap, the budget reserved first, and the round's call limit after two calls."""
    from investigator.anthropic_provider import ANALYST_MAX_CALLS, READ_MAX_TOKENS, AnthropicAnalyst
    from investigator.openai_provider import Budget
    sent = []

    def transport_test_double(payload, key, timeout):
        sent.append(payload)
        events = [{'type': 'message_start', 'message': {'usage': {'input_tokens': 10, 'output_tokens': 0}}},
                  {'type': 'content_block_delta', 'delta': {'type': 'text_delta', 'text': '{"refuse": "No carriers."}'}},
                  {'type': 'message_delta', 'delta': {'stop_reason': 'end_turn'}, 'usage': {'output_tokens': 5}}]
        return 200, iter(events)
    analyst = AnthropicAnalyst('sk-ant-' + 'x' * 40, Budget(tmp_path / 'ledger.sqlite3'), send=transport_test_double)
    assert analyst.read_question('system', {'question': 'q'}) == '{"refuse": "No carriers."}'
    payload = sent[0]
    assert payload['temperature'] == 0 and payload['thinking'] == {'type': 'disabled'} and payload['max_tokens'] == READ_MAX_TOKENS
    assert 'tools' not in payload and analyst.usage['model_calls'] == 1 and analyst.usage['reserved_usd'] > 0
    for _ in range(ANALYST_MAX_CALLS - 1):
        analyst.read_question('system', {'question': 'q'})
    with pytest.raises(ProviderError, match='limit'):
        analyst.read_question('system', {'question': 'q'})


def test_the_server_reaches_the_planner_only_on_a_refusal_with_its_own_key(store, monkeypatch):
    from investigator.server import Clarify, PublicDemo, Workbench
    monkeypatch.delenv('READBACK_PLANNER', raising=False)
    monkeypatch.setenv('ANTHROPIC_API_KEY', 'sk-ant-' + 'x' * 40)
    assert Workbench(store=store).readback is None, 'off unless the owner turns it on'
    monkeypatch.setenv('READBACK_PLANNER', '1')
    assert Workbench(PublicDemo(('https://demo.example',), (), False), store=store).readback is None, 'public mode needs its live flag'
    monkeypatch.delenv('ANTHROPIC_API_KEY')
    assert Workbench(store=store).readback is None, 'no server key, no planner: a visitor key never reaches it'
    monkeypatch.setenv('ANTHROPIC_API_KEY', 'sk-ant-' + 'x' * 40)
    app = Workbench(store=store)
    double = ScriptedTestDouble(query(), {'clarify': {'question': 'By minutes or by stops?', 'readings': [query()['query'], {**query()['query'], 'measure': 'stops'}]}})
    app.readback.client = double
    assert app.question_url('day=2026-09-14&shift=2&q=Show+speed+to+target') == '/corr/1/day/2026-09-14/shift/2?measure=fpm' and not double.prompts
    seen = {}
    target = app.question_url('day=2026-09-14&shift=2&q=' + REFUSED.replace(' ', '+'), seen)
    assert target == '/corr/1/day/2026-09-14?measure=semantic&m=downtime_minutes&window=ytd&by=reason&rank=most&top=5&kind=Operator'
    assert seen['planner'] == {'kind': 'query', 'calls': 1, 'cached': False} and len(double.prompts) == 1
    with pytest.raises(Clarify) as clarify:
        app.question_url('day=2026-09-14&shift=2&q=' + NO_WINDOW.replace(' ', '+'))
    assert str(clarify.value) == 'By minutes or by stops?' and len(clarify.value.readings) == 2


def test_each_shift_is_a_query_field_with_its_own_statement_and_address(store):
    """The breakout the default asks for is the semantic query's own field: absent from every query before #172 (its arguments and
    trace unchanged), refused with a shift named or a split by shift, and carried by the address as each=shift."""
    week = {'period': 'week', 'anchor': '2026-09-07'}
    plain = semantic.validate({'measure': 'stops', 'window': week}, store)
    assert 'each_shift' not in plain.to_arguments()
    broken = semantic.run({'measure': 'stops', 'window': week, 'each_shift': True}, store)
    assert [r['shift'] for r in broken['by_shift']] == [1, 2, 3] and sum(r['value'] for r in broken['by_shift']) == broken['value']
    by_shift = semantic.run({'measure': 'stops', 'window': week, 'group_by': ['shift']}, store)
    assert [r['value'] for r in broken['by_shift']] == [r['value'] for r in by_shift['rows']], 'the same as the split by shift'
    for bad in ({'shift': 2}, {'group_by': ['shift']}, {'compare': 'previous'}):
        with pytest.raises(semantic.SemanticError, match='each_shift'):
            semantic.validate({'measure': 'stops', 'window': week, 'each_shift': True, **bad}, store)
    with pytest.raises(ValueError, match='each= does not apply to measure=pareto'):
        resolve_url('/corr/1/week/2026-09-07?measure=pareto&each=shift', store)
    with pytest.raises(ValueError, match='each=shift puts each shift beside the total'):
        resolve_url('/corr/1/week/2026-09-07?measure=semantic&m=stops&each=crew', store)
    with pytest.raises(ValueError, match='default=window'):
        resolve_url('/corr/1/week/2026-09-07?measure=semantic&m=stops&default=shift', store)
