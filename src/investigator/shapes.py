"""Answer shapes (issue #75): each offline answer as a headline, findings and where to look.

Presentation of tool results only. Every figure is a value of a tool row, or of the envelope that carries
the rows, in one of the application's formats, or a count of rows; nothing here computes a new number.
A shape depends on the plan that ran (the intent and the evidence), the one quantity a count or unit question asked
for (the request's `lead`, which its canonical URL carries as `measure=quantity&metric=`; issue #113) and the scope,
never on the wording of the question, so a question and its canonical URL answer with the same sections (docs/URLS.md).

The sections stay plain text, so the Markdown export, the PDF and the /evals page read them as before,
with a light structure the client renders (docs/AGENT_CONTRACT.md, "Answer shapes"):

- the headline: the first section that carries a `**figure**` and is not a bullet. The figure is the
  asked measure with its unit; the rest of the line is what it is held against (target, previous window).
- `- ` a bullet: one finding with exactly one `**figure**`, then its evidence `(query N · row M)`: the
  step of the trace (numbered as the query box numbers them) and the row of that result the figure came
  from (`detail M`, `weekday M` and `flag M` name the result's sub-reason, weekday and flag lists; no row:
  the result as a whole, a count of its rows or a total it carries).
- a label: a short line without digits or final punctuation that introduces the bullets after it.
- `Where to look` bullets name a place in the records, never an action, and end with the question that
  opens it, `→ “question”`; each is a question the offline router answers in the same scope.
Any other line is a plain sentence: a caveat, the window and its coverage, a reported note.
"""
import re

from . import targets   # the owner's bands (issue #101): a threshold in prose is read from targets.json
from . import cost_model
from .records import stop_label
from .semantic import TOOL as SEMANTIC_TOOL, DEFAULT_LIMIT as SEMANTIC_DEFAULT_LIMIT, YTD as SEMANTIC_YTD, _same as same_value

LOOK = 'Where to look'
# `(query 2 · row 0)`, `(query 3)`: the evidence a bullet or headline cites.
REF = re.compile(r' \(query (\d+)(?: · (row|detail|weekday|flag) (\d+))?\)')
LOOK_QUESTION = re.compile(r' → “([^”]+)”$')
BOLD = re.compile(r'\*\*([^*]+)\*\*')
PARTS = {'row': 'rows', 'detail': 'details', 'weekday': 'weekday_profile', 'flag': 'flags'}
# The URL grammar resolves these period intents as the same plan (urls.PERIOD_FORMS), so they share a shape.
ALIASES = {'period_downtime': 'period_pareto', 'period_quality': 'period_waste', 'period_dollars': 'period_money'}
MARGIN_NOT_SET = 'margin not set'   # cost_model.MARGIN_NOT_SET: no owner margin, so no contribution is priced
WORDS = {2: 'two', 3: 'three'}
# A day's total over the shifts it lists, which the offline planner adds to an all-shifts card (agent.DAY_TOOLS): the
# day's money (#31b) and the day's KPI row (#177). Neither has a shift of its own, so neither is grouped as one.
DAY_TOOLS = ('get_day_dollars', 'get_day_kpis')
TREND_NAMES = {'trim_pct': 'side trim', 'shear_pct': 'shear', 'dry_end_pct': 'dry-end rejects', 'warp_pct': 'warp', 'bond_pct': 'bond',
               'misalignment_pct': 'misalignment', 'moisture_pct': 'moisture', 'other_pct': 'other dry-end rejects', 'speed_run_fpm': 'speed without stops',
               'speed_all_fpm': 'speed with stops', 'downtime_pct': 'downtime', 'stops': 'stops', 'minutes_per_stop': 'minutes per stop',
               'msf_per_day': 'MSF per production day', 'lineal_per_setup': 'lineal per setup', 'lineal_per_paper_change': 'lineal per paper change'}
RANK_LABELS = {'speed': 'Lowest speed attainment', 'downtime': 'Most downtime', 'quality': 'Most rejected area'}


# ------------------------------------------------------------------ formats and markers

def f0(v):
    return f'{v:,.0f}'


def f1(v):
    return f'{v:,.1f}'


def f2(v):
    return f'{v:,.2f}'


def n(v):
    return f'{v:,}'


def query(result):
    return result['result_id'].rsplit(':', 1)[1]


def ref(result, row=None, part='row'):
    return f'(query {query(result)})' if row is None else f'(query {query(result)} · {part} {row})'


def bullet(text, result, row=None, part='row'):
    return f'- {text} {ref(result, row, part)}'


def look(text, question):
    return f'- {text} → “{question}”'


def notes_count(result, where=''):
    """A shift's notes, counted as their rows lie: its stops, the rows its receipt opens, how many of them carry a comment
    (about half are empty), and the shift's own note from the shift record (get_shift_notes reads both; the #151
    re-review: say what the link opens)."""
    data = result['data']
    stops, noted = data['stop_notes'], data['stops_with_note']
    own = "the shift's own note" if any(r.get('record_type') == 'Shift' for r in data['rows']) else ''
    lead = f'**{n(stops)}** stop{"" if stops == 1 else "s"}{where}'
    if not stops:
        return f'{lead} and {own}' if own else lead
    return f'{lead}, {n(noted)} with a note' + (f', and {own}' if own else '')


# ---- the money beside the quantities (issue #31): every dollar is a priced row's own field
def money(value):
    return 'unavailable' if value is None else f'${value:,.0f}'


def priced(row):
    """` · $127 ($97,795/yr)` after a quantity whose row the cost model priced; nothing for an unpriced row."""
    if row.get('usd') is None:
        return ''
    return f' · {money(shown(row))}' + (f' ({money(row["usd_per_year"])}/yr)' if row.get('usd_per_year') is not None else '')


def nearest_dollar(usd):
    """The nearest whole dollar of a figure's cents, a tie to the even dollar (cost_model.nearest_dollar of to_cents)."""
    dollars, rest = divmod(int(round(usd * 100)), 100)
    return dollars + (1 if rest > 50 or (rest == 50 and dollars % 2) else 0)


def formula_line(label, row):
    """One row's pricing formula as the cost model wrote it, in cents, and the figure the row prints when that is not the
    cents' nearest dollar (the coordinator's review of 82c0994 on PR #168, item 1: "Side trim over the 3% target: **$512**"
    sat over a formula ending "= $513"). web/money.js formulaLine is this."""
    line = f'How a dollar is priced, for {label}: {row["usd_basis"]}.'
    shown, usd = row.get('usd_shown'), row.get('usd')
    if shown is not None and usd is not None and shown != nearest_dollar(usd):
        line += f' It prints {money(shown)} (whole dollars that add up).'
    return line


def money_notes(result, row=None, label=None, formula=True):
    """The rates and the cost note on one line, after one row's pricing formula as the cost model wrote it
    (`formula=False` on a day card, which keeps the one rates line the accepted layout has)."""
    data = result['data']
    if 'provenance' not in data:
        return []
    notes = [formula_line(stop_label(row[label]), row)] if formula and row is not None and row.get('usd_basis') else []
    if notes and row.get('usd_shown') is not None and result.get('tool') not in LEDGER_TOOLS:
        # the line prints the ledger's whole dollars (PR #168), its cells' added up, and says so once on a long window
        notes += [WHOLE_NOTE, *long_note(data)]
    return notes + [f'{data["provenance"]} {data["cost_note"]}']


def contribution(data):
    if data.get('contribution_status') == MARGIN_NOT_SET:
        return f'Contribution {MARGIN_NOT_SET}: without an owner margin no lost contribution is priced, so the dollars are paper and machine time.'
    if data.get('total_contribution_usd') is not None:
        return f'Contribution {money(shown(data, "total_contribution_usd"))} at the set margin, not added to the losses above.'
    return None


def side(value, limit, high='above', low='under'):
    return high if value > limit else low if value < limit else 'at'


def stops_text(count):
    return f'{n(count)} stop' + ('' if count == 1 else 's')


def band(text):
    """` · on target (3% or under)`: the band a tool put beside a figure (targets.json, issue #101); nothing without one."""
    return f' · {text}' if text else ''


def flag_lines(result, flags):
    """Each flag of a downtime result as two findings: the flagged shift with who to ask, then the recurrence over
    the trailing year of the reason that led it (record_store.downtime_flags; issue #101)."""
    out = []
    for i, f in enumerate(flags):
        out.append(bullet(f'Shift {f["shift"]}, {f["production_day"]}: **{f2(f["pct_of_shift"])}%** of the shift in {f["measure"]}{band(f["band_text"])} · '
                          f'{f2(f["minutes"])} min over {stops_text(f["stops"])} · ask {f["supervisor"]}', result, i, 'flag'))
        out.append(bullet(f'Shift {f["shift"]}, {f["reason"]} led it with {f2(f["reason_minutes"])} min: over the band on its own on '
                          f'**{n(f["times_over_band"])}** of {n(f["shifts_counted"])} shifts since {f["recurrence_since"]}, {f["recurrence_scope"]} · '
                          f'in the weekly top five {n(f["weeks_in_top_five"])} of {n(f["weeks_counted"])} weeks', result, i, 'flag'))
    return out


PLANNED = ('Planned maintenance', 'Scheduled', 'PM')   # the Pareto's planned-maintenance category, by reason and by kind: scheduled time
# the Pareto's external categories, by reason and by kind (a power outage; the owner on PR #111): outside the plant
EXTERNAL = (*sorted(targets.EXTERNAL_REASONS), targets.EXTERNAL_KIND)
FIRST_REASONS = 3   # the card shows five findings (web/app.js BULLETS_SHOWN): three reasons, then a flag and its recurrence
FIRST_FLAGS = 5     # the largest flags listed beside the top reasons; every other flag follows the other reasons


def with_flags(reasons, flags):
    """The top reasons, then the largest flags (always on the card, never folded), then the other reasons, then every
    other flag. `flags` is flag_lines' two lines per flag, the largest first; each flag keeps its recurrence."""
    first = 2 * FIRST_FLAGS
    out = reasons[:FIRST_REASONS] + ['Flags and who to ask', *flags[:first]]
    out += ['The other reasons', *reasons[FIRST_REASONS:]] if len(reasons) > FIRST_REASONS else []
    return out + (['More flags', *flags[first:]] if len(flags) > first else [])


def plain(text):
    """The text a reader sees: markers removed, evidence references kept."""
    return BOLD.sub(r'\1', text[2:] if text.startswith('- ') else text)


def is_label(text, following):
    return (bool(following) and following.startswith('- ') and not text.startswith('- ') and '**' not in text
            and not re.search(r'\d|[.:;!?]$', text) and len(text) <= 48)


def argmin(rows, key):
    candidates = [(r[key], i) for i, r in enumerate(rows) if r.get(key) is not None]
    return min(candidates)[1] if candidates else None


def gap_tag(row):
    """A ranked money-card gap's control tag, from the tool row (cost_model.gap_control): " · schedule-driven" on side
    trim (targets.json's trim band lever; the owner, issue #135); nothing on a controllable gap or one with no control."""
    control = row.get('control')
    return f' · {control}' if control and control != 'controllable' else ''


# ---- the one money ledger (issue #164): every money view writes its levers, its rows apart and its period to date alike
TOP_LEVERS = 3   # an opportunity list is a top three, every other lever under "All levers" (issue #164, item 5)
LEDGER_GROUPS = (('at-standard', 'At standard, not in the total'), ('schedule-driven', 'Schedule-driven, shown apart'),
                 ('external', 'External, not controllable'), ('no-band', 'No band yet, shown apart'))   # cost_model.APART_LABEL


def shown(d, key='usd'):
    """The whole dollars a money ledger figure prints (its `<key>_shown`, PR #168: whole dollars that add up, so the parts a
    card prints add to the totals it prints), else the figure itself."""
    value = d.get(f'{key}_shown')
    return d.get(key) if value is None else value


def year_words(data):
    """" a year at this period's rate", and whose period to date it is on a shift's window (the review of PR #168, item 3)."""
    return ' a year at this period\'s rate' + (f' (shift {data["shift"]}\'s own)' if type(data.get('shift')) is int else '')


WHOLE_NOTE = ('Whole dollars that add up: each shift of each production day prints its nearest dollar, its lines sharing it by '
              'the largest remainder, and every day, window and line is its shifts\' whole dollars added up.')
LONG_NOTE = cost_model.LONG_NOTE   # said once on a card over several production days (the review of 82c0994, item 2)
TRIM_BY_SHIFT = 'Side trim by shift, explanatory (schedule-driven)'
LEDGER_TOOLS = ('get_shift_dollars', 'get_day_dollars', 'get_opportunities')   # their notes carry WHOLE_NOTE (ledger_notes)


def trim_by_shift_lines(d):
    """Side trim by shift (the owner's word on PR #168): each shift's dollars beside its side trim % of gross and its setups
    above the per-setup trim flag, explanatory and schedule-driven, never blame; they add to the trim line they follow."""
    rows = d['data'].get('details') or []
    if not rows:
        return []
    out = [TRIM_BY_SHIFT]
    for i, r in enumerate(rows):
        what = 'of side trim' if r.get('part') == 'all' else f'over the {r["band_target"]:g}% target'
        out.append(bullet(f'Shift {r["shift"]}: **{money(shown(r))}** {what} · side trim {pval(r["trim_pct_of_gross"])}% of gross · '
                          f'{n(r["setups_above_trim_flag"])} of {n(r["setups"])} setups above the {targets.pct(r["trim_flag_pct"])} trim flag · '
                          'set by the order mix and web widths', d, i, 'detail'))
    return out


def ledger_group(row):
    """A ledger row's group when it is not ranked (cost_model.rank_ledger): its `apart`, or schedule-driven for a lever a
    lens leaves unranked (side trim under the supervisor lens)."""
    return row.get('apart') or ('schedule-driven' if row.get('control') == 'schedule-driven' else 'external')


def ptd_clause(data):
    """` · part of $30,716 above standard in 4-4-5 P2 to date, all shifts, 11 production days · $718,045 a year at this
    period's rate`: the period to date a shift or a day adds to, and the only yearly figure a money card states (the owner's
    call 3 on issue #164: never a shift's or a day's own)."""
    if data.get('ptd_usd') is None:
        return ''
    year = (f' · {money(data["ptd_usd_per_year"])} a year at this period\'s rate' if data.get('ptd_usd_per_year') is not None else
            f' · {data["ptd_year_note"]}' if data.get('ptd_year_note') else '')
    return (f' · part of {money(shown(data, "ptd_usd"))} above standard in {data["ptd_label"]}, {data["ptd_scope"]}, '
            f'{n(data["ptd_days"])} production day{"" if data["ptd_days"] == 1 else "s"}{year}')


def lever_line(d, i, r, yearly=False, numbered=True, why=False):
    """One lever: its dollars above standard, at this period's rate a year on a window, what it is read against, its owner
    role and where to look (issue #164, item 5); never a machine adjustment. `why` (the supervisor lens) says what controls
    it, each dry-end family its own cause (the coordinator's re-review of PR #123). A window's lever ends with its previous
    window beside it, as the downtime review's reasons do (issue #94)."""
    year = f' · {money(r["usd_per_year"])}{year_words(d["data"])}' if yearly and r.get('usd_per_year') is not None else ''
    rank = f'{r["rank"]}. ' if numbered and r.get('rank') else ''
    control = f' · {r["control"]}, {r["control_note"]}' if why else gap_tag(r)
    return bullet(f'{rank}{r["lever"]}: **{money(shown(r))}**{year} · {r["records"]}{control} · owner role: {r["owner"]} · look at: {r["look_at"]}'
                  f'{previous_clause(d["data"], r)}', d, i)


def signed_money(value):
    """A change in whole dollars: "+$504", "-$20" (cost_model.signed_money; web/money.js signedMoney)."""
    return cost_model.signed_money(value)


def previous_clause(data, r):
    """` · previous $2,859, +$745`: a window's lever in the previous window of the same grain and shift scope, as printed, and
    the change from it (issue #94); ` · previous unavailable` when that window is outside the records, never zero
    (review_previous's rule). Nothing on a shift's or a day's card, which holds no previous window."""
    if data.get('previous_window') is None or r.get('apart'):
        return ''
    if r.get('previous_usd_shown') is None:
        return ' · previous unavailable'
    return f' · previous {money(r["previous_usd_shown"])}, {signed_money(r["change_usd_shown"])}'


def previous_notes(data):
    """The card's total in the previous window and the change from it (issue #94): the figure the headline states (the
    supervisor lens: its controllable levers), as printed, right under the card's window line, which names that window
    ("versus ..."); the findings under the headline stay the top three levers (issue #164, item 5). Then, with unequal production
    days in the two windows (a 22-day September against a 21-day August), that each window's dollars are its own total, so the
    change is not like for like (record_store._day_basis says the same of the KPI tiles). Nothing when that window is outside the
    records: the window line says "previous unavailable", and so does each lever."""
    if data.get('previous_total_usd_shown') is None:
        return []
    if data.get('lens') == 'supervisor':
        out = [f'Previous window: {money(data["previous_controllable_usd_shown"])} in controllable levers above standard; '
               f'this window {signed_money(data["change_controllable_usd_shown"])}.']
    else:
        out = [f'Previous window: {money(data["previous_total_usd_shown"])} above standard; this window {signed_money(data["change_total_usd_shown"])}.']
    if data.get('equal_production_days') is False:
        out.append(f'Unequal production days: {n(data["production_days_current"])} this window, {n(data["production_days_previous"])} the '
                   'previous: each window\'s dollars are its own total, so the change is not like for like.')
    return out


def apart_line(d, i, r):
    return bullet(f'{r["lever"]}: **{money(shown(r))}** · {r["apart_note"]}', d, i)


def ledger_bullets(d, yearly=False, why=False):
    """A ledger's lines: the top three levers, the other levers under "All levers", then each group shown apart under its
    label (cost_model.rank_ledger's order), then everything recorded and priced."""
    data, rows = d['data'], d['data']['rows']
    ranked = [(i, r) for i, r in enumerate(rows) if r.get('rank')]
    out = [lever_line(d, i, r, yearly, why=why) for i, r in ranked[:TOP_LEVERS]]
    if len(ranked) > TOP_LEVERS:
        out += ['All levers'] + [lever_line(d, i, r, yearly, why=why) for i, r in ranked[TOP_LEVERS:]]
    by_shift = trim_by_shift_lines(d)   # after the group that holds the trim lever (the owner's word on PR #168)
    if any(r.get('key') == 'trim' and r.get('rank') for r in rows):
        out, by_shift = out + by_shift, []
    for group, label in LEDGER_GROUPS:
        mine = [(i, r) for i, r in enumerate(rows) if not r.get('rank') and ledger_group(r) == group]
        if mine:
            out += [label] + [apart_line(d, i, r) if r.get('apart') else lever_line(d, i, r, yearly, numbered=False, why=why) for i, r in mine]
            if by_shift and any(r.get('key') == 'trim' and not r.get('apart') for _, r in mine):
                out, by_shift = out + by_shift, []
    if data.get('apart_gaps'):
        out.append(bullet(f'Everything recorded and priced: **{money(shown(data, "all_in_usd"))}** · {money(shown(data, "at_standard_usd"))} '
                          'of it at standard, the rest above standard or shown apart', d))
    return out + by_shift


def ledger_notes(d):
    """A ledger's notes: the contribution, the two speeds named apart (the owner's call 2), the method, the formula of the
    first lever and the rates."""
    data, rows = d['data'], d['data']['rows']
    speeds = data.get('speeds_note')
    if speeds and data.get('observed_fpm_with_stops') is not None:
        speeds += f' This window ran {f1(data["observed_fpm_with_stops"])} ft/min with stops, against neither.'
    return ([x for x in [contribution(data), speeds] if x] + sentences(data.get('method_note')) + [WHOLE_NOTE] + long_note(data) +
            (money_notes(d, rows[0], 'lever') if rows else money_notes(d)))


def long_note(data):
    """LONG_NOTE on a card whose window holds more than one production day, else nothing."""
    window = data.get('window') or {}
    return [LONG_NOTE] if (window.get('production_days_observed') or 0) > 1 else []


def pareto_lead(rows):
    """The Pareto row a finding leads with: the first that is neither planned maintenance (scheduled time, #101) nor
    external downtime (a power outage, PR #111); the first row when there is no other."""
    return next((j for j, x in enumerate(rows) if x['category'] not in PLANNED + EXTERNAL), 0)


def argmax(rows, key):
    candidates = [(-r[key], i) for i, r in enumerate(rows) if r.get(key) is not None]
    return min(candidates)[1] if candidates else None


# ------------------------------------------------------------------ entry point

def answer_sections(intent, evidence, context, period_tools, lead=None):
    """The sections of an offline answer: headline, bullets, caveats and where to look. `lead` is the one quantity a
    count or unit question asked for (issue #113: the request's `lead`, which its canonical URL carries as
    `measure=quantity&metric=`), so the answer opens with it."""
    intent = ALIASES.get(intent, intent)
    semantic = [r for r in evidence if r['tool'] == SEMANTIC_TOOL]   # the semantic model's own shape (issue #117)
    evidence = [r for r in evidence if r['tool'] != SEMANTIC_TOOL]
    period = [r for r in evidence if r['tool'] in period_tools]
    day = [r for r in evidence if r['tool'] in DAY_TOOLS]   # the day's totals: its ledger (#164) and its KPI row (#177)
    daily = [r for r in evidence if r['tool'] not in period_tools and r['tool'] not in DAY_TOOLS]
    day_total = next((r for r in day if r['tool'] == 'get_day_dollars'), None)   # the day's ledger leads its card (issue #164)
    lines = SemanticAnswer(semantic, context, lead if intent == 'semantic' else None).sections() if semantic else []
    if period:
        own = intent.startswith('period_')
        lines += PeriodAnswer(intent if own else infer_period(period), period, context, inferred=not own, lead=lead).sections()
    if daily:
        own = not intent.startswith('period_') and intent != 'model'
        lines += DailyAnswer(intent if own else infer_daily(daily), daily, context, inferred=not own, day_total=day_total, day=day).sections()
    return order(lines)


def order(lines):
    """One headline, first: a second answer's headline (a mixed analyst plan) reads as a bullet-free line."""
    seen = False
    out = []
    for line in lines:
        if not line.startswith('- ') and '**' in line:
            if seen:
                line = BOLD.sub(r'\1', line)
            seen = True
        out.append(line)
    looks = [i for i, line in enumerate(out) if line == LOOK]
    if len(looks) > 1:   # one where-to-look list, at the end
        keep, block = [], []
        i = 0
        while i < len(out):
            if out[i] == LOOK:
                i += 1
                while i < len(out) and out[i].startswith('- ') and LOOK_QUESTION.search(out[i]):
                    if out[i] not in block:
                        block.append(out[i])
                    i += 1
                continue
            keep.append(out[i])
            i += 1
        out = keep + [LOOK, *block[:3]]
    return out


def infer_daily(evidence):
    tools = {r['tool'] for r in evidence}
    for tool, intent in (('get_shift_dollars', 'dollars'), ('get_shift_overview', 'summary'), ('get_setup_matrix', 'matrix'), ('get_order_matrix', 'orders'),
                         ('get_rankings', 'ranking'), ('get_quality_breakdown', 'quality')):
        if tool in tools:
            return intent
    if {'get_downtime_breakdown', 'get_wet_end_performance'} <= tools:
        return 'overview'
    if 'get_downtime_breakdown' in tools:
        return 'downtime'
    if 'get_wet_end_performance' in tools or 'get_shift_kpis' in tools:
        return 'speed'
    return 'notes'


def infer_period(evidence):
    tools = {r['tool'] for r in evidence}
    kpis = tools & {'get_period_kpis', 'compare_periods'}
    for tool, intent in (('get_downtime_review', 'period_review'), ('get_opportunities', 'period_money'), ('get_speed_variance', 'period_speedvar'),
                         ('get_speed_opportunity', 'period_speed_opportunity'), ('get_overrun', 'period_overrun'),
                         ('get_rollstock', 'period_rollstock'), ('get_trend', 'period_trend')):
        if tool in tools:
            return intent
    if 'get_grade_totals' in tools:
        speed = any(r['data'].get('measure') == 'speed' for r in evidence if r['tool'] == 'get_grade_totals')
        return 'period_speed' if speed else 'period_grade'
    if kpis and tools & {'get_downtime_pareto', 'get_waste_breakdown'}:
        return 'period_overview'
    if kpis:
        return 'period_compare'
    for tool, intent in (('get_downtime_pareto', 'period_pareto'), ('get_waste_breakdown', 'period_waste'),
                         ('get_stops_profile', 'period_stops')):
        if tool in tools:
            return intent
    return 'period_compare'


def group(evidence):
    """Results by shift, in the order the evidence names them; a tool's later results are kept in a list."""
    shifts = {}
    for result in evidence:
        tools = shifts.setdefault(result['data']['shift'], {})
        tools.setdefault(result['tool'], result)
        tools.setdefault('all:' + result['tool'], []).append(result)
    return shifts


def rank_words(count, incomplete, low=True):
    if count < 2:
        return ''
    word = ('lower' if low else 'higher') if count == 2 else ('lowest' if low else 'highest')
    return f', the {word} of the {WORDS.get(count, "")}{" complete" if incomplete else ""} shifts'.replace('the  ', 'the ')


# ------------------------------------------------------------------ the production day (daily tools)

class DailyAnswer:
    """One shift's answer (the focus), with a bullet per other shift when several are in the scope."""
    # intent -> (row field the focus is chosen by, lowest first?) ; None: the first shift
    FOCUS = {'overview': ('speed_to_target_pct', True), 'speed': ('speed_to_target_pct', True),
             'summary': ('speed_to_target_pct', True), 'compare': ('speed_to_target_pct', True),
             'downtime': ('downtime_pct', False), 'quality': ('dry_end_pct', False)}
    # The tools each shape reads for its focus shift; any other result there (an analyst's own plan) still gets
    # its own finding, so nothing the evidence holds drops out of the answer. Notes are always listed (all_notes).
    KPIS = 'get_shift_kpis'
    USES = {'overview': {KPIS, 'get_downtime_breakdown', 'get_wet_end_performance'}, 'speed': {KPIS, 'get_wet_end_performance'},
            'downtime': {KPIS, 'get_downtime_breakdown'}, 'quality': {KPIS, 'get_quality_breakdown'},
            'matrix': {KPIS, 'get_setup_matrix'}, 'notes': {KPIS}, 'orders': {KPIS, 'get_order_matrix'},
            'ranking': {KPIS, 'get_rankings'}, 'summary': {'get_shift_overview'}, 'dollars': {'get_shift_dollars'},
            'compare': {KPIS, 'get_downtime_breakdown', 'get_wet_end_performance'}}

    # The intents whose card under All leads with the day, all shifts together (issue #177, the owner's ruling of
    # 2026-11-15), and the day total each reads (agent.DAY_LEAD_INTENTS). The money card's day ledger is #164's (day_dollars).
    DAY_LEAD = {'summary': 'get_day_kpis', 'overview': 'get_day_kpis', 'speed': 'get_day_kpis', 'quality': 'get_day_kpis',
                'matrix': 'get_day_kpis', 'notes': 'get_day_kpis', 'orders': 'get_day_kpis'}

    def __init__(self, intent, evidence, context, inferred=False, day_total=None, day=()):
        self.intent, self.context, self.inferred, self.generic = intent, context, inferred, False
        self.day = {r['tool']: r for r in day}
        self.shifts = group(evidence)
        self.day_total = day_total
        self.incomplete = [s for s, tools in self.shifts.items()
                           if any(r['data']['coverage'] != 'complete' for k, r in tools.items() if not k.startswith('all:'))]
        self.complete = [s for s in self.shifts if s not in self.incomplete]
        # Under All a question that names no shift: all three shifts are in the scope, so the card is the day's (#177).
        # A question naming two shifts keeps its first shift's lead (the owner has ruled on the whole day only).
        self.whole_day = context.scope == 'day' and sorted(self.shifts) == [1, 2, 3] and len(self.complete) > 1

    def suffix(self, shift):
        """The words that point a where-to-look question at the focus shift when the scope is all shifts."""
        return f' for shift {shift}' if self.context.scope == 'day' and shift else ''

    def dsuffix(self, shift):
        """`suffix` for a downtime look, which also names the shift under one selected shift: a downtime question with no
        shift is the owner's default, all shifts (review of #111; on the selected day since the owner's scope ruling)."""
        return self.suffix(shift) or (' for this shift' if self.context.scope == 'shift' else '')

    @staticmethod
    def kpis(tools):
        result = tools.get('get_shift_kpis') or tools.get('get_shift_overview')
        return result, (result['data']['rows'][0] if result and result['data']['rows'] else None)

    def kind_pct(self, tools):
        dt = tools.get('get_downtime_breakdown')
        kind = dt['arguments'].get('kind') if dt else None
        return {'Maintenance': 'maintenance_pct', 'Operator': 'operator_pct', 'Scheduled': 'pm_pct', 'PM': 'pm_pct'}.get(kind, 'op_maint_pct')

    def focus(self):
        if self.intent == 'ranking' and len(self.complete) > 1:
            # the shift whose first ranking leads: the lowest speed attainment, the most downtime or rejected area
            tops = [(r['data']['rows'][0]['value'], s, r['data'].get('metric')) for s in self.complete
                    for r in self.shifts[s].get('all:get_rankings', [])[:1] if r['data']['rows']]
            if tops:
                return (min if tops[0][2] == 'speed' else max)(tops)[1]
        field_low = self.FOCUS.get(self.intent)
        if not field_low or len(self.complete) < 2:
            return self.complete[0]
        field, low = field_low
        if self.intent == 'downtime':
            field = self.kind_pct(self.shifts[self.complete[0]])
        scored = [(self.kpis(self.shifts[s])[1], s) for s in self.complete]
        scored = [(row[field], s) for row, s in scored if row and row.get(field) is not None]
        if not scored or self.intent == 'compare':
            return self.complete[0]
        return (min if low else max)(scored)[1]

    def sections(self):
        lines = []
        for shift in self.incomplete:
            tools = self.shifts[shift]
            first = next(r for k, r in tools.items() if not k.startswith('all:') and r['data']['coverage'] != 'complete')
            lines.append(f'Shift {shift}: data incomplete; {len(first["data"]["excluded_records"])} excluded records. Do not rank its observed production totals.')
        if not self.complete:
            return lines
        if self.intent == 'dollars' and self.day_total and not self.inferred:
            return self.day_dollars(lines)
        focus = self.focus()
        shape = getattr(self, 'shape_' + self.intent, None) or self.shape_speed
        head, bullets, notes, looks = shape(focus)
        bullets += self.leftovers(focus)
        day = self.day_lead()
        if day:   # under All the day leads, all shifts together; each shift follows, the focus with its rank (#177)
            head = self.day_head(day)
            others = [b for s in self.complete for b in [self.other(s, ranked=s == focus)] if b]
        else:
            others = [] if self.intent == 'compare' else [b for s in self.complete if s != focus for b in [self.other(s)] if b]
        if self.inferred:   # an analyst's plan: every other shift's evidence is listed too
            others += [f'- Shift {s} · {b[2:]}' for s in self.complete if s != focus for b in self.leftovers(s, all_tools=True)]
        if others:   # several shifts: the focus shift's findings say whose they are
            bullets = [f'- Shift {focus} · {b[2:]}' if b.startswith('- ') and not b.startswith('- Shift ') else b for b in bullets]
        notes = list(dict.fromkeys(notes))   # two priced results name the same rates once
        out = [head, *others, *bullets, *lines, *self.all_notes(focus), *notes]   # the reported notes stay with the findings; caveats read under the charts
        if looks:
            out += [LOOK, *looks]
        return out

    def day_lead(self):
        """The day's total this card leads with under All (#177): the intent's day tool, when the scope holds several
        complete shifts and the offline planner ran it; None otherwise (one shift, an analyst's plan, a selected shift)."""
        tool = self.DAY_LEAD.get(self.intent)
        result = self.day.get(tool) if tool else None
        if not result or self.inferred or not self.whole_day:
            return None
        if tool == 'get_day_kpis' and not result['data']['rows']:
            return None
        return result

    @staticmethod
    def across(data):
        """` across the three shifts`, or the shifts a day total counted when one holds an excluded record (` across shifts 1
        and 3`): its `shifts` less its `excluded_shifts`."""
        counted = [x['shift'] for x in data.get('shifts', []) if x['shift'] not in (data.get('excluded_shifts') or [])]
        if counted == [1, 2, 3]:
            return ' across the three shifts'
        return ' across shifts ' + ' and '.join(str(x) for x in counted)

    def day_head(self, day):
        """The headline of the day (#177): the intent's measure over the day's row, its scope in the line."""
        row, where = day['data']['rows'][0], self.across(day['data'])
        down = 'of the day down' if where == ' across the three shifts' else f'of their {n(row["scheduled_minutes"])} scheduled minutes down'
        if self.intent == 'summary':
            return (f'**{f0(row["observed_lineal_ft"])} lineal ft**{where} at {f1(row["observed_shift_fpm"])} ft/min including downtime · '
                    f'{f1(row["speed_to_target_pct"])}% of grade target · {f2(row["downtime_pct"])}% {down} · '
                    f'{f2(row["dry_end_pct"])}% of yield rejected at the dry end {ref(day, 0)}')
        if self.intent == 'overview':
            return (f'**{f1(row["speed_to_target_pct"])}%** of grade target{where} · {f1(row["observed_shift_fpm"])} ft/min including downtime · '
                    f'{f2(row["downtime_pct"])}% {down} {ref(day, 0)}')
        if self.intent == 'quality':
            return f'**{f2(row["dry_end_pct"])}%** of yield rejected at the dry end{where}{band(row["dry_end_band_text"])} {ref(day, 0)}'
        if self.intent == 'matrix':   # each shift's line gives its paper changes; the day's distinct runs would not add up to them
            per = f' · {f0(row["lineal_per_setup"])} ft per setup' if row['lineal_per_setup'] is not None else ''
            return f'**{n(row["valid_setups"])}** dry-end setups{where}{per} {ref(day, 0)}'
        counts = {d['count']: (i, d) for i, d in enumerate(day['data'].get('details') or [])}
        if self.intent == 'notes' and 'stops' in counts:   # the day's stops: its detail, whose link opens them
            i, d = counts['stops']
            stops = d['stops']
            own = all(any(r.get('record_type') == 'Shift' for r in self.shifts[s]['get_shift_notes']['data']['rows'])
                      for s in self.complete if self.shifts[s].get('get_shift_notes'))
            noted = f', {n(d["stops_with_note"])} with a note' if stops else ''
            return (f'**{n(stops)}** stop{"" if stops == 1 else "s"}{where}{noted}' + (", and each shift's own note" if own else '') +
                    f' · synthetic and unverified: observations, not causes {ref(day, i, "detail")}')
        if self.intent == 'orders' and 'order_fragments' in counts:   # the day's order lanes: its detail, whose link opens them
            i, d = counts['order_fragments']
            return f'**{n(d["order_fragments"])}** order fragments{where} · demand repeats on continuing orders {ref(day, i, "detail")}'
        return f'**{f1(row["observed_shift_fpm"])} ft/min** including downtime{where} · {f1(row["speed_to_target_pct"])}% of grade target {ref(day, 0)}'

    def clause(self, focus, low=True):
        """`on shift 2, the lowest of the three shifts` when the scope holds several shifts; nothing for one.
        Put right after the figure the focus was chosen by, so the rank is said of the measure that was ranked."""
        return self.where(focus) + self.rank(low)

    def where(self, focus):
        return f' on shift {focus}' if self.context.scope == 'day' else ''

    def rank(self, low=True):
        return rank_words(len(self.complete), bool(self.incomplete), low) if self.context.scope == 'day' else ''

    def leftovers(self, shift, all_tools=False):
        """A finding for each result of the shift its shape did not read (an analyst's own plan); none offline."""
        if self.generic and not all_tools:
            return []
        used = set() if all_tools else self.USES.get(self.intent, set())
        out = []
        for key, results in self.shifts[shift].items():
            tool = key[4:] if key.startswith('all:') else None
            if tool is None or tool == 'get_shift_notes' or (all_tools and tool == 'get_shift_kpis'):
                continue   # notes are always listed; another shift's own bullet already states its KPIs
            if tool == 'get_rankings':   # one finding set covers every ranking of the shift
                results = [] if tool in used else results[:1]
            elif tool in used:
                results = results[1:]   # the shape read the first; a repeated call (by place after by reason) keeps its own
            for result in results:
                out += self.findings_of(result, self.shifts[shift])[0]
        return out

    def all_notes(self, focus):
        """Reported notes of every complete shift (the client folds them into one disclosure)."""
        lines = []
        for shift in [focus, *[s for s in self.complete if s != focus]]:
            notes = self.shifts[shift].get('get_shift_notes')
            if notes:
                lines += [f'Shift {shift}, {row["record_id"]} - reported note (synthetic, unverified): {row["notes"] or "No note recorded"}'
                          for row in notes['data']['rows']]
        return lines

    # ---- one bullet for a shift that is not the focus
    def other(self, shift, ranked=False):
        """A shift's own line on a card of several shifts; `ranked`: the focus shift's line under a day headline (#177),
        which says the rank the focus was chosen by, right after the figure it was chosen by."""
        tools = self.shifts[shift]
        k, row = self.kpis(tools)
        rank = (lambda low=True: self.rank(low)) if ranked else (lambda low=True: '')
        if self.intent in ('overview', 'speed', 'summary') and row:
            return bullet(f'Shift {shift}: **{f1(row["speed_to_target_pct"])}%** of grade target{rank()} · {f1(row["observed_shift_fpm"])} ft/min including downtime', k, 0)
        if self.intent == 'downtime' and row:
            field = self.kind_pct(tools)
            words = {'op_maint_pct': 'maintenance and operator', 'pm_pct': 'planned maintenance'}.get(field, field[:-4])
            return bullet(f'Shift {shift}: **{f2(row[field])}%** of the shift in {words} downtime{band(row.get(field[:-4] + "_band_text"))}', k, 0)
        if self.intent == 'quality' and row:
            return bullet(f'Shift {shift}: **{f2(row["dry_end_pct"])}%** of yield rejected at the dry end{rank(False)}{band(row["dry_end_band_text"])}', k, 0)
        if self.intent == 'matrix' and row:
            return bullet(f'Shift {shift}: **{n(row["valid_setups"])}** dry-end setups · {n(row["paper_changes"])} paper changes', k, 0)
        if self.intent == 'notes' and tools.get('get_shift_notes'):
            return bullet(f'Shift {shift}: {notes_count(tools["get_shift_notes"])}', tools['get_shift_notes'])
        if self.intent == 'orders' and tools.get('get_order_matrix'):
            return bullet(f'Shift {shift}: **{len(tools["get_order_matrix"]["data"]["rows"])}** order fragments', tools['get_order_matrix'])
        if self.intent == 'ranking':
            ranking = next((r for r in tools.get('all:get_rankings', []) if r['data']['rows']), None)
            return self.ranked(ranking, 0, prefix=f'Shift {shift}, ') if ranking else None
        if self.intent == 'dollars' and tools.get('get_shift_dollars'):
            d = tools['get_shift_dollars']
            return bullet(f'Shift {shift}: **{money(d["data"]["total_usd"])}** above standard', d)
        return None

    # ---- findings shared by several shapes
    @staticmethod
    def largest_reason(dt, prefix=''):
        """The shift's largest unplanned downtime reason: planned maintenance (scheduled time, #101) and a power outage
        (external, the owner on PR #111) never lead, as in the Pareto; on a shift that holds nothing else the largest is
        named with its mark."""
        rows = dt['data']['rows']
        apart = lambda r: bool(r.get('scheduled') or r.get('external'))
        i = argmax([r if not apart(r) else {**r, 'down_minutes': None} for r in rows], 'down_minutes')
        if i is not None:
            whole = argmax(rows, 'down_minutes')
            noun = {'reason': 'reasons', 'place': 'places', 'kind': 'kinds'}.get(dt['arguments'].get('group_by', 'reason'), 'reasons')
            rank = ('the largest unplanned reason' if whole != i else
                    f'the largest of {len(rows)} {noun}' if len(rows) > 1 else f'the only one of the {noun}')
            return bullet(f'{prefix}{rows[i]["category"]}: **{f2(rows[i]["down_minutes"])} min** of recorded downtime, {rank}{priced(rows[i])}', dt, i)
        i = argmax(rows, 'down_minutes')
        if i is None:
            return None
        mark = 'scheduled time, not an unplanned loss' if rows[i].get('scheduled') else 'external, not controllable'
        return bullet(f'{prefix}{stop_label(rows[i]["category"])}: **{f2(rows[i]["down_minutes"])} min** of recorded downtime, the only downtime · {mark}', dt, i)

    @staticmethod
    def slowest_run(we, prefix=''):
        rows = we['data']['rows']
        i = argmin(rows, 'speed_to_target_pct')
        if i is None:
            return None, None
        r = rows[i]
        rank = f'the slowest of {len(rows)} runs' if len(rows) > 1 else 'the only run'
        return bullet(f'{prefix}{r["wet_end_id"]} ({r["grade"]}): **{f1(r["speed_to_target_pct"])}%** of its {f0(r["target_fpm"])} ft/min grade target, {rank}', we, i), r

    @staticmethod
    def closest_run(we):
        rows = we['data']['rows']
        i = argmax(rows, 'speed_to_target_pct')
        if i is None or len(rows) < 2:
            return None
        r = rows[i]
        return bullet(f'{r["wet_end_id"]} ({r["grade"]}): **{f1(r["speed_to_target_pct"])}%** of its {f0(r["target_fpm"])} ft/min grade target, the highest of {len(rows)} runs', we, i)

    @staticmethod
    def below(we):
        rows = we['data']['rows']
        if not rows:
            return None
        below = sum(r['actual_fpm'] < r['target_fpm'] for r in rows)
        return bullet(f'Wet-end runs below their grade target: **{below}** of {len(rows)}', we)

    @staticmethod
    def under_baseline(we):
        """Runs under their grade's sustained speed over the trailing year (issue #101); none on a fixture day."""
        data = we['data']
        if data.get('runs_under_baseline') is None or not data['rows']:
            return None
        return bullet(f"Runs under their grade's trailing-year running speed: **{n(data['runs_under_baseline'])}** of {len(data['rows'])}", we)

    @staticmethod
    def kind_split(k, row):
        """The larger of maintenance and operator downtime against its target (targets.json), the other beside it."""
        pairs = [('Operator', row['operator_pct'], 'maintenance', row['maintenance_pct']),
                 ('Maintenance', row['maintenance_pct'], 'operator', row['operator_pct'])]
        lead, value, other, other_value = max(pairs, key=lambda p: p[1])
        target = targets.BANDS[lead.lower()]['target']
        return bullet(f'{lead} downtime: **{f2(value)}%** of the shift, {side(value, target, "over", "under")} the {targets.pct(target)} target · '
                      f'{other} {f2(other_value)}%', k, 0)

    def ranked(self, ranking, i, prefix=''):
        r = ranking['data']['rows'][i]
        metric = ranking['data'].get('metric')
        value = f'{f1(r["value"])}% of target' if metric == 'speed' else f'{f2(r["value"])} min' if metric == 'downtime' else f'{f1(r["value"])} sq ft'
        return bullet(f'{prefix}{r["rank"]}. {r["item"]}: **{value}**', ranking, i)

    # ---- shapes: (headline, bullets, caveat lines, where-to-look lines) for the focus shift
    def shape_overview(self, s):
        tools = self.shifts[s]
        k, row = self.kpis(tools)
        if not row:
            return self.shape_generic(s)
        head = (f'**{f1(row["speed_to_target_pct"])}%** of grade target{self.clause(s)} · {f1(row["observed_shift_fpm"])} ft/min '
                f'including downtime · {f2(row["downtime_pct"])}% of the shift down {ref(k, 0)}')
        bullets, looks, slow = [], [], None
        dt, we = tools.get('get_downtime_breakdown'), tools.get('get_wet_end_performance')
        if dt:
            bullets.append(self.largest_reason(dt))
        if we:
            line, slow = self.slowest_run(we)
            bullets += [line, self.below(we)]
        bullets.append(self.kind_split(k, row))
        if slow:
            looks.append(look(f'The setups on {slow["wet_end_id"]}, the slowest run, with their stops and rejects', f'Show the setup matrix{self.suffix(s)}'))
        if dt:
            looks.append(self.regroup(dt, s))
        if row.get('dry_end_band') in ('over target', 'flag'):
            looks.append(look(f'The dry-end rejects by reason, {row["dry_end_band_text"]}', f'Show dry-end rejects by reason{self.suffix(s)}'))
        notes = self.priced_notes(dt, 'down_minutes', 'category') if dt else []
        return head, [b for b in bullets if b], notes, looks

    @staticmethod
    def priced_notes(result, key, label):
        """The money notes of a priced daily result, its formula shown for the row with the most of `key`."""
        rows = result['data']['rows']
        i = argmax(rows, key)
        return money_notes(result, rows[i] if i is not None else None, label, formula=False)

    def regroup(self, dt, s):
        if dt['arguments'].get('group_by', 'reason') == 'reason':
            return look('The same stops by equipment, where on the line each minute was recorded', f'Show downtime by equipment{self.suffix(s)}')
        return look('The same stops by recorded reason', f'Show downtime by reason{self.dsuffix(s)}')

    def shape_speed(self, s):
        tools = self.shifts[s]
        k, row = self.kpis(tools)
        if not row:
            return self.shape_generic(s)
        head = f'**{f1(row["observed_shift_fpm"])} ft/min** including downtime{self.where(s)} · {f1(row["speed_to_target_pct"])}% of grade target{self.rank()} {ref(k, 0)}'
        bullets, looks = [], []
        we = tools.get('get_wet_end_performance')
        slow = None
        if we:
            line, slow = self.slowest_run(we)
            bullets += [line, self.closest_run(we), self.below(we), self.under_baseline(we)]
        bullets.append(bullet(f'Lineal feet: **{f0(row["observed_lineal_ft"])}** over {n(row["valid_setups"])} setups and {n(row["paper_changes"])} paper changes', k, 0))
        if slow:
            looks.append(look(f'The setups on {slow["wet_end_id"]}, the slowest run', f'Show the setup matrix{self.suffix(s)}'))
        looks.append(look('The downtime inside the elapsed time, by reason', f'Show the downtime breakdown{self.dsuffix(s)}'))
        return head, [b for b in bullets if b], [], looks

    def shape_downtime(self, s):
        tools = self.shifts[s]
        k, row = self.kpis(tools)
        dt = tools.get('get_downtime_breakdown')
        if not row or not dt:
            return self.shape_generic(s)
        kind = dt['arguments'].get('kind')
        if kind in ('Maintenance', 'Operator'):
            key = kind.lower()
            head = f'**{f2(row[key + "_pct"])}%** of the shift in {key} downtime{self.clause(s, low=False)}{band(row[key + "_band_text"])} {ref(k, 0)}'
        elif kind in ('Scheduled', 'PM'):
            head = f'**{f2(row["pm_pct"])}%** of the shift in planned maintenance (scheduled){self.clause(s, low=False)} {ref(k, 0)}'
        else:
            # The owner's rule (issue #101): maintenance and operator downtime lead, each against its band;
            # planned maintenance is scheduled time and stays out of the figure.
            head = (f'**{f2(row["op_maint_pct"])}%** of the shift in maintenance and operator downtime{self.clause(s, low=False)}{band(row["op_maint_band_text"])} · '
                    f'maintenance {f2(row["maintenance_pct"])}%, {row["maintenance_band_text"]} · operator {f2(row["operator_pct"])}%, {row["operator_band_text"]} {ref(k, 0)}')
        rows = dt['data']['rows']
        # Ranked by downtime % of the shift (the tool's order), stop count and minutes per stop beside; planned maintenance last.
        bullets = [bullet(f'{stop_label(r["category"])}: **{f2(r["shift_percent"])}%** of the shift · {f2(r["down_minutes"])} min over {stops_text(r["stops"])}, '
                          f'{f2(r["minutes_per_stop"])} min per stop' + (' · scheduled time, not ranked' if r.get('scheduled') else
                                                                          ' · external, not controllable' if r.get('external') else '') + priced(r), dt, i)
                   for i, r in enumerate(rows)]
        flags = [line for shift in [s, *[x for x in self.complete if x != s]] for d in [self.shifts[shift].get('get_downtime_breakdown')]
                 if d and d['data'].get('flags') for line in flag_lines(d, d['data']['flags'])]
        if flags:   # a flag pulls in the shift: who to ask, and how often the same reason crossed its band
            bullets = with_flags(bullets, flags)
        notes = (self.priced_notes(dt, 'down_minutes', 'category') if rows else ['No recorded stops in this filter.'])
        looks = [look('The reported notes on those stops (synthetic, unverified)', f'Show the shift notes{self.suffix(s)}'),
                 look('The stop minutes allocated to each setup', f'Show the setup matrix{self.suffix(s)}'), self.regroup(dt, s)]
        return head, bullets, notes, looks

    def shape_quality(self, s):
        tools = self.shifts[s]
        k, row = self.kpis(tools)
        q = tools.get('get_quality_breakdown')
        if not row or not q:
            return self.shape_generic(s)
        de = row['dry_end_pct']
        head = f'**{f2(de)}%** of yield rejected at the dry end{self.clause(s, low=False)}{band(row["dry_end_band_text"])} {ref(k, 0)}'
        bullets = [bullet(f'{r["reason"]}: **{f1(r["rejected_sqft"])} sq ft**{priced(r)}', q, i) for i, r in enumerate(q['data']['rows'])]
        notes = self.priced_notes(q, 'rejected_sqft', 'reason') if bullets else ['No dry-end rejects recorded.']
        details = q['data'].get('details') or []
        if details:
            bullets += ['Reported sub-reasons'] + [bullet(f'{d["detail"]} ({d["reason"].lower()}): **{f1(d["rejected_sqft"])} sq ft**', q, i, 'detail')
                                                   for i, d in enumerate(details)]
        looks = [look('The rejected area setup by setup', f'Show the setup matrix{self.suffix(s)}'),
                 look('The shift and downtime notes (synthetic, unverified)', f'Show the shift notes{self.suffix(s)}')]
        return head, bullets, notes, looks

    def shape_matrix(self, s):
        tools = self.shifts[s]
        k, row = self.kpis(tools)
        m = tools.get('get_setup_matrix')
        if not row:
            return self.shape_generic(s)
        head = (f'**{n(row["valid_setups"])}** dry-end setups{self.clause(s, low=False).split(",")[0]} · {n(row["paper_changes"])} paper changes · '
                f'{f0(row["lineal_per_setup"])} ft per setup {ref(k, 0)}' if row['lineal_per_setup'] is not None else
                f'**{n(row["valid_setups"])}** dry-end setups{self.clause(s, low=False).split(",")[0]} {ref(k, 0)}')
        bullets, notes = [], []
        if m and m['data']['rows']:
            rows = m['data']['rows']
            i = argmin(rows, 'speed_to_target_pct')
            if i is not None:
                r = rows[i]
                bullets.append(bullet(f'{r["setup_id"]} ({r["grade"]} on {r["wet_end_id"]}): **{f1(r["speed_to_target_pct"])}%** of grade target, the slowest of {len(rows)} setups', m, i))
            i = argmax(rows, 'down_minutes')
            if i is not None and rows[i]['down_minutes'] > 0:
                r = rows[i]
                bullets.append(bullet(f'{r["setup_id"]}: **{f2(r["down_minutes"])} min** of allocated stops over {r["stop_count"]} stops, the most of any setup', m, i))
            i = argmax(rows, 'rejected_sqft')
            if i is not None and rows[i]['rejected_sqft'] > 0:
                r = rows[i]
                bullets.append(bullet(f'{r["setup_id"]}: **{f1(r["rejected_sqft"])} sq ft** rejected, the most of any setup', m, i))
            notes.append('Stop minutes are allocated by interval overlap; a stop spanning two setups appears in both stop counts.')
        bullets.append(bullet(f'Setups above the {targets.pct(targets.TRIM_FLAG_PCT)} trim flag: **{n(row["setups_above_trim_target"])}** of {n(row["valid_setups"])}', k, 0))
        looks = [look('The downtime behind the allocated stop minutes, by reason', f'Show the downtime breakdown{self.dsuffix(s)}'),
                 look('The rejected area by reason', f'Show dry-end rejects by reason{self.suffix(s)}')]
        return head, bullets, notes, looks

    def shape_notes(self, s):
        tools = self.shifts[s]
        notes = tools.get('get_shift_notes')
        if not notes:
            return self.shape_generic(s)
        head = f'{notes_count(notes, self.clause(s, low=False).split(",")[0])} · synthetic and unverified: observations, not causes {ref(notes)}'
        looks = [look('The downtime those stops add up to, by reason', f'Show the downtime breakdown{self.dsuffix(s)}'),
                 look('Each setup with its stops and rejects', f'Show the setup matrix{self.suffix(s)}')]
        return head, [], [], looks

    def shape_orders(self, s):
        tools = self.shifts[s]
        orders = tools.get('get_order_matrix')
        if not orders:
            return self.shape_generic(s)
        head = f'**{len(orders["data"]["rows"])}** order fragments{self.clause(s, low=False).split(",")[0]} · demand repeats on continuing orders {ref(orders)}'
        notes = ['Requested and planned quantities repeat on continuing orders; sum produced sheets only. Remaining demand carries across shifts.',
                 'Produced sheets include rejects; accepted delivery and replacement scheduling are not modeled.']
        looks = [look('The setups those orders ran on', f'Show the setup matrix{self.suffix(s)}'),
                 look('The downtime between those orders, by reason', f'Show the downtime breakdown{self.dsuffix(s)}')]
        return head, [], notes, looks

    def shape_ranking(self, s):
        tools = self.shifts[s]
        rankings = tools.get('all:get_rankings', [])
        first = next((r for r in rankings if r['data']['rows']), None)
        if not first:
            return self.shape_generic(s)
        r0, metric = first['data']['rows'][0], first['data'].get('metric')
        # under All the day's extreme across its shifts, the scope in the line and the shift on the findings (#177)
        where, scope = ('', self.across({'shifts': [{'shift': x} for x in sorted(self.complete)]})) if self.whole_day else \
            (self.clause(s, low=False).split(',')[0], '')
        head = (f'**{f1(r0["value"])}%** of target on {r0["item"]}{where}, the lowest speed attainment{scope} {ref(first, 0)}' if metric == 'speed' else
                f'**{f2(r0["value"])} min** at {r0["item"]}{where}, the most downtime{scope} {ref(first, 0)}' if metric == 'downtime' else
                f'**{f1(r0["value"])} sq ft** of {r0["item"]}{where}, the most rejected area{scope} {ref(first, 0)}')
        bullets = []
        for ranking in rankings:
            if ranking['data']['rows']:
                bullets.append(RANK_LABELS.get(ranking['data'].get('metric'), 'Ranking'))
                bullets += [self.ranked(ranking, i) for i in range(len(ranking['data']['rows']))]
        looks = [look('The setups behind the ranked losses', f'Show the setup matrix{self.suffix(s)}'),
                 look('The reported notes on the stops (synthetic, unverified)', f'Show the shift notes{self.suffix(s)}')]
        return head, bullets, [], looks

    def shape_summary(self, s):
        tools = self.shifts[s]
        o = tools.get('get_shift_overview')
        if not o:
            return self.shape_overview(s)
        row = o['data']['rows'][0]
        head = (f'**{f0(row["observed_lineal_ft"])} lineal ft**{self.where(s)} at {f1(row["observed_shift_fpm"])} ft/min including downtime · '
                f'{f1(row["speed_to_target_pct"])}% of grade target{self.rank()} {ref(o, 0)}')
        bullets = []
        if row['largest_downtime_minutes']:
            kind = 'scheduled time, the only downtime' if row.get('largest_downtime_scheduled') else 'the largest unplanned downtime reason'
            bullets.append(bullet(f'{stop_label(row["largest_downtime_reason"])}: **{f2(row["largest_downtime_minutes"])} min**, {kind}', o, 0))
        if row['largest_reject_sqft']:
            bullets.append(bullet(f'{row["largest_reject_reason"]}: **{f1(row["largest_reject_sqft"])} sq ft**, the largest dry-end reject reason', o, 0))
        if row['wet_end_runs_observed']:
            bullets.append(bullet(f'Wet-end runs below their grade target: **{row["wet_end_runs_below_target"]}** of {row["wet_end_runs_observed"]}', o, 0))
        bullets.append(bullet(f'Downtime: **{f2(row["downtime_pct"])}%** of the shift · maintenance {f2(row["maintenance_pct"])}% · operator {f2(row["operator_pct"])}%', o, 0))
        bullets.append(bullet(f'Dry-end waste: **{f2(row["dry_end_pct"])}%** of the yield after trim and shear{band(row["dry_end_band_text"])}', o, 0))
        if row.get('estimated_good_sqft') is not None and row.get('changeover_sqft') is not None:
            # Good output is the saleable board: gross minus every recorded waste line, the subtraction on its own line
            # (owner, 2026-11-12); each loss is priced once, on its line in the shift's dollars.
            bullets.append(bullet(f'Good output: **{f0(row["estimated_good_sqft"])} sq ft** of {f0(row["gross_sqft"])} gross, after trim '
                                  f'{f0(row["trim_sqft"])}, shear {f0(row["shear_sqft"])}, dry-end {f0(row["reject_sqft"])}, changeover '
                                  f'rejects {f0(row["changeover_sqft"])}, waste boards {f0(row["waste_board_sqft"])} and planning / admin '
                                  f'{f0(row["admin_sqft"])} sq ft', o, 0))
        looks = [look('Each setup with its speed, stops and rejects', f'Show the setup matrix{self.suffix(s)}'),
                 look('The shift and downtime notes (synthetic, unverified)', f'Show the shift notes{self.suffix(s)}')]
        return head, bullets, [], looks

    def shape_compare(self, s):
        k, row = self.kpis(self.shifts[s])
        if not row:
            return self.shape_generic(s)
        # the fastest shift by elapsed speed, so the rank is said of the figure it was chosen by; every number on
        # the line is a value of its own row (the other shifts are bullets, each citing theirs)
        rated = [(self.kpis(self.shifts[o])[1]['observed_shift_fpm'], o) for o in self.complete if self.kpis(self.shifts[o])[1]]
        fast = max(rated)[1] if len(rated) > 1 else s
        k, row = self.kpis(self.shifts[fast])
        lead = f'Fastest: shift {fast} at ' if len(rated) > 1 else f'Shift {fast}: '
        head = f'{lead}**{f1(row["observed_shift_fpm"])} ft/min** including downtime · {f1(row["speed_to_target_pct"])}% of grade target {ref(k, 0)}'
        bullets = []
        for shift in self.complete:
            kk, rr = self.kpis(self.shifts[shift])
            if rr:
                bullets.append(bullet(f'Shift {shift}: **{f1(rr["speed_to_target_pct"])}%** of grade target · {f2(rr["downtime_pct"])}% of the shift down', kk, 0))
        lowest = DailyAnswer.focus_of(self, 'speed_to_target_pct')
        tools = self.shifts[lowest]
        prefix = f'Shift {lowest}, ' if len(self.complete) > 1 else ''
        if tools.get('get_downtime_breakdown'):
            bullets.append(self.largest_reason(tools['get_downtime_breakdown'], prefix))
        slow = None
        if tools.get('get_wet_end_performance'):
            line, slow = self.slowest_run(tools['get_wet_end_performance'], prefix)
            bullets.append(line)
        sfx = f' for shift {lowest}' if self.context.scope == 'day' else ''
        looks = []
        if slow:
            looks.append(look(f'The setups on {slow["wet_end_id"]}, the slowest run of shift {lowest}', f'Show the setup matrix{sfx}'))
        looks.append(look(f'The downtime of shift {lowest} by equipment', f'Show downtime by equipment{sfx}'))
        dt = tools.get('get_downtime_breakdown')
        return head, [b for b in bullets if b], self.priced_notes(dt, 'down_minutes', 'category') if dt else [], looks

    def shape_dollars(self, s):
        """One shift on the money ledger (get_shift_dollars, issue #164): its dollars above standard, the period to date it
        adds to and that period's rate a year, then the top three levers, the rest, and the rows shown apart."""
        d = self.shifts[s].get('get_shift_dollars')
        if not d:
            return self.shape_generic(s)
        data = d['data']
        head = f'**{money(shown(data, "total_usd"))}** above standard{self.where(s) or " this shift"}{ptd_clause(data)} {ref(d)}'
        looks = [look('The downtime behind the machine-time dollars, by reason', f'Show the downtime breakdown{self.dsuffix(s)}'),
                 look('The rejected area behind the dry-end dollars, by reason', f'Show dry-end rejects by reason{self.suffix(s)}')]
        return head, ledger_bullets(d), ledger_notes(d), looks

    def day_dollars(self, lines):
        """The production day on the money ledger (get_day_dollars, issue #164): the day's dollars above standard, the
        period to date and its rate a year, each shift's own dollars (which add to the day's), then the day's levers and
        the rows shown apart. The day's figure leads, never one shift's."""
        d, data = self.day_total, self.day_total['data']
        counted = [s for s in self.complete if 'get_shift_dollars' in self.shifts[s]]
        words = {2: 'the two', 3: 'the three'}.get(len(counted), f'the {len(counted)}')
        head = (f'**{money(shown(data, "total_usd"))}** above standard across {words}{" complete" if self.incomplete else ""} shifts'
                f'{ptd_clause(data)} {ref(d)}')
        # each shift's whole dollars, its cell's (cost_model.whole_dollars: the cell is the root): they add to the day's figure
        shifts = [bullet(f'Shift {s}: **{money(shown(self.shifts[s]["get_shift_dollars"]["data"], "total_usd"))}** above standard',
                         self.shifts[s]['get_shift_dollars']) for s in sorted(counted)]
        # where to look: the shift with the most downtime minutes and the one with the most dry-end rejects, all recorded
        # (quantities, so no rate moves them), each named so the question stays on this day's scope
        def most(keys):
            size = lambda s: sum(r['quantity'] for r in self.shifts[s]['get_shift_dollars']['data']['rows']
                                 if r.get('key') in keys and r.get('apart') in (None, 'at-standard'))
            return max(sorted(counted), key=size) if counted else self.complete[0]
        looks = [look('The downtime behind the machine-time dollars, by reason', f'Show the downtime breakdown{self.suffix(most(("operator", "maintenance")))}'),
                 look('The rejected area behind the dry-end dollars, by reason', f'Show dry-end rejects by reason{self.suffix(most(("dry_end",)))}')]
        notes = list(dict.fromkeys(ledger_notes(d)))
        out = [head, *shifts, *ledger_bullets(d), *lines, *self.all_notes(counted[0] if counted else self.complete[0]), *notes]
        return out + [LOOK, *looks]

    def focus_of(self, field):
        scored = [(self.kpis(self.shifts[s])[1] or {}).get(field) for s in self.complete]
        pairs = [(v, s) for v, s in zip(scored, self.complete) if v is not None]
        return min(pairs)[1] if pairs else self.complete[0]

    def findings_of(self, result, tools):
        """(bullets, caveats) for one result, whatever shape it falls in: the generic finding of each daily tool."""
        data, tool = result['data'], result['tool']
        if tool in ('get_shift_kpis', 'get_shift_overview') and data['rows']:
            row = data['rows'][0]
            return [bullet(f'Speed: **{f1(row["observed_shift_fpm"])} ft/min** including downtime · {f1(row["speed_to_target_pct"])}% of grade target', result, 0)], []
        if tool == 'get_downtime_breakdown':
            by = {'reason': '', 'place': ' at ', 'kind': ' of kind '}.get(result['arguments'].get('group_by', 'reason'), '')
            return [bullet(f'{by.strip().capitalize() + " " if by else ""}{stop_label(r["category"])}: **{f2(r["down_minutes"])} min** of recorded downtime, {f2(r["shift_percent"])}% of the shift{priced(r)}', result, i)
                    for i, r in enumerate(data['rows'])], self.priced_notes(result, 'down_minutes', 'category')
        if tool == 'get_wet_end_performance':
            return [b for b in (self.slowest_run(result)[0], self.below(result)) if b], []
        if tool == 'get_quality_breakdown':
            return [bullet(f'{r["reason"]}: **{f1(r["rejected_sqft"])} sq ft** rejected at the dry end{priced(r)}', result, i)
                    for i, r in enumerate(data['rows'])], self.priced_notes(result, 'rejected_sqft', 'reason')
        if tool == 'get_setup_matrix':
            return [bullet(f'Setup matrix: **{len(data["rows"])}** valid setups', result)], [
                'Stop minutes are allocated by interval overlap; a stop spanning two setups appears in both stop counts.']
        if tool == 'get_order_matrix':
            return [bullet(f'Order matrix: **{len(data["rows"])}** order fragments', result)], [
                'Requested and planned quantities repeat on continuing orders; sum produced sheets only.']
        if tool == 'get_rankings':
            return [self.ranked(r, 0) for r in tools.get('all:get_rankings', []) if r['data']['rows']], []
        if tool == 'get_shift_dollars':
            return [bullet(f'Above standard: **{money(shown(data, "total_usd"))}**{ptd_clause(data)}', result)], money_notes(result)
        return [], []

    def shape_generic(self, s):
        """Evidence a shape does not expect (an analyst's own plan): one finding per result, the first as the headline."""
        self.generic = True
        tools = self.shifts[s]
        bullets, notes = [], []
        for key, results in tools.items():
            if not key.startswith('all:') or key == 'all:get_shift_notes':
                continue
            for result in results[:1] if key == 'all:get_rankings' else results:   # every call, a repeated one too
                more, caveats = self.findings_of(result, tools)
                bullets += more
                notes += [c for c in caveats if c not in notes]
        if not bullets:
            return f'Shift {s}: no figures in this evidence.', [], notes, []
        return bullets[0][2:], bullets[1:], notes, []


# ------------------------------------------------------------------ a window of the record store (period tools)

def pval(value, unit=''):
    if value is None:
        return 'unavailable'
    if isinstance(value, int):
        return n(value)
    return f1(value) if unit in ('MSF', 'MSF/day', 'MSF per production day', 'ft', 'ft/min', 'ft/setup', 'ft/paper change') else f2(value)


def figure(value, unit):
    """(bold part, the rest): `3.26%` + ` of gross`, `601.2 ft/min` + ``."""
    text = pval(value, unit)
    if value is None:
        return text, ''
    if unit.startswith('%'):
        return text + '%', unit[1:]
    if unit in ('count', ''):
        return text, ''
    return f'{text} {unit}', ''


def signed(value, unit=''):
    if isinstance(value, int):
        return f'{value:+,}'
    return f'{value:+,.1f}' if pval(1.5, unit) == '1.5' else f'{value:+,.2f}'


def delta_clause(row):
    unit = row['unit']
    if row.get('delta') is not None:
        prev, rest = figure(row['previous'], unit)
        return f'{signed(row["delta"], unit)} vs {prev}{rest}, {row["change"]}'
    if row.get('previous') is not None:
        prev, rest = figure(row['previous'], unit)
        return f'previous {prev}{rest}'
    return 'previous unavailable'


def review_previous(row):
    """A review row's previous window: its percent of that window's scheduled minutes, or unavailable (never zero)."""
    if row.get('previous_pct_of_scheduled') is None:
        return 'previous unavailable'
    return f'previous {pval(row["previous_pct_of_scheduled"])}%'


def window_head(data):
    window, previous = data['window'], data.get('previous_window')
    scope = f'shift {data["shift"]}' if data['shift'] else 'all shifts'
    return (f'{window["label"]}, {scope}' + (f', versus {previous["label"]}' if previous else '') +
            f'. Window coverage: {window["coverage"]}' + (f'; previous {previous["coverage"]}' if previous else '') + '.')


def sentences(note):
    """A tool's note, one section per sentence, so no line runs past about forty words."""
    return [s for s in re.split(r'(?<=[.])\s+(?=[A-Z])', note or '') if s]


class PeriodAnswer:
    LEAD = {'period_compare': ('get_period_kpis', 'compare_periods'), 'period_overview': ('get_period_kpis', 'compare_periods'),
            'period_summary': ('get_period_kpis', 'compare_periods'), 'period_speed': ('get_grade_totals',),
            'period_grade': ('get_grade_totals',), 'period_pareto': ('get_downtime_pareto',), 'period_waste': ('get_waste_breakdown',),
            'period_stops': ('get_stops_profile',), 'period_trend': ('get_trend',), 'period_rollstock': ('get_rollstock',),
            'period_overrun': ('get_overrun',), 'period_speed_opportunity': ('get_speed_opportunity',),
            'period_money': ('get_opportunities',), 'period_speedvar': ('get_speed_variance',), 'period_review': ('get_downtime_review',),
            'period_quantity': ('get_period_kpis', 'get_downtime_review', 'get_downtime_pareto', 'get_overrun', 'get_grade_totals',
                                'get_waste_breakdown', 'get_stops_profile')}

    KPI_TOOLS = ('get_period_kpis', 'compare_periods')
    USES = {'period_overview': (*KPI_TOOLS, 'get_downtime_pareto', 'get_waste_breakdown'),
            'period_summary': (*KPI_TOOLS, 'get_downtime_pareto', 'get_waste_breakdown'), 'period_speed': (*KPI_TOOLS, 'get_grade_totals')}

    def __init__(self, intent, evidence, context, inferred=False, lead=None):
        self.intent = intent if intent in self.LEAD and (intent != 'period_quantity' or lead) else infer_period(evidence)
        self.context, self.evidence, self.inferred, self.lead = context, evidence, inferred, lead or {}
        self.shifts = group(evidence)

    def wp(self, data):
        """`this week` when the window is the selected day's week (month, 4-4-5 period); '' for a day; None otherwise."""
        window = data.get('window') or {}
        if window.get('period') == 'day' or 'start' not in window:
            return ''
        if not window['start'] <= self.context.production_day <= window['end']:
            return None
        return {'week': ' this week', 'month': ' this month', 'fiscal': ' this period', 'ytd': ' year to date'}.get(window['period'], '')

    def sfx(self, data):
        return f' for shift {data["shift"]}' if self.context.scope == 'day' and data.get('shift') else ''

    def sections(self):
        keys = list(self.shifts)
        lead_tools = self.LEAD[self.intent]
        focus = next((s for s in keys if any(t in self.shifts[s] for t in lead_tools)), keys[0])
        tools = self.shifts[focus]
        lead = next((tools[t] for t in lead_tools if t in tools), None)
        if lead is None:
            self.intent = infer_period([r for k, r in tools.items() if not k.startswith('all:')])
            lead = next(tools[t] for t in self.LEAD[self.intent] if t in tools)
        head, bullets, notes, looks = getattr(self, self.intent)(tools, lead)
        others, windows = [], [window_head(lead['data'])]
        for s in keys:
            if s == focus:
                continue
            other = next((self.shifts[s][t] for t in lead_tools if t in self.shifts[s]), None)
            if other:
                others.append(self.brief(other))
                windows.append(window_head(other['data']))   # each shift's window and coverage
        # any other result (an analyst's own plan, a repeated call) keeps its own finding: its headline, as a bullet
        used = set(self.USES.get(self.intent, lead_tools)) | set(lead_tools)
        for s in keys:
            if s != focus and not self.inferred:
                continue
            for key, results in self.shifts[s].items():
                if not key.startswith('all:'):
                    continue
                tool = key[4:]
                skip = 1 if (s == focus and tool in used) or (s != focus and tool in lead_tools) else 0
                for result in results[skip:]:
                    line = self.brief(result)
                    if line and line not in others:
                        bullets = [*bullets, line]
        if not self.whole(lead['data']):
            # the downtime review ranks on its own window's coverage, the previous window beside it (period_review): a complete
            # window whose previous one is outside the records is ranked, so it is not called incomplete
            own = lead['data'].get('window', {}).get('coverage') if lead['data'].get('tool') == 'get_downtime_review' else None
            if own != 'complete' and lead['tool'] == 'get_opportunities' and lead['data']['coverage'] == 'partial':
                # a window the records have not finished is to date, not withheld (issue #164): the ledger is its shifts so far
                w = lead['data']['window']
                notes = [f'The window is to date: {n(w["production_days_observed"])} of its {n(w["production_days_expected"])} production days are '
                         'in the records, and its dollars are those shifts\' so far, ranked as they stand.', *notes]
            elif own != 'complete':
                notes = [f'The window is incomplete (coverage {own or lead["data"]["coverage"]}): observed values only, and rankings are withheld.', *notes]
        notes = list(dict.fromkeys(notes))
        out = [head, *others, *[b for b in bullets if b], *dict.fromkeys(windows), *notes]
        looks = [x for x in looks if x]
        if looks:
            out += [LOOK, *looks]
        return out

    @staticmethod
    def whole(data):
        """A complete window: only then are its rows ranked (an incomplete one is observed values, never a ranking)."""
        return data.get('coverage') == 'complete'

    def where(self, data):
        """`on shift 2` for a window narrowed to a shift under the all-shift scope."""
        return f' on shift {data["shift"]}' if self.context.scope == 'day' and data.get('shift') else ''

    def brief(self, result):
        """One bullet for another shift's result of the lead tool."""
        data = result['data']
        label = f'Shift {data["shift"]}' if data.get('shift') else 'All shifts'
        if result['tool'] in ('get_period_kpis', 'compare_periods'):
            i, row = self.metric(result, 'volume_msf')
            return bullet(f'{label}: **{pval(row["current"], "MSF")} MSF** · {delta_clause(row)}', result, i)
        head = self.headline_of(result)
        return '- ' + label + ': ' + head.replace(self.where(data), '', 1) if head else None

    def headline_of(self, result):
        tools = {result['tool']: result}
        head = getattr(self, PeriodAnswer.intent_of(result))(tools, result)[0]
        return head

    @staticmethod
    def intent_of(result):
        return infer_period([result])

    @staticmethod
    def metric(result, key):
        for i, row in enumerate(result['data']['rows']):
            if row['metric'] == key:
                return i, row
        return None, None

    def kpi_bullet(self, result, key):
        i, row = self.metric(result, key)
        if row is None:
            return None
        fig, rest = figure(row['current'], row['unit'])
        return bullet(f'{row["label"]}: **{fig}**{rest} · {delta_clause(row)}{band(row.get("band_text"))}', result, i)

    def kpi_notes(self, data):
        notes = []
        if data.get('comparison', 'complete') != 'complete':
            notes.append('Deltas are withheld: a window is incomplete or unavailable. Missing days are not zero production.')
        if data.get('day_basis_note'):
            notes.append(data['day_basis_note'])
        return notes

    # ---- shapes: (headline, bullets, caveat lines, where-to-look lines)
    def period_compare(self, tools, k):
        data = k['data']
        key = 'msf_per_day' if data.get('equal_production_days') is False else 'volume_msf'
        i, row = self.metric(k, key)
        fig, rest = figure(row['current'], row['unit'])
        head = f'**{fig}**{rest}{self.where(data)} · {delta_clause(row)} {ref(k, i)}'
        bullets = [self.kpi_bullet(k, m) for m in ('speed_all_fpm', 'downtime_pct', 'minutes_per_stop', 'trim_pct', 'dry_end_pct', 'lineal_per_paper_change')]
        return head, bullets, self.kpi_notes(data), self.window_looks(data, ('pareto', 'waste', 'grade'))

    def period_overview(self, tools, k):
        data = k['data']
        i, row = self.metric(k, 'speed_all_fpm')
        head = f'**{pval(row["current"], "ft/min")} ft/min** with stops{self.where(data)} · {delta_clause(row)} {ref(k, i)}'
        return head, self.loss_bullets(tools, k), self.kpi_notes(data) + self.loss_notes(tools), self.window_looks(data, ('stops', 'grade', 'trend'))

    def period_summary(self, tools, k):
        data = k['data']
        i, vol = self.metric(k, 'volume_msf')
        head = f'**{pval(vol["current"], "MSF")} MSF** produced{self.where(data)} · {delta_clause(vol)} {ref(k, i)}'
        return head, [self.kpi_bullet(k, 'speed_all_fpm'), *self.loss_bullets(tools, k)], self.kpi_notes(data) + self.loss_notes(tools), self.window_looks(data, ('stops', 'grade', 'trend'))

    def loss_bullets(self, tools, k):
        bullets = []
        pareto, waste = tools.get('get_downtime_pareto'), tools.get('get_waste_breakdown')
        if pareto and pareto['data']['rows']:
            rows = pareto['data']['rows']
            i = pareto_lead(rows)
            r = rows[i]
            bullets.append(bullet(f'{stop_label(r["category"])}: **{pval(r["minutes"])} min** of downtime, {pval(r["share_pct"])}% of the window\'s minutes{priced(r)}', pareto, i))
        if waste:
            i, r = self.largest_waste(waste)
            if r:
                rank = ', the largest waste' if self.whole(waste['data']) else ''
                bullets.append(bullet(f'{r["label"]}: **{pval(r["pct_of_gross"])}%** of gross{rank} · {self.points(r)}{priced(r)}', waste, i))
        return bullets + [self.kpi_bullet(k, 'downtime_pct'), self.kpi_bullet(k, 'dry_end_pct')]

    def loss_notes(self, tools):
        """How a dollar is priced, for the rows the findings name (loss_bullets): the Pareto's largest unplanned reason
        and the largest waste, never a row the answer does not state."""
        notes = []
        pareto, waste = tools.get('get_downtime_pareto'), tools.get('get_waste_breakdown')
        if pareto and pareto['data']['rows']:
            notes += money_notes(pareto, pareto['data']['rows'][pareto_lead(pareto['data']['rows'])], 'category')
        if waste and waste['data']['rows']:
            i, r = self.largest_waste(waste)
            notes += money_notes(waste, r if r else waste['data']['rows'][0], 'label')
        return notes

    @staticmethod
    def largest_waste(waste):
        rows = [(r['pct_of_gross'], i) for i, r in enumerate(waste['data']['rows'])
                if r['category'] not in ('bale', 'unexplained', 'dry_end') and r['pct_of_gross'] is not None]
        if not rows:
            return None, None
        i = max(rows)[1]
        return i, waste['data']['rows'][i]

    @staticmethod
    def points(r):
        if r.get('previous_pct_of_gross') is None:
            return 'previous unavailable'
        return f'previous {pval(r["previous_pct_of_gross"])}%, {r["delta_pct_points"]:+.2f} points'

    def period_speed(self, tools, g):
        data, rows = g['data'], g['data']['rows']
        order = sorted((r['speed_to_target_pct'], i) for i, r in enumerate(rows) if r.get('speed_to_target_pct') is not None)
        k = tools.get('get_period_kpis') or tools.get('compare_periods')
        if k:
            j, run = self.metric(k, 'speed_run_fpm')
            head = f'**{pval(run["current"], "ft/min")} ft/min** without stops{self.where(data)} · {delta_clause(run)} {ref(k, j)}'
        elif order and self.whole(data):
            i = order[0][1]
            r = rows[i]
            head = f'Slowest: {r["grade"]} at **{f1(r["speed_run_fpm"])} ft/min**{self.where(data)} · {f1(r["speed_to_target_pct"])}% of its {f0(r["target_fpm"])} target {ref(g, i)}'
        elif order:
            head = f'**{len(rows)}** grades observed{self.where(data)} in an incomplete window · their speeds against target, not ranked {ref(g)}'
        else:
            head = f'No setups in this window{self.where(data)} {ref(g)}'
        shown = order[:3] if self.whole(data) else [(None, i) for i in range(len(rows))]   # an incomplete window is listed, never ranked
        bullets = ([self.kpi_bullet(k, 'speed_all_fpm')] if k else []) + [
            bullet(f'{rows[i]["grade"]}: **{f1(rows[i]["speed_run_fpm"])} ft/min** · {f1(rows[i]["speed_to_target_pct"])}% of target · {n(rows[i]["setups"])} setups', g, i)
            for _, i in shown]
        notes = (self.kpi_notes(k['data']) if k else []) + sentences(data.get('speed_note'))
        wp, sfx = self.wp(data), self.sfx(data)
        looks = []
        if order and self.whole(data):
            looks.append(look(f'{rows[order[0][1]]["grade"]} by web width, typical against best-fifth speed', f'Where is the speed opportunity{wp or ""}{sfx}?'))
        elif order:
            looks.append(look('Each grade by web width, typical against best-fifth speed', f'Where is the speed opportunity{wp or ""}{sfx}?'))
        looks.append(look('Running speed week by week', f'Trend of running speed over eight weeks{sfx}'))
        return head, bullets, notes, looks

    def period_grade(self, tools, g):
        data, rows = g['data'], g['data']['rows']
        head = f'**{f1(data["total_volume_msf"])} MSF**{self.where(data)} across {len(rows)} grades {ref(g)}'
        bullets = []
        for i, r in enumerate(rows):
            previous = f'{signed(r["delta_volume_msf"], "MSF")} vs {f1(r["previous_volume_msf"])} MSF' if r.get('previous_volume_msf') is not None else 'previous unavailable'
            stops = f' · {n(r["setup_stops"])} setup stops, {f2(r["downtime_pct_of_elapsed"])}% of its elapsed time' if r.get('downtime_pct_of_elapsed') is not None else ''
            bullets.append(bullet(f'{r["grade"]}: **{f1(r["volume_msf"])} MSF** · {f2(r["share_of_volume_pct"])}% of the volume · {previous}{stops}', g, i))
        return head, bullets, sentences(data.get('speed_note')), self.window_looks(data, ('speed', 'opportunity', 'rollstock'))

    def period_pareto(self, tools, p):
        data, rows = p['data'], p['data']['rows']
        minutes = data.get('measure', 'minutes') == 'minutes'
        noun = {'reason': 'reasons', 'place': 'places', 'kind': 'kinds'}.get(data.get('group_by'), 'reasons')
        # Planned maintenance is scheduled time (issue #101) and a power outage is external (PR #111): neither leads;
        # each is listed where the tool put it, marked.
        lead = pareto_lead(rows)
        if rows:
            r = rows[lead]
            fig = f'{pval(r["minutes"])} min' if minutes else f'{n(r["stops"])} stops'
            rank = (', the largest unplanned reason' if lead else f', the largest of {len(rows)} {noun}') if self.whole(data) else ''
            # the lead row is not repeated as a bullet, so its previous window rides on the headline as the bullets carry theirs
            before = f' · previous {pval(r["previous_minutes"])} min' if minutes and r.get('previous_minutes') is not None else ''
            head = (f'**{fig}** at {stop_label(r["category"])}{self.where(data)}{rank} · {pval(r["share_pct"])}% of the window\'s '
                    f'{"minutes" if minutes else "stops"}{before}{priced(r)} {ref(p, lead)}')
        else:
            head = f'No recorded stops in this window{self.where(data)} {ref(p)}'
        bullets = []
        for i, r in sorted(enumerate(rows), key=lambda x: (x[1]['category'] in PLANNED + EXTERNAL, x[1]['category'] in PLANNED, x[0])):   # external, then scheduled time, at the bottom
            if i == lead:
                continue
            fig = f'{pval(r["minutes"])} min' if minutes else f'{n(r["stops"])} stops'
            other = f'over {n(r["stops"])} stops' if minutes else f'· {pval(r["minutes"])} min'
            previous = f'previous {pval(r["previous_minutes"])} min' if r.get('previous_minutes') is not None else 'previous unavailable'
            planned = (' · scheduled time, not an unplanned loss' if r['category'] in PLANNED else
                       ' · external, not controllable' if r['category'] in EXTERNAL else '')
            bullets.append(bullet(f'{stop_label(r["category"])}: **{fig}** {other} · {pval(r["share_pct"])}%, cumulative {pval(r["cumulative_pct"])}% · {previous}{planned}{priced(r)}', p, i))
        notes = ['Recorded reasons are symptoms, not proven causes.'] + (money_notes(p, rows[lead], 'category') if rows else [])
        return head, bullets, notes, self.window_looks(data, ('stops', 'trend_downtime', 'waste'))

    def period_waste(self, tools, w):
        data, rows = w['data'], w['data']['rows']
        i, r = self.largest_waste(w)
        if r:
            rank = ', the largest waste' if self.whole(data) else ''
            head = f'**{pval(r["pct_of_gross"])}%** of gross in {r["label"].lower()}{self.where(data)}{rank} · {self.points(r)}{priced(r)}{band(r.get("band_text"))} {ref(w, i)}'
        else:
            head = f'No waste recorded in this window{self.where(data)} {ref(w)}'
        bullets = [bullet(f'{x["label"]}: **{pval(x["pct_of_yield"])}%** of the yield after trim and shear · {pval(x["pct_of_gross"])}% of gross · '
                          f'{f1(x["sqft"])} sq ft{priced(x)}{band(x.get("band_text"))}', w, j) if x['category'] == 'dry_end' else
                   bullet(f'{x["label"]}: **{pval(x["pct_of_gross"])}%** of gross · {f1(x["sqft"])} sq ft · {self.points(x)}{priced(x)}{band(x.get("band_text"))}', w, j)
                   for j, x in enumerate(rows) if j != i]
        if data.get('good_output_sqft') is not None:
            # Good output, the saleable board: gross minus every recorded waste line but the bale (owner, 2026-11-12)
            bullets.append(bullet(f'Good output: **{f1(data["good_output_sqft"])} sq ft**, {pval(data["good_output_pct"])}% of '
                                  f'{f1(data["gross_sqft"])} sq ft gross, after every recorded waste line above but the bale', w))
        details = data.get('details') or []
        if details:
            bullets += ['Dry-end by reported sub-reason'] + [
                bullet(f'{d["detail"]} ({d["reason"].lower()}): **{pval(d["share_of_dry_end_pct"])}%** of dry-end rejects · {f1(d["sqft"])} sq ft', w, j, 'detail')
                for j, d in enumerate(details)]
        notes = ['Bale is a scale reading; unexplained is bale minus every recorded waste line.']
        if details:
            notes.append('Sub-reasons are reported observations, not proven causes.')
        notes += money_notes(w, r, 'label') if r else []
        return head, bullets, notes, self.window_looks(data, ('trend_dry_end', 'grade', 'pareto'))

    def period_stops(self, tools, st):
        data, rows = st['data'], st['data']['rows']
        i = argmax(rows, 'stops')
        if i is not None:
            r = rows[i]
            rank = (f', the most of {len(rows)} production days' if len(rows) > 1 else ', the only production day') if self.whole(data) else ''
            head = f'**{n(r["stops"])} stops** on {r["production_day"]} ({r["weekday"]}){self.where(data)}{rank} · {pval(r["minutes"])} min {ref(st, i)}'
        else:
            head = f'No production days in this window{self.where(data)} {ref(st)}'
        profile = [(j, p) for j, p in enumerate(data.get('weekday_profile') or []) if p['days']]
        bullets = (['Weekday profile'] + [bullet(f'{p["weekday"]}: **{pval(p["stops_per_day"])} stops per day** · {pval(p["minutes_per_day"])} min per day over {n(p["days"])} day(s)', st, j, 'weekday')
                                          for j, p in profile]) if profile else []
        return head, bullets, [], self.window_looks(data, ('pareto', 'trend_stops'))

    def period_trend(self, tools, t):
        data, rows = t['data'], t['data']['rows']
        unit = data['unit']
        notes = []
        if data.get('missing_weeks'):
            notes.append('Weeks without records: ' + ', '.join(data['missing_weeks']) + '.')
        if not rows:
            return f'No weeks available for {data["metric"]} {ref(t)}', [], notes, []

        def value(r):
            fig, rest = figure(r['value'], unit)
            return f'**{fig}**{rest}' + (' (partial week)' if r['partial'] else '')
        last = len(rows) - 1
        head = (f'{value(rows[last])} in the week of {rows[last]["week_start"]}{self.where(data)}, the latest of {len(rows)} weeks of '
                f'{TREND_NAMES.get(data["metric"], data["metric"])}{band(rows[last].get("band_text"))} {ref(t, last)}')
        bullets, used = [], {last}
        among = '' if self.whole(data) else ' of the weeks with records'
        for label, i in (('the first week of the series', 0), ('the highest' + among, argmax(rows, 'value')), ('the lowest' + among, argmin(rows, 'value'))):
            if i is not None and i not in used:
                used.add(i)
                bullets.append(bullet(f'Week of {rows[i]["week_start"]}: {value(rows[i])}, {label}', t, i))
        metric = data['metric']
        kind = 'pareto' if metric in ('downtime_pct', 'stops', 'minutes_per_stop') else 'speed' if 'speed' in metric else \
            'grade' if metric in ('msf_per_day', 'lineal_per_setup', 'lineal_per_paper_change') else 'waste'
        sfx = self.sfx(data)
        sfx += ' on this shift' if self.context.scope == 'shift' and data.get('shift') else ''   # a number keeps a one-shift card's scope
        looks = {'pareto': [look('The downtime of the latest week by reason', f'Which downtime reason cost the most minutes this week{sfx}?')],
                 'speed': [look('The latest week by grade, against each grade target', f'Which grade is slowest against target this week{sfx}?')],
                 'grade': [look('The latest week by grade', f'Volume by grade this week{sfx}')],
                 'waste': [look('The latest week\'s waste by component and sub-reason', f'Waste breakdown this week{sfx}')]}[kind]
        sfx = self.sfx(data)
        looks.append(look('The latest week\'s KPIs against the week before', f'Compare this week to last{sfx}'))
        return head, bullets, notes, looks

    def period_rollstock(self, tools, r):
        data, rows = r['data'], r['data']['rows']
        head = f'**{f1(data["total_msf"])} MSF** of paper consumed{self.where(data)} · {f1(data["total_lineal_ft"])} ft over {n(data["paper_runs"])} paper runs {ref(r)}'
        bullets = []
        if data.get('previous_total_msf') is not None:
            bullets.append(bullet(f'Previous window: **{f1(data["previous_total_msf"])} MSF** · {f1(data["previous_total_lineal_ft"])} ft over {n(data["previous_paper_runs"])} paper runs · '
                                  f'{signed(data["delta_msf"], "MSF")} MSF this window', r))
        else:
            bullets.append(f'- Previous window unavailable {ref(r)}')
        order = sorted(((-x['msf'], i) for i, x in enumerate(rows) if x.get('msf') is not None))[:3]
        for _, i in order:
            x = rows[i]
            previous = f'previous {f1(x["previous_msf"])} MSF' if x.get('previous_msf') is not None else 'previous unavailable'
            bullets.append(bullet(f'{x["label"]}: **{f1(x["msf"])} MSF** · {f1(x["lineal_ft"])} ft over {n(x["paper_runs"])} runs · {previous}', r, i))
        notes = [f'{f1(data["lineal_per_run"])} ft per paper run.' if data.get('lineal_per_run') is not None else None,
                 *sentences(data.get('attribution_note')), *sentences(data.get('msf_note'))]
        return head, bullets, [x for x in notes if x], self.window_looks(data, ('grade', 'trend_volume'))

    def period_overrun(self, tools, o):
        data, rows = o['data'], o['data']['rows']
        total = next((i for i, x in enumerate(rows) if x['knife'] == 'all knives'), None)
        if total is not None:
            x = rows[total]
            head = (f'**{x["overrun_pct"] + 0.0:+.2f}%** of nominal cuts across all knives{self.where(data)} · {f1(x["lines_inside_band_pct"])}% of lines inside '
                    f'the band {ref(o, total)}')
        else:
            head = f'No customer lines in this window{self.where(data)} {ref(o)}'
        bullets = [bullet(f'{x["knife"]}: **{x["overrun_pct"] + 0.0:+.2f}%** of nominal cuts · {n(x["over_sheets"])} sheets over and {n(x["under_sheets"])} under · '
                          f'{f1(x["lines_inside_band_pct"])}% of lines inside the band', o, i) for i, x in enumerate(rows) if i != total]
        return head, bullets, sentences(data.get('band_note')), self.window_looks(data, ('grade', 'rollstock'))

    def period_speed_opportunity(self, tools, s):
        data, rows = s['data'], s['data']['rows']
        head = (f'**{f2(data["total_opportunity_hours"])} hours**{self.where(data)} if every cell ran at its best-fifth speed · '
                f'{n(data["excluded_short_setups"])} setups under {data["min_run_minutes"]:g} running minutes excluded {ref(s)}')
        order = sorted((-x['opportunity_hours'], i) for i, x in enumerate(rows) if x.get('opportunity_hours') is not None)[:3]
        if not self.whole(data):
            order = [(None, i) for i in range(len(rows))]   # an incomplete window is listed in the tool's order, never ranked
        bullets = []
        for _, i in order:
            x = rows[i]
            bullets.append(bullet(f'{x["label"]}: **{f2(x["opportunity_hours"])} hours** · typical {f1(x["typical_fpm"])} ft/min ({f1(x["typical_pct_of_target"])}% of target) '
                                  f'vs best fifth {f1(x["best_fifth_fpm"])} ({f1(x["best_fifth_pct_of_target"])}%) · dry-end {f2(x["best_fifth_dry_end_pct"])}% on the fast fifth '
                                  f'vs {f2(x["rest_dry_end_pct"])}% on the rest{priced(x)}', s, i))
        notes = []
        if data.get('thin_cells'):
            notes.append(f'{len(data["thin_cells"])} cells with fewer than {n(data["min_setups"])} setups are listed in the evidence but not ranked.')
        notes += sentences(data.get('method_note')) + sentences(data.get('temperature_note'))
        notes += money_notes(s, rows[order[0][1]], 'label') if order else []
        return head, bullets, notes, self.window_looks(data, ('speed', 'trend_speed'))

    def period_money(self, tools, o):
        """A window on the money ledger (get_opportunities, issue #164): its dollars above standard and the scope's period
        to date at this period's rate a year, then the top three levers, the rest and the rows shown apart. The supervisor
        and ownership lenses (issue #101) read the same ledger their way."""
        data = o['data']
        if data.get('lens') == 'supervisor':
            return self.money_supervisor(o)
        if data.get('lens') == 'ownership':
            return self.money_ownership(o)
        head = (f'**{money(shown(data, "total_usd"))}** above standard across {n(data["levers"])} levers{self.where(data)}'
                f'{self.year_clause(data, data.get("total_usd_per_year"))} {ref(o)}')
        return (head, ledger_bullets(o, yearly=True), previous_notes(data) + ledger_notes(o),
                self.window_looks(data, ('opportunity', 'pareto', 'waste')))

    @staticmethod
    def year_clause(data, year):
        """` · $789,949 a year at this period's rate, from 4-4-5 P2 and P3 to date, 23 production days`: a window's yearly
        figure is its scope's period to date, never the window's own (the owner's call 3 on issue #164)."""
        if data.get('ptd_label') is None:
            return ''
        days = f'{n(data["ptd_days"])} production day{"" if data["ptd_days"] == 1 else "s"}'
        if year is None:   # fewer than five production days to date: no yearly figure, and why (PR #168, item 2)
            return f' · {data["ptd_year_note"]}, from {data["ptd_label"]}' if data.get('ptd_year_note') else ''
        return f' · {money(year)}{year_words(data)}, from {data["ptd_label"]}, {days}'

    @staticmethod
    def dry_end_line(o):
        """The ownership lens's dry-end subtotal: bond, warp, misalignment, moisture and other are dry-end waste, the tag scrap
        (the owner, PR #111); its dollars are the lines beneath it added up, split at the dry-end band (issue #164): above
        standard is the dry-end lever's own figure. Each kind names its own cause on its line below, so the subtotal names none."""
        d = o['data']
        kinds = [r for r in d['rows'] if r.get('group') == 'dry_end']
        control = 'controllable' if all(r['control'] == 'controllable' for r in kinds) else 'partly controllable'
        over = f', {d["dry_end_over_records"]}' if d.get('dry_end_over_records') else ''
        return bullet(f'{d["dry_end_rank"]}. {d["dry_end_label"]}, the {n(d["dry_end_kinds"])} kinds below: **{money(shown(d, "dry_end_usd"))}** · '
                      f'{money(shown(d, "dry_end_at_standard_usd"))} at standard, {money(shown(d, "dry_end_above_standard_usd"))} above standard{over} · '
                      f'{pval(d["dry_end_pct_of_yield"])}% of the yield after trim and shear{band(d.get("dry_end_band_text"))} · '
                      f'{control}, each kind\'s cause below', o)

    def money_supervisor(self, o):
        """The supervisor lens: the controllable levers ranked, each its gap to its band; side trim (schedule-driven) after,
        with the rows shown apart."""
        data = o['data']
        head = (f'**{money(shown(data, "controllable_usd"))}** in controllable levers above standard across {n(data["controllable_levers"])} '
                f'levers{self.where(data)}{self.year_clause(data, data.get("controllable_usd_per_year"))} {ref(o)}')
        return (head, ledger_bullets(o, yearly=True, why=True), previous_notes(data) + ledger_notes(o),
                self.window_looks(data, ('pareto', 'waste', 'opportunity')))

    def money_ownership(self, o):
        """The ownership lens: the total cost of waste, side trim first (every owner asks what trim costs), each banded line
        split into its cost at standard and above standard, the levers' own figure (issue #164)."""
        data, rows = o['data'], o['data']['rows']
        trim = rows[0]
        year = f' · {money(trim["usd_per_year"])}{year_words(data)}' if trim.get('usd_per_year') is not None else ''
        over = f', {trim["over_records"]}' if trim.get('over_records') else ''
        # within forty words with the shifts over the band and a shift's own yearly figure (PR #168's fix round): the window is
        # the card's, and that above standard is the trim lever's own figure is the notes' (the lens's method note)
        head = (f'Side trim costs **{money(shown(trim))}**{self.where(data)} · {money(shown(trim, "at_standard_usd"))} at standard and '
                f'{money(shown(trim, "above_standard_usd"))} above standard{over}{year} · {pval(trim["pct_of_gross"])}% of gross'
                f'{band(trim.get("band_text"))} {ref(o, 0)}')
        bullets = []
        for i, r in enumerate(rows):
            if i == 0:
                continue
            if r.get('group') == 'dry_end' and rows[i - 1].get('group') != 'dry_end':
                bullets.append(self.dry_end_line(o))   # the tag scrap as one line, each kind beneath it (the owner, PR #111)
            bullets.append(self.ownership_line(o, i, r))
        bullets.append(bullet(f'All the waste recorded: **{money(shown(data, "total_usd"))}** across {len(rows)} kinds · '
                              f'{money(shown(data, "at_standard_usd"))} at standard, {money(shown(data, "above_standard_usd"))} above standard, '
                              f'{money(shown(data, "no_band_usd"))} with no band yet{self.year_clause(data, data.get("total_usd_per_year"))}', o))
        bullets += trim_by_shift_lines(o)
        notes = [x for x in [contribution(data)] if x] + sentences(data.get('method_note')) + [WHOLE_NOTE] + long_note(data) + money_notes(o, trim, 'lever')
        return head, bullets, notes, self.window_looks(data, ('trend_trim', 'waste', 'grade'))

    @staticmethod
    def ownership_line(o, i, r):
        """One waste line of the ownership lens: its total cost, split at its band when it has one."""
        split = (f' · {money(shown(r, "at_standard_usd"))} at standard, {money(shown(r, "above_standard_usd"))} above standard'
                 f'{", " + r["over_records"] if r.get("over_records") else ""}'
                 if r.get('above_standard_usd') is not None else '')
        year = f' · {money(r["usd_per_year"])}{year_words(o["data"])}' if r.get('usd_per_year') is not None else ''
        rank = f'{r["rank"]}. ' if r.get('rank') else ''
        return bullet(f'{rank}{r["lever"]}: **{money(shown(r))}**{split}{year} · {r["records"]} · {r["control"]}, {r["control_note"]}', o, i)

    def period_review(self, tools, r):
        """The owner's downtime answer (get_downtime_review, issue #101): maintenance and operator downtime against their
        bands, the reasons ranked by % of scheduled minutes with stops and minutes per stop, the flags with who to ask and
        how often the reason recurred; then external downtime (a power outage, not controllable) and planned maintenance
        (scheduled time), each apart."""
        data, rows = r['data'], r['data']['rows']
        where = self.where(data)
        if not data['scheduled_minutes']:
            return f'No shifts in this window{where} {ref(r)}', [], [], self.window_looks(data, ('pareto',))
        head = (f'**{pval(data["op_maint_pct"])}%** of scheduled minutes in maintenance and operator downtime{where}{band(data["op_maint_band_text"])} · '
                f'maintenance {pval(data["maintenance_pct"])}%, {data["maintenance_band_text"]} · operator {pval(data["operator_pct"])}%, '
                f'{data["operator_band_text"]} {ref(r)}')
        # An incomplete window is listed in the tool's order, never ranked; the previous window's coverage does not
        # touch the ranking of this one (it is the comparison beside it, as in the Pareto).
        whole = data['window']['coverage'] == 'complete'
        bullets = []
        for i, x in [(i, x) for i, x in enumerate(rows) if not (x['scheduled'] or x.get('external'))][:5]:   # the top five; the chart and table hold all
            bullets.append(bullet(f'{str(x["rank"]) + ". " if whole else ""}{x["reason"]}, {x["kind"].lower()}: '
                                  f'**{pval(x["pct_of_scheduled"])}%** of scheduled minutes · {pval(x["minutes"])} min over {stops_text(x["stops"])}, '
                                  f'{pval(x["minutes_per_stop"])} min per stop' + (band(x['band_text']) if x['band'] in ('over target', 'flag') else '') +
                                  f' · {review_previous(x)}', r, i))
        flags = flag_lines(r, data['flags'])
        if flags:   # a flag pulls in the shift: who to ask, and how often the same reason crossed its band
            bullets = with_flags(bullets, flags)
        if data.get('previous_op_maint_pct') is not None:   # the previous window of the same kind, beside (the owner, #111)
            bullets += ['The previous window'] + [bullet(
                f'**{pval(data["previous_op_maint_pct"])}%** of its scheduled minutes in maintenance and operator downtime · '
                f'maintenance {pval(data["previous_maintenance_pct"])}% · operator {pval(data["previous_operator_pct"])}%', r)]
        external = [(i, x) for i, x in enumerate(rows) if x.get('external')]
        if external:   # outside the plant (the owner, PR #111): in the downtime, never in a band or a flag
            bullets += ['External, not controllable'] + [
                bullet(f'{x["reason"]}: **{pval(x["minutes"])} min** over {stops_text(x["stops"])} · {pval(x["pct_of_scheduled"])}% of scheduled minutes · '
                       'external, outside the plant', r, i)
                for i, x in external]
        planned = [(i, x) for i, x in enumerate(rows) if x['scheduled']]
        if planned:
            bullets += ['Scheduled time, not ranked'] + [
                bullet(f'{stop_label(x["reason"])}: **{pval(x["minutes"])} min** over {stops_text(x["stops"])} · {pval(x["pct_of_scheduled"])}% of scheduled minutes', r, i)
                for i, x in planned]
        notes = sentences(data.get('method_note'))
        if data['flag_count'] > FIRST_FLAGS:
            notes.append(f'{n(data["flag_count"])} flags fired in this window, the largest first, each with its recurrence.')
        elif not data['flags']:
            notes.append('No shift is over its maintenance or operator band.')
        looks = []
        if data['flags'] and data['window'].get('period') == 'day' and self.context.period == 'day':
            f = data['flags'][0]
            looks.append(look(f'The reported notes on the stops of shift {f["shift"]} (synthetic, unverified)',
                              'Show the shift notes' + (f' for shift {f["shift"]}' if self.context.scope == 'day' else '')))
        looks += self.window_looks(data, ('pareto', 'stops', 'trend_downtime'))
        return head, bullets, notes, looks[:3]

    # speed variance (issue #92): what each bucket is called in the headline, and where its records are
    SPEEDVAR_WORDS = {'stops': 'stops', 'planned': 'planned maintenance', 'external': 'external stops', 'setups': 'setups',
                      'below_baseline': 'running under baseline', 'mix': 'mix'}
    SPEEDVAR_LOOKS = {'stops': 'pareto', 'planned': 'pareto', 'external': 'pareto', 'setups': 'pareto', 'below_baseline': 'speed', 'mix': 'grade'}

    def period_speedvar(self, tools, v):
        """The speed gap and the share of each bucket (get_speed_variance), then the three largest buckets with the
        stop reason or grade that leads each, and any bucket pulling against the gap that is larger than the third
        of them when that third adds to it (owner, PR #91: stops at -85% beside setups at 3.1%). The shares are the
        envelope's; every bullet is one bucket row."""
        data, rows = v['data'], v['data']['rows']
        reference = {'baseline': 'baseline', 'previous': 'the previous window', 'shift': f'shift {data.get("against_shift")}'}[data['against']]
        pct = lambda x: f0(x) if abs(x) >= 9.95 else f1(x)   # "stops 45%", "mix 0.5%"
        shares = [f'{self.SPEEDVAR_WORDS[r["bucket"]]} {pct(data[r["bucket"] + "_share_pct"])}%' for r in rows
                  if data.get(r['bucket'] + '_share_pct') is not None]
        head = (f'Speed gap **{f1(abs(data["gap_fpm"]))} ft/min**{self.where(data)} {data["direction"]} {reference}'
                + (': ' + ', '.join(shares) if shares else '') + f' {ref(v)}')
        sign = -1 if data['gap_fpm'] < 0 else 1
        whole = self.whole(data)
        bullets = []
        listed = list(range(min(3, len(rows)))) if whole else list(range(len(rows)))   # an incomplete window is listed in the tool's order, never ranked
        if whole and len(rows) > 3 and rows[2]['gap_fpm'] * sign >= 0:
            # the tool lists the buckets adding to the gap first, then the offsets: an offset larger than the third
            # contributor still gets its line, so a big pull the other way never hides behind a small push
            listed += [k for k in range(3, len(rows)) if rows[k]['gap_fpm'] * sign < 0 and abs(rows[k]['gap_fpm']) > abs(rows[2]['gap_fpm'])]
        for i in listed:
            r = rows[i]
            toward = r['gap_fpm'] * sign >= 0
            share = f' · {pct(r["share_of_gap_pct"])}%' if r.get('share_of_gap_pct') is not None else ''
            top = (f' · largest {stop_label(r["top_item"])} at {f1(abs(r["top_item_fpm"]))} ft/min'
                   if whole and r.get('top_item') and r.get('top_item_fpm') is not None else '')
            # every bucket is marked (issue #101; PR #111): the grade mix and planned maintenance are schedule-driven, a power
            # outage is external; neither is ever priced
            control = (f' · {r["control"]}, {r["control_note"]}' if r.get('control') in ('schedule-driven', 'external') else
                       ' · controllable' if r.get('control') else '')
            bullets.append(bullet(f'{r["label"]}: **{f1(abs(r["gap_fpm"]))} ft/min** {"of the gap" if toward else "the other way, an offset"}{share}'
                                  f' · {f0(abs(r["gap_lineal_ft"]))} lineal ft{top}{priced(r)}{control}', v, i))
        notes = sentences(data.get('reference_note')) + sentences(data.get('method_note'))
        # "an offset" pulls against the gap; what is priced is a controllable loss against the reference, whichever way the gap goes
        if data['direction'] == 'above' and 'controllable_usd' in data:
            subject = f'Shift {data["shift"]}' if data['against'] == 'shift' else 'This window'
            notes.append(f'{subject} is faster than {reference}, so the gap is a gain and is not priced; the controllable buckets that ran '
                         'worse are priced as machine time.')
        elif data.get('controllable_usd') is not None:
            notes.append(f'The controllable buckets are {money(data["controllable_usd"])} of machine time' +
                         (f' ({money(data["controllable_usd_per_year"])}/yr at the post\'s volumes)' if data.get('controllable_usd_per_year') is not None else '') +
                         '; the mix, planned maintenance and external stops are not priced, nor is a bucket that ran better than the '
                         'reference.')
        if data.get('contribution_status') == MARGIN_NOT_SET:
            notes.append(contribution(data))
        elif data.get('controllable_contribution_usd') is not None:
            notes.append(f'Contribution {money(data["controllable_contribution_usd"])} for the controllable buckets at the set margin, '
                         'not added to the machine time.')
        priced_rows = [r for r in rows if r.get('usd') is not None]
        notes += money_notes(v, priced_rows[0], 'label') if priced_rows else money_notes(v)
        kinds = list(dict.fromkeys(self.SPEEDVAR_LOOKS[r['bucket']] for r in rows if r['gap_fpm'] * sign > 0)) + ['opportunity']
        return head, bullets, notes, self.window_looks(data, list(dict.fromkeys(kinds)))

    # ---- one quantity (issue #113): a count or unit question opens with the quantity asked, in the unit asked, then the
    # previous window and the band; the tiles it is read from (or the reasons, or the knives) follow, the rest folded
    QUANTITY_WORDS = {'setups': 'setups', 'paper_changes': 'paper changes', 'order_changes': 'order changes', 'stops': 'stops',
                      'lineal_ft': 'lineal ft', 'lineal_per_setup': 'ft per setup', 'lineal_per_paper_change': 'ft per paper change',
                      'downtime_minutes': 'minutes', 'minutes_per_stop': 'minutes per stop', 'bale_msf': 'MSF',
                      'msf_per_day': 'MSF per production day'}
    QUANTITY_PLACES = {'lineal_ft': 0, 'lineal_per_setup': 1, 'lineal_per_paper_change': 1, 'downtime_minutes': 1, 'minutes_per_stop': 2,
                       'bale_msf': 1, 'msf_per_day': 1}
    QUANTITY_RELATED = {'setups': ('paper_changes', 'lineal_per_setup', 'lineal_ft'),
                        'paper_changes': ('setups', 'lineal_per_paper_change', 'lineal_ft'),
                        'order_changes': ('setups', 'paper_changes', 'lineal_per_setup'),
                        'lineal_per_setup': ('setups', 'lineal_ft', 'lineal_per_paper_change'),
                        'lineal_per_paper_change': ('paper_changes', 'lineal_ft', 'lineal_per_setup'),
                        'lineal_ft': ('volume_msf', 'speed_all_fpm', 'lineal_per_setup'),
                        'stops': ('downtime_minutes', 'minutes_per_stop', 'downtime_pct'),
                        'downtime_minutes': ('stops', 'minutes_per_stop', 'downtime_pct'),
                        'minutes_per_stop': ('stops', 'downtime_minutes', 'downtime_pct'),
                        'bale_msf': ('bale_pct', 'unexplained_pct', 'volume_msf'),
                        'msf_per_day': ('volume_msf', 'speed_all_fpm', 'downtime_pct')}
    QUANTITY_FOLDED = ('volume_msf', 'speed_all_fpm', 'downtime_pct', 'trim_pct', 'dry_end_pct')
    QUANTITY_NOTES = {
        'setups': 'A setup is a dry-end record: one that runs on across a shift change is counted in both shifts (a shift split).',
        'order_changes': 'An order change is a setup record a new knife order combination started (change code O); shift splits '
                         'and continuations are setup records no new order started.',
        'paper_changes': 'A paper change is a wet-end run: the distinct wet ends the setups of the window ran on.',
        'stops': 'Every recorded stop is counted: planned maintenance and external downtime too.',
        'downtime_minutes': 'Every recorded stop is counted: planned maintenance and external downtime too.',
        'bale_msf': 'The bale is a scale reading of the waste baled: trim, shear and rejects together, and what the records do not explain.',
        'msf_per_day': 'MSF per production day is the gross MSF of the window over its production days with records: the like-for-like volume when windows hold different numbers of days.'}
    BEFORE = {'day': 'the production day before', 'week': 'the week before', 'month': 'the month before', 'fiscal': 'the period before'}

    def qnum(self, metric, value):
        if value is None:
            return 'unavailable'
        if isinstance(value, int):
            return n(value)
        return f'{value:,.{self.QUANTITY_PLACES.get(metric, 2)}f}'

    def qchange(self, metric, current, previous, delta, change, data):
        """`+30 vs 182 the week before` (`, worse` for a measure with a better direction), the previous value alone when the
        comparison is withheld, or `previous unavailable`, never zero."""
        before = self.BEFORE.get(data['window']['period'], 'the window before')
        if previous is None:
            return 'previous unavailable'
        if delta is None:
            return f'{self.qnum(metric, previous)} {before}'
        signed_delta = f'{delta:+,}' if isinstance(delta, int) else f'{delta:+,.{self.QUANTITY_PLACES.get(metric, 2)}f}'
        return f'{signed_delta} vs {self.qnum(metric, previous)} {before}' + ('' if change in (None, 'neutral') else f', {change}')

    def period_quantity(self, tools, q):
        if q['tool'] == 'get_downtime_pareto':
            return self.quantity_of_stops(q)
        if q['tool'] == 'get_downtime_review':
            return self.quantity_of_kind(q)
        if q['tool'] == 'get_overrun':
            return self.quantity_of_sheets(q)
        if q['tool'] == 'get_grade_totals':
            return self.quantity_of_grade(q)
        if q['tool'] == 'get_waste_breakdown':
            return self.quantity_of_waste(q)
        if q['tool'] == 'get_stops_profile':
            return self.quantity_of_daily_downtime(q)
        return self.quantity_of_tiles(q)

    def quantity_of_daily_downtime(self, st):
        """The downtime of each production day (get_stops_profile, round 4 of the coordinator's review of PR 143, item 9): the day
        with the most minutes first, as "stops per day" leads with the day with the most stops, then each weekday's minutes per day."""
        data, rows = st['data'], st['data']['rows']
        i = argmax(rows, 'minutes')
        if i is None:
            return f'No production days in this window{self.where(data)} {ref(st)}', [], [], self.window_looks(data, ('pareto',))
        r = rows[i]
        rank = (f', the most of {len(rows)} production days' if len(rows) > 1 else ', the only production day') if self.whole(data) else ''
        head = (f'**{pval(r["minutes"])} minutes** of downtime on {r["production_day"]} ({r["weekday"]}){self.where(data)}{rank} · '
                f'{stops_text(r["stops"])} · {pval(r["downtime_pct"])}% of scheduled minutes {ref(st, i)}')
        bullets = [bullet(f'{p["weekday"]}: **{pval(p["minutes_per_day"])} minutes per day** · {pval(p["stops_per_day"])} stops per day over '
                          f'{n(p["days"])} day(s)', st, j, 'weekday')
                   for j, p in enumerate(data.get('weekday_profile') or []) if p['days']]
        notes = ['A weekday\'s minutes per day are its downtime minutes over the production days of that weekday in the window.']
        return head, bullets, notes, self.window_looks(data, ('stops', 'pareto', 'trend_downtime'))

    def quantity_of_tiles(self, k):
        """A count, a length or minutes from the KPI tiles (order changes from the envelope beside them)."""
        data, metric = k['data'], self.lead['metric']
        where, words = self.where(data), self.QUANTITY_WORDS[metric]
        if metric == 'order_changes':
            head = (f'**{self.qnum(metric, data.get("order_changes"))} {words}**{where} · ' +
                    self.qchange(metric, data.get('order_changes'), data.get('previous_order_changes'), data.get('order_changes_delta'), 'neutral', data) +
                    f' {ref(k)}')
        else:
            i, row = self.metric(k, metric)
            noun = {'downtime_minutes': ' of downtime', 'bale_msf': ' of baled waste'}.get(metric, '')
            head = (f'**{self.qnum(metric, row["current"])} {words}**{noun}{where} · '
                    f'{self.qchange(metric, row["current"], row["previous"], row["delta"], row["change"], data)}{band(row.get("band_text"))} {ref(k, i)}')
        related = self.QUANTITY_RELATED[metric]
        bullets = [self.kpi_bullet(k, m) for m in related]
        folded = [m for m in self.QUANTITY_FOLDED if m not in related and m != metric]
        bullets += ['The other KPI tiles', *[self.kpi_bullet(k, m) for m in folded]]
        notes = self.kpi_notes(data) + ([self.QUANTITY_NOTES[metric]] if metric in self.QUANTITY_NOTES else [])
        sfx = self.sfx(data)
        if metric in ('stops', 'downtime_minutes', 'minutes_per_stop'):
            looks = self.window_looks(data, ('pareto', 'stops', 'trend_downtime'))
        elif metric == 'bale_msf':
            looks = self.window_looks(data, ('waste', 'trend_trim', 'grade'))
        elif metric == 'msf_per_day':
            looks = self.window_looks(data, ('grade', 'trend_volume', 'stops'))
        else:
            looks = []
            if data['window']['period'] == 'day' and getattr(self.context, 'period', 'day') == 'day':
                looks.append(look('Each setup with its speed, stops and rejects', f'Show the setup matrix{sfx}'))
            ratio = 'lineal per paper change' if metric in ('paper_changes', 'lineal_per_paper_change') else 'lineal per setup'
            looks.append(look(f'The {ratio} week by week', f'Trend of {ratio} over eight weeks{sfx}'))
            looks += self.window_looks(data, ('rollstock' if 'paper' in metric else 'grade',))
        return head, bullets, notes, looks[:3]

    def quantity_of_kind(self, r):
        """Maintenance or operator downtime in minutes or stops (get_downtime_review), its reasons after it."""
        data, rows, metric = r['data'], r['data']['rows'], self.lead['metric']
        kind, unit = metric.split('_')
        where = self.where(data)
        if not data['scheduled_minutes']:
            return f'No shifts in this window{where} {ref(r)}', [], [], self.window_looks(data, ('pareto',))
        minutes, stops, pct = data[f'{kind}_minutes'], data[f'{kind}_stops'], data[f'{kind}_pct']
        share = f'{pval(pct)}% of scheduled minutes{band(data[f"{kind}_band_text"])}'
        previous = data.get(f'previous_{kind}_minutes')
        before = self.BEFORE.get(data['window']['period'], 'the window before')
        if unit == 'minutes':
            head = (f'**{f2(minutes)} minutes** of {kind} downtime{where} over {stops_text(stops)} · {share} · ' +
                    (f'{f2(previous)} minutes {before}' if previous is not None else 'previous unavailable') + f' {ref(r)}')
        else:
            previous_stops = data.get(f'previous_{kind}_stops')
            head = (f'**{n(stops)} {kind} stops**{where} · {f2(minutes)} minutes, {share} · ' +
                    (f'{n(previous_stops)} stops {before}' if previous_stops is not None else 'previous unavailable') + f' {ref(r)}')
        # its reasons ranked as the review ranks them, the top five (the chart and the table hold every one)
        mine = [(i, x) for i, x in enumerate(rows) if x['kind'] == kind.capitalize() and not (x['scheduled'] or x.get('external'))][:5]
        bullets = [bullet(f'{x["reason"]}: **' + (f'{pval(x["minutes"])} minutes** over {stops_text(x["stops"])}' if unit == 'minutes' else
                                                  f'{stops_text(x["stops"])}** · {pval(x["minutes"])} minutes') +
                          f' · {pval(x["pct_of_scheduled"])}% of scheduled minutes · {review_previous(x)}', r, i) for i, x in mine]
        other = 'operator' if kind == 'maintenance' else 'maintenance'
        # the other kind beside it, as a finding of its own when the window holds fewer than three reasons of this kind
        bullets += ([] if len(mine) < 3 else ['Beside it']) + [bullet(f'{other.capitalize()} downtime: **{f2(data[f"{other}_minutes"])} minutes** over '
                                        f'{stops_text(data[f"{other}_stops"])} · {pval(data[f"{other}_pct"])}% of scheduled minutes'
                                        f'{band(data[f"{other}_band_text"])}', r)]
        if not mine:
            bullets.insert(0, f'No {kind} stops are recorded in this window.')
        looks = self.window_looks(data, ('pareto', 'stops', 'trend_downtime'))
        return head, bullets, sentences(data.get('method_note')), looks

    def quantity_of_stops(self, p):
        """The stops or minutes of one stop reason or place (the Pareto grouped by it, in the unit asked)."""
        data, rows = p['data'], p['data']['rows']
        named = self.lead.get('reason') or self.lead.get('place')
        count = self.lead['metric'] == 'stops'
        unit = 'stops' if count else 'minutes'
        where, at = self.where(data), ' at ' if 'place' in self.lead else ' for '
        i = next((j for j, x in enumerate(rows) if x['category'] == named), None)
        if i is not None:
            x = rows[i]
            fig = stops_text(x['stops']) if count else f'{pval(x["minutes"])} minutes'   # "1 stop", never "1 stops"
            beside = f'{pval(x["minutes"])} minutes' if count else stops_text(x['stops'])
            prev = x.get('previous_stops' if count else 'previous_minutes')
            previous = ('previous unavailable' if prev is None else
                        f'{stops_text(prev) if count else pval(prev) + " " + unit} {self.BEFORE.get(data["window"]["period"], "the window before")}')
            head = f'**{fig}**{at}{named}{where} · {beside} · {pval(x["share_pct"])}% of the window\'s {unit} · {previous} {ref(p, i)}'
        elif data['coverage'] == 'unavailable':
            head = f'{named}: unavailable, the window holds no production days {ref(p)}'
        else:
            head = f'No {unit} recorded{at}{named}{where} in this window {ref(p)}'
        # the largest other reasons (or places) of the window, as the tool ordered them, beside the one asked about
        bullets = [bullet(f'{x["category"]}: **' + (f'{n(x["stops"])} stops** · {pval(x["minutes"])} min' if count else
                                                     f'{pval(x["minutes"])} min** over {stops_text(x["stops"])}') + f' · {pval(x["share_pct"])}%', p, j)
                   for j, x in enumerate(rows) if j != i][:3]
        notes = ['Recorded reasons are symptoms, not proven causes.'] + (money_notes(p, rows[i], 'category') if i is not None else [])
        return head, bullets, notes, self.window_looks(data, ('stops', 'trend_downtime', 'pareto'))

    def quantity_of_grade(self, g):
        """The setups, paper changes or lineal feet of one board grade (its row of the totals by grade), the other grades after."""
        data, rows, metric, grade = g['data'], g['data']['rows'], self.lead['metric'], self.lead.get('grade')
        where = self.where(data)
        parts = {'setups': lambda r: f'{n(r["setups"])} setups', 'paper_changes': lambda r: f'{n(r["wet_ends"])} paper changes',
                 'lineal_ft': lambda r: f'{f0(r["lineal_ft"])} lineal ft'}
        i = next((j for j, r in enumerate(rows) if r['grade'] == grade), None)
        if i is None:
            head = f'No {grade} setups in this window{where} {ref(g)}'
        else:
            beside = ' · '.join(parts[m](rows[i]) for m in parts if m != metric)
            # the totals by grade keep the previous window's volume only: its count is unavailable, said so, never zero
            head = f'**{parts[metric](rows[i])}** of {grade}{where} · {beside} · previous unavailable {ref(g, i)}'
        bullets = [bullet(f'{r["grade"]}: **{parts[metric](r)}** · {f1(r["volume_msf"])} MSF', g, j) for j, r in enumerate(rows) if j != i][:3]
        notes = ['A grade counts the setups that ran it and the distinct wet-end runs they ran on; a setup that runs on across a '
                 'shift change is counted in both shifts.',
                 "The totals by grade carry the previous window's volume, not its setups, paper changes or lineal feet."]
        return head, bullets, notes, self.window_looks(data, ('grade', 'speed', 'rollstock'))

    def quantity_of_waste(self, w):
        """One waste line in square feet or as a percent (get_waste_breakdown): a dry-end line as a percent of the yield after trim and
        shear (the owner's denominator, issue #101), any other of gross; the previous window beside, the other lines after it."""
        data, rows, metric = w['data'], w['data']['rows'], self.lead['metric']
        where, before = self.where(data), self.BEFORE.get(data['window']['period'], 'the window before')
        i = next((j for j, r in enumerate(rows) if r['category'] == self.lead.get('waste')), None)
        if i is None:
            return f'No waste recorded in this window{where} {ref(w)}', [], [], self.window_looks(data, ('waste',))
        r = rows[i]
        yield_based = r.get('pct_of_yield') is not None
        share = (f'{pval(r["pct_of_yield"])}% of the yield after trim and shear' if yield_based else f'{pval(r["pct_of_gross"])}% of gross')
        if metric == 'waste_sqft':
            previous = f'{f0(r["previous_sqft"])} sq ft {before}' if r.get('previous_sqft') is not None else 'previous unavailable'
            head = f'**{f0(r["sqft"])} sq ft** of {r["label"]}{where} · {share} · {previous}{band(r.get("band_text"))} {ref(w, i)}'
        else:
            key = 'pct_of_yield' if yield_based else 'pct_of_gross'
            base = 'the yield after trim and shear' if yield_based else 'gross'
            previous = f'previous {pval(r["previous_" + key])}%' if r.get('previous_' + key) is not None else 'previous unavailable'
            head = (f'**{pval(r[key])}%** of {base} in {r["label"]}{where}{band(r.get("band_text"))} · {f0(r["sqft"])} sq ft · {previous} {ref(w, i)}')
        if r['category'] == 'dry_end':
            # the dry-end families it is made of, each a percent of the same yield (round 4 of the coordinator's review, item 9)
            bullets = [bullet(f'{x["label"]}: **' + (f'{f0(x["sqft"])} sq ft** · {pval(x["pct_of_yield"])}% of the yield after trim and shear'
                                                     if metric == 'waste_sqft' else
                                                     f'{pval(x["pct_of_yield"])}%** of the yield after trim and shear · {f0(x["sqft"])} sq ft'), w, j)
                       for j, x in enumerate(rows) if j != i and x.get('pct_of_yield') is not None][:5]
        else:
            bullets = [bullet(f'{x["label"]}: **' + (f'{f0(x["sqft"])} sq ft** · {pval(x["pct_of_gross"])}% of gross' if metric == 'waste_sqft' else
                                                     f'{pval(x["pct_of_gross"])}%** of gross · {f0(x["sqft"])} sq ft'), w, j)
                       for j, x in enumerate(rows) if j != i and x['category'] not in ('bale', 'unexplained', 'dry_end')][:3]
        notes = ['Bale is a scale reading; unexplained is bale minus trim, shear and rejects.'] + (
            ['Dry-end rejects are a percent of the yield after trim and shear, the owner\'s denominator.'] if yield_based else [])
        return head, bullets, notes, self.window_looks(data, ('waste', 'grade', 'trend_trim' if r['category'] == 'trim' else 'trend_dry_end'))

    def quantity_of_sheets(self, o):
        """Sheets cut across all knives (get_overrun), each knife after them."""
        data, rows = o['data'], o['data']['rows']
        total = next((i for i, x in enumerate(rows) if x['knife'] == 'all knives'), None)
        if total is None:
            return f'No customer lines in this window{self.where(data)} {ref(o)}', [], [], self.window_looks(data, ('grade',))
        x = rows[total]
        head = (f'**{n(x["actual_sheets"])} sheets** cut across all knives{self.where(data)} · {n(x["nominal_sheets"])} nominal · '
                f'{x["overrun_pct"] + 0.0:+.2f}% of nominal cuts {ref(o, total)}')
        bullets = [bullet(f'{y["knife"]}: **{n(y["actual_sheets"])} sheets** · {n(y["nominal_sheets"])} nominal · {y["overrun_pct"] + 0.0:+.2f}%', o, i)
                   for i, y in enumerate(rows) if i != total]
        # the overrun and underrun in sheets after the knives (a double knife has only two)
        bullets.append(bullet(f'Over nominal: **{n(x["over_sheets"])} sheets** · {n(x["under_sheets"])} under · '
                              f'{pval(x["lines_inside_band_pct"])}% of lines inside the band', o, total))
        notes = ['Sheets are counted at the knife: the dry-end rejects are inside them.', *sentences(data.get('band_note'))]
        return head, bullets, notes, self.window_looks(data, ('grade', 'rollstock'))

    def window_looks(self, data, kinds):
        """Where-to-look lines over the same window (or the trends that end on the selected day)."""
        wp, sfx = self.wp(data), self.sfx(data)
        # a number asked with no shift named answers every shift (the owner's scope ruling, 2026-11-13; round 4 of the coordinator's
        # review, item 8): a one-shift card's look says "on this shift", so the look keeps the card's scope
        own = ' on this shift' if self.context.scope == 'shift' and data.get('shift') else ''
        lines = []
        for kind in kinds:
            if kind.startswith('trend'):
                metric = {'trend': 'speed', 'trend_downtime': 'downtime', 'trend_dry_end': 'dry-end rejects', 'trend_stops': 'stops', 'trend_trim': 'trim',
                          'trend_volume': 'MSF per day', 'trend_speed': 'running speed'}[kind]
                lines.append(look(f'The weekly trend of {metric}', f'Trend of {metric} over eight weeks{sfx}'))
                continue
            if wp is None:
                continue
            text, question = {'pareto': ('The downtime minutes by reason', f'Which downtime reason cost the most minutes{wp}{sfx}{own}?'),
                              'waste': ('Side trim, shear and each dry-end reason', f'Waste breakdown{wp}{sfx}{own}'),
                              'grade': ('Volume, speed and waste by grade', f'Volume by grade{wp}{sfx}{own}'),
                              'stops': ('The stops of each production day', f'Stops per day{wp}{sfx}{own}'),
                              'speed': ('Each grade against its speed target', f'Which grade is slowest against target{wp}{sfx}{own}?'),
                              'opportunity': ('Each grade and web width against its best-fifth speed', f'Where is the speed opportunity{wp}{sfx}?'),
                              'rollstock': ('The paper each grade and width consumed', f'How much paper did we consume{wp}{sfx}{own}?')}[kind]
            lines.append(look(text, question))
        return lines[:3]


# ------------------------------------------------------------------ the semantic model (issue #117)

SEMANTIC_COUNTS = ('setups', 'order changes', 'paper changes', 'stops', 'sheets', 'cuts', 'days')
SEMANTIC_ONE_PLACE = ('MSF', 'ft', 'sq ft', 'ft/min', 'ft/setup', 'ft/paper change')
SEMANTIC_FIRST = 5   # the card shows five findings (web/app.js BULLETS_SHOWN); the rest follow under a label
GROUP_NOUNS = {'grade': 'board grade', 'wet_end': 'paper run', 'web_width': 'web width', 'reject_family': 'reject family',
               'reject_reason': 'reject reason', 'period': 'accounting period', 'day': 'production day', 'week': 'production week',
               'month': 'calendar month', 'kind': 'stop kind', 'place': 'stop place', 'reason': 'stop reason'}
SEMANTIC_LOOKS = {'stop': ('pareto', 'stops'), 'reject': ('waste', 'grade'), 'lane': ('overrun', 'grade'),
                  'shift': ('waste', 'stops'), 'setup': ('grade', 'speed'), 'setup waste': ('waste', 'grade'),
                  'roll': ('rollstock', 'waste')}   # peel, core and the paper consumed (issue #187): the paper runs' rollstock
YTD_LOOKS = ('pareto', 'grade', 'stops')   # the looks a year-to-date card offers: the ones the semantic model reads over it


def semantic_figure(value, unit):
    """(bold part, the rest) of a semantic value in its unit: `587 setups`, `408.72 min`, `1.07%` + ` of yield`, `$59,994`."""
    if value is None:
        return 'none recorded', ''
    if unit == '$':
        return money(value), ''
    if unit.startswith('%'):
        return f'{f2(value)}%', unit[1:]
    if isinstance(value, int):
        word = unit[:-1] if value == 1 and unit in SEMANTIC_COUNTS else unit
        return f'{n(value)} {word}', ''
    return f'{f1(value) if unit in SEMANTIC_ONE_PLACE else f2(value)} {unit}', ''


def figures_that_add(values, total, unit):
    """Each of `values` as its figure shows it (one or two places, as `semantic_figure` prints the unit), rounded so the figures
    shown add up to `total` as shown: the largest-remainder split the money ledger makes of a shift's dollars (#164,
    `cost_model.largest_remainder`), here in the figure's last place instead of whole dollars (the coordinator's round 1 on PR #192,
    item 4: 227.57 + 98.12 + 95.42 printed beside a total of 421.10)."""
    from .cost_model import largest_remainder
    scale = 10 if unit in SEMANTIC_ONE_PLACE else 100
    shown = round(float((f1 if scale == 10 else f2)(total).replace(',', '')) * scale)   # the total in its last place, as printed
    return [part / scale for part in largest_remainder([round(v * scale * 100) for v in values], shown)]


class SemanticAnswer:
    """The generic answer of a semantic query (issue #117): the asked measure first, as the bold figure over the whole
    window, then one finding per row of the group-by in the result's order, each citing its row; the window, the
    measure's definition and, for a priced measure, how a dollar is priced; where to look in the flagship answers."""
    # the Read as words when the owner's no-window default would put each shift beside the total but the measure's shifts would not add
    # up to it (round 1, item 4): dollars add up only as the money ledger splits them, and a distinct count's shifts can share a record;
    # or cannot be read at all, a measure recorded per roll, which carries no shift (round 2, item 2). Keyed by semantic.shift_breakout.
    NO_SHIFTS = {'priced': "no each-shift breakdown for dollars: a priced measure's shifts are on its money card",
                 'count_distinct': "no each-shift breakdown: a distinct count's shifts can share a record, so they do not add up to its total",
                 'unshifted': "no each-shift breakdown: {measure} is recorded per {entity}, which carries no shift"}

    def __init__(self, evidence, context, lead=None):
        self.evidence, self.context, self.lead = evidence, context, lead or {}

    def wp(self, data):
        """The window's words on the card: the question's own when it moved the window ("last week", "yesterday": the review of
        PR #155, never "this week" for the week before), else the selected day's ("this week"; '' for the day itself)."""
        read = getattr(self.context, 'read', None) or {}
        window = data.get('window') or {}
        if read.get('words') and read.get('period') == window.get('period') and 'start' in window \
                and window['start'] <= read.get('day', self.context.production_day) <= window['end']:
            return f' {read["words"]}'
        return PeriodAnswer.wp(self, data)

    def sfx(self, data):
        return PeriodAnswer.sfx(self, data)

    def sections(self):
        out = []
        for result in self.evidence:
            out += self.one(result)
        return out

    @staticmethod
    def unit_of(reading, unit):
        """The unit a reading is read in: a share a filter or its row cuts from the whole denominator says it is read
        against all the window's scheduled minutes or yield, never the slice's own (the coordinator's re-review of PR #148)."""
        return f'% of {reading["denominator_text"]}' if reading.get('denominator_text') and unit.startswith('%') else unit

    def one(self, result):
        data = result['data']
        unit = self.unit_of(data, data['unit'])
        bold, rest = semantic_figure(data.get('value'), unit)
        where = (f', {data["filter_text"]}' if data.get('filter_text') else '') + (f', shift {data["shift"]}' if data.get('shift') else '')
        wp = self.wp(data) or ''
        head = f'{data["label"]}{where}{wp}: **{bold}**{rest}'
        if data.get('previous_window') is not None:
            words = {'day': 'the production day before', 'week': 'the week before', 'month': 'the month before',
                     'fiscal': 'the period before'}[data['window']['period']]
            before, before_rest = semantic_figure(data.get('previous_value'), unit)
            if data['previous_window']['coverage'] == 'unavailable':
                head += f' · {words}: outside the records'   # never "none recorded", which is a window with no records
            elif data.get('delta') is not None:
                delta = data['delta']
                change = (('+' if delta >= 0 else '-') + money(abs(delta))) if unit == '$' else signed(delta, unit)
                points = ' points' if unit.startswith('%') else ''   # the change of a percentage is in points
                head += f' · {change}{points} vs {before}{before_rest} {words}'
            else:
                head += f' · {words}: {before}{before_rest}'
        head += band(data.get('band_text')) + f' {ref(result)}'
        total = None
        led = self.led_head(result, where, wp, unit)   # issue #144: a ranked question names its first row, a share its value's share
        if led is not None:
            # the whole, with no figure of its own and no citation (a cited line carries its bold figure; this one is the envelope's total)
            total = REF.sub('', 'In all' + head[len(data['label']):].replace(f'**{bold}**', bold))
            head = led
        order, apart, label = list(range(len(data['rows']))), [], None
        named = self.named_rows(data)
        if named:
            # two values compared (the review of PR #155): the two named rows first, every other row after them, apart
            apart, label = [i for i in order if i not in named], f'The other {self.dim_noun(data)}s, not compared'
            order = list(named)
        elif self.lead.get('rank') or self.lead.get('shares'):
            # planned maintenance and external downtime are set apart from the ranking, listed after it with their own figures
            apart = [i for i in order if i in self.apart(data)]
            order, label = [i for i in order if i not in apart], 'Left out of the ranking (planned maintenance and external downtime never lead)'
        bullets = [self.row_line(result, i, data['rows'][i]) for i in order]
        if len(bullets) > SEMANTIC_FIRST:
            bullets = bullets[:SEMANTIC_FIRST] + ['The rest, in the same order'] + bullets[SEMANTIC_FIRST:]
        if apart:
            bullets += [label] + [self.row_line(result, i, data['rows'][i]) for i in apart]
        notes = [total] if total else []
        if data.get('by_shift'):
            # each shift beside the total (issue #172, the owner's no-window default): its own statement's rows, in shift order
            # no bold figure and so no citation: a cited line carries its bold figure (the receipts' rule); the shifts' statement is on
            # the step's receipt (its SQL and parameters)
            # each shift's figure as the tool's row carries it (`shown`: a sum's rounded so the shifts printed add up to the total printed,
            # round 1, item 4); a ratio's shifts are each shift's own ratio, which no total is the sum of
            notes.append('Each shift, beside the total: ' + ' · '.join(
                f'{r["label"]} ' + ''.join(semantic_figure(r.get('shown', r['value']), unit)) for r in data['by_shift']) + '.')
        # "Read as: ..." leads the answer (issue #172, PR 1): what was asked of the data, from the validated query, before any figure
        reading = self.read_as(data, wp)
        notes += [self.cut_note(data)] if data.get('cut_by') else []
        if data['window']['coverage'] != 'complete':
            notes.append(f'The window is incomplete (coverage {data["window"]["coverage"]}): observed values only, and rankings are withheld.')
        if data.get('comparison', 'complete') != 'complete':
            notes.append('Deltas are withheld: a window is incomplete or unavailable. Missing days are not zero production.')
        if data['group_by'] and not data['rows']:
            notes.append('No records in this window for this split.')
        listed = data['rows_shown'] - (1 if data.get('share_row') == data['rows_shown'] - 1 and data['rows_shown'] > data['query'].get('limit', 0) else 0)
        if data['groups'] > listed:
            after = f', then {data["rows"][data["share_row"]]["label"]}\'s' if listed < data['rows_shown'] else ''
            notes.append(f'The first {n(listed)} of {n(data["groups"])} rows are listed{after}; the total is over every row.')
        notes.append(window_head(data))
        notes.append(f'{data["label"]}: {data["definition"]}')
        notes.append(f'Lever: {data["lever"]}.')
        if data['agg'] == 'ratio':
            notes.append('A ratio of sums over the window, never an average of ratios.')
        if data['agg'] == 'priced':
            total = (data.get('totals') or [{}])[0]
            if total.get('usd_basis'):
                notes.append(f'How a dollar is priced, for the total: {total["usd_basis"]}.')
            notes.append(f'{data["provenance"]} {data["cost_note"]}')
        notes.append('Each row lists the records it sums (source_ids) and their count; the query holds the SQL and its parameters.')
        looks = self.looks(data)
        return [reading, head, *bullets, *notes] + ([LOOK, *looks] if looks else [])

    @staticmethod
    def apart(data):
        """The rows a ranking of stops never leads with (the owner, docs/METRICS.md): planned maintenance (schedule-driven) and
        external downtime (a power outage), when their lever is not the measure's own. Their indices; empty for any other entity."""
        from .semantic import set_apart   # the one rule, which the query's limit also counts by (the review of PR #186, item 5)
        return {i for i, r in enumerate(data['rows']) if set_apart(data.get('entity'), r.get('lever'), data.get('lever'))}

    @staticmethod
    def names(labels, every=False):
        """`A`, `A and B`, `A, B and C`; more than three tied: the first three `and others` (a tie said, never a count typed);
        `every` names them all (the rows a ranking leaves out)."""
        if len(labels) > 3 and not every:
            return ', '.join(labels[:3]) + ' and others'
        return ', '.join(labels[:-1]) + ' and ' + labels[-1] if len(labels) > 1 else labels[0]

    @staticmethod
    def dim_noun(data):
        return GROUP_NOUNS.get(data['group_by'][0], data['group_by'][0].replace('_', ' ')) if data['group_by'] else ''

    def named_rows(self, data):
        """The indices of the two values a question compared (`vs=`, the review of PR #155), in the order named; None unless both
        are rows of the one split."""
        versus = self.lead.get('versus')
        if not versus or len(data['group_by']) != 1:
            return None
        dim = data['group_by'][0]
        found = [next((i for i, r in enumerate(data['rows']) if same_value(v, r.get(dim))), None) for v in versus]
        return None if None in found or len(set(found)) != len(found) else found

    def leaving_out(self, data, apart):
        """`, leaving out Planned maintenance and Power outage`: the rows a ranking of stops set apart, named, so the winner's claim
        holds over every row it does not name (the review of PR #155: "the unplanned" called a power outage planned)."""
        return f', leaving out {self.names(sorted(data["rows"][i]["label"] for i in apart), every=True)}' if apart else ''

    def led_head(self, result, where, wp, unit):
        """The headline of a ranked question or a share (issue #144), citing the row it names: `Shift 3 had the most setups this
        week: **204 setups**`, `Stacker was 29.77% of the stops this week: **39 stops**`, `Operator was the largest share of the
        stops this week, 40.46%: **53 stops**`. Every row tied with the first is named (`Crew B and Crew C tied for the most`);
        a ranking of stop reasons or kinds leads with the unplanned ones. None when the question asked neither, or the window
        is incomplete (rankings are withheld), or the value has no row."""
        data = result['data']
        rows = data['rows']
        noun = re.sub(r'\s*\(.*\)$', '', data['label']).lower()
        if data.get('share_row') is not None:
            # one value's share: its row, which the query reads whatever the limit (a zero row when it has no records)
            index = data['share_row']
            row = rows[index]
            if row.get('share_pct') is None:
                return None
            bold, rest = semantic_figure(row['value'], self.unit_of(row, data['unit']))
            # the share asked leads the line; the bold figure is the row's own, which its records recompute (the receipt, #151)
            return f'{row["label"]} was {f2(row["share_pct"])}% of the {noun}{where}{wp}: **{bold}**{rest} {ref(result, index)}'
        if not rows or data['window']['coverage'] != 'complete':
            return None
        kind = 'ratio' if data['agg'] == 'ratio' else 'count' if data['unit'] in SEMANTIC_COUNTS else 'sum'
        named = self.named_rows(data)
        if named:
            # two values compared: the line names both, the larger one's figure bold and cited (the other's is the next finding)
            a, b = named
            if rows[a].get('value') is None or rows[b].get('value') is None:
                return None
            if rows[a]['value'] == rows[b]['value']:
                lead, claim = a, f'{rows[a]["label"]} and {rows[b]["label"]} had the same {noun}'
            else:
                lead, other = (a, b) if rows[a]['value'] > rows[b]['value'] else (b, a)
                claim = f'{rows[lead]["label"]} had {"a higher" if kind == "ratio" else "more"} {noun} than {rows[other]["label"]}'
            bold, rest = semantic_figure(rows[lead]['value'], self.unit_of(rows[lead], data['unit']))
            return f'{claim}{where}{wp}: **{bold}**{rest}{band(rows[lead].get("band_text"))} {ref(result, lead)}'
        apart = self.apart(data)
        considered = [i for i in range(len(rows)) if i not in apart and rows[i].get('value') is not None]
        if not considered:
            return None
        if self.lead.get('shares') and all(rows[i].get('share_pct') is not None for i in considered):
            index = max(considered, key=lambda i: rows[i]['value'])
            tied = [i for i in considered if rows[i]['value'] == rows[index]['value']]
            # the rows left out are named only when one of them would have been the largest
            left = self.leaving_out(data, apart) if any(rows[i]['value'] > rows[index]['value'] for i in apart) else ''
            verb = 'tied for' if len(tied) > 1 else 'was'
            bold, rest = semantic_figure(rows[index]['value'], self.unit_of(rows[index], data['unit']))
            return (f'{self.names([rows[i]["label"] for i in tied])} {verb} the largest share of the {noun}{where}{wp}{left}, '
                    f'{f2(rows[index]["share_pct"])}%: **{bold}**{rest} {ref(result, index)}')
        if not self.lead.get('rank'):
            return None
        index = considered[0]   # the rows are ranked by DuckDB (value, then the dimension's own order)
        tied = [i for i in considered if rows[i]['value'] == rows[index]['value']]
        word = {('most', 'count'): 'the most', ('least', 'count'): 'the fewest', ('most', 'sum'): 'the most', ('least', 'sum'): 'the least',
                ('most', 'ratio'): 'the highest', ('least', 'ratio'): 'the lowest'}[(self.lead['rank'], kind)]
        verb = 'tied for' if len(tied) > 1 else 'had'
        row = rows[index]
        bold, rest = semantic_figure(row['value'], self.unit_of(row, data['unit']))
        return (f'{self.names([rows[i]["label"] for i in tied])} {verb} {word} {noun}{where}{wp}{self.leaving_out(data, apart)}: **{bold}**{rest}'
                f'{band(row.get("band_text"))} {ref(result, index)}')

    def read_as(self, data, wp):
        """`Read as: setups by shift, Week 2026-09-14 to 2026-09-18 (Mon-Fri), all shifts, largest first.` (issue #144): what the
        semantic query read, from the result itself, so a question and its address show the same line. The window is named by
        its own label, its dates (the review of PR #155: "last week" is never "this week"). Every word of a question that
        answered is in it: the parser refuses rather than drop one."""
        unit = data['unit']
        noun = re.sub(r'\s*\(.*\)$', '', data['label']).lower()
        what = noun if unit in SEMANTIC_COUNTS else f'{noun} in dollars' if unit == '$' else f'{noun} in {unit}'
        for f in data.get('filters') or []:
            what += f', {re.sub(r"\s*\(.*\)$", "", f["label"]).lower()} {f["text"]}'
        if data['group_by']:
            what += ' by ' + ' and '.join(GROUP_NOUNS.get(d, d.replace('_', ' ')) for d in data['group_by'])
        parts = [what]
        default = self.ranked_by_default(data) if self.lead.get('rank') and self.lead.get('default') else None
        if default:
            # issue #185: a ranking of a dimension by the measure the model ranks it by when none is named
            parts.append(f'ranked by {default} (the plant\'s default)')
        label = data['window']['label']
        if self.lead.get('window_default'):
            # the owner's no-window default (issue #172, 2026-11-28): stated, so the reader sees the window was not asked
            label += ' (the question names no window: the week before, the plant\'s default)'
        parts += [label, f'shift {data["shift"]}' if data.get('shift') else 'all shifts']
        if data['query'].get('each_shift'):
            parts.append('each shift beside the total')
        elif self.lead.get('window_default') and self.no_shift_breakout(data):
            parts.append(self.no_shift_breakout(data))
        if self.lead.get('rank'):
            parts.append(('largest' if self.lead['rank'] == 'most' else 'smallest') + ' first')
        limit = data['query'].get('limit')
        if self.lead.get('rank') and limit is not None and (limit != SEMANTIC_DEFAULT_LIMIT or self.lead.get('top')):
            # a ranking of N rows asked says so (issue #185: "top 5", "top 30"), and how many the window holds when that is fewer
            # (Codex on PR #186: N at or above the default limit was read as "the first N", or not at all; "top 25", the default limit
            # itself, is carried as lead['top'], the review of PR #186, item 3)
            # ... and how many of its rows rank when that is fewer than N and some are set apart ("top 9 (the window holds 8 that rank)":
            # planned maintenance and a power outage are listed apart, never counted in N; the reviewer's check of this round)
            ranked = data.get('ranked_groups')
            if ranked is not None and ranked < data['groups'] and ranked < limit:
                held = f' (the window holds {n(ranked)} that rank)'
            else:
                held = '' if limit < data['groups'] else f' (the window holds {n(data["groups"])})' if data['groups'] < limit else ''
            parts.append(f'{"top" if self.lead["rank"] == "most" else "bottom"} {n(limit)}' + held)
        elif limit is not None and limit < data['groups'] and limit <= data['rows_shown']:
            parts.append(f'the first {n(limit)}')
        if data.get('share_row') is not None:
            parts.append(f'the share of {data["rows"][data["share_row"]]["label"]}')
        elif self.lead.get('shares'):
            parts.append("each row's share of the total")
        named = self.named_rows(data)
        if named:
            parts.append(f'{data["rows"][named[0]]["label"]} against {data["rows"][named[1]]["label"]}')
        if data.get('previous_window'):
            parts.append(f'against {data["previous_window"]["label"]}')
        return 'Read as: ' + ', '.join(parts) + '.'

    @classmethod
    def no_shift_breakout(cls, data):
        """The Read as words when the owner's no-window default would put each shift beside the total (all shifts, no split or filter
        by shift, no comparison, as the planner applies the breakout) but the measure's shifts would not add up to it: a priced
        measure or a distinct count (round 1, item 4), or a measure recorded per roll, which carries no shift (round 2, item 2); else
        None. The reasons are semantic.shift_breakout's, the rule validate refuses each_shift by."""
        from .semantic import model, shift_breakout, unshifted_entity
        query = data.get('query') or {}
        if data.get('shift') is not None or 'shift' in (data.get('group_by') or []) or 'shift' in (query.get('filters') or {}) \
                or query.get('compare') is not None:
            return None
        why = shift_breakout(data['measure'])
        if why != 'unshifted':
            return cls.NO_SHIFTS.get(why)
        entity = unshifted_entity(data['measure'])
        return cls.NO_SHIFTS['unshifted'].format(measure=re.sub(r"\s*\(.*\)$", '', model().measures[data['measure']]['label']).lower(),
                                                 entity=(entity or {'label': 'record'})['label'].lower())

    @staticmethod
    def ranked_by_default(data):
        """The words of the measure a ranking of its one dimension reads when the question names none (the model's `rank_by`,
        issue #185: `downtime minutes` for the stop reasons), when this query ranks by it; else None."""
        from .semantic import model
        if len(data.get('group_by') or []) != 1:
            return None
        rank_by = model().dimensions[data['group_by'][0]].get('rank_by') or {}
        if rank_by.get('measure') != data.get('measure'):
            return None
        m = model().measures[data['measure']]
        return f'{re.sub(r"\s*\(.*\)$", "", m["label"]).lower()} {"minutes" if m["unit"] == "min" else m["unit"]}'

    @staticmethod
    def cut_note(data):
        """What a filter or a split cuts: the numerator only, so each figure it cuts is its slice's part of the whole, not the
        slice's own rate, and wears no band (the coordinator's re-review of PR #148)."""
        parts = [c['text'] for c in data['cut_by']]
        who = ' and '.join(parts)
        cut_filter = bool(data.get('cut'))
        if not cut_filter:
            what, band = "each row is its slice's part of the whole", ', so the rows carry no band'
        elif not data['rows']:
            what, band = "the figure is the slice's part of the whole", ', so it carries no band'
        else:
            what, band = "every figure is its slice's part of the whole", ', so none carries a band'
        # a grade or a customer has a clock or a yield of its own, and this is not its rate; a stop kind or a reject family
        # has none, so the part of the whole is all the rate it has (the review of PR #148)
        rate = ', not its own rate' if any(c.get('own_rate') for c in data['cut_by']) else ''
        withheld = data.get('band_withheld') or data.get('rows_band_withheld')
        return (f'{who[:1].upper()}{who[1:]} {"cuts" if len(parts) == 1 else "cut"} the {data["numerator_label"].lower()} only, never the '
                f'{data["denominator_label"].lower()}: {what}{rate}{band if withheld else ""}.')

    def row_line(self, result, i, row):
        data = result['data']
        bold, rest = semantic_figure(row.get('value'), self.unit_of(row, data['unit']))
        text = f'{row["label"]}: **{bold}**{rest}'
        if data['agg'] == 'priced' and row.get('quantity') is not None:
            q_bold, q_rest = semantic_figure(row['quantity'], data.get('quantity_unit') or 'sq ft')
            text += f' · {q_bold}{q_rest}'
        if row.get('share_pct') is not None:
            text += f' · {f2(row["share_pct"])}% of the total'
        # the measures read beside a default ranking (the owner's reason_ranking: "11 stops, 1.80 min per stop"; round 3 of PR #186,
        # item 1), from the result's own beside statements; a ratio with no records under it says nothing
        from .semantic import model
        beside = [''.join(semantic_figure(row[f'beside_{name}'], model().measures[name]['unit'].replace('/', ' per ')))
                  for name in data.get('beside') or [] if row.get(f'beside_{name}') is not None]
        if beside:
            text += ' · ' + ', '.join(beside)
        if data.get('previous_window') is not None and data['previous_window']['coverage'] != 'unavailable':
            before, before_rest = semantic_figure(row.get('previous_value'), self.unit_of(row, data['unit']))
            text += f' · previous {before}{before_rest}'
        if row.get('lever') and row['lever'] != data.get('lever'):
            text += f' · {row["lever"]}'   # a slice whose lever is not the measure's: planned maintenance, a power outage
        text += band(row.get('band_text'))
        return bullet(text, result, i)

    def looks(self, data):
        # a look is asked in the card's own scope, which already moved to the window the question named: its words are that
        # scope's ("this week" on last week's card), never the question's ("last week" there would be the week before)
        wp, sfx = PeriodAnswer.wp(self, data), self.sfx(data)
        if wp is None:
            return []
        kinds = SEMANTIC_LOOKS[data['entity'] + (' waste' if data['entity'] == 'setup' and data['unit'] in ('sq ft', '% of gross', '$') else '')]
        if (data.get('query') or {}).get('window', {}).get('period') == SEMANTIC_YTD:
            # over the year to date only the looks the semantic model answers: no hand route reads it (issue #185), so the waste
            # breakdown, the grades against target and the over/under-run by knife would be refused (the reviewer's check of PR #186)
            kinds = tuple(k for k in kinds if k in YTD_LOOKS)
        sfx += ' on this shift' if self.context.scope == 'shift' else ''   # a number keeps a one-shift card's scope (the owner's scope ruling)
        questions = {'pareto': ('The downtime minutes by reason', f'Which downtime reason cost the most minutes{wp}{sfx}?'),
                     'waste': ('Side trim, shear and each dry-end reason', f'Waste breakdown{wp}{sfx}'),
                     'grade': ('Volume, speed and waste by grade', f'Volume by grade{wp}{sfx}'),
                     'stops': ('The stops of each production day', f'Stops per day{wp}{sfx}'),
                     'speed': ('Each grade against its speed target', f'Which grade is slowest against target{wp}{sfx}?'),
                     'overrun': ('Actual against nominal cuts, by knife', f'Over/under-run by knife{wp}{sfx}'),
                     'rollstock': ('The paper each grade and width consumed', f'How much paper did we consume{wp}{sfx}?')}
        return [look(*questions[kind]) for kind in kinds]
