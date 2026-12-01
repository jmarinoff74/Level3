# ADR-0002: Enforce structural, read-only DBX access

- Status: Accepted
- Date: 2026-07-10

## Context

The agent needs to answer questions over Databricks/EDB data without being
able to create arbitrary SQL or mutate source data.

## Decision

Represent every request as a structured query specification and validate its
table, columns, operators, ordering, and limit against the explicit catalogue
before choosing a transport. Support only mock, approved gateway, and direct
SQL-warehouse read transports. Resolve service credentials from the environment
first, then AWS Secrets Manager.

## Consequences

Adding a new data domain requires catalogue and tests work, not just prompting.
The agent cannot use raw SQL, and write-back is out of scope. This makes the
security boundary testable and reusable from both FastAPI and MCP paths.
