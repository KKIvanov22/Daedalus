"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { clientApi, ClientApiError } from "@/lib/client-api";
import type { User, UserPreferences } from "@/lib/contracts";
import { useTheme } from "@/components/theme-provider";
import { notifyPreferencesChanged, PREFERENCES_INVALIDATION_KEY } from "@/lib/preferences-invalidation";

export function UserSettings() {
  const router = useRouter();
  const { setTheme } = useTheme();
  const [user, setUser] = useState<User | null>(null);
  const [preferences, setPreferences] = useState<UserPreferences | null>(null);
  const [gridInput, setGridInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const activeRef = useRef(false);
  const requestRef = useRef(0);
  const busyRef = useRef(false);
  const refreshQueuedRef = useRef(false);

  const refresh = useCallback(async () => {
    if (busyRef.current) { refreshQueuedRef.current = true; return; }
    const request = ++requestRef.current;
    try {
      const [nextUser, nextPreferences] = await Promise.all([clientApi.session(), clientApi.preferences()]);
      if (!activeRef.current || request !== requestRef.current) return;
      setUser(nextUser);
      setPreferences(nextPreferences);
      setGridInput(String(nextPreferences.grid_nm / 1_000_000));
      setError("");
      setLoading(false);
    } catch (cause) {
      if (!activeRef.current || request !== requestRef.current) return;
      if (cause instanceof ClientApiError && cause.status === 401) router.replace("/auth");
      else setError(cause instanceof Error ? cause.message : "Unable to load settings.");
      setLoading(false);
    }
  }, [router]);

  useEffect(() => {
    activeRef.current = true;
    let mounted = true;
    queueMicrotask(() => { if (mounted) void refresh(); });
    const onFocus = () => { void refresh(); };
    const onStorage = (event: StorageEvent) => {
      if (event.key === PREFERENCES_INVALIDATION_KEY) void refresh();
    };
    window.addEventListener("focus", onFocus);
    window.addEventListener("storage", onStorage);
    return () => {
      mounted = false;
      activeRef.current = false;
      requestRef.current += 1;
      window.removeEventListener("focus", onFocus);
      window.removeEventListener("storage", onStorage);
    };
  }, [refresh]);

  async function update<K extends keyof UserPreferences>(key: K, value: UserPreferences[K]) {
    if (!preferences || busyRef.current) return;
    busyRef.current = true;
    requestRef.current += 1;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const updated = await clientApi.updatePreferences({ [key]: value });
      setPreferences(updated);
      if (key === "grid_nm") setGridInput(String(updated.grid_nm / 1_000_000));
      if (key === "theme" && updated.theme) setTheme(updated.theme);
      try { notifyPreferencesChanged(window.localStorage, crypto.randomUUID()); } catch { /* Focus refresh still synchronizes tabs without local storage. */ }
      setNotice("Settings saved across your devices.");
    } catch (cause) {
      if (cause instanceof ClientApiError && cause.status === 401) router.replace("/auth");
      else setError(cause instanceof Error ? cause.message : "Unable to save settings.");
    } finally {
      busyRef.current = false;
      setBusy(false);
      if (refreshQueuedRef.current) { refreshQueuedRef.current = false; void refresh(); }
    }
  }

  function saveGrid(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const gridNm = Number(gridInput) * 1_000_000;
    if (!Number.isSafeInteger(gridNm) || gridNm < 1_000 || gridNm > 10_000_000) {
      setError("Snap grid must be between 0.001 and 10 mm in whole nanometres.");
      return;
    }
    void update("grid_nm", gridNm);
  }

  return <main className="settings-page">
    <header className="settings-header"><Link className="brand" href="/">Daedalus</Link><Link className="contents-back" href="/">Workspace</Link></header>
    <div className="settings-heading"><p className="eyebrow">Your account</p><h1>Settings</h1><p>Choose how the workspace looks and set defaults for new editor sessions.</p></div>
    {error ? <p className="form-error" role="alert">{error}</p> : null}
    {notice ? <p className="settings-notice" role="status">{notice}</p> : null}
    {loading ? <p role="status">Loading settings…</p> : preferences && user ? <div className="settings-sections">
      <section className="settings-section" aria-labelledby="appearance-title"><div><p className="eyebrow">Appearance</p><h2 id="appearance-title">Theme</h2><p>Use the same theme when you sign in on another device.</p></div><div className="settings-options" role="group" aria-label="Theme">
        <button type="button" className={(preferences.theme ?? "light") === "light" ? "settings-choice active" : "settings-choice"} aria-pressed={(preferences.theme ?? "light") === "light"} disabled={busy} onClick={() => void update("theme", "light")}>Light</button>
        <button type="button" className={(preferences.theme ?? "light") === "dark" ? "settings-choice active" : "settings-choice"} aria-pressed={(preferences.theme ?? "light") === "dark"} disabled={busy} onClick={() => void update("theme", "dark")}>Dark</button>
      </div></section>
      <section className="settings-section" aria-labelledby="saving-title"><div><p className="eyebrow">Editor</p><h2 id="saving-title">Save mode</h2><p>Drafts stay in this browser until the board is saved to your project.</p></div><div className="settings-options" role="group" aria-label="Save mode">
        <button type="button" className={preferences.save_mode === "auto" ? "settings-choice active" : "settings-choice"} aria-pressed={preferences.save_mode === "auto"} disabled={busy} onClick={() => void update("save_mode", "auto")}>Autosave <small>Save shortly after each edit</small></button>
        <button type="button" className={preferences.save_mode === "manual" ? "settings-choice active" : "settings-choice"} aria-pressed={preferences.save_mode === "manual"} disabled={busy} onClick={() => void update("save_mode", "manual")}>Manual <small>Save when you choose</small></button>
      </div></section>
      <section className="settings-section" aria-labelledby="grid-title"><div><p className="eyebrow">Editor defaults</p><h2 id="grid-title">Snap grid</h2><p>Newly opened boards start with this grid. You can change it temporarily in the editor.</p></div><form className="settings-grid-form" onSubmit={saveGrid}><label className="field" htmlFor="settings-grid-mm"><span>Grid spacing in millimetres</span><input id="settings-grid-mm" name="grid_mm" autoComplete="off" type="number" inputMode="decimal" min="0.001" max="10" step="0.000001" value={gridInput} onChange={event => setGridInput(event.target.value)} required /></label><button className="button button-secondary" type="submit" disabled={busy || !gridInput}>Save grid default</button></form></section>
      <section className="settings-section" aria-labelledby="route-angle-title"><div><p className="eyebrow">Editor defaults</p><h2 id="route-angle-title">Routing angle</h2><p>Newly opened boards start with this bend style. The toolbar can change it for the current session.</p></div><div className="settings-options" role="group" aria-label="Default routing angle">
        <button type="button" className={preferences.route_angle === "45" ? "settings-choice active" : "settings-choice"} aria-pressed={preferences.route_angle === "45"} disabled={busy} onClick={() => void update("route_angle", "45")}>45° bends</button>
        <button type="button" className={preferences.route_angle === "90" ? "settings-choice active" : "settings-choice"} aria-pressed={preferences.route_angle === "90"} disabled={busy} onClick={() => void update("route_angle", "90")}>90° bends</button>
      </div></section>
      <section className="settings-section" aria-labelledby="account-title"><div><p className="eyebrow">Account</p><h2 id="account-title">Signed in as</h2><p>{user.display_name} · {user.email}</p></div></section>
    </div> : <button type="button" className="button button-secondary" onClick={() => { setLoading(true); void refresh(); }}>Retry loading settings</button>}
  </main>;
}
