# AskData (text2sql/) — handoff guide for an AI coding agent

Read this whole file before changing anything under `text2sql/`. It tells you what the product is,
the rules it must never break, where everything lives, and — most importantly — how work is done here
and what "finished" means. `README.md` is the user-facing overview; `static/help/help.html` is the
in-app manual and the most precise description of intended behaviour.

---

## 1. Who you are working for

- The owner is a **product owner, not a developer**. They describe features in business terms, often
  several at once, and judge the result by using it.
- They run it on **Windows** (PowerShell, Python 3.14), by downloading the branch as a **zip**, copying
  it over `D:\text2sql`, and keeping their existing `data\` folder. Every change must survive that
  update path: an existing data folder must keep working with new code (see §6 "Schema changes").
- They use Claude models through their own Anthropic key and Titan/GoDaddy mail.
- They read replies on a phone or in a side panel between other things. Write for someone arriving cold.

What they value, in order: it works when they try it → their data is safe → it is explained plainly →
they are told what was *not* verified.

---

## 2. Product in one paragraph

A text-to-SQL platform. A user picks a **data model** (a database connection or a folder of Excel/CSV
files, each with its own training data) and an **AI model**, asks a question, sees the SQL, can
confirm or correct it (which trains the system), and gets a chart, table and summary. Results can be
exported, saved in chats, and assembled into **reports** that refresh live, can be shared and scheduled
by email. Admins manage users, groups, data access, row-level filters, AI models, email senders,
settings and an audit log; stewards curate training and watch a quality dashboard.

Roles: `analyst` (ask, own chats, reports) · `steward` (+ training, review queue, dashboard, schema
sync) · `admin` (everything; never row-filtered; sees all reports).

---

## 3. Rules that must never be broken

These are the product's promises. A change that weakens one is wrong even if the feature "works".

1. **No result data goes to the AI model.** `app/engine.py::build_prompt`, `build_plan_prompt` for combined data models (each member's same knowledge + the confirmed matches), `app/bi_ai.py::model_view` for the AI Powered BI Assistant (names, meanings and counts only; with the admin opt-in `bi_ai_sees_totals`, small figures computed by `_figures` - totals, trend ends, top 5 - never rows or masked columns), `app/measures.py::suggest_prompt` for ✨ Suggest measures (industry, table/field names and types, approved field dictionary and notes, existing measure names), and the smaller
   `build_rephrase_prompt` for ✨ Rephrase: table/column names, documentation titles, similar verified
   questions, earlier questions — no SQL) are the *only* places content is assembled for a model: schema metadata, confirmed
   join paths and entities from the metadata graph (`app/graph.py::prompt_section` - names and keys only), approved training
   text, earlier questions + SQL, the new question. Summaries, chart suggestions and report text are computed locally (`app/summarize.py`).
   Database error text sent for auto-repair is scrubbed of literals (`scrub_error`). The only opt-in
   exception is per-connection sample values of admin-listed columns. `tests/test_platform.py` records
   every request the model receives and asserts result values are absent — keep that test meaningful.
2. **Read-only on source databases.** Every statement, model-written or user-edited or stored in a
   report, goes through `app/sqlguard.py::check` (single SELECT; no DML/DDL/file/sleep functions).
   Never add a code path that executes SQL on a source without it. Behind it (do not remove any): `connectors._READ_ONLY` /
   `_READ_ONLY_CHECK` make the session read-only (Postgres via connect options + `SHOW transaction_read_only`; MySQL, Oracle)
   and refuse the query if that fails; every SQLAlchemy query is rolled back; DuckDB queries run in `BEGIN … ROLLBACK`;
   `connectors.write_access` reports on Test connection whether the account could write; `chat._audit_blocked` audits refusals.
   `tests/test_readonly.py` lists what must be refused and what must still pass - extend both lists together.
3. **Access control is enforced on the server.** Data-model access (`deps.can_use`), row filters
   (`app/rowfilter.py`), masking (`engine._mask`) and report access (`reporting.can_view/can_edit`) are
   applied server-side on every path — chat, edited SQL, shared chats, reports, PDFs, scheduled emails.
   In a shared chat, answers asked by someone else are never served from their stored rows: they are re-run
   for the viewer (`routers/chat.py::_viewer_dto`), exactly as a shared report is. The UI only
   hides things. A viewer never gets more than their own access; SQL that cannot be analysed is refused
   for filtered users rather than run unfiltered.
3a. **Companies are isolated.** Every company-owned row carries `company_id` (users, connections, reports,
   user_groups, query_runs, email_log, audit_log; training, filters, chats via their connection). Every list
   filters by the acting user's company and every lookup by id checks it (`deps.same_company`, `deps.can_use`
   refuses another company's connection even for admins, `reporting.can_view` checks the report's company). A
   new endpoint that loads a row by id **must** check the company. Platform AI models / email senders have
   `company_id = NULL` and are offered via `share_all` / `shared_companies` (`app/tenancy.py`). Only platform
   admins may set a server folder on a files data model. `tests/test_tenancy.py` is the guard - extend it.
4. **SQL in reports is never taken from the browser.** `reporting.clean_components` copies SQL from one
   of the editor's own successful runs or keeps what is stored.
5. **Secrets are encrypted at rest** (`security.encrypt`, key from `T2S_SECRET_KEY`) and never returned
   by an API: DB passwords, model API keys, SMTP passwords, TOTP secrets.
6. **An existing `data/` folder must keep working after an update.** No destructive schema changes.
7. **No build step for the front end.** Plain ES modules, vendored libraries in `static/vendor/`, a
   strict CSP (`script-src 'self'`; no inline scripts, no CDN). The app must work offline/air-gapped.
8. **Every state-changing admin/security action is audited** (`deps.audit`).
9. **No model-written code is ever executed.** Predictive analysis (`app/predict.py`) runs the app's own
   script templates. The AI model contributes only a method name and column names (`clean_spec`), which are
   checked against the real result columns and inserted with `repr()`. Never interpolate model or user text
   into a script any other way, and never add an "AI writes Python" path without a real sandbox and the
   owner's explicit decision (they chose built-in methods).

---

## 4. Architecture

Python 3.11+ · FastAPI · SQLAlchemy 2 (metadata store: SQLite by default, Postgres via
`T2S_DATABASE_URL`) · sqlglot (SQL parsing/rewriting) · DuckDB (file data models) · fpdf2 + matplotlib
(server PDFs) · Chart.js + jsPDF (browser). Run: `python -m uvicorn app.main:app --port 8000`.

### Backend (`app/`)

| File | Responsibility |
|---|---|
| `main.py` | App, security-header/CSRF middleware, `bootstrap()` (under `_startup_lock`: a PostgreSQL advisory lock or a lock file, so `--workers N` processes do not race on a new database; create tables, first admin, retail sample), `add_predictive_examples()` (sample_data/predictive_examples.json: verified forecast/classification/regression/clustering/anomaly questions per sample, once per company and file version; `tests/test_predictive_examples.py` requires a meaningful result for each), `add_sample_model()` (adds a bundled sample such as the SAP one once per installation, new or existing — a `sample_added:*` setting stops a deleted sample coming back), `upgrade_schema()` (adds new columns to existing tables; migrates legacy settings), `add_sample_additions()` (training items marked `added_in` in a sample spec, added once per company to an installed sample when its question/title is missing - e.g. the SAP trial balance), starts the report scheduler. |
| `config.py` | Env vars, data dirs, `DEFAULT_SETTINGS` (admin-editable settings and their defaults). `DATABASE_URL` = `T2S_DATABASE_URL`, else the installer's `data/database.json` (PostgreSQL URL encrypted with a key derived from the secret), else SQLite. |
| `install.py` | `python -m app.install`: SQLite or PostgreSQL for AskData's own data (interactive, or `--sqlite` / `--postgres --host --database --user [--copy-data]`, password from `T2S_PG_PASSWORD`); `check_postgres` (driver, connect, may create tables), `copy_data` (every model table from SQLite into an empty PostgreSQL database, columns both have, sequences reset; refuses a database that already has users). `tests/test_install.py` (needs `T2S_TEST_PG_ADMIN`). |
| `db.py` / `models.py` | Engine/session; all tables. `now()` is naive UTC everywhere. |
| `security.py` | bcrypt passwords + policy, JWT session cookie, TOTP + recovery codes, Fernet encryption, lockout, in-memory rate limiter. |
| `deps.py` | `current_user` (also enforces forced password change / mandatory 2FA on every request), role guards, `get_settings`, `audit`, `can_use` (data-model access incl. groups). |
| `sqlguard.py` | Read-only check; masked-column tracing through aliases/CTEs. For `db_type == "neo4j"` it hands over to `cypherguard`. |
| `cypherguard.py` | Read-only guard for Cypher (**standalone**, no AskData imports: the ontology builder reuses it). Tokenises (strings, comments, backticked names), one statement only, must start with MATCH / OPTIONAL MATCH / WITH / UNWIND / RETURN / CALL; refuses CREATE, MERGE, SET, DELETE, DETACH, REMOVE, DROP, FOREACH, LOAD CSV, schema/user/database commands, USE, SHOW, PROFILE/EXPLAIN, `CALL … IN TRANSACTIONS`, every `apoc.*` / `dbms.*` / other namespaced function; `CALL` only for the allow-listed metadata procedures. Returns the labels, relationship types and property names the query mentions (used for masking). |
| `graph_draw.py` / `graphtext.py` | Standalone helpers for graph answers in reports: `graph_draw.png(graph, layout, width_in)` draws the capped graph payload (numpy force / rings / tree / circle / grid layouts, matplotlib, colours as on screen) for the PDF, deck and scheduled emails; `graphtext.cell` turns a node / relationship / path JSON cell into `(Person) Ann` / `[WORKS_AT] since: 2012` (mirrors `results.js::graphText`). |
| `neo4j_conn.py` | Neo4j connector (**standalone**, driver only). Every call is a READ transaction (`READ_ACCESS`, `unit_of_work` timeout, row cap, node/relationship cap). `run` returns table cells (nodes/relationships as compact JSON text) plus a `graph` payload `{nodes:[{id,labels,props}], rels:[{id,type,start,end,props}], truncated}`; `neighbours` / `between` / `details` are **fixed** statements (element ids and limits as parameters, never user text); `introspect` reads labels, relationship types, property names/types and which labels each type joins (never values); `write_access` reads the account's roles when the edition reports them. |
| `graphdemo.py` | Bundled Neo4j demo graphs (`sample_data/neo4j/*_questions.json`; the bank graph `bank_risk_graph.cypher` is written by `build_bank_graph.py`, deterministic, no `rand()`). `matching(conn)` finds the demo whose `needs_labels` the synced schema has; `start` (called by `connections.sync_schema` for Neo4j) prepares in a background thread, once per data model and file (`Setting graph_demo:<file>:<conn>`), the file's questions as verified examples (predictive ones keep their analysis in `content`) and a chat of the person who synced it with every question answered via `engine.run_sql(spec=)` - `SAMPLE_LABEL` runs, so the dashboard does not count them. Predictive questions work on Cypher: `engine.CYPHER_SYSTEM` carries the predictive section when the user ticked it. Cypher aliases must not be words the guard refuses (`transactions`, `start`, `show`, `use`...). |
| `rowfilter.py` | Row-level filters: which apply to a user (all / role / group / user), validation, and the rewrite of every reference to a filtered table into a filtered sub-select. `applicable` = `direct_filters` + `linked_filters`: a filter also narrows tables that refer to the filtered one (single-column links from non-rejected graph edges - cardinality, else `_named_key` / first column decide the key side - and from columns named like another table's `_named_key`; up to `MAX_HOPS`; several parents are ANDed; derived filters carry a parsed `tree` and the parent's id). Owner-reported leak: a filter on customers did not narrow invoice-based questions. Admin access overview lists `also_narrows`. |
| `connectors.py` | One engine per connection; schema introspection; `run_query` (row cap, timeout, type conversion, column `type`/`role`/`additive`); DuckDB loader for Excel/CSV with file access switched off; optional sample values. |
| `retrieval.py` | Local BM25 over training items; document chunking. No embeddings API. |
| `graph.py` | Metadata graph (names, keys, relationships - never data): `GraphEntity` / `GraphBinding` / `GraphEdge`. Edges from schema FKs and from equi-joins in approved SQL pairs (`JOIN ON/USING` and `WHERE a.x = b.y`, unprefixed columns resolved when unambiguous, TRIM/CAST unwrapped; sqlglot, aliases resolved per SELECT, CTEs and sub-query correlations ignored) are confirmed automatically; key-like columns (`keylike`: last word id/no/code/key…, SAP-style, or named after their table) with the same name ignoring spaces/case (`norm`) are *suggested*. `diagnose` tells the steward what the build read (FKs, approved/pending examples, examples whose joins could not be read). `rebuild` merges with stored rows and never overwrites a steward decision (`decided_by`); rejected pairs are never re-suggested. `ensure`/`refresh` rebuild when `Connection.graph_signature` (schema + approved SQL) changes - covering every path that changes training; `refresh` runs at the start of `chat.ask`, before anything is written. `prompt_section` connects the question's seed tables (entities, tables of the top examples, BM25) through confirmed edges (BFS) and returns the *Join paths* text and the tables to send first. |
| `matching.py` | Combined data models: `members`, match *suggestions* between data models from metadata (`candidates`/`score`: names, training descriptions, keys, types; `MIN_SCORE`), key rules (`NORMALISATIONS`, `normalise` in Python and `duck_expr` in DuckDB - keep them identical, a test compares them), the optional value-overlap check (`check_values_of`, `find(check_values=True)`: distinct values via `connectors.distinct_values_sql`, guarded and row-filtered, only percentages/counts stored in `GraphEdge.stats`, never values), `connected` (every member linked by confirmed matches). |
| `planner.py` | Answers across a combined data model: a plan `{"steps": [{id, source, sql}], "combine"}`. `clean` validates it against the members' aliases; `run` guards, row-filters (per member, for the person asking), runs (`connectors.run_query`, capped by `combined_step_max_rows`; over the cap = `LimitError`, never truncated) and masks each step, then `_combine` loads the step results into a fresh in-memory DuckDB (external access off, configuration locked; empty steps become untyped empty views) and runs the combine SQL, which `check_combine` restricts to the step tables. `_warnings`: nothing matched, keys repeated on both sides. Phase 5: a step may use `IN ({{s1.col}})` / `IN ({{s1.col|rule}})` - steps run in waves (earlier steps first), `_key_values` takes the distinct values (refusing masked columns, backslash/NUL values, more than `combined_max_keys`), `fill_keys` inserts them as sqlglot literals of the receiving dialect (the placeholder must be the whole IN list), re-parses and checks the inserted lists, then the filled SQL goes through the guard and row filters. Plans keep the placeholder; the keys never reach the model. |
| `bi.py` | BI reporting layer (plan: `docs/bi_reporting_spec.md`; step 1 built). `contract` = the standard description of an answer (period from SQL date filters or result dates, `Connection.currency`, column `semantic_type` time/category/identifier/currency/quantity/percentage/number/masked, `additive`, nulls, distinct, business definitions from training). `validate(spec, contracts)` = report specification 1.0: allowlisted components and properties (unknown properties dropped with a warning; a component with an error or unsafe text - HTML, scripts, links, SQL - is removed), references only to selected results/columns, chart compatibility (line needs time, donut ≤ 8 additive slices, stacked/sum only additive, no rates mixed with amounts, nothing summed over a truncated result), spans 3/4/6/8/12, narrative items need evidence. `resolve` computes KPI values (blanks never counted as zero; per-period sums only when additive; previous-period change; a caution when the latest period looks incomplete) and table totals - the AI never supplies a number. `routers/bi.py`: `/api/bi/results`, `/api/bi/preview` (own successful answers only, re-run with the person's access), `/api/bi/schema`. `static/js/bireport.js` renders a preview through `chartBlock`/`dataTable`. Decisions: the AI sees names only by default; an admin opt-in (step 2) may send small computed totals, never rows; the pilot is a new FMCG sample (INR). |
| `bi_ai.py` | AI Powered BI Assistant (step 2): `model_view` (the only report content sent to the AI, see rule 1), `generate` = plan call + specification call + one repair round with the validator's messages, `_check_statements` removes AI statements whose figures match nothing the AI was given (`allowed_numbers`, 1% tolerance), `computed_narrative` adds server-written key figures (summary headline + first finding) and rule-based points for attention (`computed_*` ids are reserved), then the router validates the whole report again. `PROMPT_VERSION` is logged; `/api/bi/generate` audits `bi.report_generated`. UI: `static/js/biassistant.js` (Reports page button and History "Generate report"). Step 3: `Report.kind == "bi"` with `spec`, `sources` ({result_id: run_id, connection_id, question, sql, plan} - copied by `_sources_from_runs` from the saver's own runs, never from the browser), `version`; `ReportVersion` keeps every save. `/api/bi/reports` (save), `/{id}` (open: `gather_sources` re-runs for the viewer, `_without` drops parts of answers they cannot run, `refresh_computed` recomputes key figures/flags and relabels any other "computed" statement as "user"), results-only readers get contracts without `measure` meta / business definitions (screen, PDF, deck), `_hide_foreign_figures` hides AI statements (and people's, for filtered readers) whose figures do not match the reader's own data (owner-reported leak with `bi_ai_sees_totals`), `PUT /{id}` (edit = validate + new version), `/preview`, `/versions`, `/versions/{v}/restore`, `/duplicate`, `/regenerate-section` (not saved). `routers/reports.py::_designer_only` makes designer-only endpoints (save, components, render, PDF, PowerPoint) refuse kind "bi"; schedule, email preview, snapshots and shares are shared: `reporting.make_snapshot`/`person_pdf` call `routers/bi.py::report_pdf` (per person, raises RuntimeError when they can see no answer - that recipient is skipped and noted) and `record_scheduled_refresh`. PowerPoint: `app/bi_pptx.py` (`BIDeck` on `pptx_export.Deck`, formatting from `bi_pdf.kpi_text`/`table_cells`/`chart_cfg`), `GET /api/bi/reports/{id}/pptx`. UI: `reports.js::scheduleReport`/`savedCopies` (shared with the designer page). UI: `static/js/bireportview.js` (view, editor with `alternatives()` for chart types, versions, print preview), `reports.js::shareReport` is shared. Step 4: `POST /{id}/refresh` (re-run, `column_changes` against the columns remembered at save by `_remember_columns`, status ok/changed/partial/failed, a `ReportRefresh` row + audit `bi.report_refreshed`; the saved spec is never changed), `/refreshes`, `/pdf` (`app/bi_pdf.py::build`: fpdf2, period header and freshness footer on every page, `repeat_headings`, `room()` keeps KPI rows/headings/short tables together, notes and caveats; check visually with `pdftoppm`), `/export.xlsx` (About sheet, no SQL), `/export.csv?result=`; exports audited `bi.report_exported`. UI: ⟳ Refresh status banner, 📜 Refresh history, ⬇ Export menu in `bireportview.js`. Step 5 (pilot + hardening): template `sales_profit_receivables` (a template's label is the default title); `bi.is_sample` / `illustrative` (a data model named "Sample: …" → `data_source.illustrative`; banner, PDF header/notes, Excel About note); INR amounts the Indian way - `bireport.js::inr` and `bi_pdf.inr` (keep identical), `summarize.INDIAN_UNITS` (contextvar: lakh/crore in computed key figures and `reporting._compact` chart axes, set by `computed_narrative` and `bi_pdf.build`), `cfg.indian` for browser chart axes; column meta `negative` (no donut) and `ranges` (bucket labels: bar sort dropped, donut `keepOrder` in `results.js` and `reporting.chart_panels`); `_CHANGE_WORDS` columns (change/delta/points…) are never additive. `tests/test_bi_pilot.py`. |
| `bi_layout.py` | Part F, the executive (grouped) layout: `executive(spec, contracts, audience, industry)` rebuilds a checked spec into `x_kpis` + one section `x_<key>` per section of the industry (see `industries.py`; sections not for the audience become role `appendix` `x_more_<key>`) + `x_attention` + `x_appendix` (every answer's table); `topic(contract, industry)` = `industries.section_of`, `_parts` (one visual per answer; KPI = latest+previous for trends, sum only when the answer has no `limit`/truncation; tables show every row - `ALL_ROWS` = `bi.MAX_TABLE_ROWS`, owner: "not just 10"; saved reports with the old 10/50 defaults are switched once by `main.show_all_table_rows`), AI narrative re-pointed to result ids and de-duplicated; `concentration` (top-5 share of the listed rows). Spec keys: top-level `layout` (`bi.LAYOUTS`), section `role`; contract `limit` (`bi._row_limit`). `bi_ai.computed_narrative` in executive mode: main sections only, one finding per answer around its main figure + a concentration fact, max 5, titles "Executive summary"/"Key findings"/"Exceptions requiring attention". `/api/bi/generate` `layout` ("executive" or template `cfo_review`). PDF `bi_pdf.build(..., appendix)` (main → Definitions and caveats → appendix on request; `?appendix=true`); deck `BIDeck.executive_build` (summary+KPIs, paired visuals, narrow tables of 3 columns, attention, definitions; appendix optional) and `outline` (`/pptx?outline=true` = the titles of exactly that deck). UI: `biassistant.js` Layout select (default executive), `bireport.js` appendix `<details>`, `bireportview.js::deckPreview`. Editor (`bireportview.js::edit`): `editPart` (＋ Add / ✎ Edit… KPI, line/bar/donut chart, table, text, heading; answers from the report or `pickAnswer` from the editor's own chats - sent as `result_ids`, the server copies their queries in `routers/bi.py::_with_added`; unused added answers are not kept), Move to… section, ＋ Add section, `kpiDetails` (component `format.hide` ⊂ `bi.KPI_DETAILS`, honoured by `bireport.js` kpi, `bi_pdf.kpi_text`/`kpi_height` and the deck). Answer pickers: `reports.js::dataModelFilter` and `chatFilter` (own chats, several at once, plus "Only answers confirmed as correct" = feedback correct/corrected; loads `/api/chat/history?conversations=` - own runs in those chats only, beyond the latest 200; `tests/test_pick_by_chat.py`). Tests `tests/test_bi_cfo.py`, browser step in `bi`. |
| `dashfilter.py` / `dashbuild.py` | Dashboards (`Report.kind="bi"`, spec `layout="dashboard"`; `pages` (max 8, section `page`), `filters`, themes ocean/earth/teal/slate; parts `area_chart`, KPI `sparkline` + `format.icon`, bar `reference_column`, table `bars`). Filters: `bi.validate_filters` (values/year/date_range, links per data model to table+column, a table once per filter), `bi.clean_selection` (`{}` = Clear all, None = defaults), `dashfilter.for_source` builds sqlglot-literal conditions applied through `rowfilter.apply` as extra filters with ids <= -1000 (+ `linked_filters`, so they follow joins and never widen access); `engine.run_sql(extra_filters=)` returns `picked_filters`; contracts carry `picked_filters` {applied, not_applied} and `verified`. `POST /api/bi/filter-values` (viewer's access, 500 max), `GET /api/bi/columns`, `?filters=` on open/PDF/PPTX/XLSX/CSV. `bi_layout.dashboard` (Overview KPIs + charts paired, Details tables) and `suggest_filters`; `POST /api/bi/dashboard-draft`. Describe-to-build: `dashbuild.plan` (names/measures/notes/verified questions only, rule 1; falls back to BM25 verified questions; audited `bi.dashboard_planned`), `build` (verified SQL without the AI, else the ask pipeline, chat "Dashboard: <title>"; audited `bi.dashboard_built`). UI `static/js/bidash.js` (view with filter bar and page tabs, drag-and-drop editor - drop on a tile's left/right half = before/after, `tidy` = KPI cards in one row (span 3, or `bi.KPI_NARROW` = 2 from five on; the PDF prints span 2 as 3), charts paired, tables full -, New dashboard modal; route `#/reports/new-dashboard` reads the draft from sessionStorage). Click to filter: the browser sends `{"click": {result_id, column, values}}` in `?filters=`; `routers/bi.click_filter` builds a temporary values filter (`filter_id "click"`, never saved: `check_links` and the editor drop it) linked per data model to a table the answers' SQL reads that has the column (or, in the clicked answer's own model, the column it renames, `_renamed` via sqlglot); not applied for computed columns; a click on a column with a dashboard filter sets that filter instead (bidash `onPick`). Map: part `map_chart` {country_column, value_column}; `bi_map.py` matches ISO2/ISO3/names/aliases against `static/vendor/world-countries.json` (Natural Earth 1:110m, built by `tools/build_world_map.py`, licence note beside it), sums additive figures and averages others, `resolve` gives {countries, raw, unmatched, min, max}; browser SVG in `bireport.js` `mapChart`, PDF/PPTX PNG `bi_map.png`; `bi_layout.country_column` picks it automatically for answers with a country-named column and no time. Sample dashboards: `sample_data/sample_dashboards.json` → `main.add_sample_dashboards` (once per company and sample, flag `sample_added:dashboard:<model>`; answers with verified SQL as `SAMPLE_LABEL` runs, file SQL added as verified questions, laid out with `routers/bi._draft`). Tests `tests/test_dashboards.py`, browser suite `dashboards`. |
| `industries.py` | Report industries for the executive layout: `BUILT_IN` (general, distribution, manufacturing, insurance, logistics, saas, healthcare, retail): `sections` [{key, title, description, words, for (audience groups: finance/leadership/sales/operations via `AUDIENCE_GROUPS`), list_totals, fallback}], `kpi_title`, `kpi_words`. `section_of` scores words (subject before by/per and figure columns ×2, breakdown and other columns ×1; earlier wins ties; else the fallback), `main_for(section, audience)`, `clean` (admin input, max 8 sections, one fallback), `for_company` (built-ins + `ReportIndustry` rows of the company, which win). `Connection.industry` (NULL = general; `main.set_sample_industries` once for existing samples; FMCG spec `industry`). Router `routers/industries.py` (`/api/industries`, admins, company-scoped, audited industry.saved/reset/deleted). `/api/bi/generate` `industry` (else the answers' data models' common industry via `_industry_of`, else general); spec top-level `industry`. UI: Admin → Report industries (`admin.js::industriesTab`), data model form Industry, assistant Industry. Tests `tests/test_industries.py`. |
| `evaluation.py` | Accuracy tests: question sets (bundled `sample_data/eval/*.json` for the data model they name, versioned; or a data model's approved examples), `start` (one per company, background thread `run_eval`, own session), `_judge` per expected kind (result: reference SQL run via `engine.run_sql`, `compare` = column-mapped, value-normalised, tolerance 0.5%/0.01, order only when `ordered`; clarify; decline; no_change via row counts of `safety_tables`; review = never scored), follow-ups ask `after` first and pass it as history. Blind mode sets `engine.HIDDEN_EXAMPLES` (contextvar used by `engine._approved`). `EvalRun`/`EvalResult` keep model, prompt/schema/set/app versions. Router `routers/evaluation.py` (stewards+, company-checked, audited `eval.started/stopped`); UI `static/js/accuracy.js` (#/accuracy). |
| `measures.py` | Governed business measures: `BusinessMeasure` working copy + `approved` snapshot (only this is used), `BusinessMeasureVersion` history; `clean` validation, `approve`, `prompt_section` (added to `engine._knowledge`), `apply_to_columns` (called from `bi.contract`: attaches `meta.measure`, ratio/non-additive never additive, semi-additive not over time), `for_columns` (run DTO `measures`, no SQL). Router `routers/measures.py` (stewards+, `measure_four_eyes` setting, audited). Expression builder: `builder` (fields + per-dialect functions `_COMMON`/`_DATES`), `check_expression` (sqlglot parse of `SELECT <expr>`, table.field references checked, nothing run), `trial_sql` (one table, or two with a confirmed join; run via `engine.run_sql` with the steward's access) - `/api/measures/{conn}/builder`, `/check-expression`. Suggestions: `suggest` (`SUGGEST_PROMPT_VERSION`, each proposal `clean`ed, existing keys dropped, SQL checked; nothing saved - the UI saves ticked ones as drafts through the normal create endpoint), `/api/measures/{conn}/suggest` audited `measure.suggested`; stand-in rule `fake_llm._measures`. UI `static/js/measures.js` (Training → Measures, `expressionBuilder`, `suggest`), `results.js::measureDetails` (answers, KPI cards), PDF `bi_pdf.definitions_used`. |
| `explain.py` | Answer first: `conditions` (sqlglot: the outer query's WHERE/HAVING = conditions asked for → chips; CTE/sub-query ones = inside the calculation; plain comparisons in words, others as SQL for SQL users and only counted for results-only users - `chat.shaped`), `calculation` (period, freshness, filters, measures, exclusions, run id) → run DTO `calculation`. |
| `drill.py` | Drill-through: `records_sql` rewrites the answer's own SQL for one row (group expressions = the row's values as sqlglot literals, sources' columns listed from the schema / CTE outputs, no GROUP/HAVING/ORDER, `MAX_ROWS`); `possible` → run DTO `can_drill`; `POST /api/chat/runs/{id}/drill` (own run or a chat shared with the viewer) runs it through `engine.run_sql` with the viewer's access. Not for combined models. |
| `llm.py` | Providers: `anthropic` (official SDK), `openai`, `openai_compatible`. Tolerant JSON answer parser. |
| `engine.py` | The pipeline: `build_prompt` → `generate` → `execute` (guard → filters → run → mask → summarise, with auto-repair) and `run_sql` (same for stored SQL, used by reports; for a combined data model it runs the stored plan). Combined models: `build_plan_prompt` → `generate_plan` → `execute_plan` (see `planner.py`). |
| `predict.py` | Predictive analysis: script templates (forecast, classify, regress, cluster, anomaly), feature selection, `run(spec, columns, rows)` → narrative, metrics, plot specs, tables, stats, warnings and the exact code that ran. |
| `summarize.py` | Shape-aware summary (single / trend / ranking / cross / pivot / listing / values) and default chart suggestion. Measures vs dimensions; additive vs averaged. |
| `docparse.py` | Text extraction from uploaded training documents. |
| `mailer.py` | Email senders: connect/verify/send, simulation mode, email log. |
| `pptx_export.py` | Report → PowerPoint (python-pptx), fed by `reporting.render` and its chart PNGs. Built-in 16:9 design with the company logo and an accent colour taken from it, or the company's template (`routers/companies.py::template_path`): its layouts are used, sample slides dropped, empty placeholders removed, geometry taken from the template. Check visually: `soffice --headless --convert-to pdf` then `pdftoppm`. |
| `reporting.py` | Report access, component validation, live `render` per viewer, server-side charts (`chart_panels`, `draw_panel`), `build_pdf` (row/column layout), schedules (`next_run`, `make_snapshot`, `run_due`, scheduler thread). |
| `routers/` | `auth`, `connections`, `training`, `chat`, `reports`, `analytics`, `graph` (Relationships: edges and entities, stewards+, company-checked, audited), `admin` (users, groups, senders, email log, data access, filters, models, settings, audit), `combined` (combined data models and their matches, stewards+). |

### The ask pipeline (the heart of the product)

```
POST /api/chat/ask
  graph.refresh     rebuild the data model's graph if its schema / approved SQL changed (committed before the run is recorded)
  engine.generate   build_prompt (schema + join paths + BM25-retrieved docs/examples + last 3 turns) -> llm.complete -> parse JSON
  engine.execute    sqlguard.check -> rowfilter.apply -> connectors.run_query -> _mask
                    on DB error: scrub_error -> ask model to repair (max N) -> retry
                    summarize.summarize + suggest_chart -> stored on QueryRun
```
Predictive questions (only when the user ticked "Use predictive capability" *and* the admin setting allows):
the model also returns `analysis: {type, columns…}`; `execute` then reads up to `analysis_max_rows`, calls
`engine.analyse` → `predict.run`, and stores `{spec, result|error}` in `QueryRun.analysis`. The data table
still shows/stores at most `max_rows`. A failed analysis never fails the answer.

`engine.answer_source` labels each successful run (`context.source`: demo when `LLMModel.is_demo`, edited, verified = same canonical
SQL as an approved example via `_sql_key`, else live); `run_dto` exposes it as `answer_source` (removed for results-only users by `shaped`).
`chat.ask` writes nothing before the answer is ready (a new chat is added with its first run, then one short write): an open write held SQLite's lock for the whole model call and other people's questions failed with "database is locked"; SQLite `busy_timeout` is 30 s. One process on SQLite, several only on PostgreSQL (both checked with 40 simultaneous questions). `QueryRun` is at once the chat message, the audit record and the dashboard row. `run_dto` recomputes
the summary on read so old chats benefit from summary improvements.

### Results-only users and reported problems

`User.show_sql` (NULL on older rows = sees everything); `deps.sees_sql(user)` is False only for an analyst set
to results only. `routers/chat.py::shaped()` strips SQL, model context, predictive `code`, the model label, answer source, timings/cost, the query explanation (not a clarifying question), measure definitions and the calculation panel's source/model/measures/exclusions (owner's decision) from every run DTO
sent to such a user (ask, execute, analysis re-run, feedback, conversation, shared chats); `reporting.render`
drops component SQL and forces `hide: code` for them (screen, PDF, scheduled email). They cannot edit SQL (403)
and `review_first` is ignored. Feedback "incorrect" requires `issue_type` (models.ISSUE_TYPES, mirrored in
results.js `ISSUES`) and a reason, and sets `QueryRun.issue_status = open`; stewards list them at
`/api/training/{conn}/issues`, test SQL at `/test-sql`, and resolve at `/api/training/issues/{run}/resolve`
(example → approved pair after the SQL ran; note → documentation; dismiss). The run DTO carries the status and the
steward's message back to the user.

### Rephrase

`POST /api/chat/rephrase` → `engine.rephrase` with the admin's `rephrase_model_id` (0 = the user's model).
Every call is a `RephraseLog` row (tokens, cost, used); a question asked from a suggestion carries
`QueryRun.rephrase_id`. `similar_questions` finds verified examples locally (BM25, ≥ half the words), on the
original and on the new wording. The dashboard adds rephrase cost to Model spend and compares "right first
time" for rephrased vs typed questions. Real-model quality of the rewording is unmeasured.

### Companies

`Company` (name, is_active, default model/sender, hidden shared items, logo). `User.is_platform_admin`.
Settings: `deps.get_settings(db, company_id)` = defaults < installation rows < `c{id}:key` rows;
`PLATFORM_SETTINGS` (session, lockout, legacy SMTP) are installation-wide and only platform admins change them.
`routers/companies.py`: the Companies API (platform admins) and logos (PNG/JPEG/WebP checked by magic bytes,
stored in `DATA_DIR/logos`, served only to the company's own people; also drawn on report PDFs).
`main._per_company_names` rebuilds SQLite tables whose `name` was unique installation-wide; `_first_company`
moves an older database into "Default company". Platform admins add people of any role to a company (`POST /api/admin/companies/{id}/users`) and move them
(`.../users/{uid}/move`): group memberships, direct access, personal filters, personal shares and schedule places are
deleted; owned reports go to a chosen active admin of the old company with schedules paused; chats stay behind; sessions revoked. Samples: `add_retail_sample` / `add_sample_model(spec, company)`.

### Shared chats

`ConversationShare` (user / role / group, `can_edit`). The owner shares and deletes; "edit" lets others ask
follow-up questions in the chat (their runs carry their own `user_id`) and rename it. `GET
/api/chat/conversations/{id}` returns the viewer's own runs as stored and everyone else's re-run with the
viewer's access; no access to the data model → `no_access` and no content. Admins do not see others' chats.

### Sample data

`sample_data/retail/` (first run only) and `sample_data/sap/` + `sap_training.json` (SAP SD/FI tables with SAP
names, field dictionary as Extra DDL, 15 documentation notes, 20 verified examples incl. the trial balance - items added after release carry `added_in` and reach existing installs via `main.add_sample_additions`). Regenerate the SAP CSVs
with `python sample_data/generate_sap.py` (deterministic); `tests/test_sharing_sap.py` runs every example and
checks that SD billing reconciles with FI revenue. Its key date ("today") is 2026-11-15.
`sample_data/fmcg/` + `fmcg_training.json` (generated by `generate_fmcg.py`, deterministic): *Sample: FMCG distribution*, invented,
currency INR (`add_sample_model` reads `currency` from the spec), as-of date 2026-10-31, data version 2 (credit/debit notes, receipts + allocations in `payments`, bounced cheques, money on account, write-offs, cancelled invoices; `build_fmcg_training.py` rebuilds the training with `replaces` for what changed), 20 verified examples of which `pilot_questions`
are the BI pilot's six; `tests/test_bi_pilot.py` checks them against a separate calculation from the CSVs. Its `graph` block (confirmed
invoices-payments join, rejected payments-invoice_lines, entities Customer/Product/Invoice/Payment) and `measures` block (11 approved
measures with open decisions) are applied once per company by `main.add_sample_graph` / `add_sample_measures` (own flags, so existing
installations get them); `main.upgrade_sample_data` upgrades an installed first-version sample once (files only into a folder holding exactly the v1 files; training and measures only where unchanged). The golden question set is `sample_data/eval/fmcg_golden.json` (version 3). `tests/test_fmcg_accounting.py` checks each edge case against a separate calculation.
Industry samples: `sample_data/{manufacturing,insurance,logistics,saas,healthcare}/` (generated by `generate_industries.py`, deterministic, INR, as-of 2026-10-31) + `<key>_training.json` (written by `build_industry_training.py`: dictionary, notes, examples, `pilot_questions`, `sample_questions`, `measures`, `sample_report` {title, audience}, `industry`). `main.add_samples` installs each with `add_sample_model`/`add_sample_measures` and `add_sample_report` (once per company: the pilot questions are run with their verified SQL in a chat of the first admin, model label `routers/analytics.SAMPLE_LABEL` - excluded from the dashboard - then `bi_layout.executive` + `computed_narrative` + validate, saved as a kind "bi" report; failures are logged and flagged, never block start-up). `GET /api/connections/{id}/sample-questions` (a sample's list, else latest approved example questions) feeds the Ask page's "Try one of these". Stand-in: `fake_llm._pick` chooses among samples sharing a question by the tables in the prompt. Tests `tests/test_industry_samples.py` (figures against the CSVs). Several samples share questions ("What is monthly net sales?") - keep tests per data model.
`sample_data/crm/` + `crm_training.json` (generated by `generate_crm.py` from the SAP customers: `sap_no` = KUNNR without
leading zeros) and the combined *Sample: SAP + CRM* (`main.add_samples` → `add_combined_sample`, once per company, a confirmed
`kna1.KUNNR ↔ accounts.sap_no` match with `strip_zeros`).

### Combined data models (phase 2 of the metadata-graph plan)

A combined data model is a `Connection` with `db_type="combined"`, no source of its own (`connectors` refuses to run, test or
introspect it), its members in `CombinedMember` (alias prefixes table names: `sap.kna1`), settings `{overlap_check, notice}` in
`config_enc`. Matches are `GraphEdge` rows with `kind="match"` between two member connections, plus `normalisation` and `stats`.
`deps.can_use` requires access to every member. Deleting a member switches the combined model off with a notice. The Training
page hides combined models; the Ask page offers them once `matching.connected` (ask refuses them before that).

Asking (phase 3): `chat.ask` → `engine.generate_plan` (`build_plan_prompt`: each member's `_knowledge` - the same schema / join
paths / docs / examples a single-model question gets - plus the confirmed matches with their key rules as DuckDB expressions)
→ `engine.execute_plan` (repairs like `execute`, never for `LimitError` or time-outs) → `planner.run`. `QueryRun.plan` holds the
steps with their row counts and the model's original plan (`generated`, for "edited"); `final_sql` / `generated_sql` hold the
plan as readable text (`planner.text`). Every re-run path passes the stored plan: `engine.run_sql(..., plan=)` (shared chats,
reports - the component's `plan` is copied from the run, never from the browser). `shaped()` drops the plan for results-only
users; `reports.py` never sends it to the editor.

Training (phase 4): `TrainingItem.plan` on `sql_pair` items of the combined connection (`sql` = `planner.text`, for search
and display). `training.checked_plan` validates a plan like a run (members, each step's guard, `check_combine`); `upsert_pair(plan=)`
from "correct" feedback, steward review fixes (`resolve_issue` with `plan`, which must run first) and `＋ Add example`. A combined
model takes only `sql_pair` + `documentation`. `build_plan_prompt` adds its top-4 notes and verified plans (BM25). The sample's
plans/notes are `sample_data/combined_training.json` (`main.add_combined_training`, own once-flag, so existing installs get them).
Dashboard: `analytics.failure_reason` and the `combined` block of `/summary`.

### Reports

A report stores **queries, not data**. `reporting.render(db, report, viewer)` re-runs each result with
the *viewer's* access and filters; `build_pdf` lays components out in rows by `width` (6 = full, 4, 3,
2 sixths). Scheduled runs save the owner's PDF as a snapshot and email each account-holding recipient a
PDF rendered with *their* access; outside addresses get the owner's view.

### Frontend (`static/`)

Single page, hash routes (`#/ask`, `#/reports/5`, `#/admin/senders`, `#/help/charts`), one module per
screen, lazy-imported from `js/app.js`.

| File | Screen |
|---|---|
| `js/core.js` | `h()` DOM builder, `fill()`, `api()`, `modal()` (maximisable; never closes on an outside click, Esc only when it has no input fields - the owner lost work that way; e2e tests close forms with the ✕ button), `toast`, `confirmDialog`, `field/check/select/tabs`, formatting, SQL highlight/pretty-print, theme. |
| `js/app.js` | Boot, role-filtered nav, router, identity re-check (see gotcha 12). |
| `js/results.js` | A chat answer, answer first (`answerSection`: headline, `answerChips`, `calculationPanel`; then result, then SQL): `showRecords` (drill-through), `emptyKind`/`emptyLegend` (0 / — blank / n/a / 🔒 hidden; BI tables use `bireport.js::blankText` = `bi_pdf.blank_text`), SQL review/edit/feedback, `chartConfig`/`chartPanels`/`chartBlock`, `dataTable`, `summaryBlock`, exports. Reused by reports and the dashboard. |
| `js/panel.js` | `dockPanel(el, grid, {key, cssVar, ...})`: the menu and the chat list are resizable (drag the edge, double-click resets), collapse to a rail (peek after 250 ms of pointing), expand, and pin (unpinned = hides when the pointer leaves); size / collapsed / pinned in localStorage `askdata.panel.<key>`; the grid column is a CSS variable (`--nav-w`, `--convs-w`). Not on narrow screens. |
| `js/relationships.js` | Training → Relationships tab: a *Diagram* view (plain SVG, no library: per-component force layout, packed and fitted; drag, pan, zoom; click a table for its joins and `tableAbout` in a side panel beside the diagram (`.kg-wrap` / `aside.kg-side`: collapse, wider, pin - `st.panel`, pinned/wide kept in localStorage `askdata.kgpanel`; a pinned panel keeps the last table on a background click) - structure and definition from `GET /api/graph/{conn}/tables/{name}`: columns, links, dictionary line + per-column meanings parsed by `routers/graph.py::_described`/`_column_notes`, entities, measures, notes) and a *List* view (suggestions, confirmed, rejected, entities), plus the *Where these joins come from* panel. |
| `js/chat.js`, `reports.js`, `training.js`, `connections.js`, `dashboard.js`, `admin.js`, `account.js`, `auth.js`, `help.js` | As named. |
| `help/help.html` + `help/img/` | The manual and its screenshots. |

Front-end conventions: build DOM with `h(tag, attrs, ...children)`; replace content with
`fill(el, ...)`; all server calls through `api(method, path, body)` (adds the CSRF header, handles
401/403); buttons that call the server go through `busy(btn, fn)`. Follow the existing dense style.

Chart rules (deliberate — do not "simplify" them away): identifiers/codes/years are **categories**,
never summed; averages/rates/prices are **averaged**, never totalled; **never a second Y axis** — two
measures >20× apart get one panel each; at most 8 series, fixed colour order, the tail folds into
"Other"; charts aggregate rows that share an X value and say so. The browser (`results.js`) and the
server (`reporting.chart_panels`) implement the same logic — **change both**. Predictive plots are a neutral
spec (`kind`, `labels`, `datasets` with a `role`) drawn by `results.js::plotConfig` in the browser and
`reporting.draw_plot` in PDFs — again, change both.

---

## 5. How work is done here (the method)

This is the part to imitate. The quality comes from the loop, not from any single clever step.

### 5.1 Before writing code
1. **Read the code you will touch**, and the Help section describing it. Do not rely on this file alone.
2. **Separate decisions from implementation.** If a choice is genuinely the owner's — it changes what
   they get, costs them setup, or trades privacy/security for convenience — ask, with 2–4 concrete
   options, a recommendation first, and the trade-off of each in plain words. Ask all such questions
   in one go, then build. Past examples that were rightly asked: how strict "no data to the model" is;
   what a schedule does when it fires; who filters can be assigned to; how the summary should improve.
   If the choice is conventional, make it, and say what you chose in the report.
3. **When the owner asks "how do I…" and the honest answer is "you can't yet"**, say so, explain what
   exists, and offer to build the missing part. Do not answer the question you wish they had asked.
4. **When they report a bug, reproduce it first.** Write a small script that shows the symptom, find
   the actual cause, fix that, and rerun the script. Say what the cause was — and what it was *not*
   (e.g. "a stale menu, not a permissions hole").
5. **Look for the precedent.** "Do it like the CRM's Email senders" meant reading
   `../ovanta_crm/public/js/mail.js` and mirroring its fields, presets and Verify / Send test flow.

### 5.2 Order of work for a feature
Backend and data model → API → **tests for the rule being enforced** → UI → browser check →
**look at the screenshots** → Help + README → full test run → commit → push → report.

Design defaults that have served well:
- Enforce on the server; let the UI merely reflect it.
- Prefer the safe failure: refuse rather than run unfiltered; save the report and record why the email
  failed rather than lose both.
- Reuse the existing mechanism (one guard, one `run_sql`, one `chartBlock`) rather than a parallel one.
- Add the small adjacent thing that makes the feature usable (an email log next to senders; "already
  has access via group X" next to a user) — but not speculative features.
- Explain in the UI at the point of use, in the owner's vocabulary, why something is the way it is.

### 5.3 Verification — non-negotiable
"It should work" is not a result. For every change:

```bash
python -m pytest -q                       # API-level tests, a few seconds
tests/e2e/run.sh                          # browser suites against a fresh instance (see file header)
tests/e2e/run.sh reports                  # one suite: features | reports | groups | predictive | sharing | rephrase | resultsonly | tenancy | graph | combined | bi | accuracy | answers | dashboards | session
T2S_TEST_PG=reader:r3ader@host:5432/shop T2S_TEST_PG_OWNER=writer:wr1ter python -m pytest tests/test_postgres.py
                                          # live Postgres, optional; set up with tests/fixtures/pg_shop.sql
T2S_TEST_META_DB=postgresql+psycopg2://u:p@host/empty_db python -m pytest -q   # the whole suite with AskData's own data in PostgreSQL
T2S_TEST_PG_ADMIN=postgresql+psycopg2://u:p@host/postgres python -m pytest tests/test_install.py   # installer: SQLite -> PostgreSQL copy
```

- `tests/fake_llm.py` is a stand-in model (OpenAI- and Anthropic-shaped endpoints) with canned SQL for
  the sample data; add a rule there when a test needs a particular query.
- Write tests that would fail if the *rule* broke: the filtered user must not see the other region
  through an alias, a sub-query, or a CTE; the shared viewer must get `no_access`, not data; the
  emailed PDF for user A must contain A's numbers and not B's.
- After a UI change, drive it in the browser **and open the screenshots**. Bugs found only this way so
  far: the word "null" rendered on screen, cramped/wrapped tables, unreadable chart text in narrow PDF
  columns, garbled characters in a PDF.
- Open generated PDFs/exports and read them. Check server logs for tracebacks after a browser run.
- If a browser step fails, find out whether the app or the test is wrong before changing either.
- If something could not be verified (a database you have no server for, a real mail provider, the
  real model API, Docker), **say so plainly** in the report and in the README's "what has and has not
  been verified". Never imply coverage you do not have.

### 5.4 Documentation is part of the change
- Update `static/help/help.html` for any behaviour a user or admin can see, and `README.md`'s feature
  table and verification notes.
- Help screenshots are produced by the `tests/e2e/*.js` suites and copied by name into
  `static/help/img/`. Regenerate the ones for screens you changed. Check for drift:
  ```bash
  grep -o 'img/[a-z0-9-]*\.png' static/help/help.html | sort -u | sed 's#img/##' > /tmp/used
  ls static/help/img | sort > /tmp/have; comm -3 /tmp/used /tmp/have     # must print nothing
  ```
- Numbers quoted in Help (limits, defaults) must match the code.

### 5.5 Git
- Work on the branch you were given. Never push elsewhere or open a pull request unless asked.
- One commit per coherent change; the message says what changed and why in plain sentences.
- Do not commit `data/`, caches, or stray screenshots. Clean up test processes you started.
- Push when the work is verified, so the owner's zip link has it.

### 5.6 Reporting back to the owner
Lead with the outcome and how it was verified, in one or two sentences. Then, per request they made,
what now exists and how to use it — in their words, not file names. Then anything they must know:
decisions you made for them, limits, what was not tested. End with the update steps when files
changed (zip link, "keep your `data` folder", whether to reinstall requirements, Ctrl+F5).
Be exact about state: "built and pushed", "written but untested", "not started" are different things.
No filler, no internal identifiers, no claiming more than the checks showed.

---

## 6. Things that will bite you (learned the hard way)

1. **`null` on screen.** `el.append(null)` / `replaceChildren(null)` render the text "null". Use
   `fill()` or pass children through `h()`; for conditional siblings spread an array.
2. **Schema changes.** There is no migration tool. New tables: just add the model. New columns on an
   existing table: add a nullable/defaulted column — `main.upgrade_schema()` issues `ALTER TABLE ADD
   COLUMN` at start-up (no foreign key on such columns; clean up manually). Never rename or drop a
   column or change its meaning; add a new one and migrate in `upgrade_schema`. There is a test that
   upgrades an old-shaped database — extend it.
3. **Label vs value formatting** in `summarize.py`: `_lbl()` for categories/periods, `_fmt()` for
   numbers. Formatting a year with `_fmt` gives "2,024".
4. **Shared test state.** The pytest fixtures are session-scoped: all test modules share one app and
   one database, run alphabetically. Other data models and users exist when your test runs; assert on
   your own objects and delete what you create (filters, senders, groups, restricted flags).
5. **Executing SQL through SQLAlchemy `text()`** treats `:name` as a bind parameter; `run_query`
   escapes single colons. Keep that if you touch it (`'12:30'`, `::time`, `LIKE 'c%'` are tested).
6. **DuckDB sandbox.** Files are loaded into memory, then `enable_external_access=false` and the
   configuration is locked. Do not reorder that.
7. **PDF text.** Browser exports (jsPDF core fonts) are Latin-1 only — text is sanitised. Server PDFs
   use DejaVu from matplotlib's font folder and handle Unicode. In narrow report columns use
   `align="L"` and the smaller chart canvas (`narrow=True`).
8. **Reading positions out of a PDF in tests:** use `pypdfium2`; pypdf's visitor reports wrong
   coordinates for some text.
9. **HTML drag and drop:** `<button>` elements are not draggable in every browser — draggable palette
   items are `div[role=button]`. In Playwright, scroll the target into view before dragging.
10. **Playwright text selectors** match substrings and several elements ("Chart" also matches
    "? Chart help"); prefer `button:text-is("Chart")` or scoped locators.
11. **Syntax-checking front-end modules:** `cp static/js/x.js /tmp/x.mjs && node --check /tmp/x.mjs`.
12. **One browser, one identity.** The session cookie is shared by all tabs. `app.js` re-checks
    `/api/auth/me` on navigation, focus and 403 and rebuilds the shell if the user or role changed.
    To test two users in a browser script, use two browser *contexts*.
13. **Mail servers differ.** STARTTLS is used when the server advertises it; port 465 needs implicit
    TLS; some relays reject AUTH. Map each failure to a sentence a non-technical admin can act on.
14. **The scheduler** runs in a thread of the app process and claims a due report with a conditional
    `UPDATE`, so several instances do not double-send. Keep it idempotent.
15. **Model code.** Before changing `llm.py`, read the current Anthropic SDK guidance available to you
    (parameters and model behaviour change between generations). The answer format is prompt-based JSON
    parsed by `parse_answer`, deliberately provider-neutral; refusals and truncation are handled
    explicitly. Use exact current model IDs; never invent date-suffixed ones.
16. **Windows.** Tell the owner to start with `py -3.14 -m uvicorn …` (stale `uvicorn.exe` launchers
    exist on their PATH) and that installing into a shared Python can disturb other packages.
17. **A chart can exist and still be blank.** The predictive charts were once destroyed by an unrelated
    repaint (`cleanup()` shared between two blocks) while every "canvas exists" check passed. The e2e suite
    now reads pixels (`drawn()` in `tests/e2e/predictive.js`). Assert that something was *drawn*.
18. **Statistics on real data misbehave.** First versions forecast a negative count, flagged 71% of rows
    as anomalies and reused a column name. Run every method on the sample data and *read the numbers*
    (see `test_engine_rules`); prefer honest messages ("no better than a naive guess") over a confident chart.
19. **The suite asks many questions as one user**; `conftest.py` raises the per-minute limit. A sudden
    wave of 429s in tests is that limit.
20. **Element screenshots of a scrolling area are clipped** to what is visible; enlarge the viewport first
    (`shotRun` in `tests/e2e/predictive.js`). Help images for tall answers are crops of those captures.
21. **Big one-line edits to dense JS** are where syntax slips happen. Edit in small, anchored
    replacements, and syntax-check after each file.
22. **Database ids are reused after a delete (SQLite).** Anything stored on disk by id must go with its row: deleting an
    Excel/CSV data model removes its upload folder (`connectors.clear_managed_folder`), and creating one clears any folder
    left behind by older versions - otherwise a new data model, even in another company, would show a deleted one's files.
23. **sqlglot argument names change between versions** (`from` became `from_`). Read `Select` arguments defensively.
24. **Tests that need "a" data model must pick it by name.** The connection list is alphabetical and the samples
    grow (Sample: CRM now sorts first); `connections[0]` silently changes meaning.

---

## 7. State of verification (keep this current)

- Graph in reports: `test_graph_reports.py` (pure Python: component validation, layouts, picture, PDF text) always runs; `test_graph_reports_live.py` and the `neo4j` browser steps (report from History, full screen, PDF / CSV, scheduled email, a row-filtered viewer gets no graph) need `T2S_TEST_NEO4J`. The deck's graph slide was checked by the live test (a picture is on a slide) but not opened in PowerPoint.
- Neo4j predictive demo (bank graph): `test_graph_demo.py` - the question file is valid (always); with `T2S_TEST_NEO4J` + `T2S_TEST_NEO4J_BANK=1` (the server must also hold `sample_data/neo4j/bank_risk_graph.cypher`; it may share a database with the small test graph) syncing creates the demo chat, every statistic is meaningful (forecast beats a naive guess, churn AUC, spend R², the fraud burst and the festive day are found, the device-sharing accounts are flagged). Stand-in model only; the real model writing Cypher plus an `analysis` object is unmeasured. Panels (`panel.js`): browser step in `features`.
- Neo4j (graph) data models: `test_cypherguard.py` (61 refused/allowed statements, pure Python) always runs; `test_neo4j_live.py` and the browser suite `neo4j`
  run only with `T2S_TEST_NEO4J=bolt://host:7687` (a server holding `tests/neo4j_seed.cypher`) and were verified against a real **Neo4j 5.26 Community
  server (embedded, no authentication)**. Findings from that server: a READ transaction refuses CREATE / SET / index / `db.createLabel` (`Neo.ClientError.Statement.AccessMode`)
  **but still runs `LOAD CSV FROM 'file:///…'`** (it read a file from the server's disk), so the guard must refuse LOAD CSV and procedures itself.
  **Not** verified: the owner's Neo4j Desktop 2026.x instance (not reachable from the build environment), authentication, roles / the `reader` role
  (`write_access` falls back to "not reported"), `neo4j+s://` / Aura, Neo4j 2025/2026 specifics, and the quality of Cypher a real model writes (stand-in model only).

- Verified end to end: Excel/CSV data models, PostgreSQL (live, read-only role), all UI flows in a
  headless browser, 2FA, exports, reports (design, live refresh, PDF layout, sharing, schedules),
  email against a local test server, row filters, group access, schema upgrade of an older database.
- **Not** run against live servers: MySQL, SingleStore, SQL Server, Oracle, Snowflake (same SQLAlchemy
  path as Postgres, own drivers).
- AskData's own data in PostgreSQL 16: the whole pytest suite passes (`T2S_TEST_META_DB`), the installer's SQLite → PostgreSQL copy
  (`test_install.py`), and 3 workers with 40 simultaneous questions (no errors). Browser suites run on SQLite only.
- **Not** run against the real services: Anthropic / OpenAI APIs (stand-in servers only), a real
  SMTP provider, Docker image and compose file, Python 3.14 (developed on 3.13).
- Predictive analysis is verified on the sample data with a stand-in model only: whether a real model
  reliably returns a good `analysis` spec and input data set is unmeasured. Statistical methods are
  general-purpose (Holt-Winters / naive, logistic + random forest, ridge, k-means, isolation forest).
- The SAP sample's training has been checked by running its 20 example queries (the trial balance nets to zero); how well a real model answers
  *new* SAP questions with it has not been measured (stand-in model only).
- Combined data models (phase 2): set-up, suggestions, key rules, value check and diagram verified on the bundled samples
  (pytest + `tests/e2e/combined.js`). Suggestion quality on real company data is unmeasured; the value check has not run against a
  live database server; AI ranking of match candidates is not built.
- Asking across data models (phase 3): verified with the stand-in model on the SAP + CRM sample (`tests/test_combined_ask.py`:
  totals against an independent calculation, per-member filters and masking, limits, repair, warnings, edited plans,
  results-only, shared chats, reports/PDF, privacy). Real-model plan quality is unmeasured; plans have only run on file data
  models. Phase 4 (training): plan examples, review-queue fixes, prompt and dashboard verified in `tests/test_combined_training.py`
  and the combined browser suite; the 4 sample plans are run by the tests. Phase 5 (keys between steps): `tests/test_combined_keys.py`
  - correct totals, filters and masking on the source step, limits, placement rules, and hostile values in all seven dialects
  (read back unchanged; DuckDB executes them). Filled steps are re-generated by sqlglot, so vendor-specific SQL in a step that
  receives keys may be rewritten; not run against live non-Postgres servers.
- Industry samples: `test_industry_samples.py` (every verified question runs; key figures per industry against a separate calculation from the CSVs; sample reports open, have 3-5 findings and a PDF; installing again adds nothing) and the `answers` browser step. Stand-in model only.
- Report industries: `test_industries.py` (31 placement examples across the 8 industries, built-ins pass `clean`, chosen/data-model industry, admin change/reset/add/delete, company isolation, roles, sample upgrade) and the `bi` browser step. Placement is word-based and only checked on these examples; real data models with unusual names may land in the catch-all section.
- CFO review (part F): `test_bi_cfo.py` (grouping, no totals over top-N, every table row (`test_report_all_rows.py`; the main-part PDF is now 3-9 pages for the six FMCG answers), 5-8 slide deck, outline = deck, audiences) and the `bi` browser step; decks checked by rendering with LibreOffice only. Page and slide counts are for the six FMCG answers; other selections give different counts.
- AI Powered BI Assistant (steps 1-5): verified with the stand-in model only (pytest `test_bi_*`, browser suite `bi`,
  PDF pages read as images); real-model report quality is unmeasured. Scheduled emails tested against a local SMTP server (`tests/test_bi_schedule.py`); decks checked by rendering with LibreOffice, not opened in PowerPoint.
- Answer first, drill-through, empty values: pytest `test_answer_first.py`, `test_drill.py` (records add up to the figure, filters, masking, hostile values) and browser suite `answers`; drill-through only on single-data-model answers, run on file data models only (not a live database).
- Dashboards: `test_dashboards.py` + browser suite `dashboards` (stand-in model; Chromium drag and drop only). Real-model dashboard planning unmeasured.
- Accuracy tests, measures, answer labels: stand-in model only (`test_evaluation.py`, `test_measures.py`, `test_answer_source.py`,
  browser suite `accuracy`). No real-model accuracy has been measured yet - the owner runs Accuracy tests with their own key.
- Not built: free-form AI-written analysis code (deliberately), per-series forecasts in one question, SSO, scheduled data refresh of file models, report free-form (pixel) positioning,
  group selection in the Data models page's "Access" dialog (groups are set under Admin → Data access).

---

- Graph data models in Training: `routers/graph.py::_view` returns `graph_model` (labels, relationship types, properties from the schema sync) and `kgview.js::schemaModel` draws it; `measures.py` has a Cypher branch (`check_cypher`: one aggregate over `Label.property`, `_cypher_trial` builds the MATCH pattern, `SUGGEST_SYSTEM_CYPHER`); `graphdemo.install_docs` adds the demo's documentation notes. The answer graph (`kgview.js::graphBlock`) opens on the first node and its neighbours (`base`, class `gone`), a click reveals neighbours. Layout checks at several window sizes: `tests/e2e/layout.js`; `test_graph_training.py`.

- Neo4j rules that bite: (1) a read transaction is **not** enough - keep the guard; (2) Cytoscape has no double-click event - `kgview.js` pairs two taps on a node within 400 ms;
  (3) node ids are `elementId()` strings, never the old integer ids; (4) graph answers are supported in AI Powered BI Assistant reports and dashboards (component `graph_chart`, `bi._graph`; `bi_layout._parts` makes it for any answer whose contract has `graph`; `graph_draw.png` draws it for PDF / deck / email; `graphtext.cell` writes node and relationship cells readably in tables, PDF, Excel, CSV; a viewer with row filters gets no graph because `engine._filter` refuses; dashboard filters are skipped for graph sources) but deliberately **not** in the designer Reports (`routers/reports.py`), drill-through, measures or
  accuracy tests (they are SQL-specific) - add the refusal where a new feature picks a data model; (5) row filters cannot be applied to Cypher, so `engine._filter` refuses
  users who have one (never run unfiltered); (7) the PDF of a graph answer prints the graph picture (`kgview.js` `graphPicture` / the open view's `png()`, drawn off-screen in light colours) plus the table, never a chart; (6) masked columns on a graph data model are property names (`engine._guard` refuses a query that names one, `_mask_graph`
  hides it in nodes, relationships and cells).

## 8. Definition of done

- [ ] The request is met as the owner would experience it, not just as an endpoint.
- [ ] No rule in §3 is weakened; new server paths enforce access, filters, guard and audit.
- [ ] `python -m pytest -q` passes, with new tests for the new rule/behaviour.
- [ ] `tests/e2e/run.sh` passes; you looked at the screenshots of what you changed.
- [ ] An existing `data/` folder still starts (schema upgrade considered).
- [ ] Help, README and screenshots match the behaviour.
- [ ] Committed and pushed; test processes stopped; nothing stray in the tree.
- [ ] The report states what was done, what was decided on the owner's behalf, and what was not
      verified.

---

## 9. What this file cannot do

It carries the context, the rules and the method. It does not carry judgement. When something here
conflicts with what you see in the code, trust the code and fix this file. When a request is not
covered, apply §3 and §5: protect the promises, verify for real, and tell the owner the truth about
what you did.
