"""Fail if a capability names a data domain, or a domain imports another.

The capability/domain split (ADR-0010) is what lets a new passenger plug in
without editing Canvas, Dashboards, BYOP or Persona. A boundary enforced only
by convention lasts until the next deadline, so it is checked here instead:

  1. Nothing under ``central_reporting_agent`` outside ``framework/`` may
     import a ``central_reporting_domain_*`` package. The framework discovers
     domains by entry point; capabilities never name one.
  2. No domain may import another domain — passengers are independent.

Run directly, or via ``apps/agent-orchestrator``'s ``lint`` target.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

AGENT_SRC = REPO_ROOT / "apps" / "agent-orchestrator" / "src" / "central_reporting_agent"
FRAMEWORK_DIR = AGENT_SRC / "framework"
DOMAINS_ROOT = REPO_ROOT / "domains"

DOMAIN_PACKAGE_PREFIX = "central_reporting_domain_"


def _imported_domain_packages(tree: ast.Module) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(tree):
        names: list[str] = []
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module:
            names = [node.module]
        for name in names:
            if name.startswith(DOMAIN_PACKAGE_PREFIX):
                found.add(name.split(".", 1)[0])
    return found


def _parse(path: Path) -> ast.Module | None:
    try:
        return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except (SyntaxError, OSError):
        return None


def _own_packages(path: Path) -> set[str]:
    """The domain packages a file may import: its own. A file under
    ``domains/<slug>/`` belongs to every package that slug ships — which
    covers its tests directory as well as its sources."""
    for parent in path.parents:
        if parent.parent == DOMAINS_ROOT:
            src = parent / "src"
            return {child.name for child in src.glob(f"{DOMAIN_PACKAGE_PREFIX}*")} if src.exists() else set()
    return set()


def find_violations() -> list[str]:
    violations: list[str] = []

    if AGENT_SRC.exists():
        for path in AGENT_SRC.rglob("*.py"):
            if FRAMEWORK_DIR in path.parents:
                continue
            tree = _parse(path)
            if tree is None:
                continue
            for package in sorted(_imported_domain_packages(tree)):
                violations.append(
                    f"{path.relative_to(REPO_ROOT)} imports {package} (capabilities must not name a domain)"
                )

    if DOMAINS_ROOT.exists():
        for path in DOMAINS_ROOT.rglob("*.py"):
            tree = _parse(path)
            if tree is None:
                continue
            own = _own_packages(path)
            for package in sorted(_imported_domain_packages(tree)):
                if package not in own:
                    violations.append(
                        f"{path.relative_to(REPO_ROOT)} imports {package} (domains must not import each other)"
                    )

    return violations


def main() -> int:
    violations = find_violations()
    if violations:
        print("capability/domain isolation violated by:")
        for violation in violations:
            print(f"  - {violation}")
        print("\nSee docs/architecture/capability-framework.md and ADR-0010.")
        return 1
    print("capability/domain isolation OK.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
