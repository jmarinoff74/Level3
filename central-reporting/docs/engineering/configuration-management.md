# Configuration and environment management

## Objective

Every setting must have one owner, one injection mechanism, and an explicit
secret classification. Production-like deployments must be reproducible
without copying `.env` files or embedding credentials in source, images, Helm
values, ConfigMaps, Terraform, or CI logs.

## Source-of-truth hierarchy

```mermaid
flowchart LR
  Defaults["Code defaults\nsafe and environment-neutral"]
  Helm["backend-deployment values\nenvironment-specific, non-secret"]
  ConfigMap["Kubernetes ConfigMap"]
  KSecret["Existing Kubernetes Secrets"]
  SM["AWS Secrets Manager\nresolved through IRSA"]
  Pod["Agent / MCP process environment"]
  Front["S3 auth-config.json\npublic browser config only"]

  Defaults --> Pod
  Helm --> ConfigMap --> Pod
  KSecret -->|"explicit secretKeyRef"| Pod
  SM -->|"secret identifier + IRSA"| Pod
  Helm --> Front
```

Precedence is intentional: explicitly injected runtime configuration overrides
safe code defaults. Do not use broad `envFrom` imports when a Secret may contain
a conflicting key.

## Classification

| Class | Examples | Owner | Injection |
| --- | --- | --- | --- |
| Safe defaults | Timeouts, cache size, refresh interval | Application repository | Code default plus tests |
| Environment-specific non-secret | Hostnames, ports, topic names, model IDs, feature flags | `backend-deployment` | Helm values to ConfigMap or explicit `env` |
| Kubernetes credential | Working DEV2 proxy URI | Existing platform Secret | Explicit `secretKeyRef` |
| AWS-managed secret | OpenAI key and future external-service credentials | AWS Secrets Manager / platform owners | Secret ID plus IRSA runtime lookup |
| Public frontend runtime config | Entra tenant/client ID and API scope | Frontend deployment environment | Generated `auth-config.json` in S3 |
| Local-only secret/config | Developer credentials and overrides | Individual developer | Ignored `.env` and local config |

## Proposed DEV contract

### Shared agent and MCP values

| Variable | DEV value/source | Notes |
| --- | --- | --- |
| `ENV` | `DEV` | Platform-facing name |
| `ENVIRONMENT` | `dev2` | Legacy infrastructure selector |
| `AWS_REGION` | `us-east-1` | Enables deterministic AWS clients |
| `DATABASE_MODE` | `rds` | SQLite is local-only |
| `DEMO_DATA_STORAGE` | `memory` (default), `sqlite` for the GSQ PoC | Independent synthetic fixture storage; does not change `DATABASE_MODE` |
| `DEMO_DATA_DIR` | `./data/demo` | Writable per-pod directory for generated GSQ fixtures; excluded from Git and image build inputs |
| `USE_RDS` | `true` | Explicit deployment intent |
| `RDS_ASYNC_URI` | `rds-secret/RDS_URI` | Must resolve to RDS Proxy; explicit `secretKeyRef` |
| `REDIS_HOST` | DEV2 `d002` cluster endpoint, only when opting into Redis | Non-secret Helm value; ignored for cache transport in memory mode |
| `REDIS_PORT` | `6379` | TLS Redis port |
| `REDIS_SSL` | `true` | Required by transit encryption |
| `REDIS_CLUSTER_ENABLED` | `true` | Cluster configuration endpoint |
| `QUERY_CACHE_ENABLED` | `true` | Bounded read-through cache |
| `QUERY_CACHE_BACKEND` | `memory` | PoC default locally and deployed; `redis` explicitly opts into shared caching with local fallback |
| `QUERY_CACHE_TTL_SECONDS` | `10800` | Three-hour safety TTL |
| `QUERY_CACHE_MAX_ENTRIES` | `512` | Per-process bound, also constrained by bytes |
| `QUERY_CACHE_MAX_BYTES` | `16777216` | 16 MiB accounted retained-data budget per Python worker, not an RSS limit |
| `QUERY_CACHE_MAX_ENTRY_BYTES` | `1048576` | Skip local retention above 1 MiB; opt-in Redis may still hold the result |
| `QUERY_CACHE_FILL_TIMEOUT_SECONDS` | `60` | Bound cache-fill tasks, including detached fills |
| `ADHERENCE_PACK_WARM_ENABLED` | `false` | Opt-in heavy pack prefetch; off prioritizes interactive reads |
| `ADHERENCE_PACK_WARM_DELAY_SECONDS` | `60` | Initial delay if prefetch is enabled; valid Redis entries are reused |
| `CACHE_KAFKA_BOOTSTRAP_SERVERS` | DEV serverless MSK `:9098` | IAM transport |
| `CACHE_KAFKA_TOPIC` | `tp-gmsgq-pic-cache-handler-dev2` | Uppercase key is required |
| `CACHE_KAFKA_GROUP_ID` | `central-reporting-cache-invalidator-dev2` | Stable per environment |

### Agent-only values

Memory mode resets on process restart and does not share hits between workers
or pods. The six-hour dependent-filter TTL remains unchanged; other query
families keep their existing TTL overrides. Capacity eviction can occur sooner.
The byte budget is not a container memory limit: query buffers, concurrent fills,
PBIX extraction, agent work, and other metadata caches need separate headroom.
See the [local stack runbook](../runbooks/local-stack.md) for supervisor options.

| Variable | DEV value/source |
| --- | --- |
| `CHAT_HOST` | `0.0.0.0` |
| `CHAT_PORT` | `8000` |
| `MCP_METRIC_URL` | `http://central-reporting-metric-mcp:8001/mcp` |
| `AUTH_MODE` | `entra` |
| `ENTRA_TENANT_ID` | DEV Helm value |
| `ENTRA_API_APP_ID` | DEV Helm value |
| `ENTRA_REQUIRED_SCOPE` | `access_as_user` |
| `OPENAI_API_KEY_SECRET_ID` | Approved Secrets Manager identifier |
| `AGENT_TURN_TIMEOUT_SECONDS` | `75` |
| `METRIC_QUERY_TIMEOUT_SECONDS` | `12` |
| `METRIC_MCP_TOOL_TIMEOUT_SECONDS` | `15` |

### MCP-only values

| Variable | DEV value/source |
| --- | --- |
| `MCP_METRIC_HOST` | `0.0.0.0` |
| `MCP_METRIC_PORT` | `8001` |
| `MCP_METRIC_PATH` | `/mcp` |
| `MCP_METADATA_REFRESH_SECONDS` | `3600` |
| `MCP_METADATA_VALUES_PER_KIND` | `200` |

## Helm layout

The deployment repository should keep four distinct inputs:

```text
central-reporting-helm/
├── values.yaml                 # environment-neutral shape and safe defaults
├── values-dev2.yaml            # DEV2 non-secret values
├── values-images-dev2.yaml     # immutable image SHAs only
└── templates/                  # deployments, services, configmap, references
```

The chart references shared Secrets but does not render their values. A
ConfigMap checksum annotation triggers a controlled rollout when non-secret
configuration changes. Image changes are independently reviewable in the
image-values file.

## Secret rules

- Never commit plaintext or base64 credentials. Base64 is encoding, not
  encryption.
- Never print a URI, bearer token, API key, or decoded Secret in CI or pod logs.
- Use exact Secret key references rather than importing unrelated keys.
- Keep the working RDS Proxy URI authoritative for DEV. Do not fall back to the
  direct `RDS_ASYNC_URI_ENV2` secret in the deployed pods.
- Runtime secret clients may cache values; secret rotation therefore requires a
  controlled rollout unless hot reload is implemented and tested.
- Grant CI only the ability to deploy references, not read application
  credentials unnecessarily.

## Frontend runtime configuration

Only values safe for every browser may appear in `/auth-config.json`, such as
Entra tenant ID, public application ID, scope, redirect URI, and API base path.
It must never contain a client secret or backend credential.

The file is generated during frontend deployment, not compiled into an image.
CloudFront should disable or tightly bound caching for it so configuration can
be changed without rebuilding all static assets.

## Change procedure

1. Classify the new setting as default, non-secret, secret, or public browser
   configuration.
2. Add it to the owning repository only.
3. Document the name, type, default, required environments, and rotation or
   rollout behavior.
4. Add validation that fails early when a required setting is absent or
   malformed.
5. Render Helm templates and scan them for secret leakage.
6. Roll out the smallest owning workload and verify the effective configuration
   through sanitized health/diagnostic output.

## Review checklist

- Does the variable already exist under a different name?
- Is its owner and classification unambiguous?
- Is the default safe outside a developer workstation?
- Could `envFrom` silently override it?
- Does changing it require a pod restart or frontend cache invalidation?
- Is the value represented in documentation without exposing a credential?
- Are local `.env` examples placeholders rather than live values?
