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
    ({'refuse': 'The records hold 12 carriers, none named.'}, 'holds a number'),
    ({'refuse': 'The records hold twelve carriers, none named.'}, 'holds a number'),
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
    readings = [query(window=None)['query'], {**query(window=None)['query'], 'measure': 'stops'}]
    locks = []

    def watched(system, user):   # the double checks no server lock is held while the "model" reads
        locks.append((app.lock.locked(), app.read_lock.locked()))
        return double(system, user)
    double = ScriptedTestDouble(query(), {'clarify': {'question': 'By minutes or by stops?', 'readings': readings}})
    app.readback.client = watched
    assert app.question_url('day=2026-09-14&shift=2&q=Show+speed+to+target') == '/corr/1/day/2026-09-14/shift/2?measure=fpm' and not double.prompts
    seen = {}
    target = app.question_url('day=2026-09-14&shift=2&q=' + REFUSED.replace(' ', '+'), seen)
    assert target == '/corr/1/day/2026-09-14?measure=semantic&m=downtime_minutes&window=ytd&by=reason&rank=most&top=5&kind=Operator'
    assert seen['planner'] == {'kind': 'query', 'calls': 1, 'cached': False} and len(double.prompts) == 1
    with pytest.raises(Clarify) as clarify:
        app.question_url('day=2026-09-14&shift=2&q=' + NO_WINDOW.replace(' ', '+'))
    assert str(clarify.value) == 'By minutes or by stops?' and len(clarify.value.readings) == 2
    assert locks == [(False, False), (False, False)], 'no lock is held during a model call'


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


@pytest.mark.parametrize('question, reply, reason', [
    (NO_WINDOW, query(group_by=['place'], window='ytd'), 'the question names no window: window is null'),
    (NO_WINDOW + ' last month', query(group_by=['place'], window=None), 'the question names a window, "last month"'),
    (NO_WINDOW + ' on shift 1', query(group_by=['place'], window=None, shift=None), 'the question names shift one: shift is 1'),
])
def test_the_questions_own_words_decide_the_window_and_the_shift(store, question, reply, reason):
    """The reviewer's check of 9057e1c, gap 2: a window where none was said, none where one was, or all shifts where one was named
    goes back to the model with the reason; the default is the code's, applied only when the question names no window."""
    double = ScriptedTestDouble(reply, reply)
    reading = readback.ReadBack(store, client=double).read(question, PAGE)
    assert reading['kind'] == 'refused' and reason in reading['reason'] and double.prompts[1][1]['your_previous_reply_was_refused_because'].startswith(reason)


def test_the_prompt_reads_the_planners_no_window_rule_not_the_examples(store):
    """Gap 2: the examples' no-window rule (the year to date) is not sent, and an example whose words name no window is shown with
    window null, as a reader of it writes."""
    double = ScriptedTestDouble(query())
    readback.ReadBack(store, client=double).read(REFUSED, PAGE)
    system, user = double.prompts[0]
    brief = json.loads(system.split('The semantic model:\n', 1)[1])
    assert 'no_window' not in [r['id'] for r in brief['rules']] and 'no_window_planner' in [r['id'] for r in brief['rules']]
    windowless = [e for e in user['examples'] if not readback.window_words(e['question'], semantic.model())]
    assert windowless and all(e['query']['window'] is None for e in windowless)


def test_default_window_marks_a_week_only_and_each_shift_never_prices(store):
    """Gaps 3 and 4: default=window on a year to date is refused; each_shift on a priced measure is refused (its shifts must add to
    the total in whole dollars, which the money ledger does), and the planner's default leaves the breakout out for dollars."""
    with pytest.raises(ValueError, match='default=window marks'):
        resolve_url('/corr/1/day/2026-09-14?measure=semantic&m=stops&window=ytd&default=window', store)
    with pytest.raises(semantic.SemanticError, match='priced'):
        semantic.validate({'measure': 'downtime_usd', 'window': {'period': 'week', 'anchor': '2026-09-07'}, 'each_shift': True}, store)
    reading = readback.ReadBack(store, client=ScriptedTestDouble({'query': {'measure': 'downtime_usd', 'window': None}})).read(NO_WINDOW, PAGE)
    assert reading['kind'] == 'query' and reading['defaults'] == ['window'] and 'each=shift' not in reading['url'] and 'default=window' in reading['url']


def test_the_visitors_rates_go_with_the_reading(store):
    """Gap 5: a page priced at the visitor's rates keeps them in the reading's address, as any question's does."""
    from investigator.cost_model import parse_rates
    priced = Context('2026-09-14', 2, scope='shift', period='day', rates=parse_rates('paper:55,margin:40'))
    reading = readback.ReadBack(store, client=ScriptedTestDouble(query())).read(REFUSED, priced)
    assert 'rates=' in reading['url'] and reading['context'].rates == priced.rates


def test_a_model_whose_thinking_cannot_be_turned_off_keeps_its_setting(tmp_path):
    """Gap 8: the planner's call takes the model's own thinking setting (ANALYST_THINKING); temperature 0 where thinking is off."""
    from investigator.anthropic_provider import ANALYST_THINKING, AnthropicAnalyst
    from investigator.openai_provider import Budget
    for model, thinking in ANALYST_THINKING.items():
        sent = []

        def transport_test_double(payload, key, timeout):
            sent.append(payload)
            return 200, iter([{'type': 'message_start', 'message': {'usage': {'input_tokens': 1, 'output_tokens': 0}}},
                              {'type': 'content_block_delta', 'delta': {'type': 'text_delta', 'text': '{}'}},
                              {'type': 'message_delta', 'delta': {'stop_reason': 'end_turn'}, 'usage': {'output_tokens': 1}}])
        AnthropicAnalyst('sk-ant-' + 'x' * 40, Budget(tmp_path / f'{model}.sqlite3'), send=transport_test_double, model=model).read_question('s', {})
        assert sent[0]['thinking'] == thinking and (sent[0].get('temperature') == 0) == (thinking == {'type': 'disabled'}), model


def test_clarifying_readings_say_their_window_and_defaults(store):
    """Gap 10: two readings that differ only in their window read differently, and a defaulted one says so."""
    readings = [query()['query'], {**query()['query'], 'window': 'last_week'}]
    planner = readback.ReadBack(store)
    words = [planner.query_of(r, 'top operator downtime ytd', PAGE, confirmed=True)['read_as'] for r in readings]
    assert words[0] != words[1] and 'Year to date' in words[0] and 'Week 2026-09-07 to 2026-09-11' in words[1], words
    defaulted = planner.query_of(query(group_by=['place'], window=None)['query'], NO_WINDOW, PAGE)['read_as']
    assert 'the question names no window: the week before' in defaulted and 'each shift beside the total' in defaulted, defaulted


def test_an_example_a_single_query_cannot_carry_never_short_circuits(store):
    """Gap 11: an example ranked by another measure (rank_by) is never a confirmed reading, and a confirmed plan that does not hold on
    the page falls through to the planner instead of answering."""
    listed = examples.load(mdl=semantic.model())
    ranked = [e for e in listed if 'rank_by' in (e.get('plan') or {})]
    assert ranked, 'the verified examples hold one ranked by another measure'
    owned = [{**e, 'reviewed_by': 'owner'} for e in ranked]
    assert readback.confirmed(owned) == []


def test_q_answers_a_clarifying_question_with_its_readings_and_no_number(store, monkeypatch):
    """Gap 15: over HTTP, /q's 400 for a clarifying question carries the readings, each an address, and no figure."""
    import threading
    import urllib.error
    import urllib.request
    from urllib.parse import quote
    from investigator.server import make_server
    monkeypatch.setenv('READBACK_PLANNER', '1')
    monkeypatch.setenv('ANTHROPIC_API_KEY', 'sk-ant-' + 'x' * 40)
    server = make_server(0, store=store)
    readings = [query(group_by=['place'], window=None)['query'], {**query(group_by=['place'], window=None)['query'], 'measure': 'stops'}]
    server.app.readback.client = ScriptedTestDouble({'clarify': {'question': 'By minutes or by stops?', 'readings': readings}})
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f'http://127.0.0.1:{server.server_address[1]}/q?day=2026-09-14&shift=2&q=' + quote(NO_WINDOW)
        with pytest.raises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(url, timeout=30)
        body = json.loads(error.value.read())
    finally:
        server.shutdown()
        server.app.close()
    assert error.value.code == 400 and body['error'] == 'By minutes or by stops?'
    assert [r['url'].split('?')[0] for r in body['readings']] == ['/corr/1/week/2026-09-07'] * 2
    assert all(r['url'].endswith('each=shift&default=window') and r['read_as'] for r in body['readings'])


def test_the_reviewers_recheck_rates_windows_models_and_the_default_mark(store, monkeypatch):
    """The reviewer's re-check of 0c09dbc: a cached reading never carries one visitor's rates to another; the window written must
    be the one the words name; no planner on a model whose thinking cannot be turned off (temperature 0); default=window only on
    the /week/ page the planner writes."""
    from investigator.cost_model import parse_rates
    from investigator.server import Workbench
    double = ScriptedTestDouble(query(), query())
    planner = readback.ReadBack(store, client=double)
    priced = Context('2026-09-14', 2, scope='shift', period='day', rates=parse_rates('paper:55,margin:40'))
    first = planner.read(REFUSED, priced)
    second = planner.read(REFUSED, PAGE)
    assert 'rates=' in first['url'] and 'rates=' not in second['url'] and not second['context'].rates and second['calls'] == 1
    wrong = query(group_by=['place'], window='this_week')
    reading = readback.ReadBack(store, client=ScriptedTestDouble(wrong, wrong)).read(NO_WINDOW + ' last week', PAGE)
    assert reading['kind'] == 'refused' and 'the question names "last week", 2026-09-07 to 2026-09-11: write that window' in reading['reason']
    monkeypatch.setenv('READBACK_PLANNER', '1')
    monkeypatch.setenv('ANTHROPIC_API_KEY', 'sk-ant-' + 'x' * 40)
    monkeypatch.setenv('ANTHROPIC_MODEL', 'claude-sonnet-5-5')
    assert Workbench(store=store).readback is None, 'its thinking cannot be turned off, so it cannot read at temperature 0'
    with pytest.raises(ValueError, match='default=window marks'):
        resolve_url('/corr/1/day/2026-09-14?measure=semantic&m=stops&window=week&default=window', store)
    assert resolve_url('/corr/1/week/2026-09-07?measure=semantic&m=stops&default=window', store)['request']['lead'] == {'window_default': True}


@pytest.mark.parametrize('words, window', [
    ('in August 2025', {'period': 'month', 'anchor': '2025-08-01'}),   # a month with its year: never this year's month
    ('the week before last', {'period': 'week', 'anchor': '2026-08-31'}),
    ('two weeks ago', {'period': 'week', 'anchor': '2026-08-31'}),
])
def test_a_window_the_check_cannot_place_is_said_and_never_the_default(store, words, window):
    """The reviewer's final check: a year beside a month, or date words the check does not place, still name a window: the model's
    window stands (the Read as line shows it) and null is sent back, never the plant's default for a question that names none."""
    question = f'top operator downtime reasons {words}'
    with pytest.raises(ValueError):
        agent.route(question, PAGE, store.production_days, store)
    reply = query(window=window)
    reading = readback.ReadBack(store, client=ScriptedTestDouble(reply)).read(question, PAGE)
    assert reading['kind'] == 'query' and reading['defaults'] == [] and 'default=window' not in reading['url'], reading.get('reason')
    nulled = query(window=None)
    refused = readback.ReadBack(store, client=ScriptedTestDouble(nulled, nulled)).read(question, PAGE)
    assert refused['kind'] == 'refused' and 'the question names a window' in refused['reason']


@pytest.mark.parametrize('reply', [
    {'query': {'measure': 'stops', 'group_by': 1, 'window': None}},
    {'query': {'measure': 'stops', 'filters': ['kind'], 'window': None}},
    {'query': {'measure': ['stops'], 'window': None}},
    {'query': {'measure': 'stops', 'shift': 'two', 'window': None}},
])
def test_a_reply_of_the_wrong_types_is_sent_back_never_an_error(store, reply):
    """Codex on PR #192: a query whose fields have the wrong types (a group_by that is a number) raised TypeError before validate,
    past the retry; it is a refusal the model is told about, like any other."""
    reading = readback.ReadBack(store, client=ScriptedTestDouble(reply, reply)).read(NO_WINDOW, PAGE)
    assert reading['kind'] == 'refused' and reading['calls'] == 2 and reading['reason'].startswith('The planner could not read')


def test_a_planner_reading_keeps_the_follow_ups_of_its_day(store, monkeypatch):
    """Codex on PR #192: the planner's redirect kept no after= prior, where the offline path keeps those of the same production day."""
    from investigator.server import Workbench
    monkeypatch.setenv('READBACK_PLANNER', '1')
    monkeypatch.setenv('ANTHROPIC_API_KEY', 'sk-ant-' + 'x' * 40)
    app = Workbench(store=store)
    app.readback.client = ScriptedTestDouble(query())
    prior = '/corr/1/day/2026-09-14/shift/2?measure=fpm'
    other = '/corr/1/day/2026-09-15/shift/2?measure=fpm'
    from urllib.parse import quote
    target = app.question_url('day=2026-09-14&shift=2&q=' + quote(REFUSED) + '&after=' + quote(prior) + '&after=' + quote(other))
    from urllib.parse import parse_qsl, urlsplit
    assert target.startswith('/corr/1/day/2026-09-14?measure=semantic')
    assert [v for k, v in parse_qsl(urlsplit(target).query) if k == 'after'] == [prior], 'the same day\'s prior, never another day\'s'
