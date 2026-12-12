"use client";

import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { assistantApi, streamAssistantEvents } from "@/lib/assistant-api";
import { ClientApiError, clientApi } from "@/lib/client-api";
import { catalogEvidenceLabel, catalogEvidenceRecords, type CatalogEvidenceRecord } from "@/lib/assistant-catalog-evidence";
import type { PreferredCatalogRecord } from "./assistant-catalog-library";
import { assistantErrorMessage, mergeAssistantMessages } from "@/lib/assistant-state";
import type { AssistantCapabilities, AssistantEntityType, AssistantEvidence, AssistantHighlight, AssistantMessage, AssistantSession } from "@/lib/assistant-contracts";
import "./assistant-panel.css";
import { AssistantScenarioEditor } from "./assistant-scenario-editor";
import dynamic from "next/dynamic";
import type { SpiceBoardChoices } from "@/lib/assistant-spice-board";

const SpiceScenarioEditor = dynamic(() => import("./assistant-spice-scenario-editor").then(module => module.AssistantSpiceScenarioEditor), { ssr: false });
const AnalysisDialog = dynamic(() => import("./assistant-analysis-dialog").then(module => module.AssistantAnalysisDialog), { ssr: false });
const ConversationPrivacy = dynamic(() => import("./assistant-conversation-privacy").then(module => module.AssistantConversationPrivacy), { ssr: false });
const ScenarioRebinding = dynamic(() => import("./assistant-scenario-rebinding").then(module => module.AssistantScenarioRebinding), { ssr: false });
const DocumentLibrary = dynamic(() => import("./assistant-document-library").then(module => module.AssistantDocumentLibrary), { ssr: false });
const EditLibrary = dynamic(() => import("./assistant-edit-library").then(module => module.AssistantEditLibrary), { ssr: false });
const CatalogLibrary = dynamic(() => import("./assistant-catalog-library").then(module => module.AssistantCatalogLibrary), { ssr: false });

export type AssistantContext = { revision: number; selected: string[]; viewport_um: [number, number, number, number] | null };
export type AssistantEntityInfo = ReadonlyMap<string, { label: string; type: AssistantEntityType }>;
type Props = {
  boardId: string; revisionId: string; revision: number; dirty: boolean; saving: boolean; selectionCount: number;
  prepareContext: () => Promise<AssistantContext>;
  onFocus: (type: AssistantEntityType, id: string, revision: number) => void;
  onHighlight: (highlights: AssistantHighlight[], revision: number) => void;
  entities: AssistantEntityInfo;
  spiceBoard: SpiceBoardChoices | null;
  onRefresh: () => Promise<void>;
};
const terminal = new Set(["completed", "cancelled", "failed", "stale"]);

export function AssistantPanel({ boardId, revisionId, revision, dirty, saving, selectionCount, prepareContext, onFocus, onHighlight, entities, spiceBoard, onRefresh }: Props) {
  const [ownerId, setOwnerId] = useState("");
  const [capabilities, setCapabilities] = useState<AssistantCapabilities | null>(null);
  const [sessions, setSessions] = useState<AssistantSession[]>([]);
  const [sessionId, setSessionIdValue] = useState("");
  const [draftRetention, setDraftRetention] = useState("");
  const currentSession = useRef("");
  const setSessionId = useCallback((value: string) => { currentSession.current = value; setSessionIdValue(value); }, []);
  const [privacyNotice, setPrivacyNotice] = useState("");
  const [privacyOpen, setPrivacyOpen] = useState(false);
  const newConversationButton = useRef<HTMLButtonElement>(null);
  const [messages, setMessages] = useState<AssistantMessage[]>([]);
  const [consent, setConsent] = useState(false);
  const [grantedBinding, setGrantedBinding] = useState<string | null>(null);
  const [text, setText] = useState("");
  const [tier, setTier] = useState<"fast" | "standard" | "deep">("standard");
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [connection, setConnection] = useState("Connecting");
  const [progress, setProgress] = useState("");
  const [error, setError] = useState("");
  const [older, setOlder] = useState<string | null>(null);
  const [evidence, setEvidence] = useState<AssistantEvidence[] | null>(null);
  const [evidenceLoading, setEvidenceLoading] = useState(false);
  const [observedRevision, setObservedRevision] = useState(revision);
  const [spiceOpen, setSpiceOpen] = useState(false);
  const [spiceInitialized, setSpiceInitialized] = useState(false);
  const spiceOpenInFlight = useRef(false);
  const [spiceInitialRevision, setSpiceInitialRevision] = useState(revision);
  const [spiceSelected, setSpiceSelected] = useState<string[]>([]);
  const [preparingSpice, setPreparingSpice] = useState(false);
  const [analysisOpen, setAnalysisOpen] = useState(false);
  const [analysisInitialized, setAnalysisInitialized] = useState(false);
  const [rebindOpen, setRebindOpen] = useState(false);
  const [rebindInitialized, setRebindInitialized] = useState(false);
  const [preferredScenario, setPreferredScenario] = useState<string | null>(null);
  const [preferredJob, setPreferredJob] = useState<string | null>(null);
  const analysisButton = useRef<HTMLButtonElement>(null);
  const documentsButton = useRef<HTMLButtonElement>(null);
  const [documentsOpen, setDocumentsOpen] = useState(false);
  const [documentsInitialized, setDocumentsInitialized] = useState(false);
  const editsButton = useRef<HTMLButtonElement>(null);
  const [editsOpen, setEditsOpen] = useState(false);
  const [preferredEdit,setPreferredEdit] = useState<string|null>(null);
  const catalogButton = useRef<HTMLButtonElement>(null);
  const [catalogOpen, setCatalogOpen] = useState(false);
  const [preferredCatalog,setPreferredCatalog] = useState<PreferredCatalogRecord|null>(null);
  const [catalogInitialized, setCatalogInitialized] = useState(false);
  const retry = useRef<{ sessionId: string; payload: Parameters<typeof assistantApi.send>[1] } | null>(null);
  const active = messages.some(message => !terminal.has(message.status));
  const storageKey = `pcb-assistant-session-v1:${boardId}`;
  async function openSpice() {
    if (!spiceBoard || spiceOpenInFlight.current) return;
    spiceOpenInFlight.current = true;
    setPreparingSpice(true); setError("");
    try { const context = await prepareContext(); if (!spiceInitialized) setSpiceInitialRevision(context.revision); setSpiceSelected(context.selected); setSpiceInitialized(true); setSpiceOpen(true); }
    catch (cause) { setError(cause instanceof Error ? cause.message : "Unable to prepare the model scenario."); }
    finally { spiceOpenInFlight.current = false; setPreparingSpice(false); }
  }
  function openCatalogEvidence(record:CatalogEvidenceRecord) { setEvidence(null);setPreferredCatalog({...record,requestId:crypto.randomUUID()});setCatalogInitialized(true);setCatalogOpen(true); }
  function openAnalysis(jobId: string | null = null) { setPreferredJob(jobId); setAnalysisInitialized(true); setAnalysisOpen(true); }

  useEffect(() => {
    const controller = new AbortController();
    void Promise.all([assistantApi.capabilities(controller.signal), assistantApi.sessions(boardId, controller.signal), clientApi.session()]).then(([config, list, user]) => {
      if (controller.signal.aborted) return;
      setCapabilities(config);
      setOwnerId(user.user_id);
      setDraftRetention(String(config.retention_policy.default_days));
      setSessions(list.sessions);
      let stored = "";
      try { stored = sessionStorage.getItem(storageKey) ?? ""; } catch { /* Durable history remains on the server. */ }
      setSessionId(list.sessions.find(session => session.session_id === stored)?.session_id ?? list.sessions[0]?.session_id ?? "");
      setLoading(false);
    }).catch(cause => { if (!controller.signal.aborted) { setError(cause instanceof Error ? cause.message : "Unable to load the assistant."); setLoading(false); } });
    return () => controller.abort();
  }, [boardId, storageKey, setSessionId]);

  useEffect(() => {
    if (!sessionId) return;
    const controller = new AbortController();
    let cursor = 0;
    let refreshing = false;
    let refreshAgain = false;
    const unavailable = () => {
      controller.abort();
      if (currentSession.current !== sessionId) return;
      setSessions(current => current.filter(item => item.session_id !== sessionId));
      setMessages([]); setOlder(null); setConsent(false); setGrantedBinding(null); setSessionId(""); setPrivacyOpen(false); setEvidence(null); setProgress("");
      retry.current = null;
      try { sessionStorage.removeItem(storageKey); } catch { /* Tab storage is optional. */ }
      setError(""); setPrivacyNotice("This conversation is no longer available.");
      const period = capabilities?.retention_policy.default_days;
      if (period !== undefined) setDraftRetention(String(period));
    };
    const refresh = async () => {
      if (refreshing) { refreshAgain = true; return; }
      refreshing = true;
      try {
        do {
          refreshAgain = false;
          const snapshot = await assistantApi.history(sessionId, undefined, controller.signal);
          if (controller.signal.aborted) return;
          setMessages(current => mergeAssistantMessages(current, snapshot.messages));
          setOlder(snapshot.next_cursor);
          setGrantedBinding(snapshot.provider_consent ? snapshot.provider_binding ?? null : null);
          setConsent(snapshot.provider_consent && snapshot.provider_binding === capabilities?.provider_binding);
        } while (refreshAgain && !controller.signal.aborted);
      } catch (cause) {
        if (!controller.signal.aborted) {
          if (cause instanceof ClientApiError && cause.status === 404) unavailable();
          else setError(cause instanceof Error ? cause.message : "Unable to load conversation history.");
        }
      } finally { refreshing = false; }
    };
    void (async () => {
      try {
        const snapshot = await assistantApi.history(sessionId, undefined, controller.signal);
        if (controller.signal.aborted) return;
        cursor = snapshot.event_sequence;
        setMessages(current => mergeAssistantMessages(current, snapshot.messages));
        setOlder(snapshot.next_cursor);
        setGrantedBinding(snapshot.provider_consent ? snapshot.provider_binding ?? null : null);
        setConsent(snapshot.provider_consent && snapshot.provider_binding === capabilities?.provider_binding);
        try { sessionStorage.setItem(storageKey, sessionId); } catch { /* The history picker still works without tab storage. */ }
        while (!controller.signal.aborted) {
          try {
            setConnection("Live");
            await streamAssistantEvents(sessionId, cursor, event => {
              if (event.type === "conversation_unavailable") { unavailable(); return; }
              if (event.type === "board_revision") { setObservedRevision(Number(event.payload.rev)); return; }
              if (event.sequence <= cursor || controller.signal.aborted) return;
              cursor = event.sequence;
              if (event.type === "thinking" || event.type === "provider_started") setProgress("Thinking with the saved board context…");
              if (event.type === "tool_started") setProgress(`Checking ${String(event.payload.tool ?? "board").replaceAll("_", " ")}…`);
              if (event.type === "queued" || terminal.has(event.type) || event.type === "consent_changed" || event.type === "retention_changed") void refresh();
              if (terminal.has(event.type)) setProgress("");
            }, controller.signal);
          } catch (cause) {
            if (controller.signal.aborted) return;
            if (cause instanceof ClientApiError && [401, 403, 404].includes(cause.status)) throw cause;
            setConnection("Reconnecting");
          }
          if (!controller.signal.aborted) await new Promise<void>(resolve => {
            const done = () => { window.clearTimeout(timer); controller.signal.removeEventListener("abort", done); resolve(); };
            const timer = window.setTimeout(done, 1000);
            controller.signal.addEventListener("abort", done, { once: true });
          });
        }
      } catch (cause) { if (!controller.signal.aborted) { if (cause instanceof ClientApiError && cause.status === 404) unavailable(); else { setConnection("Disconnected"); setError(cause instanceof Error ? cause.message : "Unable to connect to the conversation."); } } }
    })();
    return () => controller.abort();
  }, [sessionId, storageKey, capabilities?.provider_binding, capabilities?.retention_policy.default_days, setSessionId]);

  function chooseSession(id: string) {
    if (id && id === currentSession.current) return;
    setMessages([]); setOlder(null); setError(""); setPrivacyNotice(""); setProgress(""); setConsent(false); setGrantedBinding(null); setSessionId(id); setPrivacyOpen(false); setEvidence(null); retry.current = null;
    if (!id && capabilities) setDraftRetention(String(capabilities.retention_policy.default_days));
    if (!id) { try { sessionStorage.removeItem(storageKey); } catch { /* Optional tab preference only. */ } }
    onHighlight([], revision);
  }

  async function send(question = text) {
    if (active || submitting || observedRevision > revision || !question.trim() || !consent || !capabilities?.ready) return;
    const retentionDays = Number(draftRetention);
    if (!sessionId && (!draftRetention || !Number.isInteger(retentionDays) || retentionDays < 1 || retentionDays > capabilities.retention_policy.max_days)) { setError(`Choose a whole retention period from 1 to ${capabilities.retention_policy.max_days} days.`); return; }
    setSubmitting(true); setError(""); setPrivacyNotice("");
    try {
      let attempt = retry.current;
      if (!attempt || attempt.payload.text !== question || (sessionId && attempt.sessionId !== sessionId)) {
        const context = await prepareContext();
        let id = sessionId;
        if (!id) {
          const created = await assistantApi.createSession(boardId, context.revision, true, capabilities.provider_binding, retentionDays);
          id = created.session_id;
          setSessions(current => [created, ...current]);
          setSessionId(id);
          setGrantedBinding(created.provider_binding ?? null);
        } else if (grantedBinding !== capabilities.provider_binding) {
          const granted = await assistantApi.consent(id, true, capabilities.provider_binding);
          setGrantedBinding(granted.provider_binding ?? null);
        }
        attempt = { sessionId: id, payload: { client_request_id: crypto.randomUUID(), expected_rev: context.revision, text: question, selected: context.selected, viewport_um: context.viewport_um, tier } };
        retry.current = attempt;
      }
      const queued = await assistantApi.send(attempt.sessionId, attempt.payload);
      if (currentSession.current !== attempt.sessionId) {
        if (retry.current === attempt) retry.current = null;
        setText(current => current === question ? "" : current);
        return;
      }
      setMessages(current => mergeAssistantMessages(current, [queued]));
      setText(current => current === question ? "" : current); retry.current = null;
    } catch (cause) {
      if (cause instanceof ClientApiError && cause.status < 500) retry.current = null;
      setError(cause instanceof ClientApiError && cause.status === 409 ? "The saved board or conversation changed. Check the latest revision and try again." : cause instanceof Error ? cause.message : "Unable to send the message.");
    } finally { setSubmitting(false); }
  }

  async function changeConsent(value: boolean) {
    setConsent(value); setError("");
    if (sessionId && !value) {
      try { await assistantApi.consent(sessionId, false); setGrantedBinding(null); }
      catch (cause) { setError(cause instanceof Error ? cause.message : "Unable to update provider consent."); }
    }
  }

  async function showEvidence(messageId: string, callId?: string) {
    if (!sessionId) return;
    const requestedSession = sessionId;
    setEvidenceLoading(true); setError("");
    try {
      const result = await assistantApi.evidence(requestedSession, messageId, callId);
      if (currentSession.current === requestedSession) setEvidence(result.runs);
    }
    catch (cause) { if (currentSession.current === requestedSession) setError(cause instanceof Error ? cause.message : "Unable to load evidence."); }
    finally { setEvidenceLoading(false); }
  }

  async function loadOlder() {
    if (!sessionId || !older) return;
    try { const snapshot = await assistantApi.history(sessionId, older); setMessages(current => mergeAssistantMessages(current, snapshot.messages)); setOlder(snapshot.next_cursor); }
    catch (cause) { setError(cause instanceof Error ? cause.message : "Unable to load earlier messages."); }
  }

  async function highlight(message: AssistantMessage) {
    const response = message.response;
    if (!response || !sessionId) return;
    const highlights = response.highlights.filter(item => entities.has(item.id));
    const findings = new Map(response.highlights.filter(item => item.entity_type === "rule_violation").map(item => [item.id, item.style]));
    try {
      if (findings.size) {
        const { runs } = await assistantApi.evidence(sessionId, message.message_id);
        for (const run of runs) {
          const violations = run.result.data.violations;
          if (!Array.isArray(violations)) continue;
          for (const value of violations) {
            if (!value || typeof value !== "object" || !findings.has(value.id) || !Array.isArray(value.entity_ids)) continue;
            for (const id of value.entity_ids) {
              const entity = entities.get(id);
              if (entity) highlights.push({ id, entity_type: entity.type, style: findings.get(value.id)! });
            }
          }
        }
      }
      if (!highlights.length) { setError("These findings have no placed location on this board."); return; }
      onHighlight([...new Map(highlights.map(item => [item.id, item])).values()], response.rev);
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Unable to resolve the finding locations."); }
  }

  return <section className="pcb-assistant" aria-label="Board assistant">
    <div className="pcb-assistant-heading"><h2>Assistant</h2><button ref={newConversationButton} type="button" className="pcb-tool" onClick={() => chooseSession("")} disabled={submitting}>New conversation</button><button type="button" className="pcb-tool" disabled={saving || submitting} onClick={() => { void onRefresh().catch(cause => setError(cause instanceof Error ? cause.message : "Unable to refresh the board.")); }}>Refresh board</button></div>
    {sessionId ? <button type="button" className="pcb-tool" disabled={submitting} onClick={() => setPrivacyOpen(true)}>Conversation privacy</button> : null}
    {privacyOpen && sessionId ? <ConversationPrivacy key={`conversation-privacy:${sessionId}`} sessionId={sessionId} onClose={() => setPrivacyOpen(false)} onSaved={updated => setSessions(current => current.map(item => item.session_id === updated.session_id ? updated : item))} onDeleted={() => { setSessions(current => current.filter(item => item.session_id !== sessionId)); if (currentSession.current && currentSession.current !== sessionId) return; setEvidence(null); chooseSession(""); try { sessionStorage.removeItem(storageKey); } catch { /* Tab storage is optional. */ } setPrivacyNotice("Conversation deletion requested."); window.requestAnimationFrame(() => newConversationButton.current?.focus()); }} /> : null}
    <p className="pcb-assistant-context">Revision {revision}{selectionCount ? ` · ${selectionCount} selected` : ""}</p>
    {editsOpen ? <EditLibrary key={`edit-library:${boardId}`} boardId={boardId} revisionId={revisionId} revision={revision} dirty={dirty} saving={saving} disabled={active || submitting || observedRevision > revision} preferredId={preferredEdit} onRefresh={onRefresh} onClose={() => { setEditsOpen(false); editsButton.current?.focus(); }} /> : null}
    {documentsInitialized && ownerId ? <DocumentLibrary key={`document-library:${ownerId}:${boardId}`} boardId={boardId} ownerId={ownerId} open={documentsOpen} onClose={() => { setDocumentsOpen(false); documentsButton.current?.focus(); }} /> : null}
    {catalogInitialized ? <CatalogLibrary key={`catalog-library:${boardId}`} boardId={boardId} open={catalogOpen} preferredRecord={preferredCatalog} onClose={() => { setCatalogOpen(false); catalogButton.current?.focus(); }} /> : null}
    {spiceOpen && spiceBoard && ownerId ? <SpiceScenarioEditor key={`spice-scenario-editor:${ownerId}:${boardId}`} boardId={boardId} ownerId={ownerId} revision={revision} initialRevision={spiceInitialRevision} board={spiceBoard} open={spiceOpen} disabled={active || submitting || saving || observedRevision > revision} dirty={dirty} selected={spiceSelected} prepareContext={prepareContext} onClose={() => setSpiceOpen(false)} onSaved={scenario => setPreferredScenario(scenario.scenario_id)} /> : null}
    {rebindInitialized ? <ScenarioRebinding key={`scenario-rebinding:${boardId}`} boardId={boardId} revision={revision} open={rebindOpen} dirty={dirty} disabled={active || submitting || saving || observedRevision > revision} prepareContext={prepareContext} onClose={() => setRebindOpen(false)} onSaved={scenario => { if (scenario.inputs.spice) setPreferredScenario(scenario.scenario_id); }} /> : null}
    {analysisInitialized && ownerId ? <AnalysisDialog key={`analysis-dialog:${ownerId}:${boardId}`} boardId={boardId} ownerId={ownerId} revision={revision} board={spiceBoard} open={analysisOpen} dirty={dirty} disabled={active || submitting || saving || observedRevision > revision} preferredScenarioId={preferredScenario} preferredJobId={preferredJob} prepareContext={prepareContext} onClose={() => { setAnalysisOpen(false); analysisButton.current?.focus(); }} onFocus={(kind, id, rev) => { setAnalysisOpen(false); onFocus(kind, id, rev); }} /> : null}
    {dirty ? <p className="pcb-assistant-notice">Your pending changes will be saved before asking. Earlier board actions are paused while you edit.</p> : null}
    {observedRevision > revision ? <div className="pcb-assistant-notice"><p>The saved board is now revision {observedRevision}. Refresh before asking or using earlier board actions.</p><button type="button" className="pcb-tool" onClick={() => { void onRefresh().catch(cause => setError(cause instanceof Error ? cause.message : "Unable to refresh the saved board.")); }}>Refresh saved board</button></div> : null}
    {sessions.length ? <label className="field"><span>Recent conversations</span><select aria-label="Assistant conversation" value={sessionId} onChange={event => chooseSession(event.target.value)} disabled={submitting}><option value="">New conversation</option>{sessions.map((session, index) => <option key={session.session_id} value={session.session_id}>{session.created_at ? new Date(session.created_at).toLocaleString() : `Conversation ${index + 1}`}</option>)}</select></label> : null}
    <div className="pcb-assistant-messages" aria-label="Conversation messages" aria-busy={active || submitting}>
      {older ? <button className="pcb-tool" type="button" onClick={() => void loadOlder()}>Earlier messages</button> : null}
      {!messages.length && !loading ? <p className="pcb-assistant-empty">Ask about connections or board checks.</p> : null}
      {messages.map(message => {
        const response = message.response;
        const proposalIds=response?[...new Set([...(response.proposal_id?[response.proposal_id]:[]),...response.actions.flatMap(action=>action.type==="show_proposal"?[action.proposal_id]:[])])]:[];
        const stale = dirty || message.request.expected_rev !== Math.max(revision, observedRevision);
        const focusTargets = response ? [...new Map([...response.highlights, ...response.actions.flatMap(action => action.type === "focus_entity" ? [action] : [])].filter(item => entities.has(item.id)).map(item => [item.id, item])).values()] : [];
        return <article key={message.message_id} className="pcb-assistant-turn" data-message-id={message.message_id} data-message-status={message.status}>
          <details className="pcb-assistant-question"><summary><strong>You</strong><span>{message.request.text.length > 80 ? `${message.request.text.slice(0, 80)}…` : message.request.text}</span></summary><p>{message.request.text}</p></details>
          {response ? <div className="pcb-assistant-answer"><div className="pcb-assistant-certainty">{response.certainty.replaceAll("_", " ")} · revision {response.rev}{stale ? " · earlier board state" : ""}</div><ReactMarkdown skipHtml disallowedElements={["img"]} remarkPlugins={[remarkGfm]} components={{ a: ({ href, children }) => <a href={href} target="_blank" rel="noopener noreferrer">{children}</a> }}>{response.answer_markdown}</ReactMarkdown>
            {response.limitations.length ? <div className="pcb-assistant-limitations"><strong>Limitations</strong><ul>{response.limitations.map((limitation, index) => <li key={index}>{limitation}</li>)}</ul></div> : null}
            {response.highlights.length ? <button type="button" className="pcb-tool" disabled={stale} onClick={() => void highlight(message)}>Highlight on board</button> : null}
            {focusTargets.map(target => <button type="button" className="pcb-tool" key={target.id} disabled={stale} onClick={() => onFocus(target.entity_type, target.id, response.rev)}>Focus {entities.get(target.id)?.label ?? target.entity_type}</button>)}
            {proposalIds.map(id=><button type="button" className="pcb-tool" key={id} onClick={() => { setPreferredEdit(id); setEditsOpen(true); }}>Inspect edit proposal</button>)}
            {response.actions.filter(action => action.type === "request_analysis").map((action, index) => action.type === "request_analysis" ? <button type="button" className="pcb-tool" key={index} disabled={stale || active || submitting || !consent} onClick={() => void send(`Run ${action.analysis} for board object ${action.target_id} and explain the actual findings with evidence.`)}>{action.analysis === "run_erc" ? "Run electrical checks" : "Run design rule checks"}</button> : null)}
            <div className="pcb-assistant-evidence"><span>Evidence</span>{response.evidence_ids.map(callId => <button type="button" key={callId} onClick={() => void showEvidence(message.message_id, callId)} disabled={evidenceLoading}>{callId}</button>)}</div>
          </div> : terminal.has(message.status) ? <p className="pcb-assistant-notice">{assistantErrorMessage(message.error_code ?? (message.status === "cancelled" ? "cancelled" : null))}</p> : <p role="status">{progress || (message.status === "pending" ? "Queued for analysis…" : "Inspecting the saved board…")}</p>}
          {message.usage.total_tokens ? <small>{message.usage.total_tokens.toLocaleString()} tokens{message.usage.billing_uncertain ? " · provider usage incomplete" : ""}</small> : null}
          {terminal.has(message.status) && !response ? <button type="button" className="pcb-tool" disabled={active || submitting || saving || !consent || !capabilities?.ready || observedRevision > revision} onClick={() => void send(message.request.text)}>Ask again</button> : null}
          {message.status !== "pending" && message.status !== "running" && !response?.evidence_ids.length ? <button type="button" className="pcb-tool" disabled={evidenceLoading} onClick={() => void showEvidence(message.message_id)}>Inspect tool evidence</button> : null}
        </article>;
      })}
    </div>
    {error ? <p role="alert" className="pcb-assistant-error">{error}</p> : null}
    {privacyNotice ? <p role="status" className="pcb-assistant-connection">{privacyNotice}</p> : null}
    {capabilities && !capabilities.ready ? <p role="status" className="pcb-assistant-notice">{assistantErrorMessage(capabilities.error_code ?? null)}</p> : null}
    <form onSubmit={(event: FormEvent) => { event.preventDefault(); void send(); }} className="pcb-assistant-form">
      <label htmlFor="pcb-assistant-question">Ask about this board</label><textarea id="pcb-assistant-question" value={text} onChange={event => setText(event.target.value)} rows={3} maxLength={16000} placeholder="What is connected to the selected component?" disabled={loading || submitting} />
      <label className="pcb-assistant-consent"><input type="checkbox" checked={consent} disabled={submitting || !capabilities?.ready} onChange={event => void changeConsent(event.target.checked)} /><span>Allow scoped board data and this conversation to be sent to {capabilities?.provider_host ?? capabilities?.provider ?? "the configured model provider"}.</span></label>
      {!sessionId && capabilities ? <label className="field">New conversation retention (days)<input aria-label="New conversation retention (days)" aria-describedby="pcb-conversation-retention-help" type="number" min={1} max={capabilities.retention_policy.max_days} step={1} required value={draftRetention} onChange={event => setDraftRetention(event.target.value)} disabled={submitting} /><small id="pcb-conversation-retention-help">Stored messages and tool traces expire after conversation activity. Service maximum: {capabilities.retention_policy.max_days} days.</small></label> : null}
      <div className="pcb-assistant-controls"><button type="submit" className="pcb-tool" disabled={loading || submitting || active || saving || observedRevision > revision || !consent || !capabilities?.ready || !text.trim()}>{submitting ? "Sending…" : "Ask assistant"}</button><button type="button" className="pcb-tool" disabled={!active || !sessionId} onClick={() => { void assistantApi.cancel(sessionId).catch(cause => setError(cause instanceof Error ? cause.message : "Unable to stop this turn.")); }}>Stop</button><label className="pcb-assistant-tier"><span>Reasoning tier</span><select value={tier} onChange={event => setTier(event.target.value as typeof tier)} disabled={submitting || active}><option value="fast">Fast</option><option value="standard">Standard</option><option value="deep">Deep</option></select></label></div>
      <p className="pcb-assistant-connection" role="status">{sessionId ? connection : "New conversation"}{capabilities?.model ? ` · ${capabilities.model}` : ""}</p>
    </form>
    <section className="pcb-assistant-board-tools" aria-labelledby="pcb-assistant-board-tools">
      <h3 id="pcb-assistant-board-tools">Board tools</h3>
      <div className="pcb-assistant-engineering-tools">
        {ownerId ? <AssistantScenarioEditor key={`${ownerId}:${boardId}`} boardId={boardId} ownerId={ownerId} revision={revision} entities={entities} prepareContext={prepareContext} disabled={active || submitting || saving || observedRevision > revision} /> : null}
        <button type="button" className="pcb-tool" disabled={!spiceBoard || preparingSpice || active || submitting || saving || observedRevision > revision} onClick={() => void openSpice()}>{preparingSpice ? "Preparing models…" : "SPICE scenarios"}</button>
        <button ref={analysisButton} type="button" className="pcb-tool" onClick={() => openAnalysis()}>Analyses</button>
        <button ref={documentsButton} type="button" className="pcb-tool" onClick={() => { setDocumentsInitialized(true); setDocumentsOpen(true); }}>Documents</button>
        <button ref={catalogButton} type="button" className="pcb-tool" onClick={() => { setCatalogInitialized(true); setCatalogOpen(true); }}>Catalog</button>
        <button ref={editsButton} type="button" className="pcb-tool" onClick={() => { setPreferredEdit(null); setEditsOpen(true); }}>Edits</button>
        <button type="button" className="pcb-tool" onClick={() => { setRebindInitialized(true); setRebindOpen(true); }}>Reuse saved scenario</button>
      </div>
    </section>
    {evidence ? <dialog className="pcb-assistant-evidence-dialog" aria-label="Assistant evidence inspector" ref={node => { if (node && !node.open) node.showModal(); }} onClose={() => setEvidence(null)}><button type="button" className="pcb-tool" autoFocus onClick={event => event.currentTarget.closest("dialog")?.close()}>Close evidence</button><h2>Evidence</h2>{!evidence.length ? <p>No tool results were recorded for this turn.</p> : evidence.map(run => <article key={run.call_id}><h3>{run.tool.replaceAll("_", " ")}</h3><p>Revision {run.result.rev} · {run.result.status} · {run.duration_ms} ms</p>{run.result.warnings.map((warning, index) => <p key={index}>{warning}</p>)}{["run_spice", "get_analysis", "get_waveform_window"].includes(run.tool) && typeof run.result.data.job_id === "string" && /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(run.result.data.job_id) ? <button type="button" className="pcb-tool" onClick={() => { setEvidence(null); openAnalysis(String(run.result.data.job_id)); }}>View analysis and waveforms</button> : null}{catalogEvidenceRecords(run,boardId).map(record => <button type="button" className="pcb-tool" key={`${record.partId}:${record.revisionId}`} onClick={() => openCatalogEvidence(record)}>{catalogEvidenceLabel(record)}</button>)}<pre>{JSON.stringify(run.result.data, null, 2)}</pre></article>)}</dialog> : null}
  </section>;
}
