#!/usr/bin/env python3
"""Generate `evals/golden_values.json`: the expected numbers for the `value` cases.

How the golden set is made. With synthetic data we own the truth, so an
expected answer is never typed by hand and never read back from the tool it
checks. This script computes every expectation a second way: plain Python
sums over the record families that `synth.generate_window()` returns for the
window from the data's first day to AS_OF (the golden window, issues #35, #100; the same helper style as
`tests/test_period_tools.py`), with its own calendar arithmetic for day /
week / month / 4-4-5 windows. The DuckDB path the tools use is
not imported for any number here. The file carries the dataset content hash;
`evals/run.py` refuses to score the value cases when the live store's hash
differs, so a stale golden fails loudly instead of passing quietly.

    python3 evals/make_value_goldens.py            # rewrite evals/golden_values.json
    python3 evals/make_value_goldens.py --check    # exit 1 if the committed file differs

A tolerance rides with every number: it covers the tool's display rounding
(one decimal for feet and MSF, four for percentages, two for minutes) plus
floating-point noise between a DuckDB sum and a Python sum. Integers and
strings are exact. `null` means the tool must also return null (a window
before the dataset's first day is unavailable, never zero).
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from dataclasses import replace
from datetime import date, timedelta
from calendar import monthrange
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'src'))

from investigator.fixture import GRADES  # noqa: E402  grade targets: a configured table, not a computation
from investigator.synth import DATASET_FIRST_DAY, generate_window  # noqa: E402  the dataset's configured first day


OUT = ROOT / 'evals' / 'golden_values.json'
# The owner's rule (PR #111, 2026-11-12), read from targets.json itself and not from the module the tools use: a stop
# whose reason is external (a power outage) is counted as its own kind, never as the maintenance the records log it as.
_EXTERNAL = json.loads((ROOT / 'src' / 'investigator' / 'targets.json').read_text())['external']
EXTERNAL_KIND, EXTERNAL_REASONS = _EXTERNAL['kind'], set(_EXTERNAL['reasons'])
# The golden window: every production day from the dataset's first day (1 January 2025, a fixed start, issue #100)
# to AS_OF (evals/run.py GOLDEN_AS_OF).
SEED, AS_OF, MACHINE = 2026, "2026-09-30", "CORR-1"
FIRST_DAY = DATASET_FIRST_DAY.isoformat()   # 2025-01-01, a Wednesday
# The reject taxonomy is configured data, like the grade table: which family and which waste line each category
# counts in. Read from the file itself, not through the application's helpers.
TAXONOMY = json.loads((ROOT / "src" / "investigator" / "reject_reasons.json").read_text(encoding="utf-8"))
FAMILY = {c["key"]: c["family"] for c in TAXONOMY["categories"]}
LINE = {c["key"]: TAXONOMY["families"][c["family"]]["counted_in"] for c in TAXONOMY["categories"]}


def dry_end(setup):
    """A setup's dry-end quality rejects: the lines whose category counts in the dry-end line."""
    return sum(r.sqft for r in setup.rejects if LINE[r.category] == "dry_end")


def line_sqft(setup, line):
    """A setup's reject lines of one waste line: shear (the changeover rejects) or excluded (planning / admin)."""
    return sum(r.sqft for r in setup.rejects if LINE[r.category] == line)


def boards(setup):
    """A setup's cutoff-knife and stacker waste boards, from its lanes."""
    return sum(lane.cutoff_waste_sqft + lane.stacker_waste_sqft for lane in setup.lanes)


def good_of(setup):
    """A setup's good output, the saleable board (owner, 2026-11-12): its gross minus every recorded waste line, from its
    own reject lines and lanes."""
    return (setup.total_produced_sqft - setup.trim_sqft - setup.chop_sqft - dry_end(setup) - line_sqft(setup, "shear")
            - boards(setup) - line_sqft(setup, "excluded"))
CORRUPT_TRIM_SQFT = 99999999.0   # the fixture's bad-trim value the corrupt toggle injects
HEAVY_MAX_MS = 500               # the eight- and nine-week trends run near 100 ms uncontended and crossed the runner's 250 ms
                                 # default under 2x CPU contention; evals/README.md (Latency budget) has the numbers
SCHEDULED_SECONDS = 28800

# The dashboard tiles: key -> (better direction, display places). The direction is
# the product rule from docs/METRICS.md; the places are the tool's display rounding
# and set the tolerance. Both are checked against the application's catalog in
# `check_catalog()` so the two lists cannot drift apart silently.
TILES = {
    "volume_msf": ("higher", 1), "lineal_ft": ("higher", 1), "msf_per_day": ("higher", 1), "speed_run_fpm": ("higher", 1),
    "speed_all_fpm": ("higher", 1), "downtime_pct": ("lower", 4), "downtime_minutes": ("lower", 1),
    "stops": ("lower", 0), "minutes_per_stop": ("lower", 2), "trim_pct": ("lower", 4),
    "shear_pct": ("lower", 4), "dry_end_pct": ("lower", 4), "bond_pct": ("lower", 4),
    "warp_pct": ("lower", 4), "misalignment_pct": ("lower", 4), "moisture_pct": ("lower", 4), "other_pct": ("lower", 4), "bale_pct": ("lower", 4),
    "unexplained_pct": ("lower", 4), "maintenance_pm_pct": ("lower", 4), "operator_pct": ("lower", 4),
    "setups": ("neutral", 0), "paper_changes": ("neutral", 0),
    "lineal_per_setup": ("higher", 1), "lineal_per_paper_change": ("higher", 1), "bale_msf": ("lower", 1),
}
TREND_PLACES = {k: p for k, (_, p) in TILES.items()}
WASTE = ("trim", "shear", "changeover", "cutoff_waste", "stacker_waste", "bond", "warp", "misalignment", "moisture", "other",
         "dry_end", "admin", "bale", "unexplained")
DRY_END = ("bond", "warp", "misalignment", "moisture", "other", "dry_end")
WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri")
# The recorded waste lines good output is gross minus (owner, 2026-11-12): every line but the bale, a scale reading,
# and its unexplained remainder; the dry-end families are inside dry_end.
GOOD_LINES = ("trim", "shear", "changeover", "cutoff_waste", "stacker_waste", "dry_end", "admin")


# ---------------------------------------------------------------- calendar by hand

def weekdays(start, end):
    days, moment = [], start
    while moment <= end:
        if moment.weekday() < 5:
            days.append(moment)
        moment += timedelta(days=1)
    return days


def month_bounds(moment):
    first = moment.replace(day=1)
    return first, first.replace(day=monthrange(first.year, first.month)[1])


FISCAL_START = date(2026, 8, 3)   # the demo 4-4-5 year starts on the original two months' first Monday


def fiscal_bounds(moment):
    """Own 4-4-5 arithmetic: 52-week years from FISCAL_START (52 weeks back for the prior year), each
    four quarters of 4, 4 and 5 weeks."""
    weeks_in = (moment - FISCAL_START).days // 7
    start = FISCAL_START + timedelta(weeks=52 * (weeks_in // 52))
    for weeks in (4, 4, 5) * 4:
        end = start + timedelta(days=weeks * 7 - 1)
        if moment <= end:
            return start, end
        start = end + timedelta(days=1)
    raise AssertionError("twelve periods cover the year")


def window(period, anchor):
    moment = date.fromisoformat(anchor)
    if period == "day":
        return moment, moment
    if period == "week":
        start = moment - timedelta(days=moment.weekday())
        return start, start + timedelta(days=4)
    if period == "fiscal":
        return fiscal_bounds(moment)
    return month_bounds(moment)


def previous(period, start, end):
    if period == "day":
        moment = start - timedelta(days=1)
        while moment.weekday() >= 5:
            moment -= timedelta(days=1)
        return moment, moment
    if period == "week":
        return start - timedelta(days=7), end - timedelta(days=7)
    if period == "fiscal":
        return fiscal_bounds(start - timedelta(days=1))
    return month_bounds(start - timedelta(days=1))


# ---------------------------------------------------------------- plain sums

class Plain:
    """Plain Python sums over the record families; nothing here queries a database."""

    def __init__(self, data):
        # every stop is read under the kind the owner counts it as (EXTERNAL_KIND for an external reason)
        self.data = {**data, "stops": [replace(st, kind=EXTERNAL_KIND) if st.reason in EXTERNAL_REASONS else st for st in data["stops"]]}
        self.days = {date(int(s.production_date[:4]), int(s.production_date[4:6]), int(s.production_date[6:]))
                     for s in data["shifts"]}

    def coverage(self, start, end):
        expected = weekdays(start, end)
        observed = [d for d in expected if d in self.days]
        if observed and len(observed) == len(expected):
            return "complete"
        return "partial" if observed else "unavailable"

    def between(self, family, start, end, shift=None):
        lo, hi = start.strftime("%Y%m%d"), end.strftime("%Y%m%d")
        return [r for r in self.data[family] if lo <= r.production_date <= hi and (shift is None or r.shift_number == shift)]

    def sums(self, start, end, shift=None):
        setups = self.between("dry_end_setups", start, end, shift)
        shifts = self.between("shifts", start, end, shift)
        stops = self.between("stops", start, end, shift)
        reasons, lines, kinds = defaultdict(float), defaultdict(float), defaultdict(float)
        for s in setups:
            for r in s.rejects:
                reasons[FAMILY[r.category]] += r.sqft
                lines[LINE[r.category]] += r.sqft
        for st in stops:
            kinds[st.kind] += st.duration_sec
        return {
            "setups": len(setups), "paper_changes": len({s.wet_end_id for s in setups}),
            "feet": sum(s.lineal_ft for s in setups), "gross": sum(s.total_produced_sqft for s in setups),
            "trim": sum(s.trim_sqft for s in setups), "shear": sum(s.chop_sqft for s in setups),
            "rejects": lines["dry_end"], "changeover": lines["shear"], "admin": lines["excluded"],
            "cutoff_waste": sum(lane.cutoff_waste_sqft for s in setups for lane in s.lanes),
            "stacker_waste": sum(lane.stacker_waste_sqft for s in setups for lane in s.lanes),
            "running_minutes": sum(s.elapsed_seconds - s.stop_time_sec for s in setups) / 60,
            "production_days": len({s.production_date for s in setups}),
            "shift_records": len(shifts), "scheduled_seconds": sum(sh.scheduled_minutes for sh in shifts) * 60,
            "bale": sum(sh.bale_sqft for sh in shifts),
            "stop_count": len(stops), "stop_seconds": sum(st.duration_sec for st in stops),
            "maintenance_pm_seconds": kinds["Maintenance"] + kinds["Scheduled"], "operator_seconds": kinds["Operator"],
            "bond": reasons["BOND"], "warp": reasons["WARP"], "misalignment": reasons["MISALIGNMENT"],
            "moisture": reasons["MOISTURE"], "other": reasons["OTHER"],
        }

    @staticmethod
    def accounted(t):
        """Every recorded waste line: trim, shear, changeover, dry-end, admin, cutoff and stacker waste boards."""
        return t["trim"] + t["shear"] + t["changeover"] + t["rejects"] + t["admin"] + t["cutoff_waste"] + t["stacker_waste"]

    @staticmethod
    def tiles(t):
        """Ratios of sums, last. None where the window has no records."""
        def ratio(n, d, scale=1.0):
            return None if not d else n / d * scale
        empty = not t["setups"]
        gross, scheduled = t["gross"], t["scheduled_seconds"]
        net = gross - t["trim"] - t["shear"]   # dry-end waste is a percent of the yield after trim and shear (issue #101)
        return {
            "volume_msf": None if empty else gross / 1000,
            "lineal_ft": None if empty else t["feet"],
            "speed_run_fpm": ratio(t["feet"], t["running_minutes"]),
            "speed_all_fpm": ratio(t["feet"], scheduled / 60),
            "downtime_pct": ratio(t["stop_seconds"], scheduled, 100),
            "downtime_minutes": None if not t["shift_records"] else t["stop_seconds"] / 60,
            "stops": None if not t["shift_records"] else t["stop_count"],
            "minutes_per_stop": ratio(t["stop_seconds"] / 60, t["stop_count"]),
            "trim_pct": ratio(t["trim"], gross, 100), "shear_pct": ratio(t["shear"], gross, 100),
            "dry_end_pct": ratio(t["rejects"], net, 100), "bond_pct": ratio(t["bond"], net, 100),
            "warp_pct": ratio(t["warp"], net, 100), "misalignment_pct": ratio(t["misalignment"], net, 100),
            "moisture_pct": ratio(t["moisture"], net, 100),
            "other_pct": ratio(t["other"], net, 100),
            "bale_pct": ratio(t["bale"], gross, 100),
            "unexplained_pct": ratio(t["bale"] - Plain.accounted(t), gross, 100),
            "maintenance_pm_pct": ratio(t["maintenance_pm_seconds"], scheduled, 100),
            "operator_pct": ratio(t["operator_seconds"], scheduled, 100),
            "setups": None if not t["shift_records"] else t["setups"],
            "paper_changes": None if not t["shift_records"] else t["paper_changes"],
            "lineal_per_setup": ratio(t["feet"], t["setups"]),
            "lineal_per_paper_change": ratio(t["feet"], t["paper_changes"]),
            "bale_msf": None if not t["shift_records"] else t["bale"] / 1000,
            "msf_per_day": ratio(gross / 1000, t["production_days"]),
        }


# ---------------------------------------------------------------- expectation helpers

def num(value, places):
    """[expected, tolerance] for a value the tool displays with `places` decimals."""
    if value is None:
        return [None, None]
    if places == 0:
        return [int(round(value)), 0]
    return [round(value, 6), round(0.51 * 10 ** -places, 8)]


def exact(value):
    return [value, None]


def approx(value, rel=1e-6):
    """Unrounded daily-tool values: relative tolerance for float noise only."""
    if value is None:
        return [None, None]
    return [round(value, 9), round(abs(value) * rel + 1e-6, 9)]


def case(id, tool, arguments, expect, *, day="2026-09-14", corrupt=False, note="", max_ms=None, rates=None):
    entry = {"id": id, "type": "value", "mode": "offline", "day": day, "tool": tool, "arguments": arguments}
    if corrupt:
        entry["corrupt"] = True
    if rates:
        entry["rates"] = rates   # the visitor's rate overrides, as rates= spells them (context.rates)
    if note:
        entry["note"] = note
    if max_ms is not None:
        expect = {**expect, "max_ms": max_ms}   # the case's own latency budget where the runner's default is too tight
    entry["expect"] = expect
    return entry


# ---------------------------------------------------------------- the period tools, by hand

def kpi_values(plain, cur, prev, shift):
    now = plain.tiles(plain.sums(*cur, shift))
    before = plain.tiles(plain.sums(*prev, shift)) if prev else None
    comparable = bool(prev) and plain.coverage(*cur) == "complete" and plain.coverage(*prev) == "complete"
    values = {}
    for key, (better, places) in TILES.items():
        row = {"current": num(now[key], places), "better": exact(better)}
        if prev:
            row["previous"] = num(before[key], places)
        if comparable and now[key] is not None and before[key] is not None:
            delta = now[key] - before[key]
            row["delta"] = [round(delta, 6), round(1.02 * 10 ** -places, 8)] if places else [int(round(delta)), 0]
            shown = round(round(now[key], places) - round(before[key], places), 4)   # the tile reconciles on screen
            if better == "neutral":
                change = "neutral"
            elif shown == 0:
                change = "same"
            else:
                change = "better" if (shown < 0) == (better == "lower") else "worse"
            row["change"] = exact(change)
        else:
            row["delta"] = exact(None)
            row["change"] = exact(None)
        values[f"metric={key}"] = row
    now_days, prev_days = len([d for d in weekdays(*cur) if d in plain.days]), (len([d for d in weekdays(*prev) if d in plain.days]) if prev else None)
    values["$"] = {"comparison": exact("complete" if comparable else "withheld: a window is incomplete or unavailable"),
                   "production_days_current": exact(now_days), "production_days_previous": exact(prev_days),
                   "equal_production_days": exact(None if prev_days is None else now_days == prev_days)}
    coverage = "complete" if plain.coverage(*cur) == "complete" and (not prev or plain.coverage(*prev) == "complete") else \
        ("unavailable" if plain.coverage(*cur) == "unavailable" else "partial")
    return values, coverage


def tile_parts_sum(parts, rates):
    """A tile's dollars by hand: one pricing call per part, summed, as the tool rows of the same scope are."""
    priced = [money(kind, q, gross, minutes, rates, quantum) for kind, q, gross, minutes, quantum in parts]
    usd = [e["usd"] for e in priced if e["usd"][0] is not None]
    if not usd:
        return {"usd": exact(None)}
    return {"usd": [round(sum(u[0] for u in usd), 6), sum(u[1] for u in usd)], "usd_per_year": exact(None)}   # a tile is never a year (#164)


WINDOW_TILE_SUMS = {"trim_pct": ("trim", "trim"), "shear_pct": ("shear", "waste"), "dry_end_pct": ("rejects", "waste"),
                    "bond_pct": ("bond", "waste"), "warp_pct": ("warp", "waste"), "misalignment_pct": ("misalignment", "waste"),
                    "moisture_pct": ("moisture", "waste"), "other_pct": ("other", "waste"), "bale_pct": ("bale", "paper")}


def window_tile_values(plain, span, shift, rates_text=None):
    """The dollars on a window's KPI tiles by hand (the #31b review: from the tool, not the tile's rounded value): each
    waste tile its category's area to 0.1 sq ft on the window's gross, the stop tiles each stop reason's minutes to
    0.01 (the Pareto's rows), maintenance and PM and operator their minutes, on the window's scheduled minutes."""
    rates = rates_of(rates_text)
    t = plain.sums(*span, shift)
    if not t["gross"]:
        return {}
    gross, minutes = round(t["gross"], 1), window_minutes(plain, span, shift)
    one = lambda kind, q: tile_parts_sum([(kind, q, gross, minutes, 0)], rates)
    values = {f"tile_money:metric={m}": one(kind, round(t[key], 1)) for m, (key, kind) in WINDOW_TILE_SUMS.items()}
    # the dry-end tile is its reject reasons' rows, as the waste breakdown and the levers price them (and the chip sums)
    values["tile_money:metric=dry_end_pct"] = tile_parts_sum([("waste", round(t[r], 1), gross, minutes, 0)
                                                              for r in ("bond", "warp", "misalignment", "moisture", "other")], rates)
    values["tile_money:metric=unexplained_pct"] = one("paper", round(t["bale"] - Plain.accounted(t), 1))
    reasons = defaultdict(float)
    for st in plain.between("stops", *span, shift):
        reasons[st.reason] += st.duration_sec / 60
    stops = tile_parts_sum([("downtime", round(m, 2), gross, minutes, 0) for m in reasons.values()], rates)   # whole seconds / 60 never ties at 0.005
    values["tile_money:metric=downtime_pct"] = {**stops, "metrics": exact(["downtime_pct", "downtime_minutes", "stops"])}   # one entry, three tiles
    # the operator and maintenance tiles are the money ledger's (the review of PR #168, item 9): each shift's minutes rounded as
    # the ledger rounds them, and the ledger's printed whole dollars, the lever's line and its line at standard added up
    s = ledger_of(cells_in(plain, *span, shift), rates[3])
    w = whole_by_hand(cells_in(plain, *span), [shift] if shift else [1, 2, 3], rates)
    values["tile_money:metric=maintenance_pm_pct"] = tile_parts_sum([("downtime", s["all"]["maintenance"], gross, minutes, 0),
                                                                     ("downtime", s["minutes"]["planned"], gross, minutes, 0)], rates)
    values["tile_money:metric=operator_pct"] = one("downtime", s["all"]["operator"])
    # every tile prints the money ledger's whole dollars for its line (the review of PR #168's fix round, finding 1): the
    # stop tiles the levers' lines and their lines at standard (and planned maintenance, external stops), each waste tile
    # its line's, the figure the ownership lens and the waste breakdown print
    stops = [("levers", "operator"), ("at", "operator"), ("levers", "maintenance"), ("at", "maintenance")]
    for metric, parts in (("operator_pct", stops[:2]), ("maintenance_pm_pct", [*stops[2:], ("apart", "scheduled")]),
                          ("downtime_pct", [*stops, ("apart", "scheduled"), ("apart", "external")]),
                          *((f"{k}_pct", [("lines", k)]) for k in ("trim", "shear", "dry_end", *FAMILIES, "bale", "unexplained"))):
        if values[f"tile_money:metric={metric}"]["usd"][0] is not None:
            tile_shown(values, f"tile_money:metric={metric}", w, parts)
    return values


def kpi_case(plain, id, period, anchor, shift=None, *, day="2026-09-14", note=""):
    cur = window(period, anchor)
    prev = previous(period, *cur)
    values, coverage = kpi_values(plain, cur, prev, shift)
    values.update(window_tile_values(plain, cur, shift))
    return case(id, "get_period_kpis", {"window": {"period": period, "anchor": anchor}, "compare": True, "shift": shift},
                {"coverage": coverage, "row_count": len(TILES), "values": values}, day=day, note=note)


def quantity_case(plain, id, period, anchor, shift=None, *, day="2026-09-14", note=""):
    """Issue #113: the counts a count question opens with (measure=quantity), a second way from the raw records, beside
    every tile of the KPI tool they are read from. Setup records counted one by one; paper changes as the wet-end run
    records of the window (all shifts) or the distinct runs one shift's setups ran on; order changes as the setup records
    whose change code is O. The KPI tool's tiles and the order-change count beside them must equal them."""
    cur = window(period, anchor)
    prev = previous(period, *cur)
    values, coverage = kpi_values(plain, cur, prev, shift)
    counts = {}
    for side, span in (("current", cur), ("previous", prev)):
        setups = plain.between("dry_end_setups", *span, shift)
        runs = len(plain.between("wet_ends", *span)) if shift is None else len({s.wet_end_id for s in setups})
        counts[side] = (len(setups), runs, sum(1 for s in setups if s.change_code == "O"))
    (setups, runs, orders), (setups_before, runs_before, orders_before) = counts["current"], counts["previous"]
    values["metric=setups"].update(current=exact(setups), previous=exact(setups_before), delta=exact(setups - setups_before))
    values["metric=paper_changes"].update(current=exact(runs), previous=exact(runs_before), delta=exact(runs - runs_before))
    values["$"].update(order_changes=exact(orders), previous_order_changes=exact(orders_before),
                       order_changes_delta=exact(orders - orders_before))
    return case(id, "get_period_kpis", {"window": {"period": period, "anchor": anchor}, "compare": True, "shift": shift},
                {"coverage": coverage, "row_count": len(TILES), "values": values}, day=day, note=note)


def compare_case(plain, id, current, base, shift=None, *, day="2026-09-14", note=""):
    cur, prev = window(*current), window(*base)
    values, coverage = kpi_values(plain, cur, prev, shift)
    return case(id, "compare_periods", {"current_window": {"period": current[0], "anchor": current[1]},
                                        "previous_window": {"period": base[0], "anchor": base[1]}, "shift": shift},
                {"coverage": coverage, "row_count": len(TILES), "values": values}, day=day, note=note)


def pareto_case(plain, id, period, anchor, group_by, measure, shift=None, *, day="2026-09-14", note=""):
    cur = window(period, anchor)
    prev = previous(period, *cur)
    def grouped(span):
        minutes, counts = defaultdict(float), defaultdict(int)
        for st in plain.between("stops", *span, shift):
            key = getattr(st, group_by)
            minutes[key] += st.duration_sec / 60
            counts[key] += 1
        return minutes, counts
    minutes, counts = grouped(cur)
    prev_minutes, prev_counts = grouped(prev)
    prev_available = plain.coverage(*prev) != "unavailable"
    measure_of = minutes if measure == "minutes" else counts
    order = sorted(minutes, key=lambda c: (-measure_of[c], c))
    total = sum(measure_of.values())
    running, values = 0.0, {}
    for category in order:
        running += measure_of[category]
        values[f"category={category}"] = {
            "stops": exact(counts[category]), "minutes": num(minutes[category], 2),
            "share_pct": num(measure_of[category] / total * 100, 2), "cumulative_pct": num(running / total * 100, 2),
            "previous_stops": exact(prev_counts.get(category, 0) if prev_available else None),
            "previous_minutes": num(prev_minutes.get(category, 0.0) if prev_available else None, 2)}
    values["#0"] = {"category": exact(order[0])}
    values["$"] = {"total_minutes": num(sum(minutes.values()), 2), "total_stops": exact(sum(counts.values())),
                   "group_by": exact(group_by), "measure": exact(measure)}
    coverage = "complete" if plain.coverage(*cur) == "complete" and plain.coverage(*prev) == "complete" else "partial"
    return case(id, "get_downtime_pareto", {"window": {"period": period, "anchor": anchor}, "group_by": group_by,
                                            "measure": measure, "shift": shift},
                {"coverage": coverage, "row_count": len(order), "values": values}, day=day, note=note)


def waste_areas(t):
    """Each waste line's area (WASTE order): the dry-end families add to dry_end; the unexplained remainder is
    the bale minus every recorded line."""
    return {"trim": t["trim"], "shear": t["shear"], "changeover": t["changeover"], "cutoff_waste": t["cutoff_waste"],
            "stacker_waste": t["stacker_waste"], "bond": t["bond"], "warp": t["warp"], "misalignment": t["misalignment"],
            "moisture": t["moisture"], "other": t["other"], "dry_end": t["rejects"], "admin": t["admin"], "bale": t["bale"],
            "unexplained": t["bale"] - Plain.accounted(t)}


def waste_case(plain, id, period, anchor, shift=None, *, day="2026-09-14", note=""):
    cur = window(period, anchor)
    prev = previous(period, *cur)
    now, before = plain.sums(*cur, shift), plain.sums(*prev, shift)
    prev_available = plain.coverage(*prev) != "unavailable"
    def areas(t):
        return waste_areas(t)
    a, b = areas(now), areas(before)
    net, prior_net = (t["gross"] - t["trim"] - t["shear"] for t in (now, before))
    values = {}
    for key in WASTE:
        pct = a[key] / now["gross"] * 100
        prior = b[key] / before["gross"] * 100 if prev_available and before["gross"] else None
        values[f"category={key}"] = {
            "sqft": num(a[key], 1), "pct_of_gross": num(pct, 4),
            "previous_sqft": num(b[key], 1) if prev_available else exact(None),
            "previous_pct_of_gross": num(prior, 4),
            "delta_pct_points": [round(pct - prior, 6), 1.02e-4] if prior is not None else exact(None)}
        if key in DRY_END:   # dry-end waste is read against the yield after trim and shear too (issue #101)
            values[f"category={key}"]["pct_of_yield"] = num(a[key] / net * 100, 4)
            values[f"category={key}"]["previous_pct_of_yield"] = num(b[key] / prior_net * 100, 4) if prev_available and prior_net else exact(None)
    good = now["gross"] - sum(a[k] for k in GOOD_LINES)
    # Two roads to good output: the window's line totals off its gross, and each setup's own good output summed.
    by_setup = sum(good_of(s) for s in plain.between("dry_end_setups", *cur, shift))
    if abs(by_setup - good) > 0.01:
        raise AssertionError(f"{id}: good output by setup {by_setup} is not gross minus the window's lines {good}")
    values["$"] = {"gross_sqft": num(now["gross"], 1), "previous_gross_sqft": num(before["gross"], 1) if prev_available else exact(None),
                   "good_output_sqft": num(good, 1), "good_output_pct": num(good / now["gross"] * 100, 4),
                   "yield_sqft": num(net, 1)}
    coverage = "complete" if plain.coverage(*cur) == "complete" and plain.coverage(*prev) == "complete" else "partial"
    return case(id, "get_waste_breakdown", {"window": {"period": period, "anchor": anchor}, "shift": shift},
                {"coverage": coverage, "row_count": len(WASTE), "values": values}, day=day, note=note)


def profile_case(plain, id, period, anchor, shift=None, *, day="2026-09-14", note=""):
    cur = window(period, anchor)
    days = sorted({sh.production_date for sh in plain.between("shifts", *cur, shift)})
    scheduled = defaultdict(int)
    for sh in plain.between("shifts", *cur, shift):
        scheduled[sh.production_date] += sh.scheduled_minutes
    per_day = defaultdict(lambda: [0, 0.0])
    for st in plain.between("stops", *cur, shift):
        per_day[st.production_date][0] += 1
        per_day[st.production_date][1] += st.duration_sec / 60
    values, profile = {}, {name: [0, 0, 0.0] for name in WEEKDAYS}
    for text in days:
        d = date(int(text[:4]), int(text[4:6]), int(text[6:]))
        count, minutes = per_day[text]
        values[f"production_day={d.isoformat()}"] = {
            "weekday": exact(WEEKDAYS[d.weekday()]), "stops": exact(count), "minutes": num(minutes, 2),
            "minutes_per_stop": [round(minutes / count, 6), 0.011] if count else exact(None),
            # the tool divides the displayed (2-dp) minutes so the row reconciles on screen
            "downtime_pct": [round(minutes / scheduled[text] * 100, 6), round(0.005 / scheduled[text] * 100 + 0.51e-4, 8)]}
        bucket = profile[WEEKDAYS[d.weekday()]]
        bucket[0] += 1
        bucket[1] += count
        bucket[2] += minutes
    for name, (n_days, count, minutes) in profile.items():
        values[f"weekday_profile:weekday={name}"] = {
            "days": exact(n_days), "stops": exact(count), "minutes": [round(minutes, 6), 0.03],
            "stops_per_day": [round(count / n_days, 6), 0.006] if n_days else exact(None),
            "minutes_per_day": [round(minutes / n_days, 6), 0.03] if n_days else exact(None)}
    return case(id, "get_stops_profile", {"window": {"period": period, "anchor": anchor}, "shift": shift},
                {"coverage": plain.coverage(*cur), "row_count": len(days), "values": values}, day=day, note=note)


def grade_case(plain, id, period, anchor, shift=None, *, day="2026-09-14", note=""):
    cur = window(period, anchor)
    prev = previous(period, *cur)
    available = plain.coverage(*prev) != "unavailable"
    by_grade, before = defaultdict(list), defaultdict(float)
    for s in plain.between("dry_end_setups", *cur, shift):
        by_grade[s.quality_id].append(s)
    for s in plain.between("dry_end_setups", *prev, shift):
        before[s.quality_id] += s.total_produced_sqft
    total = sum(s.total_produced_sqft for group in by_grade.values() for s in group)
    values = {"$": {"total_volume_msf": num(total / 1000, 1)}}
    for grade, mine in by_grade.items():
        gross, feet = sum(s.total_produced_sqft for s in mine), sum(s.lineal_ft for s in mine)
        running = sum(s.elapsed_seconds - s.stop_time_sec for s in mine) / 60
        elapsed = sum(s.elapsed_seconds for s in mine) / 60
        run_fpm = feet / running
        values[f"grade={grade}"] = {
            "target_fpm": exact(float(GRADES[grade])), "setups": exact(len(mine)), "wet_ends": exact(len({s.wet_end_id for s in mine})),
            "lineal_ft": num(feet, 1), "volume_msf": num(gross / 1000, 1), "share_of_volume_pct": num(gross / total * 100, 4),
            "speed_run_fpm": num(run_fpm, 1), "speed_elapsed_fpm": num(feet / elapsed, 1),
            # the tool divides the displayed (1-dp) speed by the target
            "speed_to_target_pct": [round(run_fpm / GRADES[grade] * 100, 6), round(0.05 / GRADES[grade] * 100 + 0.051, 6)],
            "setup_stops": exact(sum(s.number_of_stops for s in mine)), "setup_stop_minutes": num(sum(s.stop_time_sec for s in mine) / 60, 1),
            "downtime_pct_of_elapsed": num(sum(s.stop_time_sec for s in mine) / sum(s.elapsed_seconds for s in mine) * 100, 4),
            "lineal_per_setup": num(feet / len(mine), 1), "lineal_per_wet_end": num(feet / len({s.wet_end_id for s in mine}), 1),
            "trim_pct": num(sum(s.trim_sqft for s in mine) / gross * 100, 4),
            "dry_end_pct": num(sum(dry_end(s) for s in mine) / sum(s.total_produced_sqft - s.trim_sqft - s.chop_sqft for s in mine) * 100, 4),
            "previous_volume_msf": num(before[grade] / 1000, 1) if available else exact(None),
            "delta_volume_msf": [round(gross / 1000 - round(before[grade] / 1000, 1), 6), 0.11] if available else exact(None)}
    coverage = "complete" if plain.coverage(*cur) == "complete" and plain.coverage(*prev) == "complete" else "partial"
    return case(id, "get_grade_totals", {"window": {"period": period, "anchor": anchor}, "shift": shift},
                {"coverage": coverage, "row_count": len(by_grade), "values": values}, day=day, note=note)


def rollstock_case(plain, id, period, anchor, shift=None, *, day="2026-09-14", note=""):
    """Paper consumed per grade and web width. All shifts: the wet-end records by the production day
    they started on. One shift: the setups that shift ran, grouped by their run's grade and width, with
    distinct wet ends as the run count."""
    cur = window(period, anchor)
    prev = previous(period, *cur)
    available = plain.coverage(*prev) != "unavailable"

    def cells(span):
        out = defaultdict(lambda: {"runs": set(), "feet": 0.0, "gross": 0.0})
        if shift is None:
            for w in plain.between("wet_ends", *span):
                cell = out[(w.quality_id, w.web_width_in)]
                cell["runs"].add(w.wet_end_id)
                cell["feet"] += w.lineal_ft
                cell["gross"] += w.total_produced_sqft
        else:
            for s in plain.between("dry_end_setups", *span, shift):
                cell = out[(s.quality_id, s.web_width_in)]
                cell["runs"].add(s.wet_end_id)
                cell["feet"] += s.lineal_ft
                cell["gross"] += s.total_produced_sqft
        return out
    now, before = cells(cur), cells(prev)
    total_feet = sum(c["feet"] for c in now.values())
    total_gross = sum(c["gross"] for c in now.values())
    total_runs = sum(len(c["runs"]) for c in now.values())
    prev_feet = sum(c["feet"] for c in before.values())
    prev_gross = sum(c["gross"] for c in before.values())
    prev_runs = sum(len(c["runs"]) for c in before.values())
    values = {"$": {"total_lineal_ft": num(total_feet, 1), "total_msf": num(total_gross / 1000, 1), "paper_runs": exact(total_runs),
                    "lineal_per_run": num(total_feet / total_runs, 1),
                    "previous_total_lineal_ft": num(prev_feet, 1) if available else exact(None),
                    "previous_total_msf": num(prev_gross / 1000, 1) if available else exact(None),
                    "previous_paper_runs": exact(prev_runs) if available else exact(None),
                    # the tool subtracts the two displayed (1-dp) totals
                    "delta_lineal_ft": [round(total_feet - prev_feet, 6), 0.11] if available else exact(None),
                    "delta_msf": [round((total_gross - prev_gross) / 1000, 6), 0.11] if available else exact(None)}}
    for (grade, width), cell in now.items():
        prior = before.get((grade, width), {"runs": set(), "feet": 0.0, "gross": 0.0})
        feet, gross, runs = cell["feet"], cell["gross"], len(cell["runs"])
        values[f"label={grade} {width:g} in"] = {
            "grade": exact(grade), "width_in": num(float(width), 1), "paper_runs": exact(runs),
            "lineal_ft": num(feet, 1), "msf": num(gross / 1000, 1), "share_of_feet_pct": num(feet / total_feet * 100, 4),
            "lineal_per_run": num(feet / runs, 1),
            "previous_paper_runs": exact(len(prior["runs"])) if available else exact(None),
            "previous_lineal_ft": num(prior["feet"], 1) if available else exact(None),
            "previous_msf": num(prior["gross"] / 1000, 1) if available else exact(None),
            "delta_lineal_ft": [round(feet - prior["feet"], 6), 0.11] if available else exact(None),
            "delta_msf": [round((gross - prior["gross"]) / 1000, 6), 0.11] if available else exact(None)}
    coverage = "complete" if plain.coverage(*cur) == "complete" and plain.coverage(*prev) == "complete" else "partial"
    return case(id, "get_rollstock", {"window": {"period": period, "anchor": anchor}, "shift": shift},
                {"coverage": coverage, "row_count": len(now), "values": values}, day=day, note=note)


def overrun_case(plain, id, period, anchor, shift=None, *, day="2026-09-14", note=""):
    cur = window(period, anchor)
    lines = defaultdict(list)
    for s in plain.between("dry_end_setups", *cur, shift):
        for c in s.lanes:
            lines[c.cutoff_allocation].append(c)
    lines["all knives"] = [c for k in sorted(k for k in lines if k != "all knives") for c in lines[k]]
    values = {"$": {"band_pct": exact(2.0), "window_pct": exact(10.0)}}
    for key, mine in lines.items():
        label = key if key == "all knives" else f"knife {key}"
        nominal, actual = sum(c.nominal_cuts for c in mine), sum(c.actual_cuts for c in mine)
        over = sum(1 for c in mine if (c.actual_cuts - c.nominal_cuts) / c.nominal_cuts * 100 > 2)
        under = sum(1 for c in mine if (c.actual_cuts - c.nominal_cuts) / c.nominal_cuts * 100 < -2)
        values[f"knife={label}"] = {
            "lines": exact(len(mine)), "nominal_cuts": exact(nominal), "actual_cuts": exact(actual), "delta_cuts": exact(actual - nominal),
            "overrun_pct": num((actual - nominal) / nominal * 100, 2),
            "nominal_sheets": exact(sum(c.nominal_cuts * c.number_of_outs for c in mine)),
            "actual_sheets": exact(sum(c.actual_cuts * c.number_of_outs for c in mine)),
            "over_sheets": exact(sum((c.actual_cuts - c.nominal_cuts) * c.number_of_outs for c in mine if c.actual_cuts > c.nominal_cuts)),
            "under_sheets": exact(sum((c.nominal_cuts - c.actual_cuts) * c.number_of_outs for c in mine if c.actual_cuts < c.nominal_cuts)),
            "lines_inside_band_pct": num((len(mine) - over - under) / len(mine) * 100, 1),
            "lines_over_pct": num(over / len(mine) * 100, 1), "lines_under_pct": num(under / len(mine) * 100, 1)}
    return case(id, "get_overrun", {"window": {"period": period, "anchor": anchor}, "shift": shift},
                {"coverage": plain.coverage(*cur), "row_count": len(lines), "values": values}, day=day, note=note)


def _ntile_first(values_desc, buckets=5):
    """How many of n values (already sorted descending) land in DuckDB's first ntile bucket:
    the first n % buckets buckets hold one extra row."""
    n = len(values_desc)
    return n // buckets + (1 if n % buckets else 0)


def _median(values):
    ordered = sorted(values)
    n = len(ordered)
    return ordered[n // 2] if n % 2 else (ordered[n // 2 - 1] + ordered[n // 2]) / 2


def speed_case(plain, id, period, anchor, slice_by="width", shift=None, *, day="2026-09-14", note=""):
    cur = window(period, anchor)
    crews = {(sh.production_date, sh.shift_number): sh.group_name for sh in plain.between("shifts", *cur, shift)}
    cells, short = defaultdict(list), 0
    for s in plain.between("dry_end_setups", *cur, shift):
        run_min = (s.elapsed_seconds - s.stop_time_sec) / 60
        if run_min < 2.0:
            short += 1
            continue
        key = (s.quality_id, f"{s.web_width_in:g} in" if slice_by == "width" else crews[(s.production_date, s.shift_number)])
        cells[key].append((s.lineal_ft / run_min, s.lineal_ft, run_min, dry_end(s), s.total_produced_sqft - s.trim_sqft - s.chop_sqft))
    values, total, thin = {}, 0.0, 0
    for (grade, slc), rows in cells.items():
        rows.sort(key=lambda r: -r[0])
        feet, run = sum(r[1] for r in rows), sum(r[2] for r in rows)
        typical = feet / run
        entry = {"setups": exact(len(rows)), "lineal_ft": num(feet, 1), "run_minutes": num(run, 1),
                 "typical_fpm": num(typical, 1), "median_setup_fpm": num(_median([r[0] for r in rows]), 1),
                 "typical_pct_of_target": [round(typical / GRADES[grade] * 100, 6), round(0.05 / GRADES[grade] * 100 + 0.051, 6)],
                 "target_fpm": exact(float(GRADES[grade]))}
        if len(rows) >= 10:
            k = _ntile_first([r[0] for r in rows])
            best_rows, rest_rows = rows[:k], rows[k:]
            best = sum(r[1] for r in best_rows) / sum(r[2] for r in best_rows)
            best_pct = sum(r[3] for r in best_rows) / sum(r[4] for r in best_rows) * 100
            rest_pct = sum(r[3] for r in rest_rows) / sum(r[4] for r in rest_rows) * 100
            hours = (run - feet / best) / 60
            total += hours
            entry.update({"best_fifth_fpm": num(best, 1), "gap_fpm": [round(best - typical, 6), 0.11],
                          "opportunity_hours": num(hours, 2), "best_fifth_dry_end_pct": num(best_pct, 4),
                          "rest_dry_end_pct": num(rest_pct, 4), "reject_penalty_points": [round(best_pct - rest_pct, 6), 1.02e-4],
                          "status": exact("ok")})
            values[f"label={grade} · {slc}"] = entry
        else:
            thin += 1   # listed in thin_cells, never a row
    values["$"] = {"excluded_short_setups": exact(short), "min_run_minutes": exact(2.0), "min_setups": exact(10),
                   "total_opportunity_hours": [round(total, 6), 0.02 * max(1, len(cells))]}
    return case(id, "get_speed_opportunity", {"window": {"period": period, "anchor": anchor}, "slice_by": slice_by, "shift": shift},
                {"coverage": plain.coverage(*cur), "row_count": len(cells) - thin, "values": values}, day=day, note=note)


def trend_case(plain, id, metric, weeks, anchor, shift=None, *, day="2026-09-14", note="", max_ms=None):
    last_start, last_end = window("week", anchor)
    values, missing, rows = {}, [], 0
    for back in range(weeks - 1, -1, -1):
        start, end = last_start - timedelta(days=7 * back), last_end - timedelta(days=7 * back)
        coverage = plain.coverage(start, end)
        if coverage == "unavailable":
            missing.append(start.isoformat())
            continue
        rows += 1
        value = plain.tiles(plain.sums(start, end, shift))[metric]
        values[f"week_start={start.isoformat()}"] = {
            "week_end": exact(end.isoformat()), "value": num(value, TREND_PLACES[metric]),
            "production_days": exact(len([d for d in weekdays(start, end) if d in plain.days])),
            "partial": exact(coverage != "complete")}
    values["$"] = {"missing_weeks": exact(missing), "weeks_requested": exact(weeks), "metric": exact(metric)}
    all_complete = rows and not missing and all(v["partial"][0] is False for k, v in values.items() if k != "$")
    return case(id, "get_trend", {"metric": metric, "weeks": weeks, "anchor": anchor, "shift": shift},
                {"coverage": "complete" if all_complete else "partial", "row_count": rows, "values": values},
                day=day, note=note, max_ms=max_ms)


# ---------------------------------------------------------------- the daily tools, by hand

def day_setups(plain, day, shift, corrupt=False):
    span = (date.fromisoformat(day),) * 2
    setups = sorted(plain.between("dry_end_setups", *span, shift), key=lambda s: (s.start, s.setup_id))
    excluded = []
    if corrupt and shift == 2:
        # The corrupt toggle overwrites trim on the first setup of shift 2 with an impossible
        # area; validation refuses it and the record is excluded with its raw values.
        bad = setups.pop(0)
        excluded.append({"record_id": bad.setup_id, "shift": 2, "error_match": "Waste/gross",
                         "raw": {"trim_sqft": CORRUPT_TRIM_SQFT, "lineal_ft": bad.lineal_ft,
                                 "total_produced_sqft": bad.total_produced_sqft}})
    return setups, excluded


def kpi_row(id, setups, stops, seconds):
    """A KPI row by hand over these setups and stops, downtime over `seconds` of scheduled time (a shift's 28,800, or a
    day's shifts' sum): every figure a ratio of the sums, as the daily tools state them."""
    feet = sum(s.lineal_ft for s in setups)
    gross = sum(s.total_produced_sqft for s in setups)
    trim, shear, rejects = (sum(s.trim_sqft for s in setups), sum(s.chop_sqft for s in setups), sum(dry_end(s) for s in setups))
    kinds = defaultdict(float)
    for st in stops:
        kinds[st.kind] += st.duration_sec
    net = gross - trim - shear   # dry-end waste's denominator: the yield after trim and shear (issue #101)
    wet_ends = len({s.wet_end_id for s in setups})
    row = {
        "valid_setups": exact(len(setups)), "paper_changes": exact(wet_ends),
        "speed_to_target_pct": approx(feet / sum(GRADES[s.quality_id] * s.elapsed_seconds / 60 for s in setups) * 100),
        "observed_lineal_ft": approx(feet), "observed_shift_fpm": approx(feet / (seconds / 60)),
        "gross_sqft": approx(gross), "estimated_good_sqft": approx(sum(good_of(s) for s in setups)),
        "trim_sqft": approx(trim), "shear_sqft": approx(shear), "reject_sqft": approx(rejects),
        "changeover_sqft": approx(sum(line_sqft(s, "shear") for s in setups)), "waste_board_sqft": approx(sum(boards(s) for s in setups)),
        "admin_sqft": approx(sum(line_sqft(s, "excluded") for s in setups)),
        "throughput_in": approx(gross / feet * 12),
        "trim_pct": approx(trim / gross * 100), "shear_pct": approx(shear / gross * 100), "dry_end_pct": approx(rejects / net * 100),
        "yield_sqft": approx(net), "op_maint_pct": approx((kinds["Maintenance"] + kinds["Operator"]) / seconds * 100),
        "maintenance_pct": approx(kinds["Maintenance"] / seconds * 100),
        "operator_pct": approx(kinds["Operator"] / seconds * 100),
        "pm_pct": approx(kinds["Scheduled"] / seconds * 100),
        "downtime_pct": approx(sum(kinds.values()) / seconds * 100),
        "lineal_per_setup": approx(feet / len(setups)), "lineal_per_wet_end": approx(feet / wet_ends),
        "setups_above_trim_target": exact(sum(1 for s in setups if s.trim_sqft / s.total_produced_sqft * 100 > 3.25)),
    }
    lines = trim + shear + rejects + sum(line_sqft(s, "shear") + boards(s) + line_sqft(s, "excluded") for s in setups)
    if setups and abs(gross - lines - sum(good_of(s) for s in setups)) > 0.01:   # the line totals against each setup's own
        raise AssertionError(f"{id}: good output by setup is not gross minus the lines")
    return row


def day_kpi_case(plain, id, day, shift, corrupt=False, note=""):
    setups, excluded = day_setups(plain, day, shift, corrupt)
    stops = plain.between("stops", date.fromisoformat(day), date.fromisoformat(day), shift)
    row = kpi_row(id, setups, stops, SCHEDULED_SECONDS)
    expect = {"coverage": "incomplete" if excluded else "complete", "row_count": 1, "values": {"#0": row}}
    if excluded:
        expect["excluded_records"] = excluded
    return case(id, "get_shift_kpis", {"shift": shift}, expect, day=day, corrupt=corrupt, note=note)


def day_total_kpi_case(plain, id, day, shifts=(1, 2, 3), corrupt=False, note=""):
    """get_day_kpis by hand (issue #177): the day's KPI row across the listed shifts that are complete, each figure a ratio
    of the day's sums (speed over 480 minutes a shift, downtime over the shifts' scheduled seconds), never an average of the
    shifts' percents. On corrupt data shift 2 holds the refused record, so it is named in excluded_shifts and left out."""
    bad = {2} if corrupt and 2 in shifts else set()
    counted = [n for n in shifts if n not in bad]
    span = date.fromisoformat(day)
    setups = [s for n in counted for s in day_setups(plain, day, n)[0]]
    stops = [st for n in counted for st in plain.between("stops", span, span, n)]
    row = kpi_row(id, setups, stops, SCHEDULED_SECONDS * len(counted))
    row.update({"shifts_counted": exact(counted), "scheduled_minutes": exact(480 * len(counted))})
    values = {"#0": row, "$": {"shift": exact(None), "excluded_shifts": exact(sorted(bad))},
              # the counts a day card leads with (notes, orders), each a detail with its own records: the shifts' stops,
              # those with a comment, and their order lanes
              "details:count=stops": {"stops": exact(len(stops)), "stops_with_note": exact(sum(1 for st in stops if (st.comment or "").strip()))},
              "details:count=order_fragments": {"order_fragments": exact(sum(len(s.lanes) for s in setups))}}
    for n in shifts:
        values[f"shifts:shift={n}"] = {"coverage": exact("incomplete" if n in bad else "complete")}
    expect = {"coverage": "complete", "row_count": 1, "values": values}
    if bad:
        expect["excluded_records"] = day_setups(plain, day, 2, corrupt=True)[1]
    return case(id, "get_day_kpis", {"shifts": list(shifts)}, expect, day=day, corrupt=corrupt, note=note)


def day_downtime_case(plain, id, day, shift, group_by="reason", kind=None, note=""):
    minutes, stops, planned = defaultdict(float), defaultdict(int), defaultdict(lambda: True)
    for st in plain.between("stops", date.fromisoformat(day), date.fromisoformat(day), shift):
        if kind is None or st.kind == kind:
            minutes[getattr(st, group_by)] += st.duration_sec / 60
            stops[getattr(st, group_by)] += 1
            planned[getattr(st, group_by)] &= st.kind == "Scheduled"
    order = sorted(minutes, key=lambda c: (planned[c], -minutes[c], c))   # planned maintenance is scheduled time: last (issue #101)
    values = {f"category={c}": {"down_minutes": approx(minutes[c]), "shift_percent": approx(minutes[c] * 60 / SCHEDULED_SECONDS * 100),
                                "stops": exact(stops[c]), "minutes_per_stop": approx(minutes[c] / stops[c]), "scheduled": exact(planned[c])}
              for c in order}
    if order:
        values["#0"] = {"category": exact(order[0])}
    return case(id, "get_downtime_breakdown", {"shift": shift, "group_by": group_by, "kind": kind},
                {"coverage": "complete", "row_count": len(order), "values": values}, day=day, note=note)


def day_quality_case(plain, id, day, shift, note=""):
    setups, _ = day_setups(plain, day, shift)
    area = defaultdict(float)
    for s in setups:
        for r in s.rejects:
            if LINE[r.category] == "dry_end":
                area[FAMILY[r.category]] += r.sqft
    order = sorted(area, key=lambda c: (-area[c], c))
    values = {f"reason={r}": {"rejected_sqft": approx(area[r])} for r in order}
    values["#0"] = {"reason": exact(order[0])}
    return case(id, "get_quality_breakdown", {"shift": shift},
                {"coverage": "complete", "row_count": len(order), "values": values}, day=day, note=note)


# ---------------------------------------------------------------- dollars (issue #31), by hand
# The post's numbers, typed here on purpose: this second computation never reads the application's
# cost model for a number (`check_rates()` confirms the two agree on the defaults).
PAPER, HOUR, TRIM_TARGET = 55.0, 1200.0, 3.0   # the trim target is the owner's (issue #101); 3.25% is the flag
MSF_PER_MIN = 675 * 96 / 12 / 1000          # one minute at the required 675 ft/min on 96 in net = 5.4 MSF
ANNUAL_MSF = 3_600_000 / 2                   # the post's 3.6M MSF a year across two machines, per machine
DAYS_A_YEAR = ANNUAL_MSF / 7000              # the post's production days a year: 1.8M MSF / 7,000 MSF a day
SQFT_KINDS = ("trim", "waste", "paper")
WASTE_PRICING = {"trim": "trim", "bale": "paper", "unexplained": "paper"}   # every other category is waste board
# The owner's bands (targets.json), read from the file itself: each lever is its gap to its band (issue #164).
_BANDS = {b["id"]: b for b in json.loads((ROOT / "src" / "investigator" / "targets.json").read_text())["bands"]}
BAND = {k: _BANDS[k]["target"] for k in ("shear", "dry_end", "operator", "maintenance")}


def rates_of(text):
    """'paper:66,hour:1500,margin:40' -> (paper, hour, margin, trim target), the defaults filled in."""
    found = dict(item.split(":") for item in text.split(",")) if text else {}
    return (float(found.get("paper", PAPER)), float(found.get("hour", HOUR)),
            float(found["margin"]) if "margin" in found else None, float(found.get("trim", TRIM_TARGET)))


def money(kind, qty, gross, minutes, rates, quantum=0.0):
    """The dollar fields of one priced quantity, each [expected, tolerance]. `quantum` is the display
    rounding of the quantity the tool priced (0.1 sq ft, 0.01 min): one step of it is allowed. A price is the
    window's own dollars: nothing is annualized from it (issue #164, the owner's call 3)."""
    paper, hour, margin, _ = rates
    if qty < 0:
        return {"usd": exact(None), "contribution_status": exact("not priced")}
    if kind in SQFT_KINDS:
        msf = qty / 1000
        paper_usd = msf * paper
        run_min = msf / MSF_PER_MIN if kind == "waste" else 0.0
        not_made = msf if kind == "waste" else 0.0
        per_unit = paper / 1000 + (hour / 60 / MSF_PER_MIN / 1000 if kind == "waste" else 0) + (margin or 0) / 1000
    else:
        paper_usd, run_min, not_made = 0.0, qty, qty * MSF_PER_MIN
        per_unit = hour / 60 + (margin or 0) * MSF_PER_MIN
    machine = run_min / 60 * hour
    tol = round(0.011 + 1.01 * quantum * per_unit, 6)
    # a waste row's dollars are its two parts to the cent, added (its formula states them so: PR #168, the review of 82c0994)
    usd = round(paper_usd, 2) + round(machine, 2) if kind == "waste" else paper_usd + machine
    out = {"paper_usd": [round(paper_usd, 6), tol] if kind in SQFT_KINDS else exact(None),
           "machine_time_usd": [round(machine, 6), tol], "usd": [round(usd, 6), tol],
           "usd_per_year": exact(None), "msf_not_made": [round(not_made, 6), 0.0011 + quantum * MSF_PER_MIN]}
    if margin is None:
        out.update({"contribution_usd": exact(None), "contribution_usd_per_year": exact(None), "contribution_status": exact("margin not set")})
    else:
        out.update({"contribution_usd": [round(not_made * margin, 6), tol], "contribution_usd_per_year": exact(None),
                    "contribution_status": exact("set")})
    return out


def window_minutes(plain, span, shift):
    days = {sh.production_date for sh in plain.between("shifts", *span, shift)}
    return len(days) * (480 if shift else 1440)


# ---------------------------------------------------------------- the one money ledger (issue #164), by hand
# Each lever is its gap to its band in targets.json: speed under each grade's trailing-year baseline (each wet-end run's
# part in a shift against the baseline through its own day), side trim over the trim target, shear over 0.75% of gross,
# dry end over 1% of the yield after trim and shear, operator and unplanned maintenance downtime over 2.5% of the shift's
# scheduled minutes. A cell is one shift of one day; each cell's gap is rounded (0.1 sq ft, 0.01 min) and a window's is
# the sum of its cells'. A yearly figure is the period to date's: its dollars per production day x the post's days a year.
LEVER_KIND = {"speed": "speed", "trim": "trim", "shear": "waste", "dry_end": "waste", "operator": "downtime", "maintenance": "downtime"}
LEVERS = tuple(LEVER_KIND)
BANDED = ("trim", "shear", "dry_end", "operator", "maintenance")
MINUTE_LEVERS = ("speed", "operator", "maintenance")
BUCKET = {"speed": "Speed", "trim": "Trim", "shear": "Shear", "dry_end": "Dry-end", "operator": "Operator stops", "maintenance": "Maintenance stops"}
FAMILIES = ("bond", "warp", "misalignment", "moisture", "other")
_BASELINES = {}


def day_baseline(plain, day):
    """Each grade's baseline through `day` (grade_baselines), computed once per day."""
    if day not in _BASELINES:
        _BASELINES[day] = grade_baselines(plain, day)[0]
    return _BASELINES[day]


def cell_of(plain, day, shift, setups):
    """One shift of one day by hand, rounded as the ledger rounds a cell: its areas from the setups' own fields, reject
    lines and lanes, its minutes from the stops by the kind the owner counts them as, its speed gap from its runs."""
    span = (day, day)
    stops = plain.between("stops", *span, shift)
    record = plain.between("shifts", *span, shift)
    kinds = defaultdict(float)
    for st in stops:
        kinds[st.kind] += st.duration_sec / 60
    fam = defaultdict(float)
    for s in setups:
        for r in s.rejects:
            if LINE[r.category] == "dry_end":
                fam[FAMILY[r.category].lower()] += r.sqft
    runs = defaultdict(lambda: [0.0, 0.0])
    for s in setups:
        runs[(s.wet_end_id, s.quality_id)][0] += s.lineal_ft
        runs[(s.wet_end_id, s.quality_id)][1] += (s.elapsed_seconds - s.stop_time_sec) / 60
    base = day_baseline(plain, day)
    short, under = 0.0, 0
    for (_, grade), (feet, minutes) in runs.items():
        if minutes > 0 and base.get(grade):
            gap = max(0.0, base[grade] * minutes - feet)
            short += gap / base[grade]
            under += gap > 0
    flag = _BANDS["trim"]["flag"]   # the owner's per-setup trim flag, 3.25% (targets.json)
    c = {"day": day, "shift": shift, "setups": len(setups),
         "flag_setups": sum(1 for s in setups if s.total_produced_sqft and s.trim_sqft / s.total_produced_sqft * 100 > flag),
         "gross": round(sum(s.total_produced_sqft for s in setups), 1), "trim": round(sum(s.trim_sqft for s in setups), 1),
         "shear": round(sum(s.chop_sqft for s in setups), 1), "dry_end": round(sum(dry_end(s) for s in setups), 1),
         **{k: round(fam[k], 1) for k in FAMILIES},
         "changeover": round(sum(line_sqft(s, "shear") for s in setups), 1), "admin": round(sum(line_sqft(s, "excluded") for s in setups), 1),
         "cutoff_waste": round(sum(l.cutoff_waste_sqft for s in setups for l in s.lanes), 1),
         "stacker_waste": round(sum(l.stacker_waste_sqft for s in setups for l in s.lanes), 1),
         "bale": round(sum(sh.bale_sqft for sh in record), 1), "scheduled": round(sum(sh.scheduled_minutes for sh in record), 2),
         "maintenance": round(kinds["Maintenance"], 2), "operator": round(kinds["Operator"], 2), "planned": round(kinds["Scheduled"], 2),
         "external": round(kinds[EXTERNAL_KIND], 2), "feet": round(sum(s.lineal_ft for s in setups), 1),
         "speed": round(short, 2), "runs": len([1 for (_, g), (_, m) in runs.items() if m > 0 and base.get(g)]), "runs_under": under}
    return c


def cells_in(plain, start, end, shift=None):
    """Every cell of [start, end] (one shift, or all), from the shift records."""
    out = []
    for sh in sorted(plain.between("shifts", start, end, shift), key=lambda sh: (sh.production_date, sh.shift_number)):
        day = date(int(sh.production_date[:4]), int(sh.production_date[4:6]), int(sh.production_date[6:]))
        out.append(cell_of(plain, day, sh.shift_number, plain.between("dry_end_setups", day, day, sh.shift_number)))
    return out


def gaps_of(c, target):
    """One cell's quantity above each band, rounded as the ledger rounds it."""
    return {"speed": c["speed"], "trim": round(max(0.0, c["trim"] - target / 100 * c["gross"]), 1),
            "shear": round(max(0.0, c["shear"] - BAND["shear"] / 100 * c["gross"]), 1),
            "dry_end": round(max(0.0, c["dry_end"] - BAND["dry_end"] / 100 * (c["gross"] - c["trim"] - c["shear"])), 1),
            "operator": round(max(0.0, c["operator"] - BAND["operator"] / 100 * c["scheduled"]), 2),
            "maintenance": round(max(0.0, c["maintenance"] - BAND["maintenance"] / 100 * c["scheduled"]), 2)}


def ledger_of(cells, target):
    """A window's ledger by hand: each lever's quantity above its band, all recorded, at standard; every waste line."""
    gaps = [gaps_of(c, target) for c in cells]
    places = lambda k: 2 if k in MINUTE_LEVERS else 1
    s = {"cells": len(cells), "days": len({c["day"] for c in cells if c["setups"]}),
         "gross": round(sum(c["gross"] for c in cells), 1), "scheduled": round(sum(c["scheduled"] for c in cells), 2),
         "over": {k: round(sum(g[k] for g in gaps), places(k)) for k in LEVERS}, "over_cells": {k: sum(g[k] > 0 for g in gaps) for k in LEVERS},
         "all": {k: round(sum(c[k] for c in cells), places(k)) for k in BANDED},
         "lines": {k: round(sum(c[k] for c in cells), 1) for k in ("trim", "shear", "dry_end", *FAMILIES, "changeover", "admin",
                                                                  "cutoff_waste", "stacker_waste", "bale")},
         "minutes": {k: round(sum(c[k] for c in cells), 2) for k in ("planned", "external", "maintenance", "operator")},
         "runs": sum(c["runs"] for c in cells), "runs_under": sum(c["runs_under"] for c in cells), "feet": round(sum(c["feet"] for c in cells), 1)}
    s["at"] = {k: round(s["all"][k] - s["over"][k], places(k)) for k in BANDED}
    lines = s["lines"]
    lines["boards"] = round(lines["cutoff_waste"] + lines["stacker_waste"], 1)
    lines["unexplained"] = round(lines["bale"] - sum(lines[k] for k in ("trim", "shear", "dry_end", "changeover", "admin", "cutoff_waste", "stacker_waste")), 1)
    lines["yield"] = round(s["gross"] - lines["trim"] - lines["shear"], 1)
    return s


def ptd_span(plain, through):
    """The period to date of `through`, by this script's own calendar: the 4-4-5 period containing it, from its first day
    inside the records; a period holding fewer than five production days reads its rate with the period before it."""
    last = min(through, max(plain.days))
    start, _ = fiscal_bounds(last)
    first = min(plain.days)
    if len([d for d in plain.days if start <= d <= last]) < 5 and start > first:
        start = fiscal_bounds(start - timedelta(days=1))[0]
    return max(start, first), last


def ptd_of(plain, through, shift, rates):
    """The period to date's ledger and each lever's dollars a year at this period's rate: each shift's printed whole dollars,
    its cells' added up (the coordinator's review of 82c0994, item 2), per its own production day x the post's days a year, and
    a scope of several shifts theirs added up (the review of 2510d38, item 1: the shift cards' yearly figures add to the
    all-shifts card's)."""
    cells = cells_in(plain, *ptd_span(plain, through), shift)
    s = ledger_of(cells, rates[3])
    w = whole_by_hand(cells, [shift] if shift else [1, 2, 3], rates)
    s["shift_days"] = {sh: len({c["day"] for c in cells if c["shift"] == sh and c["setups"]}) for sh in w["shifts"]}
    s["whole"] = w
    out = {}
    for k in LEVERS:
        priced = money(LEVER_KIND[k], s["over"][k], None, None, rates)
        usd = round(priced["usd"][0], 2)
        margin = None if priced["contribution_usd"][0] is None else round(priced["contribution_usd"][0], 2)
        enough = s["days"] >= MIN_RATE_DAYS   # fewer production days state no yearly figure (the coordinator's default, PR #168)
        out[k] = (usd, year_by_shift(s, "levers", k),
                  None if margin is None or not enough else round(margin / s["days"] * DAYS_A_YEAR))
    return s, out


def year_by_shift(s, group, key):
    """A period to date's yearly figure of one lever or line, by hand: each shift's printed whole dollars of it / the shift's
    production days x the post's days a year, to the dollar, added up; none when a shift has fewer than five production days."""
    years = [round(s["whole"]["shifts"][sh][group][key] / days * DAYS_A_YEAR) if days >= MIN_RATE_DAYS else None
             for sh, days in s["shift_days"].items()]
    return None if not years or None in years else sum(years)


# ---------------------------------------------------------------- whole dollars that add up (PR #168), by hand
# A card prints whole dollars whose parts add to its figures, across views and nested windows. The root is the cell, one
# shift of one production day (the coordinator's review of 82c0994 on PR #168, item 2): its levers at their nearest dollar
# together (a tie to even), each lever its share by the largest remainder (its floor, then a dollar each to the largest
# remainders, a tie to the earlier lever); its rows at standard the same, a root of their own; each row apart and planning /
# admin, the bale and the unexplained remainder their nearest dollar; the waste boards' two lines sharing the boards row's,
# the dry-end kinds the dry-end line's; paper and machine time, and the contribution, sharing the cell's figure. A card, and
# each of its lines and tiles, and the base of a yearly figure, is its cells' whole dollars added up.
MIN_RATE_DAYS = 5


def priced_of(kind, qty, rates):
    """A priced quantity as the tool keeps it, to the cent: (cents, paper cents, machine cents, contribution cents); a
    negative remainder is unpriced, all 0."""
    if qty < 0:
        return 0, 0, 0, 0
    e = money(kind, qty, None, None, rates)
    c = lambda v: 0 if v is None else int(round(round(v, 2) * 100))
    return c(e["usd"][0]), c(e["paper_usd"][0]), c(e["machine_time_usd"][0]), c(e["contribution_usd"][0])


def cents_of(kind, qty, rates):
    """A priced quantity's dollars as the tool keeps them, two places, in integer cents (a negative remainder is unpriced: 0)."""
    return priced_of(kind, qty, rates)[0]


def nearest_whole(c):
    whole, rest = c // 100, c % 100
    return whole + (rest > 50 or (rest == 50 and whole % 2 == 1))


def share_out(parts, target):
    """Whole dollars of `parts` (cents) adding to `target`: floors, then a dollar to each largest remainder in turn."""
    out = [p // 100 for p in parts]
    by_rest = sorted((i for i, p in enumerate(parts) if p % 100), key=lambda i: (-(parts[i] % 100), i))
    for i in by_rest[:max(0, target - sum(out))]:
        out[i] += 1
    assert sum(out) == target, (parts, target)   # the golden window never needs the tool's overflow rule
    return out


def share_any(parts, target):
    """share_out for a target the floors and remainders may not reach (a split of a figure that is itself a sum of rounded
    lines, the ownership lens's paper and machine time): past the remainders the largest part moves, a dollar at a time,
    never a $0 part up and never a part below $0 (cost_model.largest_remainder's rule)."""
    out = [p // 100 for p in parts]
    by_rest = sorted((i for i, p in enumerate(parts) if p % 100), key=lambda i: (-(parts[i] % 100), i))
    for i in by_rest[:max(0, target - sum(out))]:
        out[i] += 1
    largest = sorted(range(len(parts)), key=lambda i: (-parts[i], i))
    rising = [i for i in largest if parts[i] > 0] or largest[:1]
    step = 0
    while sum(out) < target:
        out[rising[step % len(rising)]] += 1
        step += 1
    step = 0
    while sum(out) > target and any(out):
        i = largest[step % len(largest)]
        if out[i] > 0:
            out[i] -= 1
        step += 1
    return out


APART_HAND = (("scheduled", "downtime", "planned"), ("external", "downtime", "external"), ("changeover", "waste", "changeover"),
              ("boards", "waste", "boards"))
OWNER_HAND = ("trim", "shear", "changeover", "cutoff_waste", "stacker_waste", "admin", *FAMILIES, "unexplained")   # never the bale


def cell_by_hand(c, rates):
    """One cell's whole dollars by hand (the root, above)."""
    s = ledger_of([c], rates[3])
    over = {k: priced_of(LEVER_KIND[k], s["over"][k], rates) for k in LEVERS}
    recorded = {k: priced_of(LEVER_KIND[k], s["all"][k], rates) for k in BANDED}
    levers = [over[k][0] for k in LEVERS]
    at = [recorded[k][0] - over[k][0] for k in BANDED]
    total, at_total = nearest_whole(sum(levers)), nearest_whole(sum(at))
    e = {"shift": c["shift"], "total": total, "at_total": at_total, "levers": dict(zip(LEVERS, share_out(levers, total))),
         "at": dict(zip(BANDED, share_out(at, at_total))),
         "apart": {k: nearest_whole(cents_of(kind, (s["minutes"] if kind == "downtime" else s["lines"])[q], rates)) for k, kind, q in APART_HAND}}
    boards = {k: priced_of("waste", s["lines"][k], rates) for k in ("cutoff_waste", "stacker_waste")}
    e["boards"] = dict(zip(boards, share_out([b[0] for b in boards.values()], e["apart"]["boards"])))
    plain = {k: priced_of({"admin": "waste", "bale": "paper", "unexplained": "paper"}.get(k, "waste"), s["lines"][k], rates)
             for k in (*FAMILIES, "admin", "bale", "unexplained")}
    lines = {k: e["levers"][k] + e["at"][k] for k in ("trim", "shear", "dry_end")}
    lines.update(zip(FAMILIES, share_out([plain[k][0] for k in FAMILIES], lines["dry_end"])))
    lines.update({"changeover": e["apart"]["changeover"], **e["boards"]})
    lines.update({k: nearest_whole(plain[k][0]) for k in ("admin", "bale", "unexplained")})
    e["lines"] = lines
    e["paper"], e["machine"] = share_out([sum(o[1] for o in over.values()), sum(o[2] for o in over.values())], total)
    e["contribution"] = nearest_whole(sum(o[3] for o in over.values()))
    owner = [recorded["trim"], recorded["shear"], priced_of("waste", s["lines"]["changeover"], rates), boards["cutoff_waste"],
             boards["stacker_waste"], plain["admin"], *(plain[k] for k in FAMILIES), plain["unexplained"]]
    e["owner"] = sum(lines[k] for k in OWNER_HAND)
    e["owner_paper"], e["owner_machine"] = share_any([sum(o[1] for o in owner), sum(o[2] for o in owner)], e["owner"])
    e["owner_contribution"] = nearest_whole(sum(o[3] for o in owner))
    return e


def add_by_hand(cells):
    """Cells' whole dollars added up."""
    scalars = ("total", "at_total", "paper", "machine", "contribution", "owner", "owner_paper", "owner_machine", "owner_contribution")
    out = {k: sum(e[k] for e in cells) for k in scalars}
    for g, keys in (("levers", LEVERS), ("at", BANDED), ("apart", [k for k, _, _ in APART_HAND]), ("boards", ("cutoff_waste", "stacker_waste")),
                    ("lines", ("trim", "shear", "dry_end", *FAMILIES, "changeover", "cutoff_waste", "stacker_waste", "admin", "bale", "unexplained"))):
        out[g] = {k: sum(e[g][k] for e in cells) for k in keys}
    out["all_in"] = out["total"] + out["at_total"] + sum(out["apart"].values())
    return out


def whole_by_hand(root, scope, rates):
    """The whole dollars a card prints, by hand: the cells of `root` on the shifts of `scope`, each its own root, added up;
    `shifts` each stated shift's cells added up."""
    mine = [cell_by_hand(c, rates) for c in root if c["shift"] in scope]
    out = add_by_hand(mine)
    out["shifts"] = {sh: add_by_hand([e for e in mine if e["shift"] == sh]) for sh in sorted({e["shift"] for e in mine})}
    return out


def whole_values(values, totals, w, rates, lever_usd):
    """A ledger's printed whole dollars into its expectations: each row's, the chips', the card's figure, its cost at
    standard, everything recorded and priced, and paper and machine time split to add up to its figure."""
    target = rates[3]
    for k in LEVERS:
        values[f"rows:lever={lever_label(k, target)}"]["usd_shown"] = exact(w["levers"][k])
        values[f"buckets:bucket={BUCKET[k]}"]["usd_shown"] = exact(w["levers"][k])
    for k in BANDED:
        if f"rows:lever={at_label(k, target)}" in values:
            values[f"rows:lever={at_label(k, target)}"]["usd_shown"] = exact(w["at"][k])
    for (key, _, _), label in zip(APART_HAND, ("Downtime: Planned maintenance (scheduled)", f"Downtime: {' / '.join(sorted(EXTERNAL_REASONS))} (external)",
                                               "Changeover rejects (counted with shear)", "Cutoff-knife and stacker waste boards")):
        if f"rows:lever={label}" in values:
            values[f"rows:lever={label}"]["usd_shown"] = exact(w["apart"][key])
    totals.update({"total_usd_shown": exact(w["total"]), "at_standard_usd_shown": exact(w["at_total"]), "all_in_usd_shown": exact(w["all_in"]),
                   # paper and machine time, each cell's share of its figure added up (the review of 82c0994, item 2)
                   "total_paper_usd_shown": exact(w["paper"]), "total_machine_time_usd_shown": exact(w["machine"]),
                   "total_contribution_usd_shown": exact(None if rates[2] is None else w["contribution"])})
    return values, totals


def lever_label(key, target):
    if key == "speed":
        return "Speed under the grade baseline"
    t = target if key == "trim" else BAND[key]
    return {"trim": f"Side trim over the {t:g}% target", "shear": f"Shear over the {t:g}% target",
            "dry_end": f"Dry end over the {t:g}% target", "operator": f"Operator downtime over the {t:g}% band",
            "maintenance": f"Maintenance downtime over the {t:g}% band"}[key]


def at_label(key, target):
    t = target if key == "trim" else BAND[key]
    return {"trim": f"Side trim at standard (up to {t:g}% of gross)", "shear": f"Shear at standard (up to {t:g}% of gross)",
            "dry_end": f"Dry end at standard (up to {t:g}% of the yield)", "operator": f"Operator downtime within its {t:g}% band",
            "maintenance": f"Maintenance downtime within its {t:g}% band"}[key]


def ledger_values(s, rates, ptd=None, lens="all", w=None):
    """A ledger's expected rows and totals: each lever above its band, its rank, each band's cost at standard (all recorded
    less above standard), planned maintenance, external stops and the waste no band covers, each priced on the window; with
    `w` (whole_by_hand) the whole dollars each prints, the levers ranked by them, then by their cents (PR #168)."""
    target = rates[3]
    gross, minutes = s["gross"], s["scheduled"]
    q = lambda k: 0.01 if k in MINUTE_LEVERS else 0.1
    values, levers = {}, {}
    for k in LEVERS:
        e = money(LEVER_KIND[k], s["over"][k], gross, minutes, rates, q(k))
        e["quantity"] = num(s["over"][k], 2 if k in MINUTE_LEVERS else 1)
        e["shifts_over"] = exact(s["over_cells"][k])
        e["control"] = exact("schedule-driven" if k == "trim" else "controllable")
        if ptd is not None:
            e["usd_per_year"] = [ptd[k][1], 1.01] if ptd[k][1] is not None else exact(None)
            e["contribution_usd_per_year"] = [ptd[k][2], 1.01] if ptd[k][2] is not None else exact(None)
        levers[lever_label(k, target)] = (k, e)
    # ranked by dollars (the supervisor lens: the controllable ones only), a tie by name
    shown = lambda n: w["levers"][levers[n][0]] if w else 0
    ranked = sorted((n for n, (k, e) in levers.items() if lens != "supervisor" or k != "trim"),
                    key=lambda n: (-shown(n), -round(levers[n][1]["usd"][0], 2), n))
    for n, (k, e) in levers.items():
        e["rank"] = exact(ranked.index(n) + 1 if n in ranked else None)
        values[f"rows:lever={n}"] = e
    values["#0"] = {"lever": exact(ranked[0]), "rank": exact(1)}
    apart = {}
    for k in BANDED:
        if s["all"][k]:
            whole = money(LEVER_KIND[k], s["all"][k], gross, minutes, rates, q(k))["usd"][0]
            above = money(LEVER_KIND[k], s["over"][k], gross, minutes, rates, q(k))["usd"][0]
            apart[at_label(k, target)] = ("at-standard", {"usd": [round(round(whole, 2) - round(above, 2), 6), 0.021], "quantity": num(s["at"][k], 2 if k in MINUTE_LEVERS else 1),
                                                          "apart": exact("at-standard"), "rank": exact(None)})
    for label, qty, kind in (("Downtime: Planned maintenance (scheduled)", s["minutes"]["planned"], "schedule-driven"),
                             (f"Downtime: {' / '.join(sorted(EXTERNAL_REASONS))} (external)", s["minutes"]["external"], "external")):
        if qty:
            apart[label] = (kind, {**money("downtime", qty, gross, minutes, rates, 0.01), "apart": exact(kind), "rank": exact(None),
                                   "control": exact(kind)})   # planned maintenance schedule-driven, an outage external
    for label, qty in (("Changeover rejects (counted with shear)", s["lines"]["changeover"]), ("Cutoff-knife and stacker waste boards", s["lines"]["boards"])):
        if qty:
            apart[label] = ("no-band", {**money("waste", qty, gross, minutes, rates, 0.1), "apart": exact("no-band"), "rank": exact(None)})
    for label, (_, e) in apart.items():
        values[f"rows:lever={label}"] = e
    n = len(levers)
    lever_usd = [round(e["usd"][0], 2) for _, e in levers.values()]
    at_usd = [e["usd"][0] for g, e in apart.values() if g == "at-standard"]
    buckets = defaultdict(list)
    for k, e in levers.values():
        buckets[BUCKET[k]].append(round(e["usd"][0], 2))
    for b, usd in buckets.items():
        # a chip's yearly figure is its lever's at the period's rate on a window, none on a shift's or a day's card (call 3;
        # restored on PR #168's review: the tool still states it, null on a card)
        year = [ptd[k][1] for k, b2 in BUCKET.items() if b2 == b] if ptd is not None else [None]
        values[f"buckets:bucket={b}"] = {"usd": [round(sum(usd), 6), 0.011 * len(usd)],
                                         "usd_per_year": exact(None) if None in year else [sum(year), 1.01 * len(year)]}
    # the first chip, the most dollars (a tie by name), restored on PR #168's review: the ledger's lever buckets now
    values["buckets:#0"] = {"bucket": exact(min(buckets, key=lambda b: (-round(sum(buckets[b]), 2), b)))}
    totals = {"total_usd": [round(sum(lever_usd), 6), 0.011 * n], "levers": exact(n), "apart_gaps": exact(len(apart)),
              "at_standard_usd": [round(sum(at_usd), 6), 0.021 * max(1, len(at_usd))],
              "all_in_usd": [round(sum(lever_usd) + sum(e["usd"][0] for _, e in apart.values()), 6), 0.021 * (n + len(apart))],
              "total_contribution_usd": exact(None) if rates[2] is None else [round(sum(e["contribution_usd"][0] for _, e in levers.values()), 6), 0.011 * n],
              "contribution_status": exact("margin not set" if rates[2] is None else "set"),
              "area_sqft": num(sum(s["over"][k] for k in ("trim", "shear", "dry_end")), 1),
              "area_msf": num(sum(s["over"][k] for k in ("trim", "shear", "dry_end")) / 1000, 3),
              "stop_minutes": [round(s["over"]["operator"] + s["over"]["maintenance"], 6), 0.011], "speed_minutes": num(s["over"]["speed"], 2),
              # the arithmetic's run time of waste and machine minutes, and the MSF not made (restored on PR #168's review)
              "waste_run_minutes": [round(sum(s["over"][k] / 1000 / MSF_PER_MIN for k in ("shear", "dry_end")), 6), 0.011],
              "machine_minutes": [round(sum(s["over"][k] for k in MINUTE_LEVERS) + sum(s["over"][k] / 1000 / MSF_PER_MIN for k in ("shear", "dry_end")), 6), 0.021],
              "msf_not_made": [round(sum(s["over"][k] for k in MINUTE_LEVERS) * MSF_PER_MIN + sum(s["over"][k] / 1000 for k in ("shear", "dry_end")), 6), 0.0011 * n],
              "gross_sqft": num(gross, 1), "scheduled_minutes": num(minutes, 2)}
    if ptd is not None:
        years = [ptd[k][1] for k in LEVERS]
        if None not in years:
            totals["total_usd_per_year"] = [sum(years), 1.01 * n]
    if lens == "supervisor":
        mine = [n_ for n_ in ranked]
        totals["controllable_levers"] = exact(len(mine))
        totals["controllable_usd"] = [round(sum(round(levers[x][1]["usd"][0], 2) for x in mine), 6), 0.011 * len(mine)]
    if w is not None:   # the whole dollars it prints (PR #168), each lever's paper and machine time for the arithmetic's split
        whole_values(values, totals, w, rates, {"paper": [e["paper_usd"] for _, e in levers.values() if e["paper_usd"][0] is not None],
                                                "machine": [e["machine_time_usd"] for _, e in levers.values()]})
        if lens == "supervisor":
            totals["controllable_usd_shown"] = exact(sum(w["levers"][levers[x][0]] for x in ranked))
    return values, totals, len(levers) + len(apart)


def ptd_values(plain, through, rates):
    """The machine's period to date a shift's or a day's card states, by hand (all shifts)."""
    s, ptd = ptd_of(plain, through, None, rates)
    usd = [ptd[k][0] for k in LEVERS]
    years = [ptd[k][1] for k in LEVERS]
    return {"ptd_days": exact(s["days"]), "ptd_usd": [round(sum(usd), 6), 0.011 * len(usd)],
            "ptd_usd_shown": exact(ptd_shown(plain, through, None, rates)),
            "ptd_usd_per_year": exact(None) if None in years else [sum(years), 1.01 * len(years)], "ptd_scope": exact("all shifts")}


def ptd_lever_values(plain, through, shift, rates):
    """Each lever of the period to date a card states (`ptd_levers`), by hand: its printed whole dollars, its cells' added up,
    and its yearly figure read from them (the coordinator's review of 82c0994 on PR #168, item 2: the yearly base)."""
    s, ptd = ptd_of(plain, through, shift, rates)
    return {f"ptd_levers:key={k}": {"usd": [ptd[k][0], 0.011], "usd_shown": exact(s["whole"]["levers"][k]),
                                    "usd_per_year": exact(None) if ptd[k][1] is None else [ptd[k][1], 1.01]} for k in LEVERS}


def ptd_shown(plain, through, shift, rates):
    """The period to date's printed whole dollars: every shift at its nearest dollar, a shift its share (PR #168)."""
    return whole_by_hand(cells_in(plain, *ptd_span(plain, through)), [shift] if shift else [1, 2, 3], rates)["total"]


def tile_shown(values, key, w, parts):
    """A tile's printed whole dollars: the ledger's lines it is, added up (cost_model.SHOWN_OF)."""
    values[key]["usd_shown"] = exact(sum(w[group][k] for group, k in parts))


def trim_by_shift_values(values, cells, w, rates, owner=False):
    """Side trim by shift (the owner's word on PR #168), by hand: each stated shift's dollars (above the target, or under the
    ownership lens all recorded) as the card adds them up, its side trim % of gross, its setups and those above the flag."""
    if len(w["shifts"]) < 2:
        return
    for sh, e in w["shifts"].items():
        mine = [c for c in cells if c["shift"] == sh]
        s = ledger_of(mine, rates[3])
        values[f"details:shift={sh}"] = {"usd_shown": exact(e["levers"]["trim"] + (e["at"]["trim"] if owner else 0)),
                                         "trim_pct_of_gross": num(s["lines"]["trim"] / s["gross"] * 100, 2),
                                         "setups": exact(sum(c["setups"] for c in mine)), "setups_above_trim_flag": exact(sum(c["flag_setups"] for c in mine)),
                                         "shifts_over": exact(s["over_cells"]["trim"]), "part": exact("all" if owner else "above")}


def shift_dollars_case(plain, id, day, shift, rates_text=None, note=""):
    """get_shift_dollars by hand (issue #164): the shift's cell on the ledger, every lever its gap to its band, ranked by
    dollars; each band's cost at standard, planned maintenance, an outage and the waste with no band apart; the machine's
    period to date and its rate a year beside it; the shift's KPI tiles (the speed lever, and the rest all recorded)."""
    rates = rates_of(rates_text)
    moment = date.fromisoformat(day)
    c = cells_in(plain, moment, moment, shift)
    s = ledger_of(c, rates[3])
    w = whole_by_hand(cells_in(plain, moment, moment), [shift], rates)   # its cell's whole dollars, the line its day card prints (PR #168)
    values, totals, rows = ledger_values(s, rates, w=w)
    cell = c[0]
    tiles = {"observed_shift_fpm": [("speed", s["over"]["speed"])], "maintenance_pct": [("downtime", cell["maintenance"])],
             "operator_pct": [("downtime", cell["operator"])], "trim_pct": [("trim", cell["trim"])],
             "dry_end_pct": [("waste", cell[k]) for k in FAMILIES]}
    values.update({f"tile_money:metric={k}": tile_parts_sum([(kind, q, cell["gross"], cell["scheduled"], 0) for kind, q in v], rates) for k, v in tiles.items()})
    for metric, parts in (("observed_shift_fpm", [("levers", "speed")]), ("maintenance_pct", [("levers", "maintenance"), ("at", "maintenance")]),
                          ("operator_pct", [("levers", "operator"), ("at", "operator")]), ("trim_pct", [("levers", "trim"), ("at", "trim")]),
                          ("dry_end_pct", [("levers", "dry_end"), ("at", "dry_end")])):
        tile_shown(values, f"tile_money:metric={metric}", w, parts)
    values["$"] = {**totals, **ptd_values(plain, moment, rates), "total_usd_per_year": exact(None), "required_fpm": exact(675)}
    values.update(ptd_lever_values(plain, moment, None, rates))
    return case(id, "get_shift_dollars", {"shift": shift}, {"coverage": "complete", "row_count": rows, "values": values},
                day=day, note=note, rates=rates_text)


def day_dollars_case(plain, id, day, rates_text=None, shifts=(1, 2, 3), corrupt=False, note=""):
    """get_day_dollars by hand (issue #31b review, #164): the day's cells for the shifts asked, those that are complete,
    summed on the ledger, so the day's levers are its shifts' added up; the machine's period to date beside it. On corrupt
    data shift 2 holds a refused record, so it is named in excluded_shifts and left out."""
    rates = rates_of(rates_text)
    moment = date.fromisoformat(day)
    bad = {2} if corrupt and 2 in shifts else set()
    counted = [n for n in shifts if n not in bad]
    cells = [cell_of(plain, moment, n, plain.between("dry_end_setups", moment, moment, n)) for n in counted]
    s = ledger_of(cells, rates[3])
    # each counted shift's cell is its own root (PR #168, the review of 82c0994): the toggle leaves shift 2 incomplete and moves
    # no other shift (the review of the fix round, finding 2)
    w = whole_by_hand(cells, counted, rates)
    values, totals, rows = ledger_values(s, rates, w=w)
    for shift in shifts:   # each shift named with its coverage; its own total is its get_shift_dollars step
        values[f"shifts:shift={shift}"] = {"coverage": exact("incomplete" if shift in bad else "complete"),
                                           **({"usd_shown": exact(w["shifts"][shift]["total"])} if shift in w["shifts"] else {})}
    trim_by_shift_values(values, cells, w, rates)
    values["$"] = {**totals, **ptd_values(plain, moment, rates), "shift": exact(None), "excluded_shifts": exact(sorted(bad)),
                   "total_usd_per_year": exact(None)}
    values.update(ptd_lever_values(plain, moment, None, rates))
    expect = {"coverage": "complete", "row_count": rows, "values": values}
    if bad:
        expect["excluded_records"] = day_setups(plain, day, 2, corrupt=True)[1]
    return case(id, "get_day_dollars", {"shifts": list(shifts)}, expect, day=day, corrupt=corrupt, note=note, rates=rates_text)


def waste_dollars_case(plain, id, period, anchor, shift=None, rates_text=None, *, day="2026-09-14", note=""):
    """get_waste_breakdown's dollar fields: each category's displayed square feet priced."""
    rates = rates_of(rates_text)
    span = window(period, anchor)
    t = plain.sums(*span, shift)
    areas = waste_areas(t)
    minutes = window_minutes(plain, span, shift)
    values = {f"category={k}": money(WASTE_PRICING.get(k, "waste"), round(a, 1), t["gross"], minutes, rates, 0.1) for k, a in areas.items()}
    # each line prints the money ledger's whole dollars for it (the review of PR #168's fix round, finding 1)
    w = whole_by_hand(cells_in(plain, *span), [shift] if shift else [1, 2, 3], rates)
    for k in areas:
        values[f"category={k}"]["usd_shown"] = exact(None if values[f"category={k}"]["usd"][0] is None else w["lines"][k])
    return case(id, "get_waste_breakdown", {"window": {"period": period, "anchor": anchor}, "shift": shift},
                {"row_count": len(WASTE), "values": values}, day=day, note=note, rates=rates_text)


def pareto_dollars_case(plain, id, period, anchor, shift=None, rates_text=None, *, day="2026-09-14", note=""):
    """get_downtime_pareto's dollar fields: each reason's displayed minutes at the machine rate."""
    rates = rates_of(rates_text)
    span = window(period, anchor)
    minutes = defaultdict(float)
    for st in plain.between("stops", *span, shift):
        minutes[st.reason] += st.duration_sec / 60
    scheduled = window_minutes(plain, span, shift)
    values = {f"category={r}": money("downtime", round(m, 2), None, scheduled, rates, 0.01) for r, m in minutes.items()}
    return case(id, "get_downtime_pareto", {"window": {"period": period, "anchor": anchor}, "group_by": "reason", "measure": "minutes", "shift": shift},
                {"row_count": len(minutes), "values": values}, day=day, note=note, rates=rates_text)


def opportunities_case(plain, id, period, anchor, shift=None, rates_text=None, *, day="2026-09-14", note="", lens=None):
    """get_opportunities by hand (issue #164): the window's cells on the ledger, each lever its gap to its band, ranked by
    dollars (the supervisor lens: the controllable ones), with its dollars a year at the scope's period-to-date rate (the
    4-4-5 period containing the window's last day); the rows apart priced on the window."""
    rates = rates_of(rates_text)
    span = window(period, anchor)
    s = ledger_of(cells_in(plain, *span, shift), rates[3])
    ptd_s, ptd = ptd_of(plain, min(span[1], max(plain.days)), shift, rates)
    every = cells_in(plain, *span)
    w = whole_by_hand(every, [shift] if shift else [1, 2, 3], rates)   # its cells' whole dollars added up (PR #168, the review of 82c0994)
    values, totals, rows = ledger_values(s, rates, ptd, lens or "all", w=w)
    trim_by_shift_values(values, every, w, rates)
    usd = [ptd[k][0] for k in LEVERS]
    values["$"] = {**totals, "ptd_days": exact(ptd_s["days"]), "ptd_usd": [round(sum(usd), 6), 0.011 * len(usd)],
                   "ptd_usd_shown": exact(ptd_shown(plain, min(span[1], max(plain.days)), shift, rates)),
                   "ptd_scope": exact(f"shift {shift}" if shift else "all shifts")}
    values.update(ptd_lever_values(plain, min(span[1], max(plain.days)), shift, rates))
    if lens == "supervisor":
        mine = [k for k in LEVERS if k != "trim"]
        years = [ptd[k][1] for k in mine]
        values["$"]["controllable_usd_per_year"] = exact(None) if None in years else [sum(years), 1.01 * len(mine)]
    arguments = {"window": {"period": period, "anchor": anchor}, "shift": shift, **({"lens": lens} if lens else {})}
    return case(id, "get_opportunities", arguments, {"coverage": plain.coverage(*span), "row_count": rows, "values": values},
                day=day, note=note, rates=rates_text)


def previous_case(plain, id, period, anchor, shift=None, rates_text=None, *, day="2026-09-14", note="", lens=None):
    """The previous window beside get_opportunities' levers (issue #94, PR 1), by hand: the window of the same grain just before
    the asked one (this script's own calendar), its cells on the ledger as the window's are, each lever's dollars above standard
    there (the cents, and the whole dollars its cells print, each cell its own root) and the change from the window's own printed
    dollars; the card's total, and its controllable levers, the same. A previous window outside the records has none of them
    (None, never zero). Nothing here is annualized: a yearly figure comes only from period to date (the owner's call 3 on #164)."""
    rates = rates_of(rates_text)
    span = window(period, anchor)
    before = previous(period, *span)
    scope = [shift] if shift else [1, 2, 3]
    w = whole_by_hand(cells_in(plain, *span), scope, rates)   # the window's printed dollars, the change's other side
    q = lambda k: 0.01 if k in MINUTE_LEVERS else 0.1
    values, totals = {}, {}
    if plain.coverage(*before) == "unavailable":
        for k in LEVERS:
            values[f"rows:lever={lever_label(k, rates[3])}"] = {k2: exact(None) for k2 in ("previous_usd", "previous_usd_shown", "change_usd", "change_usd_shown")}
        totals = {k2: exact(None) for k2 in ("previous_total_usd", "previous_total_usd_shown", "change_total_usd_shown", "production_days_previous")}
    else:
        s = ledger_of(cells_in(plain, *before, shift), rates[3])
        pw = whole_by_hand(cells_in(plain, *before), scope, rates)
        now = ledger_of(cells_in(plain, *span, shift), rates[3])
        for k in LEVERS:
            e = money(LEVER_KIND[k], s["over"][k], None, None, rates, q(k))
            usd_now = money(LEVER_KIND[k], now["over"][k], now["gross"], now["scheduled"], rates, q(k))["usd"][0]
            values[f"rows:lever={lever_label(k, rates[3])}"] = {
                "previous_usd": [round(e["usd"][0], 6), e["usd"][1]], "previous_usd_shown": exact(pw["levers"][k]),
                "change_usd": [round(usd_now - e["usd"][0], 6), 2 * e["usd"][1]], "change_usd_shown": exact(w["levers"][k] - pw["levers"][k])}
        mine = [k for k in LEVERS if k != "trim"]   # the controllable levers: every lever but side trim (schedule-driven)
        totals = {"previous_total_usd": [round(sum(round(money(LEVER_KIND[k], s["over"][k], None, None, rates)["usd"][0], 2) for k in LEVERS), 6), 0.011 * len(LEVERS)],
                  "previous_total_usd_shown": exact(pw["total"]), "change_total_usd_shown": exact(w["total"] - pw["total"]),
                  "previous_controllable_usd_shown": exact(sum(pw["levers"][k] for k in mine)),
                  "change_controllable_usd_shown": exact(sum(w["levers"][k] - pw["levers"][k] for k in mine)),
                  "production_days_previous": exact(len({d for d in weekdays(*before) if d in plain.days}))}
    values["$"] = totals
    arguments = {"window": {"period": period, "anchor": anchor}, "shift": shift, **({"lens": lens} if lens else {})}
    return case(id, "get_opportunities", arguments, {"coverage": plain.coverage(*span), "values": values}, day=day, note=note, rates=rates_text)


def waste_total(plain, span, shift, rates):
    """The waste breakdown's total in dollars, by hand: every line it lists priced as the breakdown prices it
    (waste_dollars_case), added up, but the dry-end total (the sum of its five families, already counted) and the bale
    (the scale reading the lines and its unexplained remainder add to); the remainder counts when the bale is over the
    recorded lines. Returns (usd, usd tolerance)."""
    t = plain.sums(*span, shift)
    minutes = window_minutes(plain, span, shift)
    lines = {k: a for k, a in waste_areas(t).items() if k not in ("dry_end", "bale") and (k != "unexplained" or round(a, 1) > 0)}
    priced = [money(WASTE_PRICING.get(k, "waste"), round(a, 1), t["gross"], minutes, rates, 0.1) for k, a in lines.items() if round(a, 1) > 0]
    return sum(e["usd"][0] for e in priced), sum(e["usd"][1] for e in priced)


def ownership_total_case(plain, id, period, anchor, shift=None, *, day="2026-09-14", note=""):
    """The ownership lens's total equals the waste breakdown's total for the same window (the coordinator's re-review of
    PR #123, owner ruling (d): each loss priced exactly once). The expected total is the breakdown's lines priced by hand;
    it is written only when it agrees with the ownership lens's lines summed by hand (ownership_case), the second road.
    Split at the bands (issue #164): its parts above standard are the levers' own figures, at standard and with no band the rest."""
    rates = rates_of(None)
    span = window(period, anchor)
    usd, usd_tol = waste_total(plain, span, shift, rates)
    lens = ownership_case(plain, id, period, anchor, shift, day=day)["expect"]["values"]["$"]
    if abs(lens["total_usd"][0] - usd) > 0.05:
        raise AssertionError(f"{id}: the ownership lines add to {lens['total_usd'][0]}, the waste breakdown's lines to {usd}")
    values = {"$": {"total_usd": [round(usd, 6), round(usd_tol, 6)], "above_standard_usd": lens["above_standard_usd"],
                    "total_usd_per_year": lens["total_usd_per_year"]}}   # its lines' yearly figures added (restored on PR #168's review)
    return case(id, "get_opportunities", {"window": {"period": period, "anchor": anchor}, "shift": shift, "lens": "ownership"},
                {"coverage": plain.coverage(*span), "values": values}, day=day, note=note)


def ownership_case(plain, id, period, anchor, shift=None, *, day="2026-09-14", note=""):
    """get_opportunities with lens=ownership by hand: the total cost of each waste line the records hold, side trim first
    (all of it), then by dollars shear, the changeover rejects, the cutoff-knife and stacker waste boards, planning / admin,
    the dry-end families as one group, the tag scrap, with its subtotal (the owner, PR #111), and the unexplained remainder;
    each banded line split at its band (issue #164): above standard is the lever's own figure (the same cells' gaps
    priced), at standard the rest. A yearly figure is the line's period-to-date dollars per production day x the days a year."""
    rates = rates_of(None)
    span = window(period, anchor)
    s = ledger_of(cells_in(plain, *span, shift), rates[3])
    ptd_s, _ = ptd_of(plain, min(span[1], max(plain.days)), shift, rates)
    gross, scheduled = s["gross"], s["scheduled"]
    lines, plines = s["lines"], ptd_s["lines"]
    # a line's yearly figure is each shift's period-to-date whole dollars, its cells' added up (the review of 82c0994, item 2),
    # at its own production days, the shifts' added up (the review of 2510d38, item 1)
    year = lambda kind, key: year_by_shift(ptd_s, "lines", key)
    trim = "Side trim (all recorded)"
    levers = {trim: (money("trim", lines["trim"], gross, scheduled, rates, 0.1), "schedule-driven", year("trim", "trim"))}
    labels = (("shear", "Shear chops (all recorded)"), ("changeover", "Changeover rejects (counted with shear) (all recorded)"),
              ("cutoff_waste", "Cutoff-knife waste boards (all recorded)"), ("stacker_waste", "Stacker waste boards (all recorded)"),
              ("admin", "Planning / admin (not production waste) (all recorded)"),
              ("bond", "Dry-end: bond (all recorded)"), ("warp", "Dry-end: warp (all recorded)"),
              ("misalignment", "Dry-end: misalignment (all recorded)"), ("moisture", "Dry-end: moisture (all recorded)"),
              ("other", "Dry-end: other (cracking, handling, paper, print) (all recorded)"))
    for key, label in labels:
        # a line the window holds, or one its period to date holds that the window does not ($0 beside its yearly figure: the
        # review of 2510d38's round). Planning / admin is bookkeeping, not production waste (reject_reasons.json: controllable "no")
        if lines[key] > 0 or (lines[key] == 0 and plines[key] > 0):
            levers[label] = (money("waste", lines[key], gross, scheduled, rates, 0.1), "not production waste" if key == "admin" else "controllable",
                             year("waste", key))
    if lines["unexplained"] > 0 or (lines["unexplained"] == 0 and plines["unexplained"] > 0):
        levers["Unexplained (bale minus every recorded waste line)"] = (money("paper", lines["unexplained"], gross, scheduled, rates, 0.1),
                                                                         "unattributed", year("paper", "unexplained"))
    dry = [k for k in levers if k.startswith("Dry-end: ")]
    # the whole dollars it prints (PR #168): side trim and shear their levers' whole dollars above standard and at standard
    # added up, the tag scrap the dry-end lever's and its row at standard's shared among its kinds, the waste boards' two
    # lines the boards row's, the changeover rejects their row's, planning / admin and the remainder their nearest dollar
    w = whole_by_hand(cells_in(plain, *span), [shift] if shift else [1, 2, 3], rates)
    key_of = {trim: "trim", **{label: key for key, label in labels}, "Unexplained (bale minus every recorded waste line)": "unexplained"}
    shown = {k: w["lines"][key_of[k]] for k in levers}   # each line its cells' whole dollars added up (the review of 82c0994, item 3)
    groups = {k: [k] for k in levers if k != trim and k not in dry}
    if dry:
        groups["dry_end"] = sorted(dry, key=lambda k: (-shown[k], -levers[k][0]["usd"][0]))
    size = lambda keys: (sum(shown[k] for k in keys), sum(levers[k][0]["usd"][0] for k in keys))
    ranked = sorted(groups, key=lambda g: (-size(groups[g])[0], -size(groups[g])[1]))
    rank_of = {trim: 1, **{k: (None if g == "dry_end" else i) for i, g in enumerate(ranked, 2) for k in groups[g]}}
    values = {f"rows:lever={k}": {**e, "control": exact(c), "rank": exact(rank_of[k]), "usd_per_year": [y, 1.01], "usd_shown": exact(shown[k]),
                                  # each line's share, restored on PR #168's review: of the yield for a dry-end kind, else of gross
                                  **({"pct_of_yield": num(lines[key_of[k]] / lines["yield"] * 100, 4)} if key_of[k] in FAMILIES else
                                     {"pct_of_gross": num(lines[key_of[k]] / gross * 100, 4)})}
              for k, (e, c, y) in levers.items()}
    above = {}
    for key, label in (("trim", trim), ("shear", "Shear chops (all recorded)")):
        if f"rows:lever={label}" in values:
            a = round(money(LEVER_KIND[key], s["over"][key], gross, scheduled, rates, 0.1)["usd"][0], 2)
            above[key] = a
            values[f"rows:lever={label}"]["above_standard_usd"] = [a, 0.011]
            values[f"rows:lever={label}"]["at_standard_usd"] = [round(round(levers[label][0]["usd"][0], 2) - a, 6), 0.021]
            # the split's whole dollars and the shifts over its band beside it (PR #168, the review's item 4)
            values[f"rows:lever={label}"].update({"above_standard_usd_shown": exact(w["levers"][key]), "at_standard_usd_shown": exact(w["at"][key]),
                                                  "shifts_over": exact(s["over_cells"][key]), "shifts": exact(s["cells"])})
    order = [trim] + [k for g in ranked for k in groups[g]]
    for i, k in enumerate(order):
        values[f"#{i}"] = {"lever": exact(k)}
    values["#0"]["pct_of_gross"] = num(lines["trim"] / gross * 100, 4)   # side trim first, its share of gross (restored on PR #168's review)
    total = sum(e["usd"][0] for e, _, _ in levers.values())
    split = [w["levers"][k] for k in above] + ([w["levers"]["dry_end"]] if dry else []), [w["at"][k] for k in above] + ([w["at"]["dry_end"]] if dry else [])
    values["$"] = {"total_usd": [round(total, 6), sum(e["usd"][1] for e, _, _ in levers.values())],
                   "total_usd_per_year": [sum(y for _, _, y in levers.values()), 1.01 * len(levers)],
                   "total_usd_shown": exact(sum(shown.values())), "above_standard_usd_shown": exact(sum(split[0])),
                   "at_standard_usd_shown": exact(sum(split[1])), "no_band_usd_shown": exact(sum(shown.values()) - sum(split[0]) - sum(split[1]))}
    assert w["owner"] == sum(shown.values()), (id, w["owner"], sum(shown.values()))   # every line the window holds is one the cells hold
    values["$"]["total_paper_usd_shown"], values["$"]["total_machine_time_usd_shown"] = exact(w["owner_paper"]), exact(w["owner_machine"])
    trim_by_shift_values(values, cells_in(plain, *span), w, rates, owner=True)
    if dry:   # the subtotal: its kinds' dollars added up, split at the dry-end band; its share is the dry-end waste's over the yield
        mine = groups["dry_end"]
        d_usd = sum(levers[k][0]["usd"][0] for k in mine)
        d_above = round(money("waste", s["over"]["dry_end"], gross, scheduled, rates, 0.1)["usd"][0], 2)
        above["dry_end"] = d_above
        values["$"].update({"dry_end_rank": exact(ranked.index("dry_end") + 2), "dry_end_kinds": exact(len(mine)),
                            "dry_end_label": exact("Dry-end waste (tag scrap)"), "dry_end_usd": [round(d_usd, 6), 0.011 * len(mine) + 0.01],
                            "dry_end_above_standard_usd": [d_above, 0.011], "dry_end_at_standard_usd": [round(d_usd - d_above, 6), 0.011 * len(mine) + 0.021],
                            "dry_end_sqft": num(lines["dry_end"], 1), "dry_end_pct_of_yield": num(lines["dry_end"] / lines["yield"] * 100, 4),
                            "dry_end_usd_per_year": [sum(levers[k][2] for k in mine), 1.01 * len(mine)],   # restored on PR #168's review
                            "dry_end_usd_shown": exact(sum(shown[k] for k in mine)), "dry_end_above_standard_usd_shown": exact(w["levers"]["dry_end"]),
                            "dry_end_at_standard_usd_shown": exact(w["at"]["dry_end"]), "dry_end_shifts_over": exact(s["over_cells"]["dry_end"])})
    values["$"]["above_standard_usd"] = [round(sum(above.values()), 6), 0.011 * len(above)]
    return case(id, "get_opportunities", {"window": {"period": period, "anchor": anchor}, "shift": shift, "lens": "ownership"},
                {"coverage": plain.coverage(*span), "row_count": len(levers), "values": values}, day=day, note=note)


def grade_baselines(plain, through):
    """Each grade's sustained speed over the trailing year ending on `through` (targets.json, speed), by hand:
    feet over running minutes of its setups with at least two running minutes, rounded as the tool shows it.
    Returns (baselines, since, last)."""
    last = min(through, max(plain.days))
    since = max(last - timedelta(days=364), min(plain.days))
    feet, run = defaultdict(float), defaultdict(float)
    for s in plain.between("dry_end_setups", since, last):
        minutes = (s.elapsed_seconds - s.stop_time_sec) / 60
        if minutes >= 2.0:
            feet[s.quality_id] += s.lineal_ft
            run[s.quality_id] += minutes
    return {g: round(feet[g] / run[g], 1) for g in feet if run[g]}, since, last


def ymd(text):
    return date(int(text[:4]), int(text[4:6]), int(text[6:]))


def review_case(plain, id, period, anchor, shift=None, *, day="2026-09-14", note=""):
    """get_downtime_review by hand (issue #101): scheduled minutes from the shift records; each kind and reason's stops,
    minutes, percent of scheduled minutes and minutes per stop, planned maintenance last and unranked; maintenance and
    operator totals; and each flagged shift (maintenance or operator over 2.5% of its scheduled minutes) with the
    reason that led it and that reason's recurrence over the trailing year ending on the flagged day. The previous
    window of the same kind beside: each reason's and each total's minutes and percent of that window's scheduled
    minutes, zero for a reason it lacks and None when the window is outside the records."""
    span = window(period, anchor)
    prev = previous(period, *span)
    prev_available = plain.coverage(*prev) != "unavailable"
    shifts = plain.between("shifts", *span, shift)
    scheduled = sum(sh.scheduled_minutes for sh in shifts)
    prev_scheduled = sum(sh.scheduled_minutes for sh in plain.between("shifts", *prev, shift)) if prev_available else None
    stops = plain.between("stops", *span, shift)
    minutes, count = defaultdict(float), defaultdict(int)
    for st in stops:
        minutes[(st.kind, st.reason)] += st.duration_sec / 60
        count[(st.kind, st.reason)] += 1
    prev_minutes, prev_count = defaultdict(float), defaultdict(int)
    for st in (plain.between("stops", *prev, shift) if prev_available else []):
        prev_minutes[(st.kind, st.reason)] += st.duration_sec / 60
        prev_count[(st.kind, st.reason)] += 1
    then = lambda value: value if prev_available else None
    label = {k: f"{k[1]} · {'scheduled' if k[0] == 'Scheduled' else k[0].lower()}" for k in minutes}
    # ranked: maintenance and operator only; planned maintenance (scheduled time) and external downtime are apart
    ranked = sorted((k for k in minutes if k[0] in ("Maintenance", "Operator")), key=lambda k: (-round(minutes[k], 2), label[k]))
    values = {}
    for k, m in minutes.items():
        values[f"category={label[k]}"] = {"stops": exact(count[k]), "minutes": num(m, 2), "pct_of_scheduled": num(m / scheduled * 100, 4),
                                          "minutes_per_stop": num(m / count[k], 2), "scheduled": exact(k[0] == "Scheduled"),
                                          "external": exact(k[0] == EXTERNAL_KIND),
                                          "rank": exact(ranked.index(k) + 1 if k in ranked else None),
                                          "previous_stops": exact(then(prev_count.get(k, 0))),
                                          "previous_minutes": num(then(prev_minutes.get(k, 0.0)), 2),
                                          "previous_pct_of_scheduled": num(then(prev_minutes.get(k, 0.0) / prev_scheduled * 100 if prev_available else None), 4)}
    envelope = {"scheduled_minutes": exact(scheduled), "previous_scheduled_minutes": exact(prev_scheduled)}
    for key, kinds in (("maintenance", ("Maintenance",)), ("operator", ("Operator",)), ("op_maint", ("Maintenance", "Operator")), ("pm", ("Scheduled",)),
                       ("external", (EXTERNAL_KIND,))):
        m = sum(v for k, v in minutes.items() if k[0] in kinds)
        before = sum(v for k, v in prev_minutes.items() if k[0] in kinds)
        envelope.update({f"{key}_minutes": num(m, 2), f"{key}_stops": exact(sum(c for k, c in count.items() if k[0] in kinds)),
                         f"{key}_pct": num(m / scheduled * 100, 4),
                         f"previous_{key}_minutes": num(then(before), 2),
                         f"previous_{key}_pct": num(before / prev_scheduled * 100 if prev_available else None, 4)})
    # the flags: a shift whose maintenance or operator minutes are over 2.5% of its scheduled minutes
    first_day, last_day = min(plain.days), max(plain.days)
    flags = []
    for sh in shifts:
        mine = [st for st in stops if st.production_date == sh.production_date and st.shift_number == sh.shift_number]
        for kind in ("Maintenance", "Operator"):
            by_reason = defaultdict(float)
            for st in mine:
                if st.kind == kind:
                    by_reason[st.reason] += st.duration_sec / 60
            total = sum(by_reason.values())
            if total / sh.scheduled_minutes * 100 > 2.5:
                lead = max(by_reason, key=lambda r: (by_reason[r], r))
                flags.append({"day": ymd(sh.production_date), "shift": sh.shift_number, "crew": sh.group_name, "kind": kind,
                              "minutes": total, "pct": total / sh.scheduled_minutes * 100, "reason": lead, "reason_minutes": by_reason[lead]})
    flags.sort(key=lambda f: (-round(f["pct"], 4), f["day"], f["shift"], f["kind"]))
    envelope["flag_count"] = exact(len(flags))
    for i, f in enumerate(flags):   # every flag carries its recurrence (review of #111)
        since, through = max(f["day"] - timedelta(days=364), first_day), min(f["day"], last_day)
        year_shifts = plain.between("shifts", since, through, shift)
        year_stops = [st for st in plain.between("stops", since, through, shift) if st.kind in ("Maintenance", "Operator")]
        on_shift = defaultdict(float)
        weekly = defaultdict(lambda: defaultdict(float))
        for st in year_stops:
            on_shift[(st.production_date, st.shift_number, st.kind, st.reason)] += st.duration_sec / 60
            moment = ymd(st.production_date)
            weekly[moment - timedelta(days=moment.weekday())][(st.kind, st.reason)] += st.duration_sec / 60
        times = sum(1 for sh in year_shifts if on_shift[(sh.production_date, sh.shift_number, f["kind"], f["reason"])] > 2.5 / 100 * sh.scheduled_minutes)
        top = sum(1 for reasons in weekly.values() if (f["kind"], f["reason"]) in sorted(reasons, key=lambda k: (-reasons[k], k))[:5])
        values[f"flags:#{i}"] = {"production_day": exact(f["day"].isoformat()), "shift": exact(f["shift"]), "crew": exact(f["crew"]),
                                 "kind": exact(f["kind"]), "reason": exact(f["reason"]), "band": exact("flag"),
                                 "minutes": num(f["minutes"], 2), "pct_of_shift": num(f["pct"], 4), "reason_minutes": num(f["reason_minutes"], 2),
                                 "recurrence_since": exact(since.isoformat()), "shifts_counted": exact(len(year_shifts)),
                                 "times_over_band": exact(times), "weeks_in_top_five": exact(top), "weeks_counted": exact(len(weekly))}
    values["$"] = envelope
    coverage = plain.coverage(*span)
    if coverage != "unavailable":
        coverage = "complete" if coverage == "complete" and plain.coverage(*prev) == "complete" else "partial"
    return case(id, "get_downtime_review", {"window": {"period": period, "anchor": anchor}, "shift": shift},
                {"coverage": coverage, "row_count": len(minutes), "values": values}, day=day, note=note)


def speedvar_side(plain, span, shift, speed):
    """One side of a speed variance by hand: scheduled minutes, the speed with stops, the grade baselines
    (`speed`, the owner's standard of issue #101) at the side's own mix, and per scheduled minute the feet
    below the baseline lost to each stop reason, to order changes (per grade) and to running under the
    baseline (per grade). Stops are matched to their setup record by id here, in Python, to price each
    stopped minute at that setup's grade baseline."""
    setups = plain.between("dry_end_setups", *span, shift)
    minutes = sum(sh.scheduled_minutes for sh in plain.between("shifts", *span, shift))
    target_of = {s.setup_id: speed[s.quality_id] for s in setups}
    grade_of = {s.setup_id: s.quality_id for s in setups}
    stops, setup_loss = defaultdict(lambda: [0.0, 0.0, 0]), defaultdict(float)   # reason -> [feet lost, minutes, count]
    planned, external = defaultdict(lambda: [0.0, 0.0, 0]), defaultdict(lambda: [0.0, 0.0, 0])   # the two buckets apart (PR #111)
    for st in plain.between("stops", *span, shift):
        lost = st.duration_sec / 60 * target_of[st.setup_id]
        if st.reason == "Order change":
            setup_loss[grade_of[st.setup_id]] += lost
        elif st.kind in ("Scheduled", EXTERNAL_KIND):
            cell = (planned if st.kind == "Scheduled" else external)[st.reason]
            cell[0] += lost
            cell[1] += st.duration_sec / 60
            cell[2] += 1
        else:
            cell = stops[st.reason]
            cell[0] += lost
            cell[1] += st.duration_sec / 60
            cell[2] += 1
    below, clock = defaultdict(float), defaultdict(float)
    for s in setups:
        base = speed[s.quality_id]
        below[s.quality_id] += base * (s.elapsed_seconds - s.stop_time_sec) / 60 - s.lineal_ft
        clock[s.quality_id] += s.elapsed_seconds / 60
    return {"minutes": minutes, "speed": sum(s.lineal_ft for s in setups) / minutes,
            "target": sum(speed[g] * m for g, m in clock.items()) / minutes,
            "share": {g: m / minutes for g, m in clock.items()},
            "stops": {r: c[0] / minutes for r, c in stops.items()}, "stop_cells": dict(stops),
            "planned": {r: c[0] / minutes for r, c in planned.items()}, "external": {r: c[0] / minutes for r, c in external.items()},
            "apart_cells": {**{("planned", r): c for r, c in planned.items()}, **{("external", r): c for r, c in external.items()}},
            "setups": {g: v / minutes for g, v in setup_loss.items()}, "below": {g: v / minutes for g, v in below.items()}}


def speedvar_case(plain, id, period, anchor, shift=None, against="baseline", against_shift=None, *, day="2026-09-14", note=""):
    """get_speed_variance by hand (issue #92), every grade held at its trailing-year baseline (issue #101). The gap
    is the reference speed minus this window's speed with stops, taken directly; each bucket is computed on its own
    definition (mix: the reference's grade baselines at its mix minus this window's; each loss: this side's feet
    below the baseline per scheduled minute minus the reference's), so the tool's claim that they add up is checked
    by the sums here, not assumed. The grade mix is schedule-driven and never priced; the controllable buckets that
    are losses are priced as machine time and summed."""
    span = window(period, anchor)
    speed, since, last = grade_baselines(plain, span[1])
    c = speedvar_side(plain, span, shift, speed)
    if against == "baseline":
        clock = defaultdict(float)
        for s in plain.between("dry_end_setups", since, last):
            clock[s.quality_id] += s.elapsed_seconds / 60
        total = sum(clock.values())
        standard = sum(speed[g] * m for g, m in clock.items()) / total
        r = {"speed": standard, "target": standard, "share": {g: m / total for g, m in clock.items()}, "stops": {}, "planned": {}, "external": {},
             "setups": {}, "below": {}}
    else:
        r = speedvar_side(plain, previous(period, *span) if against == "previous" else span,
                          shift if against == "previous" else against_shift, speed)
    gap = r["speed"] - c["speed"]
    minus = lambda key: {k: c[key].get(k, 0.0) - r[key].get(k, 0.0) for k in set(c[key]) | set(r[key])}
    items = {"stops": minus("stops"), "planned": minus("planned"), "external": minus("external"), "setups": minus("setups"),
             "below_baseline": minus("below"),
             "mix": {g: (r["share"].get(g, 0.0) - c["share"].get(g, 0.0)) * (speed[g] - r["target"]) for g in set(c["share"]) | set(r["share"])}}
    buckets = {key: sum(c[key].values()) - sum(r[key].values()) for key in ("stops", "planned", "external", "setups")}
    buckets.update({"below_baseline": sum(c["below"].values()) - sum(r["below"].values()), "mix": r["target"] - c["target"]})
    # planned maintenance and external stops are a bucket only when either side holds one (the owner, PR #111)
    buckets = {k: v for k, v in buckets.items() if k not in ("planned", "external") or items[k]}
    assert abs(sum(buckets.values()) - gap) < 1e-6, "the buckets add up to the gap, taken directly"
    rates = rates_of(None)
    reference = round(r["speed"], 1)
    values = {"$": {"against": exact(against), "speed_all_fpm": num(c["speed"], 1), "reference_speed_fpm": num(r["speed"], 1),
                    "baseline_speed_fpm": num(c["target"], 1), "reference_baseline_speed_fpm": num(r["target"], 1),
                    "baseline_since": exact(since.isoformat()), "baseline_through": exact(last.isoformat()),
                    "gap_fpm": num(gap, 2), "gap_lineal_ft": num(gap * c["minutes"], 1), "scheduled_minutes": num(c["minutes"], 1),
                    "direction": exact("below" if gap > 0 else "above")}}
    controllable = []
    for key, value in buckets.items():
        way = 1 if value >= 0 else -1
        leading = sorted(((v, k) for k, v in items[key].items() if v * way > 0), key=lambda vk: (-vk[0] * way, vk[1]))
        feet = round(value * c["minutes"], 1)
        row = {"gap_fpm": num(value, 2), "gap_lineal_ft": num(value * c["minutes"], 1), "share_of_gap_pct": num(value / gap * 100, 1),
               "top_item": exact(leading[0][1] if leading else None), "top_item_fpm": num(leading[0][0], 2) if leading else exact(None),
               "items": exact(len(items[key]))}
        # the grade mix and planned maintenance are schedule-driven, external stops are external: never priced
        control = "schedule-driven" if key in ("mix", "planned") else "external" if key == "external" else "controllable"
        row["control"] = exact(control)
        if feet > 0 and control == "controllable":   # each controllable loss bucket priced as machine time: its lineal feet at the reference speed
            priced = money("speed", feet / reference, None, c["minutes"], rates, 0.06 * feet / reference ** 2 + 0.06 / reference)
            row.update({k: priced[k] for k in ("machine_time_usd", "usd", "usd_per_year", "contribution_status")})
            controllable.append(priced["usd"][0])
        else:
            row.update({"usd": exact(None), "contribution_status": exact("not priced")})
        values[f"bucket={key}"] = row
        values["$"][f"{key}_share_pct"] = num(value / gap * 100, 1)
    # the controllable dollars: the priced loss buckets, never the grade mix, planned or external stops (each rounded to the cent, as the tool sums them)
    values["$"]["controllable_usd"] = [round(sum(controllable), 2), 0.02 * len(controllable) + 0.01] if controllable else exact(None)
    top_stop = max(c["stop_cells"], key=lambda k: c["stop_cells"][k][0])
    lost, mins, count = c["stop_cells"][top_stop]
    values[f"details:item={top_stop}"] = {"bucket": exact("stops"), "gap_fpm": num(lost / c["minutes"] - r["stops"].get(top_stop, 0.0), 2),
                                          "minutes": num(mins, 2), "stops": exact(count)}
    # planned maintenance and an outage, each in its own bucket: this side's minutes and stops pinned (coordinator re-review)
    for (key, reason), (lost, mins, count) in sorted(c["apart_cells"].items()):
        values[f"details:item={reason}"] = {"bucket": exact(key), "gap_fpm": num(lost / c["minutes"] - r[key].get(reason, 0.0), 2),
                                            "minutes": num(mins, 2), "stops": exact(count)}
    arguments = {"window": {"period": period, "anchor": anchor}, "shift": shift, "against": against}
    if against == "shift":
        arguments["against_shift"] = against_shift
    coverage = plain.coverage(*span)
    if against == "previous":
        coverage = "complete" if coverage == "complete" and plain.coverage(*previous(period, *span)) == "complete" else "partial"
    return case(id, "get_speed_variance", arguments, {"coverage": coverage, "row_count": len(buckets), "values": values}, day=day, note=note)


# ---------------------------------------------------------------- the case list

def generate():
    """The golden window's record families."""
    return generate_window(date.fromisoformat(AS_OF), seed=SEED, machine_id=MACHINE)


def client_case():
    """get_shift_dollars at other rates held to the client formula (issue #31b): the figures web/money.js makes,
    in the browser, of the same shift's quantities at the post's rates (evals/client_money.json, written by
    evals/make_client_money.py). Every field is exact: the card and the server must not disagree by a cent."""
    doc = json.loads((ROOT / "evals" / "client_money.json").read_text())
    out = doc["output"]
    values = {f"rows:lever={r['lever']}": {k: exact(v) for k, v in r.items() if k != "lever"} for r in out["rows"]}
    values["$"] = {k: exact(v) for k, v in out.items() if k != "rows"}
    return case("value-dollars-shift-0914-shift-2-client", "get_shift_dollars", {"shift": doc["shift"]},
                {"coverage": "complete", "row_count": len(out["rows"]), "values": values}, day=doc["day"], rates=doc["rates"],
                note="The card re-prices this shift in the browser at paper $60, machine time $1,350.50, a $35 margin and a 3.1% "
                     "trim target; the server's own answer at those rates must give the same figures, field for field.")


def client_opportunities_case():
    """get_opportunities at other rates held to the client formula (issue #94, PR 1): money.js's figures of the week of 14 Sep
    for shift 2, the previous week beside each lever included (evals/client_money.json's `opportunities`, written by
    evals/make_client_money.py). Every field is exact."""
    doc = json.loads((ROOT / "evals" / "client_money.json").read_text())
    block = doc["opportunities"]
    out = block["output"]
    values = {f"rows:lever={r['lever']}": {k: exact(v) for k, v in r.items() if k != "lever"} for r in out["rows"]}
    values["$"] = {k: exact(v) for k, v in out.items() if k != "rows"}
    return case("value-dollars-opportunities-week-0914-shift-2-client", "get_opportunities", {"window": block["window"], "shift": block["shift"]},
                {"coverage": "complete", "row_count": len(out["rows"]), "values": values}, day=doc["day"], rates=doc["rates"],
                note="The card re-prices this week's levers, and the previous week beside each (issue #94), in the browser at paper $60, machine "
                     "time $1,350.50, a $35 margin and a 3.1% trim target; the server's own answer at those rates must give the same "
                     "figures, field for field.")


def build(data=None):
    data = data or generate()
    plain = Plain(data)
    cases = []
    # Every KPI tile for September and August, all shifts and per shift.
    cases.append(kpi_case(plain, "value-kpi-september-all", "month", "2026-09-14",
                          note="September against August: every tile, delta and change label."))
    cases.append(kpi_case(plain, "value-kpi-august-all", "month", "2026-08-14",
                          note="August against July, both complete inside the year: every tile, delta and change label."))
    for shift in (1, 2, 3):
        cases.append(kpi_case(plain, f"value-kpi-september-shift-{shift}", "month", "2026-09-14", shift))
        cases.append(kpi_case(plain, f"value-kpi-august-shift-{shift}", "month", "2026-08-14", shift))
    # One production week per shift (and all shifts) and one production day per shift.
    cases.append(kpi_case(plain, "value-kpi-week-0914-all", "week", "2026-09-16"))
    for shift in (1, 2, 3):
        cases.append(kpi_case(plain, f"value-kpi-week-0914-shift-{shift}", "week", "2026-09-16", shift))
        cases.append(kpi_case(plain, f"value-kpi-day-0914-shift-{shift}", "day", "2026-09-14", shift,
                              note="A Monday: the previous production day is the Friday before."))
    # 4-4-5 periods: P2 (31 Aug - 27 Sep) against P1 (3 - 30 Aug), equal 20-day windows; P1 against the prior year's P12.
    cases.append(kpi_case(plain, "value-kpi-fiscal-p2-vs-p1", "fiscal", "2026-09-14",
                          note="Two complete 4-week periods: equal production days, raw totals comparable."))
    cases.append(kpi_case(plain, "value-kpi-fiscal-p1-vs-prior-p12", "fiscal", "2026-08-14",
                          note="P1 (4 weeks) against the prior year's 5-week P12 (29 Jun - 2 Aug): both complete, unequal production days (20 vs 25)."))
    cases.append(kpi_case(plain, "value-kpi-fiscal-first-period-partial", "fiscal", "2025-01-15", day="2025-01-15",
                          note="The data opens on Wednesday 1 Jan 2025 (issue #100), inside P6 of the fiscal year starting 2024-08-05 (30 Dec 2024 - 2 Feb 2025): current partial, previous P5 unavailable, deltas withheld."))
    cases.append(kpi_case(plain, "value-kpi-first-week-no-previous", "week", "2025-01-02", day="2025-01-02",
                          note="The data's first week (30 Dec 2024 - 3 Jan 2025) holds three production days and its previous week is before the dataset: coverage partial, previous null, deltas withheld."))
    cases.append(kpi_case(plain, "value-kpi-second-week-previous-partial", "week", "2025-01-08", day="2025-01-08",
                          note="The data's second week (6 - 10 Jan 2025) is complete; its previous week holds only the data's first three days: previous values shown, partial, deltas withheld (the path value-kpi-first-month-previous-partial held before issue #100)."))
    cases.append(kpi_case(plain, "value-kpi-first-month-previous-unavailable", "month", "2025-01-15", day="2025-01-15",
                          note="Renamed from value-kpi-first-month-previous-partial (issue #100), an intended rename, not a removal (owner ruling (a), 2026-11-12): the data now opens on the first of a month, so the first month has no previous month and no month is partial at the start; value-kpi-second-week-previous-partial keeps the partial-previous path. January 2025 is complete; December 2024 is before the dataset: previous unavailable, deltas withheld."))
    cases.append(kpi_case(plain, "value-kpi-last-week-partial", "week", "2026-09-29",
                          note="The week of 28 September has three production days: coverage partial, deltas withheld."))
    # The counts a count question opens with (issue #113), from the raw setup and wet-end run records.
    cases.append(quantity_case(plain, "value-quantity-week-0907-all", "week", "2026-09-07",
                               note="How many setups, paper changes and order changes 7-11 Sep, all shifts: paper changes counted as the week's wet-end run records."))
    cases.append(quantity_case(plain, "value-quantity-week-0907-shift-2", "week", "2026-09-07", 2,
                               note="The same week on shift 2: paper changes as the distinct runs its setups ran on (a run that spans a shift change counts in both)."))
    cases.append(quantity_case(plain, "value-quantity-day-0911-all", "day", "2026-09-11",
                               note="Fri 11 Sep, the production day before Mon 14 Sep, all shifts: the day the issue's 'yesterday' rows read."))
    cases.append(compare_case(plain, "value-compare-september-vs-august", ("month", "2026-09-01"), ("month", "2026-08-01")))
    cases.append(compare_case(plain, "value-compare-day-0914-vs-0803-shift-1", ("day", "2026-09-14"), ("day", "2026-08-03"), 1))
    # The downtime Pareto for the story week (7-11 September), by reason and by place, minutes and count.
    for group_by in ("reason", "place", "kind"):
        for measure in ("minutes", "count"):
            if group_by == "kind" and measure == "count":
                continue
            cases.append(pareto_case(plain, f"value-pareto-week-0907-{group_by}-{measure}", "week", "2026-09-09", group_by, measure,
                                     note="The missed-splice week: Splicer 3 minutes against the week before."))
    cases.append(pareto_case(plain, "value-pareto-september-place-minutes-shift-2", "month", "2026-09-14", "place", "minutes", 2))
    # The waste breakdown for both months and the story week.
    cases.append(waste_case(plain, "value-waste-september", "month", "2026-09-14"))
    cases.append(waste_case(plain, "value-waste-august", "month", "2026-08-14",
                            note="August against July: both complete, previous columns and deltas present."))
    cases.append(waste_case(plain, "value-waste-first-week-no-previous", "week", "2025-01-02", day="2025-01-02",
                            note="The window's first week: its previous week is before the dataset, so previous columns and deltas are null."))
    cases.append(waste_case(plain, "value-waste-week-0907", "week", "2026-09-09"))
    # Stops profile: the month with the Monday effect and one week for one shift.
    cases.append(profile_case(plain, "value-stops-profile-august", "month", "2026-08-14"))
    cases.append(profile_case(plain, "value-stops-profile-september", "month", "2026-09-14"))
    cases.append(profile_case(plain, "value-stops-profile-week-0914-shift-1", "week", "2026-09-14", 1))
    # Totals by grade: both months, the window's first week (previous unavailable: null), one week for one shift.
    cases.append(grade_case(plain, "value-grade-totals-september", "month", "2026-09-14"))
    cases.append(grade_case(plain, "value-grade-totals-august", "month", "2026-08-14",
                            note="August against July: previous and delta volume present."))
    cases.append(grade_case(plain, "value-grade-totals-first-week-no-previous", "week", "2025-01-02", day="2025-01-02",
                            note="The previous week is before the dataset: previous and delta volume are null, never zero."))
    cases.append(grade_case(plain, "value-grade-totals-week-0914-shift-2", "week", "2026-09-14", 2))
    # Rollstock (paper consumed) from the wet-end records: both months, the window's first week (previous
    # unavailable: null), and one week for one shift, where the feet are the setups that shift ran on each paper run.
    cases.append(rollstock_case(plain, "value-rollstock-september", "month", "2026-09-14",
                                note="Whole paper runs by the production day they started on; MSF is feet x width, no basis weight."))
    cases.append(rollstock_case(plain, "value-rollstock-august", "month", "2026-08-14",
                                note="August against July: previous feet, MSF, runs and deltas present."))
    cases.append(rollstock_case(plain, "value-rollstock-first-week-no-previous", "week", "2025-01-02", day="2025-01-02",
                                note="The previous week is before the dataset: previous feet, MSF, runs and deltas are null, never zero."))
    cases.append(rollstock_case(plain, "value-rollstock-week-0914-shift-2", "week", "2026-09-14", 2,
                                note="One shift: the setups it ran on each run; a run spanning two shifts counts in both."))
    # Over/under-run by knife: the story week for one shift, and September for all shifts.
    cases.append(overrun_case(plain, "value-overrun-week-0914-shift-2", "week", "2026-09-14", 2))
    cases.append(overrun_case(plain, "value-overrun-september", "month", "2026-09-14"))
    # Speed opportunity: September by grade x width, the story week by grade x crew for one shift.
    cases.append(speed_case(plain, "value-speed-opportunity-september-width", "month", "2026-09-14",
                            note="Best fifth = the fastest fifth of each cell's setups by speed without stops (ntile 5, ratio of sums); setups under two running minutes excluded and counted."))
    cases.append(speed_case(plain, "value-speed-opportunity-week-0907-crew-shift-2", "week", "2026-09-09", "crew", 2))
    # Trends for trim and warp, plus a series that starts before the dataset. The eight- and nine-week
    # series carry the heavy-case budget; the four-week one runs well inside the default.
    cases.append(trend_case(plain, "value-trend-trim-8w", "trim_pct", 8, "2026-09-30", day="2026-09-30", max_ms=HEAVY_MAX_MS))
    cases.append(trend_case(plain, "value-trend-warp-8w", "warp_pct", 8, "2026-09-14", max_ms=HEAVY_MAX_MS))
    cases.append(trend_case(plain, "value-trend-stops-9w-missing-weeks", "stops", 9, "2025-02-12", day="2025-02-12", max_ms=HEAVY_MAX_MS,
                            note="Nine weeks back from 12 Feb 2025 reaches before the data: the weeks of 16 and 23 Dec 2024 are listed as missing, never as zero, and the week of 30 Dec is partial."))
    cases.append(trend_case(plain, "value-trend-msf-per-day-4w-shift-3", "msf_per_day", 4, "2026-09-14", 3))
    # The daily tools for three production days: the first day, a mid-September Monday, the last day.
    for day in ("2026-08-03", "2026-09-14", "2026-09-30"):
        tag = day[5:].replace("-", "")
        for shift in (1, 2, 3):
            cases.append(day_kpi_case(plain, f"value-day-kpis-{tag}-shift-{shift}", day, shift))
        cases.append(day_downtime_case(plain, f"value-day-downtime-{tag}-reason-shift-2", day, 2, "reason"))
        cases.append(day_downtime_case(plain, f"value-day-downtime-{tag}-kind-shift-1", day, 1, "kind"))
        cases.append(day_downtime_case(plain, f"value-day-downtime-{tag}-maintenance-place-shift-3", day, 3, "place", "Maintenance"))
        cases.append(day_quality_case(plain, f"value-day-quality-{tag}-shift-3", day, 3))
    # The day's KPI row under All (issue #177, the owner's ruling of 2026-11-15): a day card leads with the day, all shifts
    # together, so the day's figures are ratios of its sums, computed here a second time from the records.
    cases.append(day_total_kpi_case(plain, "value-day-total-kpis-0914", "2026-09-14",
                                    note="The day across its three shifts: lineal feet summed, speed over 1,440 minutes, percent of grade "
                                         "target over the day's targeted feet, downtime over 86,400 scheduled seconds, dry-end waste over the "
                                         "day's yield after trim and shear; never an average of the shifts' percents."))
    cases.append(day_total_kpi_case(plain, "value-day-total-kpis-0916-outage", "2026-09-16",
                                    note="The day of September's power outage (third shift): the outage minutes are in the day's downtime, "
                                         "over the day's scheduled time."))
    cases.append(day_total_kpi_case(plain, "value-day-total-kpis-0914-shifts-1-3", "2026-09-14", shifts=(1, 3),
                                    note="The tool over two listed shifts: shifts 1 and 3 and their 960 minutes, never shift 2. (The "
                                         "offline planner asks it of all three shifts only: the owner's ruling covers a question naming no shift.)"))
    cases.append(day_total_kpi_case(plain, "value-day-total-kpis-0914-corrupt", "2026-09-14", corrupt=True,
                                    note="Shift 2 holds the refused trim record: it is named in excluded_shifts and left out, and the day "
                                         "is shifts 1 and 3 alone over their 960 minutes, with the excluded record reported."))
    # Data quality: the corrupt trim record is excluded, reported with its raw value, and never averaged in.
    # Ruling (d), owner 2026-11-12: good output is gross minus every recorded waste line, so the lines and good output
    # add back to gross, for a shift (the daily KPI row) and for a month (the waste breakdown).
    cases.append(day_kpi_case(plain, "value-good-output-adds-back-shift", "2026-09-14", 2,
                              note="Owner ruling (d), 2026-11-12: good output is the saleable board, gross minus every recorded waste "
                                   "line. trim_sqft + shear_sqft + reject_sqft + changeover_sqft + waste_board_sqft + admin_sqft + "
                                   "estimated_good_sqft = gross_sqft for the shift; each line is computed here from the reject lines and "
                                   "the lanes, independently of the tool."))
    cases.append(waste_case(plain, "value-good-output-adds-back-month", "month", "2026-09-14",
                            note="Owner ruling (d), 2026-11-12: over September, the waste breakdown's recorded lines (trim, shear, "
                                 "changeover, cutoff-knife and stacker boards, dry-end, planning / admin) plus good_output_sqft add "
                                 "back to gross_sqft; the generator computes good output both as gross minus the month's line "
                                 "totals and as each setup's own good output summed, and writes only when they agree. The bale and its unexplained "
                                 "remainder are a scale reading, not a line."))
    cases.append(day_kpi_case(plain, "value-dq-corrupt-trim-excluded", "2026-09-14", 2, corrupt=True,
                              note="Expected values are sums over the remaining valid setups: the 99,999,999 sq ft trim is reported in excluded_records, not averaged in."))
    cases.append(day_kpi_case(plain, "value-dq-corrupt-other-shift-complete", "2026-09-14", 1, corrupt=True,
                              note="The bad record sits in shift 2; shift 1 stays complete and unchanged."))
    # Dollars (issue #31): the quantities priced at the post's rates, a second time by hand.
    cases.append(shift_dollars_case(plain, "value-dollars-shift-0914-shift-2", "2026-09-14", 2,
                                    note="Where the money went in shift 2: every gap priced at the post's rates; contribution reads 'margin not set', never $0."))
    cases.append(shift_dollars_case(plain, "value-dollars-shift-0930-shift-1", "2026-09-30", 1))
    cases.append(shift_dollars_case(plain, "value-dollars-shift-0917-shift-1-planned-apart", "2026-09-17", 1,
                                    note="Thursday's first shift holds the planned maintenance window (133 minutes on the v2 records): on the card, apart from "
                                         "the ranked losses, and in the all-in total only (the owner, PR #111)."))
    cases.append(day_dollars_case(plain, "value-dollars-day-0916-outage-apart", "2026-09-16",
                                  note="The day of September's power outage (third shift): the outage is apart, unranked, in the all-in total only."))
    cases.append(shift_dollars_case(plain, "value-dollars-shift-0914-shift-2-rates", "2026-09-14", 2, "paper:66,hour:1500,margin:40",
                                    note="The same shift with paper x1.2, machine time x1.25 and a $40/MSF margin: each dollar scales with its own rate only."))
    cases.append(day_dollars_case(plain, "value-dollars-day-0914", "2026-09-14",
                                  note="The card's all-shifts total for the day: each gap summed over the three shifts and priced once on the day, "
                                       "with each shift's own total beside it (issue #31b review: the server's figure, not the browser's)."))
    cases.append(day_dollars_case(plain, "value-dollars-day-0914-rates", "2026-09-14", "paper:60,hour:1350.5,margin:35,trim:3.1"))
    cases.append(day_dollars_case(plain, "value-dollars-day-0914-shifts-1-3", "2026-09-14", shifts=(1, 3),
                                  note="A question about shifts 1 and 3: the day total covers those two shifts and their 960 minutes, never shift 2."))
    cases.append(day_dollars_case(plain, "value-dollars-day-0914-corrupt", "2026-09-14", corrupt=True,
                                  note="Shift 2 holds the refused trim record: it is named in excluded_shifts and left out, and the day is priced "
                                       "over shifts 1 and 3 alone (their gross and 960 minutes), with the excluded record reported."))
    cases.append(day_dollars_case(plain, "value-dollars-day-0216-corrupt", "2026-02-16", corrupt=True,
                                  note="The data-quality toggle on 16 Feb 2026 (the review of PR #168's fix round, finding 2): shift 2 is left out, and "
                                       "shifts 1 and 3 print their shares of the day's own records, the figures they print without the toggle "
                                       "(shift 1 $334, not the $335 a root of shifts 1 and 3 alone gave it)."))
    cases.append(waste_dollars_case(plain, "value-dollars-waste-september", "month", "2026-09-14",
                                    note="What waste genuinely costs: each bucket's MSF x paper, plus the run time shear and rejects took."))
    cases.append(pareto_dollars_case(plain, "value-dollars-pareto-week-0907-shift-2", "week", "2026-09-09", 2))
    cases.append(opportunities_case(plain, "value-dollars-opportunities-september", "month", "2026-09-14",
                                    note="Where to look: the levers ranked by dollars a year at the post's volumes."))
    cases.append(opportunities_case(plain, "value-dollars-opportunities-week-0914-shift-2-margin", "week", "2026-09-14", 2, "margin:40,trim:3",
                                    note="A $40/MSF margin and a 3% trim target: contribution is priced beside, never added, and trim points over 3% become a lever."))
    cases.append(opportunities_case(plain, "value-dollars-opportunities-september-shift-1-ptd-year", "month", "2026-09-14", 1,
                                    note="Issue #164, finding 7: shift 1's levers over September and their dollars a year at shift 1's own "
                                         "period-to-date rate (the 4-4-5 period containing 30 September, read with the period before it while it "
                                         "holds fewer than five production days), never the window scaled to a whole machine-year."))
    # Issue #94, PR 1: the previous window of the same grain and shift scope beside every lever, by hand: its cells on the ledger,
    # each lever's dollars above standard there and the change, the card's total the same, for a week, a month and a 4-4-5 period,
    # each shift and all, at the post's rates and at others (the trim target a rate), and the records' first week with none before it.
    for period, name in (("week", "week-0914"), ("month", "september"), ("fiscal", "p2")):
        for shift in (None, 1, 2, 3):
            cases.append(previous_case(plain, f"value-previous-{name}-{'all' if shift is None else f'shift-{shift}'}", period, "2026-09-14", shift,
                                       note=f"The {'4-4-5 period' if period == 'fiscal' else period} before the one asked, "
                                            f"{'all shifts' if shift is None else f'shift {shift}'}: each lever's dollars above standard "
                                            "there and the change, priced on its own cells and never annualized."))
    cases.append(previous_case(plain, "value-previous-week-0914-shift-2-rates", "week", "2026-09-14", 2, "paper:60,hour:1350.5,margin:35,trim:3.1",
                               note="At other rates and a 3.1% trim target: the previous week's trim lever is its cells' gaps to the new target."))
    cases.append(previous_case(plain, "value-previous-september-supervisor", "month", "2026-09-14", lens="supervisor",
                               note="The supervisor lens keeps its own order and total: the previous total beside its headline is its controllable levers'."))
    cases.append(previous_case(plain, "value-previous-first-week-unavailable", "week", "2025-01-01", day="2025-01-01",
                               note="The records' first week: the week before is outside the records, so every previous figure is None, never zero."))
    # the owner's downtime answer (issue #101): a day of all shifts, the flagged maintenance shift, a month with many flags
    cases.append(review_case(plain, "value-review-day-0930", "day", "2026-09-30", day="2026-09-30",
                             note="The golden year's last production day, all shifts: a flagged operator shift (third shift, glue / starch) and its recurrence over the year."))
    cases.append(review_case(plain, "value-review-day-0504-shift-1", "day", "2026-05-04", 1, day="2026-05-04",
                             note="First shift on the day of a power outage (14 minutes on the v2 records): the outage is external (the owner, PR #111), so it is listed apart and never in the shift's maintenance, which is on target; the flag that fires is the shift's operator downtime."))
    cases.append(review_case(plain, "value-review-september", "month", "2026-09-14",
                             note="A month: every one of its many flags, each with its own trailing year."))
    cases.append(review_case(plain, "value-review-day-0928", "day", "2026-09-28", day="2026-09-28",
                             note="One operator flag on the v2 records (first shift, led by order changes), whose leading reason was over its band on its own once more in the year, so recurrence is not zero."))
    cases.append(review_case(plain, "value-review-day-0907", "day", "2026-09-07", day="2026-09-07",
                             note="Two operator flags (shifts 1 and 3), each led by missed splices that were over the band on their own once more in the year (yesterday-review-from-tuesday asks for this day; issue #100's records)."))
    cases.append(review_case(plain, "value-review-first-month-shift-2", "month", "2025-01-15", 2, day="2025-01-15",
                             note="The data's first month, January 2025 (issue #100: the records start on 1 January 2025; anchored on September 2025, the old rolling year's first month, before): the previous month is outside the records, so every previous figure is None, never zero."))
    # the owner's two lenses on the same levers (issue #101), totals recomputed here, not with the cost model
    cases.append(opportunities_case(plain, "value-dollars-supervisor-september", "month", "2026-09-14", lens="supervisor",
                                    note="The supervisor lens: the controllable losses ranked, schedule-driven trim and planned maintenance unranked."))
    cases.append(ownership_case(plain, "value-dollars-ownership-september", "month", "2026-09-14",
                                note="The ownership lens: the total cost of waste, side trim first. Every line of the waste breakdown is "
                                     "a lever, each priced once (owner ruling (d) on PR #123): the changeover rejects, the cutoff-knife "
                                     "and stacker waste boards and planning / admin (not production waste) included."))
    cases.append(ownership_total_case(plain, "value-ownership-total-is-the-waste-breakdown-september", "month", "2026-09-14",
                                      note="The coordinator's re-review of PR #123 (owner ruling (d)): the ownership lens's total equals "
                                           "the waste breakdown's total for September, every line it lists priced once, but the dry-end "
                                           "total (its five families are lines already) and the bale (the scale reading the lines and the "
                                           "unexplained remainder add to). The lens priced the cutoff-knife and stacker boards and planning "
                                           "/ admin zero times before."))
    cases.append(ownership_total_case(plain, "value-ownership-total-is-the-waste-breakdown-week-0914-shift-2", "week", "2026-09-14", 2,
                                      note="The same identity for one shift over the story week."))
    # Speed variance (issue #92): the gap split into stops, setups, below-target running and grade mix, by hand,
    # against target (the usual grade mix), against the previous week, and one shift against another.
    cases.append(speedvar_case(plain, "value-speedvar-september-baseline", "month", "2026-09-14",
                               note="Against each grade's trailing-year baseline at the usual grade mix (the share of the setup clock over the same year; issue #101): the buckets add up to the gap taken directly, and the grade mix is schedule-driven, never priced."))
    cases.append(speedvar_case(plain, "value-speedvar-week-0914-shift-2-previous", "week", "2026-09-14", 2, "previous",
                               note="Against the previous week: each loss is this week's feet below the grade baselines per scheduled minute minus the week before's; an offset bucket is not priced."))
    cases.append(speedvar_case(plain, "value-speedvar-week-0914-shift-3-vs-shift-1", "week", "2026-09-14", 3, "shift", 1,
                               note="Shift 3 against shift 1 over the same week: shift 1's Thursday planned maintenance makes stops an offset; the heavier grade mix of shift 3 is part of its gap."))
    cases.append(client_case())
    cases.append(client_opportunities_case())
    cases.extend(semantic_cases(plain))   # the semantic model's new combinations (issue #117)
    assert len({c["id"] for c in cases}) == len(cases)
    return {
        "about": "GENERATED by evals/make_value_goldens.py from plain Python sums over synth.generate_window() for the window "
                 "from first_day to as_of; do not edit by hand. Each value is [expected, tolerance]; tolerance null means exact. "
                 "evals/run.py scores them against the store of that window and refuses them when content_hash differs.",
        "generator": "evals/make_value_goldens.py",
        "seed": SEED, "as_of": AS_OF, "first_day": FIRST_DAY, "machine_id": MACHINE,
        "content_hash": data["content_hash"],
        "cases": cases,
    }


# ---------------------------------------------------------------- the semantic model (issue #117), by hand
# Combinations of measure x group_by x filter that no other tool answers, recomputed here from the record families
# with plain Python: the semantic compiler's DuckDB SQL is not imported for any number. A row is selected by its
# group-by dimension's value; `$` is the envelope (the total over every row).

def semantic_case(id, arguments, expect, *, day="2026-09-14", note=""):
    query = {"measure": arguments["measure"], "window": arguments["window"], "group_by": arguments.get("group_by", []),
             "filters": arguments.get("filters", {}), "shift": arguments.get("shift"), "compare": arguments.get("compare"),
             "order": arguments.get("order"), "limit": arguments.get("limit", 25)}
    return case(id, "semantic_query", query, expect, day=day, note=note)


def _iso(text):
    return f"{text[:4]}-{text[4:6]}-{text[6:]}"


def _shares(values):
    total = sum(values.values())
    return {k: (v / total * 100 if total else None) for k, v in values.items()}


def semantic_downtime_by_grade_case(plain):
    """Unplanned maintenance minutes by the grade of the setup that held each stop, over a week, all shifts."""
    start, end = window("week", "2026-09-14")
    grade = {s.setup_id: s.quality_id for s in plain.between("dry_end_setups", start - timedelta(days=1), end)}
    minutes, count = defaultdict(float), defaultdict(int)
    for st in plain.between("stops", start, end):
        if st.kind == "Maintenance":
            minutes[grade[st.setup_id]] += st.duration_sec / 60
            count[grade[st.setup_id]] += 1
    share = _shares(minutes)
    values = {f"grade={g}": {"value": approx(minutes[g]), "source_count": exact(count[g]), "share_pct": approx(share[g])} for g in minutes}
    values["$"] = {"value": approx(sum(minutes.values())), "source_count": exact(sum(count.values())), "groups": exact(len(minutes))}
    return semantic_case("value-semantic-downtime-by-grade-maintenance-week-0914",
                         {"measure": "downtime_minutes", "window": {"period": "week", "anchor": "2026-09-14"}, "group_by": ["grade"],
                          "filters": {"kind": "Maintenance"}},
                         {"coverage": "complete", "row_count": len(minutes), "values": values},
                         note="Maintenance minutes by the grade of the setup that held each stop: a split no other tool makes.")


def semantic_rejects_by_order_case(plain):
    """Dry-end rejected area by the order of the lane each reject line fell on, one shift of one day, every order listed."""
    day = date(2026, 9, 14)
    sqft, lines = defaultdict(float), defaultdict(int)
    for s in plain.between("dry_end_setups", day, day, 2):
        order_of = {lane.lane: lane.order_number for lane in s.lanes}
        for r in s.rejects:
            if LINE[r.category] == "dry_end":   # the dry-end quality lines, never changeover or planning / admin
                sqft[order_of[r.lane]] += r.sqft
                lines[order_of[r.lane]] += 1
    top = sorted(sqft, key=lambda o: (-sqft[o], o))
    values = {f"order={o}": {"value": approx(sqft[o]), "source_count": exact(lines[o])} for o in top[:5]}
    values["#0"] = {"order": exact(top[0])}
    values["$"] = {"value": approx(sum(sqft.values())), "source_count": exact(sum(lines.values())), "groups": exact(len(sqft))}
    return semantic_case("value-semantic-rejects-by-order-0914-shift-2",
                         {"measure": "reject_sqft", "window": {"period": "day", "anchor": "2026-09-14"}, "group_by": ["order"],
                          "shift": 2, "limit": 200},
                         {"coverage": "complete", "row_count": len(sqft), "values": values},
                         note="Rejects by the order on the lane each reject line records: every order of the shift, largest first.")


def semantic_dry_end_by_flute_case(plain):
    """Dry-end rejects over the yield after trim and shear, by flute, for a month, both sides split by flute."""
    start, end = window("month", "2026-09-14")
    rejects, net = defaultdict(float), defaultdict(float)
    for s in plain.between("dry_end_setups", start, end):
        flute = s.quality_id.split("-")[1]
        rejects[flute] += sum(r.sqft for r in s.rejects if LINE[r.category] == "dry_end")
        net[flute] += s.total_produced_sqft - s.trim_sqft - s.chop_sqft
    values = {f"flute={f}": {"value": approx(rejects[f] / net[f] * 100), "numerator": approx(rejects[f]), "denominator": approx(net[f]),
                             "band": exact(_band("dry_end", rejects[f] / net[f] * 100))} for f in rejects}
    values["$"] = {"value": approx(sum(rejects.values()) / sum(net.values()) * 100)}
    return semantic_case("value-semantic-dry-end-pct-by-flute-september",
                         {"measure": "dry_end_pct", "window": {"period": "month", "anchor": "2026-09-14"}, "group_by": ["flute"]},
                         {"coverage": "complete", "row_count": len(rejects), "values": values},
                         note="Dry-end rejects as a percent of the yield after trim and shear, single wall (C) against double wall (BC, EB).")


def semantic_operator_pct_by_day_case(plain):
    """Operator downtime as a percent of each production day's scheduled minutes over a week; a day without an operator
    stop is a recorded zero."""
    start, end = window("week", "2026-09-14")
    minutes, scheduled = defaultdict(float), defaultdict(float)
    for sh in plain.between("shifts", start, end):
        scheduled[_iso(sh.production_date)] += sh.scheduled_minutes
    for st in plain.between("stops", start, end):
        if st.kind == "Operator":
            minutes[_iso(st.production_date)] += st.duration_sec / 60
    values = {f"day={d}": {"value": approx(minutes[d] / scheduled[d] * 100), "denominator": exact(scheduled[d]),
                           "band": exact(_band("operator", minutes[d] / scheduled[d] * 100))} for d in scheduled}
    values["$"] = {"value": approx(sum(minutes.values()) / sum(scheduled.values()) * 100),
                   "band": exact(_band("operator", sum(minutes.values()) / sum(scheduled.values()) * 100))}
    return semantic_case("value-semantic-operator-downtime-pct-by-day-week-0914",
                         {"measure": "downtime_pct", "window": {"period": "week", "anchor": "2026-09-14"}, "group_by": ["day"],
                          "filters": {"kind": "Operator"}},
                         {"coverage": "complete", "row_count": len(scheduled), "values": values},
                         note="Each day's operator minutes over its own scheduled minutes, against the owner's operator band.")


def semantic_lineal_per_setup_by_crew_case(plain):
    """Lineal feet per setup by the crew on shift, for a month: a setup is its shift's, the crew is the shift record's."""
    start, end = window("month", "2026-09-14")
    crew = {(sh.production_date, sh.shift_number): sh.group_name for sh in plain.between("shifts", start, end)}
    feet, setups = defaultdict(float), defaultdict(int)
    for s in plain.between("dry_end_setups", start, end):
        c = crew[(s.production_date, s.shift_number)]
        feet[c] += s.lineal_ft
        setups[c] += 1
    values = {f"crew={c}": {"value": approx(feet[c] / setups[c]), "numerator": approx(feet[c]), "denominator": exact(setups[c])} for c in feet}
    values["$"] = {"value": approx(sum(feet.values()) / sum(setups.values()))}
    return semantic_case("value-semantic-lineal-per-setup-by-crew-september",
                         {"measure": "lineal_per_setup", "window": {"period": "month", "anchor": "2026-09-14"}, "group_by": ["crew"]},
                         {"coverage": "complete", "row_count": len(feet), "values": values},
                         note="Run length per setup by crew: the crew comes from the shift record each setup belongs to.")


def semantic_downtime_usd_by_place_case(plain):
    """Minutes stopped at each place priced as machine time at the post's rates, one shift over a week."""
    start, end = window("week", "2026-09-09")
    minutes = defaultdict(float)
    for st in plain.between("stops", start, end, 2):
        minutes[st.place] += st.duration_sec / 60
    gross = sum(s.total_produced_sqft for s in plain.between("dry_end_setups", start, end, 2))
    scheduled = sum(sh.scheduled_minutes for sh in plain.between("shifts", start, end, 2))
    rates = rates_of(None)
    values = {}
    for place, qty in minutes.items():
        priced = money("downtime", qty, gross, scheduled, rates)
        values[f"place={place}"] = {"quantity": approx(qty), "value": priced["usd"], "usd": priced["usd"], "usd_per_year": priced["usd_per_year"]}
    total = money("downtime", sum(minutes.values()), gross, scheduled, rates)
    values["$"] = {"quantity": approx(sum(minutes.values())), "value": total["usd"]}
    return semantic_case("value-semantic-downtime-usd-by-place-week-0907-shift-2",
                         {"measure": "downtime_usd", "window": {"period": "week", "anchor": "2026-09-09"}, "group_by": ["place"], "shift": 2},
                         {"coverage": "complete", "row_count": len(minutes), "values": values},
                         note="Downtime priced as machine time by machine place: each place's minutes times the post's machine rate.")


def semantic_paper_changes_by_period_case(plain):
    """Distinct paper runs by 4-4-5 period over a calendar month that straddles two periods."""
    start, end = window("month", "2026-09-14")
    runs, setups = defaultdict(set), defaultdict(int)
    for s in plain.between("dry_end_setups", start, end):
        moment = date.fromisoformat(_iso(s.production_date))
        period = fiscal_bounds(moment)[0].isoformat()
        runs[period].add(s.wet_end_id)
        setups[period] += 1
    values = {f"period={p}": {"value": exact(len(runs[p])), "source_count": exact(setups[p])} for p in runs}
    values["$"] = {"value": exact(len(set().union(*runs.values())))}
    return semantic_case("value-semantic-paper-changes-by-period-september",
                         {"measure": "paper_changes", "window": {"period": "month", "anchor": "2026-09-14"}, "group_by": ["period"]},
                         {"coverage": "complete", "row_count": len(runs), "values": values},
                         note="September 2026 holds the end of 4-4-5 P2 and the start of P3: paper changes by period, by the generator's own calendar arithmetic.")


def semantic_order_changes_case(plain):
    """Setups an order change started (change code O) over a week, against the week before."""
    now, before = window("week", "2026-09-14"), window("week", "2026-09-07")
    count = lambda span: sum(s.change_code == "O" for s in plain.between("dry_end_setups", *span))
    return semantic_case("value-semantic-order-changes-week-0914-vs-previous",
                         {"measure": "order_changes", "window": {"period": "week", "anchor": "2026-09-14"}, "compare": "previous"},
                         {"coverage": "complete", "row_count": 0,
                          "values": {"$": {"value": exact(count(now)), "previous_value": exact(count(before)), "delta": exact(count(now) - count(before))}}},
                         note="Order changes are the setups whose change code is O; the week before beside it.")


def semantic_zero_case(plain):
    """A shift with no maintenance stop: its maintenance downtime is a recorded 0% of its 480 minutes, never unavailable
    (found by the differential tests of issue #117: a sum over no records read null). The first such shift of September."""
    for day, shift in ((d, s) for d in weekdays(date(2026, 9, 1), date(2026, 9, 30)) for s in (1, 2, 3)):
        if not any(st.kind == "Maintenance" for st in plain.between("stops", day, day, shift)):
            break
    minutes = sum(st.duration_sec / 60 for st in plain.between("stops", day, day, shift) if st.kind == "Maintenance")
    scheduled = sum(sh.scheduled_minutes for sh in plain.between("shifts", day, day, shift))
    assert minutes == 0
    return semantic_case(f"value-semantic-maintenance-pct-zero-{day:%m%d}-shift-{shift}",
                         {"measure": "downtime_pct", "window": {"period": "day", "anchor": day.isoformat()}, "filters": {"kind": "Maintenance"}, "shift": shift},
                         {"coverage": "complete", "row_count": 0,
                          "values": {"$": {"value": approx(minutes / scheduled * 100), "numerator": approx(minutes), "denominator": exact(scheduled),
                                           "band": exact(_band("maintenance", 0.0))}}},
                         day=day.isoformat(), note="No maintenance stop on this shift: 0% of its scheduled minutes, on target, never unavailable.")


def _band(band_id, value):
    spec = BANDS[band_id]
    if spec["home_run"] is not None and value <= spec["home_run"]:
        return "home run"
    if value <= spec["target"]:
        return "on target"
    return "flag" if spec["flag"] is not None and value > spec["flag"] else "over target"


BANDS = {b["id"]: b for b in json.loads((ROOT / "src" / "investigator" / "targets.json").read_text())["bands"]}


def semantic_cases(plain):
    return [semantic_downtime_by_grade_case(plain), semantic_rejects_by_order_case(plain), semantic_dry_end_by_flute_case(plain),
            semantic_operator_pct_by_day_case(plain), semantic_lineal_per_setup_by_crew_case(plain),
            semantic_downtime_usd_by_place_case(plain), semantic_paper_changes_by_period_case(plain), semantic_order_changes_case(plain),
            semantic_zero_case(plain)]


def check_catalog():
    """The tile list here must equal the application's catalog (names and better direction only)."""
    from investigator.record_store import KPI_CATALOG, TREND_METRICS, WASTE_CATEGORIES
    catalog = {key: better for key, _, _, better in KPI_CATALOG}
    mine = {key: better for key, (better, _) in TILES.items()}
    if catalog != mine:
        raise SystemExit(f"TILES drifted from KPI_CATALOG: {sorted(set(catalog.items()) ^ set(mine.items()))}")
    if not set(TREND_METRICS) <= set(TREND_PLACES) or tuple(k for k, _ in WASTE_CATEGORIES) != WASTE:
        raise SystemExit("trend metrics or waste categories drifted from the application")


def check_rates():
    """The post's numbers typed here must equal the application's defaults (rates.json)."""
    defaults = json.loads((ROOT / "src" / "investigator" / "rates.json").read_text())
    rates = {r["short"]: r["default"] for r in defaults["rates"]}
    facts = {a["id"]: a["value"] for a in defaults["assumptions"]}
    mine = {"paper": PAPER, "hour": HOUR, "margin": None, "trim": TRIM_TARGET}
    if rates != mine or facts["annual_msf_per_machine"] != ANNUAL_MSF or facts["required_fpm"] * facts["net_width_in"] / 12 / 1000 != MSF_PER_MIN:
        raise SystemExit(f"rates.json drifted from the post's numbers here: {rates} vs {mine}")


def render(golden):
    return json.dumps(golden, indent=1) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--check', action='store_true', help='compare with the committed file instead of writing')
    args = parser.parse_args(argv)
    check_catalog()
    check_rates()
    golden = build()
    text = render(golden)
    values = sum(len(v) for c in golden["cases"] for v in c["expect"]["values"].values())
    if args.check:
        if not OUT.exists() or OUT.read_text() != text:
            print(f"{OUT.relative_to(ROOT)} is stale: run python3 evals/make_value_goldens.py")
            return 1
        print(f"{OUT.relative_to(ROOT)} is current: {len(golden['cases'])} value cases, {values} expectations, hash {golden['content_hash'][:12]}")
        return 0
    OUT.write_text(text)
    print(f"wrote {OUT.relative_to(ROOT)}: {len(golden['cases'])} value cases, {values} expectations, "
          f"dataset {golden['content_hash'][:12]}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
