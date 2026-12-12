import { pillars } from '../data/scenarios';
import ArchitectureDiagram from './ArchitectureDiagram';
import { Section, SectionHeader } from './ui';

const evidenceRecord = `{
  "claim":             "observed_position",
  "asset_id":          "CHW-S-04",
  "source_type":       "lidar_scan",
  "source_id":         "SCAN-T1-0042",
  "source_revision":   "r3",
  "extraction_method": "cylinder_fit",
  "coordinate_frame":  "SITE_GRID_01",
  "capture_tier":      3,
  "uncertainty_mm":    3.0,
  "confidence":        0.94,
  "point_cloud_bbox":  31,
  "timestamp":         "2026-03-02T10:14:07Z",
  "reviewer_id":       null
}`;

const invariants = [
  'Duplicate asset, observation or evidence IDs',
  'Dangling references to missing levels, hosts or evidence',
  'Confidence outside [0, 1], NaN / Inf, or non-positive dimensions',
  'Bare numbers silently promoted to measured values',
  'Untyped geometry or coordinates without a named frame',
];

export default function Architecture() {
  return (
    <Section id="architecture">
      <SectionHeader
        index="04"
        label="Architecture & verification standards"
        title="Design intent, physical reality, and evidence are kept separate — by construction."
        lede="For technical evaluators: the platform is built on a three-graph model. Design and observation are never collapsed into one mutable model, and every derived number can be traced to the files that produced it."
      />

      <ArchitectureDiagram />

      <div className="mt-6 grid gap-px bg-line-strong border border-line-strong md:grid-cols-3">
        {pillars.map((p, i) => (
          <article key={p.title} className="bg-obsidian p-6 sm:p-7 flex flex-col">
            <span className="font-mono text-[10.5px] text-dim">P-{String(i + 1).padStart(2, '0')}</span>
            <h3 className="mt-4 text-[17px] font-semibold">{p.title}</h3>
            <p className="mt-3 mb-6 text-[13.5px] leading-relaxed text-slate">{p.body}</p>
            <ul className="mt-auto pt-5 space-y-1.5 border-t border-line">
              {p.spec.map((s) => (
                <li key={s} className="pt-1.5 font-mono text-[11px] text-ink/85">
                  {s}
                </li>
              ))}
            </ul>
          </article>
        ))}
      </div>

      <div className="mt-6 grid gap-6 lg:grid-cols-12">
        <div className="lg:col-span-7 panel overflow-hidden">
          <div className="flex items-center justify-between px-4 h-9 border-b border-line-strong font-mono text-[10.5px] text-dim">
            <span>evidence/SCAN-T1-0042/claims/0193.json</span>
            <span>illustrative</span>
          </div>
          <pre className="overflow-x-auto p-4 sm:p-5 font-mono text-[11.5px] leading-[1.7] text-slate">
            <code>
              {evidenceRecord.split('\n').map((line, i) => {
                const m = line.match(/^(\s*)"([^"]+)":(\s*)(.*)$/);
                if (!m) return <div key={i} className="text-dim">{line}</div>;
                const hl = m[2] === 'uncertainty_mm';
                return (
                  <div key={i} className={hl ? 'bg-review/[0.07] -mx-5 px-5' : ''}>
                    {m[1]}
                    <span className="text-cad">"{m[2]}"</span>:{m[3]}
                    <span className={hl ? 'text-review' : 'text-ink'}>{m[4]}</span>
                  </div>
                );
              })}
            </code>
          </pre>
          <div className="border-t border-line-strong px-4 sm:px-5 py-3 font-mono text-[11px] text-slate">
            <span className="text-cad">RULE-MEP-014</span> · allowed_tolerance_mm: <span className="text-ink">15.0</span> (inclusive) — stored on the
            rule, never on the evidence
          </div>
        </div>

        <div className="lg:col-span-5 panel p-6">
          <p className="eyebrow">Schema invariants</p>
          <h3 className="mt-3 text-[17px] font-semibold">The data contract rejects, rather than guesses.</h3>
          <ul className="mt-5 space-y-3">
            {invariants.map((v) => (
              <li key={v} className="flex gap-3 text-[13.5px] leading-snug text-slate">
                <span className="mt-[5px] font-mono text-[10px] text-fail shrink-0">REJECT</span>
                {v}
              </li>
            ))}
          </ul>
          <p className="mt-6 pt-5 border-t border-line text-[12.5px] leading-relaxed text-dim">
            ML perception is benchmarked against classical baselines, evaluated on layouts held out by project family, and
            used to propose — deterministic rules decide.
          </p>
        </div>
      </div>
    </Section>
  );
}
