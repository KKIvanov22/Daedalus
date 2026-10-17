import * as THREE from "three";
import type { PackageFootprint } from "../lib/contracts";
import { padOutline } from "./package-geometry";

const MM = 1_000_000;
export function packageSurfaces(footprint: PackageFootprint, topLayerId: string | undefined, bottomLayerId: string | undefined, thickness: number, reference: string, value: string) {
  const root = new THREE.Group();
  const copper = new THREE.MeshStandardMaterial({ color: "#d69e52", metalness: .65, roughness: .3, side: THREE.DoubleSide });
  const silk = new THREE.LineBasicMaterial({ color: "#edf7f1" });
  for (const pad of footprint.pads ?? []) {
    if (pad.plated === false) continue;
    const points = padOutline(pad);
    if (points.length < 3) continue;
    const shape = new THREE.Shape(points.map(p => new THREE.Vector2(p.x / MM, p.y / MM)));
    if (pad.drill_nm) {
      const hole = new THREE.Path();
      hole.absarc(pad.local_position.x / MM, pad.local_position.y / MM, pad.drill_nm / MM / 2, 0, Math.PI * 2, true);
      shape.holes.push(hole);
    }
    const geometry = new THREE.ShapeGeometry(shape, 24);
    for (const [layerId, z] of [[topLayerId, .055], [bottomLayerId, -thickness - .055]] as const) {
      if (layerId && pad.copper_layer_ids?.includes(layerId)) {
        const mesh = new THREE.Mesh(geometry, copper); mesh.position.z = z; root.add(mesh);
      }
    }
    if (pad.drill_nm && (pad.copper_layer_ids?.length ?? 0) > 1) {
      const radius = pad.drill_nm / MM / 2;
      const barrel = new THREE.Mesh(new THREE.CylinderGeometry(radius, radius, thickness, 24, 1, true), copper);
      barrel.rotation.x = Math.PI / 2;
      barrel.position.set(pad.local_position.x / MM, pad.local_position.y / MM, -thickness / 2);
      root.add(barrel);
    }
  }
  for (const graphic of footprint.graphics ?? []) {
    if (graphic.layer !== "silkscreen" || graphic.hidden || !graphic.points.length) continue;
    const points = graphic.points.map(p => new THREE.Vector3(p.x / MM, p.y / MM, .075));
    if (graphic.kind === "text") {
      const text = (graphic.text ?? "").replaceAll("${REFERENCE}", reference).replaceAll("%R", reference).replaceAll("${VALUE}", value);
      if (!text) continue;
      const canvas = document.createElement("canvas"); canvas.width = Math.min(2048, Math.max(128, text.length * 64)); canvas.height = 128;
      const context = canvas.getContext("2d");
      if (!context) continue;
      context.font = "80px monospace"; context.fillStyle = "#edf7f1"; context.textAlign = "center"; context.textBaseline = "middle";
      context.fillText(text, canvas.width / 2, canvas.height / 2);
      const texture = new THREE.CanvasTexture(canvas);
      const height = (graphic.text_size_nm ?? MM) / MM * 1.6;
      const label = new THREE.Mesh(new THREE.PlaneGeometry(height * canvas.width / canvas.height, height), new THREE.MeshBasicMaterial({ map: texture, transparent: true, depthWrite: false, side: THREE.DoubleSide }));
      label.position.copy(points[0]); label.rotation.z = (graphic.rotation_degrees ?? 0) * Math.PI / 180;
      // The editor's positive Y points down the board.
      label.scale.y = -1; root.add(label);
      continue;
    }
    if (graphic.kind === "rectangle" && points.length === 2) {
      const [a, b] = points; points.splice(0, 2, a, new THREE.Vector3(b.x, a.y, a.z), b, new THREE.Vector3(a.x, b.y, a.z), a);
    } else if (graphic.kind === "circle") {
      const center = points[0], radius = (graphic.radius_nm ?? 0) / MM;
      points.splice(0, points.length, ...Array.from({ length: 65 }, (_, i) => new THREE.Vector3(center.x + Math.cos(i * Math.PI / 32) * radius, center.y + Math.sin(i * Math.PI / 32) * radius, center.z)));
    } else if (graphic.kind === "polygon") points.push(points[0]);
    if (points.length >= 2) root.add(new THREE.Line(new THREE.BufferGeometry().setFromPoints(points), silk));
  }
  return root;
}
