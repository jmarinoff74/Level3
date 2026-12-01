"""Config-declared domains — the no-package path.

An MCP-backed use case with no widgets of its own needs a JSON entry, not a
workspace member: point at the server, name a markdown file for its domain
knowledge, and it appears in the agent, the composer and the prompt.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any

from central_reporting_agent.framework.domain import DataDomain, McpEndpoint

LOGGER = logging.getLogger(__name__)


def config_path() -> Path:
    from central_reporting_agent.app_config import ROOT

    configured = os.getenv("CENTRAL_REPORTING_DOMAINS_CONFIG")
    return Path(configured).resolve() if configured else (ROOT / "config" / "domains.json")


def load() -> list[DataDomain]:
    path = config_path()
    if not path.exists():
        return []
    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        LOGGER.warning("could not read domain config at %s; ignoring it", path, exc_info=True)
        return []
    entries = parsed.get("domains") if isinstance(parsed, dict) else None
    if not isinstance(entries, list):
        return []
    domains: list[DataDomain] = []
    for entry in entries:
        domain = _from_entry(entry, path.parent)
        if domain is not None:
            domains.append(domain)
    return domains


def _from_entry(entry: Any, config_dir: Path) -> DataDomain | None:
    if not isinstance(entry, dict):
        return None
    domain_id = str(entry.get("id") or "").strip()
    if not domain_id:
        LOGGER.warning("skipping a domain config entry with no id")
        return None
    # ``enabled: false`` is a kill switch: the registry drops the id, so the
    # entry needs nothing else and the rest of the parse is irrelevant.
    if entry.get("enabled") is False:
        return DataDomain(id=domain_id, label=str(entry.get("label") or domain_id), enabled=False)
    assistant = entry.get("assistant")
    if isinstance(assistant, dict):
        assistant = {"id": domain_id, "label": entry.get("label", domain_id), **assistant}
    else:
        assistant = None
    return DataDomain(
        id=domain_id,
        label=str(entry.get("label") or domain_id),
        order=int(entry.get("order", 200)),
        mcp=_mcp(domain_id, entry.get("mcp")),
        skill=_skill(entry, config_dir),
        steering=str(entry.get("steering") or ""),
        assistant=assistant,
        app=entry.get("app") if isinstance(entry.get("app"), dict) else None,
        flag_key=str(entry.get("flag_key") or ""),
    )


def _mcp(domain_id: str, raw: Any) -> McpEndpoint | None:
    if not isinstance(raw, dict):
        return None
    url_env = raw.get("url_env")
    if isinstance(url_env, str):
        url_env = [url_env]
    return McpEndpoint(
        server_name=str(raw.get("server_name") or f"{domain_id}-mcp"),
        default_url=str(raw.get("url") or ""),
        url_env=tuple(str(name) for name in url_env) if isinstance(url_env, list) else (),
        token_env=str(raw["token_env"]) if raw.get("token_env") else None,
        server_ref=str(raw.get("server_ref") or ""),
    )


def _skill(entry: dict[str, Any], config_dir: Path) -> str:
    inline = entry.get("skill")
    if isinstance(inline, str) and inline.strip():
        return inline.strip()
    skill_path = entry.get("skill_path")
    if not isinstance(skill_path, str) or not skill_path.strip():
        return ""
    candidate = Path(skill_path)
    if not candidate.is_absolute():
        candidate = config_dir / candidate
    try:
        return candidate.read_text(encoding="utf-8").strip()
    except OSError:
        LOGGER.warning("domain %r declares an unreadable skill_path %s", entry.get("id"), candidate)
        return ""
