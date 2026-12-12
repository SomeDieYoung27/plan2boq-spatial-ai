import { useEffect, useRef } from "react";
import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import type {
  AuditFinding,
  ColorMode,
  SceneAsset,
  SceneData,
  WorldGeom,
} from "../types/spatial";

interface Props {
  sceneData: SceneData | null;
  colorMode: ColorMode;
  showPointCloud: boolean;
  showObserved: boolean;
  showClearance: boolean;
  sectionCutZ: number;
  selectedAssetId: string | null;
  selectedFinding: AuditFinding | null;
  onSelectAsset: (assetId: string | null) => void;
}

const VERDICT_COLORS: Record<string, number> = {
  pass: 0x10b981,
  review: 0xf59e0b,
  fail: 0xef4444,
};

const TYPE_COLORS: Record<string, number> = {
  slab: 0x334155,
  wall: 0x475569,
  pipe_run: 0x38bdf8,
  valve: 0xa855f7,
  pump: 0x06b6d4,
  equipment: 0x0ea5e9,
  switchgear: 0xf97316,
  cable_tray: 0xeab308,
  duct: 0x60a5fa,
  clearance_zone: 0xf59e0b,
};

const PROV_COLORS: Record<string, number> = {
  measured: 0x10b981,
  derived: 0x38bdf8,
  schedule: 0x818cf8,
  assumed: 0xf59e0b,
  user: 0xec4899,
};

// Map CAD Z-up (x, y, z) -> Three.js Y-up (x, z, -y)
function cadToThree(p: [number, number, number]): THREE.Vector3 {
  return new THREE.Vector3(p[0], p[2], -p[1]);
}

function assetColor(asset: SceneAsset, mode: ColorMode): number {
  if (asset.asset_type === "slab") return 0x1e293b;
  if (asset.asset_type === "clearance_zone") return 0xf59e0b;
  if (mode === "verdict") return VERDICT_COLORS[asset.verdict] ?? 0x64748b;
  if (mode === "provenance") return PROV_COLORS[asset.provenance] ?? 0x64748b;
  return TYPE_COLORS[asset.asset_type] ?? 0x94a3b8;
}

function buildMeshForGeom(
  geom: WorldGeom,
  material: THREE.Material
): THREE.Mesh | null {
  if (geom.kind === "cylinder3d") {
    const start = cadToThree(geom.start);
    const end = cadToThree(geom.end);
    const dir = new THREE.Vector3().subVectors(end, start);
    const len = dir.length();
    if (len < 1e-4) return null;
    const cylGeo = new THREE.CylinderGeometry(geom.radius_m, geom.radius_m, len, 24);
    const mesh = new THREE.Mesh(cylGeo, material);
    mesh.position.copy(start).addScaledVector(dir, 0.5);
    mesh.quaternion.setFromUnitVectors(new THREE.Vector3(0, 1, 0), dir.normalize());
    return mesh;
  }
  if (geom.kind === "box3d") {
    const boxGeo = new THREE.BoxGeometry(geom.size[0], geom.size[2], geom.size[1]);
    const mesh = new THREE.Mesh(boxGeo, material);
    mesh.position.copy(cadToThree(geom.center));
    mesh.rotation.y = geom.yaw_rad;
    return mesh;
  }
  return null;
}

export function SpatialViewport({
  sceneData,
  colorMode,
  showPointCloud,
  showObserved,
  showClearance,
  sectionCutZ,
  selectedAssetId,
  selectedFinding,
  onSelectAsset,
}: Props) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const cameraRef = useRef<THREE.PerspectiveCamera | null>(null);
  const controlsRef = useRef<OrbitControls | null>(null);
  const rootGroupRef = useRef<THREE.Group | null>(null);
  const clipPlaneRef = useRef<THREE.Plane>(new THREE.Plane(new THREE.Vector3(0, -1, 0), 10));
  const pickablesRef = useRef<THREE.Object3D[]>([]);

  // Initialize Three.js renderer once
  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;

    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(45, el.clientWidth / Math.max(1, el.clientHeight), 0.1, 200);
    camera.position.set(14, 9, 10);
    cameraRef.current = camera;

    const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    renderer.setSize(el.clientWidth, el.clientHeight);
    renderer.localClippingEnabled = true;
    el.innerHTML = "";
    el.appendChild(renderer.domElement);

    const controls = new OrbitControls(camera, renderer.domElement);
    controls.enableDamping = true;
    controls.target.set(6, 1.5, -3);
    controlsRef.current = controls;

    // Studio lighting + engineering grid
    scene.add(new THREE.AmbientLight(0xffffff, 0.75));
    const dirLight = new THREE.DirectionalLight(0xe0f2fe, 0.9);
    dirLight.position.set(16, 24, 12);
    scene.add(dirLight);
    const fillLight = new THREE.DirectionalLight(0x94a3b8, 0.35);
    fillLight.position.set(-12, 8, -10);
    scene.add(fillLight);

    const grid = new THREE.GridHelper(24, 24, 0x334155, 0x1e293b);
    grid.position.set(6, -0.31, -4);
    scene.add(grid);

    const rootGroup = new THREE.Group();
    scene.add(rootGroup);
    rootGroupRef.current = rootGroup;

    // Click picking
    const raycaster = new THREE.Raycaster();
    const pointer = new THREE.Vector2();
    const onPointerDown = (ev: PointerEvent) => {
      const rect = renderer.domElement.getBoundingClientRect();
      pointer.x = ((ev.clientX - rect.left) / rect.width) * 2 - 1;
      pointer.y = -((ev.clientY - rect.top) / rect.height) * 2 + 1;
      raycaster.setFromCamera(pointer, camera);
      const hits = raycaster.intersectObjects(pickablesRef.current, false);
      if (hits.length > 0) {
        const aid = hits[0].object.userData.assetId as string | undefined;
        onSelectAsset(aid ?? null);
      }
    };
    renderer.domElement.addEventListener("pointerdown", onPointerDown);

    const onResize = () => {
      if (!el) return;
      camera.aspect = el.clientWidth / Math.max(1, el.clientHeight);
      camera.updateProjectionMatrix();
      renderer.setSize(el.clientWidth, el.clientHeight);
    };
    window.addEventListener("resize", onResize);

    let raf = 0;
    const animate = () => {
      raf = requestAnimationFrame(animate);
      controls.update();
      renderer.render(scene, camera);
    };
    animate();

    return () => {
      cancelAnimationFrame(raf);
      window.removeEventListener("resize", onResize);
      renderer.domElement.removeEventListener("pointerdown", onPointerDown);
      controls.dispose();
      renderer.dispose();
    };
  }, [onSelectAsset]);

  // Update Z-section clipping plane
  useEffect(() => {
    clipPlaneRef.current.constant = sectionCutZ;
  }, [sectionCutZ]);

  // Rebuild 3D meshes whenever sceneData or view toggles change
  useEffect(() => {
    const group = rootGroupRef.current;
    if (!group) return;
    while (group.children.length > 0) {
      const child = group.children.pop();
      if (child) group.remove(child);
    }
    pickablesRef.current = [];
    if (!sceneData) return;

    const clipPlanes = [clipPlaneRef.current];

    // 1. Design assets
    for (const asset of sceneData.assets) {
      if (asset.asset_type === "clearance_zone" && !showClearance) continue;
      const isSelected = asset.asset_id === selectedAssetId;
      const isClearance = asset.asset_type === "clearance_zone";
      const baseColor = assetColor(asset, colorMode);

      const mat = new THREE.MeshStandardMaterial({
        color: baseColor,
        roughness: isClearance ? 0.8 : 0.42,
        metalness: asset.asset_type === "pipe_run" ? 0.35 : 0.15,
        transparent: isClearance || asset.asset_type === "slab",
        opacity: isClearance ? 0.18 : asset.asset_type === "slab" ? 0.72 : 0.94,
        emissive: isSelected ? new THREE.Color(0x38bdf8) : new THREE.Color(0x000000),
        emissiveIntensity: isSelected ? 0.45 : 0.0,
        clippingPlanes: clipPlanes,
      });

      const mesh = buildMeshForGeom(asset.geometry, mat);
      if (mesh) {
        mesh.userData.assetId = asset.asset_id;
        group.add(mesh);
        if (!isClearance) {
          pickablesRef.current.push(mesh);
        } else {
          const edges = new THREE.EdgesGeometry(mesh.geometry);
          const wire = new THREE.LineSegments(
            edges,
            new THREE.LineBasicMaterial({ color: 0xf59e0b, transparent: true, opacity: 0.75 })
          );
          wire.position.copy(mesh.position);
          wire.rotation.copy(mesh.rotation);
          group.add(wire);
        }
      }
    }

    // 2. Observed as-built ghost cylinders
    if (showObserved) {
      for (const obs of sceneData.observations) {
        const obsMat = new THREE.MeshStandardMaterial({
          color: 0xf43f5e,
          wireframe: true,
          transparent: true,
          opacity: 0.55,
          clippingPlanes: clipPlanes,
        });
        const mesh = buildMeshForGeom(obs.geometry, obsMat);
        if (mesh) group.add(mesh);
      }
    }

    // 3. 3D LiDAR point cloud
    if (showPointCloud && sceneData.point_cloud.length >= 3) {
      const count = Math.floor(sceneData.point_cloud.length / 3);
      const pos = new Float32Array(count * 3);
      for (let i = 0; i < count; i++) {
        const x = sceneData.point_cloud[i * 3];
        const y = sceneData.point_cloud[i * 3 + 1];
        const z = sceneData.point_cloud[i * 3 + 2];
        pos[i * 3] = x;
        pos[i * 3 + 1] = z;
        pos[i * 3 + 2] = -y;
      }
      const pGeo = new THREE.BufferGeometry();
      pGeo.setAttribute("position", new THREE.BufferAttribute(pos, 3));
      const pMat = new THREE.PointsMaterial({
        color: 0x7dd3fc,
        size: 0.055,
        transparent: true,
        opacity: 0.72,
        clippingPlanes: clipPlanes,
      });
      group.add(new THREE.Points(pGeo, pMat));
    }

    // 4. Selected finding 3D marker beacon
    if (selectedFinding?.location) {
      const loc = selectedFinding.location;
      const beaconColor = VERDICT_COLORS[selectedFinding.disposition] ?? 0xef4444;
      const beacon = new THREE.Mesh(
        new THREE.SphereGeometry(0.18, 20, 20),
        new THREE.MeshBasicMaterial({ color: beaconColor })
      );
      beacon.position.copy(cadToThree([loc.x, loc.y, loc.z]));
      group.add(beacon);

      const ring = new THREE.Mesh(
        new THREE.RingGeometry(0.24, 0.34, 24),
        new THREE.MeshBasicMaterial({ color: beaconColor, side: THREE.DoubleSide, transparent: true, opacity: 0.85 })
      );
      ring.position.copy(beacon.position);
      ring.rotation.x = -Math.PI / 2;
      group.add(ring);
    }
  }, [sceneData, colorMode, showPointCloud, showObserved, showClearance, selectedAssetId, selectedFinding]);

  // Smoothly re-target OrbitControls when user clicks a finding with a 3D location
  useEffect(() => {
    const controls = controlsRef.current;
    const camera = cameraRef.current;
    if (!controls || !camera || !selectedFinding?.location) return;
    const target = cadToThree([
      selectedFinding.location.x,
      selectedFinding.location.y,
      selectedFinding.location.z,
    ]);
    controls.target.copy(target);
    camera.position.set(target.x + 5.5, target.y + 3.2, target.z + 5.5);
    controls.update();
  }, [selectedFinding]);

  return <div ref={containerRef} style={{ width: "100%", height: "100%" }} />;
}
