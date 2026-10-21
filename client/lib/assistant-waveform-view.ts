import type { WaveformWindow } from "./assistant-analysis-contracts.ts";

export function engineeringNumber(value: number): string {
  if (!Number.isFinite(value)) return "Unavailable";
  if (value === 0) return "0";
  const absolute = Math.abs(value);
  return absolute >= 1e6 || absolute < .001 ? value.toExponential(5).replace(/\.?0+e/, "e") : new Intl.NumberFormat(undefined, { maximumSignificantDigits: 6 }).format(value);
}

export type WaveformPlot = { points: [number, number][]; path: string; xTicks: { value: number; coordinate: number }[]; yTicks: { value: number; coordinate: number }[]; width: number; height: number; left: number; top: number; right: number; bottom: number };

/** Display projection only. Statistics always come from the server's full data. */
export function waveformPlot(window: WaveformWindow): WaveformPlot {
  const width = 800, height = 330, left = 100, right = 775, top = 24, bottom = 275;
  const [requestedStart, requestedStop] = window.requested_window;
  if (![requestedStart, requestedStop].every(Number.isFinite) || requestedStart > requestedStop || window.axis_scale === "log" && requestedStart <= 0 || window.points.length > 10000 || window.points.some((pair, index) => pair.length !== 2 || !pair.every(Number.isFinite) || pair[0] < requestedStart || pair[0] > requestedStop || index > 0 && pair[0] <= window.points[index-1][0] || window.axis_scale === "log" && pair[0] <= 0)) throw new Error("The waveform contains invalid display samples or axis bounds.");
  if (!window.points.length) return { points: [], path: "", xTicks: [], yTicks: [], width, height, left, right, top, bottom };
  const axis = (value: number) => window.axis_scale === "log" ? Math.log10(value) : value;
  const minimumX = axis(requestedStart), maximumX = axis(requestedStop);
  const scaleX = Math.max(Math.abs(minimumX), Math.abs(maximumX)) || 1;
  const lowX = minimumX/scaleX, highX = maximumX/scaleX;
  let minimumY = window.points[0][1], maximumY = minimumY;
  for (const [, value] of window.points) { minimumY = Math.min(minimumY, value); maximumY = Math.max(maximumY, value); }
  // Normalize before subtracting so finite extreme values cannot overflow.
  const scaleY = Math.max(Math.abs(minimumY), Math.abs(maximumY)) || 1;
  const lowY = minimumY/scaleY, highY = maximumY/scaleY;
  const mapX = (value: number) => lowX === highX ? (left+right)/2 : left+(axis(value)/scaleX-lowX)/(highX-lowX)*(right-left);
  const mapY = (value: number) => lowY === highY ? (top+bottom)/2 : bottom-(value/scaleY-lowY)/(highY-lowY)*(bottom-top);
  const xTicks = lowX === highX ? [{ value: requestedStart, coordinate: mapX(requestedStart) }] : Array.from({ length: 5 }, (_, index) => { const transformed = (lowX+(highX-lowX)*index/4)*scaleX; const value = index === 0 ? requestedStart : index === 4 ? requestedStop : window.axis_scale === "log" ? 10**transformed : transformed; return { value, coordinate: mapX(value) }; });
  const yTicks = lowY === highY ? [{ value: minimumY, coordinate: mapY(minimumY) }] : Array.from({ length: 5 }, (_, index) => { const value = (lowY+(highY-lowY)*index/4)*scaleY; return { value, coordinate: mapY(value) }; });
  const points = window.points.map(([x, y]) => [mapX(x), mapY(y)] as [number, number]);
  const path = window.connect_points === false || points.length < 2 ? "" : points.map(([x, y], index) => `${index ? "L" : "M"}${x.toFixed(2)},${y.toFixed(2)}`).join(" ");
  return { points, path, xTicks, yTicks, width, height, left, right, top, bottom };
}
