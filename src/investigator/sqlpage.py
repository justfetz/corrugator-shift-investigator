"""The blocks of `/docs/sql` (issue #190): one question followed from its words to its SQL and its rows, and the tests
behind that SQL, every block produced when the docs are built.

`docs/SQL.md` types no SQL, parameter, plan or result row, and no number. Each `{{name}}` in it is filled here by the code
the app itself runs: the offline router (`agent.route`), the URL grammar (`urls`), the semantic model's validator and
compiler (`semantic.validate`, `semantic.compile_query`), the answer (`agent.Agent.ask`, as the server answers an address)
with its receipts (`datapages.attach_sources`), and one fixed tool (`RecordStore.get_downtime_pareto`). The test blocks are
read from the test files themselves: the hand-written oracle from `tests/test_examples.py`, the value golden's plain-Python
computation from `evals/make_value_goldens.py` with its expected values from `evals/golden_values.json`, the routing and
refusal cases from `evals/golden.json`, and the reading score from `examples.reading_score`.

The page states facts about those blocks, and each one is checked here, so the build fails rather than print a page that
disagrees with the code (`PageError`): the router reads the question as the verified example's plan, the SQL the answer
ran is the statements `compile_query` returns followed by exactly the beside statements `run` names (PR #186: one per
measure the owner's reason_ranking reads beside each row), each piece of the model the page shows is in that SQL, every
bound value is the value its label names, the fixed tool's question is a routing golden that runs that tool over the same
week, the oracle is the test's own and, run here on the worked week (the test runs it in the example's other windows),
agrees with the example as the test compares them and with the answer's own rows field by field, and the value golden's
total is the answer's total.

The records are the golden window's (the window ending `evals/golden_values.json`'s `as_of`, as the image builds
`/app/prebuilt-golden`): the process's own store when it holds that window (pytest pins it), else the prebuilt folder
INVESTIGATOR_GOLDEN_PREBUILT names, else generated. The workbench passes its own store, read instead when its window
starts where the golden window starts and ends on or after it: every production day is generated from its own date-keyed
draws, so the golden window's days are the same records in it (tests/test_synth_determinism.py), and the page names the
window it was read from.
"""
import ast
from datetime import date, timedelta
import json
import os
from pathlib import Path
import re

# The worked question, asked on the golden page (examples.SCORE_DAY, shift SCORE_SHIFT under the SCORE_SCOPE scope), and the
# verified example its reading must equal, in the relative window it names.
QUESTION = 'top 5 maintenance downtime reasons this week'
EXAMPLE = 'top-maintenance-downtimes'
EXAMPLE_WINDOW = 'this_week'
REFUSED_SPLIT = 'customer'        # a split the worked plan cannot take: a stop reaches no order lane, so no customer
# The other source of SQL: a routing golden whose question one fixed tool answers, over the same week.
FIXED_CASE = 'each-reason-minutes-is-the-pareto-by-reason'
FIXED_TOOL = 'get_downtime_pareto'
REFUSAL_CASE = 'semantic-refusal-lists-every-value'
# The value golden of the same week's maintenance minutes, split another way, and the function that computes it.
VALUE_CASE = 'value-semantic-downtime-by-grade-maintenance-week-0914'
VALUE_FUNCTION = 'semantic_downtime_by_grade_case'
SHOWN_IDS = 3                     # record ids a rows table prints of each row's receipt; the receipt link holds them all
ORACLE_TEST = 'test_example_equals_its_oracle'   # the test that compares each example with its oracle (its pytest.approx tolerances)
# The DuckDB forms the page explains to a reader of other dialects, each checked to be in the compiled statements: (what the page
# calls it, a pattern of the SQL text)
DUCKDB_FORMS = (('GROUP BY ALL', r'\bGROUP BY ALL\b'), ('list(DISTINCT … ORDER BY …) and the slice after it', r'\blist\(DISTINCT .+? ORDER BY .+?\)\[1:'),
                ('/ as decimal division', r' / \d'))
# The levers the page defines (the `lever` of a model entry), each in its own words: the build fails when the model holds another
# The columns a rows statement carries beside its split and its value, as the page names them (a beside statement's, which `run` reads
# only `d0` and `value` from): any other alias in one fails the build
CARRIED = {'share_pct': 'the row\'s share of the split\'s total, which the compiler adds to a split of a sum or a count',
           'groups': 'the number of rows the split has', 'source_count': 'the receipt\'s count of records',
           'source_ids': 'the receipt\'s record ids', 'numerator': 'the ratio\'s numerator', 'denominator': 'the ratio\'s denominator'}
LEVERS = {'controllable': 'production controls it', 'schedule-driven': 'the schedule decides it', 'external': 'neither does: a power outage'}


class PageError(ValueError):
    """A block of the page could not be rendered, or the page would say something the code does not do."""


# ------------------------------------------------------------------ the store the page reads

_STORES = {}


def golden_window(root):
    from .record_store import dataset_window
    as_of = json.loads((Path(root) / 'evals' / 'golden_values.json').read_text(encoding='utf-8'))['as_of']
    return dataset_window(as_of=as_of)


def golden_store(root):
    """The golden window's store: the process's own when it holds that window, else the image's prebuilt golden folder, else
    generated once per process (about twenty seconds)."""
    from .record_store import RecordStore, dataset_window, default_store
    window = golden_window(root)
    if dataset_window() == window:
        return default_store()
    if window not in _STORES:
        _STORES[window] = RecordStore(window=window, prebuilt=os.environ.get('INVESTIGATOR_GOLDEN_PREBUILT', ''))
    return _STORES[window]


def usable(store, root):
    """Whether a given store reads the page as the golden window's does: it starts on the golden window's first day and ends
    on or after its last, so every day the page reads is the same record in it (a window's days never move, issue #35)."""
    if store is None:
        return False
    first, last = golden_window(root)
    return tuple(store.window[:1]) == (first,) and store.window[1] >= last


# ------------------------------------------------------------------ Markdown helpers

def _fence(text, lang=''):
    body = str(text)
    if '```' in body:
        raise PageError('a rendered block holds a code fence')
    return f'```{lang}\n{body}\n```'


def _json(value):
    return _fence(json.dumps(value, indent=1, ensure_ascii=False, default=str), 'json')


def _cell(value):
    return str(value).replace('|', '\\|').replace('\n', ' ')


def _code(value):
    text = str(value)
    return '`' + text.replace('`', "'") + '`' if text else ''


def _number(value):
    """A value as DuckDB returned it: a float in full (repr), an integer as an integer."""
    if isinstance(value, float):
        return repr(value)
    return str(value)


def _table(head, rows):
    out = ['| ' + ' | '.join(head) + ' |', '| ' + ' | '.join('---' for _ in head) + ' |']
    out += ['| ' + ' | '.join(_cell(c) for c in row) + ' |' for row in rows]
    return '\n'.join(out)


def _unit_label(m, before, after='', lower=True):
    """A measure's label, with its unit when the unit is not the label again ("Stops" in stops is said once)."""
    label = m['label'].lower() if lower else m['label']
    return label if m['unit'].lower() == m['label'].lower() else f'{label}{before}{m["unit"]}{after}'


def _quote(sections):
    """The card's sections as a block quote, one paragraph each, as the app prints them."""
    lines = []
    for text in sections:
        lines += [f'> {line}' if line.strip() else '>' for line in str(text).split('\n')] + ['>']
    return '\n'.join(lines[:-1])


def _function_source(path, name):
    """The source of one top-level function of a Python file, as written."""
    text = Path(path).read_text(encoding='utf-8')
    for node in ast.parse(text).body:
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return '\n'.join(text.split('\n')[node.lineno - 1:node.end_lineno])
    raise PageError(f'{Path(path).name} has no function {name}: the page shows it')


PLAIN_NAMES = ('_EXTERNAL', 'EXTERNAL_KIND', 'EXTERNAL_REASONS')   # the script's names for the owner's rule, read from targets.json


def _plain_applies_the_rule(path, records, start, end):
    """Whether the value goldens' `Plain` sums each stop under the kind the rule in targets.json gives it: the script's rule and its
    `Plain` are run here over the worked week's records, once under the owner's rule and once under a stand-in rule that names another
    reason and kind, written into a targets.json of their own, and every stop `Plain.between` returns must carry the rule's kind. A rule
    typed into the script, or computed and never applied to the stops it sums, fails one of the two."""
    import dataclasses
    import tempfile
    from collections import defaultdict
    from . import targets
    tree = ast.parse(Path(path).read_text(encoding='utf-8'))
    # every top-level statement that names the rule, run in order; one that is not a plain assignment (`.add`, `|=`, an annotated
    # assignment, an `if`) could change it in a way this run would not see, so the script must not have one
    nodes = [n for n in tree.body if not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
             and any(isinstance(x, ast.Name) and x.id in PLAIN_NAMES for x in ast.walk(n))]
    if any(not isinstance(n, ast.Assign) for n in nodes):
        return False
    nodes += [n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'Plain']
    other = sorted({st.reason for st in records} - set(targets.EXTERNAL_REASONS))[:1]
    if not nodes or not isinstance(nodes[-1], ast.ClassDef) or not other:
        return False
    code = compile(ast.Module(body=nodes, type_ignores=[]), str(path), 'exec')
    for rule in (dict(targets.EXTERNAL), {**targets.EXTERNAL, 'kind': f'{targets.EXTERNAL_KIND} (a stand-in rule)', 'reasons': other}):
        with tempfile.TemporaryDirectory() as folder:
            held = Path(folder) / 'src' / 'investigator' / 'targets.json'
            held.parent.mkdir(parents=True)
            held.write_text(json.dumps({'external': rule}), encoding='utf-8')
            namespace = {'json': json, 'Path': Path, 'replace': dataclasses.replace, 'date': date, 'defaultdict': defaultdict,
                         'ROOT': Path(folder)}
            try:
                exec(code, namespace)
                summed = namespace['Plain']({'stops': list(records), 'shifts': []}).between('stops', start, end)
            except Exception:   # a script this cannot run cannot back the sentence either
                return False
        if sorted((st.stop_id, st.kind) for st in summed) != sorted(
                (st.stop_id, rule['kind'] if st.reason in rule['reasons'] else st.kind) for st in records):
            return False
    return True


def _loader_applies_the_rule(path):
    """Whether the call that fills the store's `stops` table (`tables["stops"].append(...)`) gives each row its kind through
    `targets.stop_kind`: the page says the store applies the rule there, as it loads the records."""
    for call in ast.walk(ast.parse(Path(path).read_text(encoding='utf-8'))):
        if isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute) and call.func.attr == 'append' \
                and isinstance(call.func.value, ast.Subscript) and isinstance(call.func.value.slice, ast.Constant) \
                and call.func.value.slice.value == 'stops' and getattr(call.func.value.value, 'id', None) == 'tables':
            return any(isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute) and c.func.attr == 'stop_kind'
                       and getattr(c.func.value, 'id', None) == 'targets' for c in ast.walk(call))
    return False


def _stop_kinds(store, root, start, end, kinds, kept):
    """The kinds the page names for planned maintenance and a power outage, and the owner's rule between a power outage's record and
    the kind it is counted as (the coordinator's review of PR #191 at e48890c). The generator logs a power outage as maintenance; the
    owner's rule (`external` in targets.json) counts it as External whatever its record says, the store applies the rule as it loads
    the records (record_store.py, through `targets.stop_kind`), and the value goldens' `Plain` applies it too. Every word is read from
    `targets`, the store's table and the worked week's own records, and the build fails when one of them no longer holds."""
    from . import record_store, targets
    first, last = start.isoformat(), end.isoformat()
    with store._lock:
        records = [st for day in store.production_days if first <= day <= last for st in store._day_records(day)['stops']]
    table = {r['stop_id']: r['kind'] for r in store._fetch('SELECT stop_id, kind FROM stops WHERE production_date BETWEEN ? AND ?',
                                                            [start, end], max(len(records), 1))}
    if not records or len(table) != len(records) or any(table.get(st.stop_id) != targets.stop_kind(st.kind, st.reason) for st in records):
        raise PageError('the store does not count each stop of the worked week as targets.stop_kind does: the page says it applies the '
                        'owner\'s rule as it loads the records')
    if not _loader_applies_the_rule(record_store.__file__):
        raise PageError('in record_store.py the call that fills the stops table no longer gives each row its kind through '
                        'targets.stop_kind: the page says the store applies the rule there, as it loads the records')
    if not _plain_applies_the_rule(Path(root) / 'evals/make_value_goldens.py', records, start, end):
        raise PageError('Plain no longer applies the owner\'s rule from targets.json: the page says the value goldens\' records count a '
                        'power outage as the store does')
    who, _, when = str(targets.EXTERNAL.get('source', '')).partition(', ')
    try:
        ruled = date.fromisoformat(when)
    except ValueError:
        raise PageError(f'the rule that counts a stop as {targets.EXTERNAL_KIND} has no date: {targets.EXTERNAL.get("source")}') from None
    if who != 'owner':
        raise PageError(f'the rule that counts a stop as {targets.EXTERNAL_KIND} is not the owner\'s ({targets.EXTERNAL.get("source")}): '
                        'the page says it is')

    def counted_as(reason):
        return [r['kind'] for r in store._fetch('SELECT DISTINCT kind FROM stops WHERE reason = ? ORDER BY kind', [reason], 10)]

    def logged_as(reason):
        return sorted({st.kind for st in records if st.reason == reason})

    out = {}
    planned = 'Planned maintenance'    # "Scheduled" is planned maintenance (the coordinator's review of PR #191, item 7)
    held, logged = counted_as(planned), logged_as(planned)
    if len(held) != 1 or held != logged or held[0] not in kinds or held[0] == kept or planned in targets.EXTERNAL_REASONS:
        raise PageError(f'the stops of {planned} are counted as {held} and logged as {logged}: the page says they are logged as one kind '
                        'of their own, not the one asked')
    out['kind.planned'] = _code(held[0])
    external, reasons = targets.EXTERNAL_KIND, sorted(targets.EXTERNAL_REASONS)
    logged = {reason: logged_as(reason) for reason in reasons}
    beyond = [r['reason'] for r in store._fetch('SELECT DISTINCT reason FROM stops WHERE kind = ? AND reason NOT IN (SELECT unnest(?))',
                                                [external, reasons], 10)]
    if not reasons or beyond or external not in kinds or external == kept or any(counted_as(r) != [external] for r in reasons) \
            or any(len(k) != 1 or k[0] == external for k in logged.values()):
        raise PageError(f'the owner\'s rule counts {reasons} as {external}; the store counts them as '
                        f'{ {r: counted_as(r) for r in reasons} }, also counts {beyond} as {external}, and the worked week\'s records '
                        f'log them as {logged}: the page says the records log each as one other kind and the store counts it as {external}')
    said = ' or '.join(f'{"an" if r[0].lower() in "aeiou" else "a"} {r.lower()}' for r in reasons)
    out['kind.external'] = f'{said} {"is" if len(reasons) == 1 else "are"} counted as {_code(external)}'
    as_logged = ' and '.join(f'{"an" if r[0].lower() in "aeiou" else "a"} {r.lower()} as {_code(logged[r][0])}' for r in reasons)
    out['kind.rule'] = (f'The records log {as_logged}: {"it" if len(reasons) == 1 else "each"} is counted as {_code(external)} by the owner\'s '
                        f'rule of {ruled.strftime("%-d %B %Y")} ({_code("external")} in {_code("targets.json")}), whatever kind its record '
                        f'gives it. The store applies the rule as it loads the records ({_code("record_store.py")}, through '
                        f'{_code("targets.stop_kind")}), so its {_code("stops")} table holds {said} as {_code(external)}; `plain`, the value '
                        'goldens\' copy of the records ([below](#value-goldens-the-numbers-computed-a-second-way)), applies it too.')
    out['value.plain'] = (f'{_code("Plain")}, in the same file, reads {_code("external")} from {_code("targets.json")} itself and counts {said} '
                          f'as {_code(external)}, not as the {" or ".join(_code(k) for k in sorted({k[0] for k in logged.values()}))} its record '
                          'logs, as the store does ([above](#the-question-and-its-reading)).')
    return out


def _constant(path, name):
    for node in ast.parse(Path(path).read_text(encoding='utf-8')).body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in node.targets):
            return ast.literal_eval(node.value)
    raise PageError(f'{Path(path).name} has no constant {name}')


def _tolerances(path, name):
    """{the name each pytest.approx compares: its abs tolerance} in one test function, read from its syntax tree: the tolerance
    the oracle comparison uses, never a substring of its text (the coordinator's review of PR #191, item 2). One tolerance per name,
    `abs=` only, a number: anything else is a comparison the page cannot describe."""
    out = {}
    for node in ast.walk(ast.parse(_function_source(path, name))):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == 'approx'):
            continue
        keywords = {k.arg: k.value for k in node.keywords}
        if len(node.args) != 1 or not isinstance(node.args[0], ast.Name) or set(keywords) != {'abs'}:
            raise PageError(f'{name} compares with pytest.approx(...) other than one name within abs=: the page cannot say how')
        value = ast.literal_eval(keywords['abs'])
        if not isinstance(value, (int, float)) or out.get(node.args[0].id, value) != value:
            raise PageError(f'{name} compares {node.args[0].id} within more than one tolerance')
        out[node.args[0].id] = value
    return out


def _agrees(actual, expected, tolerance):
    """As test_example_equals_its_oracle compares a field: None or a string by equality, a number within its abs= tolerance."""
    if expected is None or isinstance(expected, str):
        return actual == expected
    return actual is not None and not isinstance(actual, str) and abs(actual - expected) <= tolerance


def _segments(name):
    """The labels of one segmented control of the page (web/app.js `SEGMENTS`): [(value, label)]."""
    text = (Path(__file__).parent / 'web' / 'app.js').read_text(encoding='utf-8')
    found = re.search(rf"\bSEGMENTS=\{{[^;]*?\b{name}:\[(.*?)\]\]", text)
    if not found:
        raise PageError(f'web/app.js has no {name} control in SEGMENTS: the page names it')
    return re.findall(r"\['([^']*)','([^']*)'\]", found.group(1) + ']')


def _case(root, path, case_id):
    cases = json.loads((Path(root) / path).read_text(encoding='utf-8'))['cases']
    found = [c for c in cases if c.get('id') == case_id]
    if len(found) != 1:
        raise PageError(f'{path} holds no case {case_id!r}: the page shows it')
    return found[0]


def _bound(statement, labels):
    """A statement's bound values beside the `?` each fills, in order. `labels` are (the value the page expects, what it is):
    every value must be named, and be the value its name says."""
    if len(labels) != len(statement.params) or statement.sql.count('?') != len(statement.params):
        raise PageError(f'the {statement.name} statement binds {len(statement.params)} values for '
                        f'{statement.sql.count("?")} placeholders, and the page names {len(labels)}')
    for value, (expected, label) in zip(statement.params, labels):
        if value != expected:
            raise PageError(f'the {statement.name} statement binds {value!r} where the page names {label} ({expected!r})')
    rows = []
    for i, (value, (_, label)) in enumerate(zip(statement.params, labels)):
        shown = value.isoformat() if isinstance(value, date) else _number(value)
        rows.append([str(i + 1), _code(shown), label])
    return _table(['Placeholder', 'Bound value', 'What it binds'], rows)


# ------------------------------------------------------------------ the page

def figures(root, store=None):
    """{name: Markdown} for every `{{name}}` of docs/SQL.md. `store` is used when it holds the days the page reads, else the
    golden window's store. Raises PageError (or the code's own error) when a block cannot be rendered or a check fails."""
    from . import agent, datapages, examples, semantic, urls
    from .record_store import parse_window
    from .docsite import RENDERED_SOURCES
    root = Path(root)
    for source in RENDERED_SOURCES:
        if not (root / source).is_file():
            raise PageError(f'{source} is not under {root}: the page reads it')
    mdl = semantic.model()
    day, shift, scope = examples.SCORE_DAY, examples.SCORE_SHIFT, examples.SCORE_SCOPE
    by_id = {e['id']: e for e in examples.load(mdl=mdl)}
    example = by_id[EXAMPLE]
    (want,), _ = examples.queries(example, day, EXAMPLE_WINDOW, mdl)
    _, _, start, end = parse_window(want['window'])
    fixed_case = _case(root, 'evals/golden.json', FIXED_CASE)
    if not usable(store, root):
        store = golden_store(root)
    out = {'page.day': date.fromisoformat(day).strftime('%A %-d %B %Y'), 'page.shift': str(shift),
           'store.first': store._first.isoformat(), 'store.last': store._last.isoformat(),
           'question': _code(QUESTION), 'example.id': _code(EXAMPLE), 'example.question': f'"{example["question"]}"'}

    # Terms (the coordinator's review of PR #191, item 7): the Window control's choices, the 4-4-5 period, from the code that holds them
    from .record_store import FISCAL_START, fiscal_period
    windows = dict(_segments('period'))
    if list(windows) != ['day', 'week', 'month', 'accounting']:
        raise PageError(f'the Window control offers {list(windows)}: the page describes day, week, month and the accounting period')
    out['window.day'], out['window.week'], out['window.month'], out['window.fiscal'] = (_code(windows[k]) for k in windows)
    periods, moment = [], FISCAL_START
    while not periods or fiscal_period(moment)[2] == 0:
        periods.append(fiscal_period(moment))
        moment = periods[-1][1] + timedelta(days=1)
    held = fiscal_period(date.fromisoformat(day))
    pattern = [p[4] for p in periods[:3]]
    if [p[4] for p in periods] != pattern * (len(periods) // len(pattern)):
        raise PageError('the 4-4-5 periods no longer repeat one pattern of weeks')
    out['term.fiscal'] = (f'the {"-".join(map(str, pattern))} period, the plant\'s accounting period: its year is {sum(p[4] for p in periods)} '
                          f'calendar weeks, Monday to Sunday, in {len(periods)} periods of {", ".join(map(str, pattern[:-1]))} and {pattern[-1]} weeks '
                          f'in turn (the plant runs Monday to Friday, so a period holds its weeks\' production days). The year that holds the page '
                          f'starts on {FISCAL_START.strftime("%A %-d %B %Y")} and each earlier year {sum(p[4] for p in periods)} weeks before it, so '
                          f'{date.fromisoformat(day).strftime("%-d %B")} is in P{held[3]}, {held[0].strftime("%A %-d %B")} to '
                          f'{held[1].strftime("%A %-d %B %Y")}')

    # 1. The reading: the router's plan, which must be the verified example's.
    context = agent.Context(day, shift, scope=scope, period='day')
    request, read_context = agent.route(QUESTION, context, store.production_days, store)
    plan = request.get('plan') or []
    if request.get('intent') != 'semantic' or len(plan) != 1 or plan[0]['tool'] != semantic.TOOL:
        raise PageError(f'the router no longer reads {QUESTION!r} into one semantic query: {request.get("intent")}')
    arguments = plan[0]['arguments']
    try:   # what the hand router alone makes of the words, as parse_request runs it before the semantic parser reads them
        hand = agent._parse_request(QUESTION, read_context)
        agent.catch_all_guard(agent.correct_typos(QUESTION.lower()), hand)
    except ValueError as exc:
        out['hand.reading'] = f'would refuse it ("{_cell(exc)}")'
    else:
        tools = [s['tool'] for s in hand.get('plan') or [] if s['tool'] != 'render_chart']
        if semantic.TOOL in tools:
            raise PageError('the hand router now answers the worked question itself: the page says the parser does')
        # each tool said in its schema's own words (agent.TOOL_SCHEMAS), never a description typed here (item 5)
        schemas = {t['name']: t['description'] for t in agent.TOOL_SCHEMAS}
        if any(t not in schemas for t in tools):
            raise PageError(f'the hand router answers it with {tools}, a tool with no schema to describe it')
        said = '; '.join(f'{_code(t)}, "{_cell(schemas[t].split(";")[0].rstrip("."))}" in its schema' for t in tools)
        out['hand.reading'] = (f'would answer it with {said}, rather than the ranking asked,' if tools else
                               f'would answer it as its {_code(hand.get("intent"))} card, not the ranking asked,')
    from . import semantic_parse
    out['words.rank'] = ', '.join(f'"{w}"' for w in semantic_parse.RANK)
    out['words.split'] = ', '.join(f'"{w}"' for w in semantic_parse.GROUP)
    read = {k: arguments.get(k) for k in want}
    if read != {**want, 'window': read['window']} or semantic.parse_window(read['window'])[2:] != (start, end):
        raise PageError(f'the router reads {QUESTION!r} as {read}, not as the verified example {EXAMPLE} in {EXAMPLE_WINDOW}: {want}')
    out['plan'] = _json(arguments)
    out['window.start'], out['window.end'] = start.isoformat(), end.isoformat()

    # The answer, as the server answers its address: the URL resolved against the store, the agent, the receipts.
    address = urls.canonical_url(request, read_context, machine_id=store.machine_id)
    resolved = urls.resolve_url(address, store)
    resolved['context'].history = resolved['history']
    analysis = store.day_analysis(resolved['day'], corrupt=resolved['corrupt'])
    try:
        result = agent.Agent(analysis).ask(resolved['text'], resolved['context'], request=resolved['request'])
    finally:
        analysis.close()
    datapages.attach_sources(result, resolved['corrupt'])
    steps = [e for e in result['trace'] if e.get('ok') and e['tool'] == semantic.TOOL]
    if result.get('status') != 'complete' or len(steps) != 1:
        raise PageError(f'the answer to {address} did not run one semantic query: {result.get("status")}')
    entry = steps[0]
    data = entry['data']
    out['address'] = f'[{_code(address)}]({address})'
    read_as = [s for s in result['sections'] if s.startswith('Read as:')]
    if len(read_as) != 1:
        raise PageError('the answer has no Read as line')
    out['read_as'] = _quote(read_as)
    if re.search(r'\b(first|top) ', read_as[0]):
        out['read_as.limit'] = 'The line names the limit too.'
    elif data['groups'] <= arguments['limit']:
        out['read_as.limit'] = (f'The line leaves the limit out because it cuts nothing: this week the split has {data["groups"]} rows, no '
                                f'more than the limit, so every row is listed. The limit is in the plan and in the address (`top=`).')
    else:
        raise PageError('the Read as line leaves out a limit that cuts rows')
    kinds = semantic.store_values('kind', store, mdl) or []
    out['kinds'] = ', '.join(_code(k) for k in kinds)
    # the kind the store counts planned maintenance and a power outage under, the kind the worked week's records log each under, and
    # the owner's rule between the two, read from targets (the coordinator's review of PR #191 at e48890c)
    out.update(_stop_kinds(store, root, start, end, kinds, arguments['filters'].get('kind')))
    from . import targets
    # every lever a figure can carry (semantic._lever): a measure's, a band's, or a value's own (planned maintenance, a power outage)
    levers = sorted(({mdl.levers[m] for m in mdl.measures} | {b['lever'] for b in targets.BANDS.values() if b.get('lever')}
                     | {mdl.value_lever(name, v) for name, d in mdl.dimensions.items() if d.get('value_levers') or d.get('external')
                        for v in semantic.store_values(name, store, mdl) or []}) - {None})
    if set(levers) != set(LEVERS):
        raise PageError(f'the model holds the levers {levers}: the page defines {sorted(LEVERS)}')
    out['model.levers'] = ', '.join(f'{_code(lever)} ({LEVERS[lever]})' for lever in LEVERS)
    own = sorted({(v, mdl.value_lever(name, v)) for name, d in mdl.dimensions.items() if d.get('value_levers') or d.get('external')
                  for v in semantic.store_values(name, store, mdl) or [] if mdl.value_lever(name, v)})
    out['model.value_levers'] = ', '.join(f'{_code(v)} is {_code(lever)}' for v, lever in own)
    if valid_kind := arguments['filters'].get('kind'):
        if valid_kind not in kinds:
            raise PageError(f'the records hold no stop kind {valid_kind}')
    finding = next(s for s in result['sections'] if not s.startswith('Read as:'))   # the card leads with its reading (#172), then this
    out['card'] = _quote([finding])
    out['card.tools'] = ', '.join(_code(e['tool']) for e in result['trace'])
    ref = re.search(r'\(query (\d+) · row (\d+)\)', finding)
    step = result['trace'].index(entry) + 1
    if not ref or (int(ref.group(1)), int(ref.group(2))) != (step, 0):
        raise PageError('the first finding does not cite the first row of the semantic query')
    out['card.ref'] = (f'`query {step} · row 0` is the first row of step {step}, the semantic query\'s rows statement. Steps count from 1 '
                       'in the order they ran, and rows from 0 in the order the step returned them.')

    # 2. Validation: the plan as validate returns it, and one plan it refuses.
    valid = semantic.validate(arguments, store)
    refused_plan = {**arguments, 'group_by': [REFUSED_SPLIT]}
    try:
        semantic.validate(refused_plan, store)
    except semantic.SemanticError as exc:
        out['refused.plan'] = _json(refused_plan)
        out['refused.message'] = _quote([str(exc)])
    else:
        raise PageError(f'validate accepted a split by {REFUSED_SPLIT}: the page shows it refused')
    out['refused.split'] = _code(REFUSED_SPLIT)

    # 3. The model entries the compiler reads, and what each becomes in the SQL.
    measure = mdl.measures[valid.measure]
    spec = json.loads(semantic.MODEL_PATH.read_text(encoding='utf-8'))
    entries = {'measure': next(m for m in spec['measures'] if m['name'] == valid.measure),
               'dimensions': [{k: d[k] for k in ('name', 'label', 'type', 'entity', 'expr') if k in d}
                              for d in spec['dimensions'] if d['name'] in (*valid.group_by, *valid.filters)],
               'physical': {measure['entity']: spec['physical']['entities'][measure['entity']]}}
    entries['measure'] = {k: v for k, v in entries['measure'].items() if k not in ('synonyms', 'tool')}
    out['model.measure'] = _json(entries['measure'])
    out['model.dimensions'] = _json(entries['dimensions'])
    out['model.physical'] = _json(entries['physical'])
    out['model.entity'] = _code(measure['entity'])
    out['model.table'] = _code(spec['physical']['entities'][measure['entity']]['table'])
    part = semantic._Part(mdl, measure['entity'], valid.group_by, valid.filters, valid.shift, measure)
    pieces = [('the measure', _code(entries['measure']['expr']) + f', aggregated as {entries["measure"]["agg"]}',
               semantic._aggregate(mdl, valid.measure)),
              ('the table it reads', f'{_code(measure["entity"])} in the physical block', part.source()),
              ('the window', 'every entity\'s `production_date`', part.where[0])]
    pieces += [(f'the split by {dim}', _code(mdl.dimensions[dim]['expr']), sql) for dim, sql in part.dims]
    pieces += [(f'the filter on {dim}', _code(mdl.dimensions[dim]['expr']) + ' equal to a bound value', f'{part._dimension(dim)} = ?')
               for dim in valid.filters]
    pieces.append(('the receipt', f'the entity\'s id, {_code(spec["physical"]["entities"][measure["entity"]]["id"])}', part.ids()))

    # 4. The compiled statements, exactly as compile_query returns them, and the proof that they are what the answer ran.
    fill = bool(valid.group_by) and (mdl.dimensions[valid.group_by[0]]['type'] == 'time' or semantic.store_values(valid.group_by[0], store, mdl) is not None)
    compiled = semantic.compile_query(valid, mdl, zero_fill=fill, bounds=(store._first, store._last))
    ran = data['trace']
    # The measures `run` reads beside a ranking (PR #186: the owner's reason_ranking), each by a statement of its own over the same
    # records, split the same way: the plan with that measure, in the split's own order, at the most rows one request lists, compiled
    # here as `run` compiles it. The trace must be compile_query's statements followed by exactly these, one per measure the answer
    # names beside it, in order; anything else fails the build (the catch-up with main, item 2).
    beside = list(semantic.beside_of(mdl, valid))
    if list(data.get('beside') or []) != beside:
        raise PageError(f'the answer names other measures beside the ranking than the model reads beside its split: '
                        f'{data.get("beside")}, the model {beside}')
    besides = []
    for name in beside:
        sub_plan = {**{k: v for k, v in valid.to_arguments().items() if k != 'share'}, 'measure': name, 'compare': None,
                    'order': 'dimension', 'limit': semantic.MAX_LIMIT}
        sub = semantic.validate(sub_plan, store, mdl)
        found = [s for s in semantic.compile_query(sub, mdl, bounds=(store._first, store._last)).statements if s.name == 'groups']
        if len(found) != 1:
            raise PageError(f'the plan of {name} beside the ranking compiles to {len(found)} rows statements')
        besides.append((name, sub_plan, sub, found[0]))
    expected = list(compiled.statements) + [b[3] for b in besides]
    if ran['sql'] != ';\n'.join(s.sql for s in expected) or ran['parameters'] != [[semantic._plain(p) for p in s.params] for s in expected]:
        raise PageError('the SQL the answer ran is not the statements compile_query returns for its plan followed by the beside '
                        'statements run names')
    whole = '\n'.join(s.sql for s in compiled.statements)
    for name, _, sql in pieces:
        if sql not in whole:
            raise PageError(f'{name} ({sql}) is not in the compiled SQL')
    for name, pattern in DUCKDB_FORMS:   # the forms the page explains (item 3): each is in the statements, or the page says what is not
        if not re.search(pattern, whole):
            raise PageError(f'the DuckDB form {name} the page explains is not in the compiled SQL')
    out['pieces'] = _table(['Piece', 'In the model', 'In the SQL'], [[n, m, _code(s)] for n, m, s in pieces])
    labels_of = {'groups': 'the rows, one per reason', 'total': 'the total over every row'}
    if [s.name for s in compiled.statements] != list(labels_of):
        raise PageError(f'compile_query returns other statements than the page describes: {[s.name for s in compiled.statements]}')
    # The LIMIT the rows statement binds is the plan's limit (the coordinator's review of PR #191, item 1), or the plan's limit and the
    # rows a ranking of stops reads beyond it (`Compiled.extra`, PR #186: the values it sets apart, shown beside the N it ranks), which
    # the page then says; any other bound fails the build
    extra = compiled.extra
    if extra:
        lever, dim_of = semantic._lever(mdl, valid.measure, {}, valid.filters), valid.group_by[0]
        apart = [v for v in semantic.store_values(dim_of, store, mdl) or []
                 if semantic.set_apart(measure['entity'], mdl.value_lever(dim_of, v), lever)]
        if len(apart) != extra:
            raise PageError(f'the rows statement reads {extra} rows beyond the plan\'s limit, and the page cannot name them: {apart}')
        listed = [r['label'] for r in data['rows'] if r[dim_of] in apart]
        if listed:
            here = f'Here {", ".join(listed)} came back and {"is" if len(listed) == 1 else "are"} listed apart.'
        else:
            # why none came back, read from the store: each set-apart value is counted under kinds the plan's kind filter does not keep
            # (a power outage by the owner's rule, whatever kind its record logs; the kinds sentence above names the rule)
            kept = valid.filters.get('kind')
            counted = {v: [r['kind'] for r in store._fetch(f'SELECT DISTINCT kind FROM stops WHERE {dim_of} = ? ORDER BY kind', [v], 10)]
                       for v in apart} if dim_of == 'reason' else {}
            if kept is not None and counted and all(kinds and kept not in kinds for kinds in counted.values()):
                named = ' and '.join(f'{_code(v)} as {", ".join(_code(k) for k in kinds)}'
                                     + (" (the owner's rule above)" if v in targets.EXTERNAL_REASONS else '') for v, kinds in counted.items())
                here = f'Here the kind filter keeps none of them: the store counts {named}, never as {_code(kept)}, so the answer lists only the rows that rank.'
            else:
                here = 'Here none of them came back before the last row that ranks, so the answer lists only the rows that rank.'
        out['compiled.limit'] = (f'The rows statement binds {valid.limit + extra} where the plan\'s limit is {valid.limit}: the plan\'s limit and '
                                 f'room for the {extra} values a ranking of stops sets apart ({", ".join(_code(v) for v in apart)}, whose lever is '
                                 f'not the measure\'s). The {_code("LIMIT")} is only a count of rows: the statement returns the first '
                                 f'{valid.limit + extra} by value, whatever they are, so that when those values come among them the {valid.limit} '
                                 f'that rank still come back. Then `run`, in Python, keeps the first {valid.limit} rows that rank and any set-apart '
                                 f'row before the last of them, and drops the rest. ' + here)
    else:
        out['compiled.limit'] = (f'The rows statement\'s last bound value is the plan\'s limit, {valid.limit}, the rows it returns at most; '
                                 'the total statement returns one row.')
    blocks = []
    for statement in compiled.statements:
        labels = [(start, 'the window\'s first production day'), (end, 'the window\'s last production day')]
        if valid.shift is not None:
            labels.append((valid.shift, 'the shift'))
        labels += [(value, f'the {dim} filter') for dim, value in valid.filters.items()]
        labels.append(((valid.limit + extra, f'the plan\'s limit, {valid.limit}, and room for the {extra} values set apart') if extra else
                       (valid.limit, 'the plan\'s limit, the rows the statement returns at most')) if statement.name == 'groups' else (1, 'one row'))
        blocks.append(f'**{_cell(statement.name)}**: {labels_of.get(statement.name, statement.name)}.\n\n{_fence(statement.sql, "sql")}\n\n'
                      + _bound(statement, labels))
    out['compiled'] = '\n\n'.join(blocks)
    out['compiled.count_words'] = ' and '.join(_code(s.name) for s in compiled.statements)

    # The beside statements (the catch-up with main, item 3): the owner's rule that names them, the fields their plans change, and
    # each statement with its bound values, from the run above
    dim = valid.group_by[0]
    rules = [r for r in mdl.spec['defaults']['rules'] if (r.get('applies') or {}).get('dimension') == dim
             and (r.get('applies') or {}).get('measure') == valid.measure and (r['applies'].get('beside') or []) == beside]
    if beside and len(rules) != 1:
        raise PageError(f'no one rule of the model\'s defaults reads {beside} beside a ranking of {dim} by {valid.measure}: the page names it')
    if beside:
        rule = rules[0]
        out['beside.rule'] = (f'{_code(rule["id"])} in the model\'s `defaults`, ruled by the {rule["ruled_by"]} on '
                              f'{date.fromisoformat(rule["ruled_on"]).strftime("%-d %B %Y")}: "{_cell(rule["rule"])}"')
        out['beside.measures'] = ' and '.join(f'{_code(n)} ({_unit_label(mdl.measures[n], ", in ")})' for n in beside)
        out['beside.columns'] = ' and '.join(_code(f'beside_{n}') for n in beside)
        base = {k: v for k, v in valid.to_arguments().items() if k != 'share'}
        changed = [k for k in ('measure', 'order', 'limit') if any(b[1].get(k) != base.get(k) for b in besides)]
        if {k for b in besides for k in b[1] if b[1][k] != base.get(k)} != set(changed) or len(changed) != 3:
            raise PageError(f'run changes other fields of the plan for a measure beside it than the measure, the order and the limit')
        out['beside.plan'] = _table(['Field', 'The worked plan', *(f'Beside: {_code(n)}' for n in beside)],
                                    [[_code(k), _code(json.dumps(base.get(k))), *(_code(json.dumps(b[1][k])) for b in besides)] for k in changed])
        out['beside.limit'] = str(semantic.MAX_LIMIT)
        # one request reads every value of the split (the reviewer's read of the catch-up, gap 1: the cap is a LIMIT, so a split with more
        # values than it would lose the rest silently, never refuse): the build checks the records hold no more than one request lists
        held = semantic.store_values(dim, store, mdl) or []
        if not held or len(held) > semantic.MAX_LIMIT:
            raise PageError(f'the records hold {len(held)} values of {dim}: the page says one beside statement reads them all')
        out['beside.cap'] = (f'the records hold {len(held)} stop reasons, so one request reads every reason of the split, whatever its rank, '
                             f'and each ranked row finds its value.')
        # every row of the worked answer has records under the filter (largest first lists none without), and each row's stops are its
        # own records (gap 2: a fewest-first ranking lists reasons with no stop, whose values beside read none and no value)
        if not {'stops', 'minutes_per_stop'} <= set(beside):
            raise PageError(f'the answer reads {beside} beside its rows: the page says each row\'s stops and minutes per stop')
        if any(not row['source_count'] or row['beside_stops'] != row['source_count'] for row in data['rows']):
            raise PageError('a row of the worked answer has no stop under the filter, or its stops beside it are not its own records')
        if not ({'count'} <= set(semantic.ADDITIVE) and 'ratio' not in semantic.ADDITIVE):
            raise PageError('a reason with no stop no longer reads none for a count and no value for a ratio beside the ranking')
        out['beside.found'] = ('Here, largest first, every listed reason has stops under the filter, so every row finds its own: the build checks '
                               'that each row\'s stops beside it are the records its minutes summed. A fewest-first ranking can list a reason '
                               'with no stop under the filter; that row reads no stops and no minutes per stop.')
        beside_blocks = []
        for name, _, sub, statement in besides:
            m = mdl.measures[name]
            if m['agg'] == 'ratio':
                made = (f'the ratio of {_code(m["numerator"])} over {_code(m["denominator"])}: `numerator` is '
                        f'{_code(semantic._aggregate(mdl, m["numerator"]))} and `denominator` {_code(semantic._aggregate(mdl, m["denominator"]))}, '
                        f'and `value` divides them')
                parts = [semantic._aggregate(mdl, m['numerator']), semantic._aggregate(mdl, m['denominator']), 'numerator / nullif(denominator, 0)']
            else:
                made = f'aggregated as {m["agg"]}: `value` is {_code(semantic._aggregate(mdl, name))}'
                parts = [semantic._aggregate(mdl, name) + ' AS value']
            if any(p not in statement.sql for p in parts) or 'ORDER BY d0 ASC' not in statement.sql:
                raise PageError(f'the statement beside the ranking for {name} is not the one the page describes: {parts}')
            labels = [(start, 'the window\'s first production day'), (end, 'the window\'s last production day')]
            if sub.shift is not None:
                labels.append((sub.shift, 'the shift'))
            labels += [(value, f'the {d} filter') for d, value in sub.filters.items()]
            labels.append((semantic.MAX_LIMIT, 'the most rows one request lists'))
            beside_blocks.append(f'**{_code(name)}** ({_cell(m["label"])}: {_cell(m["description"][:1].lower() + m["description"][1:].rstrip("."))}), {made}; each row\'s value '
                                 f'is its `beside_{name}`.\n\n{_fence(statement.sql, "sql")}\n\n' + _bound(statement, labels))
        out['beside.statements'] = '\n\n'.join(beside_blocks)
        if not all(' AS d0, ' in b[3].sql for b in besides):
            raise PageError('a beside statement no longer names its split d0: the page says run matches its rows by it')
        out['beside.key'] = '`d0`'
        carried = []
        for name, _, _, statement in besides:
            aliases = [a for a in re.findall(r'\bAS (\w+)', statement.sql) if a not in ('d0', 'value')]
            unknown = [a for a in aliases if a not in CARRIED]
            if unknown or not aliases:
                raise PageError(f'the statement beside the ranking for {name} carries {unknown or "no column"} the page cannot name')
            carried.append(f'the one for {_code(name)} also has ' + ', '.join(f'{_code(a)} ({CARRIED[a]})' for a in dict.fromkeys(aliases)))
        out['beside.carried'] = '; '.join(carried)
        out['trace.statements'] = (f'the compiled statements above followed by the beside statements: {" and ".join(_code(s.name) for s in compiled.statements)}, '
                                   f'then one for each of {" and ".join(_code(n) for n in beside)}, in that order and nothing else')
    else:
        raise PageError('the worked plan reads no measure beside its ranking: the page explains the beside statements')
    out['trace.sql'] = _fence(ran['sql'], 'sql')
    out['trace.parameters'] = _fence(json.dumps(ran['parameters']), 'json')

    # 5. The rows, with their receipts.
    rows_links = (entry.get('source') or {}).get('rows', {}).get('row') or []
    if len(rows_links) != len(data['rows']) or not all(rows_links):
        raise PageError('a row of the answer has no receipt link')
    dim = valid.group_by[0]
    table = []
    for row, link in zip(data['rows'], rows_links):
        ids = ', '.join(_code(i) for i in row['source_ids'][:SHOWN_IDS]) + (', …' if len(row['source_ids']) > SHOWN_IDS else '')
        if any(f'beside_{n}' not in row for n in beside):
            raise PageError(f'the row {row["label"]} carries no value of a measure the answer reads beside it')
        table.append([row['label'], _code(_number(row['value'])), _code(_number(row['share_pct'])),
                      *(_code(_number(row[f'beside_{n}'])) for n in beside), _code(row['source_count']), ids, f'[the rows]({link})'])
    table.append(['**Total**', _code(_number(data['value'])), '', *('' for _ in beside), _code(data['source_count']), '',
                  f'[the rows]({entry["source"]["url"]})'])
    out['rows'] = _table([mdl.dimensions[dim]['label'], f'Value ({measure["unit"]})', 'Share %',
                          *(_unit_label(mdl.measures[n], ' (', ')', lower=False) for n in beside),
                          '`source_count`', '`source_ids` (the first)', 'Receipt in /data'], table)
    out['rows.beside'] = (f'Share % is each row\'s `share_pct`, from the rows statement\'s window function, and '
                          + ' and '.join(f'{mdl.measures[n]["label"]} its {_code(f"beside_{n}")}' for n in beside)
                          + ', from the beside statements. The total row has no share or value beside it: the answer reads them for each row only.')
    out['rows.first'] = _code(data['rows'][0]['label'])
    out['receipt.cap'] = str(semantic.SOURCE_ID_CAP)
    out['receipt.url'] = f'[{_code(entry["source"]["url"])}]({entry["source"]["url"]})'
    out['receipt.first'] = f'[{_code(rows_links[0])}]({rows_links[0]})'

    # The other source of SQL: a fixed tool, through its routing golden's own question.
    fixed_question = fixed_case['question']
    fixed_request, fixed_context = agent.route(fixed_question, agent.Context(fixed_case.get('day', day), fixed_case.get('shift', shift),
                                                                          scope=fixed_case.get('scope', scope), period=fixed_case.get('period', 'day')),
                                               store.production_days, store)
    calls = fixed_request.get('plan') or []
    if [c['tool'] for c in calls] != [FIXED_TOOL] or not any(t['tool'] == FIXED_TOOL for t in fixed_case['expect'].get('tools', [])):
        raise PageError(f'{FIXED_CASE} is no longer answered by {FIXED_TOOL}')
    fixed_address = urls.canonical_url(fixed_request, fixed_context, machine_id=store.machine_id)
    if fixed_address != fixed_case['expect']['url']:
        raise PageError(f'{FIXED_CASE} resolves to {fixed_address}, not its golden address {fixed_case["expect"]["url"]}')
    call = calls[0]['arguments']
    if parse_window(call['window'])[2:] != (start, end):
        raise PageError(f'{FIXED_CASE} reads another week than the worked question')
    pareto = getattr(store, FIXED_TOOL)(**call)
    fixed_entry = {'ok': True, 'tool': FIXED_TOOL, 'arguments': call, 'data': pareto}
    fixed_source = datapages.source(fixed_entry, fixed_case.get('day', day))
    out['fixed.question'] = f'"{fixed_question}"'
    out['fixed.address'] = f'[{_code(fixed_address)}]({fixed_address})'
    out['fixed.tool'] = _code(FIXED_TOOL)
    out['fixed.call'] = _json({'tool': FIXED_TOOL, 'arguments': call})
    sql = pareto['trace']['sql'].split(';\n')   # the envelope joins a tool's statements as the query box shows them
    if len(set(sql)) != 1 or len(sql) != len(pareto['trace']['parameters']):
        raise PageError(f'{FIXED_TOOL} ran more than one statement text')
    windows = [(pareto['window'], 'the week asked'), (pareto['previous_window'], 'the week before')]
    runs = pareto['trace']['parameters']
    if len(runs) != len(windows) or any(p[:2] != [w['start'], w['end']] for p, (w, _) in zip(runs, windows)):
        raise PageError(f'{FIXED_TOOL} no longer runs once for the week asked and once for the week before')
    links = (fixed_source.get('rows') or {}).get('row') or []
    if len(links) != len(pareto['rows']) or not all(links):
        raise PageError(f'a row of {FIXED_TOOL} has no receipt link')
    # The fixed tool's own card, as the server answers its address: it leads with the largest unplanned reason, while the tool's rows
    # keep every reason in minutes order, planned maintenance among them (item 7: the page said "listed apart" over a table led by it)
    resolved_fixed = urls.resolve_url(fixed_address, store)
    resolved_fixed['context'].history = resolved_fixed['history']
    fixed_analysis = store.day_analysis(resolved_fixed['day'], corrupt=resolved_fixed['corrupt'])
    try:
        fixed_answer = agent.Agent(fixed_analysis).ask(resolved_fixed['text'], resolved_fixed['context'], request=resolved_fixed['request'])
    finally:
        fixed_analysis.close()
    lead, first = fixed_answer['sections'][0], pareto['rows'][0]['category']
    if 'unplanned' not in lead or f' at {first}' in lead or out['kind.planned'].strip('`') != next(
            (r['kind'] for r in store._fetch('SELECT DISTINCT kind FROM stops WHERE reason = ?', [first], 10)), None):
        raise PageError(f'the fixed tool\'s card no longer leads past its first row, {first}, the planned maintenance: {lead[:80]}')
    out['fixed.card'] = _quote([lead])
    out['fixed.first'] = _code(first)
    out['fixed.sql'] = _fence(sql[0], 'sql')
    out['fixed.parameters'] = _table(['Run', 'Bound values'], [[label, _code(json.dumps(p))] for p, (_, label) in zip(runs, windows)])
    out['fixed.group_by'] = _code(call['group_by'])
    out['fixed.rows'] = _table(['Category', 'Stops', 'Minutes', 'Share %', 'Minutes the week before', 'Receipt in /data'],
                               [[r['category'], _code(r['stops']), _code(_number(r['minutes'])), _code(_number(r['share_pct'])),
                                 _code(_number(r['previous_minutes'])), f'[the rows]({link})'] for r, link in zip(pareto['rows'], links)])
    out['fixed.case'] = _json({k: fixed_case[k] for k in ('id', 'type', 'question') if k in fixed_case}
                              | {'expect': {k: fixed_case['expect'][k] for k in ('url', 'tools') if k in fixed_case['expect']}})
    out['fixed.case_id'] = _code(FIXED_CASE)

    # The tests. Value golden: its case and the plain-Python function that wrote its numbers.
    value_case = _case(root, 'evals/golden_values.json', VALUE_CASE)
    total = value_case['expect']['values'].get('$', {}).get('value')
    if value_case['arguments']['window'] != want['window'] or value_case['arguments']['filters'] != valid.filters or not total \
            or abs(total[0] - data['value']) > total[1] + 1e-9:
        raise PageError(f'{VALUE_CASE} is no longer the worked week\'s maintenance minutes, or its total is not the answer\'s')
    out['value.id'] = _code(VALUE_CASE)
    out['value.arguments'] = _json({'tool': value_case['tool'], 'arguments': value_case['arguments']})
    out['value.expect'] = _table(['Row', 'Field', 'Expected', 'Tolerance'],
                                 [[_code(sel), _code(f), _code(_number(v[0])), _code('exact' if v[1] is None else _number(v[1]))]
                                  for sel, fields in value_case['expect']['values'].items() for f, v in fields.items()])
    out['value.total'] = _code(_number(total[0]))
    out['answer.total'] = _code(_number(data['value']))
    out['value.function'] = _fence(_function_source(root / 'evals/make_value_goldens.py', VALUE_FUNCTION), 'python')
    out['value.function_name'] = _code(VALUE_FUNCTION)
    out['value.approx'] = _fence(_function_source(root / 'evals/make_value_goldens.py', 'approx'), 'python')

    # Verified examples: the oracle for this example, from the test file.
    oracle = EXAMPLE.replace('-', '_')
    out['oracle'] = _fence(_function_source(root / 'tests/test_examples.py', oracle), 'python')
    out['oracle.name'] = _code(oracle)
    out['example.definition'] = f'"{_cell(example["definition"])}"'
    anchors = _constant(root / 'tests/test_examples.py', 'ANCHORS')
    out['oracle.anchors'] = ' and '.join(_code(a) for a in anchors)
    labels = {w['name']: w['label'] for w in mdl.spec['defaults']['relative_windows']}
    out['oracle.windows'] = ', '.join(f'{_code(w)} ({labels.get(w, w).lower()})' for w in [example['plan']['window'], *example.get('alternates', [])])
    stand_in = [w for w in mdl.spec['defaults']['relative_windows'] if w.get('interim') and w['period'] not in semantic.WINDOW_PERIODS]
    out['oracle.stand_in'] = (' '.join(f'The model does not read the {w["label"].lower()} yet, so the example\'s {_code(w["name"])} is asked in '
                                       f'a stand-in window, in the test and in the reading score. The model file says: "{_cell(w["description"])}"' for w in stand_in)
                              or 'Every window the example names is one the model reads.')
    # The oracle run here on the worked week, beside the example's own answer, compared as the test compares them.
    namespace = {'date': date}
    exec(compile(_function_source(root / 'tests/test_examples.py', 'q') + '\n\n' + _function_source(root / 'tests/test_examples.py', oracle),
                 'tests/test_examples.py', 'exec'), namespace)
    want_rows = namespace[oracle](store, start, end)
    got = examples.run_example(example, store, day, EXAMPLE_WINDOW, mdl)
    if (got['window']['start'], got['window']['end']) != (start.isoformat(), end.isoformat()) or not want_rows \
            or [tuple(r['key'].values()) for r in got['rows']] != [w[0] for w in want_rows]:
        raise PageError(f'the oracle and the example {EXAMPLE} list other rows for the worked week')
    tolerances = _tolerances(root / 'tests/test_examples.py', ORACLE_TEST)
    if set(tolerances) != {'value', 'expected'}:
        raise PageError(f'{ORACLE_TEST} compares {sorted(tolerances)} with pytest.approx: the page describes the value and each other field')
    value_tolerance, field_tolerance = tolerances['value'], tolerances['expected']
    oracle_rows = []
    for row, (key, value, other) in zip(got['rows'], want_rows):
        fields = {'value': (row['value'], value), **{f: (row.get('beside', {}).get(f, row.get(f)), v) for f, v in other.items()}}
        if any(not _agrees(a, b, value_tolerance if f == 'value' else field_tolerance) for f, (a, b) in fields.items()):
            raise PageError(f'the oracle and the example {EXAMPLE} disagree on {key} in the worked week: {fields}')
        oracle_rows.append([row['label']] + [f'{_code(_number(a))} · {_code(_number(b))}' for a, b in fields.values()])
    if [w[0] for w in want_rows] != [(r[dim],) for r in data['rows']]:
        raise PageError('the oracle\'s rows for the worked week are not the answer\'s rows')
    # and the answer's own rows, field by field (the catch-up with main, item 5): its value, its share and the measures it reads
    # beside each row, which the rows table above shows; a field the oracle computes and the answer does not carry fails the build
    def answered(row, field):
        return row[f'beside_{field}'] if f'beside_{field}' in row else row.get(field)
    covered = []
    for row, (key, value, other) in zip(data['rows'], want_rows):
        for field, want_value in {'value': value, **other}.items():
            got_value = answered(row, field)
            if not _agrees(got_value, want_value, value_tolerance if field == 'value' else field_tolerance):
                raise PageError(f'the oracle\'s rows for the worked week are not the answer\'s rows: {field} of {key}, {got_value} and {want_value}')
            if field not in covered:
                covered.append(field)
    if not set(f'beside_{n}' for n in beside) <= {f'beside_{f}' for f in covered} or 'share_pct' not in covered:
        raise PageError(f'the oracle computes {covered}: the page says it is held to the answer\'s share and every measure beside it')
    out['oracle.answer_fields'] = ', '.join(_code(f) + (f' to its {_code(f"beside_{f}")}' if f'beside_{f}' in data['rows'][0] else ' to its own')
                                            for f in covered)
    out['oracle.rows'] = _table([mdl.dimensions[dim]['label'], *[f'{f} (example · oracle)' for f in fields]], oracle_rows)
    out['oracle.beside'] = ', '.join(_code(b) for b in example.get('beside', [])) or 'none'
    out['oracle.tolerance'] = (f'each figure within {_code(_number(value_tolerance))}' if value_tolerance == field_tolerance else
                               f'the value within {_code(_number(value_tolerance))} and each other field within {_code(_number(field_tolerance))}')
    out['oracle.test'] = _code(ORACLE_TEST)
    out['example.plan'] = _json(example['plan'])

    # Routing and refusal goldens.
    refusal = _case(root, 'evals/golden.json', REFUSAL_CASE)
    out['refusal.case'] = _json({k: refusal[k] for k in ('id', 'type', 'url', 'expect') if k in refusal})
    out['refusal.case_id'] = _code(REFUSAL_CASE)

    # The reading score of the worked example: its owner's words and its rewordings, as the router reads them.
    score = examples.reading_score(store, mdl=mdl, examples=[example])
    out['score.rows'] = _table(['Wording', 'Whose', 'Window', 'Outcome', 'Read as'],
                               [[f'"{r["text"]}"', 'the owner\'s' if r['owner'] else 'a rewording', _code(r['window'] or 'none said'),
                                 r['outcome'], r['read_as']] for r in score['rows']])
    return out


BLOCK = re.compile(r'([ \t]*)\{\{\s*([a-z][a-z0-9_.]*)\s*\}\}[ \t]*')


def check_source(text):
    """Lines of docs/SQL.md that type what the page renders: a code block of its own (fenced, or indented as Markdown's code is),
    or a number anywhere, inline code included (the command name `python3` aside). Every block and number is a `{{name}}`."""
    from .docsite import typed_numbers
    problems = [f'line {n}: a code block typed into the page' for n, line in enumerate(text.split('\n'), 1)
                if re.match(r'^\s*(```|~~~)', line) or (re.match(r'^( {4}|\t)', line) and not BLOCK.fullmatch(line))]
    problems += typed_numbers(re.sub(r'\bpython3\b', 'python', text))
    return problems


def expand(text, values, source='docs/SQL.md'):
    """`text` with each `{{name}}` filled: a figure alone on its line keeps the line's indentation on every line it fills."""
    def known(name):
        if name not in values:
            raise KeyError(f'{source}: no block named {name!r}; sqlpage.figures has {sorted(values)}')
        return values[name]
    from .docsite import FIGURE
    out = []
    for line in text.split('\n'):   # line by line over the source, so a filled block is never read again for figures
        block = BLOCK.fullmatch(line)
        if block:
            out.append('\n'.join(block.group(1) + part if part else part for part in known(block.group(2)).split('\n')))
        else:
            out.append(FIGURE.sub(lambda m: known(m.group(1)), line))
    return '\n'.join(out)


def render(text, root, store=None):
    """docs/SQL.md with every block filled; raises PageError when the source types a block or a number, or a block fails."""
    typed = check_source(text)
    if typed:
        raise PageError(f'docs site: docs/SQL.md renders every SQL block, plan, row and number at build, but these lines type one: {typed}')
    return expand(text, figures(root, store))
