"use client";

import {
  FormEvent,
  PointerEvent,
  WheelEvent,
  useCallback,
  useDeferredValue,
  useEffect,
  useRef,
  useMemo,
  useState,
} from "react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import dynamic from "next/dynamic";

import { clientApi, ClientApiError } from "@/lib/client-api";
import type {
  BoardEnvelope,
  CanonicalBoard,
  DcSimulationResult,
  PcbOperation,
  PointNm,
  ProjectComponentDefinitionVersion,
  ProjectFootprintDefinitionVersion,
} from "@/lib/contracts";
import {
  clearBoardDraft,
  loadBoardDraft,
  saveBoardDraft,
  type BoardDraft,
} from "@/lib/pcb-draft";
import { drawFootprint } from "./package-geometry";
import { ComponentCatalog } from "@/components/component-catalog";
import { PackageUpgradeReview } from "./package-upgrade-review";
import { catalogPlacementBoard, componentContains, deletedBoard, footprintBounds, movedBoard, placedBoard, transformedBoard, inverseOperations, componentPadLayers } from "./placement-geometry";
import { overlappingDraftChanges } from "./board-conflicts";
import { airwiresForBoard, type Airwire } from "./connectivity-airwires";
import { enabledCopperLayers, isRouteJunction, snapRoutePoint, viaAtJunction } from "./route-snapping";
import { routeSegments, type RouteAngle } from "./route-geometry";
import { hitBoardObject, isViaVisible, type BoardObjectSelection } from "./board-hit-testing";
import { searchBoardObjects, type BoardObjectSearchResult } from "./board-object-search";
import { hasPlatedLayerTransition, routeClearanceIssue, viaClearanceIssue } from "./routing-clearance";
import { netHasBoardReferences } from "./net-references.ts";
import { outlineOperationPayload } from "./outline-operation.ts";
import { buildIssueTargets, resolveIssueTarget, type IssueTarget } from "./issue-navigation";
import { EditorCommandPalette } from "./editor-command-palette";
import { editorCommands, type EditorCommandId } from "./editor-commands";
import { previewMatchesDraft } from "./editor-preview-state";
import { createLatestPreviewQueue } from "./editor-preview-queue";
import { autoSaveRetryDelayMs, draftKey, hasCommitBlockingIssues, isPermanentSaveFailure } from "./editor-autosave-policy";
import { hasCommittedForward, needsCommittedUndo, splitForwardByCommit } from "./editor-save-history";
import { createOrReuseCommitAttempt, MAX_COMMIT_OPERATIONS, MAX_PREVIEW_OPERATIONS, pendingAfterCommit, targetOperations, validRecoveredCommitAttempt, type CommitAttempt } from "./editor-commit-attempt";
import { COMMIT_ENVELOPE_BYTES, MAX_COMMIT_BODY_BYTES } from "../lib/editor-request-limits";
import { createCoalescedDraftBackup } from "./editor-draft-backup";
import { editorPanelTabs, nextEditorPanelTab, type EditorPanelTab } from "./editor-panel-tabs";
import { rebasedDraftHistory } from "./rebased-history";
import { confirmedSaveMode, loadEditorResources, withSavePreferenceWarning } from "./editor-resource-loading";
import { PREFERENCES_INVALIDATION_KEY } from "../lib/preferences-invalidation";
import { EDITOR_LIST_PAGE_SIZE, pagedResults } from "./paged-results";
import { zoneGeometryIssue } from "./zone-authoring";
import { circleInViewport, segmentInViewport } from "./canvas-visibility";
import type { AssistantContext, AssistantEntityInfo } from "./assistant-panel";
import type { AssistantEntityType, AssistantHighlight } from "@/lib/assistant-contracts";
import { spiceBoardChoices } from "@/lib/assistant-spice-board";

type Tool = "select" | "route" | "place" | "via" | "graphic" | "measure" | "outline" | "zone" | "erase";
type HistoryItem = { board: CanonicalBoard; operations: PcbOperation[]; forward?: PcbOperation[]; inverse?: PcbOperation[]; committed?: boolean; committedForwardIds?: string[]; undoOperationIds?: string[] };
type DraftConflict = { latest: BoardEnvelope; overlappingIds: string[]; message?: string };
type PanOffset = { x: number; y: number };
type ViewMode = "2d" | "2_5d";
type SelectionBox = { start: PointNm; end: PointNm };
type ZoneDraft = { id: string | null; outline: PointNm[]; holes: PointNm[][]; ring: "outline" | "hole" | "ready"; currentHole: PointNm[] };
type ValidationIssue = {
  human_message: string;
  category?: string;
  severity: string;
  message_code: string;
  entity_ids?: string[];
  location?: [number, number] | null;
};
type SimulationState = "idle" | "running" | "completed" | "blocked" | "failed";
const PcbThreeView = dynamic(() => import("@/components/pcb-three-view").then(module => module.PcbThreeView), { ssr: false, loading: () => <p role="status">Loading 3D editor...</p> });
const AssistantPanel = dynamic(() => import("./assistant-panel").then(module => module.AssistantPanel), { ssr: false, loading: () => <p role="status">Loading assistant…</p> });
const NM_PER_MM = 1_000_000;
const PREVIEW_RATE_LIMIT_MESSAGE = "Live validation is rate-limited; retrying automatically. Your local draft is safe.";
const MAX_TRACK_SEGMENTS_PER_PATH = 512;

function uuid() {
  return crypto.randomUUID();
}
function nextReference(board: CanonicalBoard, prefix: string) {
  const used = new Set(board.components.map(component => component.reference.toLowerCase()));
  let number = 1;
  while (used.has(`${prefix}${number}`.toLowerCase())) number += 1;
  return `${prefix}${number}`;
}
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
function cross(a: PointNm, b: PointNm, c: PointNm) {
  return (b.x - a.x) * (c.y - a.y) - (b.y - a.y) * (c.x - a.x);
}
function pointOnSegment(a: PointNm, point: PointNm, b: PointNm) {
  return cross(a, point, b) === 0 && point.x >= Math.min(a.x, b.x) && point.x <= Math.max(a.x, b.x) && point.y >= Math.min(a.y, b.y) && point.y <= Math.max(a.y, b.y);
}
function segmentsIntersect(first: { start: PointNm; end: PointNm }, second: { start: PointNm; end: PointNm }) {
  const { start: a, end: b } = first, { start: c, end: d } = second;
  const abC = cross(a, b, c), abD = cross(a, b, d), cdA = cross(c, d, a), cdB = cross(c, d, b);
  if (abC === 0 && pointOnSegment(a, c, b)) return true;
  if (abD === 0 && pointOnSegment(a, d, b)) return true;
  if (cdA === 0 && pointOnSegment(c, a, d)) return true;
  if (cdB === 0 && pointOnSegment(c, b, d)) return true;
  return (abC > 0) !== (abD > 0) && (cdA > 0) !== (cdB > 0);
}
function pointInPolygon(point: PointNm, vertices: PointNm[]) {
  let inside = false;
  for (let index = 0; index < vertices.length; index += 1) {
    const a = vertices[index], b = vertices[(index + 1) % vertices.length];
    if (pointOnSegment(a, point, b)) return true;
    if ((a.y > point.y) !== (b.y > point.y) && point.x < ((b.x - a.x) * (point.y - a.y)) / (b.y - a.y) + a.x) inside = !inside;
  }
  return inside;
}
function outlineGeometryIssue(vertices: PointNm[], cutouts: CanonicalBoard["cutouts"]): string | null {
  if (vertices.length < 3 || vertices.length > 1_000) return "Outline needs 3 to 1,000 vertices.";
  if (vertices.some(vertex => !Number.isSafeInteger(vertex.x) || !Number.isSafeInteger(vertex.y))) return "Outline coordinates must be safe integer nanometres.";
  const edges = vertices.map((start, index) => ({ start, end: vertices[(index + 1) % vertices.length] }));
  if (edges.some(edge => edge.start.x === edge.end.x && edge.start.y === edge.end.y)) return "Outline edges must have nonzero length.";
  const doubleArea = vertices.reduce((sum, vertex, index) => {
    const next = vertices[(index + 1) % vertices.length];
    return sum + vertex.x * next.y - next.x * vertex.y;
  }, 0);
  if (Math.abs(doubleArea) < 1) return "Outline must enclose an area.";
  for (let index = 0; index < edges.length; index += 1) {
    for (let other = index + 1; other < edges.length; other += 1) {
      if (other === index + 1 || (index === 0 && other === edges.length - 1)) continue;
      if (segmentsIntersect(edges[index], edges[other])) return "Outline cannot cross itself.";
    }
  }
  for (const cutout of cutouts ?? []) {
    if (cutout.vertices.some(vertex => !pointInPolygon(vertex, vertices)) ||
      cutout.vertices.some(vertex => edges.some(edge => pointToSegmentDistance(vertex, edge) === 0)) ||
      edges.some(edge => cutout.vertices.some((start, index) => segmentsIntersect(edge, { start, end: cutout.vertices[(index + 1) % cutout.vertices.length] }))))
      return "Outline must keep every cutout strictly inside it.";
  }
  return null;
}
function pointToSegmentDistance(point: PointNm, segment: { start: PointNm; end: PointNm }) {
  const dx = segment.end.x - segment.start.x, dy = segment.end.y - segment.start.y;
  if (!dx && !dy) return Math.hypot(point.x - segment.start.x, point.y - segment.start.y);
  const t = Math.max(0, Math.min(1, ((point.x - segment.start.x) * dx + (point.y - segment.start.y) * dy) / (dx * dx + dy * dy)));
  return Math.hypot(point.x - (segment.start.x + t * dx), point.y - (segment.start.y + t * dy));
}
function segmentDistance(first: { start: PointNm; end: PointNm }, second: { start: PointNm; end: PointNm }) {
  if (segmentsIntersect(first, second)) return 0;
  return Math.min(pointToSegmentDistance(first.start, second), pointToSegmentDistance(first.end, second), pointToSegmentDistance(second.start, first), pointToSegmentDistance(second.end, first));
}
function copperBoundaries(board: CanonicalBoard) {
  return [board.outline, ...(board.cutouts ?? [])].flatMap((polygon) => polygon.vertices.map((start, index) => ({ start, end: polygon.vertices[(index + 1) % polygon.vertices.length] })));
}
function isCopperSegmentUsable(board: CanonicalBoard, segment: { start: PointNm; end: PointNm }, widthNm: number) {
  const cutouts = board.cutouts ?? [];
  if (!pointInPolygon(segment.start, board.outline.vertices) || !pointInPolygon(segment.end, board.outline.vertices) || cutouts.some((cutout) => pointInPolygon(segment.start, cutout.vertices) || pointInPolygon(segment.end, cutout.vertices))) return false;
  const boundaries = copperBoundaries(board);
  const clearance = widthNm / 2 + board.constraints.copper_to_edge_nm;
  return !boundaries.some((edge) => segmentsIntersect(segment, edge) || segmentDistance(segment, edge) < clearance);
}
function isViaUsable(board: CanonicalBoard, point: PointNm, diameterNm: number) {
  if (!pointInPolygon(point, board.outline.vertices) || (board.cutouts ?? []).some((cutout) => pointInPolygon(point, cutout.vertices))) return false;
  return copperBoundaries(board).every((edge) => pointToSegmentDistance(point, edge) >= diameterNm / 2 + board.constraints.copper_to_edge_nm);
}
function draw(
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
  context.fillStyle = "#101817";
  context.fillRect(0, 0, rect.width, rect.height);
  const bounds = boardSize(board);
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
  context.strokeStyle = "#213431";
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
      context.strokeStyle = "#101817";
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
    context.fillStyle = "#101817";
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

export function NewBoardScreen({ projectId }: { projectId: string }) {
  const router = useRouter();
  const [name, setName] = useState("Main board");
  const [width, setWidth] = useState("100");
  const [height, setHeight] = useState("80");
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSaving(true);
    setError("");
    try {
      const widthNm = Math.round(Number(width) * NM_PER_MM),
        heightNm = Math.round(Number(height) * NM_PER_MM);
      if (!Number.isSafeInteger(widthNm) || !Number.isSafeInteger(heightNm))
        throw new Error("Dimensions must be whole-number millimetres.");
      const board = await clientApi.createBoard(projectId, {
        name,
        width_nm: widthNm,
        height_nm: heightNm,
      });
      router.replace(`/projects/${projectId}/boards/${board.board_id}`);
    } catch (cause) {
      setError(
        cause instanceof ClientApiError || cause instanceof Error
          ? cause.message
          : "Unable to create board.",
      );
    } finally {
      setSaving(false);
    }
  }
  return (
    <main className="pcb-setup">
      <form className="pcb-setup-card" onSubmit={submit}>
        <p className="eyebrow">New native design</p>
        <h1>Start with a real board.</h1>
        <p>
          A two-layer rectangular stackup is created as a versioned canonical
          document.
        </p>
        <label className="field">
          <span>Board name</span>
          <input
            value={name}
            onChange={(event) => setName(event.target.value)}
            maxLength={160}
            required
            autoFocus
          />
        </label>
        <div className="form-row">
          <label className="field">
            <span>
              Width <em>mm</em>
            </span>
            <input
              inputMode="decimal"
              value={width}
              onChange={(event) => setWidth(event.target.value)}
              required
            />
          </label>
          <label className="field">
            <span>
              Height <em>mm</em>
            </span>
            <input
              inputMode="decimal"
              value={height}
              onChange={(event) => setHeight(event.target.value)}
              required
            />
          </label>
        </div>
        <div className="form-status" aria-live="polite">
          {error ? <p className="form-error">{error}</p> : null}
        </div>
        <button
          className="button button-primary"
          disabled={saving}
          type="submit"
        >
          {saving ? "Creating…" : "Create board"}
        </button>
      </form>
    </main>
  );
}

function EditorPager({ label, page, pageCount, total, start, visible, onPageChange }: {
  label: string;
  page: number;
  pageCount: number;
  total: number;
  start: number;
  visible: number;
  onPageChange: (page: number) => void;
}) {
  return <div className="pcb-list-pager" aria-label={`${label} pages`}>
    <span role="status">{total ? `${start + 1}–${start + visible} of ${total} ${label}` : `No matching ${label}`}</span>
    {pageCount > 1 ? <div className="pcb-list-pager-actions">
      <button type="button" className="pcb-tool" disabled={page === 0} onClick={() => onPageChange(page - 1)} aria-label={`Previous ${label}`}>Previous</button>
      <span>Page {page + 1} of {pageCount}</span>
      <button type="button" className="pcb-tool" disabled={page >= pageCount - 1} onClick={() => onPageChange(page + 1)} aria-label={`Next ${label}`}>Next</button>
    </div> : null}
  </div>;
}

export function PcbEditor({
  projectId,
  boardId,
}: {
  projectId: string;
  boardId: string;
}) {
  const router = useRouter();
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const canvasWrapRef = useRef<HTMLElement>(null);
  const routeStart = useRef<PointNm | null>(null);
  const routePreviewRef = useRef<{ segments: { start: PointNm; end: PointNm }[]; valid: boolean } | null>(null);
  const outlinePreviewRef = useRef<{ vertices: PointNm[]; valid: boolean } | null>(null);
  const outlineDrag = useRef<{ index: number; origin: PointNm; current: PointNm } | null>(null);
  const renderCanvasRef = useRef<(() => void) | null>(null);
  const previewFrameRef = useRef<number | null>(null);
  const graphicStart = useRef<PointNm | null>(null);
  const zoneHover = useRef<PointNm | null>(null);
  const measureStart = useRef<PointNm | null>(null);
  const selectionDrag = useRef<PointNm | null>(null);
  const simulationRunRef = useRef(0);
  const pendingRef = useRef<PcbOperation[]>([]);
  const draftBoardRef = useRef<CanonicalBoard | null>(null);
  const baseBoardRef = useRef<CanonicalBoard | null>(null);
  const commitAttemptRef = useRef<CommitAttempt | null>(null);
  const recoveredLatestBoardRef = useRef<BoardEnvelope | null>(null);
  const submittedOperationIdsRef = useRef<ReadonlySet<string> | null>(null);
  const autoSaveRetryRef = useRef<{ key: string; failures: number; delayMs: number } | null>(null);
  const draftBackupRef = useRef<ReturnType<typeof createCoalescedDraftBackup<BoardDraft>> | null>(null);
  const componentsSelectorRef = useRef<HTMLDivElement>(null);
  const conflictDialogRef = useRef<HTMLDivElement>(null);
  const componentDrag = useRef<{ id: string; offset: PointNm; origin: PointNm; moved: boolean } | null>(null);
  const [previewPoint, setPreviewPoint] = useState<PointNm | null>(null);
  const panDrag = useRef<{
    clientX: number;
    clientY: number;
    pan: PanOffset;
  } | null>(null);
  const [envelope, setEnvelope] = useState<BoardEnvelope | null>(null);
  const [outlineVerticesText, setOutlineVerticesText] = useState("");
  const [outlineTextDirty, setOutlineTextDirty] = useState(false);
  const [tool, setTool] = useState<Tool>("select");
  const [zoneDraft, setZoneDraft] = useState<ZoneDraft | null>(null);
  const [zoneKeepout, setZoneKeepout] = useState(false);
  const [zoneLayerIds, setZoneLayerIds] = useState<string[]>([]);
  const [zoneClearanceMm, setZoneClearanceMm] = useState("");
  const [zoneThicknessMm, setZoneThicknessMm] = useState("");
  const [zonePriority, setZonePriority] = useState("0");
  const [componentType, setComponentType] = useState("resistor");
  const [placeFromCatalog, setPlaceFromCatalog] = useState(false);
  const [catalogComponents, setCatalogComponents] = useState<
    ProjectComponentDefinitionVersion[]
  >([]);
  const [catalogFootprints, setCatalogFootprints] = useState<
    ProjectFootprintDefinitionVersion[]
  >([]);
  const [catalogComponentVersionId, setCatalogComponentVersionId] =
    useState("");
  const [catalogFootprintVersionId, setCatalogFootprintVersionId] =
    useState("");
  const [routeWidthMm, setRouteWidthMm] = useState("0.25");
  const [routeAngle, setRouteAngle] = useState<RouteAngle>("45");
  const [alternateRouteBend, setAlternateRouteBend] = useState(false);
  const [viaDiameterMm, setViaDiameterMm] = useState("0.6");
  const [viaDrillMm, setViaDrillMm] = useState("0.3");
  const [viewMode, setViewMode] = useState<ViewMode>("2d");
  const [zoom, setZoom] = useState(1);
  const [pan, setPan] = useState<PanOffset>({ x: 0, y: 0 });
  const [gridMm, setGridMm] = useState("0.1");
  const [showMobileProperties, setShowMobileProperties] = useState(false);
  const [commandPaletteOpen, setCommandPaletteOpen] = useState(false);
  const [packageUpgradeOpen, setPackageUpgradeOpen] = useState(false);
  const loadUpgradePackages = useCallback(() => clientApi.packageLibrary(boardId), [boardId]);
  const gridNm = Math.round(Number(gridMm) * NM_PER_MM);
  const activeGridNm = Number.isSafeInteger(gridNm) && gridNm >= 1_000 && gridNm <= 10_000_000 ? gridNm : 100_000;
  const [activeNetId, setActiveNetId] = useState<string | null>(null);
  const [hiddenLayerIds, setHiddenLayerIds] = useState<Set<string>>(
    () => new Set(),
  );
  const [activeCopperLayerId, setActiveCopperLayerId] = useState<string | null>(
    null,
  );
  const [selectedComponentId, setSelectedComponentId] = useState<string | null>(
    null,
  );
  const [selectedComponentIds, setSelectedComponentIds] = useState<Set<string>>(
    () => new Set(),
  );
  const [selectedBoardObject, setSelectedBoardObject] = useState<BoardObjectSelection | null>(null);
  const [objectQuery, setObjectQuery] = useState("");
  const [selectionBox, setSelectionBox] = useState<SelectionBox | null>(null);
  const [measurement, setMeasurement] = useState<SelectionBox | null>(null);
  const [pending, setPending] = useState<PcbOperation[]>([]);
  const [conflict, setConflict] = useState<DraftConflict | null>(null);
  const [resolvingConflict, setResolvingConflict] = useState(false);
  const [undo, setUndo] = useState<HistoryItem[]>([]);
  const [redo, setRedo] = useState<HistoryItem[]>([]);
  const [routeAnchor, setRouteAnchor] = useState<PointNm | null>(null);
  const [selectedOutlineVertex, setSelectedOutlineVertex] = useState<number | null>(null);
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const [commitRecoveryPending, setCommitRecoveryPending] = useState(false);
  const [autoSavePausedKey, setAutoSavePausedKey] = useState<string | null>(null);
  const [saveMode, setSaveMode] = useState<"auto" | "manual">("auto");
  const [resourceWarnings, setResourceWarnings] = useState<string[]>([]);
  const [newNet, setNewNet] = useState("");
  const [netQuery, setNetQuery] = useState("");
  const [netPage, setNetPage] = useState(0);
  const [issues, setIssues] = useState<ValidationIssue[]>([]);
  const [issueQuery, setIssueQuery] = useState("");
  const [issuePage, setIssuePage] = useState(0);
  const deferredNetQuery = useDeferredValue(netQuery.trim().toLocaleLowerCase());
  const deferredIssueQuery = useDeferredValue(issueQuery.trim().toLocaleLowerCase());
  const matchingNets = useMemo(() => envelope?.board.nets.filter(net => net.name.toLocaleLowerCase().includes(deferredNetQuery)) ?? [], [envelope?.board.nets, deferredNetQuery]);
  const matchingIssues = useMemo(() => issues.filter(issue => [issue.severity, issue.message_code, issue.human_message, ...(issue.entity_ids ?? [])].some(value => value.toLocaleLowerCase().includes(deferredIssueQuery))), [issues, deferredIssueQuery]);
  const [simulation, setSimulation] = useState<DcSimulationResult | null>(null);
  const [simulationState, setSimulationState] = useState<SimulationState>("idle");
  const [leftTab, setLeftTab] = useState<EditorPanelTab>("parts");
  const [assistantOverlay, setAssistantOverlay] = useState<{ revision: number; highlights: AssistantHighlight[] } | null>(null);
  const [validationState, setValidationState] = useState<"idle" | "valid" | "issues">("idle");
  const [previewRetryAt, setPreviewRetryAt] = useState(0);
  const [previewQueue] = useState(createLatestPreviewQueue);
  const [focusedPinId, setFocusedPinId] = useState<string | null>(null);
  const [pinFilter, setPinFilter] = useState("");
  function schedulePreviewRender() {
    if (previewFrameRef.current !== null) return;
    previewFrameRef.current = window.requestAnimationFrame(() => {
      previewFrameRef.current = null;
      renderCanvasRef.current?.();
    });
  }
  const activateEraser = useCallback(() => {
    componentDrag.current = null;
    selectionDrag.current = null;
    graphicStart.current = null;
    measureStart.current = null;
    setPreviewPoint(null);
    setSelectionBox(null);
    setMeasurement(null);
    setSelectedBoardObject(null);
    setViewMode("2d");
    setTool("erase");
    setError("");
  }, []);
  const dragComponent = envelope?.board.components.find(c => c.id === componentDrag.current?.id);
  const catalogPreviewFootprint = useMemo(() => {
    const entry = catalogFootprints.find(f => f.footprint_definition_version_id === catalogFootprintVersionId);
    return entry ? { ...entry.payload, id: entry.footprint_definition_version_id, name: entry.name, pads: entry.payload.pads.map(p => ({...p,id:p.pad_id,number:p.number,local_position:{x:p.x_nm,y:p.y_nm},size_x_nm:p.size_x_nm,size_y_nm:p.size_y_nm,drill_nm:p.drill_nm})) } : undefined;
  }, [catalogFootprints, catalogFootprintVersionId]);
  const previewFootprint = placeFromCatalog && !dragComponent ? catalogPreviewFootprint : envelope?.board.footprint_definitions.find(f => dragComponent ? f.id === dragComponent.footprint_id : f.name.startsWith(`${componentType}_`));
  const airwires = useMemo(() => envelope ? airwiresForBoard(envelope.board, envelope.connectivity) : [], [envelope]);
  const issueTargets = useMemo(() => envelope ? buildIssueTargets(envelope.board) : new Map<string, IssueTarget>(), [envelope]);
  const assistantEntities = useMemo<AssistantEntityInfo>(() => {
    const entities = new Map<string, { label: string; type: AssistantEntityType }>();
    if (!envelope) return entities;
    for (const item of envelope.board.components) entities.set(item.id, { label: item.reference, type: "component" });
    for (const item of envelope.board.nets) entities.set(item.id, { label: item.name, type: "net" });
    for (const item of envelope.board.traces) entities.set(item.id, { label: `trace ${item.id.slice(0, 8)}`, type: "trace" });
    for (const item of envelope.board.vias) entities.set(item.id, { label: `via ${item.id.slice(0, 8)}`, type: "via" });
    for (const item of envelope.board.terminals) entities.set(item.id, { label: `pad ${item.id.slice(0, 8)}`, type: "pad" });
    return entities;
  }, [envelope]);
  const objectMatches = useMemo(() => envelope ? searchBoardObjects(envelope.board, objectQuery) : [], [envelope, objectQuery]);
  const assistantSpiceBoard = useMemo(() => envelope && leftTab === "assistant" ? spiceBoardChoices(envelope.board) : null, [envelope, leftTab]);
  useEffect(() => {
    if (envelope && !outlineTextDirty) setOutlineVerticesText(JSON.stringify(envelope.board.outline.vertices, null, 2));
  }, [envelope, outlineTextDirty]);
  useEffect(() => { if (conflict) conflictDialogRef.current?.focus(); }, [conflict]);
  useEffect(() => {
    let live = true;
    void loadEditorResources({
      board: clientApi.board(boardId),
      components: clientApi.componentDefinitions(projectId),
      footprints: clientApi.footprintDefinitions(projectId),
      preferences: clientApi.preferences(),
    })
      .then(async ({ board: value, components, footprints, saveMode: accountSaveMode, gridNm, routeAngle: accountRouteAngle, warnings }) => {
        let draft = null;
        try {
          draft = await loadBoardDraft(boardId);
        } catch {
          warnings.push("Local drafts could not be read. The saved revision is shown; existing local edits may still be in this browser. Restore browser storage and reload before making changes.");
        }
        if (live) {
          const recoveredAttempt = draft?.operations.length ? validRecoveredCommitAttempt(draft.commitAttempt, draft.operations, draft.baseRevisionId) : null;
          const restored = draft?.operations.length
            ? { ...value, revision_id: draft.baseRevisionId, board: draft.board, connectivity: undefined }
            : value;
          draftBoardRef.current = restored.board;
          baseBoardRef.current = draft?.operations.length ? draft.baseBoard ?? null : value.board;
          commitAttemptRef.current = recoveredAttempt;
          setCommitRecoveryPending(Boolean(recoveredAttempt));
          recoveredLatestBoardRef.current = recoveredAttempt ? value : null;
          submittedOperationIdsRef.current = null;
          if (draft?.operations.length && draft.baseRevisionId !== value.revision_id && !recoveredAttempt)
            setConflict({ latest: value, overlappingIds: overlappingDraftChanges(draft.baseBoard ?? null, value.board, draft.operations) });
          setEnvelope(restored);
          setCatalogComponents(components);
          setCatalogFootprints(footprints);
          setSaveMode(accountSaveMode);
          setGridMm(String(gridNm / NM_PER_MM));
          setRouteAngle(accountRouteAngle);
          setResourceWarnings(warnings);
          setCatalogComponentVersionId(
            components[0]?.component_definition_version_id ?? "",
          );
          setCatalogFootprintVersionId(
            footprints[0]?.footprint_definition_version_id ?? "",
          );
          setPlaceFromCatalog(components.length > 0 && footprints.length > 0);
          setPending(draft?.operations ?? []);
          pendingRef.current = draft?.operations ?? [];
          // Keep the original base for an uncertain commit's recovered history.
          // History stays disabled until its exact request is acknowledged.
          const historyBase = recoveredAttempt ? draft?.baseBoard : draft?.baseRevisionId === value.revision_id ? value.board : null;
          setUndo(draft?.operations.length && historyBase
            ? [rebasedDraftHistory(historyBase, draft.board, draft.operations)]
            : []);
          setRedo([]);
          setActiveNetId(restored.board.nets[0]?.id ?? null);
          setActiveCopperLayerId(
            restored.board.layers.find(
              (layer) => layer.enabled && layer.kind.startsWith("copper"),
            )?.id ?? null,
          );
          setOutlineVerticesText(
            JSON.stringify(restored.board.outline.vertices, null, 2),
          );
        }
      })
      .catch((cause) => {
        if (live) {
          if (cause instanceof ClientApiError && cause.status === 401)
            router.replace("/auth");
          else
            setError(
              cause instanceof Error ? cause.message : "Unable to load board.",
            );
        }
      });
    return () => {
      live = false;
    };
  }, [boardId, projectId, router]);
  const boardLoaded = Boolean(envelope);
  useEffect(() => {
    if (!boardLoaded) return;
    let active = true;
    let requestNumber = 0;
    const refreshSaveMode = () => {
      const currentRequest = ++requestNumber;
      // No pending edit should autosave while the account setting is unverified.
      setSaveMode("manual");
      void clientApi.preferences().then(preferences => {
        if (!active || currentRequest !== requestNumber) return;
        const confirmed = confirmedSaveMode(preferences);
        setSaveMode(confirmed ?? "manual");
        setResourceWarnings(current => withSavePreferenceWarning(current, !confirmed));
      }).catch(cause => {
        if (!active || currentRequest !== requestNumber) return;
        if (cause instanceof ClientApiError && cause.status === 401) { router.replace("/auth"); return; }
        setResourceWarnings(current => withSavePreferenceWarning(current, true));
      });
    };
    const onStorage = (event: StorageEvent) => { if (event.key === PREFERENCES_INVALIDATION_KEY) refreshSaveMode(); };
    window.addEventListener("storage", onStorage);
    window.addEventListener("focus", refreshSaveMode);
    return () => {
      active = false;
      window.removeEventListener("storage", onStorage);
      window.removeEventListener("focus", refreshSaveMode);
    };
  }, [boardLoaded, router]);
  useEffect(() => {
    const backup = createCoalescedDraftBackup<BoardDraft>(snapshot => {
      if (!pendingRef.current.length ||
          pendingRef.current.map(operation => operation.operation_id).join(":") !== snapshot.operations.map(operation => operation.operation_id).join(":") ||
          (snapshot.baseBoard ?? null) !== baseBoardRef.current) return;
      void saveBoardDraft(boardId, { ...snapshot, commitAttempt: commitAttemptRef.current ?? undefined })
        .catch(() => setError("Local draft backup failed. Keep this tab open and save the board before reloading."));
    });
    draftBackupRef.current = backup;
    return () => {
      backup.flush();
      if (draftBackupRef.current === backup) draftBackupRef.current = null;
    };
  }, [boardId]);
  useEffect(() => {
    const backup = draftBackupRef.current;
    if (!backup) return;
    if (!envelope || !pending.length) { backup.cancel(); return; }
    backup.update({
      baseRevisionId: envelope.revision_id,
      baseBoard: baseBoardRef.current ?? undefined,
      board: envelope.board,
      operations: pending,
      commitAttempt: commitAttemptRef.current ?? undefined,
      savedAt: Date.now(),
    });
  }, [envelope, pending]);
  useEffect(() => {
    if (!envelope || pending.length === 0 || saving || conflict || saveMode !== "auto") return;
    const key = draftKey(envelope.revision_id, pending.map(operation => operation.operation_id));
    if (autoSavePausedKey === key) return;
    const unresolved = commitAttemptRef.current;
    const retryKey = unresolved ? draftKey(unresolved.baseRevisionId, unresolved.operations.map(operation => operation.operation_id)) : key;
    const delay = autoSaveRetryRef.current?.key === retryKey ? autoSaveRetryRef.current.delayMs : 2000;
    const timer = window.setTimeout(() => { void save(); }, delay);
    return () => window.clearTimeout(timer);
  // `save` intentionally stays out of dependencies: including its changing closure
  // would continually restart an idle debounce while the editor renders.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [envelope, pending, saving, conflict, saveMode, autoSavePausedKey]);
  useEffect(() => {
    if (!pending.length) return;
    const warn = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = ""; };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [pending.length]);
  useEffect(() => {
    if (!envelope || pending.length === 0 || pending.length > MAX_PREVIEW_OPERATIONS || conflict || saving || commitAttemptRef.current) return;
    const baseRevisionId = envelope.revision_id;
    const signature = pending.map(operation => operation.operation_id).join(":");
    const key = draftKey(baseRevisionId, pending.map(operation => operation.operation_id));
    const draftBaseBoard = baseBoardRef.current;
    let active = true;
    const timer = window.setTimeout(() => {
      previewQueue.submit(async () => {
        if (!active || !previewMatchesDraft(signature, pendingRef.current, draftBaseBoard, baseBoardRef.current)) return;
        try {
          const result = await clientApi.previewBoard(boardId, baseRevisionId, pending);
          if (!active || !previewMatchesDraft(signature, pendingRef.current, draftBaseBoard, baseBoardRef.current)) return;
          draftBoardRef.current = result.board;
          setEnvelope(current => current?.revision_id === baseRevisionId ? { ...current, board: result.board, connectivity: result.connectivity } : current);
          setIssues(result.issues);
          setValidationState(result.issues.length ? "issues" : "valid");
          setAutoSavePausedKey(hasCommitBlockingIssues(result.issues) ? key : current => current === key ? null : current);
          setError(current => current === PREVIEW_RATE_LIMIT_MESSAGE ? "" : current);
        } catch (cause) {
          if (!active || !previewMatchesDraft(signature, pendingRef.current, draftBaseBoard, baseBoardRef.current)) return;
          if (cause instanceof ClientApiError && cause.status === 429) {
            setPreviewRetryAt(current => Math.max(current, Date.now() + autoSaveRetryDelayMs(1, cause.retryAfter)));
            setError(PREVIEW_RATE_LIMIT_MESSAGE);
          } else if (cause instanceof ClientApiError && cause.status === 409) {
            try {
              const latest = await clientApi.board(boardId);
              if (!active || !previewMatchesDraft(signature, pendingRef.current, draftBaseBoard, baseBoardRef.current)) return;
              setConflict({ latest, overlappingIds: overlappingDraftChanges(baseBoardRef.current, latest.board, pendingRef.current) });
              setError("This board changed elsewhere. Review the draft conflict below.");
            } catch { if (active) setError("The board changed elsewhere, but its latest revision could not be loaded."); }
          } else {
            if (cause instanceof ClientApiError && isPermanentSaveFailure(cause.status)) setAutoSavePausedKey(key);
            setError(cause instanceof Error ? cause.message : "Unable to check the current draft.");
          }
        }
      });
    }, Math.max(180, previewRetryAt - Date.now()));
    return () => { active = false; window.clearTimeout(timer); previewQueue.clear(); };
  // Reconcile a command batch, not each replacement of its canonical board.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [boardId, envelope?.revision_id, pending, conflict, saving, previewQueue, previewRetryAt]);
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas || !envelope) return;
    const render = (time = performance.now()) =>
      draw(
        canvas,
        envelope.board,
        zoom,
        pan,
        activeGridNm,
        routeAnchor,
        routePreviewRef.current,
        { active: tool === "outline", selectedIndex: selectedOutlineVertex, vertices: outlinePreviewRef.current?.vertices ?? null, valid: outlinePreviewRef.current?.valid ?? true },
        activeNetId,
        selectedComponentIds,
        selectedBoardObject,
        selectionBox,
        measurement,
        issues,
        issueTargets,
        simulation,
        time / 1000,
        viewMode,
        hiddenLayerIds,
        airwires,
        envelope.connectivity?.zone_fills,
        zoneDraft,
        zoneKeepout,
        zoneHover.current,
        focusedPinId,
        previewPoint && previewFootprint && (tool === "place" || componentDrag.current) ? { point: previewPoint, footprint: previewFootprint, rotation: dragComponent?.rotation_degrees ?? 0 } : null,
        assistantOverlay?.revision === envelope.revision && !pending.length ? assistantOverlay.highlights : [],
      );
    renderCanvasRef.current = render;
    const observer = new ResizeObserver(() => render());
    observer.observe(canvas);
    render();
    let frame = 0;
    const animate = (time: number) => {
      render(time);
      frame = window.requestAnimationFrame(animate);
    };
    if (simulation?.status === "completed")
      frame = window.requestAnimationFrame(animate);
    return () => {
      observer.disconnect();
      window.cancelAnimationFrame(frame);
      if (renderCanvasRef.current === render) renderCanvasRef.current = null;
    };
  }, [
    envelope,
    zoom,
    pan,
    activeGridNm,
    routeAnchor,
    selectedOutlineVertex,
    activeNetId,
    selectedComponentIds,
    selectedBoardObject,
    previewPoint,
    previewFootprint,
    dragComponent,
    tool,
    selectionBox,
    measurement,
    issues,
    issueTargets,
    simulation,
    viewMode,
    hiddenLayerIds,
    airwires,
    zoneDraft,
    zoneKeepout,
    focusedPinId,
    assistantOverlay,
    pending.length,
  ]);
  useEffect(() => () => {
    if (previewFrameRef.current !== null) window.cancelAnimationFrame(previewFrameRef.current);
  }, []);
  useEffect(() => {
    if (tool !== "route" || !routeAnchor) {
      routePreviewRef.current = null;
      schedulePreviewRender();
    }
  }, [tool, routeAnchor]);
  useEffect(() => {
    routeStart.current = null;
    graphicStart.current = null;
    measureStart.current = null;
    routePreviewRef.current = null;
    setRouteAnchor(null);
    setMeasurement(null);
    schedulePreviewRender();
  }, [tool, activeNetId]);
  useEffect(() => {
    if (tool !== "outline") {
      outlineDrag.current = null;
      outlinePreviewRef.current = null;
      setSelectedOutlineVertex(null);
      schedulePreviewRender();
    }
  }, [tool]);
  useEffect(() => {
    if (tool !== "zone") {
      zoneHover.current = null;
      setZoneDraft(null);
      schedulePreviewRender();
    }
  }, [tool]);
  useEffect(() => {
    const move = (event: globalThis.PointerEvent) => {
      const drag = panDrag.current;
      if (drag)
        setPan({
          x: drag.pan.x + event.clientX - drag.clientX,
          y: drag.pan.y + event.clientY - drag.clientY,
        });
    };
    const end = () => {
      panDrag.current = null;
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", end);
    return () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", end);
    };
  }, []);
  useEffect(() => {
    const cancelTransientTool = (event: globalThis.KeyboardEvent) => {
      if (event.key !== "Escape" || commandPaletteOpen) return;
      componentDrag.current = null;
      setPreviewPoint(null);
      outlineDrag.current = null;
      outlinePreviewRef.current = null;
      if (tool === "zone") setError("Zone drawing cancelled; no zone was queued.");
      setTool("select");
      if (routeStart.current || graphicStart.current) {
        routeStart.current = null;
        graphicStart.current = null;
        setRouteAnchor(null);
        setError("Drawing finished. Committed waypoints remain in the draft.");
      } else if (measureStart.current || measurement) {
        measureStart.current = null;
        setMeasurement(null);
        setError("Measurement cleared.");
      }
    };
    window.addEventListener("keydown", cancelTransientTool);
    return () => window.removeEventListener("keydown", cancelTransientTool);
  }, [measurement, commandPaletteOpen, tool]);
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas || !envelope) return;
    const start = (event: globalThis.PointerEvent) => {
      if (event.button !== 1 && !event.altKey) return;
      event.preventDefault();
      event.stopPropagation();
      panDrag.current = { clientX: event.clientX, clientY: event.clientY, pan };
    };
    canvas.addEventListener("pointerdown", start, { capture: true });
    return () =>
      canvas.removeEventListener("pointerdown", start, { capture: true });
  }, [envelope, pan]);
  const stageLocalDraft = useCallback((baseRevisionId: string, board: CanonicalBoard, operations: PcbOperation[]) => {
    const backup = draftBackupRef.current;
    if (!backup) return;
    if (!operations.length) { backup.cancel(); return; }
    backup.update({
      baseRevisionId,
      baseBoard: baseBoardRef.current ?? undefined,
      board,
      operations,
      commitAttempt: commitAttemptRef.current ?? undefined,
      savedAt: Date.now(),
    });
  }, []);
  const enqueue = useCallback(
    (operation: PcbOperation | PcbOperation[], nextBoard: CanonicalBoard) => {
      if (!envelope || conflict) return;
      const operations = Array.isArray(operation) ? operation : [operation];
      setUndo((items) => [
        ...items,
        { board: envelope.board, operations: pending, forward: operations, inverse: inverseOperations(envelope.board, operations) },
      ]);
      setRedo([]);
      pendingRef.current = [...pendingRef.current, ...operations];
      draftBoardRef.current = nextBoard;
      stageLocalDraft(envelope.revision_id, nextBoard, pendingRef.current);
      setPending((items) => [...items, ...operations]);
      setEnvelope((current) =>
        current ? { ...current, board: nextBoard, connectivity: undefined } : current,
      );
      simulationRunRef.current += 1;
      setSimulation(null);
      setSimulationState("idle");
      setValidationState("idle");
      setIssues([]);
    },
    [envelope, pending, conflict, stageLocalDraft],
  );
  function addNet() {
    if (!envelope || !newNet.trim()) return;
    const id = uuid(),
      name = newNet.trim();
    if (
      envelope.board.nets.some(
        (net) => net.name.toLowerCase() === name.toLowerCase(),
      )
    ) {
      setError("A net with that name already exists.");
      return;
    }
    const operation: PcbOperation = {
      operation_id: uuid(),
      operation_version: 1,
      type: "create_net",
      payload: { net_id: id, name },
    };
    enqueue(operation, {
      ...envelope.board,
      nets: [...envelope.board.nets, { id, name, terminal_ids: [] }],
    });
    setActiveNetId(id);
    setNetQuery("");
    setNetPage(Math.floor(envelope.board.nets.length / EDITOR_LIST_PAGE_SIZE));
    setNewNet("");
    setError("");
  }
  function renameActiveNet(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!envelope || !activeNetId) return;
    const net = envelope.board.nets.find((item) => item.id === activeNetId),
      name = String(
        new FormData(event.currentTarget).get("net_name") ?? "",
      ).trim();
    if (!net || !name) return;
    if (
      envelope.board.nets.some(
        (item) =>
          item.id !== net.id && item.name.toLowerCase() === name.toLowerCase(),
      )
    ) {
      setError("A net with that name already exists.");
      return;
    }
    enqueue(
      {
        operation_id: uuid(),
        operation_version: 1,
        type: "rename_net",
        payload: { net_id: net.id, name },
      },
      {
        ...envelope.board,
        nets: envelope.board.nets.map((item) =>
          item.id === net.id ? { ...item, name } : item,
        ),
      },
    );
    setError(`Renamed net to ${name}.`);
  }
  function assignActiveNetClass(classId: string) {
    if (!envelope || !activeNetId) return;
    const assignedClassId = classId || null;
    enqueue(
      {
        operation_id: uuid(),
        operation_version: 1,
        type: "assign_net_class",
        payload: { net_id: activeNetId, class_id: assignedClassId },
      },
      {
        ...envelope.board,
        nets: envelope.board.nets.map((net) =>
          net.id === activeNetId ? { ...net, class_id: assignedClassId } : net,
        ),
      },
    );
  }
  function createNetClass(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!envelope) return;
    const form = new FormData(event.currentTarget),
      name = String(form.get("name") ?? "").trim(),
      track_width_nm = Math.round(
        Number(form.get("track_width_mm")) * NM_PER_MM,
      ),
      clearance_nm = Math.round(Number(form.get("clearance_mm")) * NM_PER_MM),
      via_diameter_nm = Math.round(
        Number(form.get("via_diameter_mm")) * NM_PER_MM,
      ),
      via_drill_nm = Math.round(Number(form.get("via_drill_mm")) * NM_PER_MM);
    if (
      !name ||
      name.length > 160 ||
      envelope.board.net_classes?.some(
        (item) => item.name.toLowerCase() === name.toLowerCase(),
      )
    ) {
      setError("Provide a unique net-class name.");
      return;
    }
    if (
      ![track_width_nm, clearance_nm, via_diameter_nm, via_drill_nm].every(
        Number.isSafeInteger,
      ) ||
      track_width_nm < 1 ||
      clearance_nm < 1 ||
      via_drill_nm < 1 ||
      via_drill_nm >= via_diameter_nm ||
      via_diameter_nm > 100_000_000
    ) {
      setError(
        "Use positive values, a drill smaller than diameter, and a diameter at most 100 mm.",
      );
      return;
    }
    const id = uuid(),
      netClass = {
        id,
        name,
        track_width_nm,
        clearance_nm,
        via_diameter_nm,
        via_drill_nm,
      };
    enqueue(
      {
        operation_id: uuid(),
        operation_version: 1,
        type: "create_net_class",
        payload: {
          net_class_id: id,
          name,
          track_width_nm,
          clearance_nm,
          via_diameter_nm,
          via_drill_nm,
        },
      },
      {
        ...envelope.board,
        net_classes: [...(envelope.board.net_classes ?? []), netClass],
      },
    );
    event.currentTarget.reset();
    setError(`Created ${name}.`);
  }
  function deleteNetClass(netClassId: string) {
    if (!envelope) return;
    const netClass = envelope.board.net_classes?.find(
      (item) => item.id === netClassId,
    );
    if (!netClass) return;
    if (envelope.board.nets.some((net) => net.class_id === netClassId)) {
      setError(`${netClass.name} is still assigned to a net.`);
      return;
    }
    enqueue(
      {
        operation_id: uuid(),
        operation_version: 1,
        type: "delete_net_class",
        payload: { net_class_id: netClassId },
      },
      {
        ...envelope.board,
        net_classes: (envelope.board.net_classes ?? []).filter(
          (item) => item.id !== netClassId,
        ),
      },
    );
    setError(`Deleted ${netClass.name}.`);
  }
  function deleteActiveNet() {
    if (!envelope || !activeNetId) return;
    const net = envelope.board.nets.find((item) => item.id === activeNetId);
    if (!net) return;
    if (netHasBoardReferences(envelope.board, net.id)) {
      setError(`${net.name} still has pad, copper, or zone references.`);
      return;
    }
    enqueue(
      {
        operation_id: uuid(),
        operation_version: 1,
        type: "delete_net",
        payload: { net_id: net.id },
      },
      {
        ...envelope.board,
        nets: envelope.board.nets.filter((item) => item.id !== net.id),
      },
    );
    setActiveNetId(
      envelope.board.nets.find((item) => item.id !== net.id)?.id ?? null,
    );
    setError(`Deleted ${net.name}.`);
  }
  function assignTerminalNet(terminalId: string, netId: string) {
    if (!envelope) return;
    const assignedNetId = netId || null;
    const terminals = envelope.board.terminals.map((item) =>
      item.id === terminalId ? { ...item, net_id: assignedNetId } : item,
    );
    enqueue(
      {
        operation_id: uuid(),
        operation_version: 1,
        type: "assign_pad_to_net",
        payload: { terminal_id: terminalId, net_id: assignedNetId },
      },
      {
        ...envelope.board,
        terminals,
        nets: envelope.board.nets.map((net) => ({
          ...net,
          terminal_ids: terminals
            .filter((terminal) => terminal.net_id === net.id)
            .map((terminal) => terminal.id),
        })),
      },
    );
  }
  function canvasPoint(event: { clientX: number; clientY: number }, mode: "grid" | "raw" = "grid") {
    if (!envelope || !canvasRef.current) return null;
    const rect = canvasRef.current.getBoundingClientRect(),
      bounds = boardSize(envelope.board),
      scale =
        Math.min(
          rect.width / Math.max(1, bounds.maxX - bounds.minX),
          rect.height / Math.max(1, bounds.maxY - bounds.minY),
        ) *
        0.8 *
        zoom,
      originX =
        (rect.width - (bounds.maxX - bounds.minX) * scale) / 2 -
        bounds.minX * scale +
        pan.x,
      originY =
        (rect.height - (bounds.maxY - bounds.minY) * scale) / 2 -
        bounds.minY * scale +
        pan.y;
    const raw = { x: (event.clientX - rect.left - originX) / scale, y: (event.clientY - rect.top - originY) / scale };
    if (mode === "raw") return { x: Math.round(raw.x), y: Math.round(raw.y) };
    if (tool === "route" && activeNetId && activeCopperLayerId) {
      const snapped = snapRoutePoint(envelope.board, raw, activeNetId, activeCopperLayerId, 10 / scale);
      if (snapped) return snapped;
    }
    return { x: Math.round(raw.x / activeGridNm) * activeGridNm, y: Math.round(raw.y / activeGridNm) * activeGridNm };
  }
  function queueCatalogPlacement(position: PointNm) {
    if (!envelope) return false;
    const component = catalogComponents.find(
        (item) =>
          item.component_definition_version_id === catalogComponentVersionId,
      ),
      footprint = catalogFootprints.find(
        (item) =>
          item.footprint_definition_version_id === catalogFootprintVersionId,
      );
    if (!component || !footprint) {
      setError("Choose both a project component and a footprint version.");
      return true;
    }
    const definitionId = component.component_definition_version_id,
      footprintId = footprint.footprint_definition_version_id,
      componentAvailable = envelope.board.component_definitions.some(item => item.id === definitionId),
      footprintAvailable = envelope.board.footprint_definitions.some(item => item.id === footprintId),
      alreadyAvailable = componentAvailable && footprintAvailable,
      prefix =
        component.payload.generic_type
          .replace(/[^A-Za-z]/g, "")
          .slice(0, 1)
          .toUpperCase() || "U",
      reference = nextReference(envelope.board, prefix),
      componentId = uuid(),
      terminalIds = Object.fromEntries(footprint.payload.pads.filter(pad => pad.plated !== false).map(pad => [pad.pad_id, uuid()]));
    const operations: PcbOperation[] = [
      ...(alreadyAvailable
        ? []
        : [
            {
              operation_id: uuid(),
              operation_version: 1 as const,
              type: "add_catalog_library_entry" as const,
              payload: {
                component_definition_version_id: definitionId,
                footprint_definition_version_id: footprintId,
              },
            },
          ]),
      {
        operation_id: uuid(),
        operation_version: 1 as const,
        type: "place_component" as const,
        payload: {
          component_id: componentId,
          definition_id: definitionId,
          footprint_id: footprintId,
          reference,
          position,
          rotation_degrees: 0,
          side: "top",
          value: component.name,
          terminal_ids: terminalIds,
        },
      },
    ];
    try {
      enqueue(operations, catalogPlacementBoard(envelope.board, component, footprint, { id: componentId, definition_id: definitionId, footprint_id: footprintId, reference, position, rotation_degrees: 0, side: "top", fitted: true, locked: false, value: component.name, properties: {}, definition_version: 1, footprint_version: 1 }, terminalIds));
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Unable to place component.");
      return true;
    }
    setError(`Queued ${component.name} v${component.version} as ${reference}.`);
    return true;
  }
  function queueOutlineVertices(vertices: PointNm[]) {
    if (!envelope) return false;
    const issue = outlineGeometryIssue(vertices, envelope.board.cutouts);
    if (issue) { setError(issue); return false; }
    setOutlineTextDirty(false);
    if (vertices.every((vertex, index) => vertex.x === envelope.board.outline.vertices[index]?.x && vertex.y === envelope.board.outline.vertices[index]?.y) && vertices.length === envelope.board.outline.vertices.length) return true;
    const operation: PcbOperation = {
      operation_id: uuid(),
      operation_version: 1,
      type: "edit_board_outline",
      payload: outlineOperationPayload(vertices, envelope.board.cutouts),
    };
    enqueue(operation, { ...envelope.board, outline: { vertices } });
    setOutlineVerticesText(JSON.stringify(vertices, null, 2));
    setError("Board outline queued for validation and save.");
    return true;
  }
  function queueOutline() {
    if (!envelope) return;
    try {
      const raw = JSON.parse(outlineVerticesText);
      if (!Array.isArray(raw) || raw.length < 3 || raw.length > 1_000)
        throw new Error("Use an array of 3 to 1,000 vertices.");
      const vertices = raw.map((point, index) => {
        if (
          !point ||
          typeof point !== "object" ||
          !Number.isSafeInteger(point.x) ||
          !Number.isSafeInteger(point.y)
        )
          throw new Error(
            `Vertex ${index + 1} must use integer nanometre x and y coordinates.`,
          );
        return { x: point.x, y: point.y };
      });
      queueOutlineVertices(vertices);
    } catch (cause) {
      setError(
        cause instanceof Error ? cause.message : "The outline is invalid.",
      );
    }
  }
  function deleteGraphic(graphicId: string) {
    if (!envelope) return;
    enqueue(
      { operation_id: uuid(), operation_version: 1, type: "delete_graphic", payload: { graphic_id: graphicId } },
      { ...envelope.board, graphics: (envelope.board.graphics ?? []).filter((graphic) => graphic.id !== graphicId) },
    );
    setError("Graphic queued for removal.");
  }
  function deleteTrack(trackId: string) {
    if (!envelope) return;
    enqueue(
      { operation_id: uuid(), operation_version: 1, type: "delete_track", payload: { track_id: trackId } },
      { ...envelope.board, traces: envelope.board.traces.filter((track) => track.id !== trackId) },
    );
    setError("Track queued for removal.");
  }
  function deleteVia(viaId: string) {
    if (!envelope) return;
    enqueue(
      { operation_id: uuid(), operation_version: 1, type: "delete_via", payload: { via_id: viaId } },
      { ...envelope.board, vias: envelope.board.vias.filter(via => via.id !== viaId) },
    );
    setError("Via queued for removal.");
  }
  function deleteZone(zoneId: string) {
    if (!envelope) return;
    enqueue(
      { operation_id: uuid(), operation_version: 1, type: "delete_zone", payload: { zone_id: zoneId } },
      { ...envelope.board, zones: (envelope.board.zones ?? []).filter(zone => zone.id !== zoneId) },
    );
    setError("Zone queued for removal.");
  }
  function startZone(zone?: NonNullable<CanonicalBoard["zones"]>[number]) {
    if (!envelope || conflict) return;
    const board = envelope.board;
    const copperLayers = enabledCopperLayers(board);
    const selectedLayer = copperLayers.find(layer => layer.id === activeCopperLayerId) ?? copperLayers[0];
    if (!selectedLayer) { setError("An enabled copper layer is required for a zone."); return; }
    setZoneDraft(zone
      ? { id: zone.id, outline: [...zone.outline.vertices], holes: zone.holes.map(hole => [...hole.vertices]), ring: "ready", currentHole: [] }
      : { id: null, outline: [], holes: [], ring: "outline", currentHole: [] });
    setZoneKeepout(zone?.keepout ?? false);
    setZoneLayerIds(zone ? [...zone.layer_ids] : [selectedLayer.id]);
    setHiddenLayerIds(current => new Set([...current].filter(id => !(zone?.layer_ids ?? [selectedLayer.id]).includes(id))));
    setZoneClearanceMm(String((zone?.clearance_nm ?? board.constraints.min_clearance_nm) / NM_PER_MM));
    setZoneThicknessMm(String((zone?.min_thickness_nm ?? board.constraints.min_trace_width_nm) / NM_PER_MM));
    setZonePriority(String(zone?.priority ?? 0));
    if (zone?.net_id) setActiveNetId(zone.net_id);
    setViewMode("2d");
    setTool("zone");
    setShowMobileProperties(true);
    setError(zone ? "Edit the zone polygon and properties, then queue the update." : "Click polygon vertices on the canvas, then finish the outline.");
  }
  function finishZoneRing() {
    if (!envelope || !zoneDraft) return;
    const holes = zoneDraft.ring === "hole" ? [...zoneDraft.holes, zoneDraft.currentHole] : zoneDraft.holes;
    const issue = zoneGeometryIssue(envelope.board, zoneDraft.outline, holes);
    if (issue) { setError(issue); return; }
    setZoneDraft({ ...zoneDraft, holes, currentHole: [], ring: "ready" });
    zoneHover.current = null;
    setError(zoneDraft.ring === "hole" ? "Hole finished. Add another or queue the zone." : "Outline finished. Add holes or queue the zone.");
  }
  function queueZone() {
    if (!envelope || !zoneDraft || zoneDraft.ring !== "ready" || conflict) return;
    const board = envelope.board;
    const issue = zoneGeometryIssue(board, zoneDraft.outline, zoneDraft.holes);
    if (issue) { setError(issue); return; }
    const copperIds = new Set(enabledCopperLayers(board).map(layer => layer.id));
    if (!zoneLayerIds.length || zoneLayerIds.some(id => !copperIds.has(id))) { setError("Select at least one enabled copper layer."); return; }
    if (!zoneKeepout && (!activeNetId || !board.nets.some(net => net.id === activeNetId))) { setError("Select a net for the copper zone."); return; }
    if (!zoneClearanceMm.trim() || !zoneThicknessMm.trim() || !zonePriority.trim()) { setError("Enter clearance, minimum thickness, and priority."); return; }
    const clearance_nm = Number(zoneClearanceMm) * NM_PER_MM;
    const min_thickness_nm = Number(zoneThicknessMm) * NM_PER_MM;
    const priority = Number(zonePriority);
    if (!Number.isSafeInteger(clearance_nm) || clearance_nm < 0 || !Number.isSafeInteger(min_thickness_nm) || min_thickness_nm <= 0 || !Number.isSafeInteger(priority)) {
      setError("Clearance and minimum thickness must be valid nanometre values; priority must be an integer.");
      return;
    }
    const zoneId = zoneDraft.id ?? uuid();
    const nextZone: NonNullable<CanonicalBoard["zones"]>[number] = {
      id: zoneId, net_id: zoneKeepout ? null : activeNetId, layer_ids: zoneLayerIds,
      outline: { vertices: zoneDraft.outline }, holes: zoneDraft.holes.map(vertices => ({ vertices })),
      clearance_nm, min_thickness_nm, priority, keepout: zoneKeepout,
    };
    const payload = { zone_id: zoneId, net_id: nextZone.net_id, layer_ids: zoneLayerIds, outline: zoneDraft.outline,
      holes: zoneDraft.holes, clearance_nm, min_thickness_nm, priority, keepout: zoneKeepout };
    const operations: PcbOperation[] = [
      ...(zoneDraft.id ? [{ operation_id: uuid(), operation_version: 1 as const, type: "delete_zone" as const, payload: { zone_id: zoneId } }] : []),
      { operation_id: uuid(), operation_version: 1, type: "add_zone", payload },
    ];
    enqueue(operations, { ...board, zones: [...(board.zones ?? []).filter(zone => zone.id !== zoneId), nextZone] });
    setSelectedBoardObject({ kind: "zone", id: zoneId });
    setZoneDraft(null);
    setTool("select");
    setError(zoneDraft.id ? "Zone update queued; preview will verify the new fill." : "Zone queued; preview will verify the new fill.");
  }
  function selectBoardObject(boardObject: BoardObjectSelection) {
    setSelectedBoardObject(boardObject);
    setSelectedComponentId(null);
    setSelectedComponentIds(new Set());
    setError(`Selected ${boardObject.kind}. Press Delete to remove it.`);
  }
  function focusBoardObject(result: BoardObjectSearchResult) {
    if (!envelope) return;
    const target = issueTargets.get(result.id);
    if (!target) return;
    componentDrag.current = null;
    setPreviewPoint(null);
    setSelectedBoardObject({ kind: result.kind, id: result.id });
    setSelectedComponentId(null);
    setSelectedComponentIds(new Set());
    setHiddenLayerIds(current => new Set([...current].filter(id => !target.layerIds.includes(id))));
    const copper = envelope.board.layers.find(layer => target.layerIds.includes(layer.id) && layer.enabled && layer.kind.startsWith("copper"));
    if (copper) setActiveCopperLayerId(copper.id);
    const rect = canvasRef.current?.getBoundingClientRect() ?? canvasWrapRef.current?.getBoundingClientRect();
    if (rect) {
      const bounds = boardSize(envelope.board);
      const scale = Math.min(rect.width / Math.max(1, bounds.maxX - bounds.minX), rect.height / Math.max(1, bounds.maxY - bounds.minY)) * 0.8 * zoom;
      setPan({ x: ((bounds.minX + bounds.maxX) / 2 - target.position.x) * scale, y: ((bounds.minY + bounds.maxY) / 2 - target.position.y) * scale });
    }
    setViewMode("2d");
    setTool("select");
    setShowMobileProperties(false);
    setError(`${result.label} selected. Press Delete to remove it, or choose Erase to click another object.`);
  }
  function hitCanvasBoardObject(event: PointerEvent<HTMLCanvasElement>): BoardObjectSelection | null {
    if (!envelope) return null;
    const rawPoint = canvasPoint(event, "raw");
    if (!rawPoint) return null;
    const rect = event.currentTarget.getBoundingClientRect(), bounds = boardSize(envelope.board);
    const scale = Math.min(rect.width / Math.max(1, bounds.maxX - bounds.minX), rect.height / Math.max(1, bounds.maxY - bounds.minY)) * 0.8 * zoom;
    return hitBoardObject(envelope.board, rawPoint, 8 / scale, hiddenLayerIds);
  }
  function pointerDown(event: PointerEvent<HTMLCanvasElement>) {
    if (event.button !== 0) return;
    event.currentTarget.focus();
    event.currentTarget.setPointerCapture(event.pointerId);
    if (!envelope) return;
    const point = canvasPoint(event);
    if (!point) return;
    if (tool === "erase") {
      const target = hitCanvasBoardObject(event);
      if (!target) { setError("No visible track, via, graphic, or zone edge at that point."); return; }
      if (target.kind === "track") deleteTrack(target.id);
      else if (target.kind === "via") deleteVia(target.id);
      else if (target.kind === "graphic") deleteGraphic(target.id);
      else deleteZone(target.id);
      setSelectedBoardObject(null);
      return;
    }
    if (tool === "outline") {
      const raw = canvasPoint(event, "raw");
      if (!raw) return;
      const rect = event.currentTarget.getBoundingClientRect(), bounds = boardSize(envelope.board);
      const scale = Math.min(rect.width / Math.max(1, bounds.maxX - bounds.minX), rect.height / Math.max(1, bounds.maxY - bounds.minY)) * 0.8 * zoom;
      const index = envelope.board.outline.vertices.findIndex(vertex => Math.hypot(vertex.x - raw.x, vertex.y - raw.y) <= 10 / scale);
      outlineDrag.current = index < 0 ? null : { index, origin: envelope.board.outline.vertices[index], current: envelope.board.outline.vertices[index] };
      setSelectedOutlineVertex(index < 0 ? null : index);
      setError(index < 0 ? "Select an outline handle to drag it." : `Vertex ${index + 1} selected. Drag to move; use the Geometry controls to insert or remove vertices.`);
      return;
    }
    if (tool === "measure") {
      if (!measureStart.current) {
        measureStart.current = point;
        setMeasurement(null);
        setError("Measurement: choose the end point.");
      } else {
        const start = measureStart.current;
        measureStart.current = null;
        setMeasurement({ start, end: point });
        setError(
          `Measured ${(Math.hypot(point.x - start.x, point.y - start.y) / NM_PER_MM).toFixed(3)} mm.`,
        );
      }
      return;
    }
    if (tool === "select") {
      const rawPoint = canvasPoint(event, "raw");
      if (!rawPoint) return;
      const boardObject = hitCanvasBoardObject(event);
      if (event.ctrlKey && boardObject) {
        componentDrag.current = null;
        setPreviewPoint(null);
        selectBoardObject(boardObject);
        return;
      }
      // A click that did not become a pointer drag leaves the component attached
      // to the cursor.  The next selector click is the explicit placement click.
      if (componentDrag.current) {
        const drag = componentDrag.current;
        moveComponent(drag.id, {
          x: Math.round((point.x - drag.offset.x) / activeGridNm) * activeGridNm,
          y: Math.round((point.y - drag.offset.y) / activeGridNm) * activeGridNm,
        });
        componentDrag.current = null;
        setPreviewPoint(null);
        return;
      }
      const selected = envelope.board.components.find(
        (item) => item.id === selectedComponentId,
      );
      if (event.shiftKey && selected) {
        if (selected.locked) {
          setError(`${selected.reference} is locked.`);
          return;
        }
        moveComponent(selected.id, point);
        setError(`Moved ${selected.reference}.`);
        return;
      }
      const closest = envelope.board.components.reduce<{
        id: string;
        distance: number;
      } | null>((best, component) => {
        const distance = Math.hypot(
          component.position.x - rawPoint.x,
          component.position.y - rawPoint.y,
        );
        return componentContains(envelope.board, component, rawPoint) && (!best || distance < best.distance)
          ? { id: component.id, distance }
          : best;
      }, null);
      if (closest) {
        setSelectedBoardObject(null);
        setPreviewPoint(null);
        const hit = envelope.board.components.find(c => c.id === closest.id)!;
        if (!hit.locked) componentDrag.current = {
          id: hit.id,
          offset: { x: point.x - hit.position.x, y: point.y - hit.position.y },
          origin: hit.position,
          moved: false,
        };
        setSelectedComponentId(closest.id);
        setSelectedComponentIds(new Set([closest.id]));
        setError(
          `Selected ${envelope.board.components.find((item) => item.id === closest.id)?.reference ?? "component"}. Drag to move, or click again to place; R rotates, F flips, Esc cancels.`,
        );
        return;
      }
      if (boardObject) {
        selectBoardObject(boardObject);
        return;
      }
      setSelectedBoardObject(null);
      selectionDrag.current = point;
      setSelectionBox({ start: point, end: point });
      setSelectedComponentId(null);
      setSelectedComponentIds(new Set());
      setError("Drag to box-select components.");
      return;
    }
    if (tool === "place") { placeAt(point); return; }
    continuePointerTool(point);
  }
  function moveComponent(id: string, position: PointNm) {
    if (!envelope) return;
    const component = envelope.board.components.find(c => c.id === id);
    if (!component || component.locked || (component.position.x === position.x && component.position.y === position.y)) return;
    enqueue({ operation_id: uuid(), operation_version: 1, type: "move_component", payload: { component_id: id, position } }, movedBoard(envelope.board, id, position));
    setError(`Moved ${component.reference}.`);
  }
  function placeAt(point: PointNm) {
    if (!envelope) return;
    if (placeFromCatalog) { queueCatalogPlacement(point); return; }
    {
      const definition = envelope.board.component_definitions.find(
        (item) => item.generic_type === componentType,
      );
      const footprint = envelope.board.footprint_definitions.find((item) =>
        item.name.startsWith(`${componentType}_`),
      );
      if (!definition || !footprint) {
        setError(`The trusted ${componentType} library entry is unavailable.`);
        return;
      }
      const componentId = uuid(),
        reference = nextReference(envelope.board, definition.reference_prefix ?? "U"),
        terminalIds = Object.fromEntries((footprint.pads ?? []).filter(pad => pad.plated !== false).map(pad => [pad.id, uuid()]));
      const operation: PcbOperation = {
        operation_id: uuid(),
        operation_version: 1,
        type: "place_component",
        payload: {
          component_id: componentId,
          definition_id: definition.id,
          footprint_id: footprint.id,
          reference,
          position: point,
          rotation_degrees: 0,
          side: "top",
          value: definition.default_value ?? definition.name ?? componentType,
          terminal_ids: terminalIds,
        },
      };
      try {
        enqueue(operation, placedBoard(envelope.board, { id: componentId, definition_id: definition.id, footprint_id: footprint.id, reference, position: point, rotation_degrees: 0, side: "top", locked: false, value: definition.default_value ?? definition.name ?? componentType, properties: {} }, terminalIds));
      } catch (cause) {
        setError(cause instanceof Error ? cause.message : "Unable to place component.");
      }
      return;
    }
  }
  const placeVia = useCallback((point: PointNm, targetLayerId?: string): boolean => {
    if (!envelope || conflict || !activeNetId) { setError("Select a net and resolve any draft conflict before placing a via."); return false; }
    const board = envelope.board;
    const copper = enabledCopperLayers(board);
    if (copper.length < 2 || (targetLayerId && !copper.some(layer => layer.id === targetLayerId))) {
      setError("A via requires at least two enabled copper layers.");
      return false;
    }
    if (targetLayerId && activeCopperLayerId && viaAtJunction(board, point, activeNetId, activeCopperLayerId, targetLayerId)) return true;
    const net = board.nets.find(item => item.id === activeNetId);
    if (!net) { setError("The selected net is unavailable."); return false; }
    const netClass = board.net_classes?.find(item => item.id === net.class_id);
    const diameter_nm = Math.round(Number(viaDiameterMm) * NM_PER_MM);
    const drill_nm = Math.round(Number(viaDrillMm) * NM_PER_MM);
    if (!Number.isSafeInteger(diameter_nm) || !Number.isSafeInteger(drill_nm) || drill_nm < 1 ||
      diameter_nm <= drill_nm || diameter_nm > 100_000_000 ||
      diameter_nm < Math.max(board.constraints.min_via_diameter_nm, netClass?.via_diameter_nm ?? 0) ||
      drill_nm < Math.max(board.constraints.min_drill_nm, netClass?.via_drill_nm ?? 0) ||
      (diameter_nm - drill_nm) / 2 < board.constraints.min_annular_ring_nm) {
      setError("Via dimensions must satisfy the board and net-class diameter, drill, and annular-ring rules.");
      return false;
    }
    if (!isViaUsable(board, point, diameter_nm)) { setError("Via must stay inside the board and respect edge clearance."); return false; }
    const start_layer_id = copper[0].id, end_layer_id = copper[copper.length - 1].id;
    const issue = viaClearanceIssue(board, point, activeNetId, diameter_nm, drill_nm, start_layer_id, end_layer_id);
    if (issue) { setError(issue); return false; }
    const via = { id: uuid(), net_id: activeNetId, position: point, diameter_nm, drill_nm, start_layer_id, end_layer_id, via_type: "through" as const };
    const { id: via_id, ...properties } = via;
    enqueue({ operation_id: uuid(), operation_version: 1, type: "add_via", payload: { ...properties, via_id } }, { ...board, vias: [...board.vias, via] });
    return true;
  }, [envelope, conflict, activeNetId, activeCopperLayerId, viaDiameterMm, viaDrillMm, enqueue]);

  const changeRoutingLayer = useCallback((layerId: string) => {
    if (!envelope || conflict) return;
    const layer = enabledCopperLayers(envelope.board).find(item => item.id === layerId);
    if (!layer || layer.id === activeCopperLayerId) return;
    const waypoint = tool === "route" ? routeStart.current : null;
    const existingTransition = waypoint && activeNetId && hasPlatedLayerTransition(envelope.board, waypoint, activeNetId, activeCopperLayerId ?? "", layer.id);
    if (waypoint && !existingTransition && !placeVia(waypoint, layer.id)) return;
    routePreviewRef.current = null;
    schedulePreviewRender();
    setActiveCopperLayerId(layer.id);
    setHiddenLayerIds(current => new Set([...current].filter(id => id !== layer.id)));
    setError(waypoint ? `${existingTransition ? "Existing plated pad or via connects the layers" : "Via connected at the last waypoint"}. Continue routing on ${layer.name}; Esc finishes.` : `Active routing layer: ${layer.name}.`);
  }, [envelope, conflict, activeCopperLayerId, activeNetId, tool, placeVia]);

  function continuePointerTool(point: PointNm) {
    if (!envelope || conflict) return;
    if (tool === "erase") return;
    if (tool === "zone") {
      if (!zoneDraft || zoneDraft.ring === "ready") { setError("Choose Edit outline or Draw hole before adding vertices."); return; }
      const ring = zoneDraft.ring === "hole" ? zoneDraft.currentHole : zoneDraft.outline;
      if (ring.some(vertex => vertex.x === point.x && vertex.y === point.y)) { setError("Choose a new vertex, then finish the polygon using the button."); return; }
      setZoneDraft(zoneDraft.ring === "hole" ? { ...zoneDraft, currentHole: [...ring, point] } : { ...zoneDraft, outline: [...ring, point] });
      setError(`${zoneDraft.ring === "hole" ? "Hole" : "Zone"} vertex ${ring.length + 1} added.`);
      return;
    }
    if (tool === "outline") { setError("Use the 2D canvas to edit outline vertices."); return; }
    if (tool === "measure") {
      if (!measureStart.current) { measureStart.current = point; setMeasurement(null); setError("Measurement: choose the end point."); }
      else { const start = measureStart.current; measureStart.current = null; setMeasurement({start,end:point}); setError(`Measured ${(Math.hypot(point.x-start.x,point.y-start.y)/NM_PER_MM).toFixed(3)} mm.`); }
      return;
    }
    if (tool === "graphic") {
      if (!graphicStart.current) {
        graphicStart.current = point;
        setRouteAnchor(point);
        setError("Graphic: choose the end point.");
        return;
      }
      const start = graphicStart.current;
      graphicStart.current = null;
      setRouteAnchor(null);
      const layer =
        envelope.board.layers.find(
          (item) => item.enabled && item.kind === "silkscreen",
        ) ?? envelope.board.layers.find((item) => item.id === activeCopperLayerId);
      if (!layer) {
        setError("No enabled layer is available for the graphic.");
        return;
      }
      const graphicId = uuid(), stroke_width_nm = 150_000;
      enqueue(
        {
          operation_id: uuid(), operation_version: 1, type: "add_graphic",
          payload: { graphic_id: graphicId, layer_id: layer.id, kind: "line", points: [start, point], stroke_width_nm },
        },
        { ...envelope.board, graphics: [...(envelope.board.graphics ?? []), { id: graphicId, layer_id: layer.id, kind: "line", points: [start, point], stroke_width_nm }] },
      );
      setError(`Silkscreen line queued on ${layer.name}.`);
      return;
    }
    if (!activeNetId) {
      setError("Create or select a net before routing.");
      return;
    }
    const copper = enabledCopperLayers(envelope.board);
    const net = envelope.board.nets.find(item => item.id === activeNetId);
    const netClass = envelope.board.net_classes?.find(item => item.id === net?.class_id);
    if (tool === "via") {
      if (placeVia(point)) setError("Via queued.");
      return;
    }
    if (!routeStart.current) {
      routeStart.current = point;
      setRouteAnchor(point);
      setError("Route started. Click waypoints; V changes layer at the last waypoint; Esc finishes.");
      return;
    }
    const start = routeStart.current;
    if (start.x === point.x && start.y === point.y) {
      setError("Choose a different end point to create a track.");
      return;
    }
    const layer =
      copper.find((item) => item.id === activeCopperLayerId) ?? copper[0];
    if (!layer) {
      setError("No enabled copper layer is available.");
      return;
    }
    const width_nm = Math.round(Number(routeWidthMm) * NM_PER_MM);
    if (
      !Number.isSafeInteger(width_nm) ||
      width_nm < 1 ||
      width_nm > 100_000_000 ||
      width_nm < Math.max(envelope.board.constraints.min_trace_width_nm, netClass?.track_width_nm ?? 0)
    ) {
      setError("Route width must satisfy the board and net-class minimums and stay at most 100 mm.");
      return;
    }
    const segments = routeSegments(start, point, routeAngle, alternateRouteBend);
    if (!segments.every((segment) => isCopperSegmentUsable(envelope.board, segment, width_nm))) {
      setError("Route must stay inside the board and respect copper-to-edge clearance.");
      return;
    }
    const routeIssue = routeClearanceIssue(envelope.board, segments, activeNetId, layer.id, width_nm);
    if (routeIssue) { setError(routeIssue); return; }
    const finished = isRouteJunction(envelope.board, point, activeNetId, layer.id);
    routeStart.current = finished ? null : point;
    routePreviewRef.current = null;
    setRouteAnchor(finished ? null : point);
    const operations = segments.map((segment) => {
        const trackId = uuid();
        return {
          operation_id: uuid(),
          operation_version: 1 as const,
          type: "add_track_segment" as const,
          payload: {
            track_id: trackId,
            net_id: activeNetId,
            layer_id: layer.id,
            width_nm,
            ...segment,
          },
        };
      }),
      traces = segments.map((segment, index) => ({
        id: String(operations[index].payload.track_id),
        net_id: activeNetId,
        layer_id: layer.id,
        width_nm,
        segments: [segment],
      }));
    enqueue(operations, {
      ...envelope.board,
      traces: [...envelope.board.traces, ...traces],
    });
    setError(finished ? "Route connected to existing copper." : "Waypoint added. Continue routing, press V for a via at this waypoint, or Esc to finish.");
  }
  function pointerMove(event: PointerEvent<HTMLCanvasElement>) {
    const point = canvasPoint(event);
    if (!point) return;
    if (tool === "zone" && zoneDraft?.ring !== "ready") {
      zoneHover.current = point;
      schedulePreviewRender();
      return;
    }
    if (tool === "outline" && outlineDrag.current && envelope) {
      const drag = outlineDrag.current;
      drag.current = point;
      const vertices = envelope.board.outline.vertices.map((vertex, index) => index === drag.index ? point : vertex);
      outlinePreviewRef.current = { vertices, valid: !outlineGeometryIssue(vertices, envelope.board.cutouts) };
      schedulePreviewRender();
      return;
    }
    if (componentDrag.current) {
      const drag = componentDrag.current;
      const preview = { x: Math.round((point.x-drag.offset.x)/activeGridNm)*activeGridNm, y: Math.round((point.y-drag.offset.y)/activeGridNm)*activeGridNm };
      drag.moved ||= preview.x !== drag.origin.x || preview.y !== drag.origin.y;
      setPreviewPoint(preview);
      return;
    }
    if (tool === "place") setPreviewPoint(point);
    if (tool === "route" && routeStart.current && envelope && activeNetId) {
      const segments = routeSegments(routeStart.current, point, routeAngle, alternateRouteBend);
      const net = envelope.board.nets.find(item => item.id === activeNetId);
      const netClass = envelope.board.net_classes?.find(item => item.id === net?.class_id);
      const widthNm = Math.round(Number(routeWidthMm) * NM_PER_MM);
      const layer = envelope.board.layers.find(item => item.id === activeCopperLayerId);
      const valid = (point.x !== routeStart.current.x || point.y !== routeStart.current.y) &&
        Number.isSafeInteger(widthNm) && widthNm >= Math.max(envelope.board.constraints.min_trace_width_nm, netClass?.track_width_nm ?? 0) &&
        widthNm <= 100_000_000 && !!layer &&
        segments.every(segment => isCopperSegmentUsable(envelope.board, segment, widthNm)) &&
        !routeClearanceIssue(envelope.board, segments, activeNetId, layer.id, widthNm);
      routePreviewRef.current = { segments, valid };
      schedulePreviewRender();
      return;
    }
    if (tool === "measure" && measureStart.current) {
      setMeasurement({ start: measureStart.current, end: point });
      return;
    }
    if (selectionDrag.current && tool === "select")
      setSelectionBox({ start: selectionDrag.current, end: point });
  }
  function pointerUp(event: PointerEvent<HTMLCanvasElement>) {
    if (event.currentTarget.hasPointerCapture(event.pointerId))
      event.currentTarget.releasePointerCapture(event.pointerId);
    if (tool === "outline" && outlineDrag.current && envelope) {
      const drag = outlineDrag.current;
      outlineDrag.current = null;
      outlinePreviewRef.current = null;
      schedulePreviewRender();
      if (drag.current.x !== drag.origin.x || drag.current.y !== drag.origin.y) {
        const vertices = envelope.board.outline.vertices.map((vertex, index) => index === drag.index ? drag.current : vertex);
        queueOutlineVertices(vertices);
      }
      return;
    }
    if (componentDrag.current) {
      const selectorBounds = componentsSelectorRef.current?.getBoundingClientRect();
      if (
        selectorBounds &&
        event.clientX >= selectorBounds.left &&
        event.clientX <= selectorBounds.right &&
        event.clientY >= selectorBounds.top &&
        event.clientY <= selectorBounds.bottom
      ) {
        componentDrag.current = null;
        setPreviewPoint(null);
        setError("Move cancelled in the Components selector.");
        return;
      }
      const point = canvasPoint(event);
      const drag = componentDrag.current;
      if (drag.moved && point) {
        moveComponent(drag.id, { x: Math.round((point.x-drag.offset.x)/activeGridNm)*activeGridNm, y: Math.round((point.y-drag.offset.y)/activeGridNm)*activeGridNm });
        componentDrag.current = null;
        setPreviewPoint(null);
      } else {
        setPreviewPoint(drag.origin);
        setError("Component attached to cursor. Click again to place; Esc cancels.");
      }
      return;
    }
    if (!selectionDrag.current || !envelope || tool !== "select") return;
    const start = selectionDrag.current,
      end = canvasPoint(event);
    selectionDrag.current = null;
    setSelectionBox(null);
    if (!end) return;
    const minX = Math.min(start.x, end.x),
      maxX = Math.max(start.x, end.x),
      minY = Math.min(start.y, end.y),
      maxY = Math.max(start.y, end.y);
    if (maxX - minX < 200_000 && maxY - minY < 200_000) return;
    const ids = envelope.board.components
      .filter(
        (component) =>
          component.position.x >= minX &&
          component.position.x <= maxX &&
          component.position.y >= minY &&
          component.position.y <= maxY,
      )
      .map((component) => component.id);
    setSelectedComponentIds(new Set(ids));
    setSelectedComponentId(ids[0] ?? null);
    setError(
      ids.length
        ? `Selected ${ids.length} component${ids.length === 1 ? "" : "s"}.`
        : "No components in selection.",
    );
  }
  const applySelectedComponentAction = useCallback((action: "rotate" | "flip" | "toggle-lock" | "delete") => {
    if (!envelope || conflict) return;
    const selectedIds = selectedComponentIds.size
      ? selectedComponentIds
      : selectedComponentId
        ? new Set([selectedComponentId])
        : new Set<string>();
    if (!selectedIds.size) return;
    const components = envelope.board.components.filter(component => selectedIds.has(component.id));
    if (!components.length) return;
    if (action !== "toggle-lock" && components.some(component => component.locked)) {
      setError("Unlock every selected component before transforming or deleting it.");
      return;
    }
    if (action === "rotate") {
      const operations = components.map(component => ({
        operation_id: uuid(), operation_version: 1 as const,
        type: "rotate_component" as const,
        payload: { component_id: component.id, rotation_degrees: (component.rotation_degrees + 90) % 360 },
      }));
      enqueue(operations, components.reduce((board, component) => transformedBoard(board, component.id, (component.rotation_degrees + 90) % 360, component.side), envelope.board));
    } else if (action === "flip") {
      const operations = components.map(component => ({
        operation_id: uuid(), operation_version: 1 as const,
        type: "flip_component" as const,
        payload: { component_id: component.id },
      }));
      enqueue(operations, components.reduce((board, component) => transformedBoard(board, component.id, component.rotation_degrees, component.side === "top" ? "bottom" : "top"), envelope.board));
    } else if (action === "toggle-lock") {
      const operations = components.map(component => ({
        operation_id: uuid(), operation_version: 1 as const,
        type: "set_component_locked" as const,
        payload: { component_id: component.id, locked: !component.locked },
      }));
      enqueue(operations, {
        ...envelope.board,
        components: envelope.board.components.map(component => selectedIds.has(component.id) ? { ...component, locked: !component.locked } : component),
      });
    } else {
      const operations = components.map(component => ({
        operation_id: uuid(), operation_version: 1 as const,
        type: "delete_component" as const,
        payload: { component_id: component.id },
      }));
      enqueue(operations, deletedBoard(envelope.board, selectedIds));
      setSelectedComponentId(null);
      setSelectedComponentIds(new Set());
    }
  }, [envelope, conflict, selectedComponentId, selectedComponentIds, enqueue]);
  const keyDown = useCallback(
    (event: globalThis.KeyboardEvent) => {
      if (!conflict && (event.metaKey || event.ctrlKey) && !event.altKey && event.key.toLowerCase() === "k") {
        event.preventDefault();
        if (!event.repeat) setCommandPaletteOpen(true);
        return;
      }
      const target = event.target;
      if (
        target instanceof HTMLElement &&
        (target.tagName === "INPUT" ||
          target.tagName === "TEXTAREA" ||
          target.tagName === "SELECT" ||
          target.isContentEditable)
      )
        return;
      if (
        event.key === "3" &&
        !event.metaKey &&
        !event.ctrlKey &&
        !event.altKey
      ) {
        event.preventDefault();
        setViewMode((mode) => (mode === "2d" ? "2_5d" : "2d"));
        if (tool === "erase" || tool === "zone") setTool("select");
        return;
      }
      if (!envelope || conflict || event.metaKey || event.ctrlKey || event.altKey) return;
      if (event.key.toLowerCase() === "e") {
        event.preventDefault();
        if (!event.repeat) {
          if (tool === "erase") { setTool("select"); setError(""); }
          else activateEraser();
        }
        return;
      }
      if (event.key === "[" || event.key === "]" || (event.key.toLowerCase() === "v" && tool === "route" && routeStart.current)) {
        const copper = enabledCopperLayers(envelope.board);
        if (!copper.length) return;
        event.preventDefault();
        const currentIndex = Math.max(
            0,
            copper.findIndex((layer) => layer.id === activeCopperLayerId),
          ),
          offset = event.key === "[" ? -1 : 1,
          layer =
            copper[(currentIndex + offset + copper.length) % copper.length];
        if (!event.repeat) changeRoutingLayer(layer.id);
        return;
      }
      if (tool !== "select") return;
      if ((event.key === "Delete" || event.key === "Backspace") && selectedBoardObject) {
        event.preventDefault();
        const { kind, id } = selectedBoardObject;
        if (kind === "track" && envelope.board.traces.some(item => item.id === id)) {
          enqueue({ operation_id: uuid(), operation_version: 1, type: "delete_track", payload: { track_id: id } }, { ...envelope.board, traces: envelope.board.traces.filter(item => item.id !== id) });
        } else if (kind === "via" && envelope.board.vias.some(item => item.id === id)) {
          enqueue({ operation_id: uuid(), operation_version: 1, type: "delete_via", payload: { via_id: id } }, { ...envelope.board, vias: envelope.board.vias.filter(item => item.id !== id) });
        } else if (kind === "graphic" && (envelope.board.graphics ?? []).some(item => item.id === id)) {
          enqueue({ operation_id: uuid(), operation_version: 1, type: "delete_graphic", payload: { graphic_id: id } }, { ...envelope.board, graphics: (envelope.board.graphics ?? []).filter(item => item.id !== id) });
        } else if (kind === "zone" && (envelope.board.zones ?? []).some(item => item.id === id)) {
          enqueue({ operation_id: uuid(), operation_version: 1, type: "delete_zone", payload: { zone_id: id } }, { ...envelope.board, zones: (envelope.board.zones ?? []).filter(item => item.id !== id) });
        }
        setSelectedBoardObject(null);
        setError(`${kind[0].toUpperCase()}${kind.slice(1)} queued for removal.`);
        return;
      }
      const key = event.key.toLowerCase();
      if (!["r", "f", "l", "delete", "backspace"].includes(key) || !(selectedComponentIds.size || selectedComponentId)) return;
      event.preventDefault();
      applySelectedComponentAction(key === "r" ? "rotate" : key === "f" ? "flip" : key === "l" ? "toggle-lock" : "delete");
    },
    [
      envelope,
      conflict,
      changeRoutingLayer,
      activeCopperLayerId,
      tool,
      selectedComponentId,
      selectedComponentIds,
      selectedBoardObject,
      enqueue,
      activateEraser,
      applySelectedComponentAction,
    ],
  );
  useEffect(() => {
    window.addEventListener("keydown", keyDown);
    return () => window.removeEventListener("keydown", keyDown);
  }, [keyDown]);
  function updateComponentProperties(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!envelope || !selectedComponentId) return;
    const component = envelope.board.components.find(
      (item) => item.id === selectedComponentId,
    );
    if (!component) return;
    const values = new FormData(event.currentTarget),
      value = String(values.get("value") ?? ""),
      manufacturer = String(values.get("manufacturer") ?? "").trim(),
      simulationModel = String(values.get("simulation_model") ?? "").trim(),
      dcValue = String(values.get("dc_value") ?? "").trim(),
      properties = { ...component.properties };
    if (manufacturer) properties.manufacturer = manufacturer;
    else delete properties.manufacturer;
    if (simulationModel) properties.simulation_model = simulationModel;
    else delete properties.simulation_model;
    if (dcValue) properties.dc_value = dcValue;
    else delete properties.dc_value;
    const operation: PcbOperation = {
      operation_id: uuid(),
      operation_version: 1,
      type: "update_component_properties",
      payload: { component_id: component.id, value, properties },
    };
    enqueue(operation, {
      ...envelope.board,
      components: envelope.board.components.map((item) =>
        item.id === component.id ? { ...item, value, properties } : item,
      ),
    });
    setError(`Updated ${component.reference}.`);
  }
  function focusIssue(issue: ValidationIssue) {
    if (!envelope) return;
    const target = resolveIssueTarget(issueTargets, issue);
    if (!target) { setError(`${issue.human_message} No board location is available for this finding.`); return; }
    routeStart.current = null;
    graphicStart.current = null;
    componentDrag.current = null;
    setRouteAnchor(null);
    setPreviewPoint(null);
    setShowMobileProperties(false);
    setSelectedComponentId(target.componentId ?? null);
    setSelectedComponentIds(new Set(target.componentId ? [target.componentId] : []));
    setSelectedBoardObject(target.object ?? null);
    setFocusedPinId(null);
    if (target.netId) setActiveNetId(target.netId);
    setHiddenLayerIds(current => new Set([...current].filter(id => !target.layerIds.includes(id))));
    const layer = envelope.board.layers.find(item => target.layerIds.includes(item.id) && item.enabled && item.kind.startsWith("copper"));
    if (layer) setActiveCopperLayerId(layer.id);
    const rect = canvasRef.current?.getBoundingClientRect() ?? canvasWrapRef.current?.getBoundingClientRect();
    if (rect) {
      const bounds = boardSize(envelope.board);
      const scale = Math.min(rect.width / Math.max(1, bounds.maxX - bounds.minX), rect.height / Math.max(1, bounds.maxY - bounds.minY)) * 0.8 * zoom;
      setPan({ x: ((bounds.minX + bounds.maxX) / 2 - target.position.x) * scale, y: ((bounds.minY + bounds.maxY) / 2 - target.position.y) * scale });
    }
    setViewMode("2d");
    setTool("select");
    setError(issue.human_message);
  }
  async function createLibraryComponent(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const values = new FormData(event.currentTarget),
      name = String(values.get("name") ?? "").trim(),
      genericType = String(values.get("generic_type") ?? "").trim();
    if (!name || !genericType) {
      setError("Provide both a component name and a type.");
      return;
    }
    try {
      const created = await clientApi.createComponentDefinition(projectId, {
        name,
        payload: {
          generic_type: genericType,
          pins: ["1", "2"].map((number) => ({
            pin_id: uuid(),
            number,
            electrical_type: "passive",
          })),
        },
      });
      setCatalogComponents((items) => [...items, created]);
      setCatalogComponentVersionId(created.component_definition_version_id);
      setPlaceFromCatalog(true);
      event.currentTarget.reset();
      setError(`Created ${created.name} v${created.version}.`);
    } catch (cause) {
      setError(
        cause instanceof Error
          ? cause.message
          : "Unable to create the library component.",
      );
    }
  }
  async function createLibraryFootprint(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const name = String(
      new FormData(event.currentTarget).get("name") ?? "",
    ).trim();
    if (!name) {
      setError("Provide a footprint name.");
      return;
    }
    try {
      const created = await clientApi.createFootprintDefinition(projectId, {
        name,
        payload: {
          name,
          pads: ["1", "2"].map((number, index) => ({
            pad_id: uuid(),
            number,
            x_nm: index ? 1_270_000 : -1_270_000,
            y_nm: 0,
            size_x_nm: 1_500_000,
            size_y_nm: 1_500_000,
            drill_nm: 800_000,
            copper_sides: ["top", "bottom"],
          })),
        },
      });
      setCatalogFootprints((items) => [...items, created]);
      setCatalogFootprintVersionId(created.footprint_definition_version_id);
      setPlaceFromCatalog(true);
      event.currentTarget.reset();
      setError(`Created ${created.name} v${created.version}.`);
    } catch (cause) {
      setError(
        cause instanceof Error
          ? cause.message
          : "Unable to create the library footprint.",
      );
    }
  }
  function undoEdit() {
    const item = undo.at(-1);
    if (!item || !envelope || saving || commitAttemptRef.current || conflict) return;
    routeStart.current = null;
    setRouteAnchor(null);
    const committedOrInFlight = needsCommittedUndo(item.committed, item.forward, submittedOperationIdsRef.current);
    const committedIds = new Set(item.committedForwardIds ?? (item.committed ? item.forward?.map(operation => operation.operation_id) : []));
    for (const operation of item.forward ?? []) {
      if (submittedOperationIdsRef.current?.has(operation.operation_id)) committedIds.add(operation.operation_id);
    }
    const split = splitForwardByCommit(item.forward ?? [], committedIds);
    const inverseTemplate = committedOrInFlight
      ? split.unsaved.length
        ? rebasedDraftHistory(item.board, baseBoardRef.current ?? envelope.board, split.committed).inverse
        : item.inverse
      : [];
    if (committedOrInFlight && !inverseTemplate) {
      setError("This edit cannot be reversed safely.");
      return;
    }
    const inverse = (inverseTemplate ?? []).map(operation => ({ ...operation, operation_id: uuid() }));
    setRedo((items) => [
      ...items,
      { ...item, committed: committedOrInFlight, committedForwardIds: [...committedIds], board: envelope.board, operations: pending, undoOperationIds: inverse.map(operation => operation.operation_id) },
    ]);
    setEnvelope({ ...envelope, board: item.board });
    draftBoardRef.current = item.board;
    simulationRunRef.current += 1;
    setSimulation(null);
    setSimulationState("idle");
    setValidationState("idle");
    setIssues([]);
    const unsavedIds = new Set(split.unsaved.map(operation => operation.operation_id));
    const nextPending = committedOrInFlight ? [...pending.filter(operation => !unsavedIds.has(operation.operation_id)), ...inverse] : item.operations;
    pendingRef.current = nextPending;
    stageLocalDraft(envelope.revision_id, item.board, nextPending);
    setPending(nextPending);
    if (!nextPending.length) void clearBoardDraft(boardId).catch(() => setError("The reversed edit could not be cleared from local draft storage. Keep this tab open and retry."));
    setUndo((items) => items.slice(0, -1));
  }
  function redoEdit() {
    const item = redo.at(-1);
    if (!item || !envelope || saving || commitAttemptRef.current || conflict) return;
    routeStart.current = null;
    setRouteAnchor(null);
    setUndo((items) => [
      ...items,
      { ...item, board: envelope.board, operations: pending },
    ]);
    setEnvelope({ ...envelope, board: item.board });
    draftBoardRef.current = item.board;
    simulationRunRef.current += 1;
    setSimulation(null);
    setSimulationState("idle");
    setValidationState("idle");
    setIssues([]);
    const queuedInverseIds = new Set(item.undoOperationIds ?? []);
    const inverseStillPending = queuedInverseIds.size > 0 && [...queuedInverseIds].every(id => pending.some(operation => operation.operation_id === id));
    const committedIds = new Set(item.committedForwardIds ?? (item.committed ? item.forward?.map(operation => operation.operation_id) : []));
    const unsavedForward = splitForwardByCommit(item.forward ?? [], committedIds).unsaved;
    const nextPending = item.committed
      ? inverseStillPending
        ? [...pending.filter(operation => !queuedInverseIds.has(operation.operation_id)), ...unsavedForward]
        : [...pending, ...(item.forward ?? []).map(operation => ({ ...operation, operation_id: uuid() }))]
      : item.operations;
    pendingRef.current = nextPending;
    stageLocalDraft(envelope.revision_id, item.board, nextPending);
    setPending(nextPending);
    if (!nextPending.length) void clearBoardDraft(boardId).catch(() => setError("The reversed edit could not be cleared from local draft storage. Keep this tab open and retry."));
    setRedo((items) => items.slice(0, -1));
  }
  async function save(): Promise<boolean> {
    if (conflict) { setError("Resolve the draft conflict before saving."); return false; }
    if (!envelope || saving) return false;
    const targetIds = new Set(pendingRef.current.map(operation => operation.operation_id));
    if (!targetIds.size && !commitAttemptRef.current) return true;
    setSaving(true);
    setError("");
    let baseRevisionId = envelope.revision_id;
    try {
      while (true) {
        const batch = targetOperations(pendingRef.current, targetIds, MAX_COMMIT_OPERATIONS, MAX_COMMIT_BODY_BYTES - COMMIT_ENVELOPE_BYTES);
        if (!batch.length && !commitAttemptRef.current) break;
        if (batch.length === 1 && new TextEncoder().encode(JSON.stringify(batch)).byteLength > MAX_COMMIT_BODY_BYTES - COMMIT_ENVELOPE_BYTES) {
          throw new Error("A single board edit exceeds the save request limit. Your local draft is intact; reduce that edit before retrying.");
        }
        const attempt = createOrReuseCommitAttempt(commitAttemptRef.current, baseRevisionId, batch, uuid);
        commitAttemptRef.current = attempt;
        submittedOperationIdsRef.current = new Set(attempt.operations.map(operation => operation.operation_id));
        try {
          await saveBoardDraft(boardId, {
            baseRevisionId: attempt.baseRevisionId,
            baseBoard: baseBoardRef.current ?? undefined,
            board: draftBoardRef.current ?? envelope.board,
            operations: pendingRef.current,
            commitAttempt: attempt,
            savedAt: Date.now(),
          });
        } catch {
          const warning = "Local commit recovery backup is unavailable. Keep this tab open until the board is saved.";
          setResourceWarnings(current => current.includes(warning) ? current : [...current, warning]);
        }
        const result = await clientApi.commitBoard(boardId, attempt.baseRevisionId, attempt.operations, attempt.id);
        commitAttemptRef.current = null;
        setCommitRecoveryPending(false);
        autoSaveRetryRef.current = null;
        setAutoSavePausedKey(null);
        baseBoardRef.current = result.board;
        baseRevisionId = result.revision_id;
        const savedIds = new Set(attempt.operations.map(operation => operation.operation_id));
        pendingRef.current = pendingAfterCommit(pendingRef.current, attempt);
        if (!pendingRef.current.length) draftBoardRef.current = result.board;
        else if (draftBoardRef.current) draftBoardRef.current = { ...draftBoardRef.current, revision: result.revision };
        setEnvelope(current => current ? {
          ...current,
          revision_id: result.revision_id,
          revision: result.revision,
          board: pendingRef.current.length ? { ...current.board, revision: result.revision } : result.board,
          connectivity: pendingRef.current.length ? undefined : result.connectivity,
        } : current);
        setPending(current => current.filter(operation => !savedIds.has(operation.operation_id)));
        if (!pendingRef.current.length) {
          setIssues(result.issues);
          setValidationState(result.issues.length ? "issues" : "valid");
        } else {
          setIssues([]);
          setValidationState("idle");
        }
        setUndo(items => items.map(item => {
          const newlyCommitted = item.forward?.filter(operation => savedIds.has(operation.operation_id)).map(operation => operation.operation_id) ?? [];
          return {
            ...item,
            committed: item.committed || hasCommittedForward(item.forward, savedIds),
            committedForwardIds: newlyCommitted.length ? [...new Set([...(item.committedForwardIds ?? []), ...newlyCommitted])] : item.committedForwardIds,
          };
        }));
        if (!pendingRef.current.length) void clearBoardDraft(boardId).catch(() => setError("Board saved, but its old local draft could not be cleared. Retry when storage is available."));
        const recoveredLatest = recoveredLatestBoardRef.current;
        if (!pendingRef.current.length && recoveredLatest && recoveredLatest.revision > result.revision) {
          baseBoardRef.current = recoveredLatest.board;
          draftBoardRef.current = recoveredLatest.board;
          setEnvelope(recoveredLatest);
          setRedo([]);
          setIssues([]);
          setValidationState("idle");
          const history = undo.at(-1);
          if (history?.forward?.length) {
            const historyKey = history.forward.map(operation => operation.operation_id).join(":");
            const replaceRecoveredBase = (board: CanonicalBoard | null) => setUndo(items => items.flatMap(item =>
              item.forward?.map(operation => operation.operation_id).join(":") === historyKey
                ? board ? [{ ...item, board, operations: [] }] : []
                : [item],
            ));
            try {
              // Undo must preserve unrelated changes saved by another session.
              // Never replay an older snapshot over an overlapping change.
              if (!history.inverse || history.inverse.length > MAX_PREVIEW_OPERATIONS || overlappingDraftChanges(result.board, recoveredLatest.board, history.inverse).length) {
                throw new Error("The recovered edit overlaps newer saved changes.");
              }
              const inverse = history.inverse.map(operation => ({ ...operation, operation_id: uuid() }));
              const reverted = inverse.length ? await clientApi.previewBoard(boardId, recoveredLatest.revision_id, inverse) : null;
              replaceRecoveredBase(reverted?.board ?? recoveredLatest.board);
            } catch {
              replaceRecoveredBase(null);
              const warning = "The save was confirmed and newer changes were loaded. Earlier Undo history could not be safely restored against those changes.";
              setResourceWarnings(current => current.includes(warning) ? current : [...current, warning]);
            }
          }
        }
        recoveredLatestBoardRef.current = null;
      }
      return pendingRef.current.length === 0;
    } catch (cause) {
      const attempt = commitAttemptRef.current;
      const retryKey = attempt ? draftKey(attempt.baseRevisionId, attempt.operations.map(operation => operation.operation_id)) : draftKey(baseRevisionId, pendingRef.current.map(operation => operation.operation_id));
      if (cause instanceof ClientApiError && isPermanentSaveFailure(cause.status)) {
        commitAttemptRef.current = null;
        recoveredLatestBoardRef.current = null;
        submittedOperationIdsRef.current = null;
        setAutoSavePausedKey(draftKey(baseRevisionId, pendingRef.current.map(operation => operation.operation_id)));
      } else if (!(cause instanceof ClientApiError && cause.status === 409)) {
        const failures = autoSaveRetryRef.current?.key === retryKey ? autoSaveRetryRef.current.failures + 1 : 1;
        autoSaveRetryRef.current = { key: retryKey, failures, delayMs: autoSaveRetryDelayMs(failures, cause instanceof ClientApiError ? cause.retryAfter : null) };
      }
      if (cause instanceof ClientApiError && cause.status === 409) {
        commitAttemptRef.current = null;
        recoveredLatestBoardRef.current = null;
        submittedOperationIdsRef.current = null;
        try {
          const latest = await clientApi.board(boardId);
          setConflict({ latest, overlappingIds: overlappingDraftChanges(baseBoardRef.current, latest.board, pendingRef.current) });
        } catch { /* Keep the local draft; the user can retry loading the latest revision. */ }
      }
      setCommitRecoveryPending(Boolean(commitAttemptRef.current));
      if (!commitAttemptRef.current && pendingRef.current.length) {
        try {
          await saveBoardDraft(boardId, {
            baseRevisionId,
            baseBoard: baseBoardRef.current ?? undefined,
            board: draftBoardRef.current ?? envelope.board,
            operations: pendingRef.current,
            savedAt: Date.now(),
          });
        } catch {
          setResourceWarnings(current => current.includes("The remaining local draft could not be backed up. Keep this tab open until storage is available.")
            ? current
            : [...current, "The remaining local draft could not be backed up. Keep this tab open until storage is available."]);
        }
      }
      const failureMessage = cause instanceof ClientApiError && cause.status === 409
          ? "This board changed elsewhere. Review the draft conflict below."
          : cause instanceof Error
            ? cause.message
            : "Unable to save board.";
      const remainingIds = new Set(pendingRef.current.map(operation => operation.operation_id));
      const savedCount = [...targetIds].filter(id => !remainingIds.has(id)).length;
      setError(savedCount ? `${savedCount} of ${targetIds.size} edits were saved; ${targetIds.size - savedCount} remain local. ${failureMessage}` : failureMessage);
      return false;
    } finally {
      setSaving(false);
    }
  }
  async function rebaseDraft() {
    if (!conflict || !envelope || resolvingConflict) return;
    if (pendingRef.current.length > MAX_PREVIEW_OPERATIONS) {
      setError(`This draft exceeds the ${MAX_PREVIEW_OPERATIONS.toLocaleString()}-operation rebase limit. Download it before resolving the conflict; no edits have been discarded.`);
      return;
    }
    setResolvingConflict(true);
    setError("");
    try {
      const latest = conflict.latest;
      const batch = pendingRef.current;
      const result = await clientApi.previewBoard(boardId, latest.revision_id, batch);
      await saveBoardDraft(boardId, { baseRevisionId: latest.revision_id, baseBoard: latest.board, board: result.board, operations: batch, savedAt: Date.now() });
      baseBoardRef.current = latest.board;
      draftBoardRef.current = result.board;
      commitAttemptRef.current = null;
      setCommitRecoveryPending(false);
      recoveredLatestBoardRef.current = null;
      submittedOperationIdsRef.current = null;
      setEnvelope({ ...latest, board: result.board, connectivity: result.connectivity });
      // Old history snapshots refer to the stale revision. The replay itself is
      // one reversible local edit against the confirmed latest board.
      setUndo([rebasedDraftHistory(latest.board, result.board, batch)]);
      setRedo([]);
      setIssues(result.issues);
      setValidationState(result.issues.length ? "issues" : "valid");
      setConflict(null);
      setError("Draft applied to the latest revision as one undo step. Review and save when ready.");
    } catch (cause) {
      if (cause instanceof ClientApiError && cause.status === 409) {
        try {
          const latest = await clientApi.board(boardId);
          setConflict({ latest, overlappingIds: overlappingDraftChanges(baseBoardRef.current, latest.board, pendingRef.current), message: "The board changed again. Review the newer revision before retrying." });
        } catch { setError("Unable to load the latest board revision. Your draft is still intact."); }
      } else setConflict(current => current ? { ...current, message: cause instanceof Error ? cause.message : "The draft could not be applied. It remains intact." } : current);
    } finally { setResolvingConflict(false); }
  }
  function downloadDraft() {
    if (!envelope) return;
    const draft = { baseRevisionId: envelope.revision_id, baseBoard: baseBoardRef.current, board: envelope.board, operations: pendingRef.current, commitAttempt: commitAttemptRef.current, savedAt: Date.now() };
    const url = URL.createObjectURL(new Blob([JSON.stringify(draft, null, 2)], { type: "application/json" }));
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = `pcb-draft-${boardId}.json`;
    anchor.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
  }
  async function discardConflictedDraft() {
    if (!conflict || resolvingConflict || !window.confirm("Discard your local board draft and load the latest saved revision? This cannot be undone.")) return;
    setResolvingConflict(true);
    try {
      await clearBoardDraft(boardId);
      pendingRef.current = [];
      baseBoardRef.current = conflict.latest.board;
      draftBoardRef.current = conflict.latest.board;
      commitAttemptRef.current = null;
      setCommitRecoveryPending(false);
      recoveredLatestBoardRef.current = null;
      submittedOperationIdsRef.current = null;
      setPending([]);
      setUndo([]);
      setRedo([]);
      setEnvelope(conflict.latest);
      setConflict(null);
      setIssues([]);
      setValidationState("idle");
      setError("Loaded the latest saved revision.");
    } catch { setError("Unable to clear the local draft. It remains intact."); }
    finally { setResolvingConflict(false); }
  }
  async function validate() {
    try {
      if (!envelope) return;
      if (pendingRef.current.length > MAX_PREVIEW_OPERATIONS) {
        setError(`This draft exceeds the ${MAX_PREVIEW_OPERATIONS.toLocaleString()}-operation live-validation limit. Save it in batches to resume validation.`);
        return;
      }
      const signature = pendingRef.current.map(operation => operation.operation_id).join(":");
      const violations = pendingRef.current.length
        ? (await clientApi.previewBoard(boardId, envelope.revision_id, pendingRef.current)).issues
        : await clientApi.validateBoard(boardId).then(async run => (await clientApi.validationRun(run.validation_run_id)).violations);
      if (pendingRef.current.map(operation => operation.operation_id).join(":") !== signature) return;
      setIssues(violations);
      setValidationState(violations.length ? "issues" : "valid");
      setError(
        violations.length
          ? `${violations.length} validation issue(s) found.`
          : "Validation passed.",
      );
    } catch (cause) {
      setValidationState("idle");
      setError(
        cause instanceof Error ? cause.message : "Unable to validate board.",
      );
    }
  }
  async function runDcSimulation() {
    if (saving) return;
    if (pending.length && !(await save())) return;
    const runId = simulationRunRef.current + 1;
    simulationRunRef.current = runId;
    setSimulationState("running");
    setSimulation(null);
    try {
      const result = await clientApi.simulateDc(boardId);
      if (simulationRunRef.current !== runId) return;
      setSimulation(result);
      setSimulationState(result.status);
      const errors = result.diagnostics.filter((item) => item.severity === "error");
      setError(
        result.status === "completed"
          ? `DC operating point complete: ${result.nodes.length} nodes, ${result.branches.length} measured branches.`
          : `${errors.length || result.diagnostics.length} simulation problem(s) need attention.`,
      );
    } catch (cause) {
      if (simulationRunRef.current !== runId) return;
      setSimulationState("failed");
      setError(cause instanceof Error ? cause.message : "Unable to run DC analysis.");
    }
  }
  function wheel(event: WheelEvent<HTMLCanvasElement>) {
    event.preventDefault();
    const rect = event.currentTarget.getBoundingClientRect();
    const next = Math.min(5, Math.max(0.25, zoom * (event.deltaY < 0 ? 1.1 : 1 / 1.1)));
    const ratio = next / zoom;
    const anchorX = event.clientX - rect.left - rect.width / 2;
    const anchorY = event.clientY - rect.top - rect.height / 2;
    setPan(current => ({ x: anchorX - (anchorX - current.x) * ratio, y: anchorY - (anchorY - current.y) * ratio }));
    setZoom(next);
  }
  function changeZoom(factor: number) {
    const next = Math.min(5, Math.max(0.25, zoom * factor));
    const ratio = next / zoom;
    setPan(current => ({ x: current.x * ratio, y: current.y * ratio }));
    setZoom(next);
  }
  function fitBoard() {
    setZoom(1);
    setPan({ x: 0, y: 0 });
  }
  function assistantSelectedIds(): string[] {
    const ids = [...selectedComponentIds];
    if (selectedBoardObject) ids.push(selectedBoardObject.id);
    if (!ids.length && activeNetId) ids.push(activeNetId);
    return [...new Set(ids)].slice(0, 100);
  }
  function selectEditorPanel(tab: EditorPanelTab) {
    setLeftTab(tab);
    if (tab === "assistant") {
      componentDrag.current = null;
      routeStart.current = null;
      graphicStart.current = null;
      setPreviewPoint(null);
      setRouteAnchor(null);
      setTool("select");
      setError("");
    }
  }
  async function prepareAssistantContext(): Promise<AssistantContext> {
    if (!envelope || saving || conflict) throw new Error("Finish saving or resolving the board before asking the assistant.");
    const selected = assistantSelectedIds();
    if (pendingRef.current.length && !(await save())) throw new Error("The board could not be saved. Resolve the save problem before asking.");
    const board = baseBoardRef.current ?? envelope.board;
    const rect = canvasRef.current?.getBoundingClientRect();
    let viewport_um: AssistantContext["viewport_um"] = null;
    if (rect && rect.width > 0 && rect.height > 0 && viewMode === "2d") {
      const bounds = boardSize(board);
      const scale = Math.min(rect.width / Math.max(1, bounds.maxX - bounds.minX), rect.height / Math.max(1, bounds.maxY - bounds.minY)) * 0.8 * zoom;
      const originX = (rect.width - (bounds.maxX - bounds.minX) * scale) / 2 - bounds.minX * scale + pan.x;
      const originY = (rect.height - (bounds.maxY - bounds.minY) * scale) / 2 - bounds.minY * scale + pan.y;
      viewport_um = [Math.floor(-originX / scale / 1000), Math.floor(-originY / scale / 1000), Math.ceil((rect.width - originX) / scale / 1000), Math.ceil((rect.height - originY) / scale / 1000)];
    }
    return { revision: board.revision, selected, viewport_um };
  }
  function focusAssistantEntity(type: AssistantEntityType, id: string, revision: number) {
    if (!envelope || revision !== envelope.revision || pendingRef.current.length) { setError("This assistant action belongs to an earlier board state. Ask again after saving."); return; }
    if (type === "net" && envelope.board.nets.some(item => item.id === id)) {
      setActiveNetId(id);
      if (!issueTargets.has(id)) { setError("Net selected; it has no placed board location."); return; }
    }
    if (!issueTargets.has(id)) { setError("This assistant reference has no current board location."); return; }
    focusIssue({ human_message: "Focused assistant reference.", severity: "info", message_code: "assistant_focus", entity_ids: [id] });
    if (type === "pad") setFocusedPinId(envelope.board.terminals.find(item => item.id === id)?.pin_id ?? null);
  }
  function highlightAssistantEntities(highlights: AssistantHighlight[], revision: number) {
    if (!envelope || revision !== envelope.revision || pendingRef.current.length) return;
    const resolved = highlights.filter(item => issueTargets.has(item.id));
    const layers = new Set(resolved.flatMap(item => issueTargets.get(item.id)?.layerIds ?? []));
    setHiddenLayerIds(current => new Set([...current].filter(id => !layers.has(id))));
    setAssistantOverlay({ revision, highlights: resolved });
    setViewMode("2d");
  }
  async function refreshAssistantBoard() {
    const latest = await clientApi.board(boardId);
    if (pendingRef.current.length || commitAttemptRef.current) {
      setConflict({ latest, overlappingIds: overlappingDraftChanges(baseBoardRef.current, latest.board, pendingRef.current) });
      return;
    }
    baseBoardRef.current = latest.board;
    draftBoardRef.current = latest.board;
    setEnvelope(latest);
    setAssistantOverlay(null);
    setIssues([]); setValidationState("idle");
    setSimulation(null); setSimulationState("idle");
  }
  function confirmLeave() {
    return pendingRef.current.length === 0 || window.confirm("This board has unsaved edits. Leave the editor and keep the browser draft?");
  }
  function runEditorCommand(id: EditorCommandId) {
    switch (id) {
      case "tool.select": setTool("select"); break;
      case "tool.place": setTool("place"); break;
      case "tool.route": setTool("route"); break;
      case "tool.erase": activateEraser(); break;
      case "tool.via": setTool("via"); break;
      case "tool.zone": startZone(); break;
      case "tool.outline": setViewMode("2d"); setTool("outline"); setLeftTab("board"); break;
      case "tool.measure": setMeasurement(null); setTool("measure"); break;
      case "board.save": void save(); break;
      case "board.validate": void validate(); break;
      case "history.undo": undoEdit(); break;
      case "history.redo": redoEdit(); break;
      case "view.toggle3D": setViewMode(mode => mode === "2d" ? "2_5d" : "2d"); if (tool === "erase" || tool === "zone") setTool("select"); break;
      case "view.fit": fitBoard(); break;
      case "view.zoomIn": changeZoom(1.25); break;
      case "view.zoomOut": changeZoom(1 / 1.25); break;
      default: { const unreachable: never = id; throw new Error(`Unknown command ${unreachable}`); }
    }
  }
  if (!envelope)
    return (
      <main className="pcb-loading">
        {error ? <div role="alert"><h1>Board unavailable</h1><p>{error}</p></div> : <p role="status">Loading board…</p>}
      </main>
    );
  const netResults = pagedResults(matchingNets, netPage);
  const issueResults = pagedResults(matchingIssues, issuePage);
  const activeLayer = envelope.board.layers.find(
    (layer) => layer.id === activeCopperLayerId,
  );
  const activeNet =
    envelope.board.nets.find((net) => net.id === activeNetId) ?? null;
  const selectedComponent =
    envelope.board.components.find(
      (component) => component.id === selectedComponentId,
    ) ?? null;
  const selectedTrack = selectedBoardObject?.kind === "track" ? envelope.board.traces.find(item => item.id === selectedBoardObject.id) : undefined;
  const selectedVia = selectedBoardObject?.kind === "via" ? envelope.board.vias.find(item => item.id === selectedBoardObject.id) : undefined;
  const selectedGraphic = selectedBoardObject?.kind === "graphic" ? (envelope.board.graphics ?? []).find(item => item.id === selectedBoardObject.id) : undefined;
  const selectedZone = selectedBoardObject?.kind === "zone" ? (envelope.board.zones ?? []).find(item => item.id === selectedBoardObject.id) : undefined;
  const autoSavePaused = saveMode === "auto" && pending.length > 0 && autoSavePausedKey === draftKey(envelope.revision_id, pending.map(operation => operation.operation_id));
  const selectedObjectNet = selectedTrack?.net_id ?? selectedVia?.net_id ?? selectedZone?.net_id;
  const selectedDefinition = selectedComponent
    ? envelope.board.component_definitions.find((definition) => definition.id === selectedComponent.definition_id)
    : undefined;
  const selectedPins = (selectedDefinition?.pins ?? []).filter((pin) => {
    const query = pinFilter.trim().toLocaleLowerCase();
    return !query || [pin.number, pin.name, ...(pin.aliases ?? []), ...(pin.capabilities ?? []), pin.electrical_type].filter(Boolean).some((value) => value!.toLocaleLowerCase().includes(query));
  });
  const selectedFootprint = selectedComponent ? envelope.board.footprint_definitions.find(footprint => footprint.id === selectedComponent.footprint_id) : undefined;
  const importReport = envelope.import_report;
  const fidelityWarnings = importReport?.fidelity_warnings ?? [];
  const boundCommands = editorCommands.map(command => ({
    ...command,
    enabled: !conflict && !saving && (
      command.id === "board.save" ? pending.length > 0 :
      command.id === "history.undo" ? !commitRecoveryPending && undo.length > 0 :
      command.id === "history.redo" ? !commitRecoveryPending && redo.length > 0 :
      command.id === "view.zoomIn" ? zoom < 5 :
      command.id === "view.zoomOut" ? zoom > 0.25 : true
    ),
    run: () => runEditorCommand(command.id),
  }));
  return (
    <main className="pcb-editor" data-properties-open={showMobileProperties} data-assistant-open={leftTab === "assistant"}>
      <a className="pcb-skip-link" href="#pcb-editor-canvas">Skip to board canvas</a>
      {commandPaletteOpen ? <EditorCommandPalette commands={boundCommands} onClose={() => setCommandPaletteOpen(false)} /> : null}
      <header className="pcb-toolbar" inert={Boolean(conflict)}>
        <button
          className="brand"
          type="button"
          onClick={() => { if (confirmLeave()) router.push("/"); }}
        >
          Daedalus
        </button>
        <h1>{envelope.name}</h1>
        <Link className="pcb-tool" href="/settings" onClick={event => { if (!confirmLeave()) event.preventDefault(); }}>Settings</Link>
        <button className="pcb-tool" type="button" onClick={() => setCommandPaletteOpen(true)} aria-keyshortcuts="Control+K Meta+K">Commands <kbd>Ctrl/⌘ K</kbd></button>
        <button
          className="button button-primary pcb-toolbar-save"
          onClick={() => void save()}
          disabled={saving || Boolean(conflict) || pending.length === 0}
        >
          {saving
            ? "Saving…"
            : pending.length
              ? `Save ${pending.length}`
              : "Saved"}
        </button>
        <div className="pcb-toolbar-actions" role="group" aria-label="Editor tools and controls" tabIndex={0}>
          <button
            className={tool === "select" ? "pcb-tool active" : "pcb-tool"}
            onClick={() => setTool("select")}
          >
            Select
          </button>
          <button
            className={tool === "erase" ? "pcb-tool active" : "pcb-tool"}
            type="button"
            aria-pressed={tool === "erase"}
            aria-keyshortcuts="E"
            title="Erase a track, via, or graphic on the 2D board. Undo restores it."
            onClick={activateEraser}
          >
            Erase
          </button>
          <button
            className={tool === "place" ? "pcb-tool active" : "pcb-tool"}
            onClick={() => setTool("place")}
          >
            Place
          </button>
          {catalogComponents.length && catalogFootprints.length ? (
            <>
              <label className="pcb-component-select">
                <span>Library component</span>
                <select
                  aria-label="Project library component version"
                  value={catalogComponentVersionId}
                  onChange={(event) => {
                    setCatalogComponentVersionId(event.target.value);
                    setPlaceFromCatalog(true);
                    setTool("place");
                  }}
                >
                  {catalogComponents.map((component) => (
                    <option
                      key={component.component_definition_version_id}
                      value={component.component_definition_version_id}
                    >
                      {component.name} v{component.version}
                    </option>
                  ))}
                </select>
              </label>
              <label className="pcb-component-select">
                <span>Footprint</span>
                <select
                  aria-label="Project library footprint version"
                  value={catalogFootprintVersionId}
                  onChange={(event) => {
                    setCatalogFootprintVersionId(event.target.value);
                    setPlaceFromCatalog(true);
                    setTool("place");
                  }}
                >
                  {catalogFootprints.map((footprint) => (
                    <option
                      key={footprint.footprint_definition_version_id}
                      value={footprint.footprint_definition_version_id}
                    >
                      {footprint.name} v{footprint.version}
                    </option>
                  ))}
                </select>
              </label>
              <button
                className={placeFromCatalog ? "pcb-tool active" : "pcb-tool"}
                type="button"
                aria-pressed={placeFromCatalog}
                onClick={() => {
                  setPlaceFromCatalog(true);
                  setTool("place");
                }}
              >
                Library
              </button>
            </>
          ) : null}
          <button
            className={tool === "route" ? "pcb-tool active" : "pcb-tool"}
            onClick={() => setTool("route")}
          >
            Route
          </button>
          <label className="pcb-route-width">
            <span>mm</span>
            <input
              aria-label="Route width in millimetres"
              inputMode="decimal"
              value={routeWidthMm}
              onChange={(event) => setRouteWidthMm(event.target.value)}
            />
          </label>
          <button
            className="pcb-tool"
            aria-label={`Routing angle: ${routeAngle} degrees. Switch to ${routeAngle === "45" ? "90" : "45"} degrees`}
            onClick={() => {
              setRouteAngle(routeAngle === "45" ? "90" : "45");
              routePreviewRef.current = null;
              schedulePreviewRender();
            }}
          >
            {routeAngle}°
          </button>
          <button
            className="pcb-tool"
            aria-pressed={alternateRouteBend}
            title="Use the other bend direction for the next route segment"
            onClick={() => {
              setAlternateRouteBend(!alternateRouteBend);
              routePreviewRef.current = null;
              schedulePreviewRender();
            }}
          >
            Flip bend
          </button>
          <button
            className={tool === "via" ? "pcb-tool active" : "pcb-tool"}
            title={tool === "route" && routeAnchor ? "Place a via at the last waypoint and continue on the next copper layer (V)" : "Place a through-via"}
            onClick={() => {
              if (tool === "route" && routeAnchor) {
                const layers = enabledCopperLayers(envelope.board);
                const index = layers.findIndex(layer => layer.id === activeCopperLayerId);
                if (layers.length > 1) changeRoutingLayer(layers[(index + 1) % layers.length].id);
                else setError("A via requires at least two enabled copper layers.");
              } else setTool("via");
            }}
          >
            {tool === "route" && routeAnchor ? "Via + layer" : "Via"}
          </button>
          <button
            className={tool === "graphic" ? "pcb-tool active" : "pcb-tool"}
            onClick={() => setTool("graphic")}
          >
            Graphic
          </button>
          <button
            className={tool === "zone" ? "pcb-tool active" : "pcb-tool"}
            type="button"
            aria-pressed={tool === "zone"}
            onClick={() => startZone()}
          >
            Zone
          </button>
          <button
            className={tool === "outline" ? "pcb-tool active" : "pcb-tool"}
            aria-pressed={tool === "outline"}
            onClick={() => { setViewMode("2d"); setTool("outline"); setLeftTab("board"); }}
          >
            Outline
          </button>
          <button
            className={tool === "measure" ? "pcb-tool active" : "pcb-tool"}
            onClick={() => {
              measureStart.current = null;
              setMeasurement(null);
              setTool("measure");
            }}
          >
            Measure
          </button>
          <label className="pcb-via-dimensions">
            <span>Ø</span>
            <input
              aria-label="Via diameter in millimetres"
              inputMode="decimal"
              value={viaDiameterMm}
              onChange={(event) => setViaDiameterMm(event.target.value)}
            />
            <span>drill</span>
            <input
              aria-label="Via drill in millimetres"
              inputMode="decimal"
              value={viaDrillMm}
              onChange={(event) => setViaDrillMm(event.target.value)}
            />
          </label>
          <button
            className={viewMode === "2_5d" ? "pcb-tool active" : "pcb-tool"}
            aria-pressed={viewMode === "2_5d"}
            onClick={() => { setViewMode((mode) => (mode === "2d" ? "2_5d" : "2d")); if (tool === "erase" || tool === "zone") setTool("select"); }}
          >
            {viewMode === "2d" ? "3D view" : "2D view"}
          </button>
          <label className="pcb-grid-control">
            <span>Grid mm</span>
            <input type="number" name="grid_mm" min="0.001" max="10" step="0.000001" value={gridMm} onChange={event => setGridMm(event.target.value)} aria-label="Snap grid in millimetres" />
          </label>
          <div className="pcb-zoom-controls" role="group" aria-label="Canvas zoom">
            <button className="pcb-tool" type="button" onClick={() => changeZoom(1 / 1.25)} aria-label="Zoom out" disabled={zoom <= 0.25}>−</button>
            <button className="pcb-tool" type="button" onClick={fitBoard}>Fit</button>
            <button className="pcb-tool" type="button" onClick={() => changeZoom(1.25)} aria-label="Zoom in" disabled={zoom >= 5}>+</button>
          </div>
          <button className="pcb-tool pcb-properties-toggle" type="button" aria-controls="pcb-board-properties" aria-expanded={showMobileProperties} onClick={() => setShowMobileProperties(current => !current)}>{showMobileProperties ? "Hide details" : "Board details"}</button>
          <button
            className="pcb-tool"
            onClick={undoEdit}
            disabled={saving || commitRecoveryPending || Boolean(conflict) || undo.length === 0}
            aria-describedby={commitRecoveryPending ? "pcb-commit-recovery" : undefined}
          >
            Undo
          </button>
          <button
            className="pcb-tool"
            onClick={redoEdit}
            disabled={saving || commitRecoveryPending || Boolean(conflict) || redo.length === 0}
            aria-describedby={commitRecoveryPending ? "pcb-commit-recovery" : undefined}
          >
            Redo
          </button>
          <button className={`pcb-tool pcb-validate is-${validationState}`} onClick={() => void validate()}>
            {validationState === "valid" ? "Validated" : validationState === "issues" ? "Issues found" : "Validate"}
          </button>
          <button
            className={`pcb-tool pcb-simulate is-${simulationState}`}
            onClick={() => void runDcSimulation()}
            disabled={saving || simulationState === "running"}
          >
            {simulationState === "running" ? "Solving…" : "Run DC"}
          </button>
        </div>
      </header>
      <aside aria-label="Editor sidebar" className="pcb-sidebar" inert={Boolean(conflict)}>
        <div className="pcb-sidebar-tabs" role="tablist" aria-label="Editor panels">
          {editorPanelTabs.map((tab) => (
            <button key={tab} id={`pcb-tab-${tab}`} type="button" role="tab" aria-label={tab === "assistant" ? "Assistant" : undefined} aria-selected={leftTab === tab} aria-controls={leftTab === tab ? `pcb-panel-${tab}` : undefined} tabIndex={leftTab === tab ? 0 : -1} className={leftTab === tab ? "active" : ""} onClick={() => selectEditorPanel(tab)} onKeyDown={event => {
              const next = nextEditorPanelTab(tab, event.key);
              if (!next) return;
              event.preventDefault();
              selectEditorPanel(next);
              document.getElementById(`pcb-tab-${next}`)?.focus();
            }}>
              {tab === "parts" ? "Parts" : tab === "connectivity" ? "Nets" : tab === "assistant" ? leftTab === "assistant" ? "Assistant" : "AI" : "Board"}
            </button>
          ))}
        </div>
        {leftTab === "parts" ? <div id="pcb-panel-parts" role="tabpanel" aria-labelledby="pcb-tab-parts" className="pcb-sidebar-panel"><div
          ref={componentsSelectorRef}
          className={componentDrag.current ? "pcb-components-drop-target is-active" : "pcb-components-drop-target"}
          aria-label="Components selector: release a held component here to cancel its move"
        ><ComponentCatalog
          components={envelope.board.component_definitions}
          selectedType={componentType}
          onSelect={(genericType) => {
            setComponentType(genericType);
            setPlaceFromCatalog(false);
            setTool("place");
            setError(`Place ${envelope.board.component_definitions.find((item) => item.generic_type === genericType)?.name ?? genericType}: click the board.`);
          }}
        /></div></div> : null}
        {leftTab === "connectivity" ? <div id="pcb-panel-connectivity" role="tabpanel" aria-labelledby="pcb-tab-connectivity" className="pcb-sidebar-panel">
        <h2>Connectivity</h2>
        <form className="pcb-net-create" onSubmit={event => { event.preventDefault(); addNet(); }}>
          <input
            name="new_net_name"
            aria-label="New net name"
            autoComplete="off"
            value={newNet}
            onChange={(event) => setNewNet(event.target.value)}
            placeholder="Net name"
            maxLength={160}
          />
          <button className="pcb-tool" type="submit" aria-label="Add net">
            Add
          </button>
        </form>
        <input className="pcb-list-search" type="search" name="net_filter" autoComplete="off" aria-label="Search nets" placeholder="Find a net, e.g. GND…" value={netQuery} onChange={event => { setNetQuery(event.target.value); setNetPage(0); }} />
        <div className="pcb-net-list">
          {netResults.items.map((net) => (
            <button
              key={net.id}
              className={activeNetId === net.id ? "pcb-net active" : "pcb-net"}
              aria-pressed={activeNetId === net.id}
              onClick={() => setActiveNetId(net.id)}
            >
              {net.name}
            </button>
          ))}
        </div>
        <EditorPager label="nets" {...netResults} visible={netResults.items.length} onPageChange={setNetPage} />
        {activeNet ? (
          <form
            className="pcb-net-edit"
            key={activeNet.id}
            onSubmit={renameActiveNet}
          >
            <input
              name="net_name"
              defaultValue={activeNet.name}
              maxLength={160}
              aria-label="Active net name"
            />
            <button className="pcb-tool" type="submit">
              Rename
            </button>
            <button
              className="pcb-tool"
              type="button"
              aria-label={`Delete net ${activeNet.name}`}
              onClick={deleteActiveNet}
            >
              Delete
            </button>
            <label className="field">
              <span>Rule class</span>
              <select
                value={activeNet.class_id ?? ""}
                onChange={(event) => assignActiveNetClass(event.target.value)}
              >
                <option value="">Default</option>
                {(envelope.board.net_classes ?? []).map((netClass) => (
                  <option key={netClass.id} value={netClass.id}>
                    {netClass.name}
                  </option>
                ))}
              </select>
            </label>
          </form>
        ) : null}
        </div> : null}
        {leftTab === "board" ? <div id="pcb-panel-board" role="tabpanel" aria-labelledby="pcb-tab-board" className="pcb-sidebar-panel">
        <h2>Rules</h2>
        <form className="pcb-net-class-form" onSubmit={createNetClass}>
          <label className="field">
            <span>Class name</span>
            <input name="name" maxLength={160} required />
          </label>
          <div>
            <label className="field">
              <span>
                Track <em>mm</em>
              </span>
              <input
                name="track_width_mm"
                inputMode="decimal"
                defaultValue="0.25"
                required
              />
            </label>
            <label className="field">
              <span>
                Clearance <em>mm</em>
              </span>
              <input
                name="clearance_mm"
                inputMode="decimal"
                defaultValue="0.15"
                required
              />
            </label>
          </div>
          <div>
            <label className="field">
              <span>
                Via Ø <em>mm</em>
              </span>
              <input
                name="via_diameter_mm"
                inputMode="decimal"
                defaultValue="0.6"
                required
              />
            </label>
            <label className="field">
              <span>
                Drill <em>mm</em>
              </span>
              <input
                name="via_drill_mm"
                inputMode="decimal"
                defaultValue="0.3"
                required
              />
            </label>
          </div>
          <button className="pcb-tool" type="submit">
            Add rule class
          </button>
        </form>
        <div className="pcb-net-class-list">
          {(envelope.board.net_classes ?? []).map((netClass) => (
            <div key={netClass.id}>
              <span>
                {netClass.name} ·{" "}
                {(netClass.track_width_nm / NM_PER_MM).toFixed(3)} mm
              </span>
              <button
                className="pcb-layer-visibility"
                type="button"
                onClick={() => deleteNetClass(netClass.id)}
              >
                Delete
              </button>
            </div>
          ))}
        </div>
        <h2>Layers</h2>
        {envelope.board.layers.map((layer) => (
          <div className="pcb-layer-row" key={layer.id}>
            {layer.enabled && layer.kind.startsWith("copper") ? (
              <button
                className={
                  activeCopperLayerId === layer.id
                    ? "pcb-layer pcb-layer-button active"
                    : "pcb-layer pcb-layer-button"
                }
                aria-pressed={activeCopperLayerId === layer.id}
                onClick={() => changeRoutingLayer(layer.id)}
              >
                <span />
                {layer.name}
              </button>
            ) : (
              <p className="pcb-layer">
                <span />
                {layer.name}
              </p>
            )}
            <button
              className="pcb-layer-visibility"
              type="button"
              aria-pressed={!hiddenLayerIds.has(layer.id)}
              aria-label={`${hiddenLayerIds.has(layer.id) ? "Show" : "Hide"} ${layer.name}`}
              onClick={() =>
                setHiddenLayerIds((items) => {
                  const next = new Set(items);
                  if (next.has(layer.id)) next.delete(layer.id);
                  else next.add(layer.id);
                  return next;
                })
              }
            >
              {hiddenLayerIds.has(layer.id) ? "Show" : "Hide"}
            </button>
          </div>
        ))}
        {importReport && fidelityWarnings.length ? (
          <section aria-label="Import fidelity report">
            <h2>Import fidelity</h2>
            <p>
              Source: {importReport.source_format.replaceAll("_", " ")}
            </p>
            <ul>
              {fidelityWarnings.map((warning) => (
                <li key={warning}>{warning}</li>
              ))}
            </ul>
            {importReport.features?.length ? (
              <ul>
                {importReport.features.map((feature) => (
                  <li key={feature.name}>
                    {feature.name.replaceAll("_", " ")}: {feature.status.replaceAll("_", " ")} — {feature.detail}
                  </li>
                ))}
              </ul>
            ) : null}
          </section>
        ) : null}
        </div> : null}
        {leftTab === "assistant" ? <div id="pcb-panel-assistant" role="tabpanel" aria-labelledby="pcb-tab-assistant" className="pcb-sidebar-panel"><AssistantPanel key={boardId} boardId={boardId} revision={envelope.revision} dirty={pending.length > 0} saving={saving} selectionCount={assistantSelectedIds().length} prepareContext={prepareAssistantContext} onFocus={focusAssistantEntity} onHighlight={highlightAssistantEntities} entities={assistantEntities} spiceBoard={assistantSpiceBoard} onRefresh={refreshAssistantBoard} /></div> : null}
      </aside>
      <section id="pcb-editor-canvas" ref={canvasWrapRef} className="pcb-canvas-wrap" aria-label="Board canvas" tabIndex={-1} inert={Boolean(conflict)}>
        {viewMode === "2_5d" ? (
          <PcbThreeView board={envelope.board} selectedId={selectedComponentId} onSelect={(id) => { setSelectedComponentId(id); setSelectedComponentIds(new Set(id ? [id] : [])); }} onMove={moveComponent} onPlace={placeAt} onSurfaceAction={tool !== "select" && tool !== "place" && tool !== "erase" ? continuePointerTool : undefined} routeAnchor={routeAnchor ?? measureStart.current} placementFootprint={tool === "place" ? previewFootprint : undefined} />
        ) : (
          <canvas
            tabIndex={0}
            ref={canvasRef}
            className="pcb-canvas"
            onPointerDown={pointerDown}
            onPointerMove={pointerMove}
            onPointerUp={pointerUp}
            onPointerCancel={() => { componentDrag.current = null; setPreviewPoint(null); selectionDrag.current = null; setSelectionBox(null); outlineDrag.current = null; outlinePreviewRef.current = null; schedulePreviewRender(); }}
            onPointerLeave={() => { if (!componentDrag.current) setPreviewPoint(null); routePreviewRef.current = null; schedulePreviewRender(); }}
            onDragOver={(event) => { if (!event.dataTransfer.types.includes("application/x-pcb-component")) return; event.preventDefault(); setPreviewPoint(canvasPoint(event)); }}
            onDragLeave={() => setPreviewPoint(null)}
            onDrop={(event) => { event.preventDefault(); const point = canvasPoint(event); if (event.dataTransfer.getData("application/x-pcb-component") === componentType && point) placeAt(point); setPreviewPoint(null); }}
            onWheel={wheel}
            aria-label="PCB editor canvas"
            role="application"
          />
        )}
        {resourceWarnings.length ? <div className="pcb-resource-warnings" role="alert">{resourceWarnings.map(warning => <p key={warning}>{warning}</p>)}</div> : null}
        {tool === "place" && previewFootprint ? <p className="pcb-placement-hint">{previewFootprint.name} · {((footprintBounds(previewFootprint).maxX-footprintBounds(previewFootprint).minX)/NM_PER_MM).toFixed(1)} × {((footprintBounds(previewFootprint).maxY-footprintBounds(previewFootprint).minY)/NM_PER_MM).toFixed(1)} mm · Click or drop to place · Esc cancels</p> : viewMode === "2_5d" ? <p className="pcb-placement-hint">Drag a part to move · Drag empty space to orbit · Right-drag to pan · R rotate · F flip · L lock</p> : null}
        <div className="pcb-status-stack">
        {pending.length > MAX_PREVIEW_OPERATIONS ? <p className="pcb-status" role="status">Live validation pauses above {MAX_PREVIEW_OPERATIONS.toLocaleString()} unsaved operations. Save will commit them in batches of {MAX_COMMIT_OPERATIONS.toLocaleString()}.</p> : null}
        <p className="pcb-status" aria-live="polite">
          {error ||
            `${tool === "route" ? "Route: click waypoints · V adds via at last waypoint · Esc finishes" : tool === "zone" ? "Zone: click polygon vertices · Finish outline · Add holes if needed · Queue zone · Esc cancels" : tool === "erase" ? "Erase: click a visible track, via, graphic, or zone edge · Undo restores it · Esc exits" : tool === "place" ? `Place ${componentType}: click a position` : tool === "via" ? "Place via: click a position" : tool === "graphic" ? "Graphic: click start and end points" : tool === "outline" ? "Outline: drag a vertex handle; edit vertices in Geometry" : tool === "measure" ? "Measure: click two points" : "Select tool · Ctrl-click copper beneath parts"} · ${activeLayer ? `Layer ${activeLayer.name} · ` : ""}Grid ${activeGridNm / NM_PER_MM} mm · Zoom ${Math.round(zoom * 100)}% · ${saving ? "Saving…" : autoSavePaused ? "Autosave paused" : pending.length ? saveMode === "auto" ? "Autosave pending" : "Unsaved draft" : "Saved"} · ${saveMode === "auto" ? "Autosave on" : "Manual save"}`}
        </p>
        {autoSavePaused ? <p className="pcb-status" role="alert">Autosave is paused for this draft. Resolve the issue or use Save to retry; your edits remain local.</p> : null}
        {commitRecoveryPending ? <p className="pcb-status" id="pcb-commit-recovery" role="status">The last save has not been confirmed. Use Save to retry safely before Undo or Redo. Keep this tab open until the save is confirmed.</p> : null}
        </div>
      </section>
      <aside aria-label="Board properties" className="pcb-properties" id="pcb-board-properties" inert={Boolean(conflict)}>
        <h2>Board</h2>
        <dl>
          <dt>Revision</dt>
          <dd>{envelope.revision}</dd>
          <dt>Tracks</dt>
          <dd>{envelope.board.traces.length}</dd>
          <dt>Vias</dt>
          <dd>{envelope.board.vias.length}</dd>
          <dt>Components</dt>
          <dd>{envelope.board.components.length}</dd>
          <dt>Graphics</dt>
          <dd>{(envelope.board.graphics ?? []).length}</dd>
          <dt>Zones</dt>
          <dd>{(envelope.board.zones ?? []).length}</dd>
        </dl>
        {envelope.board.traces.length || envelope.board.vias.length || (envelope.board.graphics ?? []).length || (envelope.board.zones ?? []).length ? (
          <>
            <p className="pcb-object-hint">Use Erase to remove a track, via, graphic, or zone edge directly on the 2D board. Undo restores it. Select an object to inspect it first.</p>
            <details className="pcb-object-finder">
              <summary>Find board object</summary>
              <label htmlFor="pcb-object-query">Search by type, number, net, layer, or ID</label>
              <input id="pcb-object-query" type="search" value={objectQuery} onChange={event => setObjectQuery(event.target.value)} autoComplete="off" />
              {objectQuery.trim() ? objectMatches.length ? (
                <ul>{objectMatches.map(result => <li key={`${result.kind}:${result.id}`}><button type="button" onClick={() => focusBoardObject(result)}>{result.label}</button></li>)}</ul>
              ) : <p>No matching board objects.</p> : <p>Type to find an object without opening a full list.</p>}
              {objectMatches.length === 20 ? <p>Showing up to 20 matches. Refine the search to narrow the list.</p> : null}
            </details>
          </>
        ) : null}
        {selectedTrack || selectedVia || selectedGraphic || selectedZone ? (
          <section className="pcb-object-inspector" aria-label="Selected board object">
            <h2>{selectedTrack ? "Selected track" : selectedVia ? "Selected via" : selectedGraphic ? "Selected graphic" : "Selected zone"}</h2>
            <dl>
              {selectedObjectNet ? <><dt>Net</dt><dd>{envelope.board.nets.find(item => item.id === selectedObjectNet)?.name ?? "Unknown"}</dd></> : null}
              {selectedTrack ? <><dt>Layer</dt><dd>{envelope.board.layers.find(item => item.id === selectedTrack.layer_id)?.name ?? "Unknown"}</dd><dt>Width</dt><dd>{selectedTrack.width_nm / NM_PER_MM} mm</dd></> : null}
              {selectedVia ? <><dt>Diameter</dt><dd>{selectedVia.diameter_nm / NM_PER_MM} mm</dd><dt>Drill</dt><dd>{(selectedVia.drill_nm ?? 0) / NM_PER_MM} mm</dd></> : null}
              {selectedGraphic ? <><dt>Layer</dt><dd>{envelope.board.layers.find(item => item.id === selectedGraphic.layer_id)?.name ?? "Unknown"}</dd><dt>Stroke</dt><dd>{selectedGraphic.stroke_width_nm / NM_PER_MM} mm</dd></> : null}
              {selectedZone ? <><dt>Layer</dt><dd>{selectedZone.layer_ids.map(id => envelope.board.layers.find(item => item.id === id)?.name ?? "Unknown").join(", ")}</dd><dt>Clearance</dt><dd>{selectedZone.clearance_nm / NM_PER_MM} mm</dd><dt>Minimum thickness</dt><dd>{selectedZone.min_thickness_nm / NM_PER_MM} mm</dd><dt>Priority</dt><dd>{selectedZone.priority}</dd></> : null}
            </dl>
            {selectedZone ? <button className="pcb-tool" type="button" onClick={() => startZone(selectedZone)}>Edit selected zone</button> : null}
            <button className="pcb-tool" type="button" onClick={() => { if (selectedTrack) deleteTrack(selectedTrack.id); else if (selectedVia) deleteVia(selectedVia.id); else if (selectedGraphic) deleteGraphic(selectedGraphic.id); else if (selectedZone) deleteZone(selectedZone.id); setSelectedBoardObject(null); }}>Delete selected {selectedBoardObject?.kind}</button>
          </section>
        ) : null}
        {tool === "zone" && zoneDraft ? <section className="pcb-zone-editor" aria-label="Zone editor">
          <h2>{zoneDraft.id ? "Edit zone" : "New zone"}</h2>
          <p>Click vertices on the 2D board. Finish each ring before queuing the zone. Escape cancels without changing the board.</p>
          <label className="field"><span>Zone type</span><select aria-label="Zone type" value={zoneKeepout ? "keepout" : "copper"} onChange={event => setZoneKeepout(event.target.value === "keepout")}><option value="copper">Copper pour</option><option value="keepout">Copper keepout</option></select></label>
          {!zoneKeepout ? <label className="field"><span>Net</span><select aria-label="Zone net" value={activeNetId ?? ""} onChange={event => setActiveNetId(event.target.value || null)}><option value="">Choose a net</option>{envelope.board.nets.map(net => <option key={net.id} value={net.id}>{net.name}</option>)}</select></label> : null}
          <fieldset className="pcb-zone-layers"><legend>Copper layers</legend>{enabledCopperLayers(envelope.board).map(layer => <label key={layer.id}><input type="checkbox" checked={zoneLayerIds.includes(layer.id)} onChange={event => setZoneLayerIds(current => event.target.checked ? [...current, layer.id] : current.filter(id => id !== layer.id))} />{layer.name}</label>)}</fieldset>
          <label className="field"><span>Clearance (mm)</span><input aria-label="Zone clearance in millimetres" inputMode="decimal" value={zoneClearanceMm} onChange={event => setZoneClearanceMm(event.target.value)} /></label>
          <label className="field"><span>Minimum thickness (mm)</span><input aria-label="Zone minimum thickness in millimetres" inputMode="decimal" value={zoneThicknessMm} onChange={event => setZoneThicknessMm(event.target.value)} /></label>
          <label className="field"><span>Priority</span><input aria-label="Zone priority" inputMode="numeric" value={zonePriority} onChange={event => setZonePriority(event.target.value)} /></label>
          <p role="status">{zoneDraft.outline.length} outline vertices · {zoneDraft.holes.length} holes{zoneDraft.ring === "hole" ? ` · ${zoneDraft.currentHole.length} hole vertices` : ""}</p>
          <div className="pcb-zone-actions">
            {zoneDraft.ring === "ready" ? <>
              <button type="button" className="pcb-tool" onClick={() => {
                if (zoneDraft.outline.length && !window.confirm("Redraw this zone outline? Existing draft holes will also be cleared.")) return;
                setZoneDraft({ ...zoneDraft, outline: [], holes: [], ring: "outline", currentHole: [] });
              }}>Redraw outline</button>
              <button type="button" className="pcb-tool" onClick={() => setZoneDraft({ ...zoneDraft, ring: "hole", currentHole: [] })}>Draw hole</button>
            </> : <>
              <button type="button" className="pcb-tool" disabled={!(zoneDraft.ring === "hole" ? zoneDraft.currentHole.length : zoneDraft.outline.length)} onClick={() => setZoneDraft(zoneDraft.ring === "hole" ? { ...zoneDraft, currentHole: zoneDraft.currentHole.slice(0, -1) } : { ...zoneDraft, outline: zoneDraft.outline.slice(0, -1) })}>Undo vertex</button>
              <button type="button" className="pcb-tool" disabled={(zoneDraft.ring === "hole" ? zoneDraft.currentHole.length : zoneDraft.outline.length) < 3} onClick={finishZoneRing}>{zoneDraft.ring === "hole" ? "Finish hole" : "Finish outline"}</button>
            </>}
            <button type="button" className="pcb-tool" disabled={zoneDraft.ring !== "ready"} onClick={queueZone}>{zoneDraft.id ? "Queue zone update" : "Queue zone"}</button>
            <button type="button" className="pcb-tool" onClick={() => setTool("select")}>Cancel zone</button>
          </div>
          {zoneDraft.ring === "ready" && zoneDraft.holes.length ? <ul className="pcb-zone-hole-list">{zoneDraft.holes.map((hole, index) => <li key={index}><span>Hole {index + 1} · {hole.length} vertices</span><button type="button" className="pcb-tool" onClick={() => setZoneDraft({ ...zoneDraft, holes: zoneDraft.holes.filter((_, holeIndex) => holeIndex !== index) })}>Remove hole {index + 1}</button></li>)}</ul> : null}
        </section> : null}
        <h2>Geometry</h2>
        <div className="pcb-geometry">
          <label className="field">
            <span>Outline vertex</span>
            <select
              aria-label="Selected outline vertex"
              value={selectedOutlineVertex ?? ""}
              onChange={(event) => { setSelectedOutlineVertex(event.target.value === "" ? null : Number(event.target.value)); setTool("outline"); setViewMode("2d"); }}
            >
              <option value="">Choose a vertex</option>
              {envelope.board.outline.vertices.map((vertex, index) => (
                <option key={index} value={index}>{index + 1}: {(vertex.x / NM_PER_MM).toFixed(3)}, {(vertex.y / NM_PER_MM).toFixed(3)} mm</option>
              ))}
            </select>
          </label>
          <div className="pcb-object-actions">
            <button className="pcb-tool" type="button" disabled={selectedOutlineVertex === null || !envelope.board.outline.vertices[selectedOutlineVertex] || envelope.board.outline.vertices.length >= 1_000} onClick={() => {
              if (selectedOutlineVertex === null) return;
              const vertices = envelope.board.outline.vertices;
              const current = vertices[selectedOutlineVertex], next = vertices[(selectedOutlineVertex + 1) % vertices.length];
              if (!current || !next) return;
              const midpoint = { x: Math.round((current.x + next.x) / 2), y: Math.round((current.y + next.y) / 2) };
              if (queueOutlineVertices([...vertices.slice(0, selectedOutlineVertex + 1), midpoint, ...vertices.slice(selectedOutlineVertex + 1)])) setSelectedOutlineVertex(selectedOutlineVertex + 1);
            }}>Insert midpoint after vertex</button>
            <button className="pcb-tool" type="button" disabled={selectedOutlineVertex === null || !envelope.board.outline.vertices[selectedOutlineVertex] || envelope.board.outline.vertices.length <= 3} onClick={() => {
              if (selectedOutlineVertex === null) return;
              queueOutlineVertices(envelope.board.outline.vertices.filter((_, index) => index !== selectedOutlineVertex));
              setSelectedOutlineVertex(null);
            }}>Remove vertex</button>
          </div>
          <label className="field">
            <span>
              Outline vertices <em>integer nm JSON</em>
            </span>
            <textarea
              aria-label="Board outline vertices in nanometres"
              value={outlineVerticesText}
              onChange={(event) => { setOutlineVerticesText(event.target.value); setOutlineTextDirty(true); }}
              spellCheck={false}
            />
          </label>
          <button className="pcb-tool" type="button" onClick={queueOutline}>
            Queue outline
          </button>
        </div>
        <h2>Component</h2>
        <label className="field">
          <span>Selected component</span>
          <select
            aria-label="Selected component"
            value={selectedComponentId ?? ""}
            onChange={(event) => {
              const componentId = event.target.value || null;
              setSelectedComponentId(componentId);
              setSelectedComponentIds(componentId ? new Set([componentId]) : new Set());
            }}
          >
            <option value="">Choose a component</option>
            {envelope.board.components.map((component) => (
              <option key={component.id} value={component.id}>
                {component.reference} · {component.value}
              </option>
            ))}
          </select>
        </label>
        {selectedComponent ? (
          <form
            className="pcb-property-form"
            key={selectedComponent.id}
            onSubmit={updateComponentProperties}
          >
            <p>{selectedComponent.reference}</p>
            {selectedFootprint && <div aria-label="Package information" style={{ overflowWrap: "anywhere", fontSize: ".75rem" }}>
              <p>{selectedFootprint.display_name ?? selectedFootprint.name} · v{selectedFootprint.version ?? 1}</p>
              <p>{selectedFootprint.models?.length || selectedDefinition?.asset_3d ? "3D model available" : "Footprint-derived 3D fallback"}</p>
              {selectedFootprint.license && <p>{selectedFootprint.license} · {selectedFootprint.attribution}</p>}
              {selectedFootprint.source_url?.startsWith("https://") && <a href={selectedFootprint.source_url} target="_blank" rel="noreferrer">Footprint source</a>}
              {selectedFootprint.models?.map(model => <p key={model.id}>{model.license} · {model.attribution}{model.source_url?.startsWith("https://") && <> · <a href={model.source_url} target="_blank" rel="noreferrer">Model source</a></>}</p>)}
            </div>}
            <button className="pcb-tool" type="button" disabled={saving || Boolean(conflict) || selectedComponent.locked} onClick={() => setPackageUpgradeOpen(true)}>Review package upgrade</button>
            {packageUpgradeOpen && <PackageUpgradeReview
              key={`${selectedComponent.id}:${draftKey(envelope.revision_id, pending.map(item => item.operation_id))}`}
              board={envelope.board} componentId={selectedComponent.id}
              signature={draftKey(envelope.revision_id, pending.map(item => item.operation_id))}
              loadPackages={loadUpgradePackages}
              onPreview={operations => clientApi.previewBoard(boardId, envelope.revision_id, [...pending, ...operations])}
              onApply={(operations, board, signature) => {
                if (saving || conflict || signature !== draftKey(envelope.revision_id, pending.map(item => item.operation_id))) { setError("The draft changed or is saving. Review the package again before applying."); return; }
                enqueue(operations, board); setPackageUpgradeOpen(false);
              }}
              onClose={() => setPackageUpgradeOpen(false)}
            />}
            <div className="pcb-component-actions" role="group" aria-label="Selected component actions">
              <button className="pcb-tool" type="button" onClick={() => applySelectedComponentAction("rotate")}>Rotate 90°</button>
              <button className="pcb-tool" type="button" onClick={() => applySelectedComponentAction("flip")}>Flip side</button>
              <button className="pcb-tool" type="button" onClick={() => applySelectedComponentAction("toggle-lock")}>
                {selectedComponentIds.size > 1 ? "Toggle locks" : selectedComponent.locked ? "Unlock component" : "Lock component"}
              </button>
              <button className="pcb-tool pcb-component-delete" type="button" onClick={() => applySelectedComponentAction("delete")}>
                {selectedComponentIds.size > 1 ? "Delete selected" : "Delete component"}
              </button>
            </div>
            <label className="field">
              <span>Value</span>
              <input
                name="value"
                defaultValue={selectedComponent.value}
                maxLength={1000}
              />
            </label>
            <label className="field">
              <span>
                Manufacturer <em>Optional</em>
              </span>
              <input
                name="manufacturer"
                defaultValue={selectedComponent.properties.manufacturer ?? ""}
                maxLength={1000}
              />
            </label>
            <label className="field">
              <span>
                Simulation model <em>Optional</em>
              </span>
              <input
                name="simulation_model"
                defaultValue={selectedComponent.properties.simulation_model ?? ""}
                placeholder="resistor or voltage_source"
                maxLength={160}
              />
            </label>
            <label className="field">
              <span>
                DC value <em>Optional override</em>
              </span>
              <input
                name="dc_value"
                defaultValue={selectedComponent.properties.dc_value ?? ""}
                placeholder="5V or 1k"
                maxLength={160}
              />
            </label>
            <button className="pcb-tool" type="submit">
              Queue properties
            </button>
            <div className="pcb-terminal-list">
              {envelope.board.terminals
                .filter(
                  (terminal) => terminal.component_id === selectedComponent.id,
                )
                .map((terminal, index) => (
                  <label key={terminal.id} className="field">
                    <span>Pad {index + 1} net</span>
                    <select
                      value={terminal.net_id ?? ""}
                      onChange={(event) =>
                        assignTerminalNet(terminal.id, event.target.value)
                      }
                    >
                      <option value="">Unassigned</option>
                      {envelope.board.nets.map((net) => (
                        <option key={net.id} value={net.id}>
                          {net.name}
                        </option>
                      ))}
                    </select>
                  </label>
                ))}
            </div>
            {selectedDefinition?.generic_type.endsWith("_v1") || selectedDefinition?.generic_type === "raspberry_pi_pico" || selectedDefinition?.generic_type === "arduino_nano" ? (
              <section className="pcb-pinout-inspector" aria-label="MCU pinout inspector">
                <h2>MCU pinout</h2>
                <input
                  aria-label="Filter MCU pins"
                  type="search"
                  value={pinFilter}
                  onChange={(event) => setPinFilter(event.target.value)}
                  placeholder="Filter GPIO, ADC, I2C…"
                />
                <div className="pcb-pinout-list">
                  {selectedPins.map((pin) => {
                    const terminal = envelope.board.terminals.find((item) => item.component_id === selectedComponent.id && item.pin_id === pin.id);
                    const net = terminal?.net_id ? envelope.board.nets.find((item) => item.id === terminal.net_id) : undefined;
                    return <button className={focusedPinId === pin.id ? "pcb-pinout-row active" : "pcb-pinout-row"} key={pin.id} type="button" onClick={() => { setFocusedPinId(pin.id); setError(`Focused pin ${pin.number}: ${pin.name}.`); }}>
                      <strong>{pin.number}</strong><span>{pin.name}</span><small>{[...(pin.aliases ?? []), ...(pin.capabilities ?? [])].join(" · ") || pin.electrical_type}</small><em>{net?.name ?? "Unassigned"}</em>
                    </button>;
                  })}
                </div>
              </section>
            ) : null}
          </form>
        ) : (
          <p>Select a component to edit its properties.</p>
        )}
        <h2>Project library</h2>
        <form className="pcb-property-form" onSubmit={createLibraryComponent}>
          <label className="field">
            <span>Component name</span>
            <input name="name" maxLength={160} required />
          </label>
          <label className="field">
            <span>Generic type</span>
            <input
              name="generic_type"
              maxLength={160}
              placeholder="connector"
              required
            />
          </label>
          <button className="pcb-tool" type="submit">
            Create two-pin component
          </button>
        </form>
        <form className="pcb-property-form" onSubmit={createLibraryFootprint}>
          <label className="field">
            <span>Footprint name</span>
            <input
              name="name"
              maxLength={160}
              placeholder="Connector-TH-2"
              required
            />
          </label>
          <button className="pcb-tool" type="submit">
            Create 2.54 mm two-pad footprint
          </button>
        </form>
        <h2>Validation</h2>
        {issues.length ? (
          <>
            <p className="pcb-validation-summary" role="status">
              {issues.length} issue{issues.length === 1 ? "" : "s"} need attention. Copper faults glow red; connectivity work stays visible in green.
            </p>
            <input className="pcb-list-search" type="search" name="issue_filter" autoComplete="off" aria-label="Search validation issues" placeholder="Find an issue, e.g. clearance…" value={issueQuery} onChange={event => { setIssueQuery(event.target.value); setIssuePage(0); }} />
            <ul className="pcb-issues">
            {issueResults.items.map((issue, index) => (
              <li key={`${issue.severity}-${issue.message_code}-${issueResults.start + index}`}>
                <button type="button" onClick={() => focusIssue(issue)}>
                  {issue.severity}: {issue.human_message}
                </button>
              </li>
            ))}
            </ul>
            <EditorPager label="issues" {...issueResults} visible={issueResults.items.length} onPageChange={setIssuePage} />
          </>
        ) : (
          <p>{validationState === "valid" ? pending.length ? "The current draft has no validation issues." : "The saved revision has no validation issues." : "Run validation to inspect the authoritative results."}</p>
        )}
        <section className="pcb-simulation-panel" aria-label="DC operating-point results">
          <h2>Electric flow</h2>
          <p className="pcb-simulation-copy">
            {simulationState === "completed"
              ? "Warm nets are positive and cool nets negative; pulses mark active copper. Signed branch current defines direction."
              : "Save and run a DC operating point to inspect voltage, current direction, and power."}
          </p>
          {simulation?.diagnostics.length ? (
            <ul className="pcb-issues">
              {simulation.diagnostics.map((diagnostic) => (
                <li key={`${diagnostic.code}-${diagnostic.entity_ids.join("-")}`}>
                  <button
                    type="button"
                    onClick={() => focusIssue({ human_message: diagnostic.message, severity: diagnostic.severity, message_code: diagnostic.code, entity_ids: diagnostic.entity_ids })}
                  >
                    {diagnostic.severity}: {diagnostic.message}
                  </button>
                </li>
              ))}
            </ul>
          ) : null}
          {simulation?.status === "completed" ? (
            <>
              <h3>Nodes</h3>
              <ul className="pcb-simulation-readings">
                {simulation.nodes.map((node) => (
                  <li key={node.net_id}>
                    <button type="button" onClick={() => setActiveNetId(node.net_id)}>
                      {envelope.board.nets.find((net) => net.id === node.net_id)?.name ?? node.net_id.slice(0, 8)} <strong>{node.voltage_v.toFixed(3)} V</strong>
                    </button>
                  </li>
                ))}
              </ul>
              <h3>Branches</h3>
              <ul className="pcb-simulation-readings">
                {simulation.branches.map((branch) => (
                  <li key={branch.component_id}>
                    <button type="button" onClick={() => focusIssue({ human_message: branch.reference, severity: "info", message_code: "measurement", entity_ids: [branch.component_id] })}>
                      {branch.reference} <strong>{(branch.current_a * 1000).toFixed(3)} mA · {(branch.power_w * 1000).toFixed(3)} mW</strong>
                    </button>
                  </li>
                ))}
              </ul>
            </>
          ) : null}
        </section>
        <p>{saveMode === "auto" ? "Edits are backed up locally, then autosaved as immutable revisions." : "Edits are backed up locally until you save an immutable revision."}</p>
      </aside>
      {conflict ? <div className="pcb-conflict-backdrop">
        <div ref={conflictDialogRef} className="pcb-conflict-dialog" role="alertdialog" aria-modal="true" aria-labelledby="pcb-conflict-title" tabIndex={-1}>
          <h2 id="pcb-conflict-title">Board revision conflict</h2>
          <p>Another editor saved revision {conflict.latest.revision} while this draft was based on an older revision. Your {pending.length} local edit{pending.length === 1 ? " is" : "s are"} still intact.</p>
          {conflict.overlappingIds.length ? <p className="pcb-conflict-warning">{conflict.overlappingIds.length} edited entit{conflict.overlappingIds.length === 1 ? "y" : "ies"} also changed on the server. Applying your draft may replace those changes. Review the result before saving.</p> : <p>No directly overlapping entities were detected. The server will still validate the replay.</p>}
          {conflict.message ? <p role="alert" className="pcb-conflict-warning">{conflict.message}</p> : null}
          <div className="pcb-conflict-actions">
            <button type="button" className="button button-primary" disabled={resolvingConflict} onClick={() => void rebaseDraft()}>{resolvingConflict ? "Checking…" : "Apply my draft to latest"}</button>
            <button type="button" className="pcb-tool" onClick={downloadDraft}>Download draft JSON</button>
            <button type="button" className="pcb-tool" disabled={resolvingConflict} onClick={() => void discardConflictedDraft()}>Discard draft and load latest</button>
          </div>
        </div>
      </div> : null}
    </main>
  );
}
