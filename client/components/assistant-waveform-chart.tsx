"use client";

import { useId, useMemo } from "react";
import type { WaveformWindow } from "@/lib/assistant-analysis-contracts";
import { engineeringNumber, waveformPlot } from "@/lib/assistant-waveform-view";

export function AssistantWaveformChart({ window }: { window: WaveformWindow }) {
  const titleId = useId();
  const descriptionId = useId();
  const plot = useMemo(() => { try { return { data: waveformPlot(window), error: "" }; } catch (cause) { return { data: null, error: cause instanceof Error ? cause.message : "Unable to render the waveform." }; } }, [window]);
  const data = plot.data;
  const label = window.label ?? `${window.entity_type} ${window.id}`;
  const stats = window.summary;
  const sampleKind = window.representation === "phase_degrees" ? "full defined-phase samples" : "full samples";
  const format = (value: number | undefined) => value === undefined ? "Not evaluated" : engineeringNumber(value);
  if (!data) return <p role="alert" className="pcb-assistant-error">{plot.error}</p>;
  return <figure className="pcb-analysis-waveform">
    <figcaption><strong>{label} · {window.representation.replaceAll("_", " ")} ({window.unit})</strong>{window.circuit_reference ? <span>Reference: {window.circuit_reference.label}</span> : null}{window.direction ? <span>Current direction: {window.direction}</span> : null}</figcaption>
    {data.points.length ? <div className="pcb-analysis-plot-scroll" tabIndex={0} role="region" aria-label={`${label} chart axes`}><svg viewBox={`0 0 ${data.width} ${data.height}`} role="img" aria-labelledby={titleId} aria-describedby={descriptionId}>
      <title id={titleId}>{label}: {window.representation.replaceAll("_", " ")} waveform</title><desc id={descriptionId}>{window.points.length} actual display samples from {window.samples_in_window} full samples in the requested window. Horizontal axis {window.axis_unit}, {window.axis_scale} scale; vertical axis {window.unit}. {window.connect_points === false ? "Points are not connected; wrapped or undefined phase remains discontinuous." : "Lines connect displayed samples for visualization only."}</desc>
      {data.xTicks.map((tick, index) => <g key={index}><line className="pcb-analysis-grid-line" x1={tick.coordinate} x2={tick.coordinate} y1={data.top} y2={data.bottom} /><text x={tick.coordinate} y={data.bottom+24} textAnchor="middle">{format(tick.value)}</text></g>)}
      {data.yTicks.map((tick, index) => <g key={index}><line className="pcb-analysis-grid-line" x1={data.left} x2={data.right} y1={tick.coordinate} y2={tick.coordinate} /><text x={data.left-10} y={tick.coordinate+4} textAnchor="end">{format(tick.value)}</text></g>)}
      <line className="pcb-analysis-axis" x1={data.left} x2={data.right} y1={data.bottom} y2={data.bottom} /><line className="pcb-analysis-axis" x1={data.left} x2={data.left} y1={data.top} y2={data.bottom} />
      {data.path ? <path className="pcb-analysis-wave-line" d={data.path} /> : null}
      {data.points.length <= 200 || window.connect_points === false ? data.points.map(([x, y], index) => <circle key={index} className="pcb-analysis-wave-point" cx={x} cy={y} r={data.points.length === 1 ? 5 : 2} />) : null}
      <text x={(data.left+data.right)/2} y={data.height-9} textAnchor="middle">{window.axis_unit === "index" ? "Operating-point index" : window.axis_unit}{window.axis_scale === "log" ? " · logarithmic" : ""}</text><text transform={`translate(18 ${(data.top+data.bottom)/2}) rotate(-90)`} textAnchor="middle">{window.unit}</text>
    </svg></div> : <p>No finite samples in this window.{window.undefined_phase_samples ? ` Phase is undefined at ${window.undefined_phase_samples} samples.` : ""}</p>}
    <p>{window.points.length} displayed points · {window.samples_in_window} {sampleKind} in the window{window.downsampled ? " · extrema-preserving downsampling" : ""}.{window.undefined_phase_samples ? ` ${window.undefined_phase_samples} phase samples are undefined; they are not drawn as zero.` : ""}</p>
    {stats ? <><dl className="pcb-analysis-statistics"><div><dt>Minimum</dt><dd>{format(stats.min.value)} {window.unit} at {format(stats.min.x)} {window.axis_unit}</dd></div><div><dt>Maximum</dt><dd>{format(stats.max.value)} {window.unit} at {format(stats.max.x)} {window.axis_unit}</dd></div><div><dt>Sample-weighted mean</dt><dd>{format(stats.sample_mean)}{stats.sample_mean === undefined ? "" : ` ${window.unit}`}</dd></div><div><dt>Sample-weighted RMS</dt><dd>{format(stats.sample_rms)}{stats.sample_rms === undefined ? "" : ` ${window.unit}`}</dd></div></dl><p>{stats.aggregation}. Statistics use full samples, not the plotted subset.</p></> : null}
    <details><summary>Displayed sample table ({window.points.length})</summary><div className="pcb-analysis-table" tabIndex={0} role="region" aria-label="Displayed waveform samples"><table><thead><tr><th>Axis ({window.axis_unit})</th><th>{label} ({window.unit})</th></tr></thead><tbody>{window.points.slice(0, 100).map(([x, y], index) => <tr key={index}><td>{String(x)}</td><td>{String(y)}</td></tr>)}</tbody></table></div>{window.points.length > 100 ? <p>The first 100 displayed samples are shown in this table. Download the full artifact for all solver samples.</p> : null}</details>
  </figure>;
}
