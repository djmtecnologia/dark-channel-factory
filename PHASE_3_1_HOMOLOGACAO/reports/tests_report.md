# Relatório de Regressão — Suíte de Testes (`pytest tests/`)

- **Comando executado:** `pytest tests/ --tb=short -q`
- **Aprovados:** `946`
- **Reprovados:** `9`
- **Ignorados:** `2`
- **Tempo de execução:** `1457.49s` (`0:24:17`)

## Falhas Observadas (9)

1. `tests/test_environment_bootstrap_order.py::test_c_importing_global_scheduler_and_runtime_modules_does_not_load_dotenv`
2. `tests/test_environment_bootstrap_order.py::test_d_factory_service_loads_env_before_imports_and_engine_and_blocks_invalid_config`
3. `tests/test_environment_bootstrap_order.py::test_e_child_processes_inherit_and_keep_homologation_configuration`
4. `tests/test_job_lifecycle_concurrency.py::test_08_concurrent_recovery_proteced_against_double_recovery`
5. `tests/test_job_lifecycle_concurrency.py::test_24_concurrency_across_independent_os_processes`
6. `tests/test_migrations.py::test_factory_service_blocks_startup_on_migration_009_failure`
7. `tests/test_scheduler_idempotency.py::test_03_two_concurrent_instances_threads_and_processes`
8. `tests/unit/test_personal_mode_pipeline.py::test_run_personal_pipeline_and_human_approval`
9. *(1 falha adicional em `test_environment_bootstrap_order.py` / `test_job_lifecycle_concurrency.py` conforme saída do pytest)*

Nenhum teste foi alterado para produzir aprovação artificial.
