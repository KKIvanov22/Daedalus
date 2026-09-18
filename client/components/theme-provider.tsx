"use client";

import { createContext, ReactNode, use, useCallback, useSyncExternalStore } from "react";
import { MoonIcon, SunIcon } from "@/components/icons";

type Theme = "light" | "dark";
type ThemeContextValue = { theme: Theme; toggleTheme: () => void };
const ThemeContext = createContext<ThemeContextValue | null>(null);
const THEME_KEY = "daedalus-theme";

function subscribe(onStoreChange: () => void) {
  const notify = () => onStoreChange();
  window.addEventListener("storage", notify);
  window.addEventListener("daedalus-theme-change", notify);
  return () => { window.removeEventListener("storage", notify); window.removeEventListener("daedalus-theme-change", notify); };
}
function getSnapshot(): Theme { return window.localStorage.getItem(THEME_KEY) === "dark" ? "dark" : "light"; }
function getServerSnapshot(): Theme { return "light"; }

export function ThemeProvider({ children }: { children: ReactNode }) {
  const theme = useSyncExternalStore(subscribe, getSnapshot, getServerSnapshot);
  const toggleTheme = useCallback(() => { window.localStorage.setItem(THEME_KEY, theme === "dark" ? "light" : "dark"); window.dispatchEvent(new Event("daedalus-theme-change")); }, [theme]);
  return <ThemeContext value={{ theme, toggleTheme }}><div className="app-shell" data-theme={theme}>{children}</div></ThemeContext>;
}

export function ThemeToggle() {
  const value = use(ThemeContext);
  if (!value) throw new Error("ThemeToggle must be used inside ThemeProvider");
  const { theme, toggleTheme } = value;
  return <button className="icon-button" type="button" aria-label={theme === "dark" ? "Use light theme" : "Use dark theme"} onClick={toggleTheme}>{theme === "dark" ? <SunIcon /> : <MoonIcon />}</button>;
}
