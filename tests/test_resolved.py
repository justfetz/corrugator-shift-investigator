"""The Looking at rail's resolved window (issue #87): the client module web/resolved.js says which week, month or 4-4-5
period the anchor day means, with arithmetic on /api/config and no request. The rule stays once, in periods.py: this file
runs the client module under node with the /api/config the server sends and holds it to periods.resolve on random
anchors, for every period, and to the windows periods.window steps through."""
import http.client
import json
import random
import shutil
import subprocess
from datetime import date, timedelta
from pathlib import Path
from threading import Thread

import pytest

from investigator import periods
from investigator.record_store import FISCAL_START, FISCAL_WEEKS, default_store, fiscal_period
from investigator.server import make_server

ROOT = Path(__file__).resolve().parent.parent
NODE = shutil.which('node')
MODULE = ROOT / 'src' / 'investigator' / 'web' / 'resolved.js'
FIXTURE = ROOT / 'tests' / 'ui_fixtures' / 'config_calendar.json'
PERIODS = ('day', 'week', 'month', 'accounting')
needs_node = pytest.mark.skipif(NODE is None, reason='node is not installed')
# Runs web/resolved.js on a list of calls, one JSON result per call: [name, ...arguments] with the calendar first.
RUNNER = """
const Resolved=require(process.argv[1]); let input='';
process.stdin.on('data',c=>input+=c).on('end',()=>{
 const {config,calls}=JSON.parse(input), cal=Resolved.calendar(config);
 process.stdout.write(JSON.stringify(calls.map(([name,...args])=>Resolved[name](cal,...args))));
});"""


@pytest.fixture(scope='module')
def config():
    """The /api/config the server sends, over HTTP."""
    server = make_server(0)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        client = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=10)
        client.request('GET', '/api/config')
        response = client.getresponse()
        assert response.status == 200
        yield json.loads(response.read())
    finally:
        server.shutdown()
        thread.join()
        server.server_close()
        server.app.close()


def client(config, calls):
    run = subprocess.run([NODE, '-e', RUNNER, str(MODULE)], input=json.dumps({'config': config, 'calls': calls}),
                         capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)


def anchors(days, n=20, seed=87):
    """Twenty random production days of the data, plus its ends and the days either side of a 4-4-5 period's start."""
    picked = random.Random(seed).sample(days, n)
    edges = [days[0], days[1], days[-1], days[-2], '2026-08-03', '2026-07-31', '2025-08-04', '2025-08-01', '2026-08-31', '2026-09-28']
    return list(dict.fromkeys(picked + [d for d in edges if d in days]))


def test_the_config_carries_the_calendar_the_period_rule_reads(config):
    """What the client needs and nothing it would have to invent: the 4-4-5 year's first Monday and its quarters, the
    production weekdays and the shifts a day holds, beside the data's days. No web script names a date of its own."""
    assert config['calendar'] == periods.client_calendar()
    assert config['calendar']['fiscal_start'] == FISCAL_START.isoformat() and tuple(config['calendar']['fiscal_weeks']) == FISCAL_WEEKS
    assert config['days'] == default_store().production_days and config['first_day'] == config['days'][0]
    assert {date.fromisoformat(d).weekday() for d in config['days']} <= set(periods.PRODUCTION_WEEKDAYS)
    for name in ('resolved.js', 'app.js'):
        assert FISCAL_START.isoformat() not in (ROOT / 'src' / 'investigator' / 'web' / name).read_text(), name


def test_the_ui_fixture_is_the_config_the_server_sends(config):
    """tests/test_ui.cjs resolves with tests/ui_fixtures/config_calendar.json: the calendar and days of this /api/config."""
    saved = json.loads(FIXTURE.read_text())
    fresh = {key: config[key] for key in ('calendar', 'days', 'first_day', 'last_day')}
    assert saved == fresh, ('tests/ui_fixtures/config_calendar.json drifted from /api/config; refresh with: python3 -c "'
                            "import json;from investigator.server import Workbench;from investigator import periods;"
                            "s=Workbench().store;json.dump({'calendar':periods.client_calendar(),'days':s.production_days,"
                            "'first_day':s.first_day,'last_day':s.last_day},open('tests/ui_fixtures/config_calendar.json','w'))\"")


@needs_node
def test_client_and_server_resolve_the_same_window_on_random_anchors(config):
    """For every period: the window, the one before it, their production days in the calendar and in the data, and the
    4-4-5 period's number, weeks and fiscal year, equal to periods.resolve (periods.window's rule)."""
    days = config['days']
    picked = anchors(days)
    assert len(picked) >= 20
    calls = [['resolve', day, period] for day in picked for period in PERIODS]
    for (_, day, period), got in zip(calls, client(config, calls)):
        assert got == periods.resolve(day, period, days), (day, period)


@needs_node
def test_the_steppers_move_by_the_period(config):
    """‹ › under a window move to the first production day in the data of the window before or after, as periods.window
    names the windows; under Day to the production day before or after. None at the ends of the data."""
    days = config['days']
    first, last = date.fromisoformat(days[0]), date.fromisoformat(days[-1])
    picked = anchors(days)
    calls = [['step', day, period, direction] for day in picked for period in PERIODS for direction in (-1, 1)]
    def bounds(day, period):
        if period == 'day':
            return day, day
        start, end, _, _ = periods.window(day, period, first, last)
        return start.isoformat(), end.isoformat()
    for (_, day, period, direction), got in zip(calls, client(config, calls)):
        start, end = bounds(day, period)
        if direction > 0:
            later = [d for d in days if d > end]
            want = later[0] if later else None
        else:
            earlier = [d for d in days if d < start]
            want = None
            if earlier:
                held = bounds(earlier[-1], period)[0]
                want = next(d for d in days if d >= held)
        assert got == want, (day, period, direction)
        if got is not None and period != 'day':
            assert bounds(got, period) != (start, end) and got == min(d for d in days if bounds(d, period) == bounds(got, period))


@needs_node
def test_the_resolved_lines_of_the_issue(config):
    """Issue #87's acceptance with the day on Wednesday 26 August 2026, read from periods.window and the store: the week
    24-28 August holds five production days (fifteen shifts), August twenty-one, and P1 of the year from 3 August 2026
    is four weeks whose last production day is Friday 28 August. The week holding the data's first day (Wednesday
    1 January 2025) runs past the data: three of its five production days are in it."""
    days = config['days']
    for period, n in (('week', 5), ('month', 21), ('accounting', 20)):
        resolved = periods.resolve('2026-08-26', period, days)
        assert resolved['production_days'] == resolved['in_data'] == n
    assert fiscal_period(date(2026, 8, 26))[3:] == (1, 4)
    scope = lambda period, **kw: {'day': '2026-08-26', 'period': period, 'scope': 'day', 'shift': 2, **kw}
    calls = [['line', scope(p)] for p in PERIODS] + [['line', scope('week', scope='shift')], ['line', scope('day', scope='shift')],
             ['line', {'day': days[0], 'period': 'week', 'scope': 'day', 'shift': 1}]]
    lines = client(config, calls)
    assert [l['text'] for l in lines] == [
        'Wed 26 Aug 2026 · all three shifts',
        'Mon 24 – Fri 28 Aug 2026 · 5 production days · 15 shifts',
        'August 2026 · 21 production days',
        'P1 FY27 · 4 weeks · Mon 3 Aug – Fri 28 Aug 2026',
        'Mon 24 – Fri 28 Aug 2026 · 5 production days · shift 2 only, across the week',
        'Wed 26 Aug 2026 · shift 2 (15:00–23:00)',
        'Mon 30 Dec 2024 – Fri 3 Jan 2025 · 3 of 5 production days in the data · 9 shifts']
    assert [l['compare'] for l in lines[:4]] == [
        'compared with the previous production day, Tue 25 Aug',
        'compared with the previous week, Mon 17 – Fri 21 Aug',
        'compared with the previous month, July 2026',
        'compared with the previous period, P12 FY26 · Mon 29 Jun – Fri 31 Jul']
    assert lines[-1]['compare'] == 'no earlier week in the data: nothing to compare with'
    assert periods.resolve(days[0], 'week', days)['in_data'] == 3


def test_a_fiscal_year_is_named_by_the_year_its_last_day_falls_in():
    """FY27 is the 4-4-5 year from Monday 3 August 2026 to Sunday 1 August 2027; the prior year FY26, the one before FY25."""
    assert [periods.fiscal_year_label(date.fromisoformat(d)) for d in ('2026-08-03', '2027-08-01', '2026-08-02', '2025-08-04', '2025-01-01')] == \
        ['FY27', 'FY27', 'FY26', 'FY26', 'FY25']
    assert FISCAL_START + timedelta(weeks=52) - timedelta(days=1) == date(2027, 8, 1)


@needs_node
def test_the_rail_and_the_answer_name_a_4_4_5_period_the_same_way(config):
    """The coordinator's review of PR #197, fix 1: one page names a 4-4-5 period one way. For twenty random anchors the
    rail's name for the period (web/resolved.js: "P12 FY26") is the name in the answer's window label for the same
    anchor: the period tools' window and previous window (record_store.fiscal_bounds, "4-4-5 P12 FY26 (5 weeks) …"),
    the period report's title and the money card's period to date (cost_model.ptd_window)."""
    from investigator.cost_model import ptd_window
    store = default_store()
    days = config['days']
    first, last = date.fromisoformat(days[0]), date.fromisoformat(days[-1])
    picked = random.Random(197).sample(days, 20)
    for day, r in zip(picked, client(config, [['resolve', d, 'accounting'] for d in picked])):
        name, before = (f"P{f['number']} {f['fy']}" for f in (r['fiscal'], r['previous_fiscal']))
        kpis = store.get_period_kpis({'period': 'fiscal', 'anchor': day})
        assert kpis['window']['label'].startswith(f"4-4-5 {name} ({r['fiscal']['weeks']} weeks) {r['start']} to "), (day, kpis['window']['label'])
        assert kpis['previous_window']['label'].startswith(f"4-4-5 {before} ({r['previous_fiscal']['weeks']} weeks) "), (day, kpis['previous_window']['label'])
        assert periods.window(day, 'accounting', first, last)[3] == f"4-4-5 {name} ({r['fiscal']['weeks']} weeks)", day
        label = ptd_window(store, day)[2]
        assert label.startswith(f'4-4-5 {name} to date') or label.startswith(f'4-4-5 {before} and {name} to date'), (day, label)
