"""/docs/sql (issue #190): how a question becomes SQL, and how the SQL is tested, every block rendered by the real code.

The page's source types no SQL, plan, bound value, row or number; `sqlpage` fills each block at docs build from the router,
the compiler, the record store and the test files. These tests hold the built page to the compiler's own SQL, computed here
a second way, and hold the build to failing when a block cannot be rendered or the page would say what the code does not do.
"""
import html
import json
import re
import shutil
import types
from pathlib import Path

import pytest

from investigator import docsite, semantic, sqlpage
from investigator.agent import Context, route
from investigator.examples import SCORE_DAY, SCORE_SCOPE, SCORE_SHIFT
from investigator.record_store import default_store

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'docs' / 'SQL.md'


@pytest.fixture(scope='module')
def store():
    return default_store()


@pytest.fixture(scope='module')
def page(store):
    return docsite.build_site(ROOT)['/docs/sql'].decode()


def text_of(markup):
    return html.unescape(re.sub(r'<[^>]+>', '', markup))


def code_blocks(markup, lang):
    return [html.unescape(b) for b in re.findall(rf'<pre><code class="language-{lang}">(.*?)</code></pre>', markup, re.S)]


def worked_plan(store):
    request, _ = route(sqlpage.QUESTION, Context(SCORE_DAY, SCORE_SHIFT, scope=SCORE_SCOPE, period='day'), store.production_days, store)
    return request['plan'][0]['arguments']


def beside_statements(plan, store):
    """Computed a second way: the measures the model file reads beside a ranking of the plan's split (its dimension's
    `rank_by` `beside`, read from the JSON here), each compiled as the plan with that measure, in the dimension's order, at
    the most rows one request lists; [(measure, its rows statement)]."""
    spec = json.loads(semantic.MODEL_PATH.read_text(encoding='utf-8'))
    (dim,) = [d for d in spec['dimensions'] if d['name'] == plan['group_by'][0]]
    assert dim['rank_by']['measure'] == plan['measure'] and dim['rank_by']['beside'], 'the worked plan reads measures beside it'
    out = []
    for name in dim['rank_by']['beside']:
        sub = semantic.validate({**plan, 'measure': name, 'compare': None, 'order': 'dimension', 'limit': semantic.MAX_LIMIT}, store)
        (rows,) = [s for s in semantic.compile_query(sub, bounds=(store._first, store._last)).statements if s.name == 'groups']
        out.append((name, rows))
    return out


def between(text, start, end):
    return text[text.index(start):text.index(end, text.index(start))]


def repo_copy(tmp_path):
    """What the docs build reads, to break one file at a time."""
    for source in [p['source'] for p in docsite.pages()] + list(docsite.FIGURE_SOURCES) + list(docsite.RENDERED_SOURCES):
        (tmp_path / source).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / source, tmp_path / source)
    shutil.copytree(ROOT / 'evals' / 'fixtures', tmp_path / 'evals' / 'fixtures')
    return tmp_path


def test_the_page_sits_beside_the_semantic_model_and_is_linked(store):
    slugs = [p['slug'] for p in docsite.pages()]
    assert slugs.index('sql') == slugs.index('semantic-model') + 1
    assert next(p for p in docsite.pages() if p['slug'] == 'sql')['section'] == 'Numbers and evals'
    site = docsite.build_site(ROOT)
    for url in ('/docs/asking-questions', '/docs/numbers-and-evals', '/docs/semantic-model'):
        assert 'href="/docs/sql' in site[url].decode(), f'{url} links to the page'


def test_the_built_page_holds_the_compilers_sql(page, store):
    """Computed a second way: the router's plan for the worked question, validated and compiled here; each statement, its
    bound values and the rows semantic.run returns are on the page as they are."""
    request, _ = route(sqlpage.QUESTION, Context(SCORE_DAY, SCORE_SHIFT, scope=SCORE_SCOPE, period='day'), store.production_days, store)
    plan = request['plan'][0]['arguments']
    assert request['plan'][0]['tool'] == semantic.TOOL and plan['measure'] == 'downtime_minutes' and plan['group_by'] == ['reason']
    assert plan['filters'] == {'kind': 'Maintenance'} and plan['order'] == 'value' and plan['window']['period'] == 'week'
    sql = code_blocks(page, 'sql')
    result = semantic.run(plan, store)
    statements = result['trace']['sql'].split(';\n')
    assert len(statements) > 1
    for statement in statements:
        assert statement in sql, 'each statement the compiler wrote is a SQL block of its own'
    compiled = semantic.compile_query(semantic.validate(plan, store), bounds=(store._first, store._last))
    assert [s.sql for s in compiled.statements] + [s.sql for _, s in beside_statements(plan, store)] == statements
    assert result['trace']['sql'] in sql, 'and the query box\'s joined text'
    assert str(result['trace']['parameters']).replace("'", '"') in code_blocks(page, 'json'), 'one list of bound values per statement'
    text = text_of(page)
    for row in result['rows']:
        assert row['label'] in text and repr(row['value']) in text and repr(row['share_pct']) in text
        assert row['source_ids'][0] in text
    assert repr(result['value']) in text and 'source_count' in text and '/data/stops?' in page
    assert not docsite.FIGURE.search(html.unescape(page)), 'every block is filled at build'


def test_the_oracle_beside_it_is_the_tests_own(page):
    blocks = code_blocks(page, 'python')
    source = (ROOT / 'tests' / 'test_examples.py').read_text(encoding='utf-8')
    oracle = re.search(r'^def top_maintenance_downtimes\(.*?(?=^\S)', source, re.M | re.S).group(0).rstrip()
    assert oracle in blocks, 'the hand-written oracle, as the test file holds it'
    value = (ROOT / 'evals' / 'make_value_goldens.py').read_text(encoding='utf-8')
    function = re.search(rf'^def {sqlpage.VALUE_FUNCTION}\(.*?(?=^\S)', value, re.M | re.S).group(0).rstrip()
    assert function in blocks, 'the value golden\'s plain-Python computation, as the script holds it'


def test_the_fixed_tool_is_shown_the_same_way(page, store):
    data = store.get_downtime_pareto({'period': 'week', 'anchor': SCORE_DAY}, 'reason', 'minutes', None)
    assert data['trace']['sql'].split(';\n')[0] in code_blocks(page, 'sql')
    text = text_of(page)
    for row in data['rows']:
        assert row['category'] in text
    case = next(c for c in json.loads((ROOT / 'evals' / 'golden.json').read_text(encoding='utf-8'))['cases'] if c['id'] == sqlpage.FIXED_CASE)
    assert html.escape(case['expect']['url']) in page and case['question'] in text


def test_the_source_types_no_block_and_no_number():
    text = SOURCE.read_text(encoding='utf-8')
    assert sqlpage.check_source(text) == [], 'the committed page types none of what it renders'
    names = set(docsite.FIGURE.findall(text))
    assert names and names <= set(sqlpage.figures(ROOT)), names - set(sqlpage.figures(ROOT))
    for typed in ('```sql\nSELECT 1\n```', '    SELECT reason FROM stops LIMIT ?', '\tSELECT reason FROM stops', 'The week holds 70.43 minutes.',
                  'the top five reasons', 'it runs twice', 'the slice `[1:50]`', '`LIMIT 5`'):
        assert sqlpage.check_source(f'Intro.\n\n{typed}\n'), typed
    for fine in ('`python3 evals/run.py` runs it', 'one question, one plan', '{{plan}}', '    {{plan}}', '`GROUP BY ALL`',
                 '[#172](https://github.com/justfetz/corrugator-shift-investigator/issues/172)'):
        assert sqlpage.check_source(fine) == [], fine


@pytest.mark.parametrize('typed', ['\n```sql\nSELECT reason FROM stops LIMIT ?\n```\n', '\n    SELECT reason FROM stops LIMIT ?\n'])
def test_a_block_typed_into_the_source_fails_the_build(tmp_path, typed):
    root = repo_copy(tmp_path)
    page = root / 'docs' / 'SQL.md'
    page.write_text(page.read_text(encoding='utf-8') + typed, encoding='utf-8')
    with pytest.raises(sqlpage.PageError, match='a code block typed into the page'):
        docsite.build_site(root)


def test_an_unknown_block_fails_the_build(tmp_path):
    root = repo_copy(tmp_path)
    page = root / 'docs' / 'SQL.md'
    page.write_text(page.read_text(encoding='utf-8') + '\n{{sql.nope}}\n', encoding='utf-8')
    with pytest.raises(KeyError, match='sql.nope'):
        docsite.build_site(root)


@pytest.mark.parametrize('broken, message', [
    ('reading', 'not as the verified example'),
    ('oracle', 'has no function top_maintenance_downtimes'),
    ('value', 'holds no case'),
    ('oracle-rows', 'disagree on'),
])
def test_a_block_that_cannot_be_rendered_fails_the_build_and_never_the_workbench(tmp_path, monkeypatch, broken, message):
    """The image build is strict; the workbench says why the page is missing and serves every other page as it was."""
    root = repo_copy(tmp_path)
    whole = docsite.build_site(root)
    if broken == 'reading':   # a question the router reads into another plan than the page's example
        monkeypatch.setattr(sqlpage, 'QUESTION', 'top 5 operator downtime reasons this week')
    elif broken == 'oracle':
        oracles = root / 'tests' / 'test_examples.py'
        oracles.write_text(oracles.read_text(encoding='utf-8').replace('def top_maintenance_downtimes(', 'def renamed_oracle('),
                           encoding='utf-8')
    elif broken == 'oracle-rows':   # an oracle that reads another definition on the worked week (seconds as minutes)
        oracles = root / 'tests' / 'test_examples.py'
        text = oracles.read_text(encoding='utf-8')
        start = text.index('def top_maintenance_downtimes(')
        end = text.index('\n\n\n', start)
        oracles.write_text(text[:start] + text[start:end].replace('sum(seconds) / 60 AS minutes', 'sum(seconds) / 59 AS minutes') + text[end:],
                           encoding='utf-8')
    else:
        monkeypatch.setattr(sqlpage, 'VALUE_CASE', 'value-no-such-case')
    with pytest.raises(sqlpage.PageError, match=message):
        docsite.build_site(root)
    lenient = docsite.build_site(root, strict=False)
    notice = text_of(lenient['/docs/sql'].decode())
    assert 'could not be built here' in notice and message in notice
    assert {u: p for u, p in lenient.items() if u != '/docs/sql'} == {u: p for u, p in whole.items() if u != '/docs/sql'}


def test_the_sql_the_answer_ran_must_be_the_compilers(tmp_path, monkeypatch):
    """The page says the answer ran the statements compile_query returns for its plan: an answer that ran other SQL (run
    compiling with other options than the page's, say) fails the build."""
    real = semantic.run

    def other(*args, **kwargs):
        result = real(*args, **kwargs)
        result['trace']['sql'] = result['trace']['sql'].replace('SELECT *', 'SELECT  *', 1)
        return result
    monkeypatch.setattr(semantic, 'run', other)
    with pytest.raises(sqlpage.PageError, match='not the statements compile_query returns'):
        sqlpage.figures(ROOT)


def test_a_given_store_is_read_only_when_it_holds_the_golden_window(store):
    first, last = sqlpage.golden_window(ROOT)
    assert sqlpage.usable(store, ROOT) and store.window == (first, last)
    assert not sqlpage.usable(None, ROOT)
    assert not sqlpage.usable(types.SimpleNamespace(window=(first, last.replace(day=last.day - 1))), ROOT), 'ends before it'
    assert not sqlpage.usable(types.SimpleNamespace(window=(first.replace(day=first.day + 1), last)), ROOT), 'starts after it'
    assert sqlpage.usable(types.SimpleNamespace(window=(first, last.replace(year=last.year + 1))), ROOT), 'a later rolling window'
    assert sqlpage.golden_store(ROOT) is store, 'pinned to the golden window, the process\'s own store'


def test_the_image_ships_the_oracle_and_reads_the_golden_prebuilt():
    dockerfile = (ROOT / 'Dockerfile').read_text(encoding='utf-8')
    assert 'COPY tests/test_examples.py ./tests/' in dockerfile
    assert 'INVESTIGATOR_GOLDEN_PREBUILT=/app/prebuilt-golden python -m investigator.docsite build /app/docs-site --root /app' in dockerfile
    assert dockerfile.index('/app/prebuilt-golden \\') < dockerfile.index('investigator.docsite build'), 'built before the docs read it'
    for name in ('.dockerignore', '.gcloudignore'):
        lines = [line.strip() for line in (ROOT / name).read_text(encoding='utf-8').splitlines() if line.strip() and not line.startswith('#')]
        assert 'tests' not in lines and 'tests/*' in lines and '!tests/test_examples.py' in lines, name
        assert lines.index('!tests/test_examples.py') > lines.index('tests/*'), f'{name}: the exception follows the rule'
    for source in docsite.RENDERED_SOURCES:
        assert (ROOT / source).is_file(), source
        assert source.startswith(('evals/', 'tests/test_examples.py')), f'{source}: the image copies evals/ and the oracle file only'


# ---- The coordinator's review of PR #191 (round 2)

def _bump_limit(monkeypatch, by, extra=0):
    """compile_query (which semantic.run calls too) binding `by` more rows on the rows statement, with `extra` as the rows it says it
    reads beyond the plan's limit."""
    real = semantic.compile_query

    def other(*args, **kwargs):
        compiled = real(*args, **kwargs)
        for statement in compiled.statements:
            if statement.name == 'groups':
                statement.params[-1] += by
        if extra:
            compiled.extra = extra
        return compiled
    monkeypatch.setattr(semantic, 'compile_query', other)


def test_the_limit_bound_is_the_plans_and_any_other_fails_the_build(page, store, monkeypatch):
    """Item 1: the rows statement's LIMIT is checked against the validated plan's limit, never against the value under test, and a
    compiler that binds more rows than the plan names fails the build unless the page can say why (the rows a ranking of stops sets
    apart, PR #186), whichever of the two pull requests lands second."""
    valid = semantic.validate(worked_plan(store), store)
    limit = valid.limit
    # PR #186 landed first (the catch-up, item 4): the rows statement binds the plan's limit and the values a ranking of stops sets
    # apart, and the page says so, naming them
    extra = semantic.apart_slack(semantic.model(), valid)
    assert extra > 0, 'a ranking of stop reasons reads the values it sets apart beyond its limit'
    text = text_of(page)
    assert f"{limit + extra}the plan's limit, {limit}, and room for the {extra} values set apart" in text
    assert (f"The rows statement binds {limit + extra} where the plan's limit is {limit}: the plan's limit and room for the {extra} values "
            "a ranking of stops sets apart") in text
    assert 'The LIMIT is only a count of rows' in text and 'keeps the first' in text, 'what the LIMIT does and what run then drops'
    assert "The rows statement's last bound value is the plan's limit" not in text
    for reason in ('Planned maintenance', 'Power outage'):
        assert reason in between(text, f'The rows statement binds {limit + extra}', 'The same rows written by hand'), reason
    _bump_limit(monkeypatch, 1)
    with pytest.raises(sqlpage.PageError, match=f"binds {limit + extra + 1} where the page names the plan's limit"):
        sqlpage.figures(ROOT)
    monkeypatch.undo()
    _bump_limit(monkeypatch, 1, extra=extra + 1)   # a slack the model's set-apart values do not account for
    with pytest.raises(sqlpage.PageError, match="beyond the plan's limit, and the page cannot name them"):
        sqlpage.figures(ROOT)


def test_the_tolerance_is_the_one_the_oracle_comparison_uses(tmp_path):
    """Item 2: read from the test's pytest.approx calls, never a substring of its text: a looser tolerance on the value is said."""
    root = repo_copy(tmp_path)
    oracles = root / 'tests' / 'test_examples.py'
    text = oracles.read_text(encoding='utf-8')
    said = "assert row['value'] == pytest.approx(value, abs=0.01), (key, 'value')"
    assert text.count(said) == 1
    oracles.write_text(text.replace(said, said.replace('abs=0.01', 'abs=0.5')), encoding='utf-8')
    built = text_of(docsite.build_site(root)['/docs/sql'].decode())
    assert 'the value within 0.5 and each other field within 0.01' in built and 'each figure within 0.01' not in built
    oracles.write_text(text.replace(said, said.replace('abs=0.01', 'rel=0.01')), encoding='utf-8')
    with pytest.raises(sqlpage.PageError, match='other than one name within abs='):
        docsite.build_site(root)


def test_each_duckdb_form_the_page_explains_is_in_the_statements(page, monkeypatch):
    """Item 3: GROUP BY ALL, the sorted distinct list and its slice, and decimal division are each checked in the compiled SQL."""
    sql = '\n'.join(code_blocks(page, 'sql'))
    for name, pattern in sqlpage.DUCKDB_FORMS:
        assert re.search(pattern, sql), name
    monkeypatch.setattr(sqlpage, 'DUCKDB_FORMS', sqlpage.DUCKDB_FORMS + (('a window function', r'\bOVER \(PARTITION BY'),))
    with pytest.raises(sqlpage.PageError, match='the DuckDB form a window function'):
        sqlpage.figures(ROOT)


def test_the_word_lists_and_the_hand_routers_tool_are_the_codes(page):
    """Items 4 and 5: the ranking and split words are the parser's own tables ("by" splits, it never ranks), and the hand router's
    answer is said in its tool's schema, whatever tool that is."""
    from investigator import agent, semantic_parse
    text = text_of(page)
    rank = text[text.index('ranking words (') + len('ranking words ('):text.index(') and split words')]
    split = text[text.index('split words (') + len('split words ('):text.index('), the parser')]
    assert [w.strip('"') for w in rank.split(', ')] == list(semantic_parse.RANK) and '"by"' not in rank
    assert [w.strip('"') for w in split.split(', ')] == list(semantic_parse.GROUP) and '"by"' in split
    schema = next(t['description'] for t in agent.TOOL_SCHEMAS if t['name'] == 'get_downtime_review')
    assert f'would answer it with get_downtime_review, "{schema.split(";")[0].rstrip(".")}" in its schema' in text
    assert 'a review of every stop reason' not in text


def test_the_oracle_is_beside_the_compiled_statements_and_the_score_names_its_file(page):
    """Item 6: the hand-written oracle and its comparison follow the compiled statements, before the rows; the reading score names
    `reading_score` in examples.py."""
    text = text_of(page)
    source = (ROOT / 'tests' / 'test_examples.py').read_text(encoding='utf-8')
    oracle = re.search(r'^def top_maintenance_downtimes\(.*?(?=^\S)', source, re.M | re.S).group(0).rstrip()
    at = text.index(oracle)
    assert text.index('The compiled statements and their bound values') < at < text.index('The rows that come back, and their receipt')
    assert text.count(oracle) == 1 and '(example · oracle)' in text[at:text.index('The rows that come back, and their receipt')]
    assert 'The reading score (reading_score in src/investigator/examples.py)' in text


def test_the_terms_are_defined_from_the_code(page, store):
    """Item 7: the Window control's choices (web/app.js), the 4-4-5 period (record_store's calendar), lever and anchor, and the kinds
    the store counts planned maintenance and a power outage under, read from its table."""
    from investigator.record_store import fiscal_period
    from datetime import date
    text = text_of(page)
    assert 'the Window control on Day. The Window control picks the span' in text and '4-4-5 the 4-4-5 period' in text
    start, end, _, number, _ = fiscal_period(date.fromisoformat(SCORE_DAY))
    assert f'is in P{number}, {start.strftime("%A %-d %B")} to {end.strftime("%A %-d %B %Y")}' in text, 'its own dates, Monday to Sunday'
    assert 'its anchor a day inside it' in text and 'lever says who controls the figure' in text and 'Scheduled is schedule-driven' in text
    for reason, word in (('Planned maintenance', 'planned maintenance is logged as its own kind, '), ('Power outage', 'a power outage is counted as ')):
        (kind,) = [r['kind'] for r in store._fetch('SELECT DISTINCT kind FROM stops WHERE reason = ?', [reason], 10)]
        assert word + kind in text, reason
    assert 'planned maintenance listed apart' not in text
    assert 'the largest unplanned reason' in text, "the fixed tool's own card, which sets planned maintenance apart"


# ---- The catch-up with main after PR #186 (the coordinator's comment on PR #191 at head 612fe62)

def _trace_of(result):
    return list(zip(result['trace']['sql'].split(';\n'), result['trace']['parameters']))


def _set_trace(result, pairs):
    result['trace']['sql'] = ';\n'.join(s for s, _ in pairs)
    result['trace']['parameters'] = [p for _, p in pairs]


@pytest.mark.parametrize('change, message', [
    ('drop', 'not the statements compile_query returns for its plan followed by the beside statements'),
    ('add', 'not the statements compile_query returns for its plan followed by the beside statements'),
    ('swap', 'not the statements compile_query returns for its plan followed by the beside statements'),
    ('rebind', 'not the statements compile_query returns for its plan followed by the beside statements'),
    ('fewer', 'names other measures beside the ranking than the model'),
])
def test_the_trace_is_the_compiled_statements_then_exactly_the_beside_statements(monkeypatch, change, message):
    """Item 2: the answer's trace is compile_query's statements followed by the beside statements `run` names, one per measure, in
    order. A beside statement dropped, added, out of order or bound to another value fails the build, and so does an answer that
    names other measures beside the ranking than the model's rule."""
    real = semantic.run

    def other(*args, **kwargs):
        result = real(*args, **kwargs)
        if result.get('beside'):
            pairs = _trace_of(result)
            if change == 'drop':
                pairs = pairs[:-1]
            elif change == 'add':
                pairs = pairs + pairs[-1:]
            elif change == 'swap':
                pairs = pairs[:-2] + [pairs[-1], pairs[-2]]
            elif change == 'rebind':
                pairs[-1] = (pairs[-1][0], pairs[-1][1][:-1] + [pairs[-1][1][-1] - 1])
            else:
                result['beside'] = result['beside'][:-1]
                pairs = pairs[:-1]
            _set_trace(result, pairs)
        return result
    monkeypatch.setattr(semantic, 'run', other)
    with pytest.raises(sqlpage.PageError, match=message):
        sqlpage.figures(ROOT)


def test_the_beside_statements_are_shown_and_explained(page, store):
    """Item 3: each beside statement is on the page as a SQL block of its own, with its bound values, after the compiled statements
    and before the query box's joined text, rendered from the real run; the sentence about the joined text names both kinds."""
    plan = worked_plan(store)
    mdl = semantic.model()
    besides = beside_statements(plan, store)
    text = text_of(page)
    section = between(text, 'The compiled statements and their bound values', 'The rows that come back, and their receipt')
    sql = code_blocks(page, 'sql')
    for name, statement in besides:
        assert statement.sql in sql and statement.sql in section, name
        assert mdl.measures[name]['label'] in section and name in section, name
    assert f"{semantic.MAX_LIMIT}the most rows one request lists" in section
    joined = semantic.run(plan, store)['trace']['sql']
    assert section.index(besides[-1][1].sql) < section.index(joined), 'shown before the joined text'
    assert 'which the build checks is the statements above, joined' not in text
    assert 'which the build checks is the compiled statements above followed by the beside statements' in text
    assert 'the owner\'s rule for ranking stop reasons' in section and 'reason_ranking' in section


def test_the_rows_carry_their_share_stops_and_minutes_per_stop(page, store):
    """Item 5: the worked rows table renders each row's share and the measures read beside it, from the real run."""
    result = semantic.run(worked_plan(store), store)
    assert result['beside'] == [name for name, _ in beside_statements(worked_plan(store), store)]
    section = between(page, 'The rows that come back, and their receipt', 'Each row carries its')
    cells = [[text_of(c).strip() for c in re.findall(r'<t[hd][^>]*>(.*?)</t[hd]>', tr, re.S)] for tr in re.findall(r'<tr>(.*?)</tr>', section, re.S)]
    head, body = cells[0], {r[0]: dict(zip(cells[0], r)) for r in cells[1:]}
    mdl = semantic.model()
    columns = {'value': head[1], 'share_pct': 'Share %'}
    for name in result['beside']:
        (columns[f'beside_{name}'],) = [h for h in head if h.startswith(mdl.measures[name]['label'])]
    for row in result['rows']:
        for field, column in columns.items():
            shown = repr(row[field]) if isinstance(row[field], float) else str(row[field])
            assert body[row['label']][column] == shown, (row['label'], field)


@pytest.mark.parametrize('field, message', [
    ('share_pct', "are not the answer's rows: share_pct"),
    ('beside_minutes_per_stop', "are not the answer's rows: minutes_per_stop"),
    ('beside_stops', 'its stops beside it are not its own records'),
])
def test_the_oracle_is_held_to_the_answers_beside_columns_too(monkeypatch, field, message):
    """Item 5: the page says the build compares the oracle with the answer's own rows, its share and the beside measures included: an
    answer whose field disagrees fails the build while the example's own comparison (run_example, left as it is) still agrees. A row
    whose stops beside it are not the records its minutes summed fails first (the reviewer's gap 2)."""
    from investigator import examples
    real, real_example, inside = semantic.run, examples.run_example, []

    def other(*args, **kwargs):
        result = real(*args, **kwargs)
        if result.get('beside') and not inside:
            result['rows'][0][field] += 1
        return result

    def example(*args, **kwargs):
        inside.append(True)
        try:
            return real_example(*args, **kwargs)
        finally:
            inside.pop()
    monkeypatch.setattr(semantic, 'run', other)
    monkeypatch.setattr(examples, 'run_example', example)
    with pytest.raises(sqlpage.PageError, match=message):
        sqlpage.figures(ROOT)


def test_an_oracle_that_leaves_out_a_field_the_page_claims_fails_the_build(tmp_path):
    """The reviewer's gap 8: the coverage guard. An oracle that no longer computes the share cannot back the page's claim that the
    answer's share is held to it."""
    root = repo_copy(tmp_path)
    oracles = root / 'tests' / 'test_examples.py'
    text = oracles.read_text(encoding='utf-8')
    said = ",\n                                          'share_pct': r['minutes'] / total * 100}"
    assert text.count(said) == 1
    oracles.write_text(text.replace(said, '}'), encoding='utf-8')
    with pytest.raises(sqlpage.PageError, match='the oracle computes'):
        docsite.build_site(root)


def test_one_beside_statement_reads_every_reason_or_the_build_fails(store, monkeypatch):
    """The reviewer's gap 1: a beside statement's cap is a LIMIT, so a split with more values than one request lists would lose the
    rest without a refusal; the page says one request reads them all only because the build checks the records hold no more."""
    held = semantic.store_values('reason', store)
    assert held and len(held) <= semantic.MAX_LIMIT
    text = text_of(docsite.build_site(ROOT)['/docs/sql'].decode())
    assert f'the records hold {len(held)} stop reasons, so one request reads every reason of the split' in text
    real = semantic.store_values

    def more(dimension, *args, **kwargs):   # the records holding more stop reasons than one request lists
        values = real(dimension, *args, **kwargs)
        return values + [f'Reason {i}' for i in range(semantic.MAX_LIMIT)] if dimension == 'reason' and values else values
    monkeypatch.setattr(semantic, 'store_values', more)
    with pytest.raises(sqlpage.PageError, match='one beside statement reads them all'):
        sqlpage.figures(ROOT)


def test_the_beside_statements_columns_are_each_named(page, monkeypatch):
    """The reviewer's gap 5: every column a beside statement carries beyond the split and the value is named from its own aliases, and
    an alias the page cannot name fails the build."""
    section = between(text_of(page), 'Each is the compiler', 'The same rows written by hand')
    for alias in ('share_pct', 'groups', 'source_count', 'source_ids', 'numerator', 'denominator'):
        assert alias in section, alias
    monkeypatch.setattr(sqlpage, 'CARRIED', {k: v for k, v in sqlpage.CARRIED.items() if k != 'numerator'})
    with pytest.raises(sqlpage.PageError, match="carries \\['numerator'\\] the page cannot name"):
        sqlpage.figures(ROOT)


# ---- The coordinator's review of PR #191 at head e48890c: a power outage is counted as External, not logged as it

def external_rule():
    """The owner's rule (targets.json `external`), read from the file itself here, not through the module the build reads it from."""
    return json.loads((ROOT / 'src' / 'investigator' / 'targets.json').read_text(encoding='utf-8'))['external']


def test_a_power_outage_is_counted_as_external_by_the_owners_rule_not_logged_as_it(page, store):
    """The generator writes every power outage stop as maintenance; the store counts it as External when it loads the records, by the
    owner's rule, and the value goldens' `plain` applies the rule too. The page says "counted as", names the rule and where the store
    applies it, and gives the kind the generator's own records log it under for the worked week, read here a second way."""
    from datetime import date, timedelta
    from investigator import synth
    rule = external_rule()
    _, _, start, end = semantic.parse_window(worked_plan(store)['window'])
    days = [start + timedelta(days=n) for n in range((end - start).days + 1) if (start + timedelta(days=n)).weekday() < 5]
    (reason,) = rule['reasons']
    (logged,) = {st.kind for st in synth.generate_days(days)['stops'] if st.reason == reason}
    counted = rule['kind']
    assert logged != counted, 'the records log a power outage under another kind than the one the owner counts it as'
    kinds = ', '.join(r['kind'] for r in store._fetch('SELECT DISTINCT kind FROM stops ORDER BY kind', [], 10))
    when = date.fromisoformat(rule['source'].split(', ')[1]).strftime('%-d %B %Y')
    text = text_of(page)
    assert f'logged as {counted}' not in text and f'and a power outage as {counted}, so neither' not in text, 'counted as, never logged as'
    assert 'The records hold the stop kinds' not in text
    assert f'The store counts each stop under one of the kinds {kinds}.' in text
    assert f'a power outage is counted as {counted}, so neither is a row of this answer' in text
    assert (f"The records log a power outage as {logged}: it is counted as {counted} by the owner's rule of {when} (external in "
            f'targets.json), whatever kind its record gives it.') in text
    assert 'The store applies the rule as it loads the records (record_store.py, through targets.stop_kind)' in text
    assert "plain, the value goldens' copy of the records (below), applies it too." in text
    assert (f"the store counts Planned maintenance as Scheduled and Power outage as {counted} (the owner's rule above), never as "
            f'{logged}, so the answer lists only the rows that rank') in text
    assert (f"with the owner's rule applied: Plain, in the same file, reads external from targets.json itself and counts a power outage "
            f'as {counted}, not as the {logged} its record logs') in text


def test_the_rule_is_read_from_targets_and_a_store_or_plain_that_disagrees_fails_the_build(tmp_path, monkeypatch):
    """The sentence cannot drift: the rule's date and kind are read from `targets`, the store must count each stop of the worked week
    as `targets.stop_kind` does, the rule must be the owner's, and `Plain` must apply it."""
    from investigator import targets
    monkeypatch.setattr(targets, 'EXTERNAL', {**targets.EXTERNAL, 'source': 'owner, 2026-12-25'})
    assert "the owner's rule of 25 December 2026" in sqlpage.figures(ROOT)['kind.rule']
    monkeypatch.setattr(targets, 'EXTERNAL', {**targets.EXTERNAL, 'source': 'plant manager, 2026-11-12'})
    with pytest.raises(sqlpage.PageError, match="is not the owner's"):
        sqlpage.figures(ROOT)
    monkeypatch.undo()
    monkeypatch.setattr(targets, 'EXTERNAL_REASONS', frozenset())   # a rule that no longer names a power outage
    with pytest.raises(sqlpage.PageError, match='the store does not count'):
        sqlpage.figures(ROOT)
    monkeypatch.undo()
    root = repo_copy(tmp_path)
    script = root / 'evals' / 'make_value_goldens.py'
    text = script.read_text(encoding='utf-8')
    applied = 'replace(st, kind=EXTERNAL_KIND) if st.reason in EXTERNAL_REASONS else st'
    assert text.count(applied) == 1
    script.write_text(text.replace(applied, 'st'), encoding='utf-8')
    with pytest.raises(sqlpage.PageError, match='Plain no longer applies'):
        sqlpage.figures(root)


PLAIN_RULE = "EXTERNAL_KIND, EXTERNAL_REASONS = _EXTERNAL['kind'], set(_EXTERNAL['reasons'])"
PLAIN_APPLIED = ('        self.data = {**data, "stops": [replace(st, kind=EXTERNAL_KIND) if st.reason in EXTERNAL_REASONS else st '
                 'for st in data["stops"]]}')


@pytest.mark.parametrize('old, new', [
    (PLAIN_RULE, "EXTERNAL_KIND, EXTERNAL_REASONS = _EXTERNAL['kind'], {'Power outage'}"),     # the reasons typed, not read
    (PLAIN_RULE, "EXTERNAL_KIND, EXTERNAL_REASONS = 'External', set(_EXTERNAL['reasons'])"),   # the kind typed, not read
    (PLAIN_APPLIED, PLAIN_APPLIED.replace('self.data =', '_unused =') + '\n        self.data = data'),   # computed, never summed
    (PLAIN_RULE, PLAIN_RULE + "\nEXTERNAL_REASONS.add('Power outage')"),   # a reason typed in after the rule is read
    (PLAIN_RULE, PLAIN_RULE + "\nEXTERNAL_REASONS |= {'Power outage'}"),
    (PLAIN_RULE, PLAIN_RULE + "\nEXTERNAL_KIND: str = 'External'"),
])
def test_a_plain_that_types_the_rule_or_does_not_sum_it_fails_the_build(tmp_path, old, new):
    """The reviewer's gap 1 on this round: `Plain` is run over the worked week's records under the owner's rule and under a stand-in
    rule it must read from targets.json, so a rule typed into the script, or computed and never applied to the stops it sums, fails;
    and a top-level statement that changes the rule's names other than by a plain assignment cannot be run here, so it fails too."""
    root = repo_copy(tmp_path)
    script = root / 'evals' / 'make_value_goldens.py'
    text = script.read_text(encoding='utf-8')
    assert text.count(old) == 1, old
    script.write_text(text.replace(old, new), encoding='utf-8')
    with pytest.raises(sqlpage.PageError, match='Plain no longer applies'):
        sqlpage.figures(root)


def test_the_stops_table_must_get_its_kind_through_stop_kind(tmp_path, monkeypatch):
    """The reviewer's gap 2 on this round: the page says the store applies the rule through `targets.stop_kind` as it loads the
    records, so the call that fills the `stops` table must make it; the per-day analysis calling it elsewhere does not count."""
    from investigator import record_store
    source = Path(record_store.__file__).read_text(encoding='utf-8')
    loaded = 'tables["stops"].append([st.stop_id, day, st.shift_number, st.setup_id, targets.stop_kind(st.kind, st.reason), st.place,'
    assert source.count(loaded) == 1
    inlined = loaded.replace('targets.stop_kind(st.kind, st.reason)',
                             '(targets.EXTERNAL_KIND if st.reason in targets.EXTERNAL_REASONS else st.kind)')
    copy = tmp_path / 'record_store.py'
    copy.write_text(source.replace(loaded, inlined), encoding='utf-8')
    assert 'targets.stop_kind(' in copy.read_text(encoding='utf-8'), 'the per-day path still calls it'
    monkeypatch.setattr(record_store, '__file__', str(copy))
    with pytest.raises(sqlpage.PageError, match='the call that fills the stops table'):
        sqlpage.figures(ROOT)
