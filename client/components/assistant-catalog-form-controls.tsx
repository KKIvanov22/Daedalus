"use client";
import { useEffect, useRef } from "react";

export const formMessage = (cause: unknown) => cause instanceof Error ? cause.message : "Unable to complete the review action.";
export function useFormLifetime(active: boolean) {
  const lifetime = useRef<AbortController | null>(null);
  useEffect(() => { if (!active) return; const controller = new AbortController(); lifetime.current = controller; return () => { controller.abort(); lifetime.current = null; }; }, [active]);
  return lifetime;
}
export function ReviewText({ label, value, onChange, multiline = false, max = 160, literal = false, readOnly = false }: { label: string; value: string; onChange: (value: string) => void; multiline?: boolean; max?: number; literal?: boolean; readOnly?: boolean }) {
  const props = { value, readOnly, maxLength: max*2, onChange: (event: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => onChange(event.target.value), onBlur: (event: React.FocusEvent<HTMLInputElement | HTMLTextAreaElement>) => { if (!literal && !readOnly) onChange(event.target.value.trim().normalize("NFC")); } };
  return <label className="field">{label}{multiline ? <textarea {...props} rows={3} /> : <input {...props} type="text" />}</label>;
}
export function ReviewSelect({ label, value, onChange, choices }: { label: string; value: string; onChange: (value: string) => void; choices: readonly string[] }) {
  return <label className="field">{label}<select value={value} onChange={event => onChange(event.target.value)}><option value="">Choose…</option>{choices.map(item => <option value={item} key={item}>{item.replaceAll("_", " ")}</option>)}</select></label>;
}
const fieldLabels: Record<string,string> = { manufacturer:"Manufacturer",mpn:"Exact MPN",package:"Exact package",document_revision:"Document revision",review_note:"Reviewer note",key:"Claim key",label:"Claim label",value:"Source value",unit:"Source unit",rating_kind:"Rating kind",bound:"Value bound",conditions_status:"Condition scope" };
export function issueLabel(path: (string | number)[]) {
  const labels: Record<string,string> = { attributes:"Claim",conditions:"Condition",sources:"Review source",missing:"Missing field",identity:"Exact identity",source_reviewed:"Human source review",identity_evidence:"Identity evidence",revision_evidence:"Revision evidence",citations:"Claim evidence" };
  return path.filter(value => value !== "quantity" && value !== "text").map(value => typeof value === "number" ? value+1 : labels[value] ?? fieldLabels[value] ?? value.replaceAll("_"," ")).join(" · ") || "Review";
}
export function focusReviewIssue(container: HTMLElement, path: (string | number)[]) {
  let scope: HTMLElement = container;
  const group = (name: string) => { scope = [...scope.querySelectorAll<HTMLFieldSetElement>("fieldset")].find(item => item.querySelector(":scope>legend")?.textContent === name) ?? scope; };
  for (const [key,label] of [["attributes","Claim"],["sources","Review source"],["missing","Missing field"],["conditions","Condition"]]) {
    const index = path.indexOf(key); if (index >= 0 && typeof path[index+1] === "number") group(`${label} ${Number(path[index+1])+1}`);
  }
  const last = path.at(-1);
  let label = typeof last === "string" ? fieldLabels[last] : undefined;
  if (path.includes("conditions") && last && ["key","value","unit","relation"].includes(String(last))) label = `Condition ${String(last)}`;
  if (path.includes("missing") && last && ["key","reason","note"].includes(String(last))) label = `Missing field ${String(last)}`;
  const control = last === "source_reviewed" ? container.querySelector<HTMLElement>("[data-review-ack]") : [...scope.querySelectorAll("label")].find(item => item.firstChild?.textContent === label)?.querySelector<HTMLElement>("input,select,textarea");
  const target = control ?? scope; if (!control) target.tabIndex = -1;
  target.focus(); target.scrollIntoView({ block:"center" });
}
