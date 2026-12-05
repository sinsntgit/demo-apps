# AskData - An AI Powered BI Assistant — text-to-SQL platform

Ask business questions in plain English, get the SQL, the result, a chart and a summary.
Works with **SQL Server, Oracle, Snowflake, SingleStore, MySQL, PostgreSQL**, **Neo4j graph databases** (read-only, with a knowledge-graph view) and **folders of Excel / CSV files**.

The AI model only ever writes SQL. It is given your question, the schema and your training notes —
**never query results**. The SQL is run by this server directly against your source, and the rows go
straight to the browser.

## Quick start

```bash
cd text2sql
pip install -r requirements.txt -r requirements-drivers.txt
python -m uvicorn app.main:app --port 8000
```

Open http://localhost:8000. The first-run admin password is printed in the server log (you must change it
at first sign-in). Sample data models are created so you can try it immediately: **Sample: Retail sales**,
**Sample: FMCG distribution** (an invented Indian distributor in rupees, for the AI report pilot),
**Sample: CRM** (accounts and support tickets for the SAP sample's customers), the combined **Sample: SAP + CRM**,
and **Sample: SAP Sales & Finance** — SAP SD and FI tables (VBAK, VBRK, BKPF, BSEG, KNA1 …) with real SAP
names and fields, invented numbers, and ready-made training (field dictionary, business rules, 20 verified
queries). Five industry samples follow the same pattern, each with training, approved measures, questions to try and a
ready-made executive report: **Sample: Manufacturing**, **Sample: Insurance**, **Sample: Logistics**, **Sample: SaaS** and
**Sample: Healthcare** (all invented, in rupees). See Help → Data models. Then:

1. **Admin → AI models** — add your Anthropic / OpenAI key, or a self-hosted OpenAI-compatible endpoint.
2. **Data models → Connect a data source** — add a database; press **Sync schema**.
3. **Training** — add documentation, question → SQL examples, upload documents.
4. **Ask** — pick the data model and the AI model, ask a question.

Docker: `cp .env.example .env`, set `T2S_SECRET_KEY`, then `docker compose up --build`.

No API key yet? `python -m tests.fake_llm` starts a stand-in model on `http://127.0.0.1:8765/v1` that
answers a few questions about the sample data (add it as a *Self-hosted* model, model ID `fake-1`).

## What it does

| Area | Capability |
|---|---|
| **Data models** | Any number of connections, each with its own schema, training data, access list and privacy settings. Users pick the data model before asking. |
| **Training** | Per data model: schema sync (names, types, keys, comments), business documentation, verified question → SQL examples (add, bulk-import CSV/JSON), uploaded documents (PDF, Word, Excel, Markdown, text), extra DDL. The most relevant items are retrieved for each question. Export as JSON. |
| **Model choice** | Admins register models (Anthropic Claude, OpenAI, self-hosted OpenAI-compatible such as Ollama / vLLM); users choose one per question. Keys are encrypted at rest. |
| **Answers** | Shows the generated SQL and a one-line explanation. Optional *review SQL before running*. Auto-repair when the database rejects the SQL. Clarifying question when the request is ambiguous. |
| **Relationships (metadata graph)** | Per data model: how tables join and which business entities live where - names and keys only, never data. Shown as a diagram (tables and joins; click a table to see its columns, types, keys, links, its definition and column meanings from the field dictionary, the entities, approved measures and notes about it, and its joins) or a list, with a panel that explains what the joins were worked out from. Joins come from database foreign keys and from the joins in approved verified SQL - written as JOIN, USING or in WHERE, with or without table prefixes (confirmed automatically), and from matching key-like column names, ignoring spaces and case (suggestions a steward confirms or rejects; rejected ones are not suggested again). Stewards can add joins, set how many rows are on each side, and add entities with the words people use for them. Confirmed joins and matching entities are given to the AI as *join paths* for each question; for large schemas the tables on those paths are chosen first. Kept up to date after schema syncs and training changes; steward decisions are never overwritten; all changes audited. |
| **Combined data models** | Two to four data models (up to six by setting) side by side, e.g. SAP + CRM, set up by administrators and stewards. Each keeps its own training, access and filters; a person can use one only with access to every data model in it. *Matches* - fields that mean the same thing in different data models - are suggested from names, training descriptions, keys and types, and confirmed by a steward, each with a key rule from a fixed list (strip leading zeros, trim, upper/lower case, digits only, text↔number). An optional value check (off by default, per combined model) compares the values on the server and keeps only percentages and counts - never sent to the AI. Matches appear as orange lines in a diagram across all the data models. A ready-made *Sample: SAP + CRM* has the customer-number match confirmed. **Asking across data models:** the AI writes a plan - one SQL step per data model, each run with that data model's guard, row filters and masking, then a combine query run on the AskData server in a locked DuckDB that can read only the step results, applying the key rules. Row limits per step and per answer (200,000 / 500,000 by default) fail with a message, never an approximate answer; warnings when nothing matched or keys repeat on both sides. One tab per step in the answer, editable; works in shared chats, reports, PDFs, PowerPoint and scheduled emails with each viewer's access. **Training:** verified question → plan examples (from confirmed or corrected answers, the review queue, or added by hand with a test run) and business notes on the combined model's own Training page, given to the AI with each new plan; the dashboard compares right-first-time with single data models and groups failures by reason. The SAP + CRM sample ships with 4 verified plans. **Filtering one data model by another:** a later step can use the values an earlier step returned (`IN ({{s1.sap_no}})`, optionally with a key rule) - run first with the person's filters and masking, inserted as dialect literals and verified by re-reading the SQL, masked columns and backslash values refused, at most 1,000 keys by default, never shown to the AI. |
| **Graph data (Neo4j)** | Connect a Neo4j database (read-only). Ask in words (the AI writes Cypher from the graph schema, never seeing data) or type Cypher. Answers as a knowledge graph, table, chart and summary; click nodes and relationships for every property, select several to compare them and see the relationships between them, expand / collapse a node and its sub-nodes. Masked properties, audit log and the read-only guard apply as everywhere else. Sample graphs: `sample_data/neo4j/` - a small company graph and a bank graph for prediction, churn drivers, segments, forecasts and anomaly detection (syncing it adds a chat with every question answered). |
| **Never changes your data** | Four layers: the read-only SQL check (single SELECT; no DML/DDL, COMMENT/description procedures, GRANT, procedures, locking reads, session changes, or functions with side effects - sequences, locks, `DBMS_*`/`UTL_*`, admin, file access); a read-only database session on PostgreSQL, MySQL and Oracle that is verified before every query (refused if not confirmed) and a rollback after every query, Excel/CSV queries inside an always-rolled-back transaction; **Test connection** reports whether the database account could change data; refused statements are audited (`query.blocked`). |
| **Dashboards** | Reports → 📊 New dashboard. *Describe it*: say what to analyse and pick data models; the AI proposes questions from names, definitions and verified questions (never data); you review them (verified ones answered with their verified SQL, new ones marked "Not yet verified"), then AskData answers them and lays out an Overview page (KPI cards with trend line and icon, charts two per row) and a Details page (tables with in-cell bars). *Build by hand*: drag answers onto a 12-column grid, drag tiles before/after others, ▦ Tidy layout (all KPI cards in one row, charts paired, tables full width), ⅙ (KPI cards) to full widths, "Show as" another visual, pages as tabs, colour themes. Filters (values, Year, date range) linked per data model to a table and column, applied on the server through the data-filter rewrite (follow joins, never widen access), "Not filtered by" tags, Clear all; PDF/PowerPoint/Excel use the chosen filters and print them. *Click to filter*: a bar, donut slice, map country or table row sets the matching filter, or adds a temporary click filter (never saved) found from the schema - including simple renames such as `LAND1 AS country`. *Country map* card (offline Natural Earth outlines; ISO codes, names, aliases). A ready-made *sample dashboard* for every bundled sample. Saved, versioned, shared and scheduled like AI reports. |
| **AI Powered BI Assistant** | Reports → ✨ AI Powered BI Assistant: pick answered questions, choose audience and template, and the AI plans sections and proposes KPI cards, charts and tables (plan, then a versioned specification 1.0, one repair round). Every part is checked (selected answers and existing columns only, charts the data supports, no HTML/scripts/links/SQL) and every figure is computed on the server with the person's access; key figures and points for attention are written by the server; AI sentences whose figures do not match the data are removed. The AI sees names only by default; an admin can let it see small computed totals (never rows). Each generation is audited. History is the query library (tick answers → Generate report). Generated reports are saved under Reports: queries copied on the server from the saver's own answers, re-run for each viewer with their access; key figures recalculated on every open; an editor (reorder, remove, rename, chart types only among those the data supports, formats, edit or regenerate a section) whose changes the server checks; every save is a version, restorable; duplicate, share, print preview; 🕒 Schedule emails it like any report (each recipient with an account gets a PDF made with their own access; a recipient who can see none of its data is skipped and noted; runs kept as saved copies and in the refresh history). ⟳ Refresh re-runs every answer and reports failed questions and columns changed at the source without changing the saved layout; each refresh is kept (📜 Refresh history, audited). ⬇ Export: a server PDF with the viewer's figures (title and period on every page, generated/refreshed time and page numbers in the footer, repeated table headings, no split KPI rows or headings, notes and caveats), PowerPoint (company template or the standard design; KPI cards, a slide per chart with its statements, tables, notes and caveats), Excel with one sheet per question plus an About sheet (no SQL), CSV per question; exports are audited. **Pilot:** the *Sample: FMCG distribution* data model (invented, INR, 15 verified examples) and the *Sales, Profitability and Receivables Review* template; rupee amounts in lakh/crore (₹6.77 Cr; ₹1,23,456.00 in tables) on cards, charts and key figures; anything from a bundled sample is marked illustrative on screen, in the PDF and in Excel; range buckets keep their natural order, differences are never summed, no donut of negative values (plan: `docs/bi_reporting_spec.md`). |
| **Confirm / correct** | *Correct* turns the answer into a verified example. *Edit SQL* → run → *save my correction* teaches the model the right query. *Incorrect* flags it with a note. Analyst feedback can go through a steward approval queue (admin setting). |
| **Predictive** | Opt-in per question (“Use predictive capability”): forecasting, classification / regression, key drivers, segmentation and anomaly detection. The AI model only names the method and columns; the server runs its own tested scikit-learn / statsmodels routines on the query result and shows key figures, charts, result tables, statistical output and the exact Python that ran (feature engineering included). Each part can be shown or hidden. Works in reports and PDFs. |
| **Summary** | Explains the result by its shape (trend, ranking, two-way breakdown, pivot, listing): leaders and shares, highs and lows, change over the period, concentration. Averages, rates and prices are never totalled. Computed on the server. |
| **Output** | Chart (bar, horizontal, stacked, line, area, pie, doughnut, scatter, big numbers) with selectable axes, extra measure and split-by. IDs, codes and years are treated as categories, never summed; two measures on different scales get a panel each; sortable table; locally computed summary. Export **PDF report**, CSV, Excel, chart PNG. |
| **Follow-ups & history** | Suggested follow-up questions; conversations keep context (earlier questions + SQL); chats and results are saved, searchable, renamable and grouped by date. |
| **Companies (multi-tenant)** | One installation, several fully separate companies: users, groups, data models and training, chats, reports, filters, settings, email and audit logs are per company and checked by the server on every request. Platform administrators add / rename / suspend companies, add people of any role to any company, move people between companies (old ties removed, their reports handed to an administrator of the old company with schedules paused, chats left behind), manage their administrators and see usage and AI spend per company (not their data). AI models and email senders can be a company's own or **shared by the platform** with all or selected companies; a company can switch shared ones off; names never clash. Company logo in the menu and on report PDFs. |
| **Results-only users** | Per user (analysts): see results, SQL and code, or **results only**. Enforced by the server — SQL and Python code are left out of answers, shared chats, reports, PDFs and exports for those users. |
| **Reported problems** | Anyone can mark an answer incorrect, choosing what is wrong and saying why (both required). It goes to the steward review queue, where a steward fixes the SQL (tested, then saved as a verified example), adds a business rule, or dismisses it; the user sees the outcome under the answer. |
| **Answer source** | Every answer is labelled, by the server: ✨ AI-written now, ✔ the same SQL as a verified example, ✎ edited by a person, or 🧪 a demo answer from a model an admin marked as a *demo stand-in*. Results-only people see it too. |
| **CFO review (executive layout)** | The report assistant's default layout and the *CFO review* template: answers are grouped by topic, not one part per question - executive summary (3-5 findings computed from the data, incl. concentration; exceptions), sales KPI overview (latest period vs the one before; no totals over "top N" lists), trend and mix, customer and product profitability, receivables and collections, management attention (AI statements as interpretations/hypotheses), definitions and caveats - each answer once with one suitable view, full tables in an appendix. Arranged by the server from the answers' metadata, not by the AI. Audiences (CFO, owner/CEO, sales, operations) choose which topics are in the main part; the rest move to the appendix. Tables show every row of their answer (up to 500; owner's decision, as the Excel export does). PDF: main part only or with the appendix; PowerPoint: 5-8 slides, appendix optional, with a slide preview before download. |
| **Data filters follow linked tables** | A row filter on a table also narrows the tables that refer to it (confirmed or suggested joins, or a column named like its key; never a rejected join; lookups not narrowed), on every path. The filter list shows what each filter also narrows. Statements with figures in AI reports are shown to a reader only when every figure matches their own data. |
| **Editing AI reports** | ＋ Add a KPI card, chart, table, text or heading to any section from an answer in the report or another of your own answers; ✎ Edit… what a part shows; Move to… another section; ＋ Add section; widths and order. KPI cards: keep or remove the period, change, definition, source and notes (per card or all cards; screen, PDF, PowerPoint). Answer pickers have Data model and Chats filters (one or several chats) and “Only answers confirmed as correct”. |
| **Industry samples** | Sample data models for manufacturing, insurance, logistics, SaaS and healthcare (generated by `sample_data/generate_industries.py`, training by `build_industry_training.py`): field dictionary, business notes, 9-10 verified questions each, approved measures with open decisions, questions to try on the Ask page, and a ready-made executive report per industry made at install without any AI model (its answers are not counted on the Dashboard). Installed once per company, also into existing installations. |
| **Questions to try** | The empty Ask page offers questions for the selected data model: a sample's own list, else its latest approved examples (question text only). |
| **Report industries** | Executive reviews are arranged by industry: built-in General business, FMCG / distribution, Manufacturing, Insurance, Logistics, Software / SaaS, Healthcare and Retail, each with its own sections, matching words (what is measured weighs more than the breakdown), readers per section, balance sections where lists may be totalled, and headline key figures. Set per data model (Data models → Edit → Industry) or chosen in the assistant. Admin → Report industries: change a built-in one for the company (Back to built-in undoes it), add your own, see which data models use each; audited. |
| **Answer first** | Each answer opens with its headline and main points, chips for its period and the conditions asked for (✕ asks again without one), data filters and sample data, and "How this was calculated" (data model, freshness, period, conditions asked for and inside the calculation, data filters, definitions and exclusions, rows, source, AI model, answer number) - read from the stored SQL, words only for results-only users. Then the chart/table, then the SQL. Figures of a grouped answer open the records behind them (the answer's own SQL narrowed to the row, run with the viewer's access - guard, data filters, masking; at most 500; never sent to the AI). Zero, blank (—), not applicable (n/a, ratios with nothing to divide by) and hidden (🔒) are shown differently, and blanks are never counted as 0. |
| **Business measures** | Training → Measures: governed KPI definitions per data model. Each has a formula, SQL hint, result columns, unit, grain, date basis, exclusions, owner, how it may be added up (additive / balance / never / ratio) and open business decisions. Every change is a version that waits for approval while the approved one stays in force; retire and restore; optional four-eyes approval. An expression builder lists the fields and the database's functions, checks the SQL expression and can try it on the data (the steward's own filters apply). ✨ Suggest measures: the AI proposes measures for a chosen industry from table/field names, the field dictionary and business notes (never data); each is checked against the real fields and saved only as a draft when ticked. Only approved definitions reach the AI prompt, decide how report figures may be totalled, and are shown under answers, on report KPI cards and in the PDF ("Definitions used"). The FMCG sample ships 11 approved measures with its open decisions (measures added to a sample later carry `added_later` and reach existing installations once). |
| **Accuracy tests** | Stewards ask a question set of a real AI model through the normal pipeline and judge each answer by its result (not SQL text). Question sets: a bundled golden set for the FMCG sample (49 questions: verified with rewordings, credit notes, money on account, bounced cheques, write-offs, proposed for review, follow-ups, vague, unanswerable, hostile) and every data model's verified examples. *Blind* mode hides each question's own example. Pass rates overall, by wording and by category; safety (data unchanged); runs record model, instructions, schema, set and app versions; cost shown; one test at a time per company; demo stand-in runs are labelled. |
| **Rephrase** | ✨ Rephrase next to Ask (and on asked questions) suggests a clearer, self-contained wording before the question is sent: business terms, measure, grouping, period; never adds filters. Small prompt (names, not DDL or SQL — about a sixth of a full question on the SAP sample), an admin-chosen (cheaper) model, plus verified questions found locally for free. Every use is logged; the dashboard shows its cost and whether rephrased questions are answered right first time more often. |
| **Shared chats** | Share a chat with user groups, roles or people — to view, or to view and add questions. Others' answers are re-run with the viewer's own data access and filters; nobody sees rows they may not. Only the owner shares or deletes. |
| **Reports** | Drag-and-drop designer: place results from any number of chats (chart, table, summary each optional), headings, text, dividers and page breaks; set widths (full, ⅔, ½, ⅓) to put objects side by side; header, footer and page numbers. Stores queries, not data: refreshed live for whoever opens it. Live text placeholders. PDF export with the same layout, and **PowerPoint** export laid out to fit (title and section slides, chart beside key points, tables over as many slides as needed) with the company logo — or built on the company's own uploaded .pptx/.potx template. Share with user groups, roles or people (view / edit). Schedule daily / weekdays / weekly / monthly and email the PDF to groups, any number of people and outside addresses — each account holder receives a copy rendered with their own data access. The email subject and message are written per schedule with placeholders (recipient, date, date-time, the period just ended, report title and link, owner, sender, company), with a preview. |
| **Email senders** | Admin → Email senders: one or more mailboxes with provider presets (Titan / GoDaddy, Google, Microsoft 365, Zoho, any SMTP), Verify, Send test, simulation mode, default sender, and an email log. |
| **User groups** | Admin → User groups: named lists of users, used for data-model access, data filters, and sharing and emailing reports. |
| **Data access & filters** | Admin → Data access: enable / disable a data model, open it to all or to selected user groups and users, and add row-level filters (`region = 'North'`, `rep_email = {user_email}`) per user, per group, per role or for everyone. Filters are applied by the server to every query — model-written, hand-edited or in a report. |
| **Help** | Built-in Help page for users, stewards and administrators with screenshots, search and print (`static/help/help.html`). |
| **Security** | TOTP two-factor authentication with recovery codes (optional or enforced org-wide), bcrypt passwords with policy, account lockout, session revocation, roles, per-data-model access, CSRF protection, security headers, full audit log. |
| **Admin** | Users (roles, reset password / 2FA, unlock), AI models, settings (row limit, timeout, rate limit, 2FA enforcement, feedback mode, result retention), audit log with CSV export. |
| **Admin Dashboard** | Success rate, SQL accuracy from user verdicts, auto-corrections, latency, tokens and spend; trends; breakdown by AI model, data model and user; common failures; a drill-down log of every query with its SQL, output and what was sent to the model. |

Roles: **analyst** (ask, own history) · **data steward** (plus training, review queue, dashboard) · **admin** (everything).

## The privacy boundary

`app/engine.py::build_prompt` is the only place content is assembled for the model. It contains:

- table / column names, types, keys and comments for the relevant tables
- approved training items (documentation, examples, document passages)
- earlier questions and SQL from the same conversation
- the new question

Never included: query results, row counts, summaries, chart data or anything from a predictive analysis. Summaries and chart suggestions are
computed on the server (`app/summarize.py`). When a query fails, the database error is scrubbed of literal
values before the model is asked to fix it. A test (`tests/test_platform.py`) records every request the
model receives and asserts that result values are absent.

**Opt-in exception:** per data model, an admin can list specific low-cardinality columns (for example
`orders.status`) whose distinct values (max 20) are added to the schema notes so the model writes correct
filters. It is off by default, audited when enabled, and purged when disabled.

If even schema names must stay on your network, use a self-hosted model.

## Safeguards on the source database

- Every statement — model-written or user-edited — is parsed (`app/sqlguard.py`) and must be a single
  `SELECT`. DML, DDL, multi-statements, `SELECT … INTO`, and file / shell / sleep functions are rejected.
- Sessions are opened read-only where the database supports it, with a statement timeout and a row cap.
- Excel / CSV folders are loaded into an in-memory DuckDB with file-system access switched off.
- Row-level data filters are enforced by rewriting every reference to a filtered table into a filtered
  sub-select (`app/rowfilter.py`); SQL that cannot be analysed is refused for filtered users.
- Masked columns: values are replaced in results, including when reached through aliases or CTEs.
- **Still give the platform a database account with SELECT-only grants on just the schemas it needs.**
  The guard is defence in depth, not a substitute for database permissions.

## Configuration

Environment variables (see `.env.example`):

| Variable | Purpose |
|---|---|
| `T2S_SECRET_KEY` | Signs sessions and encrypts stored credentials. **Set it in production and keep it safe** — losing it makes stored passwords and API keys unreadable. If unset, one is generated in the data directory. |
| `T2S_ADMIN_EMAIL`, `T2S_ADMIN_PASSWORD` | First-run administrator. |
| `T2S_COOKIE_SECURE=1` | Required when served over HTTPS (which production must be). |
| `T2S_DATABASE_URL` | Metadata store, overriding the installer's choice (`python -m app.install`: SQLite or PostgreSQL, with an optional copy of the existing data). SQLite by default; PostgreSQL for many users and several processes (`--workers N`). |
| `T2S_DATA_DIR` | Where SQLite, uploaded data files and the generated secret live. |

Everything else is under **Admin → Settings**.

## Running a trial with outside testers

`tools/create_testers.py` creates accounts for a trial group from a CSV file (email, name, company, role, results_only):
companies that do not exist yet are created with the sample data models, people are added with the role and view you give
them, and each person's one-time password is written to `testers-credentials-<date>.csv`. Run it on the server against the
local address, e.g. `py -3.14 tools\create_testers.py testers.csv --url http://127.0.0.1:8000 --admin you@example.com`;
add `--dry-run` to preview. Re-running it skips people who already exist. Only the Python standard library is used.

## Tests

```bash
pip install -r requirements-dev.txt
python -m pytest
# browser checks against a fresh instance (needs Node + Playwright):
tests/e2e/run.sh
# include live-PostgreSQL checks:
T2S_TEST_PG=user:password@host:5432/dbname python -m pytest
```

## What has and has not been verified

- Multi-company separation is enforced in the server and covered by tests (another company's users, data models,
  training, chats, reports, audit log, models, senders, settings and logo are refused or invisible). The database
  upgrade from a single-company version was tested on SQLite; on a **PostgreSQL metadata store** the step that makes
  names unique per company instead of installation-wide was written but **not run** — back up first.

- Verified end to end: Excel / CSV folders, PostgreSQL (live server, read-only role), all UI flows in a
  browser, 2FA, exports.
- MySQL, SingleStore, SQL Server, Oracle and Snowflake use the same SQLAlchemy code path as PostgreSQL
  with their own drivers and dialect-aware SQL checks, but **have not been run against live servers** —
  test each connection in your environment.
- The Claude and OpenAI integrations were exercised against local stand-in servers that speak the same
  API, not against the real services. In particular, how well a real model recognises a predictive
  question and prepares the right data set for it has not been measured.
- Combined data models: set-up, match suggestions, the value check and the diagram are verified on the bundled samples
  (SAP, CRM, Retail) in tests and a browser. How good the suggestions are on real company data has not been measured,
  and the value check has not been run against a live database server (only file data models).
- Questions across data models are verified with the stand-in model on the SAP + CRM sample (totals checked against a
  separate calculation, filters, masking, limits, shared chats, reports). How often a real Claude model writes a correct
  plan has not been measured; plans have only run on file data models, not on live database servers. How much the
  verified example plans improve a real model is unmeasured; the dashboard comparison shows it on real use.
- Accuracy tests, business measures and answer labels: verified with the stand-in model (pytest `test_evaluation`,
  `test_measures`, `test_answer_source`; browser suite `accuracy`). **The harness has not yet been run with a real Claude model**: run
  Accuracy tests on your installation to get real accuracy figures. The pilot security and data-handling note is
  `docs/pilot_security_note.md`.
- Dashboards: describe-to-build, filters (values, year, date range, follow joins, viewer access, literals only) and exports with
  filters are covered by `tests/test_dashboards.py`; the propose → review → build → edit → save flow, filters on screen and the
  drag-and-drop editor by the `dashboards` browser suite. Only the stand-in model has proposed questions - how well a real model
  plans a dashboard is unmeasured. Drag and drop was driven with Playwright in Chromium only. Click to filter (bar, map country,
  table row; donut by hand), the map card and the sample dashboards are covered by the same test file and browser suite; map
  outlines were checked by eye at 1:110m only (small islands may be missing).
- AI Powered BI Assistant: generation, checks, saved reports, refresh with change reporting, the server PDF and
  the Excel/CSV exports are verified with the stand-in model on the retail sample (pytest, browser suite, and the PDF pages read
  as images). How good the reports a real Claude model writes are has not been measured; the PDF has been checked on reports of
  up to about 4 pages, and the Excel files were read back with openpyxl, not opened in Microsoft Excel.
- FMCG pilot: the six pilot answers are checked against a separate calculation straight from the CSV files (monthly and
  category net sales, top customer's gross profit, declining-margin products, ageing totals and order, overdue balances over
  60 days), all 15 examples run, and the review was generated, saved, exported and read as PDF pages. It was generated with
  the stand-in model: the sections and charts a real Claude model chooses for it have not been seen. Lakh/crore formatting
  was checked in Chromium and Python; other browsers' Indian number formatting has not been checked.
- Read-only guardrails: the SQL check is tested with 70 changing statements across all dialects and the ordinary queries that
  must still pass; on a live PostgreSQL 16 server an account that owns the tables, with the SQL check bypassed, could not
  change data, sequences, structure, descriptions or permissions (read-only session), and Test connection told it apart from a
  read-only account. The MySQL/Oracle read-only sessions and the privilege checks for MySQL, SQL Server and Oracle are written
  from their documentation but not run against live servers; Snowflake privileges are not checked automatically.
- Neo4j: the Cypher read-only guard is tested with 61 refused and allowed statements, and the connector, graph view, expand / collapse, masking and refusals were run against a real Neo4j 5.26 Community server. Not run: Neo4j Desktop 2026, authentication / roles, Aura (`neo4j+s://`). Predictive questions on a graph (the bank demo) were verified with the stand-in model and the statistics on the embedded 5.26 server; what a real model writes for them is unmeasured. Graph answers can be part of AI Powered BI Assistant reports and dashboards (a Graph part, drawn in the browser and as a picture in PDF, PowerPoint and scheduled emails; verified against the same Neo4j 5.26 server with the stand-in model); they are not available in the older designer Reports ("Add to a report"), and dashboard filters do not apply to them.
- Passing keys between steps: the insertion is tested with hostile values in all seven SQL dialects (the values are read back
  unchanged and cannot alter the query) and run end to end on the file data models. It has not run against live MySQL, SQL
  Server, Oracle or Snowflake servers.

## Production notes

- Put it behind HTTPS (reverse proxy) and set `T2S_COOKIE_SECURE=1`.
- Rate limiting and the query thread pool are per process; run one app process per container, scale with
  containers and a shared PostgreSQL metadata store.
- Scheduled reports run in a background thread of the app process; email needs a sender under
  Admin → Email senders. Email delivery was tested against a local test mail server, not a real provider.
- On start-up the app adds any columns a newer version introduced to existing tables (and creates new
  tables), so an existing data folder keeps working after an update. Back it up first all the same.
- Not included: SSO (SAML / OIDC).

## Working on the code

[`CLAUDE.md`](CLAUDE.md) is the handoff guide for developers and AI coding agents: architecture, the rules the
product must never break, how changes are verified, and known pitfalls.
