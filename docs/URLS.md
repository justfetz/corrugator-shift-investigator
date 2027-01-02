# URL-addressable questions: the grammar

Every offline view of the workbench is one URL, the way a Datasette table view is (issue #20). The
**where** is the path, the **what** is the query, and a typed question is a shortcut that resolves to a
canonical URL. Paste the URL into another browser and you get the same answer; the back button, a
bookmark and a shared link all work, because the server keeps no session for this path. Live model
rounds stay on `POST /api/ask` with their session, since a model's choices are not reproducible from an
address.

The code is `src/investigator/urls.py` (`canonical_url` builds the address of a parsed request,
`resolve_url` is its inverse) and the routes in `server.py`. The names here are the public API: keep
them short and stable.

## The address

```
/corr/<machine>/<grain>/<YYYY-MM-DD>[/shift/<n>]?measure=<what>&...
```

| Part | Values | Meaning |
| --- | --- | --- |
| `corr/<machine>` | `1` today (`RecordStore.machine_id` is `CORR-1`; the slug drops the `CORR-` prefix) | which corrugator; any other slug is a 404 |
| `<grain>` | `day`, `week`, `month`, `period` | the **Period control**: `period` is the 4-4-5 accounting period (`accounting` in the UI, `fiscal` in the tools) |
| `<YYYY-MM-DD>` | a Monday–Friday production day of the record store | the **Day control**; a weekend or out-of-range date is refused with the calendar reason, like `/api/ask` |
| `/shift/<n>` | `1` (07–15), `2` (15–23), `3` (23–07); omitted | the **Shift control**: one shift, or all three (the production-day comparison) when omitted |

The path is exactly the controls, so a URL reproduces the page a visitor saw, including the Period
control they had set. A question's *own* window, when it names one ("this week" under Day, "August"),
goes in the query as `window=`.

### The question's own scope (issue #105)

A typed question that names a scope the controls do not set is answered in the scope it names, never refused
for disagreeing with them, and its address names that scope. `agent.question_scope` reads it before the router
parses the question (`agent.route`), on `/q`, on `POST /api/ask` and for the analyst alike:

- **One named shift** under Selected shift only ("first shift", "1st shift", "shift 1") becomes the selected
  shift: "Show shift 1" with shift 2 selected is `/corr/1/day/2026-09-14/shift/1?measure=overview`. A
  comparison (any of compare, versus, compared, against, than, relative to: "how did we do compared with first
  shift", "compare shift 1 with shift 3") or several named shifts keep the refusal that asks for the
  production-day scope. Under all shifts a named shift narrows with `shifts=` as before. Several shifts may be
  named in one phrase (issue #177): "shifts 2 and 3", "shift 1 & 3", "shift 3 vs 1", "shifts 1,3", "shift 1, 3"
  and "the first and third shift" name both, and a range names each shift in it ("shifts 1-2", "shift 1-3"). A
  count after a comma is not a shift: "on shift 2, 3 stops ran long" is shift 2. Under all shifts "Where is the
  money for shifts 1 and 3?" is `/corr/1/day/2026-09-14?measure=dollars&shifts=1,3`; under one selected shift
  it is refused as "shift 1 and shift 3" is.
- **A relative window** moves the path to it: `yesterday` is the production day before the selected one (Friday
  from a Monday), `last week`, `last month` and `last period` (also `previous`, `prior`) the week, calendar month
  and 4-4-5 period before the selected day's. The path takes that window's grain and its first production day,
  since the selected day is not in it: "How much donwtime on 1st shift last week?" with shift 2 and Day on Mon 14
  Sep is `/corr/1/week/2026-09-07/shift/1?measure=review` (downtime by reason over a window is the owner's review, issue #101). A window that contains the selected day keeps the
  `window=` form above.
- **A quantity with no shift named** (issue #113; the coordinator's reviews of PR 143, pending the owner) answers every shift
  together, whatever the shift control says: "How many setups yesterday?" with shift 2 selected is
  `/corr/1/day/2026-09-11?measure=quantity&metric=setups`, and a count, duration or unit another measure carries moves the
  same way ("What percent downtime this week?" is `/corr/1/day/2026-09-14?measure=review&window=week`). With no window named
  it is the selected day, downtime quantities included ("How many stops did we have?" is
  `/corr/1/day/2026-09-14?measure=quantity&metric=stops`); only the downtime review keeps the owner's previous production
  day. "This shift", or a shift named, keeps the shift.
- A relative window that is the **base of a comparison** ("our speed vs last week", "compared with last week",
  "over / since / from last week", "compare with yesterday") is not the window asked about: the KPI tiles or the
  speed variance carry the previous window, or the router's refusal stands. Neither is one in a question that
  names another window too ("this week", a month, a date), nor "the last week", the trailing week. A relative
  window with no production day in the records is refused with the calendar reason.
- Follow-ups share the production day (`after=`, below): on `/q`, a prior view of another day than the
  question's is left off the chain, as a changed control starts a new conversation. The browser keeps its
  conversation when an answer lands on another day, and the session of `POST /api/ask` stays on the controls: a
  same-day move is a follow-up, another day's answer is not one.

Measure words are read through small typos: a word one edit from exactly one measure word (insert, delete,
substitute, or swap two neighbours; same first letter) reads as it, so "donwtime", "dowtime", "wast" and "spead"
route. Everyday English one edit from a measure ("throughout", "qualify", "steps", "spend") is left alone
(`real_words.py`, generated from word frequencies by `evals/make_real_words.py`), and so are words near no
measure: a nonsense measure is still refused.

## The question

`measure=` names the plan the offline router would run. The day-shaped measures run the nine daily
tools under the `day` grain and take their period form under a ranged grain (`agent.period_plan`); the
store measures run one record-store tool over a window.

| `measure=` | Under `day` | Under `week`, `month`, `period` |
| --- | --- | --- |
| `overview` | KPIs, downtime by `by=`, wet-end speed, notes ("why was this shift slow"); under All with no shift named also `get_day_kpis`, the day the card leads with (#177); with `window=` the period form over that window ("why was this shift slow this week", "were we slow in August") | KPI tiles against the previous window, downtime Pareto by `by=`, waste breakdown |
| `summary` | `get_shift_overview` in one call, three charts; under All with no shift named also `get_day_kpis`, the day the card leads with (#177) | the same three store tools as `overview` |
| `downtime` | KPIs and downtime by `by=` (`kind=` narrows); under all shifts by reason, an alias of `review` (issue #101) | by reason, an alias of `review`; by `by=place` or `kind`, an alias of `pareto` |
| `fpm` | KPIs and wet-end speed against grade targets (under All with no shift named also `get_day_kpis`, the day the card leads with, #177); with `window=` the period form over that window ("average speed this week", "our speed vs last week"); with `by=grade` speed without stops against each grade target, charted in ft/min ("fpm by grade") | KPI tiles and speed by grade against target; `by=grade` the speed-by-grade table alone |
| `quality` | KPIs and dry-end rejects by reason; under All with no shift named also `get_day_kpis` (#177) | the waste breakdown alone: an alias of `waste` |
| `compare` | KPIs, downtime and speed per shift (`shifts=` or all three) | KPI tiles per shift: an alias of `kpis` with `shifts=` |
| `setups`, `orders`, `notes`, `rank` | the setup matrix, the order matrix, the notes, the rankings (`rank=` picks the metrics); the setup matrix under All with no shift named also `get_day_kpis` (#177) | refused: "Switch Period to Day", as the question is |
| `kpis` | `get_period_kpis` for the window with the previous window; `compare=` changes the base. The KPI summary, for "how did we do": a question that names a countable noun or a unit never lands here (issue #113) | the same |
| `quantity` | one count or unit (issue #113), named by `metric=`: `setups`, `paper_changes`, `order_changes` (setups an order change started, change code O), `lineal_ft`, `lineal_per_setup`, `lineal_per_paper_change`, `msf_per_day` (MSF per production day), `stops`, `downtime_minutes`, `minutes_per_stop` from `get_period_kpis` over the day; `maintenance_minutes`, `operator_minutes`, `maintenance_stops`, `operator_stops` from `get_downtime_review`; `sheets` from `get_overrun`; `bale_msf` (all baled waste in MSF) from `get_period_kpis`; `waste_sqft` and `waste_pct` (one waste line's area, or its percent of gross, of the yield after trim and shear for a dry-end line, whose findings are the dry-end families) from `get_waste_breakdown` with `waste=`; `downtime_per_day` (the downtime of each production day, the day with the most minutes first, then each weekday's minutes per day) from `get_stops_profile`. `reason=` or `place=` narrows `stops` or `downtime_minutes` to one stop reason or place (`get_downtime_pareto` by it, counted or in minutes), and `grade=` narrows `setups`, `paper_changes` or `lineal_ft` to one board grade (`get_grade_totals`). The answer opens with that quantity in its unit, then the previous window and the band (a grade's count says its previous window is unavailable: the totals by grade keep only the previous volume); with `window=` over that window ("how many setups this week", "how many minutes of steam / moisture this month") | the same over the window |
| `pareto` | `get_downtime_pareto` by `by=` in `unit=` minutes or count | the same |
| `waste`, `stops`, `grade`, `overrun`, `opportunity` | the waste breakdown, stops per production day, totals by grade, over/under-run by knife, the speed opportunity by `by=width|crew` | the same |
| `rollstock` | `get_rollstock`: paper consumed from the wet-end records as lineal feet and MSF per grade and web width, paper runs and feet per run, the previous window beside ("how much paper did we consume this month") | the same |
| `dollars` | `get_shift_dollars` per shift: where the money went, ranked by dollars; over more than one shift (all shifts, or `shifts=`) also `get_day_dollars` for those shifts, the total the card states (#31b) | the money levers: normalizes to `money` |
| `money` | `get_opportunities` over the window: the money ledger's levers ranked by dollars above standard, each with a yearly figure at its scope's period-to-date rate, controllable or schedule-driven; `lens=` reads them the owner's way | the same |
| `speedvar` | `get_speed_variance` over the window: the speed gap against each grade's trailing-year baseline split into stops, setups, running under baseline and grade mix, with planned maintenance and external stops as buckets of their own when the window holds them ("top 3 contributors to speed variation", "what drove speed", "speed loss breakdown"); `against=` changes the reference; `shifts=` lists one decomposition per shift, or with `against=shift` the shift explained and the one it is measured against | the same |
| `review` | `get_downtime_review` (issue #101): maintenance and operator downtime against their bands, every reason ranked by % of scheduled minutes with stops and minutes per stop, a power outage apart as external, planned maintenance (scheduled) last as scheduled time, and the flags with their supervisor slot and recurrence; the all-shifts downtime of a production day ("top downtime reasons yesterday", "show downtime by reason" under all shifts) | the same over the window |
| `trend` | `get_trend` of `metric=` over `weeks=` (default 8) production weeks ending with the day's week | the same |
| `semantic` | one query of [the semantic model](../src/investigator/semantic_model.json) (issue #117): `m=` names its measure, `by=` up to two of its dimensions (`by=grade,shift`), and each other dimension is a filter field taking one value (`kind=Maintenance`, `place=Double backer`, `reject_family=WARP`, `grade=26-C`, `lane=2`, `web_width=100`); `compare=prev` puts the previous window of the same grain beside every row (a slice it recorded nothing for is a zero; a previous window outside the records says so, and the change is stated only when both windows are complete; refused beside a time split, `by=day` for one, whose rows have none in common with the window before); over the Period control's window or `window=`, for one shift (the path's, or `shifts=3`) or all. The answer leads with the asked measure over the whole window as the bold figure, then one finding per row of the split, each citing its row; the table is the rows, each with the ids of the records it sums. `rank=most|least` (issue #144) orders the rows largest or smallest first and the card opens with the first row (`Shift 1 had the most setups this week: **204 setups**`), naming every row tied with it (`Crew B and Crew C tied for the most stops …`); a fewest-first ranking of a count or a sum lists every value the records hold, those with no records as zeros; a ranking of stop reasons or kinds never leads with planned maintenance or external downtime: the card names the rows it leaves out ("leaving out Planned maintenance and Power outage") and lists them after the ranking. `top=N` keeps the first N rows, and a ranked card's Read as line says `top N` (issue #185: a ranking of the stop reasons as a set with no number asked is `top=5`, the model's default). A ranking (`rank=`) of one dimension the model ranks by a default measure (its `rank_by`: the stop reasons by downtime minutes) may leave `m=` out, and the address does when the question named no measure, so the card can say "ranked by downtime minutes (the plant's default)": `/corr/1/week/2026-09-07?measure=semantic&by=reason&rank=most&top=5&kind=Maintenance` is "what were my top maintenance reasons last week" from 14 September; "top 5 maintenance downtime reasons last week" names the measure, `…&m=downtime_minutes&by=reason&rank=most&top=5&kind=Maintenance`; and `/corr/1/day/2026-09-14?measure=semantic&m=downtime_minutes&window=ytd&by=reason&rank=most&top=5&kind=Operator` is "my top operator downtime reasons YTD". `share=<value>` is the query's own `share` field: that value's row is read whatever the rows listed (a zero row when it has no records) and the card opens with its share of the total (`Stacker was 29.77% of the stops this week: **39 stops**`); `share=each` opens it with the largest share of every row (`Operator was the largest share of the stops this week, 70.23%: **92 stops**`) (`by=` one dimension, a count or a sum). `vs=<value>,<value>` names two values of the one `by=` dimension compared: the card names both (`Shift 1 had more dry-end rejects than Shift 2: …`), the two rows first, never the total of every value. Every semantic card leads with a `Read as:` line written from its own query (issue #172), so the address alone shows what the question showed, before any figure. The router asks it for a question the semantic model reads completely and the hand router refuses or answers as something else ([Asking questions](ASKING.md#questions-the-semantic-model-reads)) | the same |
| `report` | refused: a day is investigated with a question | the deterministic period report (heatmap, daily matrix, recurring downtime, notes) |

Modifiers, each refused when it does not apply to the measure:

| Field | Values | Default |
| --- | --- | --- |
| `window=` | `week`, `month`, `period` (that window containing the day), a month as `YYYY-MM` (anchored on its first day, inside the dataset or not: a month outside the data's window answers "unavailable" with the tool's reason, never zero), `ytd`, the year to date: 1 January of the day's year through the day (issue #185), or `ptd`, the 4-4-5 period to date: the first day of the day's 4-4-5 period through the day (issue #172); each with `measure=semantic` only (the reports and the period tools read no year or period to date; their year period is issue #106), and never with `compare=prev` | the Period control's window on the day |
| `by=` | `reason`, `place`, `kind` for downtime and the Pareto; `width`, `crew` for the opportunity; `grade` for `fpm` | `reason`; `width`; none |
| `kind=` | `maintenance`, `operator`, `scheduled` (`pm`, v1's code, is an alias) (day `overview`, `downtime`, `compare`; refused on the period form, which groups the Pareto with `by=kind`) | both |
| `unit=` | `minutes`, `count` (Pareto) | `minutes` |
| `metric=`, `weeks=` | `trend`: a `TREND_METRICS` name, `weeks` 1–26; `quantity`: a quantity name (the `quantity` row above) | required; `8` |
| `waste=` | `quantity` with `metric=waste_sqft` or `waste_pct`: one waste line, `trim`, `shear`, `bond`, `warp`, `misalignment`, `moisture`, `dry-end`, `bale` or `unexplained` | none |
| `grade=` | `quantity` with `metric=setups`, `paper_changes` or `lineal_ft`: one board grade, lower-cased (`32-c`, `275-bc`), read from `get_grade_totals` | none |
| `reason=`, `place=` | `quantity` with `metric=stops` or `metric=downtime_minutes`: one stop reason or place as a slug, the name lower-cased with every run of other characters a hyphen (`missed-splice`, `knife-slitter-jam`, `raw-material-roll`, `steam-moisture`, `splicer-3`, `slitter-scorer`); one of the two | none |
| `compare=` | `prev`, `none`, a month `YYYY-MM`, or a date `YYYY-MM-DD` of the same grain (then `compare_periods`); on other measures `prev` alone, as an alias (below) | `prev` |
| `against=` | `speedvar` only: `baseline` (each grade's trailing-year baseline at the usual grade mix, issue #101; `target`, its old name, redirects to it), `previous` (the previous window of the same grain), `shift` (needs `shifts=` with two shifts, the one explained first: `shifts=3,1`; refused under one shift, which cannot read another) | `baseline` |
| `shifts=` | distinct shifts, e.g. `2,1`: the shifts a question named under the all-shifts scope (the order is the question's); a store measure takes one, except `kpis`, and `pareto` and `waste` under a ranged grain, which run once per shift, and `speedvar`, which runs once per shift (or, with `against=shift`, takes exactly two) | all three for day plans, all shifts together for store tools |
| `rank=` | `rank`: `speed`, `downtime`, `quality`; `semantic` (issue #144): `most` (largest first) or `least` (smallest first), with `by=`, and the card names the first row | all three; for `semantic` the query's own order, unranked |
| `top=` | `semantic` only (issue #144): the first N rows of the split, 1 to 200, with `by=` ("top 3 stop reasons by downtime"); a ranking of stops counts the N it ranks, with planned maintenance and a power outage shown apart beside them (PR #186). `top=25`, the default limit, is written when the question said it, and the card says "top 25" | every row (25 listed) |
| `vs=` | `semantic` only: two values of the single `by=` dimension, compared ("scrap on shift 1 versus shift 2": `vs=1,2`; "setups on 32-C and 26-C": `vs=32-C,26-C`); without `rank=` or `share=` | none |
| `each=` | `semantic` only (issue #172): `shift`, the query's `each_shift` field: each shift's value beside the total of all shifts, read by a statement of its own split by shift (the card's "Each shift, beside the total" line; its Read as says "each shift beside the total"); refused with a shift named, a split or filter by shift, or `compare=prev`, and for a priced measure or a distinct count, whose shifts would not add up to the total (a sum's shift figures are rounded so they add up to the total shown), and for a measure recorded per roll, which carries no shift (paper consumed, peel and core, by weight or as a percent); `semantic.shift_breakout` is the one rule. The read-back planner sets it with the owner's no-window default | none |
| `default=` | `semantic` only (issue #172): `window`, the window is the owner's default for a question that names none (the previous Monday-to-Friday week), which the Read as line states: `/corr/1/week/2026-09-07?measure=semantic&m=downtime_minutes&by=reason&rank=most&top=5&kind=Operator&each=shift&default=window` is a question the read-back planner read with no window named, from 14 September. It changes no figure, only what the card says of its window | none |
| `share=` | `semantic` only (issue #144): one value of the single `by=` dimension (not a time dimension), for a count or a sum, the query's `share` field; the card opens with its share of the total ("what percent of stops were at the stacker"). `each`: every row's share, the card opening with the largest ("percent of stops by kind") | none |
| `lens=` | `supervisor` (the controllable losses ranked; side trim and planned maintenance schedule-driven, then a power outage external, after), `ownership` (the total cost of waste, side trim first, every waste line priced once, the dry-end kinds under one tag-scrap subtotal), for `money` (issue #101) | every lever ranked |
| `want=` | `chart`, `profit`: objectives the question stated that the tools may not meet, so the answer's status and disclaimer survive the redirect | none |
| `m=` | `semantic` only: a measure of the semantic model, by its name or one of its synonyms (`m=scrap` is `reject_sqft`); [every measure](../src/investigator/semantic_model.json) | required |
| `crew=`, `grade=`, `flute=`, `wet_end=`, `web_width=`, `place=`, `reason=`, `reject_family=`, `reject_reason=`, `lane=`, `order=`, `customer=` (and `kind=`) | `semantic` only: one value of that dimension, which the records must hold (any case, or a synonym in the plant's words: `place=DB` is `Double backer`, `reason=glue` is `Glue / starch`, `kind=pm` the planned maintenance kind); a dimension the measure's records do not carry is refused with the ones they do, and a value the records do not hold with the nearest values they do | none |
| `rates=` | the visitor's rates, `paper:<$/MSF>`, `hour:<$/hr>`, `margin:<$/MSF>`, `trim:<% target>`, comma-separated in that order, at most two decimals each, ASCII digits only ([the cost model](COST_MODEL.md#overrides)); every measure takes it, and the answer's provenance line names each rate as "yours". The page writes it (#31b): a rate changed in the rail's rates panel (**Change rates**) re-prices the page in the browser and is written into the address bar (replaced, not pushed), into every question asked after it and into the canned questions' links; a prior view (`after=`) never carries it. The period report has no dollars of its own but keeps it, since its card carries the money of its window | the server's rates (`INVESTIGATOR_RATES`, else the post's) |
| `corrupt=1` | the Advanced toggle that injects the bad trim record | off |
| `after=` | the earlier views of this conversation, each a canonical address without its own chain, at most 8; the agent keeps its `max_turns`. A period report in the chain is kept on the address but, as on the session path, enters no history | none |
| `format=` | `json`, `pdf` | the page |

One state has one spelling: the fields come in the order above and defaults are omitted. `resolve_url`
is tolerant of a hand-typed alias (below) and strict about everything else: an unknown field, a repeated
field, a modifier the measure does not read, or a shift outside the selected scope is a 400 with the reason.

## Aliases

An address that reads naturally but is not the canonical spelling still answers: the server **302**s it to
the canonical address (as `/q` does), keeping the representation (`.json`, `format=json`, `format=pdf`), so
the address bar ends on the one spelling (issue #70). The redirect runs no tool and is not a round. The
server redirects only to an address that resolves to itself and runs the same plan over the same shifts, so
nothing redirects twice or to a refusal: a ranged-grain `dollars` split over named shifts (one set of
levers per shift) has no resolvable canonical spelling yet (`measure=money&shifts=1,3` is refused, since
the money levers are not split by shift), so it answers at its own address as before. The rest of the query (`shifts=`, `window=`,
`by=`, `unit=`, `want=`, `corrupt=`, `after=`) carries over. `compare=prev` asks for the previous window of the
same grain, which these answers carry already or which their store form carries.

| You may type | It becomes |
| --- | --- |
| `measure=waste&by=grade` | `measure=grade` (volume, lineal, speed and waste by grade, the previous window's volume beside) |
| `measure=waste&by=setup` (Day) | `measure=setups` (the setup matrix) |
| `compare=prev` on `kpis`, `pareto`, `waste`, `grade`, `rollstock` | the same address without it: `prev` is the default, the previous window is beside |
| `measure=speedvar&compare=prev` | `measure=speedvar&against=previous` (the speed variance against the previous window of the same grain); `against=baseline` (or its old name `against=target`) spelled out is dropped as the default |
| `compare=prev` on `overview`, `summary`, `fpm` under a ranged grain, or `overview`, `fpm` with `window=` | the same address without it: the period form leads with the KPI tiles against the previous window |
| `measure=downtime`, `quality`, `compare` under a ranged grain (with or without `compare=prev`) | `measure=review` (by reason, issue #101; it carries the previous window, so `compare=prev` lands there too; `by=place` or `kind`, `measure=pareto`), `waste`, `kpis` |
| `measure=dollars` under a ranged grain | `measure=money` (the levers of the window; under Day, `dollars` is the shift's own ledger; not with several `shifts=`, as above) |
| `measure=downtime&compare=prev` under Day | `measure=pareto` (`by=` kept): downtime against the previous production day |
| `measure=quality&compare=prev` under Day | `measure=waste` |
| `measure=compare&compare=prev` under Day | `measure=kpis` (`shifts=` kept: the tiles per shift) |
| `measure=overview`, `summary` or `fpm` with `compare=prev` under Day | `measure=kpis`: the day's KPI tiles against the previous production day |
| `kind=pm` | `kind=scheduled`: the planned stop's kind, which v1 recorded as `PM` (owner, 2026-11-12) |
| a default spelled out (`by=reason`, `unit=minutes`, `weeks=8`) or the fields in another order | the canonical spelling |
| `measure=semantic` with a synonym or another case: `m=scrap&by=defect`, `kind=maint`, `place=db`, `web_width=100.0` | the model's own names and the records' own values: `m=reject_sqft&by=reject_reason`, `kind=Maintenance`, `place=Double+backer`, `web_width=100` (issue #117) |

Issue #20's examples: `/corr/1/day/2026-09-14/shift/2?measure=downtime&by=reason&compare=prev` →
`/corr/1/day/2026-09-14/shift/2?measure=pareto`; `/corr/1/period/2026-09-14/shift/3?measure=waste&by=grade` →
`/corr/1/period/2026-09-14/shift/3?measure=grade`; `…/month/2026-09-14?measure=rollstock&compare=prev` →
`…/month/2026-09-14?measure=rollstock` (the path takes a production day, not `2026-09`).

An alias that cannot be normalized is a 400 naming the field: `compare=prev` on a measure that carries no
previous window (`stops`, `overrun`, `opportunity`, `trend`, `fpm&by=grade`, `setups`, `orders`, `notes`,
`rank`, `report`); `compare=none` or a comparison base on anything but `kpis`; `kind=` with `downtime` or
`compare` and `compare=prev` under Day (the Pareto groups `by=kind` instead), or `by=`/`kind=` where the target
is `kpis`; `by=` on `waste` other than `grade` or `setup`; `by=setup` under a ranged grain (the setup matrix is
per production day). A refusal on the target names the alias too, as in "measure=pareto runs for one shift …
(measure=downtime&compare=prev becomes measure=pareto)". The page itself still loads at a refused address and
shows the refusal of its `.json`.

## Examples

| Question, in the controls | Address |
| --- | --- |
| "Why was this shift slow? Chart downtime by reason." — Day, shift 2 | `/corr/1/day/2026-09-14/shift/2?measure=overview` |
| "Which equipment caused the most downtime?" | `/corr/1/day/2026-09-14/shift/2?measure=downtime&by=place` |
| "Which downtime reason cost the most minutes this week?" — Day | `/corr/1/day/2026-09-14/shift/2?measure=pareto&window=week` |
| the same question — Week | `/corr/1/week/2026-09-14/shift/2?measure=pareto` |
| "How much donwtime on 1st shift last week?" — Day, shift 2 (the question's own shift and window, issue #105) | `/corr/1/week/2026-09-07/shift/1?measure=review` |
| "How much downtime did third shift have yesterday?" — Week, shift 1 | `/corr/1/day/2026-09-11/shift/3?measure=downtime` |
| "How did September go versus August?" — Day, all shifts | `/corr/1/day/2026-09-14?measure=kpis&window=2026-09&compare=2026-08` |
| "fpm by grade" — Day, shift 2 | `/corr/1/day/2026-09-14/shift/2?measure=fpm&by=grade` |
| "Average speed this week" — Day, shift 2 | `/corr/1/day/2026-09-14/shift/2?measure=fpm&window=week` |
| "Why was this shift slow this week?" — Day, shift 2 | `/corr/1/day/2026-09-14/shift/2?measure=overview&window=week` |
| "Trend of lineal per setup over six weeks" | `/corr/1/day/2026-09-14?measure=trend&metric=lineal_per_setup&weeks=6` |
| "Compare that with first shift", after "Why was second shift slow?" — all shifts | `/corr/1/day/2026-09-14?measure=compare&shifts=2,1&after=/corr/1/day/2026-09-14?measure=overview%26shifts=2` |
| "Where did the money go this shift?" — Day, shift 2, paper at $60 | `/corr/1/day/2026-09-14/shift/2?measure=dollars&rates=paper:60` |
| "Where is the money this month?" — Day, all shifts | `/corr/1/day/2026-09-14?measure=money&window=month` |
| "How many setups did we run last week?" — Day, shift 2 (issue #113; no shift named: all shifts) | `/corr/1/week/2026-09-07?measure=quantity&metric=setups` |
| "How many order changes this week?" — Day, shift 2 | `/corr/1/day/2026-09-14?measure=quantity&window=week&metric=order_changes` |
| "How many setups did this shift run yesterday?" — Day 2026-09-14, shift 2 | `/corr/1/day/2026-09-11/shift/2?measure=quantity&metric=setups` |
| "How many square feet of trim this week?" — Day, shift 2 | `/corr/1/day/2026-09-14?measure=quantity&window=week&metric=waste_sqft&waste=trim` |
| "How many minutes of maintenance downtime yesterday?" — Day 2026-09-14, shift 2 (no shift named: the owner's downtime default) | `/corr/1/day/2026-09-11?measure=quantity&metric=maintenance_minutes` |
| "How many missed splices this week?" — Day, shift 2 | `/corr/1/day/2026-09-14?measure=quantity&window=week&metric=stops&reason=missed-splice` |
| "What were the top 3 contributors to speed variations?" — Day, shift 2 | `/corr/1/day/2026-09-14/shift/2?measure=speedvar` |
| "What drove speed this week versus last week?" — Day, shift 2 | `/corr/1/day/2026-09-14/shift/2?measure=speedvar&window=week&against=previous` |
| "Why did speed differ on shift 3 versus shift 1 this week?" — Day, all shifts | `/corr/1/day/2026-09-14?measure=speedvar&window=week&against=shift&shifts=3,1` |
| "What were the downtime reasons yesterday?" — Day 2026-09-29, all shifts | `/corr/1/day/2026-09-28?measure=review` |
| "Where's my biggest opportunity this month?" — Day, all shifts | `/corr/1/day/2026-09-14?measure=money&window=month&lens=supervisor` |
| "What's trim costing us this month?" — Day, all shifts | `/corr/1/day/2026-09-14?measure=money&window=month&lens=ownership` |
| the Period report button — Month, shift 2 | `/corr/1/month/2026-09-14/shift/2?measure=report` |
| the scope's own KPI tiles (what the page primes on load) | `/corr/1/week/2026-09-14.json?measure=kpis` |
| unplanned maintenance minutes by board grade this week (no question asks it yet: the semantic model, issue #117) — Week, all shifts | `/corr/1/week/2026-09-14?measure=semantic&m=downtime_minutes&by=grade&kind=Maintenance` |
| "Which shift had the most setups this week?" (the semantic model's parser, issue #144) — Day, shift 2 | `/corr/1/day/2026-09-14?measure=semantic&m=setups&window=week&by=shift&rank=most` |
| "What percent of stops were at the stacker this week?" — Day, shift 2 | `/corr/1/day/2026-09-14?measure=semantic&m=stops&window=week&by=place&share=Stacker` |
| dry-end rejects by order on one shift — Day, shift 2 | `/corr/1/day/2026-09-14/shift/2?measure=semantic&m=reject_sqft&by=order` |

Every routing case in `evals/golden.json` records its address as `expect.url`; `python3 evals/run.py`
resolves each question through the server and fails the case when it lands elsewhere. A case may ask by its address
instead of a question (`url`, the `measure=semantic` cases): the address is resolved and answered in process as the
server answers it, then fetched over GET, where a hand-typed spelling must redirect to `expect.url`.

## The routes

| Request | Answer |
| --- | --- |
| `GET /` | **302** (`no-store`) to the landing: `/corr/<machine>/day/<last day>/shift/1`, the store's last production day (`/api/health`'s `last_day`, the latest Monday to Friday of the window; on the hosted demo the window ends the day before the last nightly deploy), shift 1, Window Day (issue #137). `INVESTIGATOR_LANDING=YYYY-MM-DD/shift/N` pins another day and shift; the test harness pins the golden default, `2026-09-14/shift/2`, beside `INVESTIGATOR_AS_OF` (`tests/conftest.py`). A pin in another form, or naming no calendar date (`2026-02-30`), stops the server at boot; a pinned day the store does not hold lands on the store's own default. `/api/config` carries the same landing as `landing` (`day`, `shift`, `url`). |
| `GET /q?day=&shift=&scope=&period=&corrupt=&q=&after=` | the `/api/ask` fields of an offline question (`period` is `day|week|month|accounting`); validated like `/api/ask`, the question parsed by the offline router, then **302** to the canonical URL. A refusal of the router is a 400 with the same text `/api/ask` would send. Every example chip is a link of this form. |
| `GET /corr/…?measure=…` | the app page; `app.js` reads the address, sets the controls and fetches the `.json`. The bare scope address (no `measure`) is the page with the controls set. An alias, in any representation below, is a **302** to the canonical address in the same representation (see Aliases). |
| `GET /corr/….json?measure=…`, `…&format=json`, or `Accept: application/json` | the JSON `/api/ask` returns for the same state, plus `url` (the page address, with the `after=` chain) and no `session_id`; the bare scope address is a 400 asking for `measure=`. `Server-Timing: app;dur=<ms>` is the server's own time. |
| `GET /corr/…?measure=…&format=pdf` | the PDF of that answer, rendered on request from the same state. No report cache, so any instance serves any PDF; `POST /api/report` remains for live answers, which have no address. |
| `GET /data…` | the data browser: the tables the answers read, a table's schema and rows, its CSV ([below](#the-data-browser)) |

While the hosted demo keeps its question log (issue #125, [the fields](DATA.md#the-question-log)), the page sends `/q` two
random ids as headers, `X-Question-Line` and `X-Question-Session`, which ride its redirect to the `.json` answer. They
change nothing in the answer or the address; the server only logs the question and its answer under them.

The URL path is offline only: no model, no key, no token (a GET changes nothing and carries nothing
secret). It has the other guards of `/api/ask`: the loopback `Host` rule or the public mode's proxy,
the per-process request window and the per-IP round limit when `DEMO_RATE_LIMIT_PER_MIN` is set (a
`.json` or `format=pdf` answer is a round, since it recomputes the answer; the page and the `/q`
redirect are not). Because a GET carries no token, a third-party page can make a visitor's browser
fetch `.json` addresses and spend that visitor's own rounds; it reaches no key, no model and no shared
cap. It
takes its own lock (`Workbench.read_lock`) and keeps its own three-day analysis cache, so a URL answer
never waits behind a live round that holds `Workbench.lock`. `POST /api/ask` answers in offline mode
also carry `url`, the question's own address without a conversation chain.

## The data browser

The tables every answer reads have addresses of their own (issue #142, `datapages.py`), Datasette-style. The URL is the state: a filter is a query parameter, so a link is the page.

| Request | Answer |
| --- | --- |
| `GET /data` | the page (`data.html`, `data.js`): every table the tools read with what it is, its rows in the window and its first and last day |
| `GET /data.json` (or `/data` with `Accept: application/json`) | the same as JSON: `tables` (name, label, meaning, rows, first_day, last_day, columns, url, contract), `window`, `dataset_hash` |
| `GET /data/<table>?<filters>` | the page of one table: its schema (each column's type, unit and meaning from [the record contract](RECORD_CONTRACT.md), with a link to its row there), then its rows below it, 50 at a time, newest first, and the query that ran |
| `GET /data/<table>.json?<filters>` (or `Accept: application/json`, or `format=json`) | the same as JSON: `columns`, `filters` (as applied), `filterable`, `rows`, `count`, `page`, `pages`, `url` (the canonical address), `newer`, `older`, `csv`, `sql` (the queries that ran for the rows, joined by `;` and a line break), `parameters` (their bound values, one list per query), `count_sql` and `count_parameters`, `elapsed_ms` |
| `GET /data/<table>.csv?<filters>` | the filtered rows as CSV, newest first, at most 10,000; `X-Rows-Truncated` says whether more matched |

The tables are the record contract's (`setups`, `setup_orders`, `stops`, `rejects`, `wet_ends`, `rolls`, `shifts`, `customers`, `reject_reasons`) and the derived `shift_kpis` ([metrics](METRICS.md#the-shift_kpis-table)). The filters:

| Parameter | Meaning |
| --- | --- |
| `day=YYYY-MM-DD` | one production day (a dated table) |
| `from=`, `to=` | a span of production days, either end optional; not with `day` |
| `weekday=Mon` … `Fri` | the production days of one weekday |
| `shift=1`, `2` or `3`, or a list `shift=1,3` | one shift, or any of a list (a table with a shift column): the shifts a day's money was summed over, the two shifts a speed gap is between. `shift=1&shift=3` and `shift=3,1` are the same list, written back as `shift=1,3`; a shift twice in one list (`shift=1,1`) is a 400, while a repeated parameter with the same value (`shift=1&shift=1`) counts it once, as any repeated filter does |
| `crew=Crew B` | the crew on the row's shift: a column of `shifts` and `shift_kpis`, read from the shift record by the tables that have a shift but no crew of their own |
| `<column>=<value>` | equality on any text, whole-number, number or yes/no column of the table; text compares without case. `order=` is `order_number=` and `grade=` is `quality_id=`, which the lanes, the stops and the reject lines take too, as the board grade of their setup; the reject lines take `order_number=` and `customer_id=` as their lane's; on `stops`, `kind=pm` is `kind=Scheduled` (the contract's rule) |
| the same column, `crew` or `shift` again | any of the values: `?reason=Missed%20splice&reason=Stacker` (at most 20) |
| `page=N` | the page of 50, from 1 to 200; past the 10,000th row, a narrower filter is the way further |

**More rows than a page reaches.** A filter may select more than 10,000 rows: a month of dry-end reject lines is about 15,000, the trailing year of setups a grade baseline comes from about 33,000. The filter still holds the figure a receipt links it for (`count` and the test count every row), but the pages stop at page 200 and the CSV at the newest 10,000 rows, and the page says so under its count; a narrower filter (a day, a shift, a reason) reaches the rest.

An unknown parameter, a repeated `day`, `from`, `to`, `weekday` or `page`, a value of the wrong type or longer than 120 characters is a 400 that names it; an unknown table is a 404. The server answers with the canonical spelling (`url`: the filters in the order above, the column filters in the table's column order, a repeated filter's values sorted), and the page puts it in the address bar; a day picked on a span page replaces the span. Examples: `/data/stops?day=2026-09-14&shift=2&reason=Missed%20splice`, `/data/setup_orders?order_number=SO-2609140077`, `/data/shift_kpis?from=2026-09-07&to=2026-09-11&shift=2&corrupt=false`.

**Bounded and read-only.** Every query is one fixed `SELECT` over an allowlisted table and its allowlisted columns, every value bound as a parameter, with a `LIMIT` and the record store's own lock, two-second cap and row cap, the bounds every tool runs under (`RecordStore._fetch`). There is no typed SQL, in public mode or on the workbench, no system table and no file path. The routes are GET-only (a POST is refused like any other path), carry no `Access-Control-Allow-Origin`, write nothing and log nothing to the question log; the loopback Host rule and the public mode's origin rules are unchanged. The data reads have windows of their own (600 a minute for the container, 120 for one client address, 30 CSV downloads a minute), so browsing rows never spends a visitor's question rounds. No read sorts a wide row: newest first is the reverse of the order the store wrote the rows in, which is production order (a test holds it), so a page is the rowids of its rows (one integer column) and then the rows of that rowid range, and its count, a few milliseconds each on the prebuilt store at any depth; a CSV reads its rowids once and then its rows 1,000 at a time by rowid range, letting the tools' lock go between reads of a few milliseconds.

**Receipts link here.** Each step of an answer's trace carries `source`: the table it read, the filter it read it with (its window or production day and its shift), `url`, `rows`, one address per row of each cited list (`row`, `detail`, `weekday`, `flag`), and `also`, the other rows it read: a comparison's previous window, the trailing year of setups a grade baseline comes from (speed variance, the levers, wet-end performance), the notes' shift record, a semantic ratio's denominator. A speed gap reads both sides of its comparison in its own `url`: both shifts, or both windows as one span (the previous window ends where this one starts). A semantic answer's `source` is its measure's records (a ratio's numerator), and a ratio adds `denominator` (`url`, and one per row), the records it is read against. Each section that cites a step also has its own receipt in the answer's `receipts` (one per section, `null` for a section that cites none): `{url, table, of}`, the rows behind that section's bold figure. Usually that is `rows[part][M]`, else the step's own `url`. A finding about the previous window (its own line, or a bullet of the group under the label "The previous window": one that cites the whole result of the step the lines above the label cite) opens that window's rows; a flag's recurrence count ("over the band on its own on **N** of M shifts since …") opens the reason's stops over the trailing year it counts; a shift summary finding opens the table its figure is read from (the largest reason's stops, the largest family's reject lines, the setups whose runs are counted); a quantity answer's stop-kind minutes or stops open that kind's stops, and its order changes the setups with `change_code=O`. A finding's "(query N · row M)" gets a "rows ↗" link to its receipt, and each step of the query box links to its rows and to its `also` rows, with how many there are (`count`: "Rows: stops · 12 rows ↗", issue #95).

**A figure that is not a sentence opens its rows too** (issue #95, folding in #21). A KPI tile opens the records its figure counts or sums, not the shift rows it was summed from: the Setups tile of 14 Sep shift 2 opens `/data/setups?day=2026-09-14&shift=2` (33 rows), the week's Stops tile `/data/stops?from=2026-09-14&to=2026-09-18`, a stop kind's percent that kind's stops (`kind=Operator`). The shift's seven tiles read `source.tiles`, a period KPI row its `rows.row` entry, so the headline that cites a tile opens the same rows. Every chart and table drawn from a step's rows carries `receipts`, one address per row in the step's order: a downtime bar opens its reason's stops, a speed bar its run's setups, a speed-variance bucket its bucket's rows, a grade's bar or table row `quality_id=` over the window. A row the grammar cannot filter opens the step's rows, or nothing for a semantic split. A row compared with an earlier window also carries that window's address (`source.previous_rows`, and `previous_receipts` on its chart and table): the previous bar and a table row's previous columns ("previous ↗") open the previous window's own records (the setups card's previous bar for 14 Sep shift 2 opens `/data/setups?day=2026-09-11&shift=2`), never the current window's. A count that fails (the store's time cap) is `null`; the answer and its links are unchanged. [The agent contract](AGENT_CONTRACT.md#what-each-tool-read) lists what each tool declares.

## What the browser does

The page opens at the landing address `/` redirects to (above), and holds no day of its own: a page whose address the controls cannot read opens on `/api/config`'s `landing`. Under Week, Month or 4-4-5 the day field is disabled and its label names the window; ‹ › push the scope address of the previous or next window, named by its first production day (`/corr/1/month/2026-09-01`), while under Day they step one production day (issue #137).

`app.js` sends an offline question as `GET /q…` with `Accept: application/json`, follows the redirect,
renders the answer, remembers it under its `url`, and pushes that URL with `history.pushState`; a
control change pushes the bare scope address; the Period report is `measure=report` of the scope. On
`popstate`, the controls follow the address and a view this page has shown is re-rendered from memory
without a request; any other address is fetched as `.json`. Opening a canonical URL in a fresh browser
does the same on load. Follow-up context is the `after=` chain the page builds from its earlier views
(at most `max_turns − 1`), so offline needs no `session_id`; the Download PDF button of an addressed
answer is a link to `…&format=pdf`. Live mode keeps the session and the POST. On a reload of the tab the
thread above the addressed card comes back the same way (issue #86): each card is kept in `sessionStorage` as
its own address (an analyst's card as the offline address it was asked from) and fetched again as JSON;
only same-origin `/corr/…` and `/q?…` paths are replayed. Each replay counts against the request limits like any
URL answer, so a reload fetches only the newest few cards (a quarter of the per-visitor limit, at most 8) and
the older ones load when opened.

## Room left in the grammar

`rates=` (#31) carries the assumptions an answer was priced with; an unknown rate key, a repeated one or a value outside 0 < v (at most 100,000, or 100 for the trim target) is a 400 with the reason. `/q` takes `rates=` too and keeps it on the redirect.
