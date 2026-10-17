import type { BoardPolygon, CanonicalBoard, FootprintPad, PackageFootprint, PointNm } from "../lib/contracts";

const padPolygonsCache = new WeakMap<CanonicalBoard, Map<string, BoardPolygon>>();
export type PackageDrill = { component_id: string; pad_id: string; position: PointNm; diameter_nm: number; plated: boolean };
const drillsCache = new WeakMap<CanonicalBoard, PackageDrill[]>();
export function packageDrills(board: CanonicalBoard): readonly PackageDrill[] {
  const cached = drillsCache.get(board);
  if (cached) return cached;
  const footprints = new Map(board.footprint_definitions.map(footprint => [footprint.id, footprint]));
  const drills: PackageDrill[] = [];
  for (const component of board.components) {
    const angle = component.rotation_degrees * Math.PI / 180, c = Math.cos(angle), s = Math.sin(angle);
    for (const pad of footprints.get(component.footprint_id)?.pads ?? []) {
      if (!pad.drill_nm) continue;
      const x = component.side === "bottom" ? -pad.local_position.x : pad.local_position.x, y = pad.local_position.y;
      drills.push({ component_id: component.id, pad_id: pad.id, position: { x: component.position.x + Math.round(x * c - y * s), y: component.position.y + Math.round(x * s + y * c) }, diameter_nm: pad.drill_nm, plated: pad.plated !== false });
    }
  }
  drillsCache.set(board, drills);
  return drills;
}
export function terminalPadPolygons(board: CanonicalBoard) {
  const cached = padPolygonsCache.get(board);
  if (cached) return cached;
  const components = new Map(board.components.map(item => [item.id, item]));
  const pads = new Map(board.footprint_definitions.map(item => [item.id, new Map(item.pads?.map(pad => [pad.id, pad]))]));
  const polygons = new Map<string, BoardPolygon>();
  for (const terminal of board.terminals) {
    const component = components.get(terminal.component_id);
    const pad = component ? pads.get(component.footprint_id)?.get(terminal.pad_id) : undefined;
    if (!component || !pad || !pad.shape || pad.shape === "circle") continue;
    const angle = component.rotation_degrees * Math.PI / 180, c = Math.cos(angle), s = Math.sin(angle);
    const vertices = padOutline(pad).map(p => {
      const x = component.side === "bottom" ? -p.x : p.x;
      return { x: component.position.x + x * c - p.y * s, y: component.position.y + x * s + p.y * c };
    });
    polygons.set(terminal.id, { vertices });
  }
  padPolygonsCache.set(board, polygons);
  return polygons;
}

export function padOutline(pad: FootprintPad): PointNm[] {
  const halfX = pad.size_x_nm / 2, halfY = pad.size_y_nm / 2;
  let points: PointNm[];
  if (pad.shape === "custom") points = pad.custom_outline ?? [];
  else if (pad.shape === "rect") points = [{ x: -halfX, y: -halfY }, { x: halfX, y: -halfY }, { x: halfX, y: halfY }, { x: -halfX, y: halfY }];
  else if (!pad.shape || pad.shape === "circle") {
    const radius = Math.max(halfX, halfY);
    points = Array.from({ length: 64 }, (_, i) => ({ x: radius * Math.cos(i * Math.PI / 32), y: radius * Math.sin(i * Math.PI / 32) }));
  } else {
    const radius = Math.min(halfX, halfY) * (pad.shape === "oval" ? 1 : 2 * (pad.roundrect_ratio ?? .25));
    points = [];
    for (let corner = 0; corner < 4; corner++) {
      const cx = (corner === 0 || corner === 3 ? 1 : -1) * (halfX - radius);
      const cy = (corner < 2 ? 1 : -1) * (halfY - radius);
      for (let i = 0; i <= 16; i++) {
        const angle = corner * Math.PI / 2 + i * Math.PI / 32;
        points.push({ x: cx + radius * Math.cos(angle), y: cy + radius * Math.sin(angle) });
      }
    }
  }
  const angle = (pad.rotation_degrees ?? 0) * Math.PI / 180;
  const c = Math.cos(angle), s = Math.sin(angle);
  return points.map(p => ({ x: pad.local_position.x + p.x * c - p.y * s, y: pad.local_position.y + p.x * s + p.y * c }));
}

const boundsCache = new WeakMap<PackageFootprint, { minX: number; minY: number; maxX: number; maxY: number }>();
export function packageBounds(footprint: PackageFootprint | undefined) {
  if (!footprint) return { minX: -2_000_000, maxX: 2_000_000, minY: -1_500_000, maxY: 1_500_000 };
  const cached = boundsCache.get(footprint);
  if (cached) return cached;
  const points = [...(footprint.body_outline?.vertices ?? []), ...(footprint.courtyard?.vertices ?? [])];
  for (const pad of footprint.pads ?? []) points.push(...padOutline(pad));
  for (const graphic of footprint.graphics ?? []) {
    if (graphic.hidden) continue;
    for (const p of graphic.points) {
      const radius = graphic.radius_nm ?? 0;
      points.push({ x: p.x - radius, y: p.y - radius }, { x: p.x + radius, y: p.y + radius });
    }
  }
  const bounds = points.length ? { minX: Infinity, minY: Infinity, maxX: -Infinity, maxY: -Infinity } : { minX: -2_000_000, maxX: 2_000_000, minY: -1_500_000, maxY: 1_500_000 };
  for (const p of points) { bounds.minX = Math.min(bounds.minX, p.x); bounds.maxX = Math.max(bounds.maxX, p.x); bounds.minY = Math.min(bounds.minY, p.y); bounds.maxY = Math.max(bounds.maxY, p.y); }
  boundsCache.set(footprint, bounds);
  return bounds;
}

export function drawFootprint(context: CanvasRenderingContext2D, footprint: PackageFootprint, scale: number, options: { reference?: string; value?: string; courtyard?: boolean; hiddenLayers?: ReadonlySet<string>; hiddenGraphicLayers?: ReadonlySet<string> } = {}) {
  for (const graphic of footprint.graphics ?? []) {
    if (graphic.hidden || options.hiddenGraphicLayers?.has(graphic.layer) || graphic.layer === "courtyard" && !options.courtyard) continue;
    context.save();
    context.strokeStyle = graphic.layer === "silkscreen" ? "#edf7f1" : graphic.layer === "courtyard" ? "#8b90b0" : "#93a9a1";
    context.fillStyle = context.strokeStyle;
    context.lineWidth = Math.max(.65, (graphic.stroke_width_nm ?? 150_000) * scale);
    if (graphic.layer === "courtyard") context.setLineDash([4, 3]);
    const points = graphic.points;
    if (points.length) {
      context.beginPath();
      if (graphic.kind === "circle") context.arc(points[0].x * scale, points[0].y * scale, (graphic.radius_nm ?? 0) * scale, 0, Math.PI * 2);
      else if (graphic.kind === "rectangle" && points.length === 2) context.rect(points[0].x * scale, points[0].y * scale, (points[1].x - points[0].x) * scale, (points[1].y - points[0].y) * scale);
      else if (graphic.kind === "text") {
        const size = (graphic.text_size_nm ?? 1_000_000) * scale;
        if (size >= 5) {
          context.translate(points[0].x * scale, points[0].y * scale);
          context.rotate((graphic.rotation_degrees ?? 0) * Math.PI / 180);
          context.font = `${Math.min(48, size)}px ui-monospace`;
          context.textAlign = "center"; context.textBaseline = "middle";
          const text = (graphic.text ?? "").replaceAll("${REFERENCE}", options.reference ?? "").replaceAll("%R", options.reference ?? "").replaceAll("${VALUE}", options.value ?? "");
          context.fillText(text, 0, 0);
        }
      } else {
        points.forEach((p, i) => { if (!i) context.moveTo(p.x * scale, p.y * scale); else context.lineTo(p.x * scale, p.y * scale); });
        if (graphic.kind === "polygon") context.closePath();
      }
      context.stroke();
    }
    context.restore();
  }
  for (const pad of footprint.pads ?? []) {
    const copperVisible = !options.hiddenLayers || !pad.copper_layer_ids?.length || pad.copper_layer_ids.some(id => !options.hiddenLayers!.has(id));
    if (!copperVisible) continue;
    context.save();
    context.translate(pad.local_position.x * scale, pad.local_position.y * scale);
    context.rotate((pad.rotation_degrees ?? 0) * Math.PI / 180);
    const width = pad.size_x_nm * scale, height = pad.size_y_nm * scale;
    context.fillStyle = pad.plated === false ? "#101817" : "#d69e52";
    context.beginPath();
    if (pad.shape === "custom") {
      (pad.custom_outline ?? []).forEach((p, i) => { if (!i) context.moveTo(p.x * scale, p.y * scale); else context.lineTo(p.x * scale, p.y * scale); });
      context.closePath();
    } else if (!pad.shape || pad.shape === "circle") context.arc(0, 0, Math.max(width, height) / 2, 0, Math.PI * 2);
    else if (pad.shape === "rect") context.rect(-width / 2, -height / 2, width, height);
    else context.roundRect(-width / 2, -height / 2, width, height, Math.min(width, height) * (pad.shape === "oval" ? .5 : pad.roundrect_ratio ?? .25));
    context.fill();
    if (pad.drill_nm) { context.fillStyle = "#101817"; context.beginPath(); context.arc(0, 0, pad.drill_nm * scale / 2, 0, Math.PI * 2); context.fill(); }
    context.restore();
  }
}
