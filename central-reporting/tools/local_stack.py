"""Explicit macOS local-stack supervision; no login installation or DB changes.

Run `python3 tools/local_stack.py start --local-bridge`, then `status` / `stop`.
launchd owns the processes rather than the invoking terminal/agent session.
Generated plists, private Redis AOF files and logs stay in ignored data/runtime.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import plistlib
import shutil
import socket
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / "data/runtime/local-stack"
PORTS = {"redis": 6380, "backend": 8000, "frontend": 3000}
PREFIX = "local.central-reporting." + hashlib.sha256(str(ROOT).encode()).hexdigest()[:10]


def label(service: str) -> str:
    return f"{PREFIX}.{service}"


def job(service: str) -> str:
    return f"gui/{os.getuid()}/{label(service)}"


def listening(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        return False


def registered(service: str) -> bool:
    return subprocess.run(["launchctl", "print", job(service)], capture_output=True).returncode == 0


def command(name: str) -> str:
    path = shutil.which(name)
    if not path:
        raise SystemExit(f"Missing {name}; install it before starting this stack.")
    return path


def worker(service: str) -> None:
    os.umask(0o077)
    os.chdir(ROOT)
    os.environ["PYTHONUNBUFFERED"] = "1"
    if service == "redis":
        directory = RUNTIME / "redis"
        directory.mkdir(mode=0o700, exist_ok=True)
        args = [
            command("redis-server"),
            "--bind",
            "127.0.0.1",
            "--port",
            "6380",
            "--protected-mode",
            "yes",
            "--appendonly",
            "yes",
            "--appendfsync",
            "everysec",
            "--save",
            "",
            "--maxmemory",
            "64mb",
            "--maxmemory-policy",
            "allkeys-lru",
            "--dir",
            str(directory),
        ]
    elif service == "backend":
        config = json.loads((RUNTIME / "settings.json").read_text())
        cache_backend = config.get("cache_backend", "memory")
        # Environment takes precedence over .env; do not edit the user's file
        # or accidentally connect this local cache to deployed Redis.
        os.environ.update(
            QUERY_CACHE_BACKEND=cache_backend,
            QUERY_CACHE_ENABLED="true",
            REDIS_URL="redis://127.0.0.1:6380/0",
            REDIS_HOST="127.0.0.1",
            REDIS_PORT="6380",
            REDIS_CLUSTER_ENABLED="false",
            REDIS_SSL="false",
            QUERY_CACHE_MAX_BYTES=str(16 * 1024 * 1024),
            QUERY_CACHE_MAX_ENTRY_BYTES=str(1024 * 1024),
            ADHERENCE_PACK_WARM_ENABLED="false",
            DASHBOARD_READINESS_SCHEDULER_ENABLED="false",
            CHAT_HOST="127.0.0.1",
            PORT="8000",
        )
        python = ROOT / ".venv/bin/python"
        if not python.is_file():
            raise SystemExit("Run uv sync --all-packages --group dev --locked first.")
        if config.get("local_bridge"):
            launcher = ROOT / "local_dev/run_local.py"
            if not launcher.is_file():
                raise SystemExit("Requested local bridge is absent; no direct-RDS fallback was attempted.")
            args = [str(python), str(launcher), "agent-orchestrator"]
        else:
            args = [
                str(python),
                "-m",
                "uvicorn",
                "central_reporting_agent.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                "8000",
            ]
    else:
        # Run the actual server, not a package-manager parent that can exit
        # before its child and leave an orphan behind on restart.
        args = [
            command("node"),
            str(ROOT / "apps/frontend/node_modules/next/dist/bin/next"),
            "dev",
            str(ROOT / "apps/frontend"),
        ]
    print(f"Starting {service}; port={PORTS[service]}; pid={os.getpid()}", flush=True)
    os.execv(args[0], args)


def start(service: str) -> None:
    if registered(service):
        print(f"{service}: already supervised (listening={listening(PORTS[service])})")
        return
    if listening(PORTS[service]):
        raise SystemExit(f"Port {PORTS[service]} is owned by an unmanaged process; refusing to replace it.")
    logs = RUNTIME / "logs"
    logs.mkdir(mode=0o700, exist_ok=True)
    for suffix in ("out", "err"):
        path = logs / f"{service}.{suffix}.log"
        if path.exists() and path.stat().st_size > 5 * 1024 * 1024:
            path.rename(path.with_suffix(f".{time.time_ns()}.log"))
    config = {
        "Label": label(service),
        "ProgramArguments": [sys.executable, str(Path(__file__).resolve()), "_run", service],
        "WorkingDirectory": str(ROOT),
        "EnvironmentVariables": {"PATH": os.environ["PATH"], "PYTHONUNBUFFERED": "1"},
        "StandardOutPath": str(logs / f"{service}.out.log"),
        "StandardErrorPath": str(logs / f"{service}.err.log"),
        "RunAtLoad": True,
        "KeepAlive": {"SuccessfulExit": False},
        "ThrottleInterval": 10,
        "ExitTimeOut": 10,
        "Umask": 0o077,
    }
    path = RUNTIME / f"{service}.plist"
    path.write_bytes(plistlib.dumps(config))
    subprocess.run(["launchctl", "bootstrap", f"gui/{os.getuid()}", str(path)], check=True)
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if listening(PORTS[service]):
            print(f"{service}: listening on {PORTS[service]}; logs: {logs}")
            return
        time.sleep(0.25)
    raise SystemExit(f"{service}: not listening after 30s; inspect {logs}")


def stop(service: str) -> None:
    if registered(service):
        subprocess.run(["launchctl", "bootout", job(service)], check=True)
        print(f"{service}: stopped managed job")
        deadline = time.monotonic() + 20
        # bootout can return while launchd is still removing the job. Waiting
        # only for the socket races the following bootstrap on a restart.
        while (registered(service) or listening(PORTS[service])) and time.monotonic() < deadline:
            time.sleep(0.2)
        if registered(service) or listening(PORTS[service]):
            raise SystemExit(f"{service}: shutdown is incomplete; inspect before restarting")
    else:
        print(f"{service}: no managed job (unmanaged processes are untouched)")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["start", "stop", "restart", "status", "_run"])
    parser.add_argument("service", nargs="?", choices=["all", *PORTS], default="all")
    parser.add_argument("--local-bridge", action="store_true", help="Use existing ignored local_dev launcher")
    parser.add_argument("--cache-backend", choices=["memory", "redis"], help="Default: memory; Redis is opt-in")
    args = parser.parse_args()
    if sys.platform != "darwin":
        raise SystemExit("This supervisor uses macOS launchd; deploy with the existing container entrypoint.")
    os.umask(0o077)
    RUNTIME.mkdir(mode=0o700, parents=True, exist_ok=True)
    if args.action == "_run":
        if args.service == "all":
            raise SystemExit("A worker requires a single service")
        worker(args.service)
        return
    services = list(PORTS) if args.service == "all" else [args.service]
    if args.action == "status":
        for service in services:
            print(f"{service}: supervised={registered(service)} listening={listening(PORTS[service])}")
        return
    settings = RUNTIME / "settings.json"
    config = json.loads(settings.read_text()) if settings.exists() else {}
    if args.local_bridge:
        config["local_bridge"] = True
    if args.cache_backend:
        config["cache_backend"] = args.cache_backend
    settings.write_text(json.dumps(config))
    if args.action in {"stop", "restart"}:
        for service in reversed(services):
            stop(service)
    if args.action in {"start", "restart"}:
        for service in services:
            if service == "redis" and args.service == "all" and config.get("cache_backend", "memory") != "redis":
                continue
            start(service)


if __name__ == "__main__":
    main()
