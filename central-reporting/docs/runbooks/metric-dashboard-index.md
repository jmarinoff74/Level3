# Metric dashboard index

## Trigger

Run this when cold `GET /api/summary` or `GET /api/leaderboard` requests scan
the shared `gxp_metric.ref_metric` catalogue instead of the Central Reporting
`METRIQ_HUB` subset.

## Preconditions

- Connect to the intended non-production RDS instance.
- Confirm the role can create indexes in `gxp_metric`.
- Run outside a transaction because `CREATE INDEX CONCURRENTLY` cannot run in
  a transaction block.

## Steps

Create a small partial covering index for the reporting subset:

```sql
CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_ref_metric_mh_dashboard_cover
ON gxp_metric.ref_metric (metric_id)
INCLUDE (
  metric_nm,
  prod_brand_nm,
  site_nm,
  opu_desc,
  metric_area_desc,
  metric_range_cd
)
WHERE group_map_json_obj ->> 'app_desc' = 'METRIQ_HUB';
```

Create a partial covering index for the PR #328-style `EXISTS`, latest-value,
and keyset transaction lookups. Unlike the existing date index, this index can
prove that an actual value exists without visiting transaction-table heap pages:

```sql
CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_txn_metric_dtl_actual_lookup
ON gxp_metric.txn_metric_dtl (metric_id, metric_range_end_dt DESC, row_key)
INCLUDE (metric_actl_num, metric_tgt_val, diff_metric_actl_to_prev)
WHERE metric_actl_num IS NOT NULL;
```

## Verification

Run `EXPLAIN (ANALYZE, BUFFERS)` for the summary counter query and confirm the
plan reads `idx_ref_metric_mh_dashboard_cover`. Then compare a cold and warm
request:

```powershell
Measure-Command { Invoke-WebRequest http://127.0.0.1:8000/api/summary }
Measure-Command { Invoke-WebRequest http://127.0.0.1:8000/api/summary }
```

The first request exercises RDS and populates the query cache; the second
should be served from Redis or the in-memory LRU.

## Rollback / cleanup

```sql
DROP INDEX CONCURRENTLY IF EXISTS gxp_metric.idx_ref_metric_mh_dashboard_cover;
DROP INDEX CONCURRENTLY IF EXISTS gxp_metric.idx_txn_metric_dtl_actual_lookup;
```

## Related documentation

- [`local-stack.md`](./local-stack.md)
- [`../architecture/technical-design.md`](../architecture/technical-design.md)
