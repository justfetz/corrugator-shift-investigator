"""The top N downtime family (issue #172, PR 1 of 2, part 4): the owner's top-N questions, phrasings x filters x windows x N x the page's
scope, each checked against a hand-written SQL query over `stops` (and `shifts` for a crew), independent of the router, the parser,
the planner and the compiler. A pass means the ranked rows equal the oracle's: the same reasons in the same order, minutes to 0.1 and
the same stop counts, the reasons a ranking sets apart (planned maintenance, a power outage) shown beside the N it ranks.

Two paths. Offline: every question through the router as the app asks it; a question it answers as the ranking must be the oracle's,
and the coverage (answered as the ranking, refused, answered as another card) is printed, never a gate. Over the planner: every
question read by `ReadBack.check` from a reply a scripted test double writes, the query a reader of that question would write. The
double is not a model and its replies are not recordings: it tests the planner's checks, its placing of the window and the shift, the
no-window default and the address, whose answer is computed offline. Target: every planner reading passes.

The owner's calls stand (#185, 2026-11-15): top reasons rank by downtime minutes with the share beside them, and N is 5 when unsaid.
"""
from collections import Counter
import json
import re

import pytest

from investigator import readback, semantic
from investigator.agent import Agent, Context, route
from investigator.record_store import default_store
from investigator.urls import resolve_url

DAY = '2026-09-14'   # the golden page's day, a Monday
# the window words a question says: (the relative window a reader writes, the dates the oracle reads offline, over the planner)
WINDOWS = {
    '': (None, (DAY, DAY), ('2026-09-07', '2026-09-11')),   # none: the selected day offline; the owner's default over the planner
    'this week': ('this_week', ('2026-09-14', '2026-09-18'), ('2026-09-14', '2026-09-18')),
    'last week': ('last_week', ('2026-09-07', '2026-09-11'), ('2026-09-07', '2026-09-11')),
    'this month': ('this_month', ('2026-09-01', '2026-09-30'), ('2026-09-01', '2026-09-30')),
    'YTD': ('ytd', ('2026-01-01', DAY), ('2026-01-01', DAY)),
}
# the filter words: (the words, the query's filters, the shift named)
FILTERS = {
    'maintenance': ('maintenance ', {'kind': 'Maintenance'}, None),
    'operator': ('operator ', {'kind': 'Operator'}, None),
    'every kind': ('', {}, None),
    'a place': ('stacker ', {'place': 'Stacker'}, None),
    'a crew': ('crew B ', {'crew': 'Crew B'}, None),
    'a shift': ('', {}, 1),
}
NS = (3, 5, 10, None)
PHRASINGS = (('top {n}{words}downtime reasons {window}', True),
             ('what were my top {n}{words}reasons {window}?', True),
             ('biggest {words}downtime problems {window}', False))
APART = ('Planned maintenance', 'Power outage')   # set apart from a ranking of stops, shown beside the N it ranks


@pytest.fixture(scope='module')
def store():
    return default_store()


def oracle(store, dates, filters, shift, n):
    """The hand-written query: each stop reason's minutes and stops over the dates, largest first, ties by name; the first n reasons
    that rank, with the reasons set apart that come before the n-th."""
    where, params = ['s.production_date BETWEEN ? AND ?'], list(dates)
    for column in ('kind', 'place'):
        if column in filters:
            where.append(f's.{column} = ?')
            params.append(filters[column])
    if 'crew' in filters:
        where.append('sh.crew = ?')
        params.append(filters['crew'])
    if shift:
        where.append('s.shift = ?')
        params.append(shift)
    sql = ("SELECT s.reason, sum(s.seconds) / 60.0 AS minutes, count(*) AS stops FROM stops s "
           "LEFT JOIN shifts sh ON sh.production_date = s.production_date AND sh.shift = s.shift "
           f"WHERE {' AND '.join(where)} GROUP BY s.reason ORDER BY sum(s.seconds) DESC, s.reason")
    out, ranked = [], 0
    for r in store._fetch(sql, params, 100):
        if ranked == n:
            break
        out.append((r['reason'], r['minutes'], r['stops']))
        ranked += r['reason'] not in APART
    return out


def family():
    """[(question, filters key, window words, N, the shift named)]."""
    out = []
    for phrasing, says_n in PHRASINGS:
        for key, (words, _, shift) in FILTERS.items():
            for window in WINDOWS:
                for n in (NS if says_n else (None,)):
                    text = phrasing.format(n=f'{n} ' if n else '', words=words, window=window).replace('?', '')
                    text = text.strip() + (' on shift 1' if shift else '') + ('?' if '?' in phrasing else '')
                    out.append((re.sub(r'\s+', ' ', text).strip(), key, window, n or 5, shift))
    return out


def rows_of(store, url):
    resolved = resolve_url(url, store)
    resolved['context'].history = resolved['history']
    analysis = store.day_analysis(resolved['day'], corrupt=resolved['corrupt'])
    try:
        result = Agent(analysis).ask(resolved['text'], resolved['context'], request=resolved['request'])
    finally:
        analysis.close()
    data = next(s['data'] for s in result['trace'] if s['ok'] and s['tool'] == semantic.TOOL)
    return result, data, [(r['reason'], r['value'], r['source_count']) for r in data['rows']]


def same_rows(got, want):
    return len(got) == len(want) and all(a[0] == b[0] and a[2] == b[2] and abs(a[1] - b[1]) < 0.05 for a, b in zip(got, want))


def test_the_family_spans_every_filter_window_and_n():
    questions = family()
    assert len(questions) == len(set(q for q, *_ in questions)) >= 250
    assert {k for _, k, *_ in questions} == set(FILTERS) and {w for _, _, w, *_ in questions} == set(WINDOWS)
    assert {n for *_, n, _ in questions} == {3, 5, 10}, 'N said as 3, 5 and 10, and unsaid (5)'


@pytest.mark.parametrize('scope', ['day', 'shift'])
def test_offline_every_ranking_answered_is_the_hand_written_query(store, scope, capsys):
    """With the page on All and on shift 2. A question the offline path answers as the semantic ranking of downtime minutes by
    reason, read as the question asks, must list the oracle's rows: none may be wrong. The rest is coverage, printed."""
    counts, wrong, refused, others = Counter(), [], [], []
    for question, key, window, n, shift in family():
        _, filters, _ = FILTERS[key]
        try:
            request, asked = route(question, Context(DAY, 2, scope=scope, period='day'), store.production_days, store)
        except ValueError:
            counts['refused: the planner reads it'] += 1
            refused.append(question)
            continue
        args = (request.get('plan') or [{}])[0].get('arguments') or {}
        if request.get('intent') != 'semantic' or args.get('measure') != 'downtime_minutes' or args.get('group_by') != ['reason']:
            counts['answered as another card'] += 1
            others.append(question)
            continue
        from investigator.urls import canonical_url
        _, data, got = rows_of(store, canonical_url(request, asked, machine_id=store.machine_id))
        dates = WINDOWS[window][1]   # the dates the question names, never the answer's own: a misread window is wrong
        if args['filters'] != filters or args['shift'] != shift or args['limit'] != n \
                or (data['window']['start'], data['window']['end']) != dates or not same_rows(got, oracle(store, dates, filters, shift, n)):
            wrong.append(question)   # the ranking answered, read otherwise or with other rows: a confident wrong answer
        counts['ranked as asked, the oracle\'s rows'] += 1
    with capsys.disabled():
        print(f'\ntop N family offline, page scope {scope}: ' + ', '.join(f'{k} {v}' for k, v in sorted(counts.items())))
        print('  refused: ' + '; '.join(refused) + '\n  another card: ' + '; '.join(others))
    assert not wrong, wrong[:5]
    assert sum(counts.values()) == len(family())


def test_over_the_planner_every_reading_is_the_hand_written_query(store):
    """Every question read by the planner from the query a reader of it would write (a scripted test double's reply): checked,
    placed, given an address, answered offline there, and equal to the oracle over the window it names, or the previous week, all
    shifts and each shift beside the total when it names none. Every one passes. The page is on shift 2; with the page on All the
    reading's address is the same, since a question that names no shift reads all shifts."""
    planner = readback.ReadBack(store, client=None, model_name='test-double')
    page, every = Context(DAY, 2, scope='shift', period='day'), Context(DAY, 2, scope='day', period='day')
    for question, key, window, n, shift in family():
        _, filters, _ = FILTERS[key]
        relative, _, dates = WINDOWS[window]
        reply = {'query': {'measure': 'downtime_minutes', 'group_by': ['reason'], 'filters': filters, 'window': relative,
                           'order': 'value', 'limit': n, 'shift': shift}}
        reading = planner.check(json.dumps(reply), question, page)
        assert reading['kind'] == 'query', question
        assert planner.check(json.dumps(reply), question, every)['url'] == reading['url'], question
        result, data, got = rows_of(store, reading['url'])
        assert (data['window']['start'], data['window']['end']) == dates, (question, data['window'])
        assert data['shift'] == shift and same_rows(got, oracle(store, dates, filters, shift, n)), (question, reading['url'])
        assert result['sections'][0].startswith('Read as: '), question
        if not window and not shift:
            assert reading['defaults'] == ['window'] and 'each=shift' in reading['url'] and 'default=window' in reading['url'], question
            assert sum(r['value'] for r in data['by_shift']) == pytest.approx(data['value'], abs=1e-9), question
        else:
            assert reading['defaults'] == ([] if window else ['window']) and 'each=shift' not in reading['url'], (question, reading['url'])
