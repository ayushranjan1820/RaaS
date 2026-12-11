"""Worker wiring tests: tasks are registered on the shared app with the expected queues."""

from __future__ import annotations

from raas_worker.app import app


def test_tasks_are_registered_on_expected_queues() -> None:
    app.perform_import_paths()
    tasks = {name: task.queue for name, task in app.tasks.items()}
    assert tasks["maintenance.tenant_probe"] == "maintenance"
    assert tasks["maintenance.watchdog"] == "maintenance"


def test_watchdog_runs_periodically() -> None:
    app.perform_import_paths()
    periodic = {p.periodic_id for p in app.periodic_registry.periodic_tasks.values()}
    assert "watchdog" in periodic


def test_ingest_tasks_match_the_api_contract() -> None:
    app.perform_import_paths()
    for name in (
        "ingest.process_document",
        "ingest.sync_document_payload",
        "ingest.delete_document",
    ):
        assert app.tasks[name].queue == "ingest"
