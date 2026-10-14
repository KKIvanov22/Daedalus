/** Conservative screen-space rejection for canvas primitives. */
export function segmentInViewport(
  start: { x: number; y: number },
  end: { x: number; y: number },
  width: number,
  height: number,
  padding: number,
): boolean {
  return Math.max(start.x, end.x) >= -padding && Math.min(start.x, end.x) <= width + padding &&
    Math.max(start.y, end.y) >= -padding && Math.min(start.y, end.y) <= height + padding;
}

export function circleInViewport(
  center: { x: number; y: number },
  radius: number,
  width: number,
  height: number,
): boolean {
  return center.x + radius >= 0 && center.x - radius <= width &&
    center.y + radius >= 0 && center.y - radius <= height;
}
