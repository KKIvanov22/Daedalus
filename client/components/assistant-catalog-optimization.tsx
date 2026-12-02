"use client";

import { useEffect, useRef, useState } from "react";
import { catalogApi } from "@/lib/assistant-catalog-api";
import { isCatalogUnitVersion } from "@/lib/assistant-catalog-contracts";
import type {
  CatalogCondition,
  CatalogOptimizationConstraint,
  CatalogOptimizationObjective,
  CatalogOptimizationResult,
  CatalogOptimizationScenario,
  CatalogPage,
  CatalogPart,
  CatalogReviewOptions,
} from "@/lib/assistant-catalog-contracts";
import { CatalogConditionsEditor } from "./assistant-catalog-conditions";
import { formMessage, ReviewSelect, ReviewText } from "./assistant-catalog-form-controls";

type ScenarioScope = NonNullable<import("@/lib/assistant-catalog-contracts").CatalogFieldFilter["condition_scope"]>;
type SelectedPart = { id: string; part: CatalogPart };

const text = (value: string) => value.replaceAll("_", " ");
const initialScenario = (number: number): CatalogOptimizationScenario => ({
  scenario_id: `case-${number}`,
  label: `Scenario ${number}`,
  condition_scope: { status: "complete", conditions: [] },
  constraints: [initialConstraint()],
  objectives: [initialObjective()],
});
const initialConstraint = (): CatalogOptimizationConstraint => ({
  kind: "quantity",
  key: "",
  rating_kind: "guaranteed",
  bound: "minimum",
  relation: "ge",
  value: "",
  unit: "",
});
const initialObjective = (): CatalogOptimizationObjective => ({
  key: "",
  rating_kind: "guaranteed",
  bound: "minimum",
  preference: "lower",
});

function conditionReady(condition: CatalogCondition): boolean {
  return Boolean(condition.key.trim() && condition.value.trim() && (condition.kind !== "quantity" || condition.unit));
}

function scenarioReady(scenario: CatalogOptimizationScenario): boolean {
  return scenario.label.trim().length > 0
    && scenario.condition_scope.status === "complete"
    && scenario.condition_scope.conditions.length > 0
    && scenario.condition_scope.conditions.every(conditionReady)
    && scenario.constraints.length > 0
    && scenario.constraints.every(constraint => constraint.key.trim() && constraint.value.trim() && (constraint.kind !== "quantity" || constraint.unit))
    && scenario.objectives.length > 0
    && scenario.objectives.every(objective => objective.key.trim());
}

function scopeSignature(scope: ScenarioScope): string {
  return JSON.stringify({
    status: scope.status,
    conditions: [...scope.conditions].map(condition => JSON.stringify(condition)).sort(),
  });
}

export function CatalogOptimizationPanel({ boardId, active, onInspect }: {
  boardId: string;
  active: boolean;
  onInspect: (part: string, revision: string, sha?: string, project?: string) => void;
}) {
  const [selected, setSelected] = useState<SelectedPart[]>([]);
  const [baselineId, setBaselineId] = useState("");
  const [mpn, setMpn] = useState("");
  const [cursors, setCursors] = useState<string[]>([]);
  const [page, setPage] = useState<{ scope: string; value: CatalogPage } | null>(null);
  const [listError, setListError] = useState<{ scope: string; message: string } | null>(null);
  const [options, setOptions] = useState<CatalogReviewOptions | null>(null);
  const [optionsError, setOptionsError] = useState("");
  const [refresh, setRefresh] = useState(0);
  const [scenarios, setScenarios] = useState<CatalogOptimizationScenario[]>(() => [initialScenario(1), initialScenario(2)]);
  const [snapshot, setSnapshot] = useState<{ scope: string; value: CatalogOptimizationResult } | null>(null);
  const [error, setError] = useState<{ scope: string; message: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const request = useRef<AbortController | null>(null);
  const scenarioCounter = useRef(2);
  const heading = useRef<HTMLHeadingElement>(null);
  const resultHeading = useRef<HTMLHeadingElement>(null);

  const before = cursors.at(-1);
  const listScope = JSON.stringify([boardId, mpn, before, refresh]);
  const queryScope = JSON.stringify([boardId, selected, baselineId, scenarios]);
  const currentPage = page?.scope === listScope ? page.value : null;
  const data = snapshot?.scope === queryScope ? snapshot.value : null;
  const distinctScopes = new Set(scenarios.map(scenario => scopeSignature(scenario.condition_scope))).size === scenarios.length;
  const ready = selected.length >= 2 && selected.length <= 4 && selected.some(item => item.id === baselineId)
    && scenarios.length >= 2 && scenarios.length <= 4 && distinctScopes && scenarios.every(scenarioReady);

  useEffect(() => {
    if (active) {
      heading.current?.focus();
      heading.current?.scrollIntoView({ block: "start" });
    }
    return () => request.current?.abort();
  }, [active, boardId]);
  useEffect(() => {
    if (data) {
      resultHeading.current?.focus();
      resultHeading.current?.scrollIntoView({ block: "start" });
    }
  }, [data]);
  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();
    void catalogApi.options(boardId, controller.signal).then(value => {
      if (controller.signal.aborted) return;
      if (value.schema !== "component_spec_form/1" || !isCatalogUnitVersion(value.units_version) || !value.rating_bounds || !value.units.length) throw new Error("Unsupported catalog optimization metadata.");
      setOptions(value);
      setOptionsError("");
    }).catch(cause => {
      if (!controller.signal.aborted) setOptionsError(formMessage(cause));
    });
    return () => controller.abort();
  }, [active, boardId, refresh]);
  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();
    void catalogApi.list(boardId, "reviewed", before, controller.signal, { mpn }).then(value => {
      if (!controller.signal.aborted) {
        setPage({ scope: listScope, value });
        setListError(null);
      }
    }).catch(cause => {
      if (!controller.signal.aborted) setListError({ scope: listScope, message: formMessage(cause) });
    });
    return () => controller.abort();
  }, [active, boardId, before, mpn, listScope]);

  function add(part: CatalogPart) {
    if (selected.length >= 4 || selected.some(item => item.part.part_id === part.part_id)) return;
    const entry = { id: crypto.randomUUID(), part };
    setSelected(current => [...current, entry]);
    if (!baselineId) setBaselineId(entry.id);
  }
  function remove(id: string) {
    const next = selected.filter(item => item.id !== id);
    setSelected(next);
    if (baselineId === id) setBaselineId(next[0]?.id ?? "");
  }
  function updateScenario(id: string, next: CatalogOptimizationScenario) {
    setScenarios(current => current.map(item => item.scenario_id === id ? next : item));
  }
  async function optimize() {
    if (!active || !options || !ready) return;
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    setBusy(true);
    setSnapshot(null);
    setError(null);
    try {
      const result = await catalogApi.optimize(boardId, {
        candidates: selected.map(item => ({
          part_id: item.part.part_id,
          revision_id: item.part.head_revision_id,
          expected_head_revision_id: item.part.head_revision_id,
          role: item.id === baselineId ? "baseline" : "alternative",
        })),
        scenarios,
      }, controller.signal);
      if (controller.signal.aborted) return;
      if (result.schema !== "component_alternative_optimization/1" || result.project_id !== options.project_id
        || result.candidates.length !== selected.length || result.scenarios.length !== scenarios.length) {
        throw new Error("Optimization does not match this project or the submitted pins and scenarios.");
      }
      setSnapshot({ scope: queryScope, value: result });
    } catch (cause) {
      if (!controller.signal.aborted) setError({ scope: queryScope, message: formMessage(cause) });
    } finally {
      if (request.current === controller) setBusy(false);
    }
  }

  return <section hidden={!active} aria-labelledby="catalog-optimization-heading" className="pcb-catalog-review-editor">
    <h3 id="catalog-optimization-heading" ref={heading} tabIndex={-1}>Evaluate component alternatives</h3>
    <p>Pin one current baseline and two to four reviewed catalog parts. Evaluate explicit source constraints and numeric objectives in at least two distinct complete condition cases. Results compare human-reviewed source claims only; they do not prove fit, interchangeability, board applicability, or simulated improvement. No weighted winner or currency conversion is inferred.</p>
    <div className="pcb-document-controls">
      <button type="button" className="pcb-tool" onClick={() => setRefresh(value => value + 1)}>Reload optimization choices</button>
      <button type="button" className="pcb-tool" onClick={() => { setSelected([]); setBaselineId(""); setSnapshot(null); setError(null); }}>Clear selected candidates</button>
    </div>
    {optionsError ? <p role="alert" className="pcb-assistant-error">{optionsError}</p> : null}
    <fieldset disabled={busy}>
      <legend>Current reviewed candidates</legend>
      <ReviewText label="Exact MPN filter (optional)" value={mpn} max={128} onChange={value => { setMpn(value); setCursors([]); }} />
      {listError?.scope === listScope ? <p role="alert" className="pcb-assistant-error">{listError.message}</p> : null}
      {!currentPage && !listError ? <p role="status">Loading current reviewed catalog identities…</p> : null}
      {currentPage && !currentPage.parts.length ? <p>No current reviewed identities match this filter and page.</p> : null}
      <ul className="pcb-document-list">{currentPage?.parts.map(part => {
        const alreadySelected = selected.some(item => item.part.part_id === part.part_id);
        return <li key={part.part_id}>
          <span>{part.identity.manufacturer} · {part.identity.mpn} · {part.identity.package} · current version {part.version}</span>
          <button type="button" className="pcb-tool" aria-label={`Add exact candidate ${part.identity.manufacturer} ${part.identity.mpn} ${part.identity.package} version ${part.version}`} disabled={selected.length >= 4 || alreadySelected} onClick={() => add(part)}>{alreadySelected ? "Already selected" : `Add ${part.identity.mpn} (${part.identity.package})`}</button>
        </li>;
      })}</ul>
      <div className="pcb-document-controls">
        <button type="button" className="pcb-tool" disabled={!cursors.length} onClick={() => setCursors(current => current.slice(0, -1))}>Newer reviewed parts</button>
        <button type="button" className="pcb-tool" disabled={!currentPage?.next_cursor} onClick={() => { if (currentPage?.next_cursor) setCursors(current => [...current, currentPage.next_cursor!]); }}>Older reviewed parts</button>
      </div>
      {selected.map((item, index) => <fieldset key={item.id}>
        <legend>Optimization candidate {index + 1}</legend>
        <p>{item.part.identity.manufacturer} · {item.part.identity.mpn} · {item.part.identity.package} · observed current review version {item.part.version}</p>
        <label className="field">Candidate role<select value={item.id === baselineId ? "baseline" : "alternative"} onChange={event => { if (event.target.value === "baseline") setBaselineId(item.id); }}>
          <option value="baseline">Baseline</option><option value="alternative">Alternative</option>
        </select></label>
        <button type="button" className="pcb-tool" onClick={() => remove(item.id)}>Remove {item.part.identity.mpn}</button>
      </fieldset>)}
    </fieldset>

    <fieldset disabled={busy || !options}>
      <legend>Condition cases, source constraints, and objectives</legend>
      <p>Every case requires its own nonempty, fully specified source condition scope. Constraints are pass/fail requirements. Objectives rank only known numeric source values using Pareto dominance.</p>
      {scenarios.map((scenario, index) => <fieldset key={scenario.scenario_id}>
        <legend>Condition case {index + 1}</legend>
        <ReviewText label={`Condition case ${index + 1} label`} value={scenario.label} max={100} onChange={label => updateScenario(scenario.scenario_id, { ...scenario, label })} />
        <CatalogConditionsEditor value={scenario.condition_scope} units={options?.units.map(item => item.unit) ?? []} prefix={`Case ${index + 1}`} statusLabel={`Case ${index + 1} condition scope`} requireComplete onChange={scope => updateScenario(scenario.scenario_id, { ...scenario, condition_scope: { ...scope, status: "complete" } })} />
        <h4>Constraints for this case</h4>
        {scenario.constraints.map((constraint, constraintIndex) => <fieldset key={constraintIndex}>
          <legend>Constraint {constraintIndex + 1}</legend>
          <OptimizationConstraintEditor value={constraint} options={options} onChange={value => updateScenario(scenario.scenario_id, { ...scenario, constraints: scenario.constraints.map((item, i) => i === constraintIndex ? value : item) })} />
          <button type="button" className="pcb-tool" disabled={scenario.constraints.length <= 1} onClick={() => updateScenario(scenario.scenario_id, { ...scenario, constraints: scenario.constraints.filter((_item, i) => i !== constraintIndex) })}>Remove constraint {constraintIndex + 1}</button>
        </fieldset>)}
        <button type="button" className="pcb-tool" disabled={scenario.constraints.length >= 4} onClick={() => updateScenario(scenario.scenario_id, { ...scenario, constraints: [...scenario.constraints, initialConstraint()] })}>Add source constraint</button>
        <h4>Numeric objectives for this case</h4>
        {scenario.objectives.map((objective, objectiveIndex) => <fieldset key={objectiveIndex}>
          <legend>Objective {objectiveIndex + 1}</legend>
          <OptimizationObjectiveEditor value={objective} options={options} onChange={value => updateScenario(scenario.scenario_id, { ...scenario, objectives: scenario.objectives.map((item, i) => i === objectiveIndex ? value : item) })} />
          <button type="button" className="pcb-tool" disabled={scenario.objectives.length <= 1} onClick={() => updateScenario(scenario.scenario_id, { ...scenario, objectives: scenario.objectives.filter((_item, i) => i !== objectiveIndex) })}>Remove objective {objectiveIndex + 1}</button>
        </fieldset>)}
        <button type="button" className="pcb-tool" disabled={scenario.objectives.length >= 4} onClick={() => updateScenario(scenario.scenario_id, { ...scenario, objectives: [...scenario.objectives, initialObjective()] })}>Add numeric objective</button>
        <button type="button" className="pcb-tool" disabled={scenarios.length <= 2 || busy} onClick={() => setScenarios(current => current.filter(item => item.scenario_id !== scenario.scenario_id))}>Remove condition case {index + 1}</button>
      </fieldset>)}
      <button type="button" className="pcb-tool" disabled={scenarios.length >= 4 || busy} onClick={() => { scenarioCounter.current += 1; setScenarios(current => [...current, initialScenario(scenarioCounter.current)]); }}>Add condition case</button>
      {!distinctScopes ? <p role="alert">Each condition case needs a distinct exact source scope. Equivalent values expressed in different units are also duplicates.</p> : null}
      <div className="pcb-document-controls">
        <button type="button" className="pcb-tool" disabled={!ready || busy || !options} onClick={() => void optimize()}>{busy ? "Evaluating pinned source claims…" : "Evaluate alternatives"}</button>
        <span>{selected.length} of 4 candidates · {scenarios.length} of 4 cases</span>
      </div>
      {!ready && !busy ? <p role="status">Choose two to four exact current candidates, set one baseline, and complete at least two distinct condition cases with source constraints and numeric objectives.</p> : null}
    </fieldset>
    {busy ? <p role="status">Reading the exact current catalog pins and evaluating each source condition case…</p> : null}
    {error?.scope === queryScope ? <p role="alert" className="pcb-assistant-error">{error.message}</p> : null}
    {active && data ? <OptimizationResultView data={data} onInspect={onInspect} heading={resultHeading} /> : null}
  </section>;
}

function OptimizationConstraintEditor({ value, options, onChange }: { value: CatalogOptimizationConstraint; options: CatalogReviewOptions | null; onChange: (value: CatalogOptimizationConstraint) => void }) {
  const ratings = Object.keys(options?.rating_bounds ?? {});
  return <>
    <ReviewSelect label="Constraint value type" value={value.kind} choices={["quantity", "text"]} onChange={kind => onChange(kind === "text"
      ? { kind: "text", key: value.key, rating_kind: "informational", relation: "eq", value: "" }
      : { ...initialConstraint(), key: value.key })} />
    <ReviewText label="Constraint source key" value={value.key} max={64} onChange={key => onChange({ ...value, key })} />
    {value.kind === "quantity" ? <>
      <ReviewSelect label="Constraint rating" value={value.rating_kind} choices={ratings} onChange={rating => { const ratingKind = rating as typeof value.rating_kind; onChange({ ...value, rating_kind: ratingKind, bound: options?.rating_bounds[ratingKind]?.[0] as typeof value.bound ?? "minimum" }); }} />
      <ReviewSelect label="Constraint bound" value={value.bound} choices={options?.rating_bounds[value.rating_kind] ?? []} onChange={bound => onChange({ ...value, bound: bound as typeof value.bound })} />
      <ReviewSelect label="Constraint relation" value={value.relation} choices={["eq", "le", "lt", "ge", "gt"]} onChange={relation => onChange({ ...value, relation: relation as typeof value.relation })} />
      <ReviewText label="Constraint target value" value={value.value} max={38} literal onChange={next => onChange({ ...value, value: next })} />
      <ReviewSelect label="Constraint target unit" value={value.unit} choices={options?.units.map(item => item.unit) ?? []} onChange={unit => onChange({ ...value, unit })} />
    </> : <>
      <ReviewSelect label="Text constraint relation" value={value.relation} choices={["eq", "ne"]} onChange={relation => onChange({ ...value, relation: relation as typeof value.relation })} />
      <ReviewText label="Exact source text" value={value.value} max={2000} onChange={next => onChange({ ...value, value: next })} />
    </>}
  </>;
}

function OptimizationObjectiveEditor({ value, options, onChange }: { value: CatalogOptimizationObjective; options: CatalogReviewOptions | null; onChange: (value: CatalogOptimizationObjective) => void }) {
  const ratings = Object.keys(options?.rating_bounds ?? {});
  return <>
    <ReviewText label="Objective source key" value={value.key} max={64} onChange={key => onChange({ ...value, key })} />
    <ReviewSelect label="Objective rating" value={value.rating_kind} choices={ratings} onChange={rating => { const ratingKind = rating as typeof value.rating_kind; onChange({ ...value, rating_kind: ratingKind, bound: options?.rating_bounds[ratingKind]?.[0] as typeof value.bound ?? "minimum" }); }} />
    <ReviewSelect label="Objective bound" value={value.bound} choices={options?.rating_bounds[value.rating_kind] ?? []} onChange={bound => onChange({ ...value, bound: bound as typeof value.bound })} />
    <ReviewSelect label="Objective preference" value={value.preference} choices={["lower", "higher"]} onChange={preference => onChange({ ...value, preference: preference as typeof value.preference })} />
    <ReviewSelect label="Objective display unit (optional)" value={value.target_unit ?? ""} choices={options?.units.map(item => item.unit) ?? []} onChange={unit => onChange({ ...value, target_unit: unit || undefined })} />
  </>;
}

function OptimizationResultView({ data, onInspect, heading }: { data: CatalogOptimizationResult; onInspect: (part: string, revision: string, sha?: string, project?: string) => void; heading: React.RefObject<HTMLHeadingElement | null> }) {
  const baselineIndex = data.candidates.findIndex(candidate => candidate.baseline);
  const candidateName = (index: number) => {
    const row = data.scenarios[0]?.evaluations.find(item => item.candidate_index === index);
    return row ? `${row.current_head.identity.manufacturer} ${row.current_head.identity.mpn} (${row.current_head.identity.package})` : `Candidate ${index + 1}`;
  };
  return <section aria-labelledby="catalog-optimization-result-heading" className="pcb-catalog-note">
    <h4 id="catalog-optimization-result-heading" ref={heading} tabIndex={-1}>Alternative analysis: {text(data.status)}</h4>
    <p>Read began {new Date(data.read_started_at).toLocaleString()}. The baseline is {candidateName(baselineIndex)}. Each case is evaluated independently; the robust source frontier contains candidates present in every established case frontier.</p>
    {data.robust_source_frontier === null
      ? <p>No robust frontier was established because one or more requested source claims are unknown or incomplete.</p>
      : data.robust_source_frontier.length
        ? <p>Robust source frontier: {data.robust_source_frontier.map(index => candidateName(index)).join("; ")}. This is a source-claim frontier, not a certified replacement list.</p>
        : <p>No candidate met the source constraints and remained nondominated in every case.</p>}
    {data.limitations.map((limitation, index) => <p key={index}>{limitation}</p>)}
    {data.scenarios.map((scenario, scenarioIndex) => <section key={scenario.scenario_id} aria-labelledby={`optimization-case-result-${scenarioIndex}`}>
      <h5 id={`optimization-case-result-${scenarioIndex}`}>{scenario.label}: {text(scenario.frontier_status)}</h5>
      <p>Exact complete source condition scope. {scenario.source_frontier === null ? "Frontier withheld because evidence is incomplete." : scenario.source_frontier.length ? `Case frontier: ${scenario.source_frontier.map(candidateName).join("; ")}.` : "No candidate qualified for this case frontier."}</p>
      <details><summary>Inspect requested conditions and constraints</summary><pre>{JSON.stringify({ conditions: scenario.condition_scope.conditions, constraints: scenario.constraints, objectives: scenario.objectives }, null, 2)}</pre></details>
      <ul className="pcb-document-list">{scenario.evaluations.map(evaluation => {
        const label = candidateName(evaluation.candidate_index);
        return <li key={evaluation.candidate_index}>
          <strong>{label} · source status {text(evaluation.status)} · constraints {text(evaluation.constraint_status)}</strong>
          <span>{evaluation.record ? `Pinned review version ${evaluation.record.version} · ${evaluation.is_current ? "current head at read" : "head changed after the pin was observed"}` : `No current claims were returned; current review state is ${evaluation.current_head.state}, version ${evaluation.current_head.version}.`}</span>
          {evaluation.record ? <button type="button" className="pcb-tool" onClick={() => onInspect(evaluation.record!.part_id, evaluation.record!.revision_id, evaluation.record!.sha256, data.project_id)}>Inspect exact source review</button> : null}
          <ul>{evaluation.constraint_checks.map(check => <li key={check.constraint_index}><strong>{scenario.constraints[check.constraint_index]?.key}: {text(check.status)}</strong> · {text(check.reason)}{check.observation ? <span> · source value {check.observation.value}{check.observation.unit ? ` ${check.observation.unit}` : ""}</span> : null}</li>)}</ul>
          <ul>{evaluation.objective_cells.map((cell, index) => <li key={index}><strong>{scenario.objectives[index]?.key}: {text(cell.status)}</strong>{cell.observation ? <span> · source value {cell.observation.value}{cell.observation.unit ? ` ${cell.observation.unit}` : ""}{cell.converted_value !== null && scenario.objectives[index]?.target_unit ? ` · displayed ${cell.converted_value} ${scenario.objectives[index].target_unit}` : ""}</span> : null}{cell.declared_missing ? <span> · declared missing: {cell.declared_missing.reason} ({cell.declared_missing.note})</span> : null}</li>)}</ul>
          {evaluation.objective_cells.some(cell => cell.source_scope) ? <details><summary>Inspect reviewed source conditions</summary><pre>{JSON.stringify(evaluation.objective_cells.map(cell => cell.source_scope), null, 2)}</pre></details> : null}
        </li>;
      })}</ul>
      <h6>Baseline comparisons</h6>
      <ul>{scenario.pairs.filter(pair => pair.left_index === baselineIndex || pair.right_index === baselineIndex).map(pair => <li key={`${pair.left_index}:${pair.right_index}`}>
        <strong>{candidateName(pair.left_index)} versus {candidateName(pair.right_index)}: {text(pair.preference_result)}</strong>
        <span>Each signed delta below is left candidate minus right candidate in canonical units.</span>
        <ul>{pair.fields.map(field => <li key={field.field_index}>{scenario.objectives[field.field_index]?.key}: {text(field.relation)} ({text(field.reason)}) · preference {text(field.preference_result)}{field.left_minus_right ? ` · delta ${field.left_minus_right.value} ${field.left_minus_right.unit}` : ""}</li>)}</ul>
      </li>)}</ul>
    </section>)}
  </section>;
}
