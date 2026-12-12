import { costlyGap, modes } from '../data/scenarios';
import { Arrow, Section, SectionHeader } from './ui';

export function CostlyGap() {
  return (
    <Section id="platform">
      <SectionHeader
        index="01"
        label="The costly gap"
        title="Design, quantities, and the built asset drift apart — and nobody holds the evidence."
        lede="Across detailed engineering, construction QA, and operations, discrepancies are found late, argued over without shared evidence, and paid for at commissioning."
      />
      <div className="grid border-t border-l border-line-strong md:grid-cols-3">
        {costlyGap.map((c, i) => (
          <article key={c.flow} className="relative border-r border-b border-line-strong p-6 sm:p-8 flex flex-col">
            <div className="flex items-center justify-between font-mono text-[10.5px] uppercase tracking-wider">
              <span className="text-cad">{c.flow}</span>
              <span className="text-dim">{String(i + 1).padStart(2, '0')}</span>
            </div>
            <div className="mt-1 font-mono text-[10.5px] text-dim uppercase tracking-wider">{c.phase}</div>
            <h3 className="mt-8 text-[20px] font-semibold leading-snug tracking-[-0.01em]">{c.title}</h3>
            <p className="mt-3 text-[14.5px] leading-relaxed text-slate">{c.body}</p>
            <ul className="mt-auto pt-8 space-y-2">
              {c.signals.map((s) => (
                <li key={s} className="flex items-center gap-2.5 font-mono text-[11px] text-slate">
                  <span className="size-1.5 border border-fail/80" aria-hidden />
                  {s}
                </li>
              ))}
            </ul>
          </article>
        ))}
      </div>
    </Section>
  );
}

export function Modes({ onOpen }: { onOpen: (tab: number) => void }) {
  return (
    <Section id="modes">
      <SectionHeader
        index="02"
        label="Verification modes"
        title="Four deterministic audit modes. One evidence ledger."
        lede="Each mode runs versioned rules against the same design, observation, and evidence records — so a finding in one mode can be traced through every other."
      />
      <div className="grid gap-px bg-line-strong border border-line-strong sm:grid-cols-2 lg:grid-cols-4">
        {modes.map((m) => (
          <button
            key={m.key}
            type="button"
            onClick={() => onOpen(m.tab)}
            className="group text-left bg-obsidian p-6 flex flex-col min-h-[260px] transition-colors hover:bg-graphite cursor-pointer"
          >
            <div className="flex items-center justify-between">
              <span className="grid place-items-center size-9 border border-cad/50 font-mono text-[15px] text-cad">{m.key}</span>
              <span className="font-mono text-[10px] text-dim uppercase tracking-wider">Mode {m.key}</span>
            </div>
            <h3 className="mt-6 text-[17px] font-semibold leading-snug">{m.name}</h3>
            <p className="mt-1 font-mono text-[11px] text-slate">{m.short}</p>
            <p className="mt-4 text-[13.5px] leading-relaxed text-slate">{m.body}</p>
            <span className="mt-auto pt-6 inline-flex items-center gap-2 font-mono text-[11px] text-ink/70 group-hover:text-ink">
              Open in inspector <Arrow className="size-3 transition-transform group-hover:translate-x-0.5" />
            </span>
          </button>
        ))}
      </div>

      {/* decision rule strip */}
      <div className="mt-10 grid gap-6 lg:grid-cols-12 items-center border border-line-strong p-6">
        <div className="lg:col-span-4">
          <p className="eyebrow">Decision rule</p>
          <p className="mt-2 text-[15px] leading-relaxed text-ink">
            Tolerance belongs to the rule. Uncertainty belongs to the evidence. The verdict comes from comparing both.
          </p>
        </div>
        <div className="lg:col-span-8 overflow-x-auto">
          <table className="w-full min-w-[520px] font-mono text-[11.5px] tabular">
            <thead>
              <tr className="text-left text-[10px] uppercase tracking-wider text-dim">
                <th className="font-normal pb-2">Observed ± u</th>
                <th className="font-normal pb-2">Interval</th>
                <th className="font-normal pb-2">Limit 15 mm</th>
                <th className="font-normal pb-2">Verdict</th>
              </tr>
            </thead>
            <tbody className="text-slate">
              {[
                ['8 ± 2', '[6, 10]', 'within', 'PASS', 'text-pass'],
                ['15 ± 0', '[15, 15]', 'inclusive limit', 'PASS', 'text-pass'],
                ['18 ± 5', '[13, 23]', 'crosses', 'REVIEW', 'text-review'],
                ['24 ± 3', '[21, 27]', 'lower bound above', 'FAIL', 'text-fail'],
                ['occluded', '—', 'no valid measurement', 'RESCAN', 'text-slate'],
              ].map(([a, b, c, d, cls]) => (
                <tr key={a} className="border-t border-line">
                  <td className="py-1.5 text-ink">{a}</td>
                  <td>{b}</td>
                  <td>{c}</td>
                  <td className={cls}>{d}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </Section>
  );
}
