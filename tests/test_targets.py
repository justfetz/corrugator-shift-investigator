"""The owner's targets and flags (issue #101): the bands and their source, every banded headline showing its band,
the dry-end denominator, each grade's speed baseline, the downtime review with its flags and recurrence, "yesterday",
and the two lenses on the cost model's levers. The value goldens recompute the review and the speed lever a second
way (evals/make_value_goldens.py); these tests hold the rules from outside the tools."""
import json
import re
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

import pytest

from investigator import cost_model, records as R, targets
from investigator.agent import Agent, Context, parse_request, question_scope, read_scope_text, route
from investigator.record_store import SPEED_MIN_RUN_MINUTES, default_store
from investigator.urls import canonical_url, page_url, redirect_for, resolve_url

ROOT = Path(__file__).resolve().parent.parent
DAY = '2026-09-14'
OWNER = 'owner, 2026-11-10'


@pytest.fixture(scope='module')
def store():
    return default_store()


def ask(store, question, day=DAY, scope='shift', period='day', shift=2):
    analysis = store.day_analysis(day)
    try:
        context = Context(day, shift, scope=scope, period=period)
        return Agent(analysis, store=store).ask(question, context)
    finally:
        analysis.close()


# ------------------------------------------------------------------ the bands

def test_every_band_is_the_owners_with_its_source_and_the_trim_target_is_three_percent():
    definition = json.loads((ROOT / 'src' / 'investigator' / 'targets.json').read_text())
    assert definition['source'] == OWNER and all(b['source'] == OWNER for b in definition['bands'])
    bands = {b['id']: b for b in definition['bands']}
    assert {k: (b['home_run'], b['target'], b['flag']) for k, b in bands.items()} == {
        'operator': (None, 2.5, 2.5), 'maintenance': (None, 2.5, 2.5), 'op_maint': (None, 5.0, 5.0),
        'trim': (2.75, 3.0, 3.25), 'shear': (0.5, 0.75, 1.0), 'dry_end': (0.75, 1.0, 1.25),
        'peel': (None, 0.5, None), 'core': (None, 0.1, None)}
    assert 'yield after trim and shear' in bands['dry_end']['denominator']
    rates = {r['id']: r for r in json.loads((ROOT / 'src' / 'investigator' / 'rates.json').read_text())['rates']}
    assert rates['trim_target_pct']['default'] == bands['trim']['target'] == 3.0 and rates['trim_target_pct']['source'] == OWNER
    assert targets.TRIM_FLAG_PCT == 3.25   # the per-setup flag the KPI tools count setups above


@pytest.mark.parametrize('measure, value, word', [
    ('trim', 2.75, 'home run'), ('trim', 2.76, 'on target'), ('trim', 3.0, 'on target'), ('trim', 3.1, 'over target'),
    ('trim', 3.25, 'over target'), ('trim', 3.26, 'flag'), ('maintenance', 2.5, 'on target'), ('maintenance', 2.51, 'flag'),
    ('maintenance', 12.5, 'flag'), ('op_maint', 5.0, 'on target'), ('op_maint', 5.01, 'flag'), ('dry_end', 0.7, 'home run'),
    ('dry_end', 1.2, 'over target'), ('dry_end', 1.3, 'flag'), ('peel', 0.6, 'over target'), ('shear', None, None)])
def test_a_band_reads_the_figure_against_home_run_target_and_flag(measure, value, word):
    assert targets.band(measure, value) == word
    if word:
        text = targets.band_text(measure, word)
        assert text.startswith({'home run': 'home run', 'on target': 'on target', 'over target': 'over the', 'flag': 'flag:'}[word])


def test_the_owners_sixty_minute_shift_is_a_flag_five_times_target():
    """The owner's example: 60 maintenance minutes on a 480-minute shift is 12.5%, five times the 2.5% target."""
    pct = 60 / 480 * 100
    assert pct == 12.5 and pct / targets.BANDS['maintenance']['target'] == 5
    assert targets.is_flag('maintenance', pct) and targets.threshold_minutes('maintenance') == 12


@pytest.mark.parametrize('question, scope, period, field', [
    ('Show downtime by reason', 'shift', 'day', 'op_maint_band_text'),
    ('Show maintenance downtime by reason', 'shift', 'day', 'maintenance_band_text'),
    ('Show dry-end quality waste', 'shift', 'day', 'dry_end_band_text'),
    ('Waste breakdown for the week', 'day', 'day', 'band_text'),
    ('Trend of trim over eight weeks', 'day', 'day', 'band_text'),
    ('What were the downtime reasons this week?', 'day', 'day', 'op_maint_band_text'),   # 'top ... reasons' ranks (PR #186)
    ("What's trim costing us this month?", 'day', 'day', 'band_text'),
])
def test_every_banded_headline_shows_its_band_beside_its_figure(store, question, scope, period, field):
    result = ask(store, question, scope=scope, period=period)
    head = next(s for s in result['sections'] if '**' in s and not s.startswith('- '))
    texts = set()
    for step in result['trace']:
        if step['ok'] and step['tool'] != 'render_chart':
            data = step['data']
            texts |= {r.get(field) for r in data['rows']} | {data.get(field)}
    texts.discard(None)
    assert any(t in head for t in texts), (head, texts)
    assert any(w in head for w in ('home run', 'on target', 'over the', 'flag:')), head


# ------------------------------------------------------------------ dry-end over yield

def test_dry_end_waste_is_a_percent_of_the_yield_after_trim_and_shear(store):
    analysis = store.day_analysis(DAY)
    try:
        row = analysis.get_shift_kpis(2)['rows'][0]
    finally:
        analysis.close()
    yield_sqft = row['gross_sqft'] * (1 - (row['trim_pct'] + row['shear_pct']) / 100)
    assert row['yield_sqft'] == pytest.approx(yield_sqft)
    # good output is gross minus every recorded waste line (owner ruling (d) on PR #123), so the dry-end rejects are their own column
    lines = row['trim_sqft'] + row['shear_sqft'] + row['reject_sqft'] + row['changeover_sqft'] + row['waste_board_sqft'] + row['admin_sqft']
    assert row['estimated_good_sqft'] == pytest.approx(row['gross_sqft'] - lines)
    assert row['dry_end_pct'] == pytest.approx(row['reject_sqft'] / yield_sqft * 100)
    waste = store.get_waste_breakdown({'period': 'month', 'anchor': DAY})
    dry = next(r for r in waste['rows'] if r['category'] == 'dry_end')
    assert dry['pct_of_yield'] == pytest.approx(dry['sqft'] / waste['yield_sqft'] * 100, abs=1e-4)
    assert dry['pct_of_yield'] > dry['pct_of_gross']
    tile = next(r for r in store.get_period_kpis({'period': 'month', 'anchor': DAY})['rows'] if r['metric'] == 'dry_end_pct')
    assert tile['unit'] == '% of yield after trim and shear' and tile['current'] == pytest.approx(dry['pct_of_yield'], abs=1e-4)


# ------------------------------------------------------------------ the speed baseline

def test_each_grades_baseline_is_its_sustained_speed_over_the_trailing_year(store):
    base = store.grade_speed_baselines(DAY)
    first, last = store.trailing_year(DAY)
    assert (base['since'], base['through']) == (first.isoformat(), last.isoformat()) == ('2025-09-15', DAY)   # the 365 days ending on DAY (issue #100: the records start before them)
    rows = store._fetch('SELECT quality_id AS grade, lineal_ft AS feet, seconds, stop_seconds FROM setups WHERE production_date BETWEEN ? AND ?', [first, last], limit=50000)
    feet, run = defaultdict(float), defaultdict(float)
    for r in rows:
        minutes = (r['seconds'] - r['stop_seconds']) / 60
        if minutes >= SPEED_MIN_RUN_MINUTES:
            feet[r['grade']] += r['feet']
            run[r['grade']] += minutes
    assert {g: v['baseline_fpm'] for g, v in base['grades'].items()} == {g: round(feet[g] / run[g], 1) for g in feet}
    analysis = store.day_analysis(DAY)
    try:
        runs = analysis.get_wet_end_performance(2)
    finally:
        analysis.close()
    assert runs['runs_under_baseline'] == sum(r['under_baseline'] for r in runs['rows']) > 0
    for r in runs['rows']:
        assert r['baseline_fpm'] == base['grades'][r['grade']]['baseline_fpm']
        assert r['running_fpm'] >= r['actual_fpm']   # stops out
        assert r['baseline_gap_ft'] == pytest.approx(max(0.0, r['baseline_fpm'] * r['running_minutes'] - r['lineal_ft']))


# ------------------------------------------------------------------ the downtime review

@pytest.mark.parametrize('window, shift', [({'period': 'day', 'anchor': '2026-09-18'}, None), ({'period': 'day', 'anchor': '2026-09-30'}, 1),
                                           ({'period': 'month', 'anchor': DAY}, None), ({'period': 'week', 'anchor': '2026-08-20'}, None)])
def test_the_review_ranks_every_reason_by_its_share_of_scheduled_minutes_and_puts_planned_maintenance_last(store, window, shift):
    data = store.get_downtime_review(window, shift)
    rows = data['rows']
    ranked = [r for r in rows if not (r['scheduled'] or r['external'])]
    external = [r for r in rows if r['external']]   # a power outage (the owner, PR #111): apart, before planned maintenance
    planned = [r for r in rows if r['scheduled']]
    assert rows == ranked + external + planned and all(r['kind'] == 'Scheduled' and r['rank'] is None for r in planned)
    assert all(r['kind'] == targets.EXTERNAL_KIND and r['rank'] is None and r['band'] is None and r['control'] == 'external' for r in external)
    assert all(r['control'] == 'controllable' for r in ranked) and all(r['control'] == 'schedule-driven' for r in planned)
    assert [r['rank'] for r in ranked] == list(range(1, len(ranked) + 1))
    assert [r['pct_of_scheduled'] for r in ranked] == sorted((r['pct_of_scheduled'] for r in ranked), reverse=True)
    for key, kinds in (('maintenance', {'Maintenance'}), ('operator', {'Operator'}), ('op_maint', {'Maintenance', 'Operator'}), ('pm', {'Scheduled'}),
                       ('external', {targets.EXTERNAL_KIND})):
        assert data[f'{key}_minutes'] == pytest.approx(sum(r['minutes'] for r in rows if r['kind'] in kinds), abs=0.05)
    for r in rows:
        assert r['pct_of_scheduled'] == pytest.approx(r['minutes'] / data['scheduled_minutes'] * 100, abs=1e-3)
        assert r['minutes_per_stop'] == pytest.approx(r['minutes'] / r['stops'], abs=0.01)
    assert data['op_maint_band'] == targets.band('op_maint', data['op_maint_pct'])


def test_the_review_keeps_the_previous_window_beside(store):
    """The owner (review of #111): downtime by reason over a named window goes to the review, and the review keeps the
    previous-window comparison the Pareto had: each reason's previous minutes and share, the totals, "versus" in the
    window line, and None (never zero) when that window is outside the records."""
    week = store.get_downtime_review({'period': 'week', 'anchor': DAY}, None)
    assert week['previous_window']['start'] == '2026-09-07' and week['coverage'] == 'complete'
    before = store.get_downtime_review({'period': 'week', 'anchor': '2026-09-07'}, None)   # the previous week, asked itself
    then = {(r['kind'], r['reason']): r for r in before['rows']}
    for r in week['rows']:
        prior = then.get((r['kind'], r['reason']))
        assert (r['previous_minutes'], r['previous_stops'], r['previous_pct_of_scheduled']) == \
            ((prior['minutes'], prior['stops'], prior['pct_of_scheduled']) if prior else (0.0, 0, 0.0)), r['category']
    for key in ('maintenance', 'operator', 'op_maint', 'pm'):
        assert (week[f'previous_{key}_minutes'], week[f'previous_{key}_pct']) == (before[f'{key}_minutes'], before[f'{key}_pct'])
    assert week['previous_scheduled_minutes'] == before['scheduled_minutes']
    first = store.get_downtime_review({'period': 'month', 'anchor': '2025-01-15'}, 2)   # the data's first month (issue #100: from 1 January 2025)
    assert first['previous_window']['coverage'] == 'unavailable' and first['window']['coverage'] == 'complete'
    assert all(r['previous_minutes'] is None and r['previous_pct_of_scheduled'] is None for r in first['rows'])
    assert first['previous_op_maint_pct'] is None and first['previous_scheduled_minutes'] is None
    answer = ask(store, 'Show downtime by reason', scope='day', period='week')
    assert any(s.startswith('Week 2026-09-14 to 2026-09-18 (Mon-Fri), all shifts, versus Week 2026-09-07') for s in answer['sections'])
    assert 'The previous window' in answer['sections']
    assert canonical_url(*route('Show downtime by reason', Context(DAY, 2, scope='day', period='week'), store.production_days)) == \
        redirect_for('/corr/1/week/2026-09-14?measure=downtime&compare=prev', store) == '/corr/1/week/2026-09-14?measure=review'


def test_a_flag_fires_exactly_when_a_shift_is_over_its_band_and_names_who_to_ask(store):
    stops = store._fetch("SELECT production_date, shift, kind, sum(seconds) / 60 AS minutes FROM stops "
                         "WHERE kind IN ('Maintenance', 'Operator') GROUP BY ALL", [], limit=100000)   # a year of shifts (issue #91)
    over = {(r['production_date'].isoformat(), r['shift'], r['kind']) for r in stops if r['minutes'] / 480 * 100 > 2.5}
    seen = set()
    for day in store.production_days:
        flags, count = store.downtime_flags(day, day)
        assert count == len(flags)   # every flag is returned, each with its recurrence (review of #111)
        for f in flags:
            seen.add((f['production_day'], f['shift'], f['kind']))
            assert f['band'] == 'flag' and f['pct_of_shift'] > 2.5 and f['supervisor'].startswith(f'the shift {f["shift"]} supervisor ({f["crew"]}')
            assert 0 <= f['times_over_band'] <= f['shifts_counted'] and 0 <= f['weeks_in_top_five'] <= f['weeks_counted']
            assert f['recurrence_through'] == day and f['recurrence_scope'] == 'all shifts'
    assert seen == over and ('2026-09-07', 2, 'Maintenance') in seen   # owner-maintenance-flag-recurrence's shift (issue #100's records)


def test_every_flag_of_a_month_carries_its_recurrence_and_is_listed(store):
    """Review of #111: recurrence for every flag, not only the first five. A month of all shifts fires many; each one
    carries its recurrence, the same as asking for its own day, and the answer lists every one."""
    month = store.get_downtime_review({'period': 'month', 'anchor': DAY}, None)
    assert month['flag_count'] == len(month['flags']) > 5
    keys = ('recurrence_since', 'shifts_counted', 'times_over_band', 'weeks_counted', 'weeks_in_top_five')
    for f in month['flags']:
        alone, _ = store.downtime_flags(f['production_day'], f['production_day'])
        same = next(x for x in alone if (x['shift'], x['kind']) == (f['shift'], f['kind']))
        assert [f[k] for k in keys] == [same[k] for k in keys]
    sections = ask(store, 'Show downtime by reason', scope='day', period='month')['sections']
    flagged = [s for s in sections if s.startswith('- Shift ') and ' of the shift in ' in s]
    assert len(flagged) == month['flag_count'] and 'More flags' in sections
    assert f'{month["flag_count"]} flags fired in this window, the largest first, each with its recurrence.' in sections


def test_the_prompt_reads_the_bands_from_targets_json(monkeypatch):
    """Review of #111: the analyst's process context states the owner's bands as targets.json holds them; nothing typed."""
    from investigator import agent
    assert targets.prompt_text() in agent.PROCESS_CONTEXT
    assert 'trim 2.75/3/3.25% of gross' in targets.prompt_text() and 'separately 2.5% of scheduled minutes (5% together)' in targets.prompt_text()
    monkeypatch.setitem(targets.BANDS['trim'], 'flag', 3.5)
    monkeypatch.setitem(targets.BANDS['dry_end'], 'target', 0.9)
    assert 'trim 2.75/3/3.5% of gross' in targets.prompt_text() and 'dry-end waste 0.75/0.9/1.25% of the yield' in targets.prompt_text()


def test_a_shift_scoped_flag_counts_that_shifts_own_year(store):
    # the largest maintenance fault on any shift of issue #100's records: second shift on 2026-09-07, led by knife / slitter
    # jams (the knife-jam story's week; a power outage is external, never maintenance: the owner on PR #111)
    plant, _ = store.downtime_flags('2026-09-07', '2026-09-07')
    own, _ = store.downtime_flags('2026-09-07', '2026-09-07', 2)
    mine = next(f for f in plant if f['shift'] == 2 and f['kind'] == 'Maintenance')
    assert own[0]['reason'] == mine['reason'] == 'Knife / slitter jam'
    assert own[0]['shifts_counted'] * 3 == mine['shifts_counted'] and own[0]['recurrence_scope'] == 'shift 2'
    assert own[0]['times_over_band'] <= mine['times_over_band']   # shift 3's own history is part of the plant's
    assert own[0]['weeks_in_top_five'] > 0
    analysis = store.day_analysis('2026-09-07')
    try:
        daily = analysis.get_downtime_breakdown(2, kind='Maintenance')
    finally:
        analysis.close()
    assert daily['flags'] == own and daily['rows'][0]['category'] == 'Knife / slitter jam'
    largest = store._fetch("SELECT production_date, shift, sum(seconds) / 60 AS minutes FROM stops WHERE kind = 'Maintenance' "
                           "GROUP BY ALL ORDER BY minutes DESC LIMIT 1", [])[0]
    assert (str(largest['production_date']), largest['shift']) == ('2026-09-07', 2) and round(largest['minutes'], 2) == 15.73


# ------------------------------------------------------------------ "yesterday" and the all-shift default

def test_yesterday_moves_to_the_previous_production_day_and_answers_the_review_there(store):
    """"Yesterday" is the production day before the selected one, and the question moves the controls to it (issue #105);
    the owner's default downtime answer for that day, all shifts, is the review."""
    for period in ('day', 'month'):
        request, context = route('What were the downtime reasons yesterday?', Context('2026-09-29', 2, scope='day', period=period),
                                 store.production_days)
        assert context.production_day == '2026-09-28' and request['plan'] == [
            {'tool': 'get_downtime_review', 'arguments': {'window': {'period': 'day', 'anchor': '2026-09-28'}, 'shift': None}}]
        assert canonical_url(request, context) == '/corr/1/day/2026-09-28?measure=review'
    request, context = route('What went wrong yesterday?', Context('2026-09-29', 2, scope='day'), store.production_days)
    assert request['plan'][0]['arguments'] == {'window': {'period': 'day', 'anchor': '2026-09-28'}, 'shift': None, 'lens': 'supervisor'}
    with pytest.raises(ValueError, match='ask about yesterday on its own'):
        route('Compare with yesterday.', Context('2026-09-29', 2), store.production_days)


def test_a_production_days_downtime_over_all_shifts_is_the_review(store):
    day = Context('2026-09-18', 2, scope='day')
    assert canonical_url(parse_request('Show downtime by reason', day), day) == '/corr/1/day/2026-09-18?measure=review'
    shift = Context('2026-09-18', 2, scope='shift')
    assert canonical_url(parse_request('Show downtime by reason', shift), shift) == '/corr/1/day/2026-09-18/shift/2?measure=downtime'
    # the address keeps main's meaning, each shift's priced downtime (a money question's answer, review of #111); the
    # review is measure=review
    assert redirect_for('/corr/1/day/2026-09-18?measure=downtime', store) is None
    assert [s['tool'] for s in resolve_url('/corr/1/day/2026-09-18?measure=downtime', store)['request'].get('plan') or []] != ['get_downtime_review']
    assert redirect_for('/corr/1/day/2026-09-18?measure=downtime&kind=maintenance', store) is None   # a filter keeps the per-shift plan
    for url in ('/corr/1/day/2026-09-18?measure=review', '/corr/1/week/2026-09-18/shift/2?measure=review'):
        assert page_url(resolve_url(url, store)) == url


def test_downtime_with_no_scope_is_the_selected_day_all_shifts(store):
    """The owner's default (review of #111), as the owner's scope ruling of 2026-11-13 left it: a downtime question that names no
    shift answers all shifts, whatever the shift control says, on the selected day when it names no window (the ruling retired
    #101's previous production day; "yesterday" still names the day before); shift detail only when a shift is named (or a flag
    pulls one in). A filter, a grouping, the selected day named, dollars or another Period control are asked of the controls as
    before, and a number over a window with no shift named is every shift by the ruling. An address is explicit, so the default
    moves questions only, never a URL."""
    days = store.production_days

    def address(question, day='2026-09-14', scope='shift', period='day'):
        request, context = route(question, Context(day, 2, scope=scope, period=period), days)
        return canonical_url(request, context)
    # "top downtime reasons" is the semantic ranking since PR #186 (worst, biggest and top reasons read alike); the review
    # answers the reasons asked with no ranking word
    for question in ('Show downtime by reason', 'How much downtime?', 'What were the downtime reasons?'):
        for scope in ('shift', 'day'):
            assert address(question, scope=scope) == '/corr/1/day/2026-09-14?measure=review', (question, scope)
    for scope in ('shift', 'day'):
        assert address('What were the downtime reasons yesterday?', scope=scope) == '/corr/1/day/2026-09-11?measure=review', scope
    assert address('Show downtime by reason', day='2026-09-21') == '/corr/1/day/2026-09-21?measure=review'
    assert address('Show downtime by reason', day=days[0]) == f'/corr/1/day/{days[0]}?measure=review'
    for question, url in (('Show downtime by reason for this shift', '/corr/1/day/2026-09-14/shift/2?measure=downtime'),
                          # review of #111: a shift named in words, the selected day named, a money question, another grouping
                          ('Show downtime for shift two', '/corr/1/day/2026-09-14/shift/2?measure=downtime'),
                          ('Show downtime by reason on Monday', '/corr/1/day/2026-09-14/shift/2?measure=downtime'),
                          ('Show downtime by reason for this day', '/corr/1/day/2026-09-14/shift/2?measure=downtime'),
                          ('Show downtime by reason for the selected day', '/corr/1/day/2026-09-14/shift/2?measure=downtime'),
                          ('What did downtime cost?', '/corr/1/day/2026-09-14/shift/2?measure=downtime'),
                          ('Show downtime in dollars', '/corr/1/day/2026-09-14/shift/2?measure=downtime'),
                          # issue #144: "by kind" is a split the day's downtime answer dropped (it grouped by reason); the semantic
                          # model reads it, and a number with no shift named is every shift's (the owner's scope ruling)
                          ('Show downtime by kind', '/corr/1/day/2026-09-14?measure=semantic&m=downtime_minutes&by=kind'),
                          ('Show downtime by reason for shift 2', '/corr/1/day/2026-09-14/shift/2?measure=downtime'),
                          ('Show downtime by reason for shift 1', '/corr/1/day/2026-09-14/shift/1?measure=downtime'),
                          ('Show maintenance downtime by reason', '/corr/1/day/2026-09-14/shift/2?measure=downtime&kind=maintenance'),
                          ('Which equipment caused the most downtime?', '/corr/1/day/2026-09-14/shift/2?measure=downtime&by=place'),
                          ('Why was downtime so high?', '/corr/1/day/2026-09-14/shift/2?measure=downtime'),   # an investigation: the shift
                          ('Show downtime by reason this week', '/corr/1/day/2026-09-14?measure=review&window=week'),   # a number: every shift
                          ('How much downtime last week?', '/corr/1/week/2026-09-07?measure=review'),
                          ('Why was this shift slow?', '/corr/1/day/2026-09-14/shift/2?measure=overview')):
        assert address(question) == url, question
    # issue #166 (rows 5, 100, 142): "the previous shift" is not the selected one, and the records name no shift by its turn or its hours,
    # so it is refused by name on every route, never answered as shift 2 (the review of #111 had pinned shift 2 here)
    with pytest.raises(ValueError, match="'previous shift' names a shift the router does not read"):
        address('Show downtime by reason for the previous shift')
    assert address('Show downtime by reason', period='week') == '/corr/1/week/2026-09-14?measure=review'
    assert address('What were the downtime reasons yesterday?', period='week') == '/corr/1/day/2026-09-11?measure=review'   # yesterday is Day
    # "all shifts" names no one shift: every shift's ranking of the reasons, the semantic one since PR #186 ("top ... reasons")
    assert address('What were the top downtime reasons for all shifts?') == '/corr/1/day/2026-09-14?measure=semantic&m=downtime_minutes&by=reason&rank=most&top=5'
    assert redirect_for('/corr/1/day/2026-09-14/shift/2?measure=downtime', store) is None
    # the analyst is told which scope the default chose, and why
    scoped = question_scope('Show downtime by reason', Context('2026-09-14', 2), days)
    assert (scoped.production_day, scoped.scope, scoped.period) == ('2026-09-14', 'day', 'day')
    assert "the owner's default applies: all shifts on the selected day, 2026-09-14" in read_scope_text(scoped)
    assert "the owner's default applies: all shifts, 2026-09-11" in read_scope_text(question_scope('How much downtime yesterday?', Context('2026-09-14', 2), days))


# ------------------------------------------------------------------ the two lenses

@pytest.mark.parametrize('lens', cost_model.LENSES)
def test_every_lever_is_marked_controllable_or_schedule_driven(store, lens):
    data = cost_model.opportunities(store, {'period': 'month', 'anchor': DAY}, None, cost_model.effective(), lens)
    marks = {r['lever']: r['control'] for r in data['rows'] if 'control' in r}   # a row at standard or with no band is shown apart
    # the ownership lens prices every waste line, planning / admin too, which is bookkeeping, not production waste
    allowed = {'controllable', 'schedule-driven'} | ({'unattributed', 'not production waste'} if lens == 'ownership' else {'external'})
    assert set(marks.values()) <= allowed and all(r['control_note'] for r in data['rows'] if 'control' in r)
    if lens == 'ownership':
        assert marks['Planning / admin (not production waste) (all recorded)'] == 'not production waste'
    trim = next(r for r in data['rows'] if r['lever'].startswith('Side trim') and not r.get('apart'))
    assert trim['control'] == 'schedule-driven'
    if lens != 'ownership':
        assert marks['Downtime: Planned maintenance (scheduled)'] == 'schedule-driven'
        assert marks['Downtime: Power outage (external)'] == 'external'   # September's outage (the owner, PR #111)
        # issue #164: the six levers, each its gap to its band; every one but side trim is the crew's
        levers = {r['lever']: r['control'] for r in data['rows'] if not r.get('apart')}
        assert len(levers) == 6 and {k for k, v in levers.items() if v != 'controllable'} == {'Side trim over the 3% target'}
        assert all(r['apart'] in cost_model.APART and r['rank'] is None for r in data['rows'] if r.get('apart'))
        assert data['controllable_levers'] == sum(v == 'controllable' for v in levers.values()) == 5


def test_the_supervisor_lens_ranks_the_controllable_losses_and_the_ownership_lens_starts_with_trim(store):
    """One ledger read three ways (issues #101, #164): the levers and the supervisor lens are the same rows and figures; the
    supervisor ranks the controllable levers by dollars; the ownership lens leads with all of side trim, split at its band,
    above standard the trim lever's own figure."""
    window, rates = {'period': 'month', 'anchor': DAY}, cost_model.effective()
    every = cost_model.opportunities(store, window, None, rates)
    supervisor = cost_model.opportunities(store, window, None, rates, 'supervisor')
    ownership = cost_model.opportunities(store, window, None, rates, 'ownership')
    assert sorted(r['lever'] for r in every['rows']) == sorted(r['lever'] for r in supervisor['rows'])   # one set of numbers
    assert {r['lever']: (r['usd'], r['usd_per_year']) for r in every['rows']} == {r['lever']: (r['usd'], r['usd_per_year']) for r in supervisor['rows']}
    ranked = [r for r in supervisor['rows'] if r['rank'] is not None]
    assert all(r['control'] == 'controllable' for r in ranked) and supervisor['rows'][:len(ranked)] == ranked
    assert [r['usd'] for r in ranked] == sorted((r['usd'] for r in ranked), reverse=True)
    assert supervisor['controllable_usd_per_year'] == pytest.approx(sum(r['usd_per_year'] for r in ranked), abs=1)
    first = ownership['rows'][0]
    assert first['lever'] == cost_model.TOTAL_TRIM and first['rank'] == 1 and first['band'] == targets.band('trim', first['pct_of_gross'])
    waste = store.get_waste_breakdown(window)
    trim = next(r for r in waste['rows'] if r['category'] == 'trim')
    assert first['quantity'] == trim['sqft'] and first['usd'] == cost_model.price('trim', trim['sqft'], rates, waste['gross_sqft'], 3 * 480 * 22)['usd']
    lever = {r['key']: r for r in every['rows'] if not r.get('apart')}
    at = {r['key']: r for r in every['rows'] if r.get('apart') == 'at-standard'}
    assert first['above_standard_usd'] == lever['trim']['usd'] and first['at_standard_usd'] == at['trim']['usd']   # one window, one figure
    shear = next(r for r in ownership['rows'] if r['lever'].startswith('Shear'))
    assert shear['above_standard_usd'] == lever['shear']['usd'] and shear['at_standard_usd'] == at['shear']['usd']
    assert ownership['dry_end_above_standard_usd'] == lever['dry_end']['usd'] and ownership['dry_end_at_standard_usd'] == at['dry_end']['usd']


@pytest.mark.parametrize('question, scope, lens, window', [
    ('What does trim cost?', 'shift', 'ownership', 'day'), ("What's trim costing us this month?", 'day', 'ownership', 'month'),
    ("Where's my biggest opportunity?", 'shift', 'supervisor', 'day'), ('What is our biggest opportunity this week?', 'day', 'supervisor', 'week'),
    ('What went wrong this week?', 'day', 'supervisor', 'week'), ('Where is the money this month?', 'day', None, 'month')])
def test_the_question_picks_the_lens(store, question, scope, lens, window):
    context = Context(DAY, 2, scope=scope)
    request = parse_request(question, context)
    [step] = request['plan']
    assert step['tool'] == 'get_opportunities' and step['arguments'].get('lens') == lens and step['arguments']['window']['period'] == window
    url = canonical_url(request, context)
    assert (f'lens={lens}' in url) == bool(lens) and resolve_url(url, store)['request']['plan'] == request['plan']


def test_neighbouring_money_questions_keep_their_answers(store):
    context = Context(DAY, 2, scope='shift')
    assert parse_request('What did waste cost this shift?', context)['intent'] == 'dollars'
    assert parse_request('Where is the speed opportunity this month?', context)['intent'] == 'period_speed_opportunity'
    assert parse_request('What does warp cost?', context)['intent'] == 'quality'
    with pytest.raises(ValueError, match='lens is supervisor'):
        resolve_url('/corr/1/day/2026-09-14?measure=money&lens=owner', store)
    with pytest.raises(ValueError, match='lens= does not apply'):
        resolve_url('/corr/1/day/2026-09-14?measure=waste&lens=ownership', store)


def test_recurrence_counts_a_reason_that_crossed_its_band_on_its_own(store):
    """Every shift of the trailing year on which the reason alone was over its band counts (12 of a 480-minute shift's
    minutes for operator and maintenance alike). On issue #100's records 2026-09-07's missed splices led shift 1's operator
    flag and 2026-09-28's order changes shift 1's, each over the band on its own once more in the year; the knife / slitter
    jams that led 2026-09-07 shift 2's maintenance flag never crossed it alone. The value goldens value-review-day-0907 and
    value-review-day-0928 pin the first two a second way."""
    for day, kind, reason, least in (('2026-09-07', 'Operator', 'Missed splice', 1), ('2026-09-28', 'Operator', 'Order change', 1),
                                     ('2026-09-07', 'Maintenance', 'Knife / slitter jam', 0)):
        flags, _ = store.downtime_flags(day, day)
        flag = next(f for f in flags if f['reason'] == reason and f['kind'] == kind)
        over = store._fetch("SELECT production_date, shift, sum(seconds) / 60 AS minutes FROM stops WHERE kind = ? AND reason = ? "
                            "AND production_date BETWEEN ? AND ? GROUP BY ALL HAVING sum(seconds) / 60 > 12",
                            [kind, reason, flag['recurrence_since'], day])
        assert flag['times_over_band'] == len(over) >= least, (day, reason)


def test_a_lens_declines_a_day_whose_own_view_excludes_a_record_in_its_scope(store):
    """The data-quality demo's bad trim record exists on the day's view only; the lenses read the store, so on that day
    they decline for the shift that holds it (shift 2) and answer for the others (Codex on PR #111)."""
    for shift, status in ((2, 'unavailable'), (1, 'complete')):
        analysis = store.day_analysis(DAY, corrupt=True)
        try:
            result = Agent(analysis, store=store).ask('What does trim cost?', Context(DAY, shift, scope='shift'))
        finally:
            analysis.close()
        assert result['status'] == status, shift
    assert any('holds an excluded record on shift 2' in s for s in ask(store, 'What does trim cost?', shift=2)['sections']) is False


# ------------------------------------------------------------------ the owner's decisions on PR #111 (2026-11-12)

def test_a_power_outage_is_external_downtime_not_maintenance(store):
    """The records log a power outage as a maintenance stop; the owner counts it as External, outside the plant and not
    controllable (targets.json). It is in the downtime, never in the maintenance figure, a band or a flag."""
    definition = json.loads((ROOT / 'src' / 'investigator' / 'targets.json').read_text())['external']
    assert definition['reasons'] == ['Power outage'] and definition['kind'] == 'External' and definition['source'] == 'owner, 2026-11-12'
    assert targets.stop_kind('Maintenance', 'Power outage') == 'External' and targets.stop_kind('Maintenance', 'Stacker') == 'Maintenance'
    kinds = store._fetch("SELECT kind, count(*) AS n FROM stops WHERE reason = 'Power outage' GROUP BY kind", [])
    assert kinds == [{'kind': 'External', 'n': 21}]   # one a month on issue #100's records (21 months), every one External in the tables
    assert store.content_hash.startswith('c9754a00c4e2')   # the records themselves are unchanged
    # third shift on 2025-02-14: a 10-minute outage beside 6.69 maintenance minutes, 3.48% and flagged were it maintenance
    analysis = store.day_analysis('2025-02-14')
    try:
        kpis = analysis.get_shift_kpis(3)['rows'][0]
        breakdown = analysis.get_downtime_breakdown(3)
        maintenance = analysis.get_downtime_breakdown(3, kind='Maintenance')
        external = analysis.get_downtime_breakdown(3, kind='External')
    finally:
        analysis.close()
    assert kpis['maintenance_pct'] == pytest.approx(6.69 / 480 * 100, abs=0.01) and kpis['maintenance_band'] == 'on target'
    assert kpis['downtime_pct'] - kpis['op_maint_pct'] - kpis['pm_pct'] == pytest.approx(10 / 480 * 100, abs=1e-6)   # still downtime
    assert not maintenance['flags'] and 'Power outage' not in {r['category'] for r in maintenance['rows']}
    assert [(r['category'], r['down_minutes']) for r in external['rows']] == [('Power outage', 10.0)]
    outage = next(r for r in breakdown['rows'] if r['category'] == 'Power outage')
    assert outage['external'] and not outage['scheduled'] and breakdown['rows'][-1]['category'] == 'Power outage'   # unplanned reasons first
    kpi = store._fetch("SELECT maintenance_seconds FROM shift_kpis WHERE production_date = '2025-02-14' AND shift = 3 AND NOT corrupt", [])[0]
    assert kpi['maintenance_seconds'] / 60 == pytest.approx(6.69, abs=0.01)
    flags, _ = store.downtime_flags(store.first_day, store.last_day)
    assert flags and not any(f['reason'] == 'Power outage' for f in flags)   # no flag in the year is led by an outage
    review = store.get_downtime_review({'period': 'day', 'anchor': '2025-02-14'})
    assert review['external_minutes'] == 10.0 and 'external_band' not in review and not any(f['shift'] == 3 for f in review['flags'])


def test_planned_maintenance_and_an_outage_are_their_own_speed_buckets_and_never_priced(store):
    """The owner on PR #111: planned maintenance is schedule-driven everywhere, the speed variance's stops included, and a
    power outage is external; breakdowns and faults stay controllable. September holds both."""
    data = cost_model.attach('get_speed_variance', store.get_speed_variance({'period': 'month', 'anchor': DAY}), cost_model.effective())
    rows = {r['bucket']: r for r in data['rows']}
    assert rows['planned']['control'] == 'schedule-driven' and rows['external']['control'] == 'external'
    assert rows['stops']['control'] == 'controllable'
    items = lambda key: {d['item'] for d in data['details'] if d['bucket'] == key}
    assert items('planned') == {'Planned maintenance'} and items('external') == {'Power outage'}
    assert not items('stops') & {'Planned maintenance', 'Power outage'}
    assert rows['planned']['usd'] is None and rows['external']['usd'] is None
    priced = [r['usd'] for r in data['rows'] if r['control'] == 'controllable' and r['usd'] is not None]
    assert data['controllable_usd'] == round(sum(priced), 2)


def test_the_ownership_lens_shows_the_dry_end_waste_as_one_tag_scrap_subtotal_with_each_kind_beneath(store):
    """The owner on PR #111: bond, warp and misalignment are dry-end waste, the tag scrap. A subtotal line, ranked by its
    dollars among the other levers, with each kind kept as its own line beneath it (the detail is what supervisors go
    after). Moisture and other (cracking, handling, paper, print) are the taxonomy's other dry-end families (issue #100) and
    sit under it too."""
    window, rates = {'period': 'month', 'anchor': DAY}, cost_model.effective()
    data = cost_model.opportunities(store, window, None, rates, 'ownership')
    rows = data['rows']
    dry = [r for r in rows if r.get('group') == 'dry_end']
    first = rows.index(dry[0])
    assert [r['lever'] for r in dry] == ['Dry-end: bond (all recorded)', 'Dry-end: warp (all recorded)',
                                         'Dry-end: misalignment (all recorded)', 'Dry-end: moisture (all recorded)',
                                         'Dry-end: other (cracking, handling, paper, print) (all recorded)']
    assert rows[first:first + len(dry)] == dry and all(r['rank'] is None for r in dry)
    assert data['dry_end_usd_per_year'] == round(sum(r['usd_per_year'] for r in dry)) and data['dry_end_kinds'] == 5
    assert data['dry_end_above_standard_usd'] + data['dry_end_at_standard_usd'] == pytest.approx(data['dry_end_usd'], abs=0.005)   # split at its band
    assert data['dry_end_usd'] == pytest.approx(sum(r['usd'] for r in dry), abs=0.005)
    waste = next(r for r in store.get_waste_breakdown(window)['rows'] if r['category'] == 'dry_end')
    assert data['dry_end_pct_of_yield'] == waste['pct_of_yield'] and data['dry_end_band'] == targets.band('dry_end', waste['pct_of_yield'])
    # ranked by this window's dollars among the other lines (issue #164): September's tag scrap outranks shear, the unexplained
    # remainder, the changeover rejects, the stacker and cutoff-knife boards and planning / admin (each its own line, priced
    # once: owner ruling (d) on PR #123 and the coordinator's re-review)
    others = [r for r in rows[1:] if not r.get('group')]
    groups = sorted([(data['dry_end_usd'], 'dry_end')] + [(r['usd'], r['lever']) for r in others], reverse=True)
    assert data['dry_end_rank'] == 2 + [g for _, g in groups].index('dry_end') == 2
    assert [r['rank'] for r in others] == [2 + [g for _, g in groups].index(r['lever']) for r in others] == [3, 4, 5, 6, 7, 8]
    assert data['total_usd_per_year'] == round(sum(r['usd_per_year'] for r in rows))   # the subtotal adds nothing to the total
    sections = Agent(store.day_analysis(DAY)).ask("What's trim costing us this month?", Context(DAY, 2, scope='day'))['sections']
    at = next(i for i, s in enumerate(sections) if s.startswith('- 2. Dry-end waste (tag scrap), the 5 kinds below: '))
    assert [s.split(' (all recorded)')[0] for s in sections[at + 1:at + 6]] == ['- ' + r['lever'].split(' (all recorded)')[0] for r in dry]
    assert sections[at + 6].startswith('- 3. Shear chops')


def test_each_reject_family_names_its_own_cause_from_the_taxonomy(store):
    """The coordinator's re-review of PR #123, item 4: every dry-end family was filed "controllable, temperatures", the
    slitter and knife, the board surface, handling, paper and print included. Each family's label is its categories'
    drivers in reject_reasons.json, a partly controllable category saying so; planning / admin is not production waste."""
    taxonomy = {c['key']: c for c in R.categories().values()}
    assert cost_model.CONTROL['bond'] == cost_model.CONTROL['warp'] == ('controllable', 'temperature')
    assert cost_model.CONTROL['misalignment'] == ('controllable', taxonomy['misalignment']['driver']) == ('controllable', 'slitter, scorer and knife')
    assert cost_model.CONTROL['moisture'] == ('controllable', 'steam and temperature along the machine')
    assert cost_model.CONTROL['other'] == ('controllable', 'board surface; handling after the knife; paper as received, partly controllable '
                                                           '(receiving and roll prep); pre-print')
    assert [taxonomy[k]['driver'] for k in ('cracking', 'handling', 'paper', 'print')] == \
        ['board surface', 'handling after the knife', 'paper as received', 'pre-print']   # the taxonomy's order, the family label's
    assert cost_model.CONTROL['changeover'] == ('controllable', 'sequencing') and cost_model.CONTROL['admin'] == ('not production waste', 'planning and bookkeeping')
    rows = cost_model.opportunities(store, {'period': 'month', 'anchor': DAY}, None, cost_model.effective(), 'ownership')['rows']
    dry = {r['lever']: r['control_note'] for r in rows if r['lever'].startswith('Dry-end: ')}
    assert len(dry) == 5 and len(set(dry.values())) == 4 and 'temperatures' not in ' '.join(dry.values())
    # issue #164: dry end is one lever, its gap to its band; it names each family with its own cause, never "temperatures"
    for lens in ('all', 'supervisor'):
        rows = cost_model.opportunities(store, {'period': 'month', 'anchor': DAY}, None, cost_model.effective(), lens)['rows']
        note = next(r['control_note'] for r in rows if r.get('key') == 'dry_end' and not r.get('apart'))
        assert note == '; '.join(f'{k}: {cost_model.CONTROL[k][1]}' for k in cost_model.DRY_END_KINDS) and 'temperatures' not in note, lens


@pytest.mark.parametrize('window, shift', [({'period': 'month', 'anchor': DAY}, None), ({'period': 'week', 'anchor': DAY}, 2),
                                           ({'period': 'day', 'anchor': DAY}, None), ({'period': 'month', 'anchor': '2026-08-14'}, 3),
                                           ({'period': 'day', 'anchor': '2025-01-29'}, 2)])   # no planning / admin that shift
def test_the_ownership_lens_total_is_the_waste_breakdowns_total_each_line_priced_once(store, window, shift):
    """The coordinator's re-review of PR #123 (owner ruling (d): each loss priced exactly once). The ownership lens priced the
    cutoff-knife and stacker boards and planning / admin zero times; every line of the waste breakdown is a lever now, priced
    as the breakdown prices it, so the lens's total is the breakdown's: every line it lists but the dry-end total (its five
    families are lines already) and the bale (the scale reading), the unexplained remainder when the bale is over the lines.
    The value goldens value-ownership-total-is-the-waste-breakdown-* hold the same identity by hand."""
    rates = cost_model.effective()
    lens = cost_model.opportunities(store, window, shift, rates, 'ownership')
    waste = cost_model.attach('get_waste_breakdown', store.get_waste_breakdown(window, shift), rates)
    lines = [r for r in waste['rows'] if r['category'] not in ('dry_end', 'bale') and r['sqft'] > 0]
    held = [r for r in lens['rows'] if r['quantity'] > 0]
    assert {r['quantity'] for r in held} == {r['sqft'] for r in lines} and len(held) == len(lines)
    # a line the window holds none of but its period to date does shows at $0 beside its yearly figure (the round on
    # 2510d38 of PR #168): the breakdown lists it at 0 sq ft and $0, so the lens still prices each line once
    zero = {r['category']: r for r in waste['rows'] if r['category'] not in ('dry_end', 'bale') and r['sqft'] == 0}
    for r in lens['rows']:
        if r['quantity'] == 0:
            assert r['key'] in zero and zero[r['key']]['usd'] == 0 and r['usd'] == 0 and r['usd_per_year'] > 0, r
    assert len(lens['rows']) - len(held) == (1 if window['anchor'] == '2025-01-29' else 0)
    assert {r['usd'] for r in held} == {r['usd'] for r in lines}, 'each line priced the same way, once'
    assert lens['total_usd'] == pytest.approx(sum(r['usd'] for r in lines), abs=0.01)
    # a yearly figure is each line's period to date at this period's rate (issue #164), never the window's own: its printed
    # whole dollars there, its cells' added up (the coordinator's review of 82c0994 on PR #168, item 2)
    assert lens['total_usd_per_year'] == sum(r['usd_per_year'] for r in lens['rows'])
    ptd = cost_model.whole_dollars(lens['ptd_terms']['whole'], rates)
    for r in lens['rows']:   # each shift's own at its own days, the shifts' added up (the review of 2510d38 on PR #168, item 1)
        terms = r['year_terms']
        days = dict(terms['shift_days'])
        assert terms['of'] == ['lines', r['key']] and r['usd_per_year'] == sum(cost_model.annual(e['lines'][r['key']], days[e['shift']])
                                                                               for e in ptd['shifts'])
    assert lens['above_standard_usd'] + lens['at_standard_usd'] + lens['no_band_usd'] == pytest.approx(lens['total_usd'], abs=0.005)
    for key in ('cutoff_waste', 'stacker_waste', 'admin', 'changeover'):
        line = next(r for r in waste['rows'] if r['category'] == key)
        assert sum(r['quantity'] == line['sqft'] and r['lever'].startswith(line['label']) for r in lens['rows']) == 1, key


def test_the_supervisor_lens_lists_a_power_outage_apart_as_external(store):
    data = cost_model.opportunities(store, {'period': 'month', 'anchor': DAY}, None, cost_model.effective(), 'supervisor')
    groups = [r['apart'] or ('schedule-driven' if r['control'] == 'schedule-driven' else 'ranked') if r.get('rank') is None else 'ranked' for r in data['rows']]
    assert groups == sorted(groups, key=['ranked', 'at-standard', 'schedule-driven', 'external', 'no-band'].index)   # cost_model.APART
    outage = next(r for r in data['rows'] if r['lever'] == 'Downtime: Power outage (external)')
    assert outage['rank'] is None and outage['apart'] == 'external' and outage['control'] == 'external' 
    sections = Agent(store.day_analysis(DAY)).ask("Where's my biggest opportunity this month?", Context(DAY, 2, scope='day'))['sections']
    at = sections.index('External, not controllable')
    assert sections.index('Schedule-driven, shown apart') < at and sections[at + 1].startswith('- Downtime: Power outage (external): **$')


def test_the_card_reads_a_tile_without_its_band_against_the_owners_numbers():
    config = targets.client_config()
    assert config['dry_end'] == {'home_run': 0.75, 'target': 1.0, 'flag': 1.25, 'unit': '% of yield', 'owner': 'owner to set'}
    assert config['maintenance']['flag'] == config['operator']['flag'] == 2.5


def test_side_trim_is_ranked_on_the_money_cards_and_marked_as_the_supervisor_lens_marks_it(store, monkeypatch):
    """Issue #135 (the owner, 2026-11-12), on the ledger (issue #164): on the shift's and the day's money cards side trim is
    its lever over the target, ranked and in the total, with the control the supervisor lens gives it, both read from
    targets.json's trim band lever; its cost inside the band is shown apart, at standard."""
    rates = cost_model.effective()
    analysis = store.day_analysis(DAY)
    try:
        shift, day = cost_model.shift_dollars(analysis, 2, rates), cost_model.day_dollars(analysis, rates)
    finally:
        analysis.close()
    lens = cost_model.opportunities(store, {'period': 'day', 'anchor': DAY}, 2, rates, 'supervisor')
    lever = next(r for r in lens['rows'] if r['key'] == 'trim' and not r.get('apart'))
    assert lever['control'] == targets.BANDS['trim']['lever'] == 'schedule-driven' and lever['rank'] is None
    for data in (shift, day):
        trim = [r for r in data['rows'] if r['key'] == 'trim' and not r['apart']]
        assert len(trim) == 1 and (trim[0]['control'], trim[0]['control_note']) == (lever['control'], lever['control_note'])
        assert isinstance(trim[0]['rank'], int)   # ranked among the levers, not apart
        assert data['total_usd'] == round(sum(r['usd'] for r in data['rows'] if not r['apart']), 2) and trim[0]['usd'] > 0
        # side trim is the one lever a band calls other than controllable
        assert [r['lever'] for r in data['rows'] if not r['apart'] and r['control'] != 'controllable'] == ['Side trim over the 3% target']
        assert any(r['key'] == 'trim' and r['apart'] == 'at-standard' for r in data['rows'])
    # the tag follows the band's lever, never text of its own: a controllable trim band ranks trim untagged
    monkeypatch.setitem(cost_model.CONTROL, 'trim', ('controllable', 'the order mix and its web widths'))
    store.__dict__.pop('_ledger_cells', None)
    sections = ask(store, 'Where did the money go this shift?')['sections']
    line = next(s for s in sections if '. Side trim over the 3% target: **$' in s)
    assert ' · schedule-driven' not in line and ' · controllable' not in line
    monkeypatch.undo()
    line = next(s for s in ask(store, 'Where did the money go this shift?')['sections'] if '. Side trim over the 3% target: **$' in s)
    assert re.match(r'^- \d+\. Side trim over the 3% target: \*\*\$[\d,]+\*\* · \d of 1 shift over the 3% target, side trim [\d.]+% of '
                    r'gross · schedule-driven · owner role: owner to set · look at: .+ \(query 1 · row \d+\)$', line), line
