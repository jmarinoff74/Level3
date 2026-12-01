"use client";

import {
  BrowserAuthError,
  BrowserCacheLocation,
  InteractionRequiredAuthError,
  PublicClientApplication,
  type AccountInfo,
  type AuthenticationResult,
} from "@azure/msal-browser";
import {
  createElement,
  createContext,
  useContext,
  useEffect,
  useMemo,
  useState,
  type PropsWithChildren,
} from "react";

const DEFAULT_LOGIN_SCOPES = ["openid", "profile", "email"];
const API_SCOPE_NAME = "access_as_user";
const CALLBACK_PATH = "/login/callback";
// The prefix the app is served under (see next.config.mjs). Empty locally.
// basePath prefixes Next's own routing and assets but NOT fetch() strings or
// window.location comparisons, so anything below that builds a URL by hand has
// to apply it explicitly.
const BASE_PATH = (process.env.NEXT_PUBLIC_BASE_PATH ?? "").replace(/\/$/, "");
const withBasePath = (path: string): string => `${BASE_PATH}${path}`;

// Same-origin prefix that reaches the backend through the CDN (see
// next.config.mjs). Distinct from BASE_PATH: static assets live under the
// app's folder, API calls are routed to the gateway. Empty locally.
const API_BASE = (process.env.NEXT_PUBLIC_API_BASE ?? "").replace(/\/$/, "");

/**
 * Prefix a root-absolute backend path with API_BASE.
 *
 * Call sites across the app pass literals like "/api/summary" and "/chatkit".
 * Those resolve against the origin root, which under this deployment is a
 * different application, so they are rewritten here — one choke point rather
 * than every caller. Absolute URLs and Request objects are passed through.
 */
export function apiUrl(input: RequestInfo | URL): RequestInfo | URL {
  if (!API_BASE || typeof input !== "string") return input;
  if (!input.startsWith("/") || input.startsWith(`${API_BASE}/`)) return input;
  return `${API_BASE}${input}`;
}
const LOCAL_DEMO_SIGNED_OUT_KEY = "takgen-local-demo-signed-out";

type AuthMode = "entra" | "disabled";

type RuntimeAuthConfig = {
  mode?: AuthMode;
  entraClientId?: string;
  entraTenantId?: string;
  entraApiAppId?: string;
  redirectUri?: string;
  loginScopes?: string[];
};

export type Identity = {
  id: string;
  name: string;
  username: string;
  tenantId: string;
};

export type AuthStatus = "loading" | "authenticated" | "unauthenticated" | "configuration-error";

type AuthContextValue = {
  status: AuthStatus;
  identity: Identity | null;
  error: string | null;
  isLocalDemo: boolean;
  signIn: (returnTo?: string) => Promise<void>;
  signOut: () => Promise<void>;
};

const AuthContext = createContext<AuthContextValue | null>(null);

let runtimeConfig: RuntimeAuthConfig | null = null;
let msal: PublicClientApplication | null = null;
let initialized: Promise<AuthenticationResult | null> | null = null;

const localDemoIdentity: Identity = {
  id: "local-dev",
  name: "Local developer",
  username: "local-dev",
  tenantId: "local",
};

function localDemoIsSignedOut(): boolean {
  try {
    return window.sessionStorage.getItem(LOCAL_DEMO_SIGNED_OUT_KEY) === "true";
  } catch {
    return false;
  }
}

function setLocalDemoSignedOut(signedOut: boolean): void {
  try {
    if (signedOut) window.sessionStorage.setItem(LOCAL_DEMO_SIGNED_OUT_KEY, "true");
    else window.sessionStorage.removeItem(LOCAL_DEMO_SIGNED_OUT_KEY);
  } catch {
    // The local-only fallback still works for browsers that block storage.
  }
}

function apiScope(appId: string): string {
  return `api://${appId.replace(/^api:\/\//i, "")}/${API_SCOPE_NAME}`;
}

function defaultRedirectUri(): string {
  return new URL(withBasePath(CALLBACK_PATH), window.location.origin).toString();
}

function toIdentity(account: AccountInfo): Identity {
  const claims = account.idTokenClaims ?? {};
  const oid = typeof claims.oid === "string" ? claims.oid : account.localAccountId;
  const accountName = nonEmpty(account.name);
  const accountUsername = nonEmpty(account.username);
  const claimUsername = stringClaim(claims, "preferred_username") ?? stringClaim(claims, "upn");
  // Match TakOS UserDetailsService: AccountInfo.name is the human label and
  // AccountInfo.username is the UPN/email fallback. The object id is for
  // stable ownership only and must never become a display name.
  const displayName = firstDisplayValue(accountName, accountUsername, claimUsername, stringClaim(claims, "name"))
    ?? "Takeda user";
  return {
    id: oid,
    name: displayName,
    username: accountUsername ?? claimUsername ?? oid,
    tenantId: account.tenantId,
  };
}

function nonEmpty(value: string | null | undefined): string | null {
  const normalized = value?.trim();
  return normalized ? normalized : null;
}

function stringClaim(claims: Record<string, unknown>, key: string): string | null {
  const value = claims[key];
  return typeof value === "string" ? nonEmpty(value) : null;
}

function firstDisplayValue(...values: Array<string | null>): string | null {
  return values.find((value) => value && !looksLikeObjectId(value)) ?? null;
}

function looksLikeObjectId(value: string): boolean {
  return /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(value);
}

function activeAccount(): AccountInfo | null {
  if (!msal) return null;
  const account = msal.getActiveAccount() ?? msal.getAllAccounts()[0] ?? null;
  if (account) msal.setActiveAccount(account);
  return account;
}

function configError(config: RuntimeAuthConfig): string | null {
  if (config.mode === "disabled") return null;
  if (!config.entraClientId || !config.entraTenantId || !config.entraApiAppId) {
    return "Entra configuration is incomplete. Configure auth-config.json before using Central Reporting.";
  }
  return null;
}

function safeReturnUrl(state: string | null | undefined): string {
  // Fall back to the app's own root, not the origin root: under a basePath the
  // latter is a different application entirely.
  const home = withBasePath("/") || "/";
  if (!state) return home;
  try {
    const url = new URL(state, window.location.origin);
    return url.origin === window.location.origin ? `${url.pathname}${url.search}${url.hash}` : home;
  } catch {
    return home;
  }
}

async function loadConfig(): Promise<RuntimeAuthConfig> {
  if (runtimeConfig) return runtimeConfig;
  const configUrl = withBasePath("/auth-config.json");
  const response = await fetch(configUrl, { cache: "no-store" });
  if (!response.ok) {
    throw new Error(`Missing ${configUrl}. Copy auth-config.example.json and add your Entra runtime values.`);
  }
  const raw = (await response.json()) as RuntimeAuthConfig;
  const error = configError(raw);
  if (error) throw new Error(error);
  runtimeConfig = raw;
  return raw;
}

async function initialize(): Promise<AuthenticationResult | null> {
  if (initialized) return initialized;
  initialized = (async () => {
    const config = await loadConfig();
    if (config.mode === "disabled") return null;
    msal = new PublicClientApplication({
      auth: {
        clientId: config.entraClientId!,
        authority: `https://login.microsoftonline.com/${config.entraTenantId!}`,
        redirectUri: config.redirectUri || defaultRedirectUri(),
        postLogoutRedirectUri: new URL(withBasePath("/login"), window.location.origin).toString(),
      },
      cache: { cacheLocation: BrowserCacheLocation.SessionStorage },
    });
    await msal.initialize();
    const result = await msal.handleRedirectPromise({ navigateToLoginRequestUrl: false });
    const account = result?.account ?? activeAccount();
    if (account) msal.setActiveAccount(account);
    const callbackPath = withBasePath(CALLBACK_PATH);
    const currentPath = window.location.pathname.replace(/\/$/, "");
    if (currentPath === callbackPath) {
      // Next has already selected the callback route by this point. A full
      // same-origin navigation hands control back to the protected route after
      // MSAL has consumed the response, avoiding a callback-screen dead end.
      window.location.replace(safeReturnUrl(result?.state));
    }
    return result;
  })();
  return initialized;
}

function currentConfig(): RuntimeAuthConfig {
  if (!runtimeConfig) throw new Error("Entra auth has not been initialized.");
  return runtimeConfig;
}

// MSAL records "an interaction is running" in sessionStorage and refuses to
// start another until that flag clears. A redirect that never completes leaves
// it set — the user closed the Entra page, pressed back, or Entra rejected the
// request outright (e.g. AADSTS500113, no reply URL registered on the app). Every
// later attempt then throws `interaction_in_progress` and the tab is wedged
// until someone clears storage by hand, with the UI stuck on "Verifying
// session" and no hint as to why. Recover instead of dead-ending.
function isInteractionInProgress(error: unknown): boolean {
  return error instanceof BrowserAuthError && error.errorCode === "interaction_in_progress";
}

async function clearStaleInteraction(client: PublicClientApplication): Promise<void> {
  try {
    await (client as { clearCache?: () => Promise<void> }).clearCache?.();
  } catch {
    // Fall through to the storage sweep, which is the part that matters.
  }
  // Backstop that does not depend on MSAL internals: the flag lives under a key
  // ending in "interaction.status", whose prefix has changed across releases.
  try {
    Object.keys(window.sessionStorage)
      .filter((key) => key.endsWith("interaction.status"))
      .forEach((key) => window.sessionStorage.removeItem(key));
  } catch {
    // sessionStorage unavailable (privacy mode); nothing further to try.
  }
}

/** Start a redirect, recovering once from a stale interaction flag. */
async function redirectOnce(
  client: PublicClientApplication,
  run: () => Promise<void>,
): Promise<void> {
  try {
    await run();
  } catch (error) {
    if (!isInteractionInProgress(error)) throw error;
    await clearStaleInteraction(client);
    await run();
  }
}

export async function getAccessToken(forceRefresh = false): Promise<string | null> {
  await initialize();
  const config = currentConfig();
  if (config.mode === "disabled") return null;
  const account = activeAccount();
  if (!account || !msal) throw new Error("No active Entra account is available.");
  const scopes = [apiScope(config.entraApiAppId!)];
  try {
    return (await msal.acquireTokenSilent({ account, scopes, forceRefresh })).accessToken;
  } catch (error) {
    if (error instanceof InteractionRequiredAuthError) {
      const client = msal;
      await redirectOnce(client, () => client.acquireTokenRedirect({ account, scopes }));
    }
    throw error;
  }
}

/** Browser API client equivalent of TakOS's MSAL HTTP interceptor. */
export async function authFetch(input: RequestInfo | URL, init: RequestInit = {}): Promise<Response> {
  const target = apiUrl(input);
  const token = await getAccessToken();
  const headers = new Headers(init.headers);
  if (token) headers.set("Authorization", `Bearer ${token}`);
  let response = await fetch(target, { ...init, headers });
  if (response.status === 401 && token) {
    const refreshed = await getAccessToken(true);
    if (refreshed) headers.set("Authorization", `Bearer ${refreshed}`);
    response = await fetch(target, { ...init, headers });
  }
  return response;
}

async function login(returnTo?: string): Promise<void> {
  await initialize();
  const config = currentConfig();
  if (config.mode === "disabled") {
    setLocalDemoSignedOut(false);
    return;
  }
  if (!msal) throw new Error("Entra client could not be initialized.");
  const target = returnTo || window.location.href;
  const client = msal;
  await redirectOnce(client, () =>
    client.loginRedirect({
      scopes: config.loginScopes?.length ? config.loginScopes : DEFAULT_LOGIN_SCOPES,
      redirectStartPage: target,
      state: target,
    }),
  );
}

async function logout(): Promise<void> {
  await initialize();
  const config = currentConfig();
  if (config.mode === "disabled") {
    setLocalDemoSignedOut(true);
    window.location.assign("/login");
    return;
  }
  const account = activeAccount();
  if (!account || !msal) {
    window.location.assign("/login");
    return;
  }
  await msal.logoutRedirect({
    account,
    postLogoutRedirectUri: new URL(withBasePath("/login"), window.location.origin).toString(),
    logoutHint:
      typeof account.idTokenClaims?.login_hint === "string"
        ? account.idTokenClaims.login_hint
        : account.loginHint,
  });
}

export function AuthProvider({ children }: PropsWithChildren) {
  const [status, setStatus] = useState<AuthStatus>("loading");
  const [identity, setIdentity] = useState<Identity | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [isLocalDemo, setIsLocalDemo] = useState(false);

  useEffect(() => {
    let mounted = true;
    void initialize()
      .then(() => {
        if (!mounted) return;
        const config = currentConfig();
        if (config.mode === "disabled") {
          setIsLocalDemo(true);
          const signedOut = localDemoIsSignedOut();
          setIdentity(signedOut ? null : localDemoIdentity);
          setStatus(signedOut ? "unauthenticated" : "authenticated");
          return;
        }
        setIsLocalDemo(false);
        const account = activeAccount();
        setIdentity(account ? toIdentity(account) : null);
        setStatus(account ? "authenticated" : "unauthenticated");
      })
      .catch((cause: unknown) => {
        if (!mounted) return;
        setError(cause instanceof Error ? cause.message : "Failed to initialize Entra authentication.");
        setStatus("configuration-error");
      });
    return () => { mounted = false; };
  }, []);

  const value = useMemo<AuthContextValue>(() => ({
    status,
    identity,
    error,
    isLocalDemo,
    signIn: async (returnTo?: string) => {
      await login(returnTo);
      if (currentConfig().mode === "disabled") {
        setIdentity(localDemoIdentity);
        setStatus("authenticated");
      }
    },
    signOut: logout,
  }), [status, identity, error, isLocalDemo]);
  return createElement(AuthContext.Provider, { value }, children);
}

export function useAuth(): AuthContextValue {
  const value = useContext(AuthContext);
  if (!value) throw new Error("useAuth must be used below AuthProvider.");
  return value;
}
