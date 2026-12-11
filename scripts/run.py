"""
One-command local launcher for RaaS (used by ./run.sh and run.bat).

    ./run.sh                 infrastructure in Docker, api + worker + web native with hot reload
    ./run.sh --live          ... and the web app talks to the real API instead of mock data
    ./run.sh --full          ... plus Keycloak, LiteLLM and Mailpit
    ./run.sh --no-infra      use the Postgres/Qdrant/Redis already configured in .env (no Docker)
    ./run.sh --docker        everything in containers (docker compose --profile app up --build)
    ./run.sh stop            stop the local infrastructure containers

Ctrl+C stops every process the launcher started. Standard library only, so it runs before any
project dependency is installed; it is started by uv on the interpreter pinned in .python-version.
"""

from __future__ import annotations

import argparse
import functools
import os
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
COMPOSE_FILE = ROOT / "deploy" / "compose" / "docker-compose.yml"
ENV_FILE = ROOT / ".env"
ENV_EXAMPLE = ROOT / ".env.example"

CORE_INFRA = ("postgres", "qdrant", "redis", "azurite")
EXTRA_INFRA = ("keycloak", "litellm", "mailpit")
MIN_NODE = (22, 19)
STOP_GRACE_SECONDS = 10.0
HEALTH_TIMEOUT_SECONDS = 180.0

# Windows: CREATE_NEW_PROCESS_GROUP lets us send CTRL_BREAK to a child and its descendants.
CREATE_NEW_PROCESS_GROUP = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)

# Dependencies are synced once up front; concurrent `uv run` syncs would race on the venv.
UV_RUN = ("uv", "run", "--no-sync")

MCP_PORT = 8090  # the MCP gateway (RAAS_MCP_GATEWAY_URL in .env.example points here)
COLORS = {"api": "36", "worker": "35", "mcp": "34", "web": "32", "setup": "33", "launcher": "1;37"}


class LauncherError(Exception):
    """A failure with a message the user can act on (printed without a traceback)."""


class Shutdown(Exception):
    """Raised from the SIGTERM handler so the launcher tears down like on Ctrl+C."""


# ---------------------------------------------------------------------------------------------
# Pure helpers (unit-tested in scripts/tests/test_run.py)
# ---------------------------------------------------------------------------------------------


def parse_env_file(text: str) -> dict[str, str]:
    """Parse a dotenv file: KEY=VALUE, optional `export`, quotes, and full-line/inline comments."""
    values: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].lstrip()
        key, sep, value = line.partition("=")
        key = key.strip()
        if not sep or not key.replace("_", "").isalnum():
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        else:
            hash_at = value.find(" #")
            if hash_at != -1:
                value = value[:hash_at].rstrip()
        values[key] = value
    return values


def build_env(
    base: Mapping[str, str], dotenv: Mapping[str, str], overrides: Mapping[str, str]
) -> dict[str, str]:
    """Process environment beats .env (as with pydantic-settings); launcher overrides beat both."""
    env = dict(dotenv)
    env.update(base)
    env.update(overrides)
    return env


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="run",
        description="Start the whole RaaS application with one command.",
        epilog="Examples: ./run.sh | ./run.sh --live | run.bat --no-infra | ./run.sh stop",
    )
    parser.add_argument(
        "command", nargs="?", choices=("up", "stop"), default="up", help="default: up"
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--docker", action="store_true", help="run everything in containers (builds images)"
    )
    mode.add_argument(
        "--no-infra",
        action="store_true",
        help="skip Docker; use the Postgres/Qdrant/Redis configured in .env",
    )
    parser.add_argument(
        "--full", action="store_true", help="also start Keycloak, LiteLLM and Mailpit"
    )
    parser.add_argument(
        "--live", action="store_true", help="web app uses the real API (RAAS_API_MODE=live)"
    )
    parser.add_argument("--no-seed", action="store_true", help="skip seeding the demo tenant")
    parser.add_argument("--skip-install", action="store_true", help="skip uv sync / pnpm install")
    parser.add_argument("--no-reload", action="store_true", help="disable API hot reload")
    parser.add_argument(
        "--stop-infra", action="store_true", help="stop infrastructure containers on exit"
    )
    parser.add_argument("--api-port", type=int, default=8000)
    parser.add_argument("--web-port", type=int, default=3000)
    return parser.parse_args(list(argv))


def compose_command(env_file: Path, *args: str) -> list[str]:
    command = ["docker", "compose", "-f", str(COMPOSE_FILE)]
    if env_file.exists():
        command += ["--env-file", str(env_file)]
    return command + list(args)


def infra_services(full: bool) -> list[str]:
    return list(CORE_INFRA + EXTRA_INFRA) if full else list(CORE_INFRA)


@dataclass(frozen=True)
class Service:
    name: str
    argv: list[str]
    health_url: str
    env: dict[str, str] = field(default_factory=dict)


def plan_services(
    args: argparse.Namespace, *, windows: bool, python_base: Sequence[str] = UV_RUN
) -> list[Service]:
    """The three long-running processes for native mode, in start order."""
    uv = list(python_base)
    api = [
        *uv,
        "--package",
        "raas-api",
        "uvicorn",
        "raas_api.main:app",
        "--port",
        str(args.api_port),
    ]
    if not args.no_reload:
        api += ["--reload", "--reload-dir", "apps/api/src", "--reload-dir", "packages/core/src"]
    if windows:
        # psycopg's async mode cannot use the Proactor loop that uvicorn picks on Windows.
        api += ["--loop", "asyncio:SelectorEventLoop"]
    worker = [
        *uv,
        "--package",
        "raas-worker",
        "procrastinate",
        "--app=raas_worker.app.app",
        "worker",
    ]
    gateway = [*uv, "--package", "raas-mcp", "python", "-m", "raas_mcp"]
    web = ["pnpm", "--filter", "@raas/web", "exec", "next", "dev", "--port", str(args.web_port)]
    api_url = f"http://localhost:{args.api_port}"
    return [
        Service("api", api, f"{api_url}/readyz"),
        Service("worker", worker, ""),
        Service("mcp", gateway, f"http://localhost:{MCP_PORT}/healthz"),
        Service(
            "web",
            web,
            f"http://localhost:{args.web_port}/api/health",
            env={"RAAS_API_BASE_URL": api_url, "PORT": str(args.web_port)},
        ),
    ]


def launcher_overrides(args: argparse.Namespace) -> dict[str, str]:
    overrides = {
        "PYTHONUNBUFFERED": "1",
        "RAAS_ENVIRONMENT": "local",
        "NEXT_TELEMETRY_DISABLED": "1",
    }
    if args.live:
        overrides["RAAS_API_MODE"] = "live"
    return overrides


def launcher_defaults(args: argparse.Namespace) -> dict[str, str]:
    """Lowest-precedence values: anything in .env or the shell wins over these."""
    # Keyless local runs: deterministic embeddings, the offline drafter, no malware scanner, no
    # reranker. Override in .env (e.g. RAAS_EMBEDDING_BACKEND=litellm, RAAS_LLM_BACKEND=litellm,
    # RAAS_MALWARE_SCANNER=clamav, RAAS_RERANKER_BACKEND=tei).
    defaults: dict[str, str] = {
        "RAAS_EMBEDDING_BACKEND": "hash",
        "RAAS_LLM_BACKEND": "offline",
        "RAAS_MALWARE_SCANNER": "none",
        "RAAS_RERANKER_BACKEND": "none",
    }
    if args.no_infra:
        # No Azurite without Docker: keep uploads on the local filesystem instead.
        defaults["RAAS_BLOB_BACKEND"] = "local"
    return defaults


def popen_options(*, windows: bool) -> dict[str, Any]:
    """Start each service in its own process group so it can be stopped with its children."""
    if windows:
        return {"creationflags": CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


def force_kill_command(pid: int) -> list[str]:
    """Windows fallback when CTRL_BREAK is ignored: kill the whole process tree."""
    return ["taskkill", "/T", "/F", "/PID", str(pid)]


def database_address(url: str) -> tuple[str, int]:
    parts = urlsplit(url)
    return parts.hostname or "localhost", parts.port or 5432


def node_version_ok(version_output: str, minimum: tuple[int, int] = MIN_NODE) -> bool:
    try:
        major, minor = (int(p) for p in version_output.strip().lstrip("v").split(".")[:2])
    except ValueError:
        return False
    return (major, minor) >= minimum


# ---------------------------------------------------------------------------------------------
# Console output
# ---------------------------------------------------------------------------------------------


class Console:
    def __init__(self, stream: IO[str] = sys.stdout) -> None:
        self.stream = stream
        self.lock = threading.Lock()
        self.width = max(len(name) for name in COLORS)
        self.color = self._color_enabled()

    def _color_enabled(self) -> bool:
        if os.environ.get("NO_COLOR"):
            return False
        if os.environ.get("FORCE_COLOR"):
            return True
        if not hasattr(self.stream, "isatty") or not self.stream.isatty():
            return False
        if os.name == "nt":
            return _enable_windows_vt()
        return True

    def line(self, name: str, text: str) -> None:
        label = name.ljust(self.width)
        prefix = f"\x1b[{COLORS.get(name, '0')}m{label} |\x1b[0m" if self.color else f"{label} |"
        with self.lock:
            self.stream.write(f"{prefix} {text.rstrip()}\n")
            self.stream.flush()

    def say(self, text: str) -> None:
        self.line("launcher", text)


def _enable_windows_vt() -> bool:
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        handle = kernel32.GetStdHandle(-11)  # STD_OUTPUT_HANDLE
        mode = ctypes.c_uint32()
        if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            return False
        return bool(kernel32.SetConsoleMode(handle, mode.value | 0x0004))  # VT processing
    except AttributeError, OSError:
        return False


# ---------------------------------------------------------------------------------------------
# Process supervision
# ---------------------------------------------------------------------------------------------


def resolve_executable(name: str, hint: str) -> str:
    """Absolute path of a tool on PATH (finds pnpm.cmd / uv.exe on Windows)."""
    path = shutil.which(name)
    if path is None:
        raise LauncherError(f"`{name}` was not found on PATH. {hint}")
    return path


def with_resolved_executable(argv: Sequence[str]) -> list[str]:
    return [resolve_executable(argv[0], ""), *argv[1:]]


class Supervisor:
    def __init__(self, console: Console, env: Mapping[str, str]) -> None:
        self.console = console
        self.env = dict(env)
        self.procs: dict[str, subprocess.Popen[str]] = {}
        self.readers: list[threading.Thread] = []
        self.windows = os.name == "nt"

    def start(self, service: Service) -> None:
        env = {**self.env, **service.env}
        proc = subprocess.Popen(
            with_resolved_executable(service.argv),
            cwd=ROOT,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            **popen_options(windows=self.windows),
        )
        self.procs[service.name] = proc
        reader = threading.Thread(
            target=self._pump, args=(service.name, proc), name=f"log-{service.name}", daemon=True
        )
        reader.start()
        self.readers.append(reader)

    def _pump(self, name: str, proc: subprocess.Popen[str]) -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            self.console.line(name, line)

    def first_exited(self) -> tuple[str, int] | None:
        for name, proc in self.procs.items():
            code = proc.poll()
            if code is not None:
                return name, code
        return None

    def stop_all(self) -> None:
        running = {n: p for n, p in self.procs.items() if p.poll() is None}
        if running:
            self.console.say(f"stopping {', '.join(running)} ...")
        for proc in running.values():
            self._signal(proc)
        deadline = time.monotonic() + STOP_GRACE_SECONDS
        for name, proc in running.items():
            try:
                proc.wait(timeout=max(0.1, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                self.console.say(f"{name} did not stop in {STOP_GRACE_SECONDS:.0f}s; killing it")
                self._kill(proc)
        for reader in self.readers:
            reader.join(timeout=2)

    def _signal(self, proc: subprocess.Popen[str]) -> None:
        try:
            if self.windows:
                proc.send_signal(signal.CTRL_BREAK_EVENT)  # type: ignore[attr-defined]
            else:
                os.killpg(proc.pid, signal.SIGTERM)
        except ProcessLookupError, OSError:
            pass

    def _kill(self, proc: subprocess.Popen[str]) -> None:
        try:
            if self.windows:
                subprocess.run(force_kill_command(proc.pid), capture_output=True, check=False)
            else:
                os.killpg(proc.pid, signal.SIGKILL)
            proc.wait(timeout=5)
        except ProcessLookupError, OSError, subprocess.TimeoutExpired:
            pass


# ---------------------------------------------------------------------------------------------
# Steps
# ---------------------------------------------------------------------------------------------


def run_step(
    console: Console, title: str, argv: Sequence[str], env: Mapping[str, str], hint: str = ""
) -> None:
    console.say(title)
    proc = subprocess.Popen(
        with_resolved_executable(argv),
        cwd=ROOT,
        env=dict(env),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert proc.stdout is not None
    for line in proc.stdout:
        console.line("setup", line)
    if proc.wait() != 0:
        raise LauncherError(f"{title} failed (exit {proc.returncode}). {hint}".strip())


def wait_until(
    check: Callable[[], bool],
    *,
    timeout: float,
    what: str,
    supervisor: Supervisor | None = None,
) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if supervisor is not None and (dead := supervisor.first_exited()) is not None:
            raise LauncherError(f"{dead[0]} exited with code {dead[1]} before {what} was ready")
        if check():
            return
        time.sleep(0.5)
    raise LauncherError(f"Timed out after {timeout:.0f}s waiting for {what}")


def http_ok(url: str) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=2) as response:  # noqa: S310 - localhost only
            return bool(response.status == 200)
    except urllib.error.URLError, OSError, ValueError:
        return False


def tcp_open(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=1):
            return True
    except OSError:
        return False


def ensure_env_file(console: Console) -> None:
    if not ENV_FILE.exists():
        shutil.copyfile(ENV_EXAMPLE, ENV_FILE)
        console.say("created .env from .env.example (local defaults; edit it to customise)")


def check_prerequisites(args: argparse.Namespace, console: Console) -> None:
    resolve_executable("uv", "Install it: https://docs.astral.sh/uv/getting-started/installation/")
    if args.docker or not args.no_infra:
        docker = resolve_executable(
            "docker", "Install Docker Desktop, or pass --no-infra to use existing services."
        )
        probe = subprocess.run(
            [docker, "info", "--format", "{{.ServerVersion}}"],
            capture_output=True,
            text=True,
            check=False,
        )
        if probe.returncode != 0:
            raise LauncherError(
                "Docker is installed but its daemon is not reachable. Start Docker Desktop, "
                "or pass --no-infra to use the services configured in .env."
            )
    if not args.docker:
        node = resolve_executable("node", "Install Node.js >= 22.19 (https://nodejs.org).")
        version = subprocess.run(
            [node, "--version"], capture_output=True, text=True, check=False
        ).stdout
        if not node_version_ok(version):
            raise LauncherError(f"Node.js >= 22.19 is required (found {version.strip()}).")
        resolve_executable("pnpm", "Enable it with `corepack enable` (ships with Node.js).")
    for port in (args.api_port, args.web_port, MCP_PORT):
        if not args.docker and tcp_open("127.0.0.1", port):
            raise LauncherError(
                f"Port {port} is already in use. Stop whatever is using it, or pass "
                "--api-port/--web-port."
            )
    console.say("prerequisites OK")


def install_dependencies(console: Console, env: Mapping[str, str]) -> None:
    run_step(console, "syncing Python dependencies (uv)", ["uv", "sync", "--all-packages"], env)
    marker = ROOT / "node_modules" / ".modules.yaml"
    lockfile = ROOT / "pnpm-lock.yaml"
    if not marker.exists() or lockfile.stat().st_mtime > marker.stat().st_mtime:
        run_step(
            console,
            "installing JS dependencies (pnpm)",
            ["pnpm", "install", "--frozen-lockfile"],
            env,
        )


def start_infrastructure(
    args: argparse.Namespace, console: Console, env: Mapping[str, str]
) -> None:
    services = infra_services(args.full)
    run_step(
        console,
        f"starting infrastructure: {', '.join(services)}",
        compose_command(ENV_FILE, "up", "-d", "--wait", *services),
        env,
    )


def prepare_database(args: argparse.Namespace, console: Console, env: Mapping[str, str]) -> None:
    host, port = database_address(env.get("RAAS_MIGRATOR_DATABASE_URL", "postgresql://localhost"))
    wait_until(lambda: tcp_open(host, port), timeout=60, what=f"Postgres at {host}:{port}")
    bootstrap_hint = (
        "If this is your own Postgres, run deploy/sql/bootstrap.sql as an admin first "
        "(see deploy/compose/README.md) and check the RAAS_*_DATABASE_URL values in .env."
    )
    run_step(
        console,
        "applying database migrations",
        [
            *UV_RUN,
            "--package",
            "raas-api",
            "alembic",
            "-c",
            "apps/api/alembic.ini",
            "upgrade",
            "heads",
        ],
        env,
        bootstrap_hint if args.no_infra else "",
    )
    if not args.no_seed:
        run_step(
            console,
            "seeding the Acme Cloud demo workspace",
            [*UV_RUN, "--package", "raas-api", "python", "-m", "raas_api.seed"],
            env,
        )


def banner(args: argparse.Namespace, console: Console, env: Mapping[str, str]) -> None:
    mode = env.get("RAAS_API_MODE", "mock")
    lines = [
        "",
        "RaaS is running. Press Ctrl+C to stop.",
        f"  App          http://localhost:{args.web_port}   (sign in as any demo user)",
        f"  API docs     http://localhost:{args.api_port}/docs",
        f"  Web data     {mode}"
        + ("  (real API)" if mode == "live" else "  (built-in demo data; --live uses the API)"),
    ]
    if not args.no_infra:
        lines += ["  Qdrant       http://localhost:6333/dashboard"]
    if args.full:
        lines += [
            "  Keycloak     http://localhost:8080   (admin / admin)",
            "  LiteLLM      http://localhost:4000",
            "  Mailpit      http://localhost:8025",
        ]
    lines.append("")
    for text in lines:
        console.say(text)


def run_native(args: argparse.Namespace, console: Console, env: dict[str, str]) -> int:
    if not args.skip_install:
        install_dependencies(console, env)
    if not args.no_infra:
        start_infrastructure(args, console, env)
    prepare_database(args, console, env)

    services = plan_services(args, windows=os.name == "nt")
    supervisor = Supervisor(console, env)
    try:
        for service in services:
            console.say(f"starting {service.name}")
            supervisor.start(service)
        for service in services:
            if service.health_url:
                wait_until(
                    functools.partial(http_ok, service.health_url),
                    timeout=HEALTH_TIMEOUT_SECONDS,
                    what=service.name,
                    supervisor=supervisor,
                )
        banner(args, console, env)
        while (dead := supervisor.first_exited()) is None:
            time.sleep(0.5)
        console.say(f"{dead[0]} exited with code {dead[1]}; stopping everything")
        return dead[1] or 1
    except KeyboardInterrupt, Shutdown:
        console.say("shutting down")
        return 130  # conventional exit status for Ctrl+C
    finally:
        supervisor.stop_all()
        if args.stop_infra and not args.no_infra:
            subprocess.run(compose_command(ENV_FILE, "stop"), cwd=ROOT, check=False)


def run_docker(args: argparse.Namespace, console: Console, env: dict[str, str]) -> int:
    services = infra_services(args.full)
    console.say("building images and starting everything in containers (Ctrl+C to stop)")
    command = compose_command(ENV_FILE, "--profile", "app", "up", "--build", *services)
    command += ["migrate", "api", "worker", "mcp-gateway", "web"]
    try:
        return subprocess.run(
            with_resolved_executable(command), cwd=ROOT, env=env, check=False
        ).returncode
    except KeyboardInterrupt:
        return 130
    finally:
        if args.stop_infra:
            subprocess.run(
                compose_command(ENV_FILE, "--profile", "app", "stop"), cwd=ROOT, check=False
            )


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    console = Console()

    def _on_sigterm(_signum: int, _frame: object) -> None:
        raise Shutdown

    if os.name != "nt":
        signal.signal(signal.SIGTERM, _on_sigterm)

    try:
        if args.command == "stop":
            command = compose_command(ENV_FILE, "--profile", "app", "stop")
            return subprocess.run(
                with_resolved_executable(command), cwd=ROOT, check=False
            ).returncode
        ensure_env_file(console)
        dotenv = parse_env_file(ENV_FILE.read_text(encoding="utf-8"))
        env = build_env(os.environ, {**launcher_defaults(args), **dotenv}, launcher_overrides(args))
        check_prerequisites(args, console)
        return run_docker(args, console, env) if args.docker else run_native(args, console, env)
    except LauncherError as exc:
        console.say(f"error: {exc}")
        return 1
    except KeyboardInterrupt, Shutdown:
        return 130


if __name__ == "__main__":
    sys.exit(main())
