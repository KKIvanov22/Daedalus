export function AssistantSolverDiagnostic({ value }: { value: unknown }) {
  if (!value || typeof value !== "object" || Array.isArray(value)) return <pre>{JSON.stringify(value, null, 2)}</pre>;
  const diagnostic = value as Record<string, unknown>;
  if (diagnostic.schema_version !== "solver-diagnostic/1" || typeof diagnostic.log_tail !== "string") return <pre>{JSON.stringify(value, null, 2)}</pre>;
  return <section aria-label="Retained solver failure diagnostic">
    <p>This output belongs to a failed solver attempt. It is diagnostic evidence, with no successful waveform result.</p>
    <p>{diagnostic.log_truncated ? "Only the bounded tail of the solver output was retained; earlier output is omitted." : "The captured solver output fits within the diagnostic limit."}</p>
    <pre tabIndex={0} aria-label="Solver failure output">{diagnostic.log_tail || "No solver output was captured."}</pre>
    <details><summary>Solver diagnostic identity and bindings</summary><pre>{JSON.stringify({ ...diagnostic, log_tail: undefined }, null, 2)}</pre></details>
  </section>;
}
