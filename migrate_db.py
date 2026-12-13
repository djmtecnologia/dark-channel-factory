"""
Migration Script — Dark Channel Factory
Aplica as migrações necessárias para o banco de dados de produção (Neon).
Execute quando um novo campo for adicionado ao modelo.
"""
import os
from sqlalchemy import create_engine, text


def _get_database_url() -> str | None:
    return os.getenv("DATABASE_URL")


def _get_default_engine():
    db_url = _get_database_url()
    if not db_url:
        print("❌ DATABASE_URL não configurada no ambiente. Abortando.")
        raise SystemExit(1)
    # pool_pre_ping/recycle: mesma proteção contra conexão stale do
    # cloud_hub/Scout (Postgres remoto fecha conexão idle).
    url = db_url.strip()
    scheme, sep, rest = url.partition("://")
    if not sep or not scheme:
        print("❌ DATABASE_URL inválida (valor não exibido). Abortando.")
        raise SystemExit(1)
    scheme = scheme.lower()
    if scheme == "postgres":
        scheme = "postgresql"
    url = f"{scheme}://{rest}"
    try:
        if scheme.startswith("sqlite"):
            return create_engine(
                url, connect_args={"check_same_thread": False})
        return create_engine(url, pool_pre_ping=True, pool_recycle=300)
    except Exception as exc:  # nunca ecoar a URL (pode conter senha)
        print(f"❌ DATABASE_URL inválida ou driver indisponível "
              f"({type(exc).__name__}; valor não exibido). Abortando.")
        raise SystemExit(1) from None

MIGRATIONS = [
    # Migração 001 — scheduled_at (anterior)
    ("scheduled_at", "ALTER TABLE video_jobs ADD COLUMN IF NOT EXISTS scheduled_at TIMESTAMP WITH TIME ZONE;"),
    
    # Migração 002 — video_type (novo campo adicionado em 05/05/2026)
    ("video_type", "ALTER TABLE video_jobs ADD COLUMN IF NOT EXISTS video_type VARCHAR DEFAULT 'LONG';"),
    
    # Migração 003 — published_url (novo campo para armazenar URL do YouTube)
    ("published_url", "ALTER TABLE video_jobs ADD COLUMN IF NOT EXISTS published_url TEXT;"),
    
    # Migração 004 — error_message pode precisar de tamanho maior (TEXT)
    ("error_message_text", "ALTER TABLE video_jobs ALTER COLUMN error_message TYPE TEXT;"),

    # Migração 005 — Novas colunas para Micro SaaS na tabela tenants
    ("tenant_password", "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS password_hash TEXT;"),
    ("tenant_api_keys", "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS personal_api_keys JSONB DEFAULT '{}';"),
    ("tenant_created_at", "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW();"),
    ("tenant_region", "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS region TEXT DEFAULT 'North America';"),
    
    # Migração 006 — identifier na tabela channels
    ("channel_identifier", "ALTER TABLE channels ADD COLUMN IF NOT EXISTS identifier VARCHAR(100);"),
    
    # Migração 007 — production_profile na tabela video_jobs (Fase 1: PILOT_5MIN, STANDARD_10MIN, etc.)
    ("production_profile", "ALTER TABLE video_jobs ADD COLUMN IF NOT EXISTS production_profile VARCHAR(50);"),

    # Migração 008 — video_director_mode na tabela video_jobs (Sprint 2.5: 'legacy', 'director' ou NULL)
    ("video_director_mode_col", "ALTER TABLE video_jobs ADD COLUMN IF NOT EXISTS video_director_mode VARCHAR(32);"),
    (
        "video_director_mode_check",
        "DO $$ BEGIN "
        "IF NOT EXISTS ("
        "SELECT 1 FROM pg_constraint c "
        "JOIN pg_class t ON t.oid = c.conrelid "
        "JOIN pg_namespace n ON n.oid = t.relnamespace "
        "WHERE c.conname = 'chk_video_jobs_video_director_mode' "
        "AND t.relname = 'video_jobs' "
        "AND n.nspname = current_schema()"
        ") THEN "
        "ALTER TABLE video_jobs ADD CONSTRAINT chk_video_jobs_video_director_mode "
        "CHECK (video_director_mode IS NULL OR video_director_mode IN ('legacy', 'director')); "
        "END IF; "
        "END $$;",
    ),
    (
        "video_director_mode_idx",
        "CREATE INDEX IF NOT EXISTS ix_video_jobs_video_director_mode ON video_jobs (video_director_mode);",
    ),

    # Migração 009 — Scheduler Idempotency & Channel Timezone/Profile (Prompt 2)
    ("channel_timezone", "ALTER TABLE channels ADD COLUMN IF NOT EXISTS timezone VARCHAR(64);"),
    ("channel_production_profile", "ALTER TABLE channels ADD COLUMN IF NOT EXISTS production_profile VARCHAR(50);"),
    ("video_jobs_scheduled_date_local", "ALTER TABLE video_jobs ADD COLUMN IF NOT EXISTS scheduled_date_local VARCHAR(16);"),
    ("video_jobs_slot_index", "ALTER TABLE video_jobs ADD COLUMN IF NOT EXISTS slot_index INTEGER;"),
    ("video_jobs_idempotency_key", "ALTER TABLE video_jobs ADD COLUMN IF NOT EXISTS idempotency_key VARCHAR(128);"),
    (
        "video_jobs_scheduled_date_local_idx",
        "CREATE INDEX IF NOT EXISTS ix_video_jobs_scheduled_date_local ON video_jobs (scheduled_date_local);",
    ),
    (
        "video_jobs_idempotency_key_uq",
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_video_jobs_idempotency_key "
        "ON video_jobs (idempotency_key);",
    ),

    # Migração 010 — Job Lifecycle, Atomic Claim, Leases, Heartbeats & Fencing (Prompt 3)
    ("video_jobs_active_attempt_id", "ALTER TABLE video_jobs ADD COLUMN IF NOT EXISTS active_attempt_id VARCHAR(64);"),
    ("video_jobs_attempt_count", "ALTER TABLE video_jobs ADD COLUMN IF NOT EXISTS attempt_count INTEGER NOT NULL DEFAULT 0;"),
    ("video_jobs_fencing_token", "ALTER TABLE video_jobs ADD COLUMN IF NOT EXISTS fencing_token BIGINT NOT NULL DEFAULT 0;"),
    ("video_jobs_lease_expires_at", "ALTER TABLE video_jobs ADD COLUMN IF NOT EXISTS lease_expires_at TIMESTAMP WITH TIME ZONE;"),
    ("video_jobs_heartbeat_at", "ALTER TABLE video_jobs ADD COLUMN IF NOT EXISTS heartbeat_at TIMESTAMP WITH TIME ZONE;"),
    (
        "video_jobs_lease_expires_at_idx",
        "CREATE INDEX IF NOT EXISTS ix_video_jobs_lease_expires_at ON video_jobs (lease_expires_at);",
    ),
    (
        "video_jobs_active_attempt_id_idx",
        "CREATE INDEX IF NOT EXISTS ix_video_jobs_active_attempt_id ON video_jobs (active_attempt_id);",
    ),
    (
        "worker_nodes_table",
        "CREATE TABLE IF NOT EXISTS worker_nodes ("
        "id VARCHAR(64) PRIMARY KEY, "
        "worker_id VARCHAR(128) NOT NULL UNIQUE, "
        "tenant_id VARCHAR(64) NOT NULL, "
        "channel_id VARCHAR(64), "
        "token_hash VARCHAR(256) NOT NULL, "
        "active BOOLEAN NOT NULL DEFAULT TRUE, "
        "created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(), "
        "last_seen_at TIMESTAMP WITH TIME ZONE"
        ");",
    ),
    (
        "worker_nodes_tenant_idx",
        "CREATE INDEX IF NOT EXISTS ix_worker_nodes_tenant_id ON worker_nodes (tenant_id);",
    ),
    (
        "worker_nodes_channel_idx",
        "CREATE INDEX IF NOT EXISTS ix_worker_nodes_channel_id ON worker_nodes (channel_id);",
    ),
    (
        "video_job_attempts_table",
        "CREATE TABLE IF NOT EXISTS video_job_attempts ("
        "attempt_id VARCHAR(64) PRIMARY KEY, "
        "job_id VARCHAR(64) NOT NULL, "
        "worker_id VARCHAR(128) NOT NULL, "
        "tenant_id VARCHAR(64) NOT NULL, "
        "channel_id VARCHAR(64) NOT NULL, "
        "attempt_number INTEGER NOT NULL DEFAULT 1, "
        "fencing_token BIGINT NOT NULL DEFAULT 1, "
        "status VARCHAR(64) NOT NULL DEFAULT 'CLAIMED', "
        "is_active BOOLEAN NOT NULL DEFAULT TRUE, "
        "claimed_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(), "
        "started_at TIMESTAMP WITH TIME ZONE, "
        "heartbeat_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(), "
        "lease_expires_at TIMESTAMP WITH TIME ZONE NOT NULL, "
        "finished_at TIMESTAMP WITH TIME ZONE, "
        "error_message TEXT, "
        "execution_id VARCHAR(128), "
        "termination_verification VARCHAR(64), "
        "reconciliation_status VARCHAR(64)"
        ");",
    ),
    (
        "video_job_attempts_job_idx",
        "CREATE INDEX IF NOT EXISTS ix_video_job_attempts_job_id ON video_job_attempts (job_id);",
    ),
    (
        "video_job_attempts_lease_idx",
        "CREATE INDEX IF NOT EXISTS ix_video_job_attempts_lease_expires_at ON video_job_attempts (lease_expires_at);",
    ),
    (
        "video_job_attempts_job_fencing_uq",
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_video_job_attempts_job_fencing "
        "ON video_job_attempts (job_id, fencing_token);",
    ),
    (
        "video_job_attempts_job_number_uq",
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_video_job_attempts_job_number "
        "ON video_job_attempts (job_id, attempt_number);",
    ),
    (
        "video_job_attempts_one_active_uq",
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_video_job_attempts_one_active "
        "ON video_job_attempts (job_id) WHERE is_active = TRUE;",
    ),
]

DOWNGRADE_MIGRATIONS = [
    ("video_job_attempts_one_active_uq", "DROP INDEX IF EXISTS uq_video_job_attempts_one_active;"),
    ("video_job_attempts_job_number_uq", "DROP INDEX IF EXISTS uq_video_job_attempts_job_number;"),
    ("video_job_attempts_job_fencing_uq", "DROP INDEX IF EXISTS uq_video_job_attempts_job_fencing;"),
    ("video_job_attempts_lease_idx", "DROP INDEX IF EXISTS ix_video_job_attempts_lease_expires_at;"),
    ("video_job_attempts_job_idx", "DROP INDEX IF EXISTS ix_video_job_attempts_job_id;"),
    ("video_job_attempts_table", "DROP TABLE IF EXISTS video_job_attempts;"),
    ("worker_nodes_channel_idx", "DROP INDEX IF EXISTS ix_worker_nodes_channel_id;"),
    ("worker_nodes_tenant_idx", "DROP INDEX IF EXISTS ix_worker_nodes_tenant_id;"),
    ("worker_nodes_table", "DROP TABLE IF EXISTS worker_nodes;"),
    ("video_jobs_active_attempt_id_idx", "DROP INDEX IF EXISTS ix_video_jobs_active_attempt_id;"),
    ("video_jobs_lease_expires_at_idx", "DROP INDEX IF EXISTS ix_video_jobs_lease_expires_at;"),
    ("video_jobs_heartbeat_at", "ALTER TABLE video_jobs DROP COLUMN IF EXISTS heartbeat_at;"),
    ("video_jobs_lease_expires_at", "ALTER TABLE video_jobs DROP COLUMN IF EXISTS lease_expires_at;"),
    ("video_jobs_fencing_token", "ALTER TABLE video_jobs DROP COLUMN IF EXISTS fencing_token;"),
    ("video_jobs_attempt_count", "ALTER TABLE video_jobs DROP COLUMN IF EXISTS attempt_count;"),
    ("video_jobs_active_attempt_id", "ALTER TABLE video_jobs DROP COLUMN IF EXISTS active_attempt_id;"),
    ("video_jobs_idempotency_key_uq", "DROP INDEX IF EXISTS uq_video_jobs_idempotency_key;"),
    ("video_jobs_scheduled_date_local_idx", "DROP INDEX IF EXISTS ix_video_jobs_scheduled_date_local;"),
    ("video_jobs_idempotency_key", "ALTER TABLE video_jobs DROP COLUMN IF EXISTS idempotency_key;"),
    ("video_jobs_slot_index", "ALTER TABLE video_jobs DROP COLUMN IF EXISTS slot_index;"),
    ("video_jobs_scheduled_date_local", "ALTER TABLE video_jobs DROP COLUMN IF EXISTS scheduled_date_local;"),
    ("channel_production_profile", "ALTER TABLE channels DROP COLUMN IF EXISTS production_profile;"),
    ("channel_timezone", "ALTER TABLE channels DROP COLUMN IF EXISTS timezone;"),
    ("video_director_mode_idx", "DROP INDEX IF EXISTS ix_video_jobs_video_director_mode;"),
    ("video_director_mode_check", "ALTER TABLE video_jobs DROP CONSTRAINT IF EXISTS chk_video_jobs_video_director_mode;"),
    ("video_director_mode_col", "ALTER TABLE video_jobs DROP COLUMN IF EXISTS video_director_mode;"),
]

_DEFAULT_MIGRATIONS_REF = MIGRATIONS
_DEFAULT_DOWNGRADE_REF = DOWNGRADE_MIGRATIONS

SQLITE_TABLE_MIGRATIONS = [
    (
        "worker_nodes_table",
        "CREATE TABLE IF NOT EXISTS worker_nodes ("
        "id CHAR(32) PRIMARY KEY, "
        "worker_id VARCHAR(128) NOT NULL UNIQUE, "
        "tenant_id CHAR(32) NOT NULL REFERENCES tenants(id), "
        "channel_id CHAR(32) REFERENCES channels(id), "
        "token_hash VARCHAR(256) NOT NULL, "
        "active BOOLEAN NOT NULL DEFAULT 1, "
        "created_at DATETIME, "
        "last_seen_at DATETIME"
        ");",
    ),
    (
        "video_job_attempts_table",
        "CREATE TABLE IF NOT EXISTS video_job_attempts ("
        "attempt_id CHAR(32) PRIMARY KEY, "
        "job_id CHAR(32) NOT NULL REFERENCES video_jobs(id), "
        "worker_id VARCHAR(128) NOT NULL, "
        "tenant_id CHAR(32) NOT NULL REFERENCES tenants(id), "
        "channel_id CHAR(32) NOT NULL REFERENCES channels(id), "
        "attempt_number INTEGER NOT NULL DEFAULT 1, "
        "fencing_token INTEGER NOT NULL DEFAULT 1, "
        "status VARCHAR(64) NOT NULL DEFAULT 'CLAIMED', "
        "is_active BOOLEAN NOT NULL DEFAULT 1, "
        "claimed_at DATETIME NOT NULL, "
        "started_at DATETIME, "
        "heartbeat_at DATETIME NOT NULL, "
        "lease_expires_at DATETIME NOT NULL, "
        "finished_at DATETIME, "
        "error_message TEXT, "
        "execution_id VARCHAR(128), "
        "termination_verification VARCHAR(64), "
        "reconciliation_status VARCHAR(64)"
        ");",
    ),
]

SQLITE_COLUMN_MIGRATIONS = [
    ("channel_timezone", "channels", "timezone", "ALTER TABLE channels ADD COLUMN timezone VARCHAR(64);"),
    ("channel_production_profile", "channels", "production_profile", "ALTER TABLE channels ADD COLUMN production_profile VARCHAR(50);"),
    ("video_jobs_scheduled_date_local", "video_jobs", "scheduled_date_local", "ALTER TABLE video_jobs ADD COLUMN scheduled_date_local VARCHAR(16);"),
    ("video_jobs_slot_index", "video_jobs", "slot_index", "ALTER TABLE video_jobs ADD COLUMN slot_index INTEGER;"),
    ("video_jobs_idempotency_key", "video_jobs", "idempotency_key", "ALTER TABLE video_jobs ADD COLUMN idempotency_key VARCHAR(128);"),
    ("video_jobs_active_attempt_id", "video_jobs", "active_attempt_id", "ALTER TABLE video_jobs ADD COLUMN active_attempt_id CHAR(32);"),
    ("video_jobs_attempt_count", "video_jobs", "attempt_count", "ALTER TABLE video_jobs ADD COLUMN attempt_count INTEGER NOT NULL DEFAULT 0;"),
    ("video_jobs_fencing_token", "video_jobs", "fencing_token", "ALTER TABLE video_jobs ADD COLUMN fencing_token INTEGER NOT NULL DEFAULT 0;"),
    ("video_jobs_lease_expires_at", "video_jobs", "lease_expires_at", "ALTER TABLE video_jobs ADD COLUMN lease_expires_at DATETIME;"),
    ("video_jobs_heartbeat_at", "video_jobs", "heartbeat_at", "ALTER TABLE video_jobs ADD COLUMN heartbeat_at DATETIME;"),
]

SQLITE_INDEX_MIGRATIONS = [
    (
        "video_jobs_scheduled_date_local_idx",
        "video_jobs",
        "CREATE INDEX IF NOT EXISTS ix_video_jobs_scheduled_date_local ON video_jobs (scheduled_date_local);",
    ),
    (
        "video_jobs_idempotency_key_uq",
        "video_jobs",
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_video_jobs_idempotency_key "
        "ON video_jobs (idempotency_key);",
    ),
    (
        "video_jobs_lease_expires_at_idx",
        "video_jobs",
        "CREATE INDEX IF NOT EXISTS ix_video_jobs_lease_expires_at ON video_jobs (lease_expires_at);",
    ),
    (
        "video_jobs_active_attempt_id_idx",
        "video_jobs",
        "CREATE INDEX IF NOT EXISTS ix_video_jobs_active_attempt_id ON video_jobs (active_attempt_id);",
    ),
    (
        "worker_nodes_tenant_idx",
        "worker_nodes",
        "CREATE INDEX IF NOT EXISTS ix_worker_nodes_tenant_id ON worker_nodes (tenant_id);",
    ),
    (
        "worker_nodes_channel_idx",
        "worker_nodes",
        "CREATE INDEX IF NOT EXISTS ix_worker_nodes_channel_id ON worker_nodes (channel_id);",
    ),
    (
        "video_job_attempts_job_idx",
        "video_job_attempts",
        "CREATE INDEX IF NOT EXISTS ix_video_job_attempts_job_id ON video_job_attempts (job_id);",
    ),
    (
        "video_job_attempts_lease_idx",
        "video_job_attempts",
        "CREATE INDEX IF NOT EXISTS ix_video_job_attempts_lease_expires_at ON video_job_attempts (lease_expires_at);",
    ),
    (
        "video_job_attempts_job_fencing_uq",
        "video_job_attempts",
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_video_job_attempts_job_fencing "
        "ON video_job_attempts (job_id, fencing_token);",
    ),
    (
        "video_job_attempts_job_number_uq",
        "video_job_attempts",
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_video_job_attempts_job_number "
        "ON video_job_attempts (job_id, attempt_number);",
    ),
    (
        "video_job_attempts_one_active_uq",
        "video_job_attempts",
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_video_job_attempts_one_active "
        "ON video_job_attempts (job_id) WHERE is_active = 1;",
    ),
]


def _sqlite_table_exists(conn, table_name: str) -> bool:
    row = conn.execute(
        text("SELECT name FROM sqlite_master WHERE type='table' AND name=:t;"),
        {"t": table_name},
    ).fetchone()
    return row is not None


def _sqlite_column_exists(conn, table_name: str, column_name: str) -> bool:
    rows = conn.execute(text(f"PRAGMA table_info({table_name});")).fetchall()
    return any(r[1] == column_name for r in rows)


def _migrate_sqlite(active_engine):
    with active_engine.connect() as conn:
        for name, sql in SQLITE_TABLE_MIGRATIONS:
            try:
                print(f"  ▶ Aplicando tabela (SQLite): {name}...")
                conn.execute(text(sql))
                conn.commit()
                print(f"  ✅ {name}: OK")
            except Exception as e:
                conn.rollback()
                print(f"  ❌ Falha na tabela SQLite '{name}': {e}")
                raise
        for name, table_name, col_name, sql in SQLITE_COLUMN_MIGRATIONS:
            if not _sqlite_table_exists(conn, table_name):
                continue
            if _sqlite_column_exists(conn, table_name, col_name):
                continue
            try:
                print(f"  ▶ Aplicando (SQLite): {name}...")
                conn.execute(text(sql))
                conn.commit()
                print(f"  ✅ {name}: OK")
            except Exception as e:
                conn.rollback()
                print(f"  ❌ Falha na migration SQLite '{name}': {e}")
                raise
        for name, table_name, sql in SQLITE_INDEX_MIGRATIONS:
            if not _sqlite_table_exists(conn, table_name):
                continue
            try:
                print(f"  ▶ Aplicando índice (SQLite): {name}...")
                conn.execute(text(sql))
                conn.commit()
                print(f"  ✅ {name}: OK")
            except Exception as e:
                conn.rollback()
                print(f"  ❌ Falha no índice SQLite '{name}': {e}")
                raise


def _downgrade_sqlite(active_engine):
    with active_engine.connect() as conn:
        for name, sql in [
            ("video_job_attempts_one_active_uq", "DROP INDEX IF EXISTS uq_video_job_attempts_one_active;"),
            ("video_job_attempts_job_number_uq", "DROP INDEX IF EXISTS uq_video_job_attempts_job_number;"),
            ("video_job_attempts_job_fencing_uq", "DROP INDEX IF EXISTS uq_video_job_attempts_job_fencing;"),
            ("video_job_attempts_lease_idx", "DROP INDEX IF EXISTS ix_video_job_attempts_lease_expires_at;"),
            ("video_job_attempts_job_idx", "DROP INDEX IF EXISTS ix_video_job_attempts_job_id;"),
            ("worker_nodes_channel_idx", "DROP INDEX IF EXISTS ix_worker_nodes_channel_id;"),
            ("worker_nodes_tenant_idx", "DROP INDEX IF EXISTS ix_worker_nodes_tenant_id;"),
            ("video_jobs_active_attempt_id_idx", "DROP INDEX IF EXISTS ix_video_jobs_active_attempt_id;"),
            ("video_jobs_lease_expires_at_idx", "DROP INDEX IF EXISTS ix_video_jobs_lease_expires_at;"),
            ("video_jobs_idempotency_key_uq", "DROP INDEX IF EXISTS uq_video_jobs_idempotency_key;"),
            ("video_jobs_scheduled_date_local_idx", "DROP INDEX IF EXISTS ix_video_jobs_scheduled_date_local;"),
        ]:
            conn.execute(text(sql))
            conn.commit()
        for name, sql in [
            ("video_job_attempts_table", "DROP TABLE IF EXISTS video_job_attempts;"),
            ("worker_nodes_table", "DROP TABLE IF EXISTS worker_nodes;"),
        ]:
            conn.execute(text(sql))
            conn.commit()
        for name, table_name, col_name in [
            ("video_jobs_heartbeat_at", "video_jobs", "heartbeat_at"),
            ("video_jobs_lease_expires_at", "video_jobs", "lease_expires_at"),
            ("video_jobs_fencing_token", "video_jobs", "fencing_token"),
            ("video_jobs_attempt_count", "video_jobs", "attempt_count"),
            ("video_jobs_active_attempt_id", "video_jobs", "active_attempt_id"),
            ("video_jobs_idempotency_key", "video_jobs", "idempotency_key"),
            ("video_jobs_slot_index", "video_jobs", "slot_index"),
            ("video_jobs_scheduled_date_local", "video_jobs", "scheduled_date_local"),
            ("channel_production_profile", "channels", "production_profile"),
            ("channel_timezone", "channels", "timezone"),
        ]:
            if _sqlite_table_exists(conn, table_name) and _sqlite_column_exists(conn, table_name, col_name):
                conn.execute(text(f"ALTER TABLE {table_name} DROP COLUMN {col_name};"))
                conn.commit()


def migrate(target_engine=None):
    active_engine = target_engine or _get_default_engine()
    print("🛠️  Iniciando Migração de Banco de Dados...")
    if target_engine is None:
        db_url = _get_database_url() or ""
        print(f"📡 Destino: {db_url[:40]}...")
    if active_engine.dialect.name == "sqlite" and MIGRATIONS is _DEFAULT_MIGRATIONS_REF:
        _migrate_sqlite(active_engine)
        from cloud_hub.global_viral_scout import upgrade as _gvs_upgrade
        _gvs_upgrade(active_engine)  # Sprint 1: tabelas gvs_* aditivas
        from cloud_hub.viral_content_intelligence import upgrade as _vci_upgrade
        _vci_upgrade(active_engine)  # Sprint 2: tabela vci_analyses aditiva
        from cloud_hub.audience_comment_intelligence import upgrade as _aci_upgrade
        _aci_upgrade(active_engine)  # Sprint 3: tabelas aci_* aditivas
        print("\n✅ Migração concluída. Banco de dados atualizado.")
        return
    from cloud_hub.global_viral_scout import upgrade as _gvs_upgrade
    _gvs_upgrade(active_engine)  # Sprint 1: tabelas gvs_* aditivas
    from cloud_hub.viral_content_intelligence import upgrade as _vci_upgrade
    _vci_upgrade(active_engine)  # Sprint 2: tabela vci_analyses aditiva
    from cloud_hub.audience_comment_intelligence import upgrade as _aci_upgrade
    _aci_upgrade(active_engine)  # Sprint 3: tabelas aci_* aditivas
    with active_engine.connect() as conn:
        for name, sql in MIGRATIONS:
            try:
                print(f"  ▶ Aplicando: {name}...")
                conn.execute(text(sql))
                conn.commit()
                print(f"  ✅ {name}: OK")
            except Exception as e:
                conn.rollback()
                print(f"  ❌ Falha na migration '{name}': {e}")
                raise
    print("\n✅ Migração concluída. Banco de dados atualizado.")


def downgrade(target_engine=None):
    active_engine = target_engine or _get_default_engine()
    print("⏪ Iniciando Downgrade de Migração...")
    from cloud_hub.audience_comment_intelligence import downgrade as _aci_downgrade
    _aci_downgrade(active_engine)  # Sprint 3: remove só tabelas aci_*
    from cloud_hub.viral_content_intelligence import downgrade as _vci_downgrade
    _vci_downgrade(active_engine)  # Sprint 2: remove só vci_analyses
    from cloud_hub.global_viral_scout import downgrade as _gvs_downgrade
    _gvs_downgrade(active_engine)  # Sprint 1: remove só tabelas gvs_*
    if active_engine.dialect.name == "sqlite" and DOWNGRADE_MIGRATIONS is _DEFAULT_DOWNGRADE_REF:
        _downgrade_sqlite(active_engine)
        print("\n✅ Downgrade concluído.")
        return
    with active_engine.connect() as conn:
        for name, sql in DOWNGRADE_MIGRATIONS:
            try:
                print(f"  ▶ Revertendo: {name}...")
                conn.execute(text(sql))
                conn.commit()
                print(f"  ✅ {name}: OK")
            except Exception as e:
                conn.rollback()
                print(f"  ❌ Falha no downgrade '{name}': {e}")
                raise
    print("\n✅ Downgrade concluído.")

if __name__ == "__main__":
    from shared.env_loader import load_environment
    load_environment()
    migrate()
