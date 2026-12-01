"use client";

/**
 * Light/dark theme. Applied as data-theme attribute on <html>; CSS variables
 * in globals.css invert accordingly. Persisted to localStorage so the user's
 * choice survives reloads.
 */

import { useEffect, useReducer } from "react";

export type Theme = "light" | "dark";

const KEY = "takgen-theme";
let theme: Theme = "dark";
const listeners = new Set<() => void>();
let initialized = false;

function applyToDocument(t: Theme): void {
  if (typeof document === "undefined") return;
  document.documentElement.setAttribute("data-theme", t);
  document.documentElement.style.colorScheme = t;
}

function init(opts: { apply?: boolean } = {}): void {
  if (initialized || typeof window === "undefined") return;
  initialized = true;
  try {
    const stored = window.localStorage.getItem(KEY);
    if (stored === "light" || stored === "dark") {
      theme = stored;
    }
    // No system-preference fallback — dark is the intended default.
  } catch {
    /* ignore */
  }
  if (opts.apply !== false) applyToDocument(theme);
}

export function getTheme(): Theme {
  return theme;
}

export function setTheme(t: Theme): void {
  theme = t;
  applyToDocument(t);
  if (typeof window !== "undefined") {
    try {
      window.localStorage.setItem(KEY, t);
    } catch {
      /* ignore */
    }
  }
  listeners.forEach((fn) => fn());
}

export function toggleTheme(): void {
  setTheme(theme === "dark" ? "light" : "dark");
}

export function useTheme(): readonly [Theme, (t: Theme) => void] {
  // localStorage is deliberately NOT read here: this runs during render,
  // including the client's hydration pass, where a stored "light" theme
  // would disagree with the server-rendered default and trip a React
  // hydration error (a real overlay on /adherence). init() runs in the
  // mount effect below instead, and force() re-renders with the stored
  // theme immediately after hydration.
  const [, force] = useReducer((x: number) => x + 1, 0);
  useEffect(() => {
    init();
    applyToDocument(theme);
    listeners.add(force);
    force();
    return () => {
      listeners.delete(force);
    };
  }, []);
  return [theme, setTheme] as const;
}
