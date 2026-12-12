import { Arrow, Section } from './ui';

const inputs = [
  ['IFC4 or CAD package', 'Mechanical room design at a named revision'],
  ['Contractor BOQ', 'XLSX / CSV quantities as submitted'],
  ['Site LiDAR scan', 'E57 / LAS — or request our synthetic benchmark room'],
];
const outputs = [
  ['Interactive discrepancy report', 'Pass / Review / Fail per rule, with evidence links'],
  ['Quantity reconciliation', 'Duplicate and superseded quantities, row by row'],
  ['Redlines & measurement sheets', 'Annotated DXF / PDF and Excel, ready to audit'],
];

export default function PilotCTA({ onPilot }: { onPilot: (preset?: 'synthetic') => void }) {
  return (
    <Section id="pilot">
      <div className="panel ticks grid lg:grid-cols-12">
        <div className="lg:col-span-5 p-6 sm:p-10 border-b lg:border-b-0 lg:border-r border-line-strong flex flex-col">
          <div className="eyebrow flex items-center gap-3">
            <span className="text-ink">06</span>
            <span className="h-px w-8 bg-line-strong" aria-hidden />
            <span>Pilot</span>
          </div>
          <h2 className="mt-6 text-[30px] sm:text-[38px] leading-[1.08] font-semibold tracking-[-0.025em] text-balance">
            Run a 1-room mechanical verification pilot.
          </h2>
          <p className="mt-5 text-[15px] leading-relaxed text-slate">
            Send one mechanical room. Get back an interactive discrepancy report and a quantity reconciliation you can check
            line by line against your own files.
          </p>
          <div className="mt-auto pt-10 flex flex-wrap gap-3 [&>*]:whitespace-nowrap">
            <button type="button" className="btn-primary" onClick={() => onPilot()}>
              Request Pilot Audit <Arrow />
            </button>
            <button type="button" className="btn-secondary" onClick={() => onPilot('synthetic')}>
              Use the synthetic benchmark room
            </button>
          </div>
        </div>

        <div className="lg:col-span-7 grid sm:grid-cols-2">
          <List title="You submit" items={inputs} marker="in" />
          <List title="You receive" items={outputs} marker="out" className="border-t sm:border-t-0 sm:border-l border-line-strong" />
        </div>
      </div>
    </Section>
  );
}

function List({ title, items, marker, className = '' }: { title: string; items: string[][]; marker: string; className?: string }) {
  return (
    <div className={`p-6 sm:p-10 ${className}`}>
      <p className="eyebrow">{title}</p>
      <ol className="mt-6 space-y-6">
        {items.map(([h, d], i) => (
          <li key={h} className="flex gap-4">
            <span className="font-mono text-[10.5px] text-dim pt-0.5 w-10 shrink-0">
              {marker}.{i + 1}
            </span>
            <div>
              <div className="text-[14.5px] text-ink">{h}</div>
              <div className="mt-1 text-[13px] text-slate leading-snug">{d}</div>
            </div>
          </li>
        ))}
      </ol>
    </div>
  );
}
