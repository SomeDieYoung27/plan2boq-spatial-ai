import { useEffect, useState } from 'react';
import { brand } from '../config/brand';
import { BrandMark } from './ui';

const links = [
  { href: '#platform', label: 'Platform' },
  { href: '#modes', label: 'Verification Modes' },
  { href: '#demo', label: 'Interactive Demo' },
  { href: '#architecture', label: 'Architecture' },
  { href: '#industries', label: 'Industries' },
];

export default function Nav({ onPilot }: { onPilot: () => void }) {
  const [scrolled, setScrolled] = useState(false);
  const [open, setOpen] = useState(false);

  useEffect(() => {
    const on = () => setScrolled(window.scrollY > 8);
    on();
    window.addEventListener('scroll', on, { passive: true });
    return () => window.removeEventListener('scroll', on);
  }, []);

  return (
    <header
      className={`sticky top-0 z-40 border-b transition-colors ${
        scrolled || open ? 'border-line-strong bg-obsidian/85 backdrop-blur-md' : 'border-transparent bg-obsidian/40'
      }`}
    >
      <nav className="mx-auto flex h-16 max-w-[1280px] items-center gap-8 px-5 sm:px-8" aria-label="Primary">
        <a href="#top" className="flex items-center gap-2.5 shrink-0" aria-label={`${brand.name} home`}>
          <BrandMark />
          <span className="font-mono text-[13px] font-semibold tracking-[0.2em]">{brand.name}</span>
        </a>

        <ul className="hidden lg:flex items-center gap-7">
          {links.map((l) => (
            <li key={l.href}>
              <a href={l.href} className="text-[13px] text-slate hover:text-ink transition-colors">
                {l.label}
              </a>
            </li>
          ))}
        </ul>

        <div className="ml-auto flex items-center gap-3">
          <button type="button" onClick={onPilot} className="btn-primary h-9 px-4 text-[13px] hidden sm:inline-flex">
            Request Pilot Audit
          </button>
          <button
            type="button"
            className="lg:hidden inline-flex size-9 items-center justify-center border border-line-strong cursor-pointer"
            aria-expanded={open}
            aria-controls="mobile-nav"
            aria-label="Toggle navigation"
            onClick={() => setOpen((o) => !o)}
          >
            <svg viewBox="0 0 16 16" className="size-4" fill="none" aria-hidden>
              {open ? (
                <path d="M3 3l10 10M13 3L3 13" stroke="currentColor" strokeWidth="1.3" />
              ) : (
                <path d="M2 5h12M2 11h12" stroke="currentColor" strokeWidth="1.3" />
              )}
            </svg>
          </button>
        </div>
      </nav>

      {open && (
        <div id="mobile-nav" className="lg:hidden border-t border-line-strong">
          <ul className="mx-auto max-w-[1280px] px-5 sm:px-8 py-3">
            {links.map((l) => (
              <li key={l.href}>
                <a
                  href={l.href}
                  onClick={() => setOpen(false)}
                  className="flex h-11 items-center justify-between border-b border-line text-sm text-slate hover:text-ink"
                >
                  {l.label}
                  <span className="font-mono text-[10px] text-dim">{l.href.replace('#', '/')}</span>
                </a>
              </li>
            ))}
            <li className="pt-4 pb-2 sm:hidden">
              <button
                type="button"
                className="btn-primary w-full"
                onClick={() => {
                  setOpen(false);
                  onPilot();
                }}
              >
                Request Pilot Audit
              </button>
            </li>
          </ul>
        </div>
      )}
    </header>
  );
}
