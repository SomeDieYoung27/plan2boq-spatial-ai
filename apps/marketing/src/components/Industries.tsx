import type { ReactElement } from 'react';
import { industries } from '../data/scenarios';
import { Section, SectionHeader } from './ui';

const icons: Record<string, ReactElement> = {
  'Data Centers': (
    <g>
      <rect x="6" y="10" width="18" height="34" />
      <rect x="28" y="10" width="18" height="34" />
      {[16, 22, 28, 34].map((y) => (
        <g key={y}>
          <line x1="9" y1={y} x2="21" y2={y} />
          <line x1="31" y1={y} x2="43" y2={y} />
        </g>
      ))}
      <path d="M2 6 H50 M58 6 V44" />
      <circle cx="58" cy="44" r="4" />
    </g>
  ),
  'Grid Substations & BESS': (
    <g>
      <path d="M8 44 L16 8 L24 44 M10 34 H22 M12 24 H20" />
      <rect x="32" y="26" width="26" height="18" />
      <line x1="38" y1="26" x2="38" y2="44" />
      <line x1="44" y1="26" x2="44" y2="44" />
      <line x1="50" y1="26" x2="50" y2="44" />
      <path d="M16 8 Q36 2 58 14" />
    </g>
  ),
  'Industrial & Process EPCs': (
    <g>
      <path d="M4 44 V18 H60 V44 M4 30 H60" />
      <line x1="18" y1="18" x2="18" y2="44" />
      <line x1="32" y1="18" x2="32" y2="44" />
      <line x1="46" y1="18" x2="46" y2="44" />
      <circle cx="12" cy="12" r="3" />
      <circle cx="24" cy="12" r="3" />
      <circle cx="36" cy="12" r="3" />
      <path d="M2 12 H62" strokeDasharray="2 3" />
    </g>
  ),
  'Renewable & Megaprojects': (
    <g>
      {[0, 1, 2].map((r) =>
        [0, 1, 2, 3].map((c) => (
          <path key={`${r}-${c}`} d={`M${4 + c * 15 + r * 3} ${16 + r * 10} h12 l-3 8 h-12 z`} />
        )),
      )}
    </g>
  ),
};

export default function Industries() {
  return (
    <Section id="industries">
      <SectionHeader
        index="05"
        label="Target infrastructure"
        title="Built for fixed physical assets where a millimetre or a metre is a contract dispute."
        lede="Starting narrow and deep in data center chilled-water plant, then expanding to electrical rooms, switchgear, cable trays, substations, and BESS."
      />
      <div className="grid gap-px bg-line-strong border border-line-strong sm:grid-cols-2 lg:grid-cols-4">
        {industries.map((ind) => (
          <article key={ind.name} className={`bg-obsidian p-6 flex flex-col min-h-[340px] ${ind.active ? 'relative' : ''}`}>
            {ind.active && <span className="absolute inset-x-0 top-0 h-px bg-cad" aria-hidden />}
            <div className="flex items-start justify-between">
              <svg
                viewBox="0 0 64 48"
                className={`h-12 w-16 ${ind.active ? 'stroke-cad' : 'stroke-slate'}`}
                fill="none"
                strokeWidth="1.2"
                aria-hidden
              >
                {icons[ind.name]}
              </svg>
              <span
                className={`font-mono text-[9.5px] uppercase tracking-wider px-1.5 py-0.5 border ${
                  ind.active ? 'text-cad border-cad/50' : 'text-dim border-line-strong'
                }`}
              >
                {ind.status}
              </span>
            </div>
            <h3 className="mt-8 text-[18px] font-semibold">{ind.name}</h3>
            <p className="mt-3 text-[13.5px] leading-relaxed text-slate">{ind.body}</p>
            <ul className="mt-auto pt-6 flex flex-wrap gap-1.5">
              {ind.assets.map((a) => (
                <li key={a} className="font-mono text-[10.5px] text-slate border border-line px-1.5 py-0.5">
                  {a}
                </li>
              ))}
            </ul>
          </article>
        ))}
      </div>
      <p className="mt-6 font-mono text-[11px] text-dim">
        Delivery regions: United States · UAE · European Union · Tier-1 Indian megaprojects
      </p>
    </Section>
  );
}
