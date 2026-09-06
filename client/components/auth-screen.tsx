"use client";

import { FormEvent, useEffect, useState } from "react";
import { useRouter } from "next/navigation";

import { Brand } from "@/components/brand";
import { ArrowUpRightIcon } from "@/components/icons";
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

  useEffect(() => {
    let active = true;
    clientApi.session().then(() => { if (active) router.replace("/"); }).catch(() => { if (active) setIsCheckingSession(false); });
    return () => { active = false; };
  }, [router]);

  function switchMode(nextMode: AuthMode) { if (nextMode !== mode) { setMode(nextMode); setError(""); } }
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setError(""); setIsSubmitting(true);
    try {
      if (mode === "login") await clientApi.login({ email: fields.email, password: fields.password });
      else await clientApi.register(fields);
      router.replace("/"); router.refresh();
    } catch (submissionError) {
      setError(submissionError instanceof ClientApiError ? submissionError.message : "Something went wrong. Please try again.");
    } finally { setIsSubmitting(false); }
  }
  if (isCheckingSession) return <main className="screen-loading" aria-label="Checking your session"><span className="loading-dot" /></main>;
  const isRegistering = mode === "register";
  return <main className="auth-page">
    <section className="auth-intro" aria-labelledby="auth-intro-title">
      <Brand />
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
        <div className="form-status" aria-live="polite">{error && <p className="form-error">{error}</p>}</div>
        <button className="button button-primary button-wide" type="submit" disabled={isSubmitting}>{isSubmitting ? "Working…" : isRegistering ? "Create account" : "Sign in"}<ArrowUpRightIcon /></button>
      </form>
      <p className="auth-switch">{isRegistering ? "Already have an account?" : "New to PCB?"} <button type="button" onClick={() => switchMode(isRegistering ? "login" : "register")}>{isRegistering ? "Sign in" : "Create one"}</button></p>
    </div></section>
  </main>;
}

function Field({ label, name, value, onChange, type = "text", autoComplete, hint }: { label: string; name: string; value: string; onChange: (value: string) => void; type?: string; autoComplete?: string; hint?: string }) {
  return <label className="field"><span>{label}</span><input name={name} type={type} value={value} onChange={(event) => onChange(event.target.value)} autoComplete={autoComplete} required aria-describedby={hint ? `${name}-hint` : undefined} />{hint && <small id={`${name}-hint`}>{hint}</small>}</label>;
}
