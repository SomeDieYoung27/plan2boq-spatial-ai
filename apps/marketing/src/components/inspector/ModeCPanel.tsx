import { useId, useMemo, useState } from 'react';
import { modeC } from '../../data/scenarios';
import { decide, interval, verdictColor, type Verdict } from '../../lib/metrology';
import { VerdictBadge } from '../ui';

const W = 300; // svg units for the interval chart
const H = 28;

function IntervalBar({ observed, u, tol, verdict }: { observed: number | null; u: number | null; tol: number; verdict: Verdict }) {
  const x = (v: number) => (Math.min(v, modeC.axisMaxMm) / modeC.axisMaxMm) * W;
  const color = verdictColor[verdict];
  const pid = useId();
  return (
    <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" className="block h-7 w-full" aria-hidden>
      <rect x={x(tol)} y="0" width={W - x(tol)} height={H} fill="rgba(239,68,68,0.05)" />
      {[0, 5, 10, 15, 20, 25, 30, 35].map((t) => (
        <line key={t} x1={x(t)} x2={x(t)} y1="0" y2={H} stroke="rgba(255,255,255,0.05)" />
      ))}
      {observed === null || u === null ? (
        <>
          <defs>
            <pattern id={pid} width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
              <line x1="0" y1="0" x2="0" y2="6" stroke="rgba(138,148,166,0.35)" strokeWidth="1.5" />
            </pattern>
          </defs>
          <rect x="0" y="9" width={W} height="10" fill={`url(#${pid})`} />
        </>
      ) : (
        (() => {
          const { lower, upper } = interval(observed, u);
          return (
            <g>
              <rect x={x(lower)} y="10" width={Math.max(1, x(upper) - x(lower))} height="8" fill={color} fillOpacity="0.22" />
              <line x1={x(lower)} x2={x(upper)} y1="14" y2="14" stroke={color} strokeWidth="1.5" vectorEffect="non-scaling-stroke" />
              <line x1={x(lower)} x2={x(lower)} y1="8" y2="20" stroke={color} strokeWidth="1.5" vectorEffect="non-scaling-stroke" />
              <line x1={x(upper)} x2={x(upper)} y1="8" y2="20" stroke={color} strokeWidth="1.5" vectorEffect="non-scaling-stroke" />
              <rect x={x(observed) - 2} y="11" width="4" height="6" fill="#F3F5F8" />
            </g>
          );
        })()
      )}
      <line x1={x(tol)} x2={x(tol)} y1="0" y2={H} stroke="#F3F5F8" strokeWidth="1.25" vectorEffect="non-scaling-stroke" />
    </svg>
  );
}

export default function ModeCPanel() {
  const [tol, setTol] = useState(modeC.defaultToleranceMm);
  const sliderId = useId();

  const rows = useMemo(
    () => modeC.rows.map((r) => ({ ...r, verdict: decide(r.observedMm, r.uncertaintyMm, tol) })),
    [tol],
  );
  const counts = rows.reduce<Record<Verdict, number>>(
    (acc, r) => ({ ...acc, [r.verdict]: acc[r.verdict] + 1 }),
    { PASS: 0, REVIEW: 0, FAIL: 0, RESCAN: 0 },
  );

  return (
    <div>
      {/* controls */}
      <div className="grid gap-6 lg:grid-cols-12 lg:items-end mb-6">
        <div className="lg:col-span-5">
          <p className="eyebrow mb-2">
            {modeC.rule} · {modeC.ruleText}
          </p>
          <div className="flex items-baseline gap-3">
            <span className="text-[13px] text-slate">allowed_tolerance_mm</span>
            <output htmlFor={sliderId} className="font-mono text-[26px] font-medium text-ink tabular">
              {tol} mm
            </output>
            <span className="font-mono text-[10.5px] text-dim">inclusive</span>
          </div>
        </div>
        <div className="lg:col-span-7">
          <label htmlFor={sliderId} className="sr-only">
            Allowed lateral offset tolerance in millimetres
          </label>
          <input
            id={sliderId}
            type="range"
            min={modeC.minToleranceMm}
            max={modeC.maxToleranceMm}
            step={1}
            value={tol}
            onChange={(e) => setTol(Number(e.target.value))}
            className="w-full accent-[#F3F5F8] cursor-pointer"
          />
          <div className="flex justify-between font-mono text-[10px] text-dim tabular">
            <span>{modeC.minToleranceMm} mm</span>
            <span className="hidden sm:inline">Drag to change the engineering limit — uncertainty stays fixed to the evidence</span>
            <span>{modeC.maxToleranceMm} mm</span>
          </div>
        </div>
      </div>

      {/* table */}
      <div className="border border-line-strong overflow-x-auto">
        <table className="w-full min-w-[760px] border-collapse font-mono text-[11.5px]">
          <thead>
            <tr className="text-left text-[10px] uppercase tracking-wider text-dim border-b border-line-strong">
              <th className="font-normal px-3 h-9">Element</th>
              <th className="font-normal px-3">Observed ± u</th>
              <th className="font-normal px-3">Interval (mm)</th>
              <th className="font-normal px-3 w-[36%]">
                <div className="relative h-4">
                  {[0, 10, 20, 30].map((t) => (
                    <span
                      key={t}
                      className="absolute -translate-x-1/2 tabular"
                      style={{ left: `${(t / modeC.axisMaxMm) * 100}%` }}
                    >
                      {t}
                    </span>
                  ))}
                </div>
              </th>
              <th className="font-normal px-3">Verdict</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => {
              const iv = r.observedMm !== null && r.uncertaintyMm !== null ? interval(r.observedMm, r.uncertaintyMm) : null;
              return (
                <tr key={r.id} className="border-b last:border-0 border-line align-middle">
                  <td className="px-3 py-3">
                    <div className="text-ink">{r.id}</div>
                    <div className="text-[10.5px] text-dim whitespace-nowrap">{r.element}</div>
                  </td>
                  <td className="px-3 tabular text-ink whitespace-nowrap">
                    {r.observedMm === null ? <span className="text-slate">—</span> : `${r.observedMm} mm ± ${r.uncertaintyMm} mm`}
                  </td>
                  <td className="px-3 tabular text-slate whitespace-nowrap">
                    {iv ? `[${iv.lower}, ${iv.upper}]` : <span className="text-[10.5px]">{r.note}</span>}
                  </td>
                  <td className="px-3">
                    <IntervalBar observed={r.observedMm} u={r.uncertaintyMm} tol={tol} verdict={r.verdict} />
                  </td>
                  <td className="px-3">
                    <VerdictBadge verdict={r.verdict} />
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      {/* footer */}
      <div className="mt-5 grid gap-4 lg:grid-cols-12">
        <div className="lg:col-span-8 grid gap-2 sm:grid-cols-3 text-[12.5px] leading-snug text-slate">
          <p>
            <span className="font-mono text-pass">PASS</span> — the whole interval is within the limit.
          </p>
          <p>
            <span className="font-mono text-review">REVIEW</span> — the interval crosses the limit; a human or a rescan decides.
          </p>
          <p>
            <span className="font-mono text-fail">FAIL</span> — even the lower bound exceeds the limit.
          </p>
        </div>
        <div className="lg:col-span-4 flex lg:justify-end gap-4 font-mono text-[11px] tabular" aria-live="polite">
          <span className="text-pass">{counts.PASS} pass</span>
          <span className="text-review">{counts.REVIEW} review</span>
          <span className="text-fail">{counts.FAIL} fail</span>
          <span className="text-slate">{counts.RESCAN} rescan</span>
        </div>
      </div>
    </div>
  );
}
