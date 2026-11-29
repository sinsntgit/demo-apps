# AskData pilot: security and data-handling note

For a pilot customer's finance and IT team. It says where data goes, what the AI model sees, what is stored, who can see what,
and how to delete it. Each control names the automated test that checks it (in `tests/`), so the claims can be verified.
**AskData holds no security certification.** The controls below are what the software does. The hosting (server, HTTPS,
backups) is the customer's or the operator's responsibility and is listed separately.

## 1. Where the data is processed

- AskData runs on a server you choose: your own PC or server, or a cloud machine you control. Queries run from that server
  against your database, or against Excel/CSV files uploaded to it. Results are shown to the person who asked and are never
  sent to the AI provider.
- The only outside service is the **AI model provider** you configure (Anthropic, OpenAI, or a self-hosted model on your own
  network). Email is sent through the mail server you configure.

## 2. What is sent to the AI model, and what is not

| Sent | Never sent |
|---|---|
| The question; table and column names, types and comments; training notes and verified example questions with their SQL approved by your stewards; confirmed join paths and business entity names; the last three questions of the chat with their SQL | Query results, rows, totals or any value from your data |
| For AI reports: question text, column names and meanings, row counts | Masked (hidden) columns, user names, emails, passwords, keys |

Two opt-ins, both off by default and controlled by an administrator:
- sample values of columns an administrator lists;
- small computed totals for AI reports, never rows.

Database error messages sent to the AI for an automatic repair have their literal values removed first.

*Tests:* `test_platform.py::test_ask_runs_sql_and_summarises_locally` records every request the model receives and fails if a
result value or an email address appears. `test_bi_generate.py::test_names_only_the_ai_sees_no_values` and
`::test_with_totals_switched_on_the_ai_sees_figures_but_never_rows` do the same for AI reports.

## 3. Nothing can change your data

- Every statement, whether written by the AI, edited by a person, or stored in a report, is parsed by a SQL parser and must be a
  single read-only SELECT. Changes to data or structure, procedures, file access, locking reads and session changes are refused.
  Edited SQL is checked again before it runs.
- On PostgreSQL, MySQL and Oracle the session is made read-only and verified before every query; if that can't be confirmed, the
  query is refused. Every query is rolled back afterwards. Excel/CSV queries run in a transaction that is always rolled back,
  with file and network access switched off.
- **Test connection** reports whether the database account *could* change data, so you can use a read-only account.
- Refused statements are recorded in the audit log.

*Tests:* `test_readonly.py`: 70 changing statements across all supported databases must be refused, ordinary queries must still
run, and a session that cannot be made read-only is refused. `test_platform.py::test_guard_blocks_everything_else`,
`::test_guard_blocks_model_written_dml_and_repair_loop`, `::test_file_sandbox_cannot_reach_filesystem`.
*Also verified:* on a live PostgreSQL 16 server, an account that owns the tables could not change anything with the check
bypassed (`test_postgres.py`, run on request).

## 4. Who can see what

- **Data-model access:** people see only the data models they or their groups were given.
- **Row filters** (for example "only the North region") are applied on the server to every query: typed questions, edited SQL,
  shared chats, reports, PDFs, PowerPoint, Excel exports and scheduled emails. A filtered person can't get around them through
  aliases, sub-queries or CTEs; SQL that can't be analysed is refused rather than run unfiltered.
- **Masked columns** are never shown, and never sent to the AI.
- **Shared reports and chats** are re-run with each viewer's own access. A scheduled email gives each recipient with an account
  their own figures. People with no access to the data are skipped, not sent an empty report.
- **Results-only people** never receive SQL or code from any screen or export.
- **Companies** on one installation are completely separated.

*Tests:* `test_reports.py::test_filters_are_validated_and_enforced`, `::test_data_model_access_and_filters_by_group`,
`test_platform.py::test_masking_follows_aliases`, `::test_masked_columns`,
`test_results_only.py::test_results_only_account_never_receives_sql_or_code`, `test_tenancy.py::test_companies_are_isolated`,
`test_bi_schedule.py::test_a_scheduled_ai_report_emails_each_person_their_own_figures`,
`test_bi_pilot.py::test_hardening_other_companies_get_nothing_from_the_step_4_endpoints`.

## 5. Sign-in and accounts

- Passwords are hashed with bcrypt, with a password policy and forced change of temporary passwords.
- Two-factor sign-in (authenticator app with recovery codes), which can be made mandatory.
- Sign-in lockout after repeated failures: 5 attempts locks the account for 15 minutes by default.
- Session cookies expire after 12 hours by default.
- A header check protects every change request against cross-site requests.
- Questions are limited to 20 per person per minute by default; queries have a time limit and a row limit, and the person is told
  when either is reached.

*Tests:* `test_platform.py::test_requires_login_and_csrf_header`, `::test_user_lifecycle_and_2fa`, `::test_lockout`.

## 6. What is stored, and where

Everything lives in the installation's `data` folder on your server:
- the settings database (SQLite by default, or your PostgreSQL);
- uploaded Excel/CSV files;
- company logos;
- saved report PDFs.

| Stored | Notes |
|---|---|
| Database passwords, AI model keys, mail passwords, two-factor secrets | **Encrypted** with a key you set (`T2S_SECRET_KEY`); never returned by any screen or API |
| Questions, SQL, timing, cost, feedback | Kept as the history and quality record |
| Query results | Kept with the chat so it can be reopened (an administrator can switch this off with "store results"); reports store queries, not data |
| Audit log | Sign-ins, settings and access changes, queries, refused SQL, exports, report generation, refreshes and sharing |

## 7. Deleting data

- Deleting an Excel/CSV data model removes its uploaded files.
- Deleting a report removes its saved copies.
- Deleting a chat removes its stored results.
- Removing the whole installation means deleting the `data` folder.
- Backups and their retention are under the server operator's control (see 8).

## 8. The operator's responsibilities (not provided by the software)

- HTTPS in front of AskData (a reverse proxy or the hosting platform's certificate).
- Server patching, firewall, and backups of the `data` folder and their retention.
- Keeping `T2S_SECRET_KEY` safe: without it, the stored secrets can't be decrypted.
- Choosing an AI provider whose data terms suit you. For example, a self-hosted model keeps even table names on your network.
- A read-only database account for each connected database.

## 9. Known limits

- The AI's accuracy on your data must be measured: use **Dashboard → Accuracy tests** with your own questions.
- Live database servers other than PostgreSQL (MySQL, SQL Server, Oracle, Snowflake, SingleStore) are supported, but their
  read-only behaviour has been written from their documentation and not tested against a live server.
- Audit-log retention and automatic deletion periods are not yet configurable.
