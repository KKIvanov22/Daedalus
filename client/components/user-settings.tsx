"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { clientApi, ClientApiError } from "@/lib/client-api";
import type { User, UserPreferences } from "@/lib/contracts";
import { useTheme } from "@/components/theme-provider";
import { notifyPreferencesChanged } from "@/lib/preferences-invalidation";

export function UserSettings() {
  const router = useRouter();
  const { theme, setTheme } = useTheme();
  const [user, setUser] = useState<User | null>(null);
  const [preferences, setPreferences] = useState<UserPreferences | null>(null);
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  useEffect(() => {
    let active = true;
    void Promise.all([clientApi.session(), clientApi.preferences()]).then(([nextUser, nextPreferences]) => {
      if (!active) return;
      setUser(nextUser);
      setPreferences(nextPreferences);
      setLoading(false);
    }).catch(cause => {
      if (!active) return;
      if (cause instanceof ClientApiError && cause.status === 401) router.replace("/auth");
      else setError(cause instanceof Error ? cause.message : "Unable to load settings.");
      setLoading(false);
    });
    return () => { active = false; };
  }, [router]);

  async function update<K extends keyof UserPreferences>(key: K, value: UserPreferences[K]) {
    if (!preferences || busy) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const updated = await clientApi.updatePreferences({ [key]: value });
      setPreferences(updated);
      if (key === "theme" && updated.theme) setTheme(updated.theme);
      try { notifyPreferencesChanged(window.localStorage, crypto.randomUUID()); } catch { /* Focus refresh still synchronizes tabs without local storage. */ }
      setNotice("Settings saved across your devices.");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Unable to save settings.");
    } finally { setBusy(false); }
  }

  return <main className="settings-page">
    <header className="settings-header"><Link className="brand" href="/">Daedalus</Link><Link className="contents-back" href="/">Workspace</Link></header>
    <div className="settings-heading"><p className="eyebrow">Your account</p><h1>Settings</h1><p>Choose how the workspace looks and how your board edits are saved.</p></div>
    {error ? <p className="form-error" role="alert">{error}</p> : null}
    {notice ? <p className="settings-notice" role="status">{notice}</p> : null}
    {loading ? <p role="status">Loading settings…</p> : preferences && user ? <div className="settings-sections">
      <section className="settings-section" aria-labelledby="appearance-title"><div><p className="eyebrow">Appearance</p><h2 id="appearance-title">Theme</h2><p>Use the same theme when you sign in on another device.</p></div><div className="settings-options" role="group" aria-label="Theme">
        <button type="button" className={(preferences.theme ?? theme) === "light" ? "settings-choice active" : "settings-choice"} aria-pressed={(preferences.theme ?? theme) === "light"} disabled={busy} onClick={() => void update("theme", "light")}>Light</button>
        <button type="button" className={(preferences.theme ?? theme) === "dark" ? "settings-choice active" : "settings-choice"} aria-pressed={(preferences.theme ?? theme) === "dark"} disabled={busy} onClick={() => void update("theme", "dark")}>Dark</button>
      </div></section>
      <section className="settings-section" aria-labelledby="saving-title"><div><p className="eyebrow">Editor</p><h2 id="saving-title">Save mode</h2><p>Drafts stay in this browser until the board is saved to your project.</p></div><div className="settings-options" role="group" aria-label="Save mode">
        <button type="button" className={preferences.save_mode === "auto" ? "settings-choice active" : "settings-choice"} aria-pressed={preferences.save_mode === "auto"} disabled={busy} onClick={() => void update("save_mode", "auto")}>Autosave <small>Save shortly after each edit</small></button>
        <button type="button" className={preferences.save_mode === "manual" ? "settings-choice active" : "settings-choice"} aria-pressed={preferences.save_mode === "manual"} disabled={busy} onClick={() => void update("save_mode", "manual")}>Manual <small>Save when you choose</small></button>
      </div></section>
      <section className="settings-section" aria-labelledby="account-title"><div><p className="eyebrow">Account</p><h2 id="account-title">Signed in as</h2><p>{user.display_name} · {user.email}</p></div></section>
    </div> : null}
  </main>;
}
