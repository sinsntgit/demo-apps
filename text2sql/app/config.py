"""Runtime configuration, read from environment variables."""
import os
import secrets
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("T2S_DATA_DIR", BASE_DIR / "data")).resolve()
DATA_DIR.mkdir(parents=True, exist_ok=True)
FILES_DIR = DATA_DIR / "files"          # managed folders for Excel/CSV connections
FILES_DIR.mkdir(parents=True, exist_ok=True)

SQLITE_URL = f"sqlite:///{DATA_DIR / 'text2sql.db'}"
DATABASE_FILE = DATA_DIR / "database.json"   # written by the installer (python -m app.install): SQLite or PostgreSQL

APP_NAME = os.environ.get("T2S_APP_NAME", "AskData")
APP_TAGLINE = os.environ.get("T2S_APP_TAGLINE", "An AI Powered BI Assistant")
APP_FULL_NAME = f"{APP_NAME} - {APP_TAGLINE}" if APP_TAGLINE else APP_NAME
COOKIE_NAME = "t2s_session"
COOKIE_SECURE = os.environ.get("T2S_COOKIE_SECURE", "0") == "1"   # set to 1 behind HTTPS

ADMIN_EMAIL = os.environ.get("T2S_ADMIN_EMAIL", "admin@example.com")
ADMIN_PASSWORD = os.environ.get("T2S_ADMIN_PASSWORD")             # generated if unset


def _load_secret() -> str:
    """Master secret: signs sessions and encrypts stored credentials."""
    env = os.environ.get("T2S_SECRET_KEY")
    if env:
        return env
    path = DATA_DIR / ".secret"
    if path.exists():
        return path.read_text().strip()
    value = secrets.token_urlsafe(48)
    path.write_text(value)
    path.chmod(0o600)
    return value


SECRET_KEY = _load_secret()


def _db_fernet():
    import base64
    import hashlib
    from cryptography.fernet import Fernet
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(("db:" + SECRET_KEY).encode()).digest()))


def save_database_choice(url: str | None) -> None:
    """The installer's choice of database for AskData's own data. None = SQLite. The PostgreSQL address (with its password)
    is stored encrypted with this installation's secret key, readable only by this data folder."""
    import json
    if not url or url.startswith("sqlite"):
        DATABASE_FILE.write_text(json.dumps({"engine": "sqlite"}))
    else:
        DATABASE_FILE.write_text(json.dumps({"engine": "postgresql", "url_enc": _db_fernet().encrypt(url.encode()).decode()}))
    try:
        DATABASE_FILE.chmod(0o600)
    except OSError:
        pass


def _database_url() -> str:
    """Metadata store (users, data models, training, chats, reports): T2S_DATABASE_URL if set, else the installer's choice
    (data/database.json), else SQLite in the data folder."""
    if os.environ.get("T2S_DATABASE_URL"):
        return os.environ["T2S_DATABASE_URL"]
    if DATABASE_FILE.exists():
        import json
        choice = json.loads(DATABASE_FILE.read_text() or "{}")
        if choice.get("engine") == "postgresql" and choice.get("url_enc"):
            return _db_fernet().decrypt(choice["url_enc"].encode()).decode()
    return SQLITE_URL


DATABASE_URL = _database_url()

DEFAULT_SETTINGS = {
    "enforce_2fa": False,          # every user must enrol in 2FA before using the app
    "max_rows": 1000,              # rows fetched per query
    "query_timeout_s": 60,
    "feedback_mode": "approval",   # 'approval' | 'instant' for ordinary users
    "rate_limit_per_min": 20,      # questions per user per minute
    "session_hours": 12,
    "max_repair_attempts": 2,      # automatic SQL fix-ups after a database error
    "store_results": True,         # keep result snapshots in chat history
    "lockout_attempts": 5,
    "lockout_minutes": 15,
    "predictive_enabled": True,    # forecasts, predictions, segmentation, anomaly detection
    "analysis_max_rows": 50000,    # rows a predictive question may pull from the source
    "rephrase_enabled": True,      # "✨ Rephrase" on the Ask page: tidy a question before it is asked
    "rephrase_model_id": 0,
    # combined data models (questions across several data models)
    "combined_max_sources": 4,     # data models per combined data model (2 to 6)
    "combined_step_max_rows": 200000,   # rows one source may return to a combined answer before it fails
    "combined_total_max_rows": 500000,  # rows held across all sources of one combined answer
    "combined_max_keys": 1000,     # keys one step may pass to a later step (WHERE x IN ({{s1.col}}))
    # AI Powered BI Assistant: may the AI see small computed totals (never rows) to write observations?
    "bi_ai_sees_totals": False,
    # business measures: must a different steward/admin approve a measure than the person who last changed it?
    "measure_four_eyes": False,
    # outgoing email, for scheduled reports
    "smtp_host": "",
    "smtp_port": 587,
    "smtp_security": "starttls",   # starttls | ssl | none
    "smtp_user": "",
    "smtp_password": "",           # stored encrypted
    "smtp_from": "",
    "public_url": "",              # e.g. https://askdata.yourcompany.com - used for links in emails
}
REPORTS_DIR = DATA_DIR / "reports"
REPORTS_DIR.mkdir(parents=True, exist_ok=True)
