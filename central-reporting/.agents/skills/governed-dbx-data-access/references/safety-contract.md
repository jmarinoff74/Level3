# DBX safety contract

The only supported request shape is a validated object containing a table plus
optional columns, filters, order, and limit. `catalog.py` lists the approved
table and column metadata. `query_spec.validate` rejects unknown tables,
columns, operators, malformed orders, and unsafe limits before any transport
is selected.

The transport may be mock, approved gateway, or direct SQL warehouse, but the
contract stays read-only. FastAPI `/api/dbx/fetch` and DBX MCP tools must both
use this same boundary. A prompt, frontend check, or MCP description is not a
security control and cannot replace validation.
