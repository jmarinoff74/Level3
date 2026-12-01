# Entra authentication

Central Reporting uses the same browser-to-API authentication model as TakOS:

1. The browser loads an ignored runtime config and creates an MSAL public client.
2. A protected route redirects the user to Microsoft Entra ID.
3. MSAL silently acquires a short-lived token for
   `api://{ENTRA_API_APP_ID}/access_as_user`.
4. Every browser API call, ChatKit transport call, voice-token request, and
   authenticated activity stream carries `Authorization: Bearer <token>`.
5. FastAPI verifies the Entra signature through tenant JWKS, issuer, concrete
   tenant, audience, expiry, and delegated `access_as_user` scope. Saved
   canvases and dashboards are owned by the verified Entra `oid`, never a
   browser-provided user header.

There is no password form, browser API key, or localStorage identity in the
normal application path.

## Runtime files

Copy the frontend example to the ignored runtime file:

```bash
cp apps/frontend/public/auth-config.example.json apps/frontend/public/auth-config.json
```

Set the real Entra values in `apps/frontend/public/auth-config.json`:

```json
{
  "entraClientId": "<TakOS-compatible SPA application (client) ID>",
  "entraTenantId": "<Takeda tenant ID>",
  "entraApiAppId": "api://<Central Reporting API application ID>",
  "redirectUri": "http://localhost:3000/login/callback",
  "loginScopes": ["openid", "profile", "email"]
}
```

Set the matching server values in ignored `.env`:

```bash
AUTH_MODE=entra
ENTRA_TENANT_ID=<Takeda tenant ID>
ENTRA_API_APP_ID=api://<Central Reporting API application ID>
ENTRA_REQUIRED_SCOPE=access_as_user
# Optional hardening: accept access tokens issued only to these SPA clients.
# ENTRA_ALLOWED_CLIENT_IDS=<SPA client ID>
```

The browser configuration intentionally contains no client secret. The API
uses public Entra signing keys and likewise needs no browser secret.

## Entra application registration requirements

An Entra administrator must make these one-time configuration changes before
the browser login can work:

- Add `http://localhost:3000/login/callback` to the SPA application's redirect
  URIs for local development. Add the deployed Central Reporting callback URI
  separately for each environment.
- Expose the API delegated scope named `access_as_user` on the API application.
- Authorize the SPA application for that scope and grant the intended Takeda
  users or groups access.
- Keep the tenant single-tenant. `common`, `organizations`, and `consumers`
  are rejected by the API configuration.

TakOS's `apps/web/insights-center/shell/public/config.json` is the source of
the approved tenant/client/API registration values; do not invent replacement
IDs. Its existing localhost callback is `:8080`; Central Reporting requires
the additional `:3000` callback unless its frontend port is deliberately
changed.

## Local-only demo bypass

The API fails closed by default if the Entra settings are missing. For an
isolated local demo with no identity provider available, use the explicit
ignored-only pair below:

```bash
# .env only — never a shared deployment setting
AUTH_MODE=disabled
```

```json
// apps/frontend/public/auth-config.json only — never commit
{ "mode": "disabled" }
```

This bypass creates the fixed local identity `local-dev`; it is intentionally
not a substitute for Entra and must not be enabled in a shared environment.

## Verify

1. Start the Metric MCP, API, and frontend using the local-stack runbook.
2. Browse to `http://localhost:3000/dashboard`; an unauthenticated user is
   redirected to Entra.
3. After the callback, confirm `GET /api/summary` succeeds in the browser.
4. Confirm an unauthenticated request returns `401` with
   `WWW-Authenticate: Bearer`:

   ```bash
   curl -i http://127.0.0.1:8000/api/summary
   ```

5. Confirm the liveness probe remains available without an access token:

   ```bash
   curl http://127.0.0.1:8000/api/health
   ```
