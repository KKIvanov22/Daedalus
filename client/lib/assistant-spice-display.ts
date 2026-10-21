import type { SpiceElement } from "./assistant-analysis-contracts.ts";
import { engineeringNumber } from "./assistant-waveform-view.ts";

export function modelQuantities(row: SpiceElement): [string, string][] {
  const quantity = (label: string, value: number, unit: string): [string, string] => [label, `${engineeringNumber(value)} ${unit}`];
  if (row.model === "resistor") return [quantity("Resistance", row.resistance_ohm, "ohm")];
  if (row.model === "capacitor") return [quantity("Capacitance", row.capacitance_f, "F")];
  if (row.model === "inductor") return [quantity("Inductance", row.inductance_h, "H")];
  const unit = row.model === "voltage_source" ? "V" : "A";
  const wave = row.model === "voltage_source" ? row.waveform_v : row.waveform_a;
  const rows: [string, string][] = [["Waveform", wave.kind]];
  if (wave.kind === "dc") rows.push(quantity("DC", wave.value, unit));
  else if (wave.kind === "pulse") rows.push(quantity("Initial", wave.initial, unit), quantity("Pulsed", wave.pulsed, unit), quantity("Delay", wave.delay_s, "s"), quantity("Rise", wave.rise_s, "s"), quantity("Fall", wave.fall_s, "s"), quantity("Flat width", wave.width_s, "s"), quantity("Period", wave.period_s, "s"));
  else rows.push(quantity("Offset", wave.offset, unit), quantity("Amplitude", wave.amplitude, unit), quantity("Frequency", wave.frequency_hz, "Hz"), quantity("Delay", wave.delay_s, "s"), quantity("Damping", wave.damping_per_s, "1/s"), quantity("Phase", wave.phase_deg, "degrees"));
  rows.push(quantity("AC magnitude", row.model === "voltage_source" ? row.ac_magnitude_v : row.ac_magnitude_a, unit), quantity("AC phase", row.ac_phase_deg, "degrees"));
  return rows;
}
