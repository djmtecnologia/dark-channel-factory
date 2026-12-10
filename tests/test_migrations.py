"""
Testes da migration versionada de video_jobs.video_director_mode (Sprint 2.5 - Tarefa 2).
Executa em SQLite isolado (sem tocar em produção).
"""

import os
import uuid

import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.engine.url import make_url
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

import migrate_db


def test_migrations_registry_contains_video_director_mode_and_downgrade():
    upgrade_names = [name for name, _ in migrate_db.MIGRATIONS]
    downgrade_names = [name for name, _ in migrate_db.DOWNGRADE_MIGRATIONS]

    assert "video_director_mode_col" in upgrade_names
    assert "video_director_mode_check" in upgrade_names
    assert "video_director_mode_idx" in upgrade_names

    assert "video_director_mode_idx" in downgrade_names
    assert "video_director_mode_check" in downgrade_names
    assert "video_director_mode_col" in downgrade_names


def test_sqlite_upgrade_preserves_existing_rows_as_null_and_enforces_check(tmp_path):
    db_path = tmp_path / "migration_test.db"
    engine = create_engine(f"sqlite:///{db_path}")

    with engine.begin() as conn:
        # Simula tabela legada sem a coluna video_director_mode
        conn.execute(
            text(
                "CREATE TABLE video_jobs ("
                "id TEXT PRIMARY KEY, "
                "topic TEXT"
                ");"
            )
        )
        conn.execute(
            text("INSERT INTO video_jobs (id, topic) VALUES ('old-1', 'Legacy Job');")
        )

        # Aplica upgrade compatível com SQLite
        conn.execute(
            text(
                "ALTER TABLE video_jobs ADD COLUMN video_director_mode VARCHAR(32) "
                "CHECK (video_director_mode IS NULL OR video_director_mode IN ('legacy', 'director'));"
            )
        )
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_video_jobs_video_director_mode "
                "ON video_jobs (video_director_mode);"
            )
        )

        # Registro antigo deve permanecer NULL
        row = conn.execute(
            text("SELECT video_director_mode FROM video_jobs WHERE id = 'old-1';")
        ).fetchone()
        assert row is not None
        assert row[0] is None

        # Valores permitidos: 'legacy', 'director', NULL
        conn.execute(
            text(
                "INSERT INTO video_jobs (id, topic, video_director_mode) "
                "VALUES ('new-1', 'Director Job', 'director');"
            )
        )
        conn.execute(
            text(
                "INSERT INTO video_jobs (id, topic, video_director_mode) "
                "VALUES ('new-2', 'Legacy Explicit', 'legacy');"
            )
        )
        conn.execute(
            text(
                "INSERT INTO video_jobs (id, topic, video_director_mode) "
                "VALUES ('new-3', 'Null Explicit', NULL);"
            )
        )

    # Valor inválido deve ser rejeitado pelo CHECK constraint
    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO video_jobs (id, topic, video_director_mode) "
                    "VALUES ('bad-1', 'Invalid', 'invalid_mode');"
                )
            )

    # Downgrade remove índice e coluna
    with engine.begin() as conn:
        conn.execute(text("DROP INDEX IF EXISTS ix_video_jobs_video_director_mode;"))
        conn.execute(text("ALTER TABLE video_jobs DROP COLUMN video_director_mode;"))
        cols = conn.execute(text("PRAGMA table_info(video_jobs);")).fetchall()
        col_names = [c[1] for c in cols]
        assert "video_director_mode" not in col_names


def test_migrate_raises_and_does_not_print_success_on_unexpected_error(tmp_path, monkeypatch, capsys):
    db_path = tmp_path / "fail_migrate.db"
    engine = create_engine(f"sqlite:///{db_path}")

    monkeypatch.setattr(
        migrate_db,
        "MIGRATIONS",
        [("broken_step", "INVALID SQL SYNTAX THAT MUST FAIL;")],
    )

    with pytest.raises(SQLAlchemyError):
        migrate_db.migrate(target_engine=engine)

    captured = capsys.readouterr()
    assert "broken_step" in captured.out
    assert "Migração concluída" not in captured.out


def test_downgrade_raises_and_does_not_print_success_on_unexpected_error(tmp_path, monkeypatch, capsys):
    db_path = tmp_path / "fail_downgrade.db"
    engine = create_engine(f"sqlite:///{db_path}")

    monkeypatch.setattr(
        migrate_db,
        "DOWNGRADE_MIGRATIONS",
        [("broken_downgrade", "INVALID SQL SYNTAX THAT MUST FAIL;")],
    )

    with pytest.raises(SQLAlchemyError):
        migrate_db.downgrade(target_engine=engine)

    captured = capsys.readouterr()
    assert "broken_downgrade" in captured.out
    assert "Downgrade concluído" not in captured.out


_KNOWN_PRODUCTION_DB_NAMES = {
    "postgres",
    "prod",
    "production",
    "main",
    "primary",
    "dark_channel",
    "dark_channel_factory",
    "darkchannel",
}


def _require_validated_test_database_url() -> str:
    """
    Valida explicitamente TEST_DATABASE_URL antes de qualquer operação no PostgreSQL.

    Variáveis de ambiente exigidas:
    - TEST_DATABASE_URL: URL PostgreSQL exclusiva para testes (nunca usa DATABASE_URL como fallback).
    - ALLOW_DESTRUCTIVE_DB_TESTS=1: confirmação explícita de que o destino é um banco de testes
      onde schemas temporários podem ser criados e removidos.
    - PRODUCTION_DB_NAMES (opcional): lista separada por vírgula com nomes adicionais de bancos
      de produção a serem rejeitados.
    """
    test_db_url = os.getenv("TEST_DATABASE_URL")
    if not test_db_url or not test_db_url.startswith("postgresql"):
        pytest.skip(
            "TEST_DATABASE_URL (PostgreSQL isolado) não configurada; "
            "execução em PostgreSQL real pendente."
        )

    allow_destructive = (os.getenv("ALLOW_DESTRUCTIVE_DB_TESTS") or "").strip().lower()
    if allow_destructive not in {"1", "true"}:
        pytest.skip(
            "ALLOW_DESTRUCTIVE_DB_TESTS=1 não configurada; confirmação explícita "
            "de banco de testes obrigatória antes de criar/remover schemas."
        )

    parsed_test = make_url(test_db_url)
    db_name = (parsed_test.database or "").strip().lower()
    if not db_name:
        raise ValueError("TEST_DATABASE_URL deve especificar explicitamente o nome do banco de testes.")

    configured_prod = {
        name.strip().lower()
        for name in (os.getenv("PRODUCTION_DB_NAMES") or "").split(",")
        if name.strip()
    }
    rejected_names = _KNOWN_PRODUCTION_DB_NAMES | configured_prod
    if db_name in rejected_names:
        raise ValueError(
            f"TEST_DATABASE_URL aponta para nome de banco proibido/produção: '{db_name}'."
        )

    prod_db_url = os.getenv("DATABASE_URL")
    if prod_db_url and prod_db_url.startswith("postgresql"):
        parsed_prod = make_url(prod_db_url)
        if (
            (parsed_test.host or "").lower() == (parsed_prod.host or "").lower()
            and parsed_test.port == parsed_prod.port
            and db_name == (parsed_prod.database or "").strip().lower()
        ):
            raise ValueError(
                "TEST_DATABASE_URL não pode apontar para o mesmo banco configurado em DATABASE_URL."
            )

    return test_db_url


def _verify_connected_test_database(admin_engine, expected_db_name: str) -> None:
    """
    Confirma o nome real do banco conectado via SELECT current_database() antes de
    qualquer criação/remoção de schema.
    """
    with admin_engine.connect() as conn:
        actual_db = (conn.execute(text("SELECT current_database();")).scalar() or "").strip().lower()
    if actual_db != expected_db_name:
        raise ValueError(
            f"current_database()='{actual_db}' diverge do banco de testes esperado '{expected_db_name}'."
        )
    if actual_db in _KNOWN_PRODUCTION_DB_NAMES:
        raise ValueError(f"current_database()='{actual_db}' é um banco de produção proibido.")


def test_postgres_real_migration_upgrade_idempotency_and_downgrade():
    """
    Teste de integração real em PostgreSQL isolado por schema exclusivo (via TEST_DATABASE_URL).

    Regras de segurança:
    - TEST_DATABASE_URL e ALLOW_DESTRUCTIVE_DB_TESTS=1 são obrigatórias; nunca utiliza DATABASE_URL como fallback.
    - Nunca opera em produção nem no schema `public`.
    - Nunca executa DROP TABLE em tabelas preexistentes.
    - Cria um schema exclusivo temporário (`test_mig_<uuid>`), configura `search_path`
      para esse schema em todas as conexões do engine isolado e remove exclusivamente
      esse schema no bloco `finally`.
    - Documentação histórica: `migrate_db.migrate()` executa todas as migrations 001–008
      em sequência; por isso, o teste parte de uma estrutura legada mínima (`tenants`,
      `channels`, `video_jobs`) compatível com todas elas.
    """
    test_db_url = _require_validated_test_database_url()

    schema_name = f"test_mig_{uuid.uuid4().hex}"
    admin_engine = create_engine(test_db_url)
    isolated_engine = create_engine(test_db_url)

    @event.listens_for(isolated_engine, "connect")
    def _set_isolated_search_path(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute(f'SET search_path TO "{schema_name}"')
        finally:
            cursor.close()

    try:
        _verify_connected_test_database(
            admin_engine,
            (make_url(test_db_url).database or "").strip().lower(),
        )
        with admin_engine.begin() as conn:
            conn.execute(text(f'CREATE SCHEMA "{schema_name}";'))

        with isolated_engine.begin() as conn:
            current_schema = conn.execute(text("SELECT current_schema();")).scalar()
            assert current_schema == schema_name

            # Cria tabelas legadas mínimas compatíveis com as migrations 001-008
            conn.execute(text("CREATE TABLE tenants (id SERIAL PRIMARY KEY, name TEXT);"))
            conn.execute(text("CREATE TABLE channels (id SERIAL PRIMARY KEY, name TEXT);"))
            conn.execute(
                text(
                    "CREATE TABLE video_jobs ("
                    "id TEXT PRIMARY KEY, "
                    "topic TEXT, "
                    "error_message VARCHAR(255)"
                    ");"
                )
            )
            conn.execute(text("INSERT INTO video_jobs (id, topic) VALUES ('old-1', 'Legacy Job');"))

        # 1. Upgrade real executando migrate_db.migrate() (migrations 001-008) no schema isolado
        migrate_db.migrate(target_engine=isolated_engine)

        with isolated_engine.begin() as conn:
            # Preservação de registros existentes como NULL
            row = conn.execute(
                text("SELECT video_director_mode FROM video_jobs WHERE id = 'old-1';")
            ).fetchone()
            assert row is not None
            assert row[0] is None

            # Inserção com 'legacy', 'director' e NULL
            conn.execute(
                text(
                    "INSERT INTO video_jobs (id, topic, video_director_mode) "
                    "VALUES ('new-legacy', 'Legacy Explicit', 'legacy');"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO video_jobs (id, topic, video_director_mode) "
                    "VALUES ('new-director', 'Director Explicit', 'director');"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO video_jobs (id, topic, video_director_mode) "
                    "VALUES ('new-null', 'Null Explicit', NULL);"
                )
            )

            # Verificação de índice e constraint no catálogo do PostgreSQL restrito ao schema isolado
            idx = conn.execute(
                text(
                    "SELECT indexname FROM pg_indexes "
                    "WHERE schemaname = :schema "
                    "AND tablename = 'video_jobs' "
                    "AND indexname = 'ix_video_jobs_video_director_mode';"
                ),
                {"schema": schema_name},
            ).fetchone()
            assert idx is not None

            chk = conn.execute(
                text(
                    "SELECT c.conname FROM pg_constraint c "
                    "JOIN pg_namespace n ON n.oid = c.connamespace "
                    "WHERE n.nspname = :schema "
                    "AND c.conname = 'chk_video_jobs_video_director_mode';"
                ),
                {"schema": schema_name},
            ).fetchone()
            assert chk is not None

        # Rejeição de valores inválidos
        with pytest.raises(IntegrityError):
            with isolated_engine.begin() as conn:
                conn.execute(
                    text(
                        "INSERT INTO video_jobs (id, topic, video_director_mode) "
                        "VALUES ('bad-1', 'Invalid', 'invalid_mode');"
                    )
                )

        # 2. Reexecução idempotente do upgrade
        migrate_db.migrate(target_engine=isolated_engine)

        # 3. Downgrade real executando migrate_db.downgrade() no schema isolado
        migrate_db.downgrade(target_engine=isolated_engine)

        with isolated_engine.begin() as conn:
            idx_after = conn.execute(
                text(
                    "SELECT indexname FROM pg_indexes "
                    "WHERE schemaname = :schema "
                    "AND tablename = 'video_jobs' "
                    "AND indexname = 'ix_video_jobs_video_director_mode';"
                ),
                {"schema": schema_name},
            ).fetchone()
            assert idx_after is None

            chk_after = conn.execute(
                text(
                    "SELECT c.conname FROM pg_constraint c "
                    "JOIN pg_namespace n ON n.oid = c.connamespace "
                    "WHERE n.nspname = :schema "
                    "AND c.conname = 'chk_video_jobs_video_director_mode';"
                ),
                {"schema": schema_name},
            ).fetchone()
            assert chk_after is None

            col_after = conn.execute(
                text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = :schema "
                    "AND table_name = 'video_jobs' "
                    "AND column_name = 'video_director_mode';"
                ),
                {"schema": schema_name},
            ).fetchone()
            assert col_after is None

        # 4. Reexecução segura do downgrade
        migrate_db.downgrade(target_engine=isolated_engine)
    finally:
        isolated_engine.dispose()
        try:
            with admin_engine.begin() as conn:
                conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema_name}" CASCADE;'))
        finally:
            admin_engine.dispose()


def test_postgres_test_requires_test_database_url_without_database_url_fallback(monkeypatch):
    """
    Garante que o teste PostgreSQL exige TEST_DATABASE_URL e nunca usa DATABASE_URL
    como fallback (proteção contra execução acidental em produção).
    """
    monkeypatch.delenv("TEST_DATABASE_URL", raising=False)
    monkeypatch.setenv("ALLOW_DESTRUCTIVE_DB_TESTS", "1")
    monkeypatch.setenv("DATABASE_URL", "postgresql://prod-user:prod-pass@prod-host/prod-db")

    with pytest.raises(pytest.skip.Exception):
        test_postgres_real_migration_upgrade_idempotency_and_downgrade()


def test_postgres_guard_rejects_production_db_names_and_requires_confirmation(monkeypatch):
    """
    Garante que a validação rejeita bancos de produção conhecidos/configurados,
    rejeita colisão com DATABASE_URL e exige ALLOW_DESTRUCTIVE_DB_TESTS=1.
    """
    monkeypatch.setenv("TEST_DATABASE_URL", "postgresql://user:pass@localhost:5432/dark_channel_test")
    monkeypatch.delenv("ALLOW_DESTRUCTIVE_DB_TESTS", raising=False)
    with pytest.raises(pytest.skip.Exception):
        _require_validated_test_database_url()

    monkeypatch.setenv("ALLOW_DESTRUCTIVE_DB_TESTS", "1")
    assert _require_validated_test_database_url().endswith("/dark_channel_test")

    for forbidden in ("postgres", "prod", "production", "dark_channel_factory"):
        monkeypatch.setenv("TEST_DATABASE_URL", f"postgresql://user:pass@localhost:5432/{forbidden}")
        with pytest.raises(ValueError, match="proibido/produção"):
            _require_validated_test_database_url()

    monkeypatch.setenv("PRODUCTION_DB_NAMES", "custom_prod_db")
    monkeypatch.setenv("TEST_DATABASE_URL", "postgresql://user:pass@localhost:5432/custom_prod_db")
    with pytest.raises(ValueError, match="proibido/produção"):
        _require_validated_test_database_url()

    monkeypatch.setenv("TEST_DATABASE_URL", "postgresql://user:pass@db.internal:5432/app_staging")
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:pass@db.internal:5432/app_staging")
    with pytest.raises(ValueError, match="DATABASE_URL"):
        _require_validated_test_database_url()


def test_migration_008_check_query_scopes_by_conrelid_and_namespace():
    """
    Garante que a verificação da constraint na migration 008 filtra por
    pg_constraint.conrelid, tabela video_jobs e pg_namespace (current_schema()).
    """
    migrations_map = dict(migrate_db.MIGRATIONS)
    check_sql = migrations_map["video_director_mode_check"]

    assert "conrelid" in check_sql
    assert "pg_class" in check_sql
    assert "pg_namespace" in check_sql
    assert "video_jobs" in check_sql
    assert "current_schema()" in check_sql


def test_postgres_homonymous_constraint_in_other_schema_does_not_block_migration():
    """
    Simula uma constraint homônima `chk_video_jobs_video_director_mode` em outro schema
    e confirma que a migration 008 ainda cria a constraint na tabela `video_jobs` do schema isolado.
    """
    test_db_url = _require_validated_test_database_url()

    other_schema = f"test_other_{uuid.uuid4().hex}"
    target_schema = f"test_mig_{uuid.uuid4().hex}"
    admin_engine = create_engine(test_db_url)
    isolated_engine = create_engine(test_db_url)

    @event.listens_for(isolated_engine, "connect")
    def _set_isolated_search_path(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute(f'SET search_path TO "{target_schema}"')
        finally:
            cursor.close()

    try:
        _verify_connected_test_database(
            admin_engine,
            (make_url(test_db_url).database or "").strip().lower(),
        )
        with admin_engine.begin() as conn:
            conn.execute(text(f'CREATE SCHEMA "{other_schema}";'))
            conn.execute(text(f'CREATE SCHEMA "{target_schema}";'))
            conn.execute(
                text(
                    f'CREATE TABLE "{other_schema}".video_jobs ('
                    "id TEXT PRIMARY KEY, "
                    "video_director_mode VARCHAR(32), "
                    "CONSTRAINT chk_video_jobs_video_director_mode "
                    "CHECK (video_director_mode IS NULL OR video_director_mode IN ('legacy', 'director'))"
                    ");"
                )
            )

        with isolated_engine.begin() as conn:
            conn.execute(text("CREATE TABLE tenants (id SERIAL PRIMARY KEY, name TEXT);"))
            conn.execute(text("CREATE TABLE channels (id SERIAL PRIMARY KEY, name TEXT);"))
            conn.execute(
                text(
                    "CREATE TABLE video_jobs ("
                    "id TEXT PRIMARY KEY, "
                    "topic TEXT, "
                    "error_message VARCHAR(255)"
                    ");"
                )
            )

        migrate_db.migrate(target_engine=isolated_engine)

        with isolated_engine.begin() as conn:
            chk = conn.execute(
                text(
                    "SELECT c.conname FROM pg_constraint c "
                    "JOIN pg_class t ON t.oid = c.conrelid "
                    "JOIN pg_namespace n ON n.oid = t.relnamespace "
                    "WHERE n.nspname = :schema "
                    "AND t.relname = 'video_jobs' "
                    "AND c.conname = 'chk_video_jobs_video_director_mode';"
                ),
                {"schema": target_schema},
            ).fetchone()
            assert chk is not None
    finally:
        isolated_engine.dispose()
        try:
            with admin_engine.begin() as conn:
                conn.execute(text(f'DROP SCHEMA IF EXISTS "{target_schema}" CASCADE;'))
                conn.execute(text(f'DROP SCHEMA IF EXISTS "{other_schema}" CASCADE;'))
        finally:
            admin_engine.dispose()


def test_factory_service_blocks_startup_on_migration_009_failure(tmp_path):
    """
    Item 1 (Complemento de Homologação):
    - Simula falha na Migration 009 durante inicialização do factory_service.py.
    - Confirma que Factory Service NÃO inicia (exit code != 0).
    - Confirma que GlobalScheduler não é iniciado e nenhum job novo é criado.
    - Confirma preservação de dados existentes e sanitização de segredos no traceback.
    """
    import subprocess
    import sys
    from sqlmodel import SQLModel, Session, select
    from cloud_hub.models import Channel, Tenant, VideoJob

    db_path = tmp_path / "factory_mig_fail.db"
    db_url = f"sqlite:///{db_path.as_posix()}"

    # Prepara banco com 1 canal ativo e 1 job histórico que deve permanecer intacto
    seed_engine = create_engine(db_url)
    SQLModel.metadata.create_all(seed_engine)
    with Session(seed_engine) as s:
        tenant = Tenant(name="FailMig Tenant", email="failmig@test.local")
        s.add(tenant)
        s.commit()
        s.refresh(tenant)
        ch = Channel(
            tenant_id=tenant.id,
            name="FailMig Channel",
            market_region="US",
            language="en-US",
            niche="Tech",
            active=True,
        )
        s.add(ch)
        s.commit()
        s.refresh(ch)
        hist_job = VideoJob(
            channel_id=ch.id,
            topic="Historical Job Before Migration Failure",
            status="PUBLISHED",
            video_type="LONG",
            target_language="en-US",
        )
        s.add(hist_job)
        s.commit()
        hist_job_id = hist_job.id
    seed_engine.dispose()

    runner = tmp_path / "run_factory_fail.py"
    runner.write_text(
        "import os, sys\n"
        "sys.path.insert(0, os.getcwd())\n"
        "import migrate_db\n"
        "def _boom(target_engine=None):\n"
        "    raise RuntimeError('Migration 009 failed on postgresql://admin:TOP_SECRET_PASS_999@10.0.0.5/db')\n"
        "migrate_db.migrate = _boom\n"
        "import factory_service\n"
        "factory_service.run_service_loop()\n",
        encoding="utf-8",
    )

    env = os.environ.copy()
    env["DATABASE_URL"] = db_url
    env["MOCK_LLM"] = "true"
    env["DRY_RUN"] = "true"
    env["FAKE_API_SECRET"] = "MY_SUPER_SECRET_TOKEN_12345"

    proc = subprocess.run(
        [sys.executable, str(runner)],
        cwd=os.getcwd(),
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )

    combined_output = (proc.stdout or "") + "\n" + (proc.stderr or "")
    assert proc.returncode != 0, f"Esperado exit code != 0, obtido {proc.returncode}"
    assert "MODO SERVIÇO 24/7" not in combined_output
    assert "Inicialização bloqueada" in combined_output
    assert "TOP_SECRET_PASS_999" not in combined_output
    assert (
        "postgresql://admin:***@10.0.0.5/db" in combined_output
        or "postgresql://admin:[REDACTED]@10.0.0.5/db" in combined_output
    )

    # Confirma que nenhum job novo foi criado e o histórico permanece intacto
    verify_engine = create_engine(db_url)
    with Session(verify_engine) as s:
        jobs = s.exec(select(VideoJob)).all()
        assert len(jobs) == 1
        assert jobs[0].id == hist_job_id
        assert jobs[0].topic == "Historical Job Before Migration Failure"
    verify_engine.dispose()


def test_migration_010_job_lifecycle_upgrade_idempotency_and_downgrade(tmp_path):
    """
    Valida Migration 010 (Prompt 3):
    - Upgrade idempotente sobre banco legado com jobs históricos.
    - Criação de worker_nodes e video_job_attempts + colunas em video_jobs.
    - Índice único parcial uq_video_job_attempts_one_active impede duas tentativas ativas para o mesmo job.
    - Downgrade limpa objetos da Migration 010 preservando jobs históricos.
    """
    db_path = tmp_path / "mig010.db"
    engine = create_engine(f"sqlite:///{db_path}")

    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE tenants (id CHAR(32) PRIMARY KEY, name TEXT);"))
        conn.execute(text("CREATE TABLE channels (id CHAR(32) PRIMARY KEY, tenant_id CHAR(32), name TEXT, market_region TEXT);"))
        conn.execute(text("CREATE TABLE video_jobs (id CHAR(32) PRIMARY KEY, channel_id CHAR(32), topic TEXT, status TEXT);"))
        conn.execute(text("INSERT INTO tenants (id, name) VALUES ('t1', 'Legacy Tenant');"))
        conn.execute(text("INSERT INTO channels (id, tenant_id, name, market_region) VALUES ('c1', 't1', 'Legacy Ch', 'US');"))
        conn.execute(text("INSERT INTO video_jobs (id, channel_id, topic, status) VALUES ('j1', 'c1', 'Historical Job', 'PUBLISHED');"))

    # Executa 2x para provar idempotência
    migrate_db.migrate(engine)
    migrate_db.migrate(engine)

    with engine.begin() as conn:
        # Preservação do job histórico
        row = conn.execute(text("SELECT id, topic, fencing_token, attempt_count FROM video_jobs WHERE id = 'j1';")).fetchone()
        assert row == ("j1", "Historical Job", 0, 0)

        # Insere primeira tentativa ativa
        conn.execute(
            text(
                "INSERT INTO video_job_attempts "
                "(attempt_id, job_id, worker_id, tenant_id, channel_id, attempt_number, fencing_token, status, is_active, claimed_at, heartbeat_at, lease_expires_at) "
                "VALUES ('a1', 'j1', 'w1', 't1', 'c1', 1, 1, 'CLAIMED', 1, '2026-07-01 00:00:00', '2026-07-01 00:00:00', '2026-07-01 00:15:00');"
            )
        )

    # Segunda tentativa ativa simultânea para o mesmo job deve ser bloqueada pelo índice parcial UNIQUE
    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO video_job_attempts "
                    "(attempt_id, job_id, worker_id, tenant_id, channel_id, attempt_number, fencing_token, status, is_active, claimed_at, heartbeat_at, lease_expires_at) "
                    "VALUES ('a2', 'j1', 'w2', 't1', 'c1', 2, 2, 'CLAIMED', 1, '2026-07-01 00:00:00', '2026-07-01 00:00:00', '2026-07-01 00:15:00');"
                )
            )

    # Downgrade remove tabelas/colunas da Migration 010 preservando o job histórico
    migrate_db.downgrade(engine)
    with engine.begin() as conn:
        tables = {r[0] for r in conn.execute(text("SELECT name FROM sqlite_master WHERE type='table';")).fetchall()}
        assert "video_job_attempts" not in tables
        assert "worker_nodes" not in tables
        cols = [r[1] for r in conn.execute(text("PRAGMA table_info(video_jobs);")).fetchall()]
        assert "fencing_token" not in cols
        assert "active_attempt_id" not in cols
        hist = conn.execute(text("SELECT id, topic FROM video_jobs;")).fetchall()
        assert hist == [("j1", "Historical Job")]
    engine.dispose()

