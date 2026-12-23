from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker, declarative_base
from sqlalchemy.pool import NullPool, QueuePool
from src.config import settings

# ---------------------------------------------------------------------------
# Engine configuration: PostgreSQL uses connection pooling;
# SQLite uses check_same_thread=False for single-file dev usage.
# ---------------------------------------------------------------------------

# PostgreSQL's JIT compiler is off for our connections (24 Dec 2026, the latency review).
# Our tables are small (the largest, businesses, ~70k rows), but a query with correlated
# subqueries is costed above jit_above_cost, and compiling it took 1.1 s of a 1.3 s query
# (the Studio's template performance, measured on live: 1,468 ms with JIT, 185 ms without).
# Turning it off per connection needs no change to the server's own settings.
POSTGRES_CONNECT_ARGS = {"options": "-c jit=off"}

if settings.is_postgresql:
    engine = create_engine(
        settings.database_url,
        connect_args=POSTGRES_CONNECT_ARGS,
        pool_size=5,
        max_overflow=10,
        pool_pre_ping=True,       # detect stale connections before use
        pool_recycle=1800,        # recycle connections every 30 minutes
        echo=False
    )
else:
    # SQLite: single-file, development / test only
    engine = create_engine(
        settings.database_url,
        connect_args={"check_same_thread": False},
        echo=False
    )

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base = declarative_base()


def _migrate_db(eng) -> None:
    """
    Ad-hoc schema migration for SQLite local development.
    For PostgreSQL production, use Alembic: `alembic upgrade head`.
    This function is intentionally a no-op for PostgreSQL.
    """
    if not settings.is_sqlite:
        return

    from sqlalchemy import inspect, text
    inspector = inspect(eng)

    if "businesses" in inspector.get_table_names():
        columns = [c["name"] for c in inspector.get_columns("businesses")]
        with eng.connect() as conn:
            if "email_source_url" not in columns:
                conn.execute(text("ALTER TABLE businesses ADD COLUMN email_source_url VARCHAR(500)"))
            if "email_enrichment_status" not in columns:
                conn.execute(text("ALTER TABLE businesses ADD COLUMN email_enrichment_status VARCHAR(100)"))
            if "email_enriched_at" not in columns:
                conn.execute(text("ALTER TABLE businesses ADD COLUMN email_enriched_at DATETIME"))
            if "tehsil" not in columns:
                conn.execute(text("ALTER TABLE businesses ADD COLUMN tehsil VARCHAR(100)"))
            if "for_other" not in columns:
                conn.execute(text("ALTER TABLE businesses ADD COLUMN for_other BOOLEAN NOT NULL DEFAULT 0"))
            if "labels" not in columns:
                conn.execute(text("ALTER TABLE businesses ADD COLUMN labels VARCHAR(500)"))
            conn.commit()
    if "jobs" in inspector.get_table_names():
        columns = [c["name"] for c in inspector.get_columns("jobs")]
        with eng.connect() as conn:
            if "label" not in columns:
                conn.execute(text("ALTER TABLE jobs ADD COLUMN label VARCHAR(60)"))
            conn.commit()

    if "run_log" in inspector.get_table_names():
        columns = [c["name"] for c in inspector.get_columns("run_log")]
        with eng.connect() as conn:
            if "jobs_total" not in columns:
                conn.execute(text("ALTER TABLE run_log ADD COLUMN jobs_total INTEGER NOT NULL DEFAULT 0"))
            if "jobs_retried" not in columns:
                conn.execute(text("ALTER TABLE run_log ADD COLUMN jobs_retried INTEGER NOT NULL DEFAULT 0"))
            if "jobs_recovered" not in columns:
                conn.execute(text("ALTER TABLE run_log ADD COLUMN jobs_recovered INTEGER NOT NULL DEFAULT 0"))
            if "email_enriched" not in columns:
                conn.execute(text("ALTER TABLE run_log ADD COLUMN email_enriched INTEGER NOT NULL DEFAULT 0"))
            if "email_found" not in columns:
                conn.execute(text("ALTER TABLE run_log ADD COLUMN email_found INTEGER NOT NULL DEFAULT 0"))
            if "email_not_found" not in columns:
                conn.execute(text("ALTER TABLE run_log ADD COLUMN email_not_found INTEGER NOT NULL DEFAULT 0"))
            if "email_failed" not in columns:
                conn.execute(text("ALTER TABLE run_log ADD COLUMN email_failed INTEGER NOT NULL DEFAULT 0"))
            if "errors_count" not in columns:
                conn.execute(text("ALTER TABLE run_log ADD COLUMN errors_count INTEGER NOT NULL DEFAULT 0"))
            conn.commit()

    if "whatsapp_templates" in inspector.get_table_names():
        columns = [c["name"] for c in inspector.get_columns("whatsapp_templates")]
        studio_columns = {
            "origin": "VARCHAR(20) NOT NULL DEFAULT 'manual'",
            "target_state": "VARCHAR(100)",
            "generation": "JSON",
            "review_note": "TEXT",
            "reviewed_by": "VARCHAR(200)",
            "reviewed_at": "DATETIME",
        }
        with eng.connect() as conn:
            for name, ddl in studio_columns.items():
                if name not in columns:
                    conn.execute(text(f"ALTER TABLE whatsapp_templates ADD COLUMN {name} {ddl}"))
            conn.commit()

    if "users" in inspector.get_table_names():
        columns = [c["name"] for c in inspector.get_columns("users")]
        added = {
            "password_changed_at": "DATETIME",
            "reset_code_hash": "VARCHAR(64)",
            "reset_code_sent_at": "DATETIME",
            "reset_code_attempts": "INTEGER NOT NULL DEFAULT 0",
            "allowed_tabs": "JSON",
            "inbox_scope": "VARCHAR(20)",
        }
        with eng.connect() as conn:
            for name, ddl in added.items():
                if name not in columns:
                    conn.execute(text(f"ALTER TABLE users ADD COLUMN {name} {ddl}"))
            conn.commit()

    if "whatsapp_campaigns" in inspector.get_table_names():
        columns = [c["name"] for c in inspector.get_columns("whatsapp_campaigns")]
        if "locked_to_phone" not in columns:
            with eng.connect() as conn:
                conn.execute(text("ALTER TABLE whatsapp_campaigns ADD COLUMN locked_to_phone VARCHAR(20)"))
                conn.commit()

    if "whatsapp_campaign_recipients" in inspector.get_table_names():
        columns = [c["name"] for c in inspector.get_columns("whatsapp_campaign_recipients")]
        if "variables" not in columns:
            with eng.connect() as conn:
                conn.execute(text("ALTER TABLE whatsapp_campaign_recipients ADD COLUMN variables JSON"))
                conn.commit()

    # Where onboarding documents were copied to in Google Drive.
    for table, cols in (
        ("onboarding_documents", {"drive_file_id": "VARCHAR(100)", "drive_url": "VARCHAR(500)",
                                  "drive_error": "VARCHAR(500)", "masked_at": "DATETIME",
                                  "masked_by": "VARCHAR(200)"}),
        ("attention_tickets", {"bot_answer": "TEXT"}),
        ("application_comments", {"applied_disposition": "VARCHAR(40)", "applied_phrase": "VARCHAR(200)",
                                  "applied_at": "DATETIME", "previous_disposition": "VARCHAR(40)",
                                  "previous_by": "VARCHAR(200)", "previous_at": "DATETIME", "previous_note": "TEXT",
                                  "undone_at": "DATETIME", "undone_by": "VARCHAR(200)",
                                  "corrected_to": "VARCHAR(40)"}),
        ("whatsapp_conversations", {"drive_folder_url": "VARCHAR(500)",
                                    "needs_attention": "BOOLEAN NOT NULL DEFAULT 0",
                                    "attention_reason": "VARCHAR(500)",
                                    "attention_at": "DATETIME",
                                    "attention_resolved_by": "VARCHAR(200)",
                                    "attention_resolved_at": "DATETIME",
                                    "handled_by": "VARCHAR(200)", "handled_since": "DATETIME",
                                    "disposition": "VARCHAR(40)", "disposition_note": "VARCHAR(500)",
                                    "disposition_by": "VARCHAR(200)", "disposition_at": "DATETIME"}),
    ):
        if table in inspector.get_table_names():
            present = [c["name"] for c in inspector.get_columns(table)]
            with eng.connect() as conn:
                for name, ddl in cols.items():
                    if name not in present:
                        conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))
                conn.commit()

    if "whatsapp_link_clicks" in inspector.get_table_names():
        columns = [c["name"] for c in inspector.get_columns("whatsapp_link_clicks")]
        if "automated_reason" not in columns:
            from src.services.click_filter import automated_reason

            with eng.connect() as conn:
                conn.execute(text("ALTER TABLE whatsapp_link_clicks ADD COLUMN automated_reason VARCHAR(80)"))
                # Past hits are judged by the same rules as new ones.
                for click_id, ua in conn.execute(text("SELECT click_id, user_agent FROM whatsapp_link_clicks")).fetchall():
                    reason = automated_reason(ua)
                    if reason:
                        conn.execute(text("UPDATE whatsapp_link_clicks SET automated_reason = :r WHERE click_id = :c"),
                                     {"r": reason, "c": click_id})
                conn.commit()


def init_db() -> None:
    """
    Initialize database schema.

    - SQLite (development): creates all tables and runs ad-hoc column migrations.
    - PostgreSQL (production): only creates tables if they do not exist.
      For schema evolution on PostgreSQL, use: `alembic upgrade head`.

    This function NEVER drops existing tables or data.
    """
    Base.metadata.create_all(bind=engine)
    _migrate_db(engine)


def get_db():
    """FastAPI dependency: yields a SQLAlchemy session and closes it after use."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
