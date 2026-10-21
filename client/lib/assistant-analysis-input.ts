import type { AnalysisRun, SpiceAnalysis } from "./assistant-analysis-contracts.ts";

export function analysisRunFromForm(kind: SpiceAnalysis["kind"], data: FormData): AnalysisRun {
  const number = (key: string, minimum: "signed" | "nonnegative" | "positive" = "signed") => {
    const text = String(data.get(key) ?? "").trim();
    const value = Number(text);
    if (!text || !Number.isFinite(value) || Math.abs(value) > 1e12 || minimum === "nonnegative" && value < 0 || minimum === "positive" && value <= 0) throw new Error("Enter finite quantities in the displayed SI units, with positive steps, durations and frequencies.");
    return value;
  };
  if (kind === "op") return { analysis: { kind } };
  if (kind === "dc") {
    const source = String(data.get("source_component_id") ?? "");
    const start = number("start"), stop = number("stop"), step = number("step", "positive");
    if (!source || stop <= start || (stop-start)/step > 250000) throw new Error("Choose an independent source, increasing sweep bounds and at most 250000 nominal steps.");
    return { analysis: { kind, source_component_id: source, start, stop, step } };
  }
  if (kind === "ac") {
    const start_hz = number("start_hz", "positive"), stop_hz = number("stop_hz", "positive"), points_per_decade = number("points_per_decade", "positive");
    if (stop_hz <= start_hz || !Number.isInteger(points_per_decade) || points_per_decade > 1000 || Math.log10(stop_hz/start_hz)*points_per_decade > 250000) throw new Error("Choose increasing positive frequencies, 1–1000 points per decade and at most 250000 nominal points.");
    return { analysis: { kind, start_hz, stop_hz, points_per_decade } };
  }
  const step_s = number("step_s", "positive"), start_s = number("start_s", "nonnegative"), stop_s = number("stop_s", "positive");
  if (start_s >= stop_s || step_s > stop_s || stop_s/step_s > 250000) throw new Error("Transient analysis requires 0 ≤ start < stop and at most 250000 nominal steps.");
  return { analysis: { kind, step_s, start_s, stop_s } };
}
