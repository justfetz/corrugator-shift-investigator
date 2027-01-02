"""The data browser (issue #142): /data lists the tables every answer reads, /data/<table> shows a table's schema and
its rows, and an answer's receipts link to the rows behind each figure.

The schema pages are held to the record contract: every column a page shows has a unit and a meaning, and its row in
the contract (docs/RECORD_CONTRACT.md; docs/METRICS.md for the derived shift_kpis) exists and carries the anchor the
page links to. Filters are fuzzed: no value or name reaches the SQL text. Every receipt of every offline golden answer
links to rows, and the section's bold figure, recomputed from those rows with the receipt's own filter, is the figure
printed (the #151 review).
"""
import gc
import http.client
import json
import math
import os
import random
import re
import subprocess
import sys
import time
from pathlib import Path
from threading import Thread
from urllib.parse import parse_qsl, quote

import pytest

from investigator import datapages as dp
from investigator import docsite
from investigator.record_store import RecordStore, default_store
from investigator.server import PublicDemo, Workbench, make_server

ROOT = Path(__file__).resolve().parents[1]
REF = re.compile(r' \(query (\d+)(?: · (row|detail|weekday|flag) (\d+))?\)')


@pytest.fixture(scope='module')
def store():
    """The process's shared store, left as this module found it: answering every golden URL unpickles a few dozen days of
    record objects into its day cache, and keeping them would make every later test's garbage collection walk them. On a
    slow CI runner that was enough to push the /evals run-all's slowest case past its 250 ms budget (CI on #151)."""
    shared = default_store()
    days = dict(shared._by_day)
    yield shared
    shared._by_day.clear()
    shared._by_day.update(days)
    gc.collect()


# ------------------------------------------------------------------ the schema is the contract's

def _anchors(source):
    """The row anchors the docs site gives a page: `col-<table>-<column>` for each column a contract table names."""
    by_source = {p['source']: p['url'] for p in docsite.pages()}
    page = next(p for p in docsite.pages() if p['source'] == source)
    _, body, _ = docsite.render_page(page, (ROOT / source).read_text(encoding='utf-8'), by_source)
    return set(re.findall(r'id="(col-[a-z_]+-[a-z_]+)"', body)), body


def test_every_shown_column_has_a_unit_a_meaning_and_its_contract_row(store):
    """A column the browser shows without a documented meaning fails here: the catalog lists exactly the store's
    columns, each with a unit and a meaning, and each column is a row of its table in the contract, whose anchor is
    the link the schema page gives it."""
    anchors, bodies = {}, {}
    for source in ('docs/RECORD_CONTRACT.md', 'docs/METRICS.md'):
        found, body = _anchors(source)
        anchors[source], bodies[source] = found, body
        assert len(re.findall(r'id="(col-[a-z_]+-[a-z_]+)"', body)) == len(found), f'{source}: a row anchor is repeated'
    for table in dp.TABLES:
        live = [r[0] for r in store._db.execute(f'DESCRIBE {table}').fetchall()]
        assert [name for name, _ in dp.TYPES[table]] == live, table
        assert set(dp.COLUMNS[table]) == set(live), (table, set(live) ^ set(dp.COLUMNS[table]))
        source = 'docs/METRICS.md' if dp.TABLES[table].docs == dp.METRICS else 'docs/RECORD_CONTRACT.md'
        for column in dp.columns(table):
            assert column['unit'].strip() and len(column['meaning'].strip()) > 8, (table, column['name'])
            assert column['contract'] == f'{dp.TABLES[table].docs}#col-{table}-{column["name"]}'
            assert f'col-{table}-{column["name"]}' in anchors[source], \
                f'{table}.{column["name"]} has no row in {source}: document it there, in its table, before the browser shows it'
        assert dp.TABLES[table].meaning.endswith('.') and len(dp.TABLES[table].meaning) > 40
        assert f'id="col-{table}"' in bodies[source], f'{table}: its column table in {source} has no anchor'   # the page's contract link


def test_every_tool_declares_the_table_it_read():
    """A new tool must say which rows it read before its receipts can link: SOURCES covers every tool with rows."""
    from investigator.agent import TOOL_SCHEMAS
    tools = {s['name'] for s in TOOL_SCHEMAS} - {'render_chart'}
    assert tools <= set(dp.SOURCES), tools - set(dp.SOURCES)
    for tool, (table, parts) in dp.SOURCES.items():
        assert table in dp.TABLES and set(parts) <= set(dp.PARTS), tool
    # the semantic model's tool is reached by its address, not TOOL_SCHEMAS: its table is its measure's entity's
    from investigator import semantic
    assert dp.SEMANTIC_TOOL == semantic.TOOL and {e['table'] for e in semantic.model().entities.values()} <= set(dp.TABLES)


# ------------------------------------------------------------------ the index and a table page

def test_the_index_lists_every_table_with_its_rows_and_days(store):
    out = dp.index(store)
    names = [t['name'] for t in out['tables']]
    assert names == list(dp.TABLES)
    for t in out['tables']:
        n = store._db.execute(f'SELECT count(*) FROM {t["name"]}').fetchone()[0]
        assert t['rows'] == n > 0 and t['meaning'] and t['url'] == f'/data/{t["name"]}'
        if dp.TABLES[t['name']].dated:
            assert (t['first_day'], t['last_day']) == (store.first_day, store.last_day), t
        else:
            assert t['first_day'] is None and t['last_day'] is None
    assert out['window'] == {'first_day': store.first_day, 'last_day': store.last_day, 'as_of': store.as_of.isoformat()}


def test_a_table_page_is_the_schema_and_fifty_rows_newest_first(store):
    first = dp.page(store, 'stops', '')
    assert first['per_page'] == 50 and len(first['rows']) == 50 and first['count'] == store._db.execute('SELECT count(*) FROM stops').fetchone()[0]
    starts = [r['started'] for r in first['rows']]
    assert starts == sorted(starts, reverse=True) and first['rows'][0]['production_date'] == store.last_day
    assert first['newer'] is None and first['older'] == '/data/stops?page=2'
    # newest first is the reverse of the order the store wrote the rows in: that order is production order, every table
    for table, t in dp.TABLES.items():
        if not t.dated:
            continue   # a dimension reads in the order of its file
        keys = [k.split()[0] for k in t.order.split(', ')]
        written = store._db.execute(f'SELECT {", ".join(keys)} FROM {table} ORDER BY rowid').fetchall()
        assert written == sorted(written), f'{table}: the rows are not stored in production order, so rowid paging would not be newest first'
    second = dp.page(store, 'stops', 'page=2')
    assert second['rows'][0]['started'] <= starts[-1] and not {r['stop_id'] for r in second['rows']} & {r['stop_id'] for r in first['rows']}
    assert [c['name'] for c in first['columns']] == [name for name, _ in dp.TYPES['stops']]
    assert all('?' in first['sql'] and 'LIMIT ? OFFSET ?' in first['sql'] for _ in [0])
    # filters live in the URL, in one canonical spelling
    day = dp.page(store, 'stops', 'reason=missed%20splice&shift=2&day=2026-09-14')
    assert day['url'] == '/data/stops?day=2026-09-14&shift=2&reason=missed%20splice'
    assert day['rows'] and all(r['production_date'] == '2026-09-14' and r['shift'] == 2 and r['reason'] == 'Missed splice' for r in day['rows'])
    assert day['count'] == len(day['rows'])
    order = store._db.execute("SELECT order_number FROM setup_orders WHERE production_date = '2026-09-14' LIMIT 1").fetchone()[0]
    lanes = dp.page(store, 'setup_orders', f'order={order}')
    assert lanes['rows'] and all(r['order_number'] == order for r in lanes['rows']) and lanes['url'] == f'/data/setup_orders?order_number={order}'
    span = dp.page(store, 'shift_kpis', 'from=2026-09-07&to=2026-09-11&corrupt=false&weekday=mon')
    assert span['count'] == 3 and {r['production_date'] for r in span['rows']} == {'2026-09-07'}
    planned = dp.page(store, 'stops', 'kind=pm&from=2026-09-01&to=2026-09-30')
    assert planned['rows'] and {r['kind'] for r in planned['rows']} == {'Scheduled'}   # the contract: kind=pm answers as Scheduled
    assert dp.page(store, 'customers', '')['count'] == 41 and dp.page(store, 'reject_reasons', 'family=warp')['count'] >= 5
    with pytest.raises(ValueError, match='not a filter'):
        dp.page(store, 'customers', 'day=2026-09-14')   # a dimension has no production day
    # a column filter given more than once matches any of its values; crew and grade reach a table through its shift and setup
    either = dp.page(store, 'stops', 'day=2026-09-14&reason=Stacker&reason=Missed%20splice&reason=Stacker')
    assert either['filters']['reason'] == ['Missed splice', 'Stacker'] and either['url'].endswith('reason=Missed%20splice&reason=Stacker')
    assert {r['reason'] for r in either['rows']} == {'Missed splice', 'Stacker'} and either['count'] == store._db.execute(
        "SELECT count(*) FROM stops WHERE production_date = '2026-09-14' AND reason IN ('Missed splice', 'Stacker')").fetchone()[0]
    crew = dp.page(store, 'stops', 'from=2026-09-01&to=2026-09-30&crew=crew%20b&grade=275-BC')
    want = store._db.execute("SELECT count(*) FROM stops t JOIN shifts c USING (production_date, shift) JOIN setups g USING (setup_id) "
                             "WHERE t.production_date BETWEEN '2026-09-01' AND '2026-09-30' AND c.crew = 'Crew B' AND g.quality_id = '275-BC'").fetchone()[0]
    assert crew['count'] == want > 0 and crew['url'] == '/data/stops?from=2026-09-01&to=2026-09-30&crew=crew%20b&quality_id=275-BC'
    # a reject line names its lane: it takes the lane's order and customer (a semantic answer by order or customer links so)
    lanes = dp.page(store, 'rejects', 'from=2026-09-01&to=2026-09-30&customer_id=c002&counted_in=dry_end')
    want = store._db.execute("SELECT count(*) FROM rejects r JOIN setup_orders o USING (setup_id, lane) WHERE r.production_date "
                             "BETWEEN '2026-09-01' AND '2026-09-30' AND o.customer_id = 'C002' AND r.counted_in = 'dry_end'").fetchone()[0]
    assert lanes['count'] == want > 0 and lanes['url'] == '/data/rejects?from=2026-09-01&to=2026-09-30&customer_id=c002&counted_in=dry_end'
    assert dp.page(store, 'rejects', 'day=2026-09-14&order=' + order)['url'] == f'/data/rejects?day=2026-09-14&order_number={order}'
    assert dp.page(store, 'stops', 'day=2026-09-14&format=json')['url'] == '/data/stops?day=2026-09-14'   # the JSON asked for by parameter
    two = dp.page(store, 'stops', 'day=2026-09-14&shift=3,1')   # the shifts a day's money was summed over (#151 review)
    assert two['url'] == '/data/stops?day=2026-09-14&shift=1,3' and {r['shift'] for r in two['rows']} == {1, 3}
    assert dp.page(store, 'stops', 'day=2026-09-14&shift=1&shift=3')['url'] == two['url']
    for bad, message in (('day=2026-13-01', 'date'), ('shift=4', 'shift'), ('page=0', 'page'), ('page=201', 'narrow the filter'),
                         ('limit=5', 'not a filter'), ('page=2&page=3', 'twice'), ('reason=' + '&reason='.join(map(str, range(21))), 'at most'),
                         ('nope=1', 'not a filter'), ('day=2026-09-14&day=2026-09-15', 'twice'), ('shift=1,1', 'list of them'), ('shift=0,2', 'list of them'), ('day=2026-09-14&from=2026-09-01', 'not both'),
                         ('from=2026-09-30&to=2026-09-01', 'on or before'), ('lane=one', 'whole number'), ('weekday=Sat', 'weekday')):
        with pytest.raises(ValueError, match=message):
            dp.page(store, 'setup_orders' if 'lane' in bad else 'stops', bad)


def test_a_csv_holds_the_lock_no_longer_than_a_page(store, monkeypatch, latency_budget):
    """The store's lock is the tools' lock: a CSV reads its rows a chunk at a time, each read its own short hold, so a
    download never keeps a tool waiting (the #142 review measured 120-185 ms in one read before)."""
    holds, fetch = [], store._fetch

    def timed(sql, params, limit=1000):
        started = time.perf_counter()
        try:
            return fetch(sql, params, limit)
        finally:
            holds.append((time.perf_counter() - started) * 1000)
    monkeypatch.setattr(store, '_fetch', timed)
    for table in ('setups', 'setup_orders', 'rejects'):
        holds.clear()
        body, truncated = dp.csv_rows(store, table, '')
        assert truncated and len(holds) == dp.CSV_LIMIT // dp.CSV_CHUNK + 1, (table, len(holds))
        assert sorted(holds)[len(holds) // 2] < latency_budget(60), (table, holds)   # each read a few tens of milliseconds at most


def test_the_csv_is_the_filtered_rows_bounded(store):
    body, truncated = dp.csv_rows(store, 'stops', 'day=2026-09-14')
    lines = body.decode().splitlines()
    assert lines[0].split(',') == [name for name, _ in dp.TYPES['stops']] and not truncated
    assert len(lines) - 1 == store._db.execute("SELECT count(*) FROM stops WHERE production_date = '2026-09-14'").fetchone()[0]
    body, truncated = dp.csv_rows(store, 'rejects', '')
    assert truncated and len(body.decode().splitlines()) == dp.CSV_LIMIT + 1


# ------------------------------------------------------------------ the queries are fixed and bounded

NASTY = ["'", '"', "1' OR '1'='1", "1; DROP TABLE stops; --", "x') UNION SELECT * FROM duckdb_tables() --", '%27', '\\',
         'Missed splice\' --', "information_schema.tables", "read_csv('/etc/passwd')", '../../etc/passwd', '%00', '‮',
         '1e309', 'NaN', '-1', '9' * 40, 'true; COPY stops TO \'/tmp/x\'', '2026-09-14\' OR 1=1 --', '*', '$1', '?', ';']


def test_fuzzed_filters_never_reach_the_sql(store):
    """Random and hostile filter names and values: each is refused with a ValueError or bound as a parameter. The SQL
    text is one of the table's fixed shapes (no visitor text in it), and the store is unchanged afterwards."""
    counts = {t: store._db.execute(f'SELECT count(*) FROM {t}').fetchone()[0] for t in dp.TABLES}
    rng = random.Random(142)
    alphabet = "abcdefghijklmnopqrstuvwxyz0123456789 '\";-_/\\()*=%.,:é‮\t"
    shapes = set()
    tried = refused = bound = 0
    valid = {'day': '2026-09-14', 'from': '2026-09-01', 'to': '2026-09-30', 'weekday': 'Mon', 'shift': '2', 'page': '2'}
    for _ in range(800):
        table = rng.choice(list(dp.TABLES))
        names = dp.filter_names(table) + ['select', 'production_date;', 'order', 'grade', "kind'", '1=1', 'information_schema', 'page']
        params = []
        for _ in range(rng.randint(1, 3)):
            name, draw = rng.choice(names), rng.random()
            value = (rng.choice(NASTY) if draw < .45 else valid.get(name, 'Missed splice') if draw < .7
                     else ''.join(rng.choice(alphabet) for _ in range(rng.randint(0, 30))))
            params.append(f'{quote(name, safe="")}={quote(value, safe="")}')
        query = '&'.join(params)
        tried += 1
        try:
            out = dp.page(store, table, query)
        except ValueError:
            refused += 1
            continue
        for value in [v for _, v in parse_qsl(query)]:
            if len(value) > 2 and not re.fullmatch(r'[\w.\-]*', value):
                assert value not in out['sql'] and value not in out['count_sql'], (table, query)
                bound_values = {str(p).lower() for values in out['parameters'] for p in values}
                assert value.lower() in bound_values, (table, query)
                bound += value in NASTY
        shape = re.sub(r'EXISTS \(SELECT 1 FROM shifts c WHERE c\.production_date = \w+\.production_date AND c\.shift = \w+\.shift '
                       r'AND lower\(c\.crew\) IN \((?:lower\(\?\)(?:, )?)+\)\)'
                       r'|EXISTS \(SELECT 1 FROM setups g WHERE g\.setup_id = \w+\.setup_id AND lower\(g\.quality_id\) IN \((?:lower\(\?\)(?:, )?)+\)\)'
                       r'|EXISTS \(SELECT 1 FROM setup_orders o WHERE o\.setup_id = \w+\.setup_id AND o\.lane = \w+\.lane '
                       r'AND lower\(o\.(?:order_number|customer_id)\) IN \((?:lower\(\?\)(?:, )?)+\)\)'
                       r'|lower\("\w+"\) IN \((?:lower\(\?\)(?:, )?)+\)|"\w+" IN \((?:\?(?:, )?)+\)', 'C', out['sql'])
        shapes.update(re.sub(r'"?\w+"? (=|>=|<=) \?|lower\("\w+"\) = lower\(\?\)|dayofweek\(production_date\) = \?', 'C', one).replace('rowid BETWEEN ? AND ?', 'R')
                      for one in shape.split(';\n'))
    assert refused > 100 and tried - refused > 60 and bound > 20, (tried, refused, bound)   # hostile values were bound, not refused only
    span = r'SELECT min\(r\) AS lo, max\(r\) AS hi, count\(\*\) AS n FROM \(SELECT rowid AS r FROM \w+( WHERE C( AND C)*)? ORDER BY rowid (DESC|ASC) LIMIT \? OFFSET \?\)'
    rows = r'SELECT [\w", ]+ FROM \w+ WHERE (C AND )*R ORDER BY rowid (DESC|ASC)'
    assert all(re.fullmatch(span, s) or re.fullmatch(rows, s) for s in shapes), shapes
    assert counts == {t: store._db.execute(f'SELECT count(*) FROM {t}').fetchone()[0] for t in dp.TABLES}
    with pytest.raises(ValueError, match='No table'):
        dp.page(store, 'duckdb_tables', '')
    with pytest.raises(ValueError, match='No table'):
        dp.page(store, 'information_schema.tables', '')


def test_a_page_answers_in_tens_of_milliseconds(store, latency_budget):
    """The budget the issue sets, loose enough for a shared CI runner: the median of five reads of each table's first
    page, its deepest page and a filtered page, under 100 ms (on the prebuilt store a page takes a few milliseconds)."""
    deepest = [(t, f'page={dp.MAX_PAGE}') for t in ('setups', 'setup_orders', 'rejects', 'rolls')]
    for table, query in [(t, '') for t in dp.TABLES] + deepest + [('rejects', 'from=2026-09-01&to=2026-09-30&family=warp'),
                                                                 ('stops', 'reason=Missed%20splice&crew=Crew%20A&grade=55-C')]:
        times = []
        for _ in range(5):
            started = time.perf_counter()
            dp.page(store, table, query)
            times.append((time.perf_counter() - started) * 1000)
        assert sorted(times)[2] < latency_budget(100), (table, query, times)


# ------------------------------------------------------------------ receipts link to the rows behind a figure
#
# Every section of every offline golden answer that cites a step carries a receipt (result['receipts']): the rows behind its
# own figure. The checker below recomputes the section's **bold figure** from those rows with the receipt's own filter, the
# way the tool states it (a sum, a count, a ratio of sums, a count over a range, "N of M"), and compares it with the figure
# as printed. A dollar figure is a quantity recomputed from the rows and priced by the cost model at the answer's rates; a
# figure held against a baseline takes each grade's baseline from the trailing year's setups the step also declares. A
# section with no check here fails: nothing counts as verified unless its figure was recomputed.

from datetime import date as _date, timedelta as _timedelta

from investigator import cost_model, targets

BOLD = re.compile(r'\*\*([^*]+)\*\*')
NUMBER = re.compile(r'([+-]?)\$?(\d[\d,]*(?:\.\d+)?)')


class Unchecked(Exception):
    pass


class WrongRows(Exception):
    """The receipt opened rows its figure is not about: a speed gap's rows on neither side of the comparison."""


def answer_rates(rates):
    """The rates an answer was priced at, as cost_model.effective() spells them. A money tool carries them either as that
    dict or as its rate rows ({rate_id, value, source}), the visitor's `rates=` among them; neither means the post's."""
    if isinstance(rates, dict) and 'values' in rates:
        return rates
    if isinstance(rates, list) and rates and all(isinstance(r, dict) and 'rate_id' in r for r in rates):
        base = cost_model.effective()
        return {'values': {**base['values'], **{r['rate_id']: r['value'] for r in rates}},
                'sources': {**base['sources'], **{r['rate_id']: r.get('source') for r in rates}}}
    return cost_model.effective()


def printed(section):
    """The bold figure of a section: (text, value, decimals)."""
    text = BOLD.search(section).group(1)
    m = NUMBER.search(text)
    value = float(m.group(2).replace(',', '')) * (-1 if m.group(1) == '-' else 1)
    decimals = len(m.group(2).split('.')[1]) if '.' in m.group(2) else 0
    return text, value, decimals


def stop_minutes(rows):
    return sum(r['seconds'] for r in rows) / 60


def tile_sums(rows):
    """shift_kpis rows as the period tools' sums (record_store._sums), so RecordStore._kpis recomputes any tile."""
    t = {c: sum(r[c] or 0 for r in rows) for c in ('lineal_ft', 'gross_sqft', 'trim_sqft', 'shear_sqft', 'reject_sqft', 'elapsed_seconds',
                                                   'setup_stop_seconds', 'scheduled_seconds', 'bale_sqft', 'stop_seconds', 'operator_seconds',
                                                   'bond_sqft', 'warp_sqft', 'misalignment_sqft', 'moisture_sqft', 'other_sqft', 'changeover_sqft',
                                                   'admin_sqft', 'cutoff_waste_sqft', 'stacker_waste_sqft')}
    t.update(shift_records=len(rows), setup_records=sum(r['setups'] for r in rows), stop_count=sum(r['stops'] for r in rows),
             paper_changes=len({w for r in rows for w in r['wet_end_ids']}),
             production_days=len({r['production_date'] for r in rows if r['setups'] > 0}),
             maintenance_pm_seconds=sum(r['maintenance_seconds'] + r['planned_maintenance_seconds'] for r in rows))
    return t


def kpi_from_records(metric, table, rows, shift_rows):
    """A period KPI tile recomputed from the records its link opens (issue #95): a count or a sum of them, a ratio of two of
    their columns, or their numerator over the step's own shift rows (the scheduled minutes, the yield after trim and
    shear). None when the records cannot give the figure, so a tile linked to the wrong table fails."""
    total = lambda column: sum(r[column] or 0 for r in rows)
    minutes = sum(r['scheduled_seconds'] for r in shift_rows) / 60
    net = sum(r['gross_sqft'] - r['trim_sqft'] - r['shear_sqft'] for r in shift_rows)
    if not rows and table in ('setups', 'shifts'):   # no setup or shift record: the tool has no figure
        return None
    if table == 'setups':
        feet, gross, wet = total('lineal_ft'), total('gross_sqft'), len({r['wet_end_id'] for r in rows})
        figures = {'volume_msf': lambda: gross / 1000, 'lineal_ft': lambda: feet, 'setups': lambda: len(rows), 'paper_changes': lambda: wet,
                   'msf_per_day': lambda: gross / 1000 / len({r['production_date'] for r in rows}),
                   'speed_run_fpm': lambda: feet / (sum(r['seconds'] - r['stop_seconds'] for r in rows) / 60),
                   'trim_pct': lambda: total('trim_sqft') / gross * 100, 'shear_pct': lambda: total('shear_sqft') / gross * 100,
                   'dry_end_pct': lambda: total('reject_sqft') / (gross - total('trim_sqft') - total('shear_sqft')) * 100,
                   'lineal_per_setup': lambda: feet / len(rows), 'lineal_per_paper_change': lambda: feet / wet}
    elif table == 'stops':
        down = total('seconds') / 60
        figures = {'stops': lambda: len(rows), 'downtime_minutes': lambda: down, 'minutes_per_stop': lambda: down / len(rows),
                   **{m: (lambda: down / minutes * 100) for m in ('downtime_pct', 'maintenance_pm_pct', 'operator_pct')}}
    elif table == 'shifts':
        figures = {'speed_all_fpm': lambda: total('lineal_ft') / total('scheduled_minutes'),
                   'bale_pct': lambda: total('bale_sqft') / total('gross_sqft') * 100, 'bale_msf': lambda: total('bale_sqft') / 1000}
    elif table == 'rejects':
        figures = {f'{family}_pct': (lambda: total('sqft') / net * 100) for family in ('bond', 'warp', 'misalignment', 'moisture', 'other')}
    else:
        figures = {}
    if metric not in figures:
        return None
    try:   # no stops of a kind: its percent is 0, minutes per stop has none
        return figures[metric]()
    except ZeroDivisionError:
        return None


# The places record_store._kpis rounds a tile to when it is not a percent (4) or a count (exact).
KPI_PLACES = {'volume_msf': 1, 'lineal_ft': 1, 'msf_per_day': 1, 'speed_run_fpm': 1, 'speed_all_fpm': 1, 'downtime_minutes': 1,
              'minutes_per_stop': 2, 'bale_msf': 1, 'lineal_per_setup': 1, 'lineal_per_paper_change': 1}


LINES = ('trim_sqft', 'shear_sqft', 'reject_sqft', 'changeover_sqft', 'admin_sqft', 'cutoff_waste_sqft', 'stacker_waste_sqft')


def unexplained(rows):
    """The bale minus every recorded waste line (record_store.accounted_sqft), over shift or shift_kpis rows."""
    return sum(r['bale_sqft'] - sum(r[c] for c in LINES) for r in rows)


def good_output(rows):
    return sum(r['gross_sqft'] - sum(r[c] for c in LINES) for r in rows)


def baselines(year_rows):
    """Each grade's sustained speed over the trailing year (record_store.grade_speed_baselines): lineal ft over running
    minutes of the setups with at least SPEED_MIN_RUN_MINUTES of running time, rounded to 0.1 ft/min."""
    from investigator.record_store import SPEED_MIN_RUN_MINUTES
    feet, run = {}, {}
    for r in year_rows:
        minutes = (r['seconds'] - r['stop_seconds']) / 60
        if minutes >= SPEED_MIN_RUN_MINUTES:
            feet[r['quality_id']] = feet.get(r['quality_id'], 0) + r['lineal_ft']
            run[r['quality_id']] = run.get(r['quality_id'], 0) + minutes
    return {g: round(feet[g] / run[g], 1) for g in feet if run[g]}


def runs_below_target(setup_rows):
    """Wet-end runs whose elapsed-time speed is under their grade target (analysis.get_wet_end_performance)."""
    runs = {}
    for r in setup_rows:
        feet, target_ft = runs.get(r['wet_end_id'], (0.0, 0.0))
        runs[r['wet_end_id']] = (feet + r['lineal_ft'], target_ft + r['target'] * r['seconds'] / 60)
    return sum(feet < target_ft for feet, target_ft in runs.values()), len(runs)


def best_fifth_hours(cell):
    """One speed-opportunity cell (record_store.get_speed_opportunity): the setups past the minimum run time, the fastest
    fifth by speed without stops (ntile 5), and the running minutes now less the minutes the same feet take at its speed."""
    from investigator.record_store import SPEED_MIN_RUN_MINUTES, SPEED_MIN_SETUPS
    base = [(r['lineal_ft'], (r['seconds'] - r['stop_seconds']) / 60) for r in cell if r['seconds'] - r['stop_seconds'] >= SPEED_MIN_RUN_MINUTES * 60]
    if len(base) < SPEED_MIN_SETUPS:
        return None
    base.sort(key=lambda x: -x[0] / x[1])
    first = len(base) // 5 + (1 if len(base) % 5 else 0)
    best = sum(f for f, _ in base[:first]) / sum(m for _, m in base[:first])
    return (sum(m for _, m in base) - sum(f for f, _ in base) / best) / 60


class Figures:
    """Recomputes the bold figure of a receipted section from the rows its receipt opens."""

    def __init__(self, store):
        self.store, self.cache, self.grades, self.crews = store, {}, None, None

    def rows(self, url):
        if url not in self.cache:
            self.cache[url] = dp.resolve(self.store, url, limit=500_000)
        return self.cache[url]

    def grade_of(self, setup_id):
        if self.grades is None:
            self.grades = dict(self.store._db.execute('SELECT setup_id, quality_id FROM setups').fetchall())
        return self.grades[setup_id]

    def crew_of(self, row):
        if self.crews is None:
            self.crews = {(d.isoformat(), s): c for d, s, c in self.store._db.execute('SELECT production_date, shift, crew FROM shifts').fetchall()}
        return self.crews[(row['production_date'], row['shift'])]

    @staticmethod
    def also(entry, label):
        return next((a['url'] for a in entry['source'].get('also', []) if a['label'] == label), None)

    def whole(self, entry):
        return self.rows(entry['source']['url'])

    def weekdays(self, url):
        """The production days a stops receipt's day, span, weekday and shift hold: its shift records' days."""
        return {r['production_date'] for r in self.rows(self.scoped('/data/shifts', url))}

    SCOPE = ('day', 'from', 'to', 'weekday', 'shift')

    @staticmethod
    def scoped(url, receipt_url):
        """`url`'s own filter (a lever's stop reason or reject family, nothing for a table read whole) over the scope the
        receipt opens: its day or span, weekday and shift. A figure summed over lines, or divided by the days a window
        holds, is recomputed this way from the receipt's own rows, never from the lines' own links (the reviewer's M5)."""
        table = url.split('?')[0].removeprefix('/data/')
        own, _ = dp.parse_filters(table, url.partition('?')[2])
        scope, _ = dp.parse_filters(receipt_url.split('?')[0].removeprefix('/data/'), receipt_url.partition('?')[2])
        out = {k: v for k, v in own.items() if k not in Figures.SCOPE}
        out.update({k: v for k, v in scope.items() if k in Figures.SCOPE and k in dp.filter_names(table)})
        return dp.table_url(table, out)

    # ---- dollars: a quantity from the rows, priced by the cost model at the answer's rates
    def priced(self, entry, row, quantity, field, whole=None):
        """`whole`: the rows of the window or shift the figure is priced over (its gross and minutes, for the per-year
        fields); the step's own rows unless a receipt names others."""
        terms = row.get('price_terms') or {}
        whole = self.whole(entry) if whole is None else whole
        gross = sum(r['gross_sqft'] for r in whole) if whole and 'gross_sqft' in whole[0] else terms.get('gross_sqft')
        minutes = (sum(r['scheduled_seconds'] for r in whole) / 60 if whole and 'scheduled_seconds' in whole[0] else terms.get('minutes'))
        if entry['tool'] in ('get_shift_dollars', 'get_day_dollars'):
            minutes = 480 * len({(r['production_date'], r['shift']) for r in whole})
        kind = terms.get('kind') or {'trim': 'trim', 'waste': 'waste', 'paper': 'paper'}.get(row.get('kind'), 'downtime')
        return cost_model.price(kind, quantity, self.rates, gross, minutes)[field]

    def line_quantity(self, entry, row, url, kpis=None):
        """`kpis`: a total's receipt rows (shift_kpis), which the quantity is read from wherever they hold it."""
        if 'apart' in row:   # a money ledger row (issue #164)
            return self.ledger_quantity(entry, row, url, kpis)
        quantity = self._line_quantity(entry, row, url) if kpis is None else self._kpis_quantity(entry, row, url, kpis)
        if entry['tool'] == 'get_opportunities' and quantity is not None:
            quantity = round(quantity, 2 if row.get('unit') == 'min' else 1)   # the lens's lines price their rows' rounded quantities
        return quantity

    # ---- the money ledger (issue #164): a band's lever is each shift's gap to the band, summed over the shift rows; the
    # ledger keeps a shift's areas to 0.1 sq ft and its minutes to 0.01 (docs/COST_MODEL.md), and the check reads them so
    BAND_COLUMN = {'trim': 'trim_sqft', 'shear': 'shear_sqft', 'dry_end': 'reject_sqft', 'operator': 'operator_seconds',
                   'maintenance': 'maintenance_seconds'}

    @staticmethod
    def recorded(key, r):
        """A shift row's quantity of a band's measure, all recorded: sq ft to 0.1, minutes to 0.01."""
        column = Figures.BAND_COLUMN[key]
        return round(r[column] / 60, 2) if column.endswith('_seconds') else round(r[column], 1)

    def cell_gap(self, key, r):
        """A shift row's quantity above its band: the trim target is the answer's rate, the other bands targets.json's;
        downtime against the shift's scheduled minutes, dry end against its yield after trim and shear."""
        target = self.rates['values']['trim_target_pct'] if key == 'trim' else targets.BANDS[key]['target']
        area = lambda c: round(r[c], 1)
        if key in ('operator', 'maintenance'):
            return round(max(0.0, self.recorded(key, r) - target / 100 * round(r['scheduled_seconds'] / 60, 2)), 2)
        base = area('gross_sqft') - (area('trim_sqft') + area('shear_sqft') if key == 'dry_end' else 0)
        return round(max(0.0, self.recorded(key, r) - target / 100 * base), 1)

    def year_baselines(self, entry, day):
        """Each grade's baseline over the trailing year ending on `day`, from the trailing-year rows the receipt links."""
        first, last = self.store.trailing_year(day)
        url, kept = self.also(entry, 'the trailing year'), self.__dict__.setdefault('years', {})
        if (url, first, last) not in kept:   # by the link too: a receipt moved off its day reads only the year its step linked
            kept[(url, first, last)] = baselines([y for y in self.rows(url) if first.isoformat() <= y['production_date'] <= last.isoformat()])
        return kept[(url, first, last)]

    def speed_runs(self, entry, rows):
        """{(day, shift): [(baseline, feet, running minutes)]}: each wet-end run's part in a shift (its setups on one day,
        shift, run and grade) with its grade's baseline over the trailing year ending on its own day."""
        runs = {}
        for r in rows:
            key = (r['production_date'], r['shift'], r['wet_end_id'], r['quality_id'])
            feet, run = runs.get(key, (0.0, 0.0))
            runs[key] = (feet + r['lineal_ft'], run + (r['seconds'] - r['stop_seconds']) / 60)
        out = {}
        for (day, shift, _, grade), (feet, run) in runs.items():
            base = self.year_baselines(entry, day).get(grade)
            if base and run > 0:
                out.setdefault((day, shift), []).append((base, feet, run))
        return out

    def ledger_quantity(self, entry, row, url, kpis=None):
        """A ledger row's quantity, from the rows its receipt opens (`kpis`: a total's shift rows): a band's lever, the shift
        rows' gaps; its cost at standard, all recorded less the gaps; the speed lever, each run's feet short of its baseline
        in minutes at it, each shift's to 0.01; planned maintenance and external stops their minutes; the waste no band
        covers its sq ft."""
        key, part = row['key'], row.get('apart')
        if key in self.BAND_COLUMN:
            shifts = kpis if kpis is not None else self.rows(url)
            over = sum(self.cell_gap(key, r) for r in shifts)
            return sum(self.recorded(key, r) for r in shifts) - over if part == 'at-standard' else over
        if key == 'speed':
            cells = self.speed_runs(entry, self.rows(url))
            return sum(round(sum(max(0.0, b * run - feet) / b for b, feet, run in runs), 2) for runs in cells.values())
        if key in ('scheduled', 'external'):
            return stop_minutes(self.rows(url))
        if key == 'changeover':
            return sum(r['changeover_sqft'] for r in kpis) if kpis is not None else sum(r['sqft'] for r in self.rows(url))
        if key == 'boards':
            return sum(r['cutoff_waste_sqft'] + r['stacker_waste_sqft'] for r in (kpis if kpis is not None else self.rows(url)))
        raise Unchecked(f'no quantity for the ledger row {key!r}')

    def _kpis_quantity(self, entry, row, url, kpis):
        """An ownership lens line's quantity for a total, from the total's own shift_kpis rows wherever they hold it: side
        trim, shear, the changeover and waste-board lines, each dry-end family, the bale's remainder. A downtime reason is
        not in those rows: it comes from its records over the receipt's scope (`url`), which total_usd first holds to the
        receipt's rows."""
        label, total = row.get('lever') or row.get('gap'), lambda c: sum(r[c] for r in kpis)
        family = re.match(r'Dry-end: (\w+)', label)
        if label.startswith('Downtime: '):
            return self._line_quantity(entry, row, url)
        if family:
            return total(f'{family.group(1).lower()}_sqft')
        if label.startswith('Changeover'):
            return total('changeover_sqft')
        if label.startswith('Planning / admin'):
            return total('admin_sqft')
        if 'waste boards' in label or label.startswith(('Cutoff-knife waste', 'Stacker waste')):
            return (total('cutoff_waste_sqft') if label.startswith('Cutoff-knife waste') else total('stacker_waste_sqft')
                    if label.startswith('Stacker waste') else total('cutoff_waste_sqft') + total('stacker_waste_sqft'))
        if label.startswith('Unexplained') or label.startswith('Bale'):
            return unexplained(kpis)
        if label.startswith('Side trim'):
            return total('trim_sqft')
        if label.startswith('Shear'):
            return total('shear_sqft')
        raise Unchecked(f'no quantity for the line {label!r} in shift_kpis rows')

    def total_usd(self, entry, url, field, levers):
        """A money total from its own receipt: the step's shift_kpis rows of its day or span and shifts, each shift once,
        priced row by row (line_quantity over those rows). The records a downtime reason or a run comes from, over the
        receipt's scope, must first agree with the receipt's rows on the stop seconds and lineal feet both hold."""
        table, kpis = url.split('?')[0].removeprefix('/data/'), self.rows(url)
        if table != 'shift_kpis' or not kpis:
            raise WrongRows(f'a money total is read from shift_kpis rows; the receipt opens {len(kpis)} rows of {table}')
        shifts = [(r['production_date'], r['shift']) for r in kpis]
        if len(set(shifts)) != len(shifts):
            raise WrongRows(f'{len(shifts) - len(set(shifts))} shifts are counted twice (both variants of a shift row)')
        for records, column, theirs in (('stops', 'seconds', 'stop_seconds'), ('setups', 'lineal_ft', 'lineal_ft')):
            mine = sum(r[column] for r in self.rows(self.scoped(f'/data/{records}', url)))
            if abs(mine - sum(r[theirs] for r in kpis)) > 0.5:
                raise WrongRows(f'the {records} over the receipt\'s scope give {mine:,.1f} {column}, its rows {sum(r[theirs] for r in kpis):,.1f}')
        return sum(self.priced(entry, entry['data']['rows'][j], self.line_quantity(entry, entry['data']['rows'][j],
                                                                                 self.scoped(entry['source']['rows']['row'][j], url), kpis),
                               field, kpis) for j in levers)

    def _line_quantity(self, entry, row, url):
        """The quantity an ownership lens line prices, from its own rows: stop minutes, reject sq ft, waste-board sq ft,
        side trim and shear sq ft, the bale's unexplained remainder."""
        rows = self.rows(url)
        table = url.split('?')[0].removeprefix('/data/')
        label = row.get('lever') or row.get('gap')
        if table == 'stops':
            return stop_minutes(rows)
        if table == 'rejects':
            return sum(r['sqft'] for r in rows)
        if table == 'setup_orders':
            cutoff, stacker = (sum(r[c] for r in rows) for c in ('cutoff_waste_sqft', 'stacker_waste_sqft'))
            return cutoff if label.startswith('Cutoff-knife waste') else stacker if label.startswith('Stacker waste') else cutoff + stacker
        if table == 'shifts':
            return unexplained(rows)
        if label.startswith('Side trim'):
            return sum(r['trim_sqft'] for r in rows)
        if label.startswith('Shear'):
            return sum(r['shear_sqft'] for r in rows)
        raise Unchecked(f'no quantity for the line {label!r}')

    def lever_usd(self, entry, j, field):
        """Lever j's dollars: its quantity from its own rows."""
        row, url = entry['data']['rows'][j], entry['source']['rows']['row'][j]
        return self.priced(entry, row, self.line_quantity(entry, row, url), field)

    # ---- speed variance: both sides from the receipt's own rows, losses at each grade's trailing-year baseline
    @staticmethod
    def sides(entry, rows):
        """A speed variance's rows split into the explained side and the reference's: by shift when one shift is held
        against another, by window against the previous one (the receipt opens both windows, one span), none against the
        baseline. A row on neither side is one the figure is not about: the receipt is off (the reviewer's M7)."""
        data = entry['data']
        window, previous, against = data['window'], data.get('previous_window'), data['against']
        # a shift explained against the baseline or the previous window reads that shift alone, on both sides
        shift = data.get('shift') if type(data.get('shift')) is int and against != 'shift' else None
        kept = [r for r in rows if shift is None or r['shift'] == shift]
        current = [r for r in kept if window['start'] <= r['production_date'] <= window['end']]
        reference = []
        if against == 'shift':
            current, reference = ([r for r in current if r['shift'] == s] for s in (data['shift'], data['against_shift']))
        elif against == 'previous':
            reference = [r for r in kept if previous['start'] <= r['production_date'] <= previous['end']]
        if len(current) + len(reference) != len(rows):
            raise WrongRows(f'{len(rows) - len(current) - len(reference)} of its {len(rows)} rows are on neither side of {against}')
        # each record once, as the records were generated (a period tool never reads the data-quality variant)
        ident = [r.get('stop_id') or r.get('setup_id') or (r['production_date'], r['shift']) for r in rows]
        if len(set(ident)) != len(ident) or any(r.get('corrupt') for r in rows):
            raise WrongRows('the receipt holds a record twice, or the data-quality variant of a shift')
        return current, reference

    def speedvar_printed(self, entry, part, index, section, value):
        """The recomputed speed figure, signed as the section states it: the headline's gap is the reference's speed minus
        this one's, "below" it when positive; a bucket pulls "of the gap" with the gap's sign or "the other way" against
        it. A figure with the wrong sign comes back negative, so it never matches what is printed (the reviewer on #151)."""
        text = BOLD.search(section).group(0)
        after = section[section.index(text) + len(text):]
        gap = 1 if entry['data']['direction'] == 'below' else -1
        if part is None:
            stated = re.search(r'\b(below|above)\b', after)
            return value * (1 if stated and stated.group(1) == 'below' else -1)
        if after.startswith(' of the gap'):
            return value * gap
        if after.startswith(' the other way'):
            return -value * gap
        return abs(value)   # a figure with no direction in its words

    def speedvar(self, entry, part, index, receipt_rows, url):
        data = entry['data']
        base = baselines(self.rows(self.also(entry, 'the trailing year')))
        speed_of = lambda g: base.get(g)
        against = data['against']
        bucket = None if part is None else data['rows' if part == 'row' else 'details'][index]['bucket']
        table = url.split('?')[0].removeprefix('/data/')
        wanted = 'shift_kpis' if part is None else 'stops' if bucket in ('stops', 'planned', 'external', 'setups') else 'setups'
        if table != wanted:   # the headline reads each side's shift rows, a stop bucket its stops, a grade bucket its setups
            raise WrongRows(f'the {bucket or "gap"} is read from {wanted}, not {table}')
        cur, ref = self.sides(entry, receipt_rows)
        minutes = lambda rows: sum(r['scheduled_seconds'] for r in rows) / 60

        if part is None:   # the headline: the reference's speed with stops minus this window's, both from the receipt's rows
            if not cur or (against != 'baseline' and not ref):   # a contribution may be on one side only; the gap never is
                raise WrongRows(f'the receipt holds {len(cur)} shift rows of this side and {len(ref)} of the reference')
            current = sum(r['lineal_ft'] for r in cur) / minutes(cur)
            if against == 'baseline':   # each grade's baseline at the usual mix of the trailing year
                elapsed = {}
                for r in self.rows(self.also(entry, 'the trailing year')):
                    elapsed[r['quality_id']] = elapsed.get(r['quality_id'], 0) + r['seconds'] / 60
                reference = sum(speed_of(g) * m for g, m in elapsed.items()) / sum(elapsed.values())
            else:
                reference = sum(r['lineal_ft'] for r in ref) / minutes(ref)
            return reference - current
        # a contribution: per scheduled minute of each side (the step's own shift rows), from the receipt's rows of each side
        whole_cur, whole_ref = self.sides(entry, self.whole(entry))
        t_cur, t_ref = minutes(whole_cur), minutes(whole_ref)

        def loss(stop_rows, t):
            return sum(r['seconds'] / 60 * speed_of(self.grade_of(r['setup_id'])) for r in stop_rows) / t if t else 0.0

        def below(rows, t):
            feet, run = {}, {}
            for r in rows:
                feet[r['quality_id']] = feet.get(r['quality_id'], 0) + r['lineal_ft']
                run[r['quality_id']] = run.get(r['quality_id'], 0) + (r['seconds'] - r['stop_seconds']) / 60
            return sum(speed_of(g) * run[g] - feet[g] for g in feet) / t if t else 0.0

        def share(rows, t):
            out = {}
            for r in rows:
                out[r['quality_id']] = out.get(r['quality_id'], 0) + r['seconds'] / 60 / t
            return out
        row = data['rows' if part == 'row' else 'details'][index]
        if bucket in ('stops', 'planned', 'external', 'setups'):
            return loss(cur, t_cur) - (loss(ref, t_ref) if against != 'baseline' else 0.0)
        if bucket == 'below_baseline':
            return below(cur, t_cur) - (below(ref, t_ref) if against != 'baseline' else 0.0)
        if bucket == 'mix':
            now = share(cur, t_cur)
            if against == 'baseline':
                year = self.rows(self.also(entry, 'the trailing year'))
                before = share(year, sum(r['seconds'] for r in year) / 60)
            else:
                before = share(ref, t_ref)
            if part == 'row':
                return sum(speed_of(g) * s for g, s in before.items()) - sum(speed_of(g) * s for g, s in now.items())
            reference_base = sum(speed_of(g) * s for g, s in before.items())   # a grade's part of the mix: its share change at its distance from the reference
            g = row['item']
            return (before.get(g, 0.0) - now.get(g, 0.0)) * (speed_of(g) - reference_base)
        raise Unchecked(f'speed variance bucket {bucket}')

    # ---- the semantic model: its measure over the receipt's records, by the model's own expression
    def semantic_value(self, name, rows, through=None):
        """A count, a distinct count or a sum of a measure's expression over rows of its entity's table: each
        {placeholder} read through the model's physical block, the arithmetic evaluated over the row (no SQL). Issue #187's
        parts are read the same way: a row's grade baseline is the tools' (record_store.grade_speed_baselines over the trailing
        year ending on `through`, the window's last day; the grade's target without one), a roll's basis weight the number its
        paper grade's name gives ('26 lb liner'), and a sum over each group (a paper run on its day and shift) sums each group's
        rows, holds it at its floor and sums the groups."""
        from investigator import semantic
        mdl = semantic.model()
        m = mdl.measures[name]
        if m['agg'] == 'count':
            return len(rows)
        columns = dict(mdl.entities[m['entity']]['columns'])
        if '{baseline_fpm}' in m['expr']:
            if through is None or m['entity'] != 'setup':
                raise Unchecked(f'semantic measure {name}: a baseline with no window, or of a {m["entity"]}')
            grades = self.store.grade_speed_baselines(through)['grades']
            rows = [{**r, 'baseline_of_grade': grades[r['quality_id']]['baseline_fpm'] if r['quality_id'] in grades else r['target']} for r in rows]
            columns['baseline_fpm'] = 'baseline_of_grade'
        if 'basis_lb' in columns and '{basis_lb}' in m['expr']:
            rows = [{**r, 'basis_of_paper': float(re.match(r'(\d+(?:\.\d+)?) lb ', r['paper_grade']).group(1))} for r in rows]
            columns['basis_lb'] = 'basis_of_paper'
        code = re.sub(r'\{(\w+)\}', lambda x: f'({columns[x.group(1)]})', m['expr'])
        if not re.fullmatch(r'[\w\s()+\-*/.]+', code):
            raise Unchecked(f'semantic measure {name}: {code}')
        values = [eval(code, {'__builtins__': {}}, {k: (0 if v is None else v) for k, v in r.items()}) for r in rows]
        if m.get('each'):
            keys = [columns[re.fullmatch(r'\{(\w+)\}', k).group(1)] for k in m['each']['of']]
            groups = {}
            for r, v in zip(rows, values):
                groups[tuple(r[k] for k in keys)] = groups.get(tuple(r[k] for k in keys), 0) + v
            return sum(max(v, m['each']['at_least']) for v in groups.values())
        return len(set(values)) if m['agg'] == 'count_distinct' else sum(values)

    def semantic(self, entry, part, index, rows):
        """(value, exact): the measure over the receipt's records; a priced measure's quantity priced at the answer's
        rates; a ratio's numerator over them against its denominator's records the step declares beside them."""
        from investigator import semantic
        data = entry['data']
        m = semantic.model().measures[data['measure']]
        through = (data.get('window') or {}).get('end')   # the day asked about: a grade baseline's trailing year ends on it
        if m['agg'] in ('count', 'count_distinct'):
            return self.semantic_value(data['measure'], rows, through), True
        if m['agg'] == 'sum':
            return self.semantic_value(data['measure'], rows, through), False
        if m['agg'] == 'priced':
            return cost_model.price(m['price_kind'], self.semantic_value(m['quantity'], rows, through), self.rates)['usd'], False
        if m['agg'] == 'ratio':
            declared = entry['source'].get('denominator') or {}
            url = declared.get('url') if part is None else (declared.get('rows') or [None] * (index + 1))[index]
            if not url:
                raise WrongRows('a ratio with no denominator declared')
            numerator, denominator = self.semantic_value(m['numerator'], rows, through), self.semantic_value(m['denominator'], self.rows(url), through)
            return numerator / denominator * m.get('scale', 1) if denominator else None, False
        raise Unchecked(f'semantic agg {m["agg"]}')

    # ---- every tool's figures
    def expected(self, result, entry, part, index, section, receipt):
        """(value, exact) of the section's bold figure, recomputed from the receipt's rows."""
        tool, data = entry['tool'], entry['data']
        url, of = receipt['url'], receipt['of']
        rows = self.rows(url)
        text, value, decimals = printed(section)
        after = section[section.index('**' + text + '**') + len(text) + 4:]
        row = data[dp.PARTS[part]][index] if part else None
        if of == 'recurrence':   # shifts on which the reason alone was over its band, over the trailing year
            band = targets.BANDS[{'Maintenance': 'maintenance', 'Operator': 'operator'}[row['kind']]]['flag'] / 100 * 480
            minutes = {}
            for r in rows:
                minutes[(r['production_date'], r['shift'])] = minutes.get((r['production_date'], r['shift']), 0) + r['seconds'] / 60
            return sum(m > band for m in minutes.values()), True
        if tool in ('get_downtime_breakdown', 'get_downtime_review') and part == 'flag':
            return stop_minutes(rows) / 480 * 100, False
        if tool == 'get_downtime_breakdown':
            return (stop_minutes(rows) / 480 * 100 if after.startswith(' of the shift') else stop_minutes(rows)), False
        if tool == 'get_downtime_pareto':
            return (len(rows), True) if 'stop' in text else (stop_minutes(rows), False)
        if tool == 'get_downtime_review' and receipt['table'] == 'stops' and re.search(r'stops?$', text):
            return len(rows), True   # a stop kind's or a reason's stops (a quantity answer, #113)
        if tool == 'get_downtime_review' and receipt['table'] == 'stops' and re.search(r'min(utes)?$', text):
            return stop_minutes(rows), False
        if tool == 'get_downtime_review' and part is None:
            return sum(r['maintenance_seconds'] + r['operator_seconds'] for r in rows) / sum(r['scheduled_seconds'] for r in rows) * 100, False
        if tool == 'get_downtime_review':
            return stop_minutes(rows) / (sum(r['scheduled_seconds'] for r in self.whole(entry)) / 60) * 100, False
        if tool in ('get_period_kpis', 'compare_periods') and text.endswith(' order changes'):
            return len(rows), True   # the setups an order change started (change code O)
        if tool in ('get_period_kpis', 'compare_periods') and receipt['table'] == 'shift_kpis':
            return RecordStore._kpis(tile_sums(rows))[row['metric']], False
        if tool in ('get_period_kpis', 'compare_periods'):   # a tile's own records (#95), over the step's shift rows
            # the tool rounds a sum to one place (record_store._kpis) and a quantity answer may print two: "**37.80 min**"
            # is 37.75 minutes of stops (found by #95's records check; answer text is out of its lane, see its PR)
            places = KPI_PLACES.get(row['metric'])
            return kpi_from_records(row['metric'], receipt['table'], rows, self.whole(entry)), places if places is not None and decimals > places else False
        if tool == 'get_trend':
            return RecordStore._kpis(tile_sums(rows))[data['metric']], False
        if tool == 'get_grade_totals':
            if text.endswith(' setups'):
                return len(rows), True
            if text.endswith(' paper changes'):
                return len({r['wet_end_id'] for r in rows}), True
            if text.endswith(' lineal ft'):
                return sum(r['lineal_ft'] for r in rows), False
            if 'grades observed' in after:
                return len({r['quality_id'] for r in rows}), True
            if text.endswith('ft/min'):
                return sum(r['lineal_ft'] for r in rows) / (sum(r['seconds'] - r['stop_seconds'] for r in rows) / 60), False
            return sum(r['gross_sqft'] for r in rows) / 1000, False
        if tool in ('get_opportunities', 'get_shift_dollars', 'get_day_dollars'):
            if part == 'row':
                return self.lever_usd(entry, index, 'usd'), False
            if part == 'detail':   # a shift's side trim (PR #168): its own rows' trim over the target (or all of it), priced
                if {r['shift'] for r in rows} != {row['shift']}:
                    raise WrongRows(f'shift {row["shift"]}\'s side trim opens the rows of shifts {sorted({r["shift"] for r in rows})}')
                qty = sum(self.recorded('trim', r) if row['part'] == 'all' else self.cell_gap('trim', r) for r in rows)
                return cost_model.price('trim', round(qty, 1), self.rates)['usd'], False
            # a total from its own receipt: the levers above standard, or every row recorded and priced (the rows shown
            # apart too), the controllable levers, the dry-end kinds, or all the waste of the ownership lens
            levers = range(len(data['rows']))
            if 'controllable levers' in after:
                levers = [j for j in levers if data['rows'][j].get('control') == 'controllable' and not data['rows'][j].get('apart')]
            elif 'Dry-end waste (tag scrap)' in section:
                levers = [j for j in levers if str(data['rows'][j]['lever']).startswith('Dry-end:')]
            elif not section.lstrip('- ').startswith(('Everything recorded and priced', 'All the waste recorded')):
                levers = [j for j in levers if not data['rows'][j].get('apart')]
            return self.total_usd(entry, url, 'usd', levers), False
        if tool == 'get_overrun' and text.endswith(' sheets'):   # sheets at the knife: cuts x outs; over nominal, the cuts past it
            if section.startswith('- Over nominal'):
                return sum(max(0, r['actual_cuts'] - r['nominal_cuts']) * r['outs'] for r in rows), True
            return sum(r['actual_cuts'] * r['outs'] for r in rows), True
        if tool == 'get_overrun':
            nominal, actual = (sum(r[c] for r in rows) for c in ('nominal_cuts', 'actual_cuts'))
            return (actual - nominal) / nominal * 100, False
        if tool == 'get_quality_breakdown':
            return sum(r['sqft'] for r in rows), False
        if tool == 'get_rankings':
            if data['metric'] == 'speed':
                return sum(r['lineal_ft'] for r in rows) / sum(r['target'] * r['seconds'] / 60 for r in rows) * 100, False
            return (stop_minutes(rows) if data['metric'] == 'downtime' else sum(r['sqft'] for r in rows)), False
        if tool == 'get_rollstock':
            return sum(r['gross_sqft'] for r in rows) / 1000, False
        if tool == 'get_setup_matrix':
            (s,) = rows
            if 'grade target' in after:
                return s['lineal_ft'] / (s['target'] * s['seconds'] / 60) * 100, False
            if 'allocated stops' in after:
                return s['stop_seconds'] / 60, False
            if 'rejected' in after:
                return s['reject_sqft'], False
        if tool == 'get_day_kpis' and part == 'detail':   # the day's stops or order lanes: the rows its link opens (#151's rule)
            return len(rows), True
        if tool == 'get_day_kpis':   # the day's row (#177): its counted shifts' rows, every figure a ratio of their sums
            shifts = [(r['production_date'], r['shift']) for r in rows]
            if len(set(shifts)) != len(shifts):
                raise WrongRows(f'{len(shifts) - len(set(shifts))} shifts are counted twice (both variants of a shift row)')
            total, minutes = (lambda c: sum(r[c] for r in rows)), 480 * len(rows)
            if text.endswith(' lineal ft'):
                return total('lineal_ft'), False
            if text.endswith('ft/min'):
                return total('lineal_ft') / minutes, False
            if 'of yield rejected at the dry end' in after:
                return total('reject_sqft') / (total('gross_sqft') - total('trim_sqft') - total('shear_sqft')) * 100, False
            if 'dry-end setups' in after:
                return total('setups'), True
            if 'grade target' in after:
                return total('lineal_ft') / total('target_ft') * 100, False
        if tool in ('get_shift_kpis', 'get_shift_overview'):
            lead = re.sub(r'^- (?:Shift \d · )?', '', section)   # an all-shifts answer leads each line with its shift
            if receipt['table'] == 'stops':
                return stop_minutes(rows), False
            if receipt['table'] == 'rejects':
                return sum(r['sqft'] for r in rows), False
            if receipt['table'] == 'setups':
                return runs_below_target(rows)[0], True
            (k,) = rows
            if 'lineal ft' in text or lead.startswith('Lineal feet'):
                return k['lineal_ft'], False
            if text.endswith('ft/min'):
                return k['lineal_ft'] / 480, False
            if 'of yield rejected at the dry end' in after:
                return k['reject_sqft'] / (k['gross_sqft'] - k['trim_sqft'] - k['shear_sqft']) * 100, False
            if 'dry-end setups' in after:
                return k['setups'], True
            if 'trim flag' in section:   # the setups whose own trim is over the flag: a column of the shift's row
                return k['setups_above_trim_target'], True
            if 'maintenance and operator downtime' in after:
                return (k['maintenance_seconds'] + k['operator_seconds']) / 288, False
            if 'maintenance downtime' in after:
                return k['maintenance_seconds'] / 288, False
            if 'operator downtime' in after or lead.startswith('Operator downtime'):
                return k['operator_seconds'] / 288, False
            if 'grade target' in after:
                return k['lineal_ft'] / k['target_ft'] * 100, False
            if text.endswith('ft/min'):
                return k['lineal_ft'] / 480, False
            if lead.startswith('Downtime:'):
                return k['stop_seconds'] / 288, False
            if lead.startswith('Dry-end waste'):
                return k['reject_sqft'] / (k['gross_sqft'] - k['trim_sqft'] - k['shear_sqft']) * 100, False
            if lead.startswith('Good output'):
                return good_output(rows), False
            if 'lineal ft' in text or lead.startswith('Lineal feet'):
                return k['lineal_ft'], False
        if tool == 'get_shift_notes':   # "**12** stop notes and the shift's own note": the stops the receipt opens
            return len(rows), True
        if tool == 'get_speed_opportunity':
            if part == 'row':
                return best_fifth_hours(rows), False
            # the cells of the receipt's setups, sliced as the step was asked (an answer with no cell of ten setups has no
            # row to read it from), each cell's hours rounded to two places as the tool sums them (record_store)
            by, cells = (entry.get('arguments') or {}).get('slice_by') or 'width', {}
            for r in rows:
                cells.setdefault((r['quality_id'], r['web_width_in'] if by == 'width' else self.crew_of(r)), []).append(r)
            return sum(round(h, 2) for h in (best_fifth_hours(c) for c in cells.values()) if h is not None), False
        if tool == 'get_speed_variance':
            return self.speedvar_printed(entry, part, index, section, self.speedvar(entry, part, index, rows, url)), False
        if tool == 'get_stops_profile':
            minutes = ' minutes' in text   # a quantity answer's downtime per day (#113), else stops
            if part == 'weekday':   # over the production days of that weekday the receipt's span holds (a window can pass the data)
                return (stop_minutes(rows) if minutes else len(rows)) / len(self.weekdays(url)), False
            return (stop_minutes(rows), False) if minutes else (len(rows), True)
        if tool == 'get_waste_breakdown':
            whole = self.whole(entry)
            gross = sum(r['gross_sqft'] for r in whole)
            if part is None:
                return good_output(rows), False
            if part == 'detail':   # the tool rounds a reason's share of dry-end to one place and prints two (see the PR thread)
                return sum(r['sqft'] for r in rows) / sum(r['reject_sqft'] for r in whole) * 100, 1
            table = receipt['table']
            column = {'setups': f'{row["category"]}_sqft', 'rejects': 'sqft', 'setup_orders': f'{row["category"]}_sqft', 'shifts': 'bale_sqft'}[table]
            amount = unexplained(rows) if row['category'] == 'unexplained' else sum(r[column] for r in rows)
            if after.startswith(' of the yield') or after.startswith(' of yield'):
                return amount / (gross - sum(r['trim_sqft'] + r['shear_sqft'] for r in whole)) * 100, False
            return (amount / gross * 100 if '%' in text else amount), False
        if tool == 'get_wet_end_performance':
            if part is None and 'trailing-year running speed' in section:   # runs under their grade's baseline, running speed
                base, runs = baselines(self.rows(self.also(entry, 'the trailing year'))), {}
                for r in rows:
                    feet, run = runs.get(r['wet_end_id'], (0.0, 0.0, None))[:2]
                    runs[r['wet_end_id']] = (feet + r['lineal_ft'], run + (r['seconds'] - r['stop_seconds']) / 60, r['quality_id'])
                return sum(1 for feet, run, g in runs.values() if g in base and run and feet / run < base[g]), True
            if part is None:
                return runs_below_target(rows)[0], True
            return sum(r['lineal_ft'] for r in rows) / sum(r['target'] * r['seconds'] / 60 for r in rows) * 100, False
        if tool == 'get_order_matrix' and part is None:
            return len(rows), True
        if tool == dp.SEMANTIC_TOOL:
            return self.semantic(entry, part, index, rows)
        raise Unchecked(f'{tool} {part}: no figure check for {section[:80]!r}')

    # ---- "N of M": the other numbers of a count, recomputed too
    OF = re.compile(r'\*\*[^*]+\*\* of ([\d,]+)\b(?!-)')   # never a grade's name: "**100 setups** of 32-C"
    RUNS_UNDER = re.compile(r'([\d,]+) of ([\d,]+) wet-end runs under their grade baseline')
    DAYS = re.compile(r' over (\d+) day\(s\)')
    NOTED = re.compile(r'\*\* stops?(?: on shift \d)?, (\d+) with a note')

    def counts(self, entry, part, index, section, receipt, rows):
        """[(what, recomputed, printed)] for the numbers beside a figure that count something: the M after a bold N
        ("**14** of 14", "**1** of 783 shifts since …", "**2,563,521 sq ft** of 2,694,377 gross") and a lever's "43 of 69
        wet-end runs under their grade baseline". A section with such a number and no rule for it is unchecked."""
        out = []
        m = self.OF.search(section)
        if m:
            out.append(('of', self._of(entry, index, section, receipt, rows), float(m.group(1).replace(',', ''))))
        m = self.RUNS_UNDER.search(section)
        if m:
            under, total = self._runs_under(entry, rows)
            out += [('runs under', under, float(m.group(1).replace(',', ''))), ('runs', total, float(m.group(2).replace(',', '')))]
        m = self.DAYS.search(section)
        if m and part == 'weekday':   # a weekday's "over N day(s)": the production days the receipt's span holds
            out.append(('days', len(self.weekdays(receipt['url'])), float(m.group(1))))
        m = self.NOTED.search(section)
        if m and entry['tool'] == 'get_shift_notes':   # "**12** stops, 6 with a note": the stops with a comment
            out.append(('with a note', sum(1 for r in rows if (r['comment'] or '').strip()), float(m.group(1))))
        return out

    def _of(self, entry, index, section, receipt, rows):
        if receipt['of'] == 'recurrence':   # the shift records of the trailing year the count covers (record_store._recurrence)
            flag = entry['data']['flags'][index]
            span = {k: v for k, v in dp._recurrence_filter(flag).items() if k in ('from', 'to', 'shift')}
            return len(self.rows(dp.table_url('shifts', span)))
        if receipt['table'] == 'setups' and ('grade target' in section or 'running speed' in section):
            return len({r['wet_end_id'] for r in rows})   # the wet-end runs of those setups
        if receipt['table'] == 'shift_kpis' and len(rows) == 1:
            if 'trim flag' in section:
                return rows[0]['setups']
            if 'Good output' in section:
                return rows[0]['gross_sqft']
        raise Unchecked(f'{entry["tool"]}: no check for the M of {section[:80]!r}')

    def _runs_under(self, entry, rows):
        """A speed lever's wet-end runs (a run's part in a shift: its setups on one day, shift, run and grade, with running
        time and a baseline) under their grade's running speed over the trailing year ending on their day, and all of them."""
        runs = [r for cell in self.speed_runs(entry, rows).values() for r in cell]
        return sum(1 for base, feet, run in runs if feet / run < base), len(runs)

    MONEY_TOTALS = (('controllable levers', 'controllable_usd'), ('Dry-end waste (tag scrap)', 'dry_end_usd'),
                    ('Everything recorded and priced', 'all_in_usd'), ('All the waste recorded', 'total_usd'))

    @staticmethod
    def money_shown(entry, part, index, section):
        """(cents, printed whole dollars, bound) of a money ledger's bold figure (cost_model.whole_dollars, PR #168): a
        line within a dollar of its cents for each cell it adds up, one shift of one day (the cell is the root: the review
        of 82c0994; two for the ownership lens's lines, an above and an at-standard share each), a little over for the cents
        a window priced at once differs from its cells' by."""
        data = entry.get('data') if isinstance(entry.get('data'), dict) else {}
        if entry.get('tool') not in ('get_opportunities', 'get_shift_dollars', 'get_day_dollars') or 'display_terms' not in data:
            return None
        owner = data.get('lens') == 'ownership'
        if part == 'row':
            row = data['rows'][index]
            parts = 2 if owner and (row.get('above_standard_usd') is not None or row.get('group')) else 1   # an above and an at share
        elif part == 'detail':
            row = data['details'][index]
            parts = 2 if row.get('part') == 'all' else 1
        else:
            after = section[section.index('**', section.index('**') + 2) + 2:]
            key = next((k for words, k in Figures.MONEY_TOTALS if words in (after if words == 'controllable levers' else section)), 'total_usd')
            row = {'usd': data.get(key), 'usd_shown': data.get(f'{key}_shown')}
            # a figure that adds printed parts up: everything recorded is the levers, the rows at standard and each row
            # apart; the controllable levers, the tag scrap, two shares each; all the waste, its lines
            parts = ({'all_in_usd': 2 + sum(1 for r in data['rows'] if r.get('apart') and r.get('apart') != 'at-standard'),
                      'controllable_usd': 2, 'dry_end_usd': 2}.get(key, 1) if not owner or key != 'total_usd' else 2 * len(data['rows']))
        if row.get('usd_shown') is None:
            return None
        return row['usd'], row['usd_shown'], parts * max(1, len(data['display_terms']['cells'])) + 0.05

    def check(self, result, i, section):
        receipt = result['receipts'][i]
        m = dp.REF.search(section)
        entry = result['trace'][int(m.group(1)) - 1]
        part, index = m.group(2), int(m.group(3)) if m.group(3) else None
        if not receipt or not receipt['url'].startswith('/data/'):
            return f'no receipt for {section[:90]!r}'
        self.rates = answer_rates(entry['data'].get('rates') if isinstance(entry.get('data'), dict) else None)   # the answer's own
        try:
            want, exact = self.expected(result, entry, part, index, section, receipt)
        except Unchecked as exc:
            return f'unchecked: {exc}'
        except WrongRows as exc:
            return f'{exc} over {receipt["url"]} ({entry["tool"]} {part} {index}): {section[:110]!r}'
        text, value, decimals = printed(section)
        shown = self.money_shown(entry, part, index, section)
        if shown is not None:
            # A money ledger prints whole dollars that add up (PR #168): the bold figure is the step's own `*_shown`, within
            # the allocation's bound of its cents, and the cents are what the receipt's rows recompute.
            cents, whole, bound = shown
            if value != whole:
                return f'**{text}** but the step prints {whole} ({entry["tool"]} {part} {index}): {section[:110]!r}'
            if abs(whole - cents) >= bound:
                return f'**{text}** is {abs(whole - cents):.2f} off its cents {cents}, past the allocation\'s {bound} ({entry["tool"]} {part} {index})'
            value = cents
        if exact is not True and exact is not False:   # the tool rounded to `exact` places and printed more
            decimals, exact = exact, False
        # A count is exact. A measure may be one unit of its last printed digit off: the tools round their rows' quantities
        # before they sum or divide them, and the check recomputes from the unrounded rows.
        tolerance = 10 ** -decimals * (0.5 if exact else 1.0) + 1e-9 * abs(value)
        if want is None or abs(round(want, 6) - value) > tolerance:
            return f'**{text}** but {want!r} over {receipt["url"]} ({entry["tool"]} {part} {index}): {section[:110]!r}'
        try:
            for what, want, got in self.counts(entry, part, index, section, receipt, self.rows(receipt['url'])):
                if abs(want - got) > 0.5:
                    return f'{what} {got:g} but {want!r} over {receipt["url"]} ({entry["tool"]} {part} {index}): {section[:110]!r}'
        except Unchecked as exc:
            return f'unchecked: {exc}'
        return None


# The data-quality demo's day (an excluded record in shift 2): a daily tool links the corrupt variant of shift_kpis, a
# period tool the records as generated (the #142 review). The golden set's own corrupt cases ask by POST, not by URL.
CORRUPT_URLS = ('/corr/1/day/2026-09-14/shift/2?measure=overview&corrupt=1', '/corr/1/day/2026-09-14/shift/2?measure=kpis&corrupt=1',
                '/corr/1/day/2026-09-14/shift/2?measure=waste&corrupt=1', '/corr/1/day/2026-09-14/shift/2?measure=dollars&corrupt=1',
                '/corr/1/day/2026-09-14?measure=dollars&corrupt=1', '/corr/1/day/2026-09-14/shift/2?measure=downtime&corrupt=1')


def golden_urls():
    cases = json.loads((ROOT / 'evals' / 'golden.json').read_text())['cases']
    return sorted({c['expect']['url'] for c in cases if c.get('mode', 'offline') == 'offline' and (c.get('expect') or {}).get('url')}) + list(CORRUPT_URLS)


def golden_case_answers():
    """(case id, answer) of every offline golden case with no address of its own that answers (a question asked by
    POST, a follow-up's turns, an analyst's scripted plan): run as evals/run.py runs it, receipts attached as the
    server attaches them. The days it opens are closed again, so later tests do not carry them (CI on #151)."""
    sys.path.insert(0, str(ROOT / 'evals'))
    import run as golden_run
    cases = json.loads((ROOT / 'evals' / 'golden.json').read_text())['cases']
    opened = set(golden_run._DATASETS)
    try:
        for case in cases:
            if case.get('mode', 'offline') != 'offline' or (case.get('expect') or {}).get('url') or (case.get('expect') or {}).get('raises'):
                continue
            for result in golden_run.run_case_detail(case)[4]:
                if isinstance(result, dict) and isinstance(result.get('sections'), list):
                    yield case['id'], dp.attach_sources(result, case.get('corrupt', False))
    finally:
        for key in set(golden_run._DATASETS) - opened:
            golden_run._DATASETS.pop(key).close()


# The reviewer's mutations on #151 that the checker let through before: every money total's receipt a day earlier (M5),
# every speed gap's headline receipt a week earlier (M7). The checker now recomputes both from the receipt's own rows, so
# a receipt moved off its rows fails; receipt_failures moves each such receipt and counts a mutation that still passes.
MONEY_TOTALS = ('get_opportunities', 'get_shift_dollars', 'get_day_dollars')


def mutations(entry, part):
    """[(name, receipt url -> mutated url)] a section's receipt must not survive: M5 and M7; `twice`, the shift rows with
    their data-quality variants beside them, so each shift is read twice; and against the previous window, a bucket's rows
    of this window alone (the bug the re-review found). The reviewer's further mutations (another shift, the right scope of
    another table, a span widened by a day) are caught as well; these stay in the runner."""
    out = []
    if part is None and entry.get('tool') in MONEY_TOTALS:
        out += [('M5', lambda u: moved(u, 1)), ('twice', lambda u: without(u, 'corrupt'))]
    if part is None and entry.get('tool') == 'get_speed_variance':
        out += [('M7', lambda u: moved(u, 5)), ('twice', lambda u: without(u, 'corrupt'))]   # a week: five production days
    if part == 'row' and entry.get('tool') == 'get_speed_variance' and entry['data'].get('against') == 'previous':
        window = entry['data']['window']
        out.append(('this window only', lambda u: without(u, 'day', 'from', 'to', **dp._span(window['start'], window['end']))))
    return out


def without(url, *drop, **put):
    """The same address with some filters dropped and others set."""
    table = url.split('?')[0].removeprefix('/data/')
    filters, _ = dp.parse_filters(table, url.partition('?')[2])
    filters = {**{k: v for k, v in filters.items() if k not in drop}, **put}
    return dp.table_url(table, filters)


def moved(url, days):
    """The same address with its day, or both ends of its span, moved `days` production days earlier."""
    table = url.split('?')[0].removeprefix('/data/')
    filters, _ = dp.parse_filters(table, url.partition('?')[2])

    def back(text):
        d = _date.fromisoformat(text)
        for _ in range(days):
            d -= _timedelta(days=1)
            while d.weekday() >= 5:
                d -= _timedelta(days=1)
        return d.isoformat()
    for k in ('day', 'from', 'to'):
        if k in filters:
            filters[k] = back(filters[k])
    return dp.table_url(table, filters)


def receipt_failures(store, urls, answers=(), mutants=None):
    """(failures, receipts checked, tools seen) over the answers of these addresses, and of these (name, answer) pairs.
    `mutants`, a dict, collects {mutation: [receipts mutated, caught]}: a mutated receipt that opens other rows and still
    passes is a failure."""
    app, figures = Workbench(store=store), Figures(store)
    failures, checked, tools = [], 0, set()
    mutants = {} if mutants is None else mutants

    def answered():
        for url in urls:
            try:
                yield url, app.answer_url(url)[0]
            except ValueError:
                continue   # a refusal case: no answer, no receipt
        yield from answers
    try:
        for name, result in answered():
            assert len(result['receipts']) == len(result['sections']), name
            for i, section in enumerate(result['sections']):
                if not dp.REF.search(section):
                    assert result['receipts'][i] is None, (name, section)
                    continue
                problem = figures.check(result, i, section)
                if problem:
                    failures.append(f'{name}: {problem}')
                checked += 1
                m = dp.REF.search(section)
                entry = result['trace'][int(m.group(1)) - 1]
                tools.add(entry['tool'])
                for kind, mutate in ([] if problem else mutations(entry, m.group(2))):
                    receipts = list(result['receipts'])
                    receipts[i] = {**receipts[i], 'url': mutate(receipts[i]['url'])}
                    if sorted(map(str, figures.rows(receipts[i]['url']))) == sorted(map(str, figures.rows(result['receipts'][i]['url']))):
                        continue   # the same rows (no stop of that kind in the other window): nothing to catch
                    survived = figures.check({**result, 'receipts': receipts}, i, section)
                    tally = mutants.setdefault(kind, [0, 0])
                    tally[0] += 1
                    if survived is None or survived.startswith('unchecked'):
                        failures.append(f'{name}: {kind} survived: {receipts[i]["url"]} still gives {section[:90]!r} ({survived})')
                    else:
                        tally[1] += 1
    finally:
        app.close()
    return failures, checked, tools


# The coordinator's five reproductions (#151 review): each linked to rows that did not hold its figure before this round.
REPRODUCTIONS = ('/corr/1/day/2026-09-11?measure=review',                                   # 1. a previous-window finding
                 '/corr/1/day/2026-09-14?measure=rollstock&window=month',                   # 1. "Previous window: N MSF"
                 '/corr/1/day/2026-01-05?measure=review',                                   # 2. a recurrence count
                 '/corr/1/day/2026-09-14/shift/2?measure=summary',                          # 3. the shift summary's findings
                 '/corr/1/day/2026-03-09?measure=speedvar&window=week&against=shift&shifts=3,1',   # 4. a shift-comparison gap
                 '/corr/1/day/2026-09-14?measure=dollars&shifts=1,3')                       # 5. a day's money over some shifts


def test_the_five_reproductions_link_to_rows_that_hold_their_figures(store):
    """Each linked to rows that did not hold its bold figure (the coordinator's review of #151); now each figure is
    recomputed from the rows its receipt opens."""
    failures, checked, _ = receipt_failures(store, REPRODUCTIONS)
    assert not failures, '\n'.join(failures)
    assert checked > 40
    app = Workbench(store=store)
    try:
        money, _ = app.answer_url('/corr/1/day/2026-09-14?measure=dollars&shifts=1,3')
        day = next(e for e in money['trace'] if e['tool'] == 'get_day_dollars')
        assert day['source']['url'] == '/data/shift_kpis?day=2026-09-14&shift=1,3&corrupt=false'
        # No section cites the day's total, so it is recomputed here: each lever's quantity from the rows it declares,
        # priced at the answer's rates, summed over the two shifts (the whole day's three gave about $25k, not $16,774).
        figures = Figures(store)
        figures.rates = cost_model.effective()
        assert {(r['production_date'], r['shift']) for r in figures.rows(day['source']['url'])} == {('2026-09-14', 1), ('2026-09-14', 3)}
        total = sum(figures.lever_usd(day, j, 'usd') for j, r in enumerate(day['data']['rows']) if not r.get('apart'))
        assert abs(total - day['data']['total_usd']) < 1, (total, day['data']['total_usd'])
        gap, _ = app.answer_url('/corr/1/day/2026-03-09?measure=speedvar&window=week&against=shift&shifts=3,1')
        assert gap['receipts'][0]['url'] == '/data/shift_kpis?from=2026-03-09&to=2026-03-13&shift=1,3&corrupt=false'
        review, _ = app.answer_url('/corr/1/day/2026-09-11?measure=review')
        previous = next(r for r in review['receipts'] if r and r['of'] == 'previous window')   # the bullet under "The previous window"
        assert previous['of'] == 'previous window' and 'day=2026-09-10' in previous['url']
    finally:
        app.close()


# The coordinator's re-review of #151 (head d182249): a speed gap against the previous window linked this window alone;
# "13 reported notes" linked 12 stops; and the checker let a money total or a speed gap's receipt move off its rows.
RE_REVIEW = ('/corr/1/day/2026-09-14/shift/2?measure=speedvar&window=week&against=previous',   # 1. the 74.9 ft/min gap
             '/corr/1/day/2026-09-14/shift/2?measure=notes',                                     # 2. the notes count
             '/corr/1/day/2026-09-14/shift/2?measure=dollars',                                   # 3. M5, a shift's money
             '/corr/1/day/2026-09-14?measure=money&window=week',                                 # 3. M5, the levers' total
             '/corr/1/day/2026-03-09?measure=speedvar&window=week&against=shift&shifts=3,1')     # 3. M7, a shift comparison


def test_the_re_review_reproductions_link_to_rows_that_hold_their_figures(store):
    mutants = {}
    failures, checked, _ = receipt_failures(store, RE_REVIEW, (), mutants)
    assert not failures, '\n'.join(failures)
    assert checked > 20 and all(mutants[k][0] == mutants[k][1] >= 2 for k in ('M5', 'M7', 'twice', 'this window only')), mutants
    app = Workbench(store=store)
    try:
        gap, _ = app.answer_url(RE_REVIEW[0])   # one span holds both weeks: 683.5 ft/min before, 608.6 now
        assert gap['receipts'][0]['url'] == '/data/shift_kpis?from=2026-09-07&to=2026-09-18&shift=2&corrupt=false', gap['receipts'][0]
        mix = next(r for s, r in zip(gap['sections'], gap['receipts']) if s.startswith('- Grade mix'))
        assert mix['url'] == '/data/setups?from=2026-09-07&to=2026-09-18&shift=2'
        notes, _ = app.answer_url(RE_REVIEW[1])
        head, stops = notes['sections'][0], dp.resolve(store, notes['receipts'][0]['url'])
        said = re.match(r"\*\*(\d+)\*\* stops, (\d+) with a note, and the shift's own note · ", head)
        assert said and int(said.group(1)) == len(stops) == 12, head   # the stops its link opens, about half without a comment
        assert int(said.group(2)) == sum(1 for r in stops if r['comment'].strip()) == 6, head
    finally:
        app.close()


def test_a_semantic_receipt_opens_its_measures_records_or_nothing(store):
    """A semantic answer (merged from #148) links its measure's records and declares a ratio's denominator; a row the
    browser's grammar cannot filter (a flute is part of a grade's name) has no receipt, never the whole result's rows."""
    app = Workbench(store=store)
    try:
        flute, _ = app.answer_url('/corr/1/month/2026-09-14?measure=semantic&m=dry_end_pct&by=flute')
        customer, _ = app.answer_url('/corr/1/month/2026-09-14?measure=semantic&m=dry_end_pct&customer=C002')
    finally:
        app.close()
    rows = [r for s, r in zip(flute['sections'], flute['receipts']) if s.startswith('- ') and dp.REF.search(s)]
    assert rows and all(r is None for r in rows), rows
    assert flute['receipts'][1]['url'] == '/data/rejects?from=2026-09-01&to=2026-09-30&counted_in=dry_end'
    src = customer['trace'][0]['source']
    assert src['url'] == '/data/rejects?from=2026-09-01&to=2026-09-30&customer_id=C002&counted_in=dry_end'
    assert src['denominator']['url'] == '/data/setups?from=2026-09-01&to=2026-09-30'   # a customer cuts the rejects, never the yield
    failures, checked, _ = receipt_failures(store, ['/corr/1/month/2026-09-14?measure=semantic&m=dry_end_pct&customer=C002'])
    assert not failures and checked == 1, failures


def test_a_label_reads_only_the_bullets_of_its_own_group(store):
    """A bullet under "The previous window" opens that window's rows; another step's bullets that follow the group with
    nothing between (shapes.PeriodAnswer appends each step's summary line after the lead's) are about their own window,
    whatever label is above them (the reviewer on #151)."""
    app = Workbench(store=store)
    try:
        review, _ = app.answer_url('/corr/1/day/2026-09-11?measure=review')
        kpis, _ = app.answer_url('/corr/1/day/2026-09-11?measure=kpis')
    finally:
        app.close()
    at = review['sections'].index('The previous window')
    n, line = len(review['trace']) + 1, dp.REF.sub('', kpis['sections'][0])   # "**7,425.2 MSF** · +356.2 vs 7,069.0 MSF, better"
    composed = {'production_day': '2026-09-11', 'trace': [*review['trace'], kpis['trace'][0]],
                'sections': [*review['sections'][:at + 2], f'- All shifts: {line} (query {n} · row 0)', f'- All shifts: {line} (query {n})']}
    got = dp.receipts(composed)
    assert got[at + 1]['of'] == 'previous window' and 'day=2026-09-10' in got[at + 1]['url'], got[at + 1]
    assert [r['of'] for r in got[-2:]] == ['row', 'result'] and all('day=2026-09-11' in r['url'] for r in got[-2:]), got[-2:]


def golden_receipt_sweep(path):
    """receipt_failures over every offline golden answer, written to `path` as JSON (the test below runs it in a process of
    its own: `python tests/test_datapages.py golden-receipts <path>`)."""
    mutants = {}
    failures, checked, tools = receipt_failures(default_store(), golden_urls(), golden_case_answers(), mutants)
    Path(path).write_text(json.dumps({'failures': failures, 'checked': checked, 'tools': sorted(tools), 'mutants': mutants}))


def test_receipts_on_golden_answers_link_to_rows_that_hold_the_bold_figure(tmp_path):
    """Every section of every offline golden answer that cites a step, by its address or not: its receipt opens rows, and
    the section's bold figure, recomputed from those rows with the receipt's filter, is the figure printed; so are the
    other numbers of a count ("N of M").

    The sweep answers every golden address and case and imports the eval runner, and what that leaves in a process (about
    fifty thousand more live objects) made every later test's garbage collection slower: the /evals run-all went over its
    latency budget in both CI runs on b086d68. So it runs in a process of its own, with this one's environment (the
    golden window, tests/conftest.py), and no budget moves."""
    out = tmp_path / 'sweep.json'
    run = subprocess.run([sys.executable, str(Path(__file__).resolve()), 'golden-receipts', str(out)], cwd=ROOT, env=dict(os.environ),
                         capture_output=True, text=True, timeout=1500)
    assert run.returncode == 0 and out.exists(), run.stderr[-4000:]
    sweep = json.loads(out.read_text())
    failures, checked, tools, mutants = sweep['failures'], sweep['checked'], sweep['tools'], sweep['mutants']
    assert not failures, f'{len(failures)} of {checked}:\n' + '\n'.join(failures[:25])
    assert checked > 1000 and len(tools) >= 20, (checked, tools)
    # every money total moved a day off its rows (M5) and every speed gap a week off (M7) fails: the reviewer's mutations
    assert all(mutants.get(k, [0])[0] >= n for k, n in (('M5', 10), ('M7', 10), ('twice', 10), ('this window only', 5))), mutants


def test_a_receipt_link_survives_a_corrupt_day_and_names_its_variant(store):
    app = Workbench(store=store)
    result, _ = app.answer_url('/corr/1/day/2026-09-14/shift/2?measure=overview&corrupt=1')
    entry = next(e for e in result['trace'] if e['tool'] == 'get_shift_kpis')
    assert entry['source']['url'] == '/data/shift_kpis?day=2026-09-14&shift=2&corrupt=true'
    rows = dp.resolve(store, entry['source']['url'])
    assert len(rows) == 1 and rows[0]['coverage'] == 'incomplete'
    app.close()


# ------------------------------------------------------------------ the routes

def request(server, method, path, body=None, headers=None):
    client = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=30)
    try:
        client.request(method, path, body=body, headers=headers or {})
        response = client.getresponse()
        return response.status, dict(response.getheaders()), response.read()
    finally:
        client.close()


@pytest.fixture
def served(store):
    servers = []

    def start(public=None):
        server = make_server(0, public=public, host='127.0.0.1' if public else None, store=store)
        Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        return server
    yield start
    for server in servers:
        server.shutdown()
        server.server_close()
        server.app.close()


def test_the_routes_are_get_only_read_only_and_keep_the_origin_rules(served):
    local = served()
    status, headers, body = request(local, 'GET', '/data')
    assert status == 200 and headers['Content-Type'].startswith('text/html') and b'/data.js' in body
    status, _, body = request(local, 'GET', '/data/stops')
    assert status == 200 and b'/data.js' in body
    assert request(local, 'GET', '/data/nope')[0] == 404 and request(local, 'GET', '/data/nope.json')[0] == 404
    status, headers, body = request(local, 'GET', '/data.json')
    assert status == 200 and [t['name'] for t in json.loads(body)['tables']] == list(dp.TABLES)
    assert 'Access-Control-Allow-Origin' not in headers and 'Server-Timing' in headers
    status, headers, body = request(local, 'GET', '/data/stops.json?day=2026-09-14&shift=2')
    page = json.loads(body)
    assert status == 200 and page['count'] == len(page['rows']) > 0 and page['url'] == '/data/stops?day=2026-09-14&shift=2'
    assert request(local, 'GET', '/data/stops?day=2026-09-14', headers={'Accept': 'application/json'})[0] == 200
    status, headers, body = request(local, 'GET', '/data/stops.csv?day=2026-09-14&shift=2')
    assert status == 200 and headers['Content-Type'].startswith('text/csv') and headers['X-Rows-Truncated'] == 'false'
    assert 'attachment; filename="stops.csv"' == headers['Content-Disposition'] and body.decode().count('\n') == page['count'] + 1
    status, _, body = request(local, 'GET', "/data/stops.json?reason=x'%20OR%201=1")
    assert status == 200 and json.loads(body)['count'] == 0   # a value is a value
    assert request(local, 'GET', '/data/stops.json?shift=9')[0] == 400
    status, _, body = request(local, 'GET', '/data/stops.json?limit=5')   # a visitor's word "limit" is a 400 like any other, not the store's cap
    assert status == 400 and 'not a filter' in json.loads(body)['error']
    assert request(local, 'GET', '/data/stops?day=2026-09-14&format=json')[0] == 200
    assert request(local, 'GET', '/data/stops.xml')[0] == 404
    assert request(local, 'GET', '/data.json', headers={'Host': 'evil.example'})[0] == 403   # the workbench's own host only
    for method in ('POST', 'PUT', 'DELETE'):
        status, _, _ = request(local, method, '/data/stops.json', body=b'{}', headers={'Content-Type': 'application/json', 'Content-Length': '2'})
        assert status in (403, 501), (method, status)
    public = served(PublicDemo(origins=('https://demo.example',), embed_origins=(), live_model=False))
    status, headers, body = request(public, 'GET', '/data/stops.json?day=2026-09-14', headers={'Host': 'demo.example'})
    assert status == 200 and 'Access-Control-Allow-Origin' not in headers and "frame-ancestors 'none'" in headers['Content-Security-Policy']
    status, _, _ = request(public, 'POST', '/data/stops.json', body=b'{}', headers={'Origin': 'https://demo.example', 'Content-Type': 'application/json',
                                                                                  'Content-Length': '2'})
    assert status == 403


def test_the_data_reads_have_their_own_windows(served):
    """Container-wide, per client address, and for CSVs: one visitor cannot take the container's window, nor hold the
    store with downloads; the page itself is a static file, never counted."""
    from investigator.server import DATA_CSV_PER_MIN, DATA_READS_PER_IP, DATA_READS_PER_MIN
    server = served()
    now = time.monotonic()
    server.app.csv_requests.extend([now] * DATA_CSV_PER_MIN)
    assert request(server, 'GET', '/data/stops.csv?day=2026-09-14')[0] == 429
    assert request(server, 'GET', '/data/stops.json?day=2026-09-14')[0] == 200   # a page is not a download
    server.app.data_windows['127.0.0.1'] = __import__('collections').deque([now] * DATA_READS_PER_IP)
    status, headers, _ = request(server, 'GET', '/data/stops.json')
    assert status == 429 and int(headers['Retry-After']) >= 1
    server.app.data_windows.clear()
    server.app.data_requests.extend([now] * DATA_READS_PER_MIN)
    assert request(server, 'GET', '/data/stops.json')[0] == 429
    assert request(server, 'GET', '/data')[0] == 200 and request(server, 'GET', '/data/stops')[0] == 200
    assert DATA_READS_PER_IP < DATA_READS_PER_MIN


# ------------------------------------------------------------------ the UI test's payloads and the contract anchors

FIXTURES = ROOT / 'tests' / 'ui_fixtures'
DATA_REFRESH = ("INVESTIGATOR_AS_OF=2026-09-30 python3 -c \"import json;from investigator.record_store import default_store;"
                "from investigator import datapages as dp;s=default_store();i=dp.index(s);[i.pop(k) for k in ('built_ms','elapsed_ms')];"
                "json.dump(i,open('tests/ui_fixtures/data_index.json','w'),separators=(',',':'),sort_keys=True);"
                "p=dp.page(s,'stops','day=2026-09-14&shift=2');p.pop('elapsed_ms');"
                "json.dump(p,open('tests/ui_fixtures/data_stops.json','w'),separators=(',',':'),sort_keys=True)\"")


def test_the_ui_data_fixtures_are_the_servers_answers(store):
    """tests/test_ui.cjs renders /data and /data/stops from these files; they must be what the server answers."""
    index = json.loads(json.dumps(dp.index(store)))
    index.pop('built_ms'), index.pop('elapsed_ms')
    assert json.loads((FIXTURES / 'data_index.json').read_text()) == index, f'refresh with: {DATA_REFRESH}'
    page = json.loads(json.dumps(dp.page(store, 'stops', 'day=2026-09-14&shift=2')))
    page.pop('elapsed_ms')
    assert json.loads((FIXTURES / 'data_stops.json').read_text()) == page, f'refresh with: {DATA_REFRESH}'
    why_slow = json.loads((FIXTURES / 'why_slow.json').read_text())
    assert [e.get('source', {}).get('table') for e in why_slow['trace']] == ['shift_kpis', 'stops', 'setups', 'stops', None, None]
    # the shift summary (a receipt per section that is not its step's) and a lens's levers (re-ranked at a visitor's rates)
    app = Workbench(store=store)
    try:
        for name in ('summary', 'money_supervisor', 'why_slow', 'kpis_week'):
            saved = json.loads((FIXTURES / f'{name}.json').read_text())
            fresh = json.loads(json.dumps(app.answer_url(saved['url'])[0]))
            refresh = (f"INVESTIGATOR_AS_OF=2026-09-30 python3 -c \"import json;from investigator.server import Workbench;"
                       f"r,_=Workbench().answer_url('{saved['url']}');r.pop('report_markdown',None);"
                       f"json.dump(r,open('tests/ui_fixtures/{name}.json','w'),separators=(',',':'),sort_keys=True)\"")
            assert (saved['sections'], saved['receipts']) == (fresh['sections'], fresh['receipts']), f'refresh with: {refresh}'
            assert [e.get('source') for e in saved['trace']] == [e.get('source') for e in fresh['trace']], f'refresh with: {refresh}'
            for part in ('charts', 'tables'):   # each bar's and each table row's rows (#95)
                assert [d.get('receipts') for d in saved[part]] == [d.get('receipts') for d in fresh[part]], f'refresh with: {refresh}'
    finally:
        app.close()


def test_the_docs_renderer_anchors_a_column_table_and_nothing_else():
    """Issue #142: a column table (a name in backticks in its first header cell, or the one name in the heading above
    it) gives each column its first cell names an id `col-<table>-<column>`; any other table is left as it was."""
    page = docsite.Renderer().render('## Order lanes (`setup_orders`)\n\n| Ours | Notes |\n| --- | --- |\n'
                                     '| `lane` | across the web |\n| `nominal_cuts`, `actual_cuts` | cuts |\n| plain | no anchor |\n\n'
                                     '## Two (`a`) and (`b`)\n\n| Line | What |\n| --- | --- |\n| `trim` | side trim |\n\n'
                                     '| Ours (`shifts`) | Notes |\n| --- | --- |\n| `crew` | the crew |\n| `lane` | repeated name, own table |\n')
    assert '<div class="table-scroll" id="col-setup_orders"' in page and '<tr id="col-setup_orders-lane">' in page
    assert '<tr id="col-setup_orders-nominal_cuts"><td><span id="col-setup_orders-actual_cuts"></span><code>nominal_cuts</code>' in page
    assert '<tr><td>plain</td>' in page and 'col-a' not in page and 'col-b' not in page and '<tr><td><code>trim</code>' in page
    assert '<tr id="col-shifts-crew">' in page and '<tr id="col-shifts-lane">' in page
    plain = docsite.Renderer().render('| Model | Cost |\n| --- | --- |\n| `gpt-small` | $1 |\n')
    assert ' id=' not in plain


# ------------------------------------------------------------------ source records (issue #95): every figure opens its rows

SOURCE_RECORDS = {   # the acceptance answers of #95's scope comment, 14 Sep 2026, and the KPI shapes beside them
    'setups': '/corr/1/day/2026-09-14/shift/2?measure=quantity&metric=setups',
    'kpis_week': '/corr/1/week/2026-09-14?measure=kpis',
    'why_slow': '/corr/1/day/2026-09-14/shift/2?measure=overview',
    'pareto': '/corr/1/month/2026-09-14?measure=pareto',
    'speedvar': '/corr/1/week/2026-09-14/shift/2?measure=speedvar&against=previous',
    'grade': '/corr/1/month/2026-09-14?measure=grade',
    'kpis_month_shift': '/corr/1/month/2026-09-14/shift/2?measure=kpis',
    'kpis_day': '/corr/1/day/2026-09-14?measure=kpis',
    'compare_months': '/corr/1/day/2026-09-14?measure=kpis&window=2026-09&compare=2026-08',
    'summary': '/corr/1/day/2026-09-14/shift/2?measure=summary',
    'quality': '/corr/1/day/2026-09-14/shift/2?measure=quality',
    'top_reasons': '/corr/1/week/2026-09-14?measure=semantic&m=downtime_minutes&by=reason&rank=most&top=5',
}


@pytest.fixture(scope='module')
def source_answers(store):
    app = Workbench(store=store)
    try:
        yield {name: app.answer_url(url)[0] for name, url in SOURCE_RECORDS.items()}
    finally:
        app.close()


def _near(want, got, places=None):
    """`got` as the tool rounded it: within half a unit of its last decimal (one unit for a figure the tool rounds from
    rounded parts), exact for a count."""
    if want is None or got is None:
        return want is None and got is None
    if isinstance(got, int):
        return want == got
    if places is None:
        text = repr(float(got))
        places = len(text.split('.')[1]) if '.' in text and 'e' not in text else 6
    return abs(want - got) <= 10 ** -min(places, 6) + 1e-9 * abs(got)


def test_each_query_step_says_how_many_rows_it_read(store, source_answers):
    """Issue #95: every step's source, and each of its `also` rows, carries `count`, the rows its filter selects; the
    count is the rows the link opens, so the query box can say "stops · 12 rows"."""
    seen = 0
    for name, result in source_answers.items():
        for entry in result['trace']:
            src = entry.get('source')
            if not src:
                continue
            for declared in [src, *src.get('also', [])]:
                assert declared.get('count') == len(dp.resolve(store, declared['url'], limit=500_000)), (name, entry['tool'], declared['url'])
                seen += 1
    why_slow = source_answers['why_slow']
    assert [e['source']['count'] for e in why_slow['trace'] if e.get('source')] == [1, 12, 33, 12]
    assert seen >= 25


def test_a_kpi_tile_opens_the_records_its_figure_counts(store, source_answers):
    """Issue #95: a period KPI tile, its bar in the KPI chart, its table row and the headline that cites it open the records
    behind the one figure: the setups a count of setups counts, the stops a stop count counts, the setups whose gross the
    MSF sums, a stop kind's stops for its percent. Each figure is recomputed here from those rows (over the step's own
    shift rows for a percent of the scheduled minutes or of the yield). Only the unexplained remainder, every waste line at
    once, keeps the shift rows."""
    checked = 0
    for name in ('setups', 'kpis_week', 'kpis_month_shift', 'kpis_day', 'compare_months'):
        result = source_answers[name]
        entry = next(e for e in result['trace'] if e['tool'] in ('get_period_kpis', 'compare_periods'))
        shift_rows = dp.resolve(store, entry['source']['url'], limit=500_000)
        assert shift_rows and {r['corrupt'] for r in shift_rows} == {False}
        urls = entry['source']['rows']['row']
        drawn = [d for d in [*result['charts'], *result['tables']] if d.get('source_result_id') == entry['result_id']]
        assert drawn and all(d.get('receipts') == urls for d in drawn), name   # the tile's bar and table row open the same rows
        for row, url in zip(entry['data']['rows'], urls):
            table = url.split('?')[0].removeprefix('/data/')
            if row['metric'] == 'unexplained_pct':
                assert table == 'shift_kpis', url
                continue
            assert table != 'shift_kpis', f'{name}: the {row["metric"]} tile opens the shift rollup {url}, not its records'
            want = kpi_from_records(row['metric'], table, dp.resolve(store, url, limit=500_000), shift_rows)
            assert _near(want, row['current']), (name, row['metric'], url, want, row['current'])
            checked += 1
    assert checked >= 100
    # "How many setups on shift 2?": the headline and the Setups tile open the 33 setups it counts
    setups = source_answers['setups']
    assert setups['sections'][0].startswith('**33 setups**')
    assert setups['receipts'][0]['url'] == '/data/setups?day=2026-09-14&shift=2'
    assert len(dp.resolve(store, setups['receipts'][0]['url'])) == 33
    week = next(e for e in source_answers['kpis_week']['trace'] if e['tool'] == 'get_period_kpis')
    stops = next(i for i, r in enumerate(week['data']['rows']) if r['metric'] == 'stops')
    assert week['source']['rows']['row'][stops] == '/data/stops?from=2026-09-14&to=2026-09-18'


def test_the_shift_tiles_open_their_records(store, source_answers):
    """Issue #95: the seven tiles of a shift (web/app.js shiftTiles) open the records behind each: the setups for speed,
    trim, dry-end waste, the setup count and throughput, a stop kind's stops for its percent of the shift's 480 minutes.
    A corrupt day's tiles read the variant with the bad record left out, which only the shift rows hold: none declared."""
    for name in ('why_slow', 'summary'):
        entry = next(e for e in source_answers[name]['trace'] if e['tool'] in ('get_shift_kpis', 'get_shift_overview'))
        row, tiles = entry['data']['rows'][0], entry['source']['tiles']
        opened = {field: dp.resolve(store, url) for field, url in tiles.items()}
        setups, feet = opened['valid_setups'], sum(r['lineal_ft'] for r in opened['valid_setups'])
        gross, trim, shear = (sum(r[c] for r in setups) for c in ('gross_sqft', 'trim_sqft', 'shear_sqft'))
        want = {'observed_shift_fpm': sum(r['lineal_ft'] for r in opened['observed_shift_fpm']) / 480,
                'maintenance_pct': sum(r['seconds'] for r in opened['maintenance_pct']) / 60 / 480 * 100,
                'operator_pct': sum(r['seconds'] for r in opened['operator_pct']) / 60 / 480 * 100,
                'dry_end_pct': sum(r['reject_sqft'] for r in opened['dry_end_pct']) / (gross - trim - shear) * 100,
                'trim_pct': sum(r['trim_sqft'] for r in opened['trim_pct']) / gross * 100,
                'valid_setups': len(setups), 'throughput_in': gross / feet * 12}
        assert set(tiles) == set(want)
        for field, value in want.items():
            assert abs(value - row[field]) < 1e-6 * max(1, abs(row[field])), (name, field, value, row[field])
        assert {r['kind'] for r in opened['maintenance_pct']} <= {'Maintenance'} and {r['kind'] for r in opened['operator_pct']} == {'Operator'}
    app = Workbench(store=store)
    try:
        corrupt, _ = app.answer_url('/corr/1/day/2026-09-14/shift/2?measure=overview&corrupt=1')
    finally:
        app.close()
    assert 'tiles' not in next(e for e in corrupt['trace'] if e['tool'] == 'get_shift_kpis')['source']


def bar_figure(y, rows):
    """A bar's value recomputed from the rows its link opens, by the column the chart draws."""
    if y in ('down_minutes', 'minutes', 'downtime_minutes'):
        return sum(r['seconds'] for r in rows) / 60
    if y == 'stops':
        return len(rows)
    if y == 'actual_fpm':   # a wet-end run's speed: its setups' feet over their elapsed minutes, stops included
        return sum(r['lineal_ft'] for r in rows) / (sum(r['seconds'] for r in rows) / 60)
    if y == 'rejected_sqft':
        return sum(r['sqft'] for r in rows)
    if y == 'volume_msf':
        return sum(r['gross_sqft'] for r in rows) / 1000
    raise AssertionError(f'no check for a bar of {y}')


def test_every_bar_and_table_row_opens_the_rows_of_its_figure(store, source_answers):
    """Issue #95 (with #21): every chart and table drawn from a step's rows carries one address per row (`receipts`), and
    the rows each opens recompute that bar's or row's figure: a reason's stops' seconds / 60 are its minutes, a wet-end
    run's setups its speed, a reject family's lines its square feet, a grade's setups its MSF. A speed-variance bucket's
    bar opens the rows its finding's receipt opens, whose figure the golden sweep's checker recomputes (run here too)."""
    figures, bars = Figures(store), 0
    for name, result in source_answers.items():
        by_id = {e['result_id']: e for e in result['trace']}
        for drawn in [*result['charts'], *result['tables']]:
            entry = by_id[drawn['source_result_id']]
            if entry['tool'] == 'get_shift_notes':
                assert 'receipts' not in drawn   # a note is a stop's comment: no figure, no row of its own
                continue
            urls = drawn['receipts']
            assert len(urls) == len(drawn['rows']) and all(u and u.startswith('/data/') for u in urls), (name, entry['tool'])
            if entry['tool'] in ('get_period_kpis', 'compare_periods'):
                continue   # the tiles' own test
            if entry['tool'] == 'get_speed_variance':   # a bucket's bar: its signed ft/min from its own rows, both weeks
                step = result['trace'].index(entry) + 1
                for i, (row, url) in enumerate(zip(drawn['rows'], urls)):
                    want = figures.speedvar(entry, 'row', i, figures.rows(url), url)
                    assert abs(want - row['gap_fpm']) <= 0.011, (name, row['bucket'], url, want, row['gap_fpm'])
                    cited = [j for j, s in enumerate(result['sections']) if s.endswith(f'(query {step} · row {i})')]
                    assert all(result['receipts'][j]['url'] == url for j in cited), (name, i, url)   # its finding's own link
                    bars += 1
                continue
            y = drawn.get('y') or {'get_grade_totals': 'volume_msf', 'get_downtime_pareto': 'minutes', 'semantic_query': 'value'}.get(entry['tool'])
            kind = entry['data']['measure'] if entry['tool'] == 'semantic_query' else y   # a semantic row's value is its measure
            for row, url in zip(drawn['rows'], urls):
                want = bar_figure(kind, dp.resolve(store, url, limit=500_000))
                assert _near(want, row[y]), (name, entry['tool'], y, url, want, row[y])
                bars += 1
    assert bars >= 80
    slow = source_answers['why_slow']
    downtime = next(c for c in slow['charts'] if c['y'] == 'down_minutes')
    other = downtime['rows'].index(next(r for r in downtime['rows'] if r['category'] == 'Other'))
    assert downtime['receipts'][other] == '/data/stops?day=2026-09-14&shift=2&reason=Other'
    speed = next(c for c in slow['charts'] if c['y'] == 'actual_fpm')
    run = next(i for i, r in enumerate(speed['rows']) if r['wet_end_id'] == 'WE20260914014')
    assert speed['receipts'][run] == '/data/setups?day=2026-09-14&shift=2&wet_end_id=WE20260914014'
    grade = source_answers['grade']['tables'][0]
    bc = next(i for i, r in enumerate(grade['rows']) if r['grade'] == '275-BC')
    assert grade['receipts'][bc] == '/data/setups?from=2026-09-01&to=2026-09-30&quality_id=275-BC'


PREVIOUS_BARS = {   # the cards of the #200 review whose previous bar opened the current window's rows
    'setups': '/corr/1/day/2026-09-14/shift/2?measure=quantity&metric=setups',
    'kpis_week': '/corr/1/week/2026-09-14?measure=kpis',
    'pareto': '/corr/1/month/2026-09-14?measure=pareto',
    'grade': '/corr/1/month/2026-09-14?measure=grade',
    'waste': '/corr/1/month/2026-09-14?measure=waste',
}


def test_a_previous_bar_opens_its_own_windows_rows(store):
    """Issue #95, the #200 review (Codex on app.js:525): a bar drawn for the window a row is compared with opens that
    window's records, and they recompute the previous figure the bar draws: the setups card's 49 setups of 11 Sep shift 2,
    the week's previous 37,180.4 MSF, August's 105.88 min of knife / slitter jams, 275-BC's previous MSF, the waste
    subchart's previous side trim and shear. A table row showing those columns opens the same rows."""
    app, checked = Workbench(store=store), 0
    try:
        answers = {name: app.answer_url(url)[0] for name, url in PREVIOUS_BARS.items()}
    finally:
        app.close()
    for name, result in answers.items():
        chart = next(c for c in result['charts'] if c.get('y2'))
        entry = next(e for e in result['trace'] if e.get('result_id') == chart['source_result_id'])
        before, now = chart['previous_receipts'], chart['receipts']
        assert len(before) == len(chart['rows']) and all(b != n for b, n in zip(before, now)), name   # never the current window
        prior = dp.resolve(store, next(a['url'] for a in entry['source']['also'] if a['label'] == 'previous window'), limit=500_000)
        for table in result['tables']:
            if table['source_result_id'] == entry['result_id']:
                assert table['previous_receipts'] == before, name
        for row, url in zip(chart['rows'], before):
            rows, table = dp.resolve(store, url, limit=500_000), url.split('?')[0].removeprefix('/data/')
            if entry['tool'] == 'get_period_kpis':
                if row['metric'] == 'unexplained_pct':
                    continue
                want = kpi_from_records(row['metric'], table, rows, prior)
            elif entry['tool'] == 'get_downtime_pareto':
                want = bar_figure('minutes', rows)
            elif entry['tool'] == 'get_grade_totals':
                want = bar_figure('volume_msf', rows)
            elif row['category'] in ('trim', 'shear'):   # a waste line's previous % of gross, from the setups of that window
                want = sum(r[f'{row["category"]}_sqft'] for r in rows) / sum(r['gross_sqft'] for r in rows) * 100
            else:
                continue
            assert _near(want, row[chart['y2']]), (name, row.get('metric') or row.get(chart['x']), url, want, row[chart['y2']])
            checked += 1
    assert checked >= 60
    setups = answers['setups']['charts'][0]
    i = next(i for i, r in enumerate(setups['rows']) if r['metric'] == 'setups')
    assert setups['rows'][i]['previous'] == 49 and setups['previous_receipts'][i] == '/data/setups?day=2026-09-11&shift=2'
    assert len(dp.resolve(store, setups['previous_receipts'][i])) == 49
    pareto = answers['pareto']['charts'][0]
    knife = next(i for i, r in enumerate(pareto['rows']) if r['category'] == 'Knife / slitter jam')
    assert pareto['previous_receipts'][knife] == '/data/stops?from=2026-08-01&to=2026-08-31&reason=Knife%20%2F%20slitter%20jam'
    assert round(bar_figure('minutes', dp.resolve(store, pareto['previous_receipts'][knife])), 2) == pareto['rows'][knife]['previous_minutes'] == 105.88


def test_a_failed_count_leaves_the_answer_whole(store, monkeypatch):
    """The #200 review: a count is a decoration of the query box. One that fails (the store's time cap, a lock wait) gives
    `count: None` and the answer main gave; the link still opens its rows."""
    app = Workbench(store=store)
    try:
        whole, _ = app.answer_url(SOURCE_RECORDS['why_slow'])

        def broken(*_):
            raise ValueError('Query exceeded two-second limit')
        monkeypatch.setattr(dp, 'count', broken)
        result, _ = app.answer_url(SOURCE_RECORDS['why_slow'])
    finally:
        app.close()
    assert result['sections'] == whole['sections'] and result['receipts'] == whole['receipts']
    declared = [d for e in result['trace'] if e.get('source') for d in [e['source'], *e['source'].get('also', [])]]
    assert declared and all(d['count'] is None and d['url'].startswith('/data/') for d in declared)


def test_the_count_cache_is_safe_across_threads(store, monkeypatch):
    """The #200 review: the server counts on several threads; a cache cleared by one never makes another's count fail."""
    import threading
    urls = [dp.table_url('stops', {'day': f'2026-09-{d:02d}', 'shift': s}) for d in (14, 15, 16, 17, 18) for s in (1, 2, 3)]
    want = {u: len(dp.resolve(store, u)) for u in urls}
    monkeypatch.setattr(dp, 'COUNT_CACHE', 3)   # clear often
    dp._COUNTS.clear()
    errors, wrong = [], []

    def work(offset):
        for k in range(60):
            url = urls[(offset + k) % len(urls)]
            try:
                if dp.count(store, url) != want[url]:
                    wrong.append(url)
            except Exception as exc:   # noqa: BLE001 - the test counts every kind
                errors.append(repr(exc))
    threads = [threading.Thread(target=work, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    dp._COUNTS.clear()
    assert not errors and not wrong, (errors[:3], wrong[:3])


if __name__ == '__main__' and sys.argv[1:2] == ['golden-receipts']:   # the golden sweep's own process (its test, above)
    golden_receipt_sweep(sys.argv[2])
