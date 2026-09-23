"use client";

import { createContext, ReactNode, use, useCallback, useEffect, useState, useSyncExternalStore } from "react";
import { usePathname } from "next/navigation";
import { MoonIcon, SunIcon } from "@/components/icons";
import { clientApi } from "@/lib/client-api";

export type Theme = "light" | "dark";
type ThemeContextValue = { theme: Theme; setTheme: (theme: Theme) => void; toggleTheme: () => Promise<void> };
const ThemeContext = createContext<ThemeContextValue | null>(null);
const THEME_KEY = "daedalus-theme";
let localThemeChange = 0;

function subscribe(onStoreChange: () => void) {
  const notify = () => onStoreChange();
  window.addEventListener("storage", notify);
  window.addEventListener("daedalus-theme-change", notify);
  return () => { window.removeEventListener("storage", notify); window.removeEventListener("daedalus-theme-change", notify); };
}
function storedTheme(): Theme | null {
  try {
    const value = window.localStorage.getItem(THEME_KEY);
    return value === "dark" || value === "light" ? value : null;
  } catch { return null; }
}
function getSnapshot(): Theme { return storedTheme() ?? "light"; }
function getServerSnapshot(): Theme { return "light"; }
function applyTheme(theme: Theme) {
  localThemeChange += 1;
  try { window.localStorage.setItem(THEME_KEY, theme); } catch { /* Browser storage can be unavailable. */ }
  document.documentElement.dataset.theme = theme;
  window.dispatchEvent(new Event("daedalus-theme-change"));
}

export function ThemeProvider({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const theme = useSyncExternalStore(subscribe, getSnapshot, getServerSnapshot);
  const [error, setError] = useState("");
  useEffect(() => { document.documentElement.dataset.theme = theme; }, [theme]);
  useEffect(() => {
    if (pathname === "/auth") return;
    let active = true;
    const startedAt = localThemeChange;
    void clientApi.preferences().then(async preferences => {
      if (!active || localThemeChange !== startedAt) return;
      const legacyTheme = storedTheme();
      if (preferences.theme === null && legacyTheme) {
        await clientApi.updatePreferences({ theme: legacyTheme });
        return;
      }
      if (preferences.theme) applyTheme(preferences.theme);
    }).catch(() => { /* The protected page reports session and network errors. */ });
    return () => { active = false; };
  }, [pathname]);
  const setTheme = useCallback((nextTheme: Theme) => { applyTheme(nextTheme); setError(""); }, []);
  const toggleTheme = useCallback(async () => {
    try {
      const updated = await clientApi.updatePreferences({ theme: theme === "dark" ? "light" : "dark" });
      if (updated.theme) setTheme(updated.theme);
    }
    catch { setError("Theme could not be saved. Try again from Settings."); }
  }, [setTheme, theme]);
  return <ThemeContext value={{ theme, setTheme, toggleTheme }}><div className="app-shell">{children}{error ? <p className="preferences-sync-error" role="alert">{error}</p> : null}</div></ThemeContext>;
}

export function useTheme() {
  const value = use(ThemeContext);
  if (!value) throw new Error("Theme controls must be used inside ThemeProvider");
  return value;
}

export function ThemeToggle() {
  const { theme, toggleTheme } = useTheme();
  return <button className="icon-button" type="button" aria-label={theme === "dark" ? "Use light theme" : "Use dark theme"} onClick={() => void toggleTheme()}>{theme === "dark" ? <SunIcon /> : <MoonIcon />}</button>;
}
