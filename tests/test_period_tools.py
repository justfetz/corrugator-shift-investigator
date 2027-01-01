"""Known-answer tests for the period tools and the offline routing to them.

Every expectation is a plain Python sum over the `generate_months()` lists of
August and September 2026, which hold exactly the records the store's year
holds for those days (per-day seeding, issue #35): the DuckDB path is never
reused to compute what it is being checked against. The literal numbers
pinned below are the value goldens of the default seed; they move only with
an intended generator change (the content hash is pinned in
test_synth_determinism.py). The store runs from 1 January 2025 to 2026-09-30
(tests/conftest.py), so July is inside it and the windows before its first
day are the ones that read unavailable.
"""
from collections import defaultdict
from datetime import date, timedelta
import json
from pathlib import Path
import re
import pytest
from investigator.agent import Agent, Context, PERIOD_TOOLS, TOOL_SCHEMAS, parse_request
from investigator.record_store import (KPI_CATALOG, TREND_METRICS, default_store, fiscal_bounds, parse_window, previous_window, window_label)
from investigator import records as R
from investigator.synth import generate_months

# The owner's rule (PR #111, targets.json): a power outage counts as External downtime, never as maintenance.
EXTERNAL = json.loads((Path(__file__).resolve().parent.parent / "src" / "investigator" / "targets.json").read_text())["external"]


@pytest.fixture(scope="module")
def store():
    return default_store()


@pytest.fixture(scope="module")
def data():
    return generate_months()


def between(records, start, end, shift=None):
    lo, hi = start.strftime("%Y%m%d"), end.strftime("%Y%m%d")
    return [r for r in records if lo <= r.production_date <= hi and (shift is None or r.shift_number == shift)]


def plain_kpis(data, start, end, shift=None):
    """The dashboard tiles by hand: sums first, ratios last."""
    setups = between(data["dry_end_setups"], start, end, shift)
    shifts = between(data["shifts"], start, end, shift)
    stops = between(data["stops"], start, end, shift)
    gross = sum(s.total_produced_sqft for s in setups)
    feet = sum(s.lineal_ft for s in setups)
    scheduled = sum(sh.scheduled_minutes for sh in shifts)
    running = sum(s.elapsed_seconds - s.stop_time_sec for s in setups) / 60
    stop_minutes = sum(st.duration_sec for st in stops) / 60
    reasons, lines = defaultdict(float), defaultdict(float)
    for s in setups:
        for r in s.rejects:
            reasons[R.family_of(r.category)] += r.sqft
            lines[R.counted_in(r.category)] += r.sqft
    trim, shear, rejects = sum(s.trim_sqft for s in setups), sum(s.chop_sqft for s in setups), lines["dry_end"]
    boards = sum(lane.cutoff_waste_sqft + lane.stacker_waste_sqft for s in setups for lane in s.lanes)
    accounted = trim + shear + rejects + lines["shear"] + lines["excluded"] + boards
    bale = sum(sh.bale_sqft for sh in shifts)
    net = gross - trim - shear
    kinds = defaultdict(float)
    for st in stops:
        kinds[EXTERNAL["kind"] if st.reason in EXTERNAL["reasons"] else st.kind] += st.duration_sec / 60
    return {
        "volume_msf": gross / 1000, "lineal_ft": feet, "speed_run_fpm": feet / running, "speed_all_fpm": feet / scheduled,
        "downtime_pct": stop_minutes / scheduled * 100, "downtime_minutes": stop_minutes, "stops": len(stops),
        "minutes_per_stop": stop_minutes / len(stops), "trim_pct": trim / gross * 100, "shear_pct": shear / gross * 100,
        # dry-end waste is a percent of the yield after trim and shear (issue #101); the rest of the waste is of gross
        "dry_end_pct": rejects / net * 100, "bond_pct": reasons["BOND"] / net * 100, "warp_pct": reasons["WARP"] / net * 100,
        "misalignment_pct": reasons["MISALIGNMENT"] / net * 100, "moisture_pct": reasons["MOISTURE"] / net * 100,
        "other_pct": reasons["OTHER"] / net * 100, "bale_pct": bale / gross * 100,
        "unexplained_pct": (bale - accounted) / gross * 100,
        "maintenance_pm_pct": (kinds["Maintenance"] + kinds["Scheduled"]) / scheduled * 100, "operator_pct": kinds["Operator"] / scheduled * 100,
        "setups": len(setups), "paper_changes": len({s.wet_end_id for s in setups}),
        "lineal_per_setup": feet / len(setups), "lineal_per_paper_change": feet / len({s.wet_end_id for s in setups}),
        "bale_msf": bale / 1000,
        "msf_per_day": gross / 1000 / len({s.production_date for s in setups}),
    }


def as_dict(result):
    return {r["metric"]: r for r in result["rows"]}


# ---------------------------------------------------------------- windows

def test_window_semantics():
    assert parse_window({"period": "week", "anchor": "2026-09-16"})[2:] == (date(2026, 9, 14), date(2026, 9, 18))
    assert parse_window({"period": "week", "anchor": "2026-09-19"})[2:] == (date(2026, 9, 14), date(2026, 9, 18))   # Saturday -> its Mon-Fri week
    assert parse_window({"period": "month", "anchor": "2026-09-14"})[2:] == (date(2026, 9, 1), date(2026, 9, 30))
    assert parse_window({"period": "day", "anchor": "2026-09-14"})[2:] == (date(2026, 9, 14), date(2026, 9, 14))
    assert previous_window("week", date(2026, 9, 14), date(2026, 9, 18)) == (date(2026, 9, 7), date(2026, 9, 11))
    assert previous_window("month", date(2026, 9, 1), date(2026, 9, 30)) == (date(2026, 8, 1), date(2026, 8, 31))
    assert previous_window("day", date(2026, 9, 14), date(2026, 9, 14)) == (date(2026, 9, 11), date(2026, 9, 11))  # Monday -> Friday
    # 4-4-5 from Monday 3 August: P1 = 4 weeks, P2 = 4 weeks, P3 = 5 weeks (only its first three days are in the data)
    assert parse_window({"period": "fiscal", "anchor": "2026-08-14"})[2:] == (date(2026, 8, 3), date(2026, 8, 30))
    assert parse_window({"period": "fiscal", "anchor": "2026-09-14"})[2:] == (date(2026, 8, 31), date(2026, 9, 27))
    assert parse_window({"period": "fiscal", "anchor": "2026-09-29"})[2:] == (date(2026, 9, 28), date(2026, 11, 1))
    assert previous_window("fiscal", date(2026, 8, 31), date(2026, 9, 27)) == (date(2026, 8, 3), date(2026, 8, 30))
    assert previous_window("fiscal", date(2026, 8, 3), date(2026, 8, 30)) == (date(2026, 6, 29), date(2026, 8, 2))  # prior year P12, 5 weeks
    # A 4-4-5 year is twelve periods (52 weeks): the period before P1 is the prior year's P12 (issue #35; it read "P13")
    assert fiscal_bounds(date(2026, 7, 1))[2].startswith("4-4-5 P12 FY26 (5 weeks)")
    assert fiscal_bounds(date(2025, 8, 4))[:2] == (date(2025, 8, 4), date(2025, 8, 31))   # the prior year starts 52 weeks earlier
    assert fiscal_bounds(date(2025, 10, 1)) == (date(2025, 9, 29), date(2025, 11, 2), "4-4-5 P3 FY26 (5 weeks)")
    assert fiscal_bounds(date(2025, 8, 1))[2] == "4-4-5 P12 FY25 (5 weeks)"   # the year from 2024-08-05 ends on 2025-08-03
    assert fiscal_bounds(date(2027, 8, 2))[2] == "4-4-5 P1 FY28 (4 weeks)"   # the year from 2027-08-02 ends on 2028-07-30
    assert window_label("fiscal", date(2026, 8, 31), date(2026, 9, 27)) == "4-4-5 P2 FY27 (4 weeks) 2026-08-31 to 2026-09-27"
    for bad in ({"period": "day", "anchor": "2026-09-12"}, {"period": "quarter", "anchor": "2026-09-01"},
                {"period": "week", "anchor": "September"}, {"period": "week"}, "week"):
        with pytest.raises(ValueError):
            parse_window(bad)
    with pytest.raises(ValueError, match="outside the dataset range"):
        parse_window({"period": "month", "anchor": "2026-07-15"}, date(2026, 8, 3), date(2026, 9, 30))


# ---------------------------------------------------------------- KPIs

def test_month_kpis_match_plain_sums_and_pinned_goldens(store, data):
    result = store.get_period_kpis({"period": "month", "anchor": "2026-09-14"})
    assert result["coverage"] == "complete" and result["comparison"] == "complete"
    assert result["window"]["label"] == "September 2026 (2026-09-01 to 2026-09-30)"
    assert result["previous_window"]["label"] == "August 2026 (2026-08-01 to 2026-08-31)"
    assert result["dataset_version"] == store.content_hash and result["shift"] is None
    september = plain_kpis(data, date(2026, 9, 1), date(2026, 9, 30))
    august = plain_kpis(data, date(2026, 8, 1), date(2026, 8, 31))
    rows = as_dict(result)
    assert [r["metric"] for r in result["rows"]] == [key for key, *_ in KPI_CATALOG]
    for key, label, unit, better in KPI_CATALOG:
        row = rows[key]
        assert row["current"] == pytest.approx(september[key], rel=1e-3, abs=0.006)   # tiles are rounded to display precision
        assert row["previous"] == pytest.approx(august[key], rel=1e-3, abs=0.006)
        assert row["delta"] == pytest.approx(row["current"] - row["previous"], abs=1e-6)   # the tile reconciles on screen
        assert row["delta"] == pytest.approx(september[key] - august[key], abs=0.11)
        assert (row["label"], row["unit"], row["better"]) == (label, unit, better)
        if better == "neutral":
            assert row["change"] == "neutral"
        elif row["delta"] == 0:   # a tile that did not move reads "same" (issue #35)
            assert row["change"] == "same"
        else:
            improved = (row["delta"] < 0) == (better == "lower")
            assert row["change"] == ("better" if improved else "worse")
    # Pinned goldens of the default seed (ratios of sums, never averages of averages).
    # (Moisture's own reject lines moved warp from 0.3306 / 0.4698; issue #100 scheduled orders into setups: these were 156,429.0 / 152,043.4 MSF, 673 / 546 stops, 2,596 setups;
    # issue #35 before it: 160,260.2 / 150,593.0 MSF, 617 / 567 stops, 2,672 setups.)
    assert rows["volume_msf"]["current"] == pytest.approx(162481.0) and rows["volume_msf"]["previous"] == pytest.approx(157982.5)
    assert rows["lineal_ft"]["current"] == pytest.approx(18959016.3)
    assert rows["stops"]["current"] == 665 and rows["stops"]["previous"] == 533
    assert rows["trim_pct"]["current"] == pytest.approx(3.4945, abs=1e-4) and rows["trim_pct"]["previous"] == pytest.approx(3.1246, abs=1e-4)
    # warp and moisture over the yield after trim and shear (issue #101); of gross warp is 0.3257 and 0.4718, moisture 0.0585
    assert rows["warp_pct"]["current"] == pytest.approx(0.3394, abs=1e-4) and rows["warp_pct"]["previous"] == pytest.approx(0.4899, abs=1e-4)
    assert rows["moisture_pct"]["current"] == pytest.approx(0.0610, abs=1e-4)   # its own family again (owner, 2026-11-12)
    assert rows["downtime_pct"]["current"] == pytest.approx(4.8681, abs=1e-4)
    # 2.6160 before the owner's rule of PR #111: 09-16's 13-minute power outage is external, 13 / 31,680 scheduled minutes = 0.0410 points
    assert rows["maintenance_pm_pct"]["current"] == pytest.approx(2.5750, abs=1e-4)
    assert rows["setups"]["current"] == 2614 and rows["paper_changes"]["current"] == 799
    assert result["source_rows"]["current"]["setups"] == 2614 and result["source_rows"]["previous"]["setups"] == 2619
    # downtime_pct is a ratio of sums: it is NOT the mean of the 66 shift percentages
    shift_pcts = []
    for sh in between(data["shifts"], date(2026, 9, 1), date(2026, 9, 30)):
        minutes = sum(st.duration_sec for st in data["stops"] if (st.production_date, st.shift_number) == (sh.production_date, sh.shift_number)) / 60
        shift_pcts.append(minutes / 480 * 100)
    assert rows["downtime_pct"]["current"] == pytest.approx(sum(shift_pcts) / len(shift_pcts), abs=1e-4)  # equal here only because every shift is 480 min
    weighted = plain_kpis(data, date(2026, 9, 1), date(2026, 9, 30))["trim_pct"]
    per_day = [plain_kpis(data, d, d)["trim_pct"] for d in sorted({date.fromisoformat(x) for x in store.production_days if x.startswith("2026-09")})]
    assert weighted != pytest.approx(sum(per_day) / len(per_day), abs=1e-6)


def test_week_and_day_kpis_with_shift_filter(store, data):
    week = store.get_period_kpis({"period": "week", "anchor": "2026-09-16"}, shift=2)
    assert week["window"]["start"] == "2026-09-14" and week["previous_window"]["start"] == "2026-09-07"
    assert week["shift"] == 2 and week["coverage"] == "complete"
    expected = plain_kpis(data, date(2026, 9, 14), date(2026, 9, 18), shift=2)
    for key, row in as_dict(week).items():
        assert row["current"] == pytest.approx(expected[key], rel=1e-3, abs=0.006), key   # tiles are rounded to display precision
    assert expected["setups"] == sum(1 for s in data["dry_end_setups"] if "20260914" <= s.production_date <= "20260918" and s.shift_number == 2)
    day = store.get_period_kpis({"period": "day", "anchor": "2026-09-14"}, shift=3)
    expected = plain_kpis(data, date(2026, 9, 14), date(2026, 9, 14), shift=3)
    assert as_dict(day)["volume_msf"]["current"] == pytest.approx(expected["volume_msf"], rel=1e-4)
    assert day["previous_window"]["start"] == "2026-09-11"  # the Friday before the Monday
    no_compare = store.get_period_kpis({"period": "day", "anchor": "2026-09-14"}, compare=False)
    assert no_compare["previous_window"] is None and all(r["previous"] is None and r["delta"] is None for r in no_compare["rows"])
    with pytest.raises(ValueError):
        store.get_period_kpis({"period": "day", "anchor": "2026-09-14"}, shift=4)


def test_first_week_has_no_previous_window_and_withholds_deltas(store):
    # The data's first week: Wednesday 1 January 2025 to Friday 3 January, and nothing before it
    result = store.get_period_kpis({"period": "week", "anchor": "2025-01-02"})
    assert result["window"]["coverage"] == "partial" and result["window"]["production_days_observed"] == 3
    assert result["previous_window"]["coverage"] == "unavailable"
    assert result["coverage"] == "partial" and result["comparison"].startswith("withheld")
    assert all(r["previous"] is None and r["delta"] is None and r["change"] is None for r in result["rows"])
    assert all(r["current"] is not None for r in result["rows"])
    partial = store.get_period_kpis({"period": "week", "anchor": "2026-09-29"})
    assert partial["window"]["production_days_expected"] == 5 and partial["window"]["production_days_observed"] == 3
    assert partial["window"]["coverage"] == "partial" and all(r["delta"] is None for r in partial["rows"])
    for outside in ("2026-10-01", "2024-12-01"):   # after the last day, before the first
        with pytest.raises(ValueError, match="outside the dataset range 2025-01-01 to 2026-09-30"):
            store.get_period_kpis({"period": "month", "anchor": outside})
    with pytest.raises(ValueError, match="Saturday"):
        store.get_period_kpis({"period": "day", "anchor": "2026-09-12"})


def test_compare_periods_matches_month_kpis_both_ways(store, data):
    months = store.compare_periods({"period": "month", "anchor": "2026-09-01"}, {"period": "month", "anchor": "2026-08-01"})
    assert months["rows"] == store.get_period_kpis({"period": "month", "anchor": "2026-09-14"})["rows"]
    reverse = store.compare_periods({"period": "month", "anchor": "2026-08-20"}, {"period": "month", "anchor": "2026-09-20"})
    for a, b in zip(months["rows"], reverse["rows"]):
        assert (a["current"], a["previous"]) == (b["previous"], b["current"]) and a["delta"] == pytest.approx(-b["delta"], abs=1e-3)
    days = store.compare_periods({"period": "day", "anchor": "2026-09-14"}, {"period": "day", "anchor": "2026-08-03"}, shift=1)
    mon_sep, mon_aug = (plain_kpis(data, d, d, shift=1) for d in (date(2026, 9, 14), date(2026, 8, 3)))
    assert as_dict(days)["lineal_ft"]["delta"] == pytest.approx(mon_sep["lineal_ft"] - mon_aug["lineal_ft"], rel=1e-4)


# ---------------------------------------------------------------- Pareto, waste, stops, trend

def test_downtime_pareto_shares_cumulate_and_match_sums(store, data):
    start, end = date(2026, 9, 7), date(2026, 9, 11)
    result = store.get_downtime_pareto({"period": "week", "anchor": "2026-09-09"}, group_by="place", measure="minutes")
    stops = between(data["stops"], start, end)
    minutes, counts = defaultdict(float), defaultdict(int)
    for st in stops:
        minutes[st.place] += st.duration_sec / 60
        counts[st.place] += 1
    rows = result["rows"]
    assert [r["category"] for r in rows] == sorted(minutes, key=lambda p: (-minutes[p], p))
    assert {r["category"]: r["minutes"] for r in rows} == pytest.approx(dict(minutes), abs=0.01)
    assert {r["category"]: r["stops"] for r in rows} == dict(counts)
    total = sum(minutes.values())
    assert rows[0]["share_pct"] == pytest.approx(rows[0]["minutes"] / total * 100, abs=0.02)
    assert rows[-1]["cumulative_pct"] == pytest.approx(100, abs=0.02)
    assert all(a["cumulative_pct"] <= b["cumulative_pct"] + 1e-9 for a, b in zip(rows, rows[1:]))
    assert result["total_minutes"] == pytest.approx(total, abs=0.05) and result["total_stops"] == len(stops)
    previous = defaultdict(float)
    for st in between(data["stops"], start - timedelta(days=7), end - timedelta(days=7)):
        previous[st.place] += st.duration_sec / 60
    assert {r["category"]: r["previous_minutes"] for r in rows} == pytest.approx({p: previous[p] for p in minutes}, abs=0.01)
    splicer = next(r for r in rows if r["category"] == "Splicer 3")
    assert splicer["minutes"] > 3 * splicer["previous_minutes"]   # the week's missed-splice problem is visible in the data
    by_reason = {r["category"]: r for r in store.get_downtime_pareto({"period": "week", "anchor": "2026-09-09"}, group_by="reason")["rows"]}
    # The planned window is its own reason row: Thursday 10 September's 123-minute PM stop leads the week
    # (125 minutes the Thursday before), and "Other" holds only the unclassified stops.
    assert (by_reason["Planned maintenance"]["stops"], by_reason["Planned maintenance"]["minutes"]) == (1, pytest.approx(123.0, abs=0.01))
    assert by_reason["Planned maintenance"]["previous_minutes"] == pytest.approx(125.0, abs=0.01)
    assert (by_reason["Other"]["stops"], by_reason["Other"]["minutes"]) == (9, pytest.approx(12.37, abs=0.01))
    assert next(iter(by_reason)) == "Planned maintenance" and by_reason["Missed splice"]["cumulative_pct"] == pytest.approx(53.77, abs=0.01)
    assert all(st.reason == "Planned maintenance" for st in data["stops"] if st.kind == "Scheduled")
    assert all(st.kind == "Scheduled" for st in data["stops"] if st.reason == "Planned maintenance")
    by_count = store.get_downtime_pareto({"period": "week", "anchor": "2026-09-09"}, group_by="reason", measure="count")
    assert [r["stops"] for r in by_count["rows"]] == sorted((r["stops"] for r in by_count["rows"]), reverse=True)
    assert by_count["rows"][-1]["cumulative_pct"] == pytest.approx(100, abs=0.02)
    for bad in (dict(group_by="user_info"), dict(measure="hours"), dict(shift=0)):
        with pytest.raises(ValueError):
            store.get_downtime_pareto({"period": "week", "anchor": "2026-09-09"}, **bad)


def test_waste_breakdown_matches_sums_and_month_story(store, data):
    result = store.get_waste_breakdown({"period": "month", "anchor": "2026-09-01"})
    september, august = (plain_kpis(data, *span) for span in ((date(2026, 9, 1), date(2026, 9, 30)), (date(2026, 8, 1), date(2026, 8, 31))))
    rows = {r["category"]: r for r in result["rows"]}
    setups = between(data["dry_end_setups"], date(2026, 9, 1), date(2026, 9, 30))
    assert rows["trim"]["sqft"] == pytest.approx(sum(s.trim_sqft for s in setups), abs=0.1)
    assert rows["shear"]["sqft"] == pytest.approx(sum(s.chop_sqft for s in setups), abs=0.1)
    assert rows["dry_end"]["sqft"] == pytest.approx(rows["bond"]["sqft"] + rows["warp"]["sqft"] + rows["misalignment"]["sqft"] + rows["moisture"]["sqft"] + rows["other"]["sqft"], abs=0.2)
    assert rows["cutoff_waste"]["sqft"] == pytest.approx(sum(lane.cutoff_waste_sqft for s in setups for lane in s.lanes), abs=0.5)
    assert rows["changeover"]["sqft"] == pytest.approx(sum(s.changeover_sqft for s in setups), abs=0.5)
    assert rows["bale"]["sqft"] == pytest.approx(sum(sh.bale_sqft for sh in between(data["shifts"], date(2026, 9, 1), date(2026, 9, 30))), abs=0.1)
    lines = ("trim", "shear", "changeover", "cutoff_waste", "stacker_waste", "dry_end", "admin")
    assert rows["unexplained"]["sqft"] == pytest.approx(rows["bale"]["sqft"] - sum(rows[k]["sqft"] for k in lines), abs=0.5)
    for key, metric in (("trim", "trim_pct"), ("shear", "shear_pct"), ("bale", "bale_pct"), ("unexplained", "unexplained_pct")):
        assert rows[key]["pct_of_gross"] == pytest.approx(september[metric], rel=1e-3)
        assert rows[key]["previous_pct_of_gross"] == pytest.approx(august[metric], rel=1e-3)
        assert rows[key]["delta_pct_points"] == pytest.approx(september[metric] - august[metric], abs=1e-3)
    # dry-end families: of gross on the waste ladder, and of the yield after trim and shear beside it (issue #101)
    for key, metric in (("warp", "warp_pct"), ("bond", "bond_pct"), ("dry_end", "dry_end_pct")):
        assert rows[key]["pct_of_yield"] == pytest.approx(september[metric], rel=1e-3)
        assert rows[key]["previous_pct_of_yield"] == pytest.approx(august[metric], rel=1e-3)
        assert rows[key]["pct_of_gross"] == pytest.approx(rows[key]["sqft"] / result["gross_sqft"] * 100, rel=1e-3)
    assert rows["dry_end"]["band"] == "over target" and rows["trim"]["band"] == "flag" and rows["shear"]["band"] == "on target"   # trim 3.49% of gross, over the 3.25% flag
    assert result["gross_sqft"] == pytest.approx(september["volume_msf"] * 1000, rel=1e-6)
    assert 0.1 <= rows["unexplained"]["pct_of_gross"] <= 0.4
    assert rows["warp"]["previous_pct_of_gross"] > rows["warp"]["pct_of_gross"]   # August warp above September
    first = store.get_waste_breakdown({"period": "month", "anchor": "2025-01-15"})   # the data's first month: December 2024 is before it
    assert first["coverage"] == "partial" and all(r["previous_sqft"] is None and r["delta_pct_points"] is None for r in first["rows"])
    july = store.get_waste_breakdown({"period": "month", "anchor": "2026-08-03"})   # July is inside the year: a full comparison
    assert july["coverage"] == "complete" and all(r["previous_sqft"] is not None for r in july["rows"])


def test_stops_profile_per_day_and_weekday(store, data):
    result = store.get_stops_profile({"period": "month", "anchor": "2026-08-15"})
    days = sorted({sh.production_date for sh in between(data["shifts"], date(2026, 8, 1), date(2026, 8, 31))})
    assert [r["production_day"] for r in result["rows"]] == [f"{d[:4]}-{d[4:6]}-{d[6:]}" for d in days]
    per_day = defaultdict(lambda: [0, 0.0])
    for st in between(data["stops"], date(2026, 8, 1), date(2026, 8, 31)):
        per_day[st.production_date][0] += 1
        per_day[st.production_date][1] += st.duration_sec / 60
    for row in result["rows"]:
        count, minutes = per_day[row["production_day"].replace("-", "")]
        assert (row["stops"], row["minutes"]) == (count, pytest.approx(minutes, abs=0.01))
        assert row["minutes_per_stop"] == pytest.approx(minutes / count, abs=0.01)
        assert row["downtime_pct"] == pytest.approx(minutes / 1440 * 100, abs=1e-3)
        assert row["weekday"] == ("Mon", "Tue", "Wed", "Thu", "Fri")[date.fromisoformat(row["production_day"]).weekday()]
    profile = {r["weekday"]: r for r in result["weekday_profile"]}
    assert [r["weekday"] for r in result["weekday_profile"]] == ["Mon", "Tue", "Wed", "Thu", "Fri"]
    assert sum(r["days"] for r in profile.values()) == len(days) == 21
    mondays = [r for r in result["rows"] if r["weekday"] == "Mon"]
    assert profile["Mon"]["stops_per_day"] == pytest.approx(sum(r["stops"] for r in mondays) / len(mondays), abs=0.01)
    assert profile["Mon"]["minutes_per_day"] == pytest.approx(sum(r["minutes"] for r in mondays) / len(mondays), abs=0.01)
    assert profile["Mon"]["stops_per_day"] > min(profile[d]["stops_per_day"] for d in ("Tue", "Wed", "Fri"))
    shift_only = store.get_stops_profile({"period": "week", "anchor": "2026-09-14"}, shift=1)
    assert len(shift_only["rows"]) == 5 and all(r["downtime_pct"] == pytest.approx(r["minutes"] / 480 * 100, abs=1e-3) for r in shift_only["rows"])


def test_day_basis_flags_unequal_production_days(store):
    months = store.get_period_kpis({"period": "month", "anchor": "2026-09-14"})
    assert (months["production_days_current"], months["production_days_previous"], months["equal_production_days"]) == (22, 21, False)
    assert "Unequal production days: 22 vs 21" in months["day_basis_note"] and "MSF/day" in months["day_basis_note"]
    fiscal = store.get_period_kpis({"period": "fiscal", "anchor": "2026-09-14"})
    assert fiscal["window"]["label"].startswith("4-4-5 P2 FY27 (4 weeks)") and fiscal["previous_window"]["label"].startswith("4-4-5 P1 FY27 (4 weeks)")
    assert (fiscal["production_days_current"], fiscal["production_days_previous"], fiscal["equal_production_days"]) == (20, 20, True)
    assert fiscal["coverage"] == "complete" and fiscal["comparison"] == "complete"
    rows = {r["metric"]: r for r in fiscal["rows"]}
    assert rows["msf_per_day"]["current"] == pytest.approx(rows["volume_msf"]["current"] / 20, abs=0.06)
    p1 = store.get_period_kpis({"period": "fiscal", "anchor": "2026-08-14"})   # P1 against the prior year's 5-week P12, both in the year
    assert p1["previous_window"]["label"].startswith("4-4-5 P12 FY26 (5 weeks)") and p1["comparison"] == "complete"
    assert (p1["production_days_current"], p1["production_days_previous"], p1["equal_production_days"]) == (20, 25, False)
    first = store.get_period_kpis({"period": "fiscal", "anchor": "2025-01-15"})   # the data opens inside P6 FY25 (the year from 2024-08-05)
    assert first["window"]["coverage"] == "partial" and first["previous_window"]["coverage"] == "unavailable"
    assert first["equal_production_days"] is False and first["comparison"].startswith("withheld")   # 23 vs 0 observed
    single = store.get_period_kpis({"period": "week", "anchor": "2026-09-14"}, compare=False)
    assert single["production_days_previous"] is None and single["equal_production_days"] is None


def test_grade_totals_are_ratios_of_sums_within_each_grade(store, data):
    result = store.get_grade_totals({"period": "month", "anchor": "2026-09-14"})
    setups = between(data["dry_end_setups"], date(2026, 9, 1), date(2026, 9, 30))
    by_grade = defaultdict(list)
    for s in setups:
        by_grade[s.quality_id].append(s)
    assert [r["grade"] for r in result["rows"]] == sorted(by_grade, key=lambda g: (-sum(s.total_produced_sqft for s in by_grade[g]), g))
    total = sum(s.total_produced_sqft for s in setups)
    assert result["total_volume_msf"] == pytest.approx(total / 1000, abs=0.06)
    assert sum(r["share_of_volume_pct"] for r in result["rows"]) == pytest.approx(100, abs=0.01)
    for row in result["rows"]:
        mine = by_grade[row["grade"]]
        gross, feet = sum(s.total_produced_sqft for s in mine), sum(s.lineal_ft for s in mine)
        running = sum(s.elapsed_seconds - s.stop_time_sec for s in mine) / 60
        assert row["setups"] == len(mine) and row["wet_ends"] == len({s.wet_end_id for s in mine})
        assert row["volume_msf"] == pytest.approx(gross / 1000, abs=0.06) and row["lineal_ft"] == pytest.approx(feet, abs=0.06)
        assert row["speed_run_fpm"] == pytest.approx(feet / running, abs=0.06)
        assert row["speed_elapsed_fpm"] == pytest.approx(feet / (sum(s.elapsed_seconds for s in mine) / 60), abs=0.06)
        assert row["speed_elapsed_fpm"] <= row["speed_run_fpm"]
        assert row["speed_to_target_pct"] == pytest.approx(row["speed_run_fpm"] / row["target_fpm"] * 100, abs=0.06)
        assert row["trim_pct"] == pytest.approx(sum(s.trim_sqft for s in mine) / gross * 100, abs=1e-3)
        net = gross - sum(s.trim_sqft + s.chop_sqft for s in mine)   # the yield after trim and shear (issue #101)
        assert row["dry_end_pct"] == pytest.approx(sum(s.reject_sqft for s in mine) / net * 100, abs=1e-3)
        assert row["downtime_pct_of_elapsed"] == pytest.approx(sum(s.stop_time_sec for s in mine) / sum(s.elapsed_seconds for s in mine) * 100, abs=1e-3)
        assert row["lineal_per_setup"] == pytest.approx(feet / len(mine), abs=0.06)
        assert row["lineal_per_wet_end"] == pytest.approx(feet / row["wet_ends"], abs=0.06)
        previous = [s for s in between(data["dry_end_setups"], date(2026, 8, 1), date(2026, 8, 31)) if s.quality_id == row["grade"]]
        assert row["previous_volume_msf"] == pytest.approx(sum(s.total_produced_sqft for s in previous) / 1000, abs=0.06)
    first = store.get_grade_totals({"period": "week", "anchor": "2025-01-02"}, shift=3)   # the data's first week: nothing before it
    assert first["rows"] and all(r["previous_volume_msf"] is None and r["delta_volume_msf"] is None for r in first["rows"])  # unavailable, never zero


def test_overrun_sums_cuts_and_sheets_per_knife(store, data):
    result = store.get_overrun({"period": "week", "anchor": "2026-09-14"}, shift=2)
    setups = between(data["dry_end_setups"], date(2026, 9, 14), date(2026, 9, 18), 2)
    lines = defaultdict(list)
    for s in setups:
        for c in s.lanes:
            lines[c.cutoff_allocation].append(c)
    assert [r["knife"] for r in result["rows"]] == [f"knife {k}" for k in sorted(lines)] + ["all knives"]
    assert result["band_pct"] == 2.0 and result["window_pct"] == 10.0
    everything = [c for group in lines.values() for c in group]
    for row in result["rows"]:
        mine = everything if row["knife"] == "all knives" else lines[int(row["knife"].split()[1])]
        nominal, actual = sum(c.nominal_cuts for c in mine), sum(c.actual_cuts for c in mine)
        assert (row["lines"], row["nominal_cuts"], row["actual_cuts"], row["delta_cuts"]) == (len(mine), nominal, actual, actual - nominal)
        assert row["overrun_pct"] == pytest.approx((actual - nominal) / nominal * 100, abs=0.006)
        assert row["nominal_sheets"] == sum(c.nominal_cuts * c.number_of_outs for c in mine)
        assert row["over_sheets"] == sum((c.actual_cuts - c.nominal_cuts) * c.number_of_outs for c in mine if c.actual_cuts > c.nominal_cuts)
        assert row["under_sheets"] == sum((c.nominal_cuts - c.actual_cuts) * c.number_of_outs for c in mine if c.actual_cuts < c.nominal_cuts)
        over = sum(1 for c in mine if (c.actual_cuts - c.nominal_cuts) / c.nominal_cuts * 100 > 2)
        under = sum(1 for c in mine if (c.actual_cuts - c.nominal_cuts) / c.nominal_cuts * 100 < -2)
        assert row["lines_over_pct"] == pytest.approx(over / len(mine) * 100, abs=0.06)
        assert row["lines_under_pct"] == pytest.approx(under / len(mine) * 100, abs=0.06)
        assert row["lines_inside_band_pct"] == pytest.approx((len(mine) - over - under) / len(mine) * 100, abs=0.06)
        assert abs(row["overrun_pct"]) <= 10  # the generator never leaves the record window
    assert 0.78 <= result["rows"][-1]["lines_inside_band_pct"] / 100 <= 0.90  # the generator keeps ~85% of setups inside +-2%


def test_overrun_chart_is_a_range_with_the_band(store):
    analysis = store.day_analysis("2026-09-14")
    context = Context("2026-09-14", 2, scope="day")
    context.scope = "day"
    result = Agent(analysis, store=store).ask("Over/under-run by knife this week", context)
    assert result["status"] == "complete"
    [chart] = result["charts"]
    assert chart["type"] == "range" and chart["y"] == "overrun_pct" and chart["band_pct"] == 2.0
    assert chart["rows"][-1]["knife"] == "all knives"
    assert result["sections"][0].endswith("(query 1 · row 2)") and "across all knives" in result["sections"][0]   # the all-knives row (#75), after two knives (#100)
    assert any(s.startswith("- knife 1: **") and "inside the band" in s for s in result["sections"])
    grade = Agent(analysis, store=store).ask("Volume by grade this month", context)
    assert grade["status"] == "complete" and grade["charts"][0]["y2"] == "previous_volume_msf"
    assert re.match(r"^\*\*[0-9,.]+ MSF\*\* across [0-9]+ grades", grade["sections"][0]) and any("% of the volume" in s for s in grade["sections"][1:])


def test_speed_opportunity_best_fifth_is_a_ratio_of_sums(store, data):
    result = store.get_speed_opportunity({"period": "month", "anchor": "2026-09-14"})
    cells = defaultdict(list)
    short = 0
    for s in between(data["dry_end_setups"], date(2026, 9, 1), date(2026, 9, 30)):
        run = (s.elapsed_seconds - s.stop_time_sec) / 60
        if run < 2.0:
            short += 1
            continue
        cells[(s.quality_id, f"{s.web_width_in:g} in")].append((s.lineal_ft / run, s.lineal_ft, run, s.reject_sqft,
                                                               s.total_produced_sqft - s.trim_sqft - s.chop_sqft))   # dry-end over yield (#101)
    thin = {key for key, rows in cells.items() if len(rows) < 10}
    assert result["excluded_short_setups"] == short and len(result["rows"]) == len(cells) - len(thin)
    assert {(c["grade"], c["slice"]) for c in result["thin_cells"]} == thin and all(c["setups"] < 10 for c in result["thin_cells"])
    assert [r["opportunity_hours"] for r in result["rows"]] == sorted((r["opportunity_hours"] for r in result["rows"]), reverse=True)
    for row in result["rows"]:
        rows = sorted(cells[(row["grade"], row["slice"])], key=lambda r: -r[0])
        n = len(rows)
        k = n // 5 + (1 if n % 5 else 0)   # DuckDB ntile: the first buckets take the remainder
        feet, run = sum(r[1] for r in rows), sum(r[2] for r in rows)
        best = sum(r[1] for r in rows[:k]) / sum(r[2] for r in rows[:k])
        assert row["setups"] == n and row["typical_fpm"] == pytest.approx(feet / run, abs=0.06)
        assert row["best_fifth_fpm"] == pytest.approx(best, abs=0.06) and row["gap_fpm"] == pytest.approx(best - feet / run, abs=0.11)
        assert row["opportunity_hours"] == pytest.approx((run - feet / best) / 60, abs=0.006)
        assert row["best_fifth_dry_end_pct"] == pytest.approx(sum(r[3] for r in rows[:k]) / sum(r[4] for r in rows[:k]) * 100, abs=1e-3)
        assert row["rest_dry_end_pct"] == pytest.approx(sum(r[3] for r in rows[k:]) / sum(r[4] for r in rows[k:]) * 100, abs=1e-3)
        assert row["best_fifth_pct_of_target"] > row["typical_pct_of_target"] and row["status"] == "ok"
        assert row["best_fifth_fpm"] < max(r[0] for r in rows)   # a ratio of sums over the fifth, never the peak
    assert result["total_opportunity_hours"] == pytest.approx(sum(r["opportunity_hours"] for r in result["rows"]), abs=0.01 * len(result["rows"]))
    crew = store.get_speed_opportunity({"period": "week", "anchor": "2026-09-09"}, slice_by="crew", shift=2)
    assert {r["slice"] for r in crew["rows"]} <= {"Crew A", "Crew B", "Crew C"} and all(r["slice_by"] == "crew" for r in crew["rows"])
    with pytest.raises(ValueError, match="slice_by"):
        store.get_speed_opportunity({"period": "month", "anchor": "2026-09-14"}, slice_by="grade")
    assert "no temperatures" in result["temperature_note"] and "Peak speeds are never used" in result["method_note"]


def test_trend_is_weekly_ratio_of_sums_and_allow_listed(store, data):
    result = store.get_trend("trim_pct", weeks=8, anchor="2026-09-30")
    assert result["metric"] == "trim_pct" and result["unit"] == "% of gross" and result["weeks_requested"] == 8
    assert [r["week_start"] for r in result["rows"]] == ["2026-08-10", "2026-08-17", "2026-08-24", "2026-08-31", "2026-09-07", "2026-09-14", "2026-09-21", "2026-09-28"]
    for row in result["rows"]:
        start = date.fromisoformat(row["week_start"])
        assert row["value"] == pytest.approx(plain_kpis(data, start, start + timedelta(days=4))["trim_pct"], rel=1e-3)
    assert result["rows"][-1]["partial"] is True and result["rows"][-1]["production_days"] == 3
    assert result["coverage"] == "partial" and result["missing_weeks"] == []
    values = [r["value"] for r in result["rows"]]
    assert values[-1] - values[0] > 0.4   # the trim creep after the rebuild week is visible
    for metric in TREND_METRICS:
        series = store.get_trend(metric, weeks=3, anchor="2026-09-14")
        assert len(series["rows"]) == 3 and all(r["value"] is not None for r in series["rows"])
    nine = store.get_trend("stops", weeks=9, anchor="2026-09-14")   # back to the week of 20 July, inside the year
    assert nine["missing_weeks"] == [] and len(nine["rows"]) == 9
    assert nine["rows"][2]["value"] == sum(1 for st in data["stops"] if "20260803" <= st.production_date <= "20260807")
    early = store.get_trend("stops", weeks=9, anchor="2025-02-12")   # back before the data's first day
    assert early["missing_weeks"] == ["2024-12-16", "2024-12-23"] and len(early["rows"]) == 7 and early["rows"][0]["partial"] is True
    for bad in (dict(metric="profit"), dict(metric="trim_pct", weeks=0), dict(metric="trim_pct", weeks=27), dict(metric="trim_pct", weeks="8")):
        with pytest.raises(ValueError):
            store.get_trend(**bad)


# ---------------------------------------------------------------- routing

DAY = "2026-09-14"
ROUTES = [
    ("compare this month to last", "get_period_kpis", {"window": {"period": "month", "anchor": DAY}, "compare": True}),
    ("How did this month go versus the previous one?", "get_period_kpis", {"window": {"period": "month", "anchor": DAY}}),
    ("how did this week go versus the previous one", "get_period_kpis", {"window": {"period": "week", "anchor": DAY}}),
    ("how did this shift go versus the previous one", "get_period_kpis", {"window": {"period": "day", "anchor": DAY}}),
    ("how did September go versus August", "compare_periods", {"current_window": {"period": "month", "anchor": "2026-09-01"},
                                                                 "previous_window": {"period": "month", "anchor": "2026-08-01"}}),
    ("How did August go?", "get_period_kpis", {"window": {"period": "month", "anchor": "2026-08-01"}, "compare": True}),
    # a bare month name is the latest such month on or before the day: the year spans a year end (issue #35)
    ("How did December go?", "get_period_kpis", {"window": {"period": "month", "anchor": "2025-12-01"}, "compare": True}),
    ("how did October go versus September", "compare_periods", {"current_window": {"period": "month", "anchor": "2025-10-01"},
                                                                  "previous_window": {"period": "month", "anchor": "2026-09-01"}}),
    ("which downtime reason cost the most minutes", "get_downtime_pareto", {"window": {"period": "day", "anchor": DAY}, "group_by": "reason", "measure": "minutes"}),
    ("which downtime reason cost the most minutes this month", "get_downtime_pareto", {"window": {"period": "month", "anchor": DAY}, "group_by": "reason"}),
    ("where did we stop most often this week", "get_downtime_pareto", {"window": {"period": "week", "anchor": DAY}, "group_by": "place", "measure": "count"}),
    ("is it bond or warp", "get_waste_breakdown", {"window": {"period": "day", "anchor": DAY}}),
    ("is it bond or warp this month", "get_waste_breakdown", {"window": {"period": "month", "anchor": DAY}}),
    ("waste breakdown for the week", "get_waste_breakdown", {"window": {"period": "week", "anchor": DAY}}),
    ("stops per day this week", "get_stops_profile", {"window": {"period": "week", "anchor": DAY}}),
    ("stops per day this month", "get_stops_profile", {"window": {"period": "month", "anchor": DAY}}),
    ("trend of trim over eight weeks", "get_trend", {"metric": "trim_pct", "weeks": 8, "anchor": DAY}),
    ("show the downtime trend over 4 weeks", "get_trend", {"metric": "downtime_pct", "weeks": 4, "anchor": DAY}),
    ("trend of minutes per stop", "get_trend", {"metric": "minutes_per_stop", "weeks": 8}),
    ("weekly warp trend", "get_trend", {"metric": "warp_pct"}),
    ("volume by grade this month", "get_grade_totals", {"window": {"period": "month", "anchor": DAY}}),
    ("compare this period to the previous period", "get_period_kpis", {"window": {"period": "fiscal", "anchor": DAY}, "compare": True}),
    ("which downtime reason cost the most minutes this fiscal period", "get_downtime_pareto", {"window": {"period": "fiscal", "anchor": DAY}, "group_by": "reason"}),
    ("volume by grade this fiscal period", "get_grade_totals", {"window": {"period": "fiscal", "anchor": DAY}}),
    ("where is the speed opportunity this month", "get_speed_opportunity", {"window": {"period": "month", "anchor": DAY}, "slice_by": "width"}),
    ("which crews run faster on 275-BC this week", "get_speed_opportunity", {"window": {"period": "week", "anchor": DAY}, "slice_by": "crew"}),
    ("how much did we run this week", "get_grade_totals", {"window": {"period": "week", "anchor": DAY}}),   # no grade named: every grade's
    ("over/under-run by knife this week", "get_overrun", {"window": {"period": "week", "anchor": DAY}}),
    ("how much paper did we consume this month", "get_rollstock", {"window": {"period": "month", "anchor": DAY}}),
    ("rollstock consumed this week", "get_rollstock", {"window": {"period": "week", "anchor": DAY}}),
    ("paper consumption this fiscal period", "get_rollstock", {"window": {"period": "fiscal", "anchor": DAY}}),
    ("are we inside the cut range this month", "get_overrun", {"window": {"period": "month", "anchor": DAY}}),
]


@pytest.mark.parametrize("text, tool, arguments", ROUTES, ids=[r[0] for r in ROUTES])
def test_period_phrasing_routes_to_the_store_tools(text, tool, arguments):
    request = parse_request(text, Context(DAY, 2, scope="day"))
    [step] = request["plan"]
    assert step["tool"] == tool and request["intent"].startswith("period_")
    for key, value in arguments.items():
        assert step["arguments"][key] == value, key
    assert step["arguments"]["shift"] is None   # day scope, no shift named: all three shifts


def test_how_much_of_a_grade_is_that_grades_msf_never_every_grades():
    """Issue #166, row 50: "how much 275-BC did we run this week" was every grade's totals with 275-BC as one row; the grade named is a filter."""
    request = parse_request("how much 275-BC did we run this week", Context(DAY, 2, scope="day"))
    [step] = [s for s in request["plan"] if s["tool"] != "render_chart"]
    assert step["tool"] == "semantic_query" and step["arguments"]["measure"] == "msf" and step["arguments"]["filters"] == {"grade": "275-BC"}
    assert step["arguments"]["window"] == {"period": "week", "anchor": DAY}


def test_runs_after_a_value_is_that_values_paper_runs_and_after_a_dimension_the_verb():
    """Issue #166, the reviewer's check of 447adf6: "which crew runs fastest" ranks the crews (the verb), while "runs" after a value is that
    value's paper runs, the noun, as on main. A unit test, not a golden case: a split by paper run carries no receipts yet (datapages)."""
    for text, group_by, filters in (("which crew runs fastest", ["crew"], {}),
                                    ("which 275-BC runs had the most stops", ["wet_end"], {"grade": "275-BC"}),
                                    ("which C flute runs were slowest this week", ["wet_end"], {"flute": "C"}),
                                    ("which Crew B runs had the most stops this week", ["wet_end"], {"crew": "Crew B"})):
        request = parse_request(text, Context(DAY, 2, scope="day"))
        [step] = [s for s in request["plan"] if s["tool"] != "render_chart"]
        assert step["tool"] == "semantic_query" and step["arguments"]["group_by"] == group_by and step["arguments"]["filters"] == filters, text


SHIFT_NAME_REFUSAL = ("'{words}' names a shift the router does not read: it does not map a shift's name or turn to its number. The shifts "
                      "are numbered 1, 2 and 3 and start at 07:00, 15:00 and 23:00: name the shift by its number ('shift 1', 'shift 2' or "
                      "'shift 3') or set the shift control.")


@pytest.mark.parametrize("question, words", [("is night shift the problem", "night shift"), ("speed to target last shift", "last shift"),
                                             ("Show downtime by reason for the previous shift", "previous shift"),
                                             ("operators run faster on day shift", "day shift")])
def test_a_shift_named_by_its_turn_is_refused_saying_what_is_true(question, words):
    """Issue #166, the coordinator's review of c984d45, fix 3: the refusal of a shift named by its turn or its hours says what is true.
    The records date each shift by its start (the hours in the text are records.shift_window's), the router does not map the name to a
    number, and no one shift is suggested: with shift 2 selected the previous shift is shift 1, and which shift 'night shift' is, is
    the owner's to rule. The wording is pinned whole, under either scope."""
    starts = [R.shift_window("20260914", n)[0].strftime("%H:%M") for n in (1, 2, 3)]
    assert SHIFT_NAME_REFUSAL.count(f"start at {starts[0]}, {starts[1]} and {starts[2]}:") == 1
    for scope in ("shift", "day"):
        with pytest.raises(ValueError) as refused:
            parse_request(question, Context(DAY, 2, scope=scope))
        assert str(refused.value) == SHIFT_NAME_REFUSAL.format(words=words), (question, scope)
        assert "name none" not in str(refused.value) and "('shift 3')" not in str(refused.value)


SPAN_REFUSAL = ("'{words}' asks for a span up to now, which the router does not cut: the windows are the production day, the Mon-Fri week, "
                "the calendar month, the 4-4-5 period and the year to date. Ask '{plain}', or choose a day with the day control.")
EVENT_REFUSAL = "'{words}' starts a window at an event the records do not date: name the window ('{plain}') or set the day control."


def routed(question):
    """The question as the server reads it (question_scope, then parse_request) on shift 2 of the golden day: (request, context)."""
    from investigator.agent import route
    return route(question, Context(DAY, 2, scope="shift"), default_store().production_days)


@pytest.mark.parametrize("question, words, plain", [
    # a date or a time after "since": a span the router does not cut, offered over the window it names (fix 4), never an event
    ("downtime since the middle of the month", "since the middle of the month", "downtime this month"),
    ("stops since the fourteenth", "since the fourteenth", "stops this month"),
    ("speed since the second week of the month", "since the second week of the month", "speed this month"),
    ("speed since the middle of the week", "since the middle of the week", "speed this week"),
    ("downtime since the middle of last month", "since the middle of last month", "downtime last month"),
    ("downtime since the twenty-first of the month", "since the twenty-first of the month", "downtime this month"),
    ("speed since the middle of the period", "since the middle of the period", "speed this period"),
])
def test_a_date_after_since_is_a_span_the_router_does_not_cut(question, words, plain):
    """Issue #166, the coordinator's review of c984d45, fix 4: a date said after "since" was refused as an event the records do not
    date. A clause is read for its words: a grain, a weekday or a month's name, "mid" or "middle", or an ordinal said as a day is a
    date, refused as a span the router does not cut, with the question over the window the date sits in."""
    with pytest.raises(ValueError) as refused:
        routed(question)
    assert str(refused.value) == SPAN_REFUSAL.format(words=words, plain=plain)


@pytest.mark.parametrize("question, words, plain", [
    ("slitter scorer stops since the rebuild", "since the rebuild", "slitter scorer stops this month"),
    ("downtime since our last outage", "since our last outage", "downtime this month"),
    ("stops since the second knife change", "since the second knife change", "stops this month"),
    ("downtime since the rebuild this week", "since the rebuild", "downtime this week"),   # the window the question names is kept
])
def test_an_event_after_since_is_refused_as_one_keeping_the_window_named(question, words, plain):
    """Issue #166, row 131, and fix 4: a clause with no date in it is an event the records do not date ("second" before a noun that is
    no grain is no date); the question offered keeps a window the question names, else asks this month."""
    with pytest.raises(ValueError) as refused:
        routed(question)
    assert str(refused.value) == EVENT_REFUSAL.format(words=words, plain=plain)


def test_since_the_windows_own_start_is_that_window():
    """Fix 4: "since we started the week" starts at the week's own start, so it is the week, as main answers it; likewise the month."""
    from investigator.urls import canonical_url

    def address(question):
        return canonical_url(*routed(question))
    assert address("downtime since we started the week") == address("downtime this week") == f"/corr/1/day/{DAY}?measure=review&window=week"
    assert address("downtime since we began the month") == address("downtime this month") == f"/corr/1/day/{DAY}?measure=review&window=month"


def _address(question):
    from investigator.urls import canonical_url
    return canonical_url(*routed(question))


@pytest.mark.parametrize("question, plain", [
    ("downtime since we started the current month", "downtime this month"),
    ("downtime since we started the new week", "downtime this week"),
    ("downtime since we got started this week", "downtime this week"),
    ("downtime since we started up this week", "downtime this week"),
    ("downtime since they kicked off the current week", "downtime this week"),
    ("since we started the new month how much downtime", "downtime this month"),
    ("speed since we started the current month", "speed this month"),
])
def test_since_the_windows_own_start_with_more_words_is_that_window(question, plain):
    """The coordinator's review of 351f95c, fix 2: any words between "since we (got) started" and the grain ("the current month", "the
    new week"), or no object and the window named right after the clause ("since we got started this week"), are the window's own start:
    that window, as main answers it. At 351f95c the first were refused as a span and the others as an event."""
    assert _address(question) == _address(plain)


@pytest.mark.parametrize("question, words, plain", [
    ("downtime since we started the rebuild this week", "since we started the rebuild", "downtime this week"),   # an object that is no grain
    ("downtime since we started last week", "since we started", "downtime last week"),   # a window gone by: when we started is not dated
])
def test_since_we_started_something_else_stays_an_event(question, words, plain):
    """Fix 2's rule reads only the window's own start: an object that is no grain, or a window gone by after the clause, is still a start
    the records do not date."""
    with pytest.raises(ValueError) as refused:
        routed(question)
    assert str(refused.value) == EVENT_REFUSAL.format(words=words, plain=plain)


@pytest.mark.parametrize("question, shift", [
    ("downtime since the third shift came in", 3), ("speed since the second shift came on", 2), ("stops since the third shift", 3),
    ("downtime since the second shift started", 2), ("speed since our third shift came on", 3), ("downtime since the third shift this week", 3),
])
def test_a_shift_named_by_its_order_after_since_is_that_shift(question, shift):
    """The coordinator's review of 351f95c, fix 1: "since the third shift came in" names shift 3, which the router reads as it reads "the
    third shift" anywhere, as main answers it. At 351f95c it was refused as a span, offering the selected shift 2 or a broken 'speed on'."""
    assert f"/shift/{shift}?" in _address(question)


@pytest.mark.parametrize("question, grade, window", [
    ("how much time on 200-C this week", "200-C", " this week"), ("how much time on 275-BC", "275-BC", ""),
    ("how much time on 200-C last month", "200-C", " last month"), ("how much time did we spend on 200-C this week", "200-C", " this week"),
    ("how much time on grade 200-C yesterday", "200-C", " yesterday"), ("how much time on 200-C in september", "200-C", " in september"),
])
def test_how_much_time_on_a_grade_is_refused_saying_which_times_answer(question, grade, window):
    """The coordinator's review of 351f95c, fix 3: "how much time on 200-C" does not say which time. Main's refusal said downtime is not
    recorded by grade, while the router answers a grade's downtime and its running minutes; the true refusal offers both and the grade's
    MSF, the grade and the window kept, and each offer answers that measure of that grade."""
    with pytest.raises(ValueError) as refused:
        routed(question)
    offered = re.findall(r"'([^']+)'", str(refused.value).split(" Ask ", 1)[1])
    assert offered == [f"how much run time on {grade}{window}", f"how much downtime on {grade}{window}", f"how much {grade}{window}"]
    for asked, measure in zip(offered, ("running_minutes", "downtime_minutes", "msf")):
        request, _ = routed(asked)
        arguments = request["plan"][0]["arguments"]
        assert (request["intent"], arguments["measure"], arguments["filters"]) == ("semantic", measure, {"grade": grade}), asked


def test_shift_named_or_selected_scope_filters_the_period_tools():
    request = parse_request("how did shift 2 go compared with last week", Context(DAY, 1, scope="day"))
    [step] = request["plan"]
    assert step["tool"] == "get_period_kpis" and step["arguments"] == {"window": {"period": "week", "anchor": DAY}, "compare": True, "shift": 2}
    assert request["shifts"] == [2]
    selected = parse_request("compare this month to last", Context(DAY, 3, scope="shift"))
    assert selected["plan"][0]["arguments"]["shift"] == 3
    with pytest.raises(ValueError, match="Selected shift only"):
        parse_request("how did shift 2 go compared with last week", Context(DAY, 1, scope="shift"))


@pytest.mark.parametrize("text, message", [
    ("Compare last week", "Ambiguous window"), ("Compare with yesterday.", "day control"),
    ("trend over eight weeks", "Name the metric"), ("trend of trim over 40 weeks", "1 to 26"),
    ("Show shift 2 on 2026-09-13", "Select that production day")])
def test_period_refusals(text, message):
    with pytest.raises(ValueError, match=message):
        parse_request(text, Context(DAY, 2, scope="day"))


PERIOD_SCOPE_ROUTES = [
    # (period control, scope, question) -> the plan: (tool, window period, shift) per step
    ("week", "shift", "Why was this shift slow? Chart downtime by reason.", [("get_period_kpis", "week", 2), ("get_downtime_pareto", "week", 2), ("get_waste_breakdown", "week", 2)]),
    ("week", "day", "Why was this shift slow?", [("get_period_kpis", "week", None), ("get_downtime_pareto", "week", None), ("get_waste_breakdown", "week", None)]),
    ("month", "day", "Which equipment caused the most downtime?", [("get_downtime_pareto", "month", None)]),
    ("month", "day", "Show dry-end quality waste", [("get_waste_breakdown", "month", None)]),
    ("week", "day", "Show speed to target", [("get_period_kpis", "week", None), ("get_grade_totals", "week", None)]),
    ("week", "day", "Compare all shifts", [("get_period_kpis", "week", 1), ("get_period_kpis", "week", 2), ("get_period_kpis", "week", 3)]),
    ("month", "day", "Compare shift 1 with shift 3", [("get_period_kpis", "month", 1), ("get_period_kpis", "month", 3)]),
    ("fiscal", "day", "Is it bond or warp?", [("get_waste_breakdown", "fiscal", None)]),
    ("fiscal", "day", "Stops per day this period", [("get_stops_profile", "fiscal", None)]),
    ("month", "shift", "Which downtime reason cost the most minutes this week?", [("get_downtime_pareto", "week", 2)]),   # a named window wins over the control
    ("week", "day", "How did September go versus August?", [("compare_periods", None, None)]),
]


@pytest.mark.parametrize("period, scope, text, plan", PERIOD_SCOPE_ROUTES, ids=[f"{r[0]}/{r[2][:28]}" for r in PERIOD_SCOPE_ROUTES])
def test_a_selected_period_is_the_default_window(period, scope, text, plan):
    """Week, Month or 4-4-5 in the Period control: a question that names no window gets that
    window, a day-shaped question gets its period form, and the shift follows the scope."""
    request = parse_request(text, Context(DAY, 2, scope=scope, period=period))
    assert request["intent"].startswith("period_")
    got = [(step["tool"], (step["arguments"].get("window") or {}).get("period"), step["arguments"]["shift"]) for step in request["plan"]]
    assert got == plan
    for step in request["plan"]:
        if "window" in step["arguments"]:
            assert step["arguments"]["window"]["anchor"] == DAY


@pytest.mark.parametrize("text", ["Show setup matrix", "Show orders and quantities", "Show shift and downtime notes", "Show rankings"])
def test_per_shift_matrices_are_refused_under_a_period(text):
    with pytest.raises(ValueError, match="Switch Period to Day"):
        parse_request(text, Context(DAY, 2, scope="shift", period="week"))


def test_daily_tools_are_refused_by_the_agent_under_a_period(store):
    """Whatever the planner proposes, a daily tool under Week is refused with the window to use instead."""
    class DailyThenPeriod:
        def __init__(self): self.n = 0
        def next_step(self, context):
            self.n += 1
            if self.n == 1:
                assert "Selected period: the Mon-Fri production week containing 2026-09-14" in context["process"]
                return {"tool": "get_shift_kpis", "arguments": {"shift": 2}}
            if self.n == 2:
                return {"tool": "get_period_kpis", "arguments": {"window": {"period": "week", "anchor": DAY}, "compare": True, "shift": 2}}
            return {"final": [r["result_id"] for r in context["results"] if r["ok"]]}
    analysis = store.day_analysis(DAY)
    try:
        context = Context(DAY, 2, scope="shift", period="week")
        result = Agent(analysis, planner=DailyThenPeriod(), max_calls=5).ask("Why was this shift slow?", context)
        refused, used = result["trace"][0], result["trace"][1]
        assert not refused["ok"] and "Daily tools read one production day" in refused["error"]["message"] and '"period": "week"' in refused["error"]["message"]
        assert used["ok"] and result["status"] == "complete" and result["period_label"] == "Week 2026-09-14 to 2026-09-18 (Mon-Fri)"
        assert result["context"]["period"] == "week"
        # Under Day nothing changes: no period sentence, no label, no period key.
        day = Agent(analysis).ask("Why was this shift slow?", Context(DAY, 2, scope="shift"))
        assert "period_label" not in day and "period" not in day["context"]
    finally:
        analysis.close()


def test_day_questions_still_route_to_the_day_tools():
    for text in ("Which equipment caused the most downtime?", "Show dry-end quality waste", "Why was this shift slow?",
                 "Was it maintenance or operator downtime?", "Show setup matrix", "Rank downtime losses"):
        assert "plan" not in parse_request(text, Context(DAY, 2, scope="shift")), text


def test_rollstock_is_the_wet_end_records_by_grade_and_width(store, data):
    """All shifts: whole paper runs on the production day they started, feet and MSF (feet x width) per
    grade and width against the previous window. One shift: the setups that shift ran on each run."""
    result = store.get_rollstock({"period": "month", "anchor": "2026-09-14"})
    runs = [w for w in between(data["wet_ends"], date(2026, 9, 1), date(2026, 9, 30))]
    august = [w for w in between(data["wet_ends"], date(2026, 8, 1), date(2026, 8, 31))]
    assert result["paper_runs"] == len(runs) == result["source_rows"]["current"]["wet_ends"]
    assert result["total_lineal_ft"] == pytest.approx(sum(w.lineal_ft for w in runs), abs=0.06)
    assert result["total_msf"] == pytest.approx(sum(w.total_produced_sqft for w in runs) / 1000, abs=0.06)
    assert result["previous_total_lineal_ft"] == pytest.approx(sum(w.lineal_ft for w in august), abs=0.06)
    assert result["delta_msf"] == pytest.approx(result["total_msf"] - result["previous_total_msf"], abs=0.06)
    assert [r["lineal_ft"] for r in result["rows"]] == sorted((r["lineal_ft"] for r in result["rows"]), reverse=True)
    assert sum(r["paper_runs"] for r in result["rows"]) == len(runs)
    assert sum(r["share_of_feet_pct"] for r in result["rows"]) == pytest.approx(100, abs=0.05)
    for row in result["rows"]:
        mine = [w for w in runs if w.quality_id == row["grade"] and w.web_width_in == row["width_in"]]
        before = [w for w in august if w.quality_id == row["grade"] and w.web_width_in == row["width_in"]]
        assert row["label"] == f"{row['grade']} {row['width_in']:g} in" and row["paper_runs"] == len(mine)
        assert row["lineal_ft"] == pytest.approx(sum(w.lineal_ft for w in mine), abs=0.06)
        assert row["msf"] == pytest.approx(sum(w.total_produced_sqft for w in mine) / 1000, abs=0.06)
        assert row["msf"] == pytest.approx(row["lineal_ft"] * row["width_in"] / 12 / 1000, rel=1e-3)   # the footprint, no basis weight
        assert row["lineal_per_run"] == pytest.approx(row["lineal_ft"] / len(mine), abs=0.06)
        assert row["previous_lineal_ft"] == pytest.approx(sum(w.lineal_ft for w in before), abs=0.06)
        assert row["previous_paper_runs"] == len(before)
    # The data's first week has no previous window: previous and delta are null, never zero.
    first = store.get_rollstock({"period": "week", "anchor": "2025-01-02"})
    assert first["coverage"] == "partial" and first["previous_total_msf"] is None and first["delta_lineal_ft"] is None
    assert all(r["previous_msf"] is None and r["delta_msf"] is None for r in first["rows"])
    # One shift: the setups it ran, grouped by their run's grade and width; distinct wet ends are the run count.
    week = store.get_rollstock({"period": "week", "anchor": "2026-09-14"}, shift=2)
    setups = [s for s in between(data["dry_end_setups"], date(2026, 9, 14), date(2026, 9, 18)) if s.shift_number == 2]
    assert week["paper_runs"] == len({s.wet_end_id for s in setups})
    assert week["total_lineal_ft"] == pytest.approx(sum(s.lineal_ft for s in setups), abs=0.06)
    # the note says the answer is area, never that there is no basis weight: the board recipes give each paper grade one (issue #187)
    assert "shift 2" in week["attribution_note"] and "this answer is area" in week["msf_note"] and "no basis weight" not in week["msf_note"]
    with pytest.raises(ValueError, match="Shift must be"):
        store.get_rollstock({"period": "week", "anchor": "2026-09-14"}, shift=4)


def test_period_tool_schemas_are_declared():
    names = {s["name"] for s in TOOL_SCHEMAS}
    assert PERIOD_TOOLS <= names and PERIOD_TOOLS == {"get_period_kpis", "compare_periods", "get_downtime_pareto",
                                                     "get_waste_breakdown", "get_stops_profile", "get_trend",
                                                     "get_grade_totals", "get_overrun", "get_speed_opportunity", "get_rollstock",
                                                     "get_opportunities", "get_speed_variance", "get_downtime_review"}
    for schema in TOOL_SCHEMAS:
        if schema["name"] in PERIOD_TOOLS:
            assert schema["parameters"]["additionalProperties"] is False and "shift" in schema["parameters"]["properties"]
            assert schema["parameters"]["properties"]["shift"]["enum"] == [None, 1, 2, 3]


def test_offline_investigation_end_to_end(store):
    analysis = store.day_analysis(DAY)
    try:
        agent = Agent(analysis)
        result = agent.ask("how did September go versus August", Context(DAY, 2, scope="day"))
        assert result["status"] == "complete" and result["selected_shifts"] == []
        [trace, chart] = result["trace"]
        assert trace["tool"] == "compare_periods" and chart["tool"] == "render_chart" and chart["ok"]
        assert result["charts"][0]["type"] == "bar" and result["charts"][0]["y2"] == "previous" and result["charts"][0]["rows"] == trace["data"]["rows"]
        assert "September 2026" in result["charts"][0]["title"] and "all shifts" in result["charts"][0]["title"]
        assert re.match(r"^\*\*[0-9,.]+ MSF(/day)?\*\* · ", result["sections"][0])   # the headline is the volume (per production day when the days differ, #75)
        assert [t["title"] for t in result["tables"]] == ["compare_periods"]
        trend = agent.ask("trend of trim over eight weeks", Context(DAY, 2, scope="day"))
        assert trend["charts"][0]["type"] == "line" and trend["charts"][0]["unit"] == "% of gross"
        pareto = agent.ask("which downtime reason cost the most minutes this month", Context(DAY, 2, scope="shift"))
        assert pareto["trace"][0]["arguments"]["shift"] == 2 and pareto["charts"][0]["y"] == "minutes"
        assert pareto["selected_shifts"] == [2] and pareto["context"]["history"][-1]["intent"] == "period_pareto"
        waste = agent.ask("is it bond or warp", Context(DAY, 2, scope="shift"))
        assert waste["trace"][0]["data"]["window"] == {**waste["trace"][0]["data"]["window"], "period": "day", "anchor": DAY}
        stops = agent.ask("stops per day this week", Context(DAY, 2, scope="day"))
        assert len(stops["trace"][0]["data"]["rows"]) == 5 and any("Weekday profile" in s for s in stops["sections"])
    finally:
        analysis.close()
