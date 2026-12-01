# DEV deployment design

> **Status:** Proposed; documentation only
>
> **Target:** DEV (legacy infrastructure name: DEV2)
>
> **Last infrastructure review:** 2026-07-11
>
> **Implementation repositories:** Central Reporting application,
> `insight-center-backend-deployment`, and
> `insight-center-admin-GMSGQ-predictive-insight-center`

## Purpose

This document is the implementation-ready design for deploying Central
Reporting into the existing Insight Center DEV platform. It records the
verified repository ownership, network path, configuration contract, rollout
order, and acceptance criteria so the work can be implemented later without
reconstructing decisions from chat history.

Nothing described here is deployed by this document. This repository must not
contain environment credentials, live Kubernetes manifests, or Terraform
state.

## Decisions

| Concern | Decision |
| --- | --- |
| AWS account and region | `760218684324`, `us-east-1` |
| EKS target | `USVGA93479-EKS-D001`, namespace `dev2` |
| VPC | Reuse `vpc-07a11f695bd23c6ea`; create no new VPC or peering |
| Backend release | Dedicated Helm release `central-reporting-dev2` |
| Agent | One Kubernetes Deployment, port `8000`, internal NLB exposure |
| Metric MCP | One Kubernetes Deployment, port `8001`, ClusterIP only |
| Database | Existing DEV2 RDS Proxy with TLS; never the direct RDS endpoint |
| Cache | Existing DEV2 encrypted Redis cluster, with process-local LRU fallback |
| IAM | Reuse `core-serviceaccount` for DEV; record broad access as DEV-only debt |
| Frontend | Static export in private S3 behind CloudFront |
| Frontend hostname | `central-reporting.ic-dev.man.aws.takeda.io` |
| Public API | Existing DEV REST API Gateway and authorizer pattern |
| Data scope | `group_map_json_obj ->> 'app_desc' = 'METRIQ_HUB'` |
| Database DDL | No index, materialized-view, schema, or table creation |

## Repository ownership

The existing platform deliberately separates application, Kubernetes release,
and AWS infrastructure ownership.

```mermaid
flowchart TB
  App["agentic-central-reporting\napplication code and container builds"]
  Deploy["insight-center-backend-deployment\nHelm, Kubernetes values, image SHAs, runtime env"]
  Admin["admin-GMSGQ\nTerraform for AWS, VPC integrations and edge routing"]
  TFC["Terraform Cloud\ntec-man-gen-dev-93479-predictive-insight-center"]
  EKS["DEV EKS / namespace dev2"]
  Edge["CloudFront + API Gateway + internal NLB"]

  App -->|"publish SHA-tagged agent and MCP images"| Deploy
  Deploy -->|"Helm release"| EKS
  Admin -->|"VCS-driven Terraform plan/apply"| TFC
  TFC --> Edge
  Edge --> EKS
```

### Central Reporting application repository

Owns source code, Docker build contexts, health endpoints, environment parsing,
tests, and CI that publishes immutable agent/MCP images. It dispatches image
coordinates to the deployment repository. It does not own environment-specific
Kubernetes or AWS resources.

### Backend deployment repository

Owns the dedicated Central Reporting Helm package, Kubernetes Deployments and
Services, DEV2 values, ConfigMap, explicit Secret references, image SHA values,
and the deployment workflow. This mirrors how Agentic Chat and Metric MCP pod
configuration is maintained today while avoiding another service in the shared
`insight-dev2` release blast radius.

### Admin-GMSGQ repository

Owns Terraform for CloudFront/S3/WAF/ACM/Route53, the agent's API Gateway VPC
Link and integration, and any required shared network policy. It reuses the
existing EKS, RDS Proxy, Redis, MSK, IAM service account, VPC, and subnets.

## Target topology

```mermaid
flowchart LR
  User["Authenticated browser"]
  Entra["Microsoft Entra ID"]
  CF["CloudFront\ncentral-reporting.ic-dev.man.aws.takeda.io"]
  S3["Private S3 static site\nOAC + KMS"]
  APIGW["DEV REST API Gateway\nLambda authorizer"]
  Link["VPC Link"]
  NLB["Internal agent NLB"]

  subgraph EKS["USVGA93479-EKS-D001 / dev2"]
    Agent["central-reporting-agent\n:8000"]
    MCPService["ClusterIP\ncentral-reporting-metric-mcp:8001"]
    MCP["Metric MCP\n:8001/mcp"]
  end

  Proxy["rdsproxy-dev2\nTLS :5432"]
  RDS["insight-center-postgres-dev2"]
  Redis["DEV2 Redis d002\nTLS :6379"]
  MSK["DEV serverless MSK\nIAM :9098"]
  OpenAI["OpenAI API / vector store"]

  User --> Entra
  User --> CF
  CF --> S3
  CF -->|"/api/* and /chatkit"| APIGW
  APIGW --> Link --> NLB --> Agent
  Agent --> MCPService --> MCP
  Agent --> Proxy
  MCP --> Proxy --> RDS
  Agent --> Redis
  MCP --> Redis
  Agent --> MSK
  MCP --> MSK
  Agent --> OpenAI
```

The MCP is intentionally not exposed through an NLB or API Gateway. The agent
uses Kubernetes DNS:

```text
http://central-reporting-metric-mcp:8001/mcp
```

## Verified data and network path

The working Agentic Chat pod connects to:

```text
rdsproxy-dev2.proxy-chqfen9ikk2g.us-east-1.rds.amazonaws.com:5432
database: gmsgq_ic_app
```

The current `RDS_ASYNC_URI_ENV2` Secrets Manager value points to the direct
RDS instance instead. Central Reporting must therefore map the existing
Kubernetes Secret explicitly:

```yaml
- name: RDS_ASYNC_URI
  valueFrom:
    secretKeyRef:
      name: rds-secret
      key: RDS_URI
```

Do not import `rds-sync` with `envFrom`; its `RDS_ASYNC_URI` can override the
proxy value. The RDS Proxy requires TLS and targets
`insight-center-postgres-dev2` as an available read/write target. Its security
group permits Takeda internal ranges, including the EKS pod range
`100.64.0.0/11`.

The DEV2 Redis endpoint is:

```text
clustercfg.usvga-rediscl-93479-d002.caw0k3.use1.cache.amazonaws.com:6379
```

Transit encryption is enabled. The Redis security group uses the same Takeda
internal prefix list, so no application-specific ingress rule is expected.

## Kubernetes design

### Agent workload

- Deployment and Service names: `central-reporting-agent` and
  `central-reporting-agent-nlb`.
- One replica initially because ChatKit state and readiness scheduling require
  explicit multi-replica validation.
- Bind `0.0.0.0:8000`; never use reload mode.
- Use `/api/health` for startup, readiness, and liveness probes with different
  thresholds.
- Initial request: `500m` CPU and `1Gi` memory.
- Initial limit: `1` CPU and `2Gi` memory.
- Internal `LoadBalancer` Service supplies the NLB consumed by API Gateway.

### Metric MCP workload

- Deployment and Service name: `central-reporting-metric-mcp`.
- One replica initially.
- Bind `0.0.0.0:8001`, MCP path `/mcp`.
- ClusterIP only.
- Provide `/healthz` or an equivalent HTTP health route for Kubernetes probes.
- Use the same initial resource request/limit as the agent. This deliberately
  avoids copying the existing Metric MCP's insufficient `700Mi` memory limit.

### Resilience controls

- Use rolling updates with zero unavailable replicas only after a second
  replica is proven safe; for the initial single replica, accept a bounded DEV
  restart window.
- Set `terminationGracePeriodSeconds` long enough to stop voice/chat streams,
  close DB/Redis pools, and release scheduler locks.
- Add a PodDisruptionBudget when scaling beyond one replica.
- Do not add an HPA until memory behavior, sticky state, and scheduler
  coordination are tested.
- Emit structured logs to stdout and include service, image SHA, request ID,
  and environment fields without tokens or query credentials.

## Frontend and API routing

The frontend is built as static assets. Terraform creates the private S3
bucket, CloudFront distribution, OAC, KMS key, WAF, certificate, DNS alias, and
logging using the same current module family as `ic-dev`.

CloudFront behavior:

| Path | Origin | Cache policy |
| --- | --- | --- |
| Fingerprinted static assets | S3 | Long-lived and immutable |
| HTML, release pointer, `auth-config.json` | S3 | Disabled or short-lived |
| `/api/*` | DEV API Gateway Central Reporting route | Disabled |
| `/chatkit` | DEV API Gateway Central Reporting route | Disabled; streaming-safe |

API Gateway adds `/central-reporting/{proxy+}`, uses the existing DEV2 Lambda
authorizer, forwards authorization and tenant headers, and integrates through a
dedicated VPC Link to the internal agent NLB. The deployment must prove that
ChatKit and realtime voice traffic fit the chosen API Gateway timeout and
streaming behavior before user acceptance.

## Image and delivery flow

```mermaid
sequenceDiagram
  participant Dev as Application PR/main
  participant CI as Application CI
  participant Registry as JFrog
  participant Deploy as backend-deployment
  participant Helm as EKS/Helm
  participant Admin as admin-GMSGQ/Terraform Cloud
  participant Web as S3/CloudFront

  Dev->>CI: lint, typecheck, build, test
  CI->>Registry: publish agent and MCP using Git SHA
  CI->>Deploy: dispatch service name + immutable SHA
  Deploy->>Deploy: update DEV2 image values and validate chart
  Deploy->>Helm: upgrade central-reporting-dev2 --atomic --wait
  Helm-->>Deploy: rollout and health status
  Admin->>Admin: Terraform plan for NLB integration and static site
  Admin->>Web: apply approved AWS resources
  CI->>Web: publish immutable frontend release
```

The backend deployment must run Helm lint/template checks, blocking security
checks, `--atomic --wait`, rollout status, and post-deploy smoke checks. Image
tags are immutable SHAs; mutable environment tags are not release evidence.

## Rollout order

1. Add production container builds and health routes in the application repo.
2. Publish initial SHA-tagged agent and MCP images.
3. Add the dedicated chart, DEV2 values, Secret references, and workflow in
   `backend-deployment`.
4. Deploy once to create the ClusterIP, pods, and internal agent NLB.
5. Verify database proxy, Redis, MSK, and agent-to-MCP connectivity from the
   pods.
6. Discover the NLB ARN/DNS through its Kubernetes service tags.
7. Add and apply the admin-GMSGQ Terraform for API Gateway and the static site.
8. Publish the frontend release and runtime `auth-config.json`.
9. Complete browser, dashboard, ChatKit, voice, cache, and failure-mode tests.

## Acceptance criteria

- Both pods report healthy and use the intended immutable image SHAs.
- Effective database hostname is the DEV2 RDS Proxy, never the direct RDS host.
- PostgreSQL and Redis connections use TLS.
- Cache hits avoid repeated SQL; cache loss falls back to bounded in-memory LRU.
- Kafka table-change events invalidate only dependent SQL-template entries.
- The MCP is reachable from the agent and not from outside the cluster.
- The public frontend and agent API require the expected Entra authentication.
- Failed dashboard requests stop loading and show actionable retry states.
- Summary, leaderboards, ChatKit, canvases, dashboards, and realtime voice pass
  smoke tests using the `METRIQ_HUB` scope.
- Rendered Helm manifests and logs contain no credentials.
- No database DDL is introduced.

## Rollback

- Roll application workloads back to the previous image SHA with Helm.
- Use Helm atomic rollback when probes or smoke checks fail.
- Publish the prior immutable frontend release pointer and invalidate only the
  small mutable CloudFront objects.
- Revert the Terraform change through the normal reviewed Terraform Cloud
  workflow; never delete shared EKS, RDS Proxy, Redis, or API resources manually.

## Known risks and follow-up

| Risk | Control / follow-up |
| --- | --- |
| Shared `core-serviceaccount` is over-privileged | Accept for DEV; create a least-privilege Central Reporting IRSA before production |
| Existing `rds-secret` is owned by another release | Treat as a documented DEV dependency; establish independent secret synchronization before production |
| Single replicas cause restart interruption | Validate state and scheduler coordination, then scale and add a PDB |
| API Gateway may constrain long streams | Load-test ChatKit and voice before release; select a compatible integration if limits are exceeded |
| Existing shared deployment workflow has weak rollback/check behavior | Dedicated release must use blocking scans, atomic Helm, and rollout verification |

## Related documentation

- [`technical-design.md`](./technical-design.md)
- [`contract-map.md`](./contract-map.md)
- [`../engineering/configuration-management.md`](../engineering/configuration-management.md)
- [`../engineering/repository-maintenance.md`](../engineering/repository-maintenance.md)
- [`../runbooks/local-stack.md`](../runbooks/local-stack.md)
