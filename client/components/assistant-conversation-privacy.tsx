"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import { assistantApi } from "@/lib/assistant-api";
import type { AssistantSession } from "@/lib/assistant-contracts";
import { ClientApiError } from "@/lib/client-api";

export function AssistantConversationPrivacy({ sessionId, onSaved, onDeleted, onClose }: { sessionId: string; onSaved: (session: AssistantSession) => void; onDeleted: () => void; onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [session, setSession] = useState<AssistantSession | null>(null);
  const [days, setDays] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [saving, setSaving] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const busy = saving || deleting;
  useEffect(() => {
    const element = dialog.current;
    if (element && !element.open) element.showModal();
    const controller = new AbortController();
    void assistantApi.retention(sessionId, controller.signal).then(value => {
      if (controller.signal.aborted) return;
      setSession(value); setDays(String(value.retention_days ?? value.retention_policy.default_days));
    }).catch(cause => { if (!controller.signal.aborted) setError(cause instanceof Error ? cause.message : "Unable to read the conversation policy."); });
    return () => { controller.abort(); element?.close(); };
  }, [sessionId]);

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!session || busy) return;
    const amount = Number(days);
    if (!Number.isInteger(amount) || amount < 1 || amount > session.retention_policy.max_days) {
      setError(`Choose a whole number from 1 to ${session.retention_policy.max_days} days.`); return;
    }
    setSaving(true); setError(""); setNotice("");
    try {
      const updated = await assistantApi.setRetention(sessionId, amount);
      setSession(updated); setDays(String(updated.retention_days)); setNotice("Retention updated."); onSaved(updated);
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Unable to save retention."); }
    finally { setSaving(false); }
  }

  async function remove() {
    if (!session || !confirmDelete || busy) return;
    setDeleting(true); setError("");
    try { await assistantApi.deleteConversation(sessionId); onDeleted(); }
    catch (cause) {
      if (cause instanceof ClientApiError && cause.status === 404) onDeleted();
      else setError(cause instanceof Error ? cause.message : "Unable to request deletion. Retry with this same conversation.");
    } finally { setDeleting(false); }
  }

  return <dialog ref={dialog} className="pcb-assistant-evidence-dialog pcb-conversation-privacy-dialog" aria-label="Conversation privacy" onClose={onClose} onCancel={event => { if (busy) event.preventDefault(); }}>
    <button type="button" className="pcb-tool" disabled={busy} onClick={() => dialog.current?.close()}>Close conversation privacy</button>
    <h2>Conversation privacy</h2>
    {error ? <p role="alert" className="pcb-assistant-error">{error}</p> : null}
    {notice ? <p role="status">{notice}</p> : null}
    {session ? <>
      <p>Conversation created {new Date(session.created_at).toLocaleString()}.</p>
      {session.retention_days === null ? <p>This existing conversation has no automatic expiry. Choose a retention period to enable expiry.</p> : <p>Current policy: {session.retention_days} days after conversation activity. Scheduled expiry: {session.expires_at ? new Date(session.expires_at).toLocaleString() : "unavailable"}.</p>}
      <form onSubmit={event => void save(event)}><fieldset disabled={busy || confirmDelete}><legend>Stored conversation retention</legend>
        <label className="field">Keep after activity (days)<input name="retention_days" type="number" min={1} max={session.retention_policy.max_days} step={1} required value={days} onChange={event => setDays(event.target.value)} /></label>
        <p>Service maximum: {session.retention_policy.max_days} days. New conversations default to {session.retention_policy.default_days} days. Reading history does not extend expiry.</p>
        <button type="submit" className="pcb-tool">{saving ? "Saving retention…" : "Save retention"}</button>
      </fieldset></form>
      <p>Expiry and deletion remove this app&apos;s stored conversation, messages, tool traces and conversation events. They cannot remove data already sent to a model provider.</p>
      {confirmDelete ? <section aria-label="Confirm conversation deletion"><h3>Delete this conversation?</h3><p>The conversation becomes unavailable immediately. Its active turn and unfinished analyses are stopped, then stored conversation records are purged after work and quota settlement. Saved scenarios, completed analyses and board revisions remain separate engineering records. This cannot be undone.</p>
        <button type="button" className="pcb-tool" disabled={busy} onClick={() => setConfirmDelete(false)}>Keep conversation</button>
        <button type="button" className="pcb-tool" disabled={busy} onClick={() => void remove()}>{deleting ? "Requesting deletion…" : "Delete conversation permanently"}</button>
      </section> : <button type="button" className="pcb-tool" disabled={busy} onClick={() => { setConfirmDelete(true); setNotice(""); }}>Delete conversation</button>}
    </> : !error ? <p role="status">Loading conversation policy…</p> : null}
  </dialog>;
}
