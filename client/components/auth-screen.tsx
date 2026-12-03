"use client";

import { FormEvent, useEffect, useState } from "react";
import { useRouter } from "next/navigation";

import { WorkspaceDialog } from "@/components/workspace-dialog";
import { WorkspaceTraces } from "@/components/workspace-traces";
import { ArrowUpRightIcon, CloseIcon, MoonIcon, SunIcon } from "@/components/icons";
import { clientApi, ClientApiError } from "@/lib/client-api";
import type { AuthMode } from "@/lib/contracts";

const initialFields = { email: "", username: "", display_name: "", password: "" };

export function AuthScreen() {
  const router = useRouter();
  const [mode, setMode] = useState<AuthMode>("login");
  const [fields, setFields] = useState(initialFields);
  const [error, setError] = useState("");
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [isCheckingSession, setIsCheckingSession] = useState(true);
  const [hasCookieConsent, setHasCookieConsent] = useState(false);
  const [isCookieDialogOpen, setIsCookieDialogOpen] = useState(false);
  const [isDark, setIsDark] = useState(false);

  useEffect(() => {
    let active = true;
    clientApi.session().then(() => { if (active) router.replace("/"); }).catch(() => { if (active) setIsCheckingSession(false); });
    return () => { active = false; };
  }, [router]);

  function toggleTheme() {
    setIsDark((current) => !current);
  }

  function switchMode(nextMode: AuthMode) { if (nextMode !== mode) { setMode(nextMode); setError(""); } }
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setError(""); setIsSubmitting(true);
    try {
      if (!hasCookieConsent) { setIsCookieDialogOpen(true); setIsSubmitting(false); return; }
      if (mode === "login") await clientApi.login({ email: fields.email, password: fields.password, cookie_consent: true });
      else await clientApi.register({ ...fields, cookie_consent: true });
      router.replace("/"); router.refresh();
    } catch (submissionError) {
      setError(submissionError instanceof ClientApiError ? submissionError.message : "Something went wrong. Please try again.");
    } finally { setIsSubmitting(false); }
  }
  if (isCheckingSession) return <main className="screen-loading" aria-label="Checking your session"><span className="loading-dot" /></main>;
  const isRegistering = mode === "register";
  return <main className="auth-page" data-theme={isDark ? "dark" : "light"}>
    <aside className="auth-intro" aria-label="Daedulus workspace">
      <header className="auth-topline"><button className="icon-button" type="button" onClick={toggleTheme} aria-label={isDark ? "Use light theme" : "Use dark theme"}>{isDark ? <SunIcon /> : <MoonIcon />}</button></header>
      <div className="auth-intro-copy">
        <p className="auth-intro-title">Daedulus</p>
        <p className="auth-intro-caption">Board design workspace</p>
        <WorkspaceTraces />
      </div>
    </aside>
    <section className="auth-panel" aria-labelledby="auth-title"><div className="auth-panel-inner">
      <h1 id="auth-title" key={mode}>{isRegistering ? "Create account" : "Sign in"}</h1>
      <form className="auth-form" onSubmit={submit} noValidate>
        {isRegistering && <div className="form-row"><Field label="Display name" name="display_name" value={fields.display_name} onChange={(value) => setFields((current) => ({ ...current, display_name: value }))} autoComplete="name" /><Field label="Username" name="username" value={fields.username} onChange={(value) => setFields((current) => ({ ...current, username: value }))} autoComplete="username" hint="Letters, numbers, dots, underscores, and hyphens." /></div>}
        <Field label="Email address" name="email" type="email" value={fields.email} onChange={(value) => setFields((current) => ({ ...current, email: value }))} autoComplete="email" />
        <Field label="Password" name="password" type="password" value={fields.password} onChange={(value) => setFields((current) => ({ ...current, password: value }))} autoComplete={isRegistering ? "new-password" : "current-password"} hint={isRegistering ? "Use at least 12 characters." : undefined} />
        <div className="consent-row"><label className="consent-check"><input type="checkbox" checked={hasCookieConsent} onChange={(event) => setHasCookieConsent(event.target.checked)} required />Allow essential session cookies</label><button className="inline-action" type="button" onClick={() => setIsCookieDialogOpen(true)}>Learn more</button></div>
        <div className="form-status" aria-live="polite">{error && <p className="form-error">{error}</p>}</div>
        <button className="button button-primary button-wide" type="submit" disabled={isSubmitting}>{isSubmitting ? "Working…" : isRegistering ? "Create account" : "Sign in"}</button>
      </form>
      <div className="auth-switch"><button className="inline-action" type="button" onClick={() => switchMode(isRegistering ? "login" : "register")}>{isRegistering ? "Back to sign in" : "Create account"}</button></div>
    </div></section>
    {isCookieDialogOpen && <CookieDialog onClose={() => setIsCookieDialogOpen(false)} onApprove={() => { setHasCookieConsent(true); setIsCookieDialogOpen(false); }} />}
  </main>;
}

function CookieDialog({ onClose, onApprove }: { onClose: () => void; onApprove: () => void }) {
  return <WorkspaceDialog labelledBy="cookie-title" onDismiss={onClose}><div className="dialog-heading"><h2 id="cookie-title">Essential cookies</h2><button className="icon-button" type="button" onClick={onClose} aria-label="Close cookie information"><CloseIcon /></button></div><div className="cookie-copy"><p>Daedulus uses two essential, HTTP-only cookies after you sign in: one keeps your active session secure and the other refreshes it without asking for your password again.</p><p>We do not use advertising, analytics, or cross-site tracking cookies.</p></div><div className="dialog-actions"><button className="button button-secondary" type="button" onClick={onClose} data-dialog-focus>Not now</button><button className="button button-primary" type="button" onClick={onApprove}>Approve essential cookies <ArrowUpRightIcon /></button></div></WorkspaceDialog>;
}

function Field({ label, name, value, onChange, type = "text", autoComplete, hint }: { label: string; name: string; value: string; onChange: (value: string) => void; type?: string; autoComplete?: string; hint?: string }) {
  return <label className="field"><span>{label}</span><input name={name} type={type} value={value} onChange={(event) => onChange(event.target.value)} autoComplete={autoComplete} required aria-describedby={hint ? `${name}-hint` : undefined} />{hint && <small id={`${name}-hint`}>{hint}</small>}</label>;
}
