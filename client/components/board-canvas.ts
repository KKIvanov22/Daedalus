import type { BoardEnvelope, CanonicalBoard, DcSimulationResult, PointNm } from "@/lib/contracts";
import type { AssistantHighlight } from "@/lib/assistant-contracts";
import { drawFootprint } from "./package-geometry";
import { footprintBounds, componentPadLayers } from "./placement-geometry";
import { isViaVisible, type BoardObjectSelection } from "./board-hit-testing";
import type { Airwire } from "./connectivity-airwires";
import { resolveIssueTarget, type IssueTarget } from "./issue-navigation";
import { circleInViewport, segmentInViewport } from "./canvas-visibility";

const MAX_TRACK_SEGMENTS_PER_PATH = 512;
const NM_PER_MM = 1_000_000;

const CANVAS_BACKGROUND = "#17191d";

export type PanOffset = { x: number; y: number };
export type ViewMode = "2d" | "2_5d";
export type SelectionBox = { start: PointNm; end: PointNm };
export type ZoneDraft = { id: string | null; outline: PointNm[]; holes: PointNm[][]; ring: "outline" | "hole" | "ready"; currentHole: PointNm[] };
export type ValidationIssue = {
  human_message: string;
  category?: string;
  severity: string;
  message_code: string;
  entity_ids?: string[];
  location?: [number, number] | null;
};

function boardSize(board: CanonicalBoard) {
  const xs = board.outline.vertices.map((point) => point.x);
  const ys = board.outline.vertices.map((point) => point.y);
  return {
    minX: Math.min(...xs),
    minY: Math.min(...ys),
    maxX: Math.max(...xs),
    maxY: Math.max(...ys),
  };
}
export function drawBoardCanvas(
  canvas: HTMLCanvasElement,
  board: CanonicalBoard,
  zoom: number,
  pan: PanOffset,
  gridNm: number,
  routeStart: PointNm | null,
  routePreview: { segments: { start: PointNm; end: PointNm }[]; valid: boolean } | null,
  outlineEdit: { active: boolean; selectedIndex: number | null; vertices: PointNm[] | null; valid: boolean },
  activeNetId: string | null,
  selectedComponentIds: ReadonlySet<string>,
  selectedBoardObject: BoardObjectSelection | null,
  selectionBox: SelectionBox | null,
  measurement: SelectionBox | null,
  issues: readonly ValidationIssue[],
  issueTargets: ReadonlyMap<string, IssueTarget>,
  simulation: DcSimulationResult | null,
  flowPhase: number,
  viewMode: ViewMode,
  hiddenLayerIds: ReadonlySet<string>,
  airwires: readonly Airwire[],
  zoneFills: NonNullable<BoardEnvelope["connectivity"]>["zone_fills"],
  zoneDraft: ZoneDraft | null,
  zoneKeepout: boolean,
  zoneHover: PointNm | null,
  focusedPinId: string | null,
  preview: { point: PointNm; footprint: CanonicalBoard["footprint_definitions"][number]; rotation: number } | null,
  assistantHighlights: readonly AssistantHighlight[],
  cameraBounds?: {minX:number;minY:number;maxX:number;maxY:number},
  issuePulse?: { componentIds: ReadonlySet<string>; opacity: number },
) {
  const rect = canvas.getBoundingClientRect();
  const dpr = window.devicePixelRatio || 1;
  const pixelWidth = Math.max(1, Math.floor(rect.width * dpr));
  const pixelHeight = Math.max(1, Math.floor(rect.height * dpr));
  if (canvas.width !== pixelWidth) canvas.width = pixelWidth;
  if (canvas.height !== pixelHeight) canvas.height = pixelHeight;
  const context = canvas.getContext("2d");
  if (!context) return;
  context.setTransform(dpr, 0, 0, dpr, 0, 0);
  context.lineCap = "butt";
  context.shadowBlur = 0;
  context.setLineDash([]);
  context.fillStyle = CANVAS_BACKGROUND;
  context.fillRect(0, 0, rect.width, rect.height);
  const bounds = cameraBounds ?? boardSize(board);
  const scale =
    Math.min(
      rect.width / Math.max(1, bounds.maxX - bounds.minX),
      rect.height / Math.max(1, bounds.maxY - bounds.minY),
    ) *
    0.8 *
    zoom;
  const originX =
    (rect.width - (bounds.maxX - bounds.minX) * scale) / 2 -
    bounds.minX * scale +
    pan.x;
  const originY =
    (rect.height - (bounds.maxY - bounds.minY) * scale) / 2 -
    bounds.minY * scale +
    pan.y;
  const point = (value: PointNm) => ({
    x: originX + value.x * scale,
    y: originY + value.y * scale,
  });
  const assistantStyles = new Map(assistantHighlights.map(item => [item.id, item.style]));
  const displayGridNm = gridNm * Math.max(1, Math.ceil(12 / (gridNm * scale)));
  context.strokeStyle = "#30343b";
  context.lineWidth = 1;
  for (
    let x = Math.ceil(bounds.minX / displayGridNm) * displayGridNm;
    x <= bounds.maxX;
    x += displayGridNm
  ) {
    const p = point({ x, y: 0 });
    context.beginPath();
    context.moveTo(p.x, 0);
    context.lineTo(p.x, rect.height);
    context.stroke();
  }
  for (
    let y = Math.ceil(bounds.minY / displayGridNm) * displayGridNm;
    y <= bounds.maxY;
    y += displayGridNm
  ) {
    const p = point({ x: 0, y });
    context.beginPath();
    context.moveTo(0, p.y);
    context.lineTo(rect.width, p.y);
    context.stroke();
  }
  const appendPolygonPath = (vertices: PointNm[]) => {
    vertices.forEach((vertex, index) => {
      const p = point(vertex);
      if (index === 0) context.moveTo(p.x, p.y);
      else context.lineTo(p.x, p.y);
    });
    context.closePath();
  };
  const polygonPath = (vertices: PointNm[]) => {
    context.beginPath();
    appendPolygonPath(vertices);
  };
  if (viewMode === "2_5d") {
    const depth = { x: 14, y: 12 };
    polygonPath(board.outline.vertices);
    context.save();
    context.translate(depth.x, depth.y);
    context.fillStyle = "#0b211d";
    context.fill();
    context.restore();
    for (let index = 0; index < board.outline.vertices.length; index += 1) {
      const start = point(board.outline.vertices[index]);
      const end = point(
        board.outline.vertices[(index + 1) % board.outline.vertices.length],
      );
      context.beginPath();
      context.moveTo(start.x, start.y);
      context.lineTo(end.x, end.y);
      context.lineTo(end.x + depth.x, end.y + depth.y);
      context.lineTo(start.x + depth.x, start.y + depth.y);
      context.closePath();
      context.fillStyle = index % 2 ? "#0d2923" : "#12352d";
      context.fill();
    }
  }
  polygonPath(board.outline.vertices);
  context.fillStyle = "#183c32";
  context.fill();
  context.strokeStyle = "#8be3b1";
  context.lineWidth = 2;
  context.stroke();
  if (outlineEdit.active) {
    const vertices = outlineEdit.vertices ?? board.outline.vertices;
    context.save();
    polygonPath(vertices);
    context.strokeStyle = outlineEdit.valid ? "#ffd166" : "#ff897d";
    context.lineWidth = 2;
    context.setLineDash([7, 5]);
    context.stroke();
    context.setLineDash([]);
    vertices.forEach((vertex, index) => {
      const p = point(vertex);
      context.beginPath();
      context.arc(p.x, p.y, index === outlineEdit.selectedIndex ? 7 : 5, 0, Math.PI * 2);
      context.fillStyle = index === outlineEdit.selectedIndex ? "#ffd166" : "#f8fafc";
      context.fill();
      context.strokeStyle = CANVAS_BACKGROUND;
      context.lineWidth = 1;
      context.stroke();
    });
    context.restore();
  }
  for (const fill of zoneFills ?? []) {
    if (hiddenLayerIds.has(fill.layer_id)) continue;
    context.beginPath();
    appendPolygonPath(fill.outline);
    for (const hole of fill.holes) appendPolygonPath(hole);
    context.fillStyle = "rgba(255, 209, 102, .24)";
    context.fill("evenodd");
  }
  for (const zone of board.zones ?? []) {
    if (zone.layer_ids.every((layerId) => hiddenLayerIds.has(layerId))) continue;
    context.beginPath();
    appendPolygonPath(zone.outline.vertices);
    for (const hole of zone.holes) appendPolygonPath(hole.vertices);
    if (zone.keepout) {
      context.fillStyle = "rgba(255, 102, 79, .13)";
      context.fill("evenodd");
    }
    context.strokeStyle = selectedBoardObject?.kind === "zone" && selectedBoardObject.id === zone.id ? "#f8fafc" : zone.keepout ? "#ee664f" : "#ffd166";
    context.setLineDash([5, 4]);
    context.lineWidth = 1.5;
    polygonPath(zone.outline.vertices);
    context.stroke();
    for (const hole of zone.holes) {
      polygonPath(hole.vertices);
      context.stroke();
    }
    context.setLineDash([]);
  }
  for (const keepout of board.keepouts ?? []) {
    if (keepout.layer_ids.every((layerId) => hiddenLayerIds.has(layerId))) continue;
    polygonPath(keepout.geometry.vertices);
    context.fillStyle = "rgba(255, 102, 79, .13)";
    context.fill();
    context.strokeStyle = "#ee664f";
    context.setLineDash([5, 4]);
    context.lineWidth = 1.5;
    context.stroke();
    context.setLineDash([]);
  }
  for (const cutout of board.cutouts ?? []) {
    polygonPath(cutout.vertices);
    context.fillStyle = CANVAS_BACKGROUND;
    context.fill();
    context.strokeStyle = "#8be3b1";
    context.lineWidth = 2;
    context.stroke();
  }
  context.save();
  context.strokeStyle = "rgba(148, 163, 184, .72)";
  context.lineWidth = 1;
  context.setLineDash([4, 4]);
  for (const segment of airwires) {
    const start = point(segment.start),
      end = point(segment.end);
    context.beginPath();
    context.moveTo(start.x, start.y);
    context.lineTo(end.x, end.y);
    context.stroke();
  }
  context.restore();
  const structuralErrorEntityIds = new Set(
    issues
      .filter(
        (issue) =>
          issue.severity !== "warning" &&
          issue.severity !== "info" &&
          !["Expected net is physically open", "Power input has no power-output source on its net"].includes(
            issue.human_message,
          ),
      )
      .flatMap((issue) => issue.entity_ids ?? []),
  );
  const nodeVoltages = new Map(simulation?.nodes.map((node) => [node.net_id, node.voltage_v]) ?? []);
  const branchByComponent = new Map(simulation?.branches.map((branch) => [branch.component_id, branch]) ?? []);
  const branchByNet = new Map<string, NonNullable<DcSimulationResult["branches"]>[number]>();
  for (const branch of simulation?.branches ?? []) {
    branchByNet.set(branch.positive_net_id, branch);
    branchByNet.set(branch.negative_net_id, branch);
  }
  const maxVoltage = Math.max(1, ...[...nodeVoltages.values()].map((value) => Math.abs(value)));
  const netColor = (netId: string) => {
    const voltage = nodeVoltages.get(netId);
    if (voltage === undefined) return null;
    const normalized = Math.min(1, Math.abs(voltage) / maxVoltage);
    return voltage >= 0
      ? `hsl(${Math.round(190 - normalized * 150)} 90% ${Math.round(48 + normalized * 12)}%)`
      : `hsl(${Math.round(230 + normalized * 45)} 90% ${Math.round(52 + normalized * 10)}%)`;
  };
  let activeTrackStyle: { color: string; glow: string; blur: number; width: number } | null = null;
  let segmentsInPath = 0;
  const flowMarkers: { x: number; y: number }[] = [];
  const strokeTrackPath = () => {
    if (segmentsInPath) context.stroke();
    segmentsInPath = 0;
  };
  for (const track of board.traces) {
    if (hiddenLayerIds.has(track.layer_id)) continue;
    const lineWidth = Math.max(2, track.width_nm * scale);
    const invalid = structuralErrorEntityIds.has(track.id);
    const color = selectedBoardObject?.kind === "track" && selectedBoardObject.id === track.id ? "#ffd166" : invalid ? "#ff4d5e" : netColor(track.net_id) ?? (track.net_id === activeNetId ? "#b8ff6b" : "#52d69c");
    const glow = invalid ? "rgba(255, 77, 94, .55)" : "rgba(82, 214, 156, .35)";
    const blur = invalid ? 8 : 4;
    const branch = branchByNet.get(track.net_id);
    for (const segment of track.segments) {
      const start = point(segment.start),
        end = point(segment.end);
      if (!segmentInViewport(start, end, rect.width, rect.height, lineWidth / 2 + 8)) continue;
      if (!activeTrackStyle || activeTrackStyle.color !== color || activeTrackStyle.glow !== glow || activeTrackStyle.blur !== blur || activeTrackStyle.width !== lineWidth || segmentsInPath >= MAX_TRACK_SEGMENTS_PER_PATH) {
        strokeTrackPath();
        activeTrackStyle = { color, glow, blur, width: lineWidth };
        context.strokeStyle = color;
        context.shadowColor = glow;
        context.shadowBlur = blur;
        context.lineWidth = lineWidth;
        context.lineCap = "round";
        context.beginPath();
      }
      context.moveTo(start.x, start.y);
      context.lineTo(end.x, end.y);
      segmentsInPath += 1;
      if (branch && Math.abs(branch.current_a) > 1e-12) {
        const direction = branch.positive_net_id === track.net_id ? 1 : -1;
        const length = Math.hypot(end.x - start.x, end.y - start.y);
        if (length > 18) {
          const progress = ((flowPhase * Math.max(.25, Math.min(3, Math.abs(branch.current_a) * 1000)) + (direction > 0 ? 0 : .5)) % 1);
          const x = start.x + (end.x - start.x) * progress, y = start.y + (end.y - start.y) * progress;
          flowMarkers.push({ x, y });
        }
      }
    }
  }
  strokeTrackPath();
  context.shadowBlur = 0;
  if (flowMarkers.length) {
    context.fillStyle = "#fff7b2";
    context.beginPath();
    for (const marker of flowMarkers) {
      context.moveTo(marker.x + 3, marker.y);
      context.arc(marker.x, marker.y, 3, 0, Math.PI * 2);
    }
    context.fill();
  }
  for (const via of board.vias) {
    if (!isViaVisible(board, via, hiddenLayerIds)) continue;
    const p = point(via.position);
    const radius = Math.max(3, (via.diameter_nm * scale) / 2);
    if (!circleInViewport(p, radius, rect.width, rect.height)) continue;
    const invalid = structuralErrorEntityIds.has(via.id);
    context.fillStyle = selectedBoardObject?.kind === "via" && selectedBoardObject.id === via.id ? "#ffd166" : invalid ? "#ff4d5e" : via.net_id === activeNetId ? "#b8ff6b" : "#52d69c";
    context.beginPath();
    context.arc(
      p.x,
      p.y,
      radius,
      0,
      Math.PI * 2,
    );
    context.fill();
  }
  const focusedTerminal = focusedPinId
    ? board.terminals.find((terminal) => terminal.pin_id === focusedPinId)
    : undefined;
  if (focusedTerminal) {
    const p = point(focusedTerminal.position);
    context.save();
    context.strokeStyle = "#ffd166";
    context.lineWidth = 3;
    context.beginPath();
    context.arc(p.x, p.y, Math.max(8, focusedTerminal.radius_nm * scale + 5), 0, Math.PI * 2);
    context.stroke();
    context.restore();
  }
  const definitionsById = new Map(board.component_definitions.map((definition) => [definition.id, definition]));
  const footprintsById = new Map(board.footprint_definitions.map((footprint) => [footprint.id, footprint]));
  const terminalsByComponent = new Map<string, CanonicalBoard["terminals"]>();
  for (const terminal of board.terminals) {
    const group = terminalsByComponent.get(terminal.component_id) ?? [];
    group.push(terminal);
    terminalsByComponent.set(terminal.component_id, group);
  }
  for (const component of board.components) {
    const p = point(component.position);
    const definition = definitionsById.get(component.definition_id);
    const genericType = definition?.generic_type ?? "generic";
    const footprint = footprintsById.get(component.footprint_id);
    const isModule = genericType === "esp32_devkit_v1" || genericType === "raspberry_pi_pico" || genericType === "arduino_nano";
    const componentTerminals = terminalsByComponent.get(component.id) ?? [];
    const invalid = structuralErrorEntityIds.has(component.id) || componentTerminals.some((terminal) => structuralErrorEntityIds.has(terminal.id));
    const branch = branchByComponent.get(component.id);
    const poweredLed = genericType === "led" && componentTerminals.length === 2 && componentTerminals.every((terminal) => terminal.net_id) && !invalid && (branch ? Math.abs(branch.current_a) > 1e-12 : true);
    const bodyBounds = footprintBounds(footprint);
    const longestLabel = Math.max(
      component.reference.length,
      branch ? 12 : 0,
      ...(zoom >= 1.3 ? definition?.pins?.map((pin) => pin.name.length) ?? [] : []),
      ...(zoom >= .75 ? footprint?.graphics?.map((graphic) => graphic.text?.length ?? 0) ?? [] : []),
    );
    const visibleRadius = Math.max(
      50,
      Math.hypot(Math.max(Math.abs(bodyBounds.minX), Math.abs(bodyBounds.maxX)), Math.max(Math.abs(bodyBounds.minY), Math.abs(bodyBounds.maxY))) * scale + longestLabel * 9 + 24,
    );
    if (!circleInViewport(p, visibleRadius, rect.width, rect.height)) continue;
    context.save();
    context.translate(p.x, p.y);
    context.rotate(component.rotation_degrees * Math.PI / 180);
    if (component.side === "bottom") { context.scale(-1, 1); context.globalAlpha = .65; }
    if (poweredLed) { context.shadowColor = "rgba(184, 255, 107, .85)"; context.shadowBlur = 12; }
    if (footprint) {
      const localHiddenLayers = new Set(componentPadLayers(board, [...hiddenLayerIds], component.side));
      const hiddenGraphicLayers = new Set(board.layers.filter(layer => hiddenLayerIds.has(layer.id) && layer.name.startsWith(component.side === "bottom" ? "B." : "F.")).map(layer => layer.kind));
      drawFootprint(context, footprint, scale, { reference: component.reference, value: component.value, courtyard: selectedComponentIds.has(component.id), hiddenLayers: localHiddenLayers, hiddenGraphicLayers });
    }
    context.shadowBlur = 0;
    if (!footprint?.graphics?.length) {
      context.strokeStyle = "#9ab5a8";
      context.lineWidth = 1;
      context.strokeRect(bodyBounds.minX * scale, bodyBounds.minY * scale, (bodyBounds.maxX - bodyBounds.minX) * scale, (bodyBounds.maxY - bodyBounds.minY) * scale);
    }
    if (selectedComponentIds.has(component.id) || invalid) {
      context.strokeStyle = invalid ? "#ff4d5e" : "#ffd166";
      context.lineWidth = invalid ? 3 : 2;
      context.strokeRect(bodyBounds.minX * scale - 3, bodyBounds.minY * scale - 3, (bodyBounds.maxX - bodyBounds.minX) * scale + 6, (bodyBounds.maxY - bodyBounds.minY) * scale + 6);
    }
    if (issuePulse?.opacity && issuePulse.componentIds.has(component.id)) {
      context.save();
      context.globalAlpha = issuePulse.opacity;
      context.strokeStyle = "#ff3b4e";
      context.lineWidth = 3;
      const left = bodyBounds.minX * scale - 7;
      const top = bodyBounds.minY * scale - 7;
      const width = (bodyBounds.maxX - bodyBounds.minX) * scale + 14;
      const height = (bodyBounds.maxY - bodyBounds.minY) * scale + 14;
      context.fillStyle = "rgba(255, 59, 78, .18)";
      context.fillRect(left, top, width, height);
      context.strokeRect(left, top, width, height);
      context.restore();
    }
    if (!footprint?.graphics?.some(graphic => graphic.kind === "text" && !graphic.hidden && graphic.text?.includes("REFERENCE"))) {
      context.fillStyle = "#edf7f1";
      context.font = "9px ui-monospace"; context.textAlign = "center";
      context.fillText(component.reference, (bodyBounds.minX + bodyBounds.maxX) * scale / 2, bodyBounds.minY * scale - 5);
    }
    if (isModule && zoom >= 1.3) {
      context.fillStyle = "#e0f2e9"; context.font = "8px ui-monospace"; context.textAlign = "center";
      for (const pin of definition?.pins ?? []) {
        const pad = footprint?.pads?.find(item => (item.terminal_number ?? item.number) === pin.number);
        if (pad) context.fillText(pin.name, pad.local_position.x * scale, pad.local_position.y * scale - 5);
      }
    }
    if (branch && zoom >= .85) {
      context.fillStyle = "#fff7b2"; context.font = "bold 8px ui-monospace"; context.textAlign = "center";
      context.fillText(`${(branch.current_a * 1000).toFixed(2)} mA`, (bodyBounds.minX + bodyBounds.maxX) * scale / 2, bodyBounds.maxY * scale + 13);
    }
    context.restore();
  }
  if (preview) {
    const b = footprintBounds(preview.footprint);
    const p = point(preview.point);
    context.save();
    context.translate(p.x, p.y);
    context.rotate(preview.rotation * Math.PI / 180);
    context.fillStyle = "rgba(70, 200, 180, .24)";
    context.strokeStyle = "#72ffe1";
    context.lineWidth = 2;
    context.setLineDash([6, 4]);
    context.fillRect(b.minX * scale, b.minY * scale, (b.maxX - b.minX) * scale, (b.maxY - b.minY) * scale);
    context.strokeRect(b.minX * scale, b.minY * scale, (b.maxX - b.minX) * scale, (b.maxY - b.minY) * scale);
    context.setLineDash([]);
    context.globalAlpha = .7;
    drawFootprint(context, preview.footprint, scale, { reference: "REF", courtyard: true });
    context.globalAlpha = 1;
    context.fillStyle = "#ffffff";
    context.font = "12px ui-monospace";
    context.fillText(`${((b.maxX-b.minX)/NM_PER_MM).toFixed(1)} × ${((b.maxY-b.minY)/NM_PER_MM).toFixed(1)} mm`, b.minX * scale, b.minY * scale - 9);
    context.restore();
  }
  for (const issue of issues) {
    const position = resolveIssueTarget(issueTargets, issue)?.position;
    if (!position) continue;
    const marker = point(position);
    context.save();
    context.fillStyle = issue.severity === "warning" ? "#ffd166" : "#ef4444";
    context.beginPath();
    context.moveTo(marker.x, marker.y - 6);
    context.lineTo(marker.x + 6, marker.y);
    context.lineTo(marker.x, marker.y + 6);
    context.lineTo(marker.x - 6, marker.y);
    context.closePath();
    context.fill();
    context.restore();
  }
  if (measurement) {
    const start = point(measurement.start),
      end = point(measurement.end),
      distance =
        Math.hypot(
          measurement.end.x - measurement.start.x,
          measurement.end.y - measurement.start.y,
        ) / NM_PER_MM;
    context.save();
    context.strokeStyle = "#8be3b1";
    context.lineWidth = 2;
    context.setLineDash([6, 3]);
    context.beginPath();
    context.moveTo(start.x, start.y);
    context.lineTo(end.x, end.y);
    context.stroke();
    context.setLineDash([]);
    context.fillStyle = "#e9f4ee";
    context.font = "12px ui-monospace";
    context.fillText(
      `${distance.toFixed(3)} mm`,
      (start.x + end.x) / 2 + 6,
      (start.y + end.y) / 2 - 6,
    );
    context.restore();
  }
  if (selectionBox) {
    const start = point(selectionBox.start),
      end = point(selectionBox.end);
    context.save();
    context.fillStyle = "rgba(139, 227, 177, .12)";
    context.strokeStyle = "#8be3b1";
    context.lineWidth = 1;
    context.setLineDash([4, 3]);
    context.fillRect(
      Math.min(start.x, end.x),
      Math.min(start.y, end.y),
      Math.abs(end.x - start.x),
      Math.abs(end.y - start.y),
    );
    context.strokeRect(
      Math.min(start.x, end.x),
      Math.min(start.y, end.y),
      Math.abs(end.x - start.x),
      Math.abs(end.y - start.y),
    );
    context.restore();
  }
  for (const graphic of board.graphics ?? []) {
    const layer = board.layers.find((item) => item.id === graphic.layer_id);
    if (hiddenLayerIds.has(graphic.layer_id)) continue;
    polygonPath(graphic.points);
    context.strokeStyle = selectedBoardObject?.kind === "graphic" && selectedBoardObject.id === graphic.id ? "#ffd166" : layer?.kind === "silkscreen" ? "#f8fafc" : "#8be3b1";
    context.lineWidth = Math.max(1, graphic.stroke_width_nm * scale);
    context.stroke();
  }
  if (routeStart) {
    if (routePreview) {
      context.save();
      context.strokeStyle = routePreview.valid ? "#8be3b1" : "#ff897d";
      context.lineWidth = 2;
      context.setLineDash([7, 5]);
      context.beginPath();
      for (const segment of routePreview.segments) {
        const start = point(segment.start), end = point(segment.end);
        context.moveTo(start.x, start.y);
        context.lineTo(end.x, end.y);
      }
      context.stroke();
      context.restore();
    }
    const p = point(routeStart);
    context.fillStyle = "#fff";
    context.beginPath();
    context.arc(p.x, p.y, 5, 0, Math.PI * 2);
    context.fill();
  }
  if (zoneDraft) {
    context.save();
    context.strokeStyle = zoneKeepout ? "#ff897d" : "#ffd166";
    context.fillStyle = zoneKeepout ? "rgba(255, 102, 79, .13)" : "rgba(255, 209, 102, .12)";
    context.lineWidth = 2;
    context.setLineDash([7, 5]);
    const ring = zoneDraft.ring === "hole" ? zoneDraft.currentHole : zoneDraft.outline;
    if (zoneDraft.outline.length >= 3) {
      polygonPath(zoneDraft.outline);
      context.fill();
      context.stroke();
    }
    for (const hole of zoneDraft.holes) {
      polygonPath(hole);
      context.stroke();
    }
    if (ring.length) {
      context.beginPath();
      ring.forEach((vertex, index) => {
        const p = point(vertex);
        if (index) context.lineTo(p.x, p.y);
        else context.moveTo(p.x, p.y);
      });
      if (zoneHover && zoneDraft.ring !== "ready") {
        const p = point(zoneHover);
        context.lineTo(p.x, p.y);
      }
      context.stroke();
      context.setLineDash([]);
      for (const vertex of ring) {
        const p = point(vertex);
        context.beginPath();
        context.arc(p.x, p.y, 4, 0, Math.PI * 2);
        context.fillStyle = "#fff";
        context.fill();
      }
    }
    context.restore();
  }
  if (assistantStyles.size) {
    const colors = { warning: "#ffca86", context: "#9bd7ff", success: "#91f6bc", selected: "#fff3ad" };
    context.save();
    context.setLineDash([5, 4]);
    context.globalAlpha = 0.95;
    for (const trace of board.traces) {
      const style = assistantStyles.get(trace.id) ?? assistantStyles.get(trace.net_id);
      if (!style || hiddenLayerIds.has(trace.layer_id)) continue;
      context.strokeStyle = colors[style];
      context.lineWidth = Math.max(3, trace.width_nm * scale + 3);
      context.beginPath();
      for (const segment of trace.segments) {
        const start = point(segment.start), end = point(segment.end);
        context.moveTo(start.x, start.y); context.lineTo(end.x, end.y);
      }
      context.stroke();
    }
    context.setLineDash([]);
    context.lineWidth = 2;
    for (const terminal of board.terminals) {
      const style = assistantStyles.get(terminal.id) ?? (terminal.net_id ? assistantStyles.get(terminal.net_id) : undefined);
      if (!style || terminal.layer_ids.every(id => hiddenLayerIds.has(id))) continue;
      const p = point(terminal.position);
      context.strokeStyle = colors[style]; context.beginPath();
      context.arc(p.x, p.y, Math.max(6, terminal.radius_nm * scale + 3), 0, Math.PI * 2); context.stroke();
    }
    for (const highlight of assistantHighlights) {
      const target = issueTargets.get(highlight.id);
      if (!target || highlight.entity_type === "trace" || highlight.entity_type === "net" || highlight.entity_type === "pad") continue;
      const p = point(target.position);
      context.strokeStyle = colors[highlight.style]; context.beginPath();
      context.arc(p.x, p.y, 13, 0, Math.PI * 2); context.stroke();
    }
    context.restore();
  }
}
