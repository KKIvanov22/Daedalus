"use client";

import { useEffect, useRef, useState } from "react";
import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { leasePackageModel, approvedModel } from "./package-model-cache";
import { packageSurfaces } from "./package-three-geometry";
import { packageDrills } from "./package-geometry";
import { updateBoardDepthRange } from "./pcb-three-camera";
import { applyPackageModelTransform } from "./package-model-transform";
import type { CanonicalBoard, PointNm } from "@/lib/contracts";
import { footprintBounds } from "./placement-geometry";

const NM_PER_MM = 1_000_000;
const TOP_COPPER_Z = 0.055;
function boardShaderMaterial() {
  return new THREE.MeshStandardMaterial({ color: "#173b31", roughness: .75, metalness: .05 });
}

function solderMaskShaderMaterial() {
  return new THREE.MeshPhysicalMaterial({ color: "#176348", roughness: .4, metalness: .08, clearcoat: .65, clearcoatRoughness: .3, side: THREE.DoubleSide });
}

function copperShaderMaterial() {
  return new THREE.MeshStandardMaterial({ color: "#d69e52", metalness: .65, roughness: .3, side: THREE.DoubleSide });
}

function lineGeometry(
  start: PointNm,
  end: PointNm,
  minX: number,
  minY: number,
  z: number,
) {
  return new THREE.BufferGeometry().setFromPoints([
    new THREE.Vector3(
      (start.x - minX) / NM_PER_MM,
      (start.y - minY) / NM_PER_MM,
      z,
    ),
    new THREE.Vector3(
      (end.x - minX) / NM_PER_MM,
      (end.y - minY) / NM_PER_MM,
      z,
    ),
  ]);
}

function boardShape(board: CanonicalBoard, minX: number, minY: number) {
  const shape = new THREE.Shape();
  const drawPolygon = (path: THREE.Shape | THREE.Path, vertices: PointNm[]) => {
    vertices.forEach((point, index) => {
      const x = (point.x - minX) / NM_PER_MM,
        y = (point.y - minY) / NM_PER_MM;
      if (index === 0) path.moveTo(x, y);
      else path.lineTo(x, y);
    });
    path.closePath();
  };
  drawPolygon(shape, board.outline.vertices);
  const drills = [...packageDrills(board), ...board.vias.filter(via => !via.via_type || via.via_type === "through").map(via => ({ position: via.position, diameter_nm: via.drill_nm ?? 0 }))];
  const seen = new Set<string>();
  for (const drill of drills) {
    const key = `${drill.position.x}:${drill.position.y}:${drill.diameter_nm}`;
    if (!drill.diameter_nm || seen.has(key)) continue;
    seen.add(key);
    const hole = new THREE.Path();
    hole.absarc((drill.position.x - minX) / NM_PER_MM, (drill.position.y - minY) / NM_PER_MM, drill.diameter_nm / NM_PER_MM / 2, 0, Math.PI * 2, true);
    shape.holes.push(hole);
  }
  for (const cutout of board.cutouts ?? []) {
    const hole = new THREE.Path();
    drawPolygon(hole, cutout.vertices);
    shape.holes.push(hole);
  }
  return shape;
}

type Props = { board: CanonicalBoard; selectedId: string | null; onSelect: (id: string | null) => void; onMove: (id: string, position: PointNm) => void; onPlace: (position: PointNm) => void; onSurfaceAction?: (position: PointNm) => void; routeAnchor?: PointNm | null; placementFootprint?: CanonicalBoard["footprint_definitions"][number] };
export function PcbThreeView({ board, selectedId, onSelect, onMove, onPlace, onSurfaceAction, routeAnchor, placementFootprint }: Props) {
  const host = useRef<HTMLDivElement>(null);
  const [modelStatus, setModelStatus] = useState({ loading: 0, failed: 0, missing: 0 });
  const callbacks = useRef({ onSelect, onMove, onPlace, onSurfaceAction, routeAnchor });
  const selectionId = useRef(selectedId);
  const selectObject = useRef<(id: string | null) => void>(() => {});
  const cameraState = useRef<{ position: THREE.Vector3; target: THREE.Vector3 } | null>(null);
  useEffect(() => { callbacks.current = { onSelect, onMove, onPlace, onSurfaceAction, routeAnchor }; }, [onSelect, onMove, onPlace, onSurfaceAction, routeAnchor]);
  useEffect(() => { selectionId.current = selectedId; selectObject.current(selectedId); }, [selectedId]);
  useEffect(() => {
    const element = host.current;
    if (!element || board.outline.vertices.length < 3) return;
    const stackupThickness = board.layers.reduce((sum, layer) => sum + (layer.thickness_nm ?? 0), 0);
    const thickness = (stackupThickness || board.thickness_nm || 1_600_000) / NM_PER_MM;
    const releaseModels: Array<() => void> = [];
    const status = { loading: 0, failed: 0, missing: 0 };
    let renderer: THREE.WebGLRenderer;
    try {
      renderer = new THREE.WebGLRenderer({ antialias: true });
    } catch {
      element.textContent = "3D graphics are unavailable on this device. Switch to 2D view to continue editing.";
      return () => { element.replaceChildren(); };
    }
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    renderer.outputColorSpace = THREE.SRGBColorSpace;
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 1.15;
    element.replaceChildren(renderer.domElement);
    const scene = new THREE.Scene();
    scene.background = new THREE.Color("#ffffff");
    const xs = board.outline.vertices.map((point) => point.x),
      ys = board.outline.vertices.map((point) => point.y),
      minX = Math.min(...xs),
      maxX = Math.max(...xs),
      minY = Math.min(...ys),
      maxY = Math.max(...ys),
      width = (maxX - minX) / NM_PER_MM,
      height = (maxY - minY) / NM_PER_MM,
      centerX = width / 2,
      centerY = height / 2;
    const camera = new THREE.PerspectiveCamera(38, 1, 0.1, 1_000);
    camera.up.set(0, 0, 1);
    camera.position.set(
      width * 0.8,
      -height * 1.1,
      Math.max(width, height) * 1.15,
    );
    camera.lookAt(centerX, centerY, -0.6);
    scene.add(new THREE.HemisphereLight("#ffffff", "#b8c3cc", 2.4));
    const light = new THREE.DirectionalLight("#ffffff", 2);
    light.position.set(width, -height, Math.max(width, height));
    scene.add(light);
    const fill = new THREE.DirectionalLight("#e3edff", 1.5);
    fill.position.set(-width, height, 30);
    scene.add(fill);
    const controls = new OrbitControls(camera, renderer.domElement);
    controls.target.set(centerX, centerY, -0.6);
    controls.enableDamping = false;
    if (cameraState.current) { camera.position.copy(cameraState.current.position); controls.target.copy(cameraState.current.target); }
    const render = () => {
      // Keep useful depth precision as board size and orbit distance change.
      // A fixed 0.1 mm near plane causes copper/board surfaces to fight on
      // larger boards viewed from several hundred millimetres away.
      updateBoardDepthRange(camera, controls.target, width, height);
      renderer.render(scene, camera);
    };
    controls.addEventListener("change", render);
    controls.update();
    const shape = boardShape(board, minX, minY);
    const substrate = new THREE.Mesh(
      new THREE.ExtrudeGeometry(shape, { depth: thickness, bevelEnabled: false }),
      [solderMaskShaderMaterial(), boardShaderMaterial()],
    );
    substrate.position.z = -thickness;
    scene.add(substrate);
    const copperSurfaceMaterial = copperShaderMaterial(),
      copperMaterial = new THREE.LineBasicMaterial({ color: "#d69e52" }),
      silkMaterial = new THREE.LineBasicMaterial({ color: "#edf7f1" });
    let disposed = false;
    const publishStatus = () => { if (!disposed) setModelStatus({ ...status }); };
    const componentObjects = new Map<string, THREE.Object3D>();
    const selection = new THREE.BoxHelper(new THREE.Object3D(), 0x007d99);
    selection.visible = false;
    scene.add(selection);
    selectObject.current = (id) => {
      const object = id ? componentObjects.get(id) : undefined;
      selection.visible = Boolean(object);
      if (object) selection.setFromObject(object);
      render();
    };
    const copperLayers = board.layers
      .filter((layer) => layer.enabled && layer.kind.startsWith("copper"))
      .sort((left, right) => left.order - right.order);
    const copperZ = (layerId: string) =>
      copperLayers.findIndex((layer) => layer.id === layerId) <= 0
        ? TOP_COPPER_Z
        : -thickness - .055;
    for (const trace of board.traces)
      for (const segment of trace.segments)
        scene.add(
          new THREE.Line(
            lineGeometry(
              segment.start,
              segment.end,
              minX,
              minY,
              copperZ(trace.layer_id),
            ),
            copperMaterial,
          ),
        );
    for (const via of board.vias) {
      if (via.plated === false) continue;
      const radius = (via.drill_nm ?? 0) / NM_PER_MM / 2;
      const outer = via.diameter_nm / NM_PER_MM / 2;
      const barrel = new THREE.Mesh(
        new THREE.CylinderGeometry(radius, radius, thickness, 24, 1, true),
        copperSurfaceMaterial,
      );
      barrel.position.set(
        (via.position.x - minX) / NM_PER_MM,
        (via.position.y - minY) / NM_PER_MM,
        -thickness / 2,
      );
      barrel.rotation.x = Math.PI / 2;
      scene.add(barrel);
      for (const z of [.055, -thickness - .055]) {
        const annulus = new THREE.Mesh(new THREE.RingGeometry(radius, outer, 24), copperSurfaceMaterial);
        annulus.position.set(barrel.position.x, barrel.position.y, z);
        if (z < 0) annulus.rotation.x = Math.PI;
        scene.add(annulus);
      }
    }
    for (const graphic of board.graphics ?? []) {
      const layer = board.layers.find((item) => item.id === graphic.layer_id);
      if (layer?.kind !== "silkscreen" || graphic.points.length < 2)
        continue;
      const z = layer.name.startsWith("B.") ? -thickness - .075 : 0.075;
      const segmentCount =
        graphic.kind === "polygon"
          ? graphic.points.length
          : graphic.points.length - 1;
      for (let index = 0; index < segmentCount; index += 1)
        scene.add(
          new THREE.Line(
            lineGeometry(
              graphic.points[index],
              graphic.points[(index + 1) % graphic.points.length],
              minX,
              minY,
              z,
            ),
            silkMaterial,
          ),
        );
    }
    for (const component of board.components) {
      const kind = board.component_definitions.find(
        (definition) => definition.id === component.definition_id,
      )?.generic_type;
      const definition = board.component_definitions.find(
        (item) => item.id === component.definition_id,
      );
      const footprint = board.footprint_definitions.find((item) => item.id === component.footprint_id);
      const bounds = footprintBounds(footprint);
      const size: [number, number, number] = [(bounds.maxX - bounds.minX) / NM_PER_MM, (bounds.maxY - bounds.minY) / NM_PER_MM, 1];
      const mesh = new THREE.Mesh(new THREE.BoxGeometry(...size), new THREE.MeshStandardMaterial({ color: "#547565", roughness: .75, transparent: true, opacity: .55 }));
      mesh.position.set((bounds.minX + bounds.maxX) / 2 / NM_PER_MM, (bounds.minY + bounds.maxY) / 2 / NM_PER_MM, .5);
      const root = new THREE.Group();
      root.rotation.order = "ZYX";
      root.position.set((component.position.x - minX) / NM_PER_MM, (component.position.y - minY) / NM_PER_MM, component.side === "bottom" ? -thickness : 0);
      root.rotation.z = component.rotation_degrees * Math.PI / 180;
      if (component.side === "bottom") root.rotation.y = Math.PI;
      if (footprint) root.add(packageSurfaces(footprint, copperLayers[0]?.id, copperLayers.at(-1)?.id, thickness, component.reference, component.value));
      const terminals = board.terminals.filter(terminal => terminal.component_id === component.id);
      const poweredLed = kind === "led" && terminals.length === 2 && terminals.every(terminal => terminal.net_id);
      root.add(mesh); scene.add(root); root.userData.componentId = component.id; componentObjects.set(component.id, root);
      const assets = footprint?.models?.length ? footprint.models : definition?.asset_3d ? [definition.asset_3d] : [];
      let loaded = 0;
      if (!assets.length) status.missing++;
      for (const asset of assets) {
        if (!approvedModel(asset)) { status.failed++; continue; }
        status.loading++;
        const lease = leasePackageModel(asset);
        releaseModels.push(lease.release);
        void lease.ready.then(template => {
          if (disposed) return;
          const model = template.clone(true);
          applyPackageModelTransform(model, asset);
          root.add(model); loaded++; status.loading--;
          mesh.visible = loaded !== assets.length;
          publishStatus(); selectObject.current(selectionId.current); render();
        }, () => { if (!disposed) { status.loading--; status.failed++; publishStatus(); render(); } });
      }
      if (poweredLed) {
        const halo = new THREE.Mesh(
          new THREE.CircleGeometry(3.6, 32),
          new THREE.MeshBasicMaterial({
            color: "#9dff4d",
            transparent: true,
            opacity: 0.24,
            depthWrite: false,
            side: THREE.DoubleSide,
          }),
        );
        halo.position.set(0, 0, TOP_COPPER_Z + 0.01);
        root.add(halo);
        const ledLight = new THREE.PointLight("#b8ff6b", 4, 16, 2);
        ledLight.position.set(0, 0, mesh.position.z + 5);
        root.add(ledLight);
      }
    }
    selectObject.current(selectionId.current);
    const raycaster = new THREE.Raycaster();
    const plane = new THREE.Plane(new THREE.Vector3(0, 0, 1), 0);
    let drag: { id: string; object: THREE.Object3D; origin: THREE.Vector3; offset: THREE.Vector3; startX: number; startY: number } | null = null;
    const bounds = footprintBounds(placementFootprint);
    queueMicrotask(publishStatus);
    const ghost = new THREE.Mesh(new THREE.BoxGeometry((bounds.maxX-bounds.minX)/NM_PER_MM, (bounds.maxY-bounds.minY)/NM_PER_MM, 1.6), new THREE.MeshStandardMaterial({ color: 0x009b85, transparent: true, opacity: .4, depthWrite: false }));
    ghost.visible = false;
    scene.add(ghost);
    const project = (event: { clientX: number; clientY: number }) => {
      const rect = renderer.domElement.getBoundingClientRect();
      raycaster.setFromCamera(new THREE.Vector2((event.clientX-rect.left)/rect.width*2-1, -(event.clientY-rect.top)/rect.height*2+1), camera);
      return raycaster.ray.intersectPlane(plane, new THREE.Vector3());
    };
    const canonical = (p: THREE.Vector3) => ({ x: Math.round((p.x*NM_PER_MM+minX)/100_000)*100_000, y: Math.round((p.y*NM_PER_MM+minY)/100_000)*100_000 });
    const down = (event: globalThis.PointerEvent) => {
      if (event.button !== 0) return;
      const point = project(event);
      if (!point) return;
      element.focus();
      if (placementFootprint) { event.stopImmediatePropagation(); callbacks.current.onPlace(canonical(point)); return; }
      if (callbacks.current.onSurfaceAction) { event.stopImmediatePropagation(); callbacks.current.onSurfaceAction(canonical(point)); return; }
      const hit = raycaster.intersectObjects([...componentObjects.values()], true).find(hit => {
        let node: THREE.Object3D | null = hit.object;
        while (node) { if (!node.visible) return false; node = node.parent; }
        return true;
      });
      let object: THREE.Object3D | undefined = hit?.object;
      while (object && !object.userData.componentId) object = object.parent ?? undefined;
      if (!object) { callbacks.current.onSelect(null); selectObject.current(null); return; }
      const id = object.userData.componentId as string;
      callbacks.current.onSelect(id);
      selectObject.current(id);
      event.stopImmediatePropagation();
      if (board.components.find(c => c.id === id)?.locked) return;
      drag = { id, object, origin: object.position.clone(), offset: object.position.clone().sub(point), startX: event.clientX, startY: event.clientY };
      controls.enabled = false;
      renderer.domElement.setPointerCapture(event.pointerId);
    };
    const move = (event: globalThis.PointerEvent | DragEvent) => {
      const point = project(event);
      if (!point) return;
      if (drag) {
        const target = point.add(drag.offset);
        drag.object.position.set(Math.round(target.x*10)/10, Math.round(target.y*10)/10, drag.origin.z);
        selection.setFromObject(drag.object);
      } else if (placementFootprint) {
        ghost.visible = true;
        ghost.position.set(Math.round(point.x*10)/10+(bounds.minX+bounds.maxX)/2/NM_PER_MM, Math.round(point.y*10)/10+(bounds.minY+bounds.maxY)/2/NM_PER_MM, 1);
      }
      guide.visible = Boolean(callbacks.current.routeAnchor);
      if (callbacks.current.routeAnchor) {
        const start = callbacks.current.routeAnchor;
        guide.geometry.setFromPoints([new THREE.Vector3((start.x-minX)/NM_PER_MM,(start.y-minY)/NM_PER_MM,.1),new THREE.Vector3(point.x,point.y,.1)]);
      }
      render();
    };
    const end = (event: globalThis.PointerEvent) => {
      if (!drag) return;
      const current = drag;
      drag = null;
      controls.enabled = true;
      if (renderer.domElement.hasPointerCapture(event.pointerId)) renderer.domElement.releasePointerCapture(event.pointerId);
      if (event.type === "pointercancel" || Math.hypot(event.clientX-current.startX,event.clientY-current.startY)<3) current.object.position.copy(current.origin);
      else {
        const component = board.components.find(c => c.id === current.id)!;
        callbacks.current.onMove(current.id, { x: Math.round((component.position.x+(current.object.position.x-current.origin.x)*NM_PER_MM)/100_000)*100_000, y: Math.round((component.position.y+(current.object.position.y-current.origin.y)*NM_PER_MM)/100_000)*100_000 });
      }
      selection.setFromObject(current.object);
      render();
    };
    const cancel = (event: KeyboardEvent) => { if (event.key === "Escape" && drag) { drag.object.position.copy(drag.origin); drag = null; controls.enabled = true; selection.visible = false; render(); } };
    const leave = () => { ghost.visible = false; render(); };
    const over = (event: DragEvent) => { if (placementFootprint && event.dataTransfer?.types.includes("application/x-pcb-component")) { event.preventDefault(); move(event); } };
    const drop = (event: DragEvent) => { if (!placementFootprint || !event.dataTransfer?.types.includes("application/x-pcb-component")) return; event.preventDefault(); const p = project(event); if (p) callbacks.current.onPlace(canonical(p)); leave(); };
    const canvas = renderer.domElement;
    const guide = new THREE.Line(new THREE.BufferGeometry(), new THREE.LineDashedMaterial({ color: 0x007d99, dashSize: 1, gapSize: .5 }));
    guide.visible = false;
    scene.add(guide);
    canvas.addEventListener("pointerdown", down, true);
    canvas.addEventListener("pointermove", move);
    canvas.addEventListener("pointerup", end);
    canvas.addEventListener("pointercancel", end);
    canvas.addEventListener("pointerleave", leave);
    canvas.addEventListener("dragover", over);
    canvas.addEventListener("dragleave", leave);
    canvas.addEventListener("drop", drop);
    window.addEventListener("keydown", cancel);
    const resize = () => {
      const rect = element.getBoundingClientRect();
      renderer.setSize(
        Math.max(1, rect.width),
        Math.max(1, rect.height),
        false,
      );
      camera.aspect = rect.width / Math.max(1, rect.height);
      camera.updateProjectionMatrix();
      render();
    };
    const observer = new ResizeObserver(resize);
    observer.observe(element);
    resize();
    return () => {
      disposed = true;
      cameraState.current = { position: camera.position.clone(), target: controls.target.clone() };
      canvas.removeEventListener("pointerdown", down, true);
      canvas.removeEventListener("pointermove", move);
      canvas.removeEventListener("pointerup", end);
      canvas.removeEventListener("pointercancel", end);
      canvas.removeEventListener("pointerleave", leave);
      canvas.removeEventListener("dragover", over);
      canvas.removeEventListener("dragleave", leave);
      canvas.removeEventListener("drop", drop);
      window.removeEventListener("keydown", cancel);
      observer.disconnect();
      controls.removeEventListener("change", render);
      controls.dispose();
      scene.traverse(node => { if ((node instanceof THREE.Mesh || node instanceof THREE.Line) && !node.userData.sharedPackageResource) {
        node.geometry.dispose();
        for (const material of Array.isArray(node.material) ? node.material : [node.material]) {
          for (const value of Object.values(material)) if (value instanceof THREE.Texture) value.dispose();
          material.dispose();
        }
      } });
      releaseModels.forEach(release => release());
      renderer.dispose();
      renderer.forceContextLoss();
      element.replaceChildren();
    };
  }, [board, placementFootprint]);
  return (
    <div className="pcb-three-view" style={{ position: "relative" }}>
      <div aria-label="3D PCB editor: drag components to move, drag empty space to orbit, right-drag to pan, scroll to zoom" tabIndex={0} style={{ width: "100%", height: "100%" }} ref={host} />
      {(modelStatus.loading > 0 || modelStatus.failed > 0 || modelStatus.missing > 0) && <p role="status" style={{ position: "absolute", left: 12, bottom: 12, margin: 0, padding: "6px 10px", background: "#10231c", color: "#edf7f1", fontSize: 12, pointerEvents: "none" }}>
        {modelStatus.loading > 0 ? `Loading ${modelStatus.loading} model(s). ` : ""}{modelStatus.failed > 0 ? `${modelStatus.failed} model(s) unavailable. ` : ""}{modelStatus.missing > 0 ? `${modelStatus.missing} component(s) have no model. ` : ""}Footprint geometry remains available.
      </p>}
    </div>
  );
}
