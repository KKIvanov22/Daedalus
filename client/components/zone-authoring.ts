import type { CanonicalBoard, PointNm } from "../lib/contracts";

type Segment = { start: PointNm; end: PointNm };

function cross(a: PointNm, b: PointNm, c: PointNm): number {
  return (b.x - a.x) * (c.y - a.y) - (b.y - a.y) * (c.x - a.x);
}

function onSegment(a: PointNm, point: PointNm, b: PointNm): boolean {
  return cross(a, point, b) === 0 &&
    point.x >= Math.min(a.x, b.x) && point.x <= Math.max(a.x, b.x) &&
    point.y >= Math.min(a.y, b.y) && point.y <= Math.max(a.y, b.y);
}

function intersects(first: Segment, second: Segment): boolean {
  const { start: a, end: b } = first;
  const { start: c, end: d } = second;
  const abC = cross(a, b, c), abD = cross(a, b, d);
  const cdA = cross(c, d, a), cdB = cross(c, d, b);
  if (abC === 0 && onSegment(a, c, b)) return true;
  if (abD === 0 && onSegment(a, d, b)) return true;
  if (cdA === 0 && onSegment(c, a, d)) return true;
  if (cdB === 0 && onSegment(c, b, d)) return true;
  return (abC > 0) !== (abD > 0) && (cdA > 0) !== (cdB > 0);
}

function edges(vertices: readonly PointNm[]): Segment[] {
  return vertices.map((start, index) => ({ start, end: vertices[(index + 1) % vertices.length] }));
}

function strictlyContains(vertices: readonly PointNm[], point: PointNm): boolean {
  if (edges(vertices).some(edge => onSegment(edge.start, point, edge.end))) return false;
  let inside = false;
  for (const edge of edges(vertices)) {
    const { start: a, end: b } = edge;
    if ((a.y > point.y) !== (b.y > point.y) &&
      point.x < ((b.x - a.x) * (point.y - a.y)) / (b.y - a.y) + a.x) inside = !inside;
  }
  return inside;
}

function simplePolygonIssue(vertices: readonly PointNm[], name: string): string | null {
  if (vertices.length < 3 || vertices.length > 1_000) return `${name} needs 3 to 1,000 vertices.`;
  if (vertices.some(vertex => !Number.isSafeInteger(vertex.x) || !Number.isSafeInteger(vertex.y))) return `${name} coordinates must be safe integer nanometres.`;
  const sides = edges(vertices);
  if (sides.some(edge => edge.start.x === edge.end.x && edge.start.y === edge.end.y)) return `${name} has a zero-length edge.`;
  const doubleArea = vertices.reduce((sum, vertex, index) => {
    const next = vertices[(index + 1) % vertices.length];
    return sum + vertex.x * next.y - next.x * vertex.y;
  }, 0);
  if (!Number.isFinite(doubleArea) || Math.abs(doubleArea) < 1) return `${name} must enclose an area.`;
  for (let index = 0; index < sides.length; index += 1) {
    for (let other = index + 1; other < sides.length; other += 1) {
      if (other === index + 1 || (index === 0 && other === sides.length - 1)) continue;
      if (intersects(sides[index], sides[other])) return `${name} cannot cross itself.`;
    }
  }
  return null;
}

function ringsTouch(first: readonly PointNm[], second: readonly PointNm[]): boolean {
  return edges(first).some(a => edges(second).some(b => intersects(a, b)));
}

export function zoneGeometryIssue(board: Pick<CanonicalBoard, "outline" | "cutouts">, outline: readonly PointNm[], holes: readonly (readonly PointNm[])[]): string | null {
  const polygonIssue = simplePolygonIssue(outline, "Zone outline");
  if (polygonIssue) return polygonIssue;
  if (outline.some(vertex => !strictlyContains(board.outline.vertices, vertex)) || ringsTouch(outline, board.outline.vertices))
    return "Zone outline must stay strictly inside the board.";
  for (const cutout of board.cutouts ?? []) {
    if (outline.some(vertex => strictlyContains(cutout.vertices, vertex)) || ringsTouch(outline, cutout.vertices))
      return "Zone outline cannot cross a board cutout.";
  }
  for (let index = 0; index < holes.length; index += 1) {
    const hole = holes[index];
    const issue = simplePolygonIssue(hole, `Hole ${index + 1}`);
    if (issue) return issue;
    if (hole.some(vertex => !strictlyContains(outline, vertex)) || ringsTouch(hole, outline))
      return `Hole ${index + 1} must stay strictly inside the zone.`;
    for (const other of holes.slice(0, index)) {
      if (ringsTouch(hole, other) || strictlyContains(hole, other[0]) || strictlyContains(other, hole[0]))
        return "Zone holes cannot overlap or touch.";
    }
  }
  return null;
}
