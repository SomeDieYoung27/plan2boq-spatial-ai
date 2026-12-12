import { useState } from 'react';
import { modeB } from '../../data/scenarios';
import { VerdictBadge } from '../ui';

type Sheet = (typeof modeB.sheets)[number];

function SheetThumb({ sheet, active, onHover }: { sheet: Sheet; active: boolean; onHover: (k: string | null) => void }) {
  const key = `${sheet.ref}-${sheet.rev}`;
  const superseded = sheet.status === 'superseded';
  const enlarged = sheet.ref === 'M-104';
  return (
    <button
      type="button"
      onMouseEnter={() => onHover(key)}
      onMouseLeave={() => onHover(null)}
      onFocus={() => onHover(key)}
      onBlur={() => onHover(null)}
      className={`group relative text-left border bg-obsidian transition-colors cursor-default ${
        active ? 'border-cad/70' : 'border-line-strong'
      } ${superseded ? 'opacity-55' : ''}`}
      aria-label={`${sheet.ref} ${sheet.rev}: ${sheet.title}${superseded ? ' (superseded)' : ''}`}
    >
      <svg viewBox="0 0 240 150" className="block w-full" aria-hidden>
        {/* drawing border */}
        <rect x="6" y="6" width="228" height="138" fill="none" stroke="rgba(255,255,255,.14)" />
        {/* structural grid */}
        {[40, 90, 140, 190].map((x, i) => (
          <g key={x}>
            <line x1={x} y1="14" x2={x} y2="112" stroke="rgba(255,255,255,.08)" strokeDasharray="3 3" />
            <text x={x} y="12" fill="#5B6475" fontSize="6" textAnchor="middle" fontFamily="JetBrains Mono">
              {['C-3', 'C-4', 'C-5', 'C-6'][i]}
            </text>
          </g>
        ))}
        {/* walls */}
        <path d="M18 24 H222 V108 H18 Z" fill="none" stroke="rgba(243,245,248,.35)" strokeWidth="1.2" />
        {/* other pipework */}
        <path d="M18 88 H200 V108" fill="none" stroke="rgba(56,189,248,.3)" strokeWidth="1.5" />
        {/* the run in question: C-4 → C-6 */}
        {enlarged ? (
          <g>
            <rect x="70" y="38" width="140" height="44" fill="none" stroke="rgba(255,255,255,.18)" strokeDasharray="2 2" />
            <line x1="76" y1="60" x2="204" y2="60" stroke={superseded ? '#8A94A6' : '#38BDF8'} strokeWidth="5" opacity=".9" />
            <text x="140" y="76" fill="#8A94A6" fontSize="6.5" textAnchor="middle" fontFamily="JetBrains Mono">
              DETAIL 2 · 1:20
            </text>
          </g>
        ) : (
          <line x1="90" y1="54" x2="190" y2="54" stroke={superseded ? '#8A94A6' : '#38BDF8'} strokeWidth="3" />
        )}
        {/* dimension */}
        <g stroke="#F3F5F8" strokeOpacity=".5" strokeWidth=".6">
          <line x1={enlarged ? 76 : 90} y1="44" x2={enlarged ? 204 : 190} y2="44" />
          <line x1={enlarged ? 76 : 90} y1="41" x2={enlarged ? 76 : 90} y2="47" />
          <line x1={enlarged ? 204 : 190} y1="41" x2={enlarged ? 204 : 190} y2="47" />
        </g>
        <text x="140" y="40" fill="#F3F5F8" fontSize="7" textAnchor="middle" fontFamily="JetBrains Mono">
          10,000
        </text>
        {/* title block */}
        <line x1="6" y1="118" x2="234" y2="118" stroke="rgba(255,255,255,.14)" />
        <line x1="150" y1="118" x2="150" y2="144" stroke="rgba(255,255,255,.14)" />
        <text x="12" y="129" fill="#F3F5F8" fontSize="7.5" fontFamily="JetBrains Mono">
          {sheet.ref}
        </text>
        <text x="12" y="139" fill="#5B6475" fontSize="5.5" fontFamily="JetBrains Mono">
          {sheet.title.toUpperCase().slice(0, 34)}
        </text>
        <text x="158" y="133" fill={superseded ? '#8A94A6' : '#38BDF8'} fontSize="8" fontFamily="JetBrains Mono">
          {sheet.rev}
        </text>
        {superseded && (
          <g transform="rotate(-12 120 70)">
            <rect x="62" y="58" width="116" height="20" fill="#0A0D12" stroke="#8A94A6" />
            <text x="120" y="71.5" fill="#8A94A6" fontSize="8" textAnchor="middle" fontFamily="JetBrains Mono" letterSpacing="2">
              SUPERSEDED
            </text>
          </g>
        )}
      </svg>
      <div className="border-t border-line-strong px-2.5 py-2 font-mono text-[10px] text-slate leading-snug">{sheet.note}</div>
    </button>
  );
}

export default function ModeBPanel() {
  const [hover, setHover] = useState<string | null>(null);
  const [showSuperseded, setShowSuperseded] = useState(true);
  const { boq, asset } = modeB;
  const excess = boq.submittedM - boq.verifiedUniqueM;
  const sheets = modeB.sheets.filter((s) => showSuperseded || s.status !== 'superseded');

  const claims = [
    { key: 'M-101-REV-C', src: 'M-101 · REV-C · plan grid C-4→C-6', qty: '10.0 m', status: 'Counted', tone: 'text-ink' },
    { key: 'M-104-REV-B', src: 'M-104 · REV-B · detail 2', qty: '10.0 m', status: 'Duplicate view → same asset', tone: 'text-fail' },
    ...(showSuperseded
      ? [{ key: 'M-101-REV-B', src: 'M-101 · REV-B (superseded)', qty: '—', status: 'Audit trail only · excluded', tone: 'text-dim' }]
      : []),
  ];

  return (
    <div className="grid gap-8 xl:grid-cols-12">
      <div className="xl:col-span-7">
        <div className="flex items-center justify-between mb-3">
          <p className="eyebrow">Drawing set · resolved claims</p>
          <label className="flex items-center gap-2 font-mono text-[10.5px] text-slate cursor-pointer">
            <input
              type="checkbox"
              checked={showSuperseded}
              onChange={(e) => setShowSuperseded(e.target.checked)}
              className="accent-cad"
            />
            Show superseded
          </label>
        </div>
        <div className={`grid gap-3 ${sheets.length === 3 ? 'sm:grid-cols-3' : 'sm:grid-cols-2'}`}>
          {sheets.map((s) => (
            <SheetThumb key={`${s.ref}-${s.rev}`} sheet={s} active={hover === `${s.ref}-${s.rev}`} onHover={setHover} />
          ))}
        </div>

        <div className="mt-6 border border-line-strong">
          <div className="grid grid-cols-[1fr_auto] sm:grid-cols-[1.4fr_0.5fr_1.2fr] gap-x-4 px-3 h-8 items-center border-b border-line-strong font-mono text-[10px] uppercase tracking-wider text-dim">
            <span>Source claim</span>
            <span className="hidden sm:block">Qty</span>
            <span>Resolution → {asset.id}</span>
          </div>
          {claims.map((c) => (
            <div
              key={c.key}
              className={`grid grid-cols-[1fr_auto] sm:grid-cols-[1.4fr_0.5fr_1.2fr] gap-x-4 px-3 py-2.5 border-b last:border-0 border-line font-mono text-[11.5px] transition-colors ${
                hover === c.key ? 'bg-cad/[0.07]' : ''
              }`}
            >
              <span className="text-ink">{c.src}</span>
              <span className="hidden sm:block text-slate tabular">{c.qty}</span>
              <span className={c.tone}>{c.status}</span>
            </div>
          ))}
        </div>
      </div>

      <div className="xl:col-span-5 flex flex-col">
        <p className="eyebrow mb-3">Quantity reconciliation · {modeB.rule}</p>
        <div className="border border-line-strong bg-obsidian p-5 flex-1">
          <div className="font-mono text-[11px] text-slate">
            {boq.item} · {boq.description}
          </div>
          <div className="mt-1 text-[13px] text-ink">{asset.description}</div>

          <div className="mt-6 space-y-4">
            <QtyBar label="Contractor BOQ (submitted)" value={boq.submittedM} max={boq.submittedM} color="bg-ink/80" />
            <QtyBar label="Verified unique length" value={boq.verifiedUniqueM} max={boq.submittedM} color="bg-cad" />
            <QtyBar label="Excess" value={excess} max={boq.submittedM} color="bg-fail" offset={boq.verifiedUniqueM} />
          </div>

          <div className="mt-7 border-t border-line-strong pt-5">
            <VerdictBadge verdict="FAIL" />
            <div className="mt-3 text-[20px] font-semibold tracking-tight text-fail tabular">
              {excess.toFixed(1)} m duplicate quantity excess
            </div>
            <p className="mt-2 text-[13px] leading-relaxed text-slate">
              Both active sheets resolve to one physical asset, so the run is counted once. The superseded revision stays
              visible for the audit trail and is excluded from active quantities.
            </p>
            <div className="mt-4 font-mono text-[10.5px] text-dim leading-relaxed">
              Evidence: M-101/REV-C · M-104/REV-B · BOQ row {boq.item}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}

function QtyBar({ label, value, max, color, offset = 0 }: { label: string; value: number; max: number; color: string; offset?: number }) {
  return (
    <div>
      <div className="flex justify-between font-mono text-[11px] mb-1.5">
        <span className="text-slate">{label}</span>
        <span className="text-ink tabular">{value.toFixed(1)} m</span>
      </div>
      <div className="relative h-2 bg-white/[0.04]">
        <div
          className={`absolute top-0 h-full ${color}`}
          style={{ left: `${(offset / max) * 100}%`, width: `${(value / max) * 100}%` }}
        />
      </div>
    </div>
  );
}
