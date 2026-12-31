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
    # the reason names the field and the model's choices; the reply's own word goes back to the model only (round 2, item 3)
    assert reading['reason'].startswith('The planner could not read the question into the semantic model: its measure is not a measure')
    assert 'downtime_minutes' in reading['reason'] and 'downtime_hours' not in reading['reason']
    assert 'downtime_hours' in double.prompts[1][1]['your_previous_reply_was_refused_because']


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


# ---- The coordinator's round 1 (comment 7264508315, at head a7099b5). Every reply below is written by the test; none is a model's.

STACKER = 'top stacker reasons'   # refused offline; names no window and no measure


def stacker(**fields):
    return {'query': {'measure': 'downtime_minutes', 'group_by': ['reason'], 'filters': {'place': 'Stacker'}, 'window': None,
                      'order': 'value', 'limit': 5, 'shift': None, **fields}}


def refused_offline(store, question, context=PAGE):
    with pytest.raises(ValueError) as offline:
        agent.route(question, context, store.production_days, store)
    return str(offline.value)


@pytest.mark.parametrize('words, window', [
    ('on Monday', {'period': 'day', 'anchor': '2026-09-14'}),
    ('last year', {'period': 'month', 'anchor': '2025-12-01'}),   # a window inside last year, as a reader might write it
    ('on 9/8', {'period': 'day', 'anchor': '2026-09-08'}),
    ('in week 37', {'period': 'week', 'anchor': '2026-09-07'}),
    ('on 8 September', {'period': 'day', 'anchor': '2026-09-08'}),
])
def test_fix_1_date_words_the_check_cannot_place_leave_the_models_window_alone(store, words, window):
    """Weekdays, "last year", m/d dates, "week N" and a day with its month name a window the check cannot place: the model's window
    stands (the Read as line shows its dates), and null is sent back, never the plant's default for a question that names none."""
    question = f'what were my top stacker reasons {words}?'
    refused_offline(store, question)
    reading = readback.ReadBack(store, client=ScriptedTestDouble(stacker(window=window), stacker(window=window))).read(question, PAGE)
    assert reading['kind'] == 'query' and reading['calls'] == 1 and reading['defaults'] == [], reading.get('reason')
    assert 'default=window' not in reading['url'] and 'names no window' not in reading['read_as']
    data = answer(store, reading['url'])['trace'][0]['data']
    want = semantic.window_of(store, semantic.validate({**stacker(window=window)['query']}, store).window)
    assert (data['window']['start'], data['window']['end']) == (want['start'], want['end'])
    nulled = stacker(window=None)
    sent = readback.ReadBack(store, client=ScriptedTestDouble(nulled, nulled)).read(question, PAGE)
    assert sent['kind'] == 'refused' and 'the question names a window' in sent['reason']


def test_fix_1_a_month_word_counts_only_in_a_date_context(store):
    """"may" the verb is no month: the question names no window, so the default applies and May is sent back; "in May", "May 2026"
    and "for May" are a month said."""
    question = 'which stacker reasons may matter most'
    refused_offline(store, question)
    reading = readback.ReadBack(store, client=ScriptedTestDouble(stacker(window=None), stacker(window=None))).read(question, PAGE)
    assert reading['kind'] == 'query' and reading['calls'] == 1 and reading['defaults'] == ['window'] and 'window=month' not in reading['url'], \
        reading.get('reason')
    may = stacker(window={'period': 'month', 'anchor': '2026-05-01'})
    sent = readback.ReadBack(store, client=ScriptedTestDouble(may, may)).read(question, PAGE)
    assert sent['kind'] == 'refused' and 'the question names no window' in sent['reason']
    mdl = semantic.model()
    assert readback.window_words(question, mdl) is None and readback.window_named(question, PAGE.production_day, mdl) is None
    for said in ('top stacker reasons in May', 'top stacker reasons May 2026', 'top stacker reasons for May'):
        assert readback.window_words(said, mdl), said
    from datetime import date
    assert readback.window_named('top stacker reasons in May', PAGE.production_day, mdl) == (date(2026, 5, 1), date(2026, 5, 31))
    assert readback.window_named('top stacker reasons on 8 September', PAGE.production_day, mdl) is None, 'a day is not its month'


@pytest.mark.parametrize('error', [RuntimeError('the client said something private'), TimeoutError('the client said something private'),
                                   __import__('sqlite3').OperationalError('the client said something private'),
                                   ValueError('the client said something private')])
def test_fix_2_an_unexpected_client_error_is_the_parsers_refusal_and_logs_its_type_only(store, error, caplog):
    import logging
    offline = refused_offline(store, REFUSED)
    planner = readback.ReadBack(store, client=ScriptedTestDouble(error, query()))
    with caplog.at_level(logging.WARNING, logger='investigator.readback'):
        reading = planner.read(REFUSED, PAGE)
    assert reading['kind'] == 'refused' and reading['reason'] == offline and reading['calls'] == 1
    assert type(error).__name__ in caplog.text and 'private' not in caplog.text and 'private' not in json.dumps(reading, default=str)
    assert planner.read(REFUSED, PAGE)['kind'] == 'query', 'nothing is cached'


def test_fix_2_through_the_server_an_error_in_the_round_or_the_client_is_the_parsers_refusal(store, monkeypatch):
    """`/q`'s reading: a sqlite error from the daily round, or a RuntimeError or ValueError from the client, is the offline refusal
    (a 400 with the parser's words), never a closed connection or the error's own text."""
    import sqlite3
    from urllib.parse import quote
    from investigator.server import Workbench
    monkeypatch.setenv('READBACK_PLANNER', '1')
    monkeypatch.setenv('ANTHROPIC_API_KEY', 'sk-ant-' + 'x' * 40)
    offline = refused_offline(store, REFUSED, Context('2026-09-14', 2, scope='shift', period='day'))
    app = Workbench(store=store)

    def broken_round():
        raise sqlite3.OperationalError('database is locked at a private path')
    monkeypatch.setattr(app, 'daily_round', broken_round)
    with pytest.raises(ValueError) as refused:
        app.question_url('day=2026-09-14&shift=2&q=' + quote(REFUSED))
    assert str(refused.value) == offline
    for error in (RuntimeError('a private detail'), ValueError('a private detail')):
        app.readback.client = ScriptedTestDouble(error)
        with pytest.raises(ValueError) as refused:
            app.question_url('day=2026-09-14&shift=2&q=' + quote(REFUSED))
        assert str(refused.value) == offline


def test_fix_3_the_planners_read_as_states_the_ranking_default_when_the_question_names_no_measure(store):
    """"top stacker reasons" names no measure: the stop reasons rank by downtime minutes (the model's rank_by), and the Read as line
    says so, as the offline path does; the address leaves m= out, so a reload says it too. A question that names the measure does not."""
    refused_offline(store, STACKER)
    planner = readback.ReadBack(store, client=ScriptedTestDouble(stacker()))
    reading = planner.read(STACKER, PAGE)
    said = "ranked by downtime minutes (the plant's default)"
    assert reading['kind'] == 'query' and 'm=' not in reading['url'].split('?', 1)[1].split('&')[1], reading['url']
    assert said in reading['read_as'] and said in answer(store, reading['url'])['sections'][0]
    named = planner.query_of(stacker()['query'], 'top stacker reasons by downtime minutes', PAGE)
    assert said not in named['read_as'] and '&m=downtime_minutes&' in named['url'], named['url']


def test_fix_4_the_shifts_shown_add_up_to_the_total_shown_on_the_default_week(store):
    """The default week: each shift's figure is rounded so the figures shown add up to the total shown (the largest-remainder split
    the money ledger uses); before, 75.27 + 69.95 + 63.82 = 209.04 against 209.03, and 421.11 against 421.10 for all downtime."""
    import re
    from decimal import Decimal
    planner = readback.ReadBack(store, client=ScriptedTestDouble(query(group_by=['place'], window=None)))
    urls = [planner.read(NO_WINDOW, PAGE)['url'], planner.query_of({'measure': 'downtime_minutes', 'window': None}, NO_WINDOW, PAGE)['url']]
    for url in urls:
        sections = answer(store, url)['sections']
        shifts = next(s for s in sections if s.startswith('Each shift, beside the total: '))
        each = [Decimal(v.replace(',', '')) for v in re.findall(r'Shift \d ([\d,]+\.\d+) min', shifts)]
        totals = [s for s in sections if s.startswith('In all')] or [sections[1]]
        shown = Decimal(re.search(r'([\d,]+\.\d+) min', totals[0])[1].replace(',', ''))
        assert len(each) == 3 and sum(each) == shown, (url, each, shown)


def test_fix_4_a_priced_measure_that_drops_the_each_shift_breakdown_says_so(store):
    reading = readback.ReadBack(store, client=ScriptedTestDouble({'query': {'measure': 'downtime_usd', 'window': None}})).read(NO_WINDOW, PAGE)
    said = 'no each-shift breakdown for dollars'
    assert reading['kind'] == 'query' and 'each=shift' not in reading['url']
    assert said in reading['read_as'] and said in answer(store, reading['url'])['sections'][0]
    breakout = readback.ReadBack(store, client=ScriptedTestDouble(query(group_by=['place'], window=None))).read(NO_WINDOW, PAGE)
    assert said not in breakout['read_as'] and said not in answer(store, breakout['url'])['sections'][0]


@pytest.mark.parametrize('text', [
    'SELECT reason FROM stops; ' + json.dumps(query()),
    'Here is the query: ' + json.dumps(query()),
    json.dumps(query()) + ' and nothing else',
    json.dumps(query()) + json.dumps(query()),
])
def test_fix_5_the_reply_is_exactly_one_json_object(store, text):
    double = ScriptedTestDouble(text, query())
    reading = readback.ReadBack(store, client=double).read(REFUSED, PAGE)
    assert reading['kind'] == 'query' and reading['calls'] == 2, 'text around the object is sent back once with the reason'
    assert 'one JSON object' in double.prompts[1][1]['your_previous_reply_was_refused_because']


@pytest.mark.parametrize('text', ['  ' + json.dumps(query()) + '\n', '```json\n' + json.dumps(query()) + '\n```',
                                  '```\n' + json.dumps(query()) + '\n```\n'])
def test_fix_5_whitespace_or_a_code_fence_around_the_object_is_one_object(store, text):
    reading = readback.ReadBack(store, client=ScriptedTestDouble(text)).read(REFUSED, PAGE)
    assert reading['kind'] == 'query' and reading['calls'] == 1


def test_fix_6_one_question_has_one_round_of_the_adapter(store, tmp_path, monkeypatch):
    """One question, one budget: the planner's client opens one adapter round per question, so the round's seconds (counted from
    its first call) and its call cap hold for the question, never per call. A transport test double stands in for the network and a
    test clock for the time; each call takes six seconds of the round's ten."""
    import time
    import types
    from investigator import anthropic_provider
    from investigator.openai_provider import Budget
    clock, built = [0.0], []
    monkeypatch.setattr(anthropic_provider, 'time', types.SimpleNamespace(**{**{k: getattr(time, k) for k in dir(time) if not k.startswith('_')},
                                                                              'monotonic': lambda: clock[0]}))
    real = anthropic_provider.AnthropicAnalyst

    class CountedAnalyst(real):
        def __init__(self, *args, **kwargs):
            built.append(1)
            super().__init__(*args, **kwargs)
    monkeypatch.setattr(anthropic_provider, 'AnthropicAnalyst', CountedAnalyst)
    replies = [json.dumps(query(shift=2)), json.dumps(query())]   # the first is sent back (no shift named), the retry is right

    def transport_test_double(payload, key, timeout):
        clock[0] += 6
        return 200, iter([{'type': 'message_start', 'message': {'usage': {'input_tokens': 10, 'output_tokens': 0}}},
                          {'type': 'content_block_delta', 'delta': {'type': 'text_delta', 'text': replies.pop(0)}},
                          {'type': 'message_delta', 'delta': {'stop_reason': 'end_turn'}, 'usage': {'output_tokens': 5}}])
    client = readback.anthropic_client('sk-ant-' + 'x' * 40, Budget(tmp_path / 'ledger.sqlite3'), send=transport_test_double)
    offline = refused_offline(store, REFUSED)
    reading = readback.ReadBack(store, client=client).read(REFUSED, PAGE)
    assert built == [1], 'one adapter round for the question'
    assert reading['kind'] == 'refused' and reading['reason'] == offline and reading['calls'] == 2, \
        'twelve seconds of calls is over the question\'s ten, so the offline refusal stands'
    clock[0], built[:], replies[:] = 0.0, [], [json.dumps(query(shift=2)), json.dumps(query(shift=2)), json.dumps(query())]
    monkeypatch.setattr(readback, 'MAX_CALLS', 3)

    def instant(payload, key, timeout):
        return 200, iter([{'type': 'message_start', 'message': {'usage': {'input_tokens': 10, 'output_tokens': 0}}},
                          {'type': 'content_block_delta', 'delta': {'type': 'text_delta', 'text': replies.pop(0)}},
                          {'type': 'message_delta', 'delta': {'stop_reason': 'end_turn'}, 'usage': {'output_tokens': 5}}])
    capped = readback.ReadBack(store, client=readback.anthropic_client('sk-ant-' + 'x' * 40, Budget(tmp_path / 'ledger.sqlite3'),
                                                                       send=instant)).read(REFUSED, PAGE)
    assert built == [1] and capped['kind'] == 'refused' and capped['reason'] == offline and capped['calls'] == 3 and len(replies) == 1, \
        'the round\'s call cap holds across the question\'s calls'


def test_fix_7_claude_md_says_every_semantic_answer_leads_with_its_reading(store):
    from pathlib import Path
    text = (Path(__file__).resolve().parents[1] / 'CLAUDE.md').read_text(encoding='utf-8')
    assert 'Every semantic answer leads with its reading' in text and 'Every answer shows its reading' not in text
    result = answer(store, readback.ReadBack(store, client=ScriptedTestDouble(query())).read(REFUSED, PAGE)['url'])
    assert result['sections'][0].startswith('Read as: '), 'a semantic answer leads with its reading'


# ---- The reviewer's check of d1e3ac5 (round 1): gaps in items 1, 4 and 6

@pytest.mark.parametrize('question, window', [
    ("what were September's top stacker reasons?", {'period': 'month', 'anchor': '2026-09-01'}),
    ('top stacker reasons this September', {'period': 'month', 'anchor': '2026-09-01'}),
    ('September top stacker reasons', {'period': 'month', 'anchor': '2026-09-01'}),
    ('top stacker reasons in mid September', {'period': 'week', 'anchor': '2026-09-14'}),    # a part of a month: left unplaced
    ('top stacker reasons in late August', {'period': 'week', 'anchor': '2026-08-24'}),
    ('top stacker reasons at the end of August', {'period': 'week', 'anchor': '2026-08-31'}),   # never forced to all of August
    ('top stacker reasons on Sept 8', {'period': 'day', 'anchor': '2026-09-08'}),
    ('top stacker reasons on Tues', {'period': 'day', 'anchor': '2026-09-08'}),
])
def test_fix_1_the_month_and_day_words_people_write_name_a_window(store, question, window):
    """A month's name counts anywhere but "may" and "march", which count only in a date context; a part of a month, a short month
    with its day and a short weekday are windows said that the check leaves to the model, never null and never the whole month."""
    planner = readback.ReadBack(store)
    read = planner.query_of(stacker(window=window)['query'], question, PAGE)
    assert read['defaults'] == [] and 'default=window' not in read['url'], read['url']
    with pytest.raises(readback.Unread, match='the question names a window'):
        planner.query_of(stacker(window=None)['query'], question, PAGE)


@pytest.mark.parametrize('question', ['which 3 may matter most at the stacker', 'which stacker reasons are 2/3 of the minutes'])
def test_fix_1_a_number_before_may_or_a_fraction_names_no_window(store, question):
    planner = readback.ReadBack(store)
    assert readback.window_words(question, semantic.model()) is None
    assert planner.query_of(stacker(window=None)['query'], question, PAGE)['defaults'] == ['window']
    with pytest.raises(readback.Unread, match='the question names no window'):
        planner.query_of(stacker(window={'period': 'month', 'anchor': '2026-05-01'})['query'], question, PAGE)


def test_fix_4_a_distinct_count_has_no_each_shift_breakdown_and_says_so(store):
    """A paper change or a production day can fall in two shifts, so a distinct count's shifts do not add up to its total (179 paper
    changes beside 53 + 68 + 68): the breakout is left out, as for dollars, the Read as line says so, and the query refuses it. A
    count's shifts add up exactly, and a sum's are rounded to add up, each figure carried by the tool's own rows."""
    week = {'period': 'week', 'anchor': '2026-09-07'}
    for measure in ('paper_changes', 'production_days'):
        with pytest.raises(semantic.SemanticError, match='distinct count'):
            semantic.validate({'measure': measure, 'window': week, 'each_shift': True}, store)
        read = readback.ReadBack(store).query_of({'measure': measure, 'window': None}, NO_WINDOW, PAGE)
        assert 'each=shift' not in read['url'] and 'no each-shift breakdown' in read['read_as'], read['read_as']
        assert 'no each-shift breakdown' in answer(store, read['url'])['sections'][0]
    stops = semantic.run({'measure': 'stops', 'window': week, 'each_shift': True}, store)
    assert sum(r['shown'] for r in stops['by_shift']) == stops['value']
    minutes = semantic.run({'measure': 'downtime_minutes', 'filters': {'kind': 'Operator'}, 'window': week, 'each_shift': True}, store)
    assert [r['shown'] for r in minutes['by_shift']] == [75.27, 69.95, 63.81] and round(sum(r['shown'] for r in minutes['by_shift']), 2) == 209.03


@pytest.mark.parametrize('question', ['which stacker reasons may the 2nd shift fix first', 'which stacker reasons may 2nd shift be causing',
                                      'what stacker reasons may 3rd shift fix'])
def test_fix_1_may_before_a_shift_ordinal_names_no_day(store, question):
    """The reviewer's re-check of 7fe6756: "may the 2nd shift" names shift two, not 2 May: the window is null and the default applies,
    and a May day is sent back."""
    planner = readback.ReadBack(store)
    shift = 2 if '2nd' in question else 3
    assert readback.window_words(question, semantic.model()) is None
    assert planner.query_of(stacker(window=None, shift=shift)['query'], question, PAGE)['defaults'] == ['window']
    with pytest.raises(readback.Unread, match='the question names no window'):
        planner.query_of(stacker(window={'period': 'day', 'anchor': '2026-05-04'}, shift=shift)['query'], question, PAGE)


def test_fix_6_the_server_counts_a_question_once_and_holds_a_live_slot_for_each_call(store, monkeypatch, tmp_path):
    """The server's planner client: the day's round is counted once per question, before its first call, and a live slot is held for
    each call and free between and after them. A transport test double stands in for the network; no model is called."""
    from urllib.parse import quote
    from investigator import anthropic_provider
    from investigator.server import DemoGuards, Workbench
    monkeypatch.setenv('READBACK_PLANNER', '1')
    monkeypatch.setenv('ANTHROPIC_API_KEY', 'sk-ant-' + 'x' * 40)
    # a ledger of the test's own (the reviewer's re-check: never the checkout's budget), with a daily cap so the real counter runs
    app = Workbench(store=store, guards=DemoGuards(ledger=tmp_path / 'ledger.sqlite3', daily_cap=50))
    rounds, held, free = [], [], app.live_slots._value
    real_round = app.daily_round

    def counted_round():
        rounds.append(1)
        return real_round()
    monkeypatch.setattr(app, 'daily_round', counted_round)
    replies = [json.dumps(query(shift=2)), json.dumps(query())]   # the first is sent back (no shift named), the retry is right

    def transport_test_double(payload, key, timeout):
        held.append(app.live_slots._value)
        return 200, iter([{'type': 'message_start', 'message': {'usage': {'input_tokens': 10, 'output_tokens': 0}}},
                          {'type': 'content_block_delta', 'delta': {'type': 'text_delta', 'text': replies.pop(0)}},
                          {'type': 'message_delta', 'delta': {'stop_reason': 'end_turn'}, 'usage': {'output_tokens': 5}}])
    monkeypatch.setattr(anthropic_provider, 'stream_transport', transport_test_double)
    seen = {}
    target = app.question_url('day=2026-09-14&shift=2&q=' + quote(REFUSED), seen)
    assert target.startswith('/corr/1/day/2026-09-14?measure=semantic') and seen['planner'] == {'kind': 'query', 'calls': 2, 'cached': False}
    assert rounds == [1], 'one question, one round against the day\'s cap'
    assert held == [free - 1, free - 1] and app.live_slots._value == free, 'a slot for each call, free after'


# ---- The coordinator's round 2 on PR #192 (comment 7427522239): each test fails at cc09ed0

PTD = 'what were my top stacker reasons period to date?'
PEEL = 'how many pounds of peel and core did we lose'
ROLL_MEASURES = ('paper_consumed_lb', 'peel_lb', 'core_lb', 'peel_core_lb', 'peel_pct', 'core_pct', 'peel_core_pct')


def test_round2_fix_1_a_period_to_date_reading_answers_from_its_own_address(store):
    """"ptd" was offered with no address: KeyError 'ptd' escaped the planner and /q showed its text. The period to date now has an
    address, window=ptd, as the year to date has window=ytd, and it replays the same rows with no model."""
    refused_offline(store, PTD)
    reading = readback.ReadBack(store, client=ScriptedTestDouble(stacker(window='ptd'))).read(PTD, PAGE)
    assert reading['kind'] == 'query' and reading['calls'] == 1, reading.get('reason')
    assert reading['url'] == '/corr/1/day/2026-09-14?measure=semantic&window=ptd&by=reason&rank=most&top=5&place=Stacker', reading['url']
    data = answer(store, reading['url'])['trace'][0]['data']
    assert (data['window']['start'], data['window']['end']) == ('2026-08-31', '2026-09-14')
    want = semantic.run({**stacker()['query'], 'window': {'period': 'ptd', 'anchor': '2026-09-14'}}, store)
    assert [(r['label'], r['value']) for r in data['rows']] == [(r['label'], r['value']) for r in want['rows']]
    from investigator.urls import resolve_url as resolve
    with pytest.raises(ValueError, match='semantic model only'):
        resolve('/corr/1/day/2026-09-14?measure=downtime&window=ptd', store)   # the reports read no period to date


def test_round2_fix_1_every_window_the_planner_offers_has_an_address_that_replays_it(store):
    """The rule, not the case: the prompt offers only the relative windows an address carries, and every one of them, read as a
    query, has an address that resolves back to the same query."""
    mdl = semantic.model()
    offered = [w['name'] for w in readback.model_brief(mdl, store)['relative_windows']]
    assert offered == [w['name'] for w in readback.offered_windows(mdl)] and 'ptd' in offered and 'ytd' in offered
    planner = readback.ReadBack(store)
    for name in offered:
        read = planner.query_of(stacker(window=name)['query'], STACKER, PAGE, confirmed=True)
        back = resolve_url(read['url'], store)
        assert back['request']['plan'][0]['arguments'] == read['request']['plan'][0]['arguments'], name


@pytest.mark.parametrize('error', [KeyError('the reply said 421.10'), ValueError('the reply said 421.10'), TypeError('the reply said 421.10')])
def test_round2_fix_1_any_failure_of_the_address_is_the_parsers_refusal_with_its_type_logged(store, monkeypatch, caplog, error):
    import logging
    from investigator import urls
    offline = refused_offline(store, REFUSED)

    def broken(*args, **kwargs):
        raise error
    monkeypatch.setattr(urls, 'canonical_url', broken)
    planner = readback.ReadBack(store, client=ScriptedTestDouble(query(), query()))
    with caplog.at_level(logging.WARNING, logger='investigator.readback'):
        reading = planner.read(REFUSED, PAGE)
    assert reading['kind'] == 'refused' and reading['reason'] == offline and reading['calls'] == 1, reading
    assert type(error).__name__ in caplog.text and '421.10' not in caplog.text and '421.10' not in reading['reason']
    monkeypatch.undo()
    again = planner.read(REFUSED, PAGE)
    assert again['kind'] == 'query' and again['calls'] == 1 and not again['cached'], 'a failure is never cached'


@pytest.mark.parametrize('measure', ROLL_MEASURES)
def test_round2_fix_2_a_roll_measure_gets_no_each_shift_breakout_and_its_address_answers(store, measure):
    """A roll carries its paper run's day and no shift: the default's each-shift breakout is left out, the Read as line says why,
    the address answers (never "cannot be split by it"), and validate refuses each_shift for the measure."""
    refused_offline(store, PEEL)
    reading = readback.ReadBack(store, client=ScriptedTestDouble({'query': {'measure': measure, 'window': None}})).read(PEEL, PAGE)
    said = 'no each-shift breakdown: '
    assert reading['kind'] == 'query' and 'each=shift' not in reading['url'] and reading['defaults'] == ['window'], reading
    assert said in reading['read_as'] and 'recorded per roll, which carries no shift' in reading['read_as'], reading['read_as']
    result = answer(store, reading['url'])
    assert said in result['sections'][0] and 'recorded per roll' in result['sections'][0]
    assert '**' in result['sections'][1] and not any('Investigation stopped' in s or 'cannot be split' in s for s in result['sections'])
    with pytest.raises(semantic.SemanticError, match='carries no shift'):
        semantic.validate({'measure': measure, 'window': {'period': 'week', 'anchor': '2026-09-07'}, 'each_shift': True}, store)
    assert semantic.shift_breakout(measure) == 'unshifted'


def test_round2_fix_2_the_breakout_rule_is_one_rule_for_every_measure(store):
    """semantic.shift_breakout is the one rule: for every measure of the model, the planner asks the breakout exactly when it says
    none is missing, validate takes each_shift exactly then, and the card says why otherwise."""
    from investigator.shapes import SemanticAnswer
    mdl = semantic.model()
    week = {'period': 'week', 'anchor': '2026-09-07'}
    for measure in mdl.measures:
        why = semantic.shift_breakout(measure, mdl)
        try:
            semantic.validate({'measure': measure, 'window': week, 'each_shift': True}, store, mdl)
            took = True
        except semantic.SemanticError:
            took = False
        assert took == (why is None), measure
        words = SemanticAnswer.no_shift_breakout({'measure': measure, 'shift': None, 'group_by': [], 'query': {}})
        assert (words is None) == (why is None), measure


@pytest.mark.parametrize('field, reply', [
    ('measure', {'query': {'measure': 'stacker lost 421.10 minutes', 'window': None}}),
    ('filter on place', stacker(filters={'place': 'Stacker, 87 stops'})),
    ('filters', stacker(filters={'stacker with 87 stops': 'Stacker'})),
    ('group_by', stacker(group_by=['421.10 minutes'])),
    ('share', stacker(share='Stacker, 87 stops')),
    ('window', stacker(window='the 421.10 minute window')),
])
def test_round2_fix_3_the_visitors_refusal_names_the_field_and_never_the_replys_words(store, field, reply):
    """A figure the model wrote reached the visitor through the validator's words. The visitor's refusal names the field and the
    model's own choices; the reply's words go back to the model only, on the retry."""
    question = STACKER if field != 'window' else 'what were my top stacker reasons last week?'
    double = ScriptedTestDouble(reply, reply)
    reading = readback.ReadBack(store, client=double).read(question, PAGE)
    assert reading['kind'] == 'refused' and reading['calls'] == 2, reading
    reason = reading['reason']
    assert reason.startswith('The planner could not read the question into the semantic model: its ' + field), reason
    assert '421' not in reason and '87' not in reason, reason
    written = [v for v in json.dumps(reply).split('"') if any(c.isdigit() for c in v)]
    assert written and not any(w in reason for w in written), reason
    assert any(w in double.prompts[1][1]['your_previous_reply_was_refused_because'] for w in written), 'the model reads its own words back'


def test_round2_fix_3_a_shift_written_as_a_filter_is_sent_back_never_past_the_shift_check(store):
    """A shift in the filters passed the question's shift check (validate moves it into the shift); it is sent back to the shift field."""
    double = ScriptedTestDouble(stacker(filters={'place': 'Stacker', 'shift': 3}), stacker())
    reading = readback.ReadBack(store, client=double).read(STACKER, PAGE)
    assert reading['kind'] == 'query' and reading['calls'] == 2 and '/shift/' not in reading['url'], reading
    assert 'shift field' in double.prompts[1][1]['your_previous_reply_was_refused_because']


def test_round2_fix_4_a_placement_holds_only_when_it_holds_every_date_word(store):
    """"the day before yesterday" is not yesterday: the model's Thu 10 Sep stands in one call."""
    question = 'what were my top stacker reasons the day before yesterday?'
    refused_offline(store, question)
    thursday = stacker(window={'period': 'day', 'anchor': '2026-09-10'})
    reading = readback.ReadBack(store, client=ScriptedTestDouble(thursday, thursday)).read(question, PAGE)
    assert reading['kind'] == 'query' and reading['calls'] == 1 and reading['defaults'] == [], reading.get('reason')
    data = answer(store, reading['url'])['trace'][0]['data']
    assert (data['window']['start'], data['window']['end']) == ('2026-09-10', '2026-09-10')


@pytest.mark.parametrize('words, window', [
    ('on the 8th', {'period': 'day', 'anchor': '2026-09-08'}),
    ('on 9-8', {'period': 'day', 'anchor': '2026-09-08'}),
    ('last weekend', {'period': 'week', 'anchor': '2026-09-07'}),
    ('over the weekend', {'period': 'week', 'anchor': '2026-09-07'}),
    ('in the past fortnight', {'period': 'week', 'anchor': '2026-09-07'}),
    ('in the past month', {'period': 'month', 'anchor': '2026-08-01'}),
])
def test_round2_fix_4_date_words_never_read_as_no_window(store, words, window):
    """Each names a window the check does not place: the model's window stands in one call, a null one is sent back, and the Read
    as line never says "the question names no window"."""
    question = f'what were my top stacker reasons {words}?'
    refused_offline(store, question)
    reading = readback.ReadBack(store, client=ScriptedTestDouble(stacker(window=window), stacker(window=window))).read(question, PAGE)
    assert reading['kind'] == 'query' and reading['calls'] == 1 and reading['defaults'] == [], reading.get('reason')
    assert 'names no window' not in reading['read_as'] and 'default=window' not in reading['url']
    nulled = stacker(window=None)
    sent = readback.ReadBack(store, client=ScriptedTestDouble(nulled, nulled)).read(question, PAGE)
    assert sent['kind'] == 'refused' and 'names no window' not in sent['reason'], sent


@pytest.mark.parametrize('question', ['which stacker reasons make up a quarter of the stops', 'what were my top stacker reasons since the knife change'])
def test_round2_fix_4_a_share_or_an_event_is_no_window(store, question):
    """"a quarter of the stops" is a share and "since the knife change" an event: the question names no window, so a null window
    gets the default and May is sent back."""
    assert readback.window_words(question, semantic.model()) is None
    planner = readback.ReadBack(store)
    assert planner.query_of(stacker(window=None)['query'], question, PAGE)['defaults'] == ['window']
    with pytest.raises(readback.Unread, match='the question names no window'):
        planner.query_of(stacker(window={'period': 'month', 'anchor': '2026-05-01'})['query'], question, PAGE)


# The rule behind item 4, over phrasings no test lists: word classes, combined. A determiner of time takes any unit; a bare "the"
# takes one unit heading its phrase (a plural after it is a set the question ranks: "the days with the most stops"), and "this" or
# "that" one unit.
DETERMINERS = ('last', 'past', 'previous', 'prior', 'next', 'the last', 'the past', 'over the last two', 'in the last two',
               'the past three', 'several', 'the past couple', 'these')
BARE = ('the', 'over the', 'during the', 'the whole', 'the shutdown', 'the holiday', 'this', 'that', 'this whole', 'this shutdown')
UNITS = ('day', 'days', 'night', 'morning', 'weekend', 'week', 'weeks', 'fortnight', 'month', 'months', 'quarter', 'year', 'period')
SINGULAR = tuple(u for u in UNITS if not u.endswith('s'))
DATE_WORDS = ('monday', 'on tues', 'friday', 'yesterday', 'today', 'tonight', 'three weeks ago', '2 months back', 'q3', 'p9', 'ytd', 'mtd',
              'week to date', 'period-to-date', 'month-to-date', 'week 37', 'wk 37', 'ww37', 'fy26', 'in 2025', 'on 2026-09-08', 'on 9/8',
              'on 9-8', 'on the 8th', 'on the eighth', 'on the 8th and 9th', 'on the 8th at the stacker', 'the 3rd of may', 'in june',
              'august', 'in sept', 'aug', 'sept 8', '8 sep', 'mid september', 'the end of august', 'in may', 'for march', 'at month end',
              'at the end of the month', 'this summer', 'in the fall', 'the last 24 hours', 'last shift', 'the last 3 shifts',
              # the reviewer's re-check of a03e951
              'the first half of the year', 'h1', 'over the winter', 'over the holidays', 'christmas week', 'the shift before last',
              'first of the month', 'these two weeks', 'this week')
NOT_DATES = ('by day', 'per week', 'by month', 'each day', 'which day', 'what week', 'how many production days', 'on the day shift',
             'the night shift', 'a quarter of the stops', 'three quarters of the minutes', 'one quarter of the downtime', 'since the knife change',
             'until the splice', 'top 5', 'the top 10', 'the 2nd shift', 'may the 3rd shift', '5 stops', '2/3 of the minutes', 'the hours lost',
             'which reasons may matter', 'march through the list', 'fix first', 'the first reason',
             # the reviewer's check of round 2: a ranking of days, a crew, ordinals joined before a noun, a range of a quantity, a word
             'on the days with the most stops', 'on the 3 days with the most stops', 'on the production days', 'which of the production days',
             'on the worst day', 'the day with the most stops', 'the week with the most setups', 'on the night crew', 'on the weekend crew',
             'on the evening crew', 'on the day crew', 'on the 2nd and 3rd shift', 'on the first or second shift', 'the first of the reasons',
             'with stops of 5-10 minutes', 'for 2-3 minutes', 'for the time the roll sat at the splicer', 'for the rest of the day',
             'by the time of the day', 'on the same day as a splice', 'over 1/2 inch of trim', 'when speeds fall at the splicer',
             'for the spring at the splicer',
             # the reviewer's re-check of a03e951: ordinals in a comma list, a plain determiner, a pronoun, a quarter ranked, an idiom
             'on the 2nd, 3rd shift', 'for those night crews', 'for the stops that took two days', 'the quarter with the most downtime',
             'at the end of the day')


@pytest.mark.parametrize('words', [f'{d} {u}' for d in DETERMINERS for u in UNITS] + [f'{b} {u}' for b in BARE for u in SINGULAR]
                         + list(DATE_WORDS))
def test_round2_fix_4_a_unit_of_time_after_a_determiner_a_calendar_name_or_a_date_shape_is_a_window_said(words):
    mdl = semantic.model()
    question = f'top stacker downtime reasons {words}'
    assert readback.window_words(question, mdl), question
    assert readback.date_spans(agent.correct_typos(agent.read_shorthand(question.lower()))), question


@pytest.mark.parametrize('words', NOT_DATES)
def test_round2_fix_4_a_split_a_count_a_share_an_event_or_an_order_is_no_window(words):
    question = f'top stacker downtime reasons {words}'
    assert readback.window_words(question, semantic.model()) is None, question


@pytest.mark.parametrize('words', NOT_DATES)
def test_round2_fix_4_a_word_that_is_no_window_never_unplaces_a_window_said(words):
    """A word with a second sense, beside a window the check places, leaves the placement on: a May window for "last week" is sent
    back (the reviewer's check of round 2: "which of the days last week" with May 2026 was answered for May)."""
    from datetime import date
    question = f'top stacker downtime reasons {words} last week'
    assert readback.window_named(question, PAGE.production_day, semantic.model()) == (date(2026, 9, 7), date(2026, 9, 11)), question


@pytest.mark.parametrize('question', ["top stacker reasons in this month's first week", "top stacker reasons in last week's first two days",
                                      'top stacker reasons in week one of this month', 'top stacker reasons in the opening days of this month',
                                      'top stacker reasons in may, mostly the 2nd half'])
def test_round2_fix_4_a_part_said_after_a_placed_window_is_never_the_whole_window(question):
    assert readback.window_named(question, PAGE.production_day, semantic.model()) is None, question


@pytest.mark.parametrize('part', ['at the end of', 'early', 'mid', 'late', 'the first half of', 'the start of', 'the middle of',
                                  'the first 3 days of', 'the rest of', 'the day before', 'the week after', 'since', 'until'])
def test_round2_fix_4_a_part_of_a_placed_window_is_never_the_whole_window(store, part):
    """"the end of last month" is not last month: the placement is off and the model's window stands in one call."""
    question = f'what were my top stacker reasons {part} last month?'
    assert readback.window_named(question, PAGE.production_day, semantic.model()) is None, question
    week = stacker(window={'period': 'week', 'anchor': '2026-08-24'})
    planner = readback.ReadBack(store)
    assert planner.query_of(week['query'], question, PAGE)['defaults'] == []


PLACED = (('last week', ('2026-09-07', '2026-09-11')), ('yesterday', ('2026-09-11', '2026-09-11')), ('this week', ('2026-09-14', '2026-09-18')),
          ('in may', ('2026-05-01', '2026-05-31')), ('year to date', ('2026-01-01', '2026-09-14')))


@pytest.mark.parametrize('placed, dates', PLACED)
def test_round2_fix_4_a_window_is_placed_only_when_no_other_date_word_or_word_of_extent_stands_beside_it(placed, dates):
    """Placed alone, each is its dates; beside any other date-like word (before or after it), or after a word of extent, it is not
    placed, and the model's window stands."""
    from datetime import date
    mdl, day = semantic.model(), PAGE.production_day
    assert readback.window_named(f'top stacker reasons {placed}', day, mdl) == tuple(date.fromisoformat(d) for d in dates)
    others = [w for w in DATE_WORDS if w not in (placed, 'ytd', 'in may', 'yesterday')] + ['the day before', 'monday of', 'last year']
    for other in others:
        for question in (f'top stacker reasons {placed} {other}', f'top stacker reasons {other} {placed}'):
            assert readback.window_named(question, day, mdl) is None, question
    # "through the year to date" is the year to date (the model's own words read a preposition before it with it): not an extent there
    for extent in ('since', 'until', 'before', 'after', 'from', *(('through',) if placed != 'year to date' else ())):
        assert readback.window_named(f'top stacker reasons {extent} {placed}', day, mdl) is None, extent


def test_round2_fix_5_asking_says_the_read_as_line_leads_the_card():
    from pathlib import Path
    text = (Path(__file__).resolve().parents[1] / 'docs' / 'ASKING.md').read_text(encoding='utf-8')
    assert 'line under its findings' not in text and 'Every semantic card leads with a **Read as** line, before any figure' in text
    sql = (Path(__file__).resolve().parents[1] / 'docs' / 'SQL.md').read_text(encoding='utf-8')   # the page #191 brought, caught up
    assert 'reading under its findings' not in sql and 'The answer leads with its reading, before any figure' in sql
