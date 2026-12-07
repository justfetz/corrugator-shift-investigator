"""The URL grammar: every offline page state is one canonical URL (issue #20, the Datasette model).

    /corr/<machine>/<grain>/<date>[/shift/<n>]?measure=<what>&...

The path is the *where*, exactly the controls: the machine, the Period control as a grain (day,
week, month, period = the 4-4-5 accounting period), the production day, and the shift (omitted for
all three shifts). The query is the *what*: `measure` names the plan the offline router would run,
and the few modifiers the router knows (`by`, `kind`, `unit`, `metric`, `weeks`, `window`,
`compare`, `shifts`, `rank`, `want`). A typed question is a shortcut: `parse_request` turns it into
a request and `canonical_url` turns the request into the one URL for it; `resolve_url` is the
inverse, and the same request reaches the same agent, so the URL answers exactly what the question
would have, in the same controls.

`docs/URLS.md` is the public description of the grammar; keep the two in step.
"""
from datetime import date
import re
from urllib.parse import parse_qsl, quote, urlencode, urlsplit

from .agent import Context, PERIOD_WORDS, QUANTITY_METRICS, TREND_METRICS, asked_for, period_plan, quantity_request, slug, unslug
from .cost_model import format_rates, parse_rates
from . import semantic

# URL grain <-> the Period control (web and /api/ask) <-> the period tools' name for it.
GRAIN_TO_CONTROL = {'day': 'day', 'week': 'week', 'month': 'month', 'period': 'accounting'}
GRAIN_TO_TOOL = {'day': 'day', 'week': 'week', 'month': 'month', 'period': 'fiscal'}
TOOL_TO_GRAIN = {v: k for k, v in GRAIN_TO_TOOL.items()}
# the window periods an address carries: the Period control's grains, a named month, the year to date and the period to date
ADDRESSED_PERIODS = frozenset((*TOOL_TO_GRAIN, semantic.YTD, *semantic.TO_DATE))
CONTROL_TO_GRAIN = {v: k for k, v in GRAIN_TO_CONTROL.items()}
# The day-shaped intents of the offline router and their measure names. Under the day grain they
# run the daily tools; under a ranged grain they take their period form (agent.period_plan).
INTENT_MEASURES = {'summary': 'summary', 'overview': 'overview', 'downtime': 'downtime', 'speed': 'fpm',
                   'quality': 'quality', 'compare': 'compare', 'matrix': 'setups', 'orders': 'orders',
                   'notes': 'notes', 'ranking': 'rank', 'dollars': 'dollars'}
MEASURE_INTENTS = {v: k for k, v in INTENT_MEASURES.items()}
# One record-store tool each; `kpis` becomes compare_periods when `compare=` names a window.
STORE_MEASURES = {'kpis': 'get_period_kpis', 'pareto': 'get_downtime_pareto', 'waste': 'get_waste_breakdown',
                  'stops': 'get_stops_profile', 'grade': 'get_grade_totals', 'overrun': 'get_overrun',
                  'opportunity': 'get_speed_opportunity', 'trend': 'get_trend', 'rollstock': 'get_rollstock',
                  'money': 'get_opportunities', 'speedvar': 'get_speed_variance', 'review': 'get_downtime_review'}
TOOL_MEASURES = {v: k for k, v in STORE_MEASURES.items()}
# Plans the period form of a day-shaped intent runs that are more than one store tool (agent.period_plan),
# by their tools in order. Under a ranged grain `downtime` is the Pareto alone, `quality` the waste breakdown
# alone and `compare` the KPI tiles per shift, so those three resolve as aliases of pareto, waste and kpis.
PERIOD_SHAPES = {('get_period_kpis', 'get_downtime_pareto', 'get_waste_breakdown'): 'overview',
                 ('get_period_kpis', 'get_grade_totals'): 'fpm'}
UNCHARTED = ('setups', 'orders', 'notes', 'rank')   # day plans that draw nothing: `want=chart` changes their status
GROUPS = ('reason', 'place', 'kind')
RANK_METRICS = ('speed', 'downtime', 'quality')
# measure=semantic (issue #117): `m=` names the semantic model's measure and each of its dimensions is a filter field
# (`place=Double backer`), in the model's order; `by=` takes one dimension or two (`by=grade,shift`).
# measure=quantity (issue #113) shares `reason=`, `place=` and `grade=` with them and adds `waste=`; its URLs carry one of them,
# after `metric=`, so `unit` and `metric` sort before the dimension filters (a semantic address carries neither).
SEMANTIC_FILTERS = tuple(d for d in semantic.model().dimensions if semantic.model().dimensions[d]['type'] != 'time' and d != 'shift')
# A question the semantic model's parser ranked or read as a share (issue #144) keeps it in its address: `rank=most|least` (the
# card names the first row: "Shift 3 had the most setups this week"), `top=N` (the first N rows), `share=<value>` (the card opens
# with that value's share of the total, by=<its dimension>; the query's `share` field, so its row is read whatever the limit) and
# `share=each` (every row's share: the card opens with the largest); `vs=<value>,<value>` two values of the split compared (the card
# opens with both, the review of PR #155: "32-C and 26-C", "shift 1 versus shift 2").
SEMANTIC_ORDERS = {'most': 'value', 'least': 'value_asc'}
QUERY_FIELDS = ('measure', 'by', 'kind', 'unit', 'metric', 'weeks', 'window', 'compare', 'against', 'shifts', 'rank', 'lens', 'want',
                'rates', 'corrupt', 'after', 'format', 'm', 'top', 'share', 'vs', *(f for f in SEMANTIC_FILTERS if f != 'kind'), 'waste',
                'each', 'default')
PARAM_ORDER = ('measure', 'm', 'window', 'by', 'rank', 'top', 'share', 'vs', 'kind', 'unit', 'metric', *(f for f in SEMANTIC_FILTERS if f != 'kind'),
               'waste', 'weeks', 'compare', 'against', 'shifts', 'each', 'default', 'lens', 'want', 'rates', 'corrupt', 'after')
AGAINST = ('baseline', 'previous', 'shift')   # measure=speedvar: what the speed gap is measured from; baseline is the default
AGAINST_ALIASES = {'target': 'baseline'}   # before the owner's speed baseline (issue #101) the default was each grade's target
LENSES = ('supervisor', 'ownership')   # get_opportunities' owner lenses (issue #101); `all` is the default and is omitted
MAX_AFTER = 8          # prior views carried as follow-up context; the agent keeps its own max_turns
MAX_URL = 2000
PATH = re.compile(r'^/corr/(?P<machine>[A-Za-z0-9_.-]{1,32})/(?P<grain>day|week|month|period)/'
                  r'(?P<date>\d{4}-\d{2}-\d{2})(?:/shift/(?P<shift>[123]))?(?P<json>\.json)?$')
MEASURE_HELP = ('measure is one of ' + ', '.join([*INTENT_MEASURES.values(), *STORE_MEASURES, 'quantity', 'semantic', 'report']) +
                '; see docs/URLS.md')
# Hand-typed spellings of a canonical state (issue #70; the "you may type · it becomes" table of docs/URLS.md).
# `resolve_url` rewrites them before it builds the request; the server redirects them to the canonical address.
WASTE_BY = {'grade': 'grade', 'setup': 'setups'}          # waste by grade is the grade totals, by setup the setup matrix
PREVIOUS_BESIDE = ('pareto', 'waste', 'grade', 'rollstock')   # store answers that carry the previous window already
PERIOD_FORMS = {'downtime': 'pareto', 'quality': 'waste', 'compare': 'kpis'}   # the store form each takes against a previous window
# Store measures that run once per listed shift (`shifts=1,3`): kpis under every grain, and under a ranged grain the
# Pareto and the waste breakdown too, since there `downtime` and `quality` split over named shifts are those (issue #90).
SPLIT_MEASURES = (*PERIOD_FORMS.values(), 'review')   # downtime by reason over a window is the review (issue #101), split the same way
KPI_LED = ('overview', 'summary', 'fpm')                  # day measures whose answer leads with the KPI tiles


def machine_slug(machine_id):
    """`CORR-1` is `/corr/1/`; any other id is used as it is, lower-cased."""
    return re.sub(r'^corr-', '', str(machine_id).lower())


def _month_of(anchor):
    return anchor[:7]


# ------------------------------------------------------------------ request -> URL

def canonical_url(request, context, corrupt=False, machine_id='CORR-1', after=()):
    """The one URL for a parsed offline request in its context (the page URL, no `.json`)."""
    plan = request.get('plan')
    params = []
    day = context.production_day
    control = getattr(context, 'period', 'day')
    grain = TOOL_TO_GRAIN[control]
    scope_day = context.scope == 'day'
    if not plan:
        measure = INTENT_MEASURES[request['intent']]
        if measure in ('overview', 'downtime', 'compare'):
            if request.get('group_by', 'reason') != 'reason':
                params.append(('by', request['group_by']))
            if request.get('kind'):
                params.append(('kind', request['kind'].lower()))
        if measure == 'rank' and list(request.get('ranking_metrics', RANK_METRICS)) != list(RANK_METRICS):
            params.append(('rank', ','.join(request['ranking_metrics'])))
        if scope_day and request['shifts'] != [1, 2, 3]:
            params.append(('shifts', ','.join(str(s) for s in request['shifts'])))
    else:
        tools = tuple(dict.fromkeys(step['tool'] for step in plan))
        first = plan[0]['arguments']
        window = first.get('window') or first.get('current_window')
        shifts = [step['arguments'].get('shift') for step in plan if step['tool'] == tools[0]]
        if tools == ('get_speed_variance',) and first.get('against') == 'shift':
            shifts = [first['shift'], first['against_shift']]   # the shift explained, then the one it is measured against
        window_param = None   # the question's own window when it is not the Period control's
        if window is not None and (window['period'], window['anchor']) != (control, day):
            if window['period'] == semantic.YTD and window['anchor'] == day:
                window_param = semantic.YTD                                          # "year to date" (issue #185): the semantic model's
            elif window['period'] in semantic.TO_DATE and window['anchor'] == day:
                window_param = window['period']                                      # "period to date" (issue #172), as ytd
            elif window['anchor'] == day:
                window_param = TOOL_TO_GRAIN[window['period']]                      # "this week" under Day
            elif window['period'] == 'month' and window['anchor'].endswith('-01'):
                window_param = _month_of(window['anchor'])                          # a named month: "August"
            else:
                raise ValueError(f'No canonical URL for a window anchored on {window["anchor"]} from {day}')
        if request.get('intent') == 'period_quantity':
            # one quantity (issue #113): the metric names it, a stop reason or place narrows it; the tool follows from them
            measure = 'quantity'
            lead = request['lead']
            params.append(('metric', lead['metric']))
            params += [(key, slug(lead[key])) for key in ('reason', 'place', 'grade', 'waste') if key in lead]
        elif tools == (semantic.TOOL,):
            measure = 'semantic'   # issue #117: the query's own names, already the model's (validate resolved any synonym)
            lead = request.get('lead') or {}
            if not lead.get('default'):
                params.append(('m', first['measure']))   # ... left out when it is the split's default ranking (issue #185)
            if first['group_by']:
                params.append(('by', ','.join(first['group_by'])))
            if lead.get('rank'):
                params.append(('rank', lead['rank']))   # issue #144: a ranked question keeps its ranking
            if first.get('limit', semantic.DEFAULT_LIMIT) != semantic.DEFAULT_LIMIT or lead.get('top'):
                params.append(('top', str(first['limit'])))   # "top 25", the default limit asked, too (the review of PR #186, item 3)
            if first.get('share') is not None:
                params.append(('share', _semantic_text(first['share'])))   # one value's share: the query's own field
            elif lead.get('shares'):
                params.append(('share', 'each'))   # every row's share of the total (the review of PR #155)
            if lead.get('versus') and not any(',' in _semantic_text(v) for v in lead['versus']):
                params.append(('vs', ','.join(_semantic_text(v) for v in lead['versus'])))   # two values compared (the review of PR #155)
            params.extend((dim, _semantic_text(value)) for dim, value in first['filters'].items())
            if first.get('compare') == 'previous':
                params.append(('compare', 'prev'))
            if first.get('each_shift'):
                params.append(('each', 'shift'))   # each shift beside the total (issue #172): the query's own field
            if lead.get('window_default'):
                params.append(('default', 'window'))   # the window is the owner's no-window default, which the Read as line states
        elif tools in PERIOD_SHAPES:
            measure = 'summary' if request.get('intent') == 'period_summary' else PERIOD_SHAPES[tools]
            if measure in ('overview', 'summary'):
                pareto = next(step['arguments'] for step in plan if step['tool'] == 'get_downtime_pareto')
                if pareto['group_by'] != 'reason':
                    params.append(('by', pareto['group_by']))
        elif tools == ('get_grade_totals',) and first.get('measure') == 'speed':
            measure = 'fpm'                                                     # speed grouped by grade
            params.append(('by', 'grade'))
        elif tools == ('get_period_kpis',):
            measure = 'kpis'
            if first.get('compare') is False:
                params.append(('compare', 'none'))
        elif tools == ('compare_periods',):
            measure = 'kpis'
            previous = first['previous_window']
            if previous['period'] != window['period']:
                raise ValueError('No canonical URL for a comparison across window kinds')
            params.append(('compare', _month_of(previous['anchor']) if previous['period'] == 'month' and previous['anchor'].endswith('-01') else previous['anchor']))
        elif len(tools) == 1 and tools[0] in TOOL_MEASURES:
            measure = TOOL_MEASURES[tools[0]]
            if measure == 'pareto':
                if first['group_by'] != 'reason':
                    params.append(('by', first['group_by']))
                if first['measure'] != 'minutes':
                    params.append(('unit', first['measure']))
            elif measure == 'opportunity' and first['slice_by'] != 'width':
                params.append(('by', first['slice_by']))
            elif measure == 'money' and first.get('lens', 'all') != 'all':
                params.append(('lens', first['lens']))
            elif measure == 'trend':
                params.append(('metric', first['metric']))
                if first.get('weeks', 8) != 8:
                    params.append(('weeks', str(first['weeks'])))
            elif measure == 'speedvar' and first.get('against', 'baseline') != 'baseline':
                params.append(('against', first['against']))
        else:
            raise ValueError(f'No canonical URL for the plan {tools}')
        if window_param:
            if tools in PERIOD_SHAPES and measure not in ('fpm', 'overview'):
                raise ValueError('The period form of a day-shaped question runs over the Period control, never another window')
            params.append(('window', window_param))
        named = [s for s in shifts if s is not None]
        if scope_day and named:
            params.append(('shifts', ','.join(str(s) for s in named)))
    asked = request.get('asked') or []
    wants = [w for w in ('chart', 'profit') if w in asked and (w == 'profit' or measure in UNCHARTED)]
    if wants:
        params.append(('want', ','.join(wants)))
    params.insert(0, ('measure', measure))
    if getattr(context, 'rates', None):
        params.append(('rates', format_rates(context.rates)))   # the assumptions the answer was priced with ride in the link
    if corrupt:
        params.append(('corrupt', '1'))
    for prior in after:
        params.append(('after', prior))
    params.sort(key=lambda kv: PARAM_ORDER.index(kv[0]))   # one spelling per state: a fixed field order
    path = f'/corr/{machine_slug(machine_id)}/{grain}/{day}' + ('' if scope_day else f'/shift/{context.shift}')
    return path + '?' + urlencode(params, safe=',/?=:-')


def scope_url(day, control_period, scope, shift, machine_id='CORR-1'):
    """The bare page URL of a scope (no question): where the controls sit."""
    grain = CONTROL_TO_GRAIN[control_period]
    return f'/corr/{machine_slug(machine_id)}/{grain}/{day}' + ('' if scope == 'day' else f'/shift/{shift}')


# ------------------------------------------------------------------ URL -> request

def split_url(url):
    """(path, query string) of a URL or path; the fragment and any host are dropped."""
    parts = urlsplit(url)
    return parts.path, parts.query


def _query(query):
    """The query as a dict of single values plus the `after` list; unknown or repeated fields are refused."""
    pairs = parse_qsl(query, keep_blank_values=True, strict_parsing=bool(query))
    out, after = {}, []
    for key, value in pairs:
        if key not in QUERY_FIELDS:
            raise ValueError(f'Unknown query field {key!r}; the fields are ' + ', '.join(QUERY_FIELDS))
        if key == 'after':
            after.append(value)
            continue
        if key in out:
            raise ValueError(f'Repeated query field {key!r}')
        out[key] = value
    if len(after) > MAX_AFTER:
        raise ValueError(f'At most {MAX_AFTER} prior views can be carried as follow-up context')
    return out, after


def _shift_list(value, scope, shift):
    """`shifts=2,1` under the all-shifts scope; nothing (or the selected shift) under one shift."""
    if value is None:
        return []
    items = value.split(',')
    if not items or any(item not in ('1', '2', '3') for item in items) or len(set(items)) != len(items):
        raise ValueError('shifts lists distinct shifts from 1, 2 and 3, for example shifts=2,1')
    shifts = [int(item) for item in items]
    if scope == 'shift' and shifts != [shift]:
        raise ValueError('Selected shift only: choose Production-day comparison or change the shift control')
    return shifts


def resolve_url(url, store, max_turns=4, depth=0):
    """Validate a canonical URL against the store and return the state it names:

        {day, control_period, tool_period, scope, shift, corrupt, request, report, text, history, format, json}

    `request` is the offline router's request (None for `measure=report`), `text` the address the
    agent records as the question, `history` the entries rebuilt from `after=`."""
    if len(url) > MAX_URL:
        raise ValueError(f'URL longer than {MAX_URL} characters')
    path, query = split_url(url)
    match = PATH.match(path)
    if not match:
        raise ValueError('Not a question URL: /corr/<machine>/<day|week|month|period>/<YYYY-MM-DD>[/shift/<1|2|3>]?measure=...')
    if match['machine'] != machine_slug(store.machine_id):
        raise ValueError(f'No machine {match["machine"]!r}: the record store holds {machine_slug(store.machine_id)}')
    grain = match['grain']
    day = store.check_day(match['date'])   # a weekend or out-of-range date is refused with the calendar reason
    scope = 'shift' if match['shift'] else 'day'
    shift = int(match['shift']) if match['shift'] else 2
    fields, after = _query(query)
    corrupt = fields.get('corrupt', '0')
    if corrupt not in ('0', '1'):
        raise ValueError('corrupt is 1 (inject the bad trim record) or absent')
    corrupt = corrupt == '1'
    fmt = fields.get('format')
    if match['json']:
        if fmt not in (None, 'json'):
            raise ValueError('A .json address does not take format=')
        fmt = 'json'
    if fmt not in (None, 'json', 'pdf'):
        raise ValueError('format is json or pdf')
    measure = fields.get('measure')
    if measure is None:
        raise ValueError('Add measure= to ask this scope a question; ' + MEASURE_HELP)
    measure, fields, typed = _aliases(measure, fields, grain)
    tool_period = GRAIN_TO_TOOL[grain]
    context = Context(day, shift, period=tool_period)
    context.scope = scope
    context.rates = parse_rates(fields.get('rates'))
    window = _window(fields.get('window'), tool_period, day)
    if measure == 'report':
        if grain == 'day':
            raise ValueError('The period report needs Week, Month or 4-4-5; a day is investigated with a question')
        request = None
    else:
        try:
            request = _request(measure, fields, context, window, store)
        except ValueError as exc:
            if typed:   # the refusal names the canonical measure: say which alias became it
                raise ValueError(f'{exc} ({typed} becomes measure={measure})') from None
            raise
        request['asked'] = _wants(fields.get('want'))
    for key in ('by', 'kind', 'unit', 'metric', 'weeks', 'window', 'compare', 'against', 'rank', 'lens', 'm', 'top', 'share', 'vs', *SEMANTIC_FILTERS, 'waste',
                'each', 'default'):
        if key in fields and key not in _used(measure, fields):
            hint = ''
            if key == 'compare':
                hint = (': its answer carries no previous window, so compare=prev has no canonical form here; measure=kpis is '
                        'the KPI tiles against the previous window' if fields[key] == 'prev' else
                        ': a comparison base (none, a month or a date) is for measure=kpis; compare=prev is accepted where the '
                        'answer carries the previous window (docs/URLS.md)')
            raise ValueError(f'{key}= does not apply to measure={measure}' + (f' ({typed} becomes measure={measure})' if typed else '') + hint)
    history = []
    if after:
        if depth:
            raise ValueError('A prior view carries no after= of its own')
        for prior in after:
            earlier = resolve_url(prior, store, max_turns, depth + 1)
            if earlier['day'] != day or earlier['corrupt'] != corrupt:
                raise ValueError('after= names a view of another production day or dataset; follow-ups share the day')
            if earlier['report']:
                continue   # the period report is not a question: it never enters the history on the session path either
            history.append({'question': prior, 'shifts': earlier['request']['shifts'], 'intent': earlier['request']['intent']})
        history = history[-max_turns:]
    resolved = {'day': day, 'control_period': GRAIN_TO_CONTROL[grain], 'tool_period': tool_period, 'scope': scope,
                'shift': shift, 'corrupt': corrupt, 'request': request, 'report': measure == 'report',
                'history': history, 'format': fmt, 'json': bool(match['json']) or fmt == 'json', 'after': after,
                'context': context, 'machine_id': store.machine_id}
    # The agent records the view's own address as the question; the page URL adds the follow-up chain.
    resolved['text'] = page_url(resolved, with_after=False)
    return resolved


def _used(measure, fields):
    """The modifier fields a measure reads, so a stray one is refused rather than ignored."""
    if measure == 'overview':
        return {'by', 'kind', 'window'}
    if measure in ('downtime', 'compare'):
        return {'by', 'kind'}
    if measure == 'rank':
        return {'rank'}
    if measure == 'fpm':
        return {'by', 'window'}
    if measure == 'kpis':
        return {'window', 'compare'}
    if measure == 'pareto':
        return {'window', 'by', 'unit'}
    if measure == 'opportunity':
        return {'window', 'by'}
    if measure == 'trend':
        return {'metric', 'weeks'}
    if measure == 'money':
        return {'window', 'lens'}
    if measure == 'speedvar':
        return {'window', 'against'}
    if measure == 'quantity':
        return {'window', 'metric', 'reason', 'place', 'grade', 'waste'}
    if measure == 'semantic':
        return {'m', 'by', 'window', 'compare', 'rank', 'top', 'share', 'vs', *SEMANTIC_FILTERS, 'each', 'default'}
    if measure in STORE_MEASURES:
        return {'window'}
    return set()


def _aliases(measure, fields, grain):
    """A hand-typed alias rewritten to its canonical measure and fields (issue #70; docs/URLS.md, "you may type ·
    it becomes"). `measure=waste&by=grade|setup` is the totals by grade or the setup matrix. `compare=prev` (the
    previous window of the same grain) is dropped where the answer carries that window already; under Day the
    downtime, the rejects and the shift comparison take the store form that does (the Pareto, the waste breakdown,
    the KPI tiles), and a measure that leads with the KPI tiles becomes the KPI compare. Returns (measure, fields,
    the alias as typed when the measure changed, else None). An alias that cannot be normalized is a ValueError
    naming its field; any other field is left for the checks that follow, which refuse what does not apply."""
    out, typed = dict(fields), [f'measure={measure}']
    if measure == 'speedvar' and out.get('compare') == 'prev':
        # the speed variance against the previous window of the same grain is against=previous
        if out.get('against', 'previous') != 'previous':
            raise ValueError(f'compare=prev is against=previous on measure=speedvar; it does not combine with against={out["against"]}')
        del out['compare']
        out['against'] = 'previous'
    if measure == 'waste' and 'by' in out:
        by = out.pop('by')
        if by not in WASTE_BY:
            raise ValueError(f'by={by} does not apply to measure=waste: by=grade is the totals by grade (measure=grade) '
                             'and by=setup the setup matrix (measure=setups)')
        if by == 'setup' and grain != 'day':
            raise ValueError('by=setup does not apply to measure=waste under Week, Month or 4-4-5: it is the setup matrix '
                             '(measure=setups), which is per shift and per production day; switch Period to Day')
        typed.append(f'by={by}')
        measure = WASTE_BY[by]
    if out.get('compare') == 'prev' and measure != 'kpis':   # kpis reads compare= itself; prev is its default
        speed_by_grade = measure == 'fpm' and 'by' in out    # speed against each grade target carries no previous window
        period_form = grain != 'day' or (measure in ('overview', 'fpm') and 'window' in out)
        target = None
        if measure in PREVIOUS_BESIDE or (period_form and not speed_by_grade and measure in (*PERIOD_FORMS, *KPI_LED)):
            target = measure
        elif grain == 'day' and 'window' not in out and not speed_by_grade and measure in (*PERIOD_FORMS, *KPI_LED):
            target = PERIOD_FORMS.get(measure, 'kpis')
            for key in ('by', 'kind'):
                if key in out and not (target == 'pareto' and key == 'by'):
                    raise ValueError(f'{key}= does not apply to measure={measure}&compare=prev under Day: against the previous '
                                     f'production day it becomes measure={target}, which ' +
                                     ('groups the Pareto with by=kind instead' if target == 'pareto' else f'takes no {key}='))
        if target is not None:
            del out['compare']
            typed.append('compare=prev')
            measure = target
    return measure, out, ('&'.join(typed) if typed[0] != f'measure={measure}' else None)


def _window(value, tool_period, day):
    """The window a store measure reads: the Period control's by default; `window=week|month|period`
    names another grain on the same day, `window=YYYY-MM` a named month (anchored on its first day,
    inside the dataset or not: the tool answers with its own reason)."""
    if value is None:
        return {'period': tool_period, 'anchor': day}
    if value == semantic.YTD or value in semantic.TO_DATE:
        # the year to date, 1 January through the day (issue #185), or the 4-4-5 period to date (issue #172): measure=semantic only
        return {'period': value, 'anchor': day}
    if value in GRAIN_TO_TOOL and value != 'day':
        return {'period': GRAIN_TO_TOOL[value], 'anchor': day}
    if re.fullmatch(r'\d{4}-(0[1-9]|1[0-2])', value):
        return {'period': 'month', 'anchor': value + '-01'}
    raise ValueError('window is week, month, period (the 4-4-5 period containing the day), ytd (the year to date, measure=semantic), '
                     'ptd (the 4-4-5 period to date, measure=semantic) or a month as YYYY-MM')


def _wants(value):
    if value is None:
        return []
    items = value.split(',')
    if any(item not in ('chart', 'profit') for item in items) or len(set(items)) != len(items):
        raise ValueError('want lists chart and/or profit')
    return [w for w in ('chart', 'profit') if w in items]


def _request(measure, fields, context, window, store=None):
    scope, shift = context.scope, context.shift
    shifts = _shift_list(fields.get('shifts'), scope, shift)
    if measure == 'semantic':
        return _semantic(fields, context, window, shifts, store)
    if window['period'] == semantic.YTD or window['period'] in semantic.TO_DATE:
        # the reports and the period tools read no year or period to date (their year period is issue #106): the semantic model alone does
        raise ValueError(f'window={window["period"]} (the {"year" if window["period"] == semantic.YTD else "4-4-5 period"} to date) is read by '
                         'the semantic model only: ask it with measure=semantic&m=<measure>')
    if measure in MEASURE_INTENTS:
        intent = MEASURE_INTENTS[measure]
        group_by, kind = 'reason', None
        if measure in ('overview', 'downtime', 'compare'):
            group_by = fields.get('by', 'reason')
            if group_by not in GROUPS:
                raise ValueError('by is reason, place or kind')
            kind = fields.get('kind')
            if kind is not None:
                if kind not in ('maintenance', 'operator', 'scheduled', 'pm'):
                    raise ValueError('kind is maintenance, operator or scheduled')
                kind = 'Scheduled' if kind == 'pm' else kind.capitalize()   # pm, the v1 code, is the scheduled kind
        metrics = list(RANK_METRICS)
        if measure == 'rank' and 'rank' in fields:
            metrics = fields['rank'].split(',')
            if any(m not in RANK_METRICS for m in metrics) or len(set(metrics)) != len(metrics):
                raise ValueError('rank lists speed, downtime and/or quality')
        if measure == 'fpm' and 'by' in fields:
            return _speed_by_grade(fields['by'], shifts, context, window)
        if context.period != 'day' or (measure in ('fpm', 'overview') and 'window' in fields):
            if kind is not None:
                raise ValueError('kind= narrows the day overview and downtime; the period form groups the downtime Pareto with by=kind instead')
            return period_plan(intent, window, shifts, group_by, context)
        return {'intent': intent, 'shifts': shifts or ([1, 2, 3] if scope == 'day' else [shift]), 'kind': kind,
                'group_by': group_by, 'want_chart': True, 'ranking_metrics': metrics}
    if measure == 'quantity':
        return _quantity(fields, shifts, context, window)
    if measure not in STORE_MEASURES:
        raise ValueError(f'Unknown measure {measure!r}; ' + MEASURE_HELP)
    if measure == 'speedvar':
        against = fields.get('against', 'baseline')
        return _speed_variance(AGAINST_ALIASES.get(against, against), shifts, context, window)
    if scope == 'shift':
        per_shift = [shift]
    elif measure in SPLIT_MEASURES and (measure == 'kpis' or context.period != 'day'):
        per_shift = shifts or [None]   # one per listed shift: the period form of compare, downtime and quality (issue #90)
    elif len(shifts) > 1:
        raise ValueError(f'measure={measure} runs for one shift (shifts=3) or all shifts; it is not split by shift' +
                         (' under Day' if measure in SPLIT_MEASURES else ''))
    else:
        per_shift = shifts or [None]
    plan = []
    for s in per_shift:
        if measure == 'kpis':
            compare = fields.get('compare')
            if compare in (None, 'prev'):
                plan.append(('get_period_kpis', {'window': window, 'compare': True, 'shift': s}))
            elif compare == 'none':
                plan.append(('get_period_kpis', {'window': window, 'compare': False, 'shift': s}))
            else:
                plan.append(('compare_periods', {'current_window': window, 'previous_window': {'period': window['period'], 'anchor': _compare_anchor(compare, window['period'])}, 'shift': s}))
        elif measure == 'pareto':
            group_by, unit = fields.get('by', 'reason'), fields.get('unit', 'minutes')
            if group_by not in GROUPS:
                raise ValueError('by is reason, place or kind')
            if unit not in ('minutes', 'count'):
                raise ValueError('unit is minutes or count')
            plan.append(('get_downtime_pareto', {'window': window, 'group_by': group_by, 'measure': unit, 'shift': s}))
        elif measure == 'opportunity':
            slice_by = fields.get('by', 'width')
            if slice_by not in ('width', 'crew'):
                raise ValueError('by is width or crew for the speed opportunity')
            plan.append(('get_speed_opportunity', {'window': window, 'slice_by': slice_by, 'shift': s}))
        elif measure == 'money':
            lens = fields.get('lens')
            if lens is not None and lens not in LENSES:
                raise ValueError('lens is supervisor (the controllable losses ranked) or ownership (the total cost of waste, side trim first)')
            plan.append(('get_opportunities', {'window': window, 'shift': s, **({'lens': lens} if lens else {})}))
        elif measure == 'trend':
            metric = fields.get('metric')
            if metric not in TREND_METRICS:
                raise ValueError('metric is one of ' + ', '.join(TREND_METRICS))
            weeks = fields.get('weeks', '8')
            if not weeks.isdigit() or not 1 <= int(weeks) <= 26:
                raise ValueError('Trends cover 1 to 26 production weeks')
            plan.append(('get_trend', {'metric': metric, 'weeks': int(weeks), 'anchor': context.production_day, 'shift': s}))
        else:
            plan.append((STORE_MEASURES[measure], {'window': window, 'shift': s}))
    intent = {'kpis': 'period_compare', 'pareto': 'period_pareto', 'waste': 'period_waste', 'stops': 'period_stops',
              'grade': 'period_grade', 'overrun': 'period_overrun', 'opportunity': 'period_speed_opportunity',
              'trend': 'period_trend', 'rollstock': 'period_rollstock', 'money': 'period_money', 'review': 'period_review'}[measure]
    return {'intent': intent, 'shifts': [s for s in per_shift if s], 'kind': None, 'group_by': 'reason', 'want_chart': True,
            'ranking_metrics': [], 'plan': [{'tool': tool, 'arguments': arguments} for tool, arguments in plan]}


def _quantity(fields, shifts, context, window):
    """`measure=quantity&metric=…` (issue #113): one count or unit over the window, one shift or all shifts, opening
    with the quantity asked; `reason=` or `place=` (a slug: `missed-splice`, `splicer-3`) narrows stops or downtime
    minutes to one stop reason or place, `grade=` (`32-c`) setups, paper changes or lineal feet to one board grade, and
    `waste=` (`trim`, `dry-end`) names the waste line of `metric=waste_sqft` or `waste_pct`."""
    metric = fields.get('metric')
    if metric not in QUANTITY_METRICS:
        raise ValueError('metric is one of ' + ', '.join(QUANTITY_METRICS) + ' for measure=quantity')
    lead = {'metric': metric, **{key: unslug(fields[key], key) for key in ('reason', 'place', 'grade', 'waste') if key in fields}}
    if context.scope == 'shift':
        shift = context.shift
    elif len(shifts) > 1:
        raise ValueError('measure=quantity runs for one shift (shifts=3) or all shifts; it is not split by shift')
    else:
        shift = shifts[0] if shifts else None
    return quantity_request(lead, window, shift)


def _speed_by_grade(by, shifts, context, window):
    """`measure=fpm&by=grade`: speed without stops against each grade's target over the window
    (the Period control's, or `window=`), one shift or all shifts."""
    if by != 'grade':
        raise ValueError('by is grade for measure=fpm (speed by grade)')
    if context.scope == 'shift':
        shift = context.shift
    elif len(shifts) > 1:
        raise ValueError('measure=fpm&by=grade runs for one shift (shifts=3) or all shifts; it is not split by shift')
    else:
        shift = shifts[0] if shifts else None
    return {'intent': 'period_speed', 'shifts': [shift] if shift else [], 'kind': None, 'group_by': 'reason', 'want_chart': True,
            'ranking_metrics': [], 'plan': [{'tool': 'get_grade_totals', 'arguments': {'window': window, 'shift': shift, 'measure': 'speed'}}]}


def _speed_variance(against, shifts, context, window):
    """`measure=speedvar` (issue #92): the speed gap of the window split into stops, setups, running under
    each grade's baseline and grade mix. `against=previous` measures it from the previous window of the same
    kind, `against=shift` from another shift over the same window (`shifts=3,1`: shift 3 explained against
    shift 1); the default is the baseline (issue #101; `against=target`, its old name, redirects to it). With
    the baseline or previous, `shifts=` lists one decomposition per shift."""
    if against not in AGAINST:
        raise ValueError('against is baseline, previous or shift (measure=speedvar)')
    if against == 'shift':
        if context.scope == 'shift':
            raise ValueError('Selected shift only: against=shift reads another shift; choose Production-day comparison or change the shift control')
        if len(shifts) != 2:
            raise ValueError('against=shift takes two shifts, the one explained first: shifts=3,1')
        steps = [{'window': window, 'shift': shifts[0], 'against': 'shift', 'against_shift': shifts[1]}]
    else:
        per_shift = [context.shift] if context.scope == 'shift' else shifts or [None]
        steps = [{'window': window, 'shift': s, 'against': against} for s in per_shift]
    return {'intent': 'period_speedvar', 'shifts': list(dict.fromkeys(s for step in steps for s in (step['shift'], step.get('against_shift')) if s)),
            'kind': None, 'group_by': 'reason', 'want_chart': True, 'ranking_metrics': [],
            'plan': [{'tool': 'get_speed_variance', 'arguments': arguments} for arguments in steps]}


def _semantic_text(value):
    """A filter value as the address writes it: a whole number without its decimal point (web_width=100)."""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _semantic(fields, context, window, shifts, store):
    """`measure=semantic&m=<measure>&by=<dimension>[,<dimension>]&<dimension>=<value>` (issue #117): one semantic query over the
    window (the Period control's, or `window=`), for the selected shift, one listed shift (`shifts=3`) or all shifts.
    The query is validated against the model and the store here, so the address's names are the model's own: a synonym
    redirects to the measure, dimension or value it stands for, and anything unknown is refused with the nearest choices."""
    if context.scope == 'shift':
        shift = context.shift
    elif len(shifts) > 1:
        raise ValueError('measure=semantic runs for one shift (shifts=3) or all shifts; by=shift splits it by shift')
    else:
        shift = shifts[0] if shifts else None
    compare = fields.get('compare')
    if compare not in (None, 'prev'):
        raise ValueError('compare=prev puts the previous window of the same kind beside a semantic query; no other comparison applies')
    filters = {dim: fields[dim] for dim in SEMANTIC_FILTERS if dim in fields}
    group_by = [b for b in fields.get('by', '').split(',') if b] if fields.get('by') else []
    order, limit, lead = None, semantic.DEFAULT_LIMIT, {}
    if 'rank' in fields:   # issue #144: a ranked question; the card names the first row
        if fields['rank'] not in SEMANTIC_ORDERS:
            raise ValueError('rank is most (largest first) or least (smallest first) for measure=semantic')
        if not group_by:
            raise ValueError('rank= ranks the rows of a split: add by=<dimension>')
        order, lead['rank'] = SEMANTIC_ORDERS[fields['rank']], fields['rank']
    if 'top' in fields:
        if not re.fullmatch(r'[1-9]\d{0,2}', fields['top']) or int(fields['top']) > semantic.MAX_LIMIT or not group_by:
            raise ValueError(f'top is a number of rows from 1 to {semantic.MAX_LIMIT}, with by=<dimension>')
        limit = int(fields['top'])
        if limit == semantic.DEFAULT_LIMIT:
            lead['top'] = True   # top=25: the default limit asked as N, which the card says ("top 25")
    share = fields.get('share')
    if share == 'each':   # every row's share of the total: the card leads with the largest share (the review of PR #155)
        if len(group_by) != 1:
            raise ValueError('share=each reads each row of a single by= dimension as its share of the total, for a count or a sum')
        lead['shares'], share = True, None
    measure = fields.get('m')
    if measure is None and order is not None and len(group_by) == 1:
        # a ranking of a dimension the model ranks by a default measure (the stop reasons: downtime minutes, issue #185) names none
        try:
            rank_by = semantic.model().dimensions[semantic.resolve_dimension(group_by[0])].get('rank_by')
        except semantic.SemanticError:
            rank_by = None
        if rank_by:
            measure, lead['default'] = rank_by['measure'], True
    if fields.get('each', 'shift') != 'shift':
        raise ValueError('each=shift puts each shift beside the total of all shifts; no other breakout applies')
    if fields.get('default', 'window') != 'window':
        raise ValueError('default=window says the window is the plant\'s default for a question that names none; nothing else is marked')
    if 'default' in fields:
        lead['window_default'] = True   # issue #172: the owner's no-window default, stated by the Read as line
    query = semantic.SemanticQuery(measure=measure, group_by=group_by, filters=filters, window=window,
                                   compare='previous' if compare else None, order=order, limit=limit, shift=shift, share=share,
                                   each_shift='each' in fields)
    query = semantic.validate(query, store)
    if lead.get('window_default') and (query.window['period'] != 'week' or 'window' in fields or getattr(context, 'period', 'day') != 'week'):
        # the owner's no-window default is a Mon-Fri week (issue #172): the mark says so of that window and of no other
        raise ValueError('default=window marks the owner\'s no-window default, the previous Mon-Fri week: it goes on a /week/ page, '
                         'with no window= field')
    if lead.get('shares') and semantic.model().measures[query.measure]['agg'] not in semantic.ADDITIVE:
        raise ValueError('share=each reads each row of a single by= dimension as its share of the total, for a count or a sum')
    if 'vs' in fields:   # two values of the split compared: the card leads with both (the review of PR #155)
        values = [v for v in fields['vs'].split(',') if v.strip()]
        if len(query.group_by) != 1 or len(values) != 2 or 'rank' in fields or 'share' in fields:
            raise ValueError('vs= names two values of the single by= dimension, compared (vs=32-C,26-C), without rank= or share=')
        lead['versus'] = [semantic.resolve_value(query.group_by[0], v, store) for v in values]
        if lead['versus'][0] == lead['versus'][1]:
            raise ValueError('vs= names two different values of the by= dimension')
    request = {'intent': 'semantic', 'shifts': [shift] if shift else [], 'kind': None, 'group_by': 'reason', 'want_chart': bool(query.group_by),
               'ranking_metrics': [], 'plan': [{'tool': semantic.TOOL, 'arguments': query.to_arguments()}]}
    if lead:
        request['lead'] = lead
    return request


def _compare_anchor(value, period):
    """`compare=2026-08` (a month) or `compare=2026-09-07` (a date): the comparison window's anchor."""
    if re.fullmatch(r'\d{4}-\d{2}', value):
        if period != 'month':
            raise ValueError(f'compare takes a date (YYYY-MM-DD) for a {PERIOD_WORDS[period]}')
        return value + '-01'
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        raise ValueError('compare is prev, none, a month (YYYY-MM) or a date (YYYY-MM-DD)') from None


def page_url(resolved, with_after=True):
    """The page address of a resolved state: the canonical form, `corrupt` kept, the `after=` chain optional."""
    after = resolved['after'] if with_after else ()
    if resolved['report']:
        base = scope_url(resolved['day'], resolved['control_period'], resolved['scope'], resolved['shift'], resolved['machine_id'])
        rates = getattr(resolved.get('context'), 'rates', None)
        query = ([('measure', 'report')] + ([('rates', format_rates(rates))] if rates else [])   # the card's money is priced at them (#31b)
                 + ([('corrupt', '1')] if resolved['corrupt'] else []) + [('after', a) for a in after])
        return base + '?' + urlencode(query, safe=',/?=:-')
    return canonical_url(resolved['request'], resolved['context'], resolved['corrupt'], resolved['machine_id'], after)


def redirect_target(url, resolved):
    """Where the server redirects `url` (issue #70): the canonical address of its resolved state in the
    representation `url` asked for (the `.json` suffix and `format=` kept), or None when `url` is that address
    already. The fields compare decoded and in order, so an alias, a spelled-out default or another field order
    redirects and a percent-encoding alone does not; the target resolves to itself, so nothing loops."""
    path, query = split_url(url)
    target_path, target_query = split_url(page_url(resolved))
    suffix = '.json' if path.endswith('.json') else ''
    pairs = parse_qsl(query, keep_blank_values=True)
    fmt = [value for key, value in pairs if key == 'format']
    if path == target_path + suffix and [kv for kv in pairs if kv[0] != 'format'] == parse_qsl(target_query, keep_blank_values=True):
        return None
    return target_path + suffix + '?' + target_query + (f'&format={fmt[0]}' if fmt else '')


def redirect_for(url, store, max_turns=4):
    """The address the server redirects `url` to, or None: `url` is canonical, or refused (the caller answers
    the refusal), or its canonical spelling would not land on the same state. The last guard is for a plan
    `canonical_url` would write in a form `resolve_url` refuses: that URL answers at its own address instead of
    redirecting to a 400 (no plan does since issue #90, which made a ranged-grain downtime or quality split over
    named shifts resolve as `measure=pareto&shifts=1,3`; the sweep in test_urls.py holds it at none). A target is
    always a fixed point that runs the same plan over the same shifts; which stated objectives the address keeps
    (`want=`) is canonical_url's own rule."""
    try:
        resolved = resolve_url(url, store, max_turns)
        target = redirect_target(url, resolved)
        if target is None:
            return None
        landed = resolve_url(target, store, max_turns)
    except (ValueError, UnicodeError, TypeError, KeyError):
        return None
    plan = lambda request: request and (request.get('plan'), request['shifts'])
    same = (landed['report'], landed['corrupt'], landed['history'], plan(landed['request'])) == \
           (resolved['report'], resolved['corrupt'], resolved['history'], plan(resolved['request']))
    return target if same and redirect_target(target, landed) is None else None


def question_url(day, shift, scope, control_period, corrupt=False, question='', after=(), machine_id='CORR-1'):
    """The `/q` shortcut for a typed question in a scope; the server answers it with a redirect."""
    params = [('day', day), ('shift', str(shift)), ('scope', scope), ('period', control_period)]
    if corrupt:
        params.append(('corrupt', '1'))
    params.append(('q', question))
    params.extend(('after', a) for a in after)
    return '/q?' + urlencode(params, quote_via=quote, safe='')
