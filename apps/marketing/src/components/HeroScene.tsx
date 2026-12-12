import { useEffect, useRef, useState } from 'react';
import * as THREE from 'three';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';
import { heroScene } from '../data/scenarios';

/* ──────────────────────────────────────────────────────────────
 * Procedural chilled-water mechanical room. Everything is generated
 * in code (no external models / textures), units are metres, Y up.
 * ────────────────────────────────────────────────────────────── */

type Layer = 'design' | 'asbuilt' | 'audit';
type Layers = Record<Layer, boolean>;
type V3 = [number, number, number];

const CAD = 0x38bdf8;
const PASS = new THREE.Color('#10B981');
const REVIEW = new THREE.Color('#F59E0B');
const FAIL = new THREE.Color('#EF4444');

const SCALE = heroScene.displayScale; // visual exaggeration of as-built offsets
const SUPPLY_SHIFT = (24 / 1000) * SCALE; // 24 mm lateral
const RETURN_SHIFT = (18 / 1000) * SCALE; // 18 mm lateral

// Room envelope
const ROOM = { x0: -6, x1: 6, z0: -4, z1: 4, h: 4.2, slab: 0.3 };

// Pipe network (design centrelines)
const SUP = { y: 2.6, z: -3.0, r: 0.16 };
const RET = { y: 2.0, z: -2.2, r: 0.16 };
const BR = 0.11;

interface PipeSeg {
  id: string;
  a: V3;
  b: V3;
  r: number;
}

const pipes: PipeSeg[] = [
  // Supply header CHW-S-04 through wall penetration to chiller envelope
  { id: 'CHW-S-04', a: [-6.5, SUP.y, SUP.z], b: [5.2, SUP.y, SUP.z], r: SUP.r },
  { id: 'CHW-S-04', a: [5.2, SUP.y, SUP.z], b: [5.2, 1.6, SUP.z], r: SUP.r },
  // Return header CHW-R-02
  { id: 'CHW-R-02', a: [-6.5, RET.y, RET.z], b: [4.9, RET.y, RET.z], r: RET.r },
  { id: 'CHW-R-02', a: [4.9, RET.y, RET.z], b: [4.9, 1.6, RET.z], r: RET.r },
  // Pump branches
  { id: 'CHW-S-01', a: [-2, 0.82, 1.0], b: [-2, SUP.y, 1.0], r: BR },
  { id: 'CHW-S-01', a: [-2, SUP.y, 1.0], b: [-2, SUP.y, SUP.z], r: BR },
  { id: 'CHW-R-03', a: [1, 0.82, 1.0], b: [1, RET.y, 1.0], r: BR },
  { id: 'CHW-R-03', a: [1, RET.y, 1.0], b: [1, RET.y, RET.z], r: BR },
];

const VALVE = { x: 2.8, y: RET.y, z: RET.z };
const CHILLER = { min: [4.3, 0, -3.7] as V3, max: [5.9, 1.6, -1.6] as V3 };
const PUMPS: { id: string; x: number; z: number }[] = [
  { id: 'P-01', x: -2, z: 1.0 },
  { id: 'P-02', x: 1, z: 1.0 },
];

/* Lateral (Z) offset of as-built centreline along the headers */
function smooth(e0: number, e1: number, x: number) {
  const t = Math.min(1, Math.max(0, (x - e0) / (e1 - e0)));
  return t * t * (3 - 2 * t);
}
function supplyShift(x: number) {
  return SUPPLY_SHIFT * smooth(-5.4, -3.6, x) * (1 - smooth(3.8, 5.0, x));
}
function returnShift(x: number) {
  return RETURN_SHIFT * smooth(-0.2, 1.4, x) * (1 - smooth(4.0, 4.8, x));
}

/* ───────────── geometry helpers ───────────── */

function basis(a: THREE.Vector3, b: THREE.Vector3) {
  const d = b.clone().sub(a).normalize();
  const ref = Math.abs(d.y) > 0.9 ? new THREE.Vector3(1, 0, 0) : new THREE.Vector3(0, 1, 0);
  const u = new THREE.Vector3().crossVectors(d, ref).normalize();
  const v = new THREE.Vector3().crossVectors(d, u).normalize();
  return { d, u, v, len: a.distanceTo(b) };
}

function ring(out: number[], c: THREE.Vector3, u: THREE.Vector3, v: THREE.Vector3, r: number, seg = 32) {
  for (let i = 0; i < seg; i++) {
    const t0 = (i / seg) * Math.PI * 2;
    const t1 = ((i + 1) / seg) * Math.PI * 2;
    const p0 = c.clone().addScaledVector(u, Math.cos(t0) * r).addScaledVector(v, Math.sin(t0) * r);
    const p1 = c.clone().addScaledVector(u, Math.cos(t1) * r).addScaledVector(v, Math.sin(t1) * r);
    out.push(p0.x, p0.y, p0.z, p1.x, p1.y, p1.z);
  }
}

function pipeWire(out: number[], centre: number[], seg: PipeSeg) {
  const a = new THREE.Vector3(...seg.a);
  const b = new THREE.Vector3(...seg.b);
  const { u, v } = basis(a, b);
  ring(out, a, u, v, seg.r);
  ring(out, b, u, v, seg.r);
  ring(out, a, u, v, seg.r * 1.28, 24); // flange
  ring(out, b, u, v, seg.r * 1.28, 24);
  for (let k = 0; k < 4; k++) {
    const t = (k / 4) * Math.PI * 2;
    const off = u.clone().multiplyScalar(Math.cos(t) * seg.r).addScaledVector(v, Math.sin(t) * seg.r);
    const p0 = a.clone().add(off);
    const p1 = b.clone().add(off);
    out.push(p0.x, p0.y, p0.z, p1.x, p1.y, p1.z);
  }
  centre.push(...seg.a, ...seg.b);
}

function boxWire(out: number[], min: V3, max: V3) {
  const g = new THREE.EdgesGeometry(
    new THREE.BoxGeometry(max[0] - min[0], max[1] - min[1], max[2] - min[2]),
  );
  const p = g.attributes.position.array as Float32Array;
  const cx = (min[0] + max[0]) / 2,
    cy = (min[1] + max[1]) / 2,
    cz = (min[2] + max[2]) / 2;
  for (let i = 0; i < p.length; i += 3) out.push(p[i] + cx, p[i + 1] + cy, p[i + 2] + cz);
  g.dispose();
}

function cylWire(out: number[], a: V3, b: V3, r: number) {
  pipeWire(out, [], { id: '', a, b, r });
}

/* Deterministic PRNG so the scan looks identical on every load */
function rng(seed: number) {
  let s = seed >>> 0;
  return () => {
    s = (s + 0x6d2b79f5) >>> 0;
    let t = s;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/* ───────────── point cloud synthesis ───────────── */

interface Cloud {
  positions: Float32Array;
  scanColors: Float32Array;
  auditColors: Float32Array;
  count: number;
}

function buildCloud(): Cloud {
  const rand = rng(42);
  const gauss = () => (rand() + rand() + rand() - 1.5) * 0.9;
  const pos: number[] = [];
  const scan: number[] = [];
  const audit: number[] = [];
  const scanner = new THREE.Vector3(0.5, 1.6, 3.2);
  const noise = 0.006;

  const push = (p: THREE.Vector3, n: THREE.Vector3 | null, devMm: number | null, kind: 'struct' | 'mep') => {
    // simulated line-of-sight shadowing
    if (n) {
      const toS = scanner.clone().sub(p).normalize();
      const facing = n.dot(toS);
      if (facing < 0 && rand() < 0.85) return;
    }
    pos.push(p.x + gauss() * noise, p.y + gauss() * noise, p.z + gauss() * noise);
    const shade = n ? 0.45 + 0.4 * Math.max(0, n.dot(new THREE.Vector3(0.3, 0.8, 0.5).normalize())) : 0.6;
    const I = Math.min(1, shade + (rand() - 0.5) * 0.18);
    const base = kind === 'struct' ? 0.55 : 0.82;
    scan.push(I * base * 0.92, I * base * 0.96, I * base);
    if (devMm === null) {
      const g = kind === 'struct' ? 0.22 : 0.34;
      audit.push(g * I, g * I * 1.02, g * I * 1.08);
    } else {
      const c = devMm > 21 ? FAIL : devMm > 12 ? REVIEW : PASS;
      const k = devMm > 12 ? 0.95 : 0.42;
      audit.push(c.r * k * (0.7 + 0.3 * I), c.g * k * (0.7 + 0.3 * I), c.b * k * (0.7 + 0.3 * I));
    }
  };

  // Slab top
  for (let i = 0; i < 6400; i++) {
    const p = new THREE.Vector3(
      ROOM.x0 + rand() * (ROOM.x1 - ROOM.x0),
      0,
      ROOM.z0 + rand() * (ROOM.z1 - ROOM.z0),
    );
    push(p, new THREE.Vector3(0, 1, 0), null, 'struct');
  }
  // Back wall (z = z0) and left wall (x = x0)
  for (let i = 0; i < 2600; i++) {
    const p = new THREE.Vector3(ROOM.x0 + rand() * (ROOM.x1 - ROOM.x0), rand() * ROOM.h, ROOM.z0);
    push(p, new THREE.Vector3(0, 0, 1), null, 'struct');
  }
  for (let i = 0; i < 1700; i++) {
    const p = new THREE.Vector3(ROOM.x0, rand() * ROOM.h, ROOM.z0 + rand() * (ROOM.z1 - ROOM.z0));
    // leave the penetrations open
    const dS = Math.hypot(p.y - SUP.y, p.z - SUP.z);
    const dR = Math.hypot(p.y - RET.y, p.z - RET.z);
    if (dS < 0.26 || dR < 0.26) continue;
    push(p, new THREE.Vector3(1, 0, 0), null, 'struct');
  }

  // Pipes
  for (const seg of pipes) {
    const a = new THREE.Vector3(...seg.a);
    const b = new THREE.Vector3(...seg.b);
    const { d, u, v, len } = basis(a, b);
    const area = len * Math.PI * 2 * seg.r;
    const n = Math.round(area * 520);
    const isHeaderRun = Math.abs(d.x) > 0.9;
    for (let i = 0; i < n; i++) {
      const t = rand() * len;
      const th = rand() * Math.PI * 2;
      const nrm = u.clone().multiplyScalar(Math.cos(th)).addScaledVector(v, Math.sin(th));
      const p = a.clone().addScaledVector(d, t).addScaledVector(nrm, seg.r);
      if (p.x < ROOM.x0 - 0.02) continue; // outside the room — not scanned
      let devMm: number | null = 4 + rand() * 3; // nominal installation scatter
      if (seg.id === 'CHW-S-04' && isHeaderRun) {
        const s = supplyShift(p.x);
        p.z += s;
        devMm = Math.max(devMm, (s / SCALE) * 1000);
      }
      if (seg.id === 'CHW-R-02' && isHeaderRun) {
        // valve body occludes a short window of the header
        if (Math.abs(p.x - VALVE.x) < 0.35 && rand() < 0.9) continue;
        const s = returnShift(p.x);
        p.z += s;
        devMm = Math.max(devMm, (s / SCALE) * 1000);
      }
      push(p, nrm, devMm, 'mep');
    }
  }

  // Valve: sparse (occluded) returns only — 11 % coverage
  for (let i = 0; i < 90; i++) {
    const th = rand() * Math.PI * 2;
    const nrm = new THREE.Vector3(0, Math.cos(th), Math.sin(th));
    const p = new THREE.Vector3(VALVE.x + (rand() - 0.5) * 0.18, VALVE.y, VALVE.z + returnShift(VALVE.x)).addScaledVector(
      nrm,
      0.23,
    );
    push(p, null, null, 'mep');
  }

  // Equipment boxes: chiller envelope + pump plinths
  const boxPts = (min: V3, max: V3, density: number) => {
    const faces: { n: THREE.Vector3; gen: () => THREE.Vector3; area: number }[] = [];
    const [x0, y0, z0] = min;
    const [x1, y1, z1] = max;
    faces.push({ n: new THREE.Vector3(0, 1, 0), area: (x1 - x0) * (z1 - z0), gen: () => new THREE.Vector3(x0 + rand() * (x1 - x0), y1, z0 + rand() * (z1 - z0)) });
    faces.push({ n: new THREE.Vector3(0, 0, 1), area: (x1 - x0) * (y1 - y0), gen: () => new THREE.Vector3(x0 + rand() * (x1 - x0), y0 + rand() * (y1 - y0), z1) });
    faces.push({ n: new THREE.Vector3(-1, 0, 0), area: (z1 - z0) * (y1 - y0), gen: () => new THREE.Vector3(x0, y0 + rand() * (y1 - y0), z0 + rand() * (z1 - z0)) });
    faces.push({ n: new THREE.Vector3(1, 0, 0), area: (z1 - z0) * (y1 - y0), gen: () => new THREE.Vector3(x1, y0 + rand() * (y1 - y0), z0 + rand() * (z1 - z0)) });
    for (const f of faces) {
      const n = Math.round(f.area * density);
      for (let i = 0; i < n; i++) push(f.gen(), f.n, 3 + rand() * 3, 'mep');
    }
  };
  boxPts(CHILLER.min, CHILLER.max, 170);
  for (const p of PUMPS) {
    boxPts([p.x - 0.75, 0, p.z - 0.45], [p.x + 0.75, 0.2, p.z + 0.45], 160);
    // casing (cylinder along z) + motor (cylinder along x)
    const cyl = (a: V3, b: V3, r: number, dens: number) => {
      const A = new THREE.Vector3(...a);
      const B = new THREE.Vector3(...b);
      const { d, u, v, len } = basis(A, B);
      const n = Math.round(len * Math.PI * 2 * r * dens);
      for (let i = 0; i < n; i++) {
        const th = rand() * Math.PI * 2;
        const nrm = u.clone().multiplyScalar(Math.cos(th)).addScaledVector(v, Math.sin(th));
        push(A.clone().addScaledVector(d, rand() * len).addScaledVector(nrm, r), nrm, 3 + rand() * 3, 'mep');
      }
    };
    cyl([p.x, 0.52, p.z - 0.17], [p.x, 0.52, p.z + 0.17], 0.3, 500);
    cyl([p.x + 0.22, 0.45, p.z], [p.x + 0.95, 0.45, p.z], 0.2, 500);
  }

  return {
    positions: new Float32Array(pos),
    scanColors: new Float32Array(scan),
    auditColors: new Float32Array(audit),
    count: pos.length / 3,
  };
}

/* ───────────── pins (HTML callouts projected from 3D) ───────────── */

interface PinDef {
  key: string;
  at: V3;
  tone: 'cad' | 'fail' | 'review' | 'rescan' | 'scan';
  title: string;
  lines: string[];
  show: (l: Layers) => boolean;
  /** callout direction from the anchor */
  dir?: 'up' | 'down';
  /** hide on narrow screens to avoid stacked callouts */
  wideOnly?: boolean;
}

const pinDefs: PinDef[] = [
  {
    key: 'd-sup',
    at: [-1.0, SUP.y + SUP.r, SUP.z],
    tone: 'cad',
    title: 'CHW-S-04 · DN300',
    lines: ['EL +2,600 · Z −3,000'],
    show: (l) => l.design && !l.audit,
  },
  {
    key: 'd-ret',
    at: [2.0, RET.y - RET.r, RET.z],
    tone: 'cad',
    title: 'CHW-R-02 · DN300',
    lines: ['EL +2,000 · Z −2,200'],
    show: (l) => l.design && !l.audit,
    dir: 'down',
  },
  {
    key: 'd-pen',
    at: [-6, SUP.y + 0.3, SUP.z],
    tone: 'cad',
    title: 'WP-03 · sleeve Ø480',
    lines: ['X −6,000 · EL +2,600'],
    show: (l) => l.design,
    wideOnly: true,
  },
  {
    key: 'd-p01',
    at: [-2, 0.85, 1.0],
    tone: 'cad',
    title: 'P-01 · CHW pump',
    lines: ['X −2,000 · Z +1,000'],
    show: (l) => l.design && !l.audit,
  },
  {
    key: 's-reg',
    at: [-3.6, 0.02, 2.6],
    tone: 'scan',
    title: heroScene.scan,
    lines: ['Tier 3 · registered LiDAR', 'Reg. RMS 2.1 mm'],
    show: (l) => l.asbuilt && !l.audit,
    dir: 'down',
  },
  {
    key: 'a-sup',
    at: [0.6, SUP.y + SUP.r + 0.14, SUP.z + SUPPLY_SHIFT / 2],
    tone: 'fail',
    title: 'CHW-S-04 · FAIL',
    lines: ['Δ 24 mm ± 3 mm · [21, 27]', 'Limit 15 mm · RULE-MEP-014'],
    show: (l) => l.audit,
  },
  {
    key: 'a-ret',
    at: [2.0, RET.y - RET.r - 0.16, RET.z + RETURN_SHIFT / 2],
    tone: 'review',
    title: 'CHW-R-02 · REVIEW',
    lines: ['Δ 18 mm ± 5 mm · [13, 23]', 'Interval crosses 15 mm'],
    show: (l) => l.audit,
    dir: 'down',
  },
  {
    key: 'a-valve',
    at: [VALVE.x, VALVE.y + 0.42, VALVE.z],
    tone: 'rescan',
    title: 'CHW-V-09 · RESCAN',
    lines: ['Occluded · 11% coverage'],
    show: (l) => l.audit,
    wideOnly: true,
  },
];

const toneClass: Record<PinDef['tone'], { dot: string; border: string; title: string }> = {
  cad: { dot: 'bg-cad', border: 'border-cad/50', title: 'text-cad' },
  fail: { dot: 'bg-fail', border: 'border-fail/70', title: 'text-fail' },
  review: { dot: 'bg-review', border: 'border-review/70', title: 'text-review' },
  rescan: { dot: 'bg-slate', border: 'border-slate/60', title: 'text-slate' },
  scan: { dot: 'bg-ink', border: 'border-line-strong', title: 'text-ink' },
};

/* ───────────── component ───────────── */

const layerMeta: { key: Layer; label: string; swatch: string }[] = [
  { key: 'design', label: 'Design (IFC / CAD)', swatch: 'bg-cad' },
  { key: 'asbuilt', label: 'As-Built (LiDAR Scan)', swatch: 'bg-ink' },
  { key: 'audit', label: 'Audit Diff', swatch: 'bg-fail' },
];

export default function HeroScene() {
  const wrapRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const pinRefs = useRef<Record<string, HTMLDivElement | null>>({});
  const [layers, setLayers] = useState<Layers>({ design: true, asbuilt: true, audit: true });
  const layersRef = useRef(layers);
  const applyRef = useRef<(l: Layers) => void>(() => {});
  const [failed, setFailed] = useState(false);
  const [pointCount, setPointCount] = useState(0);

  useEffect(() => {
    layersRef.current = layers;
    applyRef.current(layers);
  }, [layers]);

  useEffect(() => {
    const wrap = wrapRef.current;
    const canvas = canvasRef.current;
    if (!wrap || !canvas) return;

    let renderer: THREE.WebGLRenderer;
    try {
      renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true, powerPreference: 'high-performance' });
    } catch {
      setFailed(true);
      return;
    }
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.setClearColor(0x000000, 0);

    const scene = new THREE.Scene();
    const camera = new THREE.OrthographicCamera(-1, 1, 1, -1, -100, 100);
    const target = new THREE.Vector3(0.2, 1.0, -0.6);
    camera.position.set(11, 8.4, 12).add(target);
    camera.lookAt(target);

    /* ── Floor grid & slab ── */
    const gridPts: number[] = [];
    for (let x = ROOM.x0; x <= ROOM.x1 + 1e-6; x += 1) gridPts.push(x, 0.001, ROOM.z0, x, 0.001, ROOM.z1);
    for (let z = ROOM.z0; z <= ROOM.z1 + 1e-6; z += 1) gridPts.push(ROOM.x0, 0.001, z, ROOM.x1, 0.001, z);
    const gridGeo = new THREE.BufferGeometry();
    gridGeo.setAttribute('position', new THREE.Float32BufferAttribute(gridPts, 3));
    const grid = new THREE.LineSegments(
      gridGeo,
      new THREE.LineBasicMaterial({ color: 0xffffff, transparent: true, opacity: 0.06 }),
    );
    scene.add(grid);

    // Column grid axes extending past the slab (A–D / 1–4)
    const axisPts: number[] = [];
    for (let x = ROOM.x0; x <= ROOM.x1 + 1e-6; x += 4) axisPts.push(x, 0.002, ROOM.z0 - 0.6, x, 0.002, ROOM.z1 + 0.9);
    for (let z = ROOM.z0; z <= ROOM.z1 + 1e-6; z += 4) axisPts.push(ROOM.x0 - 0.6, 0.002, z, ROOM.x1 + 0.9, 0.002, z);
    const axisGeo = new THREE.BufferGeometry();
    axisGeo.setAttribute('position', new THREE.Float32BufferAttribute(axisPts, 3));
    const axisMat = new THREE.LineDashedMaterial({ color: 0xffffff, transparent: true, opacity: 0.16, dashSize: 0.25, gapSize: 0.12 });
    const axes = new THREE.LineSegments(axisGeo, axisMat);
    axes.computeLineDistances();
    scene.add(axes);

    const structPts: number[] = [];
    boxWire(structPts, [ROOM.x0, -ROOM.slab, ROOM.z0], [ROOM.x1, 0, ROOM.z1]);
    // walls (outline only)
    structPts.push(
      ROOM.x0, 0, ROOM.z0, ROOM.x0, ROOM.h, ROOM.z0,
      ROOM.x1, 0, ROOM.z0, ROOM.x1, ROOM.h, ROOM.z0,
      ROOM.x0, ROOM.h, ROOM.z0, ROOM.x1, ROOM.h, ROOM.z0,
      ROOM.x0, 0, ROOM.z1, ROOM.x0, ROOM.h, ROOM.z1,
      ROOM.x0, ROOM.h, ROOM.z0, ROOM.x0, ROOM.h, ROOM.z1,
    );
    const structGeo = new THREE.BufferGeometry();
    structGeo.setAttribute('position', new THREE.Float32BufferAttribute(structPts, 3));
    const struct = new THREE.LineSegments(
      structGeo,
      new THREE.LineBasicMaterial({ color: 0xf3f5f8, transparent: true, opacity: 0.28 }),
    );
    scene.add(struct);

    // Faint wall planes for depth
    const wallMat = new THREE.MeshBasicMaterial({ color: 0x9fb3c8, transparent: true, opacity: 0.025, side: THREE.DoubleSide, depthWrite: false });
    const backWall = new THREE.Mesh(new THREE.PlaneGeometry(ROOM.x1 - ROOM.x0, ROOM.h), wallMat);
    backWall.position.set(0, ROOM.h / 2, ROOM.z0);
    const leftWall = new THREE.Mesh(new THREE.PlaneGeometry(ROOM.z1 - ROOM.z0, ROOM.h), wallMat);
    leftWall.rotation.y = Math.PI / 2;
    leftWall.position.set(ROOM.x0, ROOM.h / 2, 0);
    scene.add(backWall, leftWall);

    /* ── Design layer (cyan CAD wireframe) ── */
    const design = new THREE.Group();
    const dPts: number[] = [];
    const cPts: number[] = [];
    pipes.forEach((p) => pipeWire(dPts, cPts, p));
    boxWire(dPts, CHILLER.min, CHILLER.max);
    for (const p of PUMPS) {
      boxWire(dPts, [p.x - 0.75, 0, p.z - 0.45], [p.x + 0.75, 0.2, p.z + 0.45]);
      cylWire(dPts, [p.x, 0.52, p.z - 0.17], [p.x, 0.52, p.z + 0.17], 0.3);
      cylWire(dPts, [p.x + 0.22, 0.45, p.z], [p.x + 0.95, 0.45, p.z], 0.2);
    }
    // valve body + actuator + handwheel
    cylWire(dPts, [VALVE.x - 0.09, VALVE.y, VALVE.z], [VALVE.x + 0.09, VALVE.y, VALVE.z], 0.23);
    boxWire(dPts, [VALVE.x - 0.08, VALVE.y + 0.23, VALVE.z - 0.08], [VALVE.x + 0.08, VALVE.y + 0.42, VALVE.z + 0.08]);
    ring(dPts, new THREE.Vector3(VALVE.x, VALVE.y + 0.46, VALVE.z), new THREE.Vector3(1, 0, 0), new THREE.Vector3(0, 0, 1), 0.16, 24);
    // wall penetration sleeves
    for (const h of [SUP, RET]) {
      ring(dPts, new THREE.Vector3(ROOM.x0, h.y, h.z), new THREE.Vector3(0, 1, 0), new THREE.Vector3(0, 0, 1), 0.24, 32);
      ring(dPts, new THREE.Vector3(ROOM.x0 + 0.02, h.y, h.z), new THREE.Vector3(0, 1, 0), new THREE.Vector3(0, 0, 1), 0.24, 32);
    }
    const dGeo = new THREE.BufferGeometry();
    dGeo.setAttribute('position', new THREE.Float32BufferAttribute(dPts, 3));
    const dMat = new THREE.LineBasicMaterial({ color: CAD, transparent: true, opacity: 0.95 });
    design.add(new THREE.LineSegments(dGeo, dMat));

    const cGeo = new THREE.BufferGeometry();
    cGeo.setAttribute('position', new THREE.Float32BufferAttribute(cPts, 3));
    const cLines = new THREE.LineSegments(
      cGeo,
      new THREE.LineDashedMaterial({ color: CAD, transparent: true, opacity: 0.55, dashSize: 0.18, gapSize: 0.1 }),
    );
    cLines.computeLineDistances();
    design.add(cLines);

    // translucent solid fill for depth reading
    const fillMat = new THREE.MeshBasicMaterial({ color: CAD, transparent: true, opacity: 0.07, depthWrite: false });
    for (const p of pipes) {
      const a = new THREE.Vector3(...p.a);
      const b = new THREE.Vector3(...p.b);
      const len = a.distanceTo(b);
      const m = new THREE.Mesh(new THREE.CylinderGeometry(p.r, p.r, len, 20, 1, true), fillMat);
      m.position.copy(a).add(b).multiplyScalar(0.5);
      m.quaternion.setFromUnitVectors(new THREE.Vector3(0, 1, 0), b.clone().sub(a).normalize());
      design.add(m);
    }
    const ch = new THREE.Mesh(
      new THREE.BoxGeometry(CHILLER.max[0] - CHILLER.min[0], CHILLER.max[1] - CHILLER.min[1], CHILLER.max[2] - CHILLER.min[2]),
      fillMat,
    );
    ch.position.set((CHILLER.min[0] + CHILLER.max[0]) / 2, (CHILLER.min[1] + CHILLER.max[1]) / 2, (CHILLER.min[2] + CHILLER.max[2]) / 2);
    design.add(ch);
    scene.add(design);

    /* ── As-built point cloud ── */
    const cloud = buildCloud();
    setPointCount(cloud.count);
    const pGeo = new THREE.BufferGeometry();
    pGeo.setAttribute('position', new THREE.BufferAttribute(cloud.positions, 3));
    const colorAttr = new THREE.BufferAttribute(new Float32Array(cloud.scanColors), 3);
    pGeo.setAttribute('color', colorAttr);
    const pMat = new THREE.PointsMaterial({
      size: 1.7,
      sizeAttenuation: false,
      vertexColors: true,
      transparent: true,
      opacity: 0.9,
      depthWrite: false,
    });
    const points = new THREE.Points(pGeo, pMat);
    scene.add(points);

    /* ── Audit diff layer ── */
    const audit = new THREE.Group();
    const addBox = (min: V3, max: V3, color: string) => {
      const pts: number[] = [];
      boxWire(pts, min, max);
      const g = new THREE.BufferGeometry();
      g.setAttribute('position', new THREE.Float32BufferAttribute(pts, 3));
      audit.add(new THREE.LineSegments(g, new THREE.LineBasicMaterial({ color })));
      const fill = new THREE.Mesh(
        new THREE.BoxGeometry(max[0] - min[0], max[1] - min[1], max[2] - min[2]),
        new THREE.MeshBasicMaterial({ color, transparent: true, opacity: 0.07, depthWrite: false }),
      );
      fill.position.set((min[0] + max[0]) / 2, (min[1] + max[1]) / 2, (min[2] + max[2]) / 2);
      audit.add(fill);
    };
    const pad = 0.1;
    addBox(
      [-3.4, SUP.y - SUP.r - pad, SUP.z - SUP.r - pad],
      [3.9, SUP.y + SUP.r + pad, SUP.z + SUPPLY_SHIFT + SUP.r + pad],
      '#EF4444',
    );
    addBox(
      [1.2, RET.y - RET.r - pad, RET.z - RET.r - pad],
      [4.1, RET.y + RET.r + pad, RET.z + RETURN_SHIFT + RET.r + pad],
      '#F59E0B',
    );
    // deviation dimension lines (design ↔ as-built centreline)
    const dimPts: number[] = [];
    const dim = (x: number, y: number, z: number, dz: number) => {
      dimPts.push(x, y, z, x, y, z + dz);
      dimPts.push(x, y - 0.08, z, x, y + 0.08, z);
      dimPts.push(x, y - 0.08, z + dz, x, y + 0.08, z + dz);
    };
    dim(0.6, SUP.y, SUP.z, SUPPLY_SHIFT);
    dim(2.0, RET.y, RET.z, RETURN_SHIFT);
    const dimGeo = new THREE.BufferGeometry();
    dimGeo.setAttribute('position', new THREE.Float32BufferAttribute(dimPts, 3));
    audit.add(new THREE.LineSegments(dimGeo, new THREE.LineBasicMaterial({ color: 0xf3f5f8 })));
    // as-built centreline traces
    const traceLine = (fn: (x: number) => number, y: number, z: number, x0: number, x1: number, color: string) => {
      const pts: THREE.Vector3[] = [];
      for (let x = x0; x <= x1; x += 0.1) pts.push(new THREE.Vector3(x, y, z + fn(x)));
      const g = new THREE.BufferGeometry().setFromPoints(pts);
      audit.add(new THREE.Line(g, new THREE.LineBasicMaterial({ color })));
    };
    traceLine(supplyShift, SUP.y, SUP.z, -6, 5.2, '#EF4444');
    traceLine(returnShift, RET.y, RET.z, -6, 4.9, '#F59E0B');
    // rescan marker around valve
    const vr: number[] = [];
    boxWire(vr, [VALVE.x - 0.3, VALVE.y - 0.32, VALVE.z - 0.32], [VALVE.x + 0.3, VALVE.y + 0.52, VALVE.z + 0.32]);
    const vrGeo = new THREE.BufferGeometry();
    vrGeo.setAttribute('position', new THREE.Float32BufferAttribute(vr, 3));
    const vrLines = new THREE.LineSegments(
      vrGeo,
      new THREE.LineDashedMaterial({ color: 0x8a94a6, dashSize: 0.06, gapSize: 0.05 }),
    );
    vrLines.computeLineDistances();
    audit.add(vrLines);
    scene.add(audit);

    /* ── layer application ── */
    const apply = (l: Layers) => {
      design.visible = l.design;
      points.visible = l.asbuilt || l.audit;
      audit.visible = l.audit;
      colorAttr.copyArray(l.audit ? cloud.auditColors : cloud.scanColors);
      colorAttr.needsUpdate = true;
      pMat.opacity = l.audit && !l.asbuilt ? 0.55 : 0.9;
      dMat.opacity = l.audit ? 0.7 : 0.95;
      needsRender = true;
    };
    applyRef.current = apply;

    /* ── controls ── */
    const coarse = window.matchMedia('(pointer: coarse)').matches;
    const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    const controls = new OrbitControls(camera, canvas);
    controls.target.copy(target);
    controls.enableZoom = false;
    controls.enablePan = false;
    controls.enableDamping = true;
    controls.dampingFactor = 0.08;
    controls.rotateSpeed = 0.6;
    controls.minPolarAngle = 0.75;
    controls.maxPolarAngle = 1.3;
    const az0 = controls.getAzimuthalAngle();
    controls.minAzimuthAngle = az0 - 0.75;
    controls.maxAzimuthAngle = az0 + 0.55;
    controls.autoRotate = !reduced;
    controls.autoRotateSpeed = 0.35;
    controls.enabled = !coarse; // keep touch scrolling on phones
    if (coarse) canvas.style.touchAction = 'pan-y';
    controls.update();

    let needsRender = true;
    controls.addEventListener('change', () => (needsRender = true));
    let idleTimer: number | undefined;
    controls.addEventListener('start', () => {
      controls.autoRotate = false;
      window.clearTimeout(idleTimer);
    });
    controls.addEventListener('end', () => {
      if (reduced) return;
      idleTimer = window.setTimeout(() => (controls.autoRotate = true), 5000);
    });

    /* ── sizing ── */
    const resize = () => {
      const w = wrap.clientWidth;
      const h = wrap.clientHeight;
      if (!w || !h) return;
      renderer.setSize(w, h, false);
      const aspect = w / h;
      const viewH = aspect < 1 ? 13.6 / aspect : aspect < 1.25 ? 11.4 : 9.9;
      camera.top = viewH / 2;
      camera.bottom = -viewH / 2;
      camera.left = (-viewH * aspect) / 2;
      camera.right = (viewH * aspect) / 2;
      camera.updateProjectionMatrix();
      needsRender = true;
    };
    const ro = new ResizeObserver(resize);
    ro.observe(wrap);
    resize();

    /* ── pin projection ── */
    const tmp = new THREE.Vector3();
    const placePins = () => {
      const w = wrap.clientWidth;
      const h = wrap.clientHeight;
      const l = layersRef.current;
      for (const def of pinDefs) {
        const el = pinRefs.current[def.key];
        if (!el) continue;
        const on = def.show(l);
        el.style.opacity = on ? '1' : '0';
        el.style.visibility = on ? 'visible' : 'hidden';
        if (!on) continue;
        tmp.set(...def.at).project(camera);
        const x = (tmp.x * 0.5 + 0.5) * w;
        const y = (-tmp.y * 0.5 + 0.5) * h;
        el.style.transform = `translate3d(${x.toFixed(1)}px, ${y.toFixed(1)}px, 0)`;
        // flip the label to the left of its leader when it would run off the right edge
        el.classList.toggle('pin-flip', x > w - 200);
        el.classList.toggle('pin-below', def.dir !== 'down' && y < 64);
      }
    };

    /* ── render loop (paused off-screen) ── */
    let visible = true;
    const io = new IntersectionObserver(([e]) => (visible = e.isIntersecting), { threshold: 0.01 });
    io.observe(wrap);
    let raf = 0;
    let lastFlip = 0;
    const loop = (t: number) => {
      raf = requestAnimationFrame(loop);
      if (!visible || document.hidden) return;
      if (controls.autoRotate) {
        const az = controls.getAzimuthalAngle();
        if (t - lastFlip > 1000 && (az <= controls.minAzimuthAngle + 0.02 || az >= controls.maxAzimuthAngle - 0.02)) {
          controls.autoRotateSpeed *= -1;
          lastFlip = t;
        }
      }
      controls.update();
      if (needsRender || controls.autoRotate) {
        renderer.render(scene, camera);
        placePins();
        needsRender = false;
      }
    };
    apply(layersRef.current);
    raf = requestAnimationFrame(loop);

    return () => {
      cancelAnimationFrame(raf);
      window.clearTimeout(idleTimer);
      ro.disconnect();
      io.disconnect();
      controls.dispose();
      scene.traverse((o) => {
        const m = o as THREE.Mesh;
        m.geometry?.dispose();
        const mat = m.material as THREE.Material | THREE.Material[] | undefined;
        if (Array.isArray(mat)) mat.forEach((x) => x.dispose());
        else mat?.dispose();
      });
      renderer.dispose();
      applyRef.current = () => {};
    };
  }, []);

  const toggle = (k: Layer) => setLayers((l) => ({ ...l, [k]: !l[k] }));

  return (
    <div className="panel ticks flex flex-col overflow-hidden">
      {/* toolbar */}
      <div className="flex flex-wrap items-center gap-px border-b border-line-strong bg-obsidian/60" role="toolbar" aria-label="Scene layers">
        {layerMeta.map((m) => (
          <button
            key={m.key}
            type="button"
            aria-pressed={layers[m.key]}
            onClick={() => toggle(m.key)}
            className={`flex items-center gap-2 px-3 h-9 font-mono text-[11px] tracking-wide uppercase transition-colors cursor-pointer ${
              layers[m.key] ? 'text-ink bg-white/[0.04]' : 'text-dim hover:text-slate'
            }`}
          >
            <span
              className={`inline-block size-2 ${m.swatch} ${layers[m.key] ? 'opacity-100' : 'opacity-25'}`}
              aria-hidden
            />
            {m.label}
          </button>
        ))}
        <span className="ml-auto hidden sm:block px-3 font-mono text-[10px] text-dim uppercase tracking-wider">
          Ortho · ISO · drag to orbit
        </span>
      </div>

      {/* canvas */}
      <div ref={wrapRef} className="relative aspect-[4/3.6] sm:aspect-[4/3] w-full overflow-hidden select-none">
        {failed ? (
          <div className="absolute inset-0 grid place-items-center p-8 text-center">
            <p className="font-mono text-xs text-slate">
              3D preview needs WebGL. The audit scenario below shows the same findings in table form.
            </p>
          </div>
        ) : (
          <canvas
            ref={canvasRef}
            className="absolute inset-0 size-full cursor-grab active:cursor-grabbing"
            aria-label="Interactive 3D model of a data center chilled-water mechanical room with design, as-built scan and audit layers"
            role="img"
          />
        )}

        {/* pins */}
        <div className="pointer-events-none absolute inset-0" aria-hidden>
          {pinDefs.map((p) => {
            const tc = toneClass[p.tone];
            return (
              <div
                key={p.key}
                ref={(el) => {
                  pinRefs.current[p.key] = el;
                }}
                className={`absolute left-0 top-0 transition-opacity duration-200 ${p.wideOnly ? 'max-sm:hidden' : ''}`}
                style={{ opacity: 0, visibility: 'hidden' }}
              >
                <span className={`absolute -left-[3px] -top-[3px] size-[6px] ${tc.dot}`} />
                <span className={`pin-leader absolute left-0 ${p.dir === 'down' ? 'top-0' : 'bottom-0'} h-7 w-px bg-white/30`} />
                <div
                  className={`pin-label absolute left-0 ${p.dir === 'down' ? 'top-7' : 'bottom-7'} whitespace-nowrap border ${tc.border} bg-obsidian/90 px-2 py-1 backdrop-blur-[2px]`}
                >
                  <div className={`font-mono text-[10px] font-medium leading-tight ${tc.title}`}>{p.title}</div>
                  {p.lines.map((ln) => (
                    <div key={ln} className="hidden sm:block font-mono text-[9.5px] leading-tight text-slate tabular">
                      {ln}
                    </div>
                  ))}
                </div>
              </div>
            );
          })}
        </div>

        {/* HUD */}
        <div className="pointer-events-none absolute left-3 bottom-3 font-mono text-[9.5px] leading-relaxed text-dim uppercase tracking-wider">
          <div>Frame {heroScene.frame}</div>
          <div className="sm:hidden">Offsets drawn ×{heroScene.displayScale} · illustrative</div>
          <div className="hidden sm:block">
            Design {heroScene.designRev} · {heroScene.scan}
            {pointCount ? ` · ${(pointCount / 1000).toFixed(1)}k pts` : ''}
          </div>
        </div>
        <div className="pointer-events-none absolute right-3 bottom-3 hidden sm:block text-right font-mono text-[9.5px] leading-relaxed text-dim uppercase tracking-wider">
          <div>Offsets drawn ×{heroScene.displayScale}</div>
          <div>Illustrative scenario</div>
        </div>
      </div>

      {/* findings strip */}
      <div className="grid grid-cols-1 sm:grid-cols-3 border-t border-line-strong text-[11px] font-mono">
        <Finding tone="fail" id="CHW-S-04" text="24 ± 3 mm" verdict="FAIL" />
        <Finding tone="review" id="CHW-R-02" text="18 ± 5 mm" verdict="REVIEW" />
        <Finding tone="rescan" id="CHW-V-09" text="occluded" verdict="RESCAN" />
      </div>
    </div>
  );
}

function Finding({ tone, id, text, verdict }: { tone: 'fail' | 'review' | 'rescan'; id: string; text: string; verdict: string }) {
  const color = tone === 'fail' ? 'text-fail' : tone === 'review' ? 'text-review' : 'text-slate';
  return (
    <div className="flex items-center justify-between gap-3 px-3 h-9 whitespace-nowrap border-b sm:border-b-0 sm:border-r last:border-0 border-line-strong">
      <span className="text-ink">{id}</span>
      <span className="text-slate tabular">{text}</span>
      <span className={`${color} font-medium`}>{verdict}</span>
    </div>
  );
}
