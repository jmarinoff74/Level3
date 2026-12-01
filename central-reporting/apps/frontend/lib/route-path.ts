/**
 * The app route for a browser path: the deployment base path and any trailing
 * slash/index document removed, "/" for Home. Deployed builds serve under NEXT_PUBLIC_BASE_PATH.
 */
export function appRoute(path: string, basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? ""): string {
  const base = basePath.replace(/\/$/, "");
  let route = path;
  if (base && (route === base || route.startsWith(`${base}/`))) route = route.slice(base.length);
  return route.replace(/\/index\.html$/, "").replace(/\/+$/, "") || "/";
}
