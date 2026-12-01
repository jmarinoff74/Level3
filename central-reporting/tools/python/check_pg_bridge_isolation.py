"""Fail if anything outside ``central_reporting_agent.bridge`` imports
``central_reporting_core.pg_bridge_connector``.

Source Bridge's governed, arbitrary-SQL Postgres connector (ADR-0004,
ADR-0005) is deliberately narrow: it must stay reachable only from the
Source Bridge subpackage, never from the main chat agent or the metric MCP
server. Before the merge into ``apps/agent-orchestrator`` this was (in
theory) an app-level uv-workspace boundary; in practice all workspace
packages share one venv, so nothing ever actually stopped a cross-app
Python import at runtime. Post-merge there's no app boundary left at all —
only this directory convention — so this script is what actually enforces
it, rather than leaving it as a docs-only claim.

Run directly, or via ``apps/agent-orchestrator``'s ``lint`` target.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

SCAN_ROOTS = [
    REPO_ROOT / "apps" / "agent-orchestrator" / "src",
    REPO_ROOT / "apps" / "mcp-services" / "src",
    REPO_ROOT / "packages" / "python" / "platform-core" / "src",
    # A data domain reaches governed data through the bridge's own read
    # gateway, never around it (ADR-0010 does not loosen ADR-0004).
    REPO_ROOT / "domains",
]

ALLOWED_DIR = REPO_ROOT / "apps" / "agent-orchestrator" / "src" / "central_reporting_agent" / "bridge"
CONNECTOR_DIR = (
    REPO_ROOT / "packages" / "python" / "platform-core" / "src" / "central_reporting_core" / "pg_bridge_connector"
)

TARGET_MODULE = "central_reporting_core.pg_bridge_connector"


def _imports_pg_bridge_connector(tree: ast.Module) -> bool:
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            if any(alias.name == TARGET_MODULE or alias.name.startswith(TARGET_MODULE + ".") for alias in node.names):
                return True
        elif isinstance(node, ast.ImportFrom) and node.module:
            if node.module == TARGET_MODULE or node.module.startswith(TARGET_MODULE + "."):
                return True
            if node.module == "central_reporting_core" and any(
                alias.name == "pg_bridge_connector" for alias in node.names
            ):
                return True
    return False


def find_violations() -> list[Path]:
    violations: list[Path] = []
    for root in SCAN_ROOTS:
        if not root.exists():
            continue
        for path in root.rglob("*.py"):
            if ALLOWED_DIR in path.parents or CONNECTOR_DIR in path.parents:
                continue
            try:
                tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            except SyntaxError:
                continue
            if _imports_pg_bridge_connector(tree):
                violations.append(path)
    return violations


def main() -> int:
    violations = find_violations()
    if violations:
        print("pg_bridge_connector isolation violated by:")
        for path in violations:
            print(f"  - {path.relative_to(REPO_ROOT)}")
        print(
            "\ncentral_reporting_core.pg_bridge_connector may only be imported from "
            "apps/agent-orchestrator/src/central_reporting_agent/bridge/ — see ADR-0005."
        )
        return 1
    print("pg_bridge_connector isolation OK.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
