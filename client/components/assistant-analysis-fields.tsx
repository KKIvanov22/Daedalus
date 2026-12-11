"use client";

import { useDeferredValue, useId, useState } from "react";
export { engineeringNumber } from "@/lib/assistant-waveform-view";

export type EntityChoice = { id: string; label: string };

/** Bound both the options and selected chips, including on large boards. */
export function AnalysisEntityPicker({ label, action, choices, value, onChange, max = 32, disabled = false }: { label: string; action: string; choices: readonly EntityChoice[]; value: string[]; onChange: (ids: string[]) => void; max?: number; disabled?: boolean }) {
  const [query, setQuery] = useState("");
  const [choice, setChoice] = useState("");
  const deferred = useDeferredValue(query.trim().toLowerCase());
  const id = useId();
  const selected = new Set(value);
  const matches = choices.filter(row => row.label.toLowerCase().includes(deferred) || row.id === deferred);
  const options = matches.filter(row => !selected.has(row.id));
  const visible = matches.filter(row => selected.has(row.id));
  const byId = new Map(choices.map(row => [row.id, row]));
  const missing = value.filter(key => !byId.has(key));
  return <fieldset className="pcb-analysis-picker" disabled={disabled}><legend>{label}</legend>
    <label className="field" htmlFor={`${id}-search`}>Search {label.toLowerCase()}<input id={`${id}-search`} type="search" value={query} onChange={event => { setQuery(event.target.value); setChoice(""); }} /></label>
    <div className="pcb-analysis-picker-add"><label className="field" htmlFor={`${id}-choice`}>{label}<select id={`${id}-choice`} value={choice} onChange={event => setChoice(event.target.value)}><option value="">Choose an object</option>{options.slice(0, 50).map(row => <option key={row.id} value={row.id}>{row.label}</option>)}</select></label><button type="button" className="pcb-tool" disabled={!choice || selected.has(choice) || value.length >= max || !byId.has(choice)} onClick={() => { onChange([...value, choice]); setChoice(""); }}>Add {action}</button></div>
    <p className="pcb-analysis-hint">{value.length} selected · up to {max}. {options.length > 50 ? `Showing 50 of ${options.length} available matches; refine the search.` : `${options.length} available matches.`}</p>
    <ul className="pcb-analysis-tags">{visible.slice(0, 50).map(row => <li key={row.id}>{row.label}<button type="button" className="pcb-tool" aria-label={`Remove ${row.label} from ${label.toLowerCase()}`} onClick={() => onChange(value.filter(key => key !== row.id))}>Remove</button></li>)}{missing.slice(0, 50).map(key => <li key={key}>Missing object {key}<button type="button" className="pcb-tool" onClick={() => onChange(value.filter(id => id !== key))}>Remove missing object</button></li>)}</ul>
    {visible.length > 50 ? <p>Showing 50 of {visible.length} selected matches. Search by name to find and remove other selections.</p> : null}
  </fieldset>;
}

export function AnalysisQuantity({ name, label, value, min, max = 1e12, required = true, integer = false }: { name: string; label: string; value?: number | string; min?: number; max?: number; required?: boolean; integer?: boolean }) {
  return <label className="field">{label}<input name={name} type="number" step={integer ? 1 : "any"} min={min} max={max} defaultValue={value} required={required} /></label>;
}

export function formNumber(data: FormData, name: string): number {
  const text = String(data.get(name) ?? "").trim();
  const value = Number(text);
  if (!text || !Number.isFinite(value)) throw new Error("Enter finite values for all required quantities, using the displayed SI units.");
  return value;
}
