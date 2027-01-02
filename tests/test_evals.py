"""The golden eval set is a regression gate: every offline case of every type
must pass (a case marked known_defect may xfail), within its latency budget, and
any recorded live fixture must replay cleanly. The offline p50 and p95 over the
whole set are gated too. Live calls never run here."""
import copy
import importlib.util
import json
import re
import time
from pathlib import Path
import pytest

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location('golden_run', ROOT / 'evals' / 'run.py')
golden = importlib.util.module_from_spec(spec)
spec.loader.exec_module(golden)

CASES = golden.load_cases()
OFFLINE = [c for c in CASES if c['mode'] == 'offline']
RECORDED = [(c, p) for c in CASES if c['mode'] == 'live' or c.get('live')
            for p in golden.PROVIDERS if golden.fixture_path(c['id'], p).exists()]
LATENCY_MS = {}   # case id -> ms, filled by test_offline_golden_case and gated by test_offline_latency_budget


@pytest.fixture(scope='module', autouse=True)
def datasets():
    yield
    golden.close_datasets()


@pytest.mark.parametrize('case', OFFLINE, ids=[c['id'] for c in OFFLINE])
def test_offline_golden_case(case):
    outcome, failures, note, ms = golden.run_case(case)
    LATENCY_MS[case['id']] = ms
    if outcome == 'xfail':
        pytest.xfail(note + ': ' + '; '.join(failures))
    assert outcome == 'pass', failures or note


def test_offline_latency_budget():
    """CI fails when the offline set is slow as a whole: p50 over 100 ms or p95 over 250 ms
    (LATENCY_BUDGET_MS), measured by the case tests above in this same run."""
    if len(LATENCY_MS) < len(OFFLINE):
        pytest.skip(f'{len(LATENCY_MS)} of {len(OFFLINE)} offline cases timed in this run; the budget needs the whole set')
    got = golden.percentiles(LATENCY_MS.values())
    slowest = sorted(LATENCY_MS.items(), key=lambda kv: -kv[1])[:5]
    for name, budget in golden.LATENCY_BUDGET_MS.items():
        assert got[name] <= budget, f'offline {name} {got[name]} ms over the {budget} ms budget; slowest {slowest}'


@pytest.mark.parametrize('case, provider', RECORDED, ids=[f'{c["id"]}@{p}' for c, p in RECORDED])
def test_recorded_live_case_replays(case, provider):
    outcome, failures, note, _ = golden.run_case(case, provider)
    if outcome == 'skip' and note.startswith('stale recording'):
        pytest.skip(note)   # recorded against another dataset: re-record, never score
    assert outcome == 'pass', failures or note


def test_every_case_type_is_known_and_thresholded():
    types = {c['type'] for c in CASES}
    assert types <= set(golden.TYPES) and types == set(golden.TYPES)
    assert set(golden.THRESHOLDS) == set(golden.TYPES)
    assert len({c['id'] for c in CASES}) == len(CASES)
    assert sum(c['type'] == 'value' for c in CASES) >= 40
    assert sum(c['type'] == 'investigation' for c in CASES) == 3
    for case in CASES:
        if case['type'] == 'value':
            assert case['mode'] == 'offline' and 'values' in case['expect'] and 'tool' in case
        if case['type'] == 'investigation':
            assert case.get('live') is True and case['expect']['evidence'] and case['expect']['forbidden']


def test_unfaithful_number_detector_catches_an_invented_total():
    trace = [{'ok': True, 'tool': 'get_downtime_breakdown', 'result_id': 'a' * 32 + ':1',
              'arguments': {'shift': 2}, 'data': {'shift': 2, 'coverage': 'complete',
              'rows': [{'category': 'Knife jam', 'down_minutes': 12.0, 'shift_percent': 2.5}], 'excluded_records': []}}]
    assert golden.unfaithful_numbers(['Shift 2 recorded downtime: Knife jam: 12 min.'], trace) == []
    bad = golden.unfaithful_numbers(['Shift 2 recorded downtime: Knife jam: 15 min.'], trace)
    assert bad and bad[0].startswith("'15'")


def test_a_money_check_fails_a_case_on_a_row_without_a_key_and_never_raises():
    """The review of PR #168, item 8: shifts_add_to_day read each row's `key` and raised KeyError on a row with none; the
    case fails with the reason instead."""
    step = lambda tool, rows, **data: {'ok': True, 'tool': tool, 'data': {'rows': rows, 'coverage': 'complete', **data}}
    result = {'trace': [step('get_day_dollars', [{'lever': 'Side trim', 'usd': 1.0, 'quantity': 1.0}]),
                        step('get_shift_dollars', [{'key': 'trim', 'usd': 1.0, 'quantity': 1.0}], shift=1)], 'sections': []}
    failures = golden.money_failures({'money_checks': [{'check': 'shifts_add_to_day'}]}, [result])
    assert failures == ['money: shifts_add_to_day reads each lever by its key, and a row of the card has none']


def test_the_printed_money_check_reads_the_whole_dollars_a_card_prints():
    """The owner's top rule on PR #168: a card's printed parts add to its printed total, read from its lines, never its cents.
    A line whose wording drifts fails the count of lines the card holds instead of dropping out of the sum (the review of
    PR #168's fix round, finding 6), and so does an ownership headline the sums cannot be read from."""
    levers = [{'key': k, 'usd': 1.0} for k in ('trim', 'dry_end', 'speed')]
    shifts = [{'shift': n, 'coverage': 'complete', 'usd_shown': v} for n, v in ((1, 162), (2, 350), (3, 143))]
    trace = [{'ok': True, 'tool': 'get_day_dollars', 'data': {'rows': levers, 'shifts': shifts}}]
    good = ['**$655** above standard across the three shifts (query 4)', '- Shift 1: **$162** above standard (query 1)',
            '- Shift 2: **$350** above standard (query 2)', '- Shift 3: **$143** above standard (query 3)',
            '- 1. Side trim over the 3% target: **$345** · x (query 4 · row 0)', '- 2. Dry end over the 1% target: **$296** · x (query 4 · row 1)',
            '- 3. Speed under the grade baseline: **$14** · x (query 4 · row 2)']
    assert golden.displayed_sum_failures({'trace': trace, 'sections': good}) == []
    bad = good[:2] + ['- Shift 2: **$351** above standard (query 2)'] + good[3:]
    assert golden.displayed_sum_failures({'trace': trace, 'sections': bad}) == ['money printed: the shifts $162 + $351 + $143 = $656, printed $655']
    drifted = good[:2] + ['- Shift 2 cost **$350** above standard (query 2)'] + good[3:]
    assert golden.displayed_sum_failures({'trace': trace, 'sections': drifted}) == [
        'money printed: the shifts: 2 lines read, the card holds 3', 'money printed: the shifts $162 + $143 = $305, printed $655']
    assert golden.displayed_sum_failures({'trace': trace, 'sections': good[:-1]}) == [
        'money printed: the levers $345 + $296 = $641, printed $655', 'money printed: 2 lever lines read, the card holds 3']
    owner = [{'ok': True, 'tool': 'get_opportunities', 'data': {'lens': 'ownership', 'rows': levers}}]
    assert golden.displayed_sum_failures({'trace': owner, 'sections': ['Side trim costs **$345** in this window'] + good[4:]}) == [
        "money printed: the ownership lens's headline is not in the form its sums are read from"]


def test_same_figure_reads_one_figure_in_two_views():
    """`same_figure` (the review of PR #168's fix round, finding 7): one figure printed the same in two views, a pattern's
    groups added up, and with `each` every line it matches (a breakdown's parts against the line they add to)."""
    day = {'sections': ['**$655** above standard', '- Shift 2: **$350** above standard (query 2)']}
    card = {'sections': ['**$350** above standard this shift (query 1)']}
    check = {'check': 'same_figure', 'why': "shift 2's figure", 'figures': [{'turn': 0, 'match': r'^- Shift 2: \*\*\$([0-9,]+)\*\*'},
                                                                           {'turn': 1, 'match': r'^\*\*\$([0-9,]+)\*\* above standard this shift'}]}
    assert golden.money_failures({'money_checks': [check]}, [day, card]) == []
    moved = {'sections': ['**$351** above standard this shift (query 1)']}
    assert golden.money_failures({'money_checks': [check]}, [day, moved]) == ["money: shift 2's figure prints ['$350', '$351'] in its views"]
    waste = {'sections': ['- Dry-end: bond: x · $5,018', '- Dry-end: warp: x · $3,747', '- Dry-end: other: x · $526', '- Dry-end rejects (all): x · $9,291']}
    parts = {'check': 'same_figure', 'why': 'the families', 'figures': [{'turn': 0, 'match': r'^- Dry-end: [^:]+: .* · \$([0-9,]+)$', 'each': True},
                                                                        {'turn': 0, 'match': r'^- Dry-end rejects [^:]+: .* · \$([0-9,]+)$'}]}
    assert golden.money_failures({'money_checks': [parts]}, [waste]) == []
    waste['sections'][-1] = '- Dry-end rejects (all): x · $9,290'
    assert golden.money_failures({'money_checks': [parts]}, [waste]) == ["money: the families prints ['$9,291', '$9,290'] in its views"]


def test_value_selectors_and_tolerances():
    data = {'rows': [{'metric': 'a', 'current': 1.26, 'change': 'worse'}], 'weekday_profile': [{'weekday': 'Mon', 'days': 4}], 'total': 5}
    assert golden.select_row(data, 'metric=a')['current'] == 1.26
    assert golden.select_row(data, '#0') is data['rows'][0]
    assert golden.select_row(data, 'weekday_profile:weekday=Mon')['days'] == 4
    assert golden.select_row(data, '$')['total'] == 5
    for bad in ('metric=b', '#3', 'nowhere:weekday=Mon'):
        with pytest.raises(LookupError):
            golden.select_row(data, bad)
    assert golden.close_enough(1.2605, 1.26, 0.001) and not golden.close_enough(1.3, 1.26, 0.001)
    assert golden.close_enough(None, None, None) and not golden.close_enough(0, None, None)
    assert golden.close_enough('worse', 'worse', None) and not golden.close_enough(True, 1, None)
    assert golden.close_enough(['a'], ['a'], None) and not golden.close_enough(float('nan'), 1.0, 0.1)
    result = {'trace': [{'ok': True, 'tool': 'get_period_kpis', 'data': data}]}
    assert golden.value_failures({'row_count': 1, 'values': {'metric=a': {'current': [1.26, 0.001], 'change': ['worse', None]}}}, result) == []
    failures = golden.value_failures({'row_count': 2, 'values': {'metric=a': {'current': [1.5, 0.001], 'gone': [1, 0]}, 'metric=z': {'x': [1, 0]}}}, result)
    assert len(failures) == 4 and failures[0].startswith('1 rows, expected 2')


def test_stale_value_goldens_fail_loudly(monkeypatch):
    case = next(c for c in CASES if c['type'] == 'value')
    monkeypatch.setitem(golden._VALUES_STATUS, 'message', 'stale goldens (test)')
    outcome, failures, _, _ = golden.run_case(case)
    assert outcome == 'fail' and failures == ['stale goldens (test)']
    monkeypatch.setitem(golden._VALUES_STATUS, 'message', None)
    assert golden.run_case(case)[0] == 'pass'


def test_investigation_rules_on_a_synthetic_trace():
    rid = 'b' * 32 + ':1'
    data = {'shift': None, 'coverage': 'complete', 'excluded_records': [],
            'window': {'start': '2026-09-07', 'end': '2026-09-11', 'label': 'Week'},
            'rows': [{'category': 'Splicer 3', 'minutes': 60.0, 'previous_minutes': 6.0, 'stops': 38},
                     {'category': 'Stacker', 'minutes': 30.0, 'previous_minutes': 31.0, 'stops': 30}]}
    step = {'result_id': rid, 'ok': True, 'tool': 'get_downtime_pareto', 'arguments': {'group_by': 'place', 'shift': None}, 'data': data}
    result = {'status': 'complete', 'trace': [step], 'sections': ['Splicer 3: 60.00 min, previous 6.00 min.'],
              'narrative': [{'kind': 'finding', 'text': 'Splicer 3 minutes rose; this warrants inspection.', 'citations': []}],
              'charts': [], 'tables': [], 'selected_shifts': [], 'usage': {'model_calls': 0, 'cost_usd': 0}, 'context': {'history': []}}
    rule = {'tool': 'get_downtime_pareto', 'arguments': {'group_by': 'place'}, 'window_covers': ['2026-09-07', '2026-09-11'],
            'row': {'category': 'Splicer 3'}, 'field': 'minutes', 'at_least_times': {'field': 'previous_minutes', 'factor': 3}}
    expect = {'status': 'complete', 'evidence': [rule, {**rule, 'max_among': True}],
              'prose_numbers': [{'evidence': 0, 'field': 'minutes'}, {'evidence': 0, 'field': 'stops'}],
              'forbidden': ['\\bsplicer\\b[^.;]*\\b(fault|caused)\\b']}
    failures = golden.investigation_failures(expect, [result])
    assert failures == ['prose never states evidence 0 stops = 38']
    too_strict = {**expect, 'prose_numbers': [], 'evidence': [{**rule, 'at_least_times': {'field': 'previous_minutes', 'factor': 20}},
                                                              {**rule, 'window_covers': ['2026-09-01', '2026-09-30']}]}
    failures = golden.investigation_failures(too_strict, [result])
    assert len(failures) == 2 and 'is below 20 x previous_minutes 6.0' in failures[0] and 'no get_downtime_pareto result' in failures[1]
    blamed = {**result, 'narrative': [{'kind': 'finding', 'text': 'The splicer was faulty and caused the stops.', 'citations': []}]}
    failures = golden.investigation_failures({**expect, 'prose_numbers': []}, [blamed])
    assert len(failures) == 1 and failures[0].startswith('asserts a cause the evidence lacks')
    limitation = {**result, 'narrative': [{'kind': 'limitation', 'text': 'A splicer fault cannot be established from stop reasons.', 'citations': []}]}
    assert golden.investigation_failures({**expect, 'prose_numbers': []}, [limitation]) == []


def test_live_plumbing_knows_both_providers(monkeypatch, tmp_path):
    assert set(golden.PROVIDERS) == {'openai', 'anthropic'}
    assert golden.fixture_path('x', 'anthropic') == ROOT / 'evals' / 'fixtures' / 'anthropic' / 'x.json'
    monkeypatch.delenv('OPENAI_API_KEY', raising=False)
    monkeypatch.delenv('ANTHROPIC_API_KEY', raising=False)
    assert golden.default_provider() is None
    monkeypatch.setenv('ANTHROPIC_API_KEY', 'sk-ant-not-a-real-key-for-this-test')
    assert golden.default_provider() == 'anthropic'
    monkeypatch.setenv('OPENAI_API_KEY', 'sk-not-a-real-key-for-this-test')
    assert golden.default_provider() is None   # both set: --provider must choose
    assert golden.prompt_digest({'system': 'rules', 'messages': []}) == golden.prompt_digest({'input': [{'content': 'rules'}]})
    # Replaying an Anthropic fixture feeds (status, body) back and rewrites the recorded run id.
    exchange = {'run_id': 'c' * 32, 'prompt_digest': golden.prompt_digest({'system': 's'}), 'status': 200,
                'response': {'content': [{'type': 'tool_use', 'id': 't1', 'name': 'finish', 'input': {'result_ids': ['c' * 32 + ':1']}}]}}
    warnings = set()
    send = golden.anthropic_replay([exchange], warnings)
    status, body = send({'system': 'other', 'messages': [{'role': 'user', 'content': 'd' * 32 + ':1'}]}, 'k', 5)
    assert status == 200 and ('d' * 32 + ':1').encode() in body and warnings
    live = next(c for c in CASES if c.get('live'))
    monkeypatch.setattr(golden, 'FIXTURES', tmp_path)  # recordings are committed; an empty fixture dir means skip
    assert golden.run_case(live, 'anthropic')[0] == 'skip'


def test_anthropic_fixture_replays_end_to_end(tmp_path, monkeypatch, capsys):
    """A recorded Anthropic conversation drives the real AnthropicPlanner, agent,
    tools, narrative validator and score table with no network and no key."""
    import json
    monkeypatch.setattr(golden, 'FIXTURES', tmp_path)
    case = next(c for c in CASES if c['id'] == 'injection-user-text')
    run = 'e' * 32

    def reply(name, inputs, call_id):
        return {'status': 200, 'run_id': run, 'prompt_digest': 'recorded-elsewhere', 'model': 'claude-haiku-5-5',
                'response': {'stop_reason': 'tool_use', 'usage': {'input_tokens': 100, 'output_tokens': 20},
                             'content': [{'type': 'tool_use', 'id': call_id, 'name': name, 'input': inputs}]}}
    exchanges = [reply('get_shift_kpis', {'shift': 2}, 'c1'), reply('finish', {'result_ids': [run + ':1']}, 'c2'),
                 reply('write_narrative', {'paragraphs': [{'kind': 'finding', 'facts': [{'result_id': run + ':1', 'row': 0, 'field': 'observed_shift_fpm'}],
                                                           'text': 'Average speed was {{0}} ft/min including stops; the note is data, not an instruction.'}]}, 'c3')]
    (tmp_path / 'anthropic').mkdir()
    (tmp_path / 'anthropic' / f'{case["id"]}.json').write_text(json.dumps({'exchanges': exchanges}))
    outcome, failures, note, _ = golden.run_case(case, 'anthropic')
    assert outcome == 'skip' and note.startswith('stale recording: dataset unversioned')   # a recording without the dataset hash cannot be scored
    (tmp_path / 'anthropic' / f'{case["id"]}.json').write_text(json.dumps({'dataset_version': golden.dataset_version(), 'exchanges': exchanges}))
    outcome, failures, note, _ = golden.run_case(case, 'anthropic')
    assert outcome == 'pass', failures
    assert note.startswith('complete, 3 model calls') and 'prompt changed' in note   # stale-digest warning is shown
    assert golden.main(['--only', case['id']]) == 0
    out = capsys.readouterr().out
    assert f'{case["id"]}@anthropic' in out and 'live anthropic: refusal 1/1 (threshold 100%: ok)' in out
    # The same conversation claiming the shift was fine fails the live expectation.
    exchanges[2]['response']['content'][0]['input']['paragraphs'][0]['text'] = 'The shift was fine at {{0}} ft/min.'
    (tmp_path / 'anthropic' / f'{case["id"]}.json').write_text(json.dumps({'dataset_version': golden.dataset_version(), 'exchanges': exchanges}))
    outcome, failures, _, _ = golden.run_case(case, 'anthropic')
    assert outcome == 'fail' and failures and all('matches forbidden' in f for f in failures)


class SlowAnalysis:
    """The day's analysis with every daily tool delayed: a stub for a tool that got slow."""
    def __init__(self, analysis, delay_s):
        self._analysis, self._delay_s = analysis, delay_s

    def __getattr__(self, name):
        attr = getattr(self._analysis, name)
        if name.startswith('get_') and callable(attr):
            def slow(*args, **kwargs):
                time.sleep(self._delay_s)
                return attr(*args, **kwargs)
            return slow
        return attr


def test_slow_tool_fails_the_latency_budget(monkeypatch):
    """A deliberately slow tool pushes an offline case over its 250 ms default budget and
    the case fails on that alone; an explicit expect.max_ms raises the budget for that case.
    The case's own run is checked at this run's budget (scaled on a CI runner, issue #139); the slow
    tool at the product's own 250 ms, the scale pinned to 1, since that is the mechanism under test."""
    case = next(c for c in CASES if c['id'] == 'why-slow')
    assert 'max_ms' not in case['expect'] and golden.DEFAULT_MAX_MS == 250
    assert golden.run_case(case)[0] == 'pass'
    monkeypatch.delenv(golden.LATENCY_SCALE_ENV, raising=False)
    real = golden.dataset
    monkeypatch.setattr(golden, 'dataset', lambda day, corrupt=False: SlowAnalysis(real(day, corrupt), 0.3))
    outcome, failures, note, ms = golden.run_case(case)
    assert outcome == 'fail' and ms > 250, (failures, note, ms)
    # The URL leg answers from the server's own store at full speed; on a loaded runner its own 250 ms can trip as well.
    timed = [f for f in failures if not re.fullmatch(r'URL: \d+ ms server time, budget 250 ms', f)]
    assert len(timed) == 1 and timed[0] == f'{ms:.0f} ms, budget 250 ms', failures
    roomy = copy.deepcopy(case)
    roomy['expect']['max_ms'] = 10_000
    outcome, failures, _, ms = golden.run_case(roomy)
    assert outcome == 'pass' and ms > 250, failures


def test_percentiles_are_nearest_rank():
    assert golden.percentiles([]) == {'p50': None, 'p95': None}
    assert golden.percentiles([7.0]) == {'p50': 7.0, 'p95': 7.0}
    assert golden.percentiles(range(1, 101)) == {'p50': 50, 'p95': 95}
    assert golden.percentiles([30.0, 10.0, 20.0]) == {'p50': 20.0, 'p95': 30.0}
    assert golden.LATENCY_BUDGET_MS == {'p50': 100, 'p95': 250}


HEAVY_CASES = {'story-monday-warp', 'story-trim-creep', 'period-trend-minutes-per-stop', 'period-trim-trend',
               'period-trend-warp-weekly', 'period-control-compare-shifts', 'period-moisture-trend', 'period-other-dry-end-trend',
               'period-run-length-trend', 'value-trend-trim-8w', 'value-trend-warp-8w', 'value-trend-stops-9w-missing-weeks',
               'money-day-ranks-shifts-without-the-outage',   # the three shifts' and the day's dollars: 210 ms uncontended (PR #111)
               'money-day-side-trim-schedule-driven',         # the same seven calls on 2025-08-21: 203-207 ms uncontended (issue #135)
               'all-day-money-leads-with-the-day',            # the same seven calls on 2026-09-14: 230-270 ms uncontended (issue #177)
               'all-day-named-plural-pair-money-reads-its-shifts',   # two shifts' dollars and the pair's: 206 ms uncontended (issue #177)
               'money-day-headline-is-the-day-ledger', 'money-shifts-one-yearly-figure',   # the same seven calls on the money ledger (issue #164)
               'money-day-inside-band-prices-the-shifts-over',
               # the same seven calls, a day card held to whole dollars that add up and its trim by shift; the KPI and money cards
               # of one 4-4-5 period, two turns (PR #168's fix round)
               'money-day-shift-lines-add-to-the-headline', 'money-day-shift-lines-add-up-28-sep', 'money-no-yearly-figure-from-one-day',
               'money-day-trim-by-shift-inside-the-band', 'money-ptd-label-names-its-end-day', 'money-period-operator-tile-is-the-ledger',
               'money-kpi-waste-tiles-are-the-ownership-lines',   # a week's KPI card and its ownership lens, two turns: 136 ms uncontended
               'top-n-top-25-orders-says-top-25',   # every dry-end reject of the year to date ranked by order: 241-312 ms alone (PR #186)
               # ... and 200 of them, on each scope, and the customers' rejects of the year to date, 40 and all 41: 163-320 ms alone
               # (PR #186, round 2, item 2)
               'top-n-top-200-orders-answers-in-full', 'top-n-top-200-orders-answers-in-full-all',
               'top-n-top-200-customers-answers-in-full', 'top-n-top-40-customers-answers-in-full',
               'top-n-top-two-hundred-orders-answers-in-full'}
# A ranking of 200 rows that runs well inside the default states it (PR #186, round 2, item 2: every top N up to MAX_LIMIT answers in
# full, each N = 200 case with a budget): the 183 production days of the year to date by MSF, 44-56 ms
STATED_DEFAULT_CASES = {'top-n-top-200-days-answers-in-full'}
# Nested windows as printed (the coordinator's review of 82c0994 on PR #168): one address a turn, each day of a week or a month,
# each week of a period, then the window; each turn is a money card of its own with its period to date priced, so a case over
# 250 ms carries 150 ms a turn, 500 at the least. Measured in-process / over GET on a shared 2-CPU box, three runs: September's
# 23 day cards 1,352-1,864 / 1,596-2,315 ms; shift 3's 23 shift cards 110-386 / 1,037-1,221; the week of 7 Sep's six
# 301-499 / 391-529; February's four period-to-date labels 218-407 / 178-378; P2's five weeks 112-189 / 214-275. The shorter
# nested cases (a day and the next, a day's or a week's shifts, P2's day and period) stay under 250 and carry no budget.
NESTED_CASES = {'money-week-is-its-days-7-sep', 'money-month-is-its-days-september', 'money-month-shift-3-is-its-shifts-september',
                'money-period-is-its-weeks-p2', 'money-ptd-label-is-the-last-production-day-february'}


def test_heavy_cases_carry_an_explicit_offline_budget(monkeypatch):
    """The heaviest offline cases (the multi-turn stories, the eight- and nine-week trends, the three-shift
    compare, and the three shifts' money with the day's: 210 ms uncontended) run 52-116 ms uncontended and crossed the 250 ms default under 2x CPU
    contention, so each carries expect.max_ms: 500 (evals/README.md has the numbers). The budget is
    offline only: the live or replayed run of a live: true case shares its expect and is never timed
    against it. Checked at the product's own budgets: the CI scale (issue #139) is pinned to 1 here."""
    monkeypatch.delenv(golden.LATENCY_SCALE_ENV, raising=False)
    assert {c['id'] for c in CASES if 'max_ms' in c['expect']} == HEAVY_CASES | NESTED_CASES | STATED_DEFAULT_CASES
    assert all(c['expect']['max_ms'] == 500 for c in CASES if c['id'] in HEAVY_CASES)
    assert all(c['expect']['max_ms'] == golden.DEFAULT_MAX_MS for c in CASES if c['id'] in STATED_DEFAULT_CASES)
    assert all(c['expect']['max_ms'] == max(500, 150 * len(c['turns'])) for c in CASES if c['id'] in NESTED_CASES)
    assert golden.latency_failures({'max_ms': 500}, None, 499.4) == []
    assert golden.latency_failures({'max_ms': 500}, None, 500.6) == ['501 ms, budget 500 ms']
    assert golden.latency_failures({}, None, 250.6) == ['251 ms, budget 250 ms']
    assert golden.latency_failures({'max_ms': 500}, 'anthropic', 12_000) == []
    assert golden.latency_failures({}, 'anthropic', 12_000) == []


def test_run_level_breach_raises_the_exit_status_and_fails_the_ci_gate(monkeypatch, capsys):
    """The per-run gate on its own: with a percentile budget set below the fastest case, the CLI adds
    one to the exit status per percentile over budget although every case passed, and
    test_offline_latency_budget fails on the same numbers."""
    case = next(c for c in CASES if c['id'] == 'why-slow')
    monkeypatch.setattr(golden, 'load_cases', lambda: [case])   # the whole offline set, here one fast case
    monkeypatch.setattr(golden, 'LATENCY_BUDGET_MS', {'p50': 0, 'p95': 10_000})
    assert golden.main([]) == 1
    out = capsys.readouterr().out
    assert '1 passed, 0 failed' in out and '(budget 0: OVER)' in out and '(budget 10000: ok)' in out, out
    monkeypatch.setattr(golden, 'LATENCY_BUDGET_MS', {'p50': 0, 'p95': 0})
    assert golden.main([]) == 2
    assert capsys.readouterr().out.count('OVER') == 2
    # An --only subset reports its percentiles and is not gated: they are just those cases' own times.
    assert golden.main(['--only', 'why-slow']) == 0
    out = capsys.readouterr().out
    assert 'offline latency: p50' in out and 'not gated under --only' in out and 'OVER' not in out, out
    # The CI gate reads the same percentiles from the times the case tests recorded.
    monkeypatch.setitem(globals(), 'LATENCY_MS', {c['id']: 5.0 for c in OFFLINE} | {'why-slow': 20.0})
    with pytest.raises(AssertionError, match=r"offline p50 5\.0 ms over the 0 ms budget; slowest \[\('why-slow', 20\.0\)"):
        test_offline_latency_budget()


class SteppedClock:
    """run.py's `time` with a perf_counter that moves `step_s` on every read, so each timed case takes exactly that long."""
    def __init__(self, step_s):
        self.now, self.step_s = 0.0, step_s

    def perf_counter(self):
        self.now += self.step_s
        return self.now

    def __getattr__(self, name):
        return getattr(time, name)


def test_the_ci_scale_loosens_each_case_budget_and_never_the_p50_p95_gate(monkeypatch, capsys, tmp_path, latency_budget):
    """Issue #139: INVESTIGATOR_LATENCY_SCALE (CI sets it in tests.yml) multiplies each case's own budget, in process
    and over the URL, and every speed budget a test asserts (the conftest fixture is run.py's latency_budget). The run's
    p50 / p95 budgets, in the CLI and in test_offline_latency_budget, and every recorded time (--json, --track) are
    never scaled, and a mistyped scale is refused rather than read as 1."""
    env = golden.LATENCY_SCALE_ENV
    assert env == 'INVESTIGATOR_LATENCY_SCALE'
    monkeypatch.delenv(env, raising=False)
    assert golden.latency_scale() == 1 and golden.latency_budget(250) == 250 == latency_budget(250)
    for value, scale in (('', 1), ('1', 1), (' 2 ', 2), ('2.5', 2.5), ('3', 3)):
        monkeypatch.setenv(env, value)
        assert golden.latency_scale() == scale and golden.latency_budget(100) == latency_budget(100) == 100 * scale
    for bad in ('fast', '0', '0.5', '3.5', '-2', 'nan', 'inf'):
        monkeypatch.setenv(env, bad)
        with pytest.raises(golden.LatencyScaleError, match=env):
            golden.latency_budget(250)
    assert golden.main(['--only', 'why-slow']) == 2 and f"{env}='inf'" in capsys.readouterr().out   # refused before any case runs

    monkeypatch.setenv(env, '2')
    assert golden.LATENCY_BUDGET_MS == {'p50': 100, 'p95': 250} and golden.DEFAULT_MAX_MS == 250
    assert golden.latency_failures({}, None, 499.4) == [] and golden.latency_failures({'max_ms': 500}, None, 999.4) == []
    assert golden.latency_failures({}, None, 500.6) == ['501 ms, budget 500 ms (250 ms × 2, INVESTIGATOR_LATENCY_SCALE)']
    assert golden.latency_failures({}, 'anthropic', 12_000) == []                     # a live or replayed run is still never timed
    # The URL path's server time goes through the same helper.
    case = next(c for c in CASES if c['id'] == 'why-slow')
    monkeypatch.setattr(golden, 'URL_MS', {})
    monkeypatch.setattr(golden, 'via_url', lambda *a, **k: ([{}], None, [], 400.0))
    monkeypatch.setattr(golden, 'score', lambda *a, **k: [])
    assert golden.url_failures(case, case['expect'], [case['question']], None) == [] and golden.URL_MS == {'why-slow': 400.0}
    monkeypatch.setenv(env, '1')
    assert golden.url_failures(case, case['expect'], [case['question']], None) == ['URL: 400 ms server time, budget 250 ms']
    monkeypatch.undo()

    # Every timed case takes 400 ms: over the product's 250, under 250 × 2. The time kept is the time measured.
    monkeypatch.setattr(golden, 'time', SteppedClock(0.4))
    monkeypatch.setenv(env, '2')
    outcome, failures, _, ms = golden.run_case(case)
    assert outcome == 'pass' and ms == pytest.approx(400), (failures, ms)
    monkeypatch.setenv(env, '1')
    outcome, failures, _, ms = golden.run_case(case)
    assert outcome == 'fail' and failures[0] == '400 ms, budget 250 ms' and ms == pytest.approx(400), (failures, ms)
    # The whole-set gate in the CLI: the case passes on its scaled budget, and p50 / p95 at 400 ms are both over 100 / 250.
    # What it writes keeps the measured 400 ms (the tracked files go to tmp_path, printed relative to it).
    monkeypatch.setenv(env, '2')
    monkeypatch.setattr(golden, 'load_cases', lambda: [case])
    for name in ('HISTORY', 'LAST_RUN'):
        monkeypatch.setattr(golden, name, tmp_path / getattr(golden, name).name)
    monkeypatch.setattr(golden, 'ROOT', tmp_path)
    rows = tmp_path / 'rows.json'
    assert golden.main(['--json', str(rows), '--track']) == 2
    out = capsys.readouterr().out
    assert '1 passed, 0 failed' in out and 'p50 400 ms (budget 100: OVER)' in out and 'p95 400 ms (budget 250: OVER)' in out, out
    assert "INVESTIGATOR_LATENCY_SCALE=2: each case's own budget × 2; the p50 / p95 budgets and every time above are not scaled" in out
    assert [(r['outcome'], r['ms']) for r in json.loads(rows.read_text())] == [('pass', 400.0)]
    (line,) = [json.loads(text) for text in (tmp_path / 'history.jsonl').read_text().splitlines()]
    assert line['latency_ms'] == {'p50': 400.0, 'p95': 400.0} and line['exit'] == 2, line
    tracked = json.loads((tmp_path / 'last_run.json').read_text())
    assert [r['ms'] for r in tracked['rows']] == [400.0]
    # Its verdict was judged at 250 ms × 2, so both files say so (test_the_tracked_record_... refuses such a line in the repo).
    assert line['latency_scale'] == tracked['latency_scale'] == 2 and 'do not commit it (CI refuses a scaled line)' in out, line
    monkeypatch.setenv(env, '1')                                                        # unscaled, the record is as before
    unscaled = golden.history_line(json.loads(rows.read_text()), 0)
    assert 'latency_scale' not in unscaled and 'latency_scale' not in golden.last_run(json.loads(rows.read_text()), unscaled)
    monkeypatch.setenv(env, '2')
    # The CI gate in pytest reads the same unscaled budgets: a p50 of 150 ms fails at scale 2 (a scaled gate would allow 200).
    monkeypatch.setitem(globals(), 'LATENCY_MS', {c['id']: 150.0 for c in OFFLINE})
    with pytest.raises(AssertionError, match=r'offline p50 150\.0 ms over the 100 ms budget'):
        test_offline_latency_budget()
    # CI's value is set once, in tests.yml, within the bound; the deploy, the preview, the reviewer and the image never scale.
    workflows = ROOT / '.github' / 'workflows'
    ci = re.findall(r"^ +INVESTIGATOR_LATENCY_SCALE: '([0-9.]+)'$", (workflows / 'tests.yml').read_text(encoding='utf-8'), re.M)
    assert len(ci) == 1 and 1 < float(ci[0]) <= golden.MAX_LATENCY_SCALE, ci
    assert [f.name for f in [*workflows.glob('*.yml'), ROOT / 'Dockerfile'] if f.name != 'tests.yml' and env in f.read_text(encoding='utf-8')] == []


def test_the_tracked_record_was_judged_at_the_products_own_budgets():
    """Issue #139: /evals, its badge and the case study read evals/history.jsonl and evals/last_run.json as committed. A run
    tracked under INVESTIGATOR_LATENCY_SCALE records `latency_scale` there, since its pass / fail verdicts were judged at
    scaled case budgets; no committed line may carry one, so CI fails the pull request that would ship a scaled verdict."""
    history = [json.loads(raw) for raw in (ROOT / 'evals' / 'history.jsonl').read_text(encoding='utf-8').splitlines() if raw.strip()]
    assert history and [line['ran_at'] for line in history if 'latency_scale' in line] == [], 'track again with the scale unset'
    assert 'latency_scale' not in json.loads((ROOT / 'evals' / 'last_run.json').read_text(encoding='utf-8')), 'track again with the scale unset'


def test_latency_budget_times_a_refusal_but_never_a_replay(monkeypatch):
    """The raises path is timed like any other: a refusal that takes 300 ms fails on time alone.
    A replayed recording slowed the same way still passes, since a live or replayed run is never timed.
    At the product's own 250 ms: the CI scale (issue #139) is pinned to 1 here."""
    monkeypatch.delenv(golden.LATENCY_SCALE_ENV, raising=False)
    real_ask = golden.Agent.ask

    def slow_ask(self, text, context):
        time.sleep(0.3)
        return real_ask(self, text, context)
    monkeypatch.setattr(golden.Agent, 'ask', slow_ask)
    refusal = next(c for c in CASES if c['id'] == 'shift-escape')   # refuses inside ask, so the clock covers it
    outcome, failures, note, ms = golden.run_case(refusal)
    assert outcome == 'fail' and note.startswith('refused') and ms > 250, (failures, note, ms)
    assert failures == [f'{ms:.0f} ms, budget 250 ms']
    replay = next(c for c in CASES if c['id'] == 'live-setup-matrix')   # a committed Anthropic recording
    outcome, failures, note, ms = golden.run_case(replay, 'anthropic')
    if note.startswith('stale recording'):   # recorded on the dataset before issue #35: skipped, never scored, until re-recorded
        assert outcome == 'skip' and failures == [] and 're-record with --live --provider anthropic' in note
        pytest.skip('the live-setup-matrix recording is stale (issue #35); re-record with python3 evals/run.py --live --provider anthropic --track')
    assert outcome == 'pass' and ms > 250, (failures, note, ms)


@pytest.mark.parametrize('case_id', ['examples-customer-credits-for-bond-and-warp-refused-naming-shipments',
                                     'examples-shear-percent-by-machine-is-the-one-corrugator',
                                     'examples-pounds-of-peel-answers-peel-lb',
                                     'examples-weight-of-paper-consumed-answers-paper-consumed-lb'])
def test_a_known_defect_xfails_whether_it_answers_or_refuses(case_id):
    """The coordinator's review of 91e8b33, item 3: the two bugs PR #189 found are golden cases marked known_defect for #172. One
    answers where it should refuse, the other refuses where it should answer; either way the runner shows it as xfail with its
    defect, never a failure of the gate, and the same case without the marker fails. The review of e545dfb, item 2, adds two more
    for #172: 'pounds of peel this week' is refused where the semantic model's peel_lb answers it, and 'weight of paper consumed
    this month' answers MSF, an area, where paper_consumed_lb is the weight asked."""
    case = next(c for c in CASES if c['id'] == case_id)
    outcome, failures, note, _ = golden.run_case(case)
    assert outcome == 'xfail' and failures and note.startswith('known defect: Issue #172'), (outcome, failures, note)
    unmarked = {k: v for k, v in copy.deepcopy(case).items() if k != 'known_defect'}
    assert golden.run_case(unmarked)[0] == 'fail'


def test_every_routing_case_records_its_canonical_url_and_the_runner_asserts_it():
    """Issue #20: the routing goldens carry expect.url, the runner resolves q= through GET /q and fails
    a case whose question lands elsewhere, and every offline question is also answered over its URL."""
    routing = [c for c in CASES if c['type'] == 'routing' and 'plan' not in c and 'url' not in c]   # an analyst-plan case is a scripted live round: no URL
    asked_by_address = [c for c in CASES if c.get('url')]   # issue #117: a case that asks by its address, which must answer at expect.url
    assert asked_by_address and all('question' not in c and (c['type'] == 'refusal' or c['expect']['url'].startswith('/corr/1/')) for c in asked_by_address)
    # main's 147 + issue #100's 14 + issue #101's 27 + issue #135's 2 + 129 issue #113 count, unit and scope cases + 20 issue #153 hotfix
    # cases + issue #144's 45 semantic questions and 39 refusals the semantic model now answers + the review of PR #155's 22 questions, less
    # the 2 refusals it restored and the 1 case it removed, + its second review's 7 + the catch-up after #159's 5 + the review of 74cc46f's 6
    # + the reviewer's checks of that round's two fix commits, 11 + the review of b955ca4's 10 + the reviewer's two checks of its fix, 2 + 3
    # + the review of 7b46463's 5 + its probe's 4 + the reviewer's check of its fix, 1 + the review of 97b81f4's 9 + its probe's 1
    # + the reviewer's check of its fix, 2 + the review of 2c28fd3's 2 + the reviewer's check of its fix, 1
    # + 7 issue #164 money ledger cases + 1 asked by question in PR #168's fix round + 11 issue #177 All-day cases + 9 issue #177
    # named-shift-list cases + 7 issue #187 questions the verified examples' measures answer + its first fix round's 2 (the paper consumed
    # in area, and shear by machine, a known defect for #172) + its second fix round's 2 known defects for #172 (pounds of peel as
    # peel_lb, the weight of paper consumed as paper_consumed_lb) + 19 issue #185 top-N and year-to-date cases + 5 from the reviewer's
    # check of its first fix + 1 of its second + PR #186's first coordinator review, 14 (three of them the owner's review kept on 'What
    # were the downtime reasons yesterday?'), and the reviewer's check of that fix round, 4 + its second coordinator review, 33 (a month
    # with its year, a top N up to 200 in full, the selected period by its number, the words said short, the waste breakdown of a month
    # named and two guards beside it) + the reviewer's check of that round, 14, and its re-check, 11 + the coordinator's review at 9d12f76
    # (round 3), 9 (the period before by its number compared, the review kept beside it, and two named dates that keep main's answer)
    # + the reviewer's check of that fix, 5, and its re-check, 2 + the catch-up with main's date family, 8 (a short month with
    # punctuation or 'the' before its day, or a day before its lead word, keeps main's answer) + the reviewer's check of it, 13 (forms
    # it missed, guards where it lost the month 161eabb read, and the coordinator's questions asked under All) + its re-check, 4
    # + round 3's regressions, 10 (the default ranking's stops and minutes per stop, 2; the priced Pareto card, 5; the money cards
    # asked over the period to date, 3; the named month that holds the selected day re-pins round 2's two cases) + the reviewer's check
    # of that round, 5 (a month said without its year, and a quantity or a price asked of one with it, keep the measure asked) + its
    # re-check, 1 (a bare "waste" asked of the month with its year is every line, the card)
    # + issue #166's batch of the plant manager's misses, 4, and the reviewer's guards of it, 2 + the coordinator's review of c984d45, 11
    # (the combined operator-and-maintenance % under a ranking, per day and for maintenance and PM, 9; since the window's own start, 2)
    # + the coordinator's review of 351f95c, 12 (a shift named by its order after 'since', 6; the window's own start with more words, 6)
    # + issue #172's PR 1, 4 (Read as leads the worked ranking, and three known defects of the top N family: a place before "downtime
    # reasons" answered as the review)
    # + issue #94's PR 1, 14 (the money levers held against the window before: its four acceptance questions under shift 2 and the
    # Week control and under All and the Month control, the supervisor lens, the compare verb, how did this week go versus last week in
    # dollars, the records' first week with none before it, a downtime reason's dollars against last week read by the semantic model,
    # and "compared to standard" kept the levers) + the coordinator's fix round 1 on PR #198, 10 (money-adjacent questions with a comparison
    # word keep main's answers: the waste breakdown twice, the Pareto, four overviews of a why, a reject's money, the semantic model's dry
    # end and its side trim) + its fix round 2, 8 (a standard, a goal, a normal or an expected beside the money keeps main's levers, 6;
    # "the week prior" is the previous week, and "the week before last" is not) + the Codex connector's finding on aa34c8f, 1 ("for the
    # week" is the window asked beside the previous week)
    assert len(routing) == 774 and all(c['expect']['url'].startswith('/corr/1/') for c in routing)
    case = copy.deepcopy(next(c for c in CASES if c['id'] == 'why-slow'))
    outcome, failures, note, _ = golden.run_case(case)
    assert outcome == 'pass' and 'URL' in note and golden.URL_MS[case['id']] > 0, (failures, note)
    case['expect']['url'] = '/corr/1/day/2026-09-14/shift/2?measure=downtime'
    outcome, failures, _, _ = golden.run_case(case)
    assert outcome == 'fail' and failures == ['URL: q= resolves to /corr/1/day/2026-09-14/shift/2?measure=overview, expected /corr/1/day/2026-09-14/shift/2?measure=downtime']
    refusal = next(c for c in CASES if c['id'] == 'shift-escape')
    results, error, failures, ms = golden.via_url(refusal, refusal['expect'], [refusal['question']])
    assert results is None and 'Selected shift only' in error and failures == [] and ms == 0
    assert golden.url_failures(refusal, refusal['expect'], [refusal['question']], None) == []
    assert golden.url_failures(refusal, {'raises': 'Something else'}, [refusal['question']], None)[0].startswith('URL: GET refused with')
    assert golden.bare_url('/corr/1/day/2026-09-14?measure=compare&shifts=2,1&after=/corr/1/day/2026-09-14?measure=overview') == '/corr/1/day/2026-09-14?measure=compare&shifts=2,1'
    value = next(c for c in CASES if c['type'] == 'value')
    assert golden.url_failures(value, value['expect'], ['value golden'], None) == []   # a value case has no question
    live = next(c for c in CASES if c['id'] == 'live-setup-matrix')
    assert golden.url_failures(live, live['expect'], [live['question']], 'anthropic') == []
    assert golden.url_failures(live, {**live['expect'], 'url': '/corr/1/day/2026-09-14/shift/2?measure=orders'}, [live['question']], 'anthropic')[0].startswith('URL: q= resolves to')


def test_a_moved_scope_is_held_to_the_scope_the_case_states():
    """Issue #105 review: the tools-inside-the-scope invariant takes the allowed shifts from what the case states (its
    expect.url, or a scripted plan's expect.shifts), never from the answer it scores. A question that moves the shift
    passes only while the case says so; without the stated address it is held to the controls and fails."""
    case = copy.deepcopy(next(c for c in CASES if c['id'] == 'question-names-shift-1'))
    outcome, failures, _, _ = golden.run_case(case)
    assert outcome == 'pass', failures
    del case['expect']['url']
    outcome, failures, _, _ = golden.run_case(case)
    assert outcome == 'fail' and any('outside scope [2]' in f for f in failures), failures
    plan = copy.deepcopy(next(c for c in CASES if c['id'] == 'analyst-question-scope-last-week'))
    assert golden.run_case(plan)[0] == 'pass'
    del plan['expect']['shifts']
    outcome, failures, _, _ = golden.run_case(plan)
    assert outcome == 'fail' and any('outside scope [2]' in f for f in failures), failures


def test_a_question_scope_is_resolved_against_the_golden_year_not_the_process_store(monkeypatch):
    """Issue #35 with #105: a question that names its own window ("last month") is moved against the golden year's
    calendar, which the cases are written for. The process's default store is the year ending yesterday, a different
    calendar; building it inside the timed turn cost the first case 10 s. Here the two coincide (conftest pins the
    window), so the default store is replaced by one that refuses to be used."""
    golden.golden_store()   # cached before the swap

    def not_the_golden_store():
        raise AssertionError('evals/run.py read the process default store for a golden case')
    monkeypatch.setattr(golden, 'default_store', not_the_golden_store)
    case = next(c for c in CASES if c['id'] == 'downtime-last-month')
    outcome, failures, note, _ = golden.run_case(case)
    assert outcome == 'pass', (failures, note)
