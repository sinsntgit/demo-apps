"""Installer: choose where AskData keeps its own data (users, data models, training, chats, reports).

    py -3.14 -m app.install                       asks the questions
    py -3.14 -m app.install --sqlite              SQLite: one file in the data folder (the default; one server, small teams)
    py -3.14 -m app.install --postgres --host db1 --database askdata --user askdata [--port 5432] [--copy-data]
                                                  PostgreSQL: many people at once, several app processes, backups by the DBA
                                                  (the password is asked, or read from the T2S_PG_PASSWORD environment variable)

The choice is saved in the data folder (database.json; the PostgreSQL password encrypted with this installation's secret key)
and used from the next start. Moving from SQLite to PostgreSQL can copy everything already there (--copy-data). Uploaded
Excel/CSV files, report snapshots and logos stay in the data folder either way. The business data AskData queries is not
touched - this is only AskData's own database.
"""
import argparse
import getpass
import sys
from urllib.parse import quote_plus

from . import config


def _say(*lines):
    print("\n".join(lines))


def _ask(prompt: str, default: str = "") -> str:
    got = input(f"{prompt}{f' [{default}]' if default else ''}: ").strip()
    return got or default


def postgres_url(host: str, port: int, database: str, user: str, password: str) -> str:
    return f"postgresql+psycopg2://{quote_plus(user)}:{quote_plus(password)}@{host}:{port}/{quote_plus(database)}"


def check_postgres(url: str) -> str | None:
    """None when AskData can use the database (connects, may create tables), else what is wrong, in plain words."""
    try:
        import psycopg2  # noqa: F401
    except ImportError:
        return "The PostgreSQL driver is not installed. Run:  py -3.14 -m pip install psycopg2-binary   then try again."
    from sqlalchemy import create_engine, text
    try:
        eng = create_engine(url, pool_pre_ping=True)
        with eng.begin() as c:
            c.execute(text("SELECT 1"))
            c.execute(text("CREATE TABLE askdata_install_check (id INTEGER)"))
            c.execute(text("DROP TABLE askdata_install_check"))
        eng.dispose()
    except Exception as e:  # noqa: BLE001 - shown to the person installing
        msg = str(getattr(e, "orig", e)).strip().splitlines()[0][:300]
        if "permission denied" in msg.lower():
            return f"Connected, but this user may not create tables in the database: {msg}"
        return f"Could not connect to PostgreSQL: {msg}"
    return None


def _has_askdata_data(url: str) -> bool:
    from sqlalchemy import create_engine, inspect, text
    eng = create_engine(url)
    try:
        if "users" not in inspect(eng).get_table_names():
            return False
        with eng.connect() as c:
            return bool(c.execute(text("SELECT COUNT(*) FROM users")).scalar())
    finally:
        eng.dispose()


def copy_data(source_url: str, target_url: str, log=print) -> dict:
    """Copy every AskData table from the current database into an empty PostgreSQL database. Returns {table: rows}."""
    from sqlalchemy import create_engine, inspect, select, text
    from .db import Base
    from . import models  # noqa: F401 - registers every table on Base.metadata
    src, dst = create_engine(source_url), create_engine(target_url)
    if _has_askdata_data(target_url):
        raise RuntimeError("The PostgreSQL database already has AskData users in it; nothing was copied. Use an empty database.")
    Base.metadata.create_all(dst)
    have = {t: {c["name"] for c in inspect(src).get_columns(t)} for t in inspect(src).get_table_names()}
    counts = {}
    with dst.begin() as out:
        for table in Base.metadata.sorted_tables:
            if table.name not in have:
                continue
            cols = [c for c in table.columns if c.name in have[table.name]]
            with src.connect() as inp:
                rows = [dict(r._mapping) for r in inp.execute(select(*cols))]
            for i in range(0, len(rows), 500):
                out.execute(table.insert(), rows[i:i + 500])
            counts[table.name] = len(rows)
            if rows:
                log(f"  {table.name}: {len(rows)} row(s)")
        for table in Base.metadata.sorted_tables:          # new rows continue after the copied ids
            pk = list(table.primary_key.columns)
            if len(pk) == 1 and pk[0].name == "id" and str(pk[0].type) == "INTEGER" and counts.get(table.name):
                out.execute(text(f"SELECT setval(pg_get_serial_sequence('{table.name}', 'id'), "
                                 f"(SELECT MAX(id) FROM \"{table.name}\"))"))
    src.dispose()
    dst.dispose()
    return counts


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="python -m app.install", description="Choose where AskData keeps its own data.")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--sqlite", action="store_true", help="SQLite in the data folder (default)")
    g.add_argument("--postgres", action="store_true", help="PostgreSQL")
    p.add_argument("--host", default="localhost")
    p.add_argument("--port", type=int, default=5432)
    p.add_argument("--database", default="askdata")
    p.add_argument("--user", default="askdata")
    p.add_argument("--copy-data", action="store_true", help="copy what is in SQLite now into PostgreSQL")
    a = p.parse_args(argv)
    import os
    if os.environ.get("T2S_DATABASE_URL"):
        _say("Note: T2S_DATABASE_URL is set in this environment; it is used instead of the choice saved here.")
    current = config.DATABASE_URL
    _say("AskData installer - where AskData keeps its own data (users, data models, training, chats, reports).",
         f"Data folder: {config.DATA_DIR}",
         f"Now using:   {'SQLite (' + str(config.DATA_DIR / 'text2sql.db') + ')' if current.startswith('sqlite') else 'PostgreSQL'}", "")
    interactive = not (a.sqlite or a.postgres)
    if interactive:
        _say("  1) SQLite      - one file in the data folder. Nothing to set up. Best for one server and small teams.",
             "  2) PostgreSQL  - a database server. Best for many people at once, several app processes, and IT-managed backups.")
        choice = _ask("Choose 1 or 2", "1")
        a.postgres = choice.strip() == "2"
    if not a.postgres:
        config.save_database_choice(None)
        _say("", "Saved: SQLite. Start AskData as usual:  py -3.14 -m uvicorn app.main:app --port 8000")
        if not current.startswith("sqlite"):
            _say("Note: data already in PostgreSQL is not copied back to SQLite.")
        return 0
    if interactive:
        a.host = _ask("PostgreSQL server (host name or IP)", a.host)
        a.port = int(_ask("Port", str(a.port)))
        a.database = _ask("Database name (create it empty first, owned by the user below)", a.database)
        a.user = _ask("User", a.user)
    password = os.environ.get("T2S_PG_PASSWORD") or getpass.getpass("Password (not shown): ")
    url = postgres_url(a.host, a.port, a.database, a.user, password)
    problem = check_postgres(url)
    if problem:
        _say("", problem, "Nothing was changed.")
        return 1
    _say("Connected to PostgreSQL; AskData can create its tables there.")
    if current.startswith("sqlite") and (config.DATA_DIR / "text2sql.db").exists():
        copy = a.copy_data or (interactive and _ask("Copy everything AskData has now (users, data models, training, chats, reports) into PostgreSQL? y/n", "y").lower().startswith("y"))
        if copy:
            _say("Copying ...")
            try:
                counts = copy_data(current, url)
            except Exception as e:  # noqa: BLE001
                _say(f"The copy failed: {e}", "Nothing was changed; AskData still uses SQLite.")
                return 1
            _say(f"Copied {sum(counts.values())} row(s) from {sum(1 for n in counts.values() if n)} table(s). "
                 "The SQLite file is kept as it was, as a backup.")
        elif _has_askdata_data(url) is False:
            _say("Nothing copied: AskData starts in PostgreSQL with a new administrator and the sample data models.")
    config.save_database_choice(url)
    _say("", "Saved: PostgreSQL. Start AskData as usual:  py -3.14 -m uvicorn app.main:app --port 8000",
         "For many people at once you can run several app processes, e.g.  --workers 4  (PostgreSQL only).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
