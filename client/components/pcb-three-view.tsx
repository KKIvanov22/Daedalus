"use client";

import { useEffect, useRef } from "react";
import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import type { CanonicalBoard, PointNm } from "@/lib/contracts";
import { footprintBounds } from "./placement-geometry";

const NM_PER_MM = 1_000_000;
const TOP_COPPER_Z = 0.055;
const BOTTOM_COPPER_Z = -1.655;
const modelCache = new Map<string, Promise<THREE.Object3D>>();

type GlbAsset = NonNullable<CanonicalBoard["component_definitions"][number]["asset_3d"]>;

function isGlbAsset(asset: CanonicalBoard["component_definitions"][number]["asset_3d"]): asset is GlbAsset {
  return Boolean(
    asset &&
      (asset.format === undefined || asset.format === "glb") &&
      /^\/models\/mcu\/[a-z0-9][a-z0-9-]*\.glb$/.test(asset.uri) &&
      /^[a-f0-9]{64}$/.test(asset.sha256),
  );
}

function loadGlbModel(uri: string) {
  const existing = modelCache.get(uri);
  if (existing) return existing;
  const pending = new Promise<THREE.Object3D>((resolve, reject) => {
    new GLTFLoader().load(uri, (gltf) => resolve(gltf.scene), undefined, reject);
  });
  modelCache.set(uri, pending);
  pending.catch(() => modelCache.delete(uri));
  return pending;
}

function boardShaderMaterial() {
  return new THREE.MeshStandardMaterial({ color: "#173b31", roughness: .75, metalness: .05 });
}

function solderMaskShaderMaterial() {
  return new THREE.MeshPhysicalMaterial({ color: "#176348", roughness: .4, metalness: .08, clearcoat: .65, clearcoatRoughness: .3, side: THREE.DoubleSide });
}

function copperShaderMaterial() {
  return new THREE.MeshStandardMaterial({ color: "#d69e52", metalness: .65, roughness: .3 });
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
  const callbacks = useRef({ onSelect, onMove, onPlace, onSurfaceAction, routeAnchor });
  const selectionId = useRef(selectedId);
  const selectObject = useRef<(id: string | null) => void>(() => {});
  const cameraState = useRef<{ position: THREE.Vector3; target: THREE.Vector3 } | null>(null);
  useEffect(() => { callbacks.current = { onSelect, onMove, onPlace, onSurfaceAction, routeAnchor }; }, [onSelect, onMove, onPlace, onSurfaceAction, routeAnchor]);
  useEffect(() => { selectionId.current = selectedId; selectObject.current(selectedId); }, [selectedId]);
  useEffect(() => {
    const element = host.current;
    if (!element || board.outline.vertices.length < 3) return;
    const renderer = new THREE.WebGLRenderer({ antialias: true });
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
    const render = () => renderer.render(scene, camera);
    controls.addEventListener("change", render);
    controls.update();
    const shape = boardShape(board, minX, minY);
    const substrate = new THREE.Mesh(
      new THREE.ExtrudeGeometry(shape, { depth: 1.6, bevelEnabled: false }),
      boardShaderMaterial(),
    );
    substrate.position.z = -1.6;
    scene.add(substrate);
    const maskMaterial = solderMaskShaderMaterial();
    for (const z of [0.018, -1.618]) {
      const mask = new THREE.Mesh(new THREE.ShapeGeometry(shape), maskMaterial);
      mask.position.z = z;
      scene.add(mask);
    }
    const copperSurfaceMaterial = copperShaderMaterial(),
      copperMaterial = new THREE.LineBasicMaterial({ color: "#d69e52" }),
      silkMaterial = new THREE.LineBasicMaterial({ color: "#edf7f1" });
    let disposed = false;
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
        : BOTTOM_COPPER_Z;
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
    for (const terminal of board.terminals) {
      const pad = new THREE.Mesh(
        new THREE.CylinderGeometry(
          Math.max(0.08, terminal.radius_nm / NM_PER_MM),
          Math.max(0.08, terminal.radius_nm / NM_PER_MM),
          0.035,
          20,
        ),
        copperSurfaceMaterial,
      );
      pad.position.set(
        (terminal.position.x - minX) / NM_PER_MM,
        (terminal.position.y - minY) / NM_PER_MM,
        TOP_COPPER_Z,
      );
      pad.rotation.x = Math.PI / 2;
      scene.add(pad);
    }
    for (const via of board.vias) {
      const radius = via.diameter_nm / NM_PER_MM / 2;
      const barrel = new THREE.Mesh(
        new THREE.CylinderGeometry(radius, radius, 1.78, 20),
        copperSurfaceMaterial,
      );
      barrel.position.set(
        (via.position.x - minX) / NM_PER_MM,
        (via.position.y - minY) / NM_PER_MM,
        -0.8,
      );
      barrel.rotation.x = Math.PI / 2;
      scene.add(barrel);
    }
    for (const graphic of board.graphics ?? []) {
      const layer = board.layers.find((item) => item.id === graphic.layer_id);
      if (layer?.kind !== "silkscreen" || graphic.points.length < 2)
        continue;
      const z = layer.name.startsWith("B.") ? -1.675 : 0.075;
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
      const modulePads = footprint?.pads ?? [];
      const moduleWidth = modulePads.length ? Math.max(...modulePads.map((pad) => Math.abs(pad.local_position.x))) * 2 / NM_PER_MM + 4 : 0;
      const moduleHeight = modulePads.length ? Math.max(...modulePads.map((pad) => Math.abs(pad.local_position.y))) * 2 / NM_PER_MM + 4 : 0;
      const isModule = ["esp32_devkit_v1", "raspberry_pi_pico", "arduino_nano"].includes(kind ?? "");
      const size: [number, number, number] =
        isModule
          ? [moduleWidth, moduleHeight, 2]
          : kind === "resistor"
          ? [4.4, 2, 1.8]
          : kind === "capacitor"
            ? [3, 2.8, 2.6]
            : [3.2, 3.2, 3.5];
      const terminals = board.terminals.filter(
        (terminal) => terminal.component_id === component.id,
      );
      const poweredLed =
        kind === "led" &&
        terminals.length === 2 &&
        terminals.every((terminal) => terminal.net_id);
      const material = new THREE.MeshStandardMaterial({
        color: poweredLed ? "#b8ff6b" : isModule ? "#1d7a55" : kind === "led" ? "#ef4444" : kind === "capacitor" ? "#cbd5e1" : "#d69e52",
        emissive: poweredLed ? "#82e63b" : "#000000",
        emissiveIntensity: poweredLed ? 2.2 : 0,
        roughness: 0.55,
      });
      const mesh = new THREE.Mesh(new THREE.BoxGeometry(...size), material);
      const root = new THREE.Group();
      root.position.set(
        (component.position.x - minX) / NM_PER_MM,
        (component.position.y - minY) / NM_PER_MM,
        component.side === "bottom" ? -1.6 : 0,
      );
      root.rotation.z = (component.rotation_degrees * Math.PI) / 180;
      if (component.side === "bottom") root.rotation.y = Math.PI;
      mesh.position.z = size[2] / 2;
      if (isModule) {
        const detailMaterial = new THREE.MeshStandardMaterial({ color: "#111827", roughness: 0.72 });
        const metalMaterial = new THREE.MeshStandardMaterial({ color: "#b7bec5", metalness: 0.8, roughness: 0.38 });
        const usb = new THREE.Mesh(new THREE.BoxGeometry(Math.min(7, size[0] * .42), 3.8, 2.4), metalMaterial);
        usb.position.set(0, -size[1] * .39, size[2] / 2 + 1.2);
        const controller = new THREE.Mesh(new THREE.BoxGeometry(Math.min(8, size[0] * .48), Math.min(8, size[1] * .2), 1.2), detailMaterial);
        controller.position.set(0, 0, size[2] / 2 + .6);
        const radio = new THREE.Mesh(new THREE.BoxGeometry(Math.min(12, size[0] * .7), Math.min(10, size[1] * .24), 1), new THREE.MeshStandardMaterial({ color: "#8b9a9b", roughness: .65 }));
        radio.position.set(0, size[1] * .24, size[2] / 2 + .5);
        mesh.add(usb, controller, radio);
        for (const x of [-size[0] * .42, size[0] * .42]) {
          const header = new THREE.Mesh(new THREE.BoxGeometry(1.4, size[1] * .76, 2.2), detailMaterial);
          header.position.set(x, 0, size[2] / 2 + 1.1);
          mesh.add(header);
        }
      }
      root.add(mesh);
      scene.add(root);
      root.userData.componentId = component.id;
      componentObjects.set(component.id, root);
      const asset = definition?.asset_3d;
      if (isGlbAsset(asset)) void loadGlbModel(asset.uri).then(
        (template) => {
          if (disposed) return;
          const model = template.clone(true);
          model.traverse(node => { if (node instanceof THREE.Mesh) { node.geometry = node.geometry.clone(); node.material = Array.isArray(node.material) ? node.material.map(m => m.clone()) : node.material.clone(); } });
          const [tx, ty, tz] = asset.translation_mm ?? [0, 0, 0];
          const [rx, ry, rz] = asset.rotation_deg ?? [0, 0, 0];
          const [sx, sy, sz] = asset.scale ?? [1, 1, 1];
          model.position.set(tx, ty, tz);
          model.rotation.set((rx * Math.PI) / 180, (ry * Math.PI) / 180, rz * Math.PI / 180);
          model.scale.set(sx, sy, sz);
          model.traverse((node) => { if (node instanceof THREE.Mesh) { node.castShadow = true; node.receiveShadow = true; } });
          mesh.visible = false;
          root.add(model);
          selectObject.current(selectionId.current);
          render();
        },
        () => render(),
      );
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
      scene.traverse(node => { if (node instanceof THREE.Mesh || node instanceof THREE.Line) { node.geometry.dispose(); const materials = Array.isArray(node.material) ? node.material : [node.material]; materials.forEach(m => m.dispose()); } });
      renderer.dispose();
      element.replaceChildren();
    };
  }, [board, placementFootprint]);
  return (
    <div aria-label="3D PCB editor: drag components to move, drag empty space to orbit, right-drag to pan, scroll to zoom" tabIndex={0} className="pcb-three-view" ref={host} />
  );
}
