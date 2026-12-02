import logging
import os
import json
import shutil
from contextlib import asynccontextmanager, contextmanager

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func, select

from . import config, security
from . import connectors as connectors_mod
from .db import Base, SessionLocal, engine
from .models import Connection, LLMModel, TrainingItem, User
from .routers import admin, analytics, auth, bi as bi_router, chat, combined, companies, connections, evaluation as eval_router, graph, industries as industries_router, measures as measures_router, reports, training

log = logging.getLogger("text2sql")
STATIC = config.BASE_DIR / "static"


def upgrade_schema():
    """Lightweight upgrade step: add columns that newer versions introduced to existing tables,
    and carry settings forward. New tables are handled by create_all."""
    from sqlalchemy import inspect, text
    insp = inspect(engine)
    with engine.begin() as con:
        for table in Base.metadata.sorted_tables:
            have = {c["name"] for c in insp.get_columns(table.name)}
            for col in table.columns:
                if col.name not in have:
                    ddl = f'ALTER TABLE {table.name} ADD COLUMN {col.name} {col.type.compile(engine.dialect)}'
                    con.execute(text(ddl))
                    log.info("Schema upgrade: %s", ddl)
    _per_company_names(insp)
    _first_company()
    with SessionLocal() as db:      # the single SMTP setting of earlier versions becomes an email sender
        from .deps import get_settings
        from .models import EmailSender
        cfg = get_settings(db)
        if cfg.get("smtp_host") and cfg.get("smtp_from") and not db.scalar(select(EmailSender.id).limit(1)):
            db.add(EmailSender(label="Default sender", from_email=cfg["smtp_from"], host=cfg["smtp_host"],
                               port=int(cfg.get("smtp_port") or 587), secure=cfg.get("smtp_security") == "ssl",
                               username=cfg.get("smtp_user") or "", password_enc=cfg.get("smtp_password") or "",
                               is_default=True))
            db.commit()


def _per_company_names(insp):
    """Older databases made data-model, group and AI-model names unique for the whole installation.
    Names are now unique per company: rebuild those tables without the old constraint (data kept)."""
    from sqlalchemy import text
    from sqlalchemy.schema import CreateIndex, CreateTable
    for name in ("connections", "user_groups", "llm_models"):
        table = Base.metadata.tables[name]
        old = [u for u in insp.get_unique_constraints(name) if u.get("column_names") == ["name"]]
        old_idx = [i for i in insp.get_indexes(name) if i.get("unique") and i.get("column_names") == ["name"]]
        if engine.dialect.name == "sqlite":     # also UNIQUE written on the column itself (SQLite's automatic indexes)
            with engine.connect() as con:
                for row in con.execute(text(f"PRAGMA index_list({name})")).mappings():
                    cols = [r["name"] for r in con.execute(text(f"PRAGMA index_info('{row['name']}')")).mappings()]
                    if row["unique"] and cols == ["name"]:
                        old.append({"name": row["name"]})
        if not old and not old_idx:
            continue
        log.info("Schema upgrade: names in %s become unique per company", name)
        if engine.dialect.name != "sqlite":         # PostgreSQL & co: drop the constraint, add the per-company one
            with engine.begin() as con:
                for u in old:
                    con.execute(text(f'ALTER TABLE {name} DROP CONSTRAINT IF EXISTS "{u["name"]}"'))
                for i in old_idx:
                    con.execute(text(f'DROP INDEX IF EXISTS "{i["name"]}"'))
                con.execute(text(f'ALTER TABLE {name} ADD CONSTRAINT uq_{name}_company_name UNIQUE (company_id, name)'))
            continue
        cols = ", ".join(c.name for c in table.columns)

        def value(c):           # columns added by an earlier upgrade step are NULL in old rows
            arg = c.default.arg if c.default is not None else None
            if c.nullable or arg is None:
                return c.name
            if callable(arg):
                name_ = getattr(arg, "__name__", "")
                return f"COALESCE({c.name}, '[]')" if name_ == "list" else f"COALESCE({c.name}, '{{}}')" if name_ == "dict" else \
                    f"COALESCE({c.name}, CURRENT_TIMESTAMP)" if name_ == "now" else c.name
            return f"COALESCE({c.name}, {int(arg) if isinstance(arg, bool) else repr(arg)})"
        source = ", ".join(value(c) for c in table.columns)
        ddl = str(CreateTable(table).compile(engine)).replace(f"CREATE TABLE {name} (", f"CREATE TABLE {name}__new (", 1)
        raw = engine.raw_connection()          # SQLite's documented way: copy into a new table, swap names
        try:
            cur = raw.cursor()
            cur.execute("PRAGMA foreign_keys=OFF")
            cur.execute(f"DROP TABLE IF EXISTS {name}__new")
            cur.execute(ddl)
            cur.execute(f"INSERT INTO {name}__new ({cols}) SELECT {source} FROM {name}")
            cur.execute(f"DROP TABLE {name}")
            cur.execute(f"ALTER TABLE {name}__new RENAME TO {name}")
            raw.commit()
            for idx in table.indexes:
                cur.execute(str(CreateIndex(idx).compile(engine)).replace("CREATE INDEX", "CREATE INDEX IF NOT EXISTS", 1))
            raw.commit()
            cur.execute("PRAGMA foreign_keys=ON")
        finally:
            raw.close()


def _first_company():
    """Existing installations: everything becomes the first company; existing administrators manage the platform.
    AI models and email senders become platform items shared with that company."""
    from sqlalchemy import text, update
    from .models import AuditLog, Company, EmailLog, EmailSender, QueryRun, Report, UserGroup
    with SessionLocal() as db:
        if db.scalar(select(Company.id).limit(1)) or not db.scalar(select(User.id).limit(1)):
            return
        c = Company(name="Default company", hidden_models=[], hidden_senders=[])
        db.add(c)
        db.flush()
        for model in (User, Connection, Report, UserGroup, AuditLog, EmailLog):
            db.execute(update(model).where(model.company_id.is_(None)).values(company_id=c.id))
        db.execute(update(User).where(User.role == "admin").values(is_platform_admin=True))
        db.execute(update(User).where(User.is_platform_admin.is_(None)).values(is_platform_admin=False))
        db.execute(text("UPDATE query_runs SET company_id = (SELECT company_id FROM connections WHERE connections.id = query_runs.connection_id) WHERE company_id IS NULL"))
        for model in (LLMModel, EmailSender):
            for item in db.scalars(select(model)):
                item.share_all, item.shared_companies = False, [c.id]
        db.commit()
        log.info("Multi-company upgrade: existing data is now company '%s'", c.name)


@contextmanager
def _startup_lock():
    """One process at a time does the start-up work (tables, first administrator, samples, upgrades). With several app
    processes (uvicorn --workers N) they all start together; without this they raced on a new database and failed.
    PostgreSQL: an advisory lock. SQLite: a lock file in the data folder (a stale one, older than 10 minutes, is taken over)."""
    import time
    from sqlalchemy import text
    if engine.dialect.name == "postgresql":
        with engine.connect() as c:
            c.execute(text("SELECT pg_advisory_lock(727410)"))
            try:
                yield
            finally:
                c.execute(text("SELECT pg_advisory_unlock(727410)"))
                c.commit()
        return
    path = config.DATA_DIR / "startup.lock"
    deadline = time.time() + 900
    while True:
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            break
        except FileExistsError:
            try:
                if time.time() - path.stat().st_mtime > 600:
                    path.unlink(missing_ok=True)
                    continue
            except FileNotFoundError:
                continue
            if time.time() > deadline:
                raise RuntimeError(f"Another AskData process is still starting (lock file {path}). If none is running, delete that file.")
            time.sleep(0.5)
    try:
        yield
    finally:
        os.close(fd)
        path.unlink(missing_ok=True)


def bootstrap():
    """Create tables; on first run add the first company, its platform administrator and sample data models."""
    with _startup_lock():
        _bootstrap()


def _bootstrap():
    Base.metadata.create_all(engine)
    upgrade_schema()
    from .models import Company
    with SessionLocal() as db:
        if not db.scalar(select(User.id).limit(1)):
            _first_run(db)
        first = db.scalar(select(Company.id).order_by(Company.id).limit(1))
    if first:
        add_samples(first)
    set_sample_industries()
    show_all_table_rows()


def show_all_table_rows():
    """Owner: report tables must show every record, as the Excel export does. Executive-layout reports saved before this
    showed 10 rows per table in the main part and 50 in the appendix (the layout's old defaults); once, those tables are
    switched to every row. A row count a person chose in the editor (any other number, or their own tables) is kept."""
    from .models import Report, Setting
    from . import bi
    flag = "upgrade:bi_tables_all_rows"
    with SessionLocal() as db:
        if db.get(Setting, flag):
            return
        changed = 0
        for r in db.scalars(select(Report).where(Report.kind == "bi")):
            spec = r.spec or {}
            if spec.get("layout") != "executive":
                continue
            new = json.loads(json.dumps(spec))
            for sec in new.get("sections", []):
                if sec.get("description") == "Rankings are short lists; the full lists are in the appendix.":
                    sec["description"] = "Rankings and statements by customer, product or account."
                for c in sec.get("components", []):
                    d = c.get("data") or {}
                    cid = str(c.get("component_id", ""))
                    if c.get("type") == "table" and ((cid.startswith("x_table_") and d.get("max_rows") == 10) or
                                                     (cid.startswith("x_detail_") and d.get("max_rows") == 50)):
                        d["max_rows"] = bi.MAX_TABLE_ROWS
                        changed += 1
            if new != spec:
                r.spec = new
        db.add(Setting(key=flag, value={"v": True, "tables": changed}))
        db.commit()
        if changed:
            log.info("Report tables now show every row: %d table(s) updated", changed)


SAMPLE_INDUSTRIES = {"Sample: FMCG distribution": "distribution", "Sample: Retail sales": "retail"}
INDUSTRY_SAMPLES = ("manufacturing_training.json", "insurance_training.json", "logistics_training.json", "saas_training.json",
                    "healthcare_training.json")


def add_sample_report(spec_file: str, company_id: int):
    """A ready-made executive report for an industry sample (its "sample_report" block): the sample's report questions are
    answered with their verified SQL in a chat of the company's first administrator, then arranged for the industry and saved as
    an AI-assistant report - without calling any AI model, so it works before one is set up. Once per company; a deleted
    report does not come back."""
    import json
    from . import bi, bi_ai, bi_layout, engine, industries
    from .deps import get_settings
    from .models import Conversation, QueryRun, Report, Setting, User
    from .routers.analytics import SAMPLE_LABEL
    from .routers.bi import _remember_columns, _store_version
    spec = json.loads((config.BASE_DIR / "sample_data" / spec_file).read_text(encoding="utf-8"))
    rep = spec.get("sample_report")
    if not rep:
        return
    flag = _sample_flag("report:" + spec_file, company_id)
    with SessionLocal() as db:
        if db.get(Setting, flag):
            return
        conn = db.scalar(select(Connection).where(Connection.company_id == company_id, Connection.name == spec["name"]))
        owner = db.scalar(select(User).where(User.company_id == company_id, User.role == "admin", User.is_active.is_(True)).order_by(User.id))
        if conn is None or not conn.schema_json or owner is None:
            return                                       # not there (yet): try again on the next start
        sql_of = {e["question"]: e["sql"] for e in spec["examples"]}
        cfg = get_settings(db, company_id)
        conv = Conversation(user_id=owner.id, connection_id=conn.id, title=f"{rep['title']} - sample questions")
        db.add(conv)
        db.flush()
        contracts, data, sources = {}, {}, {}
        try:
            for q in spec["pilot_questions"]:
                res = engine.run_sql(db, conn, sql_of[q], cfg, owner)
                run = QueryRun(conversation_id=conv.id, user_id=owner.id, connection_id=conn.id, company_id=company_id,
                               model_label=SAMPLE_LABEL, question=q, generated_sql=sql_of[q], final_sql=sql_of[q],
                               explanation="Answered with the sample's verified SQL.", attempts=1)
                engine._finish(run, res, {**cfg, "store_results": False}, None)
                db.add(run)
                db.flush()
                run.context = {"source": engine.answer_source(db, conn, run)}
                rid = f"r{run.id}"
                contracts[rid] = bi.contract(db, run, conn, res["columns"], res["rows"], res["truncated"], True, len(res.get("filters") or []))
                data[rid] = {"columns": res["columns"], "rows": res["rows"], "meta": contracts[rid]["columns"]}
                sources[rid] = {"run_id": run.id, "connection_id": conn.id, "question": q, "sql": sql_of[q], "plan": None}
            base = {"schema_version": bi.SPEC_VERSION, "title": rep["title"], "description": f"Sample report on {spec['name']} - invented data.",
                    "audience": rep.get("audience", ""), "source_result_ids": list(contracts), "sections": []}
            ind = industries.get(db, company_id, conn.industry)
            out, errors, _ = bi.validate(bi_layout.executive(base, contracts, rep.get("audience", ""), ind), contracts)
            out = bi_ai.computed_narrative(out, contracts, data, bi.resolve(out, data))
            out, errors2, _ = bi.validate(out, contracts)
            if errors or errors2:
                raise RuntimeError("; ".join((errors + errors2)[:3]))
        except Exception as e:                           # never block start-up because of a sample
            db.rollback()
            log.warning("Sample report for %s was not made: %s", spec["name"], e)
            db.add(Setting(key=flag, value={"v": False, "error": str(e)[:300]}))
            db.commit()
            return
        _remember_columns(sources, contracts)
        r = Report(company_id=company_id, owner_id=owner.id, title=out["title"][:300], description=out.get("description", ""),
                   components=[], kind="bi", sources=sources, version=0)
        db.add(r)
        db.flush()
        _store_version(db, owner, r, out, "Sample report, made from the sample's verified questions")
        db.add(Setting(key=flag, value={"v": True, "report_id": r.id}))
        db.commit()
        log.info("Added sample report %s to company #%s", r.title, company_id)


def add_sample_dashboards(company_id: int):
    """A ready-made dashboard for each bundled sample (sample_data/sample_dashboards.json), so a new installation has one
    to look at and an updated one gets them too. Once per company and sample; a deleted dashboard does not come back."""
    import json
    path = config.BASE_DIR / "sample_data" / "sample_dashboards.json"
    if not path.is_file():
        return
    for d in json.loads(path.read_text(encoding="utf-8"))["dashboards"]:
        try:
            add_sample_dashboard(d, company_id)
        except Exception as e:                           # never block start-up because of a sample
            log.warning("Sample dashboard %s was not made: %s", d.get("title"), e)


def _pilot_questions(name: str) -> list[str]:
    import json
    for f in sorted((config.BASE_DIR / "sample_data").glob("*_training.json")):
        spec = json.loads(f.read_text(encoding="utf-8"))
        if spec.get("name") == name:
            return spec.get("pilot_questions") or []
    return []


def add_sample_dashboard(d: dict, company_id: int):
    """One sample dashboard: its questions are answered with verified SQL (from the sample's training, or the checked SQL in
    the file, which is then added to the sample's verified questions) in a chat of the company's first administrator, laid
    out like "Build it by hand" lays out answers (with suggested filters) and saved as a dashboard - no AI model is called."""
    from .models import Conversation, QueryRun, Report, Setting, User
    from .deps import get_settings
    from .routers import bi as bi_router
    from .routers.analytics import SAMPLE_LABEL
    from . import engine
    flag = _sample_flag("dashboard:" + d["data_model"], company_id)
    with SessionLocal() as db:
        if db.get(Setting, flag):
            return
        conn = db.scalar(select(Connection).where(Connection.company_id == company_id, Connection.name == d["data_model"]))
        owner = db.scalar(select(User).where(User.company_id == company_id, User.role == "admin", User.is_active.is_(True)).order_by(User.id))
        if conn is None or not conn.schema_json or owner is None or not conn.is_active:
            return                                       # not there (yet): try again on the next start
        items = d.get("questions") or [{"question": q} for q in _pilot_questions(d["data_model"])]
        verified = {(t.question or "").strip().lower(): t.sql for t in engine._approved(db, conn.id, "sql_pair")}
        cfg = get_settings(db, company_id)
        conv = Conversation(user_id=owner.id, connection_id=conn.id, title=f"{d['title']} - sample questions")
        db.add(conv)
        db.flush()
        ids, visuals, skipped = [], {}, []
        for it in items:
            q = it["question"]
            sql = verified.get(q.strip().lower()) or it.get("sql")
            if not sql:
                skipped.append(q)
                continue
            try:
                res = engine.run_sql(db, conn, sql, cfg, owner)
            except Exception as e:
                skipped.append(f"{q} ({e})")
                continue
            if q.strip().lower() not in verified:        # the file's own checked SQL becomes a verified question of the sample
                db.add(TrainingItem(connection_id=conn.id, kind="sql_pair", question=q, sql=sql))
                verified[q.strip().lower()] = sql
            run = QueryRun(conversation_id=conv.id, user_id=owner.id, connection_id=conn.id, company_id=company_id,
                           model_label=SAMPLE_LABEL, question=q, generated_sql=sql, final_sql=sql,
                           explanation="Answered with the sample's verified SQL.", attempts=1)
            engine._finish(run, res, {**cfg, "store_results": False}, None)
            db.add(run)
            db.flush()
            run.context = {"source": engine.answer_source(db, conn, run)}
            ids.append(f"r{run.id}")
            if it.get("visual"):
                visuals[f"r{run.id}"] = it["visual"]
        if len(ids) < 2:
            db.rollback()
            db.add(Setting(key=flag, value={"v": False, "error": "; ".join(skipped)[:300]}))
            db.commit()
            log.warning("Sample dashboard %s was not made: %s", d["title"], "; ".join(skipped)[:300])
            return
        db.flush()
        draft = bi_router._draft(db, owner, bi_router.DashboardIn(result_ids=ids, title=d["title"], theme=d.get("theme", "ocean")), visuals)
        if draft["errors"]:
            raise RuntimeError("; ".join(draft["errors"][:3]))
        spec = {**draft["spec"], "description": f"Sample dashboard on {conn.name} - invented data."}
        sources = bi_router._sources_from_runs(db, owner, ids)
        contracts, _, problems = bi_router.gather_sources(db, owner, sources)
        if problems:
            raise RuntimeError(problems[0]["message"])
        bi_router._remember_columns(sources, contracts)
        r = Report(company_id=company_id, owner_id=owner.id, title=spec["title"][:300], description=spec["description"],
                   components=[], kind="bi", sources=sources, version=0)
        db.add(r)
        db.flush()
        bi_router._store_version(db, owner, r, spec, "Sample dashboard, made from the sample's verified questions")
        db.add(Setting(key=flag, value={"v": True, "report_id": r.id, "skipped": skipped}))
        db.commit()
        log.info("Added sample dashboard %s to company #%s", r.title, company_id)


def set_sample_industries():
    """Report industries for the bundled samples of installations made before industries existed: once, only where none is set."""
    from .models import Setting
    flag = "sample_industries:v1"
    with SessionLocal() as db:
        if db.get(Setting, flag):
            return
        for c in db.scalars(select(Connection).where(Connection.name.in_(list(SAMPLE_INDUSTRIES)), Connection.industry.is_(None))):
            c.industry = SAMPLE_INDUSTRIES[c.name]
        db.add(Setting(key=flag, value={"v": True}))
        db.commit()


def add_samples(company_id: int):
    """The bundled samples a company gets (each once - a deleted sample does not come back): SAP, CRM, the
    combined SAP + CRM model with its customer-number match confirmed, and the FMCG distribution sample (illustrative, INR)
    for the AI Powered BI Assistant's pilot report."""
    add_sample_model("sap_training.json", company_id)
    add_sample_additions("sap_training.json", company_id)
    add_sample_model("fmcg_training.json", company_id)
    upgrade_sample_data("fmcg_training.json", company_id)
    add_sample_graph("fmcg_training.json", company_id)
    add_sample_measures("fmcg_training.json", company_id)
    add_sample_model("crm_training.json", company_id)
    add_combined_sample(company_id)
    add_combined_training(company_id)
    for f in INDUSTRY_SAMPLES:                            # the industry samples: data, training, measures and a sample report
        add_sample_model(f, company_id)
        add_sample_measures(f, company_id)
        add_sample_report(f, company_id)
    add_predictive_examples(company_id)
    add_sample_dashboards(company_id)


def add_predictive_examples(company_id: int):
    """Verified predictive questions for the bundled samples (sample_data/predictive_examples.json: forecast, classification,
    regression, clustering, anomaly - each checked on its data) - once per company and file version, into each installed sample
    that does not have the question yet, so new and existing installations get them. Asked with "Use predictive capability"."""
    from .models import Setting
    path = config.BASE_DIR / "sample_data" / "predictive_examples.json"
    if not path.is_file():
        return
    spec = json.loads(path.read_text(encoding="utf-8"))
    flag = _sample_flag(f"predictive_examples:v{spec.get('version', 1)}", company_id)
    with SessionLocal() as db:
        if db.get(Setting, flag):
            return
        added = 0
        for name, examples in spec.get("samples", {}).items():
            conn = db.scalar(select(Connection).where(Connection.company_id == company_id, Connection.name == name,
                                                      Connection.db_type == "files"))
            if conn is None:
                continue                                 # not installed, or deleted by the company's admin
            have = {(q or "").strip().lower() for q in db.scalars(select(TrainingItem.question).where(
                TrainingItem.connection_id == conn.id, TrainingItem.kind == "sql_pair"))}
            for e in examples:
                if e["question"].strip().lower() not in have:
                    db.add(TrainingItem(connection_id=conn.id, kind="sql_pair", question=e["question"], sql=e["sql"],
                                        content=json.dumps(e["analysis"])))
                    added += 1
        db.add(Setting(key=flag, value={"v": True, "added": added}))
        db.commit()
        if added:
            log.info("Added %d predictive example(s) to the samples of company #%s", added, company_id)



def add_sample_additions(spec_file: str, company_id: int):
    """Training added to a bundled sample after it was first released (items marked `added_in` in its spec, e.g. the SAP
    sample's trial balance) - once per company, so installations that already have the sample get them too. Only into the
    sample data model itself, and only items whose question / title it does not have yet; nothing is changed or removed."""
    import json
    from .models import Setting
    spec_path = config.BASE_DIR / "sample_data" / spec_file
    if not spec_path.is_file():
        return
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    newest = max([i.get("added_in", 1) for i in spec.get("documentation", []) + spec.get("examples", [])] or [1])
    if newest < 2:
        return
    flag = _sample_flag(f"{spec_file}:additions:v{newest}", company_id)
    with SessionLocal() as db:
        if db.get(Setting, flag):
            return
        conn = db.scalar(select(Connection).where(Connection.company_id == company_id, Connection.name == spec["name"],
                                                  Connection.db_type == "files"))
        if conn is None:
            return                                       # not installed (yet), or deleted by the company's admin
        have = db.scalars(select(TrainingItem).where(TrainingItem.connection_id == conn.id)).all()
        titles = {t.title for t in have if t.kind == "documentation"}
        questions = {(t.question or "").strip().lower() for t in have if t.kind == "sql_pair"}
        added = 0
        for d in spec.get("documentation", []):
            if d.get("added_in", 1) >= 2 and d["title"] not in titles:
                db.add(TrainingItem(connection_id=conn.id, kind="documentation", title=d["title"], content=d["content"]))
                added += 1
        for e in spec.get("examples", []):
            if e.get("added_in", 1) >= 2 and e["question"].strip().lower() not in questions:
                db.add(TrainingItem(connection_id=conn.id, kind="sql_pair", question=e["question"], sql=e["sql"],
                                    content=json.dumps(e["analysis"]) if e.get("analysis") else ""))
                added += 1
        db.add(Setting(key=flag, value={"v": True}))
        db.commit()
        if added:
            log.info("Added %d new training item(s) to %s for company #%s", added, spec["name"], company_id)

COMBINED_SAMPLE = "Sample: SAP + CRM"


def add_combined_training(company_id: int):
    """Verified example plans and business notes for the combined sample (sample_data/combined_training.json) - once per
    company, also for installations that got the combined sample before it had training."""
    import json
    from .models import Setting, TrainingItem
    flag = _sample_flag("combined_training", company_id)
    with SessionLocal() as db:
        if db.get(Setting, flag):
            return
        comb = db.scalar(select(Connection).where(Connection.company_id == company_id, Connection.name == COMBINED_SAMPLE,
                                                  Connection.db_type == "combined"))
        if comb is None:
            return                                   # not (yet) there - e.g. the SAP or CRM sample was deleted
        spec = json.load(open(config.BASE_DIR / "sample_data" / "combined_training.json", encoding="utf-8"))
        from . import planner
        names = {a: c.name for a, c in planner.members_by_alias(db, comb).items()}
        for d in spec["documentation"]:
            db.add(TrainingItem(connection_id=comb.id, kind="documentation", title=d["title"], content=d["content"],
                                source="manual", status="approved"))
        for e in spec["examples"]:
            db.add(TrainingItem(connection_id=comb.id, kind="sql_pair", question=e["question"], plan=e["plan"],
                                sql=planner.text(e["plan"], names), source="manual", status="approved"))
        db.add(Setting(key=flag, value={"v": True}))
        db.commit()
        log.info("Added training to the combined sample of company #%s", company_id)


V1_FILES = {"fmcg_training.json": {"customers.csv", "products.csv", "invoices.csv", "invoice_lines.csv", "payments.csv"}}


def upgrade_sample_data(spec_file: str, company_id: int):
    """Once per company: bring an installed sample up to the file's `data_version` (FMCG version 2: credit and debit notes,
    receipts and allocations, bounced cheques, money on account, write-offs, cancelled invoices).

    Copies the new data files - only into a sample folder that still holds exactly the first version's files - and re-reads the
    tables; then replaces training and measures only where they are unchanged: an example, note or dictionary whose text is
    still the one the file says it `replaces`, and an approved measure whose fields are still the ones it replaces (it becomes a
    new approved version). New examples and notes (`added_later`) are added unless one with the same question or title exists.
    Anything a steward changed is left as it is and logged. Later starts do nothing."""
    import json
    from . import connectors, measures
    from .db import now
    from .models import BusinessMeasure, Setting
    from .routers.training import norm_question
    spec = json.loads((config.BASE_DIR / "sample_data" / spec_file).read_text(encoding="utf-8"))
    version = spec.get("data_version", 1)
    if version < 2:
        return
    flag = _sample_flag(f"data_v{version}:{spec_file}", company_id)
    with SessionLocal() as db:
        if db.get(Setting, flag):
            return
        conn = db.scalar(select(Connection).where(Connection.company_id == company_id, Connection.name == spec["name"], Connection.db_type == "files"))
        if conn is None:
            return                                         # not installed (yet), or deleted: add_sample_model handles a new install
        folder = config.FILES_DIR / str(conn.id)
        have = {p.name for p in folder.iterdir() if p.is_file()} if folder.is_dir() else set()
        kept = []
        if have == V1_FILES.get(spec_file):
            for f in (config.BASE_DIR / "sample_data" / spec["folder"]).glob("*.csv"):
                shutil.copy(f, folder / f.name)
            conn.schema_json = connectors.introspect(conn, {})
            conn.schema_synced_at = now()
            conn.description = spec["description"]
            pairs = {norm_question(t.question): t for t in db.scalars(select(TrainingItem).where(
                TrainingItem.connection_id == conn.id, TrainingItem.kind == "sql_pair"))}
            for e in spec["examples"]:
                t = pairs.get(norm_question(e["question"]))
                if e.get("replaces") and t is not None:
                    if t.sql == e["replaces"]:
                        t.sql, t.updated_at = e["sql"], now()
                    else:
                        kept.append(f"example “{e['question']}”")
                elif e.get("added_later") and t is None:
                    db.add(TrainingItem(connection_id=conn.id, kind="sql_pair", question=e["question"], sql=e["sql"]))
            for kind, items, key in (("documentation", spec["documentation"], "title"), ("ddl", spec.get("dictionary", []), "title")):
                rows = {t.title: t for t in db.scalars(select(TrainingItem).where(TrainingItem.connection_id == conn.id, TrainingItem.kind == kind))}
                for d in items:
                    t = rows.get(d[key])
                    if d.get("replaces") and t is not None:
                        if t.content == d["replaces"]:
                            t.content, t.updated_at = d["content"], now()
                        else:
                            kept.append(f"note “{d['title']}”")
                    elif d.get("added_later") and t is None:
                        db.add(TrainingItem(connection_id=conn.id, kind=kind, title=d["title"], content=d["content"]))
            for raw in spec.get("measures", []):
                old = raw.get("replaces")
                m = db.scalar(select(BusinessMeasure).where(BusinessMeasure.connection_id == conn.id, BusinessMeasure.key == raw["key"]))
                if not old or m is None:
                    continue
                if m.status == "approved" and all(getattr(m, k) == v for k, v in old.items()):
                    for k, v in measures.clean(raw).items():
                        setattr(m, k, v)
                    m.version += 1
                    m.updated_at = now()
                    measures.record(db, m, "saved", None, f"sample data version {version}")
                    measures.approve(db, m, None, f"sample data version {version}")
                else:
                    kept.append(f"measure “{raw['key']}”")
            log.info("Upgraded %s of company #%s to data version %s%s", spec["name"], company_id, version,
                     ("; left as changed by a steward: " + ", ".join(kept)) if kept else "")
        db.add(Setting(key=flag, value={"v": True}))
        db.commit()
    if have == V1_FILES.get(spec_file):
        try:
            from . import graph
            with SessionLocal() as db:
                graph.refresh(db, db.get(Connection, conn.id))
        except Exception:
            log.exception("graph rebuild after the sample upgrade failed")


def add_sample_measures(spec_file: str, company_id: int):
    """A sample's business measures (the "measures" block of its training file), approved as shipped, with their open business
    decisions recorded. Once per company, also for installations that already had the sample. A measure added to the file later
    carries "added_later": it gets its own once-only marker, so existing installations receive it and a retired or deleted one
    does not come back."""
    import json
    from . import measures
    from .models import BusinessMeasure, Setting
    spec = json.loads((config.BASE_DIR / "sample_data" / spec_file).read_text(encoding="utf-8"))
    if "measures" not in spec:
        return
    flag = _sample_flag("measures:" + spec_file, company_id)
    with SessionLocal() as db:
        first_time = db.get(Setting, flag) is None
        todo = [m for m in spec["measures"] if first_time or
                (m.get("added_later") and db.get(Setting, _sample_flag(f"measures:{spec_file}:{m['key']}", company_id)) is None)]
        if not todo:
            return
        conn = db.scalar(select(Connection).where(Connection.company_id == company_id, Connection.name == spec["name"]))
        if conn is None:
            return
        for raw in todo:
            if raw.get("added_later"):
                db.add(Setting(key=_sample_flag(f"measures:{spec_file}:{raw['key']}", company_id), value={"v": True}))
            if db.scalar(select(BusinessMeasure.id).where(BusinessMeasure.connection_id == conn.id, BusinessMeasure.key == raw["key"])):
                continue
            m = BusinessMeasure(company_id=company_id, connection_id=conn.id, version=1, **measures.clean(raw))
            db.add(m)
            db.flush()
            measures.record(db, m, "saved", None, "bundled with the sample")
            measures.approve(db, m, None, "bundled with the sample")
        if first_time:
            db.add(Setting(key=flag, value={"v": True}))
        db.commit()
        log.info("Added %d business measure(s) of %s to company #%s", len(todo), spec["name"], company_id)


def add_sample_graph(spec_file: str, company_id: int):
    """A sample's relationship decisions and business entities (the "graph" block of its training file): joins a steward
    would confirm or reject, and entities with their synonyms. Once per company, also for installations that already had
    the sample; a sample the company deleted is left alone."""
    import json
    from .db import now
    from .models import GraphBinding, GraphEdge, GraphEntity, Setting
    spec = json.loads((config.BASE_DIR / "sample_data" / spec_file).read_text(encoding="utf-8"))
    if "graph" not in spec:
        return
    flag = _sample_flag("graph:" + spec_file, company_id)
    with SessionLocal() as db:
        if db.get(Setting, flag):
            return
        conn = db.scalar(select(Connection).where(Connection.company_id == company_id, Connection.name == spec["name"]))
        if conn is None or not conn.schema_json:
            return                                       # not there (yet): try again on the next start
        from . import graph
        graph.rebuild(db, conn)
        edges = list(db.scalars(select(GraphEdge).where(GraphEdge.left_connection_id == conn.id, GraphEdge.right_connection_id == conn.id)))

        def find(e):
            want = {(e["left_table"].lower(), tuple(c.lower() for c in e["left_columns"])),
                    (e["right_table"].lower(), tuple(c.lower() for c in e["right_columns"]))}
            return next((x for x in edges if {(x.left_table.lower(), tuple(c.lower() for c in x.left_columns)),
                                              (x.right_table.lower(), tuple(c.lower() for c in x.right_columns))} == want), None)
        for status, items in (("confirmed", spec["graph"].get("confirm", [])), ("rejected", spec["graph"].get("reject", []))):
            for e in items:
                row = find(e)
                if row is None:
                    row = GraphEdge(company_id=company_id, left_connection_id=conn.id, right_connection_id=conn.id, kind="join",
                                    left_table=e["left_table"], left_columns=e["left_columns"], right_table=e["right_table"],
                                    right_columns=e["right_columns"])
                    db.add(row)
                    edges.append(row)
                row.origin, row.status, row.confidence, row.decided_at = "steward", status, 1.0, now()
                row.cardinality = e.get("cardinality", row.cardinality or "")
                row.evidence = [e["evidence"]]
        for e in spec["graph"].get("entities", []):
            ent = db.scalar(select(GraphEntity).where(GraphEntity.company_id == company_id, func.lower(GraphEntity.name) == e["name"].lower()))
            if ent is None:
                ent = GraphEntity(company_id=company_id, name=e["name"], synonyms=e["synonyms"], description=e["description"])
                db.add(ent)
                db.flush()
            if not db.scalar(select(GraphBinding.id).where(GraphBinding.entity_id == ent.id, GraphBinding.connection_id == conn.id)):
                db.add(GraphBinding(company_id=company_id, entity_id=ent.id, connection_id=conn.id, table_name=e["table"],
                                    key_columns=e["keys"], source_of_truth=True))
        conn.graph_signature = graph.signature(db, conn)
        db.add(Setting(key=flag, value={"v": True}))
        db.commit()
        log.info("Added the relationships and entities of %s to company #%s", spec["name"], company_id)


def add_combined_sample(company_id: int):
    """A ready-made combined data model of the SAP and CRM samples. The match CRM accounts.sap_no = SAP kna1.KUNNR is
    confirmed with the 'strip leading zeros' rule; other suggestions are left for a steward to look at."""
    from .db import now
    from .models import CombinedMember, GraphEdge, Setting
    flag = _sample_flag("combined_sap_crm", company_id)
    with SessionLocal() as db:
        if db.get(Setting, flag):
            return
        by_name = {c.name: c for c in db.scalars(select(Connection).where(Connection.company_id == company_id))}
        sap, crm = by_name.get("Sample: SAP Sales & Finance"), by_name.get("Sample: CRM")
        if COMBINED_SAMPLE in by_name or not sap or not crm or not sap.schema_json or not crm.schema_json:
            if COMBINED_SAMPLE in by_name or (sap is None and crm is None):
                db.add(Setting(key=flag, value={"v": True}))
                db.commit()
            return
        comb = Connection(company_id=company_id, name=COMBINED_SAMPLE, db_type="combined", config_enc=security.encrypt_json({"overlap_check": True}),
                          description="The SAP sample and the CRM sample together: CRM accounts are SAP customers, matched on the customer number "
                                      "with SAP's leading zeros removed.")
        db.add(comb)
        db.flush()
        db.add(CombinedMember(company_id=company_id, combined_id=comb.id, member_id=sap.id, alias="sap", position=0))
        db.add(CombinedMember(company_id=company_id, combined_id=comb.id, member_id=crm.id, alias="crm", position=1))
        db.add(GraphEdge(company_id=company_id, left_connection_id=sap.id, left_table="kna1", left_columns=["KUNNR"], right_connection_id=crm.id,
                         right_table="accounts", right_columns=["sap_no"], kind="match", cardinality="1:1", normalisation="strip_zeros",
                         origin="steward", status="confirmed", confidence=1.0, decided_at=now(),
                         evidence=["Confirmed in the bundled sample: CRM keeps the SAP customer number without its leading zeros"]))
        db.add(Setting(key=flag, value={"v": True}))
        db.commit()
        try:                                      # the other suggestions, from names and descriptions only
            from . import config as cfgmod, matching
            matching.find(db, comb, None, {**cfgmod.DEFAULT_SETTINGS}, check_values=False)
            db.commit()
        except Exception as e:                    # a convenience, never a start-up blocker
            log.warning("Suggestions for the combined sample could not be made: %s", e)
            db.rollback()
        log.info("Added the combined sample to company #%s", company_id)


def _sample_flag(spec_file: str, company_id: int) -> str:
    """'Already added' marker. The first company keeps the marker of single-company versions."""
    from .models import Company
    with SessionLocal() as db:
        first = db.scalar(select(Company.id).order_by(Company.id).limit(1))
    return "sample_added:" + spec_file + ("" if company_id == first else f":{company_id}")


def add_sample_model(spec_file: str, company_id: int):
    """Add a bundled sample data model with its training to one company - once, so a sample the
    company's admin deleted does not come back. Runs on new and on existing installations (after an update)."""
    import json
    from .db import now
    from .models import Setting
    spec_path = config.BASE_DIR / "sample_data" / spec_file
    flag = _sample_flag(spec_file, company_id)
    if not spec_path.is_file():
        return
    with SessionLocal() as db:
        if db.get(Setting, flag):
            return
        spec = json.loads(spec_path.read_text(encoding="utf-8"))
        folder = config.BASE_DIR / "sample_data" / spec["folder"]
        if db.scalar(select(Connection.id).where(Connection.name == spec["name"], Connection.company_id == company_id)) or not folder.is_dir():
            db.add(Setting(key=flag, value={"v": True}))
            db.commit()
            return
        conn = Connection(name=spec["name"], db_type="files", description=spec["description"], config_enc=security.encrypt_json({}),
                          company_id=company_id, currency=spec.get("currency"), industry=spec.get("industry"))
        db.add(conn)
        db.flush()
        dest = config.FILES_DIR / str(conn.id)
        connectors_mod.clear_managed_folder(conn.id)
        dest.mkdir(parents=True, exist_ok=True)
        for f in folder.glob("*.csv"):
            shutil.copy(f, dest / f.name)
        from . import connectors
        try:
            conn.schema_json = connectors.introspect(conn, {})
            conn.schema_synced_at = now()
        except Exception as e:      # sample data is a convenience, never a startup blocker
            log.warning("Sample data model %s could not be loaded: %s", spec["name"], e)
        for d in spec.get("dictionary", []):        # field meanings: always sent with the schema
            db.add(TrainingItem(connection_id=conn.id, kind="ddl", title=d["title"], content=d["content"]))
        for d in spec.get("documentation", []):
            db.add(TrainingItem(connection_id=conn.id, kind="documentation", title=d["title"], content=d["content"]))
        for e in spec.get("examples", []):
            db.add(TrainingItem(connection_id=conn.id, kind="sql_pair", question=e["question"], sql=e["sql"],
                                content=json.dumps(e["analysis"]) if e.get("analysis") else ""))
        db.add(Setting(key=flag, value={"v": True}))
        db.commit()
        log.info("Added sample data model %s to company #%s", spec["name"], company_id)


def add_retail_sample(db, company_id: int):
    """The small retail sample (CSV files) with a little training, for one company."""
    sample = config.BASE_DIR / "sample_data" / "retail"
    if not sample.is_dir() or db.scalar(select(Connection.id).where(Connection.name == "Sample: Retail sales",
                                                                    Connection.company_id == company_id)):
        return
    conn = Connection(name="Sample: Retail sales", db_type="files", company_id=company_id, industry="retail",
                      description="Demo data model built from CSV files (customers, products, orders).",
                      config_enc=security.encrypt_json({}))
    db.add(conn)
    db.flush()
    dest = config.FILES_DIR / str(conn.id)
    connectors_mod.clear_managed_folder(conn.id)
    dest.mkdir(parents=True, exist_ok=True)
    for f in sample.glob("*.csv"):
        shutil.copy(f, dest / f.name)
    from . import connectors
    try:
        conn.schema_json = connectors.introspect(conn, {})
        from .db import now
        conn.schema_synced_at = now()
    except Exception as e:      # sample data is a convenience, never a startup blocker
        log.warning("Sample data model could not be loaded: %s", e)
    db.add(TrainingItem(connection_id=conn.id, kind="documentation", title="Revenue definition",
                        content="Revenue (also called sales) = quantity * unit_price * (1 - discount) on "
                                "order_items, counting only orders whose status is 'completed'. "
                                "An order's month is taken from orders.order_date."))
    db.add(TrainingItem(connection_id=conn.id, kind="sql_pair", question="What is total revenue by product category?",
                        sql="SELECT p.category, ROUND(SUM(oi.quantity * oi.unit_price * (1 - oi.discount)), 2) AS revenue\n"
                            "FROM order_items oi\nJOIN orders o ON o.order_id = oi.order_id\n"
                            "JOIN products p ON p.product_id = oi.product_id\n"
                            "WHERE o.status = 'completed'\nGROUP BY p.category\nORDER BY revenue DESC"))


def _first_run(db):
    """First start: the first company, its administrator (who also manages the platform), a placeholder
    AI model shared with that company, and the retail sample data model."""
    from .models import Company
    company = Company(name="Default company", hidden_models=[], hidden_senders=[])
    db.add(company)
    db.flush()
    password = config.ADMIN_PASSWORD or security.random_password()
    db.add(User(email=config.ADMIN_EMAIL.lower(), name="Administrator", role="admin", company_id=company.id,
                is_platform_admin=True, password_hash=security.hash_password(password),
                must_change_password=not config.ADMIN_PASSWORD))
    if not config.ADMIN_PASSWORD:
        banner = f"\n{'=' * 64}\n First-run admin account\n   email:    {config.ADMIN_EMAIL}\n" \
                 f"   password: {password}\n (you will be asked to change it at first sign-in)\n{'=' * 64}"
        print(banner, flush=True)
    db.add(LLMModel(name="Claude Opus 5.5", provider="anthropic", model_id="claude-opus-5-5", shared_companies=[company.id],
                    enabled=False, is_default=True, price_in=4.0, price_out=20.0))
    add_retail_sample(db, company.id)
    db.commit()


@asynccontextmanager
async def lifespan(_: FastAPI):
    bootstrap()
    stop = None
    if os.environ.get("T2S_SCHEDULER", "1") == "1":      # set to 0 on extra instances if you prefer one scheduler
        from . import reporting
        stop = reporting.start_scheduler()
    yield
    if stop:
        stop.set()


app = FastAPI(title=config.APP_FULL_NAME, lifespan=lifespan, docs_url=None,
              openapi_url="/api/openapi.json", redoc_url=None)


@app.middleware("http")
async def security_layer(request: Request, call_next):
    # CSRF: state-changing API calls must come from our own front end (custom header cannot
    # be set cross-site without CORS, which is not enabled) - on top of SameSite=Strict cookies.
    if request.url.path.startswith("/api/") and request.method not in ("GET", "HEAD", "OPTIONS") \
            and request.headers.get("x-requested-with") != "fetch":
        return JSONResponse({"detail": "Missing X-Requested-With header."}, status_code=403)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; "
        "script-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'")
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    elif request.url.path.startswith("/static/") and "Cache-Control" not in response.headers:
        # always ask the server whether a file changed (a cheap 304 if not): after an update the browser must not keep
        # running the previous version's scripts - without this, browsers may reuse them for hours
        response.headers["Cache-Control"] = "no-cache"
    if config.COOKIE_SECURE:
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return response


for r in (auth.router, connections.router, training.router, chat.router, admin.router, analytics.router, reports.router, graph.router,
          combined.router, bi_router.router, eval_router.router, measures_router.router,
          companies.router, industries_router.router):
    app.include_router(r)


@app.get("/api/health")
def health():
    return {"status": "ok"}


app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/{path:path}", include_in_schema=False)
def spa(path: str):
    if path.startswith("api/"):
        return JSONResponse({"detail": "Not found"}, status_code=404)
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})
