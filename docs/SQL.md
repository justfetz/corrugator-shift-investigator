# How a question becomes SQL, and how the SQL is tested

This page follows one question from the words someone types to the SQL that runs and the rows that come back, then shows how that SQL is tested. It is written for a reader who knows SQL but not this codebase.

Every code block, plan, bound value and result row below is produced when the docs are built, by the code the app runs: the offline router, the semantic model's validator and compiler, and the record store, over the synthetic records from {{store.first}} to {{store.last}}. The test blocks are read from the test files themselves. The page's source types none of them, and the build fails when a block cannot be rendered or no longer matches what the code does (`src/investigator/sqlpage.py` renders and checks them).

Some words first. The **semantic model** ([its page](../src/investigator/semantic_model.json)) is one file that names what the plant measures (a **measure**, such as downtime minutes), how it can be sliced (a **dimension**, such as the stop reason) and which table and columns hold each (its `physical` block). A **production day** is one date of the records' `production_date`: the plant runs Monday to Friday, so a week's production days are its weekdays. A **plan** is a request in the model's terms: one measure, what it is split by, its filters, its window, its order and its limit. An **entity** is a kind of record, held in one table: a stop of the downtime log, a run setup, a reject line. A **card** is one answer as the app shows it, and a **step** is one tool call the answer made; the query box under each card shows every step's SQL. A **golden case** is a question with a written expectation that every test run checks (the [golden set](../evals/README.md)); most are asked on one default page, the **golden page**, and the records they read end on a fixed day, so their numbers never move. A **verified example** is one of the owner's own questions with its plan, checked against SQL written by hand ([below](#verified-examples-a-hand-written-sql-oracle)). A row's **receipt** is the count and the ids of the records it summed, with a link to those records ([below](#the-rows-that-come-back-and-their-receipt)).

## The worked question

The question {{question}}, asked on the golden page: the page's controls set to the production day {{page.day}}, shift {{page.shift}}, and the Window control on {{window.day}}. The Window control picks the span the page's own cards read: {{window.day}} reads the selected production day, {{window.week}} its Monday-to-Friday week, {{window.month}} its calendar month, and {{window.fiscal}} {{term.fiscal}}. Its answer has an address, as every answer does ([the URL grammar](URLS.md)): {{address}}.

1. [The question and its reading](#the-question-and-its-reading): the plan the words are read into.
1. [Who makes the reading](#who-makes-the-reading): the offline routers today, a model that writes plans after [#172](https://github.com/justfetz/corrugator-shift-investigator/issues/172).
1. [Validation](#validation-what-is-refused-and-why): every name checked against the model and every value against the records.
1. [The model entries the compiler reads](#the-model-entries-the-compiler-reads): where each piece of the SQL comes from.
1. [The compiled statements](#the-compiled-statements-and-their-bound-values): the SQL and its bound values.
1. [The rows that come back](#the-rows-that-come-back-and-their-receipt): the values and the records behind each.

### The question and its reading

The router reads the words into this plan:

{{plan}}

`measure` is what is summed (downtime minutes), `group_by` the split (one row per stop reason), `filters` the rows kept, `window` the production week of the selected day (its `period` names the kind of window and its `anchor` a day inside it: the window is the one that holds the anchor, here the selected day), `order` `value` (largest first) and `limit` the rows listed. `shift` null is every shift and `compare` null puts no earlier window beside it.

The question's own words move it off the page's controls ([the scope comes first](ASKING.md#the-scope-comes-first)): "this week" is the Monday-to-Friday week of the selected day, and a quantity asked with no shift named is read over all shifts, so the plan's `shift` is null although the page shows shift {{page.shift}}.

The store counts each stop under one of the kinds {{kinds}}. "Maintenance" is the kind `Maintenance`, unplanned maintenance: planned maintenance is logged as its own kind, {{kind.planned}}, and {{kind.external}}, so neither is a row of this answer; `Operator` is the crew's own stops (a missed splice, an order change). {{kind.rule}} A plant reader who counts planned maintenance as maintenance asks for both kinds, and the model has a measure for that (`maintenance_pm_minutes`, maintenance and planned maintenance minutes, on [its page](../src/investigator/semantic_model.json)).

The answer leads with its reading, before any figure, so a reader can see what was asked of the data before trusting a number:

{{read_as}}

{{read_as.limit}}

The plan is the verified example {{example.id}} (the owner's {{example.question}}) read in this week: the build fails if the router reads the question any other way.

### Who makes the reading

Today every question typed in the question box is read offline, by deterministic code and never a model. `agent.parse_request` runs its readers in turn:

- **The hand router** (`agent._parse_request`) reads it first, with rules written for the plant's common questions, and answers them through the fixed tools [below](#the-other-source-of-sql-the-fixed-tools).
- **The semantic parser** (`semantic_parse.py`) then reads it into the model's own words: each measure's and dimension's name, label and synonyms, the values the records hold, and closed tables of ranking words ({{words.rank}}) and split words ({{words.split}}), the parser's own lists (`RANK` and `GROUP` in `semantic_parse.py`); a dimension's word said in the plural beside a ranking word, "reasons" here, is the split too. When it uses every word of the question, and the hand router refused it or answered a different question, the parser's plan replaces the hand router's answer. Here the hand router alone {{hand.reading}} so the parser's plan replaces it.

A model takes part only when a visitor asks for one: **the analyst** ("Ask the analyst" under a card) is a model that chooses fixed tools and their arguments from their schemas, writes a narrative over their rows, and never writes SQL. After [#172](https://github.com/justfetz/corrugator-shift-investigator/issues/172) a model also reads the questions neither offline reader can: it writes the same plan, as JSON, and never SQL or a figure. Code validates that plan exactly as below (one retry with the refusal's reason, then a refusal), and the compiler and the store compute every number. The plan is also the address, so a reload replays the answer with no model call.

### Validation: what is refused, and why

`semantic.validate` checks a plan before anything is compiled. It turns each synonym into the model's own name ("maint" is the stop kind Maintenance), checks each filter value against the values the records hold, and refuses with the nearest valid choices: an unknown measure, dimension or value; a split the measure's records cannot reach; a time dimension as a filter (the window sets the time); a comparison or a share the measure cannot take; a limit outside the allowed range. A plan that is refused never reaches SQL.

The worked plan split by {{refused.split}} instead of the reason:

{{refused.plan}}

is refused with:

{{refused.message}}

A stop belongs to one run setup, and a setup carries several order lanes, so a stop's minutes cannot be given to one customer: the model's joins run many-to-one only, from a stop to its setup and its shift, never to an order lane.

### The model entries the compiler reads

The compiler writes SQL only from the model file. The measure:

{{model.measure}}

`agg` is how its records are aggregated, and `lever` says who controls the figure, which the answers keep apart: {{model.levers}}. A measure's `lever` is its default; a value can carry its own, which a row or a filter of that value takes ({{model.value_levers}}), and that is how a card sets planned maintenance and a power outage apart from the reasons production controls.

The dimensions the plan names, the split and the filter:

{{model.dimensions}}

And the `physical` block of the measure's entity, {{model.entity}}: the one place that names the store's table, {{model.table}}, and its columns. Every other entry names logical columns as `{placeholders}`.

{{model.physical}}

Each piece of the plan becomes a piece of SQL. The compiler aliases the entity's table `b` and writes each `{placeholder}` as that table's column:

{{pieces}}

The SQL is DuckDB's (the store is an in-memory DuckDB database). Some of its forms may be new to a reader of other dialects: `GROUP BY ALL` groups by every selected column that is not an aggregate; `list(DISTINCT … ORDER BY …)` collects the distinct ids, sorted, and the slice after it keeps the first of them, both ends included (a list's first item is at position one); and `/` divides the `seconds` column, stored as floating point, so the minutes are binary floating point and keep their fractions (hence the long decimals below). The build checks that each of these forms, like each piece in the table above, is in the statements below. The physical names, the expressions and the functions an expression may use are checked when the model loads, so a name that no table holds never reaches a statement.

### The compiled statements and their bound values

`semantic.compile_query` returns these statements for the validated plan, exactly as below, in order: {{compiled.count_words}}. The first lists the rows, each with its share of the split's total and, in its column `groups`, the number of rows the split has; the second is the total over every row, not only those listed.

{{compiled}}

{{compiled.limit}}

#### The statements read beside the ranking

A ranking of stop reasons by downtime minutes reads more measures beside each row, by the owner's rule for ranking stop reasons, {{beside.rule}} The measures are {{beside.measures}}. The plan carries no field for them: the reason dimension's `rank_by` in the model names them, so a question and its address read the same, and `semantic.run` adds them to any ranking of that split by that measure.

`semantic.run` reads each with a statement of its own over the same records, filtered and split the same way: the compiler's rows statement for the worked plan with these fields changed, and nothing else.

{{beside.plan}}

The order is the reason's own, not the value's, and the limit is the most rows one request lists, {{beside.limit}}: {{beside.cap}} `run` matches each row of a beside statement to the ranked row of the same reason (its column {{beside.key}}) and puts its `value` beside it, as the row's {{beside.columns}}. {{beside.found}}

{{beside.statements}}

Each is the compiler's rows statement for its own plan, so it carries more columns than `run` reads from it: {{beside.carried}}. `run` reads only {{beside.key}} and `value`.

#### The same rows written by hand

Beside the compiler's statements, the same rows written by hand: the oracle {{oracle.name}}, from `tests/test_examples.py`, a query over the store's own `stops` table that never calls the compiler, written from the example's definition, {{example.definition}}. `q` runs one query on the store and returns its rows, and `a` and `b` are the window's first and last days. The test compares the oracle with the example on each page it runs ([how](#verified-examples-a-hand-written-sql-oracle)), and the build compares them on the worked week:

{{oracle}}

{{oracle.rows}}

The example's side is its answer through the compiler (`examples.run_example`): its value is the rows statement above, and its stops and minutes per stop come from more semantic queries over the same split, one per measure it reads beside. The pairs can differ in the last digits: the compiler divides each stop's seconds before summing, the oracle divides the sum, and the test's tolerance covers that. The build also holds the oracle to the worked answer's own rows, with the same tolerances, field by field: {{oracle.answer_fields}}. Those are the rows statement's value and share and the beside statements' values, the columns of [the rows](#the-rows-that-come-back-and-their-receipt) below.

#### Why every value is bound, and what the answer ran

Each value the plan carries, the window's dates, the filter's value and the limit, is a bound parameter (`?`), never pasted into the SQL text:

- A value typed in a question or a URL cannot change what the statement does; the statement's text depends only on the plan's shape.
- The names in the text, the table, the columns and the expressions, come only from the model file, which a visitor cannot touch.
- The same text runs for any week or any stop kind, so a check of the text holds for every value bound into it (a filter on another dimension adds its own `AND … = ?`, a different text).

`semantic.run` executes the statements on the store under its lock, its time cap and its row cap and, when every row of a sum is listed, refuses the answer if those rows do not add up to the total statement's value. The answer's query box shows the SQL it ran, which the build checks is {{trace.statements}}, joined:

{{trace.sql}}

with one list of bound values per statement:

{{trace.parameters}}

### The rows that come back, and their receipt

{{rows}}

{{rows.beside}}

Each row carries its **receipt**: `source_count`, the number of records the row summed, and `source_ids`, the ids of those records (the first {{receipt.cap}}, sorted; the table above prints the first few). The receipt link opens the records themselves in the data browser, `/data`, with the filter the row read, for example {{receipt.first}} for {{rows.first}}, or {{receipt.url}} for the total. The data browser runs its own fixed, parameterized query, and shows it.

The answer's first finding, as the card prints it:

{{card}}

`(query N · row M)` names the step and the row each bold figure came from: {{card.ref}} On the card it opens that step's SQL. The answer ran these steps: {{card.tools}} (the chart is drawn from the first step's rows).

## The other source of SQL: the fixed tools

Most answers do not go through the compiler. The hand router answers the plant's common questions with **fixed tools**: Python methods whose SQL is written by hand, in `src/investigator/record_store.py` for a window (a week, a month or an accounting period: the period tools) and in `src/investigator/analysis.py` for one production day and shift (the daily tools). Each tool's name and arguments are a schema ([the agent contract](AGENT_CONTRACT.md)); the router, or the analyst's model when asked, chooses a tool and its arguments, and never writes SQL. Every value is bound; a name that varies, such as the column a Pareto groups by, is chosen from a short list in the code.

How to tell which path answered: the query box names each step's tool. `semantic_query` is the compiler; any other name is a fixed tool. The address says it too: `measure=semantic` is the compiler, any other `measure=` a fixed tool's answer.

The golden case {{fixed.case_id}} asks {{fixed.question}} on the same page, and its address is {{fixed.address}}. The router calls {{fixed.tool}}:

{{fixed.call}}

which runs this statement, written by hand in `record_store.py`; its {{fixed.group_by}} column is the one name the arguments choose, from `reason`, `place` or `kind`:

{{fixed.sql}}

It runs once for each week the answer sets side by side:

{{fixed.parameters}}

and the tool orders the rows, computes each share in Python, rounds the minutes as it lists them (hence their shorter figures) and puts the week before's minutes beside each row. It reads every stop kind (its statement has no kind filter), so its rows are the whole week's stops, not the maintenance minutes above:

{{fixed.rows}}

The tool's rows keep every reason in minutes order, {{fixed.first}} among them. The fixed tools came first and answer most questions with the owner's own shapes, the bands and the money among them, and the card sets planned maintenance apart from the reason it leads with (its dollars are the minutes priced at the named machine rate, [the cost model](COST_MODEL.md)):

{{fixed.card}}

 The compiler answers the splits and rankings no tool makes, from the model file instead of new code ([#117](https://github.com/justfetz/corrugator-shift-investigator/issues/117)).

## Where to see an answer's SQL in the app

- **Under every answer**, the query line (`queries · ms · Show SQL`) opens the query box: each step's tool and arguments, its exact SQL with `?` placeholders, the bound values after it, a Copy SQL button, the full result ("What came back") and a link to the rows the step read in `/data`. A compiler step shows its statements joined, with one list of bound values per statement, as above.
- **Beside every bold figure**, `(query N · row M)` opens that query in the box.
- **On an analyst's card**, the queries the analyst's plan ran show in the same box; its narrative has no SQL of its own, and every number in it is filled from a row of those queries.
- **In `/data`**, every table page shows "The query this page ran", with its bound values.
- **On `/evals`**, every case's tool trail has "SQL and bound values" for each step.
- **As JSON**, an address with `.json` (or `format=json`) returns the answer with each step's `trace`: its SQL and its parameters.

What shows no SQL, and what it shows instead:

- **A refused question** runs no query. The card shows the refusal and the questions that would answer.
- **A chart** has no SQL of its own. Its step says it draws the rows of an earlier query, and links to it.
- **The dollars** are priced after the SQL, in Python at the named rates (`cost_model.py`), and re-priced in the browser at a visitor's own rates (`web/money.js`). The query box shows the quantities' SQL, not the pricing; the card's money line names the rates.
- **The headline and findings** are written by application code (`shapes.py`) from the rows; the text itself has no query, and each figure in it cites its row.
- **The PDF and the Markdown report** carry the answer's text, not its SQL.
- **The SQL shown cannot be run as pasted**: its values are listed after it, not in it, so a reader binds them (or reads them in place of each `?`). The page never runs SQL a visitor edits.

## How the SQL is tested

The SQL is tested in layers, each reading the records a different way, so a mistake in one is caught by another.

### Value goldens: the numbers computed a second way

`evals/make_value_goldens.py` computes every expected number in plain Python over the records the generator returns (`synth.generate_window()`), with its own calendar arithmetic. It never imports DuckDB or the tools, so the SQL is checked against a computation that shares none of its code. It writes `evals/golden_values.json`, which is generated and never typed, and `python3 evals/run.py` runs each case through the real tool or compiler and compares.

The case {{value.id}} asks the worked week's maintenance minutes split by board grade, a split no fixed tool makes:

{{value.arguments}}

Its expected values. `$` is the result as a whole: its value, its records and `groups`, the number of rows the split has. A count is exact; a figure the compiler leaves unrounded carries a tolerance for floating-point noise only, set by `approx` in the script, which also rounds the expected value:

{{value.approx}}

{{value.expect}}

written by {{value.function_name}}:

{{value.function}}

`plain` holds the generator's records by family (`dry_end_setups` are the run setups, `stops` the downtime log) with the owner's rule applied: {{value.plain}} `quality_id` is the board grade, `duration_sec` a stop's seconds, and `approx` and `exact` write an expected value with and without its tolerance. The grade of each stop's setup is looked up from the setups of the window and the day before it.

Its total, {{value.total}}, is the worked answer's total, {{answer.total}}: the same week's maintenance minutes, by another split, by code that shares nothing with the compiler. The build checks that they agree.

### Verified examples: a hand-written SQL oracle

The verified examples (`src/investigator/examples.json`) are the owner's questions to the plant's leadership, each with its definition and its exact plan. `tests/test_examples.py` holds an **oracle** for each example that answers (a refusal example has none): a SQL query written by hand from the definition, over the store's own tables, that never calls the compiler. The test {{oracle.test}} runs the example through `semantic.run` and the oracle side by side, and asserts the same rows in the same order, {{oracle.tolerance}} (the `abs=` of each `pytest.approx` in the test, read from it when the page is built). An oracle is the function in the test file named after its example's id, with each hyphen an underscore. It returns, for each row, the row's key, its value and the other fields to compare.

The worked question is the example {{example.id}}:

{{example.plan}}

Its oracle, {{oracle.name}}, is shown [beside the compiled statements](#the-compiled-statements-and-their-bound-values). Besides the plan's own measure, the example reads {{oracle.beside}} beside each row (the owner's rule for ranking stop reasons), each as a semantic query of its own over the same split, and the oracle computes them too: its `stops` is matched to the example's stops, its `minutes_per_stop` to the example's minutes per stop, and the build matches both to the worked answer's own on the worked week (the columns of [the rows](#the-rows-that-come-back-and-their-receipt) that hold each row's {{beside.columns}}).

The example names its window by name (the semantic model's `relative_windows`, each a `{period, anchor}` window of the page's day), not as the plan's object. The test runs it in the example's own window and each alternate, the windows the owner's rule for a question that names none (`no_window` in the model's `defaults`) puts beside it ({{oracle.windows}}), on each of the pages {{oracle.anchors}}, so a definition that holds in one window and not another fails. {{oracle.stand_in}}

The build runs the same oracle on the worked week and compares it with the example's answer the way the test does, so the page fails to build when they disagree (the table beside the compiled statements).

### Routing and refusal goldens

`evals/golden.json` holds questions with what must happen: a **routing** case names the address the question must resolve to and the tools that must run, with their arguments; a **refusal** case names the message a question or an address must be refused with. `python3 evals/run.py` asks each one through the router, then again over HTTP: a typed question goes to `GET /q`, the address the question box submits to, which must redirect to the case's address, and the answer served there is scored the same way.

The fixed tool's question above is this routing case:

{{fixed.case}}

and an address the validator refuses, with every stop reason the records hold in its message, is this refusal case:

{{refusal.case}}

### The reading score

Each verified example carries the owner's own words and a set of rewordings. The reading score (`reading_score` in `src/investigator/examples.py`) asks each of them of the offline router, on the golden page, and counts a pass when the plan it reads is the example's. `python3 evals/run.py` prints it and `/evals` shows it, but it is reported, never a gate: it measures how much of the plant's language the offline readers understand, the baseline the planner of [#172](https://github.com/justfetz/corrugator-shift-investigator/issues/172) is meant to raise. A miss is a question the router reads as another plan or refuses, not a wrong number, so it never fails a build. The worked example's wordings today:

{{score.rows}}

A wording asked in a window the model does not read yet is marked as asked in a stand-in window, whatever the router made of it, and is never counted as a pass: its example's plan can only be read there, so the reading cannot be scored.

### What each layer cannot catch

| Layer | Catches | Cannot catch |
| --- | --- | --- |
| Value goldens | a tool or compiler figure that differs from plain Python over the generator's records, including a store that loaded the records wrong | a definition both sides share and both get wrong; a fault in the generator itself, which both read; a question that routes to the wrong plan |
| Verified examples | compiled SQL that differs from SQL written by hand from the definition | a fault in the store's tables, which both read; the plans no example holds |
| Routing and refusal goldens | a question that reads into the wrong plan, tool or address, or is refused with the wrong reason | a wrong number from the right plan, which the value goldens check |
| Reading score | the wordings the offline readers do not understand yet | anything that should fail a build: it is never a gate |

None of them shows that the synthetic plant behaves like a real one: they show that the answers are right about these records.

## How to add a test query

1. **The question.** Write it as someone in the plant would ask it, with the page it is asked on: the day, the shift and the Window. The golden page is the default.
1. **The plan.** Write the plan in the model's names ([the semantic model](../src/investigator/semantic_model.json) lists them), and check that it validates: in Python, `semantic.validate(plan, default_store())` (from `investigator.semantic` and `investigator.record_store`) returns it, or says what is wrong.
1. **The oracle, by hand.** Write the SQL from the definition, over the store's tables (`stops`, `setups`, `rejects`, `rolls`, `shifts`, `setup_orders`; [the record contract](RECORD_CONTRACT.md)), never through the compiler. For a verified example, add the example to `src/investigator/examples.json` and its oracle to `tests/test_examples.py`, a function named after the example's id with each hyphen an underscore. For a number a fixed tool or the compiler returns over a window, add a value case to `evals/make_value_goldens.py`, a function computed in plain Python over the generator's records whose case is added to the list the script builds (the semantic cases are listed in `semantic_cases`), and run the script: it rewrites `evals/golden_values.json`, and the diff should add your case and change nothing else.
1. **The run.** `python -m pytest -q tests/test_examples.py` compares the oracle with the compiler, and `python3 evals/run.py` runs every golden case. A difference is either a bug in the compiler or the tool, or a definition the oracle reads otherwise: settle which before changing either.
1. **The owner's check.** A new case or example carries `reviewed_by: owner-pending` in its entry (in `evals/golden.json` or `examples.json`) until the owner has read its number on the pull request's preview; then it is `owner`.
1. **The golden case.** Add the question to `evals/golden.json` with the address it must resolve to and the tools it must run, and make it pass. In a Claude Code session on this repository, the skill `/add-golden-case <what>` does it; by hand, copy a case of the same type ([the golden set](../evals/README.md) describes each). A bug becomes a golden case before it is fixed.
