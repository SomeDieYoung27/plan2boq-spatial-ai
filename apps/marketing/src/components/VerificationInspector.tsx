import { useRef, type KeyboardEvent } from 'react';
import ModeAPanel from './inspector/ModeAPanel';
import ModeBPanel from './inspector/ModeBPanel';
import ModeCPanel from './inspector/ModeCPanel';
import ModeDPanel from './inspector/ModeDPanel';
import { IllustrativeTag, Section, SectionHeader } from './ui';

const tabs = [
  { mode: 'B', label: 'Cross-Sheet & BOQ Reconciliation', short: 'Cross-sheet & BOQ', Panel: ModeBPanel },
  { mode: 'C', label: 'Design vs. As-Built LiDAR Tolerance', short: 'As-built tolerance', Panel: ModeCPanel },
  { mode: 'A', label: 'Code & Clearance Audit', short: 'Code & clearance', Panel: ModeAPanel },
  { mode: 'D', label: 'Temporal Drift & O&M Inspection', short: 'Temporal drift', Panel: ModeDPanel },
];

export default function VerificationInspector({ tab, onTab }: { tab: number; onTab: (i: number) => void }) {
  const refs = useRef<(HTMLButtonElement | null)[]>([]);
  const { Panel } = tabs[tab];

  const onKey = (e: KeyboardEvent<HTMLDivElement>) => {
    const dir = e.key === 'ArrowRight' ? 1 : e.key === 'ArrowLeft' ? -1 : 0;
    if (!dir) return;
    e.preventDefault();
    const next = (tab + dir + tabs.length) % tabs.length;
    onTab(next);
    refs.current[next]?.focus();
  };

  return (
    <Section id="demo">
      <SectionHeader
        index="03"
        label="Interactive demo"
        title="A verification inspector, not a dashboard of guesses."
        lede="Four audit modes against one mechanical-room package. Every verdict carries its rule ID, its evidence reference, and — where something was measured — its uncertainty."
      />

      <div className="panel ticks">
        {/* window bar */}
        <div className="flex flex-wrap items-center gap-x-6 gap-y-1 px-4 py-2.5 border-b border-line-strong font-mono text-[10.5px] text-dim uppercase tracking-wider">
          <span className="text-ink">Audit run · DC-MEP-SYN-01</span>
          <span>Design REV-C</span>
          <span>Frame SITE_GRID_01</span>
          <span className="hidden md:inline">Ruleset v0.4</span>
          <IllustrativeTag className="sm:ml-auto" />
        </div>

        {/* tabs */}
        <div role="tablist" aria-label="Verification modes" onKeyDown={onKey} className="grid grid-cols-2 lg:grid-cols-4 border-b border-line-strong">
          {tabs.map((t, i) => {
            const on = i === tab;
            return (
              <button
                key={t.mode}
                ref={(el) => {
                  refs.current[i] = el;
                }}
                id={`tab-${t.mode}`}
                role="tab"
                type="button"
                aria-selected={on}
                aria-controls={`panel-${t.mode}`}
                tabIndex={on ? 0 : -1}
                onClick={() => onTab(i)}
                className={`relative text-left px-4 py-3.5 border-line-strong transition-colors cursor-pointer
                  ${i % 2 === 1 ? 'border-l' : ''} ${i > 0 ? 'lg:border-l' : ''} ${i > 1 ? 'border-t lg:border-t-0' : ''}
                  ${on ? 'bg-white/[0.035]' : 'hover:bg-white/[0.015]'}`}
              >
                {on && <span className="absolute inset-x-0 top-0 h-px bg-cad" aria-hidden />}
                <span className={`font-mono text-[10.5px] ${on ? 'text-cad' : 'text-dim'}`}>MODE {t.mode}</span>
                <span className={`mt-1 block text-[13px] leading-snug ${on ? 'text-ink' : 'text-slate'}`}>
                  <span className="hidden sm:inline">{t.label}</span>
                  <span className="sm:hidden">{t.short}</span>
                </span>
              </button>
            );
          })}
        </div>

        <div
          role="tabpanel"
          id={`panel-${tabs[tab].mode}`}
          aria-labelledby={`tab-${tabs[tab].mode}`}
          className="p-4 sm:p-6 lg:p-8"
        >
          <Panel />
        </div>

        {/* status bar */}
        <div className="flex flex-wrap items-center gap-x-6 gap-y-1 px-4 py-2.5 border-t border-line-strong font-mono text-[10px] text-dim">
          <span>Deterministic: same inputs + same ruleset → same report</span>
          <span className="hidden md:inline">Inputs hashed in evidence store</span>
          <span className="sm:ml-auto">Tolerance ≠ uncertainty</span>
        </div>
      </div>
    </Section>
  );
}
