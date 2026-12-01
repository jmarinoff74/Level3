# Central Reporting reference data

The stakeholder interview PDFs/transcripts, PBIX artifacts, and derived
metadata remain owned by the sibling `central-reporting` repository. This
workspace must access them only through an explicit local read-only path such
as `CENTRAL_REPORTING_REFERENCE_ROOT`.

Do not commit copied guides, transcripts, PBIX files, site-specific prompts,
credentials, vector-store IDs, or generated application databases here. The
committed `data/knowledge/generic` directory contains only generic TakGen
grounding documents needed for the POC.
