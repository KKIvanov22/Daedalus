export type SpiceWave = { kind: "dc"; value: number } | { kind: "pulse"; initial: number; pulsed: number; delay_s: number; rise_s: number; fall_s: number; width_s: number; period_s: number } | { kind: "sine"; offset: number; amplitude: number; frequency_hz: number; delay_s: number; damping_per_s: number; phase_deg: number };
export type SpiceBinding = { component_id: string; positive_pin_id: string; negative_pin_id: string; source_note: string };
export type SpiceElement = SpiceBinding & (
  { model: "resistor"; resistance_ohm: number } |
  { model: "capacitor"; capacitance_f: number } |
  { model: "inductor"; inductance_h: number } |
  { model: "voltage_source"; waveform_v: SpiceWave; ac_magnitude_v: number; ac_phase_deg: number } |
  { model: "current_source"; waveform_a: SpiceWave; ac_magnitude_a: number; ac_phase_deg: number }
);
export type SpiceCircuit = { schema_version?: "spice/1"; reference_net_id: string; elements: SpiceElement[]; excluded_devices: { component_id: string; reason: string }[]; observe_net_ids: string[]; observe_voltage_source_ids: string[]; scope_component_ids: string[] | null; boundary_assumptions: string | null };
export type OperatingScenarioInput = { name: string; description?: string; components?: object[]; traces?: object[]; spice?: SpiceCircuit };
export type ScenarioSummary = { scenario_id: string; name: string; component_count: number; trace_count: number; has_spice: boolean; spice_model_count: number; spice_exclusion_count: number; spice_scope: "whole_board" | "subcircuit" | null };
type ScenarioIdentity = { scenario_id: string; inputs: OperatingScenarioInput; input_sha256: string; input_provenance: string };
export type SavedScenario = ScenarioIdentity & { revision: number; board_current_revision: number };
export type CreatedScenario = ScenarioIdentity & { expected_rev: number };
export type SpiceAnalysis = { kind: "op" } | { kind: "dc"; source_component_id: string; start: number; stop: number; step: number } | { kind: "ac"; start_hz: number; stop_hz: number; points_per_decade: number } | { kind: "tran"; step_s: number; stop_s: number; start_s: number };
export type AnalysisRun = { analysis: SpiceAnalysis };
export type WaveformStats = { min: { x: number; value: number }; max: { x: number; value: number }; sample_mean?: number; sample_rms?: number; first: number; last: number; aggregation: string };
export type SignalReference = { id: string; label: string };
export type AnalysisSignal = { signal_id: string; entity_type: "net" | "component"; id: string; label?: string; unit: string; direction?: string; representation: "real" | "magnitude"; summary: WaveformStats };
export type AnalysisSummary = { analysis: SpiceAnalysis["kind"]; solver: string; axis: { name: string; unit: string; start: number; stop: number; samples: number; scale: "linear" | "log" }; signals: AnalysisSignal[]; warnings: string[]; limitations: string[]; circuit_reference?: SignalReference; provenance: Record<string, unknown> };
export type AnalysisJob = { job_id: string; board_id: string; rev: number; scenario_id: string; status: "pending" | "running" | "completed" | "failed" | "cancelled"; cancel_requested: boolean; attempts: number; max_attempts: number; cache_hit: boolean; summary: Partial<AnalysisSummary>; error_code: string | null; input_sha256: string; artifact_available: boolean; event_sequence: number; created_at: string; compute_milliseconds: number; usage_uncertain_seconds: number; run: AnalysisRun; signal_count?: number };
export type WaveformRepresentation = "real" | "imaginary" | "magnitude" | "phase_degrees";
export type WaveformQuery = { signal_id: string; start: number; stop: number; max_points: number; representation: WaveformRepresentation };
export type WaveformWindow = { job_id: string; signal_id: string; entity_type: "net" | "component"; id: string; label?: string; direction?: string; circuit_reference?: SignalReference; unit: string; representation: WaveformRepresentation; axis_unit: string; axis_scale: "linear" | "log"; points: [number, number][]; samples_in_window: number; downsampled: boolean; summary: WaveformStats | null; requested_window: [number, number]; connect_points?: boolean; undefined_phase_samples?: number; undefined_phase_x?: number[]; undefined_phase_complete?: boolean };
export type AnalysisEvent = { sequence: number; type: string; payload: Record<string, unknown>; created_at: string };
