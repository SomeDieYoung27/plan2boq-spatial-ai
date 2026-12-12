import { useState } from 'react';

type NodeId = 'evidence' | 'design' | 'observation' | 'recon' | 'identity' | 'audit' | 'docs';

interface NodeDef {
  id: NodeId;
  x: number;
  y: number;
  w: number;
  h: number;
  title: string;
  sub: string;
  detail: string;
  tags: string[];
}

const nodes: NodeDef[] = [
  {
    id: 'evidence',
    x: 260,
    y: 20,
    w: 400,
    h: 64,
    title: 'Evidence Store',
    sub: 'PDF · DWG · IFC4 · LiDAR · RGB',
    detail:
      'Immutable, content-hashed source files. Nothing downstream edits evidence; every claim points back to a file, revision, sheet region or point-cloud bounding box.',
    tags: ['source_type', 'source_revision', 'sha256'],
  },
  {
    id: 'design',
    x: 60,
    y: 140,
    w: 300,
    h: 64,
    title: 'DesignGraph',
    sub: 'What should exist',
    detail:
      'Design intent at a named revision: typed 2D/3D primitives in explicit coordinate frames, logical connectivity from P&IDs kept separate from physical routing.',
    tags: ['design_position', 'REV-C', 'IFC4'],
  },
  {
    id: 'observation',
    x: 560,
    y: 140,
    w: 300,
    h: 64,
    title: 'ObservationGraph',
    sub: 'What was observed at timestamp T',
    detail:
      'Every capture is stored as its own timestamped observation with sensor, registration and capture tier. Observations never overwrite design — both are kept permanently.',
    tags: ['observed_position', 'timestamp', 'capture_tier'],
  },
  {
    id: 'recon',
    x: 260,
    y: 260,
    w: 400,
    h: 64,
    title: 'Reconciliation',
    sub: 'Deterministic spatial math + uncertainty',
    detail:
      'SE(3) registration, point-to-mesh distances, plane / cylinder fitting and correspondence. Measurement uncertainty is propagated explicitly into uncertainty_mm on every derived value.',
    tags: ['registration', 'distances', 'uncertainty_mm'],
  },
  {
    id: 'identity',
    x: 260,
    y: 370,
    w: 400,
    h: 64,
    title: 'Asset Identity Graph',
    sub: 'Persistent asset_id ↔ every claim',
    detail:
      'Drawings, schedules, BOQ rows and scan detections all resolve to one persistent asset_id. This is where duplicate views and superseded revisions are caught.',
    tags: ['asset_id', 'claims[]', 'dedupe'],
  },
  {
    id: 'audit',
    x: 60,
    y: 480,
    w: 300,
    h: 64,
    title: 'AuditReport',
    sub: 'Pass · Review · Fail',
    detail:
      'Versioned rules (Modes A–D) produce 3-state verdicts with rule ID, rule version, allowed_tolerance_mm and links to the exact evidence used.',
    tags: ['RULE-MEP-014', 'verdict', 'rule_version'],
  },
  {
    id: 'docs',
    x: 560,
    y: 480,
    w: 300,
    h: 64,
    title: 'BOQ · Priced BOM · Schedules · IFC4',
    sub: 'Measurement engine outputs',
    detail:
      'Quantities computed with decimal arithmetic from verified assets, each row traceable to its elements. Exports to IFC4, Excel measurement sheets and annotated DXF / PDF redlines.',
    tags: ['element→row', 'Decimal', 'IFC4 export'],
  },
];

const edges: { from: NodeId; to: NodeId; d: string }[] = [
  { from: 'evidence', to: 'design', d: 'M360 84 V112 H210 V140' },
  { from: 'evidence', to: 'observation', d: 'M560 84 V112 H710 V140' },
  { from: 'design', to: 'recon', d: 'M210 204 V232 H400 V260' },
  { from: 'observation', to: 'recon', d: 'M710 204 V232 H520 V260' },
  { from: 'recon', to: 'identity', d: 'M460 324 V370' },
  { from: 'identity', to: 'audit', d: 'M400 434 V458 H210 V480' },
  { from: 'identity', to: 'docs', d: 'M520 434 V458 H710 V480' },
];

export default function ArchitectureDiagram() {
  const [sel, setSel] = useState<NodeId>('recon');
  const node = nodes.find((n) => n.id === sel)!;
  const related = new Set<NodeId>([sel]);
  edges.forEach((e) => {
    if (e.from === sel) related.add(e.to);
    if (e.to === sel) related.add(e.from);
  });

  return (
    <div className="grid gap-6 lg:grid-cols-12">
      <div className="lg:col-span-8 panel ticks bg-obsidian p-3 sm:p-5 overflow-x-auto">
        <p className="sm:hidden mb-2 font-mono text-[10px] text-dim">Scroll → · tap a node</p>
        <svg viewBox="0 0 920 564" className="block w-full min-w-[620px]" role="group" aria-label="Three-graph architecture diagram">
          <defs>
            <marker id="arrow" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="6" markerHeight="6" orient="auto">
              <path d="M0 0 L8 4 L0 8 z" fill="#8A94A6" />
            </marker>
            <marker id="arrow-on" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="6" markerHeight="6" orient="auto">
              <path d="M0 0 L8 4 L0 8 z" fill="#38BDF8" />
            </marker>
          </defs>

          {/* separation guide between design and observation */}
          <line x1="460" y1="120" x2="460" y2="226" stroke="rgba(255,255,255,.12)" strokeDasharray="2 4" />
          <text x="460" y="176" fill="#5B6475" fontSize="9" textAnchor="middle" fontFamily="JetBrains Mono">
            never merged
          </text>

          {edges.map((e) => {
            const on = e.from === sel || e.to === sel;
            return (
              <g key={`${e.from}-${e.to}`}>
                <path d={e.d} fill="none" stroke={on ? '#38BDF8' : 'rgba(138,148,166,.45)'} strokeWidth="1.2" markerEnd={`url(#${on ? 'arrow-on' : 'arrow'})`} />
                {on && <path d={e.d} fill="none" stroke="#38BDF8" strokeWidth="1.2" strokeDasharray="4 12" className="animate-dash" />}
              </g>
            );
          })}

          {nodes.map((n) => {
            const on = n.id === sel;
            const rel = related.has(n.id);
            return (
              <g
                key={n.id}
                role="button"
                tabIndex={0}
                aria-pressed={on}
                aria-label={`${n.title}: ${n.sub}`}
                onClick={() => setSel(n.id)}
                onMouseEnter={() => setSel(n.id)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' || e.key === ' ') {
                    e.preventDefault();
                    setSel(n.id);
                  }
                }}
                className="cursor-pointer outline-none [&:focus-visible>rect]:stroke-ink"
                opacity={rel ? 1 : 0.55}
              >
                <rect
                  x={n.x}
                  y={n.y}
                  width={n.w}
                  height={n.h}
                  fill={on ? 'rgba(56,189,248,.08)' : '#0F131A'}
                  stroke={on ? '#38BDF8' : 'rgba(255,255,255,.18)'}
                />
                <path d={`M${n.x} ${n.y + 8} V${n.y} H${n.x + 8}`} stroke="#F3F5F8" strokeOpacity=".6" fill="none" />
                <text x={n.x + 16} y={n.y + 27} fill="#F3F5F8" fontSize="15" fontWeight="600" fontFamily="Inter Variable, Inter, sans-serif">
                  {n.title}
                </text>
                <text x={n.x + 16} y={n.y + 47} fill="#8A94A6" fontSize="10.5" fontFamily="JetBrains Mono">
                  {n.sub}
                </text>
              </g>
            );
          })}
        </svg>
      </div>

      <aside className="lg:col-span-4 panel p-6 flex flex-col" aria-live="polite">
        <p className="eyebrow">Selected component</p>
        <h3 className="mt-3 text-[20px] font-semibold leading-snug">{node.title}</h3>
        <p className="mt-1 font-mono text-[11px] text-cad">{node.sub}</p>
        <p className="mt-5 text-[14px] leading-relaxed text-slate">{node.detail}</p>
        <div className="mt-6 flex flex-wrap gap-2">
          {node.tags.map((t) => (
            <span key={t} className="border border-line-strong px-2 py-1 font-mono text-[10.5px] text-slate">
              {t}
            </span>
          ))}
        </div>
        <p className="mt-auto pt-8 font-mono text-[10.5px] text-dim leading-relaxed">
          Core geometry, measurement and audit packages carry no dependency on web frameworks, ML runtimes or external
          model providers.
        </p>
      </aside>
    </div>
  );
}
