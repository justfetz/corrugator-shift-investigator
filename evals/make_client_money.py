#!/usr/bin/env python3
"""Write evals/client_money.json: the client formula's figures for one shift (issue #31b).

The card re-prices a dollar in the browser (src/investigator/web/money.js) from the quantities a tool returned at
the server's rates. This file holds two such cases: get_shift_dollars for shift 2 on 2026-09-14 at the post's rates
(`input`, the quantities the card holds) and what money.js makes of it at other rates (`output`), and, under
`opportunities`, get_opportunities over that week for shift 2, with the previous week beside each lever (issue #94). Three
checks hold the loop shut:

- evals/make_value_goldens.py turns `output` into the value cases value-dollars-shift-0914-shift-2-client and
  value-dollars-opportunities-week-0914-shift-2-client, so evals/run.py holds the server's own answers at those rates to
  the client's figures, field for field;
- tests/test_ui.cjs holds money.js to `output` from `input`, so a change to the client formula shows;
- tests/test_money_ui.py holds `input` to the tool as it runs now, so a change to the tool shows.

Needs node (it runs tests/money_cli.cjs). Run it after an intended change to the cost model or the client formula,
then python3 evals/make_value_goldens.py.
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'evals' / 'client_money.json'
DAY, SHIFT, RATES = '2026-09-14', 2, 'paper:60,hour:1350.5,margin:35,trim:3.1'
OPPORTUNITIES_WINDOW = {'period': 'week', 'anchor': DAY}   # issue #94: a window's levers, the previous week beside each
DROP = ('source_ids',)
CONTROL = ('control', 'control_note', 'apart')   # each ledger row's control, and where it is shown apart (issue #164)


GOLDEN_AS_OF = '2026-09-30'   # the golden window (evals/run.py GOLDEN_AS_OF, tests/conftest.py), not the rolling year ending yesterday


def tool_input():
    """get_shift_dollars at the post's rates, as the card holds it (record ids and the SQL trace left out)."""
    os.environ.pop('INVESTIGATOR_RATES', None)
    os.environ['INVESTIGATOR_AS_OF'] = GOLDEN_AS_OF   # before the store is imported: the tests read this window
    os.environ.pop('INVESTIGATOR_PREBUILT', None)
    sys.path.insert(0, str(ROOT / 'src'))
    from investigator import cost_model
    from investigator.agent import Agent
    from investigator.record_store import default_store
    analysis = default_store().day_analysis(DAY)
    data = Agent(analysis)._execute('get_shift_dollars', {'shift': SHIFT}, {}, cost_model.effective())
    data = {k: v for k, v in data.items() if k != 'trace'}
    data['rows'] = [{k: v for k, v in row.items() if k not in DROP} for row in data['rows']]
    return json.loads(json.dumps(data)), cost_model.client_config()


def opportunities_input():
    """get_opportunities over the week of 14 Sep for shift 2 at the post's rates (issue #94, PR 1): the levers with the previous
    week beside each, as the card holds them (record ids and the SQL trace left out)."""
    from investigator import cost_model
    from investigator.agent import Agent
    from investigator.record_store import default_store
    data = Agent(default_store().day_analysis(DAY))._execute('get_opportunities', {'window': OPPORTUNITIES_WINDOW, 'shift': SHIFT}, {},
                                                             cost_model.effective())
    data = {k: v for k, v in data.items() if k != 'trace'}
    data['rows'] = [{k: v for k, v in row.items() if k not in DROP} for row in data['rows']]
    return json.loads(json.dumps(data))


def reprice(tool, data, cfg):
    """money.js's figures of `data` at RATES (tests/money_cli.cjs reprice)."""
    with tempfile.NamedTemporaryFile('w', suffix='.json', delete=False) as f:
        json.dump({'cfg': cfg, 'tool': tool, 'data': data, 'rates': RATES}, f)
    try:
        return json.loads(subprocess.run(['node', str(ROOT / 'tests' / 'money_cli.cjs'), 'reprice', f.name],
                                         check=True, capture_output=True, text=True).stdout)
    finally:
        os.unlink(f.name)


def main():
    data, cfg = tool_input()
    out = reprice('get_shift_dollars', data, cfg)
    keep = ('lever', 'rank', 'quantity', 'paper_usd', 'machine_time_usd', 'usd', 'usd_per_year', 'msf_not_made', 'contribution_usd',
            'contribution_usd_per_year', 'contribution_status', 'usd_basis', 'share_of_window_pct',
            'usd_shown')   # the whole dollars the card prints, allocated so they add up (PR #168)
    totals = ('total_usd', 'total_paper_usd', 'total_machine_time_usd', 'total_usd_per_year', 'total_contribution_usd',
              'contribution_status', 'provenance',
              # what the card states under the headline and in its arithmetic block (the #31b review: the server's, not the browser's)
              'buckets', 'area_sqft', 'area_msf', 'stop_minutes', 'speed_minutes', 'waste_run_minutes', 'machine_minutes', 'msf_not_made',
              # the money ledger (issue #164): the cost at standard, everything recorded, and the machine's period to date a year
              'at_standard_usd', 'all_in_usd', 'ptd_usd', 'ptd_usd_per_year',
              # the whole dollars the card prints (PR #168): each adds up, and the client allocates them as the server does
              'total_usd_shown', 'total_paper_usd_shown', 'total_machine_time_usd_shown', 'at_standard_usd_shown', 'all_in_usd_shown',
              'ptd_usd_shown', 'total_contribution_usd_shown')
    # the previous window beside a window's levers (issue #94, PR 1): each lever there and the change, the card's total the same
    previous = ('previous_usd', 'previous_usd_shown', 'change_usd', 'change_usd_shown')
    previous_totals = ('previous_total_usd', 'previous_total_usd_shown', 'change_total_usd_shown', 'previous_controllable_usd_shown',
                       'change_controllable_usd_shown', 'controllable_usd', 'controllable_usd_shown', 'controllable_usd_per_year')
    opp = opportunities_input()
    opp_out = reprice('get_opportunities', opp, cfg)
    doc = {'about': __doc__.strip().splitlines()[0] + ' GENERATED by evals/make_client_money.py; do not edit by hand.',
           'day': DAY, 'shift': SHIFT, 'rates': RATES, 'cfg': cfg, 'input': data,
           # a lever's control (side trim, schedule-driven: issue #135) and a row's place apart (issue #164) ride on the
           # rows that carry them, so the client keeping them through a re-price is held too
           'output': {'rows': [{**{k: r[k] for k in keep}, **{k: r[k] for k in CONTROL if k in r}} for r in out['rows']],
                      **{k: out[k] for k in totals}},
           'opportunities': {'window': OPPORTUNITIES_WINDOW, 'shift': SHIFT, 'input': opp,
                             'output': {'rows': [{**{k: r[k] for k in keep}, **{k: r[k] for k in CONTROL if k in r},
                                                  **{k: r[k] for k in previous if k in r}} for r in opp_out['rows']],
                                        **{k: opp_out[k] for k in totals + previous_totals}}}}
    OUT.write_text(json.dumps(doc, indent=1) + '\n')
    print(f'wrote {OUT.relative_to(ROOT)}: {len(out["rows"])} rows of get_shift_dollars and {len(opp_out["rows"])} of get_opportunities at {RATES}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
