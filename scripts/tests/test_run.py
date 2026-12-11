"""Unit tests for the one-command launcher (scripts/run.py): pure planning logic, no processes."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

_PATH = Path(__file__).resolve().parents[1] / "run.py"
_spec = importlib.util.spec_from_file_location("raas_run", _PATH)
assert _spec is not None
assert _spec.loader is not None
run = importlib.util.module_from_spec(_spec)
sys.modules["raas_run"] = run
_spec.loader.exec_module(run)


def test_parse_env_file_handles_comments_quotes_and_export() -> None:
    text = """
# comment
RAAS_A=1
export RAAS_B="two words"
RAAS_C='single'
RAAS_D=value # inline comment
RAAS_E=has#hash
RAAS_BLOB=DefaultEndpointsProtocol=http;AccountName=dev;BlobEndpoint=http://x:1/dev;
not a line
=novalue
"""
    assert run.parse_env_file(text) == {
        "RAAS_A": "1",
        "RAAS_B": "two words",
        "RAAS_C": "single",
        "RAAS_D": "value",
        "RAAS_E": "has#hash",
        "RAAS_BLOB": "DefaultEndpointsProtocol=http;AccountName=dev;BlobEndpoint=http://x:1/dev;",
    }


def test_env_precedence_dotenv_then_process_then_launcher() -> None:
    env = run.build_env(
        base={"RAAS_API_MODE": "mock", "PATH": "/bin"},
        dotenv={"RAAS_API_MODE": "dotenv", "RAAS_DATABASE_URL": "postgresql://db"},
        overrides={"RAAS_API_MODE": "live"},
    )
    assert env == {"RAAS_API_MODE": "live", "PATH": "/bin", "RAAS_DATABASE_URL": "postgresql://db"}


def test_live_flag_switches_web_to_the_real_api() -> None:
    assert run.launcher_overrides(run.parse_args(["--live"]))["RAAS_API_MODE"] == "live"
    assert "RAAS_API_MODE" not in run.launcher_overrides(run.parse_args([]))


def test_no_infra_defaults_to_local_blobs_unless_configured() -> None:
    keyless = {
        "RAAS_EMBEDDING_BACKEND": "hash",
        "RAAS_LLM_BACKEND": "offline",
        "RAAS_MALWARE_SCANNER": "none",
        "RAAS_RERANKER_BACKEND": "none",
    }
    defaults = run.launcher_defaults(run.parse_args(["--no-infra"]))
    assert defaults == {**keyless, "RAAS_BLOB_BACKEND": "local"}
    assert run.launcher_defaults(run.parse_args([])) == keyless
    env = run.build_env({}, {**defaults, "RAAS_BLOB_BACKEND": "azure"}, {})
    assert env["RAAS_BLOB_BACKEND"] == "azure"  # an explicit .env value wins


def test_modes_are_mutually_exclusive() -> None:
    with pytest.raises(SystemExit):
        run.parse_args(["--docker", "--no-infra"])


def test_native_plan_on_posix() -> None:
    services = run.plan_services(run.parse_args([]), windows=False)
    assert [s.name for s in services] == ["api", "worker", "mcp", "web"]
    api, worker, mcp, web = services
    assert mcp.argv[-3:] == ["python", "-m", "raas_mcp"]
    assert mcp.health_url == "http://localhost:8090/healthz"
    assert api.argv[:3] == ["uv", "run", "--no-sync"]
    assert "--reload" in api.argv
    assert "--loop" not in api.argv
    assert api.health_url == "http://localhost:8000/readyz"
    assert worker.argv[-2:] == ["--app=raas_worker.app.app", "worker"]
    assert worker.health_url == ""
    assert web.argv[-2:] == ["--port", "3000"]
    assert web.env["RAAS_API_BASE_URL"] == "http://localhost:8000"


def test_native_plan_on_windows_uses_a_selector_loop_for_psycopg() -> None:
    api = run.plan_services(run.parse_args(["--no-reload", "--api-port", "9000"]), windows=True)[0]
    assert api.argv[-2:] == ["--loop", "asyncio:SelectorEventLoop"]
    assert "--reload" not in api.argv
    assert "9000" in api.argv


def test_process_groups_per_platform() -> None:
    assert run.popen_options(windows=False) == {"start_new_session": True}
    assert run.popen_options(windows=True) == {"creationflags": run.CREATE_NEW_PROCESS_GROUP}
    assert run.force_kill_command(42) == ["taskkill", "/T", "/F", "/PID", "42"]


def test_infra_sets() -> None:
    assert run.infra_services(full=False) == ["postgres", "qdrant", "redis", "azurite"]
    assert run.infra_services(full=True)[-3:] == ["keycloak", "litellm", "mailpit"]


def test_compose_command_uses_env_file_only_when_present(tmp_path: Path) -> None:
    missing = run.compose_command(tmp_path / ".env", "up")
    assert "--env-file" not in missing
    assert missing[-1] == "up"
    env_file = tmp_path / ".env"
    env_file.write_text("A=1\n")
    assert run.compose_command(env_file, "up")[4:6] == ["--env-file", str(env_file)]


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("postgresql+psycopg://u:p@db.internal:6543/raas", ("db.internal", 6543)),
        ("postgresql://localhost/raas", ("localhost", 5432)),
    ],
)
def test_database_address(url: str, expected: tuple[str, int]) -> None:
    assert run.database_address(url) == expected


@pytest.mark.parametrize(
    ("output", "ok"),
    [
        ("v22.19.0\n", True),
        ("v24.1.0", True),
        ("v22.18.9", False),
        ("v20.11.1", False),
        ("", False),
    ],
)
def test_node_version_check(output: str, ok: bool) -> None:
    assert run.node_version_ok(output) is ok
