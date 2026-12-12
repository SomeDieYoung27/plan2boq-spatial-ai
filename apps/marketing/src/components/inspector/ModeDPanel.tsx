import { useState } from 'react';
import { modeD } from '../../data/scenarios';
import { decide, decideMinimum } from '../../lib/metrology';
import { VerdictBadge } from '../ui';

type View = 't1' | 't2' | 'overlay';

const sagVerdict = decide(modeD.findings[0].deltaMm, modeD.findings[0].uncertaintyMm, modeD.findings[0].limitMm);
const corridorVerdict = decideMinimum(610, 10, 900);

export default function ModeDPanel() {
  const [view, setView] = useState<View>('overlay');
  const showT1 = view !== 't2';
  const showT2 = view !== 't1';

  // Elevation: 6.0 m span drawn at 0.08 px/mm; vertical deflection exaggerated ×40 for display
  const V = 0.08 * 40;
  const sagT1 = 2 * V;
  const sagT2 = 13 * V;
  const curve = (sag: number) => `M60 80 Q300 ${80 + sag * 2} 540 80`;

  return (
    <div className="grid gap-8 xl:grid-cols-12">
      <div className="xl:col-span-7">
        <div className="flex flex-wrap items-center justify-between gap-3 mb-3">
          <p className="eyebrow">
            {modeD.t1.scan} ↔ {modeD.t2.scan}
          </p>
          <div className="flex border border-line-strong" role="group" aria-label="Capture epoch">
            {(
              [
                ['t1', modeD.t1.label],
                ['t2', modeD.t2.label],
                ['overlay', 'Overlay'],
              ] as [View, string][]
            ).map(([k, label]) => (
              <button
                key={k}
                type="button"
                onClick={() => setView(k)}
                aria-pressed={view === k}
                className={`px-3 h-8 font-mono text-[10.5px] uppercase tracking-wide border-l first:border-l-0 border-line-strong cursor-pointer transition-colors ${
                  view === k ? 'bg-white/[0.06] text-ink' : 'text-dim hover:text-slate'
                }`}
              >
                {label}
              </button>
            ))}
          </div>
        </div>

        <div className="border border-line-strong bg-obsidian">
          {/* elevation */}
          <svg viewBox="0 0 600 170" className="block w-full" role="img" aria-label="Elevation of pipe span showing deflection between handover and month 6">
            <text x="16" y="20" fill="#5B6475" fontSize="8.5" fontFamily="JetBrains Mono">
              ELEVATION · CHW-S-04 · PS-07 → PS-08 · deflection drawn ×40
            </text>
            {/* supports */}
            {[60, 540].map((x, i) => (
              <g key={x}>
                <line x1={x} y1="40" x2={x} y2="72" stroke="#8A94A6" strokeWidth="1.2" />
                <line x1={x - 14} y1="40" x2={x + 14} y2="40" stroke="#8A94A6" strokeWidth="1.2" />
                <path d={`M${x - 10} 72 h20 l-10 8z`} fill="none" stroke="#8A94A6" />
                <text x={x} y="34" fill="#8A94A6" fontSize="8.5" textAnchor="middle" fontFamily="JetBrains Mono">
                  {i === 0 ? 'PS-07' : 'PS-08'}
                </text>
              </g>
            ))}
            {/* design centreline */}
            <line x1="40" y1="80" x2="560" y2="80" stroke="#38BDF8" strokeOpacity=".5" strokeDasharray="6 4" />
            {showT1 && <path d={curve(sagT1)} fill="none" stroke="#F3F5F8" strokeWidth="2" opacity={view === 'overlay' ? 0.55 : 1} />}
            {showT2 && <path d={curve(sagT2)} fill="none" stroke="#EF4444" strokeWidth="2" />}
            {/* mid-span dim */}
            {view === 'overlay' && (
              <g>
                <line x1="300" y1={80 + sagT1} x2="300" y2={80 + sagT2} stroke="#F3F5F8" strokeWidth=".8" />
                <line x1="294" y1={80 + sagT1} x2="306" y2={80 + sagT1} stroke="#F3F5F8" strokeWidth=".8" />
                <line x1="294" y1={80 + sagT2} x2="306" y2={80 + sagT2} stroke="#F3F5F8" strokeWidth=".8" />
                <text x="312" y={84 + (sagT1 + sagT2) / 2} fill="#EF4444" fontSize="9" fontFamily="JetBrains Mono">
                  Δ 11 mm ± 2 mm
                </text>
              </g>
            )}
            <g fontFamily="JetBrains Mono" fontSize="8.5">
              {showT1 && (
                <text x="60" y="150" fill="#F3F5F8">
                  ■ T1 {modeD.t1.date} · mid-span 2 mm
                </text>
              )}
              {showT2 && (
                <text x="330" y="150" fill="#EF4444">
                  ■ T2 {modeD.t2.date} · mid-span 13 mm
                </text>
              )}
            </g>
          </svg>
          <div className="h-px bg-line-strong" />
          {/* corridor plan */}
          <svg viewBox="0 0 600 150" className="block w-full" role="img" aria-label="Plan of maintenance corridor showing obstruction at month 6">
            <defs>
              <pattern id="hatch-d" width="5" height="5" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
                <line x1="0" y1="0" x2="0" y2="5" stroke="#EF4444" strokeWidth="1.2" />
              </pattern>
            </defs>
            <text x="16" y="20" fill="#5B6475" fontSize="8.5" fontFamily="JetBrains Mono">
              PLAN · MAINTENANCE CORRIDOR · GRID B-2 → B-5
            </text>
            <line x1="40" y1="50" x2="560" y2="50" stroke="rgba(243,245,248,.5)" strokeWidth="1.5" />
            <line x1="40" y1="120" x2="560" y2="120" stroke="rgba(243,245,248,.5)" strokeWidth="1.5" />
            {/* required clear zone */}
            <rect x="40" y="68" width="520" height="52" fill="rgba(16,185,129,.05)" stroke="#10B981" strokeOpacity=".35" strokeDasharray="4 3" />
            <text x="48" y="80" fill="#10B981" fillOpacity=".8" fontSize="8" fontFamily="JetBrains Mono">
              required clear ≥ 900
            </text>
            {showT2 && (
              <g>
                <rect x="300" y="50" width="96" height="45" fill="url(#hatch-d)" stroke="#EF4444" strokeWidth="1.2" />
                <text x="404" y="64" fill="#EF4444" fontSize="8.5" fontFamily="JetBrains Mono">
                  Stored pallets (new at T2)
                </text>
                <g stroke="#F3F5F8" strokeWidth=".8">
                  <line x1="348" y1="95" x2="348" y2="120" />
                  <line x1="342" y1="95" x2="354" y2="95" />
                  <line x1="342" y1="120" x2="354" y2="120" />
                </g>
                <text x="356" y="112" fill="#EF4444" fontSize="9" fontFamily="JetBrains Mono">
                  610
                </text>
              </g>
            )}
            {showT1 && !showT2 && (
              <g stroke="#F3F5F8" strokeWidth=".8">
                <line x1="348" y1="50" x2="348" y2="120" />
                <line x1="342" y1="50" x2="354" y2="50" />
                <line x1="342" y1="120" x2="354" y2="120" />
                <text x="356" y="90" fill="#F3F5F8" stroke="none" fontSize="9" fontFamily="JetBrains Mono">
                  1,210
                </text>
              </g>
            )}
          </svg>
        </div>
      </div>

      <div className="xl:col-span-5 flex flex-col gap-3">
        <p className="eyebrow">Drift findings vs. handover baseline</p>
        {modeD.findings.map((f, i) => (
          <div key={f.id} className="border border-line-strong p-4">
            <div className="flex items-start justify-between gap-3">
              <div>
                <div className="font-mono text-[10.5px] text-slate">
                  {f.id} · {f.rule}
                </div>
                <div className="mt-1 text-[13.5px] text-ink leading-snug">{f.subject}</div>
              </div>
              <VerdictBadge verdict={i === 0 ? sagVerdict : corridorVerdict} compact />
            </div>
            <div className="mt-3 grid grid-cols-3 gap-2 font-mono text-[11px] tabular">
              <div>
                <div className="text-dim text-[9.5px] uppercase">T1</div>
                <div className="text-ink">{f.t1}</div>
              </div>
              <div>
                <div className="text-dim text-[9.5px] uppercase">T2</div>
                <div className="text-fail">{f.t2}</div>
              </div>
              <div>
                <div className="text-dim text-[9.5px] uppercase">Limit</div>
                <div className="text-ink">{f.limit}</div>
              </div>
            </div>
          </div>
        ))}

        <div className="border border-line-strong p-4">
          <div className="flex items-center justify-between">
            <p className="eyebrow">Repeatable inspection route</p>
            <span className="font-mono text-[9.5px] uppercase tracking-wider text-dim border border-line-strong px-1.5 py-0.5">
              Roadmap preview
            </span>
          </div>
          <ol className="mt-4 relative">
            {modeD.route.map((w, i) => (
              <li key={w.id} className="relative flex items-center gap-3 pb-3 last:pb-0">
                {i < modeD.route.length - 1 && <span className="absolute left-[5px] top-3 h-full w-px bg-line-strong" aria-hidden />}
                <span
                  className={`relative z-10 size-[11px] border ${w.action === 'Capture' ? 'border-cad bg-obsidian' : 'border-slate bg-slate/30'}`}
                  aria-hidden
                />
                <span className="font-mono text-[11px] text-ink w-12">{w.id}</span>
                <span className="text-[12.5px] text-slate flex-1">{w.label}</span>
                <span className="font-mono text-[10px] text-dim">{w.action}</span>
              </li>
            ))}
          </ol>
          <p className="mt-4 text-[12px] leading-relaxed text-dim">
            The same waypoints are re-captured each period and registered to the handover baseline. Captures run with a
            handheld or tripod scanner today; robotic capture is on the roadmap.
          </p>
        </div>
      </div>
    </div>
  );
}
