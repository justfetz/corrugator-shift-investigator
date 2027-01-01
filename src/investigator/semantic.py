"""The semantic model's compiler (issue #117, phase 1): a structured request becomes parameterized DuckDB SQL.

A question is a `SemanticQuery`: one measure, up to two group-by dimensions, filters on dimensions, a window
(the period tools' {period, anchor}), a shift, and an optional comparison with the previous window of the same
kind. `validate` checks it against `semantic_model.json` and, given the record store, against the values the
store holds; anything unknown is refused with the nearest valid choices. `compile` turns a valid query into SQL
over allowlisted tables and columns: every table, column and expression comes from the model file (the
`physical` block names them), every value the request carries is a bound parameter, and every statement has a
LIMIT. `run` executes it on the store under the store's two-second interrupt and returns the result in the shape
the tools return: rows, the envelope's window, shift and coverage, and the receipt, which is the trace (the
compiled SQL with its parameters, as every tool's trace) plus each row's `source_ids` (the records it summed,
the first SOURCE_ID_CAP of them, sorted) and `source_count`.

Every number a result carries is computed by DuckDB from the store; this module types none and rounds none
(the answer shape formats them). A dollar figure is a DuckDB quantity priced once by `cost_model.price`, the
same call the tools make, at the named, assumed rates.

Phase 2 (issue #144): the offline router reads a question into a SemanticQuery with semantic_parse.py, from this
file's words, and answers it here; the analyst's tool list still does not include `semantic_query`. The URL
`measure=semantic&m=…&by=…&<dimension>=…` (urls.py, docs/URLS.md) reaches it, and `/docs/semantic-model` is rendered
from the model file.
"""
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
import difflib
import json
from pathlib import Path
import re
import time

import duckdb

from . import cost_model, targets

MODEL_PATH = Path(__file__).with_name('semantic_model.json')
TOOL = 'semantic_query'      # the tool name a plan and a trace carry; not on the analyst's allowlist in phase 1
MAX_GROUP_BY = 2
DEFAULT_LIMIT = 25
MAX_LIMIT = 200
SOURCE_ID_CAP = 50           # record ids a row's receipt lists; source_count is always the full count
ORDERS = ('value', 'value_asc', 'dimension')
COMPARES = ('previous',)
AGGREGATIONS = ('sum', 'count', 'count_distinct', 'ratio', 'priced')
SIMPLE = ('sum', 'count', 'count_distinct')
ADDITIVE = ('sum', 'count')  # a share of the total is read only for these
TIME_GRAINS = ('day', 'week', 'month', 'fiscal')
# The year to date (issue #185): 1 January of the anchor's year through the anchor, which only the semantic model reads (the
# reports' year period is issue #106).
YTD = 'ytd'
# The windows to date of a grain (issue #187): from the first day of the anchor's window of that grain through the anchor, the
# anchor included. They are the semantic model's alone too, so a report or a period tool never reads one. The period to date is
# the 4-4-5 period's.
TO_DATE = {'ptd': 'fiscal'}
TO_DATE_LABELS = {'ptd': 'Period to date'}
# The windows a request reads (the model's `windows` block, in this order): the period tools' four, the year to date and the
# windows to date
WINDOW_PERIODS = (*TIME_GRAINS, YTD, *TO_DATE)
PRICE_KINDS = ('trim', 'waste', 'paper', 'downtime', 'speed')
# The window a priced figure is annualized against, as the tools price theirs: the window's gross area and its
# scheduled minutes, both measures of the model.
PRICE_BASIS = ('gross_sqft', 'scheduled_minutes')
# SQL words a model expression may use outside its {placeholders}: function names, and the cast of a text to a number (a roll's
# basis weight is the number its paper grade's label names, issue #187), nothing else.
FUNCTIONS = {'split_part', 'concat_ws', 'regexp_extract', 'cast', 'as', 'double'}
# The logical column a measure reads for the speed baseline of its row's board grade (the model's `baseline` block, issue #187)
BASELINE_COLUMN = 'baseline_fpm'
LEVERS = ('controllable', 'schedule-driven', 'external')   # the owner's levers (issue #101): who can move a figure
PREVIOUS_WORDS = {'day': 'the production day before', 'week': 'the week before', 'month': 'the month before',
                  'fiscal': 'the period before'}


class SemanticError(ValueError):
    """A request the model refuses; `choices` are the nearest valid names or values."""

    def __init__(self, message, choices=()):
        super().__init__(message)
        self.choices = list(choices)


# ------------------------------------------------------------------ the model file

_TOKEN = re.compile(r"'[^']*'|[A-Za-z_][A-Za-z0-9_]*|\d+(?:\.\d+)?|\s+|[-+*/(),]")
# An entity's `where` (the physical block): columns of its table compared with literals, combined with AND, OR, IN, NOT,
# IS NULL and parentheses. Its literals are bound as parameters when it compiles, never written into the SQL.
_WHERE_TOKEN = re.compile(r"'[^']*'|[A-Za-z_][A-Za-z0-9_]*|\d+(?:\.\d+)?|\s+|<>|!=|<=|>=|[=<>(),]")
WHERE_WORDS = {'and', 'or', 'in', 'not', 'is', 'null'}
_PLACEHOLDER = re.compile(r'\{([a-z_]+)\}')


def _physical_columns():
    """{table: set of columns} of the record store's own schema (record_store.TABLES): a mapping can only
    name a column the store creates."""
    from .record_store import TABLES
    return {table: {part.strip().split()[0] for part in spec.split(',')} for table, spec in TABLES.items()}


def _where_tokens(expr, table_columns, where):
    """The tokens of an entity's `where`, refused unless it is columns of its table, literals, comparisons, AND, OR, IN,
    NOT, IS NULL and balanced parentheses, put together as `_WhereGrammar` reads them (so a condition DuckDB would refuse
    at query time, such as `family = = 'BOND'` or `family IN 'BOND'`, is refused when the model loads)."""
    tokens = _WHERE_TOKEN.findall(expr)
    if ''.join(tokens) != expr or not expr.strip():
        raise ValueError(f'{where} is not a condition of columns, comparisons and literals')
    depth = 0
    for token in tokens:
        if re.fullmatch(r'[A-Za-z_]\w*', token) and token not in table_columns and token.lower() not in WHERE_WORDS:
            raise ValueError(f'{where} names {token}, which is neither a column of its table nor AND, OR, IN, NOT, IS or NULL')
        depth += {'(': 1, ')': -1}.get(token, 0)
        if depth < 0:
            raise ValueError(f'{where} closes a parenthesis it never opened')
    if depth:
        raise ValueError(f'{where} leaves a parenthesis open')
    _WhereGrammar([t for t in tokens if not t.isspace()], table_columns, where).condition()
    return tokens


class _WhereGrammar:
    """The structure of an entity's `where`, read once at load (the coordinator's re-review of PR #148):

        condition  := conjunct (OR conjunct)*
        conjunct   := factor (AND factor)*
        factor     := NOT factor | '(' condition ')' | column test
        test       := comparison operand | [NOT] IN '(' literal (',' literal)* ')' | IS [NOT] NULL
        operand    := column | literal          comparison := = <> != < <= > >=

    Every comparison starts with a column of the entity's table; anything else is refused with where it stopped."""

    COMPARISONS = {'=', '<>', '!=', '<', '<=', '>', '>='}

    def __init__(self, tokens, columns, where):
        self.tokens, self.columns, self.where, self.i = tokens, columns, where, 0

    def peek(self, word=None):
        token = self.tokens[self.i] if self.i < len(self.tokens) else None
        return token if word is None else (token is not None and token.lower() == word)

    def take(self, word=None):
        token = self.peek()
        if token is None or (word is not None and token.lower() != word):
            self.fail(f'expected {word.upper() if word and word.isalpha() else word or "more"}')
        self.i += 1
        return token

    def fail(self, why):
        near = ' '.join(self.tokens[self.i:self.i + 3]) or 'the end'
        raise ValueError(f'{self.where} is not a condition the grammar reads: {why} at {near}')

    def literal(self, token):
        return token is not None and (token.startswith("'") or re.fullmatch(r'\d+(?:\.\d+)?', token) is not None)

    def condition(self, top=True):
        self.conjunct()
        while self.peek('or'):
            self.take()
            self.conjunct()
        if top and self.peek() is not None:
            self.fail('expected AND, OR or the end')

    def conjunct(self):
        self.factor()
        while self.peek('and'):
            self.take()
            self.factor()

    def factor(self):
        if self.peek('not'):
            self.take()
            return self.factor()
        if self.peek() == '(':
            self.take()
            self.condition(top=False)
            self.take(')')
            return None
        if self.peek() not in self.columns:
            self.fail('expected a column of its table')
        self.take()
        return self.test()

    def test(self):
        token = self.peek()
        if token in self.COMPARISONS:
            self.take()
            operand = self.peek()
            if operand not in self.columns and not self.literal(operand):
                self.fail('expected a column or a literal')
            self.take()
            return None
        if self.peek('not') or self.peek('in'):
            if self.peek('not'):
                self.take()
            self.take('in')
            self.take('(')
            while True:
                if not self.literal(self.peek()):
                    self.fail('expected a literal')
                self.take()
                if self.peek() != ',':
                    break
                self.take(',')
            self.take(')')
            return None
        if self.peek('is'):
            self.take()
            if self.peek('not'):
                self.take()
            self.take('null')
            return None
        self.fail('expected a comparison, IN or IS NULL')


def _where_sql(expr, alias, table_columns):
    """(the condition with its columns qualified by `alias` and every literal a `?`, the literals in order)."""
    sql, params = [], []
    for token in _where_tokens(expr, table_columns, 'the where'):
        if token.startswith("'"):
            sql.append('?')
            params.append(token[1:-1])
        elif re.fullmatch(r'\d+(?:\.\d+)?', token):
            sql.append('?')
            params.append(float(token) if '.' in token else int(token))
        elif token in table_columns:
            sql.append(f'{alias}.{token}')
        else:
            sql.append(token)
    return ''.join(sql), params


def _bands(m):
    """The targets.json bands a measure names: its own band, the bands its band_by dimension's values read, or the band
    whose line it counts records over (setups over the trim flag)."""
    if m.get('band'):
        return [m['band']]
    if m.get('band_by'):
        return list(m['band_by'].get('bands', {}).values())
    return [m['above_band']['band']] if m.get('above_band') else []


def _external_values(key):
    """The values targets.json's external block names under `key` (the External kind, the power-outage reasons)."""
    value = targets.EXTERNAL.get(key)
    return {value} if isinstance(value, str) else set(value or ())


class Model:
    """The loaded model, checked against itself, against targets.json and against the store's schema."""

    def __init__(self, spec):
        self.spec = spec
        physical = spec['physical']['entities']
        self.entities = {e['name']: {**e, **physical[e['name']]} for e in spec['entities']}
        self.joins = {(j['from'], j['to']): j for j in spec['joins']}
        self.dimensions = {d['name']: d for d in spec['dimensions']}
        self.measures = {m['name']: m for m in spec['measures']}
        self._check()
        self.measure_words = self._words(self.measures)
        self.dimension_words = self._words(self.dimensions)

    @staticmethod
    def _words(items):
        words = {}
        for name, item in items.items():
            for word in [name, item['label'], *item.get('synonyms', [])]:
                words.setdefault(word.lower(), name)
        return words

    def _check(self):
        columns = _physical_columns()
        if set(self.entities) != set(self.spec['physical']['entities']):
            raise ValueError('semantic model: every entity needs one physical mapping, and every mapping an entity')
        for name, entity in self.entities.items():
            if entity['table'] not in columns:
                raise ValueError(f'semantic model: entity {name} maps to {entity["table"]}, which the store does not create')
            for logical, expr in entity['columns'].items():
                if expr is not None:
                    self._physical_tokens(expr, columns[entity['table']], f'{name}.{logical}')
            if entity.get('where'):
                _where_tokens(entity['where'], columns[entity['table']], f'semantic model: {name} where')
            if entity['id'] is not None and entity['id'] not in entity['columns']:
                raise ValueError(f'semantic model: entity {name} names id {entity["id"]}, which it does not map')
        for (src, dst), join in self.joins.items():
            if src not in self.entities or dst not in self.entities or join['relationship'] != 'many_to_one':
                raise ValueError(f'semantic model: join {src} -> {dst} must join two entities, many to one')
            for left, right in join['on']:
                if left not in self.entities[src]['columns'] or right not in self.entities[dst]['columns']:
                    raise ValueError(f'semantic model: join {src} -> {dst} names a column neither side maps')
        for name, dim in self.dimensions.items():
            if any(lever not in LEVERS for lever in (dim.get('value_levers') or {}).values()):
                raise ValueError(f'semantic model: dimension {name} names a lever that is not one of ' + ', '.join(LEVERS))
            if dim['type'] == 'time' and dim['grain'] not in TIME_GRAINS:
                raise ValueError(f'semantic model: dimension {name} has an unknown grain')
            owners = list(self.entities) if dim['entity'] == '*' else [dim['entity']]
            for owner in owners:
                self._template(dim['expr'], owner, f'dimension {name}')
        for name, m in self.measures.items():
            if m['agg'] not in AGGREGATIONS or not m.get('unit') or not m.get('description'):
                raise ValueError(f'semantic model: measure {name} needs a known aggregation, a unit and a definition')
            if m['agg'] in SIMPLE:
                if m['entity'] not in self.entities:
                    raise ValueError(f'semantic model: measure {name} names an unknown entity')
                if m['agg'] != 'count':
                    self._template(m['expr'], m['entity'], f'measure {name}')
                for column, value in m.get('filter', {}).items():
                    if column not in self.entities[m['entity']]['columns'] or not all(isinstance(v, str) for v in (value if isinstance(value, list) else [value])):
                        raise ValueError(f'semantic model: measure {name} filters on an unmapped column or a value that is not text')
                if m.get('above_band'):
                    rule = m['above_band']
                    self._template(rule['expr'], m['entity'], f'measure {name} above_band')
                    if rule['band'] not in targets.BANDS or targets.BANDS[rule['band']].get(rule['line']) is None:
                        raise ValueError(f'semantic model: measure {name} reads a band line targets.json does not hold')
                if m.get('each'):
                    # a sum over each group of records (a paper run on its day), each group's sum held at a floor (issue #187:
                    # targets.json's speed gap is a run's, and a run over its baseline has none)
                    each = m['each']
                    if m['agg'] != 'sum' or not each.get('of') or type(each.get('at_least')) not in (int, float):
                        raise ValueError(f'semantic model: measure {name} sums over each group of a sum, with the group\'s columns and its floor')
                    for key in each['of']:
                        self._template(key, m['entity'], f'measure {name} each')
            elif m['agg'] == 'ratio':
                for part in (m['numerator'], m['denominator']):
                    if self.measures.get(part, {}).get('agg') not in SIMPLE or (part == m['denominator'] and self.measures[part].get('each')):
                        raise ValueError(f'semantic model: ratio {name} needs two simple measures, not {part}')
                scale = m.get('scale', 1)
                if type(scale) not in (int, float) or not scale > 0:
                    raise ValueError(f'semantic model: ratio {name} has a scale that is not a positive number')
            else:
                if self.measures.get(m['quantity'], {}).get('agg') not in SIMPLE or self.measures[m['quantity']].get('each') \
                        or m['price_kind'] not in PRICE_KINDS:
                    raise ValueError(f'semantic model: priced {name} needs a simple quantity and a cost_model kind')
            if 'scale' in m and m['agg'] != 'ratio':
                raise ValueError(f'semantic model: measure {name} has a scale, which only a ratio takes')
            if m.get('band') and m['band'] not in targets.BANDS:
                raise ValueError(f'semantic model: measure {name} names band {m["band"]}, which targets.json does not hold')
            for band in (m.get('band_by') or {}).get('bands', {}).values():
                if band not in targets.BANDS:
                    raise ValueError(f'semantic model: measure {name} names band {band}, which targets.json does not hold')
        for basis in PRICE_BASIS:
            if self.measures.get(basis, {}).get('agg') != 'sum':
                raise ValueError(f'semantic model: the pricing basis needs the sum measure {basis}')
        for name, dim in self.dimensions.items():
            rank_by = dim.get('rank_by')
            if rank_by is None:
                continue
            # the measure a ranking of this dimension reads when the question names none (issue #185), and how many rows it lists
            if rank_by.get('measure') not in self.measures or dim['type'] != 'categorical':
                raise ValueError(f'semantic model: dimension {name} ranks by default by a measure the model does not hold, or is not categorical')
            if type(rank_by.get('top')) is not int or not 1 <= rank_by['top'] <= MAX_LIMIT:
                raise ValueError(f'semantic model: dimension {name} lists a default top that is not a whole number from 1 to {MAX_LIMIT}')
            if not all(isinstance(w, str) and w.strip() for w in rank_by.get('words', [])):
                raise ValueError(f'semantic model: dimension {name} names a ranking word that is not text')
            # the measures read beside each row of that ranking (the owner's reason_ranking: each stop reason's stops and minutes per
            # stop beside its minutes; round 3 of PR #186, item 1): measures of the ranked measure's own records that the dimension slices
            if not isinstance(rank_by.get('share', False), bool) or rank_by.get('share') and self.measures[rank_by['measure']]['agg'] not in ADDITIVE:
                raise ValueError(f'semantic model: dimension {name} says share beside its default ranking as something other than true or false, '
                                 'or of a measure that is not a count or a sum (a share is read only for those)')
            for beside in rank_by.get('beside', []):
                if beside not in self.measures or beside == rank_by['measure'] or self.measures[beside]['agg'] == 'priced' \
                        or self.measures[beside].get('filter') \
                        or self.measure_entities(beside)[0] != self.measure_entities(rank_by['measure'])[0]:
                    raise ValueError(f'semantic model: dimension {name} reads {beside!r} beside its default ranking, which is not an '
                                     f'unfiltered, unpriced measure of the records {rank_by["measure"]} counts')
        periods = [p['name'] for p in (self.spec.get('windows') or {}).get('periods', [])]
        if periods != list(WINDOW_PERIODS):
            raise ValueError('semantic model: the windows block lists the periods ' + ', '.join(WINDOW_PERIODS) + ', in that order')
        self.windows = {p['name']: p for p in self.spec['windows']['periods']}
        # window words said short ("wk", "Sept", "PTD", "Q-3") and the windows after the selected day ("next week"): read by the hand
        # router and the parser alike (agent.read_shorthand, semantic_parse), as entries of this file (PR #186, round 2, item 5)
        shorthand = (self.spec['windows'].get('shorthand') or {}).get('words', {})
        if not isinstance(shorthand, dict) or not all(isinstance(k, str) and k == k.lower().strip() and k and isinstance(v, str) and v.strip()
                                                      for k, v in shorthand.items()):
            raise ValueError('semantic model: a window word said short maps lower-case text to the words it shortens')
        self.shorthand = dict(shorthand)
        months = (self.spec['windows'].get('shorthand') or {}).get('months', {})
        if not isinstance(months, dict) or not all(isinstance(k, str) and k == k.lower().strip() and k and v in (
                'january', 'february', 'march', 'april', 'may', 'june', 'july', 'august', 'september', 'october', 'november', 'december')
                for k, v in months.items()):
            raise ValueError('semantic model: a month said short maps lower-case text to the name of a month')
        self.short_months = dict(months)
        # ... and a word said short that is a window only after this, last or next ("last mo"; "downtime on mo" is none: the
        # coordinator's review of PR #186 at 9d12f76, item 2)
        relative = (self.spec['windows'].get('shorthand') or {}).get('relative', {})
        if not isinstance(relative, dict) or not all(isinstance(k, str) and k == k.lower().strip() and k and v in ('week', 'month', 'period')
                                                     for k, v in relative.items()):
            raise ValueError('semantic model: a window word said short after this, last or next maps lower-case text to week, month or period')
        self.relative_shorthand = dict(relative)
        future = (self.spec['windows'].get('future') or {}).get('words', [])
        if not all(isinstance(w, str) and w == w.lower().strip() and w for w in future):
            raise ValueError('semantic model: a window after the selected day is lower-case text')
        self.future = list(future)
        base = self.spec.get('baseline')
        if base is not None:
            # the grade speed baseline (issue #187): every part a logical template of its own entity's columns
            if base.get('entity') not in self.entities or self.entities[base['entity']].get('where'):
                raise ValueError('semantic model: the baseline reads an entity the model does not hold, or one kept to some of its rows')
            for key in ('grade', 'feet', 'minutes', 'fallback'):
                self._template(base[key], base['entity'], f'baseline {key}')
        self.absent = {}
        for concept in (self.spec.get('absent') or {}).get('concepts', []):
            # what the plant asks about that the records do not hold (issue #187): refused naming what is missing
            if not concept.get('refusal') or not concept.get('needs') or not concept.get('words'):
                raise ValueError(f'semantic model: the absent concept {concept.get("name")} needs words, what it needs and a refusal')
            for word in [concept['name'], *concept['words']]:
                if word.lower() in self.measure_words_of() or word.lower() in self.absent:
                    raise ValueError(f'semantic model: the absent word {word!r} is already a measure or another absent concept')
                self.absent[word.lower()] = concept
            for choice in concept.get('instead', []):
                if choice not in self.measures:
                    raise ValueError(f'semantic model: the absent concept {concept["name"]} offers {choice}, which the model does not hold')
        self.levers = {name: self._measure_lever(name, m) for name, m in self.measures.items()}
        self._check_levers()
        self.defaults = check_defaults(self.spec.get('defaults'), self)

    def measure_words_of(self):
        """Every word that names a measure (its name, label and synonyms), lower case."""
        return {w.lower() for name, m in self.measures.items() for w in [name, m['label'], *m.get('synonyms', [])]}

    def _measure_lever(self, name, m):
        """A measure's lever (issue #101). A measure with a band, or bands by a dimension, reads it from that band in
        targets.json and types no copy of its own (the coordinator on PR #148: one source for a measure's lever); a
        measure with no band types its own."""
        bands = _bands(m)
        if bands:
            if 'lever' in m:
                raise ValueError(f'semantic model: measure {name} reads its lever from its band in targets.json, so it types none of its own')
            levers = {targets.BANDS[band].get('lever') for band in bands}
            if len(levers) != 1 or not levers <= set(LEVERS):
                raise ValueError(f'semantic model: the bands of measure {name} name more than one lever in targets.json, or none')
            return levers.pop()
        if m.get('lever') not in LEVERS:
            raise ValueError(f'semantic model: measure {name} needs a lever: ' + ', '.join(LEVERS))
        return m['lever']

    def _quantity_key(self, name):
        """What a simple measure counts: its records (entity, filter, band line) and the columns its expression reads.
        Two measures with one key are one quantity in two units (side trim in sq ft and in MSF); a filter that keeps
        other records makes another quantity (maintenance and planned-maintenance minutes are not the maintenance band's)."""
        m = self.measures[name]
        return (m['entity'], json.dumps(m.get('filter', {}), sort_keys=True), json.dumps(m.get('above_band'), sort_keys=True),
                m['agg'] == 'count', frozenset(_PLACEHOLDER.findall(m.get('expr') or '')), json.dumps(m.get('each'), sort_keys=True))

    def _over(self, quantities):
        """The measures over any of these simple quantities: the quantities themselves, the dollars priced from one and
        the ratios over one."""
        return {other for other, o in self.measures.items()
                if other in quantities or o.get('quantity') in quantities or (o['agg'] == 'ratio' and o['numerator'] in quantities)}

    def same_quantity(self):
        """(source, its band's lever, measure) for every measure over a quantity a band in targets.json reads: a banded
        measure's quantity (a ratio's numerator, or the banded sum) in any unit, the dollars priced from it and the other
        ratios over it (`trim_sqft` and `trim_usd` beside the trim band), and every measure over an entity whose rows are
        a band's quantity (the reject lines are what the dry-end band reads, in sq ft or in sheets)."""
        triples = []
        simple = [n for n, m in self.measures.items() if m['agg'] in SIMPLE]
        for name, m in self.measures.items():
            if not (m.get('band') or m.get('band_by')):
                continue
            key = self._quantity_key(m['numerator'] if m['agg'] == 'ratio' else name)
            for other in sorted(self._over({n for n in simple if self._quantity_key(n) == key}) - {name}):
                triples.append((name, self.levers[name], other))
        for entity_name, entity in self.entities.items():
            if entity.get('band'):
                lever = targets.BANDS[entity['band']].get('lever')
                for other in sorted(self._over({n for n in simple if self.measures[n]['entity'] == entity_name})):
                    triples.append((f'the {entity["band"]} band, which reads every {entity_name} row', lever, other))
        return triples

    def _check_levers(self):
        for entity_name, entity in self.entities.items():
            if entity.get('band') and entity['band'] not in targets.BANDS:
                raise ValueError(f'semantic model: entity {entity_name} names band {entity["band"]}, which targets.json does not hold')
        for source, lever, other in self.same_quantity():
            if self.levers[other] != lever:
                raise ValueError(f'semantic model: measure {other} has lever {self.levers[other]}, but it measures the quantity of '
                                 f'{source}, whose lever in targets.json is {lever}')
        lever = targets.EXTERNAL.get('lever')
        for name, dim in self.dimensions.items():
            key = dim.get('external')
            if key is None:
                continue
            if key not in ('kind', 'reasons') or key not in targets.EXTERNAL or lever not in LEVERS:
                raise ValueError(f'semantic model: dimension {name} reads targets.json external.{key}, which holds no values with a lever')
            typed = set(dim.get('value_levers') or {}) & _external_values(key)
            if typed:
                raise ValueError(f'semantic model: dimension {name} types a lever for {", ".join(sorted(typed))}, which '
                                 'targets.json\'s external block already gives')

    def value_lever(self, dim, value):
        """The lever of one value of a dimension, when it has its own: targets.json's external block (a power outage,
        the External kind), else the dimension's `value_levers` (planned maintenance is schedule-driven); else None."""
        d = self.dimensions[dim]
        if d.get('external') and str(value) in _external_values(d['external']):
            return targets.EXTERNAL['lever']
        return (d.get('value_levers') or {}).get(str(value))

    @staticmethod
    def _physical_tokens(expr, table_columns, where):
        for token in _TOKEN.findall(expr) if ''.join(_TOKEN.findall(expr)) == expr else [None]:
            if token is None:
                raise ValueError(f'semantic model: {where} is not a plain column expression')
            if re.fullmatch(r'[A-Za-z_]\w*', token) and token not in table_columns and token.lower() not in FUNCTIONS:
                raise ValueError(f'semantic model: {where} names {token}, which is not a column of its table')

    def baseline_reaches(self, entity):
        """True when rows of `entity` can read the speed baseline of their board grade: the baseline's own entity (a setup) or
        one that joins to it many to one (a stop belongs to one setup)."""
        base = self.spec.get('baseline')
        return base is not None and (entity == base['entity'] or (entity, base['entity']) in self.joins)

    def _template(self, expr, entity, where):
        """Check a logical template: placeholders the entity maps, and nothing but functions, numbers,
        operators and quoted literals outside them."""
        for logical in _PLACEHOLDER.findall(expr):
            if logical == BASELINE_COLUMN and self.baseline_reaches(entity) and not where.startswith('baseline'):
                continue
            if logical not in self.entities[entity]['columns']:
                raise ValueError(f'semantic model: {where} reads {{{logical}}}, which entity {entity} does not map')
        rest = _PLACEHOLDER.sub('0', expr)
        if ''.join(_TOKEN.findall(rest)) != rest:
            raise ValueError(f'semantic model: {where} is not a plain expression')
        for token in _TOKEN.findall(rest):
            if re.fullmatch(r'[A-Za-z_]\w*', token) and token.lower() not in FUNCTIONS:
                raise ValueError(f'semantic model: {where} names {token} outside a placeholder')

    # ---- what a request may combine
    def measure_entities(self, name):
        """(the entity a measure's rows come from, the entity of its denominator or None)."""
        m = self.measures[name]
        if m['agg'] == 'ratio':
            return self.measures[m['numerator']]['entity'], self.measures[m['denominator']]['entity']
        if m['agg'] == 'priced':
            return self.measures[m['quantity']]['entity'], None
        return m['entity'], None

    def reach(self, entity, dimension):
        """The entity that provides `dimension` to rows of `entity` (itself or one many-to-one join), or None."""
        owner = self.dimensions[dimension]['entity']
        if owner in ('*', entity):
            return entity
        return owner if (entity, owner) in self.joins else None

    def mapped(self, entity, dimension):
        """False when a dimension reads a column the store does not carry yet (a null in the physical block)."""
        owner = self.reach(entity, dimension) or entity
        return all(self.entities[owner]['columns'].get(c) is not None for c in _PLACEHOLDER.findall(self.dimensions[dimension]['expr']))


# Who ruled a default (the `defaults` block, issue #187): the owner, the coordinator's default in an issue the owner approved, or
# a proposal waiting on the owner's word.
RULERS = ('owner', 'coordinator', 'owner-pending')


def check_defaults(spec, mdl):
    """The model's `defaults` block, checked against the model: {'rules': {id: rule}, 'windows': {name: relative window}}.

    A relative window is named by its distance from the page's day (`step`: 0 the window holding the day, -1 the one before it)
    in one of the windows the model reads, or in one it does not read yet with an `interim` window it does; the year to date and a
    window to date only hold the day. A rule says who ruled it and when, and what it `applies` names (a measure, a dimension, beside measures, a
    limit, a window and its alternates) is checked against the model."""
    if spec is None:
        return {'rules': {}, 'windows': {}}
    windows = {}
    for w in spec.get('relative_windows', []):
        name = w.get('name')
        if not name or name in windows or not w.get('label') or type(w.get('step')) is not int or w['step'] > 0:
            raise ValueError(f'semantic model: the relative window {name} needs a new name, a label and a step of 0 or less')
        if (w.get('period') in TO_DATE or w.get('period') == YTD) and w['step'] != 0:
            raise ValueError(f'semantic model: the relative window {name} is a window to date, which only holds the page\'s day')
        windows[name] = w
    for name, w in windows.items():
        if w.get('period') not in WINDOW_PERIODS:
            interim = windows.get(w.get('interim'))
            if interim is None or interim.get('period') not in WINDOW_PERIODS:
                raise ValueError(f'semantic model: the relative window {name} reads {w.get("period")}, a window the model does not read, '
                                 'with no interim window it does')
    rules = {}
    for rule in spec.get('rules', []):
        rid = rule.get('id')
        if not rid or rid in rules or not rule.get('rule'):
            raise ValueError(f'semantic model: the default {rid} needs a new id and its rule in words')
        if rule.get('ruled_by') not in RULERS:
            raise ValueError(f'semantic model: the default {rid} is ruled by one of ' + ', '.join(RULERS))
        try:
            date.fromisoformat(str(rule.get('ruled_on')))
        except ValueError:
            raise ValueError(f'semantic model: the default {rid} needs the day it was ruled, YYYY-MM-DD') from None
        applies = rule.get('applies') or {}
        for key in ('measure',):
            if key in applies and applies[key] not in mdl.measures:
                raise ValueError(f'semantic model: the default {rid} names measure {applies[key]}, which the model does not hold')
        for key in ('beside', 'measures'):
            for name in applies.get(key, []):
                if name not in mdl.measures:
                    raise ValueError(f'semantic model: the default {rid} names measure {name}, which the model does not hold')
        if 'dimension' in applies and applies['dimension'] not in mdl.dimensions:
            raise ValueError(f'semantic model: the default {rid} names dimension {applies["dimension"]}, which the model does not hold')
        if 'limit' in applies and (type(applies['limit']) is not int or not 1 <= applies['limit'] <= MAX_LIMIT):
            raise ValueError(f'semantic model: the default {rid} lists a limit that is not a whole number from 1 to {MAX_LIMIT}')
        for name in [applies['window']] if 'window' in applies else []:
            if name not in windows:
                raise ValueError(f'semantic model: the default {rid} names window {name}, which is not a relative window of the model')
        for name in applies.get('alternates', []):
            if name not in windows:
                raise ValueError(f'semantic model: the default {rid} names window {name}, which is not a relative window of the model')
        if 'absent' in applies and applies['absent'] not in {c['name'] for c in mdl.absent.values()}:
            raise ValueError(f'semantic model: the default {rid} names absent concept {applies["absent"]}, which the model does not list')
        rules[rid] = rule
    return {'rules': rules, 'windows': windows}


def relative_window(name, day, mdl=None):
    """(the semantic window a relative window names on the page's `day`, the relative window it was read as): {period, anchor}
    with the anchor the page's day, or the first day of the window `step` windows before the one holding it. A window the model
    does not read yet is read as its interim window, and the second item says so (none does today: the year to date was read as
    the 4-4-5 period until PR #186 added it)."""
    from .record_store import parse_window as tool_window, previous_window
    mdl = mdl or model()
    windows = mdl.defaults['windows']
    if name not in windows:
        raise SemanticError(f'No relative window {name!r}; the model names ' + ', '.join(windows), list(windows))
    spec = windows[name]
    if spec['period'] not in WINDOW_PERIODS:
        spec = windows[spec['interim']]
    day = date.fromisoformat(str(day)[:10])
    if spec['step'] == 0:
        return {'period': spec['period'], 'anchor': day.isoformat()}, spec['name']
    _, _, start, end = tool_window({'period': spec['period'], 'anchor': day.isoformat()})
    for _ in range(-spec['step']):
        start, end = previous_window(spec['period'], start, end)
    return {'period': spec['period'], 'anchor': start.isoformat()}, spec['name']


_MODEL = {}


def model():
    """The model of `semantic_model.json`, loaded and checked once."""
    if 'model' not in _MODEL:
        _MODEL['model'] = Model(json.loads(MODEL_PATH.read_text()))
    return _MODEL['model']


# ------------------------------------------------------------------ the request

@dataclass
class SemanticQuery:
    """measure x group_by x filters x window (issue #117). `window` is {period: day|week|month|fiscal, anchor:
    YYYY-MM-DD}; `shift` 1-3 or None for all shifts (a `shift` filter is the same thing); `compare` None or
    'previous' (the previous window of the same kind beside every row); `order` value (largest first),
    value_asc or dimension (the dimension's own order; the default for a time, shift or lane dimension);
    `limit` the rows returned, 1-MAX_LIMIT (the total is always over every row); `share` None or one value of the
    single group_by dimension whose row is returned whatever the limit, a zero row when it has no records (the review
    of PR #155: the share of a value is that value's row, never the total); `each_shift` True puts each shift's value
    beside the total, read by a statement of its own split by shift (the owner's no-window default, issue #172: all
    shifts, each shift broken out beside the total)."""
    measure: str
    group_by: list = field(default_factory=list)
    filters: dict = field(default_factory=dict)
    window: dict = None
    compare: str = None
    order: str = None
    limit: int = DEFAULT_LIMIT
    shift: int = None
    share: object = None
    each_shift: bool = False

    def to_arguments(self):
        """The tool call's arguments: plain JSON, in a fixed order (a plan and a trace carry them); `share` only when set."""
        out = {'measure': self.measure, 'window': dict(self.window) if self.window else None, 'group_by': list(self.group_by),
               'filters': dict(self.filters), 'shift': self.shift, 'compare': self.compare, 'order': self.order, 'limit': self.limit}
        if self.share is not None:
            out['share'] = self.share
        if self.each_shift:
            out['each_shift'] = True   # only when set: every query before issue #172 keeps its arguments and its trace
        return out

    @classmethod
    def from_arguments(cls, arguments):
        if not isinstance(arguments, dict):
            raise SemanticError('A semantic query is an object: measure, window, group_by, filters, shift, compare, order, limit, share, '
                                'each_shift')
        unknown = set(arguments) - {'measure', 'window', 'group_by', 'filters', 'shift', 'compare', 'order', 'limit', 'share', 'each_shift'}
        if unknown:
            raise SemanticError(f'Unknown semantic query fields: {", ".join(sorted(unknown))}')
        values = {k: arguments[k] for k in arguments if arguments[k] is not None or k in ('compare', 'order', 'shift', 'window')}
        values.setdefault('group_by', [])
        values.setdefault('filters', {})
        values.setdefault('limit', DEFAULT_LIMIT)
        if 'measure' not in values:
            raise SemanticError('A semantic query names a measure')
        return cls(**values)


def _nearest(word, words, n=5):
    """The nearest valid words to `word` (difflib's ratio), then any that contain it; at most `n`."""
    word = str(word).lower()
    close = difflib.get_close_matches(word, list(words), n=n, cutoff=0.6)
    close += [w for w in words if word and word in w and w not in close]
    return close[:n]


def _choices(word, words, n=5):
    """Canonical names near `word` among {word: canonical name}, in order, without repeats."""
    return list(dict.fromkeys(words[w] for w in _nearest(word, words, n * 3)))[:n]


def resolve_measure(name, mdl=None):
    mdl = mdl or model()
    if not isinstance(name, str) or not name.strip():
        raise SemanticError('Name a measure with m=, for example m=downtime_minutes; every measure is on /docs/semantic-model')
    found = mdl.measure_words.get(name.strip().lower())
    if found:
        return found
    absent = mdl.absent.get(name.strip().lower().replace('_', ' ')) or mdl.absent.get(name.strip().lower())
    if absent:
        # a measure the plant asks for that the records do not hold (issue #187): refused naming what is missing, never the nearest
        raise SemanticError(absent['refusal'], absent.get('instead', []))
    choices = _choices(name, mdl.measure_words)
    raise SemanticError(f'No measure {name!r} in the semantic model' + (f'; the nearest: {", ".join(choices)}' if choices else '') +
                        '. Every measure is on /docs/semantic-model.', choices)


def resolve_dimension(name, mdl=None):
    mdl = mdl or model()
    found = mdl.dimension_words.get(str(name).strip().lower()) if isinstance(name, str) else None
    if found:
        return found
    machine = (mdl.defaults['rules'].get('by_machine') or {}).get('applies') or {}
    if isinstance(name, str) and name.strip().lower() in [w.lower() for w in machine.get('words', [])]:
        # the records hold one corrugator (the by_machine default, issue #187): refused for that reason, never as a missing dimension
        raise SemanticError(f'{machine["says"]} Ask it with no split by machine.')
    choices = _choices(name, mdl.dimension_words)
    raise SemanticError(f'No dimension {name!r} in the semantic model' + (f'; the nearest: {", ".join(choices)}' if choices else '') +
                        '. Every dimension is on /docs/semantic-model.', choices)


def _usable(mdl, measure, dimension, as_filter):
    """None when `dimension` can slice (or filter) `measure`, else why not, with the dimensions that can."""
    m = mdl.measures[measure]
    rows, denominator = mdl.measure_entities(measure)
    entity = mdl.entities[rows]
    if mdl.reach(rows, dimension) is None:
        able = [d for d in mdl.dimensions if mdl.reach(rows, d) and mdl.mapped(rows, d) and _denominator_ok(mdl, m, denominator, d)
                and not (as_filter and mdl.dimensions[d]['type'] == 'time')]
        return (f'{m["label"]} ({measure}) is recorded per {entity["label"].lower()}, which carries no {dimension}; '
                f'it can be {"filtered" if as_filter else "split"} by: ' + ', '.join(able), able)
    if not mdl.mapped(rows, dimension):
        return (f'The records in this store carry no {dimension} yet, so {m["label"].lower()} cannot be '
                f'{"filtered" if as_filter else "split"} by it', [])
    if not _denominator_ok(mdl, m, denominator, dimension):
        able = [d for d in mdl.dimensions if mdl.reach(rows, d) and mdl.mapped(rows, d) and _denominator_ok(mdl, m, denominator, d)
                and not (as_filter and mdl.dimensions[d]['type'] == 'time')]
        return (f'{m["label"]} ({measure}) is read against {mdl.measures[m["denominator"]]["label"].lower()}, which carry no '
                f'{dimension}; it can be {"filtered" if as_filter else "split"} by: ' + ', '.join(able), able)
    return None


def _denominator_ok(mdl, m, denominator, dimension):
    return denominator is None or m.get('denominator_total') or mdl.reach(denominator, dimension) is not None


def parse_window(spec, first_day=None, last_day=None):
    """(period, anchor, start, end) of a semantic window: the period tools' four (record_store.parse_window), the year to date,
    {"period": "ytd", "anchor": "YYYY-MM-DD"}: 1 January of the anchor's year through the anchor (issue #185), and the windows to
    date (TO_DATE), {"period": "ptd", "anchor": "YYYY-MM-DD"}: the first day of the anchor's 4-4-5 period through the anchor
    (issue #187). With the store's first and last day, a window wholly outside them is refused with the calendar's reason, as
    the tools refuse theirs."""
    from .record_store import parse_window as tool_window
    if isinstance(spec, dict) and (spec.get('period') == YTD or spec.get('period') in TO_DATE):
        if set(spec) != {'period', 'anchor'} or not isinstance(spec['anchor'], str):
            raise ValueError('A window is {"period": "' + '|'.join(WINDOW_PERIODS) + '", "anchor": "YYYY-MM-DD"}')
        try:
            moment = date.fromisoformat(spec['anchor'])
        except ValueError:
            raise ValueError('Window anchor must be a YYYY-MM-DD date') from None
        if spec['period'] == YTD:
            start, end = moment.replace(month=1, day=1), moment
            if first_day and last_day and (end < first_day or start > last_day):
                raise ValueError(f'The year to date {start} to {end} is outside the dataset range {first_day} to {last_day}')
            return YTD, moment, start, end
        _, _, start, _ = tool_window({'period': TO_DATE[spec['period']], 'anchor': moment.isoformat()})
        end = moment
        if first_day and last_day and (end < first_day or start > last_day):
            raise ValueError(f'The {TO_DATE_LABELS[spec["period"]].lower()} {start} to {end} is outside the dataset range {first_day} to {last_day}')
        return spec['period'], moment, start, end
    try:
        return tool_window(spec, first_day, last_day)
    except ValueError as exc:
        if str(exc).startswith('Window period must be'):
            raise ValueError('Window period must be day, week, month, fiscal (4-4-5), ytd (the year to date) '
                             'or ptd (the 4-4-5 period to date)') from None
        raise


def _window_bounds(window):
    return parse_window(window)


def ytd_label(start, end, mdl=None):
    """`Year to date, 1 Jan–14 Sep 2026 (2026-01-01 to 2026-09-14)`: the label the model gives the window, then its dates."""
    label = (mdl or model()).windows[YTD]['label']
    return f"{label}, 1 Jan–{end.day} {end.strftime('%b')} {end.year} ({start.isoformat()} to {end.isoformat()})"


def to_date_label(period, start, end):
    """`Period to date, 4-4-5 P2 FY27 (4 weeks), 2026-08-31 to 2026-09-14`: the window's name, the period it is part of, its dates."""
    from .record_store import fiscal_bounds
    return f'{TO_DATE_LABELS[period]}, {fiscal_bounds(start)[2]}, {start.isoformat()} to {end.isoformat()}'


def window_of(store, spec, mdl=None):
    """The window envelope of a semantic window (the store's `_window`: period, anchor, start, end, label, the production
    days expected and observed, coverage); the year to date and a window to date are described by the store's own calendar and
    labelled here."""
    if isinstance(spec, dict) and spec.get('period') == YTD:
        _, anchor, start, end = parse_window(spec, store._first, store._last)
        window = store._describe(YTD, start, end, anchor)
        window['label'] = ytd_label(start, end, mdl)
        return window
    if isinstance(spec, dict) and spec.get('period') in TO_DATE:
        period, anchor, start, end = parse_window(spec, store._first, store._last)
        window = store._describe(period, start, end, anchor)
        window['label'] = to_date_label(period, start, end)
        return window
    return store._window(spec)


def validate(query, store=None, mdl=None):
    """The query with every name resolved (synonyms to the model's names, filter values to the store's own
    values when `store` is given), or SemanticError naming what is wrong and the nearest valid choices."""
    mdl = mdl or model()
    if isinstance(query, dict):
        query = SemanticQuery.from_arguments(query)
    if not isinstance(query, SemanticQuery):
        raise SemanticError('Expected a SemanticQuery')
    measure = resolve_measure(query.measure, mdl)
    group_by = query.group_by
    if isinstance(group_by, str):
        group_by = [g for g in group_by.split(',') if g]
    if not isinstance(group_by, (list, tuple)) or len(group_by) > MAX_GROUP_BY:
        raise SemanticError(f'group_by lists at most {WORDS[MAX_GROUP_BY]} dimensions')
    by = []
    for name in group_by:
        dim = resolve_dimension(name, mdl)
        if dim in by:
            raise SemanticError(f'group_by names {dim} twice')
        problem = _usable(mdl, measure, dim, as_filter=False)
        if problem:
            raise SemanticError(*problem)
        by.append(dim)
    if not isinstance(query.filters, dict):
        raise SemanticError('filters maps a dimension to one value, for example {"place": "Double backer"}')
    shift = query.shift
    filters = {}
    for name, value in query.filters.items():
        dim = resolve_dimension(name, mdl)
        if dim == 'shift':
            shift = _shift(value) if shift is None or _shift(value) == shift else _conflict(shift, value)
            continue
        if mdl.dimensions[dim]['type'] == 'time':
            raise SemanticError(f'{dim} is a time dimension: the window sets the time (the grain and the day of the address), never a filter')
        problem = _usable(mdl, measure, dim, as_filter=True)
        if problem:
            raise SemanticError(*problem)
        if dim in filters:
            raise SemanticError(f'filters name {dim} twice')
        filters[dim] = resolve_value(dim, value, store, mdl) if store is not None else value
        _within_own_filter(mdl, measure, dim, filters[dim], store)
    shift = _shift(shift)
    if shift is not None:
        unshifted = [e for e in dict.fromkeys(mdl.measure_entities(measure)) if e and mdl.entities[e]['columns'].get('shift') is None]
        if unshifted and not mdl.measures[measure].get('denominator_total'):
            # a roll carries its paper run's day and no shift (issue #187): peel and core are read over all shifts, never as a zero
            raise SemanticError(f'{mdl.measures[measure]["label"]} ({measure}) is recorded per {mdl.entities[unshifted[0]]["label"].lower()}, '
                                'which carries no shift: ask it over all shifts')
    if query.window is None:
        raise SemanticError('A semantic query needs a window: {"period": "' + '|'.join(WINDOW_PERIODS) + '", "anchor": "YYYY-MM-DD"}')
    try:   # a window outside the dataset, or a weekend day, is refused with the calendar's reason
        window_of(store, query.window, mdl) if store is not None else parse_window(query.window)
    except SemanticError:
        raise
    except ValueError as exc:
        raise SemanticError(str(exc)) from None
    compare = {'prev': 'previous'}.get(query.compare, query.compare)
    if compare is not None and compare not in COMPARES:
        raise SemanticError('compare is previous (the previous window of the same kind) or none')
    if compare and query.window['period'] == YTD:
        # the year to date has no window of the same kind just before it (issue #185): never last year's whole year beside it
        raise SemanticError('compare=prev puts the previous window of the same kind beside a query; the year to date has none: ask it by '
                            'itself, or a month or a 4-4-5 period against the one before it')
    to_date = query.window['period'] in TO_DATE
    if compare and to_date:
        # a window to date has no window of the same kind just before it: never the whole previous period beside part of this one
        raise SemanticError(f'compare=prev puts the previous window of the same kind beside a query; the {TO_DATE_LABELS[query.window["period"]].lower()} '
                            'has none: ask it by itself, or a whole 4-4-5 period against the one before it')
    timed = next((d for d in by if mdl.dimensions[d]['type'] == 'time'), None)
    if timed and query.window['period'] == YTD and mdl.dimensions[timed]['grain'] != 'day':   # it holds the anchor's whole day
        # the year to date ends on its anchor, inside its own week, month and 4-4-5 period: a split of it by time would end on a part
        # of one, read as the whole (the reviewer's check of b76f8e4: "which week had the fewest stops this year" named the one day
        # of the anchor's week)
        raise SemanticError(f'A split of the year to date by {timed} ends on a part of the anchor\'s {timed}, read as a whole one: ask the '
                            'year to date by a dimension that is not time, or a month or a 4-4-5 period by day or week')
    if timed and to_date and mdl.dimensions[timed]['grain'] != 'day':
        # it ends on its anchor, inside its own week, month and period: a split by them would end on a part of one, read as a whole
        raise SemanticError(f'A split of the {TO_DATE_LABELS[query.window["period"]].lower()} by {timed} ends on a part of the anchor\'s {timed}, '
                            'read as a whole one: ask it by a dimension that is not time, or by day')
    if compare and timed:
        # this week's Monday is not last week's: no row of a time split lines up with the window before, and a missed
        # row would read as a zero
        raise SemanticError(f'compare=prev puts the previous window beside each row of the same slice; a split by {timed} has no row in '
                            'common with the window before, so the two are not set side by side: ask each window by itself, or split '
                            'by a dimension that is not time')
    order = query.order
    if order is None:
        first = by[0] if by else None
        order = 'dimension' if first and (mdl.dimensions[first]['type'] == 'time' or first in ('shift', 'lane')) else 'value'
    if order not in ORDERS:
        raise SemanticError('order is value (largest first), value_asc or dimension')
    limit = query.limit
    if type(limit) is not int or not 1 <= limit <= MAX_LIMIT:
        raise SemanticError(f'limit is a whole number of rows from 1 to {MAX_LIMIT}')
    share = query.share
    if share is not None:
        # the share of one value: the row of that value in a split of an additive quantity, whose share DuckDB computes
        # against the split's total
        if len(by) != 1 or mdl.dimensions[by[0]]['type'] == 'time':
            raise SemanticError('share names one value of the one dimension the query is split by (not a time dimension)')
        if mdl.measures[measure]['agg'] not in ADDITIVE:
            raise SemanticError(f'{mdl.measures[measure]["label"]} ({measure}) is not a sum or a count, so it has no share of a total')
        if compare is not None:
            raise SemanticError('share and compare=prev are asked one at a time')
        if by[0] in filters:
            raise SemanticError(f'share names a value of {by[0]}, which is also a filter: the share of a value within itself is all of it')
        share = resolve_value(by[0], share, store, mdl) if store is not None else share
    each_shift = query.each_shift
    if each_shift not in (False, True):
        raise SemanticError('each_shift is true or false')
    if each_shift and (shift is not None or 'shift' in by or 'shift' in filters):
        raise SemanticError('each_shift puts each shift beside the total of all shifts: it is asked with no shift named and no split by shift')
    if each_shift and compare is not None:
        raise SemanticError('each_shift and compare=prev are asked one at a time')
    no_breakout = shift_breakout(measure, mdl) if each_shift else None
    if no_breakout == 'priced':
        # a priced measure's shifts must add to its total in whole dollars, as the money ledger splits them (#164): not yet here
        raise SemanticError('each_shift puts each shift beside a count, a sum or a ratio; a priced measure\'s shifts are on its money card')
    if no_breakout == 'count_distinct':
        # a paper change or a production day can fall in two shifts, so the shifts' counts do not add up to the total (#164's rule; the
        # coordinator's round 1 on PR #192, item 4)
        raise SemanticError('each_shift puts each shift beside a count, a sum or a ratio; a distinct count\'s shifts can share a record, '
                            'so they do not add up to its total')
    if no_breakout == 'unshifted':
        # a roll carries its paper run's day and no shift (issue #187): its shifts cannot be read at all (the coordinator's round 2 on
        # PR #192, item 2: the address of a roll measure with each=shift answered "cannot be split by it")
        entity = unshifted_entity(measure, mdl)
        raise SemanticError('each_shift puts each shift beside the total; ' + (
            f'{mdl.measures[measure]["label"]} ({measure}) is recorded per {entity["label"].lower()}, which carries no shift: ask it over '
            'all shifts' if entity else _usable(mdl, measure, 'shift', as_filter=False)[0]))
    return SemanticQuery(measure=measure, group_by=by, filters=filters, window={'period': query.window['period'], 'anchor': query.window['anchor']},
                         compare=compare, order=order, limit=limit, shift=shift, share=share, each_shift=each_shift)


def unshifted_entity(measure, mdl=None):
    """The entity a measure reads that carries no shift (a roll, issue #187), or None. A ratio over a total of the window
    (`denominator_total`) reads its shift from its numerator, so it has none."""
    mdl = mdl or model()
    if mdl.measures[measure].get('denominator_total'):
        return None
    found = [e for e in dict.fromkeys(mdl.measure_entities(measure)) if e and mdl.entities[e]['columns'].get('shift') is None]
    return mdl.entities[found[0]] if found else None


def shift_breakout(measure, mdl=None):
    """None when each shift of a measure can stand beside its total and the shifts add up to it (#164's rule), else why not: 'priced'
    (dollars: a priced measure's shifts are on its money card), 'count_distinct' (its shifts can share a record) or 'unshifted' (it is
    recorded on a table that carries no shift: a roll's peel, core and paper consumed). The one rule `validate` refuses `each_shift`
    by, the read-back planner asks the breakout by, and the card's Read as line says (the coordinator's round 2 on PR #192, item 2)."""
    mdl = mdl or model()
    agg = mdl.measures[measure]['agg']
    if agg in ('priced', 'count_distinct'):
        return agg
    if unshifted_entity(measure, mdl) is not None or _usable(mdl, measure, 'shift', as_filter=False):
        return 'unshifted'
    return None


WORDS = {1: 'one', 2: 'two', 3: 'three'}


def _parts(mdl, measure):
    """The simple measures whose records a measure reads: itself, a ratio's numerator and denominator, a priced measure's quantity."""
    m = mdl.measures[measure]
    return [m['numerator'], m['denominator']] if m['agg'] == 'ratio' else [m['quantity']] if m['agg'] == 'priced' else [measure]


def _without_filter(mdl, measure):
    """The measure that reads what `measure` reads without its own filter (downtime_minutes for maintenance_pm_minutes,
    downtime_pct for op_maint_pct), or None."""
    def twin(name):
        m = mdl.measures[name]
        if not m.get('filter'):
            return name
        return next((o for o, om in mdl.measures.items() if om['agg'] == m['agg'] and om.get('entity') == m['entity']
                     and om.get('expr') == m.get('expr') and not om.get('filter') and not om.get('above_band')), None)
    m = mdl.measures[measure]
    if m['agg'] in SIMPLE:
        return twin(measure)
    if m['agg'] == 'ratio':
        n, d = twin(m['numerator']), twin(m['denominator'])
        return next((o for o, om in mdl.measures.items() if om['agg'] == 'ratio' and (om['numerator'], om['denominator']) == (n, d)
                     and om.get('scale', 1) == m.get('scale', 1)), None)
    q = twin(m['quantity'])
    return next((o for o, om in mdl.measures.items() if om['agg'] == 'priced' and om['quantity'] == q and om['price_kind'] == m['price_kind']), None)


def _within_own_filter(mdl, measure, dim, value, store=None):
    """Refuse a filter on the column a measure's own filter keeps to, with a value outside it (operator and maintenance
    downtime of the External kind): every record it would keep is one the measure never counts, so it would read as a
    recorded zero (the coordinator's re-review of PR #148). The refusal names the measure's own values (the ones the
    store holds) and the measure that counts them all."""
    spec = mdl.dimensions[dim]
    synonyms = [c for c, words in (spec.get('value_synonyms') or {}).items() if str(value).strip().lower() in (w.lower() for w in words)]
    for part in _parts(mdl, measure):
        pm = mdl.measures[part]
        for column, allowed in (pm.get('filter') or {}).items():
            if spec['entity'] != pm['entity'] or spec['expr'] != '{' + column + '}':
                continue
            allowed = allowed if isinstance(allowed, list) else [allowed]
            if any(_same(v, a) for v in [value, *synonyms] for a in allowed):
                continue
            held = store_values(dim, store, mdl) if store is not None else None
            shown = [a for a in allowed if held is None or any(_same(a, h) for h in held)] or allowed
            word = spec['label'].lower()
            listed = ', '.join(shown[:-1]) + ' or ' + shown[-1] if len(shown) > 1 else shown[0]
            other = _without_filter(mdl, measure)
            ask = f'ask {other} for every {word}' if other else 'ask a measure without that filter (every measure is on /docs/semantic-model)'
            raise SemanticError(f'{mdl.measures[measure]["label"]} ({measure}) counts only {word} {listed}: {word} {value} is outside it, '
                                f'and would read as a recorded zero. Filter by one of those, or {ask}.', shown)


def _shift(value):
    if value is None:
        return None
    if isinstance(value, str) and value.strip() in ('1', '2', '3'):
        return int(value.strip())
    if type(value) is int and value in (1, 2, 3):
        return value
    raise SemanticError('shift is 1, 2 or 3, or none for all shifts')


def _conflict(shift, value):
    raise SemanticError(f'The query is for shift {shift}; a shift filter of {value} contradicts it')


# ---- dimension values: the store's own
_VALUES = {}
LOOKUP_ROWS = 500   # a dimension with more distinct values than this is checked value by value, never listed


def _value_sql(mdl, dim):
    """(sql listing the dimension's distinct values over the whole store, its parameters) for a categorical dimension."""
    spec = mdl.dimensions[dim]
    owner = list(mdl.entities)[0] if spec['entity'] == '*' else spec['entity']
    entity = mdl.entities[owner]
    expr = _render(mdl, spec['expr'], owner, 'b')
    where, params = _where_sql(entity['where'], 'b', _physical_columns()[entity['table']]) if entity.get('where') else ('', [])
    return f"SELECT DISTINCT {expr} AS v FROM {entity['table']} b" + (f' WHERE {where}' if where else ''), params


def _fetch(store, sql, params, limit):
    """One read of the store: a DuckDB error (the model file loaded but DuckDB refuses its SQL, such as a text column
    compared with a number) is a refusal with the reason, never an exception the server would answer with a 500 (the
    coordinator's re-review of PR #148), whether it comes from a filter's value lookup or the query itself."""
    try:
        return store._fetch(sql, params, limit=limit)
    except duckdb.Error as exc:
        reason = str(exc).splitlines()[0][:200]
        raise SemanticError(f'The semantic model could not run this request in DuckDB ({type(exc).__name__}: {reason})') from None


def store_values(dim, store, mdl=None):
    """The dimension's distinct values in the store (None for a dimension with more than LOOKUP_ROWS)."""
    mdl = mdl or model()
    key = (id(store), getattr(store, 'content_hash', None), id(mdl), dim)
    if key not in _VALUES:
        sql, params = _value_sql(mdl, dim)
        rows = _fetch(store, f'SELECT v FROM ({sql}) WHERE v IS NOT NULL ORDER BY v LIMIT {LOOKUP_ROWS + 1}', params, limit=LOOKUP_ROWS + 1)
        values = [r['v'] for r in rows]
        _VALUES[key] = None if len(values) > LOOKUP_ROWS else values
    return _VALUES[key]


def _same(value, candidate):
    if isinstance(candidate, str):
        return isinstance(value, str) and value.strip().lower() == candidate.lower()
    try:
        return float(str(value).strip()) == float(candidate)
    except (TypeError, ValueError):
        return False


def resolve_value(dim, value, store, mdl=None):
    """The store's own value a filter names: the value itself (in any case), or the value one of its synonyms
    stands for; else SemanticError with the nearest values the store holds."""
    mdl = mdl or model()
    if not isinstance(value, (str, int, float)) or isinstance(value, bool) or (isinstance(value, str) and not value.strip()):
        raise SemanticError(f'{dim} takes one value')
    spec = mdl.dimensions[dim]
    # a word may stand for several values (planned maintenance is Scheduled in record contract v2, PM in v1):
    # it resolves to the one the store holds
    synonyms = {}
    for canonical, words in (spec.get('value_synonyms') or {}).items():
        for word in words:
            synonyms.setdefault(word.lower(), []).append(canonical)
    values = store_values(dim, store, mdl)
    if values is not None:
        for candidate in values:
            if _same(value, candidate):
                return candidate
        for canonical in synonyms.get(str(value).strip().lower(), []):
            for candidate in values:
                if _same(canonical, candidate):
                    return candidate
        shown = {str(v).lower(): v for v in values}
        near = [shown[w] for w in _nearest(value, shown)]
        if near:
            raise SemanticError(f'No {spec["label"].lower()} {value!r} in the records; the nearest: ' + ', '.join(str(c) for c in near), near)
        # nothing near: every value the records hold (at most LOOKUP_ROWS; a longer dimension is checked value by value
        # below), never the first of them and "N more" with nowhere to see the rest (the coordinator's re-review of PR #148)
        raise SemanticError(f'No {spec["label"].lower()} {value!r} in the records; the values are: ' + ', '.join(str(c) for c in values), values)
    # a dimension with many values (paper runs, orders): checked one by one, the nearest by similarity
    sql, params = _value_sql(mdl, dim)
    hit = _fetch(store, f'SELECT v FROM ({sql}) WHERE lower(CAST(v AS VARCHAR)) = lower(?) LIMIT 1', params + [str(value).strip()], limit=1)
    if hit:
        return hit[0]['v']
    near = _fetch(store, f'SELECT v FROM ({sql}) WHERE v IS NOT NULL ORDER BY jaro_winkler_similarity(lower(CAST(v AS VARCHAR)), lower(?)) DESC, v LIMIT 5',
                  params + [str(value).strip()], limit=5)
    choices = [r['v'] for r in near]
    raise SemanticError(f'No {spec["label"].lower()} {value!r} in the records; the nearest: ' + ', '.join(str(c) for c in choices), choices)


# ------------------------------------------------------------------ compiling

def _physical(expr, alias, entity_name, mdl=None):
    """A physical expression with each of its table's columns qualified by `alias`."""
    mdl = mdl or model()
    columns = _physical_columns()[mdl.entities[entity_name]['table']]
    out = []
    for token in _TOKEN.findall(expr):
        out.append(f'{alias}.{token}' if token in columns else token)
    return ''.join(out)


BASELINE_ALIAS = 'bl'     # the grade baselines a part joins (`_Part._join_baseline`)
BASELINE_HOLDER = 'bg'    # the baseline entity's row a part of another entity joins to read its grade (a stop's setup)


def _baseline_value(mdl, entity_name, alias):
    """The speed baseline of a row's board grade: the joined baseline, else the grade's fallback (its target) from the row's own
    setup, `alias` when the row is a setup, the setup the part joined (BASELINE_HOLDER) when it is a stop."""
    base = mdl.spec['baseline']
    holder = alias if entity_name == base['entity'] else BASELINE_HOLDER
    return f"coalesce({BASELINE_ALIAS}.baseline_fpm, {_render(mdl, base['fallback'], base['entity'], holder)})"


def _column(mdl, entity_name, logical, alias):
    if logical == BASELINE_COLUMN and logical not in mdl.entities[entity_name]['columns'] and mdl.baseline_reaches(entity_name):
        return _baseline_value(mdl, entity_name, alias)
    expr = mdl.entities[entity_name]['columns'][logical]
    if expr is None:
        raise SemanticError(f'The records in this store carry no {logical} yet')
    sql = _physical(expr, alias, entity_name, mdl)
    return sql if re.fullmatch(r'[A-Za-z_]\w*\.[A-Za-z_]\w*', sql) else f'({sql})'


def _render(mdl, template, entity_name, alias):
    return _PLACEHOLDER.sub(lambda m: _column(mdl, entity_name, m[1], alias), template)


def _fiscal_start(expr):
    """The first day of the 4-4-5 period that contains the DATE `expr` (record_store.fiscal_period, in SQL):
    52-week years from FISCAL_START, each four quarters of FISCAL_WEEKS."""
    from .record_store import FISCAL_START, FISCAL_WEEKS
    quarter = sum(FISCAL_WEEKS)
    weeks = f"CAST(floor(datediff('day', DATE '{FISCAL_START.isoformat()}', {expr}) / 7) AS INTEGER)"
    in_year = f'(({weeks} % 52) + 52) % 52'
    in_quarter = f'({in_year} % {quarter})'
    offsets, edges, first = [], [], 0
    for weeks_in in FISCAL_WEEKS[:-1]:
        edges.append(first + weeks_in)
        offsets.append(first)
        first += weeks_in
    case = 'CASE ' + ' '.join(f'WHEN {in_quarter} < {edge} THEN {offset}' for edge, offset in zip(edges, offsets)) + f' ELSE {first} END'
    start_week = f'({weeks} - {in_year} + ({in_year} - {in_quarter}) + {case})'
    return f"(DATE '{FISCAL_START.isoformat()}' + 7 * {start_week})"


def _dimension_sql(mdl, dim, entity_name, alias):
    spec = mdl.dimensions[dim]
    expr = _render(mdl, spec['expr'], entity_name, alias)
    grain = spec.get('grain')
    if grain == 'week':
        return f"CAST(date_trunc('week', {expr}) AS DATE)"
    if grain == 'month':
        return f"CAST(date_trunc('month', {expr}) AS DATE)"
    if grain == 'fiscal':
        return _fiscal_start(expr)
    return expr


@dataclass
class Statement:
    name: str
    sql: str
    params: list


class _Part:
    """One aggregate over one entity: its FROM, joins and WHERE for a window, a shift and the filters that reach it."""

    def __init__(self, mdl, entity_name, dims, filters, shift, measure=None, also=(), bounds=None, through=None):
        self.mdl, self.entity_name, self.entity = mdl, entity_name, mdl.entities[entity_name]
        self.aliases, self.joins = {entity_name: 'b'}, []
        # the store's first and last day: the trailing year of a grade baseline stays inside the records, as the tools' does;
        # `through`, the day asked about (the query's own window's last day): the window before it is held at the same baselines
        self.bounds, self.through, self.baseline = bounds, through, False
        self.dims = [(d, self._dimension(d)) for d in dims]
        self.where = []
        date_col = _column(mdl, entity_name, 'production_date', 'b')
        self.where.append(f'{date_col} BETWEEN ? AND ?')
        self.filter_params = []   # every value after the window's two dates, in the order of the clauses that read them
        if shift is not None:
            self.where.append(f"{_column(mdl, entity_name, 'shift', 'b')} = ?")
            self.filter_params.append(shift)
        self.shift = shift
        if self.entity.get('where'):
            where, params = _where_sql(self.entity['where'], 'b', _physical_columns()[self.entity['table']])
            self.where.append(f'({where})')
            self.filter_params.extend(params)
        for dim, value in filters.items():
            if mdl.reach(entity_name, dim) is None:
                continue   # a slice of the numerator only (denominator_total): the denominator stays the whole
            self.where.append(f'{self._dimension(dim)} = ?')
            self.filter_params.append(value)
        measure = measure or {}
        for column, value in measure.get('filter', {}).items():   # the measure's own rows: one value, or any of a list
            values = value if isinstance(value, list) else [value]
            self.where.append(f"{_column(mdl, entity_name, column, 'b')} IN ({', '.join('?' for _ in values)})")
            self.filter_params.extend(values)
        if measure.get('above_band'):   # the records over one of the owner's lines (targets.json), the line a bound value
            rule = measure['above_band']
            self.where.append(f"{_render(mdl, rule['expr'], entity_name, 'b')} > ?")
            self.filter_params.append(targets.BANDS[rule['band']][rule['line']])
        if any('{' + BASELINE_COLUMN + '}' in ((m or {}).get('expr') or '') for m in (measure, *also)):
            self._join_baseline()

    def _join_baseline(self):
        """Join each board grade's speed baseline (the model's `baseline` block; targets.json, speed): its sustained speed over
        the trailing year ending on the window's last day, lineal feet over running minutes of the grade's setups with at least
        record_store.SPEED_MIN_RUN_MINUTES of running time, rounded to 0.1 ft/min half to even, as Python's round in
        record_store.grade_speed_baselines rounds it.
        DuckDB computes it in the statement that reads it; its three values are bound when the part binds a window."""
        mdl, base = self.mdl, self.mdl.spec['baseline']
        owner = base['entity']
        holder = 'b'
        if self.entity_name != owner:
            holder = BASELINE_HOLDER
            join = mdl.joins[(self.entity_name, owner)]
            on = ' AND '.join(f"{_column(mdl, self.entity_name, left, 'b')} = {_column(mdl, owner, right, holder)}" for left, right in join['on'])
            self.joins.append(f"LEFT JOIN {mdl.entities[owner]['table']} {holder} ON {on}")
        minutes = _render(mdl, base['minutes'], owner, 'bb')
        sql = (f"SELECT {_render(mdl, base['grade'], owner, 'bb')} AS grade, round_even(sum({_render(mdl, base['feet'], owner, 'bb')}) / "
               f"nullif(sum({minutes}), 0), 1) AS baseline_fpm FROM {mdl.entities[owner]['table']} bb "
               f"WHERE {_column(mdl, owner, 'production_date', 'bb')} BETWEEN ? AND ? AND {minutes} >= ? GROUP BY ALL")
        self.joins.append(f"LEFT JOIN ({sql}) {BASELINE_ALIAS} ON {BASELINE_ALIAS}.grade = {_render(mdl, base['grade'], owner, holder)}")
        self.baseline = True

    def baseline_params(self, end):
        """The baseline join's values: the trailing year's first and last day (record_store.trailing_year: the 365 days ending on the
        day asked about, the query's own window's last day, else `end`; inside the records) and the shortest running time that counts.
        The window before a compared one is held at the same baselines, as get_speed_variance holds both sides."""
        if not self.baseline:
            return []
        from .record_store import SPEED_MIN_RUN_MINUTES
        last = date.fromisoformat(str(self.through or end)[:10])
        first = last - timedelta(days=364)
        if self.bounds:
            last = min(last, self.bounds[1])
            first = max(last - timedelta(days=364), self.bounds[0])
        return [first, last, SPEED_MIN_RUN_MINUTES]

    def _dimension(self, dim):
        owner = self.mdl.reach(self.entity_name, dim)
        if owner not in self.aliases:
            alias = f'j{len(self.aliases)}'
            self.aliases[owner] = alias
            join = self.mdl.joins[(self.entity_name, owner)]
            on = ' AND '.join(f"{_column(self.mdl, self.entity_name, left, 'b')} = {_column(self.mdl, owner, right, alias)}"
                              for left, right in join['on'])
            self.joins.append(f"LEFT JOIN {self.mdl.entities[owner]['table']} {alias} ON {on}")
        return _dimension_sql(self.mdl, dim, owner, self.aliases[owner])

    def source(self):
        return f"{self.entity['table']} b" + ''.join(f' {j}' for j in self.joins)

    def bind(self, start, end):
        # the baseline join sits in the FROM, before the WHERE: its values come first
        return self.baseline_params(end) + [start, end] + list(self.filter_params)

    def ids(self):
        if self.entity['id'] is None:
            return 'CAST([] AS VARCHAR[])'
        key = _column(self.mdl, self.entity_name, self.entity['id'], 'b')
        return f'list(DISTINCT {key} ORDER BY {key})[1:{SOURCE_ID_CAP}]'

    def count_ids(self):
        return 'count(*)'


def _aggregate(mdl, name, alias='b', entity_name=None):
    m = mdl.measures[name]
    entity_name = entity_name or m['entity']
    if m['agg'] == 'count':
        return 'count(*)'
    expr = _render(mdl, m['expr'], entity_name, alias)
    if m['agg'] == 'count_distinct':
        return f'count(DISTINCT {expr})'
    # a sum over no records is a recorded zero inside the dataset, as a count is (no stop is no downtime); a window
    # outside the dataset is refused, and an unavailable previous window reads null in `run`, never zero
    return f'coalesce(sum({expr}), 0)'


class Compiled:
    """The statements one validated query runs, in order, and how to read their rows."""

    def __init__(self, query, mdl, zero_fill=False, bounds=None):
        self.query, self.mdl, self.bounds = query, mdl, bounds
        self.measure = mdl.measures[query.measure]
        _, _, start, end = _window_bounds(query.window)
        self.window = (start, end)
        self.previous = None
        if query.compare == 'previous':
            from .record_store import previous_window
            self.previous = previous_window(query.window['period'], start, end)
        self.zero_fill = zero_fill and _fills_zeros(mdl, query)
        self.extra = apart_slack(mdl, query)   # the rows a ranking of stops sets apart, read beyond its limit (`run` keeps N that rank)
        self.statements = []
        if query.group_by:
            self.statements.append(Statement('groups', *self._sql(query.group_by, grouped=True)))
        if query.share is not None:
            # the asked value's row whatever the limit, and a zero row when it has no records: DuckDB reads the share of a
            # value from the whole split, never from the rows listed
            body, params = self._body(query.group_by, self.window, grouped=True)
            sql = ('SELECT ? AS d0, coalesce(t.value, 0) AS value, coalesce(t.share_pct, 0) AS share_pct, coalesce(t.source_count, 0) '
                   f'AS source_count, t.source_ids AS source_ids FROM (SELECT 1) one LEFT JOIN ({body}) t ON t.d0 IS NOT DISTINCT FROM ?')
            self.statements.append(Statement('share', sql, [query.share] + params + [query.share]))
        self.statements.append(Statement('total', *self._sql([], grouped=False)))
        if self.measure['agg'] == 'priced':
            for basis in PRICE_BASIS:
                part = _Part(mdl, mdl.measures[basis]['entity'], [], {}, query.shift)
                sql = f'SELECT {_aggregate(mdl, basis)} AS value FROM {part.source()} WHERE {" AND ".join(part.where)} LIMIT 1'
                self.statements.append(Statement(f'basis {basis}', sql, part.bind(*self.window)))

    def _simple(self, name, dims, span, grouped):
        m = self.mdl.measures[name]
        part = _Part(self.mdl, m['entity'], dims, self.query.filters, self.query.shift, m, bounds=self.bounds, through=self.window[1])
        cols = [f'{sql} AS d{i}' for i, (_, sql) in enumerate(part.dims)]
        share = ', value / nullif(sum(value) OVER (), 0) * 100 AS share_pct' if grouped and m['agg'] in ADDITIVE else ''
        if m.get('each'):
            # each group of records (a paper run on its day) summed inside the row's slice, held at its floor, then the groups
            # summed: DuckDB computes both levels; the records behind a row are its groups' records
            keys = [f"{_render(self.mdl, key, m['entity'], 'b')} AS k{j}" for j, key in enumerate(m['each']['of'])]
            groups = (f"SELECT {', '.join(cols + keys + [f'sum({_render(self.mdl, m['expr'], m['entity'], 'b')}) AS v', 'count(*) AS n', f'{part.ids()} AS ids'])} "
                      f"FROM {part.source()} WHERE {' AND '.join(part.where)} GROUP BY ALL")
            outer = [f'd{i}' for i in range(len(cols))]
            inner = (f"SELECT {', '.join(outer + [f'coalesce(sum(greatest(v, {float(m['each']['at_least'])!r})), 0) AS value', 'coalesce(sum(n), 0) AS source_count', f'list_sort(list_distinct(flatten(list(ids))))[1:{SOURCE_ID_CAP}] AS source_ids'])} "
                     f"FROM ({groups}) g" + (' GROUP BY ALL' if outer else ''))
        else:
            inner = (f"SELECT {', '.join(cols + [f'{_aggregate(self.mdl, name)} AS value', 'count(*) AS source_count', f'{part.ids()} AS source_ids'])} "
                     f"FROM {part.source()} WHERE {' AND '.join(part.where)}" + (' GROUP BY ALL' if cols else ''))
        params = part.bind(*span)
        if grouped and self.zero_fill:
            # a fewest ranking counts the values with no records as recorded zeros (the review of PR #155: a place with no stop
            # had the fewest stops, never the place with one): each value of the dimension the split did not return is a row
            # of zero, read from the store (a time dimension's: the window's scheduled days, or weeks or months)
            values, value_params = self._zero_values(span)
            inner = (f'SELECT * FROM ({inner}) a UNION ALL BY NAME SELECT v AS d0, 0 AS value, 0 AS source_count, NULL AS source_ids '
                     f'FROM ({values}) vals WHERE v IS NOT NULL AND v NOT IN (SELECT d0 FROM ({inner}) seen WHERE d0 IS NOT NULL)')
            params = params + value_params + params
        return inner, share, params

    def _zero_values(self, span):
        """(sql listing the values a fewest ranking reads, its parameters): a categorical dimension's every value in the
        store, a time dimension's buckets of the window's scheduled shifts (under the query's shift)."""
        dim = self.query.group_by[0]
        if self.mdl.dimensions[dim]['type'] != 'time':
            return _value_sql(self.mdl, dim)
        part = _Part(self.mdl, 'shift', [dim], {}, self.query.shift)
        return f"SELECT DISTINCT {part.dims[0][1]} AS v FROM {part.source()} WHERE {' AND '.join(part.where)}", part.bind(*span)

    def _body(self, dims, span, grouped):
        """The rows of one window: the dimensions d0, d1, the value (a priced measure's quantity), a ratio's numerator
        and denominator, the share of an additive total, the records behind each row, and the number of rows."""
        q, m = self.query, self.measure
        if m['agg'] in SIMPLE or m['agg'] == 'priced':
            name = m['quantity'] if m['agg'] == 'priced' else q.measure
            inner, share, params = self._simple(name, dims, span, grouped)
            return f'SELECT *{share}, count(*) OVER () AS groups FROM ({inner}) t', params
        return self._ratio(dims, span, grouped)

    def _sql(self, dims, grouped):
        """One statement: the window's rows, and with compare the previous window's value beside each row (and the
        change of the total), joined in DuckDB on the row's dimensions; ordered and limited."""
        keys = [f'd{i}' for i in range(len(dims))]
        limit = self.query.limit + self.extra if grouped else 1
        sql, params = self._body(dims, self.window, grouped)
        if self.previous is None:
            return f'SELECT * FROM ({sql}) cur' + self._order(keys) + ' LIMIT ?', params + [limit]
        before, before_params = self._body(dims, self.previous, grouped)
        on = ' AND '.join(f'cur.{k} IS NOT DISTINCT FROM prev.{k}' for k in keys) or 'true'
        change = '' if grouped else ', cur.value - prev.value AS delta'
        # a slice the previous window recorded nothing for is a recorded zero for a sum or a count (an unavailable previous
        # window reads null in `run`); a ratio of nothing has no value
        before_value = 'prev.value' if self.measure['agg'] == 'ratio' else 'coalesce(prev.value, 0)'
        sql = (f'SELECT cur.*, {before_value} AS previous_value{change} FROM ({sql}) cur LEFT JOIN ({before}) prev ON {on}'
               + self._order(keys) + ' LIMIT ?')
        return sql, params + before_params + [limit]

    def _ratio(self, dims, span, grouped):
        q, m, mdl = self.query, self.measure, self.mdl
        num, den = mdl.measures[m['numerator']], mdl.measures[m['denominator']]
        scale = m.get('scale', 1)
        # one FROM reads both parts when they share an entity: a baseline in either joins it
        n_part = _Part(mdl, num['entity'], dims, q.filters, q.shift, num, also=(den,) if num['entity'] == den['entity'] else (), bounds=self.bounds, through=self.window[1])
        keys = [f'd{i}' for i in range(len(dims))]
        n_cols = [f'{sql} AS d{i}' for i, (_, sql) in enumerate(n_part.dims)]
        group = ' GROUP BY ALL' if n_cols else ''
        numerator, denominator = _aggregate(mdl, m['numerator']), _aggregate(mdl, m['denominator'])
        where = ' AND '.join(n_part.where)
        restricted = any(part.get(k) for part in (num, den) for k in ('filter', 'above_band', 'each'))
        if num['entity'] == den['entity'] and not restricted:
            select = ', '.join(n_cols + [f'{numerator} AS numerator', f'{denominator} AS denominator',
                                         'count(*) AS source_count', f'{n_part.ids()} AS source_ids'])
            sql = (f'SELECT *, numerator / nullif(denominator, 0) * {scale} AS value, count(*) OVER () AS groups FROM ('
                   f'SELECT {select} FROM {n_part.source()} WHERE {where}{group}) t')
            return sql, n_part.bind(*span)
        shared = [d for d in dims if mdl.reach(den['entity'], d) is not None]
        d_part = _Part(mdl, den['entity'], shared, q.filters, q.shift, den, bounds=self.bounds, through=self.window[1])
        d_cols = [f'{sql} AS d{dims.index(d)}' for d, sql in d_part.dims]
        n_select = ', '.join(n_cols + [f'{numerator} AS numerator', 'count(*) AS source_count', f'{n_part.ids()} AS source_ids'])
        n_sql = f'SELECT {n_select} FROM {n_part.source()} WHERE {where}{group}'
        n_params = n_part.bind(*span)
        if num.get('each'):
            # a numerator summed over each group (the per-run speed gap): its rows as _simple reads them, named as a numerator
            inner, _, n_params = self._simple(m['numerator'], dims, span, grouped=False)
            n_sql = f"SELECT {', '.join(keys + ['value AS numerator', 'source_count', 'source_ids'])} FROM ({inner}) ne"
        d_select = ', '.join(d_cols + [f'{denominator} AS denominator'])
        d_sql = f"SELECT {d_select} FROM {d_part.source()} WHERE {' AND '.join(d_part.where)}" + (' GROUP BY ALL' if d_cols else '')
        # a slice whose dimension is not recorded (NULL on both sides) is one slice, as the compare join reads it, never a lost one
        on = [f'n.d{dims.index(d)} IS NOT DISTINCT FROM d.d{dims.index(d)}' for d in shared]
        if dims and len(shared) == len(dims):
            # every slice is a slice of the denominator too (a day, a shift): the denominator's slices are the rows, and a
            # slice with no numerator records is a recorded zero (a day without a stop is no downtime, not a missing day)
            fill = 'coalesce(n.numerator, 0)' if num['agg'] in ADDITIVE else 'n.numerator'
            sql = (f"SELECT {', '.join([f'd.{k} AS {k}' for k in keys])}, {fill} AS numerator, d.denominator, "
                   f"{fill} / nullif(d.denominator, 0) * {scale} AS value, coalesce(n.source_count, 0) AS source_count, "
                   f"coalesce(n.source_ids, CAST([] AS VARCHAR[])) AS source_ids, count(*) OVER () AS groups "
                   f"FROM ({d_sql}) d LEFT JOIN ({n_sql}) n ON {' AND '.join(on)}")
            return sql, d_part.bind(*span) + n_params
        join = f"LEFT JOIN ({d_sql}) d ON {' AND '.join(on)}" if on else f'CROSS JOIN ({d_sql}) d'
        sql = (f"SELECT {', '.join([f'n.{k} AS {k}' for k in keys] + ['n.numerator', 'd.denominator'])}, "
               f"n.numerator / nullif(d.denominator, 0) * {scale} AS value, n.source_count, n.source_ids, count(*) OVER () AS groups "
               f"FROM ({n_sql}) n {join}")
        return sql, n_params + d_part.bind(*span)

    def _order(self, keys):
        order = self.query.order
        by_keys = ', '.join(f'{k} ASC NULLS LAST' for k in keys)
        if not keys:
            return ''
        if order == 'dimension':
            return f' ORDER BY {by_keys}'
        direction = 'DESC' if order == 'value' else 'ASC'
        return f' ORDER BY value {direction} NULLS LAST, {by_keys}'


# The levers a ranking of stops never leads with (the owner, docs/METRICS.md): planned maintenance is schedule-driven, a power outage
# external (PR #111); a ranking shows them apart from the rows it ranks
SET_APART = ('schedule-driven', 'external')


def set_apart(entity, row_lever, lever):
    """True for a row a ranking of stops sets apart: its lever is schedule-driven or external, and not the measure's own (planned
    maintenance minutes by reason rank planned maintenance)."""
    return entity == 'stop' and row_lever in SET_APART and row_lever != lever


def beside_of(mdl, query):
    """The measures read beside each row of a ranking of one dimension by the measure the model ranks it by (its `rank_by`
    `beside`): the owner's reason_ranking default, each stop reason's stops and minutes per stop beside its downtime minutes (round 3
    of PR #186, item 1). The query carries no field for them, so a question and its address read the same; () for any other query."""
    if len(query.group_by) != 1 or query.order not in ('value', 'value_asc'):
        return ()
    rank_by = mdl.dimensions[query.group_by[0]].get('rank_by') or {}
    return tuple(rank_by.get('beside', ())) if rank_by.get('measure') == query.measure else ()


def apart_slack(mdl, query):
    """How many rows beyond its limit a ranking of stops by one dimension reads: the values of that dimension a ranking sets apart
    (planned maintenance and a power outage among the stop reasons), so its limit counts the rows it ranks and the ones set apart are
    shown beside them (the review of PR #186, item 5: "top 1 reason" names the largest unplanned reason, never only planned
    maintenance). Zero for any other query."""
    if len(query.group_by) != 1 or query.order not in ('value', 'value_asc') or query.share is not None:
        return 0
    entity = mdl.measure_entities(query.measure)[0]
    if entity != 'stop':
        return 0
    dim, lever = query.group_by[0], _lever(mdl, query.measure, {}, query.filters)
    spec = mdl.dimensions[dim]
    values = set(spec.get('value_levers') or {}) | (_external_values(spec['external']) if spec.get('external') else set())
    return sum(1 for value in values if set_apart(entity, mdl.value_lever(dim, value), lever))


def _ranked(rows, limit, entity, lever):
    """The rows of a ranking read `apart_slack` rows beyond its limit: the first `limit` it ranks, with the rows set apart that come
    before the last of them."""
    kept, ranked = [], 0
    for row in rows:
        if ranked == limit:
            break
        kept.append(row)
        ranked += not set_apart(entity, row.get('lever'), lever)
    return kept


def _fills_zeros(mdl, query):
    """Whether a ranking lists the dimension's values with no records as zeros: a fewest-first split by one dimension of a
    sum or a count (a ratio of nothing has no value), with no compare, the dimension neither filtered nor one the measure's
    own filter keeps to (maintenance minutes by stop kind count one kind only: the others are not zeros of it)."""
    if query.order != 'value_asc' or len(query.group_by) != 1 or query.compare or query.share is not None:
        return False
    m, dim = mdl.measures[query.measure], query.group_by[0]
    if m['agg'] not in ('count', 'sum', 'count_distinct') or dim in query.filters or (dim == 'shift' and query.shift is not None):
        return False
    spec = mdl.dimensions[dim]
    return not any(spec['entity'] in (m['entity'], '*') and spec['expr'] == '{' + column + '}' for column in (m.get('filter') or {}))


def compile_query(query, mdl=None, zero_fill=False, bounds=None):
    """The statements a validated query runs (`validate` first: compile trusts its names); `zero_fill` lets a fewest ranking
    list the values with no records (`run` passes it for a dimension whose values the store can list)."""
    mdl = mdl or model()
    return Compiled(query, mdl, zero_fill, bounds)


# ------------------------------------------------------------------ running

def _plain(value):
    """A DuckDB value as JSON carries it: a date as YYYY-MM-DD."""
    if isinstance(value, datetime):
        return value.isoformat(sep=' ')
    if isinstance(value, date):
        return value.isoformat()
    return value


def _against(window, previous):
    """The previous window as the Read-as line names it (shapes.read_as): a 4-4-5 period against the one before it names the
    calendar once ("4-4-5 P2 FY27 (4 weeks) … against P1 FY27 (4 weeks) …"), so the line keeps to the owner's forty words now
    that a period carries its fiscal year (the coordinator's review of PR #197, fix 1). The words are the tool's: `against`."""
    if not previous or not str(window.get('label', '')).startswith('4-4-5 ') or not str(previous.get('label', '')).startswith('4-4-5 '):
        return previous
    return {**previous, 'against': previous['label'][len('4-4-5 '):]}


def _label(mdl, dim, value):
    from .record_store import WEEKDAYS, fiscal_bounds
    if value is None:
        return 'Not recorded'
    spec = mdl.dimensions[dim]
    if spec.get('grain') == 'day':
        return f'{value.isoformat()} ({WEEKDAYS[value.weekday()]})'
    if spec.get('grain') == 'week':
        return f'Week of {value.isoformat()}'
    if spec.get('grain') == 'month':
        return value.strftime('%B %Y')
    if spec.get('grain') == 'fiscal':
        return fiscal_bounds(value)[2] + f' from {value.isoformat()}'
    if str(value) in (spec.get('value_labels') or {}):
        return spec['value_labels'][str(value)]
    if dim == 'shift':
        return f'Shift {value}'
    if dim == 'lane':
        return f'Lane {value}'
    if dim == 'web_width':
        return f'{value:g} in'
    return str(value)


def _band_of(mdl, measure, dims_values, filters):
    """The targets.json band a value of `measure` is read against: the measure's own, or the one its band_by
    dimension's value names (the row's, else the filter's); None without one."""
    m = mdl.measures[measure]
    if m.get('band'):
        return m['band']
    rule = m.get('band_by')
    if rule:
        value = dims_values.get(rule['dimension'], filters.get(rule['dimension']))
        return rule['bands'].get(value) if isinstance(value, str) else None
    return None


def _lever(mdl, measure, dims_values, filters):
    """Who can move a figure (issue #101): a value with a lever of its own in the row's slice or the query's filter
    (planned maintenance is schedule-driven, a power outage external; the owner on PR #111), else the lever of the band
    the value is read against in targets.json (each stop kind's own), else the measure's."""
    for values in (dims_values, filters):
        for dim, value in values.items():
            lever = mdl.value_lever(dim, value)
            if lever:
                return lever
    band = _band_of(mdl, measure, dims_values, filters)
    return targets.BANDS[band]['lever'] if band else mdl.levers[measure]


def _scope_text(mdl, query):
    """The filters as words, one top-level string the answer prints: `at Double backer, stop kind Maintenance`."""
    parts = []
    for dim, value in query.filters.items():
        parts.append(f'{mdl.dimensions[dim]["label"].lower()} {_label(mdl, dim, value)}')
    return ', '.join(parts)


def run(query, store, rates=None, mdl=None):
    """Validate `query` against the model and the store, compile it, execute it, and return the result
    envelope: rows (one per group), the total, the previous window's beside them when asked, the receipt
    (trace: every statement's SQL and parameters; each row's source_ids and source_count), the window and its
    coverage, and for a priced measure the cost model's price fields and its rates."""
    mdl = mdl or model()
    started = time.perf_counter()
    query = validate(query, store, mdl)
    fill = bool(query.group_by) and (mdl.dimensions[query.group_by[0]]['type'] == 'time' or store_values(query.group_by[0], store, mdl) is not None)
    compiled = compile_query(query, mdl, zero_fill=fill, bounds=(store._first, store._last))
    m = compiled.measure
    window = window_of(store, query.window, mdl)
    previous = store._previous(window) if query.compare else None
    trace = {'sql': [], 'parameters': []}
    fetched = {}
    for statement in compiled.statements:
        fetched[statement.name] = _fetch(store, statement.sql, statement.params, MAX_LIMIT + 1 + compiled.extra)
        trace['sql'].append(statement.sql)
        trace['parameters'].append([_plain(p) for p in statement.params])
    rates = cost_model.effective(rates) if m['agg'] == 'priced' and (rates is None or 'values' not in rates) else rates
    basis = {b: (fetched[f'basis {b}'][0]['value'] if fetched.get(f'basis {b}') else None) for b in PRICE_BASIS} if m['agg'] == 'priced' else {}
    total_row = fetched['total'][0] if fetched['total'] and window['coverage'] != 'unavailable' else {}
    # a previous window outside the dataset is unavailable: its figures are null, never the zero its empty sums read
    available = previous is not None and previous['coverage'] != 'unavailable'
    rows, rows_band_withheld = [], False

    def build(r):
        nonlocal rows_band_withheld
        values = {dim: r[f'd{i}'] for i, dim in enumerate(query.group_by)}
        row = {dim: _plain(v) for dim, v in values.items()}
        row['label'] = ' · '.join(_label(mdl, dim, v) for dim, v in values.items())
        reading = _reading(mdl, query, r, rates, basis, values)
        withheld = reading.pop('band_withheld', False)
        rows_band_withheld = rows_band_withheld or withheld
        row.update(reading)
        row['lever'] = _lever(mdl, query.measure, values, query.filters)
        if query.compare:
            row['previous_value'] = _previous(mdl, query, r, rates, basis) if available else None
        row['source_count'] = r['source_count']
        row['source_ids'] = list(r['source_ids'] or [])
        return row

    rows = [build(r) for r in fetched.get('groups', [])]
    groups = fetched['groups'][0]['groups'] if fetched.get('groups') else 0
    ranked_groups = None
    if compiled.extra:
        # N counts the rows the ranking ranks; the rows it sets apart that come before the N-th are shown beside them. When every
        # row was read, how many of them rank is known: a card says "top 9 (the window holds 8 that rank)"
        entity, lever = mdl.measure_entities(query.measure)[0], _lever(mdl, query.measure, {}, query.filters)
        if len(rows) >= groups:
            ranked_groups = sum(not set_apart(entity, row.get('lever'), lever) for row in rows)
        rows = _ranked(rows, query.limit, entity, lever)
    total = _reading(mdl, query, total_row, rates, basis, {}) if total_row else {'value': None}
    _check_adds_up(mdl, query, rows, groups, total)
    share_row = None
    if query.share is not None and fetched.get('share') and total_row:
        dim = query.group_by[0]
        share_row = next((i for i, row in enumerate(rows) if _same(row[dim], query.share) or row[dim] == query.share), None)
        if share_row is None:
            # below the rows listed, or no records at all (a zero row: its share is DuckDB's coalesce to zero)
            rows.append(build(fetched['share'][0]))
            share_row = len(rows) - 1
    beside = beside_of(mdl, query)
    for name in beside:
        # each row's value of a measure read beside the ranking, from a statement of its own over the same records, split the same
        # way (its SQL and parameters on the receipt); a row whose slice it recorded nothing for reads a recorded zero for a count or
        # a sum and no value for a ratio, as the verified examples read it (examples.py)
        sub = validate({**{k: v for k, v in query.to_arguments().items() if k not in ('share', 'each_shift')}, 'measure': name, 'compare': None,
                        'order': 'dimension', 'limit': MAX_LIMIT}, store, mdl)
        statement = next(s for s in compile_query(sub, mdl, bounds=(store._first, store._last)).statements if s.name == 'groups')
        got = _fetch(store, statement.sql, statement.params, MAX_LIMIT + 1)
        if len(got) > MAX_LIMIT:
            raise SemanticError(f'{mdl.measures[name]["label"]} beside the ranking has more rows than one request lists')
        trace['sql'].append(statement.sql)
        trace['parameters'].append([_plain(p) for p in statement.params])
        values = {_plain(r['d0']): r['value'] for r in got}
        empty = 0 if mdl.measures[name]['agg'] in ADDITIVE else None
        for row in rows:
            row[f'beside_{name}'] = values.get(row[query.group_by[0]], empty)
    by_shift = None
    if query.each_shift:
        # each shift beside the total (issue #172, the owner's no-window default): the query's measure over the same records and window,
        # split by shift, from a statement of its own (its SQL and parameters on the receipt), read as the total is read
        sub = validate({**{k: v for k, v in query.to_arguments().items() if k not in ('share', 'each_shift')}, 'group_by': ['shift'],
                        'compare': None, 'order': 'dimension', 'limit': MAX_LIMIT}, store, mdl)
        statement = next(s for s in compile_query(sub, mdl, bounds=(store._first, store._last)).statements if s.name == 'groups')
        got = _fetch(store, statement.sql, statement.params, MAX_LIMIT + 1)
        if got and got[0]['groups'] > len(got):
            raise SemanticError(f'{m["label"]} by shift beside the total has more rows than one request lists')
        trace['sql'].append(statement.sql)
        trace['parameters'].append([_plain(p) for p in statement.params])
        by_shift = []
        for r in got:
            reading = _reading(mdl, sub, r, rates, basis, {'shift': r['d0']})
            reading.pop('band_withheld', None)
            by_shift.append({'shift': _plain(r['d0']), 'label': _label(mdl, 'shift', r['d0']), 'value': reading.get('value'),
                             'source_count': r['source_count']})
    data = {'tool': TOOL, 'measure': query.measure, 'label': m['label'], 'unit': m['unit'], 'agg': m['agg'],
            'definition': m['description'], 'entity': mdl.measure_entities(query.measure)[0], 'group_by': list(query.group_by),
            'lever': _lever(mdl, query.measure, {}, query.filters),
            'filters': [{'dimension': d, 'label': mdl.dimensions[d]['label'], 'value': _plain(v), 'text': _label(mdl, d, v)}
                        for d, v in query.filters.items()],
            'filter_text': _scope_text(mdl, query) or None, 'query': query.to_arguments(),
            'window': window, 'previous_window': _against(window, previous), 'shift': query.shift,
            'dataset_version': store.content_hash, 'coverage': window['coverage'] if not previous else
            ('complete' if window['coverage'] == previous['coverage'] == 'complete' else 'unavailable' if window['coverage'] == 'unavailable' else 'partial'),
            'excluded_records': [], 'rows': rows, 'groups': groups, 'rows_shown': len(rows),
            **({'ranked_groups': ranked_groups} if ranked_groups is not None else {}),   # the rows of the window a ranking ranks
            'limit': query.limit}   # the rows asked (a card's "top 5" is this figure, issue #185)
    if query.share is not None:
        data['share_row'] = share_row   # the index of the asked value's row (the last when the limit or no records left it out)
    if beside:
        data['beside'] = list(beside)   # each row's `beside_<measure>` (the owner's reason_ranking: stops and minutes per stop)
    if by_shift is not None:
        data['by_shift'] = by_shift   # each shift's value beside the total, in shift order (issue #172)
        if m['agg'] == 'sum' and m['unit'] != '$' and not m['unit'].startswith('%') and isinstance(total.get('value'), float) \
                and by_shift and all(isinstance(r['value'], float) for r in by_shift):
            # each shift's figure as the card prints it, rounded so the shifts printed add up to the total printed (the money ledger's
            # largest-remainder split, in the figure's last place; the coordinator's round 1 on PR #192, item 4): the tool's own row
            # carries it, so the card states no number the tool did not return. A count's shifts add up as they are, and a ratio's are
            # each shift's own ratio, which no total is the sum of.
            from .shapes import figures_that_add
            for row, shown in zip(by_shift, figures_that_add([r['value'] for r in by_shift], total['value'], m['unit'])):
                row['shown'] = shown
        elif m['agg'] == 'count':
            for row in by_shift:
                row['shown'] = row['value']
    for key in ('value', 'numerator', 'denominator', 'quantity'):
        if key in total:
            data[key] = total[key]
    data['source_count'] = total_row.get('source_count', 0) if total_row else 0
    if m['agg'] == 'priced':
        data['quantity_unit'] = mdl.measures[m['quantity']]['unit']
        data['totals'] = [{'label': 'Total', **{k: v for k, v in total.items() if k != 'value'}, 'value': total.get('value')}]
    for key in ('band', 'band_text', 'denominator_text', 'band_withheld'):
        if key in total:
            data[key] = total[key]
    # what cuts the numerator only (issue #117, the coordinator's re-review of PR #148): the total's filters, and each row's
    # own dimensions beyond them; the answer says the figure is the slice's part of the whole, read against all of it
    data['cut'] = total.get('cut', _cut(mdl, query, {}))
    by_rows = _cut(mdl, query, {d: None for d in query.group_by})
    data['rows_cut'] = [d for d in by_rows if d not in data['cut']]
    # a dimension of the counted records themselves (a stop's kind or reason, a reject's family) has no quantity of its own to
    # be read against, so its figure is its rate; one that comes with another entity's records (a setup's grade, an order
    # lane's customer) has its own clock or yield, and the figure is not that rate (the review of PR #148)
    own = mdl.measures[m['numerator']]['entity'] if m['agg'] == 'ratio' else None
    data['cut_by'] = ([{'dimension': f['dimension'], 'text': f'{f["label"].lower()} {f["text"]}', 'own_rate': mdl.dimensions[f['dimension']]['entity'] != own}
                       for f in data['filters'] if f['dimension'] in data['cut']] +
                      [{'dimension': d, 'text': f'each {mdl.dimensions[d]["label"].lower()}', 'own_rate': mdl.dimensions[d]['entity'] != own}
                       for d in data['rows_cut']])
    data['rows_band_withheld'] = rows_band_withheld
    if rows and rows[0].get('denominator_text'):
        data['rows_unit'] = f'% of {rows[0]["denominator_text"]}' if m['unit'].startswith('%') else m['unit']
    if m['agg'] == 'ratio':
        data['numerator_label'] = mdl.measures[m['numerator']]['label']
        data['denominator_label'] = mdl.measures[m['denominator']]['label']
    if query.compare:
        data['previous_value'] = _previous(mdl, query, total_row, rates, basis) if available and total_row else None
        # the change is DuckDB's (cur.value - prev.value), stated only when both windows are complete, as the tools do (a
        # partial window against a whole one is not like for like); a priced measure states both windows' dollars and no change
        comparable = window['coverage'] == 'complete' and previous['coverage'] == 'complete'
        data['comparison'] = 'complete' if comparable else 'withheld: a window is incomplete or unavailable'
        data['delta'] = total_row.get('delta') if comparable and total_row and m['agg'] != 'priced' else None
    data['source_rows'] = {'records': data['source_count'], 'groups': groups}
    trace['sql'] = ';\n'.join(trace['sql'])
    trace['elapsed_ms'] = (time.perf_counter() - started) * 1000
    data['trace'] = trace
    if m['agg'] == 'priced':
        cost_model._envelope(data, rates)
    return data


def _check_adds_up(mdl, query, rows, groups, total):
    """Every row of an additive quantity is listed (no LIMIT cut it): the rows' sum is the total's, which DuckDB computes in
    a statement of its own. A join that lost its matches would read as a column of zeros beside a whole total (the review of
    PR #148, under CPU contention; analysis.DUCKDB_CONFIG keeps that optimizer off), so a mismatch is refused, never shown."""
    m = mdl.measures[query.measure]
    key, part = {'ratio': ('numerator', m.get('numerator')), 'priced': ('quantity', m.get('quantity'))}.get(m['agg'], ('value', query.measure))
    if not rows or groups != len(rows) or mdl.measures[part]['agg'] not in ADDITIVE or total.get(key) is None:
        return
    listed = sum(r.get(key) or 0 for r in rows)
    if abs(listed - total[key]) > abs(total[key]) * 1e-9 + 1e-6:
        raise SemanticError('The rows of this request do not add up to its total, so the result is refused rather than shown')


def _reading(mdl, query, r, rates, basis, dims_values):
    """One row's value fields: the value, and for a ratio its numerator and denominator, for a priced measure its
    quantity and the cost model's price fields, for an additive measure its share, and its band when it has one."""
    m = mdl.measures[query.measure]
    out = {}
    if m['agg'] == 'priced':
        quantity = r.get('value')
        price = cost_model.price(m['price_kind'], quantity, rates, basis.get('gross_sqft'), basis.get('scheduled_minutes'))
        out.update(quantity=quantity, value=price['usd'], **{k: v for k, v in price.items() if k != 'usd'}, usd=price['usd'])
    elif m['agg'] == 'ratio':
        out.update(value=r.get('value'), numerator=r.get('numerator'), denominator=r.get('denominator'))
    else:
        out['value'] = r.get('value')
    if 'share_pct' in r and m['agg'] != 'priced':
        out['share_pct'] = r['share_pct']
    band = _band_of(mdl, query.measure, dims_values, query.filters)
    cut = _cut(mdl, query, dims_values)
    if cut:
        # the owner's band is for the measure's own ratio: a reading whose row or filter cuts the numerator and never the
        # denominator (a reject family or a customer against all the yield, a grade's minutes against all the scheduled
        # minutes) is the slice's part of that ratio, not the slice's own rate. It carries no band (the waste breakdown's
        # family rows carry none either) and says what it is read against (the coordinator's re-review of PR #148: a filter
        # cuts as a split does). band_by's own dimension (each stop kind against the scheduled minutes) is that ratio, and
        # keeps its band unless something else cuts it.
        out.update(cut=cut, denominator_text=_denominator_text(mdl, query, dims_values), band_withheld=bool(band))
        band = None
    if band:
        targets.mark(out, band, out['value'])
    return out


def _cut(mdl, query, dims_values):
    """The dimensions of a reading (the query's filters, then its row's) that cut a ratio's numerator and never its
    denominator: the denominator's records carry no such dimension (a grade on downtime %: the stops carry it, the
    shifts' scheduled minutes do not), so it stays the whole. band_by's own dimension is left out: the stop kind against
    all the scheduled minutes is the ratio its band reads."""
    m = mdl.measures[query.measure]
    if m['agg'] != 'ratio':
        return []
    denominator = mdl.measures[m['denominator']]['entity']
    own = (m.get('band_by') or {}).get('dimension')
    return [d for d in dict.fromkeys([*query.filters, *dims_values]) if d != own and mdl.reach(denominator, d) is None]


def _noun(mdl, dim):
    """A dimension's label as a noun: `board grade`, `production week`, `shift` (`period` for the 4-4-5 period, whose label
    holds digits an answer would read as figures)."""
    word = re.sub(r'\s*\(.*\)$', '', mdl.dimensions[dim]['label']).lower()
    return dim if re.search(r'\d', word) else word


def _denominator_text(mdl, query, dims_values):
    """What a cut reading's denominator is: `all the window's scheduled minutes`, or the slice of the window it does carry
    (`all the shift's scheduled minutes in the window` under one shift or by shift, `all the board grade's yield in the
    window` for a grade's reject family, `all the production week's ... in the window` for a week the window cuts short)."""
    m = mdl.measures[query.measure]
    denominator = mdl.measures[m['denominator']]['entity']
    slices = [d for d in dict.fromkeys([*dims_values, *query.filters]) if mdl.reach(denominator, d) is not None]
    if query.shift is not None and 'shift' not in slices:
        slices.append('shift')
    nouns = list(dict.fromkeys(_noun(mdl, d) for d in slices))
    quantity = m['unit'].split(' of ', 1)[1] if ' of ' in m['unit'] else mdl.measures[m['denominator']]['label'].lower()
    # a row of a time split is the window's part of its week or month (the window cuts the first and last short)
    return f"all the {' and '.join(nouns)}'s {quantity} in the window" if nouns else f"all the window's {quantity}"


def _previous(mdl, query, r, rates, basis):
    """The previous window's value beside a row: DuckDB's, or for a priced measure its quantity priced by the cost model."""
    value = r.get('previous_value')
    if value is None or mdl.measures[query.measure]['agg'] != 'priced':
        return value
    m = mdl.measures[query.measure]
    return cost_model.price(m['price_kind'], value, rates, basis.get('gross_sqft'), basis.get('scheduled_minutes'))['usd']


def execute(store, arguments, rates=None):
    """The tool's entry point (agent._execute): a plan's arguments in, the result envelope out."""
    if store is None:
        raise ValueError('The semantic model reads the record store; this dataset is a single-day fixture')
    return run(SemanticQuery.from_arguments(arguments), store, rates)


# ------------------------------------------------------------------ the docs page

def _band_words(band_id):
    spec = targets.BANDS[band_id]
    parts = [f'{name} {spec[key]:g}%' for name, key in (('home run', 'home_run'), ('target', 'target'), ('flag', 'flag')) if spec[key] is not None]
    return ' / '.join(parts) + f' {spec["unit"].replace("% ", "")}'


def _cell(text):
    return str(text).replace('|', '\\|').replace('\n', ' ')


def _defaults_markdown(spec, measures):
    """The defaults block, the grade baseline, what the records do not hold, and the verified examples (issue #187)."""
    out = []
    defaults = spec.get('defaults')
    if defaults:
        out += ['', '## Defaults', '', defaults['about'], '',
                '| Default | Rule | Applies | Ruled by | Ruled on | Source |', '| --- | --- | --- | --- | --- | --- |']
        for rule in defaults['rules']:
            applies = '; '.join(f'{k}: {", ".join(v) if isinstance(v, list) else v}' for k, v in (rule.get('applies') or {}).items())
            rule_text = rule['rule'] + (f' {rule["scope"]}' if rule.get('scope') else '')
            out.append(f'| `{rule["id"]}` | {_cell(rule_text)} | {_cell(applies) or "the rule in words"} | {rule["ruled_by"]} | {rule["ruled_on"]} | '
                       f'{_cell(rule.get("source", ""))} |')
        out += ['', '### Relative windows', '',
                'The windows a question or an example names by their distance from the page\'s day. The year to date and the period to '
                'date end on the page\'s day; neither is compared with the window before it, and each is split by day only.', '',
                '| Name | Label | Window | Definition |', '| --- | --- | --- | --- |']
        for w in defaults['relative_windows']:
            step = 'holding the page day' if w['step'] == 0 else f'{-w["step"]} before the one holding the page day'
            reads = f'`{w["period"]}`, {step}' + (f'; read as `{w["interim"]}` until the model reads `{w["period"]}`' if w.get('interim') else '')
            out.append(f'| `{w["name"]}` | {_cell(w["label"])} | {_cell(reads)} | {_cell(w["description"])} |')
    if spec.get('baseline'):
        out += ['', '## The grade baseline', '', spec['baseline']['about'], '',
                'The measures that read it: ' + ', '.join(f'`{m["name"]}`' for m in spec['measures'] if '{' + BASELINE_COLUMN + '}' in (m.get('expr') or ''))
                + '; and the ratios over them (' + ', '.join(f'`{m["name"]}`' for m in spec['measures'] if m['agg'] == 'ratio' and
                                                             '{' + BASELINE_COLUMN + '}' in (measures[m['numerator']].get('expr') or '')) + ').']
    absent = (spec.get('absent') or {}).get('concepts', [])
    if absent:
        out += ['', '## What the records do not hold', '', spec['absent']['about'], '',
                '| Concept | Said as | Needs | Refusal |', '| --- | --- | --- | --- |']
        for c in absent:
            out.append(f'| `{c["name"]}` | {_cell(", ".join(c["words"]))} | {_cell(c["needs"])} | {_cell(c["refusal"])} |')
    from . import examples
    mdl = Model(spec)
    try:
        listed = examples.load(mdl=mdl)   # an example the model cannot hold fails the docs build, as it fails the tests
    except FileNotFoundError:
        listed = None
    if listed is not None:
        out += ['', '## Verified examples', '', examples.about(), '',
                'The reading is the plan in words; its window is the relative window it names, read on the page\'s day. Each example\'s '
                'rows are checked against hand-written SQL (`tests/test_examples.py`), and its wordings are scored on `/evals`.', '',
                '| Lever | Question | Definition | The reading | Alternates | Status |', '| --- | --- | --- | --- | --- | --- |']
        for e in listed:
            alternates = ', '.join(mdl.defaults['windows'][w]['label'].lower() for w in e.get('alternates', [])) or 'none'
            note = f' {e["notes"]}' if e.get('notes') else ''
            out.append(f'| {e["lever"]} | {_cell(e["question"])} (`{e["id"]}`) | {_cell(e["definition"])} | {_cell(examples.describe_example(e, mdl) + "." + note)} | '
                       f'{_cell(alternates)} | {e["reviewed_by"]} |')
    return out


def model_markdown(text=None):
    """`/docs/semantic-model`, rendered from the model file's text (docsite builds it at image build): every
    measure with its definition, unit, aggregation and band; every dimension; the synonyms; the entities, joins
    and the physical mapping."""
    spec = json.loads(text) if isinstance(text, str) else (text or json.loads(MODEL_PATH.read_text()))
    measures = {m['name']: m for m in spec['measures']}
    levers = Model(spec).levers
    dims = spec['dimensions']
    out = ['# The semantic model', '',
           'Generated from `src/investigator/semantic_model.json` when the docs are built: '
           'edit the file, not this page.', '',
           spec['about'], '', spec['standard'], '',
           '## Asking the model', '',
           'A request names one measure, up to two dimensions to split it by, filters on dimensions, a window and a shift. '
           '`semantic.validate` refuses an unknown measure, dimension or filter value with the nearest valid choices; '
           '`semantic.compile_query` writes parameterized DuckDB SQL over the tables and columns the physical block names, '
           'with a LIMIT on every statement; `semantic.run` executes it under the store\'s two-second interrupt and returns '
           'rows plus a receipt: the SQL with its parameters, and the ids of the records behind each row. '
           '[How a question becomes SQL](../../docs/SQL.md) follows one request through these steps, with the statements the '
           'compiler writes for it, and shows how they are tested.', '',
           'The address of a request ([the URL grammar](../../docs/URLS.md)):', '',
           '    /corr/1/<grain>/<day>[/shift/<n>]?measure=semantic&m=<measure>&by=<dimension>[,<dimension>]&<dimension>=<value>',
           '',
           'for example `/corr/1/week/2026-09-14?measure=semantic&m=downtime_minutes&by=grade&kind=maintenance`: unplanned '
           'maintenance minutes by board grade over that week. A synonym is read as the name it stands for, and the address '
           'redirects to the model\'s own names.', '',
           '## Measures', '',
           'A ratio is a ratio of sums over the window, never an average of ratios. A priced measure is its quantity priced once '
           'by the cost model at the assumed rates ([cost model](../../docs/COST_MODEL.md)); the records hold no costs.', '',
           '| Measure | Definition | Unit | Aggregation | Band (targets.json) | Lever | Tool today |',
           '| --- | --- | --- | --- | --- | --- | --- |']
    for m in spec['measures']:
        if m['agg'] == 'ratio':
            agg = f'ratio: `{m["numerator"]}` / `{m["denominator"]}`' + (f' x {m["scale"]}' if m.get('scale', 1) != 1 else '')
        elif m['agg'] == 'priced':
            agg = f'priced: `{m["quantity"]}` as {m["price_kind"]}'
        else:
            agg = f'count of {m["entity"]} rows' if m['agg'] == 'count' else f'{m["agg"].replace("_", " ")} of `{m["expr"]}` over {m["entity"]} rows'
            conditions = [f'{k} is {" or ".join(v) if isinstance(v, list) else v}' for k, v in m.get('filter', {}).items()]
            if m.get('above_band'):
                rule = m['above_band']
                conditions.append(f'`{rule["expr"]}` over the {rule["band"]} {rule["line"]} ({targets.BANDS[rule["band"]][rule["line"]]:g}%)')
            agg += ''.join(f' where {c}' for c in conditions[:1]) + ''.join(f' and {c}' for c in conditions[1:])
            if m.get('each'):
                agg += f', summed for each {" and ".join(f"`{k}`" for k in m["each"]["of"])} and each held at {m["each"]["at_least"]:g} or more'
        band = _band_words(m['band']) if m.get('band') else ''
        if m.get('band_by'):
            band = '; '.join(f'{value}: {_band_words(b)}' for value, b in m['band_by']['bands'].items())
        lever = levers[m['name']] + (' (its band\'s, targets.json)' if _bands(m) else '')
        out.append(f'| **{m["label"]}** `{m["name"]}` | {_cell(m["description"])} | {_cell(m["unit"])} | {_cell(agg)} | {_cell(band) or "none"} | '
                   f'{_cell(lever)} | {_cell(m.get("tool", ""))} |')
    out += ['', '## Dimensions', '',
            'A dimension slices a measure when the measure\'s rows carry it, directly or through one many-to-one join '
            '(a stop belongs to one setup, so stops split by grade; a setup carries several order lanes, so setup feet never '
            'split by order). Time dimensions come from the window\'s grain, never a filter.', '',
            '| Dimension | Label | Recorded on | Definition |', '| --- | --- | --- | --- |']
    for d in dims:
        entity = 'every record' if d['entity'] == '*' else d['entity']
        out.append(f'| `{d["name"]}` | {_cell(d["label"])} | {entity} | {_cell(d["description"])} |')
    out += ['', '## Default rankings', '',
            'A ranking of a dimension that names no measure ranks it by the measure the model gives it (issue #185), and a ranking of '
            'the dimension as a set ("top reasons") with no number asked lists its default top N. A measure named keeps it ("top 5 '
            'reasons by stops"), and the dimension\'s own words never name one ("top stop reasons" rank by the default too, PR #186); '
            'the ranking words beside are read as the ranking. N counts the rows a ranking ranks: a ranking of stops shows planned '
            'maintenance and a power outage apart beside them (`apart_slack`).', '',
            '| Dimension | Ranked by | Top N when unsaid | Beside each row | Ranking words | Why |', '| --- | --- | --- | --- | --- | --- |']
    for d in dims:
        rank_by = d.get('rank_by')
        if rank_by:
            # each row's share and the measures read beside it (`beside_of`: the defaults block's reason_ranking, round 3 of PR #186)
            beside = (['its share of the total'] if rank_by.get('share') else []) + [f'`{b}`' for b in rank_by.get('beside', [])]
            out.append(f'| `{d["name"]}` | `{rank_by["measure"]}` ({_cell(measures[rank_by["measure"]]["label"].lower())} in '
                       f'{_cell(measures[rank_by["measure"]]["unit"])}) | {rank_by["top"]} | {_cell(", ".join(beside))} | '
                       f'{_cell(", ".join(rank_by.get("words", [])))} | {_cell(rank_by.get("description", ""))} |')
    windows = spec['windows']
    out += ['', '## Windows', '', windows['about'], '',
            'A window is `{"period": <name>, "anchor": "YYYY-MM-DD"}`; the address names it with the path\'s grain or `window=` '
            '([the URL grammar](../../docs/URLS.md)).', '',
            'The words of the period tools\' four windows are the router\'s (`agent.WINDOW_WORDS`, "last week" and "yesterday" moving '
            'the scope); the year to date\'s are read from this file. A window word the model does not read is refused, never answered '
            'as another window ([Asking questions](../../docs/ASKING.md#questions-the-semantic-model-reads)).', '',
            '| Window | Label | Definition | Said as |', '| --- | --- | --- | --- |']
    for w in windows['periods']:
        words = ', '.join(w.get('words') or w.get('examples', []))
        out.append(f'| `{w["name"]}` | {_cell(w["label"])} | {_cell(w["description"])} | {_cell(words)} |')
    if windows.get('shorthand'):
        out += ['', '### Said short', '', windows['shorthand']['about'], '', '| Said | Read as |', '| --- | --- |']
        out += [f'| {_cell(said)} | {_cell(reads)} |' for said, reads in windows['shorthand']['words'].items()]
        out += [f'| {_cell(said)} (after a word that leads a window, or before a year; never beside a day\'s number) | {_cell(reads)} |'
                for said, reads in windows['shorthand'].get('months', {}).items()]
        out += [f'| {_cell(said)} (after this, last or next) | {_cell(reads)} |' for said, reads in windows['shorthand'].get('relative', {}).items()]
    if windows.get('future'):
        out += ['', '### After the selected day', '', windows['future']['about'], '',
                'Refused: ' + _cell(', '.join(f'"{w}"' for w in windows['future']['words'])) + '.']
    out += _defaults_markdown(spec, measures)
    out += ['', '## Synonyms', '',
            'The plant\'s own words for a measure, a dimension or a dimension\'s value. The offline router reads a question with '
            'these (issue #144, `semantic_parse.py`): a question in the model\'s words, or in these, answers with the measure, '
            'split and filters it names; a word it cannot place is refused, never dropped. A new kind of question is an entry '
            'here plus a golden case, never a new router rule.', '',
            '| Word | Means |', '| --- | --- |']
    for m in spec['measures']:
        if m.get('synonyms'):
            out.append(f'| {_cell(", ".join(m["synonyms"]))} | measure `{m["name"]}` |')
    for d in dims:
        if d.get('synonyms'):
            out.append(f'| {_cell(", ".join(d["synonyms"]))} | dimension `{d["name"]}` |')
        for value, words in (d.get('value_synonyms') or {}).items():
            out.append(f'| {_cell(", ".join(words))} | {d["name"]} {_cell(value)} |')
    from . import semantic_parse   # the parser's closed tables (issue #144); imported here, after this module has loaded
    out += ['', '## Ranking and statistic words', '',
            'The one table of words the parser reads that are not the model\'s: they rank, split, compare or ask a share, '
            'and the statistics the model does not define are refused with questions that answer.', '',
            '| Words | Read as |', '| --- | --- |',
            f'| {_cell(", ".join(w for w, r in semantic_parse.RANK.items() if r == "most"))} | ranked, largest first (`rank=most`) |',
            f'| {_cell(", ".join(w for w, r in semantic_parse.RANK.items() if r == "least"))} | ranked, smallest first (`rank=least`) |',
            f'| {_cell(", ".join(semantic_parse.SPEED_RANK))} | a speed ranked (speed without stops) |',
            f'| {_cell(", ".join(semantic_parse.FREQUENCY))} | the count of the records ("most common reason": stops) |',
            '| which, what (before a dimension), where (a place) | split by that dimension |',
            f'| {_cell(", ".join(semantic_parse.GROUP))} (before a dimension), daily, weekly, monthly | split by that dimension |',
            '| top N, bottom N | ranked, the first N rows (`top=N`; Read as says "top N") |',
            f'| {_cell(", ".join(semantic_parse.COMPARE))} | two values of one dimension, or a plural dimension: split by it; the window before: `compare=prev` |',
            '| percent of, share of, proportion of, fraction of, portion of, how much of | the share of a value in the total (`share=`; the '
            'value after the verb, "were at the stacker", while one beside the measure narrows the whole), or each row\'s share (`share=each`) |',
            '| per (before a measure) | the ratio the model defines (lineal per setup, minutes per stop, volume per production day), or refused; '
            'per day of a count of setups or feet, and per order, paper run or customer, are refused: no ratio the records keep |',
            f'| {_cell(", ".join(semantic_parse.STATISTIC))} | refused (the model keeps sums, counts and ratios of sums), unless part of a model word: '
            '"average stop" is minutes per stop, "average speed" speed with stops |',
            f'| {_cell(", ".join(semantic_parse.EVALUATIVE))} | refused: the model holds no direction of better |']
    out += ['', '## Levers of a slice', '',
            'A measure has its lever (the Lever column above): a measure with a band reads it from that band in targets.json '
            'and types no copy, and a measure over the same quantity (the band\'s square feet, minutes or dollars) has the same '
            'lever, which the model checks when it loads. A slice or a filter on one of these values takes the value\'s own lever '
            'instead (the owner\'s rulings on PR #111); a value read against a band of its own (a stop kind) takes that band\'s.', '',
            '| Dimension | Value | Lever | From |', '| --- | --- | --- | --- |']
    banded = [e for e in spec['entities'] if e.get('band')]
    for d in dims:
        if d.get('external'):
            for value in sorted(_external_values(d['external'])):
                out.append(f'| `{d["name"]}` | {_cell(value)} | {targets.EXTERNAL["lever"]} | targets.json, external |')
        for value, lever in (d.get('value_levers') or {}).items():
            out.append(f'| `{d["name"]}` | {_cell(value)} | {lever} | the model file |')
    for e in banded:
        out += ['', f'Every measure over the {e["label"].lower()}s (`{e["name"]}`) measures what the {e["band"]} band reads, so it has '
                f'that band\'s lever, {targets.BANDS[e["band"]]["lever"]}.']
    out += ['', '## Entities and joins', '', '| Entity | Label | Key | Definition |', '| --- | --- | --- | --- |']
    for e in spec['entities']:
        out.append(f'| `{e["name"]}` | {_cell(e["label"])} | {_cell(e["key"])} | {_cell(e["description"])} |')
    out += ['', '| From | To | On | Relationship |', '| --- | --- | --- | --- |']
    for j in spec['joins']:
        out.append(f'| {j["from"]} | {j["to"]} | {", ".join(f"{a} = {b}" for a, b in j["on"])} | {j["relationship"].replace("_", " ")} |')
    physical = spec['physical']
    out += ['', '## The physical mapping', '', physical['about'], '', f'Record contract: `{physical["contract"]}`.', '',
            '| Entity | Table | Logical column | Store column |', '| --- | --- | --- | --- |']
    for name, entity in physical['entities'].items():
        if entity.get('where'):
            out.append(f'| {name} | `{entity["table"]}` | (rows kept) | `{_cell(entity["where"])}` |')
        for logical, column in entity['columns'].items():
            # a null is a column the record does not carry: a roll belongs to its paper run's day, which several shifts ran
            out.append(f'| {name} | `{entity["table"]}` | `{logical}` | ' + (f'`{_cell(column)}`' if column is not None else 'not on this record') + ' |')
    return '\n'.join(out) + '\n'
