"use client";

import { createContext, ReactNode, use, useCallback, useEffect, useRef, useState } from "react";
import { usePathname } from "next/navigation";
import { MoonIcon, SunIcon } from "@/components/icons";
import { clientApi } from "@/lib/client-api";
import { notifyPreferencesChanged, PREFERENCES_INVALIDATION_KEY } from "@/lib/preferences-invalidation";

export type Theme = "light" | "dark";
type ThemeContextValue = { theme: Theme; setTheme: (theme: Theme) => void; toggleTheme: () => Promise<void>; themeBusy: boolean };
const ThemeContext = createContext<ThemeContextValue | null>(null);

export function ThemeProvider({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const [theme, setThemeState] = useState<Theme>("light");
  const [themeBusy, setThemeBusy] = useState(false);
  const [error, setError] = useState("");
  const requestRef = useRef(0);
  const localChangeRef = useRef(0);
  const mutationRef = useRef(false);
  const refreshQueuedRef = useRef(false);

  const refreshTheme = useCallback(async () => {
    if (mutationRef.current) { refreshQueuedRef.current = true; return; }
    const request = ++requestRef.current;
    const localChange = localChangeRef.current;
    try {
      const preferences = await clientApi.preferences();
      if (mutationRef.current) refreshQueuedRef.current = true;
      if (request === requestRef.current && localChange === localChangeRef.current && !mutationRef.current)
        setThemeState(preferences.theme ?? "light");
    } catch { /* The protected page reports session and network errors. */ }
  }, []);

  useEffect(() => { document.documentElement.dataset.theme = theme; }, [theme]);
  useEffect(() => {
    if (pathname === "/auth") {
      requestRef.current += 1;
      let active = true;
      queueMicrotask(() => { if (active) setThemeState("light"); });
      return () => { active = false; };
    }
    let active = true;
    queueMicrotask(() => { if (active) void refreshTheme(); });
    const onFocus = () => { void refreshTheme(); };
    const onStorage = (event: StorageEvent) => {
      if (event.key === PREFERENCES_INVALIDATION_KEY) void refreshTheme();
    };
    window.addEventListener("focus", onFocus);
    window.addEventListener("storage", onStorage);
    return () => {
      active = false;
      requestRef.current += 1;
      window.removeEventListener("focus", onFocus);
      window.removeEventListener("storage", onStorage);
    };
  }, [pathname, refreshTheme]);
  const setTheme = useCallback((nextTheme: Theme) => {
    localChangeRef.current += 1;
    setThemeState(nextTheme);
    setError("");
  }, []);
  const toggleTheme = useCallback(async () => {
    if (mutationRef.current) return;
    mutationRef.current = true;
    setThemeBusy(true);
    try {
      const updated = await clientApi.updatePreferences({ theme: theme === "dark" ? "light" : "dark" });
      setTheme(updated.theme ?? "light");
      try { notifyPreferencesChanged(window.localStorage, crypto.randomUUID()); } catch { /* Focus refresh still synchronizes tabs. */ }
    }
    catch { setError("Theme could not be saved. Try again from Settings."); }
    finally {
      mutationRef.current = false;
      setThemeBusy(false);
      if (refreshQueuedRef.current) { refreshQueuedRef.current = false; void refreshTheme(); }
    }
  }, [refreshTheme, setTheme, theme]);
  return <ThemeContext value={{ theme, setTheme, toggleTheme, themeBusy }}><div className="app-shell">{children}{error ? <p className="preferences-sync-error" role="alert">{error}</p> : null}</div></ThemeContext>;
}

export function useTheme() {
  const value = use(ThemeContext);
  if (!value) throw new Error("Theme controls must be used inside ThemeProvider");
  return value;
}

export function ThemeToggle() {
  const { theme, toggleTheme, themeBusy } = useTheme();
  return <button className="icon-button" type="button" aria-label={theme === "dark" ? "Use light theme" : "Use dark theme"} disabled={themeBusy} onClick={() => void toggleTheme()}>{theme === "dark" ? <SunIcon /> : <MoonIcon />}</button>;
}
