"use client";

import { useEffect, useRef } from "react";
import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";

import type { CanonicalBoard } from "@/lib/contracts";

const NM_PER_MM = 1_000_000;

export function PcbThreeView({ board }: { board: CanonicalBoard }) {
  const host = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const element = host.current; if (!element) return;
    const renderer = new THREE.WebGLRenderer({ antialias: true }); renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2)); element.replaceChildren(renderer.domElement);
    const scene = new THREE.Scene(); scene.background = new THREE.Color("#101817");
    const bounds = board.outline.vertices; const minX = Math.min(...bounds.map((point) => point.x)), maxX = Math.max(...bounds.map((point) => point.x)), minY = Math.min(...bounds.map((point) => point.y)), maxY = Math.max(...bounds.map((point) => point.y)); const width = (maxX - minX) / NM_PER_MM, height = (maxY - minY) / NM_PER_MM;
    const camera = new THREE.PerspectiveCamera(38, 1, .1, 1_000); camera.position.set(width * .8, -height * 1.1, Math.max(width, height) * 1.15); camera.lookAt(width / 2, height / 2, 0);
    scene.add(new THREE.HemisphereLight("#d7fbe8", "#0a1511", 2)); const light = new THREE.DirectionalLight("#ffffff", 2); light.position.set(width, -height, Math.max(width, height)); scene.add(light); const controls = new OrbitControls(camera, renderer.domElement); controls.target.set(width / 2, height / 2, 0); controls.enableDamping = true; controls.addEventListener("change", () => renderer.render(scene, camera)); controls.update();
    const boardMesh = new THREE.Mesh(new THREE.BoxGeometry(width, height, 1.6), new THREE.MeshStandardMaterial({ color: "#183c32", roughness: .8 })); boardMesh.position.set(width / 2, height / 2, -.8); scene.add(boardMesh);
    for (const component of board.components) { const kind = board.component_definitions.find((definition) => definition.id === component.definition_id)?.generic_type; const size = kind === "resistor" ? [4.4, 2, 1.8] : kind === "capacitor" ? [3, 2.8, 2.6] : [3.2, 3.2, 3.5]; const material = new THREE.MeshStandardMaterial({ color: kind === "led" ? "#ef4444" : kind === "capacitor" ? "#cbd5e1" : "#d69e52", roughness: .55 }); const mesh = new THREE.Mesh(new THREE.BoxGeometry(...size), material); mesh.position.set((component.position.x - minX) / NM_PER_MM, (component.position.y - minY) / NM_PER_MM, size[2] / 2); mesh.rotation.z = component.rotation_degrees * Math.PI / 180; scene.add(mesh); }
    const resize = () => { const rect = element.getBoundingClientRect(); renderer.setSize(Math.max(1, rect.width), Math.max(1, rect.height), false); camera.aspect = rect.width / Math.max(1, rect.height); camera.updateProjectionMatrix(); renderer.render(scene, camera); }; const observer = new ResizeObserver(resize); observer.observe(element); resize(); return () => { observer.disconnect(); controls.dispose(); renderer.dispose(); element.replaceChildren(); };
  }, [board]);
  return <div aria-label="WebGL 3D PCB view" className="pcb-three-view" ref={host} />;
}
