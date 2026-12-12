import { useState } from 'react';
import { modeA } from '../../data/scenarios';
import { decideMinimum, mm, verdictColor } from '../../lib/metrology';
import { VerdictBadge } from '../ui';

const checks = modeA.checks.map((c) => ({ ...c, verdict: decideMinimum(c.observedMm, c.uncertaintyMm, c.requiredMm) }));

export default function ModeAPanel() {
  const [sel, setSel] = useState(checks[0].id);
  const active = checks.find((c) => c.id === sel)!;
  const dim = (id: string) => (sel === id ? 1 : 0.35);
  const col = (id: string) => verdictColor[checks.find((c) => c.id === id)!.verdict];

  return (
    <div className="grid gap-8 xl:grid-cols-12">
      <div className="xl:col-span-7">
        <div className="flex items-center justify-between mb-3">
          <p className="eyebrow">{modeA.room} · plan at FFL</p>
          <p className="font-mono text-[10px] text-dim">Click a check to inspect</p>
        </div>
        <div className="border border-line-strong bg-obsidian">
          <svg viewBox="0 0 640 380" className="block w-full" role="img" aria-label="Plan of electrical room showing clearance checks">
            <defs>
              <pattern id="hatch-fail" width="5" height="5" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
                <line x1="0" y1="0" x2="0" y2="5" stroke="#EF4444" strokeWidth="1.2" />
              </pattern>
              <pattern id="hatch-rev" width="5" height="5" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
                <line x1="0" y1="0" x2="0" y2="5" stroke="#F59E0B" strokeWidth="1.2" />
              </pattern>
            </defs>
            {/* grid */}
            {[120, 240, 360, 480].map((x, i) => (
              <g key={x}>
                <line x1={x} y1="8" x2={x} y2="372" stroke="rgba(255,255,255,.06)" strokeDasharray="4 4" />
                <text x={x} y="14" fill="#5B6475" fontSize="8" textAnchor="middle" fontFamily="JetBrains Mono">
                  {['B', 'C', 'D', 'E'][i]}
                </text>
              </g>
            ))}
            {[120, 240].map((y, i) => (
              <g key={y}>
                <line x1="8" y1={y} x2="632" y2={y} stroke="rgba(255,255,255,.06)" strokeDasharray="4 4" />
                <text x="10" y={y - 3} fill="#5B6475" fontSize="8" fontFamily="JetBrains Mono">
                  {i + 2}
                </text>
              </g>
            ))}
            {/* room */}
            <rect x="20" y="20" width="600" height="340" fill="none" stroke="rgba(243,245,248,.45)" strokeWidth="1.5" />

            {/* CHW-R-02 crossing (pipe) */}
            <g opacity={dim('CLR-03') * 0.6 + 0.4}>
              <line x1="20" y1="170" x2="620" y2="170" stroke="#38BDF8" strokeWidth="5" opacity=".35" />
              <line x1="20" y1="170" x2="620" y2="170" stroke="#38BDF8" strokeWidth="1" strokeDasharray="8 4" />
              <text x="30" y="162" fill="#38BDF8" fontSize="8.5" fontFamily="JetBrains Mono">
                CHW-R-02 · DN300 · EL +3,150 (overhead)
              </text>
            </g>
            {/* Cable tray CT-05 */}
            <g opacity={Math.max(dim('CLR-02'), dim('CLR-03')) * 0.6 + 0.4}>
              <rect x="432" y="96" width="12" height="134" fill="none" stroke="#8A94A6" strokeWidth="1" />
              <line x1="438" y1="96" x2="438" y2="230" stroke="#8A94A6" strokeWidth=".6" strokeDasharray="2 3" />
              <text x="450" y="112" fill="#8A94A6" fontSize="8.5" fontFamily="JetBrains Mono">
                CT-05 · EL +2,810
              </text>
            </g>

            {/* SWG-02 line-up */}
            <g>
              <rect x="80" y="30" width="300" height="40" fill="rgba(56,189,248,.06)" stroke="#38BDF8" strokeWidth="1.2" />
              {[130, 180, 230, 280, 330].map((x) => (
                <line key={x} x1={x} y1="30" x2={x} y2="70" stroke="#38BDF8" strokeOpacity=".5" />
              ))}
              <text x="90" y="54" fill="#38BDF8" fontSize="9" fontFamily="JetBrains Mono">
                SWG-02
              </text>
            </g>
            {/* CLR-01 required zone + column */}
            <g opacity={dim('CLR-01')} onClick={() => setSel('CLR-01')} className="cursor-pointer">
              <rect x="80" y="70" width="300" height="30" fill="rgba(255,255,255,.03)" stroke="#F3F5F8" strokeOpacity=".6" strokeDasharray="4 3" />
              <text x="90" y="88" fill="#8A94A6" fontSize="8" fontFamily="JetBrains Mono">
                Front working space ≥ 1,200
              </text>
              <rect x="290" y="93.5" width="14" height="6.5" fill="url(#hatch-fail)" />
              <rect x="290" y="93.5" width="14" height="14" fill="none" stroke={col('CLR-01')} strokeWidth="1.5" />
              <text x="310" y="118" fill={col('CLR-01')} fontSize="8.5" fontFamily="JetBrains Mono">
                SC-14
              </text>
              {/* dimension */}
              <g stroke="#F3F5F8" strokeWidth=".8">
                <line x1="398" y1="70" x2="398" y2="93.5" />
                <line x1="393" y1="70" x2="403" y2="70" />
                <line x1="393" y1="93.5" x2="403" y2="93.5" />
                <line x1="304" y1="93.5" x2="403" y2="93.5" strokeDasharray="2 2" strokeOpacity=".5" />
              </g>
              <text x="408" y="86" fill="#F3F5F8" fontSize="8.5" fontFamily="JetBrains Mono">
                940 ± 6
              </text>
            </g>

            {/* TX-01 + CLR-02 */}
            <g>
              <rect x="470" y="200" width="100" height="100" fill="rgba(56,189,248,.06)" stroke="#38BDF8" strokeWidth="1.2" />
              <path d="M470 200 L570 300 M570 200 L470 300" stroke="#38BDF8" strokeOpacity=".3" />
              <text x="520" y="318" fill="#38BDF8" fontSize="9" textAnchor="middle" fontFamily="JetBrains Mono">
                TX-01
              </text>
            </g>
            <g opacity={dim('CLR-02')} onClick={() => setSel('CLR-02')} className="cursor-pointer">
              <rect x="445" y="200" width="25" height="100" fill="rgba(255,255,255,.03)" stroke="#F3F5F8" strokeOpacity=".6" strokeDasharray="4 3" />
              <rect x="444.6" y="230" width="0.8" height="16" fill={col('CLR-02')} />
              <rect x="432" y="230" width="12.6" height="16" fill="url(#hatch-rev)" stroke={col('CLR-02')} strokeWidth="1.2" />
              <text x="426" y="262" fill={col('CLR-02')} fontSize="8.5" textAnchor="end" fontFamily="JetBrains Mono">
                985 ± 20 · req 1,000
              </text>
            </g>

            {/* CLR-03 crossing marker */}
            <g opacity={dim('CLR-03')} onClick={() => setSel('CLR-03')} className="cursor-pointer">
              <circle cx="438" cy="170" r="10" fill="none" stroke={col('CLR-03')} strokeWidth="1.5" />
              <line x1="438" y1="156" x2="438" y2="184" stroke={col('CLR-03')} />
              <line x1="424" y1="170" x2="452" y2="170" stroke={col('CLR-03')} />
              <text x="454" y="150" fill={col('CLR-03')} fontSize="8.5" fontFamily="JetBrains Mono">
                Δz 340 ± 6 · req ≥ 300
              </text>
            </g>

            {/* north / scale */}
            <g fontFamily="JetBrains Mono" fontSize="8" fill="#5B6475">
              <line x1="40" y1="340" x2="120" y2="340" stroke="#5B6475" />
              <line x1="40" y1="336" x2="40" y2="344" stroke="#5B6475" />
              <line x1="120" y1="336" x2="120" y2="344" stroke="#5B6475" />
              <text x="80" y="334" textAnchor="middle">
                2,000 mm
              </text>
            </g>
          </svg>
        </div>
      </div>

      <div className="xl:col-span-5 flex flex-col gap-3">
        <p className="eyebrow">Rule checks on 3D geometry</p>
        {checks.map((c) => {
          const margin = c.observedMm - c.requiredMm;
          const on = c.id === sel;
          return (
            <button
              key={c.id}
              type="button"
              onClick={() => setSel(c.id)}
              aria-pressed={on}
              className={`text-left border p-4 transition-colors cursor-pointer ${
                on ? 'border-ink/40 bg-white/[0.03]' : 'border-line-strong hover:border-ink/25'
              }`}
            >
              <div className="flex items-start justify-between gap-3">
                <div>
                  <div className="font-mono text-[10.5px] text-slate">
                    {c.id} · {c.rule}
                  </div>
                  <div className="mt-1 text-[13.5px] text-ink leading-snug">{c.subject}</div>
                  <div className="text-[12px] text-dim">Obstruction: {c.obstruction}</div>
                </div>
                <VerdictBadge verdict={c.verdict} compact />
              </div>
              <div className="mt-3 grid grid-cols-3 gap-2 font-mono text-[11px] tabular">
                <div>
                  <div className="text-dim text-[9.5px] uppercase">Required</div>
                  <div className="text-ink">≥ {mm(c.requiredMm)}</div>
                </div>
                <div>
                  <div className="text-dim text-[9.5px] uppercase">Observed</div>
                  <div className="text-ink">
                    {mm(c.observedMm)} ± {c.uncertaintyMm}
                  </div>
                </div>
                <div>
                  <div className="text-dim text-[9.5px] uppercase">Margin</div>
                  <div style={{ color: verdictColor[c.verdict] }}>
                    {margin > 0 ? '+' : '−'}
                    {mm(Math.abs(margin))}
                  </div>
                </div>
              </div>
            </button>
          );
        })}
        <div className="border border-line-strong bg-obsidian px-4 py-3 font-mono text-[10.5px] leading-relaxed text-slate">
          <span className="text-dim">SELECTED · </span>
          {active.id} @ X {mm(active.coord.x)} · Y {mm(active.coord.y)} · Z {mm(active.coord.z)} mm · SITE_GRID_01
          <div className="text-dim">Basis: {active.basis}</div>
        </div>
      </div>
    </div>
  );
}
