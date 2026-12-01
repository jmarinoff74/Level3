"""The PO Adherence skill must reuse DOMAIN_REFERENCE rather than a second
hand-copied encoding — see skill.py's docstring for the real contradiction
that duplication once produced (po_actl_flg's meaning)."""

from __future__ import annotations

import central_reporting_domain_po_adh as domain
from central_reporting_core.po_adherence import DOMAIN_REFERENCE


def test_skill_content_embeds_domain_reference_verbatim() -> None:
    assert DOMAIN_REFERENCE in domain.DOMAIN.skill


def test_skill_content_carries_the_verified_po_actl_flg_caveat() -> None:
    # The exact contradiction this de-duplication fixed: the old skill copy
    # said "prefer po_actl_flg=true as the real PO line" — the opposite of
    # what's actually true in this warehouse.
    assert "correlates with dummy/synthetic PO numbers" in domain.DOMAIN.skill
    assert "prefer real lines" not in domain.DOMAIN.skill.lower()


def test_domain_declares_its_mcp_and_assistant() -> None:
    assert domain.DOMAIN.mcp is not None
    assert domain.DOMAIN.mcp.server_name == "order-adherence-mcp"
    assert domain.DOMAIN.assistant_id == "po_adherence"
