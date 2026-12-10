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
