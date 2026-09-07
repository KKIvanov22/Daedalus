"use client";

import { FormEvent, useEffect, useState } from "react";
import { useRouter } from "next/navigation";

import { Brand } from "@/components/brand";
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
    <section className="auth-intro" aria-labelledby="auth-intro-title">
      <div className="auth-topline"><Brand /><button className="theme-toggle" type="button" onClick={toggleTheme} aria-label={isDark ? "Use light theme" : "Use dark theme"}>{isDark ? <SunIcon /> : <MoonIcon />}</button></div>
      <div className="auth-intro-copy"><p className="eyebrow">A space for work in progress</p><h1 id="auth-intro-title">Make room for the ideas worth building.</h1><p className="intro-body">Gather early thinking, shape the next move, and keep every project within reach.</p></div>
      <div className="auth-composition" aria-hidden="true"><span /><span /><span /></div>
      <p className="auth-footnote">Thoughtful tools for deliberate work.</p>
    </section>
    <section className="auth-panel" aria-labelledby="auth-title"><div className="auth-panel-inner">
      <div className="auth-tabs" role="tablist" aria-label="Authentication">
        <button type="button" role="tab" aria-selected={mode === "login"} className={mode === "login" ? "is-active" : ""} onClick={() => switchMode("login")}>Sign in</button>
        <button type="button" role="tab" aria-selected={isRegistering} className={isRegistering ? "is-active" : ""} onClick={() => switchMode("register")}>Create account</button>
      </div>
      <div className="auth-heading" key={mode}><p className="eyebrow">{isRegistering ? "Start your workspace" : "Welcome back"}</p><h2 id="auth-title">{isRegistering ? "Create a calm place to begin." : "Pick up where you left off."}</h2></div>
      <form className="auth-form" onSubmit={submit} noValidate>
        {isRegistering && <div className="form-row"><Field label="Display name" name="display_name" value={fields.display_name} onChange={(value) => setFields((current) => ({ ...current, display_name: value }))} autoComplete="name" /><Field label="Username" name="username" value={fields.username} onChange={(value) => setFields((current) => ({ ...current, username: value }))} autoComplete="username" hint="Letters, numbers, dots, underscores, and hyphens." /></div>}
        <Field label="Email address" name="email" type="email" value={fields.email} onChange={(value) => setFields((current) => ({ ...current, email: value }))} autoComplete="email" />
        <Field label="Password" name="password" type="password" value={fields.password} onChange={(value) => setFields((current) => ({ ...current, password: value }))} autoComplete={isRegistering ? "new-password" : "current-password"} hint={isRegistering ? "Use at least 12 characters." : undefined} />
        <label className="consent-check"><input type="checkbox" checked={hasCookieConsent} onChange={(event) => setHasCookieConsent(event.target.checked)} required /><span>I approve essential cookies that keep my session secure. <button type="button" onClick={() => setIsCookieDialogOpen(true)}>Learn more</button></span></label>
        <div className="form-status" aria-live="polite">{error && <p className="form-error">{error}</p>}</div>
        <button className="button button-primary button-wide" type="submit" disabled={isSubmitting}>{isSubmitting ? "Working…" : isRegistering ? "Create account" : "Sign in"}<ArrowUpRightIcon /></button>
      </form>
      <p className="auth-switch">{isRegistering ? "Already have an account?" : "New to PCB?"} <button type="button" onClick={() => switchMode(isRegistering ? "login" : "register")}>{isRegistering ? "Sign in" : "Create one"}</button></p>
    </div></section>
    {isCookieDialogOpen && <CookieDialog onClose={() => setIsCookieDialogOpen(false)} onApprove={() => { setHasCookieConsent(true); setIsCookieDialogOpen(false); }} />}
  </main>;
}

function CookieDialog({ onClose, onApprove }: { onClose: () => void; onApprove: () => void }) {
  return <div className="dialog-backdrop" role="presentation" onMouseDown={onClose}><section className="dialog cookie-dialog" role="dialog" aria-modal="true" aria-labelledby="cookie-title" onMouseDown={(event) => event.stopPropagation()}><div className="dialog-heading"><div><p className="eyebrow">Cookie choices</p><h2 id="cookie-title">A secure session, nothing extra.</h2></div><button className="icon-button" type="button" onClick={onClose} aria-label="Close cookie information"><CloseIcon /></button></div><div className="cookie-copy"><p>PCB uses two essential, HTTP-only cookies after you sign in: one keeps your active session secure and the other refreshes it without asking for your password again.</p><p>We do not use advertising, analytics, or cross-site tracking cookies.</p></div><div className="dialog-actions"><button className="button button-secondary" type="button" onClick={onClose}>Not now</button><button className="button button-primary" type="button" onClick={onApprove}>Approve essential cookies <ArrowUpRightIcon /></button></div></section></div>;
}

function Field({ label, name, value, onChange, type = "text", autoComplete, hint }: { label: string; name: string; value: string; onChange: (value: string) => void; type?: string; autoComplete?: string; hint?: string }) {
  return <label className="field"><span>{label}</span><input name={name} type={type} value={value} onChange={(event) => onChange(event.target.value)} autoComplete={autoComplete} required aria-describedby={hint ? `${name}-hint` : undefined} />{hint && <small id={`${name}-hint`}>{hint}</small>}</label>;
}
