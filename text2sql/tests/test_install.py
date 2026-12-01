"""The installer (python -m app.install): SQLite or PostgreSQL for AskData's own data. With PostgreSQL available
(T2S_TEST_PG_ADMIN = a URL of a user who may create databases), an SQLite installation is moved to PostgreSQL with all its
data: every row is copied, the password is not stored in plain text, AskData then starts on PostgreSQL without adding the
samples again, people can still sign in, and new rows get new ids. Without PostgreSQL only the SQLite choice is checked."""
import json
import os
import subprocess
import sys
import uuid

import pytest

PG_ADMIN = os.environ.get("T2S_TEST_PG_ADMIN")


def _run(code: str, env: dict) -> str:
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=".", env=env)
    assert out.returncode == 0, out.stderr[-1500:]
    return out.stdout


def _env(tmp_path, **extra):
    env = {k: v for k, v in os.environ.items() if k not in ("T2S_DATABASE_URL", "T2S_SECRET_KEY")}
    env.update({"T2S_DATA_DIR": str(tmp_path), "T2S_ADMIN_EMAIL": "owner@install.test", "T2S_ADMIN_PASSWORD": "Install-Passw0rd"}, **extra)
    return env


def test_sqlite_choice_is_saved(tmp_path):
    out = subprocess.run([sys.executable, "-m", "app.install", "--sqlite"], capture_output=True, text=True, cwd=".", env=_env(tmp_path))
    assert out.returncode == 0, out.stderr
    assert json.loads((tmp_path / "database.json").read_text()) == {"engine": "sqlite"}
    assert "sqlite" in _run("from app import config; print(config.DATABASE_URL)", _env(tmp_path))


@pytest.mark.skipif(not PG_ADMIN, reason="needs a PostgreSQL server (T2S_TEST_PG_ADMIN)")
def test_an_sqlite_installation_moves_to_postgresql_with_its_data(tmp_path):
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url
    env = _env(tmp_path)
    before = json.loads(_run("from app.main import bootstrap; bootstrap()\n"
                             "import json, sqlite3; c = sqlite3.connect(r'%s')\n"
                             "print(json.dumps({t: c.execute(f'select count(*) from \"{t}\"').fetchone()[0] for (t,) in "
                             "c.execute(\"select name from sqlite_master where type='table'\")}))" % (tmp_path / "text2sql.db"), env).strip().splitlines()[-1])
    assert before["users"] == 1 and before["connections"] >= 10 and before["training_items"] > 100
    db = "askdata_install_" + uuid.uuid4().hex[:8]
    admin = create_engine(PG_ADMIN, isolation_level="AUTOCOMMIT")
    url = make_url(PG_ADMIN)
    with admin.connect() as c:
        c.execute(text(f'CREATE DATABASE "{db}" OWNER "{url.username}"'))
    try:
        out = subprocess.run([sys.executable, "-m", "app.install", "--postgres", "--host", url.host or "localhost", "--port", str(url.port or 5432),
                              "--database", db, "--user", url.username, "--copy-data"], capture_output=True, text=True, cwd=".",
                             env={**env, "T2S_PG_PASSWORD": url.password})
        assert out.returncode == 0, out.stdout + out.stderr
        saved = (tmp_path / "database.json").read_text()
        assert json.loads(saved)["engine"] == "postgresql" and url.password not in saved         # the password is encrypted
        after = json.loads(_run(
            "from app import config; assert config.DATABASE_URL.startswith('postgresql'), config.DATABASE_URL\n"
            "from app.main import bootstrap; bootstrap(); bootstrap()\n"                          # starts on PostgreSQL, twice
            "from app.db import SessionLocal; from app.models import User, Connection; from app import security\n"
            "from sqlalchemy import text; import json\n"
            "with SessionLocal() as s:\n"
            "    u = s.query(User).filter(User.email == 'owner@install.test').one()\n"
            "    assert security.verify_password('Install-Passw0rd', u.password_hash)\n"
            "    c = Connection(name='Added after the move', db_type='files', config_enc='', company_id=u.company_id); s.add(c); s.commit()\n"
            "    tables = [r[0] for r in s.execute(text(\"select tablename from pg_tables where schemaname='public'\"))]\n"
            "    print(json.dumps({t: s.execute(text(f'select count(*) from \"{t}\"')).scalar() for t in tables} | {'new_id': c.id}))", env)
            .strip().splitlines()[-1])
        for table, n in before.items():
            if table in after and table != "connections":
                assert after[table] == n, (table, n, after[table])                                 # every row, nothing added twice
        assert after["connections"] == before["connections"] + 1 and after["new_id"] > max(before["connections"], 1)
    finally:
        with admin.connect() as c:
            c.execute(text(f'DROP DATABASE IF EXISTS "{db}" WITH (FORCE)'))
        admin.dispose()
