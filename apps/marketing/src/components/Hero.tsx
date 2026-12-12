import { lazy, Suspense } from 'react';
import { Arrow } from './ui';

const HeroScene = lazy(() => import('./HeroScene'));

const stats = [
  { k: 'IFC4 + CAD + LiDAR', v: 'Native inputs' },
  { k: 'Pass / Review / Fail', v: '3-state metrology' },
  { k: 'Every claim', v: 'Linked to raw evidence' },
];

export default function Hero({ onPilot }: { onPilot: () => void }) {
  return (
    <section id="top" className="relative">
      <div className="mx-auto grid max-w-[1280px] gap-12 px-5 sm:px-8 pt-12 pb-16 sm:pt-16 lg:grid-cols-12 lg:gap-10 lg:pb-20">
        <div className="lg:col-span-5 lg:pt-6">
          <p className="eyebrow mb-7 leading-relaxed">
            Spatial verification infrastructure
            <span className="text-dim"> · </span>Data centers<span className="text-dim"> · </span>Substations
            <span className="text-dim"> · </span>EPC
          </p>
          <h1 className="text-[38px] sm:text-[50px] lg:text-[54px] leading-[1.03] font-semibold tracking-[-0.035em] text-balance">
            Catch design, quantity, and as-built discrepancies before handover.
          </h1>
          <p className="mt-6 max-w-[34rem] text-[16.5px] leading-relaxed text-slate">
            Unify CAD/IFC designs, contractor BOQs, and 3D LiDAR scans into one evidence-backed verification ledger —
            separating engineering tolerances from measurement uncertainty.
          </p>
          <div className="mt-9 flex flex-col sm:flex-row sm:flex-wrap gap-3 [&>*]:whitespace-nowrap">
            <button type="button" onClick={onPilot} className="btn-primary">
              Request a Mechanical Room Pilot
              <Arrow />
            </button>
            <a href="#demo" className="btn-secondary">
              Explore Live Audit Scenario
            </a>
          </div>

          <dl className="mt-12 grid grid-cols-1 sm:grid-cols-3 border-y border-line-strong">
            {stats.map((s, i) => (
              <div
                key={s.k}
                className={`py-4 sm:px-4 ${i > 0 ? 'border-t sm:border-t-0 sm:border-l border-line-strong' : 'sm:pl-0'}`}
              >
                <dt className="font-mono text-[11.5px] text-ink leading-snug">{s.k}</dt>
                <dd className="mt-1 text-[12.5px] text-slate">{s.v}</dd>
              </div>
            ))}
          </dl>
        </div>

        <div className="lg:col-span-7">
          <Suspense
            fallback={
              <div className="panel ticks aspect-[4/3] grid place-items-center">
                <span className="font-mono text-[11px] text-dim uppercase tracking-wider">Loading model…</span>
              </div>
            }
          >
            <HeroScene />
          </Suspense>
        </div>
      </div>
    </section>
  );
}
