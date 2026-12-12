import type { ReactNode } from 'react';
import { verdictLabel, type Verdict } from '../lib/metrology';

const verdictStyles: Record<Verdict, string> = {
  PASS: 'text-pass border-pass/40 bg-pass/[0.08]',
  REVIEW: 'text-review border-review/40 bg-review/[0.08]',
  FAIL: 'text-fail border-fail/45 bg-fail/[0.08]',
  RESCAN: 'text-slate border-slate/40 bg-white/[0.03]',
};

export function VerdictBadge({ verdict, compact = false }: { verdict: Verdict; compact?: boolean }) {
  return (
    <span
      className={`inline-flex items-center gap-1.5 border px-2 h-6 font-mono text-[10.5px] font-medium tracking-wide whitespace-nowrap ${verdictStyles[verdict]}`}
    >
      <span className="size-1.5 bg-current" aria-hidden />
      {compact ? (verdict === 'REVIEW' ? 'REVIEW' : verdict) : verdictLabel[verdict]}
    </span>
  );
}

export function SectionHeader({
  index,
  label,
  title,
  lede,
  children,
}: {
  index: string;
  label: string;
  title: ReactNode;
  lede?: ReactNode;
  children?: ReactNode;
}) {
  return (
    <div className="grid gap-6 lg:grid-cols-12 lg:gap-10 mb-12 lg:mb-14">
      <div className="lg:col-span-7">
        <div className="eyebrow mb-5 flex items-center gap-3">
          <span className="text-ink">{index}</span>
          <span className="h-px w-8 bg-line-strong" aria-hidden />
          <span>{label}</span>
        </div>
        <h2 className="text-[28px] sm:text-[36px] leading-[1.1] font-semibold tracking-[-0.02em] text-balance">
          {title}
        </h2>
      </div>
      {(lede || children) && (
        <div className="lg:col-span-5 lg:pt-10 text-slate text-[15px] leading-relaxed">
          {lede}
          {children}
        </div>
      )}
    </div>
  );
}

export function Section({ id, children, className = '' }: { id?: string; children: ReactNode; className?: string }) {
  return (
    <section id={id} className={`relative border-t border-line-strong ${className}`}>
      <div className="mx-auto max-w-[1280px] px-5 sm:px-8 py-20 sm:py-24">{children}</div>
    </section>
  );
}

export function IllustrativeTag({ className = '' }: { className?: string }) {
  return (
    <span className={`inline-flex items-center gap-2 font-mono text-[10px] uppercase tracking-[0.12em] text-dim ${className}`}>
      <span className="size-1.5 border border-dim" aria-hidden />
      Illustrative verification scenario
    </span>
  );
}

export function BrandMark({ className = 'size-6' }: { className?: string }) {
  return (
    <svg viewBox="0 0 24 24" className={className} fill="none" aria-hidden>
      <rect x="4.5" y="4.5" width="15" height="15" stroke="#38BDF8" strokeWidth="1.25" />
      <path d="M12 1.5v21M1.5 12h21" stroke="#38BDF8" strokeOpacity=".45" strokeWidth="1" />
      <circle cx="12" cy="12" r="2.75" stroke="#F3F5F8" strokeWidth="1.25" />
    </svg>
  );
}

export function Arrow({ className = 'size-3.5' }: { className?: string }) {
  return (
    <svg viewBox="0 0 16 16" className={className} fill="none" aria-hidden>
      <path d="M3 8h10M9 4l4 4-4 4" stroke="currentColor" strokeWidth="1.4" />
    </svg>
  );
}
