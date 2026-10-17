"use client";

import { useEffect, useState } from "react";
import type { CanonicalBoard, PackageLibrary, PackageFootprint, PcbOperation } from "../lib/contracts";
import { packageBounds, padOutline } from "./package-geometry";
import { packageReplacementOperations, suggestPackageMapping, targetPadLabel, type UpgradePackage } from "./package-upgrade";
import { hasCommitBlockingIssues } from "./editor-autosave-policy";

type Preview = { board: CanonicalBoard; issues: Array<{ human_message: string; category?: string; severity: string; message_code: string }> };
type Props = {
  board: CanonicalBoard; componentId: string; signature: string;
  loadPackages: () => Promise<PackageLibrary>;
  onPreview: (operations: PcbOperation[]) => Promise<Preview>;
  onApply: (operations: PcbOperation[], board: CanonicalBoard, signature: string) => void;
  onClose: () => void;
};

function PackageOverlay({ before, after }: { before?: PackageFootprint; after: PackageFootprint }) {
  const a = packageBounds(before), b = packageBounds(after);
  const minX = Math.min(a.minX, b.minX) / 1e6 - 2, minY = Math.min(a.minY, b.minY) / 1e6 - 2;
  const width = Math.max(a.maxX, b.maxX) / 1e6 - minX + 2, height = Math.max(a.maxY, b.maxY) / 1e6 - minY + 2;
  return <svg role="img" aria-label="Old and new footprint overlay at the same anchor" viewBox={`${minX} ${minY} ${width} ${height}`} style={{ width: "100%", maxHeight: 240, background: "#0e1916" }}>
    {[before, after].map((footprint, index) => footprint && <g key={index} stroke={index ? "#5de0c2" : "#ffb56b"} fill="none" strokeWidth={.1} opacity={.8}>
      <rect x={(index ? b : a).minX / 1e6} y={(index ? b : a).minY / 1e6} width={((index ? b : a).maxX - (index ? b : a).minX) / 1e6} height={((index ? b : a).maxY - (index ? b : a).minY) / 1e6} strokeDasharray=".5 .4" />
      {footprint.pads?.map(pad => <polygon key={pad.id} points={padOutline(pad).map(point => `${point.x / 1e6},${point.y / 1e6}`).join(" ")} />)}
    </g>)}
    <path d="M -1 0 H 1 M 0 -1 V 1" stroke="#fff" strokeWidth={.1} />
  </svg>;
}

export function PackageUpgradeReview({ board, componentId, signature, loadPackages, onPreview, onApply, onClose }: Props) {
  const [target, setTarget] = useState<UpgradePackage | null>(null);
  const [mapping, setMapping] = useState<Record<string, string>>({});
  const [error, setError] = useState("");
  const [loaded, setLoaded] = useState(false);
  const [busy, setBusy] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [preview, setPreview] = useState<{ result: Preview; operations: PcbOperation[]; signature: string } | null>(null);
  const component = board.components.find(item => item.id === componentId)!;
  const definition = board.component_definitions.find(item => item.id === component.definition_id);
  const footprint = board.footprint_definitions.find(item => item.id === component.footprint_id);
  const terminals = board.terminals.filter(item => item.component_id === componentId);
  useEffect(() => {
    let active = true;
    void loadPackages().then(library => {
      if (!active) return;
      const entry = library.packages.find(item => item.component_definition.generic_type === definition?.generic_type) ?? null;
      setTarget(entry); setMapping(entry ? suggestPackageMapping(board, componentId, entry) : {}); setLoaded(true);
    }, reason => { if (active) { setError(reason instanceof Error ? reason.message : "Unable to load packages."); setLoaded(true); } });
    return () => { active = false; };
    // The parent keys this review by component, revision and draft operation IDs.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loadPackages, attempt]);
  const alreadyCurrent = target?.component_definition.id === component.definition_id && target.footprint_definition.id === component.footprint_id;
  const complete = target && terminals.length === target.footprint_definition.pads?.filter(pad => pad.plated !== false).length && terminals.every(item => mapping[item.id]) && new Set(Object.values(mapping)).size === terminals.length;
  const moved = preview?.result.board.terminals.filter(item => item.component_id === componentId && terminals.some(old => old.id === item.id && (old.position.x !== item.position.x || old.position.y !== item.position.y))).length ?? 0;
  return <section aria-label="Package upgrade review" className="pcb-package-review">
    <h3>Review package upgrade</h3>
    <p>Existing routes stay at their current coordinates. Review the mapping and connection findings before applying.</p>
    {!loaded && <p role="status">Loading verified packages...</p>}
    {loaded && !target && !error && <p>No verified replacement is available for this component type.</p>}
    {alreadyCurrent && <p>This component already uses the current verified package.</p>}
    {target && !alreadyCurrent && <>
      <p>{target.footprint_definition.display_name ?? target.footprint_definition.name}</p>
      <p>Package version: {footprint?.version ?? 1} → {target.footprint_definition.version ?? 1}</p>
      {target.footprint_definition.models?.map(model => <p key={model.id}>Replacement model: {model.attribution}</p>)}
      <p>Definition: {definition?.name || definition?.generic_type} → {target.component_definition.name || target.component_definition.generic_type}</p>
      {(definition?.manufacturer !== target.component_definition.manufacturer || definition?.mpn !== target.component_definition.mpn) && <p>
        Manufacturer / part number: {definition?.manufacturer || "Unspecified"} {definition?.mpn} → {target.component_definition.manufacturer || "Unspecified"} {target.component_definition.mpn}
      </p>}
      <PackageOverlay before={footprint} after={target.footprint_definition} />
      <p>Orange: existing footprint. Teal: replacement. The anchor stays fixed.</p>
      <div style={{ maxHeight: 320, overflowY: "auto" }}>
        {terminals.map((terminal, index) => {
          const pin = definition?.pins?.find(item => item.id === terminal.pin_id);
          const pad = footprint?.pads?.find(item => item.id === terminal.pad_id);
          const net = board.nets.find(item => item.id === terminal.net_id);
          return <label className="field" key={terminal.id}>
            <span>Old pad {pad?.number} · {pin?.name || pin?.number} · {net?.name ?? "Unassigned"}</span>
            <select aria-label={`Target pad for terminal ${index + 1}`} value={mapping[terminal.id] ?? ""} disabled={busy} onChange={event => { setMapping(current => ({ ...current, [terminal.id]: event.target.value })); setPreview(null); }}>
              <option value="">Choose a target pad</option>
              {target.footprint_definition.pads?.filter(item => item.plated !== false).map(item => <option key={item.id} value={item.id}>{targetPadLabel(target, item.id)}</option>)}
            </select>
          </label>;
        })}
      </div>
      {!complete && <p>Every existing terminal needs a distinct target pad. Resolve blank or duplicate choices.</p>}
      <button className="pcb-tool" type="button" disabled={!complete || busy} onClick={async () => {
        setBusy(true); setError(""); setPreview(null);
        try { const operations = packageReplacementOperations(board, componentId, target, mapping); const result = await onPreview(operations); setPreview({ result, operations, signature }); }
        catch (reason) { setError(reason instanceof Error ? reason.message : "Unable to preview package replacement."); }
        finally { setBusy(false); }
      }}>{busy ? "Checking package..." : "Preview package upgrade"}</button>
      {preview && <>
        <p role="status">{moved} pad position(s) change. {preview.result.issues.length} validation finding(s).</p>
        <details open={preview.result.issues.length > 0}><summary>Connection and clearance findings</summary>
          <ul>{preview.result.issues.slice(0, 100).map((issue, index) => <li key={index}>{issue.severity}: {issue.human_message}</li>)}</ul>
          {preview.result.issues.length > 100 && <p>Showing the first 100 findings. The editor findings panel contains the full searchable list after applying.</p>}
        </details>
        <button className="pcb-tool" type="button" disabled={busy || hasCommitBlockingIssues(preview.result.issues)} onClick={() => onApply(preview.operations, preview.result.board, preview.signature)}>Apply reviewed package upgrade</button>
      </>}
    </>}
    {error && <p role="alert">{error}</p>}
    {error && !target && <button className="pcb-tool" type="button" onClick={() => { setError(""); setLoaded(false); setAttempt(value => value + 1); }}>Retry package loading</button>}
    <button className="pcb-tool" type="button" onClick={onClose}>Cancel package upgrade</button>
  </section>;
}
