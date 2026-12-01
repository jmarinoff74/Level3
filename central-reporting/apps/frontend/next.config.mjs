import { PHASE_DEVELOPMENT_SERVER } from "next/constants.js";

const backend = process.env.BACKEND_URL || "http://127.0.0.1:8000";

// Deployment topology. The app is published into a folder of a shared S3
// bucket and served through the metriqhub-dev CloudFront distribution, so it
// does NOT sit at an origin root:
//
//   https://metriqhub-dev.man.aws.takeda.io/pic-central-reporting/...
//
// basePath makes Next emit /pic-central-reporting/_next/... instead of
// /_next/..., which otherwise resolves to the bucket root and 403s.
//
// API calls go out same-origin via the distribution's /httpapi/* behaviour,
// whose CloudFront function strips the /httpapi prefix before handing the
// request to the HTTP API gateway — so /httpapi/cr-poc/api/x arrives as
// /cr-poc/api/x, which is the live gateway route. Note /api/* on this
// distribution points at a DIFFERENT (v1) API and must not be used.
//
// Both are overridable so another environment can be pointed elsewhere
// without a code change; the shared build pipeline forwards no extra env
// vars, hence the committed defaults.
const BASE_PATH = process.env.NEXT_PUBLIC_BASE_PATH ?? "/pic-central-reporting";
const API_BASE = process.env.NEXT_PUBLIC_API_BASE ?? "/httpapi/cr-poc";

export default function nextConfig(phase) {
  // The dev server serves from the origin root and proxies /api itself, so
  // neither prefix applies locally.
  const isDevServer = phase === PHASE_DEVELOPMENT_SERVER;
  const basePath = isDevServer ? "" : BASE_PATH.replace(/\/$/, "");
  const apiBase = isDevServer ? "" : API_BASE.replace(/\/$/, "");

  return {
    output: "export",
    ...(basePath ? { basePath } : {}),
    // Expose the same values to browser code. basePath only prefixes Next's
    // own assets and routing — it does not touch fetch() strings, so
    // lib/auth.ts and lib/api.ts need them explicitly.
    env: {
      NEXT_PUBLIC_BASE_PATH: basePath,
      NEXT_PUBLIC_API_BASE: apiBase,
    },
    // Emit dir/index.html rather than dir.html so a plain S3 index document can
    // serve /spaces and /login/callback on a hard load. Without this the
    // export writes login/callback.html, which S3 cannot resolve for the
    // /login/callback request — and that path is the MSAL redirect target, so
    // sign-in itself would break, not just deep links.
    trailingSlash: true,
    experimental: {
      devtoolSegmentExplorer: false,
      // Default 30s proxy timeout caused ECONNRESET/500s when lambda-bridge
      // calls queued under load; 3 minutes covers the queued tail. Applies to
      // the dev server only, now that the rewrites below are dev-only.
      proxyTimeout: 180_000,
      // The dev proxy cuts request bodies at 10 MB, so a larger PBIX upload
      // never reached the API and the BYOP page waited forever. Matches the
      // API's own 200 MB upload limit.
      middlewareClientMaxBodySize: "200mb",
    },
    async rewrites() {
      // A static export has no server, so rewrites cannot proxy in production.
      // Routing /api/* and /chatkit/* to the agent-orchestrator is the edge's
      // job there; these rules exist purely for `next dev`.
      if (!isDevServer) {
        return [];
      }

      return [
        // Source Bridge (central_reporting_agent.bridge) is served by the same
        // agent-orchestrator process as everything else — see docs/adr/0005 —
        // so /api/bridge/* needs no special-case rule beyond the generic one.
        { source: "/api/:path*", destination: `${backend}/api/:path*` },
        // The turn endpoint AND its siblings: ChatKit's direct upload strategy
        // posts attachments to /chatkit/attachments, which an exact-match rule
        // on /chatkit alone answers with a 404.
        { source: "/chatkit", destination: `${backend}/chatkit` },
        { source: "/chatkit/:path*", destination: `${backend}/chatkit/:path*` },
      ];
    },
  };
}
