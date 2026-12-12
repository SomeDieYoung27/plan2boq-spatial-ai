import { brand } from '../config/brand';
import { BrandMark } from './ui';

export default function Footer() {
  return (
    <footer className="border-t border-line-strong">
      <div className="mx-auto max-w-[1280px] px-5 sm:px-8 py-12 grid gap-10 md:grid-cols-12">
        <div className="md:col-span-5">
          <div className="flex items-center gap-2.5">
            <BrandMark />
            <span className="font-mono text-[13px] font-semibold tracking-[0.2em]">{brand.name}</span>
          </div>
          <p className="mt-4 text-[13.5px] text-slate max-w-sm">{brand.tagline}</p>
          <a href={`mailto:${brand.contactEmail}`} className="mt-4 inline-block font-mono text-[12px] text-ink hover:text-cad">
            {brand.contactEmail}
          </a>
        </div>
        <nav className="md:col-span-3" aria-label="Footer">
          <p className="eyebrow mb-4">Site</p>
          <ul className="space-y-2 text-[13px] text-slate">
            {[
              ['#platform', 'Platform'],
              ['#modes', 'Verification Modes'],
              ['#demo', 'Interactive Demo'],
              ['#architecture', 'Architecture'],
              ['#industries', 'Industries'],
            ].map(([h, l]) => (
              <li key={h}>
                <a href={h} className="hover:text-ink">
                  {l}
                </a>
              </li>
            ))}
          </ul>
        </nav>
        <div className="md:col-span-4">
          <p className="eyebrow mb-4">Note on figures</p>
          <p className="text-[12.5px] leading-relaxed text-dim">
            All dimensions, findings and identifiers shown on this site are illustrative verification scenarios built on a
            synthetic mechanical room. They are not customer data or results.
          </p>
        </div>
      </div>
      <div className="border-t border-line">
        <div className="mx-auto max-w-[1280px] px-5 sm:px-8 h-12 flex items-center justify-between font-mono text-[10.5px] text-dim">
          <span>
            © {new Date().getFullYear()} {brand.legalName}
          </span>
          <span className="hidden sm:inline">Reproducible geometry · traceable evidence · explicit uncertainty</span>
        </div>
      </div>
    </footer>
  );
}
