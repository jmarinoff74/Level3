"""PO Adherence domain knowledge for the agent's system prompt.

Reuses ``central_reporting_core.po_adherence.DOMAIN_REFERENCE`` verbatim rather
than keeping a second hand-copied encoding of the same schema facts — two
independently maintained copies once drifted into a direct contradiction about
``po_actl_flg``. Always-on injection is deliberate: whether the model calls the
on-demand reference tool before writing SQL is a model choice, and getting the
schema wrong is expensive.
"""

from central_reporting_core.po_adherence import DOMAIN_REFERENCE

_ANSWER_STYLE = """
**Answer style for this domain**: lead with the business summary, then
evidence. Use friendly labels — say "planned/expected date" (not
"theoretical date"), "current site/lane" (not "plant rank"). Include the
site type (Internal/External) when listing batches. Market + material is the
primary reporting grain for stockout-style questions.
""".strip()

SKILL_CONTENT = f"{DOMAIN_REFERENCE}\n\n{_ANSWER_STYLE}"
